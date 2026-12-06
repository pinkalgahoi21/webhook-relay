"""One local snapshot/rewind drill. Requires a fresh phase5e project, never the retained database."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import time

import httpx
import psycopg
from cryptography.fernet import Fernet
from common import ROOT, FERNET, SECRET, tenant

OUT=Path(os.environ.get("PHASE5E_OUT",str(ROOT/"benchmarks/results/phase5e")))
OUT.mkdir(parents=True,exist_ok=True)
PROJECT="relayp5e1205"
DC=["docker","compose","-p",PROJECT]
for file in ("compose.yml","compose.phase5c.yml","compose.phase5d.yml","compose.phase5e.yml"):
    DC.extend(["-f",str(ROOT/"benchmarks"/file)])
SOURCE="phase5"
CLONE="phase5e_clone"
TABLES=("accounts","api_keys","endpoints","events","deliveries","delivery_attempts","alembic_version")
OK="http://mock-receiver:8080/ok"
FAIL="http://mock-receiver:8080/503"

def call(args,**kw):
    return subprocess.check_output(args,timeout=90,**kw)
def dc(*args):
    return call([*DC,*args],text=True).strip()
def connect(name):
    assert name in (SOURCE,CLONE)
    return psycopg.connect(dbname=name,host="127.0.0.1",port=55486,user="phase5",password="fixture",autocommit=True)
def appurl(name):
    return "postgresql+psycopg://phase5:fixture@postgres/"+name
def digest(rows):
    values=sorted(json.dumps(r,sort_keys=True,default=str,separators=(",",":")) for r in rows)
    return dict(count=len(rows),sha256=sha256(json.dumps(values,separators=(",",":")).encode()).hexdigest())
def snapshot(db):
    with db.transaction():
        db.execute("set transaction isolation level repeatable read, read only")
        tables={t:digest(db.execute("select row_to_json(x)::text from "+t+" x").fetchall()) for t in TABLES}
        assert set(TABLES)=={r[0] for r in db.execute("select tablename from pg_tables where schemaname='public'")}
        constraints=db.execute("""select c.relname,k.conname,k.contype,k.convalidated,pg_get_constraintdef(k.oid)
             from pg_constraint k join pg_class c on c.oid=k.conrelid join pg_namespace n on n.oid=c.relnamespace
             where n.nspname='public' order by 1,2""").fetchall()
        indexes=db.execute("""select tablename,indexname,indexdef from pg_indexes where schemaname='public' order by 1,2""").fetchall()
        assert all(r[3] for r in constraints)
        assert not db.execute("select 1 from pg_index where indrelid in (select oid from pg_class where relnamespace='public'::regnamespace) and not indisvalid").fetchall()
        assert not db.execute("""select d.id from deliveries d left join endpoints p on d.endpoint_id=p.id
                   left join events e on e.id=d.event_id where p.id is null or e.id is null or e.account_id<>p.account_id""").fetchall()
        assert all(Fernet(FERNET).decrypt(r[0].encode()).decode()==SECRET for r in db.execute("select secret_encrypted from endpoints"))
        return dict(tables=tables,constraints=constraints,indexes=indexes,migration=db.execute("select version_num from alembic_version").fetchone()[0],
                    states=states(db),orphan_or_cross_tenant=0)
def states(db):
    return db.execute("select e.id::text,d.id::text,d.status,d.attempt_count,d.claim_token::text,d.lease_until::text from events e join deliveries d on e.id=d.event_id order by e.id").fetchall()
def cycle(db,name,n):
    assert db.execute("select current_database()").fetchone()[0]==name
    assert set(r[0] for r in db.execute("select url from endpoints"))=={OK,FAIL}
    source="from app.worker import run_worker_once; print('processed=',run_worker_once("+str(n)+",allow_http_for_dev=True))"
    start=time.perf_counter()
    output=dc("run","--rm","--no-deps","-T","-e","DATABASE_URL="+appurl(name),"-e","RETRY_MAX_ATTEMPTS=1","worker","python","-c",source)
    assert "processed= "+str(n) in output,output[-200:]
    return time.perf_counter()-start
def journal():
    code="""import sqlite3,json; d=sqlite3.connect('file:/tmp/receipts.sqlite?mode=ro',uri=True);print(json.dumps([d.execute('select did,eid,verified,applied,action from receipts order by rowid').fetchall(),d.execute('select did,eid from effects order by did').fetchall()]))"""
    return json.loads(dc("exec","-T","mock-receiver","python","-c",code))
def main():
    archive=OUT/"synthetic.dump"
    assert not archive.exists() and not (OUT/"restore.json").exists()
    net=json.loads(call(["docker","network","inspect",PROJECT+"_lab"]))[0]
    assert net["Internal"] and net["Labels"]["com.docker.compose.project"]==PROJECT
    cfg=json.loads(dc("config","--format","json"))
    assert set(cfg["services"]["worker"]["networks"])==set(cfg["services"]["mock-receiver"]["networks"])=={"lab"}
    assert not dc("ps","-q","worker")
    actual=dc("port","postgres","5432")
    assert actual=="127.0.0.1:55486"
    with connect(SOURCE) as db,httpx.Client(base_url="http://127.0.0.1:18527",trust_env=False,timeout=10) as client:
        assert not db.execute("select 1 from accounts").fetchall() and not db.execute("select 1 from pg_database where datname=%s",(CLONE,)).fetchall()
        a,key=tenant(db)
        b,bkey=tenant(db,mode="503")
        db.execute("update endpoints set event_types=array[%s] where account_id=%s",("phase5e.ok",a))
        db.execute("update endpoints set event_types=array[%s] where account_id=%s",("phase5e.fail",b))
        db.execute(
            "insert into endpoints(account_id,url,secret_encrypted,event_types,status) values (%s,%s,%s,array[%s],'disabled')",
            (b,OK,Fernet(FERNET).encrypt(SECRET.encode()).decode(),"phase5e.disabled"),
        )
        def post(k,kind,idx):
            r=client.post("/events",headers={"X-API-Key":k,"Idempotency-Key":idx},json={"type":kind,"payload":{"idx":idx}})
            assert r.status_code==202,r.status_code
            return r.json()["id"]
        post(key,"phase5e.ok","history");post(bkey,"phase5e.fail","history")
        cycle(db,SOURCE,2)
        duplicate=post(key,"phase5e.ok","duplicate");claimed=post(key,"phase5e.ok","lease")
        db.execute("""update deliveries set status='in_flight',attempt_count=1,claim_token=gen_random_uuid(),
                   lease_until=now()-interval '2 seconds',next_attempt_at=now()+interval '1 hour' where event_id=%s""",(claimed,))
        before=snapshot(db)
        assert sorted(r[2] for r in before["states"])==["dead","in_flight","pending","succeeded"]
        info=db.execute("select version(),pg_database_size(current_database())").fetchone()
        pg_dump_ver=dc("exec","-T","postgres","pg_dump","--version")
        pg_restore_ver=dc("exec","-T","postgres","pg_restore","--version")
        dump=["pg_dump","--format=custom","--no-owner","--no-acl","-U","phase5","-d",SOURCE]
        start=time.perf_counter()
        with archive.open("xb") as f:subprocess.run([*DC,"exec","-T","postgres",*dump],stdout=f,timeout=60,check=True)
        dump_s=time.perf_counter()-start
        checksum=sha256(archive.read_bytes()).hexdigest()
        # Simulate progress at the sender and receiver AFTER the snapshot.
        cycle(db,SOURCE,1)
        saved_ids={r[0]:r[1] for r in before["states"]}
        assert db.execute("select status from deliveries where event_id=%s",(duplicate,)).fetchone()==("succeeded",)
        post_snapshot=post(bkey,"phase5e.unsubscribed","later")
        original_after=snapshot(db)
        before_restore_journal=journal()
        assert [saved_ids[duplicate],duplicate] in before_restore_journal[1]
        dc("exec","-T","postgres","createdb","--template=template0","-U","phase5",CLONE)
        restore=["pg_restore","--exit-on-error","--single-transaction","--no-owner","--no-acl","-U","phase5","-d",CLONE]
        total_start=time.perf_counter()
        with archive.open("rb") as f:subprocess.run([*DC,"exec","-T","postgres",*restore],stdin=f,timeout=60,check=True)
        restore_s=time.perf_counter()-total_start
        with connect(CLONE) as clone:
            after=snapshot(clone)
            assert before==after
            assert not clone.execute("select 1 from events where id=%s",(post_snapshot,)).fetchall()
            # Start the normal ASGI application privately against the clone; exercise auth and producer replay.
            cid=dc("run","--rm","-d","--no-deps","-e","DATABASE_URL="+appurl(CLONE),"api","uvicorn","app.main:app","--host","127.0.0.1","--port","8000").splitlines()[-1]
            code="""import httpx,sys,time,json
key=sys.stdin.read()
with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False) as c:
    for i in range(40):
        try:
            h=c.get('/health')
            if h.status_code==200:break
        except httpx.ConnectError:pass
        time.sleep(.25)
    r=c.post('/events',headers={'X-API-Key':key,'Idempotency-Key':'duplicate'},json={'type':'phase5e.ok','payload':{'idx':'duplicate'}})
    print(json.dumps([h.status_code,r.status_code,r.json()['id']]))"""
            try:api=json.loads(call(["docker","exec","-i",cid,"python","-c",code],input=key,text=True))
            finally:call(["docker","stop",cid])
            assert api==[200,200,duplicate]
            cycle_s=cycle(clone,CLONE,2)
            final=states(clone)
            assert all(r[2]=="succeeded" and r[4] is None for r in final if r[0] in (claimed,duplicate))
            assert {r[0]:r[1] for r in final}==saved_ids
            receipts,effects=journal()
            dup_rows=[r for r in receipts if r[1]==duplicate]
            assert [r[3] for r in dup_rows]==[1,0] and all(r[:3]==[saved_ids[duplicate],duplicate,1] for r in dup_rows)
            assert [saved_ids[claimed],claimed] in effects and len(effects)==3 and len(receipts)==5
            assert all(r[2] for r in receipts) and sum(r[3] for r in receipts)==len(effects)
            assert sorted(r[2] for r in final)==["dead","succeeded","succeeded","succeeded"]
            assert original_after==snapshot(db)
            attempts=clone.execute("select delivery_id::text,attempt_no,response_status from delivery_attempts order by delivery_id,attempt_no").fetchall()
            assert len(attempts)==4
        total_recovery_s=time.perf_counter()-total_start
        result=dict(project=PROJECT,isolated_network=net["Name"],postgres=info[0],pg_dump_version=pg_dump_ver,pg_restore_version=pg_restore_ver,
                    source_database_bytes=info[1],dump=dump,restore=restore,
                    archive_sha256=checksum,archive_bytes=archive.stat().st_size,backup_s=dump_s,restore_s=restore_s,total_recovery_s=total_recovery_s,
                    source=before,clone=after,pre_recovery_identical=True,source_unchanged_during_restore=True,
                    clone_api_check=api,post_snapshot_event_absent_from_clone=post_snapshot,duplicate_event=duplicate,reclaimed_event=claimed,
                    receiver_before_restore=before_restore_journal,receiver_after_recovery=dict(receipts=receipts,effects=effects),
                    clone_worker_cycle_s=cycle_s,final=final,attempts=attempts)
        (OUT/"restore.json").write_text(json.dumps(result,indent=2,default=str))
        print("Archive and clone verified:",archive.stat().st_size,"bytes;",round(dump_s,3),round(restore_s,3),round(cycle_s,3),"seconds.")

if __name__=="__main__":main()
