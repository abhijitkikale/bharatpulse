"""Relative Strength (RS) scanner, in the spirit of StockEdge's "Adaptive Relative Strength" scans (their public article; their exact formula is not published).

SRS (Standard Relative Strength): the stock's return over the last 123 trading days minus Nifty 50's, in percentage points. Above 0 = beating the index.
ARS (Adaptive Relative Strength): the same measure, but counted from an anchor date instead of a fixed window. Our anchor rule (our choice, the article names none):
the turning point of the last Nifty 50 swing of 10% or more (a 10% fall from a high marks that high as a turn; a 10% rise from a low marks that low).
"Going above 0 today" = the value was 0 or below at the previous close and is above 0 at the latest close; "going below" is the mirror.
"""
import numpy as np
import pandas as pd

WINDOW = 123
SWING = 0.10
LOOKBACK = 250            # bars searched for the last sign change of SRS
COLS = ["sym", "name", "ind", "mc", "srs", "ars", "srs_prev", "ars_prev", "since"]


def swing_anchor(bench, swing=SWING):
    """Last confirmed turning point of `bench` (closes) after a move of `swing` or more: {"date","price","kind","move"} or None.
    A high is confirmed once price has fallen `swing` from it; a low once price has risen `swing` from it."""
    c = bench.dropna()
    if len(c) < 3:
        return None
    v, idx = c.values.astype(float), c.index
    hi = lo = v[0]
    hi_i = lo_i = 0
    trend, piv = None, []
    for i in range(1, len(v)):
        x = v[i]
        if trend is None:
            if x > hi:
                hi, hi_i = x, i
            if x < lo:
                lo, lo_i = x, i
            if x <= hi * (1 - swing):
                piv.append((hi_i, "high")); trend = "down"; lo, lo_i = x, i
            elif x >= lo * (1 + swing):
                piv.append((lo_i, "low")); trend = "up"; hi, hi_i = x, i
        elif trend == "up":
            if x > hi:
                hi, hi_i = x, i
            elif x <= hi * (1 - swing):
                piv.append((hi_i, "high")); trend = "down"; lo, lo_i = x, i
        else:
            if x < lo:
                lo, lo_i = x, i
            elif x >= lo * (1 + swing):
                piv.append((lo_i, "low")); trend = "up"; hi, hi_i = x, i
    if not piv:
        return None
    i, kind = piv[-1]
    return {"date": idx[i], "price": float(v[i]), "kind": kind, "move": float(v[-1] / v[i] - 1) * 100}


def _round(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


def build_rs(px, bench, stocks, window=WINDOW):
    """px: closes of the core list (columns 'SYM.NS'); bench: Nifty 50 closes (any longer history is fine); stocks: the dashboard's stock dicts.
    Returns the payload for the page or None when there is not enough data. Never raises."""
    try:
        b_full = bench.dropna()
        common = px.index.intersection(b_full.index)
        if len(common) < window + 3:
            return None
        P, B = px.loc[common], b_full.loc[common]
        srs = (P / P.shift(window) - 1).sub(B / B.shift(window) - 1, axis=0) * 100
        anchor = swing_anchor(b_full)
        ars_now = ars_prev = None
        a_pos = None
        if anchor is not None and anchor["date"] >= common[0]:
            a_pos = int(common.searchsorted(anchor["date"]))
            if a_pos <= len(common) - 3:
                def ars(k):
                    r = (P.iloc[k] / P.iloc[a_pos] - 1) - (B.iloc[k] / B.iloc[a_pos] - 1)
                    return r * 100
                ars_now, ars_prev = ars(-1), ars(-2)
        rows = []
        tail = srs.iloc[-LOOKBACK:]
        for s in stocks:
            col = s["s"] + ".NS"
            if col not in srs.columns or not np.isfinite(P[col].iloc[-1]):
                continue
            now, prev = srs[col].iloc[-1], srs[col].iloc[-2]
            if not np.isfinite(now):
                continue
            arr = tail[col].values
            pos_now = arr[-1] > 0
            ch = [i for i in range(len(arr) - 2, -1, -1) if np.isfinite(arr[i]) and (arr[i] > 0) != pos_now]
            since = (len(arr) - 1 - ch[0]) if ch else None
            rows.append([s["s"], s.get("n"), s.get("i"), s.get("mc"), _round(now), _round(ars_now[col]) if ars_now is not None else None,
                         _round(prev), _round(ars_prev[col]) if ars_prev is not None else None, since])
        if not rows:
            return None
        return {"asof": common[-1].strftime("%d %b %Y"), "window": window, "cols": COLS, "rows": rows,
                "anchor": None if anchor is None or ars_now is None else {"date": anchor["date"].strftime("%d %b %Y"), "kind": anchor["kind"],
                                                                         "move": _round(anchor["move"], 1)},
                "lookback": LOOKBACK}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("RS scanner skipped:", e)
        return None
