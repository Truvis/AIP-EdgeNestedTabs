#!/usr/bin/env python3
"""Regenerate the README screenshots of TabTint, from the real extension in a real browser.

  python3 scripts/screenshots.py                              # -> dist/screenshots/
  python3 scripts/screenshots.py --out ../docs/screenshots    # replace the README images

What it does
  * Starts a private X display (Xvfb) and a local web server for a handful of demo
    sites on reserved names (*.example.com, *.staging.test; RFC 2606), which the
    browser resolves to that server, so no real site or brand appears.
  * Loads src/ unpacked into a headed Chromium at 2x scale, with site access and the
    optional "tabs" permission pre-granted (the same build the test suite calls
    "granted"): automation cannot click the browser's permission prompt.
  * Opens the popup and the sidebar with their real keyboard shortcuts (xdotool),
    enters every per-tab setting through TabTint's own popup code, runs the in-browser
    self-test, and captures the screen.

Elements inside the popup and the sidebar are located from their own DOM (through
chrome.extension.getViews() in an extension page) and the screen position of the
sidebar is calibrated with a real pointer event, so nothing depends on hard-coded
pixel positions. The script stops with an error if the extension does not do what
the pictures are meant to show (self-test failures, missing groups, ...).

Requirements (Linux)
  * Xvfb and xdotool          e.g. apt-get install xvfb xdotool
  * python3 -m pip install playwright pillow
  * Chrome for Testing or Chromium in $CHROME or --chrome. Branded Chrome ignores
    --load-extension, the same restriction as the test suite.
"""
import argparse
import html
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageGrab
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
W, H = 1600, 900                    # browser window, CSS px
HELPER_TITLE = "TabTint self-test tab"

# ---------------------------------------------------------------- demo sites

# host -> (page title, app name, icon letter, accent color, content rows)
SITES = {
    "billing.prod.example.com": ("Billing Console - Invoices", "Billing Console", "B", "#334155",
                                 ["INV-20931  Northwind Traders  $12,400.00  Paid",
                                  "INV-20932  Contoso Ltd  $3,180.50  Due Dec 12",
                                  "INV-20933  Fabrikam Inc  $7,045.00  Overdue"]),
    "billing.staging.test": ("Billing Console - Invoices", "Billing Console", "B", "#334155",
                             ["INV-90001  Test Customer A  $1.00  Paid",
                              "INV-90002  Test Customer B  $2.00  Due"]),
    "api.staging.test": ("API Explorer - /v2/invoices", "API Explorer", "A", "#3f3f46",
                         ["GET  /v2/invoices          200  41 ms",
                          "POST /v2/invoices/{id}/pay 202  88 ms"]),
    "portal.northwind.example.com": ("Account overview", "Northwind Portal", "N", "#1e3a5f",
                                     ["Open orders: 14", "Contract renewal: 2027-03-31", "Primary contact: J. Rivera"]),
    "portal.contoso.example.com": ("Contoso - Service tickets", "Contoso Portal", "C", "#3b3355",
                                   ["CS-1182  VPN drops after sleep  Open", "CS-1179  New hire laptop  Closed"]),
    "tickets.example.com": ("INC-4821 Login latency spike", "Incident Tracker", "I", "#52343b",
                            ["Severity: 2", "Started: 08:42 UTC", "Owner: on-call SRE", "Status: Mitigating"]),
    "news.example.com": ("Morning briefing", "Daily News", "N", "#44403c",
                         ["Markets open higher", "Weather: clear, 7°C", "Transit: all lines normal"]),
}
TABS = list(SITES)                  # tab order in the window


def favicon(letter, bg):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, 63, 63), radius=14, fill=bg)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 40)
    except OSError:
        font = ImageFont.load_default(size=40)
    d.text((32, 33), letter, font=font, fill="white", anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def page_html(host):
    title, app, _, accent, rows = SITES[host]
    items = "".join(f"<li>{html.escape(r)}</li>" for r in rows)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)}</title><link rel="icon" href="/favicon.png">
<style>
 body{{margin:0;font:15px/1.5 Inter,system-ui,sans-serif;color:#1f2937;background:#f3f4f6}}
 header{{background:{accent};color:#fff;padding:14px 24px;font-weight:600;display:flex;gap:16px;align-items:center}}
 header small{{opacity:.75;font-weight:400}}
 nav{{position:fixed;top:52px;left:0;bottom:0;width:180px;background:#fff;border-right:1px solid #e5e7eb;padding:16px}}
 nav div{{padding:6px 8px;border-radius:6px;color:#4b5563}} nav div:first-child{{background:#eef2f7;color:#111827}}
 main{{margin-left:212px;padding:24px 28px}}
 h1{{font-size:20px;margin:0 0 12px}}
 ul{{list-style:none;padding:0;margin:0;background:#fff;border:1px solid #e5e7eb;border-radius:10px;max-width:680px}}
 li{{padding:12px 16px;border-bottom:1px solid #f0f1f3;font-family:ui-monospace,"DejaVu Sans Mono",monospace;font-size:13px}}
 li:last-child{{border-bottom:0}}
</style></head><body>
<header>{html.escape(app)} <small>{html.escape(host)}</small></header>
<nav><div>Overview</div><div>Reports</div><div>Settings</div></nav>
<main><h1>{html.escape(title)}</h1><ul>{items}</ul></main>
</body></html>"""


class SiteHandler(http.server.BaseHTTPRequestHandler):
    icons = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        if host not in SITES:
            self.send_error(404)
            return
        if self.path.split("?")[0] in ("/favicon.png", "/favicon.ico"):
            body, ctype = SiteHandler.icons[host], "image/png"
        else:
            body, ctype = page_html(host).encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


# ---------------------------------------------------------------- X display

def free_display():
    for n in range(90, 200):
        if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
            return f":{n}"
    sys.exit("screenshots.py: no free X display number")


class Screen:
    """Xvfb, xdotool and screen capture. Coordinates in CSS px; the screen is `scale`x."""

    def __init__(self, scale):
        self.scale = scale
        self.display = free_display()
        # Room for the main window and, beside it, the helper window.
        size = f"{(W + 700) * scale}x{H * scale}x24"
        self.proc = subprocess.Popen(["Xvfb", self.display, "-screen", "0", size, "-nolisten", "tcp"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.env = {**os.environ, "DISPLAY": self.display}
        for _ in range(50):
            if Path(f"/tmp/.X11-unix/X{self.display[1:]}").exists():
                return
            time.sleep(0.1)
        sys.exit("screenshots.py: Xvfb did not start")

    def close(self):
        self.proc.terminate()

    def xdo(self, *args):
        r = subprocess.run(["xdotool", *args], env=self.env, capture_output=True, text=True)
        return r.stdout.strip()

    def windows(self):
        ids = self.xdo("search", "--onlyvisible", "--class", "chromium").split()
        return [(i, self.xdo("getwindowname", i), self.xdo("getwindowgeometry", i)) for i in ids]

    def main_window(self):
        want = f"Geometry: {W * self.scale}x{H * self.scale}"
        for i, name, geo in self.windows():
            if "Position: 0,0" in geo and want in geo and HELPER_TITLE not in name:
                return i
        raise RuntimeError("main browser window not found")

    def focus_page(self):
        """Focus the main window's web page (not the address bar)."""
        self.xdo("windowfocus", "--sync", self.main_window())
        self.click(W * 0.35, H * 0.8)                   # blank area of every demo page
        time.sleep(0.3)

    def key(self, keys):
        self.xdo("key", "--clearmodifiers", keys)

    def move(self, x, y):
        self.xdo("mousemove", str(round(x * self.scale)), str(round(y * self.scale)))

    def click(self, x, y):
        # Two clicks closer together than the double-click interval are a double-click,
        # which selects the nearest word on the page and shows up in the picture.
        wait = getattr(self, "last_click", 0) + 0.8 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.move(x, y)
        self.xdo("click", "1")
        self.last_click = time.monotonic()

    def grab(self, box=(0, 0, W, H)):
        x, y, w, h = (round(v * self.scale) for v in box)
        return ImageGrab.grab(xdisplay=self.display).crop((x, y, x + w, y + h))


# ---------------------------------------------------------------- helpers

def wait_for(fn, what, timeout=15.0, every=0.15):
    end = time.time() + timeout
    while True:
        v = fn()
        if v:
            return v
        if time.time() > end:
            raise RuntimeError(f"timed out waiting for {what}")
        time.sleep(every)


def demo_build(dest):
    """src/ with site access and the optional tabs permission pre-granted."""
    shutil.copytree(SRC, dest)
    m = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    m["host_permissions"] = ["*://*/*"]
    m["permissions"].append("tabs")
    (dest / "manifest.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    return dest


class Shoot:
    def __init__(self, ctx, sw, screen, out):
        self.ctx, self.sw, self.screen, self.out = ctx, sw, screen, out
        self.ext_id = sw.url.split("/")[2]
        self.saved = []

    def ext(self, path):
        return f"chrome-extension://{self.ext_id}/{path}"

    def save(self, img, name):
        img.save(self.out / name, optimize=True)
        self.saved.append(name)
        print(f"  saved {name} {img.size[0]}x{img.size[1]}")

    def worker(self):
        """The service worker. MV3 stops it when idle; a message wakes it."""
        if self.ctx.service_workers:
            self.sw = self.ctx.service_workers[0]
        else:
            with self.ctx.expect_event("serviceworker") as ev:
                self.helper.evaluate("() => chrome.runtime.sendMessage({type: 'rules:list'})")
            self.sw = ev.value
        return self.sw

    def sw_eval(self, js, arg=None):
        try:
            return self.worker().evaluate(js, arg)
        except Exception as e:                       # the worker stopped between check and call
            if not any(w in str(e).lower() for w in ("closed", "destroyed", "detached")):
                raise
            time.sleep(0.5)
            return self.worker().evaluate(js, arg)

    def send(self, msg):
        """A message to the worker from an extension page, as the popup and sidebar send them."""
        r = self.helper.evaluate("m => chrome.runtime.sendMessage(m)", msg)
        if isinstance(r, dict) and r.get("ok") is False:
            raise RuntimeError(f"{msg['type']}: {r.get('error')}")
        return r

    def view(self, page, js, arg=None):
        """Run `js` (a function of (window, arg)) inside the live popup or sidebar."""
        # Spliced into the function text rather than eval'd: extension pages forbid eval (CSP),
        # while a function passed to evaluate() is compiled over the DevTools protocol.
        return self.helper.evaluate(
            f"""([page, arg]) => {{
                 const v = chrome.extension.getViews().find((w) => w.location.pathname.endsWith('/' + page));
                 return v ? ({js})(v, arg) : undefined;
               }}""", [page, arg])

    def contexts(self):
        return self.sw_eval("() => chrome.runtime.getContexts({}).then((c) => c.map((x) => x.contextType))")

    def tab(self, host):
        return self.tab_ids[host]

    def activate(self, host):
        self.sw_eval("id => chrome.tabs.update(id, {active: true})", self.tab(host))
        time.sleep(0.4)

    def groups(self):
        return self.sw_eval("w => chrome.tabGroups.query({windowId: w})", self.win)

    # ------------------------------------------------------------ setup

    def setup(self, base_url_for):
        # Pin TabTint to the toolbar, as its "Pin to toolbar" switch does.
        p = self.ctx.pages[0]
        p.goto("chrome://extensions/")
        p.evaluate("""id => new Promise((res) => chrome.developerPrivate.updateExtensionConfiguration(
                        {extensionId: id, pinnedToToolbar: true}, res))""", self.ext_id)
        p.goto(base_url_for(TABS[0]))
        self.win = self.sw.evaluate("() => chrome.windows.getAll().then((w) => w[0].id)")
        for host in TABS[1:]:
            self.sw.evaluate("([u, w]) => chrome.tabs.create({url: u, windowId: w, active: false})",
                             [base_url_for(host), self.win])
        tabs = wait_for(lambda: (lambda t: t if len(t) == len(TABS) and all(
            x["status"] == "complete" and x.get("favIconUrl") for x in t) else None)(
            self.sw.evaluate("w => chrome.tabs.query({windowId: w})", self.win)), "demo tabs to load")
        self.tab_ids = {next(h for h in TABS if f"//{h}/" in t["url"]): t["id"] for t in tabs}

        cmds = {c["name"]: c.get("shortcut") for c in self.sw.evaluate("() => chrome.commands.getAll()")}
        if not cmds.get("_execute_action") or not cmds.get("open-sidebar"):
            raise RuntimeError(f"keyboard shortcuts not registered: {cmds}")

        # Helper window for extension pages, parked beside the main window.
        url = self.ext("selftest-tab.html")
        with self.ctx.expect_page(lambda pg: pg.url == url) as hp:
            self.helper_win = self.sw.evaluate(
                "u => chrome.windows.create({url: u, focused: false, width: 560, height: 760}).then((w) => w.id)", url)
        self.helper = hp.value
        self.helper.wait_for_load_state()
        ids = wait_for(lambda: [i for i, name, _ in self.screen.windows() if HELPER_TITLE in name], "helper window")
        for i in ids:
            self.screen.xdo("windowmove", i, str((W + 60) * self.screen.scale), "0")
        self.activate(TABS[0])

    # ------------------------------------------------------------ scenes

    def open_popup(self, host, ready_js="(v) => v.document.querySelectorAll('#swatches .sw').length > 0"):
        """Open the real toolbar popup with Alt+Shift+K; return (screen before, screen after)."""
        self.activate(host)
        self.screen.focus_page()
        before = self.screen.grab()
        self.screen.key("alt+shift+k")
        wait_for(lambda: "POPUP" in self.contexts(), "the popup to open")
        wait_for(lambda: self.view("popup.html", ready_js), "the popup to render")
        time.sleep(0.6)
        return before

    def close_popup(self):
        self.screen.key("Escape")
        wait_for(lambda: "POPUP" not in self.contexts(), "the popup to close")

    def popup_box(self, before, after, top):
        """Where the popup is on screen: what changed below the toolbar."""
        s = self.screen.scale
        diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
        bbox = diff.crop((0, top * s, W * s, H * s)).getbbox()
        if not bbox:
            raise RuntimeError("could not find the popup on screen")
        l, t, r, b = bbox
        return l / s, (t / s) + top, r / s, (b / s) + top

    def self_test(self):
        print("self-test")
        self.open_popup(TABS[0])
        with self.ctx.expect_page(lambda pg: "/selftest.html" in pg.url) as sp:
            self.view("popup.html", "(v) => v.document.getElementById('selftest').click()")
        page = sp.value
        page.wait_for_load_state()
        page.bring_to_front()
        page.click("#run")                                  # a real click: sidePanel.open needs a gesture
        page.wait_for_selector("#summary[data-done]", timeout=120_000)
        summary = page.text_content("#summary")
        print(f"  {summary}")
        if page.get_attribute("#summary", "data-done") != "pass":
            rows = page.eval_on_selector_all("#results li.fail", "ls => ls.map((l) => l.innerText)")
            raise RuntimeError(f"self-test failed: {rows}")
        page.mouse.move(2, 2)
        r = page.evaluate("""() => { const m = document.querySelector('main').getBoundingClientRect();
                                     return [m.left, m.width, document.documentElement.scrollHeight]; }""")
        clip = {"x": max(0, r[0] - 16), "y": 0, "width": r[1] + 32, "height": r[2]}
        img = Image.open(io.BytesIO(page.screenshot(full_page=True, clip=clip)))
        self.save(img, "selftest.png")
        page.close()
        wait_for(lambda: "SIDE_PANEL" not in self.contexts(), "the self-test to close the sidebar")

    def style(self):
        print("styling the demo tabs through the popup")
        cat = lambda **c: self.send({"type": "cats:create", "cat": c})
        # Categories, as the sidebar's "+ Category" and "+sub" create them.
        clients = cat(name="Clients", color="blue")
        northwind = cat(name="Northwind", parentId=clients["id"])
        contoso = cat(name="Contoso", parentId=clients["id"], color="purple")
        ops = cat(name="Ops", color="orange")
        incidents = cat(name="Incidents", parentId=ops["id"])
        cat(name="Runbooks", parentId=ops["id"])
        staging = cat(name="Staging", color="yellow")
        self.cats = {"clients": clients, "contoso": contoso}

        def popup(host, fill):
            url = self.ext(f"popup.html?tab={self.tab(host)}")      # the popup, for that tab
            with self.ctx.expect_page(lambda pg: pg.url == url) as pp:
                self.sw_eval("([u, w]) => chrome.tabs.create({url: u, windowId: w})", [url, self.helper_win])
            p = pp.value
            p.wait_for_selector("#swatches .sw")
            fill(p)
            p.click("#apply")
            p.wait_for_function("() => document.querySelector('#status').textContent.length > 0")
            status = p.text_content("#status")
            if not status.startswith("Applied"):
                raise RuntimeError(f"{host}: {status}")
            p.close()

        def prod(p):
            p.fill("#title", "PROD · {title}")
            p.click(".sw[data-color=red]")
            p.fill("#label", "PROD")

        def stage(p):
            p.fill("#title", "STAGING · {title}")
            p.select_option("#category", staging["id"])
            p.check("#siteRule")
            p.select_option("#ruleScope", "*.staging.test")

        def later(p):
            p.fill("#title", "Read later · {title}")
            p.click(".sw[data-color=green]")
            p.uncheck("#useGroup")

        popup("billing.prod.example.com", prod)
        popup("billing.staging.test", stage)       # its site rule also reaches api.staging.test
        popup("portal.northwind.example.com", lambda p: p.select_option("#category", northwind["id"]))
        popup("portal.contoso.example.com", lambda p: p.select_option("#category", contoso["id"]))
        popup("tickets.example.com", lambda p: p.select_option("#category", incidents["id"]))
        popup("news.example.com", later)

        want = {"PROD", "Staging", "Clients › Northwind", "Clients › Contoso", "Ops › Incidents"}

        def done():
            tabs = self.sw_eval("w => chrome.tabs.query({windowId: w})", self.win)
            titles = {g["title"] for g in self.groups()}
            api = next(t for t in tabs if t["id"] == self.tab("api.staging.test"))
            return (titles == want and api["title"].startswith("STAGING · ") and
                    all((t.get("favIconUrl") or "").startswith("data:image/png") for t in tabs))
        wait_for(done, "groups, renamed titles and tinted favicons", timeout=20)

    def open_sidebar(self):
        self.screen.focus_page()
        self.screen.key("alt+shift+l")
        wait_for(lambda: "SIDE_PANEL" in self.contexts(), "the sidebar to open")
        wait_for(lambda: self.view("sidepanel.html", "(v) => v.document.querySelectorAll('section.cat').length >= 4"),
                 "the sidebar tree")
        self.screen.move(W * 0.35, H * 0.85)
        time.sleep(0.8)

    def sidebar_origin(self):
        """Screen position of the sidebar page: move the real pointer over it and read clientX/Y."""
        self.view("sidepanel.html", """(v) => { v.__cal = null;
            v.addEventListener('mousemove', (e) => { v.__cal = [e.clientX, e.clientY]; }); }""")
        px, py = W - 40, H - 40                             # bottom right of the window is sidebar
        self.screen.move(px + 1, py + 1)
        self.screen.move(px, py)
        cx, cy = wait_for(lambda: self.view("sidepanel.html", "(v) => v.__cal"), "a pointer event in the sidebar")
        return px - cx, py - cy

    def sidebar_box(self, ox, oy):
        iw, bottom = self.view("sidepanel.html", """(v) => [v.innerWidth,
            v.document.querySelector('footer').getBoundingClientRect().bottom]""")
        x0 = ox - 5
        return (x0, oy - 40, min(W, ox + iw + 9) - x0, bottom + 18 + 40)     # 40: the sidebar's title bar

    def sidebar_scenes(self):
        print("sidebar")
        self.open_sidebar()
        self.save(self.screen.grab(), "hero-sidebar.png")

        ox, oy = self.sidebar_origin()
        rect = lambda sel: self.view("sidepanel.html", """(v, s) => {
            const r = v.document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }""", sel)
        x, y, w, h = rect(f'section[data-cat-id="{self.cats["clients"]["id"]}"] > .row')
        self.screen.move(ox + x + w * 0.4, oy + y + h / 2)  # real hover: the row shows its actions
        time.sleep(0.6)
        self.save(self.screen.grab(self.sidebar_box(ox, oy)), "sidebar-actions.png")

        dot = f'section[data-cat-id="{self.cats["contoso"]["id"]}"] > .row > .dot'
        self.screen.move(W * 0.35, H * 0.85)
        self.view("sidepanel.html", "(v, s) => v.document.querySelector(s).click()", dot)
        wait_for(lambda: self.view("sidepanel.html", "(v) => !!v.document.querySelector('.swatches')"), "the color picker")
        time.sleep(0.5)
        self.save(self.screen.grab(self.sidebar_box(ox, oy)), "sidebar-color-picker.png")
        self.view("sidepanel.html", "(v, s) => v.document.querySelector(s).click()", dot)

    def tab_strip(self, name):
        self.activate(TABS[0])
        self.screen.focus_page()
        self.save(self.screen.grab((0, 0, 1000, 44)), name)

    def popup_scenes(self):
        print("popup")
        self.sw_eval("w => chrome.sidePanel.close({windowId: w})", self.win)
        wait_for(lambda: "SIDE_PANEL" not in self.contexts(), "the sidebar to close")
        page = next(p for p in self.ctx.pages if "billing.prod" in p.url)
        top = page.evaluate("() => window.outerHeight - window.innerHeight")    # tab strip + toolbar

        before = self.open_popup(TABS[0], "(v) => v.document.getElementById('title').value.startsWith('PROD')")
        l, t, r, b = self.popup_box(before, self.screen.grab(), top)
        self.save(self.screen.grab((l - 108, 0, W - (l - 108), b + 13)), "popup.png")
        self.close_popup()

        before = self.open_popup("billing.staging.test",
                                 "(v) => v.document.getElementById('siteRule').checked && !!v.document.querySelector('#rules li')")
        self.view("popup.html", "(v) => { v.document.getElementById('rulesBox').open = true; }")  # = clicking "Site rules"
        time.sleep(0.6)
        l, t, r, b = self.popup_box(before, self.screen.grab(), top)
        self.save(self.screen.grab((l - 100, 0, W - (l - 100), b + 22)), "popup-site-rule.png")
        self.close_popup()

    def vertical_scenes(self):
        print("vertical tabs")
        s = self.ctx.new_page()
        s.goto("chrome://settings/appearance")
        ok = s.evaluate("""() => new Promise((res) =>
            chrome.settingsPrivate.setPref('vertical_tabs.enabled', true, '', (ok) => res(ok)))""")
        s.close()
        if not ok:
            raise RuntimeError("could not switch to vertical tabs")
        time.sleep(1.5)
        self.activate(TABS[0])
        self.open_sidebar()
        self.save(self.screen.grab(), "vertical-tabs.png")

        # Collapse "Clients" with the same message its caret in the sidebar sends.
        clients = self.cats["clients"]["id"]
        self.send({"type": "cats:collapse", "id": clients, "collapsed": True})
        wait_for(lambda: all(g["collapsed"] for g in self.groups() if g["title"].startswith("Clients › ")),
                 "the Clients groups to collapse")
        wait_for(lambda: self.view("sidepanel.html", """(v, id) =>
            v.document.querySelector(`section[data-cat-id="${id}"] .caret`)?.textContent === '▶'""", clients),
                 "the sidebar to show Clients collapsed")
        time.sleep(0.8)
        self.save(self.screen.grab(), "collapse.png")


# ---------------------------------------------------------------- main

def browser_version(chrome):
    try:
        return subprocess.run([chrome, "--version"], capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return chrome

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--chrome", default=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                    help="Chrome for Testing or Chromium binary (default: $CHROME or /usr/bin/google-chrome)")
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "screenshots",
                    help="output folder (default: dist/screenshots; ../docs/screenshots replaces the README images)")
    ap.add_argument("--scale", type=int, default=2, help="device scale factor (default: 2)")
    a = ap.parse_args()

    for tool in ("Xvfb", "xdotool"):
        if not shutil.which(tool):
            sys.exit(f"screenshots.py: {tool} is required (e.g. apt-get install xvfb xdotool)")
    if not Path(a.chrome).exists() and not shutil.which(a.chrome):
        sys.exit(f"screenshots.py: browser not found: {a.chrome} (set $CHROME or pass --chrome)")
    a.out.mkdir(parents=True, exist_ok=True)

    SiteHandler.icons = {h: favicon(s[2], s[3]) for h, s in SITES.items()}
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SiteHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    screen = Screen(a.scale)
    tmp = Path(tempfile.mkdtemp(prefix="tabtint-shots-"))
    try:
        ext = demo_build(tmp / "ext")
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                str(tmp / "profile"), executable_path=a.chrome, headless=False, no_viewport=True,
                env=screen.env, ignore_default_args=["--enable-automation"],
                args=[
                    f"--disable-extensions-except={ext}", f"--load-extension={ext}",
                    "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--lang=en-US",
                    # Banners that are not TabTint's: automation, Chrome for Testing, sign-in promo.
                    "--test-type", "--disable-infobars", "--disable-signin-promo-on-avatar-pill-for-testing",
                    "--no-proxy-server",
                    f"--host-resolver-rules=MAP *.example.com 127.0.0.1:{port}, MAP *.test 127.0.0.1:{port}",
                    f"--force-device-scale-factor={a.scale}", "--window-position=0,0", f"--window-size={W},{H}",
                ])
            try:
                try:
                    sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15_000)
                except Exception:
                    sys.exit("screenshots.py: the extension did not load. Use Chrome for Testing or Chromium; "
                             "branded Chrome ignores --load-extension.")
                shoot = Shoot(ctx, sw, screen, a.out)
                print(f"{browser_version(a.chrome)}  display {screen.display}  scale {a.scale}x")
                shoot.setup(lambda host: f"http://{host}/")
                shoot.tab_strip("tabstrip-before.png")
                shoot.self_test()
                shoot.style()
                shoot.tab_strip("tabstrip-after.png")
                shoot.sidebar_scenes()
                shoot.popup_scenes()
                shoot.vertical_scenes()
                print(f"{len(shoot.saved)} screenshots in {a.out}")
            except RuntimeError as e:
                sys.exit(f"screenshots.py: {e}")
            finally:
                ctx.close()
    finally:
        screen.close()
        httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
