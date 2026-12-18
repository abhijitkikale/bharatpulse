"""Daily entry point: fetch -> compute -> build. `python run.py --cached` rebuilds from cached data only."""
import sys, json, warnings
import pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, ".")
from config import *
import mf_site
import fetch, compute, build, fetch_fo, compute_options, fetch_bhav, compute_activity, fetch_fyers, rank_screens

DATA.mkdir(exist_ok=True)


def main(cached=False):
    status = {}
    allx, status["NSE index history"] = fetch.fetch_index_history()
    cons, status["NSE constituents"] = fetch.fetch_constituents()
    syms = sorted({s + ".NS" for fn in UNIVERSE_FILES if fn in cons for s in cons[fn]["Symbol"] if not s.startswith("DUMMY")})
    if cached:
        px = pd.read_pickle(DATA / "stock_prices.pkl"); status["Stock prices"] = "cached"
        mc = json.loads((DATA / "mcap.json").read_text()); status["Market caps"] = "cached"
    else:
        px, status["Stock prices"] = fetch.fetch_stock_prices(syms)
        idx_dates = sorted(allx["date"].dt.normalize().unique()) if allx is not None else []
        px, notes = fetch.patch_prices_with_nse(px, idx_dates)          # Yahoo publishes NSE closes late; NSE's own file does not
        if notes:
            status["Stock prices"] += "; " + ", ".join(notes)
        elif idx_dates and px is not None and px.dropna(how="all").index.max() < pd.Timestamp(idx_dates[-1]):
            status["Stock prices"] = "stale: prices end " + f"{px.dropna(how='all').index.max():%d-%b-%Y}" + " but NSE index data is newer"
        mc, status["Market caps"] = fetch.fetch_float_mcap(syms, px)
    if cached:
        oc = DATA / "stock_ohlcv.pkl"
        ohlcv = pd.read_pickle(oc) if oc.exists() else None
        status["Stock OHLCV (chart patterns)"] = "cached" if ohlcv is not None else "not available (no saved copy)"
    else:
        ohlcv, status["Stock OHLCV (chart patterns)"] = fetch.fetch_stock_ohlcv(syms)
    gcache = DATA / "global.pkl"
    gpx, status["Global indices + FX"] = (pd.read_pickle(gcache), "cached") if cached and gcache.exists() else fetch.fetch_global()
    if gpx is not None:
        gpx.to_pickle(gcache)
    elif gcache.exists():
        gpx = pd.read_pickle(gcache); status["Global indices + FX"] += "; using cached"
    fii, status["FII/DII"] = fetch.fetch_fiidii()
    if cached:
        feps = json.loads((DATA / "feps.json").read_text()) if (DATA / "feps.json").exists() else {}; status["Forward EPS"] = "cached"
    else:
        feps, status["Forward EPS"] = fetch.fetch_forward_eps(syms)
    if cached:
        mf = DATA / "move.csv"; hf = DATA / "hy_oas.csv"
        credit = (pd.read_csv(mf, parse_dates=["date"]).set_index("date")["move"], pd.read_csv(hf, parse_dates=["date"]).set_index("date")["hy"]) if mf.exists() and hf.exists() else None
        status["MOVE + HY spread"] = "cached"
    else:
        move, hy, status["MOVE + HY spread"] = fetch.fetch_credit()
        credit = (move, hy) if move is not None else None
    macro, status["Long-run Nifty, Brent, dollar (Risk Monitor)"] = fetch.fetch_macro_long(cached=cached)
    mf_info, status["Mutual funds (AMFI NAV, history, site files)"] = mf_site.refresh(cached=cached)
    fo, part, status["Options (F&O bhavcopy, participant OI)"] = fetch_fo.fetch_fo(download=not cached)
    vix = allx[allx["Index Name"] == "India VIX"].set_index("date")["Closing Index Value"].sort_index() if allx is not None else None
    def idx_ohlcv(name):                                     # daily open/high/low/close/volume of an NSE index
        if allx is None:
            return None
        d = allx[allx["Index Name"] == name].set_index("date").sort_index()
        num = lambda c: pd.to_numeric(d[c], errors="coerce")
        return pd.DataFrame({"o": num("Open Index Value"), "h": num("High Index Value"), "l": num("Low Index Value"),
                             "c": num("Closing Index Value"), "v": num("Volume")}) if len(d) else None
    intraday, status["Index 1-min candles + volume (Fyers)"] = fetch_fyers.fetch_intraday()
    provisional = None
    if intraday and fo is not None:                    # NSE's F&O file for the latest session is not out yet: use Fyers' option chain for it
        last_bar = max(v.index.max() for v in intraday.values())
        session = last_bar.date()
        if last_bar.strftime("%H:%M") >= "15:25" and pd.Timestamp(session) > pd.to_datetime(fo["TradDt"]).max():
            chains, st = fetch_fyers.fetch_chains()
            if chains:
                fo, added = fetch_fyers.provisional_fo(fo, session, chains)
                if added:
                    provisional = {"date": str(session), "symbols": added}
                    status["Options (Fyers option chain, provisional)"] = f"ok ({session:%d-%b-%Y}; {', '.join(added)}; NSE's file replaces it once published)"
                else:
                    status["Options (Fyers option chain, provisional)"] = "not used (open interest did not match NSE's previous day)"
            else:
                status["Options (Fyers option chain, provisional)"] = st
    if not intraday:
        intraday, status["Index 5-min candles + volume (Yahoo; fallback)"] = fetch.fetch_intraday(cons)
    options = compute_options.build_options(fo, part, vix, ohlcv={"NIFTY": idx_ohlcv("Nifty 50"), "BANKNIFTY": idx_ohlcv("Nifty Bank")}, intraday=intraday, provisional=provisional)
    idx_dates_all = sorted(allx["date"].dt.normalize().unique()) if allx is not None else []
    bhav, status["Market activity (NSE price/volume file)"] = fetch_bhav.fetch_bhav(idx_dates_all, download=not cached)
    activity = compute_activity.build_activity(bhav)
    try:                                                     # rank screens: the BE-series and ETF lists come from NSE's own files; any failure only greys those tiles
        equity_l, status["NSE equity list (rank screens)"] = fetch.fetch_equity_list() if not cached else (None, "cached")
        if equity_l is None and (DATA / "cons" / "EQUITY_L.csv").exists():
            equity_l = pd.read_csv(DATA / "cons" / "EQUITY_L.csv"); equity_l.columns = [c.strip() for c in equity_l.columns]
        lists = rank_screens.extra_universes(bhav, equity_l)
        extra, status["BE-series stocks and ETFs (rank screens)"] = fetch.fetch_rank_extra([s + ".NS" for s in lists["BE"] + lists["ETF"]], cached=cached)
    except Exception as e:
        equity_l, extra = None, None
        status["BE-series stocks and ETFs (rank screens)"] = f"failed ({type(e).__name__})"
    payload = compute.assemble(allx, cons, px, mc, gpx, fii, status, feps, credit=credit, options=options, activity=activity, ohlcv=ohlcv,
                               rank_inputs=(extra, bhav, equity_l), macro=macro, mf=mf_info)
    today_vals = {ix["label"]: ix["fpe"]["now"] for ix in payload["indices"] if "fpe" in ix}
    fwd_file = DATA / "fwd_pe.csv"
    if not cached and today_vals:
        hist = fetch.record_forward_pe(today_vals, px.index.max().date())
    else:
        hist = pd.read_csv(fwd_file) if fwd_file.exists() else pd.DataFrame(columns=["date", "index", "fpe"])
    for ix in payload["indices"]:
        if "fpe" in ix:
            g = hist[hist["index"] == ix["label"]]
            ix["fpe"]["rec"] = {"d": list(g["date"]), "v": [round(float(v), 2) for v in g["fpe"]]}
    (DATA / "dashboard.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    out = build.render(payload)
    print("Built", out, f"({out.stat().st_size/1e6:.1f} MB)")
    for k, v in status.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main(cached="--cached" in sys.argv)
