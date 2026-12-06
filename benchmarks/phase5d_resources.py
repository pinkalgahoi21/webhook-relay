"""Integrate Linux container samples over exact benchmark windows; no Docker required."""
from bisect import bisect_right
from hashlib import sha256
from pathlib import Path
from statistics import median
import json

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"benchmarks/results"
OUT=DATA/"phase5d"
OUT.mkdir(exist_ok=True)

def read(path):
    return json.loads(path.read_text(encoding="utf8"))

def write(name,value):
    (OUT/name).write_text(json.dumps(value,indent=2,default=str),encoding="utf8")

def checkpoint(note):
    for name in ("NEXT_SESSION","PHASE_5_PROGRESS"):
        with (ROOT/f"remediation/{name}.md").open("a",encoding="utf8") as file:
            file.write("\n- **Phase 5D** "+note+"\n")

def protected():
    checks=read(DATA/"recovery.json")["json_sha256"]
    assert len(checks)==53 and all(sha256((DATA/k).read_bytes()).hexdigest()==v for k,v in checks.items())
    for k,v in read(DATA/"phase5c/final.json")["case_sha256"].items():
        assert sha256((DATA/"phase5c"/(k+".json")).read_bytes()).hexdigest()==v

def quantile(weighted,p):
    target=sum(w for v,w in weighted)*p
    cumulative=0
    for val,weight in sorted(weighted):
        cumulative+=weight
        if cumulative>=target: return val

def integrate(series,start,end):
    clocks=[[r[0] for r in replica] for replica in series]
    lo=max(start,max(r[0] for r in clocks))
    hi=min(end,min(r[-1] for r in clocks))
    assert hi>lo and all(all(a<b for a,b in zip(t,t[1:])) for t in clocks)
    times=sorted({lo,hi}|{t for clock in clocks for t in clock if lo<t<hi})
    def cpu(edge):
        total=0
        for rows,clock in zip(series,clocks):
            i=min(bisect_right(clock,edge)-1,len(rows)-2)
            a,b=rows[i:i+2]
            total+=a[1]+(b[1]-a[1])*(edge-a[0])/(b[0]-a[0])
        return total/1e6
    samples=[]
    for t,u in zip(times,times[1:]):
        rows=[r[bisect_right(clock,t)-1] for r,clock in zip(series,clocks)]
        parent=sum(r[2] for r in rows)/1024
        tree=sum(r[3] for r in rows)/1024
        samples.append(dict(t=t,dt=u-t,parent=parent,rss=tree,child=tree-parent,others=sum(r[4] for r in rows)))
    return samples,cpu(hi)-cpu(lo),hi-lo

def summary(samples):
    dur=sum(r["dt"] for r in samples)
    def mean(k):return sum(r[k]*r["dt"] for r in samples)/dur
    weighted=[(r["rss"],r["dt"]) for r in samples]
    return dict(mean_mib=mean("rss"),median_mib=quantile(weighted,.5),p95_mib=quantile(weighted,.95),peak_mib=max(r["rss"] for r in samples),
                parent_mean_mib=mean("parent"),nonparent_mean_mib=mean("child"),max_nonparent=max(r["others"] for r in samples))

def main():
    protected()
    all_runs=[read(p) for p in DATA.glob("scale-*.json")]
    report={}
    previous=0
    for n in (1,2,4,8):
        series=read(DATA/f"process-{n}.json")
        runs=sorted((r for r in all_runs if r["workers"]==n),key=lambda r:r["repeat"])
        assert len(series)==n and len(runs)==3
        periods=[]; pool=[]; cpus=seconds=0
        for r in runs:
            samples,cpu,covered=integrate(series,r["start"],r["end"])
            assert covered/r["seconds"]>.99 and r["states"]=={"succeeded":240}
            pool.extend(samples);cpus+=cpu;seconds+=covered
            periods.append(dict(kind=r["kind"],start=r["start"],end=r["end"],coverage=covered/r["seconds"],
                           cpu_seconds=cpu,worker_cores=cpu/covered,delivery_s=r["delivery_s"],e2e_ms=r["e2e_ms"],
                           connections=r["connections"],lock_waiters=r["lock_waiters"],**summary(samples)))
        db_samples=[s for r in runs for s in r["samples"] if r["start"]<=s[0]<=r["end"]]
        x=summary(pool);t=median(r["delivery_s"] for r in runs)
        if n==1: base=t; base_mem=x["mean_mib"]
        x.update(delivery_s=t,speedup=t/base,efficiency=t/(base*n),marginal_s=t-previous if previous else None,
                 per_worker_s=t/n,memory_growth=x["mean_mib"]/base_mem,cpu_core_s=cpus,used_cores=cpus/seconds,
                 deliveries_per_used_core_s=720/cpus,deliveries_per_mean_gib_s=720/(seconds*x["mean_mib"]/1024),
                 cpu_ms_delivery=1000*cpus/720,rss_mib_s_delivery=x["mean_mib"]*seconds/720,
                 peak_db_connections=max(s[1] for s in db_samples),peak_db_lock_waiters=max(s[2] for s in db_samples),
                 median_db_connections=median(s[1] for s in db_samples),
                 e2e_ms=[median(r["e2e_ms"][i] for r in runs) for i in range(3)],runs=periods)
        report[n]=x
        previous=t
    write("scaling-resources.json",report)
    for n,x in report.items():print(n,*[round(x[k],2) for k in ("mean_mib","median_mib","p95_mib","peak_mib","used_cores","efficiency","max_nonparent","peak_db_connections")])
if __name__=="__main__":main()
