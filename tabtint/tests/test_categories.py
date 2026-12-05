"""Category / sub-category tests (native group mapping + side panel UI)."""
import time

import pytest

from conftest import PORT
from test_tabtint import sw_apply, open_page, icon_hrefs, poll, tinted, SPA

A = f"http://localhost:{PORT}/a.html"
B = f"http://localhost:{PORT}/b.html"


# ---------------- helpers ----------------

def new_window(sw):
    return sw.evaluate("async () => (await chrome.windows.create({url: 'about:blank'})).id")


def mk_tab(sw, url, win):
    return sw.evaluate(
        """async ([u, w]) => {
             const t = await chrome.tabs.create({url: u, windowId: w, active: false});
             for (let i = 0; i < 100; i++) {
               if ((await chrome.tabs.get(t.id)).status === 'complete') break;
               await new Promise(r => setTimeout(r, 50));
             }
             return t.id; }""",
        [url, win],
    )


def cat(sw, **kw):
    return sw.evaluate("c => __tabtintTest.cats.create(c)", kw)


def call(sw, fn, *args):
    return sw.evaluate(f"a => __tabtintTest.cats.{fn}(...a)", list(args))


def assign(sw, tab_ids, cat_id):
    return call(sw, "assign", tab_ids, cat_id)


def group(sw, tid):
    return sw.evaluate(
        """async (id) => { const t = await chrome.tabs.get(id);
             if (t.groupId === -1) return null;
             // Group can vanish between the two calls (ungroup in flight): report "unknown".
             const g = await chrome.tabGroups.get(t.groupId).catch(() => null);
             if (!g) return {};
             return {id: g.id, title: g.title, color: g.color, collapsed: g.collapsed}; }""",
        tid,
    )


def layout(sw, win):
    """Group title per tab, in tab-strip order (None = ungrouped)."""
    return sw.evaluate(
        """async (w) => {
             const tabs = await chrome.tabs.query({windowId: w});
             const out = [];
             for (const t of tabs) out.push(t.groupId === -1 ? null : (await chrome.tabGroups.get(t.groupId)).title);
             return out; }""",
        win,
    )


def mapped(sw, gid):
    return sw.evaluate("async (g) => (await __tabtintTest.cats.categoryOfGroup(g))?.id ?? null", gid)


def settle(sw):
    # Let queued onUpdated/onRemoved handlers in the worker drain.
    time.sleep(0.3)
    sw.evaluate("() => __tabtintTest.cats.getCats()")


# ---------------- native group mapping ----------------

def test_subcategory_title_and_inherited_color(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    clients = cat(sw, name="Clients", color="blue")
    fis = cat(sw, name="FIS", parentId=clients["id"])
    assert fis["color"] is None  # children inherit by default
    assign(sw, [t], fis["id"])
    g = group(sw, t)
    assert g["title"] == "Clients › FIS" and g["color"] == "blue"


def test_child_override_and_parent_recolor_propagation(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients", color="blue")
    inherit = cat(sw, name="FIS", parentId=p["id"])
    own = cat(sw, name="Carta", parentId=p["id"], color="orange")
    assign(sw, [t1], inherit["id"])
    assign(sw, [t2], own["id"])
    call(sw, "update", p["id"], {"color": "green"})
    assert group(sw, t1)["color"] == "green"   # inherited -> follows parent
    assert group(sw, t2)["color"] == "orange"  # override -> untouched
    call(sw, "update", own["id"], {"color": None})  # back to inherit
    assert group(sw, t2)["color"] == "green"


def test_family_groups_are_adjacent_and_ordered(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2, t3, t4 = (mk_tab(sw, A, w) for _ in range(4))
    clients = cat(sw, name="Clients", color="blue")
    fis = cat(sw, name="FIS", parentId=clients["id"])
    carta = cat(sw, name="Carta", parentId=clients["id"])
    personal = cat(sw, name="Personal", color="pink")
    assign(sw, [t1], fis["id"])
    assign(sw, [t2], personal["id"])
    assign(sw, [t3], carta["id"])      # must land next to FIS, not after Personal
    assign(sw, [t4], clients["id"])    # parent's own group goes first in the family
    assert layout(sw, w) == [None, "Clients", "Clients › FIS", "Clients › Carta", "Personal"]


def test_second_tab_joins_existing_group(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    c = cat(sw, name="Ops")
    assign(sw, [t1], c["id"])
    assign(sw, [t2], c["id"])
    assert group(sw, t1)["id"] == group(sw, t2)["id"]


def test_rename_parent_retitles_children(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients", color="blue")
    ch = cat(sw, name="FIS", parentId=p["id"])
    assign(sw, [t1], p["id"])
    assign(sw, [t2], ch["id"])
    call(sw, "update", p["id"], {"name": "Engagements"})
    assert group(sw, t1)["title"] == "Engagements"
    assert group(sw, t2)["title"] == "Engagements › FIS"
    settle(sw)
    # Our own retitle must not be mistaken for a user rename.
    assert mapped(sw, group(sw, t2)["id"]) == ch["id"]


def test_delete_parent_ungroups_family_but_keeps_tabs(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients")
    ch = cat(sw, name="FIS", parentId=p["id"])
    assign(sw, [t1], p["id"])
    assign(sw, [t2], ch["id"])
    call(sw, "remove", p["id"])
    assert group(sw, t1) is None and group(sw, t2) is None
    assert sw.evaluate("async (w) => (await chrome.tabs.query({windowId: w})).length", w) == 3
    assert call(sw, "getCats") == []


def test_collapse_family(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients")
    ch = cat(sw, name="FIS", parentId=p["id"])
    assign(sw, [t1], p["id"])
    assign(sw, [t2], ch["id"])
    call(sw, "setCollapsed", p["id"], True)
    assert group(sw, t1)["collapsed"] and group(sw, t2)["collapsed"]
    call(sw, "setCollapsed", p["id"], False)
    assert not group(sw, t1)["collapsed"] and not group(sw, t2)["collapsed"]


def test_reconcile_readopts_groups_by_title(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    p = cat(sw, name="Clients")
    ch = cat(sw, name="FIS", parentId=p["id"])
    assign(sw, [t1], ch["id"])
    gid = group(sw, t1)["id"]
    # Simulate a browser restart: group IDs are new, session mapping is gone.
    settle(sw)
    sw.evaluate("() => chrome.storage.session.remove('gmap')")
    call(sw, "reconcile")
    assert mapped(sw, gid) == ch["id"]
    assign(sw, [t2], ch["id"])
    assert group(sw, t2)["id"] == gid  # joined, didn't create a duplicate


def test_user_rename_releases_group(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1, t2 = mk_tab(sw, A, w), mk_tab(sw, B, w)
    c = cat(sw, name="Ops")
    assign(sw, [t1], c["id"])
    gid = group(sw, t1)["id"]
    sw.evaluate("g => chrome.tabGroups.update(g, {title: 'my own thing'})", gid)
    settle(sw)
    assert mapped(sw, gid) is None
    assign(sw, [t2], c["id"])
    assert group(sw, t2)["id"] != gid and group(sw, t2)["title"] == "Ops"


def test_closing_last_tab_unmaps_group(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t1 = mk_tab(sw, A, w)
    c = cat(sw, name="Ops")
    assign(sw, [t1], c["id"])
    gid = group(sw, t1)["id"]
    sw.evaluate("id => chrome.tabs.remove(id)", t1)
    settle(sw)
    assert sw.evaluate("() => chrome.storage.session.get('gmap')")["gmap"].get(str(gid)) is None


def test_multi_window_one_group_each(granted):
    _, sw, _ = granted
    w1, w2 = new_window(sw), new_window(sw)
    t1, t2 = mk_tab(sw, A, w1), mk_tab(sw, B, w2)
    c = cat(sw, name="Ops")
    r = assign(sw, [t1, t2], c["id"])
    assert len(r["groupIds"]) == 2
    g1, g2 = group(sw, t1), group(sw, t2)
    assert g1["id"] != g2["id"] and g1["title"] == g2["title"] == "Ops"
    assert sw.evaluate("async (id) => (await chrome.tabs.get(id)).windowId", t2) == w2  # not dragged across


def test_pinned_tabs_are_skipped(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    sw.evaluate("id => chrome.tabs.update(id, {pinned: true})", t)
    c = cat(sw, name="Ops")
    r = assign(sw, [t], c["id"])
    assert r["skippedPinned"] == 1 and group(sw, t) is None


def test_remove_from_category(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    c = cat(sw, name="Ops")
    assign(sw, [t], c["id"])
    assign(sw, [t], None)
    assert group(sw, t) is None


def test_popup_color_never_recolors_a_category_group(granted):
    _, sw, _ = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    p = cat(sw, name="Clients", color="blue")
    assign(sw, [t], p["id"])
    sw_apply(sw, t, {"title": "", "color": "red", "useGroup": True, "label": "X"})
    g = group(sw, t)
    assert g["color"] == "blue" and g["title"] == "Clients"


def test_favicon_follows_category_color(granted):
    ctx, sw, _ = granted
    page = open_page(ctx, SPA)
    tid = sw.evaluate("async (u) => (await chrome.tabs.query({})).find(t => t.url === u).id", SPA)
    p = cat(sw, name="Clients", color="green")
    assign(sw, [tid], p["id"])
    r = sw_apply(sw, tid, {"title": "", "color": None, "favicon": True, "useGroup": False})
    assert r["titleApplied"] is True
    assert tinted(page)


@pytest.mark.parametrize("bad, msg", [
    ({"name": "   "}, "name is required"),
    ({"name": "Ops", "color": "teal"}, "color must be one of"),
])
def test_validation(granted, bad, msg):
    _, sw, _ = granted
    with pytest.raises(Exception, match=msg):
        cat(sw, **bad)


def test_structure_rules(granted):
    _, sw, _ = granted
    p = cat(sw, name="Clients")
    ch = cat(sw, name="FIS", parentId=p["id"])
    with pytest.raises(Exception, match="only two levels"):
        cat(sw, name="Deep", parentId=ch["id"])
    with pytest.raises(Exception, match="already exists"):
        cat(sw, name="fis", parentId=p["id"])
    cat(sw, name="FIS")  # same name at a different level is fine
    weird = cat(sw, name="A › B")
    assert "›" not in weird["name"]  # separator stays unambiguous


# ---------------- side panel UI ----------------

def open_panel(ctx, sw, ext_id, win):
    # Opened in the context's first window, so it isn't part of window `win`'s tree.
    page = ctx.new_page()
    page.goto(f"chrome-extension://{ext_id}/sidepanel.html?window={win}")
    return page


def test_sidepanel_end_to_end(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t1 = mk_tab(sw, A, w)
    panel = open_panel(ctx, sw, ext_id, w)
    panel.wait_for_selector("#tree .section-label")
    assert panel.locator(f"li[data-tab-id='{t1}'] .t").text_content() == "Alpha Console"

    # Create category + sub-category through the UI.
    panel.click("#addCat")
    panel.fill("#newCatName", "Clients")
    panel.press("#newCatName", "Enter")
    row = panel.locator("section.cat:not(.sub):not(.plain) > .row", has_text="Clients")
    row.wait_for()
    row.hover()
    row.locator("button", has_text="+sub").click()
    panel.keyboard.type("FIS")
    panel.keyboard.press("Enter")
    sub_row = panel.locator("section.sub > .row", has_text="FIS")
    sub_row.wait_for()

    # Drag the tab onto the sub-category.
    panel.drag_and_drop(f"li[data-tab-id='{t1}']", "section.sub > .row")
    assert poll(lambda: (group(sw, t1) or {}).get("title") == "Clients › FIS")
    poll(lambda: panel.locator(f"section.sub li[data-tab-id='{t1}']").count() == 1)
    assert panel.locator(f"section.sub li[data-tab-id='{t1}']").count() == 1

    # Rename parent inline.
    panel.locator("section.cat:not(.sub):not(.plain) > .row .name").dblclick()
    panel.fill("input.rename", "Engagements")
    panel.press("input.rename", "Enter")
    assert poll(lambda: (group(sw, t1) or {}).get("title") == "Engagements › FIS")

    # Recolor parent; sub inherits.
    panel.locator("section.cat:not(.sub):not(.plain) > .row .dot").click()
    panel.click(".swatches button[data-color=green]")
    assert poll(lambda: (group(sw, t1) or {}).get("color") == "green")

    # Two-click delete.
    top = panel.locator("section.cat:not(.sub):not(.plain) > .row")
    top.hover()
    top.locator("button", has_text="del").click()
    top.locator("button", has_text="confirm?").click()
    assert poll(lambda: group(sw, t1) is None)
    assert poll(lambda: panel.locator(".empty", has_text="No categories").count() == 1)


def test_sidepanel_live_updates_from_outside(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t1 = mk_tab(sw, A, w)
    panel = open_panel(ctx, sw, ext_id, w)
    panel.wait_for_selector("#tree .section-label")
    c = cat(sw, name="Ops")
    assign(sw, [t1], c["id"])
    assert poll(lambda: panel.locator(f"section.cat li[data-tab-id='{t1}']").count() == 1)


def test_sidepanel_filter(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    mk_tab(sw, A, w)
    mk_tab(sw, B, w)
    panel = open_panel(ctx, sw, ext_id, w)
    panel.wait_for_selector("li.tab")
    panel.fill("#filter", "bravo")
    assert poll(lambda: panel.locator("li.tab").count() == 1)
    assert panel.locator("li.tab .t").text_content() == "Bravo"


def test_sidepanel_asks_for_tabs_permission_when_missing(minimal):
    ctx, sw, ext_id = minimal
    w = new_window(sw)
    mk_tab(sw, A, w)
    panel = open_panel(ctx, sw, ext_id, w)
    panel.wait_for_selector("#tree .section-label")
    assert panel.locator("#perm").is_visible()


def test_popup_category_picker(granted):
    ctx, sw, ext_id = granted
    w = new_window(sw)
    t = mk_tab(sw, A, w)
    p = cat(sw, name="Clients", color="purple")
    ch = cat(sw, name="FIS", parentId=p["id"])
    popup = ctx.new_page()
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={t}")
    popup.wait_for_selector("#swatches .sw")
    assert popup.locator("#category option").all_text_contents() == ["— none —", "Clients", "Clients › FIS"]
    popup.select_option("#category", ch["id"])
    assert popup.locator("#colorField.disabled").count() == 1  # color comes from the category
    popup.fill("#title", "FIS · {title}")
    popup.click("#apply")
    assert poll(lambda: (group(sw, t) or {}).get("title") == "Clients › FIS")
    assert group(sw, t)["color"] == "purple"
    popup.reload()
    popup.wait_for_selector("#swatches .sw")
    assert popup.input_value("#category") == ch["id"]
    popup.select_option("#category", "")
    popup.click("#apply")
    assert poll(lambda: group(sw, t) is None)
