import sys, pathlib, json, shutil, subprocess
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import numpy as np, pandas as pd, pytest
import dial_filter as df


def _px(n=520, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-18", periods=n)
    cols = {}
    for k, (mu, sd) in {"UP": (0.0018, 0.012), "FLAT": (0.0001, 0.012), "DOWN": (-0.002, 0.012), "WILD": (0.0018, 0.04)}.items():
        cols[k + ".NS"] = 100 * np.exp(np.cumsum(rng.normal(mu, sd, n)))
    px = pd.DataFrame(cols, index=idx)
    px["NEW.NS"] = np.nan
    px.loc[idx[-100:], "NEW.NS"] = 50.0 + np.arange(100)          # under 13 months of history: left out
    return px


def test_hurdle_return_compounds():
    assert df.hurdle_return(6.5, 12) == pytest.approx(0.065)
    assert df.hurdle_return(6.5, 6) == pytest.approx(1.065 ** 0.5 - 1)


def test_score_stock_matches_the_written_formula():
    r, s = [0.10, 0.20, 0.30, 0.40], [0.2, 0.2, 0.2, 0.2]
    want = sum(w * ((rk - df.hurdle_return(6.5, k)) * 12 / k) / 0.2 for w, rk, k in zip([0.4, 0.2, 0.2, 0.2], r, df.WINDOWS))
    assert df.score_stock(r, s, 6.5) == pytest.approx(want)


@pytest.mark.parametrize("b,lo,hi,want", [(10, 20, 50, 0), (20, 20, 50, 0), (27.5, 20, 50, 5), (35, 20, 50, 10), (42.5, 20, 50, 15), (50, 20, 50, 20), (80, 20, 50, 20), (30, 40, 40, 0)])
def test_dial_slots_table(b, lo, hi, want):
    assert df.dial_slots(b, lo, hi) == want


def test_raw_rows_leave_out_short_history_and_skip_the_newest_month():
    px = _px()
    raw, end, floor = df.raw_rows(px)
    assert "NEW.NS" not in raw and set(raw) == {"UP.NS", "FLAT.NS", "DOWN.NS", "WILD.NS"}
    assert end == px.index.max() - pd.DateOffset(months=1)
    for d in raw.values():
        assert len(d["r"]) == 4 and all(v >= floor[k] - 1e-12 for k, v in zip(df.WINDOWS, d["s"]))
    s = {t: df.score_stock(d["r"], d["s"], 6.5) for t, d in raw.items()}
    assert s["UP.NS"] > 0 > s["DOWN.NS"]
    assert raw["UP.NS"]["p200"] > 0 > raw["DOWN.NS"]["p200"]


def test_select_caps_a_sector_and_applies_zones():
    rows = [{"k": f"S{i}", "score": 10 - i, "ok": True, "sec": "A" if i < 5 else "B"} for i in range(8)] + [{"k": "X", "score": -1, "ok": False, "sec": "B"}]
    cfg = {**df.DEFAULT_CFG, "cap": 3, "enter": 5, "hold": 7, "lo": 0, "hi": 18}      # 8 of 9 qualify -> 88% breadth -> all 20 slots
    q, slots, breadth, picks = df.select(rows, cfg)
    assert slots == 20 and breadth == pytest.approx(800 / 9)
    assert [r["cap"] for r in q[:5]] == [True, True, True, False, False]
    assert picks == ["S0", "S1", "S2"]                                    # S3, S4 are buy zone but sector A is full; S5 is rank 6 (hold)
    assert [r["zone"] for r in q] == ["buy"] * 5 + ["hold"] * 2 + [""]


def test_select_slots_limit_the_picks():
    rows = [{"k": f"S{i}", "score": 10 - i, "ok": i < 4, "sec": f"G{i}"} for i in range(40)]
    q, slots, breadth, picks = df.select(rows, {**df.DEFAULT_CFG})
    assert breadth == 10.0 and slots == 0 and picks == []


def test_liquidity_and_lock_from_ohlcv():
    px = _px()
    idx = px.index
    f = {}
    for t in px.columns:
        c = px[t]
        f[("Close", t)] = c; f[("Volume", t)] = 1e6; f[("High", t)] = c * 1.01; f[("Low", t)] = c * 0.99
    ohlcv = pd.DataFrame(f, index=idx)
    ohlcv[("Low", "UP.NS")] = ohlcv[("High", "UP.NS")]                  # every day stuck
    raw, _, _ = df.raw_rows(px, ohlcv)
    assert raw["UP.NS"]["lock"] == pytest.approx(100.0) and raw["FLAT.NS"]["lock"] == 0.0
    assert raw["FLAT.NS"]["liq"] == pytest.approx((px["FLAT.NS"].tail(60) * 1e6).median() / 1e7)


def test_build_page_layout_and_never_raises():
    px = _px()
    pg = df.build_page(px, None, ["UP", "FLAT", "DOWN", "WILD", "NEW", "MISSING"])
    assert set(pg["rows"]) == {"UP", "FLAT", "DOWN", "WILD"} and len(pg["rows"]["UP"]) == 11 and pg["rows"]["UP"][9] is None
    assert df.build_page(px.iloc[:30], None, ["UP"]) is None
    assert df.build_page(None, None, ["UP"]) is None


def _page_js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*DF-BEGIN*/")[1].split("/*DF-END*/")[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_dial_matches_python():
    px = _px(seed=7)
    for i in range(12):                                                   # a bigger universe so breadth is not trivial
        rng = np.random.default_rng(100 + i)
        px[f"Z{i}.NS"] = 100 * np.exp(np.cumsum(rng.normal(0.0009 - 0.0003 * i, 0.014, len(px))))
    pg = df.build_page(px, None, [c[:-3] for c in px.columns])
    rows = [{"k": k, "a": a, "sec": "A" if i % 3 else "B"} for i, (k, a) in enumerate(pg["rows"].items())]
    cfg = {**df.DEFAULT_CFG, "lo": 10.0, "hi": 60.0, "cap": 2, "enter": 4, "hold": 6, "min_value": 0}
    py_rows = [{"k": r["k"], "score": df.score_stock(r["a"][:4], r["a"][4:8], cfg["hurdle"], cfg["weights"]), "sec": r["sec"]} for r in rows]
    for r, src in zip(py_rows, rows):
        r["ok"] = r["score"] > 0 and src["a"][8] > 0
    q, slots, breadth, picks = df.select(py_rows, cfg)
    script = _page_js() + "\nconst inp=JSON.parse(require('fs').readFileSync(0,'utf8'));const o=dfRun(inp.rows,inp.cfg,inp.cfg.weights);console.log(JSON.stringify({q:o.q.map(r=>[r.k,r.score]),slots:o.slots,breadth:o.breadth,picks:o.picks}))"
    out = subprocess.run(["node", "-e", script], input=json.dumps({"rows": rows, "cfg": cfg}), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    js = json.loads(out.stdout)
    assert js["slots"] == slots and js["breadth"] == pytest.approx(breadth) and js["picks"] == picks
    assert [k for k, _ in js["q"]] == [r["k"] for r in q]
    for (k, v), r in zip(js["q"], q):
        assert v == pytest.approx(r["score"])
