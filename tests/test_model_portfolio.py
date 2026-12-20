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
    got = {f["code"]: f["pools"] for f in MP.index_universe(rows)}
    assert got == {1: ["FACTOR", "M_L"], 2: ["V_L"], 3: ["V_MS"], 4: ["FACTOR", "M_MS"], 9: ["L_IDX"]}   # a momentum fund is also a factor fund; plain Nifty 50 is the broad pool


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
    assert box["funds"][2]["rank"] is None and box["funds"][2]["t"] == "i"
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
    cats = model["cats"]
    assert {"large", "mid", "small", "vMS", "mL"} <= set(cats) and "vL" not in cats and "liquid" not in cats   # empty categories are left out; no AUM list offline
    assert len(cats["large"]["funds"]) == 3 and len(cats["mL"]["funds"]) == 3
    assert [f["rank"] for f in cats["mL"]["funds"]] == [1, 2, 3]  # three ranked funds fill the box; the 1-year-old one is not needed
    assert cats["vMS"]["funds"][0]["rank"] == 1
    pf = {p["id"]: {c["id"]: c for c in p["cols"]} for p in model["portfolios"]}
    assert list(pf) == ["sizestyle", "core"]
    cols = pf["sizestyle"]
    assert cols["growth"]["default"] == [["large", 50], ["mid", 25], ["small", 25]] and cols["value"]["default"] == [["vMS", 100]]   # vL has no funds: the rest scales back to 100
    assert "liquid" not in cols["value"]["options"] and "vMS" in cols["value"]["options"]
    core = pf["core"]
    assert [c["w"] for c in core.values()] == [50, 30, 20] and core["sat"]["default"] == [["mid", 40.0], ["small", 40.0], ["factor", 20.0]]   # no overseas funds in this test data: the rest scales to 100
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
    assert "Fix the percentages to see the split" in t and "mfm-rs-r" in t and "mfm-rs-c" in t       # warning, and separate resets for rows and columns
    assert "mfm-add" in t and "Fund: " in t and "Search stock, index or fund" in t                    # categories can be added per column; funds are searchable
    assert "Math.max(1000,Math.ceil" in t and "total<=1000" in t                                     # rounding rule


def _aum_html(rows):
    return "<table>" + "".join(f"<tr><td>{n}</td><td>{a}</td><td>0</td></tr>" for n, a in rows) + "</table>"


def test_aum_names_match_between_amfi_report_and_nav_file():
    import mf_aum
    assert mf_aum.norm("Axis Liquid Fund - Direct Plan - Growth") == mf_aum.norm("AXIS LIQUID FUND - DIRECT - GROWTH OPTION") == "axisliquidfund"
    got = mf_aum.parse(_aum_html([("Axis Liquid Fund - Direct Plan - Growth", "1,000,000.00"), ("Axis Liquid Fund - Regular Plan - Growth", "5.0"),
                                  ("Axis Liquid Fund - Direct - IDCW", "7.0")]))
    assert got == {"axisliquidfund": 10000.0}                               # lakh -> crore; Regular and IDCW rows left out
    assert mf_aum.quarters(pd.Timestamp("2026-12-20").date())[0] == ("01-Oct-2026", "October - December 2026")
    assert mf_aum.quarters(pd.Timestamp("2026-01-05").date())[1][1] == "October - December 2025"


def test_aum_refresh_caches_and_keeps_the_last_copy_when_amfi_fails(tmp_path):
    import mf_aum
    big = _aum_html([(f"Fund {i} - Direct Plan - Growth", "100") for i in range(600)])
    path = tmp_path / "aum.json"
    day = pd.Timestamp("2026-12-20").date()
    calls = []
    first = mf_aum.refresh(path, today=day, getter=lambda dt, label: (calls.append(label), "" if len(calls) == 1 else big)[1])
    assert first["label"] == "July - September 2026" and len(first["aum"]) == 600     # Oct-Dec not published yet: falls back one quarter
    assert mf_aum.refresh(path, today=day, getter=lambda *a: 1 / 0)["got"] == "2026-12-20"   # fresh enough: no new request
    later = mf_aum.refresh(path, today=pd.Timestamp("2027-02-01").date(), getter=lambda *a: 1 / 0)
    assert later["label"] == "July - September 2026"                                   # AMFI down: last good copy stays
    assert mf_aum.refresh(tmp_path / "none.json", today=day, getter=lambda *a: 1 / 0) is None


def test_debt_funds_are_the_largest_by_aum_and_ranked_on_safety_first():
    cat = "Open Ended Schemes(Debt Scheme - Liquid Fund)"
    rows = [row(i, f"House{i} Liquid Fund - Direct Plan - Growth", cat=cat, amc=f"House{i} Mutual Fund") for i in range(1, 15)]
    rows += [row(99, "House99 Liquid Fund - Direct Plan - Growth", cat="Open Ended Schemes(Debt Scheme - Gilt Fund)"), row(98, "Reg Liquid Fund - Regular Plan - Growth", plan="Regular Plan", cat=cat)]
    import mf_aum
    aum = {mf_aum.norm(r["name"]): 100.0 * r["code"] for r in rows}
    got = MP.debt_universe(rows, aum, top=10)
    liquid = sorted(f["code"] for f in got if f["cat"] == "liquid")
    assert liquid == list(range(5, 15)) and [f["cat"] for f in got if f["code"] == 99] == ["gilt"]    # the 10 largest only; Regular plan left out
    fs = [{"code": f["code"], "name": f["name"], "amc": f["amc"], "aum": f["aum"], "series": navs(4, 0.06 + f["code"] / 1000, f["code"], vol=0.0005 * (1 + f["code"] % 4))} for f in got if f["cat"] == "liquid"]
    box = MP.debt_box(fs, "Liquid fund", ANCHOR)
    assert len(box["funds"]) == 3 and all(f["t"] == "d" and f["aum"] for f in box["funds"]) and box["funds"][0]["rank"] == 1
    assert len({f["a"] for f in box["funds"]}) == 3
    json.dumps(box, allow_nan=False)


def test_core_portfolio_defaults_match_the_table_when_all_categories_have_funds():
    cols = {c["id"]: c for c in MP.PORTFOLIOS[1]["cols"]}
    assert [c["w"] for c in cols.values()] == [50, 30, 20]
    assert cols["core"]["default"] == [["lci", 50], ["flexi", 30], ["valuecontra", 20]]            # 25 / 15 / 10 of the whole portfolio
    sat = dict(cols["sat"]["default"])
    assert round(30 * sat["mid"] / 100, 2) == 10 == round(30 * sat["small"] / 100, 2) and round(30 * sat["factor"] / 100, 2) == 5 == round(30 * sat["intl"] / 100, 2)
    assert dict(cols["stab"]["default"]) == {"debtarb": 75, "gold": 25}                              # 15 and 5 of the whole portfolio
    assert all(abs(sum(r[1] for r in c["default"]) - 100) < 0.01 for c in cols.values())


def test_overseas_and_gold_funds_are_picked_and_unwanted_ones_left_out():
    oc, gc = "Open Ended Schemes(Other Scheme - FoF Overseas)", "Open Ended Schemes(Other Scheme - Gold ETF)"
    rows = [row(1, "A US Specific Equity FoF - Direct Plan - Growth", cat=oc), row(2, "B US Treasury Bond FoF - Direct Plan - Growth", cat=oc),
            row(3, "C World Gold Mining FoF - Direct Plan - Growth", cat=oc), row(4, "D Gold ETF", plan="", cat=gc),
            row(5, "E Gold Fund of Fund - Direct Plan - Growth", cat="Open Ended Schemes(Other Scheme - FoF Domestic)"),
            row(6, "F Gold and Silver ETF FOF - Direct Plan - Growth", cat="Open Ended Schemes(Other Scheme - FoF Domestic)"),
            row(7, "G Large Cap Fund - Direct Plan - Growth", cat="Open Ended Schemes(Other Scheme - FoF Domestic)")]
    got = {f["code"]: (f["cat"], f["tag"]) for f in MP.other_universe(rows, {})}
    assert got == {1: ("intl", "overseas fund of funds"), 4: ("gold", "gold ETF"), 5: ("gold", "gold fund of funds")}   # bond, gold-mining, silver and non-gold funds left out


def test_broad_large_cap_index_pool_keeps_the_biggest_funds_and_drops_look_alikes():
    import mf_aum
    rows = [row(i, f"H{i} Nifty 50 Index Fund - Direct Plan - Growth") for i in range(1, 15)]
    rows += [row(20, "X Nifty 50 Equal Weight Index Fund"), row(21, "Y Nifty Next 50 Index Fund"), row(22, "Z Nifty 50 ELSS Tax Saver Index Fund"), row(23, "W Nifty 100 Index Fund")]
    aum = {mf_aum.norm(r["name"]): float(r["code"]) for r in rows}
    got = {f["code"] for f in MP.index_universe(rows, aum, top=10) if "L_IDX" in f["pools"]}
    assert got == set(range(6, 15)) | {23}                                                         # the 10 largest of the plain Nifty 50 / 100 funds
