"""Pure-stdlib statistics (runs on Termux/PyPy without numpy)."""
import heapq, math

nan = float("nan")


def clean(x):
    return [v for v in x if v is not None and not (isinstance(v, float) and math.isnan(v))]


def mean(x):
    x = clean(x)
    return sum(x) / len(x) if x else nan


def median(x):
    x = sorted(clean(x)); n = len(x)
    return nan if not n else (x[n // 2] if n % 2 else (x[n // 2 - 1] + x[n // 2]) / 2)


def quantile(x, q):
    x = sorted(clean(x))
    if not x:
        return nan
    pos = q * (len(x) - 1); lo = int(pos); hi = min(lo + 1, len(x) - 1)
    return x[lo] + (x[hi] - x[lo]) * (pos - lo)


def std(x):
    x = clean(x)
    if len(x) < 2:
        return nan
    m = sum(x) / len(x)
    return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))


def auc(scores, labels):
    n1 = sum(labels); n0 = len(labels) - n1
    if n1 == 0 or n0 == 0:
        return nan
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores); i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    r1 = sum(ranks[i] for i in range(len(labels)) if labels[i])
    return (r1 - n1 * (n1 + 1) / 2) / (n1 * n0)


def wilson(k, n, z=1.96):
    if n == 0:
        return (nan, nan)
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def pct(x, d=1):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else ("%." + str(d) + "f%%") % (100 * x)


def num(x, d=2):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    return ("%." + str(d) + "f") % x if abs(x) < 1000 else "{:,.0f}".format(x)


def standardizer(rows, cols):
    """fit on rows(list of dict): returns (median, mean, sd, lo, hi) per col; winsorised at 1/99 pct."""
    st = {}
    for c in cols:
        v = clean([r.get(c) for r in rows])
        lo, hi = quantile(v, 0.01), quantile(v, 0.99)
        w = [min(max(a, lo), hi) for a in v]
        st[c] = (median(v), mean(w), std(w) or 1.0, lo, hi, len(v) / max(1, len(rows)))
    return st


def vec(r, cols, st):
    out = []
    for c in cols:
        med, mu, sd, lo, hi, _ = st[c]
        v = r.get(c)
        v = med if v is None or (isinstance(v, float) and math.isnan(v)) else min(max(v, lo), hi)
        out.append((v - mu) / sd)
    return out


def logistic_fit(X, y, l2=0.02, iters=300, lr=0.5):
    n, d = len(X), len(X[0]); pos = sum(y)
    wp = (n - pos) / max(pos, 1) ** 1.0; wp = min(wp, 50.0)
    w = [0.0] * d; b = 0.0
    for _ in range(iters):
        gw = [0.0] * d; gb = 0.0; tot = 0.0
        for xi, yi in zip(X, y):
            z = b + sum(a * c for a, c in zip(w, xi))
            p = 1 / (1 + math.exp(-max(min(z, 30), -30)))
            sw = wp if yi else 1.0
            e = (p - yi) * sw; tot += sw
            for k in range(d):
                gw[k] += e * xi[k]
            gb += e
        for k in range(d):
            w[k] -= lr * (gw[k] / tot + l2 * w[k])
        b -= lr * gb / tot
    return w, b


def predict(w, b, X):
    return [b + sum(a * c for a, c in zip(w, xi)) for xi in X]


def knn(q, X, k=50):
    """indices of k nearest rows (euclidean)"""
    return [i for _, i in heapq.nsmallest(k, ((sum((a - c) ** 2 for a, c in zip(q, x)), i) for i, x in enumerate(X)))]
