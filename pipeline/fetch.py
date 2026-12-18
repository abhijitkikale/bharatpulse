"""Source fetchers. Each returns (data, status) and never raises, so one failed source can't break the build."""
import io, os, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests, yfinance as yf
from config import *

IDX_CACHE.mkdir(parents=True, exist_ok=True)


def _get(url, tries=3, **kw):
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=25, **kw)
            return r
        except requests.RequestException:
            time.sleep(1.5 * (i + 1))
    return None


# ---------- NSE all-indices daily close archive (closes + P/E, P/B, yield) ----------
def _fetch_day(d: dt.date):
    f = IDX_CACHE / f"{d:%Y%m%d}.csv"
    if f.exists():
        return f.stat().st_size > 0
    r = _get(f"{ARCHIVE}ind_close_all_{d:%d%m%Y}.csv")
    if r is None:
        return False
    if r.status_code == 200 and r.text.startswith("Index Name"):
        f.write_text(r.text, encoding="utf-8")
        return True
    if r.status_code == 404 and (dt.date.today() - d).days > 4:
        f.write_text("", encoding="utf-8")        # holiday marker; recent 404s may just be unpublished
    return False


def fetch_index_history():
    days = [d.date() for d in pd.bdate_range(HISTORY_START, dt.date.today())]
    with ThreadPoolExecutor(12) as ex:
        list(ex.map(_fetch_day, days))
    frames = []
    for f in sorted(IDX_CACHE.glob("*.csv")):
        if f.stat().st_size == 0:
            continue
        df = pd.read_csv(f)
        df["date"] = pd.to_datetime(df["Index Date"], format="%d-%m-%Y", errors="coerce")
        frames.append(df)
    if not frames:
        return None, "failed: no index files"
    allx = pd.concat(frames)
    allx["Index Name"] = allx["Index Name"].str.strip()
    for c in ["Closing Index Value", "P/E", "P/B", "Div Yield"]:
        allx[c] = pd.to_numeric(allx[c], errors="coerce")
    last = allx["date"].max()
    return allx, f"ok ({last:%d-%b-%Y})"


# ---------- constituents ----------
def fetch_constituents():
    out, status = {}, []
    files = {v[1] for d in (BENCHMARKS, SECTORS) for v in d.values() if v[1]} | set(UNIVERSE_FILES)
    def one(fn):
        cache = DATA / "cons" / fn
        r = _get(ARCHIVE + fn)
        if r is not None and r.status_code == 200:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(r.text, encoding="utf-8")           # keep the last good copy for when NSE blocks us
            return fn, pd.read_csv(io.StringIO(r.text)), False
        if cache.exists():
            return fn, pd.read_csv(cache), True
        return fn, None, False
    stale = 0
    with ThreadPoolExecutor(8) as ex:
        for fn, df, used_cache in ex.map(one, files):
            if df is None:
                status.append(fn)
            else:
                out[fn] = df
                stale += used_cache
    note = f"; {stale} lists from saved copy" if stale else ""
    return out, ("ok" + note if not status else "partial; missing " + ", ".join(status) + note)


# ---------- stocks via Yahoo ----------
def _yf_close(symbols, period=None, start=None):
    frames = []
    for i in range(0, len(symbols), 100):
        chunk = symbols[i:i + 100]
        for attempt in range(3):
            try:
                d = yf.download(chunk, period=period, start=start, auto_adjust=True, progress=False, threads=True)
                c = d["Close"] if len(chunk) > 1 else d["Close"].to_frame(chunk[0])
                frames.append(c)
                break
            except Exception:
                time.sleep(3 * (attempt + 1))
    return pd.concat(frames, axis=1) if frames else pd.DataFrame()


def merge_prices(old, new):
    """Fresh Yahoo rows win; cached rows Yahoo did not return are kept. Yahoo sometimes answers with a stale
    batch (data only up to a few days ago), which must never wipe newer prices we already hold."""
    if new is None or new.empty:
        return old
    return new.combine_first(old).sort_index()


def fetch_stock_prices(symbols):
    cache = DATA / "stock_prices.pkl"
    old = pd.read_pickle(cache) if cache.exists() else None
    if old is not None and set(symbols) <= set(old.columns):
        new = _yf_close(symbols, start=(old.index.max() - pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
        px = merge_prices(old, new)
    else:
        px = _yf_close(symbols, period="5y")
    px = px.dropna(how="all").sort_index()
    px = px[~px.index.duplicated(keep="last")]
    if px.empty:
        return old, "failed"
    # Yahoo sometimes returns a stale batch: refetch tickers whose last price lags the rest, in small batches.
    for attempt in range(2):
        last = px.apply(lambda c: c.last_valid_index())
        stale = [s for s in px.columns if last[s] is None or last[s] < px.index.max() - pd.Timedelta(days=4)]
        if not stale:
            break
        for i in range(0, len(stale), 20):
            fix = _yf_close(stale[i:i + 20], period="5y")
            if not fix.empty:
                px = px.reindex(px.index.union(fix.index))
                for c in fix.columns:
                    px[c] = fix[c].reindex(px.index)
        time.sleep(2)
    px.to_pickle(cache)
    return px, f"ok ({px.index.max():%d-%b-%Y}, {px.shape[1]} tickers)"


OHLCV_FIELDS = ("Open", "High", "Low", "Close", "Volume")


def _yf_ohlcv(symbols, period=None, start=None):
    """Yahoo daily Open/High/Low/Close/Volume (split- and dividend-adjusted), columns (field, symbol)."""
    frames = []
    for i in range(0, len(symbols), 100):
        chunk = symbols[i:i + 100]
        for attempt in range(3):
            try:
                d = yf.download(chunk, period=period, start=start, auto_adjust=True, progress=False, threads=True)
                if not isinstance(d.columns, pd.MultiIndex):
                    d.columns = pd.MultiIndex.from_product([d.columns, [chunk[0]]])
                frames.append(d.loc[:, [c for c in d.columns if c[0] in OHLCV_FIELDS]])
                break
            except Exception:
                time.sleep(3 * (attempt + 1))
    return pd.concat(frames, axis=1) if frames else pd.DataFrame()


def fetch_stock_ohlcv(symbols):
    """5 years of daily OHLCV for the Champion patterns, kept between runs in data/stock_ohlcv.pkl (first run downloads everything, later runs the last 10 days).
    Returns (frame or None, status); never raises."""
    cache = DATA / "stock_ohlcv.pkl"
    try:
        old = pd.read_pickle(cache) if cache.exists() else None
        if old is not None and set(symbols) <= set(old.columns.get_level_values(1)):
            new = _yf_ohlcv(symbols, start=(old.index.max() - pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
            ohlcv = new.combine_first(old) if not new.empty else old
        else:
            ohlcv = _yf_ohlcv(symbols, period="5y")
        ohlcv = ohlcv.dropna(how="all").sort_index()
        ohlcv = ohlcv[~ohlcv.index.duplicated(keep="last")]
        if ohlcv.empty:
            return old, "failed" + ("; using cached" if old is not None else "")
        ohlcv.to_pickle(cache)
        return ohlcv, f"ok ({ohlcv.index.max():%d-%b-%Y}, {len(set(ohlcv.columns.get_level_values(1)))} tickers)"
    except Exception as e:
        old = pd.read_pickle(cache) if cache.exists() else None
        return old, f"failed ({type(e).__name__})" + ("; using cached" if old is not None else "")


EQUITY_LIST_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"


def fetch_equity_list():
    """NSE's list of listed equities (symbol, name, series). ETFs are not in it, which is how the ETF list is told apart.
    Keeps the last good copy in data/cons/. Returns (frame or None, status); never raises."""
    cache = DATA / "cons" / "EQUITY_L.csv"
    try:
        r = _get(EQUITY_LIST_URL)
        if r is not None and r.status_code == 200 and r.text.startswith("SYMBOL"):
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(r.text, encoding="utf-8")
            df, note = pd.read_csv(io.StringIO(r.text)), "ok"
        elif cache.exists():
            df, note = pd.read_csv(cache), "NSE unreachable; saved copy"
        else:
            return None, "failed"
        df.columns = [c.strip() for c in df.columns]
        return df, f"{note} ({len(df)} equities)"
    except Exception as e:
        return None, f"failed ({type(e).__name__})"


def fetch_rank_extra(symbols, cached=False):
    """Daily OHLCV for the BE-series stocks and ETFs (the rank screens), kept between runs in data/bhav/rank_extra_ohlcv.pkl:
    the first run downloads 5 years, later runs the last 10 days. Returns (frame or None, status); never raises.
    It lives in data/bhav on purpose: that folder is already in the Actions cache list, and changing the list would make GitHub treat the
    saved cache as a different one (every run would start cold and NSE would throttle the full re-download)."""
    cache = DATA / "bhav" / "rank_extra_ohlcv.pkl"
    try:
        old = pd.read_pickle(cache) if cache.exists() else None
        if cached or not symbols:
            return old, "cached" if old is not None else "not available (no saved copy)"
        have = set(old.columns.get_level_values(1)) if old is not None else set()
        if old is not None and have:
            new = _yf_ohlcv(symbols, start=(old.index.max() - pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
            fresh = [s for s in symbols if s not in have]                     # symbols new to the lists need their full history
            if fresh:
                full = _yf_ohlcv(fresh, period="5y")
                new = full.combine_first(new) if not new.empty else full
            frame = new.combine_first(old) if not new.empty else old
        else:
            frame = _yf_ohlcv(symbols, period="5y")
        frame = frame.dropna(how="all").sort_index()
        frame = frame[~frame.index.duplicated(keep="last")]
        if frame.empty:
            return old, "failed" + ("; using cached" if old is not None else "")
        frame.to_pickle(cache)
        return frame, f"ok ({frame.index.max():%d-%b-%Y}, {len(set(frame.columns.get_level_values(1)))} tickers)"
    except Exception as e:
        old = pd.read_pickle(cache) if cache.exists() else None
        return old, f"failed ({type(e).__name__})" + ("; using cached" if old is not None else "")


def fetch_float_mcap(symbols, prices):
    """Free-float market cap = Yahoo floatShares x last price; falls back to total marketCap (fast_info)."""
    cache = DATA / "mcap.json"
    import json
    prev = json.loads(cache.read_text()) if cache.exists() else {}
    def one(s):
        last = prices[s].dropna().iloc[-1] if s in prices and prices[s].notna().any() else None
        for attempt in range(3):
            try:
                info = yf.Ticker(s).get_info()
                fs, mc = info.get("floatShares"), info.get("marketCap")
                if fs and last:
                    return s, fs * last, "float"
                if mc:
                    return s, mc, "total"
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        try:
            mc = yf.Ticker(s).fast_info["market_cap"]
            if mc:
                return s, mc, "total"
        except Exception:
            pass
        return s, None, None
    today = dt.date.today()
    fresh = lambda e: e.get("v") and (today - dt.date.fromisoformat(e.get("t", "2000-01-01"))).days < 35
    todo = [s for s in symbols if not fresh(prev.get(s, {}))]
    done = 0
    with ThreadPoolExecutor(4) as ex:
        for s, v, kind in ex.map(one, todo):
            if v:
                prev[s] = {"v": v, "kind": kind, "t": today.isoformat()}
            done += 1
            if done % 100 == 0:
                cache.write_text(json.dumps(prev))
    cache.write_text(json.dumps(prev))
    got = sum(1 for s in symbols if prev.get(s, {}).get("v"))
    return {s: prev[s] for s in symbols if s in prev}, f"ok ({got}/{len(symbols)})"


# ---------- global indices + FX ----------
def fetch_global():
    syms = [v[0] for v in GLOBAL.values()] + sorted({v[1][0] for v in GLOBAL.values() if v[1]} | {INR_FX[0]})
    px = _yf_close(syms, period="6y")
    if px.empty:
        return None, "failed"
    return px.ffill(), f"ok ({px.index.max():%d-%b-%Y})"


# ---------- FII / DII (NSE provisional; appended daily) ----------
def fetch_fiidii():
    f = DATA / "fiidii.csv"
    hist = pd.read_csv(f) if f.exists() else pd.DataFrame(columns=["date", "FII", "DII"])
    try:
        s = requests.Session(); s.headers.update(HEADERS)
        s.get("https://www.nseindia.com", timeout=20)
        r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=20).json()
        row = {}
        for x in r:
            d = pd.to_datetime(x["date"], format="%d-%b-%Y")
            row["date"] = d.strftime("%Y-%m-%d")
            row["FII" if x["category"].startswith("FII") else "DII"] = float(x["netValue"])
        hist = pd.concat([hist[hist["date"] != row["date"]], pd.DataFrame([row])]).sort_values("date")
        hist.to_csv(f, index=False)
        status = f"ok ({row['date']}; {len(hist)} days stored)"
    except Exception as e:
        status = f"stale: using stored data ({type(e).__name__})"
    return hist, status


# ---------- forward EPS (Yahoo analyst consensus, next fiscal year); refreshed weekly ----------
def fetch_forward_eps(symbols):
    import json
    cache = DATA / "feps.json"
    prev = json.loads(cache.read_text()) if cache.exists() else {}
    today = dt.date.today()
    age = lambda e: (today - dt.date.fromisoformat(e.get("t", "2000-01-01"))).days
    # estimates refresh weekly; a blank (Yahoo often returns none transiently) is retried on the next run
    fresh = lambda e: "e" in e and ((e["e"] > 0 and age(e) < 7) or (e["e"] <= 0 and age(e) < 1))
    def one(s):
        for attempt in range(3):
            try:
                eps = yf.Ticker(s).get_info().get("forwardEps")
                return s, (float(eps) if eps is not None else 0.0)
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return s, None
    todo = [s for s in symbols if not fresh(prev.get(s, {}))]
    done = 0
    with ThreadPoolExecutor(4) as ex:
        for s, eps in ex.map(one, todo):
            if eps is not None:
                prev[s] = {"e": eps, "t": today.isoformat()}
            done += 1
            if done % 100 == 0:
                cache.write_text(json.dumps(prev))
    cache.write_text(json.dumps(prev))
    got = sum(1 for s in symbols if prev.get(s, {}).get("e", 0) > 0)
    return {s: prev[s] for s in symbols if s in prev}, f"ok ({got}/{len(symbols)} with estimates)"


def record_forward_pe(today_values, day=None):
    """Append today's forward P/E per index to data/fwd_pe.csv (committed by CI, so history accumulates)."""
    f = DATA / "fwd_pe.csv"
    hist = pd.read_csv(f) if f.exists() else pd.DataFrame(columns=["date", "index", "fpe"])
    day = (day or dt.date.today()).isoformat()      # key by market date, not run date
    rows = pd.DataFrame([{"date": day, "index": k, "fpe": round(v, 2)} for k, v in today_values.items()])
    if not rows.empty:
        hist = pd.concat([hist[hist["date"] != day], rows]).sort_values(["index", "date"])
        hist.to_csv(f, index=False)
    return hist


# ---------- US bond / credit stress: MOVE (Yahoo ^MOVE) and ICE BofA US HY OAS (FRED BAMLH0A0HYM2) ----------
FRED_HY = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2"


def fetch_credit():
    """HY spread is cached in data/hy_oas.csv and extended from FRED when reachable (FRED only keeps ~3 years)."""
    f = DATA / "hy_oas.csv"
    hy = pd.read_csv(f, parse_dates=["date"]).set_index("date")["hy"] if f.exists() else pd.Series(dtype=float, name="hy")
    notes = []
    try:
        key = os.environ.get("FRED_API_KEY")
        if key:        # official API host (reachable from CI); the key is never logged - errors report only their type
            r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=(8, 25), params={
                "series_id": "BAMLH0A0HYM2", "file_type": "json", "api_key": key,
                "observation_start": (dt.date.today() - dt.timedelta(days=400)).isoformat()})
            r.raise_for_status()
            new = pd.DataFrame(r.json()["observations"])[["date", "value"]].rename(columns={"value": "hy"})
        else:          # keyless CSV endpoint; often times out from some networks
            r = requests.get(FRED_HY, headers=HEADERS, timeout=(8, 25))
            r.raise_for_status()
            new = pd.read_csv(io.StringIO(r.text))
            new.columns = ["date", "hy"]
        new["date"] = pd.to_datetime(new["date"])
        new["hy"] = pd.to_numeric(new["hy"], errors="coerce")
        new = new.dropna().set_index("date")["hy"]
        hy = pd.concat([hy[~hy.index.isin(new.index)], new]).sort_index()
        hy.rename("hy").rename_axis("date").to_csv(f)
        notes.append("HY spread live from FRED")
    except Exception as e:
        notes.append(f"HY spread from stored copy ({type(e).__name__}); last {hy.index.max():%d-%b-%Y}" if len(hy) else "HY spread unavailable")
    move = None
    mf = DATA / "move.csv"
    try:
        m = yf.download("^MOVE", period="5y", auto_adjust=True, progress=False)["Close"].squeeze().dropna()
        if len(m):
            m.rename("move").rename_axis("date").to_csv(mf)
            move = m
    except Exception:
        pass
    if move is None and mf.exists():
        move = pd.read_csv(mf, parse_dates=["date"]).set_index("date")["move"]
        notes.append("MOVE from stored copy")
    ok = move is not None and len(hy) > 0
    return move, hy, ("ok" if ok and notes[0].startswith("HY spread live") else "partial") + " (" + "; ".join(notes) + ")"


# ---------- long-run macro series for the Risk Monitor: Nifty 50, Brent crude, US dollar index, USD/INR (weekly) ----------
def fetch_macro_long(cached=False):
    """Weekly closes since 2005 (Yahoo) for MACRO_LONG, columns nifty / brent / dxy / usd. A copy is kept in data/bhav/macro_long.pkl (a folder the
    Actions cache already holds) so a Yahoo outage falls back to the last good copy. Never raises: returns (frame or None, status)."""
    f = DATA / "bhav" / "macro_long.pkl"
    stored = None
    try:
        stored = pd.read_pickle(f) if f.exists() else None
    except Exception:
        stored = None
    if cached:
        return stored, "cached" if stored is not None else "unavailable (no stored copy)"
    try:
        raw = yf.download(list(MACRO_LONG), start="2005-01-01", auto_adjust=True, progress=False)["Close"].dropna(how="all")
        raw = raw.rename(columns=MACRO_LONG)
        if not {"nifty", "brent"} <= set(raw.columns) or raw["nifty"].notna().sum() < 1000 or raw["brent"].notna().sum() < 1000:
            raise ValueError("too little history")
        last = raw.index.max()
        wk = raw.resample("W-FRI").last().dropna(how="all")
        wk.index = [min(i, last) for i in wk.index]               # the newest week ends on the last real trading day, not a future Friday
        wk = wk[~wk.index.duplicated(keep="last")]
        f.parent.mkdir(parents=True, exist_ok=True)
        wk.to_pickle(f)
        return wk, f"ok ({last:%d-%b-%Y}; {len(wk)} weeks)"
    except Exception as e:
        if stored is not None:
            return stored, f"stored copy ({type(e).__name__}); last {stored.index.max():%d-%b-%Y}"
        return None, f"unavailable ({type(e).__name__})"


# ---------- NSE end-of-day price file: fills trading days Yahoo has not published yet ----------
BHAV_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"


def apply_bhav_returns(px, bhav, day):
    """Add a row for `day`: each stock's last known (adjusted) price x NSE's close / NSE's previous close.
    Using NSE's own daily return keeps the series on Yahoo's adjusted scale and is correct on corporate-action days."""
    b = bhav.copy()
    b.columns = [c.strip() for c in b.columns]
    b["SERIES"] = b["SERIES"].astype(str).str.strip()
    b["SYMBOL"] = b["SYMBOL"].astype(str).str.strip()
    for c in ("PREV_CLOSE", "CLOSE_PRICE"):
        b[c] = pd.to_numeric(b[c], errors="coerce")
    b = b[(b["PREV_CLOSE"] > 0) & (b["CLOSE_PRICE"] > 0)]
    b = b.sort_values("SERIES", key=lambda s: (s != "EQ")).drop_duplicates("SYMBOL")   # prefer the EQ series
    ratio = (b.set_index("SYMBOL")["CLOSE_PRICE"] / b.set_index("SYMBOL")["PREV_CLOSE"])
    day = pd.Timestamp(day)
    last = px[px.index < day].ffill().iloc[-1]
    new = pd.Series({col: last[col] * ratio[col[:-3]] for col in px.columns if col.endswith(".NS") and col[:-3] in ratio.index and pd.notna(last[col])})
    if day in px.index:
        px.loc[day] = px.loc[day].combine_first(new)
    else:
        px.loc[day] = new
        px = px.sort_index()
    return px, int(len(new))


def patch_prices_with_nse(px, trading_dates):
    """For each NSE trading day newer than the last Yahoo price, fill prices from NSE's official file."""
    notes = []
    if px is None or px.empty:
        return px, notes
    have = px.dropna(how="all").index.max()
    for d in sorted(pd.Timestamp(x) for x in trading_dates if pd.Timestamp(x) > have):
        r = _get(BHAV_URL.format(d))
        if r is None or r.status_code != 200:
            continue
        try:
            px, n = apply_bhav_returns(px, pd.read_csv(io.StringIO(r.text)), d)
            notes.append(f"{d:%d-%b} from NSE price file ({n} stocks)")
        except Exception:
            continue
    return px, notes


# ---------- 5-minute index candles WITH index volume (sum of the index stocks' traded shares, as NSE defines it) ----------
INTRADAY = {"NIFTY": ("^NSEI", "ind_nifty50list.csv"), "BANKNIFTY": ("^NSEBANK", "ind_niftybanklist.csv")}


def fetch_intraday(cons):
    """{sym: DataFrame(o, h, l, c, v)} from Yahoo 5-minute data, IST index. Bars where under 60% of the stocks reported volume
    are dropped; with fewer missing, the sum is scaled up. Failures are reported, never raised."""
    out, bad = {}, []
    for sym, (ix, csvname) in INTRADAY.items():
        try:
            names = [s + ".NS" for s in cons[csvname]["Symbol"] if not str(s).startswith("DUMMY")]
            vol = yf.download(names, period="10d", interval="5m", auto_adjust=False, progress=False)["Volume"]
            n, cnt = vol.shape[1], vol.notna().sum(axis=1)
            total = vol.sum(axis=1, min_count=1) * (n / cnt.clip(lower=1))
            d = yf.download(ix, period="10d", interval="5m", auto_adjust=False, progress=False)
            if isinstance(d.columns, pd.MultiIndex):
                d.columns = d.columns.get_level_values(0)
            df = pd.DataFrame({"o": d["Open"], "h": d["High"], "l": d["Low"], "c": d["Close"], "v": total}).dropna()
            df = df[(cnt.reindex(df.index).fillna(0) >= 0.6 * n)]
            if df.empty:
                raise ValueError("no bars")
            df.index = df.index.tz_convert("Asia/Kolkata")
            out[sym] = df
        except Exception as e:
            bad.append(f"{sym} ({type(e).__name__})")
    if out:
        last = max(v.index.max() for v in out.values())
        return out, f"ok ({last:%d-%b-%Y %H:%M} IST)" + ("; missing " + ", ".join(bad) if bad else "")
    return out, "failed: " + ", ".join(bad)
