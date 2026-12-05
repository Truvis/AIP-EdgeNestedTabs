"""
End-to-end tests for TabTint in a real Chromium (Chrome for Testing) runtime.

Two builds are exercised:
  granted  - manifest with host_permissions *://*/*  (== user approved the optional
             per-origin prompt; prompts can't be clicked in headless automation)
  minimal  - the shipping manifest, no host grants, no activeTab gesture
             (proves the extension can't touch pages it wasn't granted)

Run:  python3 -m pytest -q tests
"""
import json
import time

from conftest import PORT, SRC

A = f"http://localhost:{PORT}/a.html"
B = f"http://localhost:{PORT}/b.html"
SPA = f"http://localhost:{PORT}/spa.html"
NOTITLE = f"http://localhost:{PORT}/notitle.html"
OTHER_HOST = f"http://127.0.0.1:{PORT}/a.html"


# ---------------- helpers ----------------

def tab_id(sw, url):
    return sw.evaluate(
        "async (u) => (await chrome.tabs.query({})).find(t => t.url === u)?.id", url
    )


def sw_apply(sw, tid, state):
    return sw.evaluate("async ([id, st]) => __tabtintTest.apply(id, st)", [tid, state])


def sw_clear(sw, tid):
    return sw.evaluate("async (id) => __tabtintTest.clear(id)", tid)


def group_of(sw, tid):
    return sw.evaluate(
        """async (id) => { const t = await chrome.tabs.get(id);
             if (t.groupId === -1) return null;
             const g = await chrome.tabGroups.get(t.groupId);
             return {id: g.id, color: g.color, title: g.title}; }""",
        tid,
    )


def wait_title(page, want, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if page.title() == want:
            return True
        time.sleep(0.05)
    return False


def poll(fn, timeout=5.0):
    # Extension pages forbid eval (MV3 CSP), so wait_for_function can't run there.
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return False


def icon_hrefs(page):
    return page.evaluate(
        "[...document.querySelectorAll('link')].filter(l=>/icon/i.test(l.rel)).map(l=>l.href)"
    )


def tinted(page, timeout=5.0):
    """The favicon is composed in the page (image load is async): wait for it.
    Returns the data: URL once the only icon link is ours, else None."""
    def ready():
        hrefs = icon_hrefs(page)
        return hrefs[0] if len(hrefs) == 1 and hrefs[0].startswith("data:image/png;base64,") else None
    return poll(ready, timeout) or None


def open_page(ctx, url):
    p = ctx.new_page()
    p.goto(url)
    return p


# ---------------- tests: granted build ----------------

def test_rename_plain(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    r = sw_apply(sw, tid, {"title": "Sentinel PROD", "color": None})
    assert r["titleApplied"] is True
    assert p.title() == "Sentinel PROD"
    # Browser-side tab title agrees (what the tab strip renders).
    assert sw.evaluate("async (id) => (await chrome.tabs.get(id)).title", tid) == "Sentinel PROD"


def test_template_placeholders(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "[{host}] PROD · {title}", "color": None})
    assert p.title() == "[localhost] PROD · Alpha Console"


def test_special_characters_are_literal(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    nasty = '<img src=x onerror=alert(1)> 🔴 "q" \\ $& {nope} ' + "x" * 300
    sw_apply(sw, tid, {"title": nasty, "color": None})
    assert p.title() == nasty
    # Nothing was parsed as markup.
    assert p.evaluate("document.querySelectorAll('img').length") == 0


def test_spa_title_change_is_reasserted(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, SPA)
    tid = tab_id(sw, SPA)
    sw_apply(sw, tid, {"title": "DEV · {title}", "color": None})
    assert p.title() == "DEV · SPA Home"
    p.evaluate("route('Inbox (3)')")
    assert wait_title(p, "DEV · Inbox (3)")
    p.evaluate("replaceTitleEl('Settings')")
    assert wait_title(p, "DEV · Settings")


def test_group_color_and_label(granted):
    ctx, sw, _ = granted
    open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "", "color": "red", "useGroup": True, "label": "PROD"})
    g = group_of(sw, tid)
    assert g == {"id": g["id"], "color": "red", "title": "PROD"}
    # Recolor reuses the same group.
    sw_apply(sw, tid, {"title": "", "color": "green", "useGroup": True, "label": ""})
    g2 = group_of(sw, tid)
    assert g2["id"] == g["id"] and g2["color"] == "green" and g2["title"] == ""


def test_favicon_tint_and_page_readd(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, SPA)
    tid = tab_id(sw, SPA)
    sw_apply(sw, tid, {"title": "", "color": "orange", "useGroup": False, "favicon": True})
    assert tinted(p)
    assert group_of(sw, tid) is None  # favicon-only mode doesn't group
    p.evaluate("addIcon()")
    time.sleep(0.3)
    assert tinted(p)


def test_clear_restores_everything(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "X", "color": "blue", "useGroup": True, "favicon": True})
    assert tinted(p)
    sw_clear(sw, tid)
    assert p.title() == "Alpha Console"
    assert group_of(sw, tid) is None
    assert icon_hrefs(p) == [f"http://localhost:{PORT}/fav.png"]
    # Cleared tab does not get re-applied on reload.
    p.reload()
    time.sleep(0.5)
    assert p.title() == "Alpha Console"


def test_persists_across_reload_and_navigation(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "PINNED · {title}", "color": "purple", "useGroup": True, "favicon": True})
    p.reload()
    assert wait_title(p, "PINNED · Alpha Console")
    p.goto(B)
    assert wait_title(p, "PINNED · Bravo")
    assert group_of(sw, tid)["color"] == "purple"
    assert tinted(p)


def test_site_rule_applies_to_new_tabs_and_tab_state_wins(granted):
    ctx, sw, _ = granted
    sw.evaluate(
        """() => __tabtintTest.setRules([
             {id:'r1', host:'localhost', title:'LOCAL · {title}', color:'cyan', useGroup:true, favicon:false, label:''}])"""
    )
    p1 = open_page(ctx, A)
    assert wait_title(p1, "LOCAL · Alpha Console")
    tid1 = tab_id(sw, A)
    assert group_of(sw, tid1)["color"] == "cyan"
    # Different host -> rule must not match.
    p2 = open_page(ctx, OTHER_HOST)
    time.sleep(0.5)
    assert p2.title() == "Alpha Console"
    # Explicit per-tab state overrides the rule...
    p3 = open_page(ctx, B)
    assert wait_title(p3, "LOCAL · Bravo")
    tid3 = tab_id(sw, B)
    sw_apply(sw, tid3, {"title": "OVERRIDE", "color": "yellow", "useGroup": True})
    p3.reload()
    assert wait_title(p3, "OVERRIDE")
    assert group_of(sw, tid3)["color"] == "yellow"
    # ...for that tab only: the rule's shared group keeps its color for the others.
    assert group_of(sw, tid1)["color"] == "cyan"
    assert group_of(sw, tid1)["id"] != group_of(sw, tid3)["id"]


def test_wildcard_rule_matching(granted):
    _, sw, _ = granted
    res = sw.evaluate(
        """() => {
          const { hostMatches } = __tabtintTest;
          return [hostMatches('*.example.com','example.com'), hostMatches('*.example.com','a.b.example.com'),
                  hostMatches('*.example.com','badexample.com'), hostMatches('example.com','www.example.com'),
                  hostMatches('EXAMPLE.com','example.COM')];
        }"""
    )
    assert res == [True, True, False, False, True]


def test_restricted_page_groups_but_does_not_inject(granted):
    ctx, sw, _ = granted
    # chrome:// URLs are hidden from host-permission extensions, so create it from the worker.
    tid = sw.evaluate("async () => (await chrome.tabs.create({url: 'chrome://version'})).id")
    time.sleep(0.5)
    r = sw_apply(sw, tid, {"title": "nope", "color": "pink", "useGroup": True})
    assert r["titleApplied"] is False and r["reason"] == "browser page"
    assert group_of(sw, tid)["color"] == "pink"


def test_page_without_head_title(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, NOTITLE)
    tid = tab_id(sw, NOTITLE)
    sw_apply(sw, tid, {"title": "Named {title}", "color": "grey", "favicon": True, "useGroup": False})
    # {title} expands to empty; the title getter strips the trailing space.
    time.sleep(0.3)
    assert p.title() == "Named"
    assert tinted(p)


def test_existing_foreign_group_is_recolored_not_hijacked(granted):
    ctx, sw, _ = granted
    open_page(ctx, A)
    open_page(ctx, B)
    ta, tb = tab_id(sw, A), tab_id(sw, B)
    gid = sw.evaluate("async ([a,b]) => chrome.tabs.group({tabIds:[a,b]})", [ta, tb])
    sw.evaluate("async (g) => chrome.tabGroups.update(g, {title:'mine', color:'blue'})", gid)
    sw_apply(sw, ta, {"title": "", "color": "red", "useGroup": True, "label": ""})
    g = group_of(sw, ta)
    assert g["id"] == gid and g["color"] == "red" and g["title"] == "mine"  # user's label kept
    sw_clear(sw, ta)
    assert group_of(sw, ta)["id"] == gid  # clear doesn't rip it out of the user's group


def test_popup_ui_end_to_end(granted):
    ctx, sw, ext_id = granted
    target = open_page(ctx, A)
    tid = tab_id(sw, A)
    popup = ctx.new_page()
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={tid}")
    popup.wait_for_selector("#swatches .sw")
    assert popup.text_content("#host") == "localhost"
    popup.fill("#title", "UI · {title}")
    popup.click(".sw[data-color=red]")
    popup.fill("#label", "PROD")
    popup.click("#apply")
    poll(lambda: popup.text_content("#status"))
    assert "Applied" in popup.text_content("#status")
    assert target.title() == "UI · Alpha Console"
    assert group_of(sw, tid)["color"] == "red"
    # Reopen popup: state round-trips into the form.
    popup.reload()
    popup.wait_for_selector(".sw[aria-checked=true]")
    assert popup.input_value("#title") == "UI · {title}"
    assert popup.get_attribute(".sw[data-color=red]", "aria-checked") == "true"
    # Site rule via UI.
    popup.check("#siteRule")
    popup.click("#apply")
    assert poll(lambda: popup.text_content("#ruleCount") == "1")
    popup.click("#clear")
    assert poll(lambda: popup.text_content("#status").startswith("Cleared"))
    assert target.title() == "Alpha Console"


def test_popup_rejects_foreign_messages(granted):
    ctx, sw, ext_id = granted
    p = open_page(ctx, A)
    # A page has no chrome.runtime to the extension (no externally_connectable).
    assert p.evaluate("typeof chrome === 'undefined' || typeof chrome.runtime?.sendMessage !== 'function'")


# ---------------- tests: minimal (shipping) build ----------------

def test_minimal_build_cannot_touch_pages_without_grant(minimal):
    ctx, sw, _ = minimal
    p = open_page(ctx, A)
    tid = tab_id(sw, A)  # None: without tabs/host permission the URL is hidden
    assert tid is None
    tid = sw.evaluate("async () => (await chrome.tabs.query({})).find(t => !t.url && t.status)?.id")
    r = sw_apply(sw, tid, {"title": "SHOULD NOT APPLY", "color": "red", "useGroup": True})
    assert r["titleApplied"] is False
    assert p.title() == "Alpha Console"
    # Grouping needs no host permission, so color still works.
    assert group_of(sw, tid)["color"] == "red"


def test_minimal_manifest_permissions_are_least_privilege():
    m = json.loads((SRC / "manifest.json").read_text())
    assert m["manifest_version"] == 3
    assert set(m["permissions"]) == {"activeTab", "scripting", "storage", "tabGroups", "sidePanel"}
    assert "host_permissions" not in m and "content_scripts" not in m
    assert m["optional_host_permissions"] == ["*://*/*"]
    assert m["optional_permissions"] == ["tabs"]
    assert m["side_panel"]["default_path"] == "sidepanel.html"


def test_shipping_worker_has_no_test_hook():
    assert "__tabtintTest" not in (SRC / "background.js").read_text()


def test_whitespace_normalization_does_not_loop(granted):
    # Regression: document.title collapses whitespace; comparing against the raw
    # template output used to read our own write as a page change and re-prefix.
    ctx, sw, _ = granted
    p = open_page(ctx, SPA)
    tid = tab_id(sw, SPA)
    sw_apply(sw, tid, {"title": "  A   B  {title}  ", "color": None})
    time.sleep(0.5)
    assert p.title() == "A B SPA Home"
    p.evaluate("route('  Spaced   Out  ')")
    time.sleep(0.5)
    assert p.title() == "A B Spaced Out"


def test_noisy_title_updates_stay_stable(granted):
    # Pages like webmail bump the title constantly; we must track, not fight forever.
    ctx, sw, _ = granted
    p = open_page(ctx, SPA)
    tid = tab_id(sw, SPA)
    sw_apply(sw, tid, {"title": "MAIL · {title}", "color": None})
    p.evaluate("let n=0; window.__iv=setInterval(()=>route('Inbox ('+(++n)+')'), 20)")
    time.sleep(1.0)
    p.evaluate("clearInterval(window.__iv)")
    n = p.evaluate("document.title.match(/\\((\\d+)\\)/)[1]")
    # 50 changes a second trips the limiter; it re-applies once things calm down.
    assert wait_title(p, f"MAIL · Inbox ({n})", timeout=6)
    assert p.title().count("MAIL") == 1
