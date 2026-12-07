import hashlib, json, time
import requests
from urllib.parse import urlparse
from .util import log

# minimum seconds between calls per host (polite + under free-tier limits)
RATES = {"api.coinmarketcap.com": 0.9, "coinmarketcap.com": 1.5, "api.coingecko.com": 2.3, "pro-api.coingecko.com": 0.25,
         "min-api.cryptocompare.com": 0.12, "api.llama.fi": 0.3, "stablecoins.llama.fi": 0.3, "coins.llama.fi": 0.3,
         "api.github.com": 0.75, "api.binance.com": 0.1, "fapi.binance.com": 0.1, "www.binance.com": 0.5,
         "www.okx.com": 0.25, "api.bybit.com": 0.25, "api.upbit.com": 0.15, "api.exchange.coinbase.com": 0.25,
         "community-api.coinmetrics.io": 0.6, "api.gopluslabs.io": 1.2, "api.dune.com": 1.0, "api.santiment.net": 1.0,
         "api.alternative.me": 1.0, "api.geckoterminal.com": 2.2, "api.covalenthq.com": 0.3}


class Client:
    def __init__(self, db):
        self.db = db
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "Mozilla/5.0 (compatible; gem-growth-study/1.0; research)"
        self.last = {}
        self.status = None   # status of the last request; 0 = gave up after retries

    def _wait(self, host):
        gap = RATES.get(host, 0.5) - (time.time() - self.last.get(host, 0))
        if gap > 0:
            time.sleep(gap)
        self.last[host] = time.time()

    def get(self, url, params=None, headers=None, cache_ttl=None, retries=6, as_text=False, want_headers=False):
        host = urlparse(url).netloc
        k = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
        if cache_ttl:
            r = self.db.q("select ts, body from http_cache where k=?", (k,))
            if r and time.time() - r[0][0] < cache_ttl:
                return r[0][1] if as_text else json.loads(r[0][1])
        for a in range(retries):
            self._wait(host)
            try:
                r = self.s.get(url, params=params, headers=headers, timeout=60)
            except Exception as e:  # network hiccup
                log("net error", host, str(e)[:80]); time.sleep(2 ** a); continue
            self.status = r.status_code
            if r.status_code == 200:
                if cache_ttl:
                    self.db.x("insert or replace into http_cache values(?,?,?)", (k, time.time(), r.text))
                if as_text:
                    return r.text
                try:
                    j = r.json()
                except Exception:
                    return (None, r.headers) if want_headers else None
                return (j, r.headers) if want_headers else j
            if r.status_code in (400, 404, 422):
                return (None, r.headers) if want_headers else None
            wait = float(r.headers.get("Retry-After", 0) or 0) or min(120, 3 * 2 ** a)
            log("HTTP", r.status_code, host, "retry in", wait)
            time.sleep(wait)
        log("giving up", url[:100]); self.status = 0
        return (None, {}) if want_headers else None
