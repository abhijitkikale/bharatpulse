import sys, pathlib, json, shutil, subprocess, math
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import momentum_scorer as ms


def _prices(n=800, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-10-01", periods=n)
    bench = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, n))), index=idx)
    cols = {}
    for k, (mu, sd) in {"UP": (0.0016, 0.012), "FLAT": (0.0001, 0.012), "WILD": (0.0016, 0.035), "DOWN": (-0.002, 0.012)}.items():
        cols[k] = 100 * np.exp(np.cumsum(rng.normal(mu, sd, n)))
    px = pd.DataFrame(cols, index=idx)
    px["SHORT"] = np.nan
    px.loc[idx[-20:], "SHORT"] = 50.0 + np.arange(20)          # only 20 closes: must be dropped
    return px, bench


def test_normalize_is_continuous_and_positive():
    assert ms.normalize(0.0) == 1.0
    assert ms.normalize(2.0) == 3.0
    assert ms.normalize(-1.0) == pytest.approx(0.5)
    assert ms.normalize(-100.0) > 0


def test_raw_metrics_values():
    px, bench = _prices()
    raw = ms.raw_metrics(px, bench)
    assert "SHORT" not in raw and set(raw) == {"UP", "FLAT", "WILD", "DOWN"}
    c = px["UP"].dropna()
    c = c.loc[c.index > c.index[-1] - pd.DateOffset(years=3)]
    lr = np.log(c.values[1:] / c.values[:-1])
    r = raw["UP"]
    assert r["vol"] == pytest.approx(np.std(lr, ddof=1) * math.sqrt(252))
    assert r["pct_high"] == pytest.approx(c.iloc[-1] / c.max() * 100)
    assert r["ret"]["3M"] == pytest.approx(c.iloc[-1] / c.iloc[-64] - 1)
    assert r["mdd"] <= 0 and raw["WILD"]["vol"] > raw["UP"]["vol"]


def test_alpha_of_the_benchmark_itself_is_zero():
    px, bench = _prices()
    px["BENCH"] = bench
    raw = ms.raw_metrics(px, bench)
    assert raw["BENCH"]["alpha"] == pytest.approx(0.0, abs=1e-9)


def test_score_orders_a_steady_climber_above_losers():
    px, bench = _prices()
    res = ms.score(ms.raw_metrics(px, bench), {"ath_pct": 0.0})
    order = [t for t, _ in res]
    assert order[0] == "UP" and order[-1] == "DOWN"
    assert all(v["total"] > 0 for _, v in res)


def test_high_filter_and_missing_period_are_excluded():
    raw = {"A": {"pct_high": 95, "vol": .2, "dvol": .1, "mdd": -.1, "alpha": .1, "dd_days": 5, "ret": {p: .1 for p in ms.PERIODS}},
           "B": {"pct_high": 70, "vol": .2, "dvol": .1, "mdd": -.1, "alpha": .1, "dd_days": 5, "ret": {p: .1 for p in ms.PERIODS}},
           "C": {"pct_high": 95, "vol": .3, "dvol": .1, "mdd": -.2, "alpha": .0, "dd_days": 5, "ret": {**{p: .1 for p in ms.PERIODS}, "6M": float("nan")}}}
    assert [t for t, _ in ms.score(raw)] == ["A"]                     # B under 80% of its high, C has no 6M return
    assert {t for t, _ in ms.score(raw, {"ath_pct": 60})} == {"A", "B"}


def test_page_rows_layout():
    px, bench = _prices()
    raw = ms.raw_metrics(px, bench)
    rows = ms.page_rows(raw)
    a = rows["UP"]
    assert len(a) == 13 and a[0] == round(raw["UP"]["pct_high"], 2) and a[5 + ms.PERIODS.index("3M")] == round(raw["UP"]["ret"]["3M"], 4)
    json.dumps(rows)                                                  # must be plain JSON


def test_build_page_never_raises():
    assert ms.build_page(pd.DataFrame(), pd.Series(dtype=float), ["X"]) is None


def _page_js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*MS-BEGIN*/")[1].split("/*MS-END*/")[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_scoring_matches_python():
    rng = np.random.default_rng(7)
    raw, rows = {}, []
    for i in range(60):
        vol = float(rng.uniform(.15, .6))
        ret = {p: float(rng.normal(.05 * (1 + k), .2)) for k, p in enumerate(ms.PERIODS)}
        if i % 11 == 0:
            ret["6M"] = float("nan")                                  # missing history
        raw[f"S{i}"] = {"pct_high": float(rng.uniform(60, 100)), "vol": vol, "dvol": vol * float(rng.uniform(.4, .8)),
                        "mdd": -float(rng.uniform(.05, .5)), "alpha": float(rng.normal(.1, .3)), "dd_days": 10, "ret": ret}
        rows.append({"k": f"S{i}", "a": [raw[f"S{i}"]["pct_high"], vol, raw[f"S{i}"]["dvol"], raw[f"S{i}"]["mdd"], raw[f"S{i}"]["alpha"]]
                     + [None if ret[p] != ret[p] else ret[p] for p in ms.PERIODS] + [10]})
    for cfg in (ms.DEFAULT_CFG, {**ms.DEFAULT_CFG, "period_w": ms.CODE_DEFAULT_PERIOD_W, "alpha_w": .3, "mom_w": .4, "vol_w": .3, "ath_pct": 70}):
        py = ms.score(raw, cfg)
        script = _page_js() + "\nconst inp=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(msScore(inp.rows,inp.cfg,inp.periods)))"
        out = subprocess.run(["node", "-e", script], input=json.dumps({"rows": rows, "cfg": {**ms.DEFAULT_CFG, **cfg}, "periods": ms.PERIODS}),
                             capture_output=True, text=True, check=True).stdout
        js = json.loads(out)
        assert [r["k"] for r in js] == [t for t, _ in py] and len(js) > 20
        for r, (t, v) in zip(js, py):
            assert r["total"] == pytest.approx(v["total"], abs=1e-9)
            assert r["alphaS"] == pytest.approx(v["alpha_score"], abs=1e-9) and r["volS"] == pytest.approx(v["vol_score"], abs=1e-9)
            assert r["momS"] == pytest.approx(v["mom_score"], abs=1e-9)
