"""Dial & Filter: a dual-momentum scanner for the stock list (design note kept privately; research only, not investment advice).

Two tests on every stock, then a dial that says how many of 20 slots to fill:
  1. Score = 0.4 A(3)/s(3) + 0.2 A(6)/s(6) + 0.2 A(9)/s(9) + 0.2 A(12)/s(12), where each window k ends ONE MONTH before the latest close,
     A(k) = (stock return - hurdle return) x 12 / k, s(k) = annualised volatility of daily returns over that window (floored at the 10th
     percentile across the stocks, so a stock stuck at a circuit limit cannot win).  The hurdle is a fixed 6.5% a year (fixed deposit).
  2. A stock qualifies when Score > 0 and its latest close is above its 200-day average (no skipped month).
  Breadth = qualifying / eligible stocks.  Slots = floor((breadth - lo) / ((hi - lo) / 20)), kept between 0 and 20.

build_page() stores the raw numbers per stock (the four window returns, the four floored volatilities, the 200-day gap, liquidity); the page
works out score, qualifier, dial and ranking so the settings can be changed without a rebuild.  The same formulas are written again in
pipeline/template.html (between the DF-BEGIN and DF-END markers); tests/test_dial_filter.py runs both on the same numbers.

Not here on purpose: anything about holdings (exits, two-step dial, half-books).  The page shows the picture for a fresh book as of the latest close."""
import math

import numpy as np
import pandas as pd

WINDOWS = (3, 6, 9, 12)
DEFAULT_CFG = {
    "weights": [0.4, 0.2, 0.2, 0.2],
    "hurdle": 6.5,                 # % a year, fixed deposit
    "lo": 20.0, "hi": 50.0,        # breadth (%) at which the dial is at 0 and at 20 slots
    "slots": 20, "cap": 3,         # book size, maximum names from one sector
    "enter": 20, "hold": 35,       # rank to enter (newcomer) / to stay (kept for the hold zone label)
    "min_value": 5.0,              # median daily traded value, Rs crore
    "max_lock": 10.0,              # % of recent days with high = low (stuck at a circuit limit)
}
VOL_FLOOR_PCT = 10                 # percentile of the volatility across the stocks
LIQ_DAYS = 60                      # sessions used for liquidity and circuit-lock checks
MIN_HISTORY_MONTHS = 13


def hurdle_return(h_pct, k):
    """Return of a fixed deposit paying h_pct a year over k months."""
    return (1.0 + h_pct / 100.0) ** (k / 12.0) - 1.0


def score_stock(r, s, h_pct, weights=None):
    """r: the four window returns (fractions), s: the four volatilities (fractions a year), h_pct: hurdle in % a year."""
    w = weights or DEFAULT_CFG["weights"]
    t = 0.0
    for k, rk, sk, wk in zip(WINDOWS, r, s, w):
        t += wk * ((rk - hurdle_return(h_pct, k)) * 12.0 / k) / sk
    return t


def dial_slots(breadth_pct, lo, hi, slots=20):
    """Number of invested slots for a breadth (both in %); 0 at lo or below, all slots at hi or above."""
    if hi <= lo:
        return slots if breadth_pct >= hi else 0
    step = (hi - lo) / slots
    return int(max(0, min(slots, math.floor((breadth_pct - lo) / step + 1e-9))))


def select(rows, cfg):
    """rows: [{k, score, ok (qualifies), sec}] already filtered to eligible stocks.  Returns (ranked qualifiers, slots, breadth %, picks).
    Each ranked qualifier gets rank (among qualifiers only), cap (True when its sector is not already full above it) and zone
    'buy' (rank <= enter), 'hold' (rank <= hold), or ''.  picks = the stocks a fresh book would hold: the first `slots` buy-zone names that pass the cap."""
    elig = len(rows)
    q = sorted([r for r in rows if r["ok"]], key=lambda r: -r["score"])
    breadth = 100.0 * len(q) / elig if elig else 0.0
    slots = dial_slots(breadth, cfg["lo"], cfg["hi"], cfg["slots"])
    used, picks = {}, []
    for i, r in enumerate(q, 1):
        r["rank"] = i
        n = used.get(r["sec"], 0)
        r["cap"] = n < cfg["cap"]
        if r["cap"]:
            used[r["sec"]] = n + 1
        r["zone"] = "buy" if i <= cfg["enter"] else "hold" if i <= cfg["hold"] else ""
        if r["cap"] and r["zone"] == "buy" and len(picks) < slots:
            picks.append(r["k"])
    return q, slots, breadth, picks


def _at(c, date):
    """Last close on or before date (None when the series starts later)."""
    if c.index[0] > date:
        return None
    return float(c.loc[:date].iloc[-1])


def raw_rows(px, ohlcv=None, asof=None):
    """px: DataFrame (date x ticker) of adjusted daily closes.  ohlcv: optional frame with (field, ticker) columns for liquidity.
    Returns ({ticker: dict}, window end date, {k: volatility floor}).  A stock without MIN_HISTORY_MONTHS of closes is left out."""
    asof = pd.Timestamp(asof) if asof is not None else px.index.max()
    px = px.loc[:asof]
    end = asof - pd.DateOffset(months=1)
    starts = {k: end - pd.DateOffset(months=k) for k in WINDOWS}
    first_ok = asof - pd.DateOffset(months=MIN_HISTORY_MONTHS)
    out, sig = {}, {k: [] for k in WINDOWS}
    for t in px.columns:
        c = px[t].dropna()
        c = c[c > 0]
        if len(c) < 200 or c.index[0] > first_ok:
            continue
        rets, vols = [], []
        for k in WINDOWS:
            p0, p1 = _at(c, starts[k]), _at(c, end)
            seg = c.loc[(c.index > starts[k]) & (c.index <= end)]
            if p0 is None or p1 is None or len(seg) < 15:
                break
            rets.append(p1 / p0 - 1.0)
            vols.append(float(seg.pct_change().dropna().std(ddof=1) * math.sqrt(252)))
        else:
            ma = float(c.iloc[-200:].mean())
            out[t] = {"r": rets, "s": vols, "p200": (float(c.iloc[-1]) / ma - 1.0) * 100.0}
            for k, v in zip(WINDOWS, vols):
                sig[k].append(v)
    floor = {k: float(np.percentile(v, VOL_FLOOR_PCT)) if v else 0.0 for k, v in sig.items()}
    for d in out.values():
        d["s"] = [max(v, floor[k], 1e-6) for k, v in zip(WINDOWS, d["s"])]
    if ohlcv is not None:
        try:
            f = ohlcv.loc[:asof].tail(LIQ_DAYS)
            val = (f["Close"] * f["Volume"]).median() / 1e7                       # Rs crore a day
            lock = ((f["High"] == f["Low"]) & f["High"].notna()).sum() / f["High"].notna().sum().clip(lower=1) * 100.0
            for t, d in out.items():
                d["liq"] = None if t not in val.index or val[t] != val[t] else float(val[t])
                d["lock"] = None if t not in lock.index else float(lock[t])
        except Exception as e:                                                         # liquidity is a filter, not the score
            print("dial & filter: liquidity skipped:", e)
    return out, end, floor


def page_rows(raw, nd=4):
    """[r3, r6, r9, r12, s3, s6, s9, s12, % above the 200-day average, median traded value (Rs crore) or None, % locked days or None]."""
    def n(v, d=nd):
        return None if v is None or v != v else round(float(v), d)
    return {t: [n(x) for x in d["r"]] + [n(x) for x in d["s"]] + [n(d["p200"], 2), n(d.get("liq"), 2), n(d.get("lock"), 1)] for t, d in raw.items()}


def build_page(px, ohlcv, syms, asof=None):
    """Everything the page needs (symbols without .NS).  Never raises; returns None when there is nothing to show."""
    try:
        cols = {s + ".NS": s for s in syms if s + ".NS" in px.columns}
        raw, end, floor = raw_rows(px[list(cols)], ohlcv, asof=asof)
        rows = page_rows(raw)
        if not rows:
            return None
        return {"windows": list(WINDOWS), "rows": {cols[t]: v for t, v in rows.items()}, "cfg": DEFAULT_CFG,
                "asof": px.index.max().strftime("%d %b %Y"), "end": end.strftime("%d %b %Y"), "liq": ohlcv is not None}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("dial & filter skipped:", e)
        return None
