import sys, pathlib, json, shutil, subprocess
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import rrg

ORIGINAL = pathlib.Path("C:/Abhijit/investing/RRG PLOT/rrg_dashboard.py")        # the owner's own tool, used as the reference when present


def _weekly(n=120, seed=3, k=4):
    rng = np.random.default_rng(seed)
    bench = 100 * np.exp(np.cumsum(rng.normal(0.002, 0.02, n)))
    series = {f"S{i}": 50 * np.exp(np.cumsum(rng.normal(0.001 * i, 0.03, n))) for i in range(k)}
    return bench, series


def test_rolling_z_matches_a_hand_calculation():
    a = np.arange(1.0, 25.0)
    z = rrg.rolling_z_center(a, 12)
    w = a[:12]
    assert np.isnan(z[10]) and z[11] == pytest.approx(100 + (w[-1] - w.mean()) / w.std())


def test_flat_window_is_nan_and_gaps_break_the_window():
    z = rrg.rolling_z_center(np.ones(20), 12)
    assert np.isnan(z).all()
    a = np.arange(1.0, 31.0)
    a[15] = np.nan
    z = rrg.rolling_z_center(a, 12)
    assert np.isnan(z[15:27]).all() and np.isfinite(z[27])


def test_a_stock_that_beats_the_benchmark_is_leading():
    n = 80
    bench = np.full(n, 100.0) * (1 + 0.001 * np.arange(n))
    rising = bench * (1 + 0.01 * np.arange(n) ** 1.2 / 10)
    rsr, rsm = rrg.compute_rrg(rising, bench, 12)
    assert rsr[-1] > 100
    assert rrg.quadrant(rsr[-1], rsm[-1]) in ("Leading", "Weakening")


def test_quadrant_names():
    assert rrg.quadrant(101, 101) == "Leading" and rrg.quadrant(101, 99) == "Weakening"
    assert rrg.quadrant(99, 99) == "Lagging" and rrg.quadrant(99, 101) == "Improving" and rrg.quadrant(None, 1) == "Unknown"


def _toy_inputs():
    idx = pd.bdate_range("2024-01-01", "2026-10-01")
    rng = np.random.default_rng(5)
    piv = pd.DataFrame({n: 1000 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(idx)))) for n in ("NIFTY 500", "NIFTY 50", "NIFTY BANK", "NIFTY IT")}, index=idx)
    px = pd.DataFrame({s + ".NS": 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(idx)))) for s in ("AAA", "BBB", "CCC", "DDD")}, index=idx)
    indices = {"Nifty 500": {"nse": "NIFTY 500", "group": "benchmark"}, "Nifty 50": {"nse": "NIFTY 50", "group": "benchmark"},
               "Bank": {"nse": "NIFTY BANK", "group": "sector"}, "IT": {"nse": "NIFTY IT", "group": "sector"}}
    members = {"Bank": ["AAA", "BBB"], "IT": ["CCC", "BBB"]}
    return piv, indices, members, px


def test_build_rrg_shape_and_grouping():
    piv, indices, members, px = _toy_inputs()
    out = rrg.build_rrg(piv, indices, members, px, names=["AAA", "BBB", "CCC", "DDD"])
    n = len(out["dates"])
    assert set(out["bench"]) == {"Nifty 500", "Nifty 50"} and set(out["sectors"]) == {"Bank", "IT"}
    assert all(len(v) == n for v in list(out["stocks"].values()) + list(out["sectors"].values()))
    assert out["groups"] == {"Bank": ["AAA", "BBB"], "IT": ["CCC", "BBB"]} and out["other"] == ["DDD"]      # DDD is in no sector index
    assert all(pd.Timestamp(d).dayofweek == 4 for d in out["dates"])
    json.dumps(out)


def test_build_rrg_never_raises():
    assert rrg.build_rrg(pd.DataFrame(), {}, {}, pd.DataFrame()) is None


def _page_js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*RRG-BEGIN*/")[1].split("/*RRG-END*/")[0]


def _run_node(script, payload):
    return json.loads(subprocess.run(["node", "-e", script], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_maths_matches_python():
    bench, series = _weekly()
    gap = series["S1"].copy()
    gap[40] = np.nan                                                   # a hole in the history
    series["GAP"] = gap
    script = _page_js() + "\nconst i=JSON.parse(require('fs').readFileSync(0,'utf8'));const o={};for(const k in i.s){o[k]=rrgCompute(i.s[k],i.b,12)}console.log(JSON.stringify(o))"
    js = _run_node(script, {"b": list(bench), "s": {k: [None if v != v else v for v in s] for k, s in series.items()}})
    for k, s in series.items():
        rsr, rsm = rrg.compute_rrg(s, bench, 12)
        for got, want in ((js[k]["rsr"], rsr), (js[k]["rsm"], rsm)):
            for g, w in zip(got, want):
                assert (g is None and w != w) or g == pytest.approx(w, abs=1e-9)


@pytest.mark.skipif(shutil.which("node") is None or not ORIGINAL.exists(), reason="needs node and the owner's RRG tool")
def test_page_maths_matches_the_owners_tool():
    src = ORIGINAL.read_text(encoding="utf-8")
    start = src.index("function rollingZScoreCenter")
    end = src.index("const SECTORS_GROUP")
    bench, series = _weekly(n=150, seed=11, k=3)
    script = src[start:end] + "\n" + _page_js() + """
const i=JSON.parse(require('fs').readFileSync(0,'utf8'));const o={};
for(const k in i.s){const a=computeRRG(i.s[k],i.b,12),b=rrgCompute(i.s[k],i.b,12);o[k]={a,b}}console.log(JSON.stringify(o))"""
    js = _run_node(script, {"b": list(bench), "s": {k: list(v) for k, v in series.items()}})
    for k, v in js.items():
        assert v["a"] == v["b"]
