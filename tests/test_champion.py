import sys, pathlib, json, importlib.util
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import champion

ORIGINAL = pathlib.Path("C:/Abhijit/investing/Champion screener/champion_screener_v3.py")      # the owner's own tool, the reference when present


def _ohlcv(close, seed=0, vol=400_000):
    rng = np.random.default_rng(seed)
    n = len(close)
    idx = pd.bdate_range(end="2026-12-04", periods=n)
    c = np.asarray(close, float)
    o = c * (1 + rng.normal(0, 0.004, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, n)))
    v = rng.lognormal(np.log(vol), 0.3, n)
    return pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": v}, index=idx)


def _walk(n, drift, sd, seed):
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(drift, sd, n)))


def _cup_then_breakout(seed=1):
    """Old high, two-plus years of decline and base, then a fresh climb through the 50% level: the multi-year breakout shape."""
    rng = np.random.default_rng(seed)
    pts = [(0, 120), (80, 200), (300, 110), (700, 100), (850, 118), (905, 160), (935, 175)]
    x = np.arange(pts[-1][0] + 1)
    base = np.interp(x, [p[0] for p in pts], [p[1] for p in pts])
    return base * np.exp(rng.normal(0, 0.006, len(x)))


def _series_set():
    out = {f"UP{i}": _ohlcv(_walk(950, 0.0015 + 0.0003 * (i % 3), 0.012, i), seed=i) for i in range(14)}
    out |= {f"FLAT{i}": _ohlcv(_walk(950, 0.0, 0.012, 100 + i), seed=100 + i) for i in range(3)}
    out |= {f"CUP{i}": _ohlcv(_cup_then_breakout(i), seed=200 + i) for i in range(3)}
    out["CHEAP"] = _ohlcv(_walk(950, 0.0, 0.01, 7) / 100)                   # under the price gate
    out["THIN"] = _ohlcv(_walk(950, 0.002, 0.01, 8), vol=2_000)               # under the volume gate
    out["SHORT"] = _ohlcv(_walk(30, 0.01, 0.01, 9))
    return out


def test_gates_and_short_history():
    s = _series_set()
    assert champion.screen(s["CHEAP"]) is None and champion.screen(s["THIN"]) is None and champion.screen(s["SHORT"]) is None


def test_some_stocks_qualify_and_rows_are_plain_json():
    res = {k: champion.screen(v) for k, v in _series_set().items()}
    hits = {k: r for k, r in res.items() if r}
    assert len(hits) >= 3
    rows = {k: champion.page_row(r) for k, r in hits.items()}
    json.dumps(rows)
    assert all(0 < r["t"] <= 3 and r["sc"] >= 4 for r in rows.values())


def test_multiyear_shape_is_recognised():
    pats = [champion.screen(_ohlcv(_cup_then_breakout(i), seed=200 + i)) for i in range(3)]
    assert any(p and ("myb" in p["patterns"] or "myr" in p["patterns"]) for p in pats)


def test_build_page_reads_the_cache_layout():
    s = _series_set()
    cols = {}
    for k, df in s.items():
        for f in df.columns:
            cols[(f, k + ".NS")] = df[f]
    cache = pd.DataFrame(cols).sort_index()
    cache.columns = pd.MultiIndex.from_tuples(cache.columns)
    page = champion.build_page(cache, list(s))
    assert page and page["rows"] and page["asof"] == "04 Dec 2026"
    assert champion.build_page(None, ["X"]) is None and champion.build_page(pd.DataFrame(), ["X"]) is None


@pytest.mark.skipif(not ORIGINAL.exists(), reason="needs the owner's Champion screener")
@pytest.mark.parametrize("days", [1300, 1826])
def test_same_answers_as_the_owners_tool(days, monkeypatch):
    spec = importlib.util.spec_from_file_location("champion_original", ORIGINAL)
    orig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(orig)
    orig.CONFIG["lookback_days"] = days                       # the tool as written uses 1300; the dashboard uses 1826 (see champion.CONFIG)
    monkeypatch.setitem(champion.CONFIG, "lookback_days", days)
    checked = hits = 0
    for k, df in _series_set().items():
        mine = champion.screen(df)
        d = df.copy()
        d = d[d.index > d.index[-1] - pd.Timedelta(days=orig.CONFIG["lookback_days"])]
        cur, avg_v = float(d["Close"].iloc[-1]), float(d["Volume"].mean())
        if len(d) < 50 or cur < orig.CONFIG["min_price"] or avg_v < orig.CONFIG["min_avg_volume"]:
            theirs = None
        else:
            r = orig.score_stock("X", orig.add_indicators(d.copy()), "IN")
            theirs = r if r["tier"] > 0 else None
        checked += 1
        assert (mine is None) == (theirs is None), k
        if mine:
            hits += 1
            for key in ("score", "tier", "patterns", "flags", "bo_level", "resistance", "distance_to_resistance_pct", "prior_upmove_pct", "base_days"):
                assert mine.get(key) == theirs.get(key), (k, key)
    assert checked > 20 and hits >= 3
