import pathlib
import pytest
import mf_universe as U

TEXT = (pathlib.Path(__file__).parent / "fixtures" / "navall_sample.txt").read_text(encoding="utf-8")


def _row(cat, name, plan="Direct Plan", option="Growth"):
    return {"code": 1, "name": name, "plan": plan, "option": option, "nav": 1.0, "date": None, "cat_raw": cat, "amc": "X"}


def test_parse_reads_eight_columns_and_skips_headings():
    rows = U.parse_navall(TEXT)
    codes = {r["code"] for r in rows}
    assert 100001 in codes and 100005 in codes and len(rows) == len(codes)
    r = next(x for x in rows if x["code"] == 100001)
    assert r["plan"] == "Direct Plan" and r["option"] == "Growth" and r["nav"] == 609.66 and r["amc"] == "Aditya Birla Sun Life Mutual Fund"
    assert r["cat_raw"].startswith("Open Ended Schemes(Equity Scheme - Large Cap")
    old = next(x for x in rows if x["code"] == 100005)
    assert old["plan"] == "" and old["option"] == ""                    # older rows leave Plan/Option blank
    assert next(x for x in rows if x["code"] == 100095)["date"] is None  # "N.A." date does not break the parse


def test_classify_keeps_direct_growth_and_drops_the_rest():
    u = {f["code"]: f for f in U.build_universe(TEXT)}
    assert 100001 in u and 100005 in u                      # direct growth, also when Direct/Growth is only in the name
    for gone in (100002, 100003, 100004):                   # IDCW, Regular, Bonus
        assert gone not in u
    for gone in (100051, 100052):                           # index-named, segregated portfolio
        assert gone not in u
    for gone in (100070, 100080, 100090):                   # debt, hybrid, closed-ended
        assert gone not in u


def test_old_and_new_heading_spellings_give_the_same_key():
    new = U.classify(_row("Open Ended Schemes(Equity Scheme - Large Cap Fund)", "A Large Cap Fund - Direct - Growth"))
    old = U.classify(_row("Open Ended Schemes(Equity Schemes - Large Cap Fund)", "A Large Cap Fund - Direct - Growth"))
    spaced = U.classify(_row("Open Ended Schemes ( Equity Scheme - Large Cap Fund)", "A Large Cap Fund - Direct - Growth"))
    assert new["key"] == old["key"] == spaced["key"] == "large"
    assert U.classify(_row("Open Ended Schemes(Equity Scheme - Large & Mid Cap Fund)", "B Fund Direct Growth"))["key"] == "largemid"


def test_dividend_yield_funds_are_kept_but_dividend_options_are_not():
    u = {f["code"]: f for f in U.build_universe(TEXT)}
    assert 100021 in u and u[100021]["name"].startswith("HDFC Dividend Yield")
    assert U.classify(_row("Open Ended Schemes(Equity Scheme - Large Cap Fund)", "X Fund - Direct - Dividend Payout")) is None
    assert U.classify(_row("Open Ended Schemes(Equity Scheme - Large Cap Fund)", "X Fund - Direct", option="IDCW")) is None


def test_value_and_contra_are_one_group():
    u = {f["code"]: f for f in U.build_universe(TEXT)}
    assert u[100020]["key"] == "valuecontra" and u[100030]["key"] == "valuecontra"
    assert u[100030]["label"] == "Value & Contra"


def test_theme_names_route_to_sub_groups():
    assert U.theme_sub("quant Healthcare Fund") == "Pharma & Healthcare"       # a theme keyword beats "quant"
    assert U.theme_sub("quant BFSI Fund") == "Banking & Financial"
    assert U.theme_sub("quant Teck Fund") == "IT & Technology"
    assert U.theme_sub("quant PSU Fund") == "PSU"
    assert U.theme_sub("quant Quantamental Fund") == "Quant & Strategy"
    assert U.theme_sub("ICICI Prudential Quant Fund") == "Quant & Strategy"
    assert U.theme_sub("Some Brand Fund") == "Other thematic"


def test_small_theme_groups_merge_into_other_thematic():
    big = [f for f in U.build_universe(TEXT, min_peers=1) if f["key"] == "thematic"]
    assert {f["sub"] for f in big} >= {"Pharma & Healthcare", "Quant & Strategy", "PSU"}
    small = [f for f in U.build_universe(TEXT, min_peers=8) if f["key"] == "thematic"]
    assert {f["sub"] for f in small} == {"Other thematic"}                      # no sub-group in the sample reaches 8
    subs = [(f["sub"]) for f in U.build_universe(TEXT, min_peers=2) if f["key"] == "thematic"]
    assert "Quant & Strategy" in subs and "Pharma & Healthcare" not in subs and subs.count("Other thematic") >= 1


def test_one_row_per_fund_even_if_listed_twice():
    doubled = TEXT + "\n" + TEXT
    assert len(U.build_universe(doubled)) == len(U.build_universe(TEXT))


def test_fetch_gives_a_plain_error_when_amfi_is_down(monkeypatch):
    def boom(*a, **k):
        raise OSError("timed out")
    monkeypatch.setattr(U.urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError, match="not reachable"):
        U.fetch_navall()


def test_the_fund_house_name_does_not_decide_the_theme():
    assert U.theme_sub("Bank of India Flexi Cap Fund", "Bank of India Mutual Fund") == "Other thematic"
    assert U.theme_sub("Bank of India Manufacturing & Infra Fund", "Bank of India Mutual Fund") == "Infrastructure"
    assert U.theme_sub("Bank of India Banking & Financial Services Fund", "Bank of India Mutual Fund") == "Banking & Financial"
    assert U.theme_sub("ICICI Prudential Quant Fund", "ICICI Prudential Mutual Fund") == "Quant & Strategy"
    assert U.theme_sub("quant Quantamental Fund", "quant Mutual Fund") == "Quant & Strategy"
    assert U.theme_sub("quant Healthcare Fund", "quant Mutual Fund") == "Pharma & Healthcare"
