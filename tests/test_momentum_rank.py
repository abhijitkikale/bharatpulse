import sys, pathlib, json, shutil, subprocess
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import momentum_rank as mr


def _ohlcv(n=420, seed=5, kinds=None):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-18", periods=n)
    kinds = kinds or {"UP": (0.0015, 0.012), "UP2": (0.0010, 0.010), "FLAT": (0.0001, 0.012), "DOWN": (-0.0015, 0.012), "WILD": (0.0015, 0.03)}
    cols = {}
    for k, (mu, sd) in kinds.items():
        c = 100 * np.exp(np.cumsum(rng.normal(mu, sd, n)))
        o = c * (1 + rng.normal(0, 0.002, n))
        h, l = np.maximum(o, c) * (1 + abs(rng.normal(0, 0.004, n))), np.minimum(o, c) * (1 - abs(rng.normal(0, 0.004, n)))
        for f, v in (("Close", c), ("Open", o), ("High", h), ("Low", l), ("Volume", rng.integers(5e5, 2e6, n).astype(float))):
            cols[(f, k + ".NS")] = v
    return pd.DataFrame(cols, index=idx)


def test_percentile_handles_ties():
    assert list(mr.percentile([10, 20, 20, 30, 50])) == pytest.approx([10, 40, 40, 70, 90])
    assert mr.percentile([5.0])[0] == 50.0


def test_indicators_have_the_expected_signs():
    o = _ohlcv()
    ind = dict(zip(mr.NAMES, mr.indicators(o["Close"], o["High"], o["Low"])))
    last = {n: f.iloc[-1] for n, f in ind.items()}
    assert last["sroc"]["UP.NS"] > 0 > last["sroc"]["DOWN.NS"]
    assert last["adx"]["UP.NS"] > 0 > last["adx"]["DOWN.NS"]
    assert last["angle"]["UP.NS"] > 0 > last["angle"]["DOWN.NS"]
    assert 0 <= last["rsi"]["FLAT.NS"] <= 100 and last["rsi"]["UP.NS"] > last["rsi"]["DOWN.NS"]
    roc = (o["Close"] / o["Close"].shift(125) - 1) * 100
    assert (ind["rocs"].iloc[-1] - (roc.iloc[-1] - ind["sroc"].iloc[-1])).abs().max() < 1e-9


def test_score_rows_combines_four_questions_and_floors_direction():
    rows = [{"k": "A", "a": [5, 60, 1.0, 20, 0.5, 1.0], "pr": 2}, {"k": "B", "a": [9, 80, 2.0, 40, 1.0, 2.0], "pr": 1},
            {"k": "C", "a": [-3, 50, -1.0, -10, -0.2, -1.0], "pr": None}, {"k": "D", "a": [1, 40, 0.1, 5, 0.1, 0.1], "pr": None}]
    R = mr.score_rows(rows, {"band": 0})
    assert [r["k"] for r in R] == ["B", "A", "D"]                          # C is below the floor
    b = R[0]
    assert b["size"] == pytest.approx(100 * (2 + 0.5) / 3) and b["quality"] == pytest.approx(b["quality"]) and 0 <= b["score"] <= 100
    want = 0.40 * b["size"] + 0.25 * b["quality"] + 0.20 * b["trend"] + 0.15 * b["fresh"]
    assert b["score"] == pytest.approx(want)


def test_tie_band_keeps_the_better_previous_rank_ahead():
    rows = [{"k": "X", "a": [5, 60, 1.0, 20, 0.5, 1.0], "pr": 5}, {"k": "Y", "a": [5.01, 60.01, 1.001, 20.01, 0.501, 1.001], "pr": 1}]
    plain = mr.score_rows([dict(r) for r in rows], {"band": 0})
    banded = mr.score_rows([dict(r) for r in rows], {"band": 100})
    assert plain[0]["k"] == "Y"                                              # Y scores a little higher
    assert banded[0]["k"] == "Y" and banded[0]["pr"] == 1
    rows[0]["pr"], rows[1]["pr"] = 1, 5
    assert mr.score_rows([dict(r) for r in rows], {"band": 100})[0]["k"] == "X"    # same bucket: the stock that ranked better before stays ahead
    assert mr.score_rows([dict(r) for r in rows], {"band": 0})[0]["k"] == "Y"
    rows[0]["pr"] = None
    assert mr.score_rows([dict(r) for r in rows], {"band": 100})[0]["k"] == "Y"    # a new stock goes behind


def test_build_page_filters_and_never_raises():
    o = _ohlcv(n=420)
    short = _ohlcv(n=420, seed=9, kinds={"NEW": (0.002, 0.01)})
    short.iloc[:300] = np.nan                                                # under 260 days of history
    full = pd.concat([o, short], axis=1)
    pg = mr.build_page(full, ["UP", "UP2", "FLAT", "DOWN", "WILD", "NEW", "MISSING"])
    assert pg is not None and "NEW" not in pg["rows"] and pg["excluded"]["history"] == 1
    assert all(len(v) == 7 for v in pg["rows"].values())
    assert mr.build_page(o.iloc[:50], ["UP"]) is None and mr.build_page(None, ["UP"]) is None


def _js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*MR-BEGIN*/")[1].split("/*MR-END*/")[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_scoring_matches_python():
    o = _ohlcv(n=420, kinds={f"S{i}": (0.0012 - 0.0002 * i, 0.010 + 0.002 * (i % 4)) for i in range(14)}, seed=11)
    pg = mr.build_page(o, [f"S{i}" for i in range(14)])
    rows = [{"k": k, "a": a, "sec": "A"} for k, a in pg["rows"].items()]
    for cfg in ({}, {"floor": 5.0, "w": [0.25, 0.25, 0.25, 0.25], "band": 3.0}, {"band": 0}):
        c = {**mr.DEFAULT_CFG, **cfg}
        py = mr.score_rows([{"k": r["k"], "a": r["a"][:6], "pr": r["a"][6]} for r in rows], c)
        out = subprocess.run(["node", "-e", _js() + "\nconst i=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(mrRun(i.rows,i.cfg).list.map(r=>[r.k,r.score,r.size,r.quality,r.trend,r.fresh,r.rank])))"],
                             input=json.dumps({"rows": rows, "cfg": c}), capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        js = json.loads(out.stdout)
        assert [x[0] for x in js] == [r["k"] for r in py]
        for x, r in zip(js, py):
            assert x[1:6] == pytest.approx([r["score"], r["size"], r["quality"], r["trend"], r["fresh"]]) and x[6] == r["rank"]
