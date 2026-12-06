"""Final read-only verification of all Phase 5C groups before parking the fixture."""
from collections import Counter
from hashlib import sha256
import json
import sqlite3
from common import connect, dc
from phase5c import RESULTS, eligible, protected_hashes, reconcile, require

def main():
    labels=("retained","E","F","G","H","I","J","lost","C","D","F-incomplete")
    require(not dc("ps","--status","running","-q","worker"),"Park workers before final verification")
    summaries={}
    totals=Counter()
    types=set()
    with connect() as db,db.transaction():
        db.execute("set transaction isolation level repeatable read, read only")
        for label in labels:
            data=json.loads((RESULTS/(label+".json")).read_text())
            groups=data.get("groups") or [data["group"]]
            for old in groups:
                new=reconcile(db,old["account"],old["kind"],old["accepted_ids"],old["terminal_failures"],label=="D")
                for k in ("accepted","expected_deliveries","actual_deliveries","succeeded","pending","terminal_failures","attempts","retries","subscriber_receipts","unique_received","duplicate_http","business_commits","duplicate_business_operations","invalid_final_states","effects"):
                    require(new[k]==old[k] if k!="effects" else sorted(new[k])==sorted(old[k]),f"{label}: {k}")
                require(sorted(tuple(map(str,r)) for r in new["rows"])==sorted(tuple(map(str,r)) for r in old["rows"]),f"{label}: durable identities")
                require(new["receipts"]==old["receipts"],label+": signed journal")
                types.add(old["kind"])
                if label!="F-incomplete":
                    totals.update({k:v for k,v in new.items() if isinstance(v,int)})
            summaries[label]=data.get("summary",data.get("reason"))
        extra={r[0] for r in db.execute("select distinct type from events where type like 'phase5c.%'")}-types
        require(not extra and not eligible(db),"Unaccounted synthetic events or eligible work")
        disabled=db.execute("select count(*) from deliveries d join endpoints ep on d.endpoint_id=ep.id where d.status='pending' and ep.status='disabled'").fetchone()[0]
        require(disabled==3480,"Ingestion-only backlog changed")
    sqlite_check=dc("exec","-T","mock-receiver","python","-c","import sqlite3;print(sqlite3.connect('file:/tmp/receipts.sqlite?mode=ro',uri=True).execute('pragma quick_check').fetchone()[0])")
    require(sqlite_check=="ok","Receiver integrity")
    result=dict(totals_excluding_incomplete_F=dict(totals),disabled_ingest_pending=disabled,
        eligible_pending=0,unaccounted_phase5c_event_types=sorted(extra),sqlite_quick_check=sqlite_check,
        original_hashes_verified=protected_hashes(),summaries=summaries,
        case_sha256={label:sha256((RESULTS/(label+'.json')).read_bytes()).hexdigest() for label in labels})
    with (RESULTS/"final.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2)
    print(json.dumps(result["totals_excluding_incomplete_F"]))
if __name__=="__main__":main()
