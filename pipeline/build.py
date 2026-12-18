"""Render dashboard.html: inline Plotly + embedded JSON payload into template.html."""
import json
import os
from pathlib import Path
import plotly
from config import ROOT, DATA

LAZY_DIR = DATA / "site_data"        # the website serves this folder as /d/ (see the Stage site step of refresh.yml)
PX_KEYS = ("ser", "s50", "s200")      # per-stock price lines: only the stock pop-up draws them


def split_lazy(payload, lazy_dir=LAZY_DIR):
    """Move the two heavy blocks (per-stock price lines, the rotation graph) into their own files and return a slimmer payload.
    The page fetches them in the background after it has drawn (or when a tab needs them), so the first download is a fraction of the size."""
    lazy_dir.mkdir(parents=True, exist_ok=True)
    dump = lambda o: json.dumps(o, separators=(",", ":"), allow_nan=False)
    px = {s["s"]: [s.get(k) for k in PX_KEYS] for s in payload["stocks"]}
    (lazy_dir / "stockpx.json").write_text(dump(px), encoding="utf-8")
    (lazy_dir / "rrg.json").write_text(dump(payload.get("rrg")), encoding="utf-8")
    slim = dict(payload)
    slim["stocks"] = [{k: v for k, v in s.items() if k not in PX_KEYS} for s in payload["stocks"]]
    slim["rrg"] = None if payload.get("rrg") is None else False   # False = "exists, not loaded yet"; None = this build has no rotation graph
    slim["lazy"] = {"px": "d/stockpx.json", "rrg": "d/rrg.json" if payload.get("rrg") is not None else None}
    return slim


def render(payload, out=ROOT / "dashboard.html", lazy=None):
    """lazy=None: on in the cloud build (GitHub Actions), off on the owner's PC so a double-clicked dashboard.html keeps working without a web server."""
    if lazy is None:
        lazy = os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("BP_LAZY") == "1"
    if lazy:
        payload = split_lazy(payload)
    tpl = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    slim_js = ROOT / "pipeline" / "assets" / "plotly-cartesian.min.js"   # charts-only build of the same plotly.js version (bar, line, candlestick: all we draw)
    plotly_js = (slim_js if slim_js.exists() else Path(plotly.__file__).parent / "package_data" / "plotly.min.js").read_text(encoding="utf-8")
    # JSON is embedded in a <script>: neutralise "<" (</script>, <!--) and the JS line separators.
    data = (json.dumps(payload, separators=(",", ":"), allow_nan=False)
            .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    html = tpl.replace("/*__PLOTLY__*/", plotly_js.replace("</script", "<\\/script")).replace("/*__DATA__*/null", data)
    import base64
    uri = lambda f: "data:image/png;base64," + base64.b64encode((ROOT / "pipeline" / "assets" / f).read_bytes()).decode()
    html = html.replace("/*__LOGO__*/", uri("logo.png")).replace("/*__FAVICON__*/", uri("favicon.png"))
    font = "data:font/woff2;base64," + base64.b64encode((ROOT / "pipeline" / "assets" / "fonts" / "bricolage-grotesque-latin.woff2").read_bytes()).decode()
    html = html.replace("/*__FONT_BRICOLAGE__*/", font)
    out.write_text(html, encoding="utf-8")
    return out
