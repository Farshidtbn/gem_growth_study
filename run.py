#!/usr/bin/env python3
"""Orchestrator.  python run.py check | all | <stage> [--budget-hours H]
Every stage is resumable (jobs table) so killed / time-limited runs continue where they stopped."""
import argparse, json, sys
from gem import build, analyze, scan
from gem.config import DATA, REPORTS, key
from gem.db import DB
from gem.http import Client
from gem.util import Budget, log, o2d, d2o
from gem.collectors import cmc, coingecko, llama, exchanges, extras, onchain, goldrush

STAGES = ["snapshots", "prices", "entries", "gecko", "llama", "exchanges", "regime", "github", "goplus", "trends", "santiment",
          "bigquery", "goldrush", "dune", "features", "report", "scan"]


def run_stage(name, db, cl, bud, args):
    f = {"snapshots": cmc.run_snapshots, "prices": cmc.run_prices, "gecko": coingecko.run_gecko, "llama": llama.run_llama,
         "exchanges": exchanges.run_exchanges, "regime": extras.run_regime, "entries": lambda d, c, b: build.stage_entries(d),
         "github": extras.run_github, "goplus": extras.run_goplus, "trends": extras.run_trends, "santiment": extras.run_santiment,
         "bigquery": lambda d, c, b: onchain.run_bigquery(d, c, b, force=args.force_bq), "goldrush": goldrush.run_goldrush, "dune": onchain.run_dune,
         "features": lambda d, c, b: build.stage_features(d), "report": lambda d, c, b: (analyze.report(d), analyze.report(d, exec_only=True), True)[2],
         "scan": lambda d, c, b: (scan.run_scan(d), True)[1]}[name]
    log("=== stage", name)
    try:
        ok = f(db, cl, bud)
    except Exception as e:  # keep going: one broken source must not kill the study
        log("STAGE FAILED", name, repr(e)[:300]); ok = None
    db.commit()
    return ok


def check(db, cl):
    tests = [("CMC listings snapshot", lambda: len(cmc.fetch_snapshot(cl, d2o("2017-12-31")))),
             ("CMC coin history (BTC)", lambda: len(cmc.fetch_history(cl, 1, d2o("2020-01-01"), d2o("2020-02-01")))),
             ("CryptoCompare histoday", lambda: len(cl.get("https://min-api.cryptocompare.com/data/v2/histoday", params=dict(fsym="BTC", tsym="USD", limit=5)) or {})),
             ("CoinGecko list", lambda: len(cl.get(coingecko._base()[0] + "/coins/list", headers=coingecko._base()[1]) or [])),
             ("DefiLlama protocols", lambda: len(cl.get("https://api.llama.fi/protocols") or [])),
             ("DefiLlama fees", lambda: len((cl.get("https://api.llama.fi/summary/fees/uniswap-v3", params=dict(dataType="dailyFees")) or {}).get("totalDataChart", []))),
             ("Binance exchangeInfo", lambda: len((cl.get("https://api.binance.com/api/v3/exchangeInfo") or {}).get("symbols", []))),
             ("Binance futures", lambda: len((cl.get("https://fapi.binance.com/fapi/v1/exchangeInfo") or {}).get("symbols", []))),
             ("OKX instruments", lambda: len((cl.get("https://www.okx.com/api/v5/public/instruments", params=dict(instType="SPOT")) or {}).get("data", []))),
             ("Bybit instruments", lambda: len(((cl.get("https://api.bybit.com/v5/market/instruments-info", params=dict(category="linear")) or {}).get("result") or {}).get("list", []))),
             ("Upbit markets", lambda: len(cl.get("https://api.upbit.com/v1/market/all") or [])),
             ("Coinbase products", lambda: len(cl.get("https://api.exchange.coinbase.com/products") or [])),
             ("GeckoTerminal new pools", lambda: len((cl.get("https://api.geckoterminal.com/api/v2/networks/eth/new_pools", params=dict(page=1)) or {}).get("data", []))),
             ("Fear&Greed", lambda: len((cl.get("https://api.alternative.me/fng/", params=dict(limit=5)) or {}).get("data", []))),
             ("CoinMetrics community", lambda: len((cl.get("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics", params=dict(assets="btc", metrics="AdrActCnt", page_size=5)) or {}).get("data", []))),
             ("GitHub API", lambda: len(cl.get("https://api.github.com/repos/bitcoin/bitcoin") or {})),
             ("GoPlus", lambda: len(cl.get("https://api.gopluslabs.io/api/v1/token_security/1", params=dict(contract_addresses="0xdac17f958d2ee523a2206206994597c13d831ec7")) or {}))]
    bad = 0
    for name, fn in tests:
        try:
            n = fn()
        except Exception as e:
            n, bad = 0, bad + 1; print("FAIL", name, repr(e)[:100]); continue
        print(("OK  " if n else "FAIL"), name, n); bad += (not n)
    pj = key("PINAX_JWT")
    if pj:
        import requests
        probes = [("Pinax EVM holders", "https://api.pinax.network/v1/evm/holders", dict(network="mainnet", contract="0xdac17f958d2ee523a2206206994597c13d831ec7", limit=3)),
                  ("Pinax EVM pool OHLC", "https://api.pinax.network/v1/evm/pools/ohlc", dict(network="mainnet", pool="0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", interval="1d", limit=3)),
                  ("Pinax SVM holders", "https://api.pinax.network/v1/svm/holders", dict(network="solana", mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", limit=3))]
        for name, url, prm in probes:
            try:
                r = requests.get(url, params=prm, headers={"Authorization": "Bearer " + pj}, timeout=60)
                print(("OK  " if r.status_code == 200 else "FAIL"), name, r.status_code, r.text[:300].replace("\n", " "))
            except Exception as e:
                print("FAIL", name, repr(e)[:100])
    print("keys present:", {k: bool(key(k)) for k in ("COINGECKO_API_KEY", "CRYPTOCOMPARE_API_KEY", "GITHUB_TOKEN", "GH_PAT", "DUNE_API_KEY", "GCP_SA_JSON", "SANTIMENT_API_KEY", "GOLDRUSH_API_KEY", "PINAX_JWT")})
    print("Send me the FAIL lines and I will adapt the collector.")


def dune_values(db):
    ch = {"ethereum": "ethereum", "binance-smart-chain": "bnb", "polygon-pos": "polygon", "arbitrum-one": "arbitrum", "base": "base",
          "optimistic-ethereum": "optimism", "avalanche": "avalanche_c"}
    rows = []
    for cid, t0, meta in db.q("select e.cid,e.t0,g.meta from entries e join gecko g on g.cid=e.cid where g.meta is not null"):
        for c, a in ((json.loads(meta) or {}).get("platforms") or {}).items():
            if c in ch and a and a.startswith("0x") and len(a) == 42:
                rows.append("(%d, '%s', %s, DATE '%s')" % (cid, ch[c], a, o2d(t0))); break
    print(",\n".join(rows))


def write_progress(db):
    """reports/PROGRESS.md + reports/LAST_RUN.log: lets you see (and me debug) a run without opening Actions logs."""
    try:
        import time
        q = lambda sql: db.q(sql)[0][0]
        lines = ["# Progress (%s UTC)\n" % time.strftime("%Y-%m-%d %H:%M"),
                 "| item | count |", "|---|---|",
                 "| snapshots (weeks done) | %d |" % q("select count(*) from jobs where stage='snap2'"),
                 "| snapshot rows | %d |" % q("select count(*) from snapshots"),
                 "| avg coins per weekly snapshot | %s |" % (round(q("select count(*)*1.0/max(1,count(distinct day)) from snapshots"), 1)),
                 "| coins seen | %d |" % q("select count(*) from coins"),
                 "| coins with price history done | %d |" % q("select count(*) from jobs where stage='prices'"),
                 "| coins with daily price blobs | %d |" % q("select count(*) from price_blobs"),
                 "| gecko meta fetched | %d |" % q("select count(*) from gecko where meta is not null"),
                 "| llama coins done | %d |" % q("select count(*) from jobs where stage='llama'"),
                 "| listings rows | %d |" % q("select count(*) from listings"),
                 "| entries | %d |" % q("select count(*) from entries"),
                 "| github done | %d |" % q("select count(*) from jobs where stage='github'"),
                 "| COMPLETE marker | %s |" % ((DATA / "COMPLETE").exists())]
        (REPORTS / "PROGRESS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        lg = DATA / "run.log"
        if lg.exists():
            (REPORTS / "LAST_RUN.log").write_text("".join(lg.read_text(encoding="utf-8").splitlines(True)[-400:]), encoding="utf-8")
    except Exception as e:
        log("progress write failed", repr(e)[:100])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", help="check | all | dune-values | one of: " + ", ".join(STAGES))
    ap.add_argument("--budget-hours", type=float, default=None)
    ap.add_argument("--force-bq", action="store_true")
    ap.add_argument("--from-stage", default=None)
    a = ap.parse_args()
    db = DB(); cl = Client(db); bud = Budget(a.budget_hours)
    if a.stage == "check":
        return check(db, cl)
    if a.stage == "dune-values":
        return dune_values(db)
    todo = STAGES if a.stage == "all" else [a.stage]
    if a.from_stage:
        todo = STAGES[STAGES.index(a.from_stage):]
    if a.stage == "all" and (DATA / "COMPLETE").exists():
        (DATA / "COMPLETE").unlink()         # a new full pass must be able to re-trigger itself
    try:
        for s in todo:
            ok = run_stage(s, db, cl, bud, a)
            if ok is False:
                log("time budget reached in stage", s, "- rerun to continue"); return
        if a.stage == "all":
            (DATA / "COMPLETE").write_text("done")
            log("ALL STAGES COMPLETE")
    finally:
        db.commit(); write_progress(db)


if __name__ == "__main__":
    main()
