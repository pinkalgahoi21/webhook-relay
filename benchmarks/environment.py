"""Capture versions, configuration and a content fingerprint without reading private env files."""
import hashlib
import json
import platform
import subprocess
import sys
from importlib.metadata import version
from common import ROOT, dc, save, connect
def output(*args):
    return subprocess.check_output(args,text=True).strip()
def main():
    patterns=["webhook-relay/app","webhook-relay/migrations","webhook-relay/requirements.txt","benchmarks","frontend/src","docker-compose.yml","docker-compose.prod.yml"]
    sources=output("git","ls-files","-co","--exclude-standard","--",*patterns).splitlines()
    dig=hashlib.sha256()
    for name in sorted(set(sources)):
        if "/results/" in name: continue
        path=ROOT/name
        if path.is_file():dig.update(name.encode()+b"\0"+hashlib.sha256(path.read_bytes()).digest())
    with connect() as c:
        db=c.execute("select version(),current_setting('max_connections'),current_setting('shared_buffers'),current_setting('track_commit_timestamp')").fetchone()
    env=dict(host=platform.platform(),python=sys.version,git=output("git","rev-parse","HEAD"),source_sha256=dig.hexdigest(),
        docker=json.loads(output("docker","info","--format",'{"cpus":{{.NCPU}},"ram":{{.MemTotal}},"version":"{{.ServerVersion}}","kernel":"{{.KernelVersion}}"}')),
        compose=output("docker","compose","version"),image=output("docker","image","inspect","webhook-relay-api:latest","--format","{{.Id}}"),
        postgres=db,redis=dc("exec","-T","redis","redis-server","--version"),host_anyio=version("anyio"),
        container_packages=json.loads(dc("exec","-T","api","python","-c","import importlib.metadata as m,json;print(json.dumps({d.metadata['Name']:d.version for d in m.distributions()}))")),
        container_python=dc("exec","-T","api","python","--version"),api_replicas=1,worker_batch=4,worker_concurrency=2,lease_seconds=60,
        send_s=10,persist_s=5,api_pool_size=5,overflow=10,poll_s=.15,retry_base_s=.5,breaker_open_s=3)
    if sys.platform=="win32":
        env["cpu"]=output("powershell","-NoProfile","-Command","(Get-CimInstance Win32_Processor).Name")
        env["host_memory_kib"]=json.loads(output("powershell","-NoProfile","-Command","Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,TotalVisibleMemorySize | ConvertTo-Json"))
    save("environment.json",env)
if __name__=="__main__": main()
