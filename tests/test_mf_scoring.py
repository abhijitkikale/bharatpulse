import pytest
import mf_scoring as S


def met(i, **kw):
    """A complete metrics dict whose numbers all rise with i (so fund i beats fund i-1 on every measure)."""
    base = {"age": 6.0, "r1": i, "r2": i, "r3": i, "r5": i, "rr3avg": i, "rr5avg": i, "beat3": float(i), "mdd": -50.0 + i,
            "worst1y": -50.0 + i, "dcap": 150.0 - i, "sharpe3": i / 10, "sortino3": i / 10}
    base.update(kw)
    return base


def group(n, **kw):
    return {i: met(i, **kw) for i in range(1, n + 1)}


@pytest.mark.parametrize("q,d,exp", [(4, -10, "Out-of-form"), (4, -5, "Out-of-form"), (1, 0, "In-form"), (1, -5, "In-form"),
                                      (1, -10, "On-track"), (1, -30, "Off-track"), (2, 0, "On-track"), (2, -24, "On-track"),
                                      (2, -25, "Off-track"), (3, 40, "Off-track"), (4, 5, "Off-track"), (4, 0, "Off-track")])
def test_band_rules(q, d, exp):
    assert S.band(q, d) == exp


def test_pct_scores_ties_and_lone_value_and_missing():
    p = S.pct_scores({"a": 10, "b": 10, "c": 5, "d": None})
    assert p == {"a": pytest.approx(75.0), "b": pytest.approx(75.0), "c": pytest.approx(0.0)}   # a,b share ranks 1-2: average 1.5 of 3
    assert S.pct_scores({"x": 3}) == {"x": 50.0} and S.pct_scores({"x": None}) == {}
    lo = S.pct_scores({"a": 1, "b": 2}, higher_better=False)
    assert lo["a"] == 100.0 and lo["b"] == 0.0
    allsame = S.pct_scores({i: 7.0 for i in range(5)})
    assert set(allsame.values()) == {50.0}


def test_sub_scores_skip_young_funds_and_use_available_numbers():
    g = group(10)
    g[11] = met(11, age=2.0)                                  # too young
    g[12] = None                                              # no metrics at all
    g[5] = met(5, rr5avg=None, r2=None)                       # a missing number inside a part is skipped, the part still exists
    s = S.sub_scores(g, 3)
    assert 11 not in s and 12 not in s and set(s) == set(range(1, 11))
    assert s[5]["cons"] is not None and s[5]["rec"] is not None
    assert s[10]["cons"] == pytest.approx(100.0) and s[1]["down"] == pytest.approx(0.0)         # dcap is lower-better: fund 10 has the least capture
    s2 = S.sub_scores({1: met(1, sortino3=None, sharpe3=None), 2: met(2)}, 3)
    assert s2[1]["risk"] is None


def test_a_missing_part_counts_as_fifty_and_flags_partial():
    subs = {"cons": None, "down": 60.0, "risk": 80.0, "rec": 40.0}
    sc, partial = S.composite(subs, S.DEFAULT_WEIGHTS)
    assert partial and sc == pytest.approx((35 * 50 + 25 * 60 + 25 * 80 + 15 * 40) / 100)
    full, p2 = S.composite({"cons": 50.0, "down": 60.0, "risk": 80.0, "rec": 40.0}, S.DEFAULT_WEIGHTS)
    assert full == pytest.approx(sc) and not p2                     # a real 50 and a missing part score the same
    strong = S.composite({"cons": None, "down": 90.0, "risk": 90.0, "rec": 90.0}, S.DEFAULT_WEIGHTS)[0]
    assert strong < S.composite({"cons": 90.0, "down": 90.0, "risk": 90.0, "rec": 90.0}, S.DEFAULT_WEIGHTS)[0]    # having no track record costs points
    sc, partial = S.composite({"cons": 80.0, "down": 60.0, "risk": 50.0, "rec": 40.0}, {"cons": 100, "down": 0, "risk": 0, "rec": 0})
    assert sc == 80.0 and not partial                         # a zero weight does not make the fund "partial"
    assert S.composite({"cons": None, "down": 60.0, "risk": 50.0, "rec": 40.0}, {"cons": 0, "down": 100, "risk": 0, "rec": 0}) == (60.0, False)   # a missing part with weight 0 is ignored
    assert S.composite(subs, {"cons": 0, "down": 0, "risk": 0, "rec": 0}) == (None, False)    # every weight 0 (Review Focus 3)
    assert S.composite({"cons": None, "down": None, "risk": None, "rec": None}, S.DEFAULT_WEIGHTS) == (None, False)
    assert S.composite({"cons": None, "down": 60.0, "risk": None, "rec": None}, {"cons": 100, "down": 0, "risk": 0, "rec": 0}) == (None, False)   # the only weighted part is missing


def test_a_group_under_eight_funds_is_not_ranked():
    t = S.rank_table(group(7), group(7))
    assert all(not r["ranked"] and r["q"] is None and r["band"] is None for r in t.values())
    t = S.rank_table(group(8), group(8))
    assert all(r["ranked"] for r in t.values())


def test_rank_table_orders_funds_and_assigns_quartiles_and_bands():
    t = S.rank_table(group(12), group(12))
    assert t[12]["pct"] == pytest.approx(100.0) and t[1]["pct"] == pytest.approx(0.0)
    assert t[12]["q"] == 1 and t[1]["q"] == 4
    assert t[12]["band"] == "In-form" and t[1]["band"] == "Off-track"       # bottom but not falling: Off-track
    assert all(r["delta"] == 0 and not r["new"] for r in t.values())


def test_identical_funds_do_not_crash_and_sit_in_the_middle():
    same = {i: met(5) for i in range(10)}
    t = S.rank_table(same, same)
    assert {round(r["pct"], 6) for r in t.values()} == {50.0} and {r["q"] for r in t.values()} == {2}


def test_trend_uses_the_peers_that_existed_then():
    now = group(10)
    prev = group(10)
    prev[10], prev[1] = met(1), met(10)                       # three months ago fund 10 was the worst and fund 1 the best
    t = S.rank_table(now, prev)
    assert t[10]["delta"] == pytest.approx(100.0) and t[10]["band"] == "In-form"
    assert t[1]["delta"] == pytest.approx(-100.0) and t[1]["band"] == "Out-of-form"
    young_then = {k: (dict(v) if k != 10 else met(10, age=2.5)) for k, v in group(10).items()}      # fund 10 was under 3 years old then
    t2 = S.rank_table(now, young_then)
    assert t2[10]["new"] and t2[10]["delta"] == 0.0 and not t2[1]["new"]
    short_then = {k: v for k, v in group(10).items() if k <= 6}                                       # only 6 peers then: no prior ranks at all
    t3 = S.rank_table(now, short_then)
    assert all(r["new"] and r["delta"] == 0.0 for r in t3.values())
    t4 = S.rank_table(now, None)
    assert all(r["new"] for r in t4.values())


def test_all_zero_weights_leave_everyone_unranked_without_error():
    t = S.rank_table(group(10), group(10), weights={"cons": 0, "down": 0, "risk": 0, "rec": 0})
    assert all(not r["ranked"] and r["score"] is None for r in t.values())


def test_one_weight_at_100_and_a_minimum_age_above_every_fund():
    t = S.rank_table(group(10), group(10), weights={"cons": 0, "down": 0, "risk": 0, "rec": 100})
    assert t[10]["q"] == 1
    t = S.rank_table(group(10), group(10), min_age=50)
    assert all(not r["ranked"] for r in t.values())


def test_a_fund_with_no_metrics_is_listed_unranked():
    g = group(9)
    g[99] = None
    t = S.rank_table(g, g)
    assert not t[99]["ranked"] and t[99]["subs"] is None and t[9]["ranked"]
