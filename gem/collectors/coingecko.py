"""CoinGecko (free Demo key): id mapping (active + inactive/delisted coins), categories, platforms/contracts,
GitHub repos, genesis date, developer & community data (current values -> flagged 'static/leaky' in analysis)."""
import json
from ..config import key
from ..util import norm, log


def _base():
    k = key("COINGECKO_API_KEY")
    if key("COINGECKO_PRO") == "1":
        return "https://pro-api.coingecko.com/api/v3", {"x-cg-pro-api-key": k}
    return "https://api.coingecko.com/api/v3", ({"x-cg-demo-api-key": k} if k else {})


def run_gecko(db, cl, budget):
    base, h = _base()
    lst = []
    for status in ("active", "inactive"):
        part = cl.get(base + "/coins/list", params=dict(include_platform="true", status=status), headers=h, cache_ttl=86400 * 5)
        lst += part or []
    by_key, by_id = {}, {}
    for g in lst:
        by_key[((g.get("symbol") or "").lower(), norm(g.get("name")))] = g["id"]
        by_id[g["id"]] = g
    coins = db.q("select cid, symbol, name, slug, best_rank from coins where best_rank<=1000 order by best_rank")
    for cid, sym, name, slug, _ in coins:
        if db.q("select 1 from gecko where cid=?", (cid,)):
            continue
        gid = by_key.get(((sym or "").lower(), norm(name))) or (slug if slug in by_id else None)
        db.x("insert or ignore into gecko values(?,?,?)", (cid, gid, None))
    db.commit()
    todo = db.q("select g.cid, g.gid from gecko g join entries e on e.cid=g.cid join coins c on c.cid=g.cid where g.gid is not null and g.meta is null order by c.best_rank")
    fails = 0
    for n, (cid, gid) in enumerate(todo):
        if budget.over():
            return False
        j = cl.get(base + "/coins/" + gid, params=dict(localization="false", tickers="false", market_data="false",
                   community_data="true", developer_data="true", sparkline="false"), headers=h)
        if j:
            keep = {k: j.get(k) for k in ("categories", "platforms", "asset_platform_id", "genesis_date", "hashing_algorithm",
                                           "public_notice", "additional_notices", "sentiment_votes_up_percentage",
                                           "developer_data", "community_data", "public_interest_stats")}
            keep["repos"] = ((j.get("links") or {}).get("repos_url") or {}).get("github") or []
            keep["homepage"] = ((j.get("links") or {}).get("homepage") or [""])[0]
            db.x("update gecko set meta=? where cid=?", (json.dumps(keep), cid))
            fails = 0
        elif cl.status == 404:
            db.x("update gecko set meta='{}' where cid=?", (cid,))
        else:  # rate limit / monthly cap / outage: stop and resume on the next run instead of storing empty meta
            fails += 1
            if fails >= 5:
                log("CoinGecko keeps failing (monthly cap of the Demo plan?). Resume later."); db.commit(); return False
        if n % 40 == 0:
            db.commit(); log("gecko", n, "/", len(todo))
    db.commit()
    return True
