#!/usr/bin/env python3
"""DEX universe collector (separate from the CMC study).  python dex_run.py daily|snapshot|ohlcv|export|stats [--budget-hours H]
Uses its own database (set GEM_DATA=dexdata) so it can run in parallel with the main pipeline."""
import argparse, csv, gzip, pathlib
from gem.db import DB
from gem.http import Client
from gem.util import Budget, log, o2d, today
from gem.collectors import dex


def export(db):
    out = pathlib.Path(__file__).resolve().parent / "dex_data"; out.mkdir(exist_ok=True)
    d = today(); rows = db.q("select * from dex_pools where day=?", (d,))
    if rows:
        with gzip.open(out / ("pools_%s.csv.gz" % o2d(d)), "wt", newline="") as fh:
            w = csv.writer(fh); w.writerow(["day", "net", "pool", "base_token", "name", "created", "price", "liq", "fdv", "mcap", "vol24", "tx24", "buyers24", "kind"])
            w.writerows([(o2d(r[0]),) + r[1:] for r in rows])
    hrows = db.q("select * from dex_holders where day=?", (d,))
    if hrows:
        with gzip.open(out / ("holders_%s.csv.gz" % o2d(d)), "wt", newline="") as fh:
            w = csv.writer(fh); w.writerow(["day", "net", "token", "holders", "top1_pct", "top10_pct", "lp_holders", "honeypot", "buy_tax", "sell_tax", "mintable", "owner_pct", "creator_pct"])
            w.writerows([(o2d(r[0]),) + r[1:] for r in hrows])
    log("exported", len(rows), "pool rows and", len(hrows), "holder rows")


def stats(db):
    q = lambda s: db.q(s)[0][0]
    print("snapshot days:", q("select count(distinct day) from dex_pools"), "| pool rows:", q("select count(*) from dex_pools"),
          "| distinct pools:", q("select count(*) from (select distinct net,pool from dex_pools)"), "| pools with OHLCV:", q("select count(*) from dex_ohlcv"), "| holder rows:", q("select count(*) from dex_holders"))
    for r in db.q("select net, count(distinct pool) from dex_pools group by net order by 2 desc limit 12"):
        print("  ", r[0], r[1])


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("--budget-hours", type=float, default=None)
    a = ap.parse_args(); db = DB(); cl = Client(db); bud = Budget(a.budget_hours)
    try:
        if a.cmd in ("daily", "snapshot"):
            dex.run_dex_snapshot(db, cl, bud)
        if a.cmd in ("daily", "holders"):
            dex.run_dex_holders(db, cl, bud)
        if a.cmd in ("daily", "ohlcv"):
            dex.run_dex_ohlcv(db, cl, bud)
        if a.cmd in ("daily", "export"):
            export(db)
        if a.cmd == "stats":
            stats(db)
    finally:
        db.commit()


if __name__ == "__main__":
    main()
