// In-browser self-test. Runs the extension's real code paths in whatever browser it
// is installed in (Chrome, Edge, any Chromium) and reports pass/fail per feature,
// so "does it work here?" has a one-click answer. Everything it creates is removed.
import { COLORS } from "./shared.js";

const $ = (id) => document.getElementById(id);
const qp = new URLSearchParams(location.search);
const targetTab = Number(qp.get("tab")) || null;      // the website tab the popup was opened on
const me = await chrome.tabs.getCurrent();
const counts = { pass: 0, fail: 0, skip: 0, info: 0 };
let log = [];

async function send(msg) {
  const r = await chrome.runtime.sendMessage(msg);
  if (r && r.ok === false) throw new Error(r.error);
  return r;
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms = 4000) {
  for (const end = Date.now() + ms; ; await wait(80)) {
    const v = await fn();
    if (v) return v;
    if (Date.now() > end) return null;
  }
}
function assert(cond, msg) { if (!cond) throw new Error(msg); }

function row(kind, name, detail = "") {
  counts[kind]++;
  const li = document.createElement("li");
  li.className = kind;
  const tag = document.createElement("span");
  tag.className = "tag";
  tag.textContent = kind.toUpperCase();
  const what = document.createElement("span");
  what.textContent = name;
  li.append(tag, what);
  if (detail) {
    const d = document.createElement("span");
    d.className = "detail";
    d.textContent = detail;
    li.append(d);
  }
  $("results").append(li);
  log.push(`${kind.toUpperCase().padEnd(4)}  ${name}${detail ? "  —  " + detail : ""}`);
}
function section(title) {
  const li = document.createElement("li");
  li.className = "section";
  li.textContent = title;
  $("results").append(li);
  log.push("", `[${title}]`);
}
async function check(name, fn) {
  try {
    const detail = await fn();
    row("pass", name, detail ?? "");
    return true;
  } catch (e) {
    row("fail", name, e?.message ?? String(e));
    return false;
  }
}

async function browserName() {
  const uad = navigator.userAgentData;
  let brands = uad?.brands ?? [];
  try { brands = (await uad.getHighEntropyValues(["fullVersionList"])).fullVersionList ?? brands; } catch {}
  const pick = (re) => brands.find((b) => re.test(b.brand));
  const b = pick(/Edge/i) ?? pick(/Google Chrome/i) ?? pick(/Chrom/i);
  return b ? `${b.brand} ${b.version} on ${uad?.platform ?? "?"}` : navigator.userAgent;
}

const groupOf = async (tabId) => {
  const t = await chrome.tabs.get(tabId);
  return t.groupId === -1 ? null : chrome.tabGroups.get(t.groupId);
};

// ---------- sections ----------

async function environment() {
  section("This browser");
  row("info", "Browser", await browserName());
  row("info", "TabTint version", chrome.runtime.getManifest().version);
  const apis = {
    "tabs.group": chrome.tabs?.group,
    "tabGroups.update": chrome.tabGroups?.update,
    "tabGroups.move": chrome.tabGroups?.move,
    "scripting.executeScript": chrome.scripting?.executeScript,
    "storage.session": chrome.storage?.session?.get,
    "sidePanel.open": chrome.sidePanel?.open,
    "commands.getAll": chrome.commands?.getAll,
    "permissions.request": chrome.permissions?.request,
  };
  const missing = Object.entries(apis).filter(([, f]) => typeof f !== "function").map(([n]) => n);
  if (missing.length) row("fail", "Extension APIs TabTint needs", `missing: ${missing.join(", ")}`);
  else row("pass", "Extension APIs TabTint needs", Object.keys(apis).join(", "));

  const cmds = await chrome.commands.getAll();
  for (const c of cmds) {
    const label = c.name === "_execute_action" ? "Shortcut: open TabTint" : "Shortcut: open the sidebar";
    if (c.shortcut) row("info", label, c.shortcut);
    else row("skip", label, "not assigned (another extension or the browser already uses the suggested key). Set one on the browser's extensions › keyboard shortcuts page.");
  }
  const perms = await chrome.permissions.getAll();
  row("info", "Site access granted so far", (perms.origins ?? []).join(", ") || "none (asked per site when you tick “Keep after reload” or add a site rule)");
  row("info", "May read every tab's title (sidebar)", perms.permissions?.includes("tabs") ? "yes" : "not yet (the sidebar shows an Allow button)");
}

async function keeper() {
  section("Rename and favicon — the same code TabTint injects into web pages");
  const k = window.__tabtint;
  if (!k) { row("fail", "Load keeper.js", "window.__tabtint is missing"); return; }
  const original = document.title;
  const stripSees = async (get, want) => {
    const t = await chrome.tabs.get(me.id);
    if (get(t) === undefined) return "set in the page (the tab strip value is not readable from here)";
    assert(await until(async () => want(get(await chrome.tabs.get(me.id)))), "the tab strip did not follow the page");
    return null;
  };
  await check("Rename with a template", async () => {
    k.set({ template: "ST · {title}" });
    assert(document.title === `ST · ${original}`, `title is “${document.title}”`);
    return (await stripSees((t) => t.title, (v) => v === document.title)) ?? `tab shows “${document.title}”`;
  });
  await check("Page changes its own title → prefix is put back", async () => {
    document.title = "Changed by the page";
    assert(await until(() => document.title === "ST · Changed by the page", 2000), `title is “${document.title}”`);
  });
  await check("Tinted favicon", async () => {
    // `seen` is what the worker passes in real use: the icon the browser already shows.
    const own = document.querySelector('link[rel="icon"]').href;
    k.set({ template: "ST · {title}", icon: { hex: COLORS.blue, letter: "t", seen: own } });
    const ours = () => document.querySelector('link[data-tabtint="1"]')?.getAttribute("href") ?? "";
    assert(await until(() => ours().startsWith("data:image/png")), "no tinted icon was produced");
    const note = await stripSees((t) => t.favIconUrl, (v) => v?.startsWith("data:image/png"));
    const kind = k.info().icon === "page" ? "tinted the page's own icon" : "letter tile (page icon not readable)";
    return note ? `${kind}; ${note}` : kind;
  });
  await check("Clear puts title and icon back", async () => {
    k.set({});
    assert(document.title === "Changed by the page", `title is “${document.title}”`);
    assert(!document.querySelector('link[data-tabtint="1"]'), "tinted icon link was left behind");
    assert(document.querySelector('link[rel="icon"]'), "the page's own icon link did not come back");
  });
  document.title = original;
}

async function groups() {
  section("Categories on native tab groups");
  const name = `Self-test ${Math.random().toString(36).slice(2, 6)}`;
  let parent = null;
  let child = null;
  const tabs = [];
  try {
    for (let i = 0; i < 3; i++) {
      tabs.push(await chrome.tabs.create({ url: chrome.runtime.getURL("selftest-tab.html"), windowId: me.windowId, active: false }));
    }
    const ok = await check("Create a category and a sub-category", async () => {
      parent = await send({ type: "cats:create", cat: { name, color: "purple" } });
      child = await send({ type: "cats:create", cat: { name: "Sub", parentId: parent.id } });
    });
    if (!ok) return;
    await check("File a tab → group titled “Category › Sub” in the category's color", async () => {
      await send({ type: "cats:assign", tabIds: [tabs[0].id], catId: child.id });
      const g = await groupOf(tabs[0].id);
      assert(g, "the tab is not in a group");
      assert(g.title === `${name} › Sub`, `group title is “${g.title}”`);
      assert(g.color === "purple", `group color is ${g.color}`);
      assert((await chrome.tabs.get(tabs[0].id)).windowId === me.windowId, "the tab moved to another window");
      return `“${g.title}”, ${g.color}`;
    });
    await check("A second tab joins the same group", async () => {
      await send({ type: "cats:assign", tabIds: [tabs[1].id], catId: child.id });
      assert((await groupOf(tabs[1].id))?.id === (await groupOf(tabs[0].id))?.id, "a second group was created");
    });
    await check("The category's own tabs sit just before its sub-categories", async () => {
      await send({ type: "cats:assign", tabIds: [tabs[2].id], catId: parent.id });
      const all = await chrome.tabs.query({ windowId: me.windowId });
      const idx = (id) => all.find((t) => t.id === id).index;
      const subFirst = Math.min(idx(tabs[0].id), idx(tabs[1].id));
      assert(idx(tabs[2].id) === subFirst - 1, `order is parent@${idx(tabs[2].id)}, sub@${subFirst}`);
    });
    await check("Rename and recolor reach the native groups", async () => {
      await send({ type: "cats:update", id: parent.id, patch: { name: `${name} R`, color: "green" } });
      const g = await until(async () => {
        const x = await groupOf(tabs[0].id);
        return x?.title === `${name} R › Sub` && x.color === "green" ? x : null;
      });
      assert(g, `sub group is “${(await groupOf(tabs[0].id))?.title}”, ${(await groupOf(tabs[0].id))?.color}`);
    });
    await check("Collapse and expand", async () => {
      await send({ type: "cats:collapse", id: parent.id, collapsed: true });
      assert(await until(async () => (await groupOf(tabs[0].id))?.collapsed && (await groupOf(tabs[2].id))?.collapsed), "groups did not collapse");
      await send({ type: "cats:collapse", id: parent.id, collapsed: false });
      assert(await until(async () => !(await groupOf(tabs[0].id))?.collapsed), "groups did not expand");
    });
    await check("A group that reappears with a category's title is recognised", async () => {
      // What session restore and "reopen closed group" do: same title, brand-new group id.
      await chrome.tabs.ungroup([tabs[0].id, tabs[1].id]);
      const gid = await chrome.tabs.group({ tabIds: [tabs[0].id], createProperties: { windowId: me.windowId } });
      await chrome.tabGroups.update(gid, { title: `${name} R › Sub` });
      const adopted = await until(async () => {
        const m = await send({ type: "cats:model", windowId: me.windowId });
        return m.groups.find((g) => g.id === gid)?.catId === child.id;
      });
      assert(adopted, "the group was not matched to its category");
    });
    await check("Delete the category → tabs are ungrouped, not closed", async () => {
      await send({ type: "cats:delete", id: parent.id });
      parent = null;
      assert(await until(async () => !(await groupOf(tabs[0].id)) && !(await groupOf(tabs[2].id))), "tabs are still grouped");
      for (const t of tabs) await chrome.tabs.get(t.id);     // throws if a tab was closed
    });
  } finally {
    if (parent) await send({ type: "cats:delete", id: parent.id }).catch(() => {});
    await chrome.tabs.remove(tabs.map((t) => t.id)).catch(() => {});
  }
}

async function website() {
  section("On a real website");
  if (!targetTab) {
    row("skip", "Rename and tint a website tab", "Open the self-test from the TabTint popup while on a normal website to include this.");
    return;
  }
  let res;
  try { res = await send({ type: "selftest:page", tabId: targetTab }); }
  catch (e) { row("fail", "Rename and tint a website tab", e.message); return; }
  if (res.skipped) { row("skip", "Rename and tint a website tab", res.skipped); return; }
  for (const s of res.steps) row(s.kind, s.name, s.detail);
}

async function sidebar(opening) {
  section("Sidebar");
  if (!opening) { row("fail", "Open the sidebar", "chrome.sidePanel.open is missing in this browser"); return; }
  const canClose = typeof chrome.sidePanel.close === "function";
  const opened = await check("Open the sidebar", async () => {
    const err = await opening;
    if (err) throw err;
    if (chrome.runtime.getContexts) {
      const up = await until(async () => (await chrome.runtime.getContexts({ contextTypes: ["SIDE_PANEL"] })).length > 0);
      assert(up, "the browser accepted the call but no sidebar page loaded");
    }
    return canClose ? "opened, then closed again" : "opened; close it with its own ✕ if you don't want it";
  });
  if (chrome.sidePanel.getLayout) {
    try { row("info", "Sidebar position", `${(await chrome.sidePanel.getLayout()).side} (a browser setting; extensions can't choose)`); } catch {}
  }
  if (opened && canClose) await chrome.sidePanel.close({ windowId: me.windowId }).catch(() => {});
}

// ---------- run ----------

$("run").addEventListener("click", async () => {
  // First thing in the click: sidePanel.open() is only allowed during a user gesture.
  const opening = chrome.sidePanel?.open
    ? chrome.sidePanel.open({ windowId: me.windowId }).then(() => null, (e) => e)
    : null;
  $("run").disabled = true;
  $("copy").hidden = true;
  $("results").replaceChildren();
  $("summary").textContent = "Running…";
  log = [];
  for (const k of Object.keys(counts)) counts[k] = 0;
  try {
    await environment();
    await keeper();
    await groups();
    await website();
    await sidebar(opening);
  } catch (e) {
    row("fail", "Self-test stopped unexpectedly", e?.message ?? String(e));
  }
  const verdict = counts.fail ? "Problems found" : "All checks passed";
  $("summary").textContent = `${verdict}: ${counts.pass} passed, ${counts.fail} failed, ${counts.skip} skipped`;
  $("summary").dataset.done = counts.fail ? "fail" : "pass";
  log.unshift(`TabTint self-test — ${$("summary").textContent}`);
  $("copy").hidden = false;
  $("run").disabled = false;
});

$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(log.join("\n"));
    $("copy").textContent = "Copied";
  } catch {
    $("copy").textContent = "Copy failed";
  }
  setTimeout(() => { $("copy").textContent = "Copy results"; }, 1500);
});
