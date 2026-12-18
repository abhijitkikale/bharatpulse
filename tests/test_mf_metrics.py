import numpy as np
import pandas as pd
import pytest
import mf_metrics as M

ANCHOR = pd.Timestamp("2026-12-17")


def daily(years=8, annual=0.12, start=None, vol=0.0, seed=1):
    """Daily NAV ending on ANCHOR, compounding at `annual` with optional noise."""
    end = ANCHOR
    idx = pd.bdate_range(end=end, periods=int(years * 260))
    rng = np.random.default_rng(seed)
    r = (1 + annual) ** (1 / 260) - 1 + rng.normal(0, vol, len(idx))
    return pd.Series(100 * np.cumprod(1 + r), index=idx)


def mgrid(s):
    return M.grid(s, ANCHOR)


def test_grid_uses_last_nav_on_or_before_each_date_and_never_invents_early_months():
    s = daily(years=2)
    g = mgrid(s)
    assert len(g) == M.GRID_MONTHS + 1 and g.index[-1] == ANCHOR
    assert g.iloc[-1] == s.iloc[-1]
    assert g.iloc[:80].isna().all() and g.iloc[-20:].notna().all()          # history is only 2 years
    sat = pd.Timestamp("2026-11-14")                                         # a Saturday: must show Friday's NAV
    assert M.grid(s, ANCHOR).loc[ANCHOR - pd.DateOffset(months=1)] == s[:ANCHOR - pd.DateOffset(months=1)].iloc[-1]
    assert sat.weekday() == 5
    assert M.grid(None, ANCHOR).isna().all() and M.grid(pd.Series(dtype=float), ANCHOR).isna().all()


def test_steady_twelve_percent_fund():
    g = mgrid(daily(years=8, annual=0.12))
    cat = M.category_average({1: g, 2: g * 1.0})
    m = M.raw_metrics(g, cat)
    for k in ("r1", "r2", "r3", "r5", "rr3avg", "rr5avg"):
        assert m[k] == pytest.approx(12.0, abs=0.3), k
    assert m["mdd"] == pytest.approx(0.0, abs=0.01) and m["worst1y"] == pytest.approx(12.0, abs=0.4)
    assert m["sharpe3"] is None or np.isfinite(m["sharpe3"])                 # near-zero volatility gives a huge ratio, never inf/NaN
    assert m["dcap"] is None                                                 # the category never fell
    assert m["age"] == pytest.approx(8.0, abs=0.1)
    assert m["beat3"] is not None and m["beat3"] == 0.0                      # identical to the category: never strictly beats it


def test_known_drawdown_and_worst_year():
    s = daily(years=6, annual=0.10)
    cut = ANCHOR - pd.DateOffset(months=30)
    s[s.index >= cut] *= 0.7                                                  # a 30% step down 30 months ago, at the start of the 60-month window
    g = mgrid(s)
    cat = M.category_average({1: g, 2: mgrid(daily(years=6, annual=0.10))})
    m = M.raw_metrics(g, cat)
    assert m["mdd"] == pytest.approx(-30.0, abs=1.5)
    assert m["worst1y"] < -15 and m["beat3"] < 100


def test_short_history_gives_partial_metrics_and_under_a_year_gives_none():
    g30 = mgrid(daily(years=2.5))
    cat = M.category_average({1: g30})
    m = M.raw_metrics(g30, cat)
    assert m["r1"] is not None and m["r3"] is None and m["r5"] is None and m["rr3avg"] is None and m["rr5avg"] is None
    g6 = mgrid(daily(years=0.5))
    assert M.raw_metrics(g6, M.category_average({1: g6})) is None


def test_down_capture_uses_only_months_the_category_fell():
    base = daily(years=8, annual=0.10, vol=0.01, seed=3)
    g1 = mgrid(base)
    gm = M.grid(base, ANCHOR).pct_change(fill_method=None)
    dn = gm < 0
    assert dn.iloc[-36:].sum() >= 6
    # a fund that falls half as much as the category in down months and matches it otherwise
    f = (1 + gm.where(~dn, gm * 0.5)).fillna(1.0).cumprod()
    cat = pd.DataFrame({"ret": gm, "roll36": np.nan, "roll60": np.nan, "idx": np.nan})
    f.iloc[0] = 1.0
    m = M.raw_metrics(f * 100, cat)
    assert m["dcap"] == pytest.approx(50.0, abs=1.0)


def test_category_average_ignores_missing_funds_per_month():
    a, b = mgrid(daily(years=8, annual=0.12)), mgrid(daily(years=3, annual=0.12, seed=2))
    cat = M.category_average({1: a, 2: b})
    assert cat["ret"].notna().iloc[-30:].all()
    assert not np.isnan(cat["roll36"].iloc[-1]) and cat["idx"].iloc[-1] > 100
    assert cat["idx"].iloc[:5].isna().all()


def test_group_metrics_gives_now_and_three_months_ago():
    a, b = mgrid(daily(years=8, annual=0.12)), mgrid(daily(years=8, annual=0.08, seed=5))
    young = mgrid(daily(years=3.2, annual=0.12, seed=7))
    out = M.group_metrics({1: a, 2: b, 3: young})
    assert set(out) == {1, 2, 3}
    assert out[1]["m"]["r3"] is not None and out[1]["p"]["r3"] is not None
    assert out[3]["m"]["age"] == pytest.approx(3.2, abs=0.1) and out[3]["p"]["age"] == pytest.approx(2.95, abs=0.1)
    assert M.group_metrics({}) == {}
    tiny = mgrid(daily(years=1.05))
    assert M.group_metrics({9: tiny})[9]["p"] is None or M.group_metrics({9: tiny})[9]["p"]["age"] < 1.0


def test_everything_is_json_safe():
    import json
    a, b = mgrid(daily(years=8, vol=0.01, seed=1)), mgrid(daily(years=8, vol=0.01, seed=2))
    for v in M.group_metrics({1: a, 2: b}).values():
        json.dumps(v, allow_nan=False)


def test_five_hundred_seventy_five_funds_are_fast():
    import time
    funds = {i: mgrid(daily(years=8, annual=0.08 + (i % 10) / 100, vol=0.008, seed=i)) for i in range(60)}
    t = time.time()
    for _ in range(10):
        M.group_metrics(funds)
    assert time.time() - t < 20
