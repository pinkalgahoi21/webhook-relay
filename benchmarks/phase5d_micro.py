"""Linux fixture-only: connection costs and direct subscriber capacity with real v2 commits."""
import asyncio
import hashlib
import json
import os
import socket
from statistics import median
import time
import uuid
import httpx
import psycopg
from app.security.transport import WebhookTransport
from app.services.signature_v2 import signed_headers

async def measure():
    assert os.environ["APP_ENV"]=="development" and os.environ["ALLOW_LOCAL_RECEIVER"]=="true"
    dns="mock-receiver"
    ds=os.environ["DATABASE_URL"].replace("+psycopg","")
    connect_ms=[];query_ms=[];tcp_ms=[];construct_ms=[]
    for _ in range(12):
        t=time.perf_counter()
        with psycopg.connect(ds) as db:
            connect_ms.append((time.perf_counter()-t)*1000)
            t=time.perf_counter()
            db.execute("select 1").fetchone()
            query_ms.append((time.perf_counter()-t)*1000)
        t=time.perf_counter()
        with socket.create_connection((dns,8080),timeout=2):
            tcp_ms.append((time.perf_counter()-t)*1000)
        t=time.perf_counter()
        transport=WebhookTransport(True)
        construct_ms.append((time.perf_counter()-t)*1000)
        await transport.aclose()
    kind="phase5d.capacity."+uuid.uuid4().hex[:12]
    body=b'{"fixture":true}';records=[]
    async with httpx.AsyncClient(trust_env=False,timeout=5) as client:
        slots=asyncio.Semaphore(16)
        async def send():
            async with slots:
                start=time.perf_counter()
                did,eid=str(uuid.uuid4()),str(uuid.uuid4())
                hdr=signed_headers("whsec_phase5_fixture_only",body,did,eid,kind)
                r=await client.post("http://mock-receiver:8080/delay?seconds=0.04",content=body,headers=hdr)
                assert r.status_code==204
                records.append([did,eid,1000*(time.perf_counter()-start)])
        start=time.perf_counter()
        await asyncio.gather(*(send() for _ in range(160)))
        elapsed=time.perf_counter()-start
        rows=(await client.get("http://mock-receiver:8080/records",params={"kind":kind})).json()
    assert len(rows)==len(records)==160 and {(r[0],r[1]) for r in records}=={(r[0],r[1]) for r in rows} and all(r[3] and r[4] for r in rows)
    return dict(db_connect_ms=connect_ms,first_sql_ms=query_ms,dns_tcp_connect_ms=tcp_ms,transport_constructor_ms=construct_ms,
        direct_requests=records,verified_journal=rows,elapsed=elapsed,direct_per_second=160/elapsed,kind=kind)
if __name__=="__main__": print(json.dumps(asyncio.run(measure())))
