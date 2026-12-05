"""Shared fixtures: local HTTP server + Chromium with the extension loaded."""
import functools
import http.server
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
SITE = Path(__file__).resolve().parent / "site"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
BUILD = ROOT / "build" / "test"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
PORT = 8765


# Test builds only: a handle on the worker's internals, and the keeper that 1.1.0
# shipped (to test taking over from an older version left in a page). Neither is
# in src/, so neither ships.
TEST_HOOK = """
globalThis.__tabtintTest = { apply, clear, getRules, setRules, getTabState, hostMatches, cats, sweep, reapply, saveRule,
  // Throws from the extension's own code, to prove the error log below sees such things.
  canary() { setTimeout(() => { throw new Error("canary-uncaught"); }, 0); Promise.reject(new Error("canary-rejection")); },
};
"""


def make_build(name, granted):
    out = BUILD / name
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SRC, out)
    with (out / "background.js").open("a") as f:
        f.write(TEST_HOOK)
    shutil.copy(FIXTURES / "keeper-1.1.0.js", out / "old-keeper.js")
    if granted:
        m = json.loads((out / "manifest.json").read_text())
        m["host_permissions"] = ["*://*/*"]
        m["permissions"].append("tabs")  # == user clicked Allow in the sidebar banner
        (out / "manifest.json").write_text(json.dumps(m, indent=2))
    return out


class Handler(http.server.SimpleHTTPRequestHandler):
    """Static files from tests/site, plus two deliberately slow pages."""

    hits = []           # every path requested, for tests that assert a URL was never fetched

    def log_message(self, *a):
        pass

    def _stream(self, parts):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for delay, chunk in parts:
                time.sleep(delay)
                self.wfile.write(chunk.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def do_GET(self):
        Handler.hits.append(self.path)
        path = self.path.split("?")[0]
        if path == "/slow.html":
            # Title arrives at once; the document then keeps loading for 4 s.
            pad = "<!-- " + "x" * 2048 + " -->"
            return self._stream([
                (0, "<!doctype html><html><head><title>Slow Console</title>"
                    '<link rel="icon" href="/fav.png"></head><body>start' + pad),
                (4, "<p>done</p></body></html>"),
            ])
        if path == "/slowhead.html":
            # The <head> itself is slow: the page's <title> shows up 1.5 s after commit.
            pad = "<!-- " + "x" * 2048 + " -->"
            return self._stream([
                (0, '<!doctype html><html><head><meta charset="utf-8">' + pad),
                (1.5, '<title>Late Title</title><link rel="icon" href="/fav.png"></head><body>late</body></html>'),
            ])
        return super().do_GET()


@pytest.fixture(scope="session")
def server():
    handler = functools.partial(Handler, directory=str(SITE))
    httpd = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield
    httpd.shutdown()


def launch(pw, ext_dir, tmp_path):
    ctx = pw.chromium.launch_persistent_context(
        str(tmp_path / "profile"),
        executable_path=CHROME,
        headless=False,
        args=[
            "--headless=new",
            f"--disable-extensions-except={ext_dir}",
            f"--load-extension={ext_dir}",
            "--no-first-run",
            "--no-sandbox",
        ],
    )
    sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
    ext_id = sw.url.split("/")[2]
    # Developer mode on: the browser then records every uncaught error and unhandled
    # rejection of the extension, which browser_report() reads back after each test.
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("chrome://extensions/")
    page.evaluate(
        """(id) => new Promise((done) =>
             chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode: true}, () =>
               chrome.developerPrivate.updateExtensionConfiguration({extensionId: id, errorCollection: true}, done)))""",
        ext_id)
    page.goto("about:blank")
    return ctx, sw, ext_id


def browser_report(ctx, ext_id):
    """What the browser itself recorded about the extension: manifest warnings and
    every uncaught error or unhandled rejection in the worker, the extension pages
    and the injected script. Read from chrome://extensions' own API."""
    page = ctx.new_page()
    try:
        page.goto("chrome://extensions/")
        return page.evaluate(
            """(id) => new Promise((res) => chrome.developerPrivate.getExtensionInfo(id, (i) => res({
                 installWarnings: i.installWarnings, manifestErrors: i.manifestErrors,
                 runtimeErrors: i.runtimeErrors.map((e) => `${e.message} @ ${e.source}`),
                 commands: i.commands.map((c) => [c.name, c.keybinding, c.isActive]),
                 warnings: i.permissions.simplePermissions.map((p) => p.message) })))""", ext_id)
    finally:
        page.close()


def _session(pw, tmp_path, name, granted, request):
    ctx, sw, ext_id = launch(pw, make_build(name, granted), tmp_path)
    try:
        yield ctx, sw, ext_id
        # Every test doubles as a check that nothing threw unnoticed.
        if request.node.get_closest_marker("expects_errors") is None:
            report = browser_report(ctx, ext_id)
            assert report["runtimeErrors"] == [], report["runtimeErrors"]
            assert report["installWarnings"] == [] and report["manifestErrors"] == [], report
    finally:
        ctx.close()


@pytest.fixture()
def granted(server, tmp_path, request):
    with sync_playwright() as pw:
        yield from _session(pw, tmp_path, "granted", True, request)


@pytest.fixture()
def minimal(server, tmp_path, request):
    with sync_playwright() as pw:
        yield from _session(pw, tmp_path, "minimal", False, request)


