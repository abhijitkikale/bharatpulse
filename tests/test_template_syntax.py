"""The page is one big script. A stray line left behind by an edit breaks every tab at once, and nothing else in the suite parses the whole thing."""
import pathlib, re, shutil, subprocess, tempfile
import pytest

TEMPLATE = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "template.html"


def _scripts():
    html = TEMPLATE.read_text(encoding="utf-8")
    return [m.group(1) for m in re.finditer(r"<script>(.*?)</script>", html, re.S)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_every_script_in_the_template_parses():
    scripts = _scripts()
    assert scripts, "no <script> block found"
    for i, body in enumerate(scripts):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / f"s{i}.js"
            f.write_text(body.replace("/*__DATA__*/null", "null"), encoding="utf-8")
            r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            assert r.returncode == 0, f"script {i} does not parse:\n{r.stderr[:800]}"


def test_removed_3d_surface_leaves_no_loose_references():
    t = TEMPLATE.read_text(encoding="utf-8")
    for dead in ("s3-load", "s3-plot", "renderSurface3D", "OS.s3", "scatter3d", "type:'surface'"):
        assert dead not in t, f"{dead} is still in the template"
