"""Private HTTP/1.1 fixture. One request per socket, bounded bodies, SQLite WAL journal."""
import asyncio
import json
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from app.services.signature_v2 import verify_v2

KEY = "whsec_phase5_fixture_only"
DB = "/tmp/receipts.sqlite"


async def handle(reader, writer):
    db = handle.db
    try:
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        first, *lines = header[:-4].split(b"\r\n")
        method, target, _ = first.decode("ascii").split()
        uri = urlsplit(target)
        if method == "GET":
            if uri.path == "/health":
                payload = b"ok"
            elif uri.path == "/records":
                kind = parse_qs(uri.query)["kind"][0]
                rows = db.execute("SELECT did,eid,arrived,verified,applied,action,responding FROM receipts WHERE kind=? ORDER BY rowid",(kind,)).fetchall()
                payload = json.dumps(rows).encode()
            else:
                return
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()+payload)
            await writer.drain()
            return
        headers = [(k, v.lstrip(b" ")) for k,v in (line.split(b":",1) for line in lines)]
        fields = {k.lower():v for k,v in headers}
        size = int(fields.get(b"content-length",b"0"))
        if not 0 <= size <= 524288:
            return
        body = await asyncio.wait_for(reader.readexactly(size), 5)
        arrived = time.time()
        msg = verify_v2(KEY, body, headers)
        mode = uri.path.strip("/") or "ok"
        options = parse_qs(uri.query)
        did, eid, kind = (msg.delivery_id, msg.event_id, msg.event_type) if msg else ("","","invalid")
        attempt = 1 + db.execute("SELECT count(*) FROM receipts WHERE did=?",(did,)).fetchone()[0]
        status = 204 if msg else 401
        if msg:
            if mode in ("400","429","503"): status = int(mode)
            if mode == "intermittent" and attempt % 2: status = 503
            if mode == "outage" and time.time() < float(options["until"][0]): status = 503
            if mode == "phase5c-outage" and Path("/tmp/phase5c-outage").exists(): status = 503
            if mode == "phase5c-race" and attempt == 2: status = 503
        apply = status == 204 and mode != "disconnect"
        with db:
            inserted = apply and db.execute("INSERT OR IGNORE INTO effects VALUES (?,?)",(did,eid)).rowcount
            receipt = db.execute("INSERT INTO receipts(kind,did,eid,arrived,verified,applied,action) VALUES (?,?,?,?,?,?,?)",(kind,did,eid,arrived,int(bool(msg)),int(inserted),mode)).lastrowid
        if msg and (mode == "disconnect" or mode == "lost" and attempt == 1):
            writer.transport.abort()
            return
        if mode in ("delay","hold"):
            await asyncio.sleep(min(30,float(options.get("seconds",["0.04"])[0])))
        if mode == "phase5c-first-delay" and attempt == 1:
            await asyncio.sleep(9)
        if mode == "phase5c-race" and attempt == 1:
            until = time.monotonic() + 45
            while Path("/tmp/phase5c-hold").exists() and time.monotonic() < until:
                await asyncio.sleep(.03)
        with db:
            db.execute("UPDATE receipts SET responding=? WHERE rowid=?",(time.time(),receipt))
        if mode in ("large","slowbody"):
            length = 1024*1024
            writer.write(f"HTTP/1.1 503 Failure\r\nContent-Length: {length}\r\n\r\n".encode())
            for _ in range(length//4096):
                writer.write(b"x"*4096)
                await writer.drain()
                if mode=="slowbody": await asyncio.sleep(.05)
        else:
            writer.write(f"HTTP/1.1 {status} Fixture\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".encode())
            await writer.drain()
    except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()


async def main():
    db = sqlite3.connect(DB)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS effects(did TEXT PRIMARY KEY,eid TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS receipts(kind TEXT,did TEXT,eid TEXT,arrived REAL,verified INT,applied INT,action TEXT);
    CREATE INDEX IF NOT EXISTS receipt_id ON receipts(did);
    CREATE INDEX IF NOT EXISTS receipt_kind ON receipts(kind);
    """)
    if "responding" not in {r[1] for r in db.execute("PRAGMA table_info(receipts)")}:
        db.execute("ALTER TABLE receipts ADD COLUMN responding REAL")
    handle.db = db
    server = await asyncio.start_server(handle,"0.0.0.0",8080)
    async with server:
        await server.serve_forever()

if __name__ == "__main__":
    asyncio.run(main())
