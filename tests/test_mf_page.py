"""The page scores funds in JavaScript (so the user can change weights); mf_scoring.py is its tested twin. Same inputs must give the same answers."""
import json
import pathlib
import random
import re
import shutil
import subprocess
import pytest
import mf_scoring as S

TEMPLATE = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "template.html"
NODE = shutil.which("node")
KEYS = ["r1", "r2", "rr3avg", "rr5avg", "beat3", "mdd", "worst1y", "dcap", "sharpe3", "sortino3"]


def pure_js():
    t = TEMPLATE.read_text(encoding="utf-8")
    a, b = t.index("/*MF-PURE-BEGIN*/"), t.index("/*MF-PURE-END*/")
    return t[a:b]


def metrics(rng, tie=False, miss=0.15):
    m = {"age": round(rng.choice([1.5, 2.5, 3.2, 4.0, 6.0, 9.0]), 1)}
    for k in KEYS:
        m[k] = None if rng.random() < miss else (round(rng.choice([5.0, 10.0, 15.0]), 1) if tie else round(rng.uniform(-30, 40), 2))
    return m


def cases():
    rng = random.Random(7)
    out = []
    for n, tie in [(12, False), (30, False), (9, True), (7, False), (15, False), (10, True)]:
        now = {f"f{i}": (None if rng.random() < 0.05 else metrics(rng, tie)) for i in range(n)}
        prev = {k: (None if v is None or rng.random() < 0.2 else {**metrics(rng, tie), "age": max(0.5, v["age"] - 0.25)}) for k, v in now.items()}
        for w in (S.DEFAULT_WEIGHTS, {"cons": 0, "down": 0, "risk": 0, "rec": 100}, {"cons": 0, "down": 0, "risk": 0, "rec": 0}, {"cons": 10, "down": 90, "risk": 0, "rec": 0}):
            for age in (3, 5, 20):
                out.append({"now": now, "prev": prev, "w": w, "minAge": age, "minPeers": 8})
    return out


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_browser_scorer_gives_the_same_answers_as_the_python_scorer(tmp_path):
    cs = cases()
    (tmp_path / "cases.json").write_text(json.dumps(cs))
    (tmp_path / "run.js").write_text(pure_js() + "\nconst fs=require('fs');const cs=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));"
                                     "console.log(JSON.stringify(cs.map(c=>mfRank(c.now,c.prev,c.w,c.minAge,c.minPeers))));")
    r = subprocess.run([NODE, str(tmp_path / "run.js"), str(tmp_path / "cases.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:600]
    js = json.loads(r.stdout)
    ranked_total = 0
    for c, got in zip(cs, js):
        want = S.rank_table(c["now"], c["prev"], c["w"], c["minAge"], c["minPeers"])
        assert set(got) == set(want)
        for k, w in want.items():
            g = got[k]
            assert g["ranked"] == w["ranked"] and g["q"] == w["q"] and g["band"] == w["band"] and g["partial"] == w["partial"] and g["isnew"] == w["new"], (k, g, w)
            assert g["delta"] == pytest.approx(w["delta"], abs=1e-9)
            if w["ranked"]:
                ranked_total += 1
                assert g["score"] == pytest.approx(w["score"], abs=1e-9) and g["pct"] == pytest.approx(w["pct"], abs=1e-9)
    assert ranked_total > 100                                                      # the comparison really covered ranked funds


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_presets_return_exactly_the_funds_that_meet_their_rule(tmp_path):
    rng = random.Random(11)
    now = {f"f{i}": metrics(rng, miss=0.0) | {"age": 6.0} for i in range(40)}
    prev = {k: {**v, "r1": v["r1"] + rng.uniform(-20, 20), "rr3avg": v["rr3avg"] + rng.uniform(-8, 8)} for k, v in now.items()}
    (tmp_path / "in.json").write_text(json.dumps({"now": now, "prev": prev}))
    (tmp_path / "run.js").write_text(pure_js() + "\nconst fs=require('fs');const d=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));"
                                     f"const rk=mfRank(d.now,d.prev,{json.dumps(S.DEFAULT_WEIGHTS)},3,8);const out={{}};"
                                     "for(const p in MF_PRESETS)out[p]=Object.keys(rk).filter(k=>rk[k].ranked&&MF_PRESETS[p].f(rk[k],d.now[k])).sort();"
                                     "console.log(JSON.stringify(out));")
    r = subprocess.run([NODE, str(tmp_path / "run.js"), str(tmp_path / "in.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:600]
    got = json.loads(r.stdout)
    t = S.rank_table(now, prev)
    want = {
        "compounders": sorted(k for k, v in t.items() if v["ranked"] and v["subs"]["cons"] is not None and v["subs"]["cons"] >= 75 and now[k]["beat3"] >= 70),
        "lowdown": sorted(k for k, v in t.items() if v["ranked"] and v["subs"]["down"] is not None and v["subs"]["down"] >= 75),
        "rising": sorted(k for k, v in t.items() if v["ranked"] and not v["new"] and v["delta"] >= 15),
        "strongweak": sorted(k for k, v in t.items() if v["ranked"] and v["subs"]["cons"] >= 70 and v["subs"]["rec"] <= 35)}
    assert got == want
    assert sum(len(v) for v in want.values()) > 0                                  # the fixture produces at least some matches


def test_template_wires_the_tab_and_hides_it_without_data():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="nav-mf" hidden' in t and "if(D.mf)$('#nav-mf').hidden=false" in t        # the tab button appears only when the build has fund data
    assert "mf:renderMF" in t and 'id="tab-mf"' in t and "fetch('mf/index.json')" in t
    assert "Mutual fund data is not part of this build" in t
    for words in ("not a recommendation", "Past returns do not predict future returns", "surviving funds only"):
        assert words in t
    assert not re.search(r"morningstar|valueresearch|advisorkhoj", t, re.I)


def test_fund_page_handles_missing_history_and_new_funds_in_the_source():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "History not available right now" in t and "no rank 3 months ago" in t and "Not ranked:" in t


def test_security_policy_lets_the_page_load_its_own_fund_files():
    t = TEMPLATE.read_text(encoding="utf-8")
    csp = re.search(r'Content-Security-Policy" content="([^"]*)"', t).group(1)
    assert "connect-src 'self' https://raw.githubusercontent.com" in csp and "default-src 'none'" in csp   # fetch of mf/*.json allowed, nothing else widened


def test_weight_inputs_are_scoped_to_the_mutual_funds_tab():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "querySelectorAll('[data-w]')" not in t                                   # the Momentum tab also uses data-w (one box per period)
    assert t.count("querySelectorAll('#mf-body [data-w]')") == 2
    assert "History is still being loaded" in t


def test_groups_can_be_hidden_and_the_choice_is_kept_on_the_device():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "bp_mf_hidden" in t and 'id="mf-hidesmall"' in t and 'id="mf-showall"' in t and "Every group is hidden" in t
    assert "if(MF.hidden.has(f.g))return;" in t                                   # hidden groups are left out of the scanners too


def test_every_scanner_and_score_part_has_a_popout_whose_numbers_match_the_rules():
    t = TEMPLATE.read_text(encoding="utf-8")
    for k in ("mfcons", "mfdown", "mfrisk", "mfrec", "mfp_compounders", "mfp_lowdown", "mfp_rising", "mfp_strongweak"):
        assert f"{k}:{{t:" in t, k
    assert 'data-info="mfp_${k}"' in t and "hinfo={cons:'mfcons'" in t
    assert "if(e.target.closest('.info'))return;" in t                                # clicking ⓘ in a column header must not re-sort the table
    for rule in ("Consistency score is 75 or more", "at least 70% of 3-year windows", "Downside protection score is 75 or more",
                 "went up by 15 points or more over the last 3 months", "Consistency score is 70 or more", "Recency score is 35 or less", "counts as 50"):
        assert rule in t, rule
    # the numbers in the pop-outs are the numbers the scanners use
    assert "cons>=75&&m.beat3!=null&&m.beat3>=70" in t and "r.subs.down>=75" in t and "r.delta>=15" in t and "r.subs.cons>=70&&r.subs.rec!=null&&r.subs.rec<=35" in t


def test_tab_order_and_names():
    t = TEMPLATE.read_text(encoding="utf-8")
    nav = re.search(r'<nav id="nav"[^>]*>(.*?)</nav>', t, re.S).group(1)
    labels = re.findall(r"<span>([^<]+)</span></button>", nav)
    assert labels == ["Overview", "Sectors", "Market Activity", "Stock Scanners", "Mutual Funds", "Risk Monitor", "Options"]
