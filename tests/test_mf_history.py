import io
import json
from datetime import date
import pandas as pd
import pytest
import mf_history as H


def _s(n, start="2016-01-31", base=100.0):
    idx = pd.date_range(start, periods=n, freq="MS")
    return pd.Series([base + i for i in range(n)], index=idx, dtype=float)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_store_saves_and_reloads_and_a_damaged_file_counts_as_empty(tmp_path):
    p = tmp_path / "mf" / "nav.pkl"
    st = H.NavStore(p).load()
    st.add_points(1, _s(24))
    st.save()
    again = H.NavStore(p).load()
    assert again.codes() == {1} and len(again.series(1)) == 24
    p.write_bytes(b"not a pickle")
    assert H.NavStore(p).load().codes() == set()


def test_update_from_daily_adds_only_new_dates_and_ignores_bad_rows(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")
    st.add_points(1, _s(3))
    rows = [{"code": 1, "nav": 120.0, "nav_date": date(2026, 12, 17)},
            {"code": 1, "nav": 121.0, "nav_date": date(2026, 12, 17)},      # same date again: ignored
            {"code": 2, "nav": 10.0, "nav_date": date(2026, 12, 17)},
            {"code": 3, "nav": None, "nav_date": date(2026, 12, 17)},
            {"code": 4, "nav": 5.0, "nav_date": None}]
    assert st.update_from_daily(rows) == 2
    assert st.series(1).iloc[-1] == 120.0 and st.codes() == {1, 2}
    assert st.update_from_daily(rows) == 0


def test_months_of_history():
    st = H.NavStore("x")
    st.add_points(1, _s(61))
    assert st.months_of_history(1) == 60 and st.months_of_history(99) == 0


def test_backfill_skips_complete_funds_counts_failures_and_resumes(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")
    st.add_points(1, _s(70))                                              # already complete
    calls = []

    def fetcher(c):
        calls.append(c)
        if c == 3:
            raise RuntimeError("rate limited")
        return _s(66)
    ck = Clock()
    r = H.backfill(st, [1, 2, 3, 4], fetcher=fetcher, clock=ck, sleep=ck.sleep)
    assert r == {"loaded": 2, "skipped": 1, "failed": 1, "left": 0} and calls == [2, 3, 4]
    assert H.NavStore(tmp_path / "n.pkl").load().codes() == {1, 2, 4}      # saved to disk
    calls.clear()
    r2 = H.backfill(st, [1, 2, 3, 4], fetcher=lambda c: calls.append(c) or _s(66), clock=ck, sleep=ck.sleep)
    assert calls == [3] and r2["loaded"] == 1 and r2["skipped"] == 3        # resume: only the failed one is retried


def test_backfill_stops_at_the_time_budget_and_keeps_what_it_loaded(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")
    ck = Clock()
    r = H.backfill(st, list(range(1, 11)), fetcher=lambda c: _s(66), max_seconds=3, pause=1.0, clock=ck, sleep=ck.sleep)
    assert r["loaded"] == 4 and r["left"] == 6
    assert len(H.NavStore(tmp_path / "n.pkl").load().codes()) == 4


def test_backfill_saves_even_if_the_fetcher_raises_something_unexpected(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")

    def fetcher(c):
        if c == 2:
            raise KeyboardInterrupt
        return _s(66)
    ck = Clock()
    with pytest.raises(KeyboardInterrupt):
        H.backfill(st, [1, 2, 3], fetcher=fetcher, clock=ck, sleep=ck.sleep)
    assert H.NavStore(tmp_path / "n.pkl").load().codes() == {1}


class _Resp(io.BytesIO):
    pass


def _opener(body):
    return lambda req, timeout=30: _Resp(json.dumps(body).encode())


def test_fetch_parses_both_date_styles_text_navs_and_drops_junk():
    body = {"meta": {}, "status": "SUCCESS", "data": [
        {"date": "17-12-2026", "nav": "123.456"}, {"date": "16-12-2026", "nav": "122.0"},
        {"date": "2026-12-15", "nav": "121.0"}, {"date": "14-12-2026", "nav": "N.A."},
        {"date": "13-12-2026", "nav": "0"}, {"date": "garbage", "nav": "5"}, {"date": "01-01-2010", "nav": "50"}]}
    s = H.fetch_scheme_history(1, start="2015-12-01", opener=_opener(body))
    assert list(s.values) == [121.0, 122.0, 123.456] and s.index.is_monotonic_increasing


def test_fetch_rejects_an_unexpected_shape():
    with pytest.raises(ValueError, match="unexpected mfapi shape"):
        H.fetch_scheme_history(1, opener=_opener({"status": "ERROR"}))
    with pytest.raises(ValueError):
        H.fetch_scheme_history(1, opener=_opener([1, 2]))


def test_a_young_fund_that_was_fully_loaded_is_not_fetched_again(tmp_path):
    st = H.NavStore(tmp_path / "n.pkl")
    calls = []
    ck = Clock()
    H.backfill(st, [1], fetcher=lambda c: calls.append(c) or _s(8), clock=ck, sleep=ck.sleep)     # only 8 months exist: below the 60-month target
    again = H.NavStore(tmp_path / "n.pkl").load()
    H.backfill(again, [1], fetcher=lambda c: calls.append(c) or _s(8), clock=ck, sleep=ck.sleep)
    assert calls == [1]


def test_backfill_does_not_rewrite_the_file_on_every_failure(tmp_path, monkeypatch):
    st = H.NavStore(tmp_path / "n.pkl")
    saves = []
    monkeypatch.setattr(st, "save", lambda: saves.append(1))
    ck = Clock()

    def fetcher(c):
        if c > 25:
            raise RuntimeError("down")
        return _s(66)
    H.backfill(st, list(range(1, 41)), fetcher=fetcher, clock=ck, sleep=ck.sleep)
    assert len(saves) == 2                       # one after 25 loaded, one at the end; the 15 failures after that cause no extra writes
