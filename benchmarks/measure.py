"""Bounded HTTP ingestion and full worker runs. Invoke from the host virtual environment."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import argparse
import threading
import json
import time
import uuid
import httpx
from common import connect, tenant, publish, verify, records, dc, state, pct, save, OUT

class Sampler:
    def __init__(self,account):
        self.account=account
        self.rows=[]
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self.sample)
    def sample(self):
        with connect() as c:
            while not self.stop.is_set():
                count,locked=c.execute("select count(*),count(*) filter(where wait_event_type='Lock') from pg_stat_activity where datname=current_database()").fetchone()
                pending,inflight=c.execute("""select count(*) filter(where d.status='pending'),count(*) filter(where d.status='in_flight')
                from deliveries d join events e on e.id=d.event_id where e.account_id=%s""",(self.account,)).fetchone()
                self.rows.append([time.time(),count,locked,pending,inflight])
                self.stop.wait(.25)

def case(c,client,category,concurrency,size,fanout,n,workers=0,rate=0,mode="delay",repeat=0):
    account,key=tenant(c,fanout,mode)
    kind="p5."+uuid.uuid4().hex
    sampler=Sampler(account)
    sampler.thread.start()
    try:
        with ThreadPoolExecutor(concurrency) as pool:
            start=time.time()
            def post(i):
                if rate: time.sleep(max(0,start+i/rate-time.time()))
                return publish(client,key,kind,i,size)
            req=list(pool.map(post,range(n)))
        ingress_end=max(r["end"] for r in req)
        accepted=[r for r in req if r["status"]==202]
        rows=state(c,account)
        verify(rows,req,fanout)
        if workers:
            while any(r[2] in ("pending","in_flight") for r in rows):
                if time.time()-ingress_end>120: raise TimeoutError(kind)
                time.sleep(.1)
                rows=state(c,account)
        else:
            c.execute("update endpoints set status='disabled' where account_id=%s",(account,))
    finally:
        sampler.stop.set()
        sampler.thread.join()
    receipts=records(kind) if workers else []
    by_did={r[0]:r for r in receipts}
    verify(rows,req,fanout)
    states=Counter(r[2] for r in rows)
    attempts=sum(r[7] for r in rows)
    start=min(r["start"] for r in req)
    elapsed=ingress_end-start
    end=max([ingress_end]+[r[6] for r in rows if workers])
    duration=end-start
    httpdur=c.execute("""select a.duration_ms from delivery_attempts a join deliveries d on d.id=a.delivery_id join events e on e.id=d.event_id where e.account_id=%s""",(account,)).fetchall()
    result=dict(category=category,workers=workers,concurrency=concurrency,size=size,fanout=fanout,offered_n=n,rate=rate,repeat=repeat,
        kind=kind,tenant=str(account),start=start,end=end,ingestion_seconds=elapsed,seconds=duration,
        statuses=dict(Counter(r["status"] for r in req)),states=dict(states),accepted=len(accepted),
        offered_s=n/elapsed,accepted_s=len(accepted)/elapsed,created_deliveries_s=len(rows)/elapsed,
        ingest_ms=pct([(r["end"]-r["start"])*1000 for r in accepted]),
        event_transaction_ms=pct([(r[9]-r[5])*1000 for r in {r[0]:r for r in rows}.values()]),
        attempts=attempts,requests=len(receipts),unique_received=len(by_did),commits=sum(r[4] for r in receipts),
        duplicate_requests=len(receipts)-len(by_did),dispatch_ms=pct([r[0] for r in httpdur]),
        connections=max(r[1] for r in sampler.rows),lock_waiters=max(r[2] for r in sampler.rows),
        peak_pending=max(r[3] for r in sampler.rows),samples=sampler.rows,ingress=req,receipt_rows=receipts,
        delivery_rows=[[str(v) if isinstance(v,uuid.UUID) else v for v in r] for r in rows])
    if workers:
        assert states=={"succeeded":len(rows)} and len(receipts)==attempts==len(rows)
        assert all(r[3] and r[4] for r in receipts)
        assert {(r[0],r[1]) for r in receipts}=={(str(r[1]),str(r[0])) for r in rows}
        result.update(delivery_s=len(rows)/duration,attempt_s=attempts/duration,drain_s=max(0,end-ingress_end),
            e2e_ms=pct([(r[6]-r[9])*1000 for r in rows]),
            queue_to_arrival_ms=pct([(by_did[str(r[1])][2]-r[9])*1000 for r in rows]),
            post_ack_ms=pct([(r[6]-by_did[str(r[1])][6])*1000 for r in rows]),
            subscriber_ack_ms=pct([(by_did[str(r[1])][6]-r[9])*1000 for r in rows]))
    save(f"{category}-{kind}.json",result)
    print(category,workers,concurrency,size,fanout,repeat,round(result.get("delivery_s",result["accepted_s"]),2),flush=True)
    return result

def monitor_output(workers):
    output=[]
    for index in range(1,workers+1):
        raw=dc("exec","-T","--index",str(index),"worker","cat","/tmp/phase5-process.jsonl")
        output.append([json.loads(l) for l in raw.splitlines() if l])
    return output

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("stage",choices=["ingest","scale","rates"])
    args=parser.parse_args()
    with connect() as c,httpx.Client(timeout=20,trust_env=False) as client:
        if args.stage=="ingest":
            if dc("ps","-q","worker"): raise RuntimeError("Run ingestion with workers stopped")
            for concurrency,size,fanout in [(v,1024,1) for v in (1,5,10,25,50)]+[(10,s,1) for s in (10240,102400,262144,524200)]+[(10,1024,f) for f in (5,10,25)]:
                for repeat in range(3 if size==1024 and fanout==1 else 1):
                    case(c,client,"ingest",concurrency,size,fanout,60,repeat=repeat)
        elif args.stage=="scale":
            for workers in (1,2,4,8):
                dc("up","-d","--wait","--scale",f"worker={workers}","worker")
                case(c,client,"warm",5,1024,2,20,workers)
                start=time.time()
                for repeat in range(3):
                    case(c,client,"scale",10,1024,3,80,workers,repeat=repeat)
                samples=monitor_output(workers)
                save(f"process-{workers}.json",[[v for v in rows if v[0]>=start-.3] for rows in samples])
        else:
            dc("up","-d","--wait","--scale","worker=2","worker")
            for rate in (3,15,50,0,3):
                case(c,client,"rate",10,1024,2,45,2,rate=rate)
if __name__=="__main__": main()
