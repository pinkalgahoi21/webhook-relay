"""Small root production-Compose workload with an internal TLS subscriber and loopback metrics."""
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import uuid
import urllib.request
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
from cryptography.fernet import Fernet
from phase5d_resources import ROOT,OUT,read,write,checkpoint

HOST="subscriber.phase5d.test"
# lab-wire's .9 is a globally classified IPv4 special-purpose address. It only exists
# on a disposable internal L2 segment in this experiment, never as an Internet target.
FIXTURE_IP="192.0.0.9"

def tls_files(folder):
    now=dt.datetime.now(dt.timezone.utc)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    leaf=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"Phase 5D local fixture CA")])
    def builder(subject,pub):
        return x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name).public_key(pub).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=5)).not_valid_after(now+dt.timedelta(days=1))
    ca=builder(ca_name,key.public_key()).add_extension(x509.BasicConstraints(ca=True,path_length=0),True).sign(key,hashes.SHA256())
    cert=builder(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,HOST)]),leaf.public_key()).add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]),False).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False).sign(key,hashes.SHA256())
    for name,item in (("ca.pem",ca),("leaf.pem",cert)):
        (folder/name).write_bytes(item.public_bytes(serialization.Encoding.PEM))
    (folder/"leaf.key").write_bytes(leaf.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))

# Executed inside the actual API container. Only synthetic endpoint/credential setup uses SQL.
SEED="""import hashlib,uuid,os,json,httpx
from app.db import SessionLocal
from app.models import Account,ApiKey,Endpoint
from app.security.encryption import encrypt_secret
key='whr_'+uuid.uuid4().hex
with SessionLocal() as db:
    owner=Account(email=uuid.uuid4().hex+'@example.test',password_hash='disabled-local-fixture'); db.add(owner);db.flush()
    db.add(ApiKey(account_id=owner.id,name='probe',key_hash=hashlib.sha256(key.encode()).hexdigest(),prefix=key[:12]))
    db.add(Endpoint(account_id=owner.id,url='https://subscriber.phase5d.test:8443/webhook',event_types=[],secret_encrypted=encrypt_secret('synthetic-phase5d-endpoint')))
    db.commit()
results=[]
with httpx.Client(trust_env=False) as client:
    for i in range(48):
        r=client.post('http://localhost:8000/events',headers={'X-API-Key':key,'Idempotency-Key':str(i)},json={'type':'phase5d.root','payload':{'seq':i}})
        assert r.status_code==202,r.status_code
        results.append(r.json()['id'])
print(json.dumps(results))
"""

def main():
    assert not (OUT/"production.json").exists()
    project="relayp5loaded"+uuid.uuid4().hex[:10]
    env={k:os.environ[k] for k in ("PATH","SystemRoot","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME") if k in os.environ}
    env.update(JWT_SECRET=secrets.token_hex(32),FERNET_KEY=Fernet.generate_key().decode(),DOMAIN="phase5.invalid",
               POSTGRES_USER="phase5",POSTGRES_DB="phase5",POSTGRES_PASSWORD=secrets.token_hex(20),API_IMAGE="webhook-relay-api:latest",WORKER_IMAGE="webhook-relay-api:latest",WORKER_BATCH_SIZE="4",WORKER_CONCURRENCY="2")
    def run(*args):
        return subprocess.check_output(args,text=True,env=env,cwd=ROOT,timeout=155).strip()
    def resources():
        return [run("docker",*op,"--filter","label=com.docker.compose.project="+project,"-q") for op in (["ps","-a"],["volume","ls"],["network","ls"])]
    assert not any(resources())
    with tempfile.TemporaryDirectory() as temp:
        folder=Path(temp);tls_files(folder);tls=folder.as_posix()
        overlay=folder/"fixture.yml"
        overlay.write_text(f"""x-vol: &code
  - ./webhook-relay/app:/app/app:ro
  - ./webhook-relay/migrations:/app/migrations:ro
  - ./.venv/Lib/site-packages/anyio:/phase5-pin/anyio:ro
  - ./.venv/Lib/site-packages/anyio-4.15.1.dist-info:/phase5-pin/anyio-4.15.1.dist-info:ro
  - "{tls}/ca.pem:/fixture-ca.pem:ro"
services:
  postgres:
    ports: !reset []
  redis:
    ports: !reset []
  api:
    ports: !reset []
    volumes: *code
    environment: {{PYTHONPATH: "/phase5-pin:/app"}}
  worker:
    volumes: *code
    networks: [default, wire, metrics]
    environment: {{SSL_CERT_FILE: /fixture-ca.pem, PYTHONPATH: "/phase5-pin:/app"}}
    mem_limit: 640m
    cpus: 1.5
  receiver:
    image: webhook-relay-api:latest
    volumes:
      - ./webhook-relay/app:/app/app:ro
      - ./webhook-relay/examples:/app/examples:ro
      - ./.venv/Lib/site-packages/anyio:/phase5-pin/anyio:ro
      - ./.venv/Lib/site-packages/anyio-4.15.1.dist-info:/phase5-pin/anyio-4.15.1.dist-info:ro
      - "{tls}/leaf.pem:/leaf.pem:ro"
      - "{tls}/leaf.key:/leaf.key:ro"
      - "{tls}/ca.pem:/fixture-ca.pem:ro"
    environment: {{PYTHONPATH: "/phase5-pin:/app", WEBHOOK_SECRET: synthetic-phase5d-endpoint, INBOX_DB: /tmp/phase5d.sqlite}}
    command: uvicorn examples.verified_receiver:from_env --factory --host 0.0.0.0 --port 8443 --ssl-certfile /leaf.pem --ssl-keyfile /leaf.key
    healthcheck:
      test: ["CMD","curl","--noproxy","*","--cacert","/fixture-ca.pem","-fsS","https://{HOST}:8443/openapi.json"]
      interval: 2s
      timeout: 2s
      retries: 10
    networks:
      wire:
        ipv4_address: {FIXTURE_IP}
        aliases: [{HOST}]
networks:
  default: {{internal: true}}
  metrics:
    driver_opts:
      com.docker.network.bridge.enable_ip_masquerade: "false"
  wire:
    internal: true
    ipam:
      config: [{{subnet: 192.0.0.8/29, gateway: 192.0.0.14}}]
""",encoding="utf8")
        base=["docker","compose","--project-name",project,"--env-file",".env.example","-f","docker-compose.yml","-f","docker-compose.prod.yml","-f",str(overlay)]
        def compose(*args):return run(*base,*args)
        def py(service,source,i=1):return compose("exec","-T","--index",str(i),service,"python","-c",source)
        def metric(i):
            probe="import urllib.request;print(urllib.request.urlopen('http://localhost:9100/metrics').read().decode())"
            lines=py("worker",probe,i).splitlines()
            successful=sum(float(x.split()[-1]) for x in lines if x.startswith('deliveries_dispatched_total{status="success"}'))
            return [successful,float(next(x.split()[-1] for x in lines if x.startswith('worker_last_completed_cycle_timestamp_seconds ')))]
        try:
            compose("up","-d","--no-build","--pull","never","--wait","--scale","worker=2","worker","receiver")
            networks=[json.loads(run("docker","network","inspect",project+"_"+n))[0] for n in ("default","wire")]
            assert all(n["Internal"] for n in networks)
            receiver=compose("ps","-q","receiver")
            assert any(x["IPv4Address"].split("/")[0]==FIXTURE_IP and receiver.startswith(k) for k,x in networks[1]["Containers"].items())
            pins={};ports=[]
            expected=read(OUT/"load-runtime.json")["api-1"]["packages"]
            for svc,i in (("api",1),("worker",1),("worker",2),("receiver",1)):
                code="import importlib.metadata as m,json;print(json.dumps({k:m.version(k) for k in "+repr(list(expected))+"}))"
                pins[f"{svc}-{i}"]=json.loads(py(svc,code,i));assert pins[f"{svc}-{i}"]==expected
                if svc=="worker":
                    code=f"import socket,ssl,os;assert os.environ['APP_ENV']=='production' and os.environ['ALLOW_LOCAL_RECEIVER']=='false';assert socket.gethostbyname('{HOST}')=='{FIXTURE_IP}';s=ssl.create_default_context().wrap_socket(socket.create_connection(('{HOST}',8443)),server_hostname='{HOST}');s.close()"
                    py(svc,code,i)
                    ports.append(compose("port","--index",str(i),"worker","9100"))
            assert len(set(ports))==2 and all(p.startswith("127.0.0.1:") for p in ports),ports
            local=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for address in ports:
                with local.open("http://"+address+"/metrics",timeout=4) as response:
                    assert b"worker_last_completed_cycle_timestamp_seconds" in response.read()
            before=[metric(i) for i in (1,2)]
            ids=json.loads(py("api",SEED))
            assert len(set(ids))==48
            def sql(q):return compose("exec","-T","postgres","psql","-X","-U","phase5","-d","phase5","-Atc",q)
            until=time.monotonic()+60
            while int(sql("select count(*) from deliveries where status='succeeded'"))<48:
                if time.monotonic()>until:raise RuntimeError("Loaded root Compose drain timeout")
                time.sleep(.2)
            rows=[r.split("|") for r in sql("select e.id,d.id,d.status,a.response_status,ep.account_id=e.account_id from events e join deliveries d on d.event_id=e.id join endpoints ep on ep.id=d.endpoint_id join delivery_attempts a on a.delivery_id=d.id").splitlines()]
            inbox,total=json.loads(py("receiver","import sqlite3,json;d=sqlite3.connect('/tmp/phase5d.sqlite');print(json.dumps([d.execute('select event_id,delivery_id from inbox').fetchall(),d.execute('select sum(total) from event_counts').fetchone()[0]]))"))
            after=[metric(i) for i in (1,2)]
            delta=[int(b[0]-a[0]) for a,b in zip(before,after)]
            assert set(ids)=={r[0] for r in rows} and len(rows)==total==len(inbox)==48
            assert all(r[2:]==["succeeded","204","t"] for r in rows) and {tuple(r[:2]) for r in rows}==set(map(tuple,inbox))
            assert min(delta)>0 and sum(delta)==48
            workers=compose("ps","-q","worker").splitlines();start=time.monotonic()
            compose("stop","worker");elapsed=time.monotonic()-start
            exits=[run("docker","inspect","--format","{{.State.ExitCode}} {{.State.OOMKilled}}",c) for c in workers]
            assert exits==["0 false"]*2
            result=dict(project=project,versions=pins,internal_data_networks=[n["Name"] for n in networks],loopback_metrics_verified=True,
                        fixture_ip=FIXTURE_IP,ports=ports,accepted_ids=ids,deliveries=rows,inbox=inbox,effects=total,
                        metric_before=before,metric_after=after,success_deltas=delta,stop_s=elapsed,exits=exits)
        except Exception:
            print(compose("logs","--no-color","--tail","8","receiver","worker"),flush=True)
            raise
        finally:
            compose("down","--volumes")
        assert not any(resources())
        result["new_project_removed"]=True
        write("production.json",result)
        checkpoint("Root production Compose two-worker HTTPS workload reconciled, metrics on both replicas matched durable outcomes. See phase5d/production.json and phase5d_production.py. Fresh scoped project removed. Next: final report verification.")
        print(delta,ports,elapsed)
if __name__=="__main__":main()
