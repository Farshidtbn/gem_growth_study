"""Live scanner: coins in the gem stage *today*, scored with a model trained on all historical entries (point-in-time features only)
+ k-nearest historical look-alikes (hit rate, closest winners and closest failures)."""
import csv, json
from .config import P, REPORTS
import math
from .build import Data, features, load_entries, MODEL_FEATS, NO_SCAN, find_entry, excluded
from .analyze import numfeats, ev, table, horizon
from .util import o2d, log
from . import mathx as M


def run_scan(db, topn=40, k=60):
    hist = [r for r in load_entries(db) if not (r["L"].get("pegged") or (P["exclude_glitch"] and r["L"].get("glitch")))]
    hist = [r for r in hist if r["f"].get("ln_mcap") is not None and r["f"]["ln_mcap"] >= math.log(P["exec_min_mcap"]) and r["f"].get("ln_vol", 0) >= math.log(P["exec_min_vol"])]
    T = P["target"]; hist = ev(hist, T)
    if len(hist) < 200 or sum(r["L"][T] for r in hist) < 15:
        log("not enough history for scan"); return
    feats = [c for c in numfeats(hist, MODEL_FEATS) if c not in NO_SCAN]
    st = M.standardizer([r["f"] for r in hist], feats); feats = [c for c in feats if st[c][2] > 1e-9]
    X = [M.vec(r["f"], feats, st) for r in hist]; y = [r["L"][T] for r in hist]
    w, b = M.logistic_fit(X, y); base = sum(y) / len(y)
    D = Data(db); out = []
    for cid, c in D.coins.items():
        if c["last"] < D.data_end - 14 or (c["best"] or 10 ** 9) > P["max_universe_rank"] or excluded(c["name"], c["symbol"]):
            continue
        S = D.series(cid)
        if not S[0]:
            continue
        i = len(S[0]) - 1
        days, close, vol, mcap, daily = S
        v = sum(vol[max(0, i - 6):i + 1]) / len(vol[max(0, i - 6):i + 1]) if daily else vol[i]
        if not mcap[i] or not (P["exec_min_mcap"] <= mcap[i] <= P["max_mcap"]) or v < P["exec_min_vol"] or days[-1] - days[0] > P["scan_max_age_days"]:
            continue
        f = features(D, cid, S, i); q = M.vec(f, feats, st)
        nn = M.knn(q, X, k)
        hit = sum(y[j] for j in nn) / len(nn)
        wins = [hist[j]["name"] for j in nn if y[j]][:4]; fails = [hist[j]["name"] for j in nn if not y[j]][:4]
        ex = D.extras.get(cid, {})
        out.append(dict(cid=cid, name=c["name"], symbol=c["symbol"], score=M.predict(w, b, [q])[0], knn_hit=hit, mcap=mcap[i], vol=v,
                        age=days[-1] - days[0], tvl=f.get("ln_tvl"), vm=f.get("vol_mcap"), ret30=f.get("ret_30"), wins=", ".join(wins), fails=", ".join(fails),
                        goplus=(ex.get("goplus") or {}).get("is_honeypot")))
    out.sort(key=lambda r: -r["score"])
    md = ["# Live candidates (%s)\n" % o2d(D.data_end),
          "Model: logistic on point-in-time features; historical base rate of `%s` = %s. `knn_hit` = share of the %d most similar historical entries that reached the target. "
          "This is a screening list for research, not a recommendation; most look-alikes still fail.\n" % (T, M.pct(base), k)]
    md.append(table(["coin", "mcap $M", "vol24h $k", "age d", "score", "look-alike hit", "closest winners", "closest failures", "honeypot?"],
                    [(r["name"] + " (" + r["symbol"] + ")", M.num(r["mcap"] / 1e6), M.num(r["vol"] / 1e3, 0), r["age"], M.num(r["score"]), M.pct(r["knn_hit"]),
                      r["wins"], r["fails"], r["goplus"] if r["goplus"] is not None else "–") for r in out[:topn]]))
    (REPORTS / "SCAN.md").write_text("\n".join(md), encoding="utf-8")
    with open(REPORTS / "csv" / "scan.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(out[0].keys())) if out else None
        if wr:
            wr.writeheader(); wr.writerows(out)
    log("scan candidates:", len(out))
