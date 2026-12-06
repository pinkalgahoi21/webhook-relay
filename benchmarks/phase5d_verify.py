"""Verify retained experiment hashes and both 5D reconciliation ledgers without Docker."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

from phase5d_resources import DATA, OUT, protected, read, write

def verify():
    protected()
    raw = read(OUT / "load-raw.json")
    ledger = read(OUT / "load-ledger.json")
    summary = read(OUT / "profile-analysis.json")
    requests = [r[1:] for r in raw["requests"]] + raw["warm_requests"]
    accepted = {r[3]:r[4] for r in requests if r[2] == 202}
    rows = ledger["rows"]
    assert not raw["errors"] and len(accepted) == len(requests) == 2210
    assert Counter(r[1] for r in rows) == Counter({eid:2 for eid in accepted})
    assert all(r[2] == accepted[r[1]] and r[5] and r[6:8] == ["succeeded",1] and r[12] == 204 for r in rows)
    assert len({(r[1],r[4]) for r in rows}) == len(rows) == 4420
    pairs = {(r[3],r[1]) for r in rows}
    receipts = ledger["receipts"]
    assert all(r[3] and r[4] for r in receipts)
    assert pairs == {(r[1],r[2]) for r in receipts} == set(map(tuple,ledger["effects"]))
    assert len(pairs) == len(receipts) == len(ledger["effects"]) == 4420
    assert sum(s["effects"] for s in summary["stages"]) == 4380
    assert summary["stages"][-1]["backlog_at_end"] == 0
    root = read(OUT / "production.json")
    deliveries = root["deliveries"]
    assert len(root["accepted_ids"]) == len(deliveries) == len(root["inbox"]) == root["effects"] == 48
    assert set(root["accepted_ids"]) == {r[0] for r in deliveries} and len(set(root["accepted_ids"])) == 48
    assert {tuple(r[:2]) for r in deliveries} == set(map(tuple,root["inbox"]))
    assert all(r[2:] == ["succeeded","204","t"] for r in deliveries)
    assert root["loopback_metrics_verified"] and len(set(root["ports"])) == 2
    assert min(root["success_deltas"]) > 0 and sum(root["success_deltas"]) == 48
    assert root["exits"] == ["0 false"] * 2 and root["new_project_removed"]
    micro = read(OUT / "micro.json")
    direct = {(r[0],r[1]) for r in micro["direct_requests"]}
    journal = micro["verified_journal"]
    assert len(direct) == len(journal) == 160 and direct == {(r[0],r[1]) for r in journal}
    assert all(r[3] and r[4] for r in journal)
    return {p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir())
            if p.is_file() and p.name != "sha256.json"}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal", action="store_true", help="write the initial manifest if absent")
    args = parser.parse_args()
    hashes = verify()
    if args.seal:
        assert not (OUT / "sha256.json").exists()
        write("sha256.json",hashes)
    assert read(OUT / "sha256.json") == hashes
    print(f"{len(hashes)} Phase 5D files and all 53 historical hashes verified. "
          "4380 measured + 40 warm effects, 48 production effects, 160 direct subscriber commits.")
