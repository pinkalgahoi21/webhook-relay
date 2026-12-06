"""Supplement prior SQL race tests with real v2 HTTP receipts and transactional effects."""
from concurrent.futures import ThreadPoolExecutor
import time
import uuid
import httpx
from common import API, connect, dc, publish, state, tenant
from phase5c import journal, pinned, reconcile, require
from phase5c_drills import wait_for

def cycle(send_s,attempts=5):
    code="from app.worker import run_worker_once; print(run_worker_once(1,lease_seconds=90,allow_http_for_dev=True))"
    output=pinned("run","--rm","--no-deps","-e",f"WORKER_DELIVERY_TIMEOUT={send_s}","-e","WORKER_PERSIST_TIMEOUT=12",
                  "-e",f"RETRY_MAX_ATTEMPTS={attempts}","worker","python","-c",code)
    require(output=="1","Expected a single claimed row")

def row(db,did):
    return db.execute("""select status,attempt_count,claim_token::text,lease_until,
        extract(epoch from pg_xact_commit_timestamp(xmin))::float8 from deliveries where id=%s""",(did,)).fetchone()

def drill(name):
    dc("stop","worker")
    mode="phase5c-first-delay" if name=="C" else "phase5c-race"
    kind="phase5c."+name+"."+uuid.uuid4().hex
    notes=[]
    flag="from pathlib import Path; p=Path('/tmp/phase5c-hold'); "
    with connect() as db,httpx.Client(timeout=30,trust_env=False) as client,ThreadPoolExecutor(2) as pool:
        account,key=tenant(db,mode=mode)
        offered=publish(client,key,kind,0)
        require(offered["status"]==202,"Event not accepted")
        eid=offered["id"]
        did=state(db,account)[0][1]
        notes.append(dict(stage="accepted",row=row(db,did),offer=offered))
        if name=="D":
            token=dc("exec","-T","api","python","-c",f"from app.security.jwt import create_access_token; print(create_access_token('{account}'))")
            dc("exec","-T","mock-receiver","python","-c",flag+"p.touch(exist_ok=False)")
        try:
            first=pool.submit(cycle,6 if name=="C" else 45)
            wait_for(lambda:journal(kind)[1])
            original=row(db,did)
            require(original[0]=="in_flight" and original[2],"Owned claim")
            origin=time.time()
            db.execute("update deliveries set lease_until=clock_timestamp()-interval '1 second' where id=%s",(did,))
            notes.append(dict(stage="subscriber already committed; force old DB lease past expiry",original=original,expired=row(db,did)))
            if name=="C":
                first.result(timeout=25)
                stale=row(db,did)
                notes.append(dict(stage="old deadline returned",row=stale,elapsed_since_expiry=time.time()-origin))
                require(stale[:3]==original[:3],"Late timeout overwrote expired claim")
                cycle(10)
            else:
                cycle(12,attempts=1)
                dead=row(db,did)
                require(dead[0]=="dead" and dead[1]==2,"Replacement claim did not exhaust")
                with db.transaction():
                    db.execute("select id from deliveries where id=%s for update",(did,))
                    replay=pool.submit(client.post,API+f"/deliveries/{did}/replay",headers={"Authorization":"Bearer "+token})
                    dc("exec","-T","mock-receiver","python","-c",flag+"p.unlink()")
                    def blocked():
                        db.execute("select pg_stat_clear_snapshot()")
                        rows=db.execute("""select pid,left(query,350) from pg_stat_activity where datname=current_database()
                            and wait_event_type='Lock' and query ilike '%deliveries%' and pid<>pg_backend_pid()""").fetchall()
                        return rows if len(rows)>=2 else None
                    waiters=wait_for(blocked,8)
                reply=replay.result(timeout=12)
                first.result(timeout=15)
                after=row(db,did)
                require(reply.status_code==200 and str(reply.json()["id"])==str(did) and after[:3]==("pending",0,None),"Replay lost ownership race")
                notes.append(dict(stage="forced overlapping SQL waiters; released row lock",waiters=waiters,dead=dead,replayed=after))
                cycle(10)
        finally:
            if name=="D": dc("exec","-T","mock-receiver","python","-c",flag+"p.unlink(missing_ok=True)")
        g=reconcile(db,account,kind,[eid],replayed=name=="D")
        statuses=[h[2] for h in g["history"]]
        require(statuses==([None,204] if name=="C" else [204,503,204]),"Attempt history by original start time")
        if name=="C": require("timeout" in g["history"][0][-1].lower(),"Deadline evidence missing")
        seconds=g["rows"][0][6]-origin
        return dict(initial_conditions=notes[0],expected="Late results cannot update current ownership; one durable inbox effect",
                    injection="Accelerated DB lease expiry after actual receiver commit" + ("; delayed first headers past the 6 s send budget" if name=="C" else "; held both replay and stale completion at a shared SQL row lock"),
                    observations=notes,groups=[g],recovery_s=seconds,anyio_api_worker="4.15.1",
                    summary=f"1 accepted and recovered, {g['subscriber_receipts']} verified HTTP receipts, 1 committed operation; {seconds:.3f} s from forced expiry to final commit.",
                    limitation="Fault injection accelerated the lease; measured interval includes one-shot container starts.")
