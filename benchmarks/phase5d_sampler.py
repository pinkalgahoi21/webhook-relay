"""Linux-only per-container resource recorder, controlled by /tmp/phase5d-stop."""
import json
import os
import time
from pathlib import Path

CG=Path("/sys/fs/cgroup")

def fields(path):
    return dict((k,int(v)) for k,v in (x.split() for x in path.read_text().splitlines()))

def sample():
    result=dict(t=time.time(),cpu=fields(CG/"cpu.stat"),memory_bytes=int((CG/"memory.current").read_text()),memory_events=fields(CG/"memory.events"),
                children=0,zombies=0,child_rss_kib=0,tree_rss_kib=0,tree_pss_kib=0,parent_rss_kib=0)
    complete=True
    for path in Path("/proc").glob("[0-9]*"):
        if int(path.name)==os.getpid(): continue
        try:
            status=dict(line.split(":",1) for line in (path/"status").read_text().splitlines())
            rss=int(status.get("VmRSS","0").split()[0])
            result["tree_rss_kib"]+=rss
            if path.name=="1":result["parent_rss_kib"]=rss
            if status["State"].strip().startswith("Z"):result["zombies"]+=1
            if b"anyio.to_process" in (path/"cmdline").read_bytes().split(b"\0"):
                result["children"]+=1
                result["child_rss_kib"]+=rss
            try:
                rollup=(path/"smaps_rollup").read_text().splitlines()
                result["tree_pss_kib"]+=next(int(x.split()[1]) for x in rollup if x.startswith("Pss:"))
            except (OSError,StopIteration):complete=False
        except (OSError,KeyError):complete=False
    if not complete:result["tree_pss_kib"]=None
    return result

if __name__=="__main__":
    start=time.monotonic()
    with open("/tmp/phase5d-usage.jsonl","w",buffering=1) as f:
        while time.monotonic()-start<420 and not Path("/tmp/phase5d-stop").exists():
            f.write(json.dumps(sample())+"\n")
            time.sleep(.5)
