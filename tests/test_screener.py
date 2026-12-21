import sys, pathlib, json, shutil, subprocess
ROOT = pathlib.Path(__file__).resolve().parent.parent
import pytest

HTML = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
FIELDS = [
    {"id": "r1", "n": "1 year return", "al": ["1Y return"], "k": "n", "g": "Returns", "u": "%"},
    {"id": "r3", "n": "3 year return", "k": "n", "g": "Returns"},
    {"id": "p", "n": "Price", "k": "n"},
    {"id": "d200", "n": "DMA 200", "k": "n"},
    {"id": "ind", "n": "Industry", "k": "t", "vals": ["Healthcare", "Automobile and Auto Components"]},
    {"id": "x", "n": "Index", "k": "t", "vals": ["Nifty 50", "Nifty 500"]},
]
REC = {"r1": 25, "r3": 12, "p": 110, "d200": 100, "ind": "Automobile and Auto Components", "x": ["Nifty 500"]}


def _js(body):
    src = HTML.split("/*SCR-BEGIN*/")[1].split("/*SCR-END*/")[0]
    script = src + "\nconst F=" + json.dumps(FIELDS) + ",R=" + json.dumps(REC) + ";const N=scrNames(F);const g=f=>R[f.id];" + body
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _ev(q):
    return _js("let r;try{const a=scrParse(%s,N);r=a?scrEval(a,g):null}catch(e){r='ERR '+e.msg}console.log(JSON.stringify(r))" % json.dumps(q))


@pytest.mark.parametrize("q,want", [
    ("1 year return > 20% AND 3 year return > 10%", True),
    ("1 year return > 30", False),
    ("1Y return > 20 or price < 5", True),
    ("Price > DMA 200", True),
    ("Price > DMA 200 * 1.2", False),
    ("Industry = Automobile and Auto Components AND Index = Nifty 500", True),
    ("Index = Nifty 50", False),
    ("Index != Nifty 50", True),
    ("(price < 5 OR 1 year return >= 25) and price above 100", True),
    ("Industry = \"Healthcare\" OR 3 year return > 5", True),
    ("", None),
])
def test_queries_evaluate(q, want):
    assert _ev(q) == want


@pytest.mark.parametrize("q", ["bogus > 3", "1 year return >", "1 year return > 20 AND", "Industry > 3", "(1 year return > 3"])
def test_bad_queries_report_an_error(q):
    assert str(_ev(q)).startswith("ERR")


def test_missing_values_never_pass():
    out = _js("const a=scrParse('1 year return > -1000',N);console.log(JSON.stringify([scrEval(a,f=>null),scrEval(scrParse('Industry != Healthcare',N),f=>null)]))")
    assert out == [False, True]


def test_used_fields_listed_once():
    out = _js("console.log(JSON.stringify(scrUsed(scrParse('Price > DMA 200 AND price < DMA 200 * 2 OR 1 year return > 3',N),[]).map(f=>f.id)))")
    assert out == ["p", "d200", "r1"]


@pytest.mark.parametrize("q,first,labels", [
    ("1 y", 0, ["1 year return"]),
    ("1 year return ", 14, [">", "<", ">=", "<=", "="]),
    ("Industry = he", 11, ["Healthcare"]),
    ("1 year return > 20 ", 19, ["AND", "OR"]),
    ("1 year return > 20 AND pr", 23, ["Price"]),
])
def test_suggestions(q, first, labels):
    out = _js("const r=scrSuggest(%s,%d,F,N);console.log(JSON.stringify({f:r.from,i:r.items.map(x=>x.label)}))" % (json.dumps(q), len(q)))
    assert out["f"] == first and out["i"] == labels


def test_page_is_wired_to_the_scanners():
    assert 'id="tab-screener"' in HTML and "screener:renderScreener" in HTML and 'id="sc-custom"' in HTML
    assert "t==='screener'" in HTML and "function perVis()" in HTML
