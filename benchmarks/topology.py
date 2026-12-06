"""Exercise root production Compose worker discovery with a fresh empty local DB."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import uuid

import httpx
from cryptography.fernet import Fernet
from common import ROOT, save


def main():
    project="relayp5ports"+uuid.uuid4().hex[:12]
    env={k:os.environ[k] for k in ("PATH","SystemRoot","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME") if k in os.environ}
    env.update(JWT_SECRET=secrets.token_hex(32),FERNET_KEY=Fernet.generate_key().decode(),
               DOMAIN="phase5.invalid",POSTGRES_USER="phase5",POSTGRES_DB="phase5",
               POSTGRES_PASSWORD=secrets.token_hex(20),API_IMAGE="webhook-relay-api:latest",
               WORKER_IMAGE="webhook-relay-api:latest")
    def command(args,timeout=90):
        return subprocess.check_output(args,env=env,cwd=ROOT,text=True,timeout=timeout).strip()
    def resources():
        label=["--filter","label=com.docker.compose.project="+project,"-q"]
        return [command(["docker",*op,*label]) for op in (["ps","-a"],["volume","ls"],["network","ls"])]
    if any(resources()):
        raise RuntimeError("Unique fixture project already exists")
    with tempfile.TemporaryDirectory() as temp:
        override=Path(temp)/"fixture.yml"
        override.write_text("""services:
  postgres:
    ports: !reset []
  redis:
    ports: !reset []
  api:
    ports: !reset []
    volumes: ["./webhook-relay/app:/app/app:ro","./webhook-relay/migrations:/app/migrations:ro"]
  worker:
    volumes: ["./webhook-relay/app:/app/app:ro"]
""",encoding="utf8")
        args=["docker","compose","--project-name",project,"--env-file",".env.example","-f","docker-compose.yml","-f","docker-compose.prod.yml","-f",str(override)]
        def compose(*cmd):
            return command([*args,*cmd],150)
        try:
            compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","90","--scale","worker=2","worker")
            ports=[compose("port","--index",str(i),"worker","9100") for i in (1,2)]
            assert len(set(ports))==2 and all(p.startswith("127.0.0.1:") for p in ports)
            code="import socket,json;print(json.dumps(sorted({x[4][0] for x in socket.getaddrinfo('worker',9100,socket.AF_INET,socket.SOCK_STREAM)})))"
            ips=json.loads(compose("exec","-T","api","python","-c",code))
            assert len(ips)==2
            def scrape():
                values=[]
                for port in ports:
                    response=client.get(f"http://{port}/metrics")
                    response.raise_for_status()
                    line=next(l for l in response.text.splitlines() if l.startswith("worker_last_completed_cycle_timestamp_seconds "))
                    values.append(float(line.split()[1]))
                return values
            with httpx.Client(timeout=3,trust_env=False) as client:
                first=scrape()
                until=time.monotonic()+15
                while True:
                    time.sleep(.5)
                    second=scrape()
                    if all(b>a>0 for a,b in zip(first,second)): break
                    if time.monotonic()>until: raise RuntimeError("Worker heartbeat did not advance")
            db=compose("exec","-T","postgres","psql","-X","-U","phase5","-d","phase5","-Atc","select version_num from alembic_version;select count(*) from deliveries").splitlines()
            assert db==["f11d90a85b73","0"]
            ids=compose("ps","-q","worker").splitlines()
            begin=time.monotonic()
            compose("stop","worker")
            elapsed=time.monotonic()-begin
            statuses=[command(["docker","inspect","--format","{{.State.ExitCode}} {{.State.OOMKilled}}",i]) for i in ids]
            assert statuses==["0 false"]*2
            result=dict(project=project,replicas=2,addresses=ports,worker_dns=ips,
                        heartbeat_before=first,heartbeat_after=second,head=db[0],deliveries=int(db[1]),
                        stop_elapsed_s=elapsed,worker_exits=statuses)
        finally:
            # Only volumes in this invocation's previously absent, random Compose project.
            compose("down","--volumes")
        assert not any(resources())
        result["removed_scoped_resources"]=True
        save("topology.json",result)
        print(json.dumps(result))

if __name__=="__main__": main()
