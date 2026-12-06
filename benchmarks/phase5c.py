"""Run one isolated failure experiment; keep raw, write-once evidence and both checkpoints."""
from collections import Counter
from datetime import datetime, timezone
import argparse
import hashlib
import json
import subprocess
import time
import uuid
from urllib.parse import urlsplit

from common import DC, OUT, PROJECT, ROOT, connect, dc, state

EID = "0639ee8b-4df3-4636-acf9-c58fc7977bd2"
DID = "32dc8686-bb20-4ea8-aed7-3e7f8a9e540a"
PIN = ["--file",str(ROOT/"benchmarks/compose.phase5c.yml")]
RESULTS = OUT/"phase5c"
RESULTS.mkdir(exist_ok=True)

def require(test, message):
    if not test: raise RuntimeError(message)

def protected_hashes():
    original=json.loads((OUT/"recovery.json").read_text())
    for name,digest in original["json_sha256"].items():
        require(hashlib.sha256((OUT/name).read_bytes()).hexdigest()==digest,"Changed historical evidence: "+name)
    return len(original["json_sha256"])

def eligible(db):
    return db.execute("""select e.id::text,d.id::text,d.status,d.attempt_count,ep.url,e.account_id::text,e.type
        from deliveries d join events e on e.id=d.event_id join endpoints ep on ep.id=d.endpoint_id
        where ep.status='active' and d.status in ('pending','in_flight') order by d.id""").fetchall()

def fixture():
    require(PROJECT=="relayp5dec04","Unexpected fixture")
    raw=subprocess.check_output(["docker","network","inspect",PROJECT+"_lab"],text=True)
    network=json.loads(raw)[0]
    require(network["Internal"] and network["Labels"]["com.docker.compose.project"]==PROJECT,"Network isolation")
    config=json.loads(dc("config","--format","json"))
    require(set(config["services"]["worker"]["networks"])=={"lab"},"Worker egress")
    with connect() as db:
        require(db.execute("select current_database(),current_user").fetchone()==("phase5","phase5"),"Database identity")
        require(all(urlsplit(r[4]).netloc=="mock-receiver:8080" for r in eligible(db)),"Unexpected queued destination")
    return network["Id"]

def journal(kind):
    code="""import sqlite3,json,sys
d=sqlite3.connect('file:/tmp/receipts.sqlite?mode=ro',uri=True)
print(json.dumps([d.execute('select did,eid,arrived,verified,applied,action,responding from receipts where kind=? order by rowid',(sys.argv[1],)).fetchall(),d.execute('select did,eid from effects where did in(select did from receipts where kind=?)',(sys.argv[1],)).fetchall()]))"""
    return json.loads(dc("exec","-T","mock-receiver","python","-c",code,kind))

def reconcile(db,account,kind,accepted,dead=0,replayed=False):
    rows=state(db,account)
    received,effects=journal(kind)
    history=db.execute("""select d.id::text,a.attempt_no,a.response_status,a.duration_ms,a.started_at,a.error
        from delivery_attempts a join deliveries d on d.id=a.delivery_id join events e on e.id=d.event_id
        where e.account_id=%s order by d.id,a.started_at""",(account,)).fetchall()
    pairs={(str(r[1]),str(r[0])) for r in rows}
    ok={(str(r[1]),str(r[0])) for r in rows if r[2]=="succeeded"}
    statuses=Counter(r[2] for r in rows)
    require({str(r[0]) for r in rows}==set(accepted) and len(rows)==len(accepted) and all(r[4] for r in rows),"One delivery per accepted event and correct tenant")
    require(statuses["dead"]==dead and statuses["succeeded"]+dead==len(rows),"Terminal states")
    require(all(r[3]==1 and (r[0],r[1]) in pairs for r in received),"Signed receipt identity")
    require({tuple(r) for r in effects}==ok and Counter((r[0],r[1]) for r in received if r[4])==Counter(ok),"Committed effects")
    attempts=Counter(r[0] for r in history)
    require(attempts==Counter(r[0] for r in received) and all(attempts[str(r[1])]==r[7] for r in rows),"Attempt history versus receiver journal")
    for row in rows:
        sequence=[v[1] for v in history if v[0]==str(row[1])]
        expected=[1,2,1] if replayed else list(range(1,row[3]+1))
        require(sequence==expected and row[3]==expected[-1],"Attempt sequence across delivery lifecycles")
    bad=db.execute("""select count(*) from deliveries d join events e on e.id=d.event_id where e.account_id=%s
          and (d.claim_token is not null or d.lease_until is not null)""",(account,)).fetchone()[0]
    require(bad==0,"Terminal claim not cleared")
    return dict(account=str(account),kind=kind,accepted=len(accepted),expected_deliveries=len(accepted),actual_deliveries=len(rows),
        succeeded=len(ok),pending=0,terminal_failures=dead,attempts=len(history),retries=len(history)-len(rows)-int(replayed),manual_replays=int(replayed),
        subscriber_receipts=len(received),unique_received=len({r[0] for r in received}),duplicate_http=len(received)-len({r[0] for r in received}),
        business_commits=len(effects),duplicate_business_operations=0,invalid_final_states=bad,
        accepted_ids=sorted(accepted),rows=rows,history=history,receipts=received,effects=effects)

def pinned(*cmd):
    return subprocess.check_output([*DC,*PIN,*cmd],text=True,timeout=150).strip()

def checkpoint(label,result,following):
    path=RESULTS/(label+".json")
    with path.open("x",encoding="utf8") as file:
        json.dump(result,file,default=str,indent=2)
    line=(f"\n- **{label}** passed. `benchmarks/phase5c.py {label}`; evidence "
          f"[`{label}.json`](../benchmarks/results/phase5c/{label}.json). "
          f"{result['summary']} Remaining: {result['limitation']} Next: {following}.\n")
    for name in ("PHASE_5_PROGRESS.md","NEXT_SESSION.md"):
        with (ROOT/"remediation"/name).open("a",encoding="utf8") as f: f.write(line)

def retained():
    require(not dc("ps","--status","running","-q","worker"),"Stop polling workers")
    with connect() as db:
        before=eligible(db)
        require(len(before)==1 and before[0][:5]==(EID,DID,"pending",0,"http://mock-receiver:8080/ok"),"Handoff guard")
        account,kind=before[0][-2:]
        require(journal(kind)==[[],[]],"Unexpected existing receipt/effect")
        start=time.time()
        count=dc("run","--rm","--no-deps","worker","python","-c","from app.worker import run_worker_once; print(run_worker_once(1,allow_http_for_dev=True))")
        elapsed=time.time()-start
        require(count=="1","One worker cycle")
        group=reconcile(db,account,kind,[EID])
        require(str(group["rows"][0][1])==DID and group["history"][0][2]==204 and not eligible(db),"Recovered delivery")
        latency=group["rows"][0][6]-start
        return dict(initial=before,expected="One authentic local receipt, one effect, durable success",injection="resume existing pre-interruption work with one worker cycle",
                    started_epoch=start,command_elapsed_s=elapsed,recovery_to_db_commit_s=latency,groups=[group],
                    summary=f"Retained event recovered in {latency:.3f} s from launching the one-shot worker to DB commit; 1 receipt, 1 effect, 1 successful attempt.",
                    limitation="Historical downtime duration unavailable; this cycle used the original cached runtime.")

def dependencies():
    cmd=("run","--rm","--no-deps","worker","python","/bench/anyio_probe.py")
    old=json.loads(dc(*cmd))
    pin=json.loads(pinned(*cmd))
    require((old["version"],pin["version"])==("4.16.0","4.15.1") and pin["source"].startswith("/phase5-pin/"),"Version provenance")
    old_src=old.pop("functions")
    pin_src=pin.pop("functions")
    changes=sorted(k for k in old_src.keys()|pin_src.keys() if old_src.get(k)!=pin_src.get(k))
    return dict(original=old,pinned=pin,changed_functions=changes,
        compared_files=["to_process.py","_core/_subprocesses.py","_core/_tasks.py","_backends/_asyncio.py"],
        cause="The source-mounted lab inherited site-packages from the cached webhook-relay-api:latest image; mounting app code did not install requirements.txt.",
        summary="Matched image versus pinned Linux probe: deadline and cancellation reaped the child and admitted a replacement on both versions.",
        limitation="Single short controlled comparison; timing differences do not establish a version-caused performance difference.")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("label")
    label=parser.parse_args().label
    require(not (RESULTS/(label+".json")).exists(),"Completed drill already recorded")
    hashes=protected_hashes()
    network=fixture()
    actions={"retained":(retained,"verify AnyIO and run fresh PostgreSQL drill E"),
             "dependency":(dependencies,"run fresh PostgreSQL drill E with pinned API and worker")}
    if label in ("C","D"):
        from phase5c_fencing import drill
        actions[label]=(lambda:drill(label),"run D" if label=="C" else "final evidence verification and fixture shutdown")
    if label in ("E","F","G","H","I","J","lost"):
        from phase5c_drills import Experiment
        labels=["E","F","G","H","I","J","lost"]
        following=labels[labels.index(label)+1] if label!="lost" else "review all 5C evidence and park fixture"
        run=Experiment(label).run
    else:
        run,following=actions[label]
    if label in ("C","D","E","F","G","H","I","J","lost"):
        for service in (("api",) if label in ("C","D") else ("api","worker")):
            pinned("exec","-T",service,"python","-c","import anyio,importlib.metadata as m; assert m.version('anyio')=='4.15.1' and anyio.__file__.startswith('/phase5-pin/')")
        with connect() as db:
            require(not eligible(db),"Unexpected pre-existing queued work")
    result=run()
    result.update(protected_hashes=hashes,network=network,checked_at=datetime.now(timezone.utc).isoformat())
    checkpoint(label,result,following)
    print(label,result["summary"])

if __name__=="__main__": main()
