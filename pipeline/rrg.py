"""Relative Rotation Graph data: a port of the owner's RRG PLOT tool (rrg_dashboard.py, MomentumLAB-style z-score version of RS-Ratio / RS-Momentum, centred on 100).

The build ships WEEKLY (Friday) closes only; the page does the maths (same formulas in pipeline/template.html, between the RRG-BEGIN / RRG-END marks) so the benchmark,
the tail and the date range can change instantly. This module holds the data builder and a plain Python version of the maths, which tests/test_rrg.py compares with the page's code.

Level 1: every sector index against the chosen benchmark (Nifty 500 or Nifty 50).
Level 2: the stocks of one sector against that sector's index; stocks that belong to no sector index are measured against the benchmark."""
import numpy as np
import pandas as pd

WINDOW = 12          # weeks, the tool's default
TAIL = 8
BENCH_LABELS = ("Nifty 500", "Nifty 50")


def rolling_z_center(a, window=WINDOW):
    """100 + z-score over a rolling window, population std (ddof=0). NaN until `window` consecutive valid values; NaN when the window is flat."""
    s = pd.Series(a, dtype=float)
    mean = s.rolling(window).mean()
    sd = s.rolling(window).std(ddof=0)
    z = 100 + (s - mean) / sd
    return z.where(sd > 0).to_numpy()


def compute_rrg(prices, bench, window=WINDOW):
    """prices, bench: aligned weekly series. Returns (rs_ratio, rs_momentum) as numpy arrays."""
    p, b = np.asarray(prices, dtype=float), np.asarray(bench, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where((b != 0) & np.isfinite(p) & np.isfinite(b), 100 * p / b, np.nan)
    rsr = rolling_z_center(rs, window)
    roc = np.full(len(rsr), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        ok = np.isfinite(rsr[1:]) & np.isfinite(rsr[:-1]) & (rsr[:-1] != 0)
        roc[1:] = np.where(ok, 100 * (rsr[1:] / rsr[:-1] - 1), np.nan)
    return rsr, rolling_z_center(roc, window)


def quadrant(rsr, rsm):
    if rsr is None or rsm is None or rsr != rsr or rsm != rsm:
        return "Unknown"
    if rsr >= 100:
        return "Leading" if rsm >= 100 else "Weakening"
    return "Lagging" if rsm < 100 else "Improving"


def _list(s, nd=2):
    return [None if v != v else round(float(v), nd) for v in s]


def build_rrg(piv, indices, members, px, names=None):
    """piv: NSE index closes (date x NSE name); indices: {label: meta with group and nse}; members: {label: [symbols]}; px: stock closes (date x SYMBOL.NS); names: the symbols the page lists.
    Returns the dict the page reads, or None when the benchmark data is missing."""
    try:
        nse = {l: m["nse"] for l, m in indices.items() if m["nse"] in piv.columns}
        if "Nifty 500" not in nse:
            return None
        wk = piv[list(nse.values())].resample("W-FRI").last()
        wk = wk[wk[nse["Nifty 500"]].notna()]
        dates = wk.index
        def ser(l):
            return wk[nse[l]].ffill(limit=2).to_numpy()
        bench = {l: _list(ser(l)) for l in BENCH_LABELS if l in nse}
        sectors = {l: _list(ser(l)) for l, m in indices.items() if m["group"] == "sector" and l in nse}
        sec_members = {l: [s for s in members.get(l, []) if s + ".NS" in px.columns] for l in sectors}
        in_sector = {s for v in sec_members.values() for s in v}
        listed = sorted(names) if names else sorted(c[:-3] for c in px.columns if c.endswith('.NS'))
        pw = px.resample("W-FRI").last().reindex(dates).ffill(limit=2)
        stocks = {}
        for s in listed:
            col = s + ".NS"
            if col in pw.columns and pw[col].notna().sum() > 2 * WINDOW:
                stocks[s] = _list(pw[col].to_numpy())
        groups = {l: [s for s in v if s in stocks] for l, v in sec_members.items()}
        groups = {l: v for l, v in groups.items() if v}
        other = [s for s in stocks if s not in in_sector]
        return {"dates": [d.strftime("%Y-%m-%d") for d in dates], "bench": bench, "sectors": sectors, "stocks": stocks,
                "groups": groups, "other": other, "window": WINDOW, "tail": TAIL}
    except Exception as e:                       # never stop the dashboard build
        print("RRG skipped:", e)
        return None
