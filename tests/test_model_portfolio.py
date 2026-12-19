import json
import numpy as np
import pandas as pd
import mf_history as H
import mf_universe as U
import model_portfolio as MP

ANCHOR = pd.Timestamp("2026-12-17")


def navs(years, annual=0.12, seed=1, vol=0.008):
    idx = pd.bdate_range(end=ANCHOR, periods=int(years * 260))
    r = (1 + annual) ** (1 / 260) - 1 + np.random.default_rng(seed).normal(0, vol, len(idx))
    return pd.Series(100 * np.cumprod(1 + r), index=idx)


def row(code, name, plan="Direct Plan", option="Growth", cat="Open Ended Schemes ( Other Scheme - Index Funds )", amc="Test Mutual Fund"):
    return {"code": code, "name": name, "plan": plan, "option": option, "nav": 10.0, "date": ANCHOR.date(), "cat_raw": cat, "amc": amc}


def test_index_universe_sorts_funds_into_pools_and_leaves_the_rest_out():
    rows = [row(1, "A Nifty 200 Momentum 30 Index Fund - Direct Plan - Growth"),
            row(2, "B Nifty200 Value 30 Index Fund"),
            row(3, "C Nifty 500 Value 50 Index Fund"),
            row(4, "D Nifty Midcap 150 Momentum 50 Index Fund"),
            row(5, "E Nifty200 Momentum 30 Plus 8-13yr G-Sec 75:25 Index Fund"),      # blend with bonds
            row(6, "F Nifty 200 Momentum 30 Index Fund", plan="Regular Plan"),         # not Direct
            row(7, "G Nifty 200 Momentum 30 Index Fund", option="IDCW"),               # not Growth
            row(8, "H Nifty 200 Momentum 30 ETF", cat="Open Ended Schemes ( Other Scheme - Other ETFs )"),
            row(9, "I Nifty 50 Index Fund")]                                           # plain index, no pool
    got = {f["code"]: f["pool"] for f in MP.index_universe(rows)}
    assert got == {1: "M_L", 2: "V_L", 3: "V_MS", 4: "M_MS"}


def test_pick_takes_one_per_fund_house_first_and_keeps_rank_order():
    pool = [{"a": "X", "e": 1}, {"a": "X", "e": 2}, {"a": "Y", "e": 3}, {"a": "Z", "e": 4}]
    assert [p["e"] for p in MP.pick(pool)] == [1, 3, 4]
    assert [p["e"] for p in MP.pick(pool[:2])] == [1, 2]                  # only one house: fill from the same one


def test_index_box_ranks_old_funds_by_3y_return_and_puts_young_ones_after_unranked():
    funds = [{"code": 1, "name": "Old low Nifty 200 Momentum 30 Index Fund", "amc": "A Mutual Fund", "series": navs(5, 0.08, 1)},
             {"code": 2, "name": "Old high Nifty 200 Momentum 30 Index Fund", "amc": "B Mutual Fund", "series": navs(5, 0.16, 2)},
             {"code": 3, "name": "Young Nifty 200 Momentum 30 Index Fund", "amc": "C Mutual Fund", "series": navs(1.5, 0.30, 3)},
             {"code": 4, "name": "Tiny Nifty 200 Momentum 30 Index Fund", "amc": "D Mutual Fund", "series": navs(0.5, 0.30, 4)}]
    box = MP.index_box(funds, "Nifty 200 Momentum 30", ANCHOR)
    names = [f["n"].split()[0] for f in box["funds"]]
    assert names == ["Old", "Old", "Young"]                               # best old fund first, then the other old one, then the oldest young fund
    assert box["funds"][0]["n"].startswith("Old high") and box["funds"][0]["rank"] == 1 and box["funds"][0]["of"] == 2
    assert box["funds"][1]["rank"] == 2
    assert box["funds"][2]["rank"] is None and box["funds"][2]["ix"] is True
    assert "2 with 3 years" in box["note"]
    json.dumps(box, allow_nan=False)                                       # no NaN leaks into the file


def test_index_box_copes_with_a_fund_under_a_year_old():
    box = MP.index_box([{"code": 4, "name": "Tiny Nifty 200 Momentum 30 Index Fund", "amc": "D Mutual Fund", "series": navs(0.5, 0.3, 4)}], "x", ANCHOR)
    f = box["funds"][0]
    assert f["rank"] is None and f["r1"] is None and 0.4 < f["age"] < 0.6


def test_index_box_with_no_funds_is_empty_not_an_error():
    assert MP.index_box([], "x", ANCHOR)["funds"] == []


def _fleet(group, n, start=1):
    out = []
    for i in range(start, start + n):
        m = {"age": 6.0, "r1": 10 + i, "r2": 11 + i, "r3": 12 + i, "r5": 13 + i, "rr3avg": 12 + i, "rr5avg": 13 + i, "beat3": 40 + 4 * i, "mdd": -30 + i,
             "worst1y": -20 + i, "dcap": 100 - 2 * i, "sharpe3": 0.3 + i / 20, "sortino3": 0.4 + i / 20}
        out.append({"c": i, "n": f"Fund {i} - Direct Plan - Growth", "a": f"House{i % 4} Mutual Fund", "g": group, "v": 10, "d": "2026-12-17", "m": m, "p": m})
    return out


def test_growth_box_takes_the_top_scores_from_different_houses():
    box = MP.growth_box(_fleet("large", 12), "large")
    assert len(box["funds"]) == 3
    assert box["funds"][0]["rank"] == 1
    assert box["funds"][0]["score"] >= box["funds"][1]["score"] >= box["funds"][2]["score"]
    assert len({f["a"] for f in box["funds"]}) == 3
    assert [f["rank"] for f in box["funds"]] == sorted(f["rank"] for f in box["funds"])


def test_growth_box_of_a_group_too_small_to_rank_is_empty():
    assert MP.growth_box(_fleet("large", 3), "large")["funds"] == []


def test_build_and_refresh_write_a_valid_model_file(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    fleet = _fleet("large", 12) + _fleet("mid", 10, 100) + _fleet("small", 9, 200)
    (site / "index.json").write_text(json.dumps({"asof": "2026-12-17", "fleet": fleet}), encoding="utf-8")
    rows = [row(500 + i, f"H{i} Nifty 200 Momentum 30 Index Fund", amc=f"H{i} Mutual Fund") for i in range(4)] + [row(600, "V Nifty 500 Value 50 Index Fund", amc="V Mutual Fund")]
    series = {c["code"]: navs(5 if c["code"] != 503 else 1, 0.10 + c["code"] / 5000, c["code"]) for c in MP.index_universe(rows)}
    store = H.NavStore(tmp_path / "n.pkl")
    msg = MP.refresh(store, rows, site, fetcher=lambda code, **k: series[code])
    model = json.loads((site / MP.FILE).read_text(encoding="utf-8"))
    assert set(model["boxes"]) == {"g0", "g1", "g2", "vL", "vMS", "mL", "mMS"}
    assert len(model["boxes"]["g0"]["funds"]) == 3 and len(model["boxes"]["mL"]["funds"]) == 3
    assert [f["rank"] for f in model["boxes"]["mL"]["funds"]] == [1, 2, 3]  # three ranked funds fill the box; the 1-year-old one is not needed
    assert model["boxes"]["vMS"]["funds"][0]["rank"] == 1 and model["boxes"]["vL"]["funds"] == []
    assert "picks" in msg


def test_a_rebuild_of_the_fund_files_keeps_the_model_file(tmp_path):
    import mf_site
    out = tmp_path / "site"
    out.mkdir()
    (out / "model.json").write_text("{}", encoding="utf-8")
    (out / "old.json").write_text("{}", encoding="utf-8")
    st = H.NavStore(tmp_path / "n.pkl")
    uni = [{"code": i, "name": f"F{i} - Direct", "amc": "T Mutual Fund", "key": "large", "label": "Large Cap", "group": "Market cap", "sub": None, "nav": 10.0, "nav_date": ANCHOR.date()} for i in range(1, 4)]
    for i in range(1, 4):
        st.add_points(i, navs(5, 0.1, i))
    mf_site.build_mf(uni, st, outdir=out)
    assert (out / "model.json").exists() and not (out / "old.json").exists()


def test_page_wires_the_model_portfolio_with_the_past_returns_warning():
    import pathlib
    t = (pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "template.html").read_text(encoding="utf-8")
    assert 'id="mfm-body"' in t and "fetch('mf/model.json')" in t
    assert "Returns on past performance cannot be guaranteed" in t
    assert "Fix the percentages to see the split" in t and "mfm-rs-r" in t and "mfm-rs-c" in t       # warning, and separate resets for size and style
    assert "Math.max(1000,Math.ceil" in t and "total<=1000" in t                                     # rounding rule
