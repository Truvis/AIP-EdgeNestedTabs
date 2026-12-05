"""Regression tests for defects found in the 1.1.0 code review."""
import time

import pytest

from conftest import PORT
from test_tabtint import sw_apply, sw_clear, open_page, icon_hrefs, poll, tab_id, wait_title, group_of
from test_categories import new_window, mk_tab, cat, assign, call, group, mapped, settle, layout

A = f"http://localhost:{PORT}/a.html"
B = f"http://localhost:{PORT}/b.html"
OTHER_HOST = f"http://127.0.0.1:{PORT}/a.html"


def url(name):
    return f"http://localhost:{PORT}/{name}"


# ---------------- keeper: titles ----------------

def test_page_title_with_dollar_sequences_is_literal(granted):
    # "$$", "$&", "$'" are special in String.replace replacement strings.
    ctx, sw, _ = granted
    p = open_page(ctx, url("dollar.html"))
    tid = tab_id(sw, url("dollar.html"))
    sw_apply(sw, tid, {"title": "X · {title}", "color": None})
    assert p.title() == "X · Cost $$ and $& {host} $1 $'"


def test_title_fight_does_not_hang_the_page(granted):
    # A page that re-asserts its own title from a MutationObserver would ping-pong
    # with ours inside one microtask checkpoint and freeze the tab.
    ctx, sw, _ = granted
    p = open_page(ctx, url("fight.html"))
    p.set_default_timeout(5000)
    tid = tab_id(sw, url("fight.html"))
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    time.sleep(1.5)
    assert p.evaluate("1 + 1") == 2                      # renderer still answers
    fights = p.evaluate("window.fights")
    assert fights < 400, f"unbounded fight: {fights} rounds in 1.5s"
    assert p.title() in ("Enforced", "P · Enforced")


def test_title_decorator_does_not_grow_unbounded(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("decorate.html"))
    p.set_default_timeout(5000)
    tid = tab_id(sw, url("decorate.html"))
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    time.sleep(1.5)
    assert p.evaluate("1 + 1") == 2
    # Both survive, once each: the page's "(3) " and our prefix. No tug of war.
    assert p.title() == "(3) P · Inbox", p.title()[:300]
    assert p.evaluate("window.decorations") <= 2
    assert keeper_info(sw, tid)["contested"] is False


# ---------------- popup-style per-tab group ----------------

def test_group_color_on_pinned_tab_keeps_the_pin(granted):
    ctx, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    sw.evaluate("id => chrome.tabs.update(id, {pinned: true})", t)
    r = sw_apply(sw, t, {"title": "Pinned", "color": "red", "useGroup": True, "favicon": False})
    assert sw.evaluate("async id => (await chrome.tabs.get(id)).pinned", t) is True
    assert r["titleApplied"] is True          # rename still works on a pinned tab
    assert r.get("groupSkipped") == "pinned"


# ---------------- site rules ----------------

RULE = {"id": "r1", "host": "localhost", "title": "LOCAL · {title}", "color": "cyan",
        "useGroup": True, "favicon": False, "label": "local"}


def set_rules(sw, rules):
    sw.evaluate("r => __tabtintTest.setRules(r)", rules)


def test_rule_tabs_share_one_group_per_window(granted):
    ctx, sw, _ = granted
    set_rules(sw, [RULE])
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    assert poll(lambda: (group(sw, t1) or {}).get("color") == "cyan")
    assert poll(lambda: (group(sw, t2) or {}).get("color") == "cyan")
    assert group(sw, t1)["id"] == group(sw, t2)["id"]


def test_rule_tab_leaving_the_host_is_released(granted):
    ctx, sw, _ = granted
    set_rules(sw, [RULE])
    p = open_page(ctx, A)
    assert wait_title(p, "LOCAL · Alpha Console")
    tid = tab_id(sw, A)
    assert poll(lambda: (group(sw, tid) or {}).get("color") == "cyan")
    p.goto(OTHER_HOST)                     # 127.0.0.1 does not match the rule
    assert poll(lambda: group(sw, tid) is None), group(sw, tid)
    assert p.title() == "Alpha Console"


def test_deleted_rule_releases_tab_on_next_load(granted):
    ctx, sw, _ = granted
    set_rules(sw, [RULE])
    p = open_page(ctx, A)
    assert wait_title(p, "LOCAL · Alpha Console")
    tid = tab_id(sw, A)
    set_rules(sw, [])
    p.reload()
    assert poll(lambda: group(sw, tid) is None)
    assert p.title() == "Alpha Console"


def test_rule_can_file_tabs_into_a_category(granted):
    ctx, sw, _ = granted
    c = cat(sw, name="Clients", color="purple")
    f = cat(sw, name="FIS", parentId=c["id"])
    set_rules(sw, [{"id": "r2", "host": "localhost", "title": "", "color": None, "useGroup": False,
                    "favicon": False, "label": "", "categoryId": f["id"]}])
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    assert poll(lambda: (group(sw, t1) or {}).get("title") == "Clients › FIS")
    assert poll(lambda: (group(sw, t2) or {}).get("title") == "Clients › FIS")
    assert group(sw, t1)["id"] == group(sw, t2)["id"]
    assert group(sw, t1)["color"] == "purple"


# ---------------- categories ----------------

def test_group_with_a_category_title_is_adopted_when_it_appears(granted):
    # Session restore, "reopen closed window" and reopening a saved tab group all
    # create groups with new IDs but the old title.
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients")
    f = cat(sw, name="FIS", parentId=p["id"])
    gid = sw.evaluate(
        """async (t) => { const g = await chrome.tabs.group({tabIds: [t]});
             await chrome.tabGroups.update(g, {title: 'Clients › FIS', color: 'grey'}); return g; }""", t1)
    settle(sw)
    assert mapped(sw, gid) == f["id"]
    assign(sw, [t2], f["id"])
    assert group(sw, t2)["id"] == gid      # joined the adopted group, no duplicate


def test_expanding_parent_keeps_collapsed_children_collapsed(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients")
    f = cat(sw, name="FIS", parentId=p["id"])
    assign(sw, [t1], p["id"])
    assign(sw, [t2], f["id"])
    call(sw, "setCollapsed", f["id"], True)
    call(sw, "setCollapsed", p["id"], True)
    assert group(sw, t1)["collapsed"] and group(sw, t2)["collapsed"]
    call(sw, "setCollapsed", p["id"], False)
    assert not group(sw, t1)["collapsed"]
    assert group(sw, t2)["collapsed"]      # the child is still collapsed in the tree


# ======================================================================
# helpers for the tests below
# ======================================================================

def keeper_info(sw, tid):
    return sw.evaluate(
        """async (id) => (await chrome.scripting.executeScript(
             {target: {tabId: id}, func: () => window.__tabtint?.info() ?? null}))[0].result""", tid)


def pixel(data_url, x, y):
    import base64, io
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGBA")
    assert im.size == (32, 32)
    return im.getpixel((x, y))


def near(rgba, rgb, tol=12):
    return rgba[3] > 200 and all(abs(a - b) <= tol for a, b in zip(rgba[:3], rgb))


def tab_prop(sw, tid, prop):
    return sw.evaluate("async ([id, p]) => (await chrome.tabs.get(id))[p]", [tid, prop])


def ext_page(ctx, ext_id):
    """Any page of the extension: lets a test send the same messages the popup sends."""
    page = ctx.new_page()
    page.goto(f"chrome-extension://{ext_id}/selftest-tab.html")
    return page


def message(page, payload):
    return page.evaluate("m => chrome.runtime.sendMessage(m)", payload)


def different_from(page, old):
    def changed():
        d = tinted(page, 0.2)
        return d if d and d != old else None
    return poll(changed)


from test_tabtint import tinted  # noqa: E402

ORANGE, GREEN, RED, BLUE = (250, 144, 62), (24, 128, 56), (217, 48, 37), (26, 115, 232)


# ---------------- keeper: more title cases ----------------

def test_title_saved_and_restored_by_the_page_does_not_stack_prefixes(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("restore.html"))
    tid = tab_id(sw, url("restore.html"))
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    assert p.title() == "P · Shop"
    for _ in range(3):
        p.evaluate("leave()")
        assert wait_title(p, "P · Come back!")
        p.evaluate("back()")          # puts back "P · Shop", which already has our prefix
        time.sleep(0.2)
        assert p.title() == "P · Shop"


def test_scrolling_title_cannot_grow_without_bound(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("marquee.html"))
    tid = tab_id(sw, url("marquee.html"))
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    for _ in range(400):
        p.evaluate("tick()")
        if _ % 20 == 0:
            time.sleep(0.05)          # let it adopt between bursts, as a real ticker would
    assert len(p.title()) < 450, len(p.title())
    assert p.evaluate("1 + 1") == 2


def test_fixed_name_holds_on_a_page_that_decorates_titles(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("spa.html"))
    tid = tab_id(sw, url("spa.html"))
    sw_apply(sw, tid, {"title": "Mail", "color": None})
    p.evaluate("route('Mailbox of Mallory')")      # contains "Mail" but is a new page title
    assert wait_title(p, "Mail")


def test_early_injection_waits_for_the_pages_own_title(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    p.goto(url("slowhead.html"))
    assert wait_title(p, "P · Late Title")
    assert p.evaluate("document.querySelectorAll('title').length") == 1


def test_rename_lands_while_a_slow_page_is_still_loading(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    p.goto(url("slow.html"), wait_until="commit")
    assert poll(lambda: tab_prop(sw, tid, "title") == "P · Slow Console", timeout=3)
    assert tab_prop(sw, tid, "status") == "loading"      # renamed 3+ seconds before load finishes


def test_newer_keeper_takes_over_from_the_1_1_0_keeper(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("spa.html"))
    tid = tab_id(sw, url("spa.html"))
    # What 1.1.0 leaves in a page when the extension is updated while the tab is open.
    sw.evaluate(
        """async (id) => {
             await chrome.scripting.executeScript({target: {tabId: id}, files: ['old-keeper.js']});
             await chrome.scripting.executeScript({target: {tabId: id},
               func: () => window.__tabtint.set({template: 'OLD · {title}', iconHref: null})}); }""", tid)
    assert p.title() == "OLD · SPA Home"
    sw_apply(sw, tid, {"title": "NEW · {title}", "color": "red", "favicon": True, "useGroup": False})
    assert p.title() == "NEW · SPA Home"
    assert keeper_info(sw, tid)["v"] == 2
    p.evaluate("route('Inbox')")
    assert wait_title(p, "NEW · Inbox")
    time.sleep(0.3)
    assert p.title() == "NEW · Inbox"            # the old keeper's observer is gone
    assert tinted(p)
    sw_clear(sw, tid)                            # and clearing still works
    assert p.title() == "Inbox"


def test_clear_turns_off_a_1_1_0_keeper_too(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw.evaluate(
        """async (id) => {
             await chrome.scripting.executeScript({target: {tabId: id}, files: ['old-keeper.js']});
             await chrome.scripting.executeScript({target: {tabId: id},
               func: () => window.__tabtint.set({template: 'OLD · {title}', iconHref: null})}); }""", tid)
    sw_clear(sw, tid)
    assert p.title() == "Alpha Console"


# ---------------- keeper: favicon ----------------

def test_favicon_is_identical_after_reload(granted):
    # 1.1.0 read tab.favIconUrl at "complete", which is often still empty, and
    # showed a letter tile after a reload instead of the tinted site icon.
    ctx, sw, _ = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "", "color": "orange", "useGroup": False, "favicon": True})
    first = tinted(p)
    assert first and keeper_info(sw, tid)["icon"] == "page"
    assert near(pixel(first, 24, 24), ORANGE)            # the dot
    assert near(pixel(first, 16, 16), (255, 255, 255))   # the site icon underneath
    for _ in range(3):
        p.reload()
        assert poll(lambda: tinted(p, 0.2) == first), "favicon changed after a reload"


def test_recoloring_a_letter_tile_redraws_the_tile(granted):
    ctx, sw, _ = granted
    state = {"title": "", "useGroup": False, "favicon": True}
    p = open_page(ctx, url("noicon.html"))
    tid = tab_id(sw, url("noicon.html"))
    sw_apply(sw, tid, {**state, "color": "orange"})
    a = tinted(p)
    assert a and keeper_info(sw, tid)["icon"] == "tile"
    assert near(pixel(a, 5, 16), ORANGE)
    sw_apply(sw, tid, {**state, "color": "green"})
    b = different_from(p, a)
    assert b and near(pixel(b, 5, 16), GREEN) and near(pixel(b, 24, 24), GREEN)


def test_svg_favicon_is_tinted_not_replaced(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("svgicon.html"))
    tid = tab_id(sw, url("svgicon.html"))
    sw_apply(sw, tid, {"title": "", "color": "red", "useGroup": False, "favicon": True})
    d = tinted(p)
    assert d and keeper_info(sw, tid)["icon"] == "page"
    assert near(pixel(d, 16, 16), (255, 255, 255))       # the SVG's white circle
    assert near(pixel(d, 3, 16), (34, 187, 119))         # the SVG's green square, edge to edge
    assert near(pixel(d, 24, 24), RED)


def test_page_swapping_its_icon_gets_the_new_icon_tinted(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("dynicon.html"))
    tid = tab_id(sw, url("dynicon.html"))
    sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})
    first = tinted(p)
    assert first
    p.evaluate("swapIcon('/fav2.png')")          # page finds "the" icon link (ours) and repoints it
    second = different_from(p, first)
    assert second and near(pixel(second, 2, 2), (200, 30, 30)) and near(pixel(second, 24, 24), BLUE)
    p.evaluate("swapOwn('/fav.png')")            # page updates its own, now detached, link element
    assert poll(lambda: tinted(p, 0.2) == first)
    sw_clear(sw, tid)                            # clearing gives the page its own link back
    assert icon_hrefs(p) == [f"http://localhost:{PORT}/fav.png"]


def test_cross_origin_icon_without_cors_falls_back_to_a_letter_tile(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("crossicon.html"))
    tid = tab_id(sw, url("crossicon.html"))
    sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})
    d = tinted(p)
    assert d and keeper_info(sw, tid)["icon"] == "tile"
    assert near(pixel(d, 5, 16), BLUE)


def test_tint_works_where_the_sites_csp_allows_data_images(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("csp-data.html"))
    tid = tab_id(sw, url("csp-data.html"))
    sw_apply(sw, tid, {"title": "CSP · {title}", "color": "green", "useGroup": False, "favicon": True})
    assert p.title() == "CSP · CSP allows data"
    assert tinted(p) and keeper_info(sw, tid)["icon"] == "page"


@pytest.mark.expects_errors            # the browser logs the one refused attempt
def test_site_that_refuses_the_tinted_icon_gets_its_own_icon_back(granted):
    # Found by the browser's own error log: with "img-src 'self'" the tinted data:
    # icon is refused. No event tells the page; the tab simply never takes the icon.
    ctx, sw, ext_id = granted
    own = [f"http://localhost:{PORT}/fav.png"]
    state = {"title": "CSP · {title}", "color": "green", "useGroup": False, "favicon": True}
    p = open_page(ctx, url("csp.html"))
    tid = tab_id(sw, url("csp.html"))
    r = sw_apply(sw, tid, state)
    assert p.title() == "CSP · Strict CSP" and r["iconBlocked"] is False      # first try: not known yet
    assert poll(lambda: keeper_info(sw, tid)["icon"] == "blocked", timeout=8)
    assert icon_hrefs(p) == own                                              # the page's own link is back
    refused_once = len(browser_report(ctx, ext_id)["runtimeErrors"])
    assert refused_once == 1
    # The worker remembers the site: after a reload it does not try again.
    p.reload()
    assert wait_title(p, "CSP · Strict CSP")
    time.sleep(0.5)
    assert icon_hrefs(p) == own
    assert sw_apply(sw, tid, state)["iconBlocked"] is True
    time.sleep(0.5)
    assert len(browser_report(ctx, ext_id)["runtimeErrors"]) == refused_once  # no second refused load
    popup = open_popup(ctx, ext_id, tid)
    assert "doesn't accept a tinted icon" in popup.text_content("#warn")
    assert not popup.is_enabled("#favicon")


def test_a_healthy_tint_is_never_judged_refused(granted):
    # The check that catches refused icons must not misfire on normal pages,
    # including one that swaps its icon around the time of the check.
    ctx, sw, _ = granted
    p = open_page(ctx, url("dynicon.html"))
    tid = tab_id(sw, url("dynicon.html"))
    sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})
    first = tinted(p)
    time.sleep(2.3)
    p.evaluate("swapIcon('/fav2.png')")
    time.sleep(3.0)                               # past both checks
    info = keeper_info(sw, tid)
    assert info["icon"] == "page" and tinted(p) and tinted(p) != first
    assert sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})["iconBlocked"] is False


def test_favicon_fight_does_not_hang_the_page(granted):
    ctx, sw, _ = granted
    p = open_page(ctx, url("iconfight.html"))
    p.set_default_timeout(5000)
    tid = tab_id(sw, url("iconfight.html"))
    sw_apply(sw, tid, {"title": "", "color": "red", "useGroup": False, "favicon": True})
    time.sleep(1.5)
    assert p.evaluate("1 + 1") == 2
    assert p.evaluate("window.iconFights") < 400
    assert keeper_info(sw, tid)["contested"] is True


def test_category_colored_favicon_survives_reload(granted):
    ctx, sw, _ = granted
    page = open_page(ctx, url("spa.html"))
    tid = tab_id(sw, url("spa.html"))
    c = cat(sw, name="Clients", color="green")
    assign(sw, [tid], c["id"])
    sw_apply(sw, tid, {"title": "", "color": None, "favicon": True, "useGroup": False})
    first = tinted(page)
    assert first and near(pixel(first, 24, 24), GREEN)
    page.reload()
    assert poll(lambda: tinted(page, 0.2) == first)


# ---------------- groups and windows ----------------

def test_grouping_never_moves_a_tab_to_the_focused_window(granted):
    # tabs.group() without a window creates the group in the focused window and
    # drags the tab along. 1.1.0 did that for every tab styled in the background.
    ctx, sw, _ = granted
    w1 = new_window(sw)
    t1 = mk_tab(sw, A, w1)
    w2 = new_window(sw)
    sw.evaluate("w => chrome.windows.update(w, {focused: true})", w2)
    sw_apply(sw, t1, {"title": "", "color": "red", "useGroup": True})
    assert tab_prop(sw, t1, "windowId") == w1 and group(sw, t1)["color"] == "red"
    set_rules(sw, [RULE])
    t2 = mk_tab(sw, B, w1)                       # a site-rule tab loading in the background window
    assert poll(lambda: (group(sw, t2) or {}).get("color") == "cyan")
    assert tab_prop(sw, t2, "windowId") == w1


def test_rule_tabs_loading_together_end_up_in_one_group(granted):
    ctx, sw, _ = granted
    set_rules(sw, [RULE])
    w = new_window(sw)
    urls = [A, B, A + "?2", B + "?2", A + "?3", B + "?3"]
    ids = sw.evaluate(
        """async ([w, urls]) => (await Promise.all(urls.map(
             u => chrome.tabs.create({url: u, windowId: w, active: false})))).map(t => t.id)""", [w, urls])
    assert poll(lambda: all((group(sw, t) or {}).get("color") == "cyan" for t in ids), timeout=8)
    assert len({group(sw, t)["id"] for t in ids}) == 1


def test_rule_leaves_a_tab_in_the_users_own_group(granted):
    ctx, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    gid = sw.evaluate(
        """async ([t, w]) => { const g = await chrome.tabs.group({tabIds: [t], createProperties: {windowId: w}});
             await chrome.tabGroups.update(g, {title: 'mine', color: 'blue'}); return g; }""", [t, w])
    set_rules(sw, [RULE])
    sw.evaluate("() => __tabtintTest.sweep()")
    assert poll(lambda: tab_prop(sw, t, "title") == "LOCAL · Alpha Console")   # renamed...
    g = group(sw, t)
    assert g["id"] == gid and g["color"] == "blue" and g["title"] == "mine"   # ...but not regrouped


def test_clear_takes_one_rule_tab_out_and_leaves_the_rest(granted):
    ctx, sw, _ = granted
    set_rules(sw, [RULE])
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    assert poll(lambda: (group(sw, t1) or {}).get("color") == "cyan" and (group(sw, t2) or {}).get("color") == "cyan")
    sw_clear(sw, t1)
    assert group(sw, t1) is None and group(sw, t2)["color"] == "cyan"
    assert tab_prop(sw, t1, "title") == "Alpha Console"
    sw.evaluate("id => chrome.tabs.reload(id)", t1)
    time.sleep(1.0)
    assert group(sw, t1) is None and tab_prop(sw, t1, "title") == "Alpha Console"   # stays cleared


# ---------------- the popup's single apply message ----------------

STATE = {"title": "X · {title}", "color": None, "useGroup": False, "favicon": False, "label": ""}


def test_apply_message_files_renames_saves_the_rule_and_reaches_open_tabs(granted):
    # One message does everything, so it completes even if the popup has closed
    # (a permission prompt can take its focus).
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    c = cat(sw, name="Clients", color="purple")
    res = message(ext_page(ctx, ext_id), {
        "type": "popup:apply", "tabId": t1, "state": STATE,
        "categoryId": c["id"], "categoryChanged": True, "ruleHost": "localhost"})
    assert res["ok"] and res["ruleSaved"]
    assert tab_prop(sw, t1, "title") == "X · Alpha Console" and group(sw, t1)["title"] == "Clients"
    # "Apply to every tab on localhost" reached the tab that was already open, with no reload.
    assert poll(lambda: tab_prop(sw, t2, "title") == "X · Bravo")
    assert poll(lambda: (group(sw, t2) or {}).get("title") == "Clients")
    assert group(sw, t1)["id"] == group(sw, t2)["id"]


def test_rule_without_site_access_is_saved_but_listed_as_off(minimal):
    ctx, sw, ext_id = minimal
    page = ext_page(ctx, ext_id)
    message(page, {"type": "rules:save", "rule": {"host": "example.org", **STATE}})
    rules = message(page, {"type": "rules:list"})
    assert [(r["host"], r["active"]) for r in rules] == [("example.org", False)]
    tid = sw.evaluate("async () => (await chrome.tabs.query({}))[0].id")
    popup = ctx.new_page()
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={tid}")
    popup.wait_for_selector("#rules li.off", state="attached")
    assert popup.locator("#rules li.off button", has_text="allow").count() == 1


def test_rule_with_site_access_is_listed_as_on(granted):
    ctx, sw, ext_id = granted
    page = ext_page(ctx, ext_id)
    message(page, {"type": "rules:save", "rule": {"host": "*.example.org", **STATE}})
    assert [r["active"] for r in message(page, {"type": "rules:list"})] == [True]


# ---------------- popup UI ----------------

def open_popup(ctx, ext_id, tid):
    popup = ctx.new_page()
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={tid}")
    popup.wait_for_selector("#swatches .sw")
    return popup


def test_popup_is_not_held_up_by_a_page_that_is_still_loading(granted):
    ctx, sw, ext_id = granted
    p = ctx.new_page()
    p.goto(url("slow.html"), wait_until="commit")
    tid = poll(lambda: tab_id(sw, url("slow.html")))
    popup = ctx.new_page()
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={tid}")
    popup.wait_for_selector("#swatches .sw", timeout=2500)      # 1.1.0 waited for the full load
    assert tab_prop(sw, tid, "status") == "loading"
    assert popup.is_enabled("#title")


def test_popup_on_a_pinned_tab_turns_group_options_off(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    sw.evaluate("id => chrome.tabs.update(id, {pinned: true})", t)
    cat(sw, name="Clients")
    popup = open_popup(ctx, ext_id, t)
    assert not popup.is_enabled("#useGroup") and not popup.is_enabled("#category")
    assert "Pinned" in popup.text_content("#catNote")
    popup.fill("#title", "PIN · {title}")
    popup.click(".sw[data-color=red]")
    popup.click("#apply")
    assert poll(lambda: "Applied" in popup.text_content("#status"))
    assert tab_prop(sw, t, "pinned") is True and tab_prop(sw, t, "title") == "PIN · Alpha Console"


def test_popup_explains_a_browser_page_and_still_colors_it(granted):
    ctx, sw, ext_id = granted
    tid = sw.evaluate("async () => (await chrome.tabs.create({url: 'chrome://version', active: false})).id")
    time.sleep(0.5)
    popup = open_popup(ctx, ext_id, tid)
    assert "Browser pages can't be renamed" in popup.text_content("#warn")
    assert not popup.is_enabled("#title") and not popup.is_enabled("#favicon")
    popup.click(".sw[data-color=pink]")
    popup.click("#apply")
    assert poll(lambda: "Applied" in popup.text_content("#status"))
    assert group_of(sw, tid)["color"] == "pink"


def test_popup_says_when_a_page_fights_the_rename(granted):
    ctx, sw, ext_id = granted
    p = open_page(ctx, url("fight.html"))
    tid = tab_id(sw, url("fight.html"))
    sw_apply(sw, tid, {"title": "P · {title}", "color": None})
    time.sleep(0.3)
    popup = open_popup(ctx, ext_id, tid)
    assert "keeps resetting" in popup.text_content("#warn")


def test_popup_shows_what_is_live_after_the_worker_lost_its_notes(granted):
    # An extension update or reload wipes storage.session while renamed tabs stay renamed.
    ctx, sw, ext_id = granted
    target = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw_apply(sw, tid, {"title": "LIVE · {title}", "color": "red", "favicon": True, "useGroup": False})
    assert tinted(target)
    sw.evaluate("id => chrome.storage.session.remove('tab:' + id)", tid)
    popup = open_popup(ctx, ext_id, tid)
    assert popup.input_value("#title") == "LIVE · {title}"
    assert popup.get_attribute(".sw[data-color=red]", "aria-checked") == "true"
    popup.click("#clear")
    assert poll(lambda: popup.text_content("#status").startswith("Cleared"))
    assert target.title() == "Alpha Console"


def test_site_scope_choices(granted):
    ctx, _, ext_id = granted
    page = ext_page(ctx, ext_id)
    f = lambda h: page.evaluate("h => import('./shared.js').then(m => m.scopeOptions(h))", h)
    assert f("portal.azure.com") == ["portal.azure.com", "*.portal.azure.com", "*.azure.com"]
    assert f("example.com") == ["example.com", "*.example.com"]
    assert f("app.example.co.uk") == ["app.example.co.uk", "*.app.example.co.uk", "*.example.co.uk"]
    assert f("example.co.uk") == ["example.co.uk", "*.example.co.uk"]        # never "*.co.uk"
    assert f("localhost") == ["localhost"] and f("10.1.2.3") == ["10.1.2.3"] and f("") == []


# ---------------- sidebar ----------------

def open_panel(ctx, ext_id, win):
    page = ctx.new_page()
    page.goto(f"chrome-extension://{ext_id}/sidepanel.html?window={win}")
    page.wait_for_selector("#tree .section-label")
    return page


def test_sidebar_keeps_typed_text_when_the_tree_redraws(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    cat(sw, name="Alpha")
    cat(sw, name="Beta")
    panel = open_panel(ctx, ext_id, w)
    rows = panel.locator("section.cat:not(.sub):not(.plain) > .row")
    rows.nth(1).hover()
    rows.nth(1).locator("button", has_text="del").click()        # arms a 3 s timer that redraws the tree
    rows.nth(0).locator(".name").dblclick()
    panel.keyboard.press("Control+A")
    panel.keyboard.type("Half typed")
    time.sleep(3.4)                                              # the timer fired and redrew everything
    assert panel.input_value("input.rename") == "Half typed"
    panel.keyboard.type(" name")
    panel.keyboard.press("Enter")
    assert poll(lambda: [c["name"] for c in call(sw, "getCats")] == ["Half typed name", "Beta"])


def test_sidebar_tab_rows_work_from_the_keyboard(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    panel = open_panel(ctx, ext_id, w)
    row = panel.locator(f"li[data-tab-id='{t}']")
    row.focus()
    panel.keyboard.press("Enter")
    assert poll(lambda: tab_prop(sw, t, "active") is True)


# ---------------- self-test page ----------------

def run_selftest(ctx, ext_id, query=""):
    page = ctx.new_page()
    page.goto(f"chrome-extension://{ext_id}/selftest.html{query}")
    page.click("#run")
    assert poll(lambda: page.get_attribute("#summary", "data-done"), timeout=45), page.text_content("#results")
    rows = page.evaluate(
        """[...document.querySelectorAll('#results li:not(.section)')].map(
             li => [li.className, li.children[1].textContent, li.querySelector('.detail')?.textContent ?? ''])""")
    return page, rows


def test_selftest_passes_and_leaves_nothing_behind(granted):
    ctx, sw, ext_id = granted
    target = open_page(ctx, A)
    tid = tab_id(sw, A)
    page, rows = run_selftest(ctx, ext_id, f"?tab={tid}")
    assert [r for r in rows if r[0] == "fail"] == [], rows
    passed = [r[1] for r in rows if r[0] == "pass"]
    for must in ["Rename with a template", "Tinted favicon", "Tab strip shows the new title",
                 "Tab strip shows the tinted favicon", "Collapse and expand",
                 "A group that reappears with a category's title is recognised",
                 "Delete the category → tabs are ungrouped, not closed"]:
        assert must in passed, (must, rows)
    assert "All checks passed" in page.text_content("#summary")
    # Nothing left behind.
    assert target.title() == "Alpha Console"
    assert icon_hrefs(target) == [f"http://localhost:{PORT}/fav.png"]
    assert call(sw, "getCats") == []
    urls = sw.evaluate("async () => (await chrome.tabs.query({})).map(t => t.url)")
    assert not any("selftest-tab.html" in (u or "") for u in urls)
    assert sw.evaluate("async () => (await chrome.tabGroups.query({})).length") == 0


def test_selftest_runs_in_the_shipping_build_without_a_website_tab(minimal):
    ctx, sw, ext_id = minimal
    page, rows = run_selftest(ctx, ext_id)
    assert [r for r in rows if r[0] == "fail"] == [], rows
    assert any(r[0] == "skip" and r[1] == "Rename and tint a website tab" for r in rows)


# ---------------- rules: specificity and editing ----------------

def test_exact_host_rule_beats_a_wildcard_of_the_same_length(granted):
    ctx, sw, _ = granted
    base = {"color": None, "useGroup": False, "favicon": False, "label": ""}
    # Wildcard listed last on purpose: 1.1.0 compared raw string lengths and let list order decide ties.
    set_rules(sw, [{"id": "exact", "host": "localhost", "title": "EXACT · {title}", **base},
                   {"id": "wild", "host": "*.localhost", "title": "WILD · {title}", **base}])
    p = open_page(ctx, A)
    assert wait_title(p, "EXACT · Alpha Console")
    set_rules(sw, [{"id": "wild", "host": "*.localhost", "title": "WILD · {title}", **base},
                   {"id": "exact", "host": "localhost", "title": "EXACT · {title}", **base}])
    p.reload()
    assert wait_title(p, "EXACT · Alpha Console")


def test_editing_a_rule_recolors_its_group_in_place(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    page = ext_page(ctx, ext_id)
    rule = {"host": "localhost", "title": "", "color": "cyan", "useGroup": True, "favicon": False, "label": "local"}
    message(page, {"type": "rules:save", "rule": rule})
    assert poll(lambda: (group(sw, t1) or {}).get("color") == "cyan" and (group(sw, t2) or {}).get("color") == "cyan")
    gid = group(sw, t1)["id"]
    message(page, {"type": "rules:save", "rule": {**rule, "color": "orange", "label": "edited"}})
    assert poll(lambda: (group(sw, t1) or {}).get("color") == "orange")
    g1, g2 = group(sw, t1), group(sw, t2)
    assert g1["id"] == g2["id"] == gid and g1["title"] == "edited"     # same group, not a new one
    rules = message(page, {"type": "rules:list"})
    assert len(rules) == 1
    message(page, {"type": "rules:delete", "id": rules[0]["id"]})       # deleting releases the open tabs at once
    assert poll(lambda: group(sw, t1) is None and group(sw, t2) is None)


def test_tint_uses_the_icon_whose_media_query_matches(granted):
    # Sites ship light/dark icon variants as two <link media=...> elements.
    ctx, sw, _ = granted
    p = open_page(ctx, url("mediaicon.html"))
    tid = tab_id(sw, url("mediaicon.html"))
    sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})
    d = tinted(p)
    assert d and near(pixel(d, 16, 16), (255, 255, 255))       # fav.png (white disc), not fav2.png
    sw_clear(sw, tid)
    assert len(icon_hrefs(p)) == 2                             # both of the page's links are back


# ---------------- what the browser itself reports ----------------

from conftest import browser_report  # noqa: E402


@pytest.mark.expects_errors
def test_the_error_detector_itself_works(minimal):
    # Every other test ends by asserting the browser recorded no errors for the
    # extension. Prove that check can fail: throw in the worker and look for it.
    ctx, sw, ext_id = minimal
    sw.evaluate("() => __tabtintTest.canary()")
    time.sleep(0.5)
    errors = " | ".join(browser_report(ctx, ext_id)["runtimeErrors"])
    assert "canary-uncaught" in errors and "canary-rejection" in errors, errors


def test_browser_accepts_the_manifest_and_registers_both_shortcuts(minimal):
    ctx, sw, ext_id = minimal
    r = browser_report(ctx, ext_id)
    assert r["installWarnings"] == [] and r["manifestErrors"] == []
    assert ["_execute_action", "Alt+Shift+K", True] in r["commands"]
    assert ["open-sidebar", "Alt+Shift+L", True] in r["commands"]
    # The only install-time permission warning. "Read your browsing history" (tabs)
    # is optional and asked for later, from the sidebar.
    assert r["warnings"] == ["View and manage your tab groups"]


def test_sidebar_and_popup_load_nothing_they_are_not_allowed_to(granted):
    # Browser pages report chrome:// favicons; an extension page that tries to show
    # one logs "Not allowed to load local resource". The fixture fails on any logged error.
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t = sw.evaluate("async (w) => (await chrome.tabs.create({url: 'chrome://version', windowId: w, active: false})).id", w)
    time.sleep(0.5)
    panel = open_panel(ctx, ext_id, w)
    assert panel.locator(f"li[data-tab-id='{t}'] .noicon").count() == 1
    open_popup(ctx, ext_id, t)
    time.sleep(0.3)


def test_sidebar_refresh_does_not_eat_a_click_in_progress(granted):
    # Tab events redraw the tree all the time. 1.1.0 swapped the DOM between a
    # mouse-down and its mouse-up, so the click landed on nothing.
    ctx, sw, ext_id = granted
    w = new_window(sw)
    cat(sw, name="Alpha")
    panel = open_panel(ctx, ext_id, w)
    row = panel.locator("section.cat:not(.sub):not(.plain) > .row")
    row.hover()
    box = row.locator("button", has_text="rename").bounding_box()
    panel.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    panel.mouse.down()
    cat(sw, name="Arrives mid-click")          # new data while the button is held down
    time.sleep(0.5)
    panel.mouse.up()
    panel.wait_for_selector("input.rename", timeout=3000)          # the click registered
    panel.keyboard.press("Escape")
    assert poll(lambda: panel.locator("section.cat:not(.sub):not(.plain)").count() == 2)   # and the new data shows up


def test_sidebar_refresh_does_not_lose_a_drag_in_progress(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    c = cat(sw, name="Alpha")
    panel = open_panel(ctx, ext_id, w)
    src = panel.locator(f"li[data-tab-id='{t}']").bounding_box()
    dst = panel.locator("section.cat:not(.sub):not(.plain) > .row").bounding_box()
    panel.mouse.move(src["x"] + 40, src["y"] + src["height"] / 2)
    panel.mouse.down()
    cat(sw, name="Arrives mid-drag")
    time.sleep(0.5)
    panel.mouse.move(src["x"] + 50, src["y"] + src["height"] / 2 - 6, steps=4)
    panel.mouse.move(dst["x"] + 60, dst["y"] + dst["height"] / 2, steps=8)
    panel.mouse.up()
    assert poll(lambda: (group(sw, t) or {}).get("title") == "Alpha")


def test_popup_points_out_a_tab_renamed_by_the_previous_version(granted):
    ctx, sw, ext_id = granted
    p = open_page(ctx, A)
    tid = tab_id(sw, A)
    sw.evaluate(
        """async (id) => {
             await chrome.scripting.executeScript({target: {tabId: id}, files: ['old-keeper.js']});
             await chrome.scripting.executeScript({target: {tabId: id},
               func: () => window.__tabtint.set({template: 'OLD · {title}', iconHref: null})}); }""", tid)
    popup = open_popup(ctx, ext_id, tid)
    assert "before TabTint was last updated" in popup.text_content("#warn")
    popup.click("#clear")
    assert poll(lambda: p.title() == "Alpha Console")


# ---------------- the keeper must not weaken a page's own policy ----------------

from conftest import Handler  # noqa: E402


@pytest.mark.expects_errors            # the browser logs the refused data: tile
def test_keeper_never_fetches_an_icon_the_browser_refused(granted):
    # Image loads from an injected script bypass the page's CSP. If the keeper loaded
    # whatever <link rel="icon"> names, markup injected into a locked-down page could
    # reach an outside server through TabTint. It may only load icons the browser has
    # already shown for the tab.
    ctx, sw, _ = granted
    Handler.hits.clear()
    p = open_page(ctx, url("csp-leak.html"))
    tid = tab_id(sw, url("csp-leak.html"))
    assert tab_prop(sw, tid, "favIconUrl") in (None, "")          # the browser itself refused it
    sw_apply(sw, tid, {"title": "L · {title}", "color": "red", "useGroup": False, "favicon": True})
    time.sleep(3.0)                                               # past the keeper's waiting period
    assert p.title() == "L · Locked down"
    assert keeper_info(sw, tid)["icon"] == "tile"                 # fell back without fetching anything
    p.evaluate("""() => { const l = document.createElement('link'); l.rel = 'icon';
                          l.href = 'http://127.0.0.1:8765/leak2.png?secret=2'; document.head.appendChild(l); }""")
    time.sleep(3.0)
    leaked = [h for h in Handler.hits if ".png" in h and "leak" in h]
    assert leaked == [], leaked


def test_page_with_several_icon_sizes_gets_the_one_the_browser_chose(granted):
    # The keeper may only use an icon the browser has shown, so its own guess at
    # "which link" must give way to the browser's pick. Otherwise it would wait for
    # the wrong file and end up with a letter tile.
    ctx, sw, _ = granted
    p = open_page(ctx, url("multiicon.html"))
    tid = tab_id(sw, url("multiicon.html"))
    time.sleep(0.5)
    chosen = tab_prop(sw, tid, "favIconUrl")
    assert chosen and "/fav" in chosen

    def ours():
        # Our link is the only rel~="icon" link (the touch icon is not one and stays).
        return p.evaluate("""() => {
            const icons = [...document.querySelectorAll('link')].filter(l => /(^|\\s)icon(\\s|$)/i.test(l.rel));
            return icons.length === 1 && icons[0].dataset.tabtint ? icons[0].href : null; }""")

    sw_apply(sw, tid, {"title": "", "color": "blue", "useGroup": False, "favicon": True})
    first = poll(ours)
    assert first and keeper_info(sw, tid)["icon"] == "page"
    centre = (255, 255, 255) if chosen.endswith("/fav.png") else (255, 255, 0)     # centre pixel of each test icon
    assert near(pixel(first, 16, 16), centre)
    for _ in range(2):
        p.reload()
        assert poll(lambda: ours() == first, timeout=6), keeper_info(sw, tid)
    sw_clear(sw, tid)
    assert len(icon_hrefs(p)) == 3                 # the page's two icon links are back, the touch icon never left
