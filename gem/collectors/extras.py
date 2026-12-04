"""Regime series (Fear&Greed, CoinMetrics community BTC/ETH on-chain) + per-coin extras:
GitHub point-in-time activity, GoPlus contract risk (current), Google Trends (optional), Santiment (current, optional)."""
import json, datetime as dt
from ..config import key
from ..util import ts2o, d2o, o2d, log, norm


def run_regime(db, cl, budget):
    if not db.done("regime", "fng"):
        j = cl.get("https://api.alternative.me/fng/", params=dict(limit=0, format="json")) or {}
        db.many("insert or replace into regime values(?,?,?)", [(ts2o(x["timestamp"]), "fng", float(x["value"])) for x in j.get("data", [])])
        db.mark("regime", "fng")
    for asset in ("btc", "eth"):
        if db.done("regime", "cm_" + asset):
            continue
        for metric in ("AdrActCnt", "TxCnt", "FeeTotUSD", "CapMVRVCur", "NVTAdj", "SplyAdrBalUSD100K", "FlowInExUSD", "FlowOutExUSD"):
            j = cl.get("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics",
                       params=dict(assets=asset, metrics=metric, frequency="1d", page_size=10000, start_time="2013-01-01"))
            rows = [(d2o(x["time"][:10]), "cm_%s_%s" % (asset, metric), float(x[metric])) for x in (j or {}).get("data", []) if x.get(metric) not in (None, "")]
            db.many("insert or replace into regime values(?,?,?)", rows)
        db.mark("regime", "cm_" + asset)
    db.commit()
    return True


def _count(cl, url, params, h):
    j, hd = cl.get(url, params=dict(params, per_page=1), headers=h, want_headers=True)
    if j is None:
        return None
    link = (hd or {}).get("Link", "")
    if 'rel="last"' in link:
        import re
        m = re.search(r'[?&]page=(\d+)>; rel="last"', link)
        if m:
            return int(m.group(1))
    return len(j) if isinstance(j, list) else None


def run_github(db, cl, budget):
    tok = key("GH_PAT") or key("GITHUB_TOKEN")
    h = {"Accept": "application/vnd.github+json"}
    if tok:
        h["Authorization"] = "Bearer " + tok
    rows = db.q("select e.cid, e.t0, g.meta from entries e join gecko g on g.cid=e.cid where g.meta is not null")
    for n, (cid, t0, meta) in enumerate(rows):
        if db.done("github", cid):
            continue
        if budget.over():
            return False
        repos = (json.loads(meta) or {}).get("repos") or []
        repo = next((r.split("github.com/")[1].strip("/") for r in repos if "github.com/" in r and r.split("github.com/")[1].count("/") >= 1), None)
        if repo:
            repo = "/".join(repo.split("/")[:2])
            info = cl.get("https://api.github.com/repos/" + repo, headers=h)
            if info:
                u = "https://api.github.com/repos/%s/commits" % repo
                iso = lambda o: o2d(o) + "T00:00:00Z"
                pre = _count(cl, u, dict(until=iso(t0)), h)
                c90 = _count(cl, u, dict(since=iso(t0 - 90), until=iso(t0)), h)
                contrib = _count(cl, "https://api.github.com/repos/%s/contributors" % repo, dict(anon=1), h)
                db.x("insert or replace into github values(?,?,?,?,?,?,?)",
                     (cid, repo, d2o(info["created_at"]), pre, c90, contrib, info.get("stargazers_count")))
        db.mark("github", cid, repo or "none")
        if n % 50 == 0:
            db.commit(); log("github", n, "/", len(rows))
    db.commit()
    return True


CHAIN_ID = {"ethereum": 1, "binance-smart-chain": 56, "polygon-pos": 137, "arbitrum-one": 42161, "base": 8453,
            "optimistic-ethereum": 10, "avalanche": 43114}


def run_goplus(db, cl, budget):
    """Current contract-risk flags (honeypot, mint, tax, owner...). Leaky for history, valid for the live scanner."""
    for cid, meta in db.q("select g.cid, g.meta from gecko g join entries e on e.cid=g.cid where g.meta is not null"):
        if db.done("goplus", cid):
            continue
        if budget.over():
            return False
        pl = (json.loads(meta) or {}).get("platforms") or {}
        for chain, addr in pl.items():
            if chain in CHAIN_ID and addr:
                j = cl.get("https://api.gopluslabs.io/api/v1/token_security/%d" % CHAIN_ID[chain], params=dict(contract_addresses=addr)) or {}
                r = (j.get("result") or {}).get(addr.lower())
                if r:
                    keep = {k: r.get(k) for k in ("is_honeypot", "is_mintable", "is_open_source", "is_proxy", "buy_tax", "sell_tax",
                                                  "holder_count", "lp_holder_count", "owner_percent", "creator_percent", "is_blacklisted", "can_take_back_ownership")}
                    db.x("insert or replace into extras values(?,?,?)", (cid, "goplus", json.dumps(keep)))
                    break
        db.mark("goplus", cid)
    db.commit()
    return True


def run_trends(db, cl, budget):
    """Google Trends search interest in the 90d before t0 (optional: pip install pytrends; flaky/rate-limited)."""
    from ..config import key as _k
    if _k("ENABLE_TRENDS") != "1":
        log("trends disabled (set ENABLE_TRENDS=1 to enable; Google rate-limits it heavily)"); return True
    try:
        from pytrends.request import TrendReq
    except ImportError:
        log("pytrends not installed; skipping trends"); return True
    import time
    py = TrendReq(hl="en-US", tz=0, retries=3, backoff_factor=1.0)
    for cid, t0, name in db.q("select e.cid, e.t0, c.name from entries e join coins c on c.cid=e.cid where e.t0>=?", (d2o("2015-01-01"),)):
        if db.done("trends", cid):
            continue
        if budget.over():
            return False
        try:
            py.build_payload([name], timeframe="%s %s" % (o2d(t0 - 120), o2d(t0)))
            df = py.interest_over_time()
            v = [float(x) for x in df[name].tolist()] if len(df) else []
            if v:
                db.x("insert or replace into extras values(?,?,?)", (cid, "trends", json.dumps(dict(mean=sum(v) / len(v), last=v[-1], max=max(v)))))
        except Exception as e:
            log("trends err", str(e)[:60]); time.sleep(30)
        db.mark("trends", cid); time.sleep(6)
    db.commit()
    return True


def run_santiment(db, cl, budget):
    """Current social volume / dev activity for live candidates only (free tier has history restrictions)."""
    k = key("SANTIMENT_API_KEY")
    if not k:
        return True
    q = '{ getMetric(metric:"social_volume_total"){ timeseriesData(slug:"%s", from:"utc_now-30d", to:"utc_now", interval:"1d"){ value } } }'
    import requests
    for cid, slug in db.q("select e.cid, c.slug from entries e join coins c on c.cid=e.cid where e.t0>?", (d2o("2025-01-01"),)):
        if db.done("santiment", cid):
            continue
        try:
            r = requests.post("https://api.santiment.net/graphql", json={"query": q % slug}, headers={"Authorization": "Apikey " + k}, timeout=60).json()
            v = [x["value"] for x in r["data"]["getMetric"]["timeseriesData"]]
            db.x("insert or replace into extras values(?,?,?)", (cid, "santiment", json.dumps(dict(social_30d=sum(v), social_last=v[-1] if v else None))))
        except Exception:
            pass
        db.mark("santiment", cid)
    db.commit()
    return True
