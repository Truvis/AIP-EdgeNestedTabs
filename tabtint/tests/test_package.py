"""The artifact itself: build the zip exactly as shipped, load it unmodified, self-test it."""
import json
import subprocess
import sys
import zipfile

from playwright.sync_api import sync_playwright

from conftest import ROOT, SRC, browser_report, launch
from test_review import run_selftest


def build():
    subprocess.run([sys.executable, str(ROOT / "scripts" / "package.py")], check=True, capture_output=True)
    version = json.loads((SRC / "manifest.json").read_text())["version"]
    return ROOT / "dist" / f"tabtint-{version}.zip"


def test_zip_layout_is_what_both_stores_expect():
    with zipfile.ZipFile(build()) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read("manifest.json"))
    assert "manifest.json" in names                       # at the root, not inside a folder
    assert not any(n.startswith(("tests/", "scripts/", "keys/", "dist/")) or n.endswith(".pem") for n in names)
    assert "old-keeper.js" not in names                   # test-only fixture
    assert "update_url" not in manifest and "key" not in manifest
    for path in [manifest["background"]["service_worker"], manifest["action"]["default_popup"],
                 manifest["side_panel"]["default_path"], *manifest["icons"].values(),
                 "keeper.js", "selftest.html", "selftest.js", "selftest-tab.html"]:
        assert path in names, path


def test_packaged_zip_loads_unmodified_and_passes_its_self_test(server, tmp_path):
    out = tmp_path / "unpacked"
    with zipfile.ZipFile(build()) as z:
        z.extractall(out)
    with sync_playwright() as pw:
        ctx, sw, ext_id = launch(pw, out, tmp_path)
        try:
            assert sw.evaluate("() => typeof globalThis.__tabtintTest") == "undefined"   # really the shipping worker
            page, rows = run_selftest(ctx, ext_id)
            assert [r for r in rows if r[0] == "fail"] == [], rows
            report = browser_report(ctx, ext_id)
            assert report["runtimeErrors"] == [] and report["installWarnings"] == [] and report["manifestErrors"] == []
        finally:
            ctx.close()
