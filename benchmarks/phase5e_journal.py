"""Read saved evidence and a private copy of the stopped simulator's SQLite/WAL files."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

def main():
    data=Path("/bench/results")
    def read(name):return json.loads((data/name).read_text())
    expected=Counter()
    def add(rows):
        expected.update((r[0],r[1],r[2],r[3],r[4]) for r in rows)
    for case in read("recovery.json")["cases"]:
        report=read(case["file"])
        add(report.get("receipts",[]) if case["file"].startswith("failure-") else report["receipt_rows"])
    for name in read("phase5c/final.json")["case_sha256"]:
        report=read("phase5c/"+name+".json")
        for group in report.get("groups") or [report["group"]]:
            add(group["receipts"])
    ledger=read("phase5d/load-ledger.json")
    expected.update((did,eid,arrived,verified,applied) for _,did,eid,verified,applied,arrived,_ in ledger["receipts"])
    add(read("phase5d/micro.json")["verified_journal"])
    with tempfile.TemporaryDirectory() as scratch:
        files={}
        for src in sorted(Path("/original").glob("receipts.sqlite*")):
            files[src.name]=dict(bytes=src.stat().st_size,sha256=sha256(src.read_bytes()).hexdigest())
            shutil.copyfile(src,Path(scratch)/src.name)
        with sqlite3.connect(Path(scratch)/"receipts.sqlite") as db:
            integrity=db.execute("pragma integrity_check").fetchall()
            fk=db.execute("pragma foreign_key_check").fetchall()
            mode=db.execute("pragma journal_mode").fetchone()[0]
            actual=Counter(db.execute("select did,eid,arrived,verified,applied from receipts"))
            effects=set(db.execute("select did,eid from effects"))
            needed={(r[0],r[1]) for r in expected if r[-1]}
            checkpoint=db.execute("pragma wal_checkpoint(full)").fetchone()
            assert integrity==[("ok",)] and not fk and checkpoint[0]==0 and checkpoint[1]==checkpoint[2]
            assert not (expected-actual) and not (needed-effects)
            print(json.dumps(dict(files=files,mode=mode,integrity="ok",foreign_key_errors=fk,
                copied_wal_checkpoint=checkpoint,expected_receipts=expected.total(),actual_receipts=actual.total(),
                expected_effects=len(needed),actual_effects=len(effects),extra_receipts=(actual-expected).total(),
                extra_effects=len(effects-needed),missing_receipts=0,missing_effects=0)))

if __name__=="__main__":main()
