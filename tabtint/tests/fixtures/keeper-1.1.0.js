// Injected into the page's isolated world. Holds the desired title/favicon and
// re-asserts them when the page (SPA routers, notification counters) changes
// them back. Idempotent: a second injection is a no-op.
(() => {
  if (window.__tabtint) return;

  const st = {
    template: null,      // e.g. "PROD · {title}"
    iconHref: null,      // data: URL for the tinted favicon
    pageTitle: document.title,
    lastApplied: null,
    stashedIcons: [],
    observer: null,
  };

  const render = () =>
    st.template
      .replaceAll("{title}", st.pageTitle)
      .replaceAll("{host}", location.hostname);

  function applyTitle() {
    if (st.template == null) return;
    const want = render();
    if (document.title !== want) document.title = want;
    // Read back: the title getter strips/collapses whitespace, so comparing to
    // `want` would misread our own write as a page change and loop.
    st.lastApplied = document.title;
  }

  const isIconLink = (el) =>
    el instanceof HTMLLinkElement && /(^|\s)icon(\s|$)/i.test(el.rel) && !el.dataset.tabtint;

  function applyIcon() {
    if (!st.iconHref) return;
    const head = document.head || document.documentElement;
    for (const link of [...document.querySelectorAll("link")].filter(isIconLink)) {
      st.stashedIcons.push(link);
      link.remove();
    }
    let ours = document.querySelector("link[data-tabtint]");
    if (!ours) {
      ours = document.createElement("link");
      ours.rel = "icon";
      ours.dataset.tabtint = "1";
      head.appendChild(ours);
    }
    if (ours.href !== st.iconHref) ours.href = st.iconHref;
  }

  function restoreIcon() {
    document.querySelector("link[data-tabtint]")?.remove();
    const head = document.head || document.documentElement;
    for (const link of st.stashedIcons) head.appendChild(link);
    st.stashedIcons = [];
  }

  function onMutate() {
    // A title change we did not make is the page updating its own title:
    // adopt it as the new {title} value, then re-assert ours.
    if (st.template != null && document.title !== st.lastApplied) {
      st.pageTitle = document.title;
      applyTitle();
    }
    if (st.iconHref) {
      const foreign = [...document.querySelectorAll("link")].some(isIconLink);
      const oursMissing = !document.querySelector("link[data-tabtint]");
      if (foreign || oursMissing) applyIcon();
    }
  }

  function ensureObserver() {
    if (st.observer) return;
    st.observer = new MutationObserver(onMutate);
    st.observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
    });
  }

  function stopObserverIfIdle() {
    if (st.template == null && !st.iconHref && st.observer) {
      st.observer.disconnect();
      st.observer = null;
    }
  }

  window.__tabtint = {
    set({ template, iconHref }) {
      if (template === null || template === undefined || template === "") {
        if (st.template != null) {
          st.template = null;
          st.lastApplied = st.pageTitle;
          document.title = st.pageTitle;
        }
      } else {
        st.template = String(template);
        applyTitle();
      }
      if (iconHref) {
        st.iconHref = iconHref;
        applyIcon();
      } else if (st.iconHref) {
        st.iconHref = null;
        restoreIcon();
      }
      if (st.template != null || st.iconHref) ensureObserver();
      else stopObserverIfIdle();
      return { title: document.title, pageTitle: st.pageTitle };
    },
    info() {
      return { title: document.title, pageTitle: st.pageTitle, active: st.template != null };
    },
  };
})();
