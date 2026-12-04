import datetime as dt, re, sys, time


def d2o(s):
    return dt.date.fromisoformat(str(s)[:10]).toordinal()


def o2d(o):
    return dt.date.fromordinal(int(o)).isoformat()


def ts2o(ts):
    ts = float(ts)
    if ts > 1e11:
        ts /= 1000.0
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().toordinal()


def o2ts(o):
    return int(dt.datetime.combine(dt.date.fromordinal(int(o)), dt.time(), dt.timezone.utc).timestamp())


def today():
    return dt.datetime.now(dt.timezone.utc).date().toordinal()


def log(*a):
    line = time.strftime("%H:%M:%S") + " " + " ".join(str(x) for x in a)
    print(line, file=sys.stderr, flush=True)
    try:  # keep a persistent run log (tail is committed to reports/LAST_RUN.log)
        from .config import DATA
        with open(DATA / "run.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class Budget:
    def __init__(self, hours=None):
        self.t0 = time.time()
        self.limit = hours * 3600 if hours else None

    def over(self):
        return self.limit is not None and time.time() - self.t0 > self.limit
