"""Sample Linux container process RSS and cgroup CPU. /proc is PID-namespaced."""
import glob
import json
import os
from pathlib import Path
import time

def sample():
    rss = {}
    for filename in glob.glob("/proc/[0-9]*/status"):
        pid = int(filename.split("/")[2])
        if pid == os.getpid(): continue
        try:
            lines = Path(filename).read_text().splitlines()
            rss[pid] = next(int(l.split()[1]) for l in lines if l.startswith("VmRSS:"))
        except (OSError, StopIteration, ProcessLookupError): pass
    usage = dict(l.split() for l in Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines())
    return [time.time(), int(usage["usage_usec"]), rss.get(1,0),sum(rss.values()),len(rss)-1]

if __name__ == "__main__":
    with open("/tmp/phase5-process.jsonl","w",buffering=1) as f:
        while True:
            f.write(json.dumps(sample())+"\n")
            time.sleep(.25)
