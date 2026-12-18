"""Mutual Funds tab, step 3: the raw numbers per fund, from NAV history.

Everything runs on a monthly grid anchored on the latest NAV date (so "1 year" means the last 12 months up to the latest NAV, not up to a month-end that
may be weeks old). A grid point holds the last NAV on or before that date. Rolling windows are calendar windows on the grid (3 years = 36 months).
Comparator is the category average: the equal-weighted mean of the group's funds that have data.
The browser turns these raw numbers into scores (see mf_scoring.py, which is the tested twin of the page's scorer).
"""
import numpy as np
import pandas as pd

from mf_scoring import RISK_FREE   # 6.5% a year, stated on the page
GRID_MONTHS = 130            # a little over 10 years of monthly points
MIN_WINDOWS = 12             # an average over fewer rolling windows than this is not reported
RF_M = (1 + RISK_FREE) ** (1 / 12) - 1


def grid(daily, anchor, months=GRID_MONTHS):
    """Monthly grid ending on `anchor`: last NAV on or before each date, NaN before the fund's first NAV."""
    anchor = pd.Timestamp(anchor)
    pts = [anchor - pd.DateOffset(months=k) for k in range(months, -1, -1)]
    idx = pd.DatetimeIndex(pts)
    if daily is None or len(daily) == 0:
        return pd.Series(np.nan, index=idx)
    d = daily.sort_index()
    out = d.reindex(d.index.union(idx)).ffill().reindex(idx)
    out[idx < d.index[0]] = np.nan
    return out.astype(float)


def _roll(m, w):
    return (m / m.shift(w)) ** (12.0 / w) - 1


def category_average(monthly):
    """monthly: {code: grid series, all on the same index}. Returns a DataFrame on that index with
    ret (mean monthly return), roll36 / roll60 (mean rolling annualised return) and idx (index of ret rebased to 100)."""
    M = pd.DataFrame(monthly)
    rets = M.pct_change(fill_method=None)
    cat = pd.DataFrame({"ret": rets.mean(axis=1, skipna=True),
                        "roll36": _roll(M, 36).mean(axis=1, skipna=True),
                        "roll60": _roll(M, 60).mean(axis=1, skipna=True)})
    first = cat["ret"].first_valid_index()
    idx = (1 + cat["ret"].fillna(0.0)).cumprod() * 100
    cat["idx"] = idx.where(cat.index >= first) if first is not None else np.nan
    return cat


def _pct(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, nd)


def _num(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


def raw_metrics(m, cat):
    """Raw numbers for one fund as of the LAST point of `m` (a grid series aligned with `cat`). None when there are under 12 months of NAVs.
    Keys: age (years), r1 r2 r3 r5 (trailing, annualised, %), rr3avg rr5avg (average rolling return, %), beat3 (% of 36-month windows that beat the
    category average), mdd (max drawdown over the last 60 months, %), worst1y (worst 12-month return, %), dcap (down-market capture, %),
    sharpe3 sortino3 (36 monthly returns, annualised). A value that cannot be computed is None."""
    valid = m.dropna()
    if len(valid) < 12:
        return None
    n = len(m)
    last = m.iloc[-1]
    if not np.isfinite(last):
        return None
    out = {"age": _num((m.index[-1] - valid.index[0]).days / 365.25)}
    for k in (1, 2, 3, 5):
        a = m.iloc[-1 - 12 * k] if n > 12 * k else np.nan
        out[f"r{k}"] = _pct((last / a) ** (1.0 / k) - 1) if np.isfinite(a) and a > 0 else None
    r36, r60, r12 = _roll(m, 36), _roll(m, 60), _roll(m, 12)
    win = slice(max(0, n - 60), n)                                   # windows ending in the last 60 months
    w3 = r36.iloc[win].dropna()
    out["rr3avg"] = _pct(w3.mean()) if len(w3) >= MIN_WINDOWS else None
    w5 = r60.iloc[win].dropna()
    out["rr5avg"] = _pct(w5.mean()) if len(w5) >= MIN_WINDOWS else None
    both = pd.concat([r36.iloc[win], cat["roll36"].iloc[win]], axis=1).dropna()
    out["beat3"] = _num(100.0 * (both.iloc[:, 0] > both.iloc[:, 1]).mean(), 1) if len(both) >= MIN_WINDOWS else None
    px = m.iloc[win].dropna()
    out["mdd"] = _pct((px / px.cummax() - 1).min()) if len(px) >= 24 else None
    w1 = r12.iloc[win].dropna()
    out["worst1y"] = _pct(w1.min()) if len(w1) >= MIN_WINDOWS else None
    ret = m.pct_change(fill_method=None).iloc[-36:]
    cret = cat["ret"].iloc[-36:]
    out["dcap"] = out["sharpe3"] = out["sortino3"] = None
    ok = ret.notna() & cret.notna()
    down = ok & (cret < 0)
    if down.sum() >= 6 and cret[down].mean() != 0:
        out["dcap"] = _num(100.0 * ret[down].mean() / cret[down].mean(), 1)
    if ret.notna().sum() == 36:
        ex = ret - RF_M
        sd = ret.std(ddof=1)
        if sd and sd > 0:
            out["sharpe3"] = _num(ex.mean() / sd * np.sqrt(12))
        dd = np.sqrt((np.minimum(ex, 0.0) ** 2).mean())
        if dd and dd > 0:
            out["sortino3"] = _num(ex.mean() / dd * np.sqrt(12))
    return out


def group_metrics(monthly, offsets=(0, 3)):
    """monthly: {code: grid series} for one peer group. Returns {code: {"m": metrics now, "p": metrics `offsets[1]` months earlier or None}},
    with the category average computed once for the group."""
    if not monthly:
        return {}
    cat = category_average(monthly)
    out = {c: {"m": None, "p": None} for c in monthly}
    for key, k in zip(("m", "p"), offsets):
        for c, m in monthly.items():
            mm = m.iloc[: len(m) - k] if k else m
            out[c][key] = raw_metrics(mm, cat.iloc[: len(cat) - k] if k else cat)
    return out
