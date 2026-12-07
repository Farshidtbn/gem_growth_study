"""GoldRush (Covalent) token holders at the entry date: holder count, top-1/top-10 share, and holders 30 days earlier (growth).
Free trial = 14 days with 25,000 credits; cost 0.02 credits per holder returned, so a 20-holder page is ~0.4 credits.
Past dates work on: Ethereum, BNB Smart Chain, Base, Polygon, Optimism, Gnosis. Needs GOLDRUSH_API_KEY."""
import json
from ..config import key
from ..util import o2d, log

API = "https://api.covalenthq.com/v1"
CHAINS = [("ethereum", "eth-mainnet"), ("binance-smart-chain", "bsc-mainnet"), ("base", "base-mainnet"),
          ("polygon-pos", "matic-mainnet"), ("optimistic-ethereum", "optimism-mainnet"), ("xdai", "gnosis-mainnet")]
BURN = {"0x0000000000000000000000000000000000000000", "0x000000000000000000000000000000000000dead"}


def holders_at(cl, chain, addr, date, headers, size=20):
    """returns (total_holders, top1_share, top10_share) ; shares None when the list is not sorted by balance or supply unknown"""
    j = cl.get("%s/%s/tokens/%s/token_holders_v2/" % (API, chain, addr), params={"date": date, "page-size": size, "page-number": 0}, headers=headers)
    d = (j or {}).get("data") or {}
    items = d.get("items") or []
    total = (d.get("pagination") or {}).get("total_count")
    if total is None:
        return None, None, None
    bals, supply = [], 0
    for it in items:
        try:
            supply = int(it.get("total_supply") or supply)
            if (it.get("address") or "").lower() not in BURN:
                bals.append(int(it.get("balance") or 0))
        except (TypeError, ValueError):
            continue
    ordered = bals == sorted(bals, reverse=True)
    if not supply or not bals or not ordered:
        return total, None, None
    return total, bals[0] / supply, sum(bals[:10]) / supply


def run_goldrush(db, cl, budget):
    k = key("GOLDRUSH_API_KEY")
    if not k:
        log("GOLDRUSH_API_KEY missing; skipping GoldRush"); return True
    h = {"Authorization": "Bearer " + k}
    rows = db.q("select e.cid, e.t0, g.meta from entries e join gecko g on g.cid=e.cid where g.meta is not null order by e.t0 desc")
    fails = 0
    for n, (cid, t0, meta) in enumerate(rows):
        if db.done("goldrush", cid):
            continue
        if budget.over():
            return False
        pl = (json.loads(meta) or {}).get("platforms") or {}
        pick = next(((c, pl[g]) for g, c in CHAINS if pl.get(g, "").startswith("0x")), None)
        if not pick:
            db.mark("goldrush", cid, "no-chain"); continue
        chain, addr = pick
        tot, t1, t10 = holders_at(cl, chain, addr, o2d(t0), h)
        if tot is None:
            if cl.status in (400, 404):
                db.mark("goldrush", cid, "none"); continue
            fails += 1
            if fails >= 4:
                log("GoldRush keeps failing (credits used up? status %s). Stopping this stage." % cl.status); db.commit(); return True
            continue
        fails = 0
        tot30, _, _ = holders_at(cl, chain, addr, o2d(t0 - 30), h, size=1)
        old = db.q("select v from extras where cid=? and k='onchain_eth'", (cid,))
        row = json.loads(old[0][0]) if old else {}
        row.update(holders=float(tot), top1_share=t1, top10_share=t10, holders_30d_ago=float(tot30) if tot30 is not None else None, src_chain=chain)
        db.x("insert or replace into extras values(?,?,?)", (cid, "onchain_eth", json.dumps(row)))
        db.mark("goldrush", cid, chain)
        if n % 50 == 0:
            db.commit(); log("goldrush", n, "/", len(rows))
    db.commit()
    return True
