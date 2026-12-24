"""DEX universe via GeckoTerminal public API (free, no key, ~30 calls/min): every day record the newest pools and the busiest pools on
many chains = a point-in-time universe of tokens that exist on DEXes long before any CEX/CMC listing (incl. tokens CMC never ranks).
Then pull daily OHLCV per pool (liquidity-filtered) so outcomes can be measured. Starts accumulating from the day you enable it."""
import json, time, zlib
from ..util import today, d2o, log, ts2o

API = "https://api.geckoterminal.com/api/v2"
NETS = ["eth", "bsc", "solana", "base", "arbitrum", "polygon_pos", "avax", "optimism", "ton", "sui-network", "tron", "blast", "linea",
        "mantle", "scroll", "zksync", "sei-network", "berachain", "abstract", "hyperevm", "ronin", "cronos", "fantom", "pulsechain"]
KINDS = {"new": ("new_pools", 10), "top": ("pools", 10), "trend": ("trending_pools", 1)}


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_pools(j, net, day, kind):
    rows = []
    for it in (j or {}).get("data", []) or []:
        a = it.get("attributes") or {}
        base = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
        base = base.split("_", 1)[1] if "_" in base else base
        tx = (a.get("transactions") or {}).get("h24") or {}
        rows.append((day, net, a.get("address"), base, a.get("name"), a.get("pool_created_at"), _f(a.get("base_token_price_usd")),
                     _f(a.get("reserve_in_usd")), _f(a.get("fdv_usd")), _f(a.get("market_cap_usd")), _f((a.get("volume_usd") or {}).get("h24")),
                     (tx.get("buys") or 0) + (tx.get("sells") or 0), tx.get("buyers") or 0, kind))
    return [r for r in rows if r[2]]


def run_dex_snapshot(db, cl, budget):
    day = today()
    for net in NETS:
        for kind, (path, pages) in KINDS.items():
            for page in range(1, pages + 1):
                key = "%d:%s:%s:%d" % (day, net, kind, page)
                if db.done("dexsnap", key):
                    continue
                if budget.over():
                    return False
                j = cl.get("%s/networks/%s/%s" % (API, net, path), params=dict(page=page))
                rows = parse_pools(j, net, day, kind)
                if rows:
                    db.many("insert or replace into dex_pools values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                db.mark("dexsnap", key, str(len(rows))); db.commit()
                if len(rows) < 20:   # last page for this list
                    break
    return True


def run_dex_ohlcv(db, cl, budget, min_liq=10_000, refresh_days=7):
    day = today()
    todo = db.q("""select p.net, p.pool, max(p.liq) l, min(p.created) from dex_pools p left join dex_ohlcv o on o.net=p.net and o.pool=p.pool
                   where p.liq>=? and (o.pool is null or o.upd < ?) group by p.net, p.pool order by min(p.created) desc""", (min_liq, day - refresh_days))
    for n, (net, pool, liq, created) in enumerate(todo):
        if budget.over():
            return False
        j = cl.get("%s/networks/%s/pools/%s/ohlcv/day" % (API, net, pool), params=dict(aggregate=1, limit=1000, currency="usd"))
        lst = (((j or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        if lst:
            lst = sorted(lst, key=lambda x: x[0])
            db.x("insert or replace into dex_ohlcv values(?,?,?,?)", (net, pool, day, zlib.compress(json.dumps(lst).encode())))
        elif cl.status == 404:
            db.x("insert or replace into dex_ohlcv values(?,?,?,?)", (net, pool, day, zlib.compress(b"[]")))
        if n % 100 == 0:
            db.commit(); log("dex ohlcv", n, "/", len(todo))
    db.commit()
    return True


GOPLUS = "https://api.gopluslabs.io/api/v1"
EVM_IDS = {"eth": 1, "bsc": 56, "polygon_pos": 137, "arbitrum": 42161, "base": 8453, "optimism": 10, "avax": 43114}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _flag(x):
    return None if x in (None, "") else int(str(x) in ("1", "true", "True"))


def parse_goplus(rec):
    """works for EVM (token_security) and Solana (solana/token_security) records; unknown fields stay None"""
    hs = [_num(h.get("percent")) for h in (rec.get("holders") or []) if isinstance(h, dict)]
    hs = [h for h in hs if h is not None]
    return dict(holders=int(_num(rec.get("holder_count")) or 0) or None, top1=hs[0] if hs else None, top10=sum(hs[:10]) if hs else None,
                lp=len(rec.get("lp_holders") or []) or None, honeypot=_flag(rec.get("is_honeypot")), buy=_num(rec.get("buy_tax")), sell=_num(rec.get("sell_tax")),
                mint=_flag(rec.get("is_mintable", rec.get("mintable"))), owner=_num(rec.get("owner_percent")), creator=_num(rec.get("creator_percent")))


def run_dex_holders(db, cl, budget, min_liq=5_000):
    """From today on: holder count, concentration and contract-risk flags for every token that appears in today's pool lists (point-in-time, free)."""
    day = today()
    todo = db.q("""select p.net, p.base, max(p.liq) from dex_pools p where p.day=? and p.liq>=? and p.base is not null
                   and not exists (select 1 from dex_holders h where h.day=p.day and h.net=p.net and h.token=p.base)
                   group by p.net, p.base order by max(p.liq) desc""", (day, min_liq))
    for n, (net, token, liq) in enumerate(todo):
        if budget.over():
            return False
        if net == "solana":
            url, key_ = GOPLUS + "/solana/token_security", token
        elif net in EVM_IDS:
            url, key_ = "%s/token_security/%d" % (GOPLUS, EVM_IDS[net]), token.lower()
        else:
            continue
        j = cl.get(url, params=dict(contract_addresses=token))
        rec = ((j or {}).get("result") or {}).get(key_) or ((j or {}).get("result") or {}).get(token)
        if not rec:
            continue
        r = parse_goplus(rec)
        db.x("insert or replace into dex_holders values(?,?,?,?,?,?,?,?,?,?,?,?,?)", (day, net, token, r["holders"], r["top1"], r["top10"], r["lp"], r["honeypot"],
                                                                                    r["buy"], r["sell"], r["mint"], r["owner"], r["creator"]))
        if n % 100 == 0:
            db.commit(); log("dex holders", n, "/", len(todo))
    db.commit()
    return True
