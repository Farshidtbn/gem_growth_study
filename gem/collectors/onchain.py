"""Historical per-token on-chain metrics (holders, transfers, activity, concentration at t0).
Free routes: (a) Google BigQuery public Ethereum dataset (1 TB/month free; dry-run cost guard), (b) Dune API (free credits),
(c) Blockscout current counters (valid for the live scanner only). Solana/others: use Dune query in sql/."""
import json, os
from ..config import key, ROOT
from ..util import o2d, log

BQ_SQL = (ROOT / "sql" / "bq_eth_token_t0.sql")


MULTI = {"polygon-pos": "polygon", "arbitrum-one": "arbitrum", "optimistic-ethereum": "optimism", "avalanche": "avalanche"}


def prepare_manual_bigquery(db):
    """Keyless route: (1) write reports/csv/bq_pairs.csv (Ethereum) and bq_pairs_multi.csv (Polygon/Arbitrum/Optimism/Avalanche) for the Colab notebooks,
    (2) import manual/bq_onchain.csv and manual/bq_onchain_multi.csv (the notebooks' outputs, uploaded by the user) into the extras table."""
    import csv
    from ..config import REPORTS
    eth, multi = [], []
    for cid, t0, meta in db.q("select e.cid, e.t0, g.meta from entries e join gecko g on g.cid=e.cid where g.meta is not null"):
        pl = (json.loads(meta) or {}).get("platforms") or {}
        a = pl.get("ethereum")
        if a and a.startswith("0x") and len(a) == 42:
            eth.append((cid, a.lower(), o2d(t0))); continue
        for gp, name in MULTI.items():
            a = pl.get(gp)
            if a and a.startswith("0x") and len(a) == 42:
                multi.append((cid, name, a.lower(), o2d(t0))); break
    for fname, head, rows in (("bq_pairs.csv", ["cid", "token", "t0"], eth), ("bq_pairs_multi.csv", ["cid", "chain", "token", "t0"], multi)):
        if rows:
            with open(REPORTS / "csv" / fname, "w", newline="") as fh:
                w = csv.writer(fh); w.writerow(head); w.writerows(rows)
            log(fname, "written:", len(rows), "tokens")
    for fname in ("bq_onchain.csv", "bq_onchain_multi.csv"):
        f = ROOT / "manual" / fname
        if not f.exists():
            continue
        n = 0
        for r in csv.DictReader(open(f, encoding="utf-8")):
            try:
                cid = int(r["cid"])
            except (KeyError, ValueError):
                continue
            row = {}
            for k, v in r.items():
                if k == "cid":
                    continue
                try:
                    row[k] = float(v) if v not in ("", None) else None
                except ValueError:
                    pass                     # text columns (e.g. chain) are skipped
            db.x("insert or replace into extras values(?,?,?)", (cid, "onchain_eth", json.dumps(row))); db.mark("bq", cid); n += 1
        db.commit(); log("imported", fname, n)


def run_bigquery(db, cl, budget, max_gb=900.0, force=False):
    prepare_manual_bigquery(db)
    try:
        from google.cloud import bigquery
        from google.oauth2 import service_account
    except ImportError:
        log("google-cloud-bigquery not installed; skipping"); return True
    sa = key("GCP_SA_JSON")
    if sa:                                              # service-account key (blocked by some organisation policies)
        cli = bigquery.Client(credentials=service_account.Credentials.from_service_account_info(json.loads(sa)),
                              project=json.loads(sa)["project_id"])
    elif key("GCP_PROJECT") and os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):   # keyless: Workload Identity Federation from GitHub Actions
        cli = bigquery.Client(project=key("GCP_PROJECT"))
    else:
        log("BigQuery not configured (no GCP_SA_JSON and no keyless credentials); skipping"); return True
    pairs = []
    for cid, t0, meta in db.q("select e.cid, e.t0, g.meta from entries e join gecko g on g.cid=e.cid where g.meta is not null"):
        addr = ((json.loads(meta) or {}).get("platforms") or {}).get("ethereum")
        if addr and not db.done("bq", cid):
            pairs.append((cid, addr.lower(), o2d(t0)))
    if not pairs:
        return True
    sql = BQ_SQL.read_text()
    arr = bigquery.ArrayQueryParameter("pairs", "STRUCT<cid INT64, token STRING, t0 DATE>",
                                       [bigquery.StructQueryParameter("", bigquery.ScalarQueryParameter("cid", "INT64", c),
                                        bigquery.ScalarQueryParameter("token", "STRING", a),
                                        bigquery.ScalarQueryParameter("t0", "DATE", t)) for c, a, t in pairs])
    dry = cli.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[arr], dry_run=True, use_query_cache=False))
    gb = dry.total_bytes_processed / 1e9
    log("BigQuery dry run: %.0f GB for %d tokens" % (gb, len(pairs)))
    if gb > max_gb and not force:
        log("refusing: exceeds max_gb; rerun with --force-bq or fewer tokens"); return True
    for r in cli.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[arr])).result():
        db.x("insert or replace into extras values(?,?,?)", (r["cid"], "onchain_eth", json.dumps({k: (float(v) if v is not None else None) for k, v in r.items() if k != "cid"})))
        db.mark("bq", r["cid"])
    db.commit()
    return True


def run_dune(db, cl, budget):
    """Executes saved Dune queries (create them from sql/dune_*.sql, put ids in env DUNE_QUERY_IDS=holders:123,activity:456)."""
    k = key("DUNE_API_KEY")
    ids = dict(x.split(":") for x in key("DUNE_QUERY_IDS").split(",") if ":" in x)
    if not k or not ids:
        log("Dune not configured; skipping"); return True
    import requests, time
    h = {"X-Dune-API-Key": k}
    for name, qid in ids.items():
        if db.done("dune", name):
            continue
        ex = requests.post("https://api.dune.com/api/v1/query/%s/execute" % qid, headers=h, json={}, timeout=60).json()["execution_id"]
        while True:
            st = requests.get("https://api.dune.com/api/v1/execution/%s/status" % ex, headers=h, timeout=60).json()
            if st.get("state") in ("QUERY_STATE_COMPLETED", "QUERY_STATE_FAILED", "QUERY_STATE_CANCELLED"):
                break
            time.sleep(10)
        if st.get("state") == "QUERY_STATE_COMPLETED":
            res = requests.get("https://api.dune.com/api/v1/execution/%s/results" % ex, headers=h, timeout=120).json()
            for row in res["result"]["rows"]:
                if row.get("cid") is not None:
                    db.x("insert or replace into extras values(?,?,?)", (int(row["cid"]), "dune_" + name, json.dumps(row)))
        db.mark("dune", name); db.commit()
    return True


def blockscout_now(cl, address, base="https://eth.blockscout.com"):
    """Current holders/transfers counters (EVM tokens). Valid as point-in-time only for the live scanner."""
    j = cl.get("%s/api/v2/tokens/%s/counters" % (base, address)) or {}
    return dict(holders=float(j["token_holders_count"]) if j.get("token_holders_count") else None,
                transfers=float(j["transfers_count"]) if j.get("transfers_count") else None)
