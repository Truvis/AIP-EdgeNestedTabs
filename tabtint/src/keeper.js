// Injected into a page's isolated world (never the page's own JS world). Holds the
// wanted tab title and favicon tint and puts them back when the page changes them.
//
// Things this file is careful about, each with a test in tests/test_review.py:
//   * A page that re-asserts its own title/icon from a MutationObserver would
//     ping-pong with ours inside one microtask checkpoint and freeze the tab.
//     Every re-assert goes through a limiter that backs off instead.
//   * Pages that save and restore document.title, or decorate it ("(3) " + title),
//     must not make our prefix pile up.
//   * The favicon is composed here, from the page's own icon element, so it works
//     for SVG icons and icons behind a login, needs no extra site access, and
//     follows the page when it swaps its icon (unread badges).
//   * A newer keeper replaces an older one left in the page by a previous version
//     of the extension.
(() => {
  const VERSION = 2;
  const old = window.__tabtint;
  if (old) {
    if (old.v === VERSION) return;
    try {
      if (old.dispose) old.dispose();
      else old.set({ template: null, iconHref: null }); // 1.0/1.1 keeper: turn it off
    } catch { /* an orphaned keeper we cannot talk to; ours takes over below */ }
  }

  const MAX_TITLE = 400;      // longer than this means a runaway; stop renaming this page
  const BURST = 20;           // re-asserts allowed per second before backing off
  const BACKOFF_MIN = 500;
  const BACKOFF_MAX = 16000;
  const WATCH = 1000;         // a change this soon after a retry counts as the page fighting back
  const ICON_SIZE = 32;
  const GRACE = 2000;         // how long to wait for the browser to show the page's icon before using a letter tile

  const st = {
    template: null,           // e.g. "PROD · {title}"
    pageTitle: "",            // the page's own title: what {title} expands to
    lastSeen: null,           // document.title as we last wrote or accepted it; null = not written yet
    history: new Map(),       // our recent outputs -> the page title each was rendered from
    dormant: false,           // gave up on this document (runaway title)
    adoptedLen: 0,            // length of the last page title we adopted
    growth: 0,                // consecutive adoptions that were longer than the one before
    icon: null,               // { hex, letter } while tinting
    approved: new Set(),      // network icon URLs the browser has shown for this tab
    repointed: null,          // the icon URL the page wrote into our link element, if it did
    waitFor: null,            // an icon we are waiting for the browser to show
    waitSince: 0,
    waitTimer: null,
    iconKey: null,            // what `rendered` currently shows
    pendingKey: null,
    rendered: null,           // data: URL wanted on our <link>
    iconKind: null,           // "page" (tinted real icon) | "tile" (colored letter fallback)
    iconBlocked: false,       // this page's CSP refuses data: images, so no tinted icon here
    cache: new Map(),         // iconKey -> { url, kind }
    stash: [],                // the page's own icon <link>s, detached while we tint
    job: 0,
    root: null, head: null, titleNode: null,
  };

  // ---------- limiter ----------
  // Normal: up to BURST writes per second. Beyond that: stop, retry once after a
  // back-off. If the page undoes the retry straight away, back off twice as long.
  function makeLimiter(retry) {
    let hits = [];
    let coolingUntil = 0;
    let backoff = BACKOFF_MIN;
    let probeAt = 0;
    let probing = false;
    let timer = null;
    let lastDenied = 0;
    const arm = (now) => {
      lastDenied = now;
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        probing = true;
        try { retry(); } finally { probing = false; }
      }, Math.max(0, coolingUntil - now));
    };
    return {
      // True while the page has recently been undoing our writes.
      get tripped() { return lastDenied > 0 && performance.now() - lastDenied < 20000; },
      allow() {
        const now = performance.now();
        if (probing) { probing = false; probeAt = now; return true; }
        if (now < coolingUntil) { arm(now); return false; }
        if (probeAt) {
          if (now - probeAt < WATCH) {            // contested again
            backoff = Math.min(backoff * 2, BACKOFF_MAX);
            coolingUntil = now + backoff;
            probeAt = 0;
            arm(now);
            return false;
          }
          probeAt = 0; backoff = BACKOFF_MIN; hits = [];   // the retry stuck
        }
        hits = hits.filter((t) => now - t < 1000);
        if (hits.length >= BURST) {
          coolingUntil = now + backoff;
          arm(now);
          return false;
        }
        hits.push(now);
        return true;
      },
      reset() {
        clearTimeout(timer); timer = null;
        hits = []; coolingUntil = 0; backoff = BACKOFF_MIN; probeAt = 0; probing = false; lastDenied = 0;
      },
    };
  }

  // ---------- title ----------
  const titleEl = () => document.querySelector("title");
  // While <head> is still being parsed and the page's own <title> has not arrived,
  // writing document.title would create a second <title> ahead of the real one and
  // hide the page's title from us for good. Wait until there is one, or <body> has
  // started (head is done), or parsing has finished.
  const canWriteTitle = () => document.readyState !== "loading" || !!document.body || !!titleEl();
  const hasTitleSlot = () => /\{title\}/.test(st.template);

  // Single pass with a function replacement: "$&", "$$" or "{host}" inside the
  // page's title must come through literally.
  const render = (pageTitle) =>
    st.template.replace(/\{(title|host)\}/g, (_, k) => (k === "title" ? pageTitle : location.hostname));

  function remember(output, pageTitle) {
    st.history.delete(output);
    st.history.set(output, pageTitle);
    if (st.history.size > 8) st.history.delete(st.history.keys().next().value);
  }

  function writeTitle() {
    if (st.template == null || st.dormant || !canWriteTitle()) return;
    const want = render(st.pageTitle);
    if (document.title !== want) document.title = want;
    // Read back: the getter trims and collapses whitespace, so comparing against
    // `want` later would misread our own write as a change made by the page.
    st.lastSeen = document.title;
    remember(st.lastSeen, st.pageTitle);
  }

  const titleLimiter = makeLimiter(() => checkTitle());

  function checkTitle() {
    if (st.template == null || st.dormant) return;
    const cur = document.title;
    if (st.lastSeen === null) {                    // nothing written yet (waiting for the parser)
      st.pageTitle = cur;
      writeTitle();
      return;
    }
    if (cur === st.lastSeen) return;
    // The page put back a title we produced earlier (save/restore on blur/focus).
    if (st.history.has(cur)) {
      st.pageTitle = st.history.get(cur);
      st.lastSeen = cur;
      return;
    }
    // Something wrapped our title in place ("(3) " + ours): keep both, don't fight.
    if (hasTitleSlot()) {
      for (const [output, pageTitle] of [...st.history].reverse()) {
        if (output.length >= 4 && cur.includes(output)) {
          st.pageTitle = cur.replace(output, () => pageTitle);
          st.lastSeen = cur;
          return;
        }
      }
    }
    // Runaway guard. A page that builds its title from the current one (scrolling
    // titles) feeds our prefix back to us on every change. A long title that is
    // still growing, or one we are being fought over, means stop for this document.
    st.growth = cur.length > st.adoptedLen ? st.growth + 1 : 0;
    st.adoptedLen = cur.length;
    if (cur.length > MAX_TITLE && (st.growth >= 5 || titleLimiter.tripped)) {
      st.dormant = true;
      return;
    }
    // The page set a new title of its own: adopt it as {title} and put ours back.
    if (!titleLimiter.allow()) return;
    st.pageTitle = cur;
    writeTitle();
  }

  // ---------- favicon ----------
  const REL_ICON = /(^|\s)icon(\s|$)/i;
  const isOurs = (el) => el.dataset?.tabtint === "1";
  const isIconLink = (el) => el.nodeName === "LINK" && REL_ICON.test(el.getAttribute("rel") || "") && !isOurs(el);
  const ourLink = () => document.querySelector('link[data-tabtint="1"]');
  const foreignLinks = () => [...document.querySelectorAll("link")].filter(isIconLink);
  const defaultIcon = () => (/^https?:$/.test(location.protocol) ? location.origin + "/favicon.ico" : null);

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      let cross = false;
      try { cross = !/^data:/i.test(src) && new URL(src, location.href).origin !== location.origin; } catch {}
      // A cross-origin icon without CORS headers would taint the canvas; ask for
      // CORS so it either loads cleanly or fails over to the letter tile.
      if (cross) img.crossOrigin = "anonymous";
      const t = setTimeout(() => reject(new Error("timeout")), 5000);
      img.onload = () => { clearTimeout(t); resolve(img); };
      img.onerror = () => { clearTimeout(t); reject(new Error("load")); };
      img.src = src;
    });
  }

  function canvas() {
    const c = document.createElement("canvas");
    c.width = c.height = ICON_SIZE;
    return [c, c.getContext("2d")];
  }

  function paintDot(g, hex) {
    const S = ICON_SIZE;
    g.fillStyle = "#fff";                          // white ring so the dot reads on dark icons
    g.beginPath(); g.arc(S - 8, S - 8, 8, 0, Math.PI * 2); g.fill();
    g.fillStyle = hex;
    g.beginPath(); g.arc(S - 8, S - 8, 6, 0, Math.PI * 2); g.fill();
  }

  async function compose(src, hex, letter) {
    const S = ICON_SIZE;
    if (src) {
      try {
        const img = await loadImage(src);
        const [c, g] = canvas();
        const w = img.naturalWidth || S;
        const h = img.naturalHeight || S;
        const k = Math.min(S / w, S / h);                 // fit inside the square, keep proportions
        g.drawImage(img, (S - w * k) / 2, (S - h * k) / 2, w * k, h * k);
        paintDot(g, hex);
        return { url: c.toDataURL("image/png"), kind: "page" };
      } catch { /* missing, undecodable, or cross-origin without CORS */ }
    }
    const [c, g] = canvas();
    g.fillStyle = hex;
    g.beginPath(); g.roundRect(1, 1, S - 2, S - 2, 7); g.fill();
    g.fillStyle = "#fff";
    g.font = "bold 20px sans-serif";
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.fillText((letter || "•").toUpperCase(), S / 2, S / 2 + 1);
    paintDot(g, hex);
    return { url: c.toDataURL("image/png"), kind: "tile" };
  }

  // Rule for everything below: this script never fetches an icon URL on the page's
  // say-so. Image loads made from here bypass the page's Content Security Policy
  // (verified), so loading whatever a <link rel="icon"> names would let injected
  // markup reach out where the page's own policy forbids it. A network icon is used
  // only after the browser itself has shown it as this tab's favicon; the worker
  // passes that URL in `seen`. data: and blob: icons involve no request.
  const isLocal = (src) => /^(data|blob):/i.test(src);
  const usable = (src) => isLocal(src) || st.approved.has(src);

  // Which of the page's icon links the browser would show: the last one declared
  // whose media query (light/dark variants) matches.
  function pickIcon(links) {
    const fits = links.filter((l) => {
      try { return !l.media || matchMedia(l.media).matches; } catch { return true; }
    });
    return (fits.length ? fits : links).at(-1);
  }

  // The icon the page currently asks for. A page can declare several (sizes,
  // light/dark); the browser's own choice, once known, beats our guess.
  function wanted() {
    const ours = ourLink();
    const live = foreignLinks();
    if (live.length) {
      st.repointed = null;                         // the page speaks through its own elements again
    } else if (ours && st.rendered && ours.getAttribute("href") !== st.rendered && ours.href) {
      st.repointed = ours.href;                    // the page repointed "the" icon link, which is ours
    }
    if (st.repointed) return st.repointed;
    const pool = live.length ? live : st.stash;
    if (!pool.length) return defaultIcon();        // no icon element: browsers fall back to /favicon.ico
    const hrefs = pool.map((l) => l.href).filter(Boolean);
    const shown = [...st.approved].reverse().find((u) => hrefs.includes(u));
    return shown ?? (pickIcon(pool).href || null);
  }

  // The page may keep a reference to its own (now detached) icon element and
  // update that. Put the element back, so the browser evaluates the new icon under
  // the page's policy like any other.
  const stashObs = new MutationObserver((records) => {
    if (!st.icon || st.iconBlocked) return;
    const link = records[records.length - 1].target;
    const i = st.stash.indexOf(link);
    if (i < 0) return;
    st.stash.splice(i, 1);
    (document.head || document.documentElement).appendChild(link);   // the head observer takes it from here
  });

  function stashForeign() {
    for (const link of foreignLinks()) {
      if (!st.stash.includes(link)) {
        st.stash.push(link);
        stashObs.observe(link, { attributes: true, attributeFilter: ["href"] });
      }
      link.remove();
    }
  }

  // Head still being parsed: the page's icon links may not exist yet. The observer
  // and DOMContentLoaded call back in.
  const headPending = () => document.readyState === "loading" && !document.body;
  const waitingFor = (want) =>
    !!want && !usable(want) && st.waitFor === want && performance.now() - st.waitSince < GRACE;

  // Fired without await from synchronous code, so it must never reject.
  const refreshIcon = () => composeAndShow().catch(() => {});

  async function composeAndShow() {
    if (!st.icon || st.iconBlocked || headPending()) return;
    const want = wanted();
    let src = want;
    if (want && !usable(want)) {
      // The browser has not shown this icon (yet). Give it the chance: if the page
      // put its own link next to ours, take ours out so theirs gets evaluated.
      const now = performance.now();
      if (st.waitFor !== want) { st.waitFor = want; st.waitSince = now; }
      if (now - st.waitSince < GRACE) {
        if (foreignLinks().length) ourLink()?.remove();
        clearTimeout(st.waitTimer);
        st.waitTimer = setTimeout(refreshIcon, GRACE - (now - st.waitSince) + 30);
        return;
      }
      src = null;       // never shown: missing, or refused by the page's policy. Letter tile.
    } else {
      st.waitFor = null;
    }
    stashForeign();
    const key = `${src}|${st.icon.hex}|${st.icon.letter}`;
    if (key !== st.iconKey) {
      if (key === st.pendingKey) return;           // already being composed
      let out = st.cache.get(key);
      if (!out) {
        const job = ++st.job;
        st.pendingKey = key;
        try { out = await compose(src, st.icon.hex, st.icon.letter); }
        catch { out = null; }
        finally { if (st.pendingKey === key) st.pendingKey = null; }
        if (!out || job !== st.job || !st.icon) return;      // failed, superseded or cleared
        st.cache.set(key, out);
        if (st.cache.size > 6) st.cache.delete(st.cache.keys().next().value);
      }
      st.iconKey = key;
      st.rendered = out.url;
      st.iconKind = out.kind;
    }
    let link = ourLink();
    if (!link) {
      link = document.createElement("link");
      link.dataset.tabtint = "1";
      (document.head || document.documentElement).appendChild(link);
    }
    if (!REL_ICON.test(link.getAttribute("rel") || "")) link.setAttribute("rel", "icon");
    if (link.getAttribute("href") !== st.rendered) link.setAttribute("href", st.rendered);
  }

  const iconLimiter = makeLimiter(() => checkIcon());

  function checkIcon() {
    if (!st.icon || st.iconBlocked || headPending()) return;
    const link = ourLink();
    const retargeted = !!link && !!st.rendered && link.getAttribute("href") !== st.rendered;
    const dirty = !link || retargeted || foreignLinks().length > 0;
    if (!dirty) return;                            // includes the echoes of our own writes
    if (waitingFor(wanted())) return;              // stepped aside on purpose; the timer or the worker calls back
    if (!iconLimiter.allow()) return;
    refreshIcon();
  }

  // Take our link out and give the page its own icon links back.
  function unstash() {
    st.job++;
    clearTimeout(st.waitTimer);
    st.repointed = null;
    st.waitFor = st.iconKey = st.pendingKey = st.rendered = st.iconKind = null;
    ourLink()?.remove();
    stashObs.disconnect();
    const head = document.head || document.documentElement;
    for (const link of st.stash) head.appendChild(link);
    st.stash = [];
    iconLimiter.reset();
  }

  function restoreIcon() {
    st.icon = null;
    unstash();
  }

  // The tinted icon is a data: URL. A site whose Content Security Policy does not
  // allow data: images has it refused by the browser, silently as far as the page
  // can tell (no event fires for a favicon). The service worker can see that the
  // tab never took our icon, and calls this: back out, leave the site's icon alone.
  function blockIcon() {
    if (!st.icon || st.iconBlocked) return;
    st.iconBlocked = true;
    unstash();
  }

  // ---------- watching ----------
  // Only <head> is watched (plus the <title> if it lives elsewhere), not the whole
  // document: a busy app mutates <body> thousands of times a second and none of
  // that concerns us.
  const obs = new MutationObserver(() => {
    if (document.documentElement !== st.root || document.head !== st.head || titleEl() !== st.titleNode) attach();
    checkTitle();
    checkIcon();
  });

  function attach() {
    obs.disconnect();
    st.root = document.documentElement;
    st.head = document.head;
    st.titleNode = titleEl();
    obs.observe(st.root || document, { childList: true });          // <head> added or replaced
    if (st.head) {
      obs.observe(st.head, {
        subtree: true, childList: true, characterData: true,
        attributes: true, attributeFilter: ["href", "rel"],
      });
    }
    if (st.titleNode && !(st.head && st.head.contains(st.titleNode))) {
      obs.observe(st.titleNode, { subtree: true, childList: true, characterData: true });
    }
  }

  function watch() {
    if (st.template != null || st.icon) attach();
    else { obs.disconnect(); st.root = st.head = st.titleNode = null; }
  }

  const onParsed = () => { checkTitle(); refreshIcon(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", onParsed, { once: true });

  // ---------- API used by the service worker ----------
  function info() {
    return {
      v: VERSION,
      title: document.title,
      pageTitle: st.template != null && st.lastSeen !== null ? st.pageTitle : document.title,
      active: st.template != null,
      template: st.template,
      icon: !st.icon ? null : st.iconBlocked ? "blocked" : st.iconKind || "pending",
      iconUrl: st.icon && !st.iconBlocked ? st.rendered : null,
      // The page's own icons: what the tab keeps showing if ours is refused.
      pageIcons: st.icon ? [...st.approved] : [],
      iconHex: st.icon ? st.icon.hex : null,
      contested: titleLimiter.tripped || iconLimiter.tripped,
      dormant: st.dormant,
    };
  }

  function set({ template = null, icon = null } = {}) {
    template = template == null || template === "" ? null : String(template);
    if (template !== st.template) {
      const wasActive = st.template != null;
      const wrote = st.lastSeen !== null;
      st.template = template;
      st.history.clear();
      st.dormant = false;
      st.growth = 0;
      st.adoptedLen = 0;
      titleLimiter.reset();
      if (template == null) {
        if (wrote && document.title !== st.pageTitle) document.title = st.pageTitle;
        st.lastSeen = null;
      } else {
        // No rename was active, so the current title is the page's own.
        if (!wasActive || !wrote) { st.pageTitle = document.title; st.lastSeen = null; }
        writeTitle();
      }
    } else if (template != null) {
      checkTitle();
    }

    const want = icon && icon.hex ? { hex: String(icon.hex), letter: String(icon.letter || "") } : null;
    if (want) {
      // `seen`: what the browser currently shows as this tab's icon (never our own tint).
      if (icon.seen && !isLocal(icon.seen) && icon.seen !== st.rendered) {
        st.approved.add(String(icon.seen));
        if (st.approved.size > 20) st.approved.delete(st.approved.values().next().value);
      }
      st.icon = want;
      refreshIcon();
    } else if (st.icon || ourLink()) {
      restoreIcon();
    }
    watch();
    return info();
  }

  function dispose() {
    try { set({}); } catch {}
    obs.disconnect();
    stashObs.disconnect();
    titleLimiter.reset();
    iconLimiter.reset();
    document.removeEventListener("DOMContentLoaded", onParsed);
    if (window.__tabtint === api) delete window.__tabtint;
  }

  const api = { v: VERSION, set, info, blockIcon, dispose };
  window.__tabtint = api;
})();
