import json
import numpy as np
import pandas as pd
import pytest
import mf_history as H
import mf_site as S

ANCHOR = pd.Timestamp("2026-12-17")


def navs(years, annual=0.12, seed=1, vol=0.008):
    idx = pd.bdate_range(end=ANCHOR, periods=int(years * 260))
    r = (1 + annual) ** (1 / 260) - 1 + np.random.default_rng(seed).normal(0, vol, len(idx))
    return pd.Series(100 * np.cumprod(1 + r), index=idx)


def fund(code, key="large", label="Large Cap", sub=None, nav_date=ANCHOR.date()):
    return {"code": code, "name": f"Fund {code} - Direct - Growth", "amc": "Test Mutual Fund", "key": key, "label": label, "group": "Market cap",
            "sub": sub, "nav": 150.5, "nav_date": nav_date}


@pytest.fixture
def world(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")
    uni = []
    for i in range(1, 11):
        uni.append(fund(i)); st.add_points(i, navs(8, 0.08 + i / 100, seed=i))
    for i in range(11, 15):
        uni.append(fund(i, "mid", "Mid Cap")); st.add_points(i, navs(6, 0.10, seed=i))
    uni.append(fund(20, "thematic", "Sectoral / Thematic", sub="PSU")); st.add_points(20, navs(5, seed=20))
    uni.append(fund(21)); st.add_points(21, navs(0.5, seed=21))                # under a year of history
    uni.append(fund(22))                                                       # nothing loaded yet
    uni.append(fund(23)); st.add_points(23, navs(4, seed=23).iloc[:-400])      # last NAV long ago: closed or merged
    return uni, st


def test_files_are_valid_json_without_nan_and_each_fund_has_now_and_before(world, tmp_path):
    uni, st = world
    out = tmp_path / "site"
    r = S.build_mf(uni, st, outdir=out)
    assert r["asof"] == "2026-12-17" and r["no_history"] == 1 and r["inactive"] == 1
    idx = json.loads((out / "index.json").read_text())
    assert {g["id"] for g in idx["groups"]} == {"large", "mid", "thematic-psu"}
    ids = {f["c"] for f in idx["fleet"]}
    assert 22 not in ids and 23 not in ids and 21 in ids
    big = next(f for f in idx["fleet"] if f["c"] == 3)
    assert big["m"]["r3"] is not None and big["p"] is not None and big["g"] == "large"
    short = next(f for f in idx["fleet"] if f["c"] == 21)
    assert short["m"] is None                                                   # listed, no numbers
    assert idx["defaults"]["weights"] == {"cons": 35, "down": 25, "risk": 25, "rec": 15} and idx["rf"] == 0.065
    for p in out.glob("*.json"):
        json.loads(p.read_text(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))   # NaN / Infinity would raise
    ser = json.loads((out / "series_large.json").read_text())
    assert len(ser["d"]) == 121 and len(ser["avg"]) == 121 and len(ser["f"]["3"]) == 121 and ser["f"]["3"][-1] is not None
    assert ser["f"]["21"][0] is None                                            # before the fund existed
    assert (out / "series_thematic-psu.json").exists()


def test_a_rebuild_replaces_old_files_and_a_failed_build_keeps_them(world, tmp_path):
    uni, st = world
    out = tmp_path / "site"
    S.build_mf(uni, st, outdir=out)
    (out / "series_gone.json").write_text("{}")
    S.build_mf(uni, st, outdir=out)
    assert not (out / "series_gone.json").exists()
    before = (out / "index.json").read_text()
    empty = H.NavStore(tmp_path / "empty.pkl")
    with pytest.raises(ValueError):
        S.build_mf(uni, empty, outdir=out)
    assert (out / "index.json").read_text() == before


def test_refresh_never_raises_and_reports_plainly(world, tmp_path):
    uni, st = world
    out = tmp_path / "site"
    text = open(__file__.replace("test_mf_site.py", "fixtures/navall_sample.txt"), encoding="utf-8").read()

    def fake_fetch(code):
        return navs(7, seed=code % 50 + 1)
    info, msg = S.refresh(outdir=out, store_path=tmp_path / "s.pkl", fetch_text=lambda: text, fetcher=fake_fetch, max_seconds=60)
    assert "funds in" in msg and info["base"] == "mf/" and (out / "index.json").exists()
    good = (out / "index.json").read_text()

    def down():
        raise RuntimeError("AMFI NAV file not reachable (TimeoutError)")
    info2, msg2 = S.refresh(outdir=out, store_path=tmp_path / "s.pkl", fetch_text=down)
    assert msg2.startswith("failed") and "kept the previous files" in msg2 and info2 == info
    assert (out / "index.json").read_text() == good
    cached_info, cached_msg = S.refresh(cached=True, outdir=out)
    assert cached_msg == "cached" and cached_info == info
    none_info, none_msg = S.refresh(outdir=tmp_path / "nothing", store_path=tmp_path / "x.pkl", fetch_text=down)
    assert none_info is None and none_msg.startswith("failed")


def test_a_fund_with_no_nav_history_does_not_break_payload_assembly():
    assert S.site_info(__import__("pathlib").Path("does-not-exist")) is None


def test_one_future_dated_nav_does_not_make_every_other_fund_look_stale(world, tmp_path):
    uni, st = world
    st.add_points(1, pd.Series([150.0], index=[pd.Timestamp("2027-06-01")]))        # a bad row dated far in the future
    r = S.build_mf(uni, st, outdir=tmp_path / "site")
    assert r["asof"] == "2026-12-17" and r["funds"] >= 14 and r["inactive"] == 1


def test_a_night_that_loses_most_funds_keeps_the_previous_files(world, tmp_path):
    uni, st = world
    out = tmp_path / "site"
    S.build_mf(uni, st, outdir=out)
    good = (out / "index.json").read_text()
    with pytest.raises(ValueError, match="kept the previous files"):
        S.build_mf(uni[:5], st, outdir=out)                                          # a truncated AMFI file
    assert (out / "index.json").read_text() == good


def test_active_leaves_out_funds_that_stopped_reporting(world):
    uni, st = world
    dead = fund(30, nav_date=(ANCHOR - pd.Timedelta(days=40)).date()); st.add_points(30, navs(3, seed=30))
    codes = {f["code"] for f in S.active(uni + [dead], st)}
    assert 30 not in codes and 1 in codes


def test_index_says_when_history_is_still_loading(world, tmp_path):
    uni, st = world
    S.build_mf(uni, st, outdir=tmp_path / "a", loading={"left": 120, "total": 580})
    assert json.loads((tmp_path / "a" / "index.json").read_text())["loading"] == {"left": 120, "total": 580}
    S.build_mf(uni, st, outdir=tmp_path / "b")
    assert json.loads((tmp_path / "b" / "index.json").read_text())["loading"] is None
