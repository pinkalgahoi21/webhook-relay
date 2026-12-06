"""Run inside the Linux lab container. Exercise the actual guarded AnyIO IPC boundary."""
import asyncio
import json
import os
import time
from pathlib import Path
from app import worker_io

def ping(deadline,delay=0):
    time.sleep(delay)
    return os.getpid()
async def measure():
    timed=[]
    for _ in range(40):
        t=time.monotonic()
        pid=await worker_io.bounded_call(t+5,ping)
        timed.append([pid,(time.monotonic()-t)*1000])
    start=time.monotonic()
    task=asyncio.create_task(worker_io.bounded_call(start+5,ping,2))
    await asyncio.sleep(.05)
    cancel=time.monotonic()
    task.cancel()
    try: await task
    except asyncio.CancelledError: pass
    return dict(samples=timed,cancel_join_ms=(time.monotonic()-cancel)*1000,
                child_present_after_join=Path(f"/proc/{pid}").exists())
if __name__=="__main__":
    from micro import measure
    print(json.dumps(asyncio.run(measure())))
