"""Entry detection (gem stage), point-in-time features, outcome labels, growth waves."""
import bisect, collections, json, math, re
from .config import P, ERAS
from .util import d2o, o2d, log, norm
from . import mathx as M

EPOCHS = [d2o(x) for x in ("2009-01-03", "2012-11-28", "2016-07-09", "2020-05-11", "2024-04-20")]
CYCLE_NAMES = {1: "C1 (2009-12)", 2: "C2 (2012-16)", 3: "C3 (2016-20)", 4: "C4 (2020-24)", 5: "C5 (2024-)"}
SECTORS = {"s_defi": ("decentralized-finance", "defi", "dex", "lending", "yield", "amm", "derivatives"), "s_meme": ("meme",),
           "s_gaming": ("gaming", "play-to-earn", "metaverse", "gamefi"), "s_l1": ("layer-1", "smart-contract-platform"),
           "s_l2": ("layer-2", "rollup"), "s_ai": ("artificial-intelligence", "ai-", "ai-agent"), "s_nft": ("nft",),
           "s_privacy": ("privacy",), "s_infra": ("oracle", "storage", "infrastructure", "interoperability", "data"),
           "s_exch": ("exchange-based", "centralized-exchange", "launchpad"), "s_stable": ("stablecoin",)}
LISTING_KEYS = ["binance_spot", "binance_perp", "okx_spot", "okx_perp", "bybit_perp", "upbit_spot", "coinbase_spot"]
# features used in models (point-in-time or static). Listing flags are reported separately (alive-only, see README).
MODEL_FEATS = ["ln_mcap", "ln_vol", "vol_mcap", "rank0", "ret_7", "ret_30", "ret_90", "vol_30", "dd_ath", "vol_trend", "supply_g90",
               "mcap_fdv", "pairs", "btc_ret_90", "btc_ret_365", "btc_dd", "btc_dom", "tot_g90", "fng", "stable_g90", "defi_tvl_g90",
               "cm_mvrv", "has_tvl", "ln_tvl", "tvl_g30", "ln_fees30", "mcap_tvl", "mcap_fees", "raised_ln", "n_rounds",
               "gh_commits_ln", "gh_commits90_ln", "gh_age", "has_repo", "is_token", "is_pow", "trends_mean", "trends_last",
               "oc_holders_ln", "oc_holders_g30", "oc_top10", "oc_transfers30_ln", "oc_senders30_ln", "oc_age", "dune_holders", "dune_top10"] + list(SECTORS)
REPORT_ONLY = ["age_days", "run_up_first", "n_cex0"] + ["lst_" + k for k in LISTING_KEYS]
NO_SCAN = {"age_days", "run_up_first"}


STABLE_SYMS = {"USDT", "USDC", "DAI", "BUSD", "TUSD", "USDE", "FDUSD", "USDD", "PAX", "GUSD", "USDP", "LUSD", "FRAX", "PYUSD", "EURS"}


def excluded(name, symbol):
    """wrapped / bridged / tokenized / stable assets are not independent 'gems'"""
    return bool(re.search(P["exclude_regex"], name or "")) or (symbol or "").upper() in STABLE_SYMS


def cycle_of(day):
    return bisect.bisect_right(EPOCHS, day)


def era_of(day):
    s = o2d(day)
    return next((n for n, a, b in ERAS if a <= s < b), "other")


def macro_of(day):
    return "pre-2020" if day < d2o("2020-01-01") else "2020+"


def at(days, vals, d):
    j = bisect.bisect_right(days, d) - 1
    return vals[j] if j >= 0 else None


class Data:
    def __init__(self, db, load_side=True):
        self.db = db
        self.coins = {r[0]: dict(symbol=r[1], name=r[2], slug=r[3], first=r[4], last=r[5], best=r[6]) for r in db.q("select * from coins")}
        self.snap = collections.defaultdict(list)
        tot, btcm = collections.defaultdict(float), {}
        for day, cid, rank, price, vol, mcap, circ, maxs, pairs in db.q(
                "select day,cid,rank,price,vol,mcap,circ,maxs,pairs from snapshots order by cid,day"):
            self.snap[cid].append((day, rank, price, vol, mcap, circ, maxs, pairs))
            if mcap:
                tot[day] += mcap
                if cid == 1:
                    btcm[day] = mcap
        self.data_end = max(tot) if tot else 0
        self.tot_days = sorted(tot); self.tot = [tot[d] for d in self.tot_days]
        self.dom_days = sorted(d for d in btcm if tot.get(d)); self.dom = [btcm[d] / tot[d] for d in self.dom_days]
        self.btc = self.series(1) if 1 in self.coins else ([], [], [], [], False)
        self.regime = collections.defaultdict(lambda: ([], []))
        self.llama, self.gecko, self.gh, self.extras = {}, {}, {}, collections.defaultdict(dict)
        self.raises = collections.defaultdict(list)
        self.list_ev = collections.defaultdict(dict)
        if load_side:
            self._side()

    def _side(self):
        db = self.db
        for day, k, v in db.q("select day,k,v from regime order by k,day"):
            self.regime[k][0].append(day); self.regime[k][1].append(v)
        tmp = collections.defaultdict(list)
        for cid, day, tvl, fees, rev, dex in db.q("select cid,day,tvl,fees,rev,dex from llama order by cid,day"):
            tmp[cid].append((day, tvl, fees, rev, dex))
        for cid, rows in tmp.items():
            self.llama[cid] = ([r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows])
        for cid, gid, meta in db.q("select cid,gid,meta from gecko"):
            self.gecko[cid] = json.loads(meta) if meta else {}
        for r in db.q("select cid,repo,created,commits_pre,commits_90,contributors,stars from github"):
            self.gh[r[0]] = r
        for cid, k, v in db.q("select cid,k,v from extras"):
            try:
                self.extras[cid][k] = json.loads(v)
            except Exception:
                pass
        byname = {norm(c["name"]): cid for cid, c in self.coins.items()}
        for name, day, amount, rnd, sector, leads in db.q("select name,day,amount,round,sector,leads from raises"):
            cid = byname.get(norm(name))
            if cid and amount:
                self.raises[cid].append((day, amount))
        sym = collections.defaultdict(list)
        for cid, c in self.coins.items():
            mx = max([x[4] or 0 for x in self.snap[cid]] or [0])
            sym[(c["symbol"] or "").upper()].append((mx, cid, c["first"], c["last"]))
        for venue, kind, symbol, day, _ in db.q("select venue,kind,symbol,day,src from listings"):
            cands = [x for x in sym.get(symbol, []) if x[2] <= day + 30 and x[3] >= day - 60]
            if cands:
                cid = max(cands)[1]
                key = "%s_%s" % (venue, kind)
                if day < self.list_ev[cid].get(key, 10 ** 9):
                    self.list_ev[cid][key] = day

    # ---- series: daily history if we have it, else weekly snapshots ----
    def series(self, cid):
        rows = self.db.get_prices(cid) if cid else []
        sn = self.snap.get(cid, []); sd = [x[0] for x in sn]
        rows = [r for r in rows if r[4] and r[4] > 0]
        if len(rows) >= 30:
            days = [r[0] for r in rows]; close = [r[4] for r in rows]; vol = [r[5] or 0.0 for r in rows]; mcap = []
            for r in rows:
                m = r[6]
                if not m:
                    j = max(bisect.bisect_right(sd, r[0]) - 1, 0)
                    circ = sn[j][5] if sn else None
                    m = r[4] * circ if circ else None
                mcap.append(m)
            return days, close, vol, mcap, True
        return [x[0] for x in sn], [x[2] for x in sn], [x[3] or 0.0 for x in sn], [x[4] for x in sn], False


def find_entry(S, sd=None):
    """sd = snapshot days of this coin. Point-in-time universe: the coin must already be in the CMC top 1000 at entry
    (otherwise the sample only contains coins that LATER reached the top 1000 = look-ahead / survivorship bias)."""
    days, close, vol, mcap, daily = S
    lo, hi, cut = P["min_mcap"], P["max_mcap"], d2o("2018-01-01")
    for i in range(len(days)):
        m = mcap[i]
        if close[i] <= 0:
            continue
        if m:
            if not (lo <= m <= hi):
                continue
        elif not P["allow_no_mcap"]:
            continue
        if sd is not None:
            j = bisect.bisect_right(sd, days[i]) - 1
            if j < 0 or days[i] - sd[j] > P["snapshot_step_days"]:
                continue
        v = sum(vol[max(0, i - 6):i + 1]) / len(vol[max(0, i - 6):i + 1]) if daily else vol[i]
        if v >= (P["min_vol_pre2018"] if days[i] < cut else P["min_vol"]):
            return i
    return None


def stage_entries(db, budget=None):
    D = Data(db, load_side=False)
    db.x("delete from entries")
    rows = []
    for cid, c in D.coins.items():
        if (c["best"] or 10 ** 9) > P["max_universe_rank"] or excluded(c["name"], c["symbol"]):
            continue
        S = D.series(cid)
        i = find_entry(S, [x[0] for x in D.snap.get(cid, [])]) if S[0] else None
        if i is not None:
            rows.append((cid, S[0][i], era_of(S[0][i]), macro_of(S[0][i]), "{}", "{}"))
    db.many("insert into entries values(?,?,?,?,?,?)", rows); db.commit()
    log("entries:", len(rows), "of", len(D.coins), "coins")
    return True


def features(D, cid, S, i):
    days, close, vol, mcap, daily = S
    d0 = days[i]; f = {}
    v = sum(vol[max(0, i - 6):i + 1]) / len(vol[max(0, i - 6):i + 1]) if daily else vol[i]
    f["ln_mcap"] = math.log(mcap[i]) if mcap[i] else None; f["ln_vol"] = math.log(max(v, 1.0)); f["vol_mcap"] = v / mcap[i] if mcap[i] else None
    sn = D.snap.get(cid, []); sd = [x[0] for x in sn]; j = bisect.bisect_right(sd, d0) - 1
    f["rank0"] = sn[j][1] if j >= 0 else None
    f["mcap_fdv"] = (sn[j][5] / sn[j][6]) if j >= 0 and sn[j][5] and sn[j][6] else None
    f["pairs"] = sn[j][7] if j >= 0 else None
    f["age_days"] = d0 - days[0]; f["run_up_first"] = close[i] / close[0]
    for k in (7, 30, 90):
        p = at(days, close, d0 - k)
        f["ret_%d" % k] = close[i] / p - 1 if p else None
    idx = [k for k in range(max(0, i - 45), i + 1) if days[k] >= d0 - 30]
    lr = [math.log(close[k] / close[k - 1]) / math.sqrt(max(days[k] - days[k - 1], 1)) for k in idx if k > 0 and close[k - 1] > 0]
    f["vol_30"] = M.std(lr) if len(lr) >= 4 else None
    f["dd_ath"] = close[i] / max(close[:i + 1]) - 1
    f["vol_trend"] = ((sum(vol[max(0, i - 6):i + 1]) / len(vol[max(0, i - 6):i + 1])) /
                      max(sum(vol[max(0, i - 29):i + 1]) / len(vol[max(0, i - 29):i + 1]), 1.0)) if daily and i >= 10 else None
    imp = [m / c if m and c else None for m, c in zip(mcap, close)]
    s90 = at(days, imp, d0 - 90)
    f["supply_g90"] = imp[i] / s90 - 1 if s90 and imp[i] else None
    # market regime
    bd, bc = D.btc[0], D.btc[1]
    if bd:
        b0 = at(bd, bc, d0)
        for k in (90, 365):
            bp = at(bd, bc, d0 - k)
            f["btc_ret_%d" % k] = b0 / bp - 1 if b0 and bp else None
        jb = bisect.bisect_right(bd, d0)
        f["btc_dd"] = b0 / max(bc[:jb]) - 1 if jb and b0 else None
    f["btc_dom"] = at(D.dom_days, D.dom, d0)
    t0v, t90 = at(D.tot_days, D.tot, d0), at(D.tot_days, D.tot, d0 - 90)
    f["tot_g90"] = t0v / t90 - 1 if t0v and t90 else None
    rg = D.regime
    f["fng"] = at(*rg["fng"], d0) if "fng" in rg else None
    for key_, name in (("stable_mcap", "stable_g90"), ("defi_tvl", "defi_tvl_g90")):
        if key_ in rg:
            a, b = at(*rg[key_], d0), at(*rg[key_], d0 - 90)
            f[name] = a / b - 1 if a and b else None
    f["cm_mvrv"] = at(*rg["cm_btc_CapMVRVCur"], d0) if "cm_btc_CapMVRVCur" in rg else None
    # listings (valid only for coins alive today: exchangeInfo-type sources cannot see delisted pairs)
    alive = D.coins[cid]["last"] >= D.data_end - P["dead_gap_days"]
    ev = D.list_ev.get(cid, {})
    for k in LISTING_KEYS:
        f["lst_" + k] = int(ev.get(k, 10 ** 9) <= d0) if alive else None
    f["n_cex0"] = len({k.split("_")[0] for k, d in ev.items() if d <= d0 and k != "binance_announce"}) if alive else None
    # defillama
    ll = D.llama.get(cid)
    if ll:
        dd, tvl, fees, rev = ll
        t = at(dd, tvl, d0); f["has_tvl"] = int(bool(t and t > 0))
        if t and t > 0:
            f["ln_tvl"] = math.log(t); t30 = at(dd, tvl, d0 - 30)
            f["tvl_g30"] = t / t30 - 1 if t30 and t30 > 0 else None
            f["mcap_tvl"] = mcap[i] / t if mcap[i] else None
        lo_, hi_ = bisect.bisect_right(dd, d0 - 30), bisect.bisect_right(dd, d0)
        fs = sum(x or 0 for x in fees[lo_:hi_])
        f["ln_fees30"] = math.log(fs) if fs > 0 else None
        f["mcap_fees"] = mcap[i] / (fs * 12) if fs > 0 and mcap[i] else None
    else:
        f["has_tvl"] = 0
    rs = [a for d, a in D.raises.get(cid, []) if d <= d0]
    f["raised_ln"] = math.log1p(sum(rs)) if rs else 0.0; f["n_rounds"] = len(rs)
    g = D.gh.get(cid)
    if g:
        f["gh_commits_ln"] = math.log1p(g[3] or 0); f["gh_commits90_ln"] = math.log1p(g[4] or 0)
        f["gh_age"] = max(d0 - g[2], 0) if g[2] else None
    meta = D.gecko.get(cid) or {}
    f["has_repo"] = int(bool(meta.get("repos")))
    f["is_token"] = int(bool(meta.get("platforms") and any(meta["platforms"].values()))) if meta else None
    f["is_pow"] = int(bool(meta.get("hashing_algorithm"))) if meta else None
    cats = " ".join(meta.get("categories") or []).lower()
    for k, words in SECTORS.items():
        f[k] = int(any(w in cats for w in words)) if meta else None
    f["platform"] = meta.get("asset_platform_id") or ("native" if meta else None)
    ex = D.extras.get(cid, {})
    if "trends" in ex:
        f["trends_mean"], f["trends_last"] = ex["trends"].get("mean"), ex["trends"].get("last")
    oc = ex.get("onchain_eth")
    if oc:
        f["oc_holders_ln"] = math.log1p(oc.get("holders") or 0); f["oc_top10"] = oc.get("top10_share")
        f["oc_transfers30_ln"] = math.log1p(oc.get("transfers_30d") or 0); f["oc_senders30_ln"] = math.log1p(oc.get("senders_30d") or 0)
        f["oc_age"] = oc.get("token_age_days")
        if oc.get("holders") and oc.get("holders_30d_ago"):
            f["oc_holders_g30"] = oc["holders"] / oc["holders_30d_ago"] - 1
    du = ex.get("dune_holders")
    if du:
        f["dune_holders"] = math.log1p(du.get("holders") or 0); f["dune_top10"] = du.get("top10_share")
    return f


def waves(days, close, i, rev=2.0):
    out, tr, trd, state, pk, pkd = [], close[i], days[i], "seek", None, None
    for k in range(i + 1, len(days)):
        c = close[k]
        if state == "seek":
            if c < tr:
                tr, trd = c, days[k]
            elif c >= tr * rev:
                state, pk, pkd = "up", c, days[k]
        else:
            if c > pk:
                pk, pkd = c, days[k]
            elif c <= pk / rev:
                out.append((trd, pkd, pk / tr, c / pk)); state, tr, trd = "seek", c, days[k]
    if state == "up":
        out.append((trd, pkd, pk / tr, None))
    return out


def labels(D, cid, S, i):
    days, close, vol, mcap, daily = S
    if daily and P["entry_delay_days"] and i + 1 < len(days):
        i += 1                                   # signal at close i, execution at the next daily close
    d0, p0, n, last = days[i], close[i], len(days), days[-1]
    dead = last < D.data_end - P["dead_gap_days"]
    hair = 1 - (P["delist_haircut"] if daily else P["weekly_exit_haircut"]); conf = P["confirm_obs_daily"] if daily else 1
    L = dict(dead=int(dead), last_day=last, life_days=last - d0, daily=int(daily), left_top1000=int(dead and not daily))
    win = close[i:i + 180]
    L["pegged"] = int(0.85 < p0 < 1.15 and max(win) / min(win) < 1.15)
    L["max_jump"] = max((close[k] / close[k - 1] for k in range(i + 1, n) if close[k - 1] > 0), default=1.0)

    def first_hit(mult, jmax):
        run = 0
        for k in range(i, jmax + 1):
            if close[k] >= mult * p0:
                run += 1
                if run >= conf:
                    return k - conf + 1
            else:
                run = 0
        return None

    for H in P["horizons"]:
        jmax = bisect.bisect_right(days, d0 + H) - 1
        ev = last >= d0 + H or dead
        L["ret_%d" % H] = close[jmax] / p0 * (hair if dead and last < d0 + H else 1) if ev else None
        L["max_%d" % H] = max(close[i:jmax + 1]) / p0
        for m in (3, 5, 10):
            hit = first_hit(m, jmax) is not None
            L["hit%d_%d" % (m, H)] = 1 if hit else (0 if ev else None)
    fh = first_hit(P["hit_mult"], n - 1)
    L["hit10_life"] = int(fh is not None)
    L["final_ret"] = close[-1] / p0 * (hair if dead else 1)
    if fh is not None:
        pk = max(range(fh, n), key=lambda k: close[k]); pr = close[pk] / p0
        L.update(days_to_10x=days[fh] - d0, first10_day=days[fh], peak_ret=pr, days_to_peak=days[pk] - d0, peak_day=days[pk],
                 cycle_t0=cycle_of(d0), cycle_peak=cycle_of(days[pk]), cycles_spanned=cycle_of(days[pk]) - cycle_of(d0) + 1,
                 dd_peak_last=L["final_ret"] / pr - 1,
                 days_above_10x=sum(days[k + 1] - days[k] for k in range(fh, n - 1) if close[k] >= P["hit_mult"] * p0))
        for k in (90, 180, 365, 730):
            tgt = days[fh] + k
            if last >= tgt or dead:
                j = bisect.bisect_right(days, tgt) - 1
                L["after10x_%d" % k] = close[j] / p0 * (hair if dead and last < tgt else 1)
            else:
                L["after10x_%d" % k] = None
    # ---- timing / adverse-move metrics (all entries) ----
    for m_ in (2, 3, 5):
        k_ = first_hit(m_, n - 1)
        L["t_%dx" % m_] = days[k_] - d0 if k_ is not None else None
    for w_ in (30, 90, 365):
        j_ = bisect.bisect_right(days, d0 + w_) - 1
        L["mae_%d" % w_] = min(close[i:j_ + 1]) / p0 if (last >= d0 + w_ or dead) else None   # worst close vs entry inside the window
    u_ = next((k for k in range(i + 1, n) if close[k] < p0), None)
    L["t_underwater"] = days[u_] - d0 if u_ is not None else None                              # first close below the entry price
    L["share_above_entry"] = sum(1 for c in close[i:] if c >= p0) / (n - i)
    if fh is not None:
        L["mae_pre10x"] = min(close[i:fh + 1]) / p0                                            # worst drawdown from entry before the first 10x
        post_ = close[pk:]; mn_ = min(post_); kt_ = pk + post_.index(mn_)
        L["trough_after_peak"] = mn_ / close[pk]; L["days_peak_to_trough"] = days[kt_] - days[pk]
        b_ = next((k for k in range(pk + 1, n) if close[k] <= p0), None)
        L["days_peak_to_entry"] = days[b_] - days[pk] if b_ is not None else None            # peak -> back to the entry price
    L["glitch"] = int(L["max_jump"] > P["glitch_jump"] or L.get("peak_ret", 0) > P["glitch_peak"])
    w = waves(days, close, i)
    L["waves"] = [[a, b, round(g, 2), None if dd is None else round(dd, 3)] for a, b, g, dd in w][:14]
    L["n_waves3"] = sum(1 for x in w if x[2] >= 3)
    L["events"] = D.list_ev.get(cid, {})
    # post-t0 diagnostics (NOT predictive features; used to explain failures)
    imp = [m / c if m and c else None for m, c in zip(mcap, close)]
    s180 = at(days, imp, d0 + 180)
    L["diag_supply_g180"] = (s180 / imp[i] - 1) if s180 and imp[i] and last >= d0 + 180 else None
    if daily and last >= d0 + 210:
        a = [vol[k] for k in range(n) if d0 + 150 <= days[k] <= d0 + 210]; b = vol[max(0, i - 6):i + 1]
        L["diag_vol_ratio_180"] = (sum(a) / len(a)) / max(sum(b) / len(b), 1.0) if a else None
    return L


def stage_features(db, budget=None):
    D = Data(db)
    n = 0
    for cid, t0 in db.q("select cid, t0 from entries"):
        S = D.series(cid)
        if not S[0] or t0 not in S[0]:
            continue
        i = S[0].index(t0)
        db.x("update entries set feats=?, labels=? where cid=?", (json.dumps(features(D, cid, S, i)), json.dumps(labels(D, cid, S, i)), cid))
        n += 1
        if n % 1000 == 0:
            db.commit(); log("features", n)
    db.commit()
    return True


def load_entries(db):
    meta = {r[0]: r[1:] for r in db.q("select cid,symbol,name,slug from coins")}
    out = []
    for cid, t0, era, macro, feats, labs in db.q("select cid,t0,era,macro,feats,labels from entries where feats!='{}'"):
        m = meta.get(cid, ("?", "?", "?"))
        out.append(dict(cid=cid, symbol=m[0], name=m[1], slug=m[2], t0=t0, era=era, macro=macro, f=json.loads(feats), L=json.loads(labs)))
    return out
