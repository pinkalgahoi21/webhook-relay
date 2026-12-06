"""Isolated PostgreSQL/Redis, subscriber, restart, deduplication and fairness probes."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
import subprocess
import time
import uuid
import httpx
from common import API, connect, dc, publish, state, tenant, wait_done
from phase5c import RESULTS, eligible, pinned, reconcile, require


def start_worker():
    pinned("up","--no-build","--pull","never","-d","--wait","--scale","worker=1","worker")

def fresh_http(method,path,**kwargs):
    # A previous 500 may close the keep-alive socket; use independent connections.
    with httpx.Client(trust_env=False,timeout=12) as client:
        try:
            response=client.request(method,API+path,**kwargs)
            return dict(status=response.status_code,body=response.json() if path=="/health" else None)
        except httpx.TransportError as exc:
            return dict(status=None,transport=type(exc).__name__)

def wait_for(check,timeout=30):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        result=check()
        if result: return result
        time.sleep(.1)
    raise TimeoutError("Fixture did not reach expected state")

class Experiment:
    def __init__(self, label):
        self.label=label
        self.start=time.time()
        self.kind="phase5c."+label+"."+uuid.uuid4().hex
        self.subjects=[]
        self.notes=[]
        self.origin=self.start
        self.statuses={}
    def add(self,db,suffix="",mode="ok",dead=0):
        account,key=tenant(db,mode=mode)
        item=dict(account=account,key=key,kind=self.kind+suffix,requests=[],dead=dead)
        self.subjects.append(item)
        return item
    def post(self,client,item,seq):
        result=publish(client,item["key"],item["kind"],seq)
        item["requests"].append(result)
        return result
    def note(self,stage,**fields):
        self.notes.append(dict(stage=stage,epoch=time.time(),**fields))
        with (RESULTS/(self.kind+".jsonl")).open("a",encoding="utf8") as f:
            f.write(json.dumps(self.notes[-1],default=str)+"\n")

    def E(self,db,client):
        """DB down after acceptance; worker also polls while the DB is unavailable."""
        dc("stop","worker")
        item=self.add(db)
        self.post(client,item,0)
        self.note("accepted, worker stopped",rows=state(db,item["account"]))
        require(state(db,item["account"])[0][2]=="pending","Pre-outage state")
        wid=dc("ps","-a","-q","worker")
        dc("stop","postgres")
        try:
            subprocess.run(["docker","start",wid],check=True,capture_output=True)
            health=fresh_http("GET","/health")
            attempt=fresh_http("POST","/events",headers={"X-API-Key":item["key"],"Idempotency-Key":"offline"},
                               json={"type":item["kind"],"payload":{"offline":True}})
            self.note("DB offline",health=health,offer=attempt)
            require(health["status"]==503 and (attempt["status"] is None or attempt["status"]>=500),"DB outage behavior")
            self.note("worker polling failure",log=dc("logs","--no-color","--since","15s","--tail","8","worker"))
        finally:
            self.origin=time.time()
            dc("start","postgres")
        wait_for(lambda:fresh_http("GET","/health")["status"]==200)
        self.note("DB and API recovered",elapsed_s=time.time()-self.origin)
        return "One durable event queued, PostgreSQL stopped and restarted during worker polling","Offline publish cannot add a durable event; queued work recovers","Recovery measured from requesting database start; local single-node interruption."

    def F(self,db,client):
        item=self.add(db)
        dc("stop","redis")
        try:
            login={"email":"phase5c-user@example.com","password":"fixture-password-only"}
            health=fresh_http("GET","/health")
            result=self.post(client,item,0)
            auth=fresh_http("POST","/auth/login",json=login)
            otp=fresh_http("POST","/auth/request-otp",json=login)
            wait_done(db,item["account"])
            self.note("Redis offline",health=health,publish=result,login=auth,otp=otp)
            require(health["body"]["redis"]=="degraded" and result["status"]==202 and
                    auth["status"]==otp["status"]==503,"Redis outage behavior")
        finally:
            self.origin=time.time()
            dc("start","redis")
        wait_for(lambda:(fresh_http("GET","/health").get("body") or {}).get("redis")=="ok")
        auth=fresh_http("POST","/auth/login",json=login)
        self.note("Redis online",login=auth,readiness_elapsed_s=time.time()-self.origin)
        require(auth["status"]==401,"Auth quota service recovered")
        self.post(client,item,1)
        return "Stopped Redis while API and worker were running","Ingestion and delivery continue; login and OTP reject while quotas unavailable","One API and worker; post-recovery login used deliberately invalid credentials."

    def G(self,db,client):
        broken=self.add(db,".permanent","400",1)
        temp=self.add(db,".temporary","phase5c-outage")
        good=self.add(db,".healthy")
        flag="from pathlib import Path; p=Path('/tmp/phase5c-outage'); "
        dc("exec","-T","mock-receiver","python","-c",flag+"p.touch(exist_ok=False)")
        try:
            for s in (temp,good,broken): self.post(client,s,0)
            def retries():
                return db.execute("""select d.attempt_count,d.status,d.next_attempt_at,d.last_error from deliveries d join events e on e.id=d.event_id
                    where e.account_id=%s and d.status='pending' and d.attempt_count>=2""",(temp["account"],)).fetchone()
            observed=wait_for(retries)
            self.note("two failures and persisted retry schedule",temporary=observed,healthy=state(db,good["account"]))
        finally:
            self.origin=time.time()
            dc("exec","-T","mock-receiver","python","-c",flag+"p.unlink()")
        return "Held one endpoint in 503 mode, another at 400, and a third healthy; restored the 503 endpoint in place","Temporary endpoint retries to success, persistent 400 exhausts; healthy delivery succeeds","Local synthetic statuses with accelerated jitter; no real third-party downtime."

    def H(self,db,client):
        dc("stop","worker")
        item=self.add(db)
        self.post(client,item,0)
        require(state(db,item["account"])[0][2]=="pending","Pending across restart")
        dc("stop","api")
        self.note("API and worker both stopped, DB still online",rows=state(db,item["account"]))
        self.origin=time.time()
        start_worker()
        return "Stopped worker, accepted an event, stopped API, then started both","Retain the pending row and resume dispatch","PostgreSQL and Redis stayed online."

    def I(self,db,client):
        item=self.add(db)
        with ThreadPoolExecutor(10) as pool:
            same=list(pool.map(lambda _:publish(client,item["key"],item["kind"],0),range(15)))
            def race(i): return publish(client,item["key"],item["kind"],1,body={"side":i%2})
            conflicts=list(pool.map(race,range(12)))
        require(Counter(r["status"] for r in same)=={200:14,202:1},"Identical producer race")
        require(Counter(r["status"] for r in conflicts)=={200:5,202:1,409:6},"Conflicting producer race")
        for group in (same,conflicts):
            require(len({r["id"] for r in group if r["status"] in (200,202)})==1,"Winner identity")
        item["requests"]+=same+conflicts
        self.note("concurrent producers",same=same,conflict=conflicts)
        self.origin=min(r["start"] for r in same)
        return "Concurrent matching publishes then a concurrent race with two payloads on a fresh key","One event and one effect per distinct key","Completion interval starts at first publish; this is contention, not service downtime."

    def J(self,db,client):
        baseline=self.add(db,".baseline")
        noisy=self.add(db,".noisy",mode="delay?seconds=0.035")
        quiet=self.add(db,".quiet")
        self.post(client,baseline,0)
        wait_done(db,baseline["account"])
        with ThreadPoolExecutor(12) as pool:
            def send(i): return publish(client,noisy["key"],noisy["kind"],i)
            jobs=[pool.submit(send,i) for i in range(110)]
            wait_for(lambda:db.execute("""select count(*) from deliveries d join events e on e.id=d.event_id where e.account_id=%s and d.status='pending'""",(noisy["account"],)).fetchone()[0]>=5)
            self.note("noisy queue when quiet tenant submits",states=dict(Counter(r[2] for r in state(db,noisy["account"]))))
            for i in range(3): self.post(client,quiet,i)
            noisy["requests"]=[f.result() for f in jobs]
        require(all(r["status"] in (202,429) for r in noisy["requests"]) and all(r["status"]==202 for r in quiet["requests"]),"Mixed traffic")
        self.origin=max(r["end"] for r in noisy["requests"])
        return "110 offers from one key while another tenant publishes three events into a nonempty shared queue","Tenant ownership is preserved and quiet events eventually complete","One bounded interference sample; completion after last noisy offer measures drain, not a fairness guarantee."

    def lost(self,db,client):
        item=self.add(db,mode="lost")
        self.origin=time.time()
        self.post(client,item,0)
        return "Simulator committed first request then aborted the socket before ACK","Two authentic receipts, one effect, final persisted success","Transport-loss drill, distinct from previously verified worker termination."

    def run(self):
        with connect() as db,httpx.Client(timeout=15,trust_env=False) as client:
            require(not eligible(db),"Another fixture job is eligible")
            self.note("quiescent queue",active_pending_or_inflight=0)
            injection,expected,limit=getattr(self,self.label)(db,client)
        groups=[]
        with connect() as db:
            for s in self.subjects:
                wait_done(db,s["account"])
                ids=[r["id"] for r in s["requests"] if r["status"]==202]
                require(len(ids)>0 and len(set(ids))==len(ids),"Expected confirmed new events")
                group=reconcile(db,s["account"],s["kind"],ids,s["dead"])
                group["producer_statuses"]=dict(Counter(r["status"] for r in s["requests"]))
                group["producer_responses"]=s["requests"]
                group["event_to_commit_ms"]=[(r[6]-r[9])*1000 for r in group["rows"]]
                groups.append(group)
            require(not eligible(db),"Stuck eligible work")
        if self.label=="lost": require(groups[0]["attempts"]==2 and groups[0]["business_commits"]==1,"Lost ACK")
        if self.label=="G":
            require(groups[0]["attempts"]==5 and groups[1]["history"][0][2]==503 and groups[1]["history"][-1][2]==204,"Outage attempts")
        end=max(r[6] for g in groups for r in g["rows"])
        duration=end-self.origin
        require(duration>=0,"Unexpected recovery clock")
        totals={k:sum(g[k] for g in groups) for k in ("accepted","expected_deliveries","actual_deliveries","succeeded","pending","terminal_failures","attempts","retries","subscriber_receipts","unique_received","duplicate_http","business_commits","duplicate_business_operations","invalid_final_states")}
        return dict(injection=injection,expected=expected,initial_conditions=self.notes[0],observations=self.notes,
                    groups=groups,totals=totals,started_epoch=self.start,recovery_origin_epoch=self.origin,
                    last_durable_commit_epoch=end,recovery_s=duration,limitation=limit,
                    anyio_api_worker="4.15.1",summary=f"{totals['accepted']} accepted, {totals['succeeded']} succeeded, {totals['terminal_failures']} dead, {totals['subscriber_receipts']} receipts, {totals['business_commits']} distinct committed effects; completion interval {duration:.3f} s.")
