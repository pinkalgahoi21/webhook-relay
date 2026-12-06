"""Representative SQL execution plans on retained fixture; write probes roll back."""
import uuid
from common import connect,dc
from phase5d_resources import OUT,read,write,checkpoint

def main():
    assert not (OUT/"plans.json").exists()
    assert not dc("ps","-q","worker"),"Stop only fixture workers before EXPLAIN"
    raw=read(OUT/"load-raw.json")
    kind=raw["stages"][2]["kind"]
    with connect() as db:
        eid,did,account,ep,key=db.execute("""select e.id,d.id,e.account_id,d.endpoint_id,e.idempotency_key from events e join deliveries d on d.event_id=e.id where e.type=%s limit 1""",(kind,)).fetchone()
        fresh=uuid.uuid4()
        probe=uuid.uuid4().hex
        result={}
        def plan(name,sql,args=()):
            result[name]=dict(sql=sql,plan=db.execute("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "+sql,args).fetchone()[0][0])
        with db.transaction(force_rollback=True):
            db.execute("set local statement_timeout='3s'")
            db.execute("set local lock_timeout='1s'")
            plan("lookup","select * from events where account_id=%s and idempotency_key=%s limit 1",(account,key))
            plan("recipients","select * from endpoints where account_id=%s and status='active'",(account,))
            plan("event_insert","insert into events(id,account_id,type,idempotency_key,payload) values(%s,%s,'phase5d.explain',%s,'{}'::jsonb)",(fresh,account,probe))
            endpoints=db.execute("select id from endpoints where account_id=%s and status='active'",(account,)).fetchall()
            assert len(endpoints)==2
            plan("delivery_insert","insert into deliveries(id,account_id,event_id,endpoint_id,status,attempt_count) values(gen_random_uuid(),%s,%s,%s,'pending',0),(gen_random_uuid(),%s,%s,%s,'pending',0)",(account,fresh,endpoints[0][0],account,fresh,endpoints[1][0]))
            plan("pending","select id from deliveries where status='pending' and next_attempt_at<=clock_timestamp() order by next_attempt_at limit 4")
            plan("claim","""select d.* from deliveries d where ((status='pending' and next_attempt_at<=%s) or (status='in_flight' and lease_until<=%s))
              and exists(select 1 from endpoints ep where ep.id=d.endpoint_id and ep.status='active') order by next_attempt_at limit 4 for update skip locked""",tuple(db.execute("select clock_timestamp(),clock_timestamp()").fetchone()))
            plan("retry_write","update deliveries set status='pending',next_attempt_at=now()+interval '10 seconds',lease_until=null,claim_token=null where event_id=%s",(fresh,))
            plan("history","select * from delivery_attempts where delivery_id=%s order by started_at desc,attempt_no desc",(did,))
            plan("dashboard","select d.status,count(*) from deliveries d join events e on e.id=d.event_id where e.account_id=%s group by d.status",(account,))
        assert not db.execute("select id from events where id=%s",(fresh,)).fetchall()
        tables=db.execute("select relname,n_live_tup,n_dead_tup,pg_total_relation_size(relid) from pg_stat_user_tables order by relname").fetchall()
    write("plans.json",dict(queries=result,tables=tables,synthetic_insert_rolled_back=True))
    checkpoint("SQL plans captured with EXPLAIN ANALYZE/BUFFERS; event insert, fan-out, claim locks and retry update confined to rolled-back transaction with workers stopped. phase5d_sql.py; phase5d/plans.json. Next: interpret alongside measured pg_stat_statements deltas.")
    print({k:round(v["plan"]["Execution Time"],3) for k,v in result.items()})
if __name__=="__main__":main()
