"""Mutual Funds tab, step 4: the rating, written in plain Python.

The page does the same arithmetic in JavaScript so the user can change weights and limits in the browser; this file is the tested twin
(tests/test_mf_page.py feeds both the same inputs and compares). Pure Python, no pandas.

Score = weighted mean of four parts, each a 0-100 percentile among peers (same category / sub-group):
  cons  Consistency       average rolling 3Y and 5Y return, share of 3Y windows beating the category average
  down  Downside          max drawdown, down-market capture (lower is better), worst 12-month return
  risk  Risk-adjusted     Sortino and Sharpe over 36 months
  rec   Recency           1Y and 2Y return
"""

RISK_FREE = 0.065
DEFAULT_WEIGHTS = {"cons": 35, "down": 25, "risk": 25, "rec": 15}
DEFAULTS = {"min_age": 3, "min_peers": 8}
MISSING_PART = 50.0     # score given to a part that cannot be worked out
FALLING = -5            # rank-percentile points over 3 months: at or below this counts as falling
SLIDING = -25           # at or below this a fund is Off-track whatever its quartile

# which raw numbers feed each part, and whether a higher number is better
PARTS = {
    "cons": [("rr3avg", True), ("rr5avg", True), ("beat3", True)],
    "down": [("mdd", True), ("dcap", False), ("worst1y", True)],
    "risk": [("sortino3", True), ("sharpe3", True)],
    "rec": [("r1", True), ("r2", True)],
}


def pct_scores(values, higher_better=True):
    """{id: number or None} -> {id: 0..100}. Ties share the average rank; None is skipped; a lone value scores 50."""
    items = [(k, v) for k, v in values.items() if v is not None]
    n = len(items)
    if n == 0:
        return {}
    if n == 1:
        return {items[0][0]: 50.0}
    items.sort(key=lambda kv: -kv[1] if higher_better else kv[1])
    out, i = {}, 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1                       # 1 = best
        for t in range(i, j + 1):
            out[items[t][0]] = 100.0 * (1 - (avg_rank - 1) / (n - 1))
        i = j + 1
    return out


def eligible(m, min_age):
    return m is not None and m.get("age") is not None and m["age"] >= min_age


def sub_scores(metrics, min_age):
    """{id: raw metrics or None} -> {id: {"cons","down","risk","rec"}} for funds old enough. A part is None when none of its numbers exist."""
    ids = [k for k, m in metrics.items() if eligible(m, min_age)]
    pc = {}
    for part, specs in PARTS.items():
        for key, hb in specs:
            pc[(part, key)] = pct_scores({k: metrics[k].get(key) for k in ids}, hb)
    out = {}
    for k in ids:
        row = {}
        for part, specs in PARTS.items():
            vals = [pc[(part, key)][k] for key, _ in specs if k in pc[(part, key)]]
            row[part] = sum(vals) / len(vals) if vals else None
        out[k] = row
    return out


def composite(subs, weights):
    """-> (score or None, partial). A part that cannot be worked out (for example Consistency for a fund under about 4 years old) counts as 50,
    the middle of the group, so missing data never helps a fund and never wipes it out. (Owner's choice, 18 Dec 2026: "option B".)
    A fund with no part at all, or weights adding to 0, gets (None, False)."""
    num = den = 0.0
    missing = False
    have = 0
    for part, w in weights.items():
        w = float(w or 0)
        if w <= 0:
            continue
        v = subs.get(part)
        if v is None:
            missing = True
            v = MISSING_PART
        else:
            have += 1
        num += w * v
        den += w
    if den == 0 or have == 0:
        return None, False
    return num / den, missing


def quartile(pct):
    return 1 if pct >= 75 else 2 if pct >= 50 else 3 if pct >= 25 else 4


def band(q, delta):
    """Form band from the quartile and the change in rank percentile over 3 month-ends (ordered rules, first match wins)."""
    if q == 4 and delta <= FALLING:
        return "Out-of-form"
    if q == 1 and delta >= FALLING:
        return "In-form"
    if q == 3 or q == 4 or delta <= SLIDING:
        return "Off-track"
    return "On-track"


def _rank(metrics, weights, min_age, min_peers):
    """{id: {"score","pct","q","partial","subs"}} for one point in time; ids that cannot be ranked are left out."""
    subs = sub_scores(metrics, min_age)
    comp = {}
    for k, s in subs.items():
        sc, partial = composite(s, weights)
        if sc is not None:
            comp[k] = (sc, partial)
    if len(comp) < min_peers:
        return {}, subs
    pct = pct_scores({k: v[0] for k, v in comp.items()})
    return {k: {"score": comp[k][0], "pct": pct[k], "q": quartile(pct[k]), "partial": comp[k][1], "subs": subs[k]} for k in comp}, subs


def rank_table(now, prev, weights=None, min_age=DEFAULTS["min_age"], min_peers=DEFAULTS["min_peers"]):
    """now / prev: {id: raw metrics or None} for the same group today and 3 month-ends ago. Returns {id: row} for every id in `now`:
    score, pct, q, band, delta, partial, ranked, new, subs. Peers "then" are the funds that were eligible then."""
    weights = weights or DEFAULT_WEIGHTS
    cur, subs_now = _rank(now, weights, min_age, min_peers)
    old, _ = _rank(prev or {}, weights, min_age, min_peers)
    out = {}
    for k in now:
        r = cur.get(k)
        if r is None:
            out[k] = {"score": None, "pct": None, "q": None, "band": None, "delta": 0.0, "partial": False, "ranked": False, "new": False,
                      "subs": subs_now.get(k)}
            continue
        o = old.get(k)
        delta = r["pct"] - o["pct"] if o else 0.0
        out[k] = {"score": r["score"], "pct": r["pct"], "q": r["q"], "band": band(r["q"], delta), "delta": delta, "partial": r["partial"],
                  "ranked": True, "new": o is None, "subs": r["subs"]}
    return out
