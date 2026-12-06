"""Read-only plans; backup to temporary gzip; restore to a NEW database on the lab server."""
import gzip
import hashlib
import json
import subprocess
import tempfile
import time
import uuid
import httpx
import psycopg
from common import connect, tenant, publish, verify, state, save, dc, DC, DSN
TABLES=["accounts","api_keys","endpoints","events","deliveries","delivery_attempts","alembic_version"]

def snapshot(c):
    return {t:c.execute(f"select count(*),md5(coalesce(string_agg(md5(row_to_json(x)::text),'' order by md5(row_to_json(x)::text)),'')) from {t} x").fetchone() for t in TABLES}

def main():
    with connect() as c:
        if dc("ps","--status","running","-q","worker"):
            raise RuntimeError("Stop the isolated workers for a consistent restore fixture")
        acct,key=tenant(c)
        with httpx.Client(trust_env=False) as client:
            request=publish(client,key,"backup."+uuid.uuid4().hex,0)
        rows=state(c,acct)
        verify(rows,[request],1)
        assert rows[0][2]=="pending"
        before=snapshot(c)
        account=str(acct)
        did=str(rows[0][1])
        queries={
          "claim":"""SELECT d.id FROM deliveries d WHERE ((status='pending' and next_attempt_at<=now()) or (status='in_flight' and lease_until<=now())) and exists(select 1 from endpoints ep where ep.id=d.endpoint_id and ep.status='active') order by next_attempt_at limit 4 for update skip locked""",
          "idempotency":"select * from events where account_id=%s and idempotency_key='0'",
          "fanout":"select * from endpoints where account_id=%s and status='active'",
          "history":"select * from delivery_attempts where delivery_id=%s order by started_at desc",
          "dashboard":"select status,count(*) from deliveries d join events e on d.event_id=e.id where e.account_id=%s group by status",
          "due":"select id from deliveries where status='pending' and next_attempt_at<=now() order by next_attempt_at limit 4"}
        plans={}
        for name,query in queries.items():
            arg=(did if name=="history" else account,)
            plans[name]=c.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,arg if "%s" in query else ()).fetchone()[0]
        plans["statements"]=c.execute("""select left(query,260),calls,total_exec_time,rows from pg_stat_statements where dbid=(select oid from pg_database where datname=current_database()) order by total_exec_time desc limit 40""").fetchall()
        plans["tables"]=c.execute("select relname,n_live_tup,pg_total_relation_size(relid) from pg_stat_user_tables").fetchall()
        plans["database"]=c.execute("select xact_commit,xact_rollback,deadlocks,blks_hit,blks_read from pg_stat_database where datname=current_database()").fetchone()
        save("postgres-plans.json",plans)
        restored="phase5_restore_"+uuid.uuid4().hex[:8]
        started=time.monotonic()
        with tempfile.TemporaryFile() as tmp:
            with gzip.GzipFile(fileobj=tmp,mode="wb") as out:
                dump=subprocess.Popen([*DC,"exec","-T","postgres","pg_dump","-U","phase5","-d","phase5","--clean","--if-exists"],stdout=subprocess.PIPE)
                import shutil
                shutil.copyfileobj(dump.stdout,out)
                assert dump.wait(timeout=60)==0
            size=tmp.tell()
            backup_s=time.monotonic()-started
            dc("exec","-T","postgres","createdb","-U","phase5",restored)
            started=time.monotonic()
            tmp.seek(0)
            with gzip.GzipFile(fileobj=tmp) as stream:
                p=subprocess.Popen([*DC,"exec","-T","postgres","psql","-X","-v","ON_ERROR_STOP=1","-U","phase5","-d",restored],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL)
                shutil.copyfileobj(stream,p.stdin)
                p.stdin.close()
                assert p.wait(timeout=75)==0
            restore_s=time.monotonic()-started
        with psycopg.connect(DSN.replace("/phase5?","/"+restored+"?"),autocommit=True) as clone:
            after=snapshot(clone)
            assert before==after
            orphans=clone.execute("""select count(*) from deliveries d left join events e on e.id=d.event_id left join endpoints ep on ep.id=d.endpoint_id where e.id is null or ep.id is null or e.account_id<>ep.account_id""").fetchone()[0]
            assert orphans==0
            eligible=clone.execute("""select d.id, ep.url from deliveries d join endpoints ep on ep.id=d.endpoint_id where d.status in ('pending','in_flight') and ep.status='active'""").fetchall()
            assert eligible==[(rows[0][1],"http://mock-receiver:8080/ok")]
            url="postgresql+psycopg://phase5:fixture@postgres/"+restored
            code=("from app.main import app;from fastapi.testclient import TestClient;from app.worker import run_worker_once;"
                  "print(TestClient(app).get('/health').status_code,run_worker_once(1,allow_http_for_dev=True))")
            probe=dc("run","--rm","--no-deps","-e","DATABASE_URL="+url,"worker","python","-c",code)
            assert "200 1" in probe and state(clone,acct)[0][2]=="succeeded"
        save("backup-restore.json",dict(source=before,restored=after,orphans=orphans,backup_s=backup_s,restore_s=restore_s,compressed_bytes=size,restore_database=restored,recovered_id=did,startup=probe))
if __name__=="__main__": main()
