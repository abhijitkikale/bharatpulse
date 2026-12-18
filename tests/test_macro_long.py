import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import numpy as np, pandas as pd, pytest
import compute, fetch


def _weekly(n=1100, start="2005-01-07"):
    idx = pd.date_range(start, periods=n, freq="W-FRI")
    return pd.DataFrame({"nifty": np.linspace(2000, 26000, n), "brent": np.linspace(40, 90, n),
                         "dxy": np.linspace(90, 105, n), "usd": np.linspace(44, 92, n)}, index=idx)


# ---- compute.build_macro ----
def test_build_macro_aligns_every_series_on_the_weekly_dates():
    f = _weekly()
    m = compute.build_macro(f)
    assert len(m["d"]) == len(m["nifty"]) == len(m["brent"]) == len(m["dxy"]) == len(m["usd"]) == len(f)
    assert m["d"][0] == "2005-01-07" and m["nifty"][-1] == 26000.0
    assert m["brent_asof"] == f.index[-1].strftime("%d %b %Y")


def test_build_macro_starts_where_nifty_starts_and_fills_gaps_forward():
    f = _weekly()
    f.loc[f.index[:300], "nifty"] = np.nan                       # Yahoo holds Nifty only from 2007
    f.loc[f.index[500], "brent"] = np.nan                        # a missing week for Brent
    m = compute.build_macro(f)
    assert m["d"][0] == f.index[300].strftime("%Y-%m-%d") and len(m["d"]) == len(f) - 300
    assert m["brent"][500 - 300] == m["brent"][499 - 300]


def test_build_macro_drops_thin_or_nonpositive_series_and_handles_nothing():
    f = _weekly()
    f["brent"] = -1.0                                            # never drawable
    f.loc[f.index[:-40], "usd"] = np.nan                         # fewer than 100 weeks of USD/INR
    m = compute.build_macro(f)
    assert "brent" not in m and "usd" not in m and "dxy" in m
    assert compute.build_macro(None) is None
    assert compute.build_macro(pd.DataFrame({"brent": [1.0] * 200})) is None
    assert compute.build_macro(_weekly(50)) is None              # under 100 weeks
    only_nifty = _weekly()[["nifty"]]
    assert compute.build_macro(only_nifty) is None               # nothing to compare Nifty with


# ---- fetch.fetch_macro_long ----
def _daily_download(start="2005-01-01", end="2026-12-18"):
    idx = pd.bdate_range(start, end)
    n = len(idx)
    return pd.DataFrame({"^NSEI": np.where(idx < "2007-09-17", np.nan, np.linspace(4000, 26000, n)), "BZ=F": np.linspace(40, 90, n),
                         "DX-Y.NYB": np.linspace(90, 105, n), "INR=X": np.linspace(44, 92, n)}, index=idx)


def test_fetch_macro_long_makes_weekly_columns_stores_a_copy_and_ends_on_the_last_trading_day(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "DATA", tmp_path)
    monkeypatch.setattr(fetch.yf, "download", lambda *a, **k: pd.concat({"Close": _daily_download(end="2026-12-17")}, axis=1))   # a Thursday
    wk, st = fetch.fetch_macro_long()
    assert list(wk.columns) == ["nifty", "brent", "dxy", "usd"] and st.startswith("ok")
    assert wk.index[-1] == pd.Timestamp("2026-12-17")             # not the following Friday
    assert (tmp_path / "bhav" / "macro_long.pkl").exists()
    assert wk.index.is_unique and wk.index.is_monotonic_increasing


def test_fetch_macro_long_falls_back_to_the_stored_copy_when_yahoo_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "DATA", tmp_path)
    (tmp_path / "bhav").mkdir()
    _weekly().to_pickle(tmp_path / "bhav" / "macro_long.pkl")

    def boom(*a, **k):
        raise RuntimeError("yahoo down")
    monkeypatch.setattr(fetch.yf, "download", boom)
    wk, st = fetch.fetch_macro_long()
    assert wk is not None and st.startswith("stored copy") and "RuntimeError" in st
    wk2, st2 = fetch.fetch_macro_long(cached=True)                # cached mode never touches Yahoo
    assert wk2 is not None and st2 == "cached"


def test_fetch_macro_long_without_any_copy_returns_none_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "DATA", tmp_path)
    monkeypatch.setattr(fetch.yf, "download", lambda *a, **k: pd.DataFrame())       # an empty answer
    wk, st = fetch.fetch_macro_long()
    assert wk is None and st.startswith("unavailable")
    assert fetch.fetch_macro_long(cached=True)[0] is None
