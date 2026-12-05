// Two-level categories (Category › Sub-category) on top of native tab groups.
//
// chrome.tabGroups is flat: a group has {title, color, collapsed} and no parent.
// So each category that holds tabs gets one native group per window, titled
// "Parent › Child", colored from the category (children inherit by default), and
// placed next to its siblings so a category reads as one block in the tab strip.
// The real tree lives in storage.local and is rendered by the side panel.
//
//   storage.local   cats : [{id, name, color|null, parentId|null, collapsed}]
//   storage.session gmap : {groupId: catId}
//
// Group IDs only last for one browser session, and a group that is closed and
// reopened (session restore, "reopen closed window", a saved tab group) comes back
// with a new ID. The title is therefore the identity: a group whose title is a
// category's path belongs to that category, whenever and however it appears.

import { COLORS } from "./shared.js";

export const SEP = " › ";
const COLOR_NAMES = Object.keys(COLORS);

// ---------- serialization: every read-modify-write of cats/gmap goes through here ----------
let chain = Promise.resolve();
function serial(fn) {
  const p = chain.then(() => fn());
  chain = p.catch(() => {});
  return p;
}

export async function getCats() {
  return (await chrome.storage.local.get("cats")).cats ?? [];
}
const setCats = (cats) => chrome.storage.local.set({ cats });
async function getMap() {
  return (await chrome.storage.session.get("gmap")).gmap ?? {};
}
const setMap = (gmap) => chrome.storage.session.set({ gmap });

const byId = (cats, id) => cats.find((c) => c.id === id) ?? null;
const familyOf = (cats, id) => [id, ...cats.filter((c) => c.parentId === id).map((c) => c.id)];

export function effColor(cats, cat) {
  if (cat.color) return cat.color;
  return byId(cats, cat.parentId)?.color ?? "grey";
}

export function titleOf(cats, cat) {
  const p = cat.parentId ? byId(cats, cat.parentId) : null;
  return p ? p.name + SEP + cat.name : cat.name;
}

// A sub-category's group is collapsed when it or its parent is collapsed in the tree.
function wantCollapsed(cats, cat) {
  return !!cat.collapsed || !!byId(cats, cat.parentId)?.collapsed;
}

function cleanName(name) {
  // "›" is the hierarchy separator in native group titles; keep names unambiguous.
  const n = String(name ?? "").replace(/›/g, "-").replace(/\s+/g, " ").trim();
  if (!n) throw new Error("name is required");
  return n.slice(0, 60);
}

function checkColor(color, allowNull) {
  if (color == null && allowNull) return null;
  if (!COLOR_NAMES.includes(color)) throw new Error(`color must be one of ${COLOR_NAMES.join(", ")}`);
  return color;
}

export async function categoryById(id) {
  return id ? byId(await getCats(), id) : null;
}

export async function categoryOfGroup(groupId) {
  if (groupId == null || groupId === -1) return null;
  const map = await getMap();
  const id = map[groupId];
  return id ? byId(await getCats(), id) : null;
}

// Bring gmap in line with the groups that exist right now: drop entries for groups
// that are gone or whose category is gone, adopt unmapped groups by title.
// Call inside serial().
async function reconcileNow(cats) {
  const byTitle = new Map(cats.map((c) => [titleOf(cats, c), c.id]));
  const live = await chrome.tabGroups.query({});
  const old = await getMap();
  const map = {};
  for (const g of live) {
    if (old[g.id] && byId(cats, old[g.id])) map[g.id] = old[g.id];
    else if (byTitle.has(g.title)) {
      map[g.id] = byTitle.get(g.title);
      await matchColor(cats, g, byId(cats, map[g.id]));
    }
  }
  if (JSON.stringify(map) !== JSON.stringify(old)) await setMap(map);
  return map;
}

// An adopted group takes the category's color (the tree is the source of truth).
async function matchColor(cats, group, cat) {
  const color = effColor(cats, cat);
  if (group.color !== color) await chrome.tabGroups.update(group.id, { color }).catch(() => {});
}

// ---------- group placement ----------

async function span(groupId) {
  const idx = (await chrome.tabs.query({ groupId })).map((t) => t.index);
  return { first: Math.min(...idx), last: Math.max(...idx), size: idx.length };
}

// Move a freshly created category group next to its siblings, in category order:
// [parent's own group, child 1, child 2, ...]. tabGroups.move's index is the final
// index of the group's first tab (verified empirically in Chromium). Cosmetic, so
// a failure here must never fail the filing itself.
async function place(groupId, cat, cats, map, windowId) {
  try {
    const root = cat.parentId ?? cat.id;
    const order = familyOf(cats, root);
    const myPos = order.indexOf(cat.id);
    const groups = await chrome.tabGroups.query({ windowId });
    const sibs = [];
    for (const g of groups) {
      const cid = map[g.id];
      if (g.id === groupId || !cid || !order.includes(cid)) continue;
      sibs.push({ pos: order.indexOf(cid), span: await span(g.id) });
    }
    if (!sibs.length) return;
    const me = await span(groupId);
    const before = sibs.filter((s) => s.pos < myPos).sort((a, b) => b.span.last - a.span.last)[0];
    let target;
    if (before) {
      target = before.span.last + 1;
      if (me.first < before.span.first) target -= me.size;
    } else {
      const after = sibs.sort((a, b) => a.span.first - b.span.first)[0];
      target = after.span.first;
      if (me.first < after.span.first) target -= me.size;
    }
    if (target !== me.first) await chrome.tabGroups.move(groupId, { index: target });
  } catch { /* leave the group where the browser put it */ }
}

async function syncGroups(cats, catIds, { collapsed = false } = {}) {
  const map = await getMap();
  for (const [gid, cid] of Object.entries(map)) {
    if (!catIds.includes(cid)) continue;
    const cat = byId(cats, cid);
    if (!cat) continue;
    const props = collapsed
      ? { collapsed: wantCollapsed(cats, cat) }
      : { title: titleOf(cats, cat), color: effColor(cats, cat) };
    await chrome.tabGroups.update(Number(gid), props).catch(() => {});
  }
}

// ---------- public operations ----------

export const create = ({ name, parentId = null, color } = {}) =>
  serial(async () => {
    const cats = await getCats();
    if (parentId) {
      const p = byId(cats, parentId);
      if (!p) throw new Error("parent not found");
      if (p.parentId) throw new Error("only two levels are supported");
    }
    name = cleanName(name);
    if (cats.some((c) => c.parentId === parentId && c.name.toLowerCase() === name.toLowerCase())) {
      throw new Error("a category with that name already exists here");
    }
    if (color === undefined) {
      // Top level: next unused color. Child: inherit.
      // Grey last: it reads as "uncategorized" in the tab strip.
      const palette = [...COLOR_NAMES.filter((n) => n !== "grey"), "grey"];
      color = parentId
        ? null
        : palette.find((n) => !cats.some((c) => !c.parentId && c.color === n)) ??
          palette[cats.filter((c) => !c.parentId).length % palette.length];
    }
    const cat = { id: crypto.randomUUID(), name, color: checkColor(color, !!parentId), parentId, collapsed: false };
    cats.push(cat);
    await setCats(cats);
    await reconcileNow(cats);            // a group with this title may already be open
    return cat;
  });

export const update = (id, patch = {}) =>
  serial(async () => {
    const cats = await getCats();
    const cat = byId(cats, id);
    if (!cat) throw new Error("category not found");
    if ("name" in patch) {
      const name = cleanName(patch.name);
      if (cats.some((c) => c.id !== id && c.parentId === cat.parentId && c.name.toLowerCase() === name.toLowerCase())) {
        throw new Error("a category with that name already exists here");
      }
      cat.name = name;
    }
    if ("color" in patch) cat.color = checkColor(patch.color, !!cat.parentId);
    await setCats(cats); // save first: the onUpdated handler checks titles against saved state
    await syncGroups(cats, familyOf(cats, id));
    return cat;
  });

export const remove = (id) =>
  serial(async () => {
    const cats = await getCats();
    if (!byId(cats, id)) throw new Error("category not found");
    const ids = familyOf(cats, id);
    const map = await getMap();
    // Forget the mapping and the category first, so the ungrouping below cannot
    // be mistaken for anything else by the event handlers.
    const gids = Object.entries(map).filter(([, cid]) => ids.includes(cid)).map(([gid]) => Number(gid));
    for (const gid of gids) delete map[gid];
    await setMap(map);
    await setCats(cats.filter((c) => !ids.includes(c.id)));
    for (const gid of gids) {
      const tabs = await chrome.tabs.query({ groupId: gid });
      if (tabs.length) await chrome.tabs.ungroup(tabs.map((t) => t.id)).catch(() => {}); // tabs stay open
    }
    return { ok: true };
  });

export const setCollapsed = (id, collapsed) =>
  serial(async () => {
    const cats = await getCats();
    const cat = byId(cats, id);
    if (!cat) throw new Error("category not found");
    cat.collapsed = !!collapsed;
    await setCats(cats);
    await syncGroups(cats, familyOf(cats, id), { collapsed: true });
    return cat;
  });

// Put tabs into a category (catId) or take them out of whatever category they're in (null).
export const assign = (tabIds, catId) =>
  serial(async () => {
    tabIds = [].concat(tabIds);
    const cats = await getCats();
    const map = await reconcileNow(cats);
    const tabs = await Promise.all(tabIds.map((id) => chrome.tabs.get(id)));

    if (catId == null) {
      const out = tabs.filter((t) => t.groupId !== -1 && map[t.groupId]).map((t) => t.id);
      if (out.length) await chrome.tabs.ungroup(out);
      return { ok: true, moved: out.length };
    }

    const cat = byId(cats, catId);
    if (!cat) throw new Error("category not found");
    const pinned = tabs.filter((t) => t.pinned).length; // tabs.group() would silently unpin them
    const byWin = new Map();
    for (const t of tabs.filter((t) => !t.pinned)) {
      if (!byWin.has(t.windowId)) byWin.set(t.windowId, []);
      byWin.get(t.windowId).push(t.id);
    }
    const groupIds = [];
    for (const [windowId, ids] of byWin) {
      const existing = (await chrome.tabGroups.query({ windowId })).find((g) => map[g.id] === catId);
      if (existing) {
        await chrome.tabs.group({ tabIds: ids, groupId: existing.id });
        groupIds.push(existing.id);
        continue;
      }
      // Always name the window: without it Chromium creates the group in the
      // focused window and moves the tabs there.
      const gid = await chrome.tabs.group({ tabIds: ids, createProperties: { windowId } });
      map[gid] = catId;
      await setMap(map);
      await chrome.tabGroups.update(gid, {
        title: titleOf(cats, cat),
        color: effColor(cats, cat),
        collapsed: false,
      });
      await place(gid, cat, cats, map, windowId);
      groupIds.push(gid);
    }
    return { ok: true, groupIds, skippedPinned: pinned };
  });

export const reconcile = () => serial(async () => reconcileNow(await getCats()));

// Snapshot for the side panel.
export async function model(windowId) {
  const [cats, map, tabs, groups, hasTabs] = await Promise.all([
    getCats(),
    getMap(),
    chrome.tabs.query({ windowId }),
    chrome.tabGroups.query({ windowId }),
    chrome.permissions.contains({ permissions: ["tabs"] }),
  ]);
  return {
    cats,
    groups: groups.map((g) => ({ ...g, catId: map[g.id] ?? null })),
    tabs: tabs.map((t) => ({
      id: t.id, index: t.index, title: t.title, url: t.url, favIconUrl: t.favIconUrl,
      groupId: t.groupId, active: t.active, pinned: t.pinned,
    })),
    hasTabs,
  };
}

// ---------- keep gmap honest ----------

chrome.tabGroups.onRemoved.addListener((g) =>
  serial(async () => {
    const map = await getMap();
    if (map[g.id]) {
      delete map[g.id];
      await setMap(map);
    }
  })
);

// A group was created or changed. Re-read it rather than trusting the event's
// snapshot, which can predate our own title update.
//   mapped, title no longer the category's path -> the user renamed it in the tab
//       strip: release it instead of fighting the rename.
//   unmapped, title is a category's path -> adopt it (restored or reopened group).
function track(g) {
  return serial(async () => {
    const cur = await chrome.tabGroups.get(g.id).catch(() => null);
    const map = await getMap();
    const cats = await getCats();
    const cid = map[g.id];
    if (cid) {
      const cat = byId(cats, cid);
      if (!cur || !cat || cur.title !== titleOf(cats, cat)) {
        delete map[g.id];
        await setMap(map);
      }
    } else if (cur?.title) {
      const match = cats.find((c) => titleOf(cats, c) === cur.title);
      if (match) {
        map[g.id] = match.id;
        await setMap(map);
        await matchColor(cats, cur, match);
      }
    }
  }).catch(() => {});
}

chrome.tabGroups.onCreated.addListener(track);
chrome.tabGroups.onUpdated.addListener(track);
