"""Derive phase summaries from preserved raw samples; draw figures with matplotlib."""
from collections import Counter
from phase5d_resources import OUT,read,write,integrate,summary

def main():
    historical=read(OUT/"scaling-resources.json")
    raw=read(OUT/"load-raw.json")
    load=read(OUT/"load-summary.json")
    usage=read(OUT/"load-resources.json")
    ledger=read(OUT/"load-ledger.json")
    rows=[r for r in ledger["rows"] if r[0]!=raw["warm"]]
    workers=[usage[k] for k in ("worker-1","worker-2")]
    def trace(rows):
        return [[r["t"],r["cpu"]["usage_usec"],r["parent_rss_kib"],r["tree_rss_kib"],r["children"]] for r in rows]
    def statrows(key):
        return [[[r["t"],r["cpu"]["usage_usec"],0,r[key],r["zombies"]] for r in series if r[key] is not None] for series in workers]
    changes=Counter(r[8] for r in rows)
    changes.subtract(r[9] for r in rows)
    backlog=0; timeline=[]
    for t,change in sorted(changes.items()):
        backlog+=change
        timeline.append((t,backlog))
    for s in load:
        sampled,cpu,covered=integrate([trace(w) for w in workers],s["start"],s["end"])
        res=summary(sampled)
        s.update(worker_cores=cpu/covered,resource_coverage=covered/(s["end"]-s["start"]),
                 worker_mean_rss_mib=res["mean_mib"],worker_peak_rss_mib=res["peak_mib"],max_anyio_children=res["max_nonparent"],
                 peak_outstanding=max([b for t,b in timeline if s["start"]<=t<s["end"]]+[s["backlog_at_end"]]))
        for field,divisor,out in (("memory_bytes",1024,"cgroup_peak_mib"),("tree_pss_kib",1,"pss_peak_mib"),("child_rss_kib",1,"child_rss_peak_mib")):
            series=statrows(field)
            if all(len(v)>1 for v in series):
                z,_,cov=integrate(series,s["start"],s["end"])
                s[out]=max(x["rss"] for x in z)/divisor
                s[out+"_coverage"]=cov/(s["end"]-s["start"])
        s["measured_lock_waiters_peak"]=max(x[3] for x in raw["samples"] if s["start"]<=x[0]<s["end"])
    recovery=load[-1]
    zero=next((t-recovery["start"] for t,b in timeline if t>=recovery["start"] and b==0),None)
    write("profile-analysis.json",dict(stages=load,first_zero_after_reduction_s=zero,
            sampled_max_zombies=max(r["zombies"] for w in workers for r in w),
            complete_pss_fraction=[sum(r["tree_pss_kib"] is not None for r in w)/len(w) for w in workers],
            worker_throttled_usec_delta=[w[-1]["cpu"]["throttled_usec"]-w[0]["cpu"]["throttled_usec"] for w in workers],
            min_host_free_bytes=min(r[-1] for r in raw["samples"])))
    stats=read(OUT/"load-db-stats.json")
    before={r[0]:r for r in stats["before"]["statements"]}
    deltas=[]
    for ident,sql,calls,ms,nrows,reads,hits in stats["after"]["statements"]:
        prev=before.get(ident,(None,None,0,0,0,0,0))
        count=calls-prev[2]
        if count>0:deltas.append(dict(query=sql,calls=count,total_ms=ms-prev[3],mean_ms=(ms-prev[3])/count,rows=nrows-prev[4],disk_blocks=reads-prev[5],hit_blocks=hits-prev[6]))
    write("statement-deltas.json",sorted(deltas,key=lambda r:-r["total_ms"]))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator
    plt.rcParams.update({"axes.spines.top":False,"axes.spines.right":False,"font.size":10})
    fig,axes=plt.subplots(2,2,figsize=(10,6.6),constrained_layout=True)
    configs=list(historical)
    for ax,field,title,y in zip(axes.flat,["delivery_s","lat","mean_mib","efficiency"],
            ["Durable delivery throughput","Commit-to-completion p95","Summed worker RSS","Scaling efficiency"],
            ["deliveries / s","seconds","MiB","percent"]):
        vals=[historical[k]["e2e_ms"][1]/1000 if field=="lat" else historical[k][field]*(100 if field=="efficiency" else 1) for k in configs]
        ax.plot(configs,vals,"o-",color="#215785");ax.set(title=title,xlabel="Worker replicas",ylabel=y);ax.grid(axis="y",alpha=.22)
    fig.suptitle("Historical Linux fixture · three batches per configuration · AnyIO 4.16.0")
    fig.savefig(OUT/"worker-scaling.png",dpi=160);plt.close(fig)
    fig,(ax,bx)=plt.subplots(2,1,figsize=(10,6),constrained_layout=True)
    base=load[0]["start"]
    ax.step([t-base for t,b in timeline],[b for t,b in timeline],where="post",color="#215785")
    for stage in load:
        ax.axvline(stage["start"]-base,color="gray",alpha=.4)
        ax.text((stage["start"]+stage["end"])/2-base,.95,stage["name"],transform=ax.get_xaxis_transform(),va="top",ha="center",fontsize=9)
    ax.set(title="Accepted deliveries awaiting durable completion",ylabel="deliveries",xlabel="Elapsed seconds")
    names=[r["name"] for r in load]
    for i,label in enumerate(("p50","p95","p99")):bx.plot(names,[r["e2e_ms"][i]/1000 for r in load],"o-",label=label)
    bx.set(title="Event commit to delivery commit by producer cohort",ylabel="seconds",xlabel="Offered-load stage");bx.legend()
    fig.suptitle("Two workers · continuous pinned Linux fixture · AnyIO 4.15.1")
    fig.savefig(OUT/"queue-recovery.png",dpi=160);plt.close(fig)
if __name__=="__main__":main()
