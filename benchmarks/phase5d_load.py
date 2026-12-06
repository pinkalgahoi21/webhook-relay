"""One open-loop load profile. Writes raw evidence before checking final invariants."""
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import json
import re
import subprocess
import threading
import time
import uuid

import httpx
from common import API, DC, ROOT, connect, dc, pct, tenant
from phase5c import eligible, fixture
from phase5d_resources import OUT, protected, checkpoint, write, read

CMD=[*DC,"-f",str(ROOT/"benchmarks/compose.phase5c.yml"),"-f",str(ROOT/"benchmarks/compose.phase5d.yml")]
PROFILE=[("low",4,35),("moderate",10,45),("near",18,60),("overload",30,12),("recovery",4,40)]
ROLE=[("worker",1),("worker",2),("api",1),("mock-receiver",1)]

def lab(*args):
    return subprocess.check_output([*CMD,*args],text=True,timeout=120).strip()

def runtime():
    pinlist=(ROOT/"webhook-relay/requirements.txt").read_text()
    pins=dict(re.findall(r"^([\w-]+)(?:\[.*?\])?==([^\s]+)",pinlist,re.M))
    code="import importlib.metadata as m,anyio,sys,json;print(json.dumps([sys.version,anyio.__file__,{k:m.version(k) for k in "+repr(list(pins))+"}]))"
    result={}
    image=read(ROOT/"benchmarks/results/environment.json")["image"]
    for service,i in ROLE:
        version,path,packages=json.loads(lab("exec","-T","--index",str(i),service,"python","-c",code))
        assert packages==pins and path.startswith("/phase5-pin/")
        cid=lab("ps","-q",service).splitlines()
        ids=[subprocess.check_output(["docker","inspect","--format","{{.Image}}",c],text=True).strip() for c in cid]
        assert all(x==image for x in ids)
        result[f"{service}-{i}"]=dict(python=version,packages=packages,anyio_file=path,image=image)
    result["pins_sha256"]=hashlib.sha256(pinlist.encode()).hexdigest()
    write("load-runtime.json",result)

def host_free():
    class Mem(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("percent",ctypes.c_uint32)]+[(k,ctypes.c_uint64) for k in ("physical","free","page","freepage","virtual","freevirtual","extended")]
    status=Mem()
    status.length=ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):raise OSError("Memory sample")
    return status.free

def dbstats(db):
    return dict(db=db.execute("select deadlocks,numbackends,xact_commit,xact_rollback,pg_database_size(current_database()) from pg_stat_database where datname=current_database()").fetchone(),
      statements=db.execute("""select queryid,query,calls,total_exec_time,rows,shared_blks_read,shared_blks_hit from pg_stat_statements
        where dbid=(select oid from pg_database where datname=current_database())""").fetchall())

def offer(client,sub,kind,i):
    start=time.time()
    resp=client.post(API+"/events",headers={"X-API-Key":sub[1],"Idempotency-Key":f"{kind}-{i}"},json={"type":kind,"payload":{"data":"x"*1013}})
    return [start,time.time(),resp.status_code,resp.json()["id"] if resp.status_code==202 else None,str(sub[0])]

def sample_loop(kinds,stop,samples,errors):
    try:
        with connect() as c:
            while not stop.is_set():
                conn,active,locks=c.execute("select count(*),count(*) filter(where state='active'),count(*) filter(where wait_event_type='Lock') from pg_stat_activity where datname=current_database()").fetchone()
                states=dict(c.execute("select d.status,count(*) from deliveries d join events e on e.id=d.event_id where e.type=any(%s) group by d.status",(kinds,)).fetchall())
                free=host_free()
                samples.append([time.time(),conn,active,locks,states,free])
                if conn>80 or states.get("pending",0)>1200 or free<1024**3:raise RuntimeError("Resource stop threshold reached")
                stop.wait(.5)
    except Exception as exc:
        errors.append(str(exc));stop.set()

def run():
    protected()
    assert not (OUT/"load-raw.json").exists(),"Completed or partial load exists. Inspect before rerunning."
    fixture()
    with connect() as c:
        assert not eligible(c)
    lab("up","-d","--no-build","--pull","never","--scale","worker=2","--wait","worker","mock-receiver")
    runtime()
    prefix="phase5d."+uuid.uuid4().hex[:12]
    kinds=[prefix+"."+name for name,_,_ in PROFILE]
    warm=prefix+".warm"
    samples=[];errors=[];requests=[];stages=[]
    stop=threading.Event()
    watcher=threading.Thread(target=sample_loop,args=(kinds,stop,samples,errors))
    with connect() as db,httpx.Client(timeout=10,trust_env=False) as client:
        tenants=[tenant(db,2,"delay?seconds=0.04") for _ in range(32)]
        with ThreadPoolExecutor(8) as pool:
            warm_requests=list(pool.map(lambda i:offer(client,tenants[i],warm,i),range(20)))
        assert all(r[2]==202 for r in warm_requests)
        deadline=time.monotonic()+50
        while db.execute("select count(*) from deliveries d join events e on e.id=d.event_id where e.type=%s and d.status='succeeded'",(warm,)).fetchone()[0]!=40:
            if time.monotonic()>deadline:raise TimeoutError("Warmup failed")
            time.sleep(.15)
        before=dbstats(db)
        for svc,index in ROLE:
            lab("exec","-T","--index",str(index),svc,"python","-c","from pathlib import Path;Path('/tmp/phase5d-stop').unlink(missing_ok=True)")
            lab("exec","-d","--index",str(index),svc,"python","/bench/phase5d_sampler.py")
        watcher.start()
        try:
            with ThreadPoolExecutor(12) as pool:
                jobs=[];tick=time.perf_counter();wall=time.time()
                for (name,rate,duration),kind in zip(PROFILE,kinds):
                    stage=dict(name=name,kind=kind,start=wall,end=wall+duration,rate=rate)
                    stages.append(stage)
                    for i in range(rate*duration):
                        target=tick+i/rate
                        time.sleep(max(0,target-time.perf_counter()))
                        if stop.is_set() or time.perf_counter()-target>1 or sum(not f.done() for _,f in jobs[-49:])>=48:raise RuntimeError("Producer/sampler stop: "+str(errors))
                        jobs.append((kind,pool.submit(offer,client,tenants[len(jobs)%len(tenants)],kind,i)))
                    tick+=duration;wall+=duration
                time.sleep(max(0,tick-time.perf_counter()))
                requests=[[kind,*f.result()] for kind,f in jobs]
            drain=time.monotonic()+90
            while True:
                remaining=db.execute("""select count(*) from deliveries d join events e on e.id=d.event_id where e.type=any(%s)
                  and d.status in ('pending','in_flight')""",(kinds,)).fetchone()[0]
                if not remaining:break
                if time.monotonic()>drain or stop.is_set():raise TimeoutError("Drain stopped")
                time.sleep(.15)
        finally:
            stop.set();watcher.join()
            write("load-raw.json",dict(stages=stages,requests=requests,samples=samples,errors=errors,warm=warm,warm_requests=warm_requests))
            usage={}
            for service,i in ROLE:
                lab("exec","-T","--index",str(i),service,"touch","/tmp/phase5d-stop")
                usage[f"{service}-{i}"]=[json.loads(l) for l in lab("exec","-T","--index",str(i),service,"cat","/tmp/phase5d-usage.jsonl").splitlines()]
            write("load-resources.json",usage)
        after=dbstats(db)
        write("load-db-stats.json",dict(before=before,after=after))
        rows=db.execute("""select e.type,e.id::text,e.account_id::text,d.id::text,d.endpoint_id::text,ep.account_id=e.account_id,
          d.status,d.attempt_count,extract(epoch from pg_xact_commit_timestamp(e.xmin))::float8,
          extract(epoch from pg_xact_commit_timestamp(d.xmin))::float8,extract(epoch from a.started_at)::float8,a.duration_ms,a.response_status
          from events e join deliveries d on d.event_id=e.id join endpoints ep on ep.id=d.endpoint_id
          left join delivery_attempts a on a.delivery_id=d.id where e.type=any(%s)""",(kinds+[warm],)).fetchall()
        code="""import sqlite3,json,sys
d=sqlite3.connect('file:/tmp/receipts.sqlite?mode=ro',uri=True)
print(json.dumps([d.execute('select kind,did,eid,verified,applied,arrived,responding from receipts where kind like ?',(sys.argv[1],)).fetchall(),d.execute('select did,eid from effects where did in (select did from receipts where kind like ?)',(sys.argv[1],)).fetchall()]))"""
        receipts,effects=json.loads(lab("exec","-T","mock-receiver","python","-c",code,prefix+".%"))
        write("load-ledger.json",dict(rows=rows,receipts=receipts,effects=effects))
        assert not eligible(db)
    assert not errors
    assert all(not any(r['memory_events'][k] for k in ('oom','oom_kill')) for values in usage.values() for r in values)
    result=[]
    for s in [dict(kind=warm,name="warm"),*stages]:
        kind=s["kind"]
        req=warm_requests if kind==warm else [r[1:] for r in requests if r[0]==kind]
        cohort=[r for r in rows if r[0]==kind]
        accepted={r[3]:r[4] for r in req if r[2]==202}
        sign=[r for r in receipts if r[0]==kind]
        pairs={(r[3],r[1]) for r in cohort}
        assert len(cohort)==2*len(accepted)==len(pairs)==len(sign)
        assert Counter(r[1] for r in cohort)==Counter({eid:2 for eid in accepted})
        assert len({(r[1],r[4]) for r in cohort})==len(cohort)
        assert all(r[5] and r[6]=='succeeded' and r[7]==1 and r[12]==204 and accepted[r[1]]==r[2] for r in cohort)
        assert pairs=={(r[1],r[2]) for r in sign} and all(r[3] and r[4] for r in sign)
        assert pairs.issubset(set(map(tuple,effects)))
        if kind==warm:continue
        duration=s["end"]-s["start"]
        def outstanding(t):
            return sum(r[8]<=t<r[9] for r in rows if r[0]!=warm)
        result.append(dict(**s,offered=len(req)/duration,accepted=len(accepted)/duration,expected_deliveries_s=len(cohort)/duration,
            completion_s=sum(s["start"]<=r[9]<s["end"] for r in rows if r[0]!=warm)/duration,
            events=len(accepted),deliveries=len(cohort),effects=len(sign),statuses=dict(Counter(r[2] for r in req)),
            retries=sum(r[7]-1 for r in cohort),dead=0,queue_ms=pct([(r[10]-r[8])*1000 for r in cohort]),
            e2e_ms=pct([(r[9]-r[8])*1000 for r in cohort]),backlog_at_end=outstanding(s["end"]),
            drain_after_offering_s=max(0,max(r[9] for r in cohort)-s["end"]),
            connections_peak=max(r[1] for r in samples if s["start"]<=r[0]<s["end"])))
    assert len(effects)==len(set(map(tuple,effects)))==len(rows)
    write("load-summary.json",result)
    checkpoint("Continuous two-worker load verified, per-cohort PostgreSQL, signed receipts and SQLite effects reconciled including warmup. Command: phase5d_load.py. Raw profile, fingerprints, ledgers, process samples and SQL deltas in phase5d/. Next: SQL plans, overhead and production Compose loaded verification.")
    print([(r["name"],r["events"],r["backlog_at_end"]) for r in result])
if __name__=="__main__":run()
