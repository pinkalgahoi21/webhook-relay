"""Faults only affect dedicated relayp5 Compose services; generate a fresh tenant per case."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import sys
import time
import uuid
import httpx
from common import API, OUT, connect, tenant, publish, dc, state, records, verify, wait_done, save, pct

def worker(n):
    dc("up","-d","--wait","--scale",f"worker={n}","worker")

def drill(name):
    begin=time.time()
    log={"scenario":name,"start":begin}
    kind="fault."+uuid.uuid4().hex
    def note(action,**details):
        log.setdefault("observations",[]).append(dict(elapsed=time.time()-begin,action=action,**details))
    def stop():
        dc("stop","worker")
    with connect() as c,httpx.Client(timeout=15,trust_env=False) as client:
        if name in ("A","B","H","E"): stop()
        mode={"B":"hold?seconds=8","G":"400"}.get(name,"ok")
        acct,key=tenant(c,mode=mode)
        req=[]
        def post(i):
            r=publish(client,key,kind,i)
            req.append(r)
            return r
        if name=="A":
            post(0)
            code=("from app.db import SessionLocal; from app.services.delivery import claim_deliveries; "
                  "import os; db=SessionLocal(); items=claim_deliveries(db,1,3); print(items[0].id,flush=True); os._exit(0)")
            claimed=dc("run","--rm","--no-deps","worker","python","-c",code)
            note("claim-only process exited",claimed=claimed,rows=state(c,acct),before_http=records(kind))
            assert state(c,acct)[0][2]=="in_flight" and not records(kind)
            worker(1)
        elif name=="B":
            worker(1)
            post(0)
            for _ in range(35):
                if records(kind): break
                time.sleep(.1)
            assert state(c,acct)[0][2]=="in_flight" and len(records(kind))==1
            dc("kill","-s","SIGKILL","worker")
            note("worker killed after subscriber transaction",rows=state(c,acct),receipts=records(kind))
            c.execute("update endpoints set url='http://mock-receiver:8080/ok' where account_id=%s",(acct,))
            worker(1)
        elif name=="E":
            post(0)
            dc("stop","postgres")
            try:
                reply=client.post(API+"/events",headers={"X-API-Key":key,"Idempotency-Key":"during"},json={"type":kind,"payload":{}})
                note("database offline",publish=reply.status_code,health=client.get(API+"/health").status_code)
                assert reply.status_code>=500
            finally:
                dc("up","-d","--wait","postgres")
            c.close()
            with connect() as recovered:
                worker(1)
                rows=wait_done(recovered,acct)
                verify(rows,req,1)
                note("recovered",rows=rows,receipts=records(kind))
            log["seconds"]=time.time()-begin
            save("failure-E.json",log)
            return
        elif name=="F":
            dc("stop","redis")
            try:
                assert post(0)["status"]==202
                reply=client.post(API+"/auth/login",json={"email":"fixture@example.test","password":"wrongpassword123"})
                note("redis offline",login=reply.status_code,publish=req[0]["status"])
                assert reply.status_code==503
            finally:
                dc("up","-d","--wait","redis")
        elif name=="G":
            healthy,hkey=tenant(c)
            good=publish(client,hkey,kind+".healthy",0)
            post(0)
            recover,rkey=tenant(c,mode="outage?until="+str(time.time()+1.3))
            rr=publish(client,rkey,kind+".recover",0)
            goodrows=wait_done(c,healthy)
            rrrows=wait_done(c,recover)
            verify(goodrows,[good],1)
            verify(rrrows,[rr],1)
            note("healthy and temporary outage",healthy=goodrows,recovery=rrrows,receipts=records(kind+".recover"))
        elif name=="H":
            post(0)
            assert state(c,acct)[0][2]=="pending"
            dc("restart","api")
            worker(1)
            note("api restarted with pending row")
        elif name=="I":
            with ThreadPoolExecutor(10) as pool:
                req=list(pool.map(lambda _:publish(client,key,kind,0),range(15)))
            with ThreadPoolExecutor(5) as pool:
                conflicting=list(pool.map(lambda _:publish(client,key,kind,0,body={"data":"different"}),range(5)))
            assert Counter(r["status"] for r in req)=={202:1,200:14}
            assert all(r["status"]==409 for r in conflicting)
            note("concurrent duplicate and conflicting requests",matching=req,conflicts=conflicting)
        elif name=="J":
            quiet,qkey=tenant(c)
            with ThreadPoolExecutor(12) as pool:
                backlog=[pool.submit(publish,client,key,kind,i) for i in range(110)]
                time.sleep(.25)
                quietreq=publish(client,qkey,kind+".quiet",0)
                req=[f.result() for f in backlog]
            qr=wait_done(c,quiet)
            verify(qr,[quietreq],1)
            note("quiet tenant",rows=qr,e2e_ms=(qr[0][6]-qr[0][9])*1000,receipts=records(kind+".quiet"))
        elif name=="lost":
            c.execute("update endpoints set url='http://mock-receiver:8080/lost' where account_id=%s",(acct,))
            post(0)
        rows=wait_done(c,acct)
        verify(rows,req,1)
        received=records(kind)
        success=sum(r[2]=="succeeded" for r in rows)
        assert sum(r[4] for r in received)==success
        assert len({r[0] for r in received if r[4]})==success
        if name in ("B","lost"): assert len(received)==2 and success==1
        if name=="G": assert all(r[2]=="dead" for r in rows)
        log.update(seconds=time.time()-begin,account=str(acct),responses=dict(Counter(r["status"] for r in req)),
           rows=rows,receipts=received,duplicates=len(received)-len({r[0] for r in received}),commits=success,
           e2e_ms=pct([(r[6]-r[9])*1000 for r in rows]),lost_accepted=0)
        save("failure-"+name+".json",log)
        print(name,round(log["seconds"],2),flush=True)

if __name__=="__main__":
    for scenario in sys.argv[1:] or ["A","B","E","F","G","H","I","J","lost"]:
        drill(scenario)
