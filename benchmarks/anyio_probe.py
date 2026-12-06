"""Linux-only fixture probe: source fingerprints and a real child deadline/cancel/reuse comparison."""
import ast
import asyncio
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import time
import anyio
from app.worker_io import bounded_call
from micro import measure, ping

def source():
    root=Path(anyio.__file__).parent
    hashes={}
    def walk(node,prefix):
        for item in node.body:
            if isinstance(item,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
                label=prefix+"."+item.name
                hashes[label]=hashlib.sha256(ast.dump(item,include_attributes=False).encode()).hexdigest()
                walk(item,label)
    for name in ["to_process","_core/_subprocesses","_core/_tasks","_backends/_asyncio"]:
        walk(ast.parse((root/(name+".py")).read_text()),name)
    return hashes

async def run():
    timings=await measure()
    child=await bounded_call(time.monotonic()+8,ping)
    start=time.monotonic()
    try:
        await bounded_call(start+.25,ping,4)
    except TimeoutError:
        duration=time.monotonic()-start
    else: raise AssertionError("deadline failed")
    gone=not Path(f"/proc/{child}").exists()
    replacement=await bounded_call(time.monotonic()+8,ping)
    assert replacement!=child and gone and not timings["child_present_after_join"]
    return dict(version=version("anyio"),source=anyio.__file__,timings=timings,deadline_s=duration,
                expired_pid=child,expired_child_gone=gone,replacement_pid=replacement,functions=source())
if __name__=="__main__": print(json.dumps(asyncio.run(run())))
