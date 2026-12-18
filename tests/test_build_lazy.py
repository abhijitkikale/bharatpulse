"""The cloud build moves the heavy blocks into side files; the page must get exactly the same data back."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import build  # noqa: E402

TEMPLATE = Path(__file__).resolve().parents[1] / "pipeline" / "template.html"


def _payload():
    return {"stocks": [{"s": "AAA", "p": 10.5, "ser": [1, None, 3], "s50": [1, 2, 3], "s200": [None, None, 3]},
                       {"s": "BBB", "p": 20.0, "ser": [4, 5, 6], "s50": [4, 5, 6], "s200": [4, 5, 6]}],
            "rrg": {"dates": ["2026-01-02"], "tail": 5}, "asof": "17 Dec 2026"}


def test_split_lazy_round_trips_every_value(tmp_path):
    full = _payload()
    slim = build.split_lazy(full, tmp_path)
    assert all(k not in s for s in slim["stocks"] for k in build.PX_KEYS)          # the page's first download no longer carries the lines
    assert slim["stocks"][0]["p"] == 10.5 and slim["asof"] == "17 Dec 2026"       # everything else untouched
    px = json.loads((tmp_path / "stockpx.json").read_text())
    for s in full["stocks"]:
        assert px[s["s"]] == [s["ser"], s["s50"], s["s200"]]                       # same order the page reads them in (ser, s50, s200)
    assert json.loads((tmp_path / "rrg.json").read_text()) == full["rrg"]
    assert slim["rrg"] is False and slim["lazy"] == {"px": "d/stockpx.json", "rrg": "d/rrg.json"}
    assert "ser" in full["stocks"][0]                                              # the caller's payload is not modified (dashboard.json still gets it all)


def test_a_build_without_the_rotation_graph_says_so(tmp_path):
    p = _payload(); p["rrg"] = None
    slim = build.split_lazy(p, tmp_path)
    assert slim["rrg"] is None and slim["lazy"]["rrg"] is None


def test_local_build_keeps_everything_inline_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False); monkeypatch.delenv("BP_LAZY", raising=False)
    # render() would need the whole payload; the decision rule is what matters here
    src = Path(build.__file__).read_text(encoding="utf-8")
    assert 'os.environ.get("GITHUB_ACTIONS") == "true"' in src and "if lazy is None" in src


def test_page_reads_lazy_blocks_in_the_same_order_the_build_writes_them():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "s.ser=e[0];s.s50=e[1];s.s200=e[2]" in t                                 # matches PX_KEYS order
    assert "lazyPending('px')" in t and "lazyPending('rrg')" in t and "hasRRG" in t
    assert "connect-src 'self'" in t                                                # the side files are same-site fetches


def test_chart_library_is_the_slim_build_and_covers_every_trace_type_we_draw():
    slim = Path(build.__file__).parent / "assets" / "plotly-cartesian.min.js"
    head = slim.read_text(encoding="utf-8")[:300]
    assert "cartesian" in head and slim.stat().st_size < 2_000_000
    import re
    used = set(re.findall(r"type:'(scatter|bar|candlestick|heatmap|pie|scatter3d|surface|scattergl|histogram|box|sunburst|treemap)'", TEMPLATE.read_text(encoding="utf-8")))
    assert used <= {"scatter", "bar", "candlestick"}, used                          # a new trace type must be checked against the slim build
