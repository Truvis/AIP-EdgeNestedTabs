import { COLORS, originPattern, rulePermissionPattern, scopeOptions } from "./shared.js";

const $ = (id) => document.getElementById(id);
async function send(msg) {
  const r = await chrome.runtime.sendMessage(msg);
  if (r && r.ok === false) throw new Error(r.error);
  return r;
}

// The test harness opens popup.html?tab=<id> in a normal tab.
const forced = new URLSearchParams(location.search).get("tab");
const tab = forced
  ? await chrome.tabs.get(Number(forced)).catch(() => null)
  : (await chrome.tabs.query({ active: true, currentWindow: true }))[0];

let color = null;
let currentCat = null;
let categories = [];
let hostname = "";
let hasOriginPerm = false;
let busy = false;
const origin = originPattern(tab?.url ?? "");

const catSel = () => $("category").value || null;
const catPath = (id) => {
  const c = categories.find((x) => x.id === id);
  if (!c) return null;
  const p = c.parentId ? categories.find((x) => x.id === c.parentId) : null;
  return p ? `${p.name} › ${c.name}` : c.name;
};
const status = (text) => { $("status").textContent = text; };

function syncCatUi() {
  const inCat = !!catSel();
  $("colorField").classList.toggle("disabled", inCat);
  $("useGroup").disabled = inCat || tab.pinned;
  $("label").disabled = inCat || tab.pinned;
  $("catNote").hidden = !inCat && !tab.pinned;
}

// Plain words for the browser's own error text. The check is a real attempt to
// reach the page, so it is right for both Chrome and Edge and for managed machines.
function whyNotReachable(err) {
  const e = String(err ?? "");
  if (/gallery/i.test(e)) return "The browser doesn't let extensions change its own store pages.";
  if (/policy/i.test(e)) return "Your organization's policy blocks extensions on this site.";
  if (/browser page|chrome:|edge:|about:/i.test(e)) return "Browser pages can't be renamed or have their icon changed.";
  if (/unloaded/i.test(e)) return "This tab is asleep. Open it once, then try again.";
  if (/did not respond/i.test(e)) return "This page isn't responding. Reload it, then try again.";
  if ((tab.url ?? "").startsWith("file:")) return "To rename local files, turn on “Allow access to file URLs” for TabTint on the browser's extensions page.";
  return "TabTint can't change this page's title or icon.";
}

// ---------- swatches ----------
function renderSwatches() {
  const box = $("swatches");
  box.replaceChildren();
  const mk = (name, hex) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "sw" + (name ? "" : " none");
    b.dataset.color = name ?? "";
    b.title = name ?? "no color";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-label", name ?? "no color");
    b.setAttribute("aria-checked", String(color === name));
    if (hex) b.style.background = hex;
    b.addEventListener("click", () => { color = name; renderSwatches(); });
    box.append(b);
  };
  mk(null);
  for (const [n, hex] of Object.entries(COLORS)) mk(n, hex);
}

// ---------- rules list ----------
async function renderRules() {
  const rules = await send({ type: "rules:list" });
  $("ruleCount").textContent = rules.length;
  const ul = $("rules");
  ul.replaceChildren();
  for (const r of rules) {
    const li = document.createElement("li");
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = r.color ? COLORS[r.color] : "transparent";
    const txt = document.createElement("span");
    txt.className = "txt";
    const what = [r.title, catPath(r.categoryId)].filter(Boolean).join(" · ");
    txt.textContent = `${r.host}${what ? " → " + what : ""}`;
    li.append(dot, txt);
    if (!r.active) {
      // Saved, but TabTint was never given access to the site, so it does nothing yet.
      li.classList.add("off");
      const allow = document.createElement("button");
      allow.type = "button";
      allow.textContent = "allow";
      allow.title = "This rule is off until TabTint may access the site";
      allow.addEventListener("click", () => {
        chrome.permissions.request({ origins: [rulePermissionPattern(r.host)] })
          .catch(() => false)
          .then(renderRules);
      });
      li.append(allow);
    }
    const del = document.createElement("button");
    del.type = "button";
    del.textContent = "remove";
    del.addEventListener("click", async () => {
      await send({ type: "rules:delete", id: r.id });
      renderRules();
    });
    li.append(del);
    ul.append(li);
  }
}

// ---------- init ----------
async function init() {
  try { hostname = new URL(tab.url).hostname; } catch {}
  $("host").textContent = hostname || tab.title || "this tab";
  // Browser pages report chrome:// icons, which an extension page may not load.
  if (/^(https?|data):/i.test(tab.favIconUrl ?? "")) $("fav").src = tab.favIconUrl; else $("fav").hidden = true;

  const scope = $("ruleScope");
  const scopes = scopeOptions(hostname);
  for (const o of scopes) scope.append(new Option(o, o));
  if (!scopes.length) {
    $("siteRule").disabled = true;
    scope.disabled = true;
  }

  if (origin) hasOriginPerm = await chrome.permissions.contains({ origins: [origin] });

  const info = await send({ type: "get", tabId: tab.id });

  // Category picker: "Parent › Child" paths, parents first.
  categories = info.categories ?? [];
  currentCat = info.categoryId;
  for (const top of categories.filter((c) => !c.parentId)) {
    $("category").append(new Option(top.name, top.id));
    for (const ch of categories.filter((c) => c.parentId === top.id)) {
      $("category").append(new Option(`${top.name} › ${ch.name}`, ch.id));
    }
  }
  $("category").value = currentCat ?? "";
  $("category").addEventListener("change", syncCatUi);

  // What to show: this tab's own settings; else whatever is live in the page (the
  // extension was updated or reloaded and lost its notes); else the site rule.
  const own = info.state && !info.state.cleared && !info.state.fromRule ? info.state : null;
  const k = info.keeper;
  const live = !own && k?.active && k.template
    ? { title: k.template, favicon: !!k.icon, color: Object.keys(COLORS).find((n) => COLORS[n] === k.iconHex) ?? null }
    : null;
  const st = own ?? live ?? (info.state?.cleared ? null : info.rule);
  if (st) {
    $("title").value = st.title ?? "";
    color = st.color ?? null;
    $("useGroup").checked = st.useGroup ?? true;
    $("favicon").checked = st.favicon ?? true;
    $("label").value = st.label ?? "";
  }
  if (info.rule) {
    $("siteRule").checked = true;
    if (scopes.includes(info.rule.host)) scope.value = info.rule.host;
  }

  const warn = [];
  if (!info.scriptable) {
    warn.push(whyNotReachable(info.probeError) + (tab.pinned ? "" : " Group color and categories still work."));
    for (const id of ["title", "favicon", "persist", "siteRule"]) $(id).disabled = true;
    scope.disabled = true;
  }
  if (tab.pinned) {
    $("category").disabled = true;
    $("useGroup").checked = false;
    $("catNote").textContent = "Pinned tabs can't join a tab group, so group color and categories are off. Rename and favicon tint still work.";
  }
  if (info.siblings > 0) {
    warn.push(`This tab is already in a group with ${info.siblings} other tab(s); choosing a color recolors that whole group.`);
  }
  if (!own && k?.active && !k.template) {
    // A keeper from before the last update: it still renames the tab, but its settings are not readable.
    warn.push("This tab was renamed before TabTint was last updated. Apply to take it over, or Clear to undo it.");
  }
  if (info.iconBlocked) {
    warn.push("This site doesn't accept a tinted icon (usually its security policy blocks it), so its own icon is left alone. Rename and group color still work.");
    $("favicon").checked = false;
    $("favicon").disabled = true;
  }
  if (k?.dormant) {
    warn.push("This page builds its title from the current one, so TabTint stopped renaming it. A fixed name without {title} will hold.");
  } else if (k?.contested) {
    warn.push("This page keeps resetting its own title or icon. TabTint retries every few seconds rather than fighting it.");
  }
  if (warn.length) { $("warn").textContent = warn.join(" "); $("warn").hidden = false; }

  // Show the real shortcut: the browser drops a suggested key that is already taken.
  try {
    const sc = (await chrome.commands.getAll()).find((c) => c.name === "open-sidebar")?.shortcut;
    $("openPanel").title = sc ? `Open the categories sidebar (${sc})` : "Open the categories sidebar (no shortcut set)";
  } catch {}

  renderSwatches();
  syncCatUi();
  renderRules().catch(() => {});
}

// ---------- actions ----------
function collect() {
  const state = {
    title: $("title").disabled ? "" : $("title").value.trim(),
    color,
    useGroup: $("useGroup").checked && !$("useGroup").disabled,
    favicon: $("favicon").checked && !$("favicon").disabled,
    label: $("label").value.trim(),
  };
  // Filed under a category: the group and its color belong to the category.
  if (catSel()) { state.useGroup = false; state.color = null; state.label = ""; }
  return state;
}

$("apply").addEventListener("click", () => {
  if (busy) return;
  busy = true;
  const state = collect();
  const ruleHost = $("siteRule").checked && !$("siteRule").disabled ? $("ruleScope").value || null : null;
  const want = [];
  if ($("persist").checked && !$("persist").disabled && origin && !hasOriginPerm) want.push(origin);
  if (ruleHost) want.push(rulePermissionPattern(ruleHost));

  // 1. Ask for site access now, while this click still counts as a user gesture.
  //    The browser's prompt can take focus and close this popup, so nothing
  //    below waits for the answer before the work is handed over.
  const permission = want.length
    ? chrome.permissions.request({ origins: want }).catch(() => false)
    : Promise.resolve(true);

  // 2. Hand the whole job to the service worker in one message. It finishes there
  //    whether or not this popup is still open; when access is granted later the
  //    worker re-applies by itself (permissions.onAdded).
  const work = send({
    type: "popup:apply",
    tabId: tab.id,
    state,
    categoryId: catSel(),
    categoryChanged: catSel() !== currentCat,
    ruleHost,
  });

  Promise.all([work, permission]).then(([res, granted]) => {
    currentCat = catSel();
    if (granted && origin) hasOriginPerm = true;
    const notes = [];
    if ((state.title || state.favicon) && !res.titleApplied) notes.push(`Page not changed: ${whyNotReachable(res.reason)}`);
    else notes.push("Applied.");
    if (res.groupSkipped === "pinned") notes.push("Pinned tabs can't join a group, so no group color.");
    if (want.length && !granted) {
      notes.push(ruleHost
        ? "Site access was not granted: the rule is saved but stays off until you allow it under Site rules."
        : "Site access was not granted: this lasts until the tab leaves the site.");
    }
    status(notes.join(" "));
  }, (e) => status(`Error: ${e.message}`)).finally(() => {
    busy = false;
    renderRules().catch(() => {});
  });
});

$("clear").addEventListener("click", async () => {
  try {
    await send({ type: "clear", tabId: tab.id });
    $("title").value = "";
    $("label").value = "";
    color = null;
    renderSwatches();
    status("Cleared for this tab. Its category and any site rule stay as they are.");
  } catch (e) {
    status(`Error: ${e.message}`);
  }
});

$("openPanel").addEventListener("click", () => {
  if (!chrome.sidePanel?.open) { status("This browser version has no side panel for extensions."); return; }
  // Must be called synchronously in the click's user gesture.
  chrome.sidePanel.open({ windowId: tab.windowId }).then(() => window.close(), (e) => status(`Sidebar: ${e.message}`));
});

$("selftest").addEventListener("click", (e) => {
  e.preventDefault();
  chrome.tabs.create({ url: chrome.runtime.getURL(`selftest.html?tab=${tab.id}&window=${tab.windowId}`) });
});

$("title").addEventListener("keydown", (e) => { if (e.key === "Enter") $("apply").click(); });

if (tab) init().catch((e) => status(`Error: ${e.message}`));
else status("No tab to work on.");
