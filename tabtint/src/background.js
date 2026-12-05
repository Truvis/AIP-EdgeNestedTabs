import { COLORS, canTryScript, hostMatches, rulePermissionPattern } from "./shared.js";
import * as cats from "./categories.js";

// State model
//   storage.session  "tab:<id>"            per-tab state. Dies with the browser session
//                                          (tab IDs are not stable across restarts).
//                      explicit (popup):   {title, color, useGroup, favicon, label, groupId, cleared:false}
//                      from a site rule:   {fromRule, groupId, filedByRule, ruleCat}
//                      cleared by user:    {cleared:true}   (also suppresses site rules for the tab)
//                    "rg:<rule>:<window>"  the shared tab group of a site rule in one window
//   storage.local    "rules"               [{id, host, title, color, useGroup, favicon, label, categoryId}]
// Explicit per-tab state wins over a matching site rule.

const tabKey = (id) => `tab:${id}`;

async function getTabState(tabId) {
  const k = tabKey(tabId);
  return (await chrome.storage.session.get(k))[k] ?? null;
}
const setTabState = (tabId, state) => chrome.storage.session.set({ [tabKey(tabId)]: state });
const dropTabState = (tabId) => chrome.storage.session.remove(tabKey(tabId));

async function getRules() {
  return (await chrome.storage.local.get("rules")).rules ?? [];
}
const setRules = (rules) => chrome.storage.local.set({ rules });

// Most specific rule wins: the longest host, and on a tie an exact host beats
// "*.host" (so "portal.azure.com" beats "*.portal.azure.com" beats "*.azure.com").
const specificity = (host) => host.replace(/^\*\./, "").length * 2 + (host.startsWith("*.") ? 0 : 1);

function ruleFor(rules, url) {
  try {
    const host = new URL(url).hostname;
    return (
      rules
        .filter((r) => hostMatches(r.host, host))
        .sort((a, b) => specificity(b.host) - specificity(a.host))[0] ?? null
    );
  } catch {
    return null;
  }
}

const ruleState = (rule) => ({
  title: rule.title ?? "",
  color: rule.color ?? null,
  useGroup: !!rule.useGroup,
  favicon: !!rule.favicon,
  label: rule.label ?? "",
});

// ---------- per-tab queue ----------
// A popup Apply, a reload and a title change can all want to touch the same tab at
// once; two overlapping runs would each create a group. One at a time per tab.
const queues = new Map();
function onTab(tabId, fn) {
  const run = (queues.get(tabId) ?? Promise.resolve()).then(fn);
  const tail = run.catch(() => {});
  queues.set(tabId, tail);
  tail.then(() => { if (queues.get(tabId) === tail) queues.delete(tabId); });
  return run;
}

// ---------- script injection ----------
// injectImmediately: don't wait for the page to finish loading (a heavy console can
// take many seconds). The timeout covers tabs that never answer (crashed, unloaded).
const EXEC_TIMEOUT_MS = 4000;
function exec(injection) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("The page did not respond.")), EXEC_TIMEOUT_MS);
  });
  return Promise.race([
    chrome.scripting.executeScript({ injectImmediately: true, ...injection }),
    timeout,
  ]).finally(() => clearTimeout(timer));
}

async function keeperSet(tabId, args) {
  await exec({ target: { tabId }, files: ["keeper.js"] });
  const [{ result }] = await exec({
    target: { tabId },
    func: (a) => window.__tabtint.set(a),
    args: [args],
  });
  return result;
}

async function keeperInfo(tabId) {
  const [{ result }] = await exec({
    target: { tabId },
    func: () => window.__tabtint?.info?.() ?? null,
  });
  return result;
}

// Turn the keeper off if one is there (any version). Never injects.
async function keeperOff(tabId) {
  await exec({
    target: { tabId },
    func: () => {
      const k = window.__tabtint;
      if (k) k.set({ template: null, icon: null, iconHref: null });
    },
  });
}

// ---------- groups ----------

// One shared group per site rule per window. Tabs matching the same rule can finish
// loading at the same moment (session restore), so finding-or-creating is serialized.
let ruleLock = Promise.resolve();
const rgKey = (ruleId, windowId) => `rg:${ruleId}:${windowId}`;

function joinRuleGroup(rule, tab, inOwn) {
  const run = ruleLock.then(async () => {
    const key = rgKey(rule.id, tab.windowId);
    let gid = (await chrome.storage.session.get(key))[key] ?? null;
    let group = gid != null ? await chrome.tabGroups.get(gid).catch(() => null) : null;
    if (!group || group.windowId !== tab.windowId) { gid = null; group = null; }
    // Automatic rules never pull a tab out of a group the user made.
    if (tab.groupId !== -1 && tab.groupId !== gid && !inOwn) return null;
    if (gid == null) {
      gid = await chrome.tabs.group({ tabIds: [tab.id], createProperties: { windowId: tab.windowId } });
      await chrome.storage.session.set({ [key]: gid });
    } else if (tab.groupId !== gid) {
      await chrome.tabs.group({ tabIds: [tab.id], groupId: gid });
    }
    const title = rule.label ?? "";
    if (!group || group.color !== rule.color || (group.title ?? "") !== title) {
      await chrome.tabGroups.update(gid, { color: rule.color, title });
    }
    return gid;
  });
  ruleLock = run.catch(() => {});
  return run;
}

async function applyGroup(tab, state, prev, rule) {
  // A tab filed under a category keeps the category's group and color; the
  // popup's own group/color settings never touch a category group.
  if (await cats.categoryOfGroup(tab.groupId)) return { groupId: null };
  const own = prev?.groupId ?? null;
  const inOwn = own != null && tab.groupId === own;
  if (!state.color || !state.useGroup) {
    if (inOwn) await chrome.tabs.ungroup(tab.id);
    return { groupId: null };
  }
  // tabs.group() on a pinned tab silently unpins it. Leave pinned tabs pinned.
  if (tab.pinned) return { groupId: null, groupSkipped: "pinned" };

  if (rule) {
    const gid = await joinRuleGroup(rule, tab, inOwn);
    return gid == null ? { groupId: null, groupSkipped: "in another group" } : { groupId: gid };
  }

  // Set from the popup: this tab gets a group of its own.
  let groupId = tab.groupId;
  let ours = inOwn;
  if (inOwn && prev.fromRule) {
    // It sat in a site rule's shared group; recoloring that would hit every tab
    // of the rule. Step out and make a group for this tab alone.
    await chrome.tabs.ungroup(tab.id);
    groupId = -1;
  }
  if (groupId === -1) {
    // Always name the window: without it Chromium creates the group in the
    // focused window and moves the tab there.
    groupId = await chrome.tabs.group({ tabIds: [tab.id], createProperties: { windowId: tab.windowId } });
    ours = true;
  }
  // If the tab already sits in someone else's group we recolor that group;
  // the popup warns the user beforehand that siblings are affected.
  const update = { color: state.color };
  if (ours || state.label) update.title = state.label ?? "";
  const cur = await chrome.tabGroups.get(groupId);
  if (cur.color !== update.color || ("title" in update && (cur.title ?? "") !== update.title)) {
    await chrome.tabGroups.update(groupId, update);
  }
  return { groupId: ours ? groupId : own };
}

// ---------- page (title + favicon) ----------

function letterFor(url) {
  try { return new URL(url).hostname.replace(/^www\./, "")[0] ?? ""; } catch { return ""; }
}

// The icon the browser itself is showing for a tab, if it came over the network.
// The keeper may only load icons the browser has already loaded (see keeper.js);
// this is how it learns which ones those are. Our own tint is a data: URL and
// never qualifies.
const networkIcon = (url) => (/^(https?|file|chrome-extension):/i.test(url ?? "") ? url : undefined);

// Sites that will not show a tinted icon. Usually the site's Content Security
// Policy refuses data: images: the browser then drops our icon without telling
// the page, but the tab's favIconUrl never becomes ours, and that we can see.
// Remembering the origin for the session avoids trying again on every load.
const originOf = (url) => { try { return new URL(url).origin; } catch { return null; } };
async function iconBlockedOn(url) {
  const o = originOf(url);
  return !!o && ((await chrome.storage.session.get("iconBlocked")).iconBlocked ?? []).includes(o);
}
async function rememberIconBlocked(url) {
  const o = originOf(url);
  if (!o) return;
  const list = (await chrome.storage.session.get("iconBlocked")).iconBlocked ?? [];
  if (!list.includes(o)) await chrome.storage.session.set({ iconBlocked: [...list, o].slice(-200) });
}

async function applyPage(tab, state, { onlyIfNeeded = false } = {}) {
  if (tab.url && !canTryScript(tab.url)) return { titleApplied: false, reason: "browser page" };
  // Unloaded (Memory Saver) and frozen (Edge sleeping tabs) pages cannot run a
  // script until the user opens them; the load or wake-up re-applies then.
  if (tab.discarded || tab.frozen) return { titleApplied: false, reason: "tab is unloaded" };
  let color = state.color ?? null;
  if (!color && state.favicon) {
    const cat = await cats.categoryOfGroup(tab.groupId);
    if (cat) color = cats.effColor(await cats.getCats(), cat);
  }
  const template = state.title || null;
  let icon = state.favicon && color
    ? { hex: COLORS[color] ?? COLORS.grey, letter: letterFor(tab.url), seen: networkIcon(tab.favIconUrl) }
    : null;
  const iconBlocked = !!icon && (await iconBlockedOn(tab.url));
  if (iconBlocked) icon = null;
  // After a navigation the document is new, so with nothing to set there is
  // nothing to undo either: don't inject at all.
  if (onlyIfNeeded && !template && !icon) return { titleApplied: false, reason: "nothing to apply" };
  try {
    const k = await keeperSet(tab.id, { template, icon });
    if (icon) verifyIconSoon(tab.id);
    return { titleApplied: true, title: k?.title, contested: !!k?.contested, iconBlocked };
  } catch (e) {
    return { titleApplied: false, reason: String(e?.message ?? e) };
  }
}

// A while after tinting, check that the tab really shows our icon. Two misses in a
// row (so a page that is just then swapping its icon is not misjudged) mean the
// site refuses it: undo the icon change and stop trying there.
const ICON_CHECK_MS = 2500;
const iconChecks = new Map();                             // tabId -> { timer, misses, tries }

function verifyIconSoon(tabId, carry = { misses: 0, tries: 0 }, delay = ICON_CHECK_MS) {
  clearTimeout(iconChecks.get(tabId)?.timer);
  const timer = setTimeout(() => {
    iconChecks.delete(tabId);
    onTab(tabId, () => verifyIcon(tabId, carry)).catch(() => {});
  }, delay);
  iconChecks.set(tabId, { timer });
}

async function verifyIcon(tabId, { misses, tries }) {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab || tab.discarded || tab.frozen) return;
  const again = (m) => { if (tries < 6) verifyIconSoon(tabId, { misses: m, tries: tries + 1 }, 1000); };
  if (tab.status !== "complete") return again(0);
  const k = await keeperInfo(tabId).catch(() => null);
  if (!k || k.icon === null || k.icon === "blocked") return;       // not tinting (any more)
  if (k.icon === "pending" || !k.iconUrl) return again(0);         // still composing
  const shown = tab.favIconUrl;
  if (!shown || shown === k.iconUrl) return;                       // taken, or not ours to see
  // Only one thing counts as refused: the tab still showing the page's own icon.
  if (!(k.pageIcons ?? []).includes(shown)) return;
  if (misses < 1) return again(misses + 1);
  await exec({ target: { tabId }, func: () => window.__tabtint?.blockIcon?.() }).catch(() => {});
  await rememberIconBlocked(tab.url);
}

// ---------- apply / clear / re-apply ----------

async function applyNow(tabId, state, { save = true, rule = null, onlyIfNeeded = false } = {}) {
  let tab = await chrome.tabs.get(tabId);
  const prev = await getTabState(tabId);

  // A rule can file its tabs under a category. It only files tabs that are loose
  // or in a group TabTint made for them: a tab the user put somewhere stays there.
  let filedByRule = !!prev?.filedByRule;
  if (rule?.categoryId && !tab.pinned) {
    const target = await cats.categoryById(rule.categoryId);
    const inOwn = prev?.groupId != null && tab.groupId === prev.groupId;
    if (target && (tab.groupId === -1 || inOwn) && !(await cats.categoryOfGroup(tab.groupId))) {
      await cats.assign([tabId], target.id);
      filedByRule = true;
      tab = await chrome.tabs.get(tabId);
    }
  }

  const group = await applyGroup(tab, state, prev, rule);
  tab = await chrome.tabs.get(tabId);                    // group membership may have changed
  const page = await applyPage(tab, state, { onlyIfNeeded });
  if (save) await setTabState(tabId, { ...state, groupId: group.groupId, cleared: false });
  return { ok: true, ...group, ...page, filedByRule };
}

const apply = (tabId, state, opts) => onTab(tabId, () => applyNow(tabId, state, opts));

async function clearNow(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const prev = await getTabState(tabId);
  if (prev?.groupId != null && tab.groupId === prev.groupId) await chrome.tabs.ungroup(tabId);
  await keeperOff(tabId).catch(() => {});                // page gone, or no access
  await setTabState(tabId, { cleared: true });
  return { ok: true };
}

const clear = (tabId) => onTab(tabId, () => clearNow(tabId));

// A tab that was styled by a site rule and no longer matches one (it left the
// site, or the rule was deleted): undo what the rule did.
async function release(tab, st) {
  if (st.groupId != null && tab.groupId === st.groupId) await chrome.tabs.ungroup(tab.id).catch(() => {});
  if (st.filedByRule && st.ruleCat) {
    const cur = await cats.categoryOfGroup(tab.groupId);
    if (cur?.id === st.ruleCat) await cats.assign([tab.id], null).catch(() => {});
  }
  await keeperOff(tab.id).catch(() => {});
  await dropTabState(tab.id);
}

// Runs when a tab loads or reloads, and for every open tab when rules or site
// access change. Injection only works where we hold site access (an optional
// per-site grant, or a still-valid activeTab grant); elsewhere it fails quietly.
async function reapplyNow(tabId) {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab) return;
  const st = await getTabState(tabId);
  if (st?.cleared) return;
  if (st && !st.fromRule) {
    await applyNow(tabId, st, { onlyIfNeeded: true }).catch(() => {});
    return;
  }
  // tab.url is only visible with site access; without it no rule can be in force.
  const rule = tab.url ? ruleFor(await getRules(), tab.url) : null;
  if (!rule) {
    if (st?.fromRule) await release(tab, st);
    return;
  }
  const res = await applyNow(tabId, ruleState(rule), { save: false, rule, onlyIfNeeded: true }).catch(() => null);
  if (res) {
    await setTabState(tabId, {
      fromRule: rule.id,
      groupId: res.groupId ?? null,
      filedByRule: res.filedByRule,
      ruleCat: rule.categoryId ?? null,
    });
  }
}

const reapply = (tabId) => onTab(tabId, () => reapplyNow(tabId)).catch(() => {});

async function sweep() {
  const tabs = await chrome.tabs.query({});
  await Promise.all(tabs.map((t) => reapply(t.id)));
}

async function saveRule(rule) {
  const all = await getRules();
  // Saving again for the same host edits that rule: keep its id, so the tabs it
  // already styled (and their shared group) stay with it.
  const existing = all.find((r) => r.host === rule.host);
  const saved = { ...rule, id: rule.id ?? existing?.id ?? crypto.randomUUID() };
  await setRules([...all.filter((r) => r.host !== rule.host), saved]);
  return saved;
}

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  // "complete" is the dependable signal. A title change while still loading is an
  // earlier one: the new document exists and has its title, so a renamed tab does
  // not sit on the page's own title for the whole load. A tab waking from sleep
  // catches up on anything that was skipped while it could not run scripts.
  // The browser showing a (new) page icon is what allows the keeper to tint it.
  if (info.status === "complete" || info.frozen === false || networkIcon(info.favIconUrl) ||
      (info.title !== undefined && tab.status === "loading")) reapply(tabId);
});

chrome.tabs.onRemoved.addListener((tabId) => {
  dropTabState(tabId);
  clearTimeout(iconChecks.get(tabId)?.timer);
  iconChecks.delete(tabId);
});

// Chromium can swap the tab object under a page (prerender activation); keep its state.
chrome.tabs.onReplaced.addListener(async (addedTabId, removedTabId) => {
  const st = await getTabState(removedTabId);
  if (st) await setTabState(addedTabId, st);
  await dropTabState(removedTabId);
});

// Site access granted (possibly after the popup that asked for it has closed):
// site rules can now see and style the tabs they match.
chrome.permissions.onAdded.addListener(() => { sweep().catch(() => {}); });

// ---------- self-test (selftest.html) ----------
// Exercises the real injection path on one website tab without leaving a trace.
async function selftestPage(tabId) {
  const steps = [];
  const step = (name, ok, detail = "") => steps.push({ name, kind: ok === null ? "skip" : ok ? "pass" : "fail", detail });
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab) return { skipped: "That tab is gone." };
  if (await getTabState(tabId)) return { skipped: "That tab already has TabTint settings; left alone." };
  if (tab.url && !canTryScript(tab.url)) return { skipped: "That tab is a browser page, which no extension can modify." };
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const until = async (fn, ms = 3000) => {
    for (const end = Date.now() + ms; Date.now() < end; await wait(100)) { const v = await fn(); if (v) return v; }
    return null;
  };
  try {
    const before = (await keeperInfo(tabId).catch(() => null))?.title;
    const k = await keeperSet(tabId, {
      template: "TabTint self-test · {title}",
      icon: { hex: COLORS.blue, letter: letterFor(tab.url), seen: networkIcon(tab.favIconUrl) },
    });
    step("Inject into the page", true, `page title was “${k.pageTitle}”`);
    const shown = await until(async () => {
      const t = (await chrome.tabs.get(tabId)).title;
      return t?.startsWith("TabTint self-test · ") ? t : null;
    });
    step("Tab strip shows the new title", !!shown, shown ?? `tab title is “${(await chrome.tabs.get(tabId)).title}”`);
    const icon = await until(async () => {
      const u = (await chrome.tabs.get(tabId)).favIconUrl;
      return u?.startsWith("data:image/png") ? u : null;
    });
    const ki = await keeperInfo(tabId);
    if (icon) {
      step("Tab strip shows the tinted favicon", true, `source: ${ki?.icon === "page" ? "the site's own icon" : "letter tile (site icon not readable)"}`);
    } else if (ki?.iconUrl && (await chrome.tabs.get(tabId)).favIconUrl) {
      // The page has our icon but the browser would not show it.
      step("Tab strip shows the tinted favicon", null, "this site does not accept a tinted icon (usually its Content Security Policy blocks data: images). TabTint detects that and leaves the site's own icon in place.");
    } else {
      step("Tab strip shows the tinted favicon", false, "favicon did not change");
    }
    await keeperOff(tabId);
    const restored = await until(async () => {
      const t = (await chrome.tabs.get(tabId)).title;
      return t !== undefined && !t.startsWith("TabTint self-test · ") ? t : null;
    });
    step("Title restored afterwards", restored !== null && (before === undefined || restored === before), `“${restored}”`);
  } catch (e) {
    step("Inject into the page", false, String(e?.message ?? e));
    await keeperOff(tabId).catch(() => {});
  }
  return { steps };
}

// ---------- messaging from the popup and the sidebar ----------

async function describeTab(tabId) {
  const tab = await chrome.tabs.get(tabId);
  await cats.reconcile();                                 // cheap; adopts groups restored since startup
  const st = await getTabState(tabId);
  let keeper = null;
  let probeError = null;
  if (tab.url && !canTryScript(tab.url)) probeError = "browser page";
  else if (tab.discarded || tab.frozen) probeError = "tab is unloaded";
  else {
    try { keeper = await keeperInfo(tabId); } catch (e) { probeError = String(e?.message ?? e); }
  }
  const category = await cats.categoryOfGroup(tab.groupId);
  let siblings = 0;
  if (!category && tab.groupId !== -1 && tab.groupId !== st?.groupId) {
    siblings = (await chrome.tabs.query({ groupId: tab.groupId })).length - 1;
  }
  return {
    state: st,
    rule: tab.url ? ruleFor(await getRules(), tab.url) : null,
    siblings,
    scriptable: probeError === null,
    probeError,
    keeper,
    iconBlocked: keeper?.icon === "blocked" || (await iconBlockedOn(tab.url)),
    pinned: tab.pinned,
    categoryId: category?.id ?? null,
    categories: await cats.getCats(),
  };
}

async function listRules() {
  const rules = await getRules();
  return Promise.all(rules.map(async (r) => ({
    ...r,
    active: await chrome.permissions.contains({ origins: [rulePermissionPattern(r.host)] }).catch(() => false),
  })));
}

async function handle(msg) {
  switch (msg.type) {
    case "get":
      return describeTab(msg.tabId);
    case "popup:apply": {
      // Everything the popup's Apply button does, in one message, so it finishes
      // even if the popup closes (a permission prompt can take its focus).
      const res = await onTab(msg.tabId, async () => {
        // File first, so applyNow sees the category group and leaves it alone.
        if (msg.categoryChanged) await cats.assign([msg.tabId], msg.categoryId ?? null);
        return applyNow(msg.tabId, msg.state);
      });
      // Outside the tab's queue: sweep() queues work for this tab too.
      if (msg.ruleHost) {
        await saveRule({ host: msg.ruleHost, ...msg.state, categoryId: msg.categoryId ?? null });
        await sweep();
      }
      return { ...res, ruleSaved: !!msg.ruleHost };
    }
    case "apply":
      return apply(msg.tabId, msg.state);
    case "clear":
      return clear(msg.tabId);
    case "cats:model":
      return cats.model(msg.windowId);
    case "cats:create":
      return cats.create(msg.cat);
    case "cats:update":
      return cats.update(msg.id, msg.patch);
    case "cats:delete":
      return cats.remove(msg.id);
    case "cats:collapse":
      return cats.setCollapsed(msg.id, msg.collapsed);
    case "cats:reconcile":
      return cats.reconcile();
    case "cats:assign":
      return cats.assign(msg.tabIds, msg.catId);
    case "rules:list":
      return listRules();
    case "rules:save":
      await saveRule(msg.rule);
      await sweep();
      return { ok: true };
    case "rules:delete":
      await setRules((await getRules()).filter((r) => r.id !== msg.id));
      await sweep();
      return { ok: true };
    case "selftest:page":
      return onTab(msg.tabId, () => selftestPage(msg.tabId));
    default:
      return { ok: false, error: "unknown message" };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  // Only our own extension pages (popup, sidebar, self-test) may drive this;
  // keeper.js never sends, and web pages cannot reach us (no externally_connectable).
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith(chrome.runtime.getURL(""))) {
    return false;
  }
  handle(msg).then(reply, (e) => reply({ ok: false, error: String(e?.message ?? e) }));
  return true;
});

// ---------- startup + sidebar shortcut ----------

chrome.runtime.onStartup.addListener(() => { cats.reconcile().catch(() => {}); });
chrome.runtime.onInstalled.addListener(() => { cats.reconcile().catch(() => {}); });

chrome.commands.onCommand.addListener((command, tab) => {
  // sidePanel.open must run synchronously inside the shortcut's user gesture.
  if (command === "open-sidebar" && tab && chrome.sidePanel?.open) {
    chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});
  }
});
