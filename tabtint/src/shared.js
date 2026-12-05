// Shared constants. Group colors are the fixed chrome.tabGroups.Color enum, the
// same nine names in Chrome and Edge. Each browser paints them in its own shades;
// the hex values here approximate Chrome's light theme and are only used for the
// favicon dot, the letter tile, and the swatches in our own UI.
export const COLORS = {
  grey: "#5f6368",
  blue: "#1a73e8",
  red: "#d93025",
  yellow: "#f9ab00",
  green: "#188038",
  pink: "#d01884",
  purple: "#a142f4",
  cyan: "#007b83",
  orange: "#fa903e",
};

// Schemes no extension can script, in any Chromium browser. Everything else is
// decided by actually trying: store pages, sites blocked by enterprise policy and
// file:// without file access differ per browser and per machine, and the browser's
// own answer is the only reliable one. Grouping works on all of these regardless.
const NEVER_SCRIPTABLE =
  /^(chrome|edge|about|devtools|view-source|chrome-extension|extension|chrome-search|chrome-untrusted|chrome-error|edge-extension|data|javascript):/i;

export function canTryScript(url) {
  return !!url && !NEVER_SCRIPTABLE.test(url);
}

export function originPattern(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    return `${u.protocol}//${u.hostname}/*`;
  } catch {
    return null;
  }
}

// Site rule hosts: "example.com" (exact) or "*.example.com" (domain + subdomains).
export function hostMatches(ruleHost, hostname) {
  ruleHost = ruleHost.toLowerCase();
  hostname = hostname.toLowerCase();
  if (ruleHost.startsWith("*.")) {
    const base = ruleHost.slice(2);
    return hostname === base || hostname.endsWith("." + base);
  }
  return hostname === ruleHost;
}

export function rulePermissionPattern(ruleHost) {
  return `*://${ruleHost.toLowerCase()}/*`;
}

// Choices for "Apply to every tab on …": this host, this host and its subdomains,
// and the site's main domain. There is no public-suffix list here, so the main
// domain is a guess that knows the common two-part suffixes (co.uk, com.au, …) and
// never offers a bare suffix such as "*.co.uk".
const SECOND_LEVEL = new Set(["co", "com", "org", "net", "gov", "ac", "edu", "or", "ne", "go", "mil"]);

export function scopeOptions(hostname) {
  hostname = (hostname || "").toLowerCase();
  if (!hostname) return [];
  const parts = hostname.split(".");
  const isIp = /^\[.*\]$/.test(hostname) || /^\d+(\.\d+){3}$/.test(hostname);
  if (isIp || parts.length < 2) return [hostname];
  const tld = parts.at(-1);
  const suffixLabels = tld.length === 2 && parts.length >= 3 && SECOND_LEVEL.has(parts.at(-2)) ? 2 : 1;
  const out = [hostname, "*." + hostname];
  if (parts.length > suffixLabels + 1) {
    const main = "*." + parts.slice(-(suffixLabels + 1)).join(".");
    if (!out.includes(main)) out.push(main);
  }
  return out;
}
