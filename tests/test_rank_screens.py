import sys, pathlib, json, math
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import rank_screens as rk


def _series(n=700, seed=3, mu=0.0007, sd=0.015, end="2026-12-11"):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(mu, sd, n))), index=idx)


def test_return_window_is_calendar():
    c = _series()
    raw = rk.raw_metrics(c)
    asof = c.index[-1]
    start = c.loc[c.index >= asof - pd.DateOffset(months=12)].iloc[0]
    assert raw["ret"]["12M"] == pytest.approx((c.iloc[-1] / start - 1) * 100)
    start3 = c.loc[c.index >= asof - pd.DateOffset(months=3)].iloc[0]
    assert raw["ret"]["3M"] == pytest.approx((c.iloc[-1] / start3 - 1) * 100)


def test_vol_is_simple_std_including_the_move_into_the_window():
    c = _series()
    raw = rk.raw_metrics(c)
    first = c.index.get_loc(c.index[c.index >= c.index[-1] - pd.DateOffset(months=12)][0])
    seg = c.iloc[first - 1:]                                   # one close before the window starts
    r = seg.pct_change().dropna()
    assert raw["vol"]["12M"] == pytest.approx(r.std(ddof=1) * math.sqrt(250) * 100)


def test_sharpe_is_return_over_vol_and_guards_zero():
    assert rk.sharpe(50.0, 25.0) == 2.0
    assert rk.sharpe(5.0, 0.0) is None and rk.sharpe(None, 20.0) is None and rk.sharpe(5.0, None) is None


def test_short_history_gives_none_for_long_windows():
    c = _series(n=80)
    raw = rk.raw_metrics(c)
    assert raw["ret"]["12M"] is None and raw["vol"]["12M"] is None and raw["ret"]["3M"] is not None
    assert raw["ma200"] is None and raw["ema200"] is None


def test_too_few_closes_returns_none():
    assert rk.raw_metrics(_series(n=20)) is None


def test_flat_series_no_crash():
    c = pd.Series(50.0, index=pd.bdate_range(end="2026-12-11", periods=400))
    raw = rk.raw_metrics(c)
    assert raw["vol"]["12M"] == 0.0 and rk.sharpe(raw["ret"]["12M"], raw["vol"]["12M"]) is None
    assert raw["pos"]["12M"] == 0.0 and raw["below_hi1y"] == 0.0
    json.dumps(rk.to_row(raw, "Flat", None, None, "EQ"))


def test_positive_days_share():
    idx = pd.bdate_range(end="2026-12-11", periods=60)
    c = pd.Series(np.where(np.arange(60) % 2 == 0, 100.0, 101.0), index=idx)          # alternating up and down
    raw = rk.raw_metrics(c)
    assert raw["pos"]["1M"] == pytest.approx(50.0, abs=10)


def test_below_high_and_averages():
    c = _series()
    raw = rk.raw_metrics(c)
    assert raw["below_hi5y"] >= raw["below_hi1y"] >= 0
    assert raw["ma200"] == pytest.approx(c.tail(200).mean())
    assert raw["ema200"] == pytest.approx(c.ewm(span=200, adjust=False).mean().iloc[-1])


def test_median_traded_value_crore_and_missing_volume():
    c = _series(n=400)
    v = pd.Series(1_000_000.0, index=c.index)
    raw = rk.raw_metrics(c, v)
    assert raw["medval_cr"] == pytest.approx((c.tail(252) * 1_000_000).median() / 1e7)
    assert rk.raw_metrics(c, None)["medval_cr"] is None                          # no volume: the filter must fail, not pass
    assert rk.raw_metrics(c, v.iloc[:30])["medval_cr"] is None                   # under 60 days of volume


def test_beta_of_the_benchmark_is_one():
    b = _series(seed=5)
    assert rk.raw_metrics(b, bench=b)["beta"] == pytest.approx(1.0)
    assert rk.raw_metrics(b)["beta"] is None


def test_row_layout_and_json():
    c = _series()
    raw = rk.raw_metrics(c, pd.Series(5e5, index=c.index), _series(seed=9))
    row = rk.to_row(raw, "Name Ltd", "Auto", 1234.4, "EQ")
    assert len(row) == len(rk.ROW_COLS)
    assert row[rk.ROW_COLS.index("name")] == "Name Ltd" and row[rk.ROW_COLS.index("mcap_cr")] == 1234.0
    assert row[rk.ROW_COLS.index("ret_12M")] == round(raw["ret"]["12M"], 2)
    json.dumps(row)


def test_extra_universes():
    d = pd.Timestamp("2026-12-11")
    bhav = pd.DataFrame({"date": [d] * 6 + [pd.Timestamp("2026-12-10")],
                         "SYMBOL": ["AAA", "BBB", "NIFTYBEES", "GOLDBEES", "DEAD", "CCC", "OLD"],
                         "SERIES": ["EQ", "BE", "EQ", "EQ", "BE", "BE", "BE"],
                         "TTL_TRD_QNTY": [10, 10, 10, 10, 0, 5, 5]})
    eq = pd.DataFrame({"SYMBOL": ["AAA", "BBB", "DEAD", "CCC", "OLD"]})
    u = rk.extra_universes(bhav, eq)
    assert u == {"BE": ["BBB", "CCC"], "ETF": ["GOLDBEES", "NIFTYBEES"]}           # DEAD did not trade, OLD is not in the newest day
    assert rk.extra_universes(None, eq) == {"BE": [], "ETF": []}


def test_build_page_never_raises():
    assert rk.build_page(pd.DataFrame(), None, None, None, [{"s": "X", "n": "x", "i": "y", "mc": 1}]) is None


def test_build_page_rows_match_raw():
    c = _series()
    px = pd.DataFrame({"AAA.NS": c, "SHORT.NS": c.where(c.index > c.index[-15])})
    stocks = [{"s": "AAA", "n": "Aaa Ltd", "i": "Auto", "mc": 5000}, {"s": "SHORT", "n": "Short", "i": "Auto", "mc": 10}]
    page = rk.build_page(px, None, None, _series(seed=11), stocks)
    assert page["uni"]["core"] == ["AAA"] and "SHORT" not in page["rows"]          # 15 closes: dropped
    assert page["rows"]["AAA"][0] == round(c.iloc[-1], 2) and page["cols"] == rk.ROW_COLS
    json.dumps(page)


def test_build_page_adds_be_and_etf():
    c = _series()
    px = pd.DataFrame({"AAA.NS": c})
    cols = pd.MultiIndex.from_product([["Close", "Volume"], ["BBB.NS", "FUND.NS"]])
    extra = pd.DataFrame({("Close", "BBB.NS"): c, ("Volume", "BBB.NS"): 2e5, ("Close", "FUND.NS"): c * 2, ("Volume", "FUND.NS"): 3e5}, index=c.index)
    extra.columns = pd.MultiIndex.from_tuples(extra.columns)
    d = pd.Timestamp("2026-12-11")
    bhav = pd.DataFrame({"date": [d] * 3, "SYMBOL": ["AAA", "BBB", "FUND"], "SERIES": ["EQ", "BE", "EQ"], "TTL_TRD_QNTY": [1, 1, 1]})
    eq = pd.DataFrame({"SYMBOL": ["AAA", "BBB"], "NAME OF COMPANY": ["Aaa Ltd", "Bbb Ltd"]})
    page = rk.build_page(px, None, extra, None, [{"s": "AAA", "n": "Aaa Ltd", "i": "Auto", "mc": 1}], bhav, eq)
    assert page["uni"]["BE"] == ["BBB"] and page["uni"]["ETF"] == ["FUND"]
    assert page["rows"]["BBB"][rk.ROW_COLS.index("series")] == "BE" and page["rows"]["BBB"][rk.ROW_COLS.index("name")] == "Bbb Ltd"
    assert page["rows"]["FUND"][rk.ROW_COLS.index("mcap_cr")] is None


# ---------------- the page's ranking code (pipeline/template.html, RK-BEGIN..RK-END) against a Python reference ----------------
import shutil, subprocess

COLS = rk.ROW_COLS


def _page_js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*RK-BEGIN*/")[1].split("/*RK-END*/")[0]


def _ref_value(r, fac):
    g = lambda c: r[COLS.index(c)]
    sh = lambda w: rk.sharpe(g(f"ret_{w}"), g(f"vol_{w}"))
    if fac["kind"] == "sharpe":
        return sh(fac["wins"][0])
    if fac["kind"] == "sharpeavg":
        xs = [sh(w) for w in fac["wins"]]
        return None if any(x is None for x in xs) else sum(xs) / len(xs)
    if fac["kind"] in ("vol", "ret"):
        return g(f"{fac['kind']}_{fac['wins'][0]}")
    return g("beta") if fac["kind"] == "beta" else None


def _ref_pass(sym, r, f):
    g = lambda c: r[COLS.index(c)]
    num = lambda k: f.get(k)
    def need(cond_val, test):
        return cond_val is not None and test(cond_val)
    if num("minRet12") is not None and not need(g("ret_12M"), lambda v: v >= f["minRet12"]): return False
    if num("minMedval") is not None and not need(g("medval_cr"), lambda v: v >= f["minMedval"]): return False
    if f.get("aboveMA200") and not need(g("ma200"), lambda v: g("price") > v): return False
    if f.get("aboveEMA200") and not need(g("ema200"), lambda v: g("price") > v): return False
    if num("maxBelowHi1y") is not None and not need(g("below_hi1y"), lambda v: v <= f["maxBelowHi1y"]): return False
    if num("maxBelowHi5y") is not None and not need(g("below_hi5y"), lambda v: v <= f["maxBelowHi5y"]): return False
    if num("minMcap") is not None and not need(g("mcap_cr"), lambda v: v >= f["minMcap"]): return False
    if num("maxMcap") is not None and not need(g("mcap_cr"), lambda v: v <= f["maxMcap"]): return False
    if num("minPrice") is not None and not g("price") >= f["minPrice"]: return False
    if num("maxPrice") is not None and not g("price") <= f["maxPrice"]: return False
    if num("maxBeta") is not None and not need(g("beta"), lambda v: v <= f["maxBeta"]): return False
    for w in rk.WIN:
        if num("minPos" + w) is not None and not need(g(f"pos_{w}"), lambda v: v >= f["minPos" + w]): return False
    if f.get("series") and g("series") not in f["series"]: return False
    import re
    if f.get("noLiquid") and re.search(r"LIQ|CASH|GSEC|GILT|BOND|OVERNIGHT|10YEAR", sym): return False
    return True


def _ref_run(rows, uni, cfg):
    out = []
    for s in uni.get(cfg["list"], []):
        r = rows[s]
        if r is None or not _ref_pass(s, r, cfg["f"]):
            continue
        v = _ref_value(r, cfg["factor"])
        if v is None or v != v:
            continue
        out.append((s, v))
    sign = 1 if cfg["order"] == "asc" else -1
    out.sort(key=lambda x: (sign * x[1], x[0]))
    return [s for s, _ in out]


def _random_rows(n=240, seed=4):
    rng = np.random.default_rng(seed)
    rows, uni = {}, {"core": [], "BE": [], "ETF": []}
    for i in range(n):
        kind = ["core", "core", "core", "BE", "ETF"][i % 5]
        sym = f"{'LIQ' if i % 37 == 0 else 'S'}{i}"
        price = float(rng.uniform(20, 3000))
        rets = {w: (None if (i % 13 == 0 and w in ("12M", "9M")) else float(rng.normal(12 * rk.WINDOWS[w] ** .5, 25))) for w in rk.WIN}
        vols = {w: (None if rets[w] is None else float(rng.uniform(0 if i % 17 == 0 else 15, 70))) for w in rk.WIN}
        raw = {"price": price, "ret": rets, "vol": vols, "pos": {w: float(rng.uniform(35, 65)) for w in rk.WIN},
               "beta": None if i % 11 == 0 else float(rng.uniform(.1, 1.8)),
               "ma200": None if i % 19 == 0 else price * float(rng.uniform(.7, 1.2)), "ema200": price * float(rng.uniform(.7, 1.2)),
               "below_hi1y": float(rng.uniform(0, 60)), "below_hi5y": float(rng.uniform(0, 80)),
               "medval_cr": None if i % 23 == 0 else float(rng.lognormal(0, 2))}
        series = "BE" if kind == "BE" else "EQ"
        rows[sym] = json.loads(json.dumps(rk.to_row(raw, f"N{i}", "Ind", None if kind == "ETF" else float(rng.lognormal(7, 1.5)), series)))
        uni[kind].append(sym)
    return rows, uni


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_ranking_matches_python_for_every_preset_and_edge_inputs():
    rows, uni = _random_rows()
    script = _page_js() + "\nconst inp=JSON.parse(require('fs').readFileSync(0,'utf8'));const I=rkIdx(inp.cols);" \
        "const out={presets:RK_PRESETS};out.res=inp.cfgs.map(c=>rkRun(inp.rows,I,inp.uni,c).map(x=>x.k));console.log(JSON.stringify(out))"
    # first run with no extra configs only to read the page's own preset definitions
    boot = subprocess.run(["node", "-e", script], input=json.dumps({"cols": COLS, "rows": rows, "uni": uni, "cfgs": []}), capture_output=True, text=True, check=True).stdout
    presets = json.loads(boot)["presets"]
    assert [p["id"] for p in presets] == ["sharpe", "lowvol", "lowbeta", "blend", "be", "etf"]
    cfgs = [p["cfg"] for p in presets]
    base = presets[0]["cfg"]
    cfgs += [{**base, "f": {**base["f"], "minRet12": "", "minMedval": "abc", "maxBelowHi1y": None}},          # blanks and junk mean "no filter"
             {**base, "f": {**base["f"], "series": [], "aboveMA200": False, "noLiquid": True}, "order": "asc"},
             {**base, "factor": {"kind": "sharpeavg", "wins": ["12M", "9M", "6M", "3M"]}, "list": "ETF"}]
    out = json.loads(subprocess.run(["node", "-e", script], input=json.dumps({"cols": COLS, "rows": rows, "uni": uni, "cfgs": cfgs}), capture_output=True, text=True, check=True).stdout)
    def clean(c):                                         # the page treats '' / junk as off; mirror that for the reference
        f = {k: (v if isinstance(v, (bool, list)) or v is None or isinstance(v, (int, float)) else None) for k, v in c["f"].items()}
        return {**c, "f": f}
    for c, js in zip(cfgs, out["res"]):
        assert js == _ref_run(rows, uni, clean(c))
    assert len(out["res"][0]) > 5 and len(out["res"][3]) >= 1 and len(out["res"][5]) >= 1          # the presets return something on this data
    assert out["res"][6] != out["res"][0]                                                                   # blank filters widen the list


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_sharpe_and_zero_vol_guard():
    script = _page_js() + "\nconst I=rkIdx(" + json.dumps(COLS) + ");const r=new Array(" + str(len(COLS)) + ").fill(null);" \
        "r[I.ret_12M]=50;r[I.vol_12M]=25;const z=r.slice();z[I.vol_12M]=0;console.log(JSON.stringify([rkSharpe(r,I,'12M'),rkSharpe(z,I,'12M'),rkSharpe(r,I,'6M')]))"
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == [2.0, None, None]


def test_build_page_prefers_nse_prices_and_turnover_and_falls_back_to_yahoo():
    c = _series()
    y = c * 1.01                                              # Yahoo's series differs a little from NSE's
    px_y = pd.DataFrame({"AAA.NS": y, "BBB.NS": y})
    nse_px = pd.DataFrame({"AAA": c.tail(262)})
    nse_val = pd.DataFrame({"AAA": 7.5}, index=nse_px.index)
    stocks = [{"s": "AAA", "n": "Aaa", "i": "Auto", "mc": 100}, {"s": "BBB", "n": "Bbb", "i": "Auto", "mc": 100}]
    page = rk.build_page(px_y, None, None, None, stocks, nse=(nse_px, nse_val))
    ia, ib = page["rows"]["AAA"], page["rows"]["BBB"]
    assert ia[rk.ROW_COLS.index("src")] == "NSE" and ib[rk.ROW_COLS.index("src")] == "Yahoo"
    assert ia[rk.ROW_COLS.index("medval_cr")] == 7.5                       # NSE's own traded value, not close x volume
    assert ia[0] == round(c.iloc[-1], 2) and ib[0] == round(y.iloc[-1], 2)
    assert page["src"] == {"NSE": 1, "Yahoo": 1}


def test_build_page_uses_the_long_yahoo_series_for_the_five_year_high():
    c = _series(n=1250, seed=8)
    px_y = pd.DataFrame({"AAA.NS": c})
    nse_px = pd.DataFrame({"AAA": c.tail(262)})
    nse_val = pd.DataFrame({"AAA": 5.0}, index=nse_px.index)
    page = rk.build_page(px_y, None, None, None, [{"s": "AAA", "n": "Aaa", "i": "Auto", "mc": 1}], nse=(nse_px, nse_val))
    row = page["rows"]["AAA"]
    assert row[rk.ROW_COLS.index("below_hi5y")] == round((1 - c.iloc[-1] / c.max()) * 100, 2)
    assert row[rk.ROW_COLS.index("ema200")] == round(c.ewm(span=200, adjust=False).mean().iloc[-1], 2)    # seeded from 5 years, not one


def test_build_page_stale_nse_series_falls_back():
    c = _series()
    stale = pd.DataFrame({"AAA": c.iloc[:-10].tail(262)})
    page = rk.build_page(pd.DataFrame({"AAA.NS": c}), None, None, None, [{"s": "AAA", "n": "A", "i": "x", "mc": 1}], nse=(stale, stale * 0 + 1))
    assert page["rows"]["AAA"][rk.ROW_COLS.index("src")] == "Yahoo"
