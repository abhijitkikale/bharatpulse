import json
import pathlib
import shutil
import subprocess
import numpy as np
import pandas as pd
import pytest
import rs_scanner as R

TEMPLATE = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "template.html"
NODE = shutil.which("node")


def series(vals, start="2026-01-01"):
    return pd.Series(vals, index=pd.bdate_range(start, periods=len(vals)), dtype=float)


def test_swing_anchor_marks_the_last_confirmed_turn():
    # up to 120, down to 100 (-16.7%): the 120 high is confirmed; then up to 112 (+12%): the 100 low is confirmed
    v = list(np.linspace(100, 120, 20)) + list(np.linspace(120, 100, 20)) + list(np.linspace(100, 112, 15))
    a = R.swing_anchor(series(v))
    assert a["kind"] == "low" and a["price"] == pytest.approx(100.0) and a["move"] == pytest.approx(12.0, abs=0.5)
    # a fall of only 8% after a high is not a turn
    v2 = list(np.linspace(100, 120, 20)) + list(np.linspace(120, 110.4, 10))
    a2 = R.swing_anchor(series(v2))
    assert a2["kind"] == "low" or a2 is None or a2["price"] != 120.0
    assert R.swing_anchor(series([100, 101, 102, 103])) is None and R.swing_anchor(series([1.0])) is None


def world(n=200, n_stocks=6):
    idx = pd.bdate_range("2026-01-01", periods=n)
    bench = pd.Series(100 * np.cumprod(1 + np.r_[0, np.full(n - 1, 0.0004)]), index=idx)
    # Nifty: up, a 15% fall, then a 12% rise, so the anchor is the low in the middle
    a, b = int(n * 0.35), int(n * 0.3)
    path = np.r_[np.linspace(100, 130, a), np.linspace(130, 108, b), np.linspace(108, 125, n - a - b)]
    bench = pd.Series(path, index=idx)
    px = pd.DataFrame(index=idx)
    px["WIN.NS"] = bench * np.linspace(1, 2.0, n)                     # always beating
    px["LOSE.NS"] = bench * np.linspace(1, 0.5, n)                    # always lagging
    flat = pd.Series(100.0, index=idx)
    px["FLAT.NS"] = flat
    cross = bench.copy()
    cross.iloc[-1] = cross.iloc[-1] * 1.3                              # jumps on the last day: crosses above 0 today
    px["JUMP.NS"] = cross * np.linspace(1, 0.75, n)
    px["GONE.NS"] = px["WIN.NS"]
    px.loc[px.index[-1], "GONE.NS"] = np.nan                           # no price on the latest day: left out
    px["NEW.NS"] = np.nan
    px.loc[px.index[-50:], "NEW.NS"] = 50.0                            # too little history for a 123-day figure
    stocks = [{"s": c[:-3], "n": c[:-3].title(), "i": "Ind", "mc": 1000} for c in px.columns]
    return px, bench, stocks


def test_build_rs_gives_signs_crossings_and_leaves_out_unusable_stocks():
    px, bench, stocks = world()
    out = R.build_rs(px, bench, stocks)
    rows = {r[0]: dict(zip(out["cols"], r)) for r in out["rows"]}
    assert set(rows) == {"WIN", "LOSE", "FLAT", "JUMP"}                  # GONE (no latest price) and NEW (no SRS) are left out
    assert rows["WIN"]["srs"] > 0 and rows["LOSE"]["srs"] < 0
    assert rows["WIN"]["ars"] > 0 and rows["LOSE"]["ars"] < 0
    assert out["anchor"]["kind"] == "low" and out["anchor"]["date"] == bench.iloc[int(len(bench) * 0.35):].idxmin().strftime("%d %b %Y")
    j = rows["JUMP"]
    assert j["srs_prev"] <= 0 < j["srs"] or j["ars_prev"] <= 0 < j["ars"]
    assert rows["LOSE"]["since"] is None or rows["LOSE"]["since"] > 0
    assert out["asof"] == bench.index[-1].strftime("%d %b %Y") and out["window"] == 123
    json.dumps(out, allow_nan=False)                                     # JSON-safe


def test_since_counts_trading_days_since_srs_last_changed_side():
    px, bench, stocks = world()
    out = R.build_rs(px, bench, stocks)
    rows = {r[0]: dict(zip(out["cols"], r)) for r in out["rows"]}
    j = rows["JUMP"]
    assert j["srs"] > 0 and j["since"] is not None and j["since"] >= 1


def test_no_anchor_in_range_gives_no_ars_but_still_srs():
    px, bench, stocks = world()
    flatb = pd.Series(np.linspace(100, 105, len(px)), index=px.index)       # never a 10% swing
    out = R.build_rs(px, flatb, stocks)
    assert out["anchor"] is None and all(r[5] is None and r[7] is None for r in out["rows"]) and all(r[4] is not None for r in out["rows"])


def test_too_little_data_or_bad_input_returns_none_not_an_error():
    px, bench, stocks = world(n=100)
    assert R.build_rs(px, bench, stocks) is None
    assert R.build_rs(None, bench, stocks) is None
    px2, b2, s2 = world()
    assert R.build_rs(px2, b2, []) is None


def pure_js():
    t = TEMPLATE.read_text(encoding="utf-8")
    return t[t.index("/*RS-PURE-BEGIN*/"):t.index("/*RS-PURE-END*/")]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_six_scans_match_their_stated_rules(tmp_path):
    vals = [None, -5.0, 0.0, 3.0]
    rows = [{"srs": a, "ars": b, "srs_prev": c, "ars_prev": d} for a in vals for b in vals for c in vals for d in vals]
    (tmp_path / "rows.json").write_text(json.dumps(rows))
    (tmp_path / "run.js").write_text(pure_js() + "\nconst fs=require('fs');const rows=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));"
                                     "console.log(JSON.stringify(RS_PRESETS.map(p=>rows.map(r=>!!p.f(r)))));")
    r = subprocess.run([NODE, str(tmp_path / "run.js"), str(tmp_path / "rows.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:500]
    got = json.loads(r.stdout)

    def up(p, n):
        return p is not None and n is not None and p <= 0 < n

    def dn(p, n):
        return p is not None and n is not None and p >= 0 > n
    rules = [lambda r: r["srs"] is not None and r["ars"] is not None and r["srs"] > 0 and r["ars"] > 0,
             lambda r: r["srs"] is not None and r["ars"] is not None and r["srs"] < 0 and r["ars"] < 0,
             lambda r: up(r["srs_prev"], r["srs"]) or up(r["ars_prev"], r["ars"]),
             lambda r: dn(r["srs_prev"], r["srs"]) or dn(r["ars_prev"], r["ars"]),
             lambda r: r["srs"] is not None and r["srs"] > 0 and up(r["ars_prev"], r["ars"]),
             lambda r: r["ars"] is not None and r["ars"] > 0 and up(r["srs_prev"], r["srs"])]
    for g, rule in zip(got, rules):
        assert g == [bool(rule(r)) for r in rows]
    assert [sum(g) for g in got].count(0) == 0                                  # every scan matches some of the combinations


def test_template_has_the_rs_tile_page_and_wording():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "Relative Strength (RS) scanner" in t and 'id="tab-rs"' in t and "rs:renderRS" in t and "(t==='momentum'||t==='rs'||t==='screener')" in t
    assert "stockedge" not in t.lower().replace("stockedge's", "")                 # named only in the explanatory wording, never linked
