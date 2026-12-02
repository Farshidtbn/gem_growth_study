"""DefiLlama (free, no key): protocol/chain TVL history, fees, revenue, DEX volume, fundraising rounds,
plus market-wide regime series (total DeFi TVL, stablecoin supply)."""
import json
from collections import defaultdict
from ..util import norm, ts2o, log

API = "https://api.llama.fi"


def _series(j, key_name):
    out = {}
    for p in (j or {}).get("totalDataChart") or []:
        out[ts2o(p[0])] = p[1]
    return out


def run_llama(db, cl, budget):
    protos = cl.get(API + "/protocols", cache_ttl=86400) or []
    chains = cl.get(API + "/v2/chains", cache_ttl=86400) or []
    known = {r[0] for r in db.q("select cid from coins")}
    m = defaultdict(lambda: {"slugs": [], "kind": "protocol", "cat": ""})
    for p in protos:
        try:
            cid = int(p.get("cmcId"))
        except (TypeError, ValueError):
            continue
        if cid in known and p.get("slug"):
            m[cid]["slugs"].append(p["slug"]); m[cid]["cat"] = p.get("category") or m[cid]["cat"]
    chain_of = {}
    for c in chains:
        try:
            cid = int(c.get("cmcId"))
        except (TypeError, ValueError):
            continue
        if cid in known and c.get("name"):
            chain_of[cid] = c["name"]; m[cid]["kind"] = "chain+protocol" if m[cid]["slugs"] else "chain"; m[cid]["cat"] = m[cid]["cat"] or "Chain"
    for cid, v in m.items():
        db.x("insert or replace into llama_map values(?,?,?,?)", (cid, v["kind"], json.dumps(v["slugs"]), v["cat"]))
    db.commit()
    for n, (cid, v) in enumerate(sorted(m.items())):
        if db.done("llama", cid):
            continue
        if budget.over():
            return False
        tvl, fees, rev, dex = defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(float)
        for slug in v["slugs"]:
            j = cl.get(API + "/protocol/" + slug) or {}
            for p in j.get("tvl") or []:
                tvl[ts2o(p["date"])] += p.get("totalLiquidityUSD") or 0
            for dt_, store in (("dailyFees", fees), ("dailyRevenue", rev)):
                s = _series(cl.get(API + "/summary/fees/" + slug, params=dict(dataType=dt_)), dt_)
                for d, x in s.items():
                    store[d] += x or 0
            for d, x in _series(cl.get(API + "/summary/dexs/" + slug), "dex").items():
                dex[d] += x or 0
        if cid in chain_of and not v["slugs"]:
            for p in cl.get(API + "/v2/historicalChainTvl/" + chain_of[cid]) or []:
                tvl[ts2o(p["date"])] += p.get("tvl") or 0
        days = set(tvl) | set(fees) | set(rev) | set(dex)
        db.many("insert or replace into llama values(?,?,?,?,?,?)",
                [(cid, d, tvl.get(d), fees.get(d), rev.get(d), dex.get(d)) for d in days])
        db.mark("llama", cid, str(len(days)))
        if n % 30 == 0:
            db.commit(); log("llama", n, "/", len(m))
    # fundraising rounds
    if not db.done("llama", "raises"):
        r = cl.get(API + "/raises") or {}
        rows = [(x.get("name"), ts2o(x["date"]), x.get("amount"), x.get("round"), x.get("sector"),
                 json.dumps(x.get("leadInvestors") or [])) for x in r.get("raises", []) if x.get("date")]
        db.x("delete from raises"); db.many("insert into raises values(?,?,?,?,?,?)", rows); db.mark("llama", "raises")
    # market regime
    if not db.done("llama", "regime"):
        for p in cl.get(API + "/v2/historicalChainTvl") or []:
            db.x("insert or replace into regime values(?,?,?)", (ts2o(p["date"]), "defi_tvl", p["tvl"]))
        for p in cl.get("https://stablecoins.llama.fi/stablecoincharts/all") or []:
            v = (p.get("totalCirculatingUSD") or {}).get("peggedUSD")
            if v:
                db.x("insert or replace into regime values(?,?,?)", (ts2o(p["date"]), "stable_mcap", v))
        db.mark("llama", "regime")
    db.commit()
    return True
