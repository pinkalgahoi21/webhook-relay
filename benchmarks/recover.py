"""Reconcile retained Phase 5 evidence on a quiescent fixture. No traffic or database writes."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from statistics import median
import json
import xml.etree.ElementTree as ET

from common import OUT, PROJECT, connect, dc


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def reconcile():
    require(not dc("ps", "--status", "running", "-q", "worker"), "Stop fixture workers before reading")
    # Copy only verified receipt identities, never any signing material or request bodies.
    receiver_code = """
import json,sqlite3
db=sqlite3.connect('file:/tmp/receipts.sqlite?mode=ro',uri=True)
print(json.dumps([db.execute('SELECT kind,did,eid,verified,applied FROM receipts ORDER BY rowid').fetchall(),
                  db.execute('SELECT did,eid FROM effects').fetchall(),db.execute('PRAGMA quick_check').fetchone()]))
"""
    receipts, effects, integrity = json.loads(dc("exec","-T","mock-receiver","python","-c",receiver_code))
    require(integrity == ["ok"], "Receiver database integrity check failed")
    effects = set(map(tuple, effects))
    receipt_groups = defaultdict(list)
    for kind,did,eid,verified,applied in receipts:
        receipt_groups[kind].append((did,eid,verified,applied))
    with connect() as c, c.transaction():
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        head = c.execute("select version_num from alembic_version").fetchone()[0]
        dbs = c.execute("select datname from pg_database where datname like 'phase5%' order by datname").fetchall()
        inventory=c.execute("""
            select e.type,e.id::text,e.account_id::text,d.id::text,d.endpoint_id::text,
            ep.account_id=e.account_id,d.status,ep.status,
            (select count(*) from delivery_attempts a where a.delivery_id=d.id)
            from events e left join deliveries d on d.event_id=e.id left join endpoints ep on ep.id=d.endpoint_id
        """).fetchall()
    by_kind=defaultdict(list)
    for row in inventory:
        by_kind[row[0]].append(row)
    covered=set()
    cases=[]
    totals=defaultdict(Counter)
    # A/B have the single-tenant crash report schema. Later multi-tenant drills
    # require their own accounting and must not be treated as crash reports.
    paths=list(OUT.glob("*-p5.*.json"))+[OUT/"failure-A.json",OUT/"failure-B.json"]
    for path in sorted(paths):
        data=load(path)
        if "category" in data:
            category=data["category"]
            kind=data["kind"]
            acct=data["tenant"]
            expected_events={r["id"] for r in data["ingress"] if r["status"]==202}
            require(len(expected_events)==data["accepted"],f"{path}: HTTP acceptance")
            saved=data["delivery_rows"]
            require(len(saved)==len(expected_events)*data["fanout"],f"{path}: expected fan-out")
            require(len({(r[0],r[8]) for r in saved})==len(saved),f"{path}: repeated pair")
            saved_receipts=data["receipt_rows"]
        else:
            category="failure-"+data["scenario"]
            acct=data["account"]
            saved=data["rows"]
            kinds={r[0] for r in inventory if r[2]==acct}
            require(len(kinds)==1,f"{path}: failure tenant")
            kind=kinds.pop()
            saved_receipts=data["receipts"]
            expected_events={r[0] for r in saved}
            require(len(expected_events)==data["responses"]["202"],f"{path}: failure acceptance")
        require(kind not in covered,f"{path}: duplicate workload file")
        covered.add(kind)
        current=by_kind.get(kind,[])
        require({r[1] for r in current}==expected_events,f"{path}: event identities")
        require(all(r[2]==acct and r[5] for r in current),f"{path}: tenant isolation")
        require(Counter((r[1],r[3],r[4],r[6],r[8]) for r in current)==
                Counter((r[0],r[1],r[8],r[2],r[7]) for r in saved),f"{path}: delivery, endpoint, status or history mismatch")
        observed=receipt_groups.get(kind,[])
        require(observed==[(r[0],r[1],r[3],r[4]) for r in saved_receipts],f"{path}: receipt journal")
        received={(r[0],r[1]) for r in observed}
        applied=[(r[0],r[1]) for r in observed if r[3]]
        require(len(applied)==len(set(applied)),f"{path}: duplicate business operation")
        expected_effects={(r[1],r[0]) for r in saved if r[2]=="succeeded"}
        delivery_ids={r[1] for r in saved}
        require(set(applied)==expected_effects=={pair for pair in effects if pair[0] in delivery_ids},f"{path}: durable effects")
        require(all(r[2] for r in observed) and received.issubset({(r[1],r[0]) for r in saved}),f"{path}: invalid receipt")
        row=dict(cases=1,events=len(expected_events),deliveries=len(saved),attempts=sum(r[7] for r in saved),
                 receipts=len(observed),commits=len(applied),duplicate_http=len(observed)-len(received))
        totals[category].update(row)
        cases.append(dict(file=path.name,sha256=digest(path),**row))
    extras=[dict(event_type=k,events=len({r[1] for r in rows}),states=dict(Counter(r[6] for r in rows)),
                 endpoint_states=dict(Counter(r[7] for r in rows)),receipts=len(receipt_groups[k]),
                 ids=sorted({r[1] for r in rows}))
            for k,rows in by_kind.items() if k not in covered]
    scaling={}
    for n in (1,2,4,8):
        data=[j for j in map(load,OUT.glob("scale-*.json")) if j["workers"]==n]
        require(len(data)==3 and {j["repeat"] for j in data}=={0,1,2},"Scaling repetitions")
        scaling[n]=dict(deliveries_s_median=median(j["delivery_s"] for j in data),
                        deliveries_s_range=[f(j["delivery_s"] for j in data) for f in (min,max)],
                        per_run_percentiles_ms_median=[median(j["e2e_ms"][i] for j in data) for i in range(3)])
    tests={}
    for name in ("backend","frontend"):
        suites=list(ET.parse(OUT/(name+".xml")).iter("testsuite"))
        tests[name]={k:sum(int(s.get(k,0)) for s in suites) for k in ("tests","failures","errors","skipped")}
    tests["browser"]=load(OUT/"browser.json")["stats"]
    result=dict(recovered_at=datetime.now(timezone.utc).isoformat(),project=PROJECT,head=head,databases=[v[0] for v in dbs],
                covered_by_category=dict(totals),cases=cases,outside_completed_reports=extras,
                receipt_kinds_outside_completed_reports=sorted(k for k,v in receipt_groups.items() if v and k not in covered),
                scaling=scaling,tests=tests,environment_sha256=digest(OUT/"environment.json"))
    # Ensure all retained raw JSON is parseable, including Linux process telemetry.
    other={}
    for path in sorted(OUT.glob("*.json")):
        if path.name=="recovery.json": continue
        load(path)
        other[path.name]=digest(path)
    result["json_sha256"]=other
    target=OUT/"recovery.json"
    temporary=target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result,indent=2),encoding="utf8")
    temporary.replace(target)
    print(json.dumps({"cases":len(cases),"totals":dict(totals),"outside":extras},indent=2))

if __name__ == "__main__":
    reconcile()
