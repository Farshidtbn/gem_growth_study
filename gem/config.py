"""Central config. All thresholds live here so a study can be re-run with other definitions."""
import os, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path(os.getenv("GEM_DATA", str(ROOT / "data")))
REPORTS = pathlib.Path(os.getenv("GEM_REPORTS", str(ROOT / "reports")))
for _p in (DATA, REPORTS, REPORTS / "csv"):
    _p.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA / "gem.sqlite"


def key(name):
    return os.getenv(name, "").strip()


P = dict(
    start_date="2013-04-28",          # first CoinMarketCap snapshot (Sunday)
    snapshot_step_days=7,
    hist_chunk_days=700,
    max_universe_rank=10**9,          # no rank limit: every coin that ever appears in the snapshots
    snapshot_depth=int(os.getenv("GEM_DEPTH", "100000")),   # follow the API until it returns nothing (cap only as a safety net)
    allow_no_mcap=True,               # coins with price+volume but no market cap may enter (ln_mcap stays empty)
    exclude_glitch=False,             # False: suspect-data entries (>100x one-day jump) are KEPT and reported separately
    # ---- "gem stage" entry definition (first observation satisfying all) ----
    min_mcap=100_000, max_mcap=300_000_000,
    min_vol=10_000, min_vol_pre2018=2_000,   # 24h USD volume (7-obs average when daily)
    # ---- outcome definitions ----
    horizons=[30, 90, 180, 365, 730, 1460],
    hit_mult=10.0,
    confirm_obs_daily=3,              # >=10x must hold for 3 consecutive daily closes (kills wicks / bad ticks)
    dead_gap_days=60,                 # no data for this long before data end => dead/delisted
    delist_haircut=0.7,               # assumed extra loss when exiting a dead coin after its last price
    entry_delay_days=1,               # buy at the NEXT daily close after the signal (weekly-only series: no delay)
    weekly_delist_haircut=None,       # (unused placeholder)
    weekly_exit_haircut=0.5,          # coins known only from weekly top-1000 snapshots: they may merely have left the top 1000
    glitch_jump=100.0,                # one-day price jump above this => suspect data, entry excluded from statistics
    glitch_peak=1e5,                  # peak multiple above this => suspect data
    ret_cap=1000.0,                   # multiples are capped here in means (medians are unaffected)
    exec_min_mcap=5_000_000, exec_min_vol=100_000,   # "executable" subset used for REPORT_EXEC.md and the live scanner
    exclude_regex=r"(?i)\b(wrapped|bridged|staked|tokeni[sz]ed|xstock|synthetic)\b|stablecoin",
    # ---- scanner ----
    scan_max_age_days=1095,
    # ---- analysis ----
    target="hit10_365",
    split_date="2021-01-01",
    min_n_rule=30,
)
ERAS = [("2013-2016", "2013-01-01", "2017-01-01"), ("2017-2019", "2017-01-01", "2020-01-01"),
        ("2020-2022", "2020-01-01", "2023-01-01"), ("2023-2026", "2023-01-01", "2100-01-01")]
