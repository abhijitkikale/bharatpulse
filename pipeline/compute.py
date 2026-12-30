"""Turn raw fetched data into the JSON payload embedded in dashboard.html. Pure functions where possible (see tests/)."""
import math
import pandas as pd
import momentum_scorer, rrg, champion, rank_screens, rs_scanner, dial_filter, momentum_rank
from config import *

OFFSETS = {"1W": pd.DateOffset(days=7), "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3),
           "6M": pd.DateOffset(months=6), "1Y": pd.DateOffset(years=1), "3Y": pd.DateOffset(years=3),
           "5Y": pd.DateOffset(years=5)}
YEARS = {"3Y": 3, "5Y": 5}


def _num(x, nd=2):
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else round(x, nd)


def period_returns(s: pd.Series, asof=None, tolerance_days=6):
    """% return per period from a date-indexed close series. 3Y/5Y are annualised. None if history is too short."""
    s = s.dropna()
    out = {p: None for p in PERIODS}
    if s.empty:
        return out
    asof = asof or s.index[-1]
    s = s[s.index <= asof]
    if s.empty:
        return out
    last = s.iloc[-1]
    if len(s) >= 2:                      # 1D = change vs the previous trading day's close
        out["1D"] = _num((last / s.iloc[-2] - 1) * 100)
    for p, off in OFFSETS.items():
        target = asof - off
        if s.index[0] > target + pd.Timedelta(days=tolerance_days):
            continue
        before = s[s.index <= target]
        base = before.iloc[-1] if len(before) else s.iloc[0]
        r = last / base
        if p in YEARS:
            r = r ** (1 / YEARS[p])
        out[p] = _num((r - 1) * 100)
    return out


def trend_flags(close: pd.Series):
    """SMA-based flags used by the strength/weakness and breadth panels."""
    c = close.dropna()
    if len(c) < 50:
        return None
    p = c.iloc[-1]
    s25, s50 = c.rolling(25).mean().iloc[-1], c.rolling(50).mean().iloc[-1]
    s200 = c.rolling(200).mean().iloc[-1] if len(c) >= 200 else float("nan")
    ok200 = not math.isnan(s200)
    return {
        "sma50": _num(s50), "sma200": _num(s200) if ok200 else None,
        "a50": bool(p > s50), "a200": bool(p > s200) if ok200 else None,
        "gc": bool(s50 > s200) if ok200 else None,                       # golden cross state (50 > 200)
        "bs": bool(p > s25 > s50 > s200) if ok200 else None,             # brutal strength
        "bw": bool(p < s25 < s50 < s200) if ok200 else None,             # brutal weakness
    }


def build_indices(allx):
    piv = allx.pivot_table(index="date", columns="Index Name", values="Closing Index Value").sort_index()
    pe = allx.pivot_table(index="date", columns="Index Name", values="P/E").sort_index()
    pb = allx.pivot_table(index="date", columns="Index Name", values="P/B").sort_index()
    dy = allx.pivot_table(index="date", columns="Index Name", values="Div Yield").sort_index()
    asof = piv.index.max()
    out = {}
    for group, table in (("benchmark", BENCHMARKS), ("sector", SECTORS)):
        for label, (nse, csv) in table.items():
            if nse not in piv.columns:
                continue
            s = piv[nse].dropna()
            wk = s.resample("W-FRI").last().dropna().tail(262)
            step = 1 if group == "benchmark" else 5
            pes = pe[nse].dropna().iloc[::-1].iloc[::step].iloc[::-1]
            last = lambda df: _num(df[nse].dropna().iloc[-1]) if df[nse].notna().any() else None
            out[label] = {
                "label": label, "group": group, "nse": nse, "csv": csv,
                "close": _num(s.iloc[-1]), "chg": _num((s.iloc[-1] / s.iloc[-2] - 1) * 100) if len(s) > 1 else None,
                "ret": period_returns(s, asof), "pe": last(pe), "pb": last(pb), "dy": last(dy),
                "wk": {"d": [d.strftime("%Y-%m-%d") for d in wk.index], "c": [_num(v) for v in wk.values]},
                "pes": {"d": [d.strftime("%Y-%m-%d") for d in pes.index], "pe": [_num(v) for v in pes.values],
                        "pb": [_num(v) for v in pb[nse].reindex(pes.index).values],
                        "dy": [_num(v) for v in dy[nse].reindex(pes.index).values]},
            }
    return out, asof, piv


def build_global(gpx, piv):
    usd_per = lambda sym, kind: (gpx[sym] if kind == "usd_per" else 1 / gpx[sym])   # USD per 1 local unit
    series = {}
    for label, (sym, f) in GLOBAL.items():
        if sym in gpx.columns:
            series[label] = (gpx[sym], usd_per(*f) if f else None)
    inr = usd_per(*INR_FX)
    for label, nse in (("Nifty 50 (India)", "Nifty 50"), ("NIFTY 500 (India)", "Nifty 500")):
        series[label] = (piv[nse], inr)
    out = []
    for label, (local, rate) in series.items():
        loc = period_returns(local)
        usd = period_returns(local * rate.reindex(local.index, method="ffill")) if rate is not None else loc
        out.append({"name": label, "local": loc, "usd": usd})
    return out


def risk_stats(c, bench, min_obs=120):
    """Beta, correlation, annualised volatility and max drawdown over ~1 year; daily returns on the benchmark's own trading days."""
    out = {"beta": None, "corr": None, "vol": None, "mdd": None}
    c = c.dropna()
    yr = c.tail(252)
    if len(yr) >= 60:
        out["mdd"] = _num(((yr / yr.cummax()) - 1).min() * 100, 1)
    if bench is not None:
        df = pd.concat([c.rename("s"), bench.rename("b")], axis=1).dropna().tail(253)
        r = df.pct_change().dropna()
        if len(r) >= min_obs and r["b"].var() > 0:
            out["beta"] = _num(r["s"].cov(r["b"]) / r["b"].var(), 2)
            out["corr"] = _num(r["s"].corr(r["b"]), 2)
            out["vol"] = _num(r["s"].std() * (252 ** 0.5) * 100, 1)
    return out


def build_stocks(cons, px, mcap, indices, bench=None):
    """Per-stock facts + membership. Universe = Nifty 500 + Microcap 250."""
    uni = pd.concat([cons[f] for f in UNIVERSE_FILES]).drop_duplicates("Symbol").set_index("Symbol")
    members = {}
    for label, meta in indices.items():
        if meta["csv"] and meta["csv"] in cons:
            members[label] = list(cons[meta["csv"]]["Symbol"])
    members["Private Bank"] = [s for s in members.get("Bank", []) if s not in set(members.get("PSU Bank", []))]
    members["Capital Market"] = [s for s in CAPITAL_MARKET_SYMBOLS if s in uni.index]
    asof = px.index.max()
    dates = list(px.index[-260:])
    stocks = {}
    for sym, row in uni.iterrows():
        col = sym + ".NS"
        if col not in px.columns:
            continue
        c = px[col].dropna()
        if len(c) < 20 or (asof - c.index[-1]).days > 7:
            continue
        flags = trend_flags(c) or {}
        hi, lo = c.tail(252).max(), c.tail(252).min()
        stocks[sym] = {
            "s": sym, "n": row["Company Name"], "i": row["Industry"], "p": _num(c.iloc[-1]),
            "d1": _num((c.iloc[-1] / c.iloc[-2] - 1) * 100), "r": period_returns(c, asof), **flags, **risk_stats(c, bench),
            "pos": _num((c.iloc[-1] - lo) / (hi - lo) * 100, 0) if hi > lo else None,
            "hi": _num(hi), "lo": _num(lo),
            "mc": _num(mcap.get(col, {}).get("v", 0) / 1e7, 0) or None,           # Rs crore
            "mck": mcap.get(col, {}).get("kind"),
            "ser": [_num(v) for v in c.reindex(dates).values],
            "s50": [_num(v) for v in c.rolling(50).mean().reindex(dates).values],
            "s200": [_num(v) for v in c.rolling(200).mean().reindex(dates).values],
        }
    ranked = sorted((s for s in stocks.values() if s["mc"]), key=lambda s: -s["mc"])
    for i, s in enumerate(ranked, 1):
        s["rk"] = i
    inv = {}
    for label in list(members):
        members[label] = [s for s in members[label] if s in stocks]
        for s in members[label]:
            inv.setdefault(s, []).append(label)
    for s, st in stocks.items():
        st["x"] = inv.get(s, [])
    return list(stocks.values()), members, [d.strftime("%Y-%m-%d") for d in dates]


def build_forward(members, px, mcap, feps):
    """Forward P/E per index = sum(mcap) / sum(forward earnings), weighted by free-float market cap.
    Also returns an estimated history: past prices over today's earnings estimates (weekly)."""
    wk = px.resample("W-FRI").last().dropna(how="all").tail(262)
    last = px.ffill().iloc[-1]
    out = {}
    for label, syms in members.items():
        cols = [s + ".NS" for s in syms if s + ".NS" in px.columns]
        allm = sum(mcap.get(c, {}).get("v", 0) or 0 for c in cols)
        use = [c for c in cols if feps.get(c, {}).get("e", 0) > 0 and (mcap.get(c, {}).get("v") or 0) > 0 and last.get(c, 0) > 0]
        if len(use) < 3 or not allm:
            continue
        m = pd.Series({c: mcap[c]["v"] for c in use})
        earn = m * pd.Series({c: feps[c]["e"] for c in use}) / last[use]          # m_i * forwardEps_i / price_i
        now = m.sum() / earn.sum()
        rel = wk[use] / last[use]
        mask = rel.notna()
        series = ((rel * m).where(mask).sum(axis=1) / (mask * earn).sum(axis=1))
        series = series[((mask * m).sum(axis=1) / m.sum()) >= 0.8].dropna()
        out[label] = {"now": _num(now), "cov": _num(100 * m.sum() / allm, 0), "n": len(use),
                      "est": {"d": [d.strftime("%Y-%m-%d") for d in series.index], "v": [_num(v) for v in series.values]}}
    return out


def build_credit(nifty, move, hy):
    """Nifty 50 aligned with MOVE and the HY spread on Nifty trading days (US series forward-filled)."""
    if move is None or hy is None or len(hy) == 0:
        return None
    start = max(hy.index.min(), move.index.min())
    n = nifty[nifty.index >= start].dropna()
    df = pd.DataFrame({"nifty": n})
    df["move"] = move.reindex(df.index.union(move.index)).ffill().reindex(df.index)
    df["hy"] = hy.reindex(df.index.union(hy.index)).ffill().reindex(df.index)
    df = df.dropna()
    return {"d": [d.strftime("%Y-%m-%d") for d in df.index], "nifty": [_num(v) for v in df["nifty"]],
            "move": [_num(v) for v in df["move"]], "hy": [_num(v) for v in df["hy"]],
            "hy_asof": hy.index.max().strftime("%d %b %Y"), "move_asof": move.index.max().strftime("%d %b %Y")}


def build_macro(frame):
    """Weekly Nifty 50 with Brent crude, the US dollar index and USD/INR on the same dates (frame columns nifty / brent / dxy / usd), for the Risk
    Monitor long-run charts. Starts where Nifty starts; a series with too little data is left out. None when there is nothing to draw."""
    if frame is None or "nifty" not in getattr(frame, "columns", []):
        return None
    df = frame.sort_index()
    df = df[df["nifty"] > 0]
    if len(df) < 100:
        return None
    out = {"d": [d.strftime("%Y-%m-%d") for d in df.index], "nifty": [_num(v) for v in df["nifty"]]}
    for c in ("brent", "dxy", "usd"):
        if c not in df.columns:
            continue
        s = df[c].where(df[c] > 0).ffill()
        if s.notna().sum() >= 100:
            out[c] = [_num(v) if pd.notna(v) else None for v in s]
            out[c + "_asof"] = s.dropna().index.max().strftime("%d %b %Y")
    return out if len(out) > 2 else None


def assemble(allx, cons, px, mcap, gpx, fii, status, feps=None, fwd_hist=None, credit=None, options=None, activity=None, ohlcv=None, rank_inputs=None, macro=None, mf=None):
    indices, asof, piv = build_indices(allx)
    stocks, members, dates = build_stocks(cons, px, mcap, indices, bench=piv["Nifty 50"] if "Nifty 50" in piv.columns else None)
    fwd = build_forward(members, px, mcap, feps or {})
    rec = {}
    if fwd_hist is not None and len(fwd_hist):
        for k, g in fwd_hist.groupby("index"):
            rec[k] = {"d": list(g["date"]), "v": [_num(v) for v in g["fpe"]]}
    for ix in indices.values():
        if ix["label"] in fwd:
            ix["fpe"] = {**fwd[ix["label"]], "rec": rec.get(ix["label"], {"d": [], "v": []})}
    return {
        "built": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asof": asof.strftime("%d %b %Y"), "stock_asof": px.index.max().strftime("%d %b %Y"),
        "periods": PERIODS, "indices": list(indices.values()), "members": members,
        "stocks": stocks, "dates": dates,
        "champion": champion.build_page(ohlcv, [s["s"] for s in stocks]) if ohlcv is not None else None,
        "rrg": rrg.build_rrg(piv, indices, members, px, names=[s["s"] for s in stocks]),
        "rs": rs_scanner.build_rs(px, piv["Nifty 50"].dropna(), stocks) if "Nifty 50" in piv.columns else None,
        "momsa": momentum_scorer.build_page(px, piv["Nifty 50"].dropna(), [s["s"] for s in stocks]) if "Nifty 50" in piv.columns else None,
        "dial": dial_filter.build_page(px, ohlcv, [s["s"] for s in stocks]),
        "mrank": momentum_rank.build_page(ohlcv, [s["s"] for s in stocks]),
        "rank": rank_screens.build_page(px, ohlcv, *(rank_inputs[:1]), piv["Nifty 50"].dropna() if "Nifty 50" in piv.columns else None, stocks,
                                        *(rank_inputs[1:])) if rank_inputs else None,
        "global": build_global(gpx, piv) if gpx is not None else [],
        "flows": fii.dropna(how="all").to_dict("records"),
        "credit": build_credit(piv["Nifty 50"], *credit) if credit else None,
        "macro": build_macro(macro),
        "mf": mf,
        "options": options,
        "activity": activity,
        "status": status,
        "mcap_note": "Free-float mcap (Yahoo float shares x price); total mcap where float is unavailable",
    }
