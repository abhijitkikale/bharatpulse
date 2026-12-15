"""Rank screens: a list of stocks, one ranking factor, a few filters (Sharpe Momentum, Low Volatility, Low Beta, Blended Momentum,
Trade-to-Trade (BE) stocks, ETF Momentum).

Two steps, kept apart on purpose (same pattern as momentum_scorer.py):
  raw_metrics()  per stock, from its own daily closes (and volume): returns, volatility, beta, averages, distance from highs, traded value.
                 Nothing here depends on the other stocks, so the page can filter and re-rank without the build.
  build_page()   collects the rows for the three lists (the 750-stock core list, BE-series stocks, ETFs) into compact JSON.
The filtering and ranking is written in pipeline/template.html (between RK-BEGIN and RK-END); tests/test_rank_screens.py runs both on the same rows.

Definitions (checked against the reference site's published tables):
  * window = calendar months back from the last date; the first close on or after (last date - N months) is the start;
  * return % = last / start - 1; volatility % = std of daily simple returns (ddof 1, including the move into the first day) x sqrt(250), over the same window;
  * Sharpe = return % / volatility % (no risk-free rate); average Sharpe = mean of the per-window Sharpes."""
import math

import numpy as np
import pandas as pd

WINDOWS = {"12M": 12, "9M": 9, "6M": 6, "3M": 3, "1M": 1}
WIN = list(WINDOWS)                                  # fixed order: the page and the stored arrays use it
ROW_COLS = (["price"] + [f"ret_{w}" for w in WIN] + [f"vol_{w}" for w in WIN]
            + ["beta", "ma200", "ema200", "below_hi1y", "below_hi5y"] + [f"pos_{w}" for w in WIN]
            + ["medval_cr", "mcap_cr", "series", "name", "industry", "src"])
MIN_BARS = {"12M": 200, "9M": 150, "6M": 90, "3M": 40, "1M": 12}    # fewer closes than this inside a window: that window is left empty
MEDVAL_DAYS, MEDVAL_MIN = 252, 60
# NSE's own price files (nse_history.py) can replace Yahoo for prices and traded value. Tried on 15 Dec 2026 against the reference site's table:
# NSE prices fit its volatility and traded value about as well as Yahoo, but its 12-month returns worse (median gap 0.34 points against 0.003 for
# Yahoo), because the site's returns are dividend-adjusted and NSE's closes are not. So it is built, tested and switched off.
USE_NSE_PRICES = False
VOL_DAYS = 250                                       # annualisation: the reference site's volatilities fit 250 trading days a year best (252 over-states them)


def _num(v, nd=2):
    return None if v is None or v != v or math.isinf(v) else round(float(v), nd)


def _window(c, asof, months):
    return c.loc[c.index >= asof - pd.DateOffset(months=months)]


def window_stats(c, asof, w):
    """(return %, volatility %, share of up days %) for one window, or (None, None, None) when the history is too short.
    Daily returns include the move from the close just before the window starts (as the reference site's numbers imply)."""
    seg = _window(c, asof, WINDOWS[w])
    if len(seg) < MIN_BARS[w] or seg.iloc[0] <= 0:
        return None, None, None
    ret = (seg.iloc[-1] / seg.iloc[0] - 1.0) * 100.0
    pos0 = c.index.get_loc(seg.index[0])
    r = c.iloc[max(pos0 - 1, 0):].pct_change().dropna()
    vol = float(r.std(ddof=1) * math.sqrt(VOL_DAYS) * 100.0) if len(r) >= 2 else None
    return float(ret), vol, float(np.mean(r > 0) * 100.0)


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
    return _median_cr((close * volume / 1e7).dropna())


def _median_cr(v):
    v = v.dropna().tail(MEDVAL_DAYS)
    v = v[v > 0]
    return float(v.median()) if len(v) >= MEDVAL_MIN else None


def raw_metrics(close, volume=None, bench=None, asof=None, turnover_cr=None, long_close=None):
    """close: Series of daily closes (dates ascending); volume: Series of shares traded or None; bench: Series of the benchmark's closes.
    turnover_cr: NSE's own daily traded value in Rs crore (used instead of close x volume when given).
    long_close: a longer adjusted close series (Yahoo, 5 years) used only for the 200-day exponential average and the 5-year high, which need
    more history than the year of NSE data. Returns a dict, or None when there are fewer than 30 closes."""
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
    lc = long_close.dropna() if long_close is not None else c
    lc = lc[lc > 0].loc[:asof]
    if not len(lc):
        lc = c
    if turnover_cr is not None:
        medval = _median_cr(turnover_cr.reindex(c.index))
    else:
        medval = median_value_cr(c, volume.reindex(c.index) if volume is not None else None)
    return {"price": price, "ret": ret, "vol": vol, "pos": pos,
            "beta": beta_vs(c, bench.loc[:asof] if bench is not None else None),
            "ma200": float(c.tail(200).mean()) if len(c) >= 200 else None,
            "ema200": float(lc.ewm(span=200, adjust=False).mean().iloc[-1]) if len(lc) >= 200 else None,
            "below_hi1y": float((1 - price / hi1) * 100.0), "below_hi5y": float((1 - float(lc.iloc[-1]) / lc.max()) * 100.0),
            "medval_cr": medval}


def to_row(raw, name, industry, mcap_cr, series, src="Yahoo"):
    """Compact array in ROW_COLS order. src says where the prices came from (NSE or Yahoo)."""
    r = [_num(raw["price"])]
    r += [_num(raw["ret"][w]) for w in WIN] + [_num(raw["vol"][w]) for w in WIN]
    r += [_num(raw["beta"]), _num(raw["ma200"]), _num(raw["ema200"]), _num(raw["below_hi1y"]), _num(raw["below_hi5y"])]
    r += [_num(raw["pos"][w], 1) for w in WIN]
    r += [_num(raw["medval_cr"], 2), _num(mcap_cr, 0), series, name, industry, src]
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


def _nse_for(nse, sym, asof):
    """(adjusted closes, traded value in Rs crore) from NSE's own file for one symbol, or None when it has no recent enough rows."""
    if not nse or nse[0] is None or sym not in nse[0].columns:
        return None
    c = nse[0][sym].dropna()
    if len(c) < 30 or (asof - c.index[-1]).days > 4:
        return None
    return c.loc[:asof], nse[1][sym].reindex(c.index)


def build_page(px, ohlcv, extra, bench, stocks, bhav=None, equity_l=None, nse=None, asof=None):
    """Everything the page needs: one row per stock for the three lists plus the column names. Never raises; None when there is nothing to show.
    px: Yahoo closes of the core list (columns 'SYM.NS'); ohlcv: its OHLCV frame (columns (field, 'SYM.NS')) or None; extra: Yahoo OHLCV frame of the BE
    and ETF symbols or None; bench: Nifty 50 closes; stocks: the dashboard's stock dicts (s, n, i, mc); bhav: NSE's recent daily files (series, lists);
    nse: (adjusted closes, traded value) from nse_history.build_series, used for prices and traded value whenever a symbol has them (Yahoo
    otherwise, and always for the 5-year high and the 200-day exponential average, which need more than a year)."""
    try:
        asof = pd.Timestamp(asof) if asof is not None else px.index.max()
        series = {}
        if bhav is not None and len(bhav):
            lastb = bhav[bhav["date"] == bhav["date"].max()]
            series = dict(zip(lastb["SYMBOL"].astype(str).str.strip(), lastb["SERIES"].astype(str).str.strip()))
        rows, uni = {}, {"core": [], "BE": [], "ETF": []}
        n_nse = 0

        def one(sym, ycol, name, industry, mcap, ser):
            nonlocal n_nse
            yc = _field_series(px, ycol) if ycol in px.columns else None
            if yc is None and extra is not None:
                yc = _field(extra, "Close", ycol)
            vol = _field(ohlcv, "Volume", ycol) if ohlcv is not None else None
            if vol is None and extra is not None:
                vol = _field(extra, "Volume", ycol)
            got = _nse_for(nse, sym, asof)
            if got is not None:
                raw = raw_metrics(got[0], None, bench, asof, turnover_cr=got[1], long_close=yc)
                src = "NSE"
            elif yc is not None and len(yc.dropna()) >= 130 and (asof - yc.dropna().index[-1]).days <= 7:
                raw = raw_metrics(yc, vol, bench, asof)
                src = "Yahoo"
            else:
                return False
            if raw is None:
                return False
            n_nse += src == "NSE"
            rows[sym] = to_row(raw, name, industry, mcap, ser, src)
            return True

        for s in stocks:
            if one(s["s"], s["s"] + ".NS", s.get("n"), s.get("i"), s.get("mc"), series.get(s["s"], "EQ")):
                uni["core"].append(s["s"])
        names = {}
        if equity_l is not None and len(equity_l):
            names = dict(zip(equity_l["SYMBOL"].astype(str).str.strip(), equity_l["NAME OF COMPANY"].astype(str).str.strip()))
        lists = extra_universes(bhav, equity_l)
        for kind in ("BE", "ETF"):
            for sym in lists[kind]:
                if sym in rows:
                    continue
                if one(sym, sym + ".NS", names.get(sym, sym), "ETF" if kind == "ETF" else None, None, "BE" if kind == "BE" else "EQ"):
                    uni[kind].append(sym)
        if not uni["core"]:
            return None
        return {"cols": ROW_COLS, "windows": WIN, "rows": rows, "uni": uni, "asof": asof.strftime("%d %b %Y"),
                "src": {"NSE": n_nse, "Yahoo": len(rows) - n_nse}}
    except Exception as e:                       # a bad night of data must not stop the dashboard
        print("rank screens skipped:", e)
        return None


def _field_series(frame, col):
    return frame[col] if frame is not None and col in frame.columns else None
