"""Rank screens: a list of stocks, one ranking factor, a few filters (Sharpe Momentum, Low Volatility, Low Beta, Blended Momentum,
Trade-to-Trade (BE) stocks, ETF Momentum).

Two steps, kept apart on purpose (same pattern as momentum_scorer.py):
  raw_metrics()  per stock, from its own daily closes (and volume): returns, volatility, beta, averages, distance from highs, traded value.
                 Nothing here depends on the other stocks, so the page can filter and re-rank without the build.
  build_page()   collects the rows for the three lists (the 750-stock core list, BE-series stocks, ETFs) into compact JSON.
The filtering and ranking is written in pipeline/template.html (between RK-BEGIN and RK-END); tests/test_rank_screens.py runs both on the same rows.

Definitions (checked against the reference site's published tables):
  * window = calendar months back from the last date; the first close on or after (last date - N months) is the start;
  * return % = last / start - 1; volatility % = std of daily LOG returns (ddof 1) x sqrt(252), over the same window;
  * Sharpe = return % / volatility % (no risk-free rate); average Sharpe = mean of the per-window Sharpes."""
import math

import numpy as np
import pandas as pd

WINDOWS = {"12M": 12, "9M": 9, "6M": 6, "3M": 3, "1M": 1}
WIN = list(WINDOWS)                                  # fixed order: the page and the stored arrays use it
ROW_COLS = (["price"] + [f"ret_{w}" for w in WIN] + [f"vol_{w}" for w in WIN]
            + ["beta", "ma200", "ema200", "below_hi1y", "below_hi5y"] + [f"pos_{w}" for w in WIN]
            + ["medval_cr", "mcap_cr", "series", "name", "industry"])
MIN_BARS = {"12M": 200, "9M": 150, "6M": 90, "3M": 40, "1M": 12}    # fewer closes than this inside a window: that window is left empty
MEDVAL_DAYS, MEDVAL_MIN = 252, 60


def _num(v, nd=2):
    return None if v is None or v != v or math.isinf(v) else round(float(v), nd)


def _window(c, asof, months):
    return c.loc[c.index >= asof - pd.DateOffset(months=months)]


def window_stats(c, asof, w):
    """(return %, volatility %, share of up days %) for one window, or (None, None, None) when the history is too short."""
    seg = _window(c, asof, WINDOWS[w])
    if len(seg) < MIN_BARS[w] or seg.iloc[0] <= 0:
        return None, None, None
    ret = (seg.iloc[-1] / seg.iloc[0] - 1.0) * 100.0
    lr = np.log(seg.to_numpy()[1:] / seg.to_numpy()[:-1])
    vol = float(np.std(lr, ddof=1) * math.sqrt(252) * 100.0) if len(lr) >= 2 else None
    pos = float(np.mean(seg.pct_change().dropna() > 0) * 100.0)
    return float(ret), vol, pos


def sharpe(ret, vol):
    """Return divided by volatility, both in percent; None when either is missing or the volatility is zero."""
    if ret is None or vol is None or vol <= 1e-9:
        return None
    return ret / vol


def beta_vs(c, bench, bars=252, min_obs=120):
    if bench is None:
        return None
    df = pd.concat([c.rename("s"), bench.rename("b")], axis=1).dropna().tail(bars + 1)
    r = df.pct_change().dropna()
    if len(r) < min_obs or r["b"].var() <= 0:
        return None
    return float(r["s"].cov(r["b"]) / r["b"].var())


def median_value_cr(close, volume):
    """Median daily traded value in Rs crore over the last year: close x volume (Yahoo; approximate)."""
    if volume is None:
        return None
    v = (close * volume).dropna().tail(MEDVAL_DAYS)
    v = v[v > 0]
    return float(v.median() / 1e7) if len(v) >= MEDVAL_MIN else None


def raw_metrics(close, volume=None, bench=None, asof=None):
    """close: Series of daily closes (dates ascending); volume: Series of daily shares traded or None; bench: Series of the benchmark's closes.
    Returns a dict, or None when there are fewer than 30 closes."""
    c = close.dropna()
    c = c[c > 0]
    if len(c) < 30:
        return None
    asof = pd.Timestamp(asof) if asof is not None else c.index[-1]
    c = c.loc[:asof]
    ret, vol, pos = {}, {}, {}
    for w in WIN:
        ret[w], vol[w], pos[w] = window_stats(c, asof, w)
    price = float(c.iloc[-1])
    hi1 = _window(c, asof, 12).max()
    return {"price": price, "ret": ret, "vol": vol, "pos": pos,
            "beta": beta_vs(c, bench.loc[:asof] if bench is not None else None),
            "ma200": float(c.tail(200).mean()) if len(c) >= 200 else None,
            "ema200": float(c.ewm(span=200, adjust=False).mean().iloc[-1]) if len(c) >= 200 else None,
            "below_hi1y": float((1 - price / hi1) * 100.0), "below_hi5y": float((1 - price / c.max()) * 100.0),
            "medval_cr": median_value_cr(c, volume.reindex(c.index) if volume is not None else None)}


def to_row(raw, name, industry, mcap_cr, series):
    """Compact array in ROW_COLS order."""
    r = [_num(raw["price"])]
    r += [_num(raw["ret"][w]) for w in WIN] + [_num(raw["vol"][w]) for w in WIN]
    r += [_num(raw["beta"]), _num(raw["ma200"]), _num(raw["ema200"]), _num(raw["below_hi1y"]), _num(raw["below_hi5y"])]
    r += [_num(raw["pos"][w], 1) for w in WIN]
    r += [_num(raw["medval_cr"], 2), _num(mcap_cr, 0), series, name, industry]
    return r


def extra_universes(bhav, equity_l):
    """The two lists that are not in the 750-stock core list, read from NSE's own files.
    BE = symbols in the BE series on the newest day. ETF = EQ-series symbols that are not in NSE's equity list (funds trade in EQ but are listed apart).
    Symbols that did not trade on the newest day are dropped. Returns {"BE": [...], "ETF": [...]}."""
    empty = {"BE": [], "ETF": []}
    if bhav is None or equity_l is None or not len(bhav) or not len(equity_l):
        return empty
    last = bhav[bhav["date"] == bhav["date"].max()]
    last = last[pd.to_numeric(last["TTL_TRD_QNTY"], errors="coerce").fillna(0) > 0]
    listed = set(equity_l["SYMBOL"].astype(str).str.strip())
    ser = last["SERIES"].astype(str).str.strip()
    sym = last["SYMBOL"].astype(str).str.strip()
    return {"BE": sorted(sym[(ser == "BE") & sym.isin(listed)]), "ETF": sorted(sym[(ser == "EQ") & ~sym.isin(listed)])}


def _field(frame, field, col):
    key = (field, col)
    return frame[key] if frame is not None and key in frame.columns else None


def build_page(px, ohlcv, extra, bench, stocks, bhav=None, equity_l=None):
    """Everything the page needs: one row per stock for the three lists plus the column names. Never raises; None when there is nothing to show.
    px: closes of the core list (columns 'SYM.NS'); ohlcv: its OHLCV frame (columns (field, 'SYM.NS')) or None; extra: OHLCV frame of the BE and ETF
    symbols or None; bench: Nifty 50 closes; stocks: the dashboard's stock dicts (s, n, i, mc)."""
    try:
        asof = px.index.max()
        series = {}
        if bhav is not None and len(bhav):
            lastb = bhav[bhav["date"] == bhav["date"].max()]
            series = dict(zip(lastb["SYMBOL"].astype(str).str.strip(), lastb["SERIES"].astype(str).str.strip()))
        rows, uni = {}, {"core": [], "BE": [], "ETF": []}
        for s in stocks:
            col = s["s"] + ".NS"
            if col not in px.columns:
                continue
            raw = raw_metrics(px[col], _field(ohlcv, "Volume", col), bench, asof)
            if raw is None:
                continue
            rows[s["s"]] = to_row(raw, s.get("n"), s.get("i"), s.get("mc"), series.get(s["s"], "EQ"))
            uni["core"].append(s["s"])
        names = {}
        if equity_l is not None and len(equity_l):
            names = dict(zip(equity_l["SYMBOL"].astype(str).str.strip(), equity_l["NAME OF COMPANY"].astype(str).str.strip()))
        lists = extra_universes(bhav, equity_l)
        for kind in ("BE", "ETF"):
            for sym in lists[kind]:
                col = sym + ".NS"
                if sym in rows or extra is None:
                    continue
                cl = _field(extra, "Close", col)
                if cl is None:
                    continue
                cl = cl.dropna()
                if len(cl) < 130 or (asof - cl.index[-1]).days > 7:
                    continue
                raw = raw_metrics(cl, _field(extra, "Volume", col), bench, asof)
                if raw is None:
                    continue
                rows[sym] = to_row(raw, names.get(sym, sym), "ETF" if kind == "ETF" else None, None, "BE" if kind == "BE" else "EQ")
                uni[kind].append(sym)
        if not uni["core"]:
            return None
        return {"cols": ROW_COLS, "windows": WIN, "rows": rows, "uni": uni, "asof": asof.strftime("%d %b %Y")}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("rank screens skipped:", e)
        return None
