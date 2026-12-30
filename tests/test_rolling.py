"""Rolling return screener: the scheme list built from AMFI's file, and the page's own calculations (run with node)."""
import sys, pathlib, json, shutil, subprocess, datetime as dt
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import mf_universe as mu
import mf_roll
import numpy as np, pandas as pd

TODAY = dt.date(2026, 12, 30)


def row(code, name, cat="Open Ended Schemes(Equity Scheme - Flexi Cap Fund)", plan="Direct Plan", option="Growth", age=1):
    return {"code": code, "name": name, "plan": plan, "option": option, "nav": 10.0, "date": TODAY - dt.timedelta(days=age), "cat_raw": cat, "amc": "X Mutual Fund"}


def test_old_and_new_amfi_headings_share_one_name():
    same = lambda a, b: mu._category(a) == mu._category(b)
    assert mu._category("Open Ended Schemes(Equity Scheme - Flexi Cap Fund)") == "Equity - Flexi Cap"
    assert same("Open Ended Schemes(Debt Scheme - Liquid Fund)", "Open Ended Schemes(Income/Debt Oriented Schemes - Liquid Fund)")
    assert same("Open Ended Schemes(Equity Scheme - ELSS)", "Open Ended Schemes(Equity Scheme - ELSS- Tax Saver Fund)")
    assert mu._category("Open Ended Schemes(Other Scheme - Index Funds)") == mu._category("Open Ended Schemes(Index Funds - Equity Funds)") == "Index - Index Funds"
    assert mu._category("Open Ended Schemes(Other Scheme - Gold ETF)") == "ETF - Gold"
    assert mu._category("Open Ended Schemes(Other Scheme - FoF Overseas)") == "Fund of Funds - Overseas"


def test_list_keeps_open_ended_growth_plans_with_a_recent_nav():
    rows = [row(1, "A Flexi Cap Fund - Direct Plan - Growth"),
            row(2, "A Flexi Cap Fund - Regular Plan - Growth", plan="Regular Plan"),
            row(3, "A Flexi Cap Fund - Direct Plan - IDCW", option="IDCW"),
            row(4, "Old Fund - Direct - Growth", age=60),
            row(5, "Closed Fund - Direct - Growth", cat="Close Ended Schemes(Equity Scheme - ELSS)")]
    body = mu.all_schemes(rows, today=TODAY)
    assert body["cats"] == ["Equity - Flexi Cap"]
    assert sorted((s[0], s[3]) for s in body["s"]) == [(1, 0), (2, 1)]


def test_a_cut_short_amfi_file_keeps_the_previous_list(tmp_path):
    (tmp_path / "schemes.json").write_text("previous")
    with pytest.raises(ValueError):
        mf_roll.refresh([row(1, "A - Direct - Growth")], tmp_path, store_path=tmp_path / "roll.pkl")
    assert (tmp_path / "schemes.json").read_text() == "previous"


def daily(n=900, seed=1):
    idx = pd.bdate_range("2022-01-03", periods=n)
    return pd.Series(100 * np.cumprod(1 + np.random.default_rng(seed).normal(0.0003, 0.012, n)), index=idx)


def test_monthly_figures_give_the_same_largest_fall_as_the_daily_navs():
    s = daily()
    e = mf_roll.pack(s)
    falls = mf_roll.falls_from(e)
    for i in (0, 7, 20, len(falls) - 1):
        m = e["s"] + i
        part = s[[mf_roll.month(d) >= m for d in s.index]]
        assert falls[i] == pytest.approx((part / part.cummax() - 1).min())
    assert e["c"][0] == pytest.approx(s["2022-01"].iloc[-1])


def test_each_evening_one_nav_is_added_and_a_missed_month_stays_empty():
    e = mf_roll.pack(daily(40))
    before = len(e["c"])
    mf_roll.add(e, e["last"], 1.0)                                  # the same date again is ignored
    assert len(e["c"]) == before and e["c"][-1] != 1.0
    mf_roll.add(e, e["last"] + pd.DateOffset(months=2), 50.0)
    assert e["c"][-1] == 50.0 and e["c"][-2] is None and mf_roll.falls_from(e)[-2] is None


def test_a_change_of_unit_size_is_not_a_return_but_a_real_loss_is_kept():
    s = pd.Series([10.0, 10.1, 1011.0, 1012.0, 500.0], index=pd.to_datetime(["2022-01-03", "2022-02-03", "2022-02-04", "2022-03-03", "2022-04-01"]))
    e = mf_roll.pack(s)
    assert e["c"] == pytest.approx([1000.0, 1011.0, 1012.0, 500.0])       # earlier NAVs scaled by 100
    assert e["d"][1] == 0 and mf_roll.falls_from(e)[0] == pytest.approx(500 / 1012 - 1)


def test_one_wrong_nav_is_dropped_but_a_fall_that_stays_is_kept():
    idx = pd.bdate_range("2022-01-03", periods=5)
    assert mf_roll.pack(pd.Series([32.5, 32.5, 44.5, 32.5, 32.6], index=idx))["h"] == [32.6]
    e = mf_roll.pack(pd.Series([32.5, 32.5, 20.0, 20.1, 20.2], index=idx))
    assert mf_roll.falls_from(e)[0] == pytest.approx(20 / 32.5 - 1)


def test_launch_month_is_read_from_the_amfi_scheme_master():
    raw = "\ufeffAMC,Code,Scheme Name,Launch Date\r\nX,100,A Fund,24-Feb-1995\r\nX,101,B Fund,\r\n".encode("utf-8")
    assert mf_roll.parse_master(raw) == {100: 1995 * 12 + 1}


def test_refresh_loads_history_once_then_only_adds_the_daily_nav(tmp_path, monkeypatch):
    monkeypatch.setattr(mf_roll, "SCHEMES_MIN", 1)
    asked = []
    s = daily(60)
    last = s.index[-1].date()

    def fetch(code):
        asked.append(code)
        return s

    def run(day, nav):
        r = row(7, "A - Direct - Growth")
        r.update(date=day, nav=nav)
        return mf_roll.refresh([r], tmp_path, store_path=tmp_path / "roll.pkl", fetcher=fetch, master=lambda: b"")

    assert "loaded 1" in run(last, float(s.iloc[-1]))
    assert "loaded 0" in run(last + dt.timedelta(days=1), 123.0) and asked == [7]
    body = json.loads((tmp_path / "roll" / "equity-flexi-cap-d.json").read_text())
    assert body["f"]["7"][1][-1] == 123.0
    assert json.loads((tmp_path / "schemes.json").read_text())["slugs"] == [["equity-flexi-cap-d", "equity-flexi-cap-r"]]


def js():
    html = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    return html.split("/*RL-BEGIN*/")[1].split("/*RL-END*/")[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_rolling_figures_on_a_steady_fund():
    code = js() + """
    const c=[];for(let k=0;k<=72;k++)c.push(100*Math.pow(1.01,k));
    const s=2019*12,f=[s,c,c.map(()=>0)],r=rlMetrics(f,3,null,0.065),young=rlMetrics([s,c.slice(0,12),c.slice(0,12).map(()=>0)],3,null,0.065);
    console.log(JSON.stringify({avg:r.avg,latest:r.latest,dd:r.dd,vol:r.vol,n:r.roll.length,youngAvg:young.avg,youngVol:young.vol!=null,
      cut:rlMetrics(f,3,s+24,0.065).roll.length,from:rlCommonStart([s,s+24,s+70],3,10,2031*12),place:rlPlace(5,[9,7,4,1])}))"""
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    yearly = 1.01 ** 12 - 1
    assert out["avg"] == pytest.approx(yearly) and out["latest"] == pytest.approx(yearly)
    assert out["dd"] == 0 and out["vol"] == pytest.approx(0, abs=1e-9)
    assert out["n"] == 37 and out["youngAvg"] is None and out["youngVol"] is True
    assert out["cut"] == 13 and out["from"] == 2019 * 12 + 24 and out["place"] == 3
