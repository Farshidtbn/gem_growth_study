"""Offline self-test with synthetic market data: exercises entry detection, features, labels, waves, report and scanner.
(The network collectors cannot be tested offline: use `python run.py check`.)"""
import json, math, os, random, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ["GEM_DATA"] = tmp + "/data"; os.environ["GEM_REPORTS"] = tmp + "/reports"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gem.db import DB
from gem.util import d2o, o2d
from gem import build, analyze, scan
from gem.config import REPORTS

random.seed(7)
db = DB(); start, end = d2o("2014-01-05"), d2o("2025-12-28"); weeks = list(range(start, end + 1, 7)); N = 900
paths = {}
# BTC (cid 1): cyclical drift
p = 800.0; btc = {}
for k, d in enumerate(weeks):
    p *= math.exp(0.012 * math.sin(k / 28.0) + random.gauss(0, 0.05)); btc[d] = p
paths[1] = dict(sym="BTC", name="Bitcoin", rows={d: (v, v * 1e6 * 20, v * 2e9 * 0.0 + 5e9, 20e6) for d, v in btc.items()}, win=False)
for cid in range(2, N + 1):
    birth = random.randint(0, len(weeks) - 60); win = random.random() < 0.14
    life = random.randint(25, 400) if random.random() < 0.5 else len(weeks)
    mc0 = math.exp(random.uniform(math.log(8e5), math.log(6e7))); px = math.exp(random.uniform(-4, 1)); circ = mc0 / px
    vr = random.uniform(0.10, 0.30) if win else random.uniform(0.02, 0.12); boom = random.randint(30, 90)
    rows = {}; lp = math.log(px)
    for k in range(birth, min(len(weeks), birth + life)):
        t = k - birth
        drift = 0.05 if (win and 10 < t < 10 + boom) else (-0.04 if win and t > 10 + boom else random.gauss(-0.004, 0.004))
        lp += drift + random.gauss(0, 0.11); price = math.exp(lp)
        rows[weeks[k]] = (price, price * circ * vr * random.lognormvariate(0, 0.5), price * circ, circ)
    paths[cid] = dict(sym="C%d" % cid, name="Coin%d" % cid, rows=rows, win=win)
snap = []
for d in weeks:
    alive = sorted(((v["rows"][d][2], c) for c, v in paths.items() if d in v["rows"]), reverse=True)
    for rk, (m, c) in enumerate(alive, 1):
        pr, vol, mc, circ = paths[c]["rows"][d]
        nomc = c % 20 == 0 and c > 1
        snap.append((d, c, paths[c]["sym"], paths[c]["name"], "coin%d" % c, rk, pr, vol, None if nomc else mc, None if nomc else circ, None if nomc else circ * 2, 20 + rk % 50))
db.many("insert or replace into snapshots values(?,?,?,?,?,?,?,?,?,?,?,?)", snap); db.build_coins()
for cid, v in paths.items():  # daily history for ~40% of coins
    if cid > 1 and random.random() < 0.4:
        ds = sorted(v["rows"]); out = []
        for a, b in zip(ds, ds[1:]):
            for j in range(7):
                f = j / 7.0; pr = math.exp(math.log(v["rows"][a][0]) * (1 - f) + math.log(v["rows"][b][0]) * f + random.gauss(0, 0.01))
                out.append([a + j, pr, pr, pr, pr, v["rows"][a][1] / 7, None if cid % 20 == 0 else pr * v["rows"][a][3]])
        db.put_prices(cid, out, "synthetic")
    if cid in (1,):
        db.put_prices(1, [[d + j, v["rows"][d][0]] * 1 and [d + j, 0, 0, 0, v["rows"][d][0], 1, v["rows"][d][2]] for d in sorted(v["rows"]) for j in range(7)], "synthetic")
for cid, v in paths.items():
    db.x("insert or replace into gecko values(?,?,?)", (cid, "g%d" % cid, json.dumps(dict(
        categories=random.sample(["Decentralized Finance (DeFi)", "Meme", "Gaming", "Layer 1 (L1)", "Artificial Intelligence"], 2),
        platforms={"ethereum": "0x" + "%040x" % cid} if cid % 3 else {}, repos=["https://github.com/x/c%d" % cid] if cid % 2 else [], hashing_algorithm=None,
        asset_platform_id="ethereum" if cid % 3 else None))))
    if v["win"] and random.random() < 0.7:
        db.x("insert into listings values(?,?,?,?,?)", ("binance", "spot", v["sym"], min(v["rows"]) + random.randint(60, 400), "synthetic"))
db.commit()
build.stage_entries(db); build.stage_features(db)
analyze.report(db); analyze.report(db, exec_only=True); scan.run_scan(db, topn=10)
rep = (REPORTS / "REPORT.md").read_text()
assert "Base rates" in rep and "Out-of-time" in rep and "Hit rate by entry market-cap band" in rep
assert (REPORTS / "REPORT_EXEC.md").exists()
assert "Executability: capacity" in rep and "Timing of the 10x winners" in rep
print(rep[:2500]); print("...\n"); print((REPORTS / "SCAN.md").read_text()[:1500])
n_e = db.q("select count(*) from entries where feats!='{}'")[0][0]; print("entries with features:", n_e)
assert n_e > 100
print("SELFTEST OK ->", REPORTS)
