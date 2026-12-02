"""Exchange listing dates from public endpoints (no keys): Binance spot (first daily kline) + futures onboardDate +
announcement dates, OKX listTime, Bybit launchTime, Upbit (first monthly candle), Coinbase (walk-back candles).
Only currently-listed symbols are visible via exchangeInfo-type endpoints; delisted ones are a known gap."""
import re
from ..util import ts2o, d2o, today, log


def _ins(db, rows):
    db.many("insert into listings values(?,?,?,?,?)", rows)


def _strip(sym):
    return re.sub(r"^(1000000|1000|1M)", "", (sym or "").upper())


def run_exchanges(db, cl, budget):
    def once(name):
        return not db.done("exch", name)
    if once("binance_spot"):
        j = cl.get("https://api.binance.com/api/v3/exchangeInfo") or {}
        bases = {}
        for s in j.get("symbols", []):
            if s.get("quoteAsset") in ("USDT", "BTC", "ETH", "BUSD", "BNB", "USDC", "FDUSD"):
                pref = {"USDT": 0, "BTC": 1}.get(s["quoteAsset"], 2)
                if s["baseAsset"] not in bases or pref < bases[s["baseAsset"]][0]:
                    bases[s["baseAsset"]] = (pref, s["symbol"])
        rows = []
        for base, (_, sym) in bases.items():
            if budget.over():
                return False
            k = cl.get("https://api.binance.com/api/v3/klines", params=dict(symbol=sym, interval="1d", startTime=0, limit=1))
            if k:
                rows.append(("binance", "spot", _strip(base), ts2o(k[0][0]), "first_kline"))
        _ins(db, rows); db.mark("exch", "binance_spot"); db.commit(); log("binance spot", len(rows))
    if once("binance_perp"):
        j = cl.get("https://fapi.binance.com/fapi/v1/exchangeInfo") or {}
        _ins(db, [("binance", "perp", _strip(s["baseAsset"]), ts2o(s["onboardDate"]), "onboardDate")
                  for s in j.get("symbols", []) if s.get("contractType") == "PERPETUAL" and s.get("onboardDate")])
        db.mark("exch", "binance_perp"); db.commit()
    if once("binance_ann"):  # "Binance Will List X (SYM)" announcements (unofficial endpoint, best effort)
        rows = []
        for page in range(1, 40):
            j = cl.get("https://www.binance.com/bapi/composite/v1/public/cms/article/list/query",
                       params=dict(type=1, catalogId=48, pageNo=page, pageSize=50)) or {}
            arts = (((j.get("data") or {}).get("catalogs") or [{}])[0]).get("articles") or []
            if not arts:
                break
            for a in arts:
                m = re.search(r"Will List .*?\(([A-Z0-9]+)\)", a.get("title") or "")
                if m and a.get("releaseDate"):
                    rows.append(("binance", "announce", _strip(m.group(1)), ts2o(a["releaseDate"]), "announcement"))
        _ins(db, rows); db.mark("exch", "binance_ann"); db.commit()
    if once("okx"):
        rows = []
        for t in ("SPOT", "SWAP"):
            j = cl.get("https://www.okx.com/api/v5/public/instruments", params=dict(instType=t)) or {}
            for s in j.get("data", []):
                lt = s.get("listTime")
                base = s.get("baseCcy") or (s.get("instId", "").split("-")[0])
                if lt and base:
                    rows.append(("okx", "spot" if t == "SPOT" else "perp", _strip(base), ts2o(lt), "listTime"))
        _ins(db, rows); db.mark("exch", "okx"); db.commit()
    if once("bybit"):
        j = cl.get("https://api.bybit.com/v5/market/instruments-info", params=dict(category="linear", limit=1000)) or {}
        _ins(db, [("bybit", "perp", _strip(s.get("baseCoin")), ts2o(s["launchTime"]), "launchTime")
                  for s in (j.get("result") or {}).get("list", []) if s.get("launchTime") and s.get("baseCoin")])
        db.mark("exch", "bybit"); db.commit()
    if once("upbit"):
        mk = cl.get("https://api.upbit.com/v1/market/all") or []
        seen, rows = set(), []
        for m in mk:
            if not m["market"].startswith("KRW-"):
                continue
            base = m["market"][4:]
            if budget.over():
                return False
            c = cl.get("https://api.upbit.com/v1/candles/months", params=dict(market=m["market"], count=200)) or []
            if c and base not in seen:
                seen.add(base)
                rows.append(("upbit", "spot", _strip(base), d2o(min(x["candle_date_time_utc"] for x in c)[:10]), "first_month_candle"))
        _ins(db, rows); db.mark("exch", "upbit"); db.commit(); log("upbit", len(rows))
    if once("coinbase"):
        prods = cl.get("https://api.exchange.coinbase.com/products") or []
        seen, rows = set(), []
        for p in prods:
            b = p.get("base_currency")
            if not b or b in seen or p.get("quote_currency") != "USD":
                continue
            seen.add(b)
            if budget.over():
                return False
            end, first = today(), None
            for _ in range(14):  # 14 x 300 days walk-back
                import datetime as dt
                s_, e_ = dt.date.fromordinal(end - 299).isoformat(), dt.date.fromordinal(end).isoformat()
                c = cl.get("https://api.exchange.coinbase.com/products/%s/candles" % p["id"], params=dict(start=s_, end=e_, granularity=86400))
                if not c:
                    break
                first = min(x[0] for x in c); end -= 300
            if first:
                rows.append(("coinbase", "spot", _strip(b), ts2o(first), "first_candle"))
        _ins(db, rows); db.mark("exch", "coinbase"); db.commit()
    return True
