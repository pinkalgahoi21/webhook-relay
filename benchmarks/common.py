"""Host driver for the isolated fixture, with fixed loopback database and API targets."""
import json
import os
from pathlib import Path
import subprocess
import time
import math
import uuid
import psycopg
import httpx
from cryptography.fernet import Fernet
import hashlib

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "benchmarks/results"
OUT.mkdir(exist_ok=True)
PROJECT = os.environ.get("PHASE5_PROJECT","relayp5dec04")
if not PROJECT.startswith("relayp5") or not PROJECT.isalnum():
    raise ValueError("Use a dedicated relayp5 project name")
DC = ["docker","compose","--project-name",PROJECT,"--file",str(ROOT/"benchmarks/compose.yml")]
DSN = "postgresql://phase5:fixture@127.0.0.1:55485/phase5?connect_timeout=3"
API = "http://127.0.0.1:18525"
FERNET = b"k4jX9jY7q8L9o1P2r3S4t5U6v7W8x9Y0z1A2b3C4d5E="
SECRET = "whsec_phase5_fixture_only"

def dc(*args):
    return subprocess.check_output([*DC,*args],text=True,timeout=150).strip()

def save(name,data):
    (OUT/name).write_text(json.dumps(data,indent=2,default=str),encoding="utf8")

def pct(values):
    vals = sorted(values)
    return [round(vals[max(0, math.ceil(len(vals)*p)-1)],3) for p in (.5,.95,.99)] if vals else []

def connect():
    return psycopg.connect(DSN,autocommit=True)

def tenant(conn, fanout=1, mode="ok"):
    account=uuid.uuid4()
    key="whr_"+uuid.uuid4().hex
    with conn.transaction():
        conn.execute("insert into accounts (id,email,password_hash) values (%s,%s,'fixture-disabled-login')",(account,f"{account}@example.test"))
        conn.execute("insert into api_keys(account_id,name,key_hash,prefix) values (%s,'phase5',%s,%s)",(account,hashlib.sha256(key.encode()).hexdigest(),key[:12]))
        for _ in range(fanout):
            conn.execute("insert into endpoints(account_id,url,secret_encrypted,event_types,status) values (%s,%s,%s,'{}','active')",(account,"http://mock-receiver:8080/"+mode,Fernet(FERNET).encrypt(SECRET.encode()).decode()))
    return account,key

def publish(client,key,kind,sequence,size=1024,body=None):
    payload = body if body is not None else {"data":"x"*(size-11)}
    start=time.time()
    response=client.post(API+"/events",headers={"X-API-Key":key,"Idempotency-Key":str(sequence)},json={"type":kind,"payload":payload})
    return dict(start=start,end=time.time(),status=response.status_code,id=response.json().get("id") if response.status_code in (200,202) else None)

def records(kind):
    code="import httpx;print(httpx.get('http://mock-receiver:8080/records',params={'kind':"+repr(kind)+"},trust_env=False).text)"
    return json.loads(dc("exec","-T","api","python","-c",code))

def state(c,account):
    return c.execute("""select e.id,d.id,d.status,d.attempt_count,ep.account_id=e.account_id,
        extract(epoch from e.created_at)::float8,extract(epoch from pg_xact_commit_timestamp(d.xmin))::float8,
        (select count(*) from delivery_attempts a where a.delivery_id=d.id),d.endpoint_id,
        extract(epoch from pg_xact_commit_timestamp(e.xmin))::float8
        from events e left join deliveries d on d.event_id=e.id left join endpoints ep on ep.id=d.endpoint_id
        where e.account_id=%s""",(account,)).fetchall()

def verify(rows,requests,fanout):
    expected={r['id'] for r in requests if r['status']==202}
    assert expected=={str(r[0]) for r in rows}
    assert all(r[4] for r in rows) and len(rows)==len(expected)*fanout
    assert len({(r[0],r[8]) for r in rows})==len(rows)

def wait_done(c,account,seconds=120):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        rows=state(c,account)
        if rows and all(r[2] in ('succeeded','dead') for r in rows): return rows
        time.sleep(.12)
    raise TimeoutError(f"Drain deadline for fixture {account}")
