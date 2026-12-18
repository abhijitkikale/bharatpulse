"""The page must stay installable on Android / iPhone: manifest, icons, service worker, CSP allowances and the workflow copy step."""
import json
from pathlib import Path
from PIL import Image

def png_size(f):
    b = f.read_bytes()
    assert b[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', b[16:24])


ROOT = Path(__file__).resolve().parents[1]
PWA = ROOT / "pipeline" / "assets" / "pwa"


def test_manifest_is_installable():
    m = json.loads((PWA / "manifest.json").read_text(encoding="utf-8"))
    assert m["display"] == "standalone" and m["start_url"] == "./" and m["scope"] == "./"
    sizes = {i["sizes"]: i for i in m["icons"]}
    assert {"192x192", "512x512"} <= set(sizes)
    assert any(i.get("purpose") == "maskable" for i in m["icons"])
    for i in m["icons"]:
        w, h = png_size(PWA / i["src"])
        assert f"{w}x{h}" == i["sizes"]


def test_service_worker_has_fetch_handler():
    sw = (PWA / "sw.js").read_text(encoding="utf-8")
    assert "addEventListener('fetch'" in sw and "fetch(r)" in sw       # network first


def test_template_links_and_csp():
    t = (ROOT / "pipeline" / "template.html").read_text(encoding="utf-8")
    assert 'rel="manifest" href="manifest.json"' in t and 'rel="apple-touch-icon"' in t
    assert "manifest-src 'self'" in t and "worker-src 'self'" in t
    assert "serviceWorker.register('sw.js')" in t
    assert (PWA / "apple-touch-icon.png").exists()


def test_workflow_copies_pwa_files():
    y = (ROOT / ".github" / "workflows" / "refresh.yml").read_text(encoding="utf-8")
    assert "cp pipeline/assets/pwa/* _site/" in y
