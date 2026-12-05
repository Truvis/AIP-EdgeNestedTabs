import { COLORS } from "./shared.js";

const $ = (id) => document.getElementById(id);
async function send(msg) {
  const r = await chrome.runtime.sendMessage(msg);
  if (r && r.ok === false) throw new Error(r.error);
  return r;
}

// The test harness opens sidepanel.html?window=<id> in a normal tab.
const qp = new URLSearchParams(location.search);
const windowId = qp.get("window") ? Number(qp.get("window")) : (await chrome.windows.getCurrent()).id;

// draft: text typed into an inline name box, kept across re-renders of the tree.
const ui = { editing: null, colorOpen: null, confirmDel: null, addingSub: null, filter: "", draft: null };
let M = null;
let confirmTimer = null;
let rendering = false;
let lastSig = "";        // what the tree currently shows (model + UI state)
let refreshSeq = 0;
// Tab and group events arrive all the time while pages load. Swapping the DOM
// between a mouse-down and its mouse-up eats the click, and swapping it during a
// drag loses the drag. While the pointer is down on the tree, or a drag is in
// flight, new data is kept but not drawn.
let hold = false;
let dragging = false;
let dirty = false;
let holdTimer = null;
const signature = () => JSON.stringify([M, ui.editing, ui.addingSub, ui.colorOpen, ui.confirmDel, ui.filter]);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
function btn(text, title, onClick, cls) {
  const b = el("button", cls, text);
  b.type = "button";
  if (title) { b.title = title; b.setAttribute("aria-label", title); }
  b.addEventListener("click", (e) => { e.stopPropagation(); onClick(e); });
  return b;
}
function showErr(e) {
  $("err").textContent = String(e?.message ?? e);
  $("err").hidden = false;
  clearTimeout(showErr.t);
  showErr.t = setTimeout(() => ($("err").hidden = true), 6000);
}
const act = (fn) => async (...a) => {
  try { await fn(...a); } catch (e) { showErr(e); }
  await refresh();
};

// ---------- model helpers ----------
const catById = (id) => M.cats.find((c) => c.id === id);
const effColor = (cat) => cat.color ?? catById(cat.parentId)?.color ?? "grey";
const children = (id) => M.cats.filter((c) => c.parentId === id);
const tabsIn = (catId) => {
  const gids = new Set(M.groups.filter((g) => g.catId === catId).map((g) => g.id));
  return M.tabs.filter((t) => gids.has(t.groupId)).sort((a, b) => a.index - b.index);
};
const matches = (t) => !ui.filter || `${t.title ?? ""} ${t.url ?? ""}`.toLowerCase().includes(ui.filter);
const activeTab = () => M.tabs.find((t) => t.active);

// ---------- drag & drop ----------
const DT = "text/x-tabtint-tab";
function makeDropTarget(node, catId) {
  node.dataset.drop = catId ?? "__none";
  node.addEventListener("dragover", (e) => {
    if (!e.dataTransfer.types.includes(DT)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    node.classList.add("drop");
  });
  node.addEventListener("dragleave", () => node.classList.remove("drop"));
  node.addEventListener("drop", (e) => {
    node.classList.remove("drop");
    const id = Number(e.dataTransfer.getData(DT));
    if (!id) return;
    e.preventDefault();
    act(() => send({ type: "cats:assign", tabIds: [id], catId }))();
  });
}

// ---------- rendering ----------
function tabItem(t) {
  const li = el("li", "tab" + (t.active ? " active" : ""));
  li.dataset.tabId = t.id;
  li.draggable = !t.pinned;
  li.title = t.url ?? "";
  // Browser pages report chrome:// icons, which an extension page may not load.
  if (/^(https?|data):/i.test(t.favIconUrl ?? "")) {
    const img = el("img");
    img.alt = "";
    img.src = t.favIconUrl;
    img.addEventListener("error", () => img.replaceWith(el("span", "noicon")));
    li.append(img);
  } else li.append(el("span", "noicon"));
  li.append(el("span", "t", t.title || t.url || `Tab ${t.id}`));
  li.append(btn("✕", "Close tab", act(() => chrome.tabs.remove(t.id)), "x"));
  const activate = () => chrome.tabs.update(t.id, { active: true }).catch(() => soon());   // tab may be gone
  li.tabIndex = 0;
  li.setAttribute("role", "button");
  li.setAttribute("aria-label", `Switch to ${t.title || t.url || "tab"}`);
  li.addEventListener("click", activate);
  li.addEventListener("keydown", (e) => {
    if (e.target !== li) return;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); activate(); }
  });
  li.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData(DT, String(t.id));
    e.dataTransfer.effectAllowed = "move";
    li.classList.add("dragging");
  });
  li.addEventListener("dragend", () => li.classList.remove("dragging"));
  return li;
}

function tabList(tabs) {
  const ul = el("ul", "tabs");
  for (const t of tabs.filter(matches)) ul.append(tabItem(t));
  return ul;
}

function nameInput(initial, onSave, onCancel) {
  const inp = el("input", "rename");
  inp.type = "text";
  inp.maxLength = 60;
  inp.spellcheck = false;
  inp.value = ui.draft ?? initial;
  let done = false;
  const finish = (save) => {
    if (done) return;
    done = true;
    ui.draft = null;
    save && inp.value.trim() ? onSave(inp.value) : onCancel();
  };
  inp.addEventListener("input", () => { ui.draft = inp.value; });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  // A re-render replaces this box with a new one and that can fire blur too
  // (during the removal, or just after it). Only a real blur should save.
  inp.addEventListener("blur", () => { if (!rendering && inp.isConnected) finish(true); });
  const hadDraft = ui.draft != null;
  queueMicrotask(() => { inp.focus(); if (!hadDraft) inp.select(); });
  return inp;
}

function catNode(cat, isSub) {
  const wrap = el("section", "cat" + (isSub ? " sub" : ""));
  wrap.dataset.catId = cat.id;
  const row = el("div", "row");
  makeDropTarget(row, cat.id);

  const caret = btn(cat.collapsed ? "▶" : "▼", cat.collapsed ? "Expand" : "Collapse",
    act(() => send({ type: "cats:collapse", id: cat.id, collapsed: !cat.collapsed })), "caret");
  caret.setAttribute("aria-expanded", String(!cat.collapsed));

  const dot = btn("", "Change color", () => {
    ui.colorOpen = ui.colorOpen === cat.id ? null : cat.id;
    render();
  }, "dot" + (cat.color ? "" : " inherit"));
  dot.style.background = COLORS[effColor(cat)];

  row.append(caret, dot);

  if (ui.editing === cat.id) {
    row.append(nameInput(cat.name,
      (v) => { ui.editing = null; act(() => send({ type: "cats:update", id: cat.id, patch: { name: v } }))(); },
      () => { ui.editing = null; render(); }));
  } else {
    const name = el("span", "name", cat.name);
    name.addEventListener("dblclick", () => { ui.editing = cat.id; render(); });
    row.append(name);
  }

  const total = tabsIn(cat.id).length + (isSub ? 0 : children(cat.id).reduce((n, c) => n + tabsIn(c.id).length, 0));
  row.append(el("span", "count", String(total)));

  const acts = el("span", "acts");
  acts.append(btn("+tab", "Move the active tab here", act(async () => {
    const t = activeTab();
    if (!t) throw new Error("no active tab in this window");
    await send({ type: "cats:assign", tabIds: [t.id], catId: cat.id });
  })));
  if (!isSub) acts.append(btn("+sub", "Add sub-category", () => { ui.addingSub = cat.id; render(); }));
  acts.append(btn("rename", "Rename", () => { ui.editing = cat.id; render(); }));
  const armed = ui.confirmDel === cat.id;
  acts.append(btn(armed ? "confirm?" : "del", armed ? "Click again to delete (tabs stay open)" : "Delete category",
    () => {
      if (!armed) {
        ui.confirmDel = cat.id;
        clearTimeout(confirmTimer);
        confirmTimer = setTimeout(() => { ui.confirmDel = null; render(); }, 3000);
        render();
        return;
      }
      ui.confirmDel = null;
      act(() => send({ type: "cats:delete", id: cat.id }))();
    }, armed ? "confirm" : ""));
  row.append(acts);
  wrap.append(row);

  if (ui.colorOpen === cat.id) {
    const sw = el("div", "swatches");
    const pick = (color) => act(async () => {
      ui.colorOpen = null;
      await send({ type: "cats:update", id: cat.id, patch: { color } });
    });
    if (isSub) {
      const inh = btn("", "Inherit parent color", pick(null), "inherit");
      inh.setAttribute("aria-pressed", String(!cat.color));
      sw.append(inh);
    }
    for (const [n, hex] of Object.entries(COLORS)) {
      const b = btn("", n, pick(n));
      b.style.background = hex;
      b.dataset.color = n;
      b.setAttribute("aria-pressed", String(cat.color === n));
      sw.append(b);
    }
    wrap.append(sw);
  }

  if (!cat.collapsed) {
    wrap.append(tabList(tabsIn(cat.id)));
    if (!isSub) {
      for (const c of children(cat.id)) wrap.append(catNode(c, true));
      if (ui.addingSub === cat.id) {
        const sub = el("div", "row sub-new");
        sub.style.marginLeft = "36px";
        sub.append(nameInput("",
          (v) => { ui.addingSub = null; act(() => send({ type: "cats:create", cat: { name: v, parentId: cat.id } }))(); },
          () => { ui.addingSub = null; render(); }));
        wrap.append(sub);
      }
    }
  }
  return wrap;
}

function plainSection(label, tabs, dropCatId) {
  const wrap = el("section", "cat plain");
  const row = el("div", "row");
  row.append(el("span", "caret"), el("span", "section-label", label), el("span", "count", String(tabs.length)));
  if (dropCatId !== undefined) makeDropTarget(row, dropCatId);
  wrap.append(row, tabList(tabs));
  return wrap;
}

function render() {
  if (!M) return;
  const frag = document.createDocumentFragment();
  const tops = M.cats.filter((c) => !c.parentId);
  if (!tops.length) frag.append(el("p", "empty", "No categories yet — add one with + Category."));
  for (const c of tops) frag.append(catNode(c, false));
  for (const g of M.groups.filter((g) => !g.catId)) {
    const tabs = M.tabs.filter((t) => t.groupId === g.id).sort((a, b) => a.index - b.index);
    const s = plainSection(`Group: ${g.title || "(untitled)"}`, tabs);
    s.querySelector(".caret").style.cssText = `width:10px;height:10px;border-radius:50%;background:${COLORS[g.color] ?? "#888"}`;
    frag.append(s);
  }
  frag.append(plainSection("Not in a category", M.tabs.filter((t) => t.groupId === -1), null));
  rendering = true;
  try { $("tree").replaceChildren(frag); } finally { rendering = false; }
  lastSig = signature();
  dirty = false;
}

async function refresh() {
  const seq = ++refreshSeq;
  let model;
  try {
    model = await send({ type: "cats:model", windowId });
  } catch (e) {
    showErr(e);
    return;
  }
  if (seq !== refreshSeq) return;                 // a newer refresh overtook this one
  M = model;
  $("perm").hidden = M.hasTabs || !M.tabs.some((t) => t.title === undefined);
  // Don't yank an inline input, a pressed button or a dragged row out from under the user.
  if (ui.editing || ui.addingSub || hold) { dirty = true; return; }
  if (signature() === lastSig) return;            // nothing the tree shows has changed
  render();
}

function release() {
  if (!hold) return;
  hold = false;
  dragging = false;
  clearTimeout(holdTimer);
  if (dirty) refresh();
}
$("tree").addEventListener("pointerdown", () => {
  hold = true;
  clearTimeout(holdTimer);
  holdTimer = setTimeout(release, 15000);         // never stay frozen if an "up" event is missed
});
// A drag cancels the pointer stream (pointercancel) and ends with dragend instead.
window.addEventListener("pointerup", () => { if (!dragging) release(); });
window.addEventListener("pointercancel", () => { if (!dragging) release(); });
document.addEventListener("dragstart", () => { dragging = true; hold = true; });
document.addEventListener("dragend", release);
document.addEventListener("drop", () => setTimeout(release, 0));    // after the row's own drop handler

let pending = null;
const soon = () => { clearTimeout(pending); pending = setTimeout(refresh, 120); };
for (const ev of [chrome.tabs.onCreated, chrome.tabs.onRemoved, chrome.tabs.onUpdated, chrome.tabs.onMoved,
  chrome.tabs.onAttached, chrome.tabs.onDetached, chrome.tabs.onActivated,
  chrome.tabGroups.onCreated, chrome.tabGroups.onUpdated, chrome.tabGroups.onRemoved, chrome.tabGroups.onMoved,
  chrome.storage.onChanged]) ev.addListener(soon);

// ---------- header controls ----------
$("addCat").addEventListener("click", () => {
  $("newCat").hidden = false;
  $("newCatName").value = "";
  $("newCatName").focus();
});
$("newCat").addEventListener("submit", (e) => {
  e.preventDefault();
  const name = $("newCatName").value;
  $("newCat").hidden = true;
  if (name.trim()) act(() => send({ type: "cats:create", cat: { name } }))();
});
$("newCatName").addEventListener("keydown", (e) => { if (e.key === "Escape") $("newCat").hidden = true; });
$("filter").addEventListener("input", () => { ui.filter = $("filter").value.trim().toLowerCase(); render(); });
$("grant").addEventListener("click", act(() => chrome.permissions.request({ permissions: ["tabs"] })));

await send({ type: "cats:reconcile" }).catch(showErr);
await refresh();
