"""Momentum Score: a six-indicator 0-100 score and rank for every stock (design note kept privately; research only, not investment advice).

Each stock that passes the filters gets six indicator values on the latest close:
  1 SROC            rate of change over 125 days, smoothed by a 20-day EMA
  2 Long RSI        Wilder RSI over 125 days, smoothed by a 20-day EMA
  3 MA angle / ATR  (100-day average now - 20 days ago) / 100-day ATR
  4 Signed ADX      Wilder ADX over 50 days, negative when -DI is above +DI
  5 MACD histogram  (EMA50 - EMA125 - its EMA20) as a % of price
  6 ROC - SROC      raw 125-day change minus its smoothed value
Filters (a stock failing any is left out): 260 days of history, median traded value above the bottom 20% of the stocks, 125-day volatility
above the 10th percentile.  Then the page applies the direction floor (SROC above F), percentile-ranks each indicator across the stocks that
remain, combines them into Size / Quality / Trend / Freshness and weights them 0.40 / 0.25 / 0.20 / 0.15.

build_page() stores the raw indicator values (and the rank ten sessions ago, worked out the same way); the page works out percentiles, score,
rank and the tie band so the floor and weights can change without a rebuild.  The same formulas are written again in pipeline/template.html
(between the MR-BEGIN and MR-END markers); tests/test_momentum_rank.py runs both on the same numbers."""
import math

import numpy as np
import pandas as pd

DEFAULT_CFG = {"floor": 0.0, "w": [0.40, 0.25, 0.20, 0.15], "band": 2.0, "prev_days": 10}
P = {"roc": 125, "sroc": 20, "rsi": 125, "rsi_ema": 20, "sma": 100, "k": 20, "atr": 100, "adx": 50, "fast": 50, "slow": 125, "sig": 20}
HIST_DAYS, LIQ_DAYS, VOL_DAYS = 260, 60, 125
LIQ_CUT, VOL_CUT = 20, 10                    # percent of the stocks left out
NAMES = ["sroc", "rsi", "angle", "adx", "macd", "rocs"]


def _ema(x, n):
    return x.ewm(span=n, adjust=False).mean()


def _wilder(x, n):
    return x.ewm(alpha=1.0 / n, adjust=False).mean()


def indicators(close, high, low):
    """Frames (date x ticker) of the six indicators, in NAMES order."""
    roc = (close / close.shift(P["roc"]) - 1.0) * 100.0
    sroc = _ema(roc, P["sroc"])
    d = close.diff()
    au, ad = _wilder(d.clip(lower=0), P["rsi"]), _wilder((-d).clip(lower=0), P["rsi"])
    rsi = _ema(100.0 - 100.0 / (1.0 + au / ad), P["rsi_ema"])
    pc = close.shift(1)
    tr = np.maximum(np.maximum(high - low, (high - pc).abs()), (low - pc).abs())
    sma = close.rolling(P["sma"]).mean()
    angle = (sma - sma.shift(P["k"])) / _wilder(tr, P["atr"])
    up, dn = high.diff(), -low.diff()
    pdm, mdm = up.where((up > dn) & (up > 0), 0.0), dn.where((dn > up) & (dn > 0), 0.0)
    atr = _wilder(tr, P["adx"])
    pdi, mdi = 100.0 * _wilder(pdm, P["adx"]) / atr, 100.0 * _wilder(mdm, P["adx"]) / atr
    adx = _wilder(100.0 * (pdi - mdi).abs() / (pdi + mdi), P["adx"])
    adx = adx.where(pdi > mdi, -adx)
    macd = _ema(close, P["fast"]) - _ema(close, P["slow"])
    macdp = (macd - _ema(macd, P["sig"])) / close * 100.0
    return [sroc, rsi, angle, adx, macdp, roc - sroc]


def percentile(values):
    """100 x (stocks below + half of the stocks equal, itself included) / N, for each value."""
    v = np.asarray(values, dtype=float)
    s = np.sort(v)
    lo, hi = np.searchsorted(s, v, "left"), np.searchsorted(s, v, "right")
    return (lo + 0.5 * (hi - lo)) / len(v) * 100.0


def score_rows(rows, cfg=None):
    """rows: [{k, a: [six indicator values], pr}] already through the filters.  Returns the ranked list of those above the direction floor,
    each with score, size, quality, trend, fresh, bucket and rank.  Order: bucket (floor(score / band)) high to low, then better previous rank
    first (a stock with none goes last), then higher score; band 0 = plain score order."""
    c = {**DEFAULT_CFG, **(cfg or {})}
    R = [r for r in rows if r["a"][0] > c["floor"]]
    if not R:
        return []
    pc = [percentile([r["a"][i] for r in R]) for i in range(6)]
    wt = sum(c["w"]) or 1.0
    for j, r in enumerate(R):
        r["size"], r["quality"], r["trend"], r["fresh"] = pc[0][j], (pc[1][j] + pc[2][j]) / 2, pc[3][j], (pc[4][j] + pc[5][j]) / 2
        r["score"] = (c["w"][0] * r["size"] + c["w"][1] * r["quality"] + c["w"][2] * r["trend"] + c["w"][3] * r["fresh"]) / wt
        r["bucket"] = math.floor(r["score"] / c["band"]) if c["band"] > 0 else 0
    inf = float("inf")
    R.sort(key=lambda r: (-r["bucket"], r["pr"] if r.get("pr") is not None else inf, -r["score"], r["k"]) if c["band"] > 0 else (-r["score"], r["k"]))
    for i, r in enumerate(R, 1):
        r["rank"] = i
    return R


def _state(close, high, low, vol, ind, i):
    """Filter result and indicator values at position i: (DataFrame by ticker, counts of stocks left out by each filter)."""
    c = close.iloc[: i + 1]
    ok = (c.notna().sum() >= HIST_DAYS) & close.iloc[i].notna()
    n_hist = int((~ok).sum())
    liq = (close * vol).rolling(LIQ_DAYS, min_periods=LIQ_DAYS * 2 // 3).median().iloc[i]
    ok_liq = ok & (liq >= np.nanpercentile(liq[ok], LIQ_CUT)) if ok.any() else ok
    n_liq = int((ok & ~ok_liq).sum())
    vv = close.pct_change(fill_method=None).rolling(VOL_DAYS, min_periods=VOL_DAYS * 4 // 5).std().iloc[i] * math.sqrt(252)
    ok_vol = ok_liq & (vv >= np.nanpercentile(vv[ok_liq], VOL_CUT)) if ok_liq.any() else ok_liq
    n_vol = int((ok_liq & ~ok_vol).sum())
    df = pd.DataFrame({n: x.iloc[i] for n, x in zip(NAMES, ind)})
    ok_vol = ok_vol & df.notna().all(axis=1)
    return df[ok_vol], {"history": n_hist, "liq": n_liq, "vol": n_vol}


def build_page(ohlcv, syms, asof=None, cfg=None):
    """Raw indicator values for the stocks that pass the filters (symbols without .NS) plus the rank ten sessions ago.  Never raises; None when empty."""
    try:
        c = {**DEFAULT_CFG, **(cfg or {})}
        close = ohlcv["Close"]
        cols = {s + ".NS": s for s in syms if s + ".NS" in close.columns}
        close, high, low, vol = (ohlcv[f][list(cols)].loc[:asof] if asof is not None else ohlcv[f][list(cols)] for f in ("Close", "High", "Low", "Volume"))
        close = close.dropna(how="all")
        high, low, vol = high.reindex(close.index), low.reindex(close.index), vol.reindex(close.index)
        ind = indicators(close, high, low)
        i = len(close) - 1
        cur, ex = _state(close, high, low, vol, ind, i)
        if cur.empty:
            return None
        prev, _ = _state(close, high, low, vol, ind, i - c["prev_days"])
        pr_rank = {r["k"]: r["rank"] for r in score_rows([{"k": k, "a": list(a)} for k, a in prev.iterrows()], {**c, "band": 0})}
        rows = {cols[k]: [round(float(x), 4) for x in a] + [pr_rank.get(k)] for k, a in cur.iterrows()}
        return {"rows": rows, "cfg": c, "asof": close.index[i].strftime("%d %b %Y"), "prev_asof": close.index[i - c["prev_days"]].strftime("%d %b %Y"),
                "n": len(cols), "excluded": ex, "names": NAMES}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("momentum score skipped:", e)
        return None
