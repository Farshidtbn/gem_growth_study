"""Statistics + report. Everything is split per era (2013-16, 2017-19, 2020-22, 2023-26) and per macro period (pre-2020 vs 2020+)."""
import collections, csv, math
from .config import P, ERAS, REPORTS
from .build import load_entries, MODEL_FEATS, REPORT_ONLY, CYCLE_NAMES, LISTING_KEYS, SECTORS
from .util import o2d, d2o, log
from . import mathx as M


def table(h, rows):
    return "\n".join(["| " + " | ".join(h) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]) + "\n"


def horizon(T):
    return int(T.split("_")[1])


def ev(rows, T):
    return [r for r in rows if r["L"].get(T) is not None]


def basket(rets):
    rets = [min(x, P["ret_cap"]) for x in rets]
    n = len(rets)
    if not n:
        return None
    s = sorted(rets, reverse=True); top = s[:max(1, int(0.05 * n))]
    return dict(n=n, mean=sum(s) / n, med=M.median(s), win=sum(x > 1 for x in s) / n, x2=sum(x >= 2 for x in s) / n,
                x5=sum(x >= 5 for x in s) / n, x10=sum(x >= 10 for x in s) / n, lt01=sum(x < 0.1 for x in s) / n,
                top5=sum(top) / max(sum(s), 1e-9), geo=math.exp(M.mean([math.log(max(x, 1e-4)) for x in s])))


def groups(rows):
    g = [("ALL", rows)]
    g += [(m, [r for r in rows if r["macro"] == m]) for m in ("pre-2020", "2020+")]
    g += [(e[0], [r for r in rows if r["era"] == e[0]]) for e in ERAS]
    return [(n, x) for n, x in g if x]


def numfeats(rows, feats):
    out = []
    for c in feats:
        v = [r["f"].get(c) for r in rows]
        if sum(x is not None for x in v) >= max(30, 0.3 * len(rows)):
            out.append(c)
    return out


def uni(rows, T, feats):
    rows = ev(rows, T); y = [r["L"][T] for r in rows]; res = []
    base = sum(y) / max(len(y), 1)
    if sum(y) < 5:
        return res, base
    for c in feats:
        sub = [(r["f"][c], r["L"][T]) for r in rows if r["f"].get(c) is not None and not isinstance(r["f"][c], str)]
        if len(sub) < 60 or sum(b for _, b in sub) < 4:
            continue
        a = M.auc([x for x, _ in sub], [b for _, b in sub])
        qs = [M.quantile([x for x, _ in sub], q) for q in (0.2, 0.4, 0.6, 0.8)]
        bk = collections.defaultdict(lambda: [0, 0])
        for x, b in sub:
            k = sum(x > q for q in qs); bk[k][0] += 1; bk[k][1] += b
        best = max(bk.items(), key=lambda kv: kv[1][1] / kv[1][0])
        res.append((c, a, len(sub), best[0] + 1, best[1][1] / best[1][0], base))
    res.sort(key=lambda r: -abs(r[1] - 0.5))
    return res, base


def train_eval(train, test, feats, T, top_frac=0.1):
    train, test = ev(train, T), ev(test, T)
    ytr, yte = [r["L"][T] for r in train], [r["L"][T] for r in test]
    if sum(ytr) < 15 or sum(yte) < 4 or len(test) < 50:
        return None
    feats = [c for c in numfeats(train, feats)]
    st = M.standardizer([r["f"] for r in train], feats); feats = [c for c in feats if st[c][2] > 1e-9]
    Xtr = [M.vec(r["f"], feats, st) for r in train]; Xte = [M.vec(r["f"], feats, st) for r in test]
    w, b = M.logistic_fit(Xtr, ytr)
    sc = M.predict(w, b, Xte)
    order = sorted(range(len(test)), key=lambda i: -sc[i]); k = max(5, int(top_frac * len(test)))
    top = order[:k]; H = horizon(T); rk = "ret_%d" % H
    base = sum(yte) / len(yte)
    return dict(auc=M.auc(sc, yte), ntr=len(train), nte=len(test), base=base, prec=sum(yte[i] for i in top) / k, k=k,
                top_basket=basket([test[i]["L"][rk] for i in top if test[i]["L"].get(rk) is not None]),
                all_basket=basket([r["L"][rk] for r in test if r["L"].get(rk) is not None]),
                coefs=sorted(zip(feats, w), key=lambda t: -abs(t[1]))[:10],
                fp=[test[i] for i in top if not yte[i]][:15], test=test, scores=sc, feats=feats)


def mine_rules(train, test, T, feats, K=8):
    tr, te = ev(train, T), ev(test, T)
    ranked, _ = uni(tr, T, feats)
    conds = []
    for c, a, *_ in ranked[:K]:
        v = [r["f"][c] for r in tr if r["f"].get(c) is not None]
        if a >= 0.5:
            conds.append((c, ">=", M.quantile(v, 0.75)))
        else:
            conds.append((c, "<=", M.quantile(v, 0.25)))
    def ok(r, cd):
        x = r["f"].get(cd[0]); return x is not None and (x >= cd[2] if cd[1] == ">=" else x <= cd[2])
    cand = [(cd,) for cd in conds] + [(a, b) for i, a in enumerate(conds) for b in conds[i + 1:] if a[0] != b[0]]
    out = []
    for rule in cand:
        s = [r for r in tr if all(ok(r, cd) for cd in rule)]
        if len(s) < P["min_n_rule"]:
            continue
        k = sum(r["L"][T] for r in s); lo, _ = M.wilson(k, len(s))
        st_ = [r for r in te if all(ok(r, cd) for cd in rule)]
        kt = sum(r["L"][T] for r in st_)
        out.append((lo, rule, len(s), k / len(s), len(st_), (kt / len(st_)) if st_ else None, st_))
    out.sort(key=lambda x: -x[0])
    return out[:6], (sum(r["L"][T] for r in tr) / max(len(tr), 1)), (sum(r["L"][T] for r in te) / max(len(te), 1) if te else None)


def rule_txt(rule):
    return " AND ".join("%s %s %.3g" % (c, o, t) for c, o, t in rule)


def report(db, exec_only=False):
    allrows = load_entries(db)
    if not allrows:
        raise SystemExit("no entries with features; run stages entries+features first")
    sus = [r for r in allrows if r["L"].get("glitch") and not r["L"].get("pegged")]
    bad = [r for r in allrows if r["L"].get("pegged") or (P["exclude_glitch"] and r["L"].get("glitch"))]
    badid = {r["cid"] for r in bad}
    rows = [r for r in allrows if r["cid"] not in badid]
    if exec_only:
        lo_m, lo_v = math.log(P["exec_min_mcap"]), math.log(P["exec_min_vol"])
        rows = [r for r in rows if r["f"].get("ln_mcap") is not None and r["f"]["ln_mcap"] >= lo_m and r["f"].get("ln_vol", 0) >= lo_v]
    T = P["target"]; H = horizon(T); out = []
    A = out.append
    A("# Gem-growth study report%s\n" % (" — EXECUTABLE subset (entry mcap >= $%s, volume >= $%s)" % ("{:,.0f}".format(P["exec_min_mcap"]), "{:,.0f}".format(P["exec_min_vol"])) if exec_only else ""))
    A("Universe is point-in-time: a coin can only enter while it is already listed in the weekly CoinMarketCap snapshot (any rank the snapshot reaches; coins the snapshot never shows are not observable; "
      "including coins only because they LATER rose into the ranking would inflate hit rates).\n")
    A("Suspect-data entries (single-day jump > %gx or peak > %g x) are %s: %d entries, e.g. %s.\n"
      % (P["glitch_jump"], P["glitch_peak"], "EXCLUDED" if P["exclude_glitch"] else "KEPT (set exclude_glitch=True in config to drop them)", len(sus),
         ", ".join(r["name"] for r in sorted(sus, key=lambda r: -r["L"].get("max_jump", 0))[:10]) or "–"))
    A("USD-pegged coins removed: %d. Wrapped/bridged/tokenized/stable assets are excluded at entry detection. "
      "Buy price = next daily close after the signal. Multiples are capped at %gx inside means (medians are not affected). Coins known only from weekly top-1000 snapshots that left the top 1000 "
      "exit at their last snapshot price with a %d%% haircut (status 'dead' for them really means 'left the top 1000').\n"
      % (len([r for r in bad if r["L"].get("pegged")]), P["ret_cap"], 100 * P["weekly_exit_haircut"]))
    if sus:
        rr = []
        for gname, gx in [g for g in groups(rows) if g[0] in ("ALL", "pre-2020", "2020+")]:
            e_all = ev(gx, T); e_clean = ev([r for r in gx if not r["L"].get("glitch")], T)
            if e_all and e_clean:
                rr.append((gname, len(e_all), M.pct(sum(r["L"][T] for r in e_all) / len(e_all)), len(e_clean), M.pct(sum(r["L"][T] for r in e_clean) / len(e_clean))))
        A("Effect of suspect-data entries on the headline rate (target %s):\n" % T)
        A(table(["group", "n with suspects", "hit rate", "n without suspects", "hit rate"], rr))
    A("Entry = first observation with market cap %s-%s USD and 24h volume >= %s (pre-2018: %s). Target `%s` = close >= %gx entry price for %d consecutive "
      "daily closes (1 weekly obs when only weekly data) within %d days. Dead coins exit at last price with a %d%% extra haircut. "
      "Data starts at CMC's first snapshot (2013-04); 2010-2013 only had Bitcoin-era forks with no CMC history.\n"
      % ("{:,.0f}".format(P["min_mcap"]), "{:,.0f}".format(P["max_mcap"]), "{:,.0f}".format(P["min_vol"]), "{:,.0f}".format(P["min_vol_pre2018"]),
         T, P["hit_mult"], P["confirm_obs_daily"], H, 100 * P["delist_haircut"]))
    G = groups(rows)
    A("## 1. Dataset\n")
    A(table(["group", "entries", "daily-data share", "dead share", "of which weekly-only 'left top-1000'", "hit10 (life) share"],
            [(n, len(x), M.pct(M.mean([r["L"]["daily"] for r in x])), M.pct(M.mean([r["L"]["dead"] for r in x])),
              M.pct(M.mean([r["L"].get("left_top1000", 0) for r in x])), M.pct(M.mean([r["L"]["hit10_life"] for r in x]))) for n, x in G]))
    A("### Hit rate by entry market-cap band (the tiny-cap effect: small caps hit 10x more often but are the least executable)\n")
    bands = [(0.1, 0.5), (0.5, 2), (2, 7), (7, 20), (20, 60), (60, 300)]
    for gname, gx in [g for g in G if g[0] in ("pre-2020", "2020+")]:
        rr = []
        for lo_, hi_ in bands:
            sub = [r for r in gx if r["f"].get("ln_mcap") is not None and lo_ * 1e6 <= math.exp(r["f"]["ln_mcap"]) < hi_ * 1e6]
            e = ev(sub, T)
            if len(e) >= 20:
                k = sum(r["L"][T] for r in e); a_, b_ = M.wilson(k, len(e))
                rets = [r["L"]["ret_%d" % H] for r in e if r["L"].get("ret_%d" % H) is not None]
                rr.append(("$%s-%sM" % (lo_, hi_), len(e), M.pct(k / len(e)), "%s–%s" % (M.pct(a_), M.pct(b_)), M.num(M.median(rets)),
                           M.num(M.median([math.exp(r["f"]["ln_vol"]) / 1e3 for r in e]), 0)))
        nm = ev([r for r in gx if r["f"].get("ln_mcap") is None], T)
        if len(nm) >= 20:
            k = sum(r["L"][T] for r in nm); a_, b_ = M.wilson(k, len(nm))
            rr.append(("no market cap", len(nm), M.pct(k / len(nm)), "%s–%s" % (M.pct(a_), M.pct(b_)), "–", "–"))
        A("**%s**\n" % gname); A(table(["entry mcap", "n", "P(>=10x in %dd)" % H, "95% CI", "median multiple", "median 24h vol $k"], rr))
    A("### Hit rate by CMC rank at entry\n")
    rbands = [(1, 200), (201, 500), (501, 1000), (1001, 2000), (2001, 5000), (5001, 10 ** 9)]
    for gname, gx in [g for g in G if g[0] in ("pre-2020", "2020+")]:
        rr = []
        for lo_, hi_ in rbands:
            e = ev([r for r in gx if r["f"].get("rank0") is not None and lo_ <= r["f"]["rank0"] <= hi_], T)
            if len(e) >= 20:
                k = sum(r["L"][T] for r in e); a_, b_ = M.wilson(k, len(e))
                rr.append(("%d-%s" % (lo_, hi_ if hi_ < 10 ** 8 else "∞"), len(e), M.pct(k / len(e)), "%s–%s" % (M.pct(a_), M.pct(b_))))
        A("**%s**\n" % gname); A(table(["rank at entry", "n", "P(>=10x in %dd)" % H, "95% CI"], rr))
    A("## 2. Base rates: P(>= Nx within horizon) when buying every entry (survivorship-free)\n")
    for n, x in G:
        rr = []
        for h in P["horizons"]:
            e10, e5, e3 = (ev(x, "hit%d_%d" % (m, h)) for m in (10, 5, 3))
            if not e10:
                continue
            rets = [r["L"]["ret_%d" % h] for r in x if r["L"].get("ret_%d" % h) is not None]
            k = sum(r["L"]["hit10_%d" % h] for r in e10); lo, hi = M.wilson(k, len(e10))
            rr.append((h, len(e10), M.pct(k / len(e10)), "%s–%s" % (M.pct(lo), M.pct(hi)),
                       M.pct(M.mean([r["L"]["hit5_%d" % h] for r in e5])), M.pct(M.mean([r["L"]["hit3_%d" % h] for r in e3])),
                       M.num(M.median(rets)), M.pct(sum(v < 0.5 for v in rets) / max(len(rets), 1))))
        A("### %s\n" % n); A(table(["horizon d", "n", "P(>=10x)", "95% CI", "P(>=5x)", "P(>=3x)", "median multiple", "P(lost >50%)"], rr))
    A("## 3. Basket simulation: equal-weight buy of ALL entries, hold to horizon\n")
    for n, x in G:
        rr = []
        for h in P["horizons"]:
            b = basket([r["L"]["ret_%d" % h] for r in x if r["L"].get("ret_%d" % h) is not None])
            if b and b["n"] >= 20:
                rr.append((h, b["n"], M.num(b["mean"]), M.num(b["med"]), M.num(b["geo"]), M.pct(b["win"]), M.pct(b["x2"]), M.pct(b["x5"]),
                           M.pct(b["x10"]), M.pct(b["lt01"]), M.pct(b["top5"])))
        A("### %s\n" % n); A(table(["H d", "n", "mean x", "median x", "geo-mean x", ">1x", ">=2x", ">=5x", ">=10x", "<0.1x", "top-5% share of total"], rr))
    A("## 4. Durability of the 10x winners (full life, per era)\n")
    rr = []
    for n, x in G:
        hs = [r for r in x if r["L"]["hit10_life"]]
        if not hs:
            continue
        def keep(k, t):
            v = [r["L"].get("after10x_%d" % k) for r in hs if r["L"].get("after10x_%d" % k) is not None]
            return M.pct(sum(a >= t for a in v) / len(v)) if v else "–"
        rr.append((n, len(hs), M.num(M.median([r["L"]["days_to_10x"] for r in hs]), 0), M.num(M.median([r["L"]["peak_ret"] for r in hs])),
                   M.pct(M.mean([r["L"]["dead"] for r in hs])), M.pct(sum(r["L"]["final_ret"] >= 10 for r in hs) / len(hs)),
                   M.pct(M.median([1 + r["L"]["dd_peak_last"] for r in hs])), keep(90, 10), keep(180, 10), keep(365, 5), keep(365, 3), keep(730, 3)))
    A(table(["group", "winners", "median days to 10x", "median peak x", "dead today", "still >=10x today", "median final/peak", ">=10x @+90d", ">=10x @+180d", ">=5x @+365d", ">=3x @+365d", ">=3x @+730d"], rr))
    A("## 5. Cycles and growth waves of the winners\n")
    rr = []
    for n, x in G:
        hs = [r for r in x if r["L"]["hit10_life"]]
        if hs:
            c = collections.Counter(CYCLE_NAMES.get(r["L"]["cycle_peak"], "?") for r in hs)
            rr.append((n, len(hs), M.num(M.mean([r["L"]["cycles_spanned"] for r in hs])), M.pct(sum(r["L"]["cycles_spanned"] >= 2 for r in hs) / len(hs)),
                       M.num(M.mean([r["L"]["n_waves3"] for r in hs])), M.pct(sum(r["L"]["n_waves3"] >= 2 for r in hs) / len(hs)),
                       ", ".join("%s:%d" % kv for kv in sorted(c.items()))))
    A(table(["group", "winners", "avg cycles spanned t0→peak", ">=2 cycles", "avg >=3x waves", ">=2 waves", "peak cycle"], rr))
    A("Wave = rise >= 2x from a trough, ended by a >= 50% drop; 'major' waves are >= 3x.\n")
    A("## 6. Exchange listings vs the winners (alive coins only; delisted pairs are invisible to exchange APIs)\n")
    rr = []
    for k in LISTING_KEYS:
        hs = [r for r in rows if r["L"]["hit10_life"] and not r["L"]["dead"] and k in r["L"]["events"]]
        if len(hs) < 5:
            continue
        pre = [r for r in hs if r["L"]["events"][k] <= r["t0"]]
        rr.append((k, len(hs), M.pct(len(pre) / len(hs)), M.num(M.median([r["L"]["events"][k] - r["t0"] for r in hs]), 0),
                   M.num(M.median([r["L"]["events"][k] - r["L"]["first10_day"] for r in hs]), 0),
                   M.pct(sum(r["L"]["events"][k] <= r["L"]["first10_day"] for r in hs) / len(hs))))
    A(table(["listing", "winners with it", "listed before entry", "median days entry→listing", "median days 10x→listing (neg = before)", "listed before reaching 10x"], rr))
    # ---- executability / timing ----
    def q3(x):
        x = M.clean(x)
        return "–" if not x else "%s / %s / %s" % (M.num(M.quantile(x, .25)), M.num(M.median(x)), M.num(M.quantile(x, .75)))
    A("## 6b. Executability: capacity, adverse moves and timing\n")
    A("Capacity rule of thumb: about 1% of the 7-day average 24h volume can be bought without visibly moving the price (5% is aggressive). This is an assumption, not a measured price impact; thin books move more. "
      "Cells show Q1 / median / Q3 where marked.\n")
    for gname, gx in [g for g in G if g[0] in ("pre-2020", "2020+")]:
        rr = []
        for lo_, hi_ in bands:
            sub = [r for r in gx if r["f"].get("ln_mcap") is not None and r["f"].get("ln_vol") is not None and lo_ * 1e6 <= math.exp(r["f"]["ln_mcap"]) < hi_ * 1e6]
            if len(sub) < 20:
                continue
            adv = [math.exp(r["f"]["ln_vol"]) for r in sub]; win = [r for r in sub if r["L"]["hit10_life"]]
            wadv = [math.exp(r["f"]["ln_vol"]) for r in win]
            rr.append(("$%s-%sM" % (lo_, hi_), len(sub), len(win), M.num(M.median(adv) / 1e3, 0), M.num(0.01 * M.median(adv) / 1e3, 1), M.num(0.05 * M.median(adv) / 1e3, 1),
                       M.num(0.01 * M.median(wadv) / 1e3, 1) if wadv else "–", M.num(M.median([0.01 * a / math.exp(r["f"]["ln_mcap"]) * 100 for a, r in zip(adv, sub)]), 2)))
        A("**Capacity, %s**\n" % gname)
        A(table(["entry mcap", "entries", "winners (10x)", "median 24h vol $k", "capacity @1% $k", "capacity @5% $k", "winners' median capacity @1% $k", "1% of volume as % of mcap"], rr))
    A("**Worst move against you (all entries): worst close inside the window vs the entry price**\n")
    rr = []
    for gname, gx in G:
        tu = [r["L"].get("t_underwater") for r in gx]
        rr.append((gname, len(gx), q3([r["L"].get("mae_30") for r in gx]), q3([r["L"].get("mae_90") for r in gx]), q3([r["L"].get("mae_365") for r in gx]),
                   M.pct(sum(1 for x in tu if x is not None and x <= 7) / len(gx)), M.pct(sum(1 for x in tu if x is not None and x <= 30) / len(gx)),
                   M.pct(M.median([r["L"].get("share_above_entry") for r in gx]))))
    A(table(["group", "entries", "worst close 30d (Q1/med/Q3, x)", "worst close 90d", "worst close 365d", "closed below entry within 7d", "within 30d", "median share of life above entry"], rr))
    A("**Timing of the 10x winners (days; Q1 / median / Q3)**\n")
    rr = []
    for gname, gx in G:
        hs = [r for r in gx if r["L"]["hit10_life"]]
        if len(hs) < 10:
            continue
        pe = [r["L"].get("days_peak_to_entry") for r in hs]
        rr.append((gname, len(hs), q3([r["L"].get("t_2x") for r in hs]), q3([r["L"].get("t_3x") for r in hs]), q3([r["L"].get("t_5x") for r in hs]),
                   q3([r["L"]["days_to_10x"] for r in hs]), q3([r["L"]["days_to_peak"] for r in hs]), q3([r["L"].get("days_peak_to_trough") for r in hs]),
                   q3([r["L"].get("trough_after_peak") for r in hs]), M.pct(sum(1 for x in pe if x is not None) / len(hs)), q3(pe)))
    A(table(["group", "winners", "to 2x", "to 3x", "to 5x", "to 10x", "entry→peak", "peak→trough", "trough as share of peak", "ever back at entry price after peak", "days peak→entry price"], rr))
    A("**What winners went through before the 10x**\n")
    rr = []
    for gname, gx in G:
        hs = [r for r in gx if r["L"]["hit10_life"]]
        if len(hs) < 10:
            continue
        tu = [r["L"].get("t_underwater") for r in hs]; first10 = [r["L"]["days_to_10x"] for r in hs]
        below = [(t, f_) for t, f_ in zip(tu, first10) if t is not None and t <= f_]
        rr.append((gname, len(hs), q3([r["L"].get("mae_pre10x") for r in hs]), M.pct(len(below) / len(hs)), q3([t for t, _ in below])))
    A(table(["group", "winners", "worst close before 10x as multiple of entry (Q1/med/Q3)", "fell below entry before reaching 10x", "days until first close below entry (Q1/med/Q3)"], rr))
    # ---- features
    feats_all = MODEL_FEATS + REPORT_ONLY
    A("## 7. Which metrics separate winners (target %s)\n" % T)
    csvrows = []
    for n, x in G:
        res, base = uni(x, T, numfeats(x, feats_all))
        if not res:
            continue
        A("### %s (base rate %s)\n" % (n, M.pct(base)))
        A(table(["metric", "AUC", "n", "best quintile (1=low..5=high)", "hit rate there", "lift"],
                [(c, M.num(a, 3), nn, q, M.pct(rate), M.num(rate / base if base else float('nan'), 1) + "x") for c, a, nn, q, rate, base in res[:15]]))
        csvrows += [(n, c, a, nn, q, rate, base) for c, a, nn, q, rate, base in res]
    with open(REPORTS / "csv" / "feature_lift.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["group", "metric", "auc", "n", "best_quintile", "rate", "base"]); w.writerows(csvrows)
    A("## 8. Sector / platform hit rates (static CoinGecko labels)\n")
    for n, x in [g for g in G if g[0] in ("pre-2020", "2020+")]:
        e = ev(x, T); base = sum(r["L"][T] for r in e) / max(len(e), 1); rr = []
        for s in list(SECTORS) + ["is_token", "is_pow"]:
            sub = [r for r in e if r["f"].get(s) == 1]
            if len(sub) >= 15:
                k = sum(r["L"][T] for r in sub); lo, hi = M.wilson(k, len(sub))
                rr.append((s, len(sub), M.pct(k / len(sub)), "%s–%s" % (M.pct(lo), M.pct(hi)), M.num(k / len(sub) / base if base else float("nan"), 1) + "x"))
        A("### %s\n" % n); A(table(["label", "n", "hit rate", "95% CI", "lift"], rr))
    # ---- models
    A("## 9. Out-of-time validation (no look-ahead: train earlier, test later)\n")
    sp = d2o(P["split_date"]); pre = [r for r in rows if r["macro"] == "pre-2020"]; post = [r for r in rows if r["macro"] == "2020+"]
    plans = [("train < %s → test >= %s" % (P["split_date"], P["split_date"]), [r for r in rows if r["t0"] < sp], [r for r in rows if r["t0"] >= sp]),
             ("train pre-2020 → test 2020+ (do old patterns transfer?)", pre, post)]
    model_res = None
    for name, tr, te in plans:
        r = train_eval(tr, te, MODEL_FEATS, T)
        A("### %s\n" % name)
        if not r:
            A("Not enough positives/rows for a stable test.\n"); continue
        model_res = model_res or r
        tb, ab = r["top_basket"], r["all_basket"]
        A(table(["AUC", "train n", "test n", "test base rate", "precision in top decile", "lift", "top-decile basket mean x / median x", "all-test basket mean x / median x"],
                [(M.num(r["auc"], 3), r["ntr"], r["nte"], M.pct(r["base"]), M.pct(r["prec"]), M.num(r["prec"] / r["base"] if r["base"] else float("nan"), 1) + "x",
                  "%s / %s" % (M.num(tb["mean"]), M.num(tb["med"])) if tb else "–", "%s / %s" % (M.num(ab["mean"]), M.num(ab["med"])) if ab else "–")]))
        A("Strongest standardized coefficients: " + ", ".join("%s (%+.2f)" % c for c in r["coefs"]) + "\n")
        rules, btr, bte = mine_rules(tr, te, T, [c for c in MODEL_FEATS if c not in ("platform",)])
        if rules:
            A(table(["rule (thresholds from TRAIN only)", "train n", "train hit", "test n", "test hit", "test base"],
                    [(rule_txt(rl), nn, M.pct(h), nt, M.pct(ht), M.pct(bte)) for _, rl, nn, h, nt, ht, _ in rules]))
    A("## 10. Look-alikes that failed (high model score, did not reach 10x)\n")
    if model_res:
        A(table(["coin", "symbol", "entry", "score", "multiple @%dd" % H, "dead", "post-entry supply growth 180d", "volume ratio 180d/entry"],
                [(r["name"], r["symbol"], o2d(r["t0"]), M.num(s), M.num(r["L"].get("ret_%d" % H)), "yes" if r["L"]["dead"] else "no",
                  M.pct(r["L"].get("diag_supply_g180")), M.num(r["L"].get("diag_vol_ratio_180")))
                 for r, s in sorted(((x, model_res["scores"][model_res["test"].index(x)]) for x in model_res["fp"]), key=lambda t: -t[1])]))
    for n, x in [g for g in G if g[0] in ("pre-2020", "2020+")]:
        e = ev(x, T); w_, l_ = [r for r in e if r["L"][T]], [r for r in e if not r["L"][T]]
        if len(w_) < 5:
            continue
        res, _ = uni(e, T, numfeats(e, MODEL_FEATS))
        A("### Winners vs non-winners median metrics, %s\n" % n)
        A(table(["metric", "winners median", "non-winners median", "AUC"],
                [(c, M.num(M.median([r["f"].get(c) for r in w_]), 3), M.num(M.median([r["f"].get(c) for r in l_]), 3), M.num(a, 3)) for c, a, *_ in res[:12]]))
        A(table(["post-entry diagnostic", "winners", "non-winners"],
                [("dead today", M.pct(M.mean([r["L"]["dead"] for r in w_])), M.pct(M.mean([r["L"]["dead"] for r in l_]))),
                 ("median supply growth 180d", M.pct(M.median([r["L"].get("diag_supply_g180") for r in w_])), M.pct(M.median([r["L"].get("diag_supply_g180") for r in l_]))),
                 ("median volume ratio 180d", M.num(M.median([r["L"].get("diag_vol_ratio_180") for r in w_])), M.num(M.median([r["L"].get("diag_vol_ratio_180") for r in l_]))),
                 ("median final multiple", M.num(M.median([r["L"]["final_ret"] for r in w_])), M.num(M.median([r["L"]["final_ret"] for r in l_])))]))
    (REPORTS / ("REPORT_EXEC.md" if exec_only else "REPORT.md")).write_text("\n".join(out), encoding="utf-8")
    if exec_only:
        return
    with open(REPORTS / "csv" / "entries_flat.csv", "w", newline="") as fh:
        cols = sorted({k for r in rows for k in r["f"]}); lc = [k for k in rows[0]["L"] if not isinstance(rows[0]["L"][k], (list, dict))]
        w = csv.writer(fh); w.writerow(["cid", "symbol", "name", "t0", "era"] + cols + ["L_" + k for k in lc])
        for r in rows:
            w.writerow([r["cid"], r["symbol"], r["name"], o2d(r["t0"]), r["era"]] + [r["f"].get(c) for c in cols] + [r["L"].get(k) for k in lc])
    log("wrote", REPORTS / "REPORT.md")
