"""Read-only transaction-age distributions for already measured API cohorts."""
from common import connect
from phase5d_resources import OUT, read, write

def main():
    raw = read(OUT / "load-raw.json")
    kinds = [s["kind"] for s in raw["stages"]]
    with connect() as db, db.transaction():
        db.execute("set transaction read only")
        rows = db.execute("""
            select type, count(*), count(pg_xact_commit_timestamp(xmin)),
                   percentile_cont(array[.5,.95,.99]) within group (order by
                       extract(epoch from (pg_xact_commit_timestamp(xmin) - created_at)) * 1000)
            from events where type = any(%s) group by type
        """, (kinds,)).fetchall()
        assert len(rows) == len(kinds) and sum(r[1] for r in rows) == 2190
        assert all(r[1] == r[2] for r in rows)
        write("transaction-age.json", dict(max_connections=db.execute("show max_connections").fetchone()[0],
              metric="milliseconds from transaction timestamp (event created_at) to event commit",
              cohorts={r[0]:dict(events=r[1], p50_p95_p99_ms=r[3]) for r in rows}))

if __name__ == "__main__":
    main()
