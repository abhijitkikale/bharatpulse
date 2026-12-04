"""Stand-alone momentum score: a port of the owner's MomentumScorer (Rev 16, C#, Services/ScoringEngine.cs).

Each stock is judged on its own, never against its sector. Two steps, kept apart on purpose:
  raw_metrics()  per stock, from daily closes: % of window high, volatility, downside volatility, max drawdown, Jensen's alpha, returns.
                 Nothing here depends on the other stocks, so the page can re-weight and re-filter without the build.
  score()        across the universe: z-scores, the asymmetric normalisation, the three component scores and the total.
                 The same formulas are written again in pipeline/template.html (momentum, stand-alone method); tests/test_momentum_scorer.py
                 runs both on the same numbers.

Differences from the C# tool, on purpose:
  * a stock that lacks the history for an enabled period is left out (the C# tool would turn every z-score into NaN);
  * monthly returns are matched by calendar month, not by the exact last trading date;
  * closes are split- and dividend-adjusted (Yahoo auto_adjust), the tool used the unadjusted close."""
import math

import numpy as np
import pandas as pd

PERIOD_DAYS = {"1W": 5, "2W": 10, "1M": 21, "2M": 42, "3M": 63, "6M": 126, "12M": 252}
PERIODS = list(PERIOD_DAYS)                          # fixed order: the page and the stored arrays use it

# The owner's own saved run (MomentumScorer_20260926_1716.xlsx, Configuration sheet). The C# code's built-in defaults
# (3M 0.30, 6M 0.30, 12M 0.40) are kept as a second preset.
DEFAULT_CFG = {
    "period_w": {"1W": 0.0, "2W": 0.08, "1M": 0.16, "2M": 0.12, "3M": 0.32, "6M": 0.32, "12M": 0.0},
    "alpha_w": 0.20, "mom_w": 0.60, "vol_w": 0.20,
    "vol_sub": {"inv_vol": 0.40, "max_dd": 0.30, "down_vol": 0.30},
    "vol_lookback": 252, "ath_pct": 80.0, "rf": 6.5, "history_years": 3,
}
CODE_DEFAULT_PERIOD_W = {"1W": 0.0, "2W": 0.0, "1M": 0.0, "2M": 0.0, "3M": 0.30, "6M": 0.30, "12M": 0.40}


def normalize(z):
    """Z >= 0 -> 1 + Z ; Z < 0 -> 1 / (1 - Z)."""
    return 1.0 + z if z >= 0 else 1.0 / (1.0 - z)


def _std(values):
    v = np.asarray([x for x in values if x == x], dtype=float)
    return float(np.std(v, ddof=1)) if len(v) >= 2 else 0.0


def _monthly(close):
    """Last close of each calendar month, keyed (year, month)."""
    g = close.groupby([close.index.year, close.index.month]).last()
    return g


def monthly_returns(close):
    m = _monthly(close)
    r = (m / m.shift(1) - 1.0).dropna()
    return r


def _max_drawdown(close, lookback):
    c = close.iloc[max(0, len(close) - lookback):].to_numpy(dtype=float)
    peak, peak_i, mdd, worst_p, worst_t = c[0], 0, 0.0, 0, 0
    for i in range(1, len(c)):
        if c[i] > peak:
            peak, peak_i = c[i], i
        dd = c[i] / peak - 1.0
        if dd < mdd:
            mdd, worst_p, worst_t = dd, peak_i, i
    return mdd, worst_t - worst_p


def _alpha(close, bench_m, rf_annual):
    rf_m = (rf_annual / 100.0) / 12.0
    sm = monthly_returns(close)
    common = sm.index.intersection(bench_m.index)
    if len(common) < 6:
        return 0.0
    es = sm.loc[common].to_numpy() - rf_m
    em = bench_m.loc[common].to_numpy() - rf_m
    cov = float(np.mean((es - es.mean()) * (em - em.mean())))        # population (divide by n), as the C# tool
    var = float(np.mean((em - em.mean()) ** 2))
    beta = cov / var if var > 0 else 0.0
    return float((es.mean() - beta * em.mean()) * 12.0)


def raw_metrics(px, bench, asof=None, cfg=None):
    """px: DataFrame (date x ticker) of daily closes; bench: Series of the benchmark's daily closes (Nifty 50).
    Returns {ticker: dict} for every stock with enough data (at least 30 closes and 20 returns, volatility above 0.001)."""
    cfg = {**DEFAULT_CFG, **(cfg or {})}
    asof = pd.Timestamp(asof) if asof is not None else px.index.max()
    px = px.loc[:asof]
    start = asof - pd.DateOffset(years=cfg["history_years"])
    px = px.loc[px.index > start]
    bench = bench.loc[:asof]
    bench = bench.loc[bench.index > start].dropna()
    bench_m = monthly_returns(bench) if len(bench) > 40 else pd.Series(dtype=float)
    out = {}
    for t in px.columns:
        c = px[t].dropna()
        c = c[c > 0]
        if len(c) < 30:
            continue
        lr = np.log(c.to_numpy()[1:] / c.to_numpy()[:-1])
        if len(lr) < 20:
            continue
        vol = float(np.std(lr, ddof=1) * math.sqrt(252))
        if vol < 0.001:
            continue
        look = min(cfg["vol_lookback"], len(lr))
        rec = lr[-look:]
        neg = rec[rec < 0]
        dvol = float(np.std(neg, ddof=1) * math.sqrt(252)) if len(neg) >= 5 else vol
        mdd, dd_days = _max_drawdown(c, look)
        cur, hi = float(c.iloc[-1]), float(c.max())
        ret = {}
        for p, n in PERIOD_DAYS.items():
            ret[p] = float(cur / c.iloc[-1 - n] - 1.0) if len(c) >= n + 1 else float("nan")
        out[t] = {"price": cur, "high": hi, "pct_high": cur / hi * 100.0, "vol": vol, "dvol": dvol, "mdd": mdd, "dd_days": dd_days,
                  "alpha": _alpha(c, bench_m, cfg["rf"]) if len(bench_m) else 0.0, "ret": ret}
    return out


def score(raw, cfg=None):
    """raw: output of raw_metrics. Returns {ticker: dict of scores} for stocks that pass the high filter and have every enabled period, best first
    (a list of (ticker, dict))."""
    cfg = {**DEFAULT_CFG, **(cfg or {})}
    pw = {p: w for p, w in cfg["period_w"].items() if w > 0}
    rows = [(t, r) for t, r in raw.items()
            if r["pct_high"] >= cfg["ath_pct"] and all(r["ret"][p] == r["ret"][p] for p in pw)]
    if not rows:
        return []
    a = np.array([r["alpha"] for _, r in rows])
    a_sd = _std(a)
    a_z = (a - a.mean()) / a_sd if a_sd > 0 else np.zeros(len(a))
    tw = sum(pw.values()) or 1.0
    mom_z = np.zeros(len(rows))
    for p, w in pw.items():
        mr = np.array([r["ret"][p] / r["vol"] for _, r in rows])
        sd = _std(mr)
        mom_z += (w / tw) * ((mr - mr.mean()) / sd if sd > 0 else np.zeros(len(rows)))
    inv_vol = -np.array([r["vol"] for _, r in rows])
    inv_dd = np.array([r["mdd"] for _, r in rows])
    inv_dn = -np.array([r["dvol"] for _, r in rows])

    def z(v):
        sd = _std(v)
        return (v - v.mean()) / sd if sd > 0 else np.zeros(len(v))
    vs = cfg["vol_sub"]
    vt = (vs["inv_vol"] + vs["max_dd"] + vs["down_vol"]) or 1.0
    vol_z = (vs["inv_vol"] / vt) * z(inv_vol) + (vs["max_dd"] / vt) * z(inv_dd) + (vs["down_vol"] / vt) * z(inv_dn)
    ct = (cfg["alpha_w"] + cfg["mom_w"] + cfg["vol_w"]) or 1.0
    res = []
    for i, (t, r) in enumerate(rows):
        s_a, s_m, s_v = normalize(a_z[i]), normalize(mom_z[i]), normalize(vol_z[i])
        total = (cfg["alpha_w"] / ct) * s_a + (cfg["mom_w"] / ct) * s_m + (cfg["vol_w"] / ct) * s_v
        res.append((t, {"alpha_z": float(a_z[i]), "alpha_score": s_a, "mom_z": float(mom_z[i]), "mom_score": s_m,
                        "vol_z": float(vol_z[i]), "vol_score": s_v, "total": total}))
    res.sort(key=lambda x: -x[1]["total"])
    return res


def page_rows(raw, nd=4):
    """Compact per-stock arrays for the page: [pct_high, vol, dvol, mdd, alpha, ret x 7 in PERIODS order, dd_days]; None for a missing return."""
    def n(v):
        return None if v != v else round(float(v), nd)
    return {t: [round(r["pct_high"], 2), n(r["vol"]), n(r["dvol"]), n(r["mdd"]), n(r["alpha"])] + [n(r["ret"][p]) for p in PERIODS] + [int(r["dd_days"])]
            for t, r in raw.items()}


def build_page(px, bench, syms, asof=None):
    """Everything the page needs for the stand-alone method: raw metrics for each listed stock (symbols without .NS) plus the default settings.
    Never raises; returns None when there is nothing to show, so the rest of the page is unaffected."""
    try:
        cols = {s + ".NS": s for s in syms if s + ".NS" in px.columns}
        raw = raw_metrics(px[list(cols)], bench, asof=asof)
        rows = page_rows(raw)
        if not rows:
            return None
        return {"periods": PERIODS, "rows": {cols[t]: v for t, v in rows.items()}, "cfg": DEFAULT_CFG,
                "alt_period_w": CODE_DEFAULT_PERIOD_W, "asof": px.index.max().strftime("%d %b %Y")}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("momentum scorer skipped:", e)
        return None
