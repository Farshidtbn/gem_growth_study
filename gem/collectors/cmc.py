"""CoinMarketCap: survivorship-free weekly top-1000 snapshots (2013->now) + per-coin daily history.
Uses CMC's public *unofficial* data-api (no key). Endpoints can change: run `python run.py check` first.
Fallbacks: HTML /historical/ page (__NEXT_DATA__), CryptoCompare daily history (free key)."""
import json, re, statistics
from ..config import P, key
from ..util import d2o, o2d, o2ts, ts2o, log, today

HIST = "https://api.coinmarketcap.com/data-api/v3/cryptocurrency/listings/historical"
COIN = "https://api.coinmarketcap.com/data-api/v3.1/cryptocurrency/historical"
_interval = {"v": None}


def _row(it, day):
    qs = it.get("quotes") or ([dict(name="USD", **(it.get("quote") or {}).get("USD", {}))] if it.get("quote") else [])
    q = next((x for x in qs if x.get("name") == "USD"), qs[0] if qs else {})
    price = q.get("price")
    mcap = q.get("marketCap") or q.get("selfReportedMarketCap")
    circ = it.get("circulatingSupply") or it.get("selfReportedCirculatingSupply")
    if not mcap and price and circ:
        mcap = price * circ
    if not price or it.get("id") is None:
        return None
    return (day, int(it["id"]), it.get("symbol"), it.get("name"), it.get("slug"), it.get("cmcRank") or it.get("rank"),
            price, q.get("volume24h"), mcap, circ, it.get("maxSupply"), it.get("marketPairCount"))


def fetch_snapshot(cl, day, start=1, depth=1000):
    out, ds = [], o2d(day)
    while start <= depth:           # follow the real page size (the API may cap it below 200)
        j = cl.get(HIST, params=dict(convertId=2781, date=ds, limit=200, start=start))
        data = (j or {}).get("data")
        if isinstance(data, dict):
            data = data.get("cryptoCurrencyList") or data.get("data")
        if not data:
            break
        out += [r for r in (_row(it, day) for it in data) if r]
        start += len(data)
    return out or (fetch_snapshot_html(cl, day) if start == 1 else [])


def fetch_snapshot_html(cl, day):
    t = cl.get("https://coinmarketcap.com/historical/%s/" % o2d(day).replace("-", ""), as_text=True)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t or "", re.S)
    if not m:
        return []
    try:
        j = json.loads(m.group(1))
    except Exception:
        return []
    found = []

    def walk(o):
        if isinstance(o, dict):
            if "slug" in o and "symbol" in o and ("quotes" in o or "quote" in o):
                found.append(o); return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(j)
    return [r for r in (_row(it, day) for it in found) if r]


def run_snapshots(db, cl, budget):
    d, end, fails = d2o(P["start_date"]), today(), 0
    while d <= end:
        if not db.done("snap2", d):
            if budget.over():
                return False
            rows = fetch_snapshot(cl, d)
            if rows:
                db.many("insert or replace into snapshots values(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                db.mark("snap2", d, str(len(rows))); db.commit(); fails = 0
                if d % 28 == 0:
                    log("snapshot", o2d(d), len(rows))
            else:
                fails += 1
                if fails >= 6:
                    raise RuntimeError("CMC snapshot endpoint returns nothing (blocked or changed). Run `python run.py check`.")
        d += P["snapshot_step_days"]
    # deep pass: ranks 1001..snapshot_depth (point-in-time universe below the top 1000)
    d, deep_fails = d2o(P["start_date"]), 0
    while d <= end and P["snapshot_depth"] > 1000 and deep_fails < 6:
        if not db.done("snapdeep", d):
            if budget.over():
                db.build_coins(); return False
            rows = fetch_snapshot(cl, d, start=1001, depth=P["snapshot_depth"])
            if rows:
                db.many("insert or replace into snapshots values(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                db.mark("snapdeep", d, str(len(rows))); db.commit(); deep_fails = 0
            elif cl.status == 0:
                deep_fails += 1
                if deep_fails >= 6:
                    log("deep snapshots (rank>1000) not available from this endpoint; continuing with the top 1000 only")
            else:
                db.mark("snapdeep", d, "0"); db.commit()
        d += P["snapshot_step_days"]
    db.build_coins()
    return True


def _parse_day(x):
    return d2o(x[:10]) if isinstance(x, str) else ts2o(x)


def fetch_history(cl, cid, d_from, d_to):
    rows, s = {}, d_from
    while s <= d_to:
        e = min(s + P["hist_chunk_days"], d_to)
        j = None
        for itv in ([_interval["v"]] if _interval["v"] else ["1d", "daily"]):
            j = cl.get(COIN, params=dict(id=cid, convertId=2781, timeStart=o2ts(s), timeEnd=o2ts(e) + 86400, interval=itv))
            if ((j or {}).get("data") or {}).get("quotes"):
                _interval["v"] = itv
                break
        for q in (((j or {}).get("data") or {}).get("quotes") or []):
            x = q.get("quote") or {}
            ts = x.get("timestamp") or q.get("timeClose") or q.get("timeOpen")
            if ts is None or not x.get("close"):
                continue
            day = _parse_day(ts)
            rows[day] = [day, x.get("open"), x.get("high"), x.get("low"), x["close"], x.get("volume"), x.get("marketCap")]
        s = e + 1
    return [rows[k] for k in sorted(rows)]


def fetch_cryptocompare(cl, db, cid, symbol):
    """Fallback daily history by symbol; accepted only if price level agrees with CMC snapshots (symbol collisions)."""
    k = key("CRYPTOCOMPARE_API_KEY")
    j = cl.get("https://min-api.cryptocompare.com/data/v2/histoday",
               params=dict(fsym=symbol, tsym="USD", allData="true"), headers={"authorization": "Apikey " + k} if k else None)
    data = ((j or {}).get("Data") or {}).get("Data") or []
    rows = [[ts2o(r["time"]), r["open"], r["high"], r["low"], r["close"], r.get("volumeto"), None]
            for r in data if r.get("close")]
    snap = {d: p for d, p in db.q("select day, price from snapshots where cid=?", (cid,))}
    ratios = [snap[r[0]] / r[4] for r in rows if r[0] in snap and r[4] > 0]
    if len(ratios) < 3 or not (0.5 < statistics.median(ratios) < 2.0):
        return []
    return rows


def run_prices(db, cl, budget):
    todo = db.q("select cid, symbol, first_day, last_day from coins where best_rank<=? order by best_rank", (P["max_universe_rank"],))
    fails = 0
    for n, (cid, sym, a, b) in enumerate(todo):
        if db.done("prices", cid):
            continue
        if budget.over():
            return False
        rows = fetch_history(cl, cid, a - 30, min(b + 14, today()))
        if not rows and cl.status == 0:   # network/blocked, not "no data": do not mark as done
            fails += 1
            if fails >= 8:
                raise RuntimeError("CMC history endpoint keeps failing (blocked or changed). Run `python run.py check`.")
            continue
        fails = 0
        src = "cmc"
        if len(rows) < 20 and sym:
            rows, src = fetch_cryptocompare(cl, db, cid, sym), "cryptocompare"
        if rows:
            db.put_prices(cid, rows, src)
        db.mark("prices", cid, "%s:%d" % (src, len(rows)))
        if n % 25 == 0:
            db.commit(); log("prices", n, "/", len(todo))
    db.commit()
    return True
