# AIP-EdgeNestedTabs: TabTint

**TabTint** is a Manifest V3 browser extension for **Microsoft Edge** and **Google Chrome** that renames tabs, color-codes them, and files them into **categories and sub-categories**. In the tab strip the categories appear as native tab groups named `Category › Sub`, and the sidebar shows them as a real tree.

One package works in both browsers without changes. Current version: **1.2.0**.

![TabTint in Chrome: colored tab groups named "Clients › Northwind", "Clients › Contoso" and "Ops › Incidents", renamed "PROD ·" and "STAGING ·" tabs with tinted favicons, and the TabTint sidebar showing the category tree](docs/screenshots/hero-sidebar.png)

<sub>A red `PROD` group made from the popup. A yellow `Staging` category filled automatically by a site rule. `Clients` and `Ops` categories with sub-categories. A loose tab that only has a tinted favicon. On the right, the same structure in the TabTint sidebar.</sub>

---

- [What it does](#what-it-does)
- [Install](#install)
- [Rename and color a tab](#1-rename-and-color-a-tab-popup)
- [Categories and sub-categories](#2-categories-and-sub-categories-sidebar)
- [Site rules](#3-site-rules-every-tab-on-a-site)
- [Vertical tabs](#4-vertical-tabs)
- [Check that it works: the self-test](#5-check-that-it-works-the-self-test)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [What the browser does not allow](#what-the-browser-does-not-allow)
- [Permissions and privacy](#permissions-and-privacy)
- [Repository layout](#repository-layout)
- [Develop and test](#develop-and-test)
- [About the screenshots](#about-the-screenshots)

## What it does

| Feature | Example |
|---|---|
| **Rename a tab** with a template | `PROD · {title}` turns "Billing Console - Invoices" into "PROD · Billing Console - Invoices" |
| **Color a tab** with a native tab group, a tinted favicon, or both | A red `PROD` group, or a green dot on the site's own icon |
| **Two-level categories** on native tab groups | `Clients › Northwind` and `Clients › Contoso` share the parent's color unless you give one its own |
| **Sidebar tree** | Category → sub-category → tabs. Drag tabs in, rename, recolor, collapse, delete |
| **Site rules** | "Every tab on `*.staging.test` is renamed `STAGING · {title}` and filed under Staging" |
| **Self-test** | One click checks every feature in the browser you're using |

| Before | ![Tab strip before TabTint: plain tabs](docs/screenshots/tabstrip-before.png) |
|---|---|
| **After** | ![Tab strip after TabTint: PROD and Staging groups, renamed tabs, Clients › Northwind and Clients › Contoso category groups, tinted favicons](docs/screenshots/tabstrip-after.png) |

## Install

To install from this repository, load it unpacked:

1. Download [`release/tabtint-1.2.0-store.zip`](release/tabtint-1.2.0-store.zip) (you can verify it with the SHA-256 checksum below).
2. Unzip it into a folder you'll keep, for example `%USERPROFILE%\Extensions\tabtint` or `~/Extensions/tabtint`. Avoid Downloads and OneDrive: the browser loads the extension from that path every time it starts.
3. Load it:
   - **Edge:** go to `edge://extensions`, turn on **Developer mode**, click **Load unpacked**, and pick the folder.
   - **Chrome:** go to `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, and pick the folder.
4. Pin it: open the puzzle-piece **Extensions** menu and pin **TabTint** so its icon stays on the toolbar.
5. Run the [self-test](#5-check-that-it-works-the-self-test) once.

To update later, replace the folder's contents and click the reload icon on TabTint's card on the extensions page.

**Checksum** (SHA-256 of `tabtint-1.2.0-store.zip`):

```
f4c792f1f6d161ae19868a6d6f6a03cef64fd39e78f16ce1cb2fd9435f529f83
```

Windows (PowerShell), to verify and unzip:

```powershell
(Get-FileHash "$env:USERPROFILE\Downloads\tabtint-1.2.0-store.zip" -Algorithm SHA256).Hash
```

```powershell
Expand-Archive "$env:USERPROFILE\Downloads\tabtint-1.2.0-store.zip" -DestinationPath "$env:USERPROFILE\Extensions\tabtint" -Force
```

macOS / Linux:

```bash
shasum -a 256 ~/Downloads/tabtint-1.2.0-store.zip
```

```bash
mkdir -p ~/Extensions/tabtint && unzip -o ~/Downloads/tabtint-1.2.0-store.zip -d ~/Extensions/tabtint
```

To roll it out across a fleet (Chrome Web Store, Edge Add-ons, `ExtensionInstallForcelist` policy, a self-hosted CRX), see [tabtint/README.md §8 and §9](tabtint/README.md#8-package).

## 1. Rename and color a tab (popup)

Click the TabTint icon on the toolbar, or press **Alt+Shift+K**. The popup works on the tab you're looking at and shows that tab's current settings.

<p align="center"><img src="docs/screenshots/popup.png" width="420" alt="TabTint popup on billing.prod.example.com: tab title 'PROD · {title}', red selected, Color via tab group with label PROD, Tint favicon and Keep after reload checked"></p>

| Field | What it does |
|---|---|
| **Tab title** | A template. `{title}` is the page's own title, `{host}` is its hostname. A name without `{title}` is fixed. Leave it empty to keep the page's title. |
| **Category** | Files the tab into a category or sub-category. The group and color then come from the category, so the color row turns off. |
| **Color** | One of the nine native tab group colors: grey, blue, red, yellow, green, pink, purple, cyan, orange. |
| **Color via tab group** | Puts the tab in a group of that color. The optional label becomes the group's name in the tab strip (`PROD` above). |
| **Tint favicon** | Draws a dot of the chosen color on the site's own icon. This works without a group and on pinned tabs too. |
| **Keep after reload (this site)** | Asks once for access to this one site, so the name and icon come back after a reload. |
| **Apply to every tab on …** | Saves a [site rule](#3-site-rules-every-tab-on-a-site). |
| **Clear** | Undoes TabTint's changes on this tab. Its category and any site rule stay. |
| **Sidebar** | Opens the categories sidebar. |
| **Self-test** | Opens the [self-test](#5-check-that-it-works-the-self-test). |

Click **Apply**. The tab strip updates right away.

Good to know:

- If the page changes its own title (a chat app showing unread counts, for example), TabTint puts your prefix back. A page that fights back in a loop is retried on a back-off instead of being fought, and the popup tells you so.
- Browser pages (`edge://`, `chrome://`) and the extension stores can't be renamed or have their icon changed. Group color and categories still work on them, and the popup explains why the other options are off.
- Pinned tabs can't join a group (grouping would unpin them), so on a pinned tab only the rename and the favicon tint apply.

## 2. Categories and sub-categories (sidebar)

Open the sidebar with **Alt+Shift+L**, or with **Sidebar** in the popup.

<p align="center">
  <img src="docs/screenshots/sidebar-actions.png" width="360" alt="TabTint sidebar with the Clients row hovered, showing +tab, +sub, rename and del actions">
  &nbsp;&nbsp;
  <img src="docs/screenshots/sidebar-color-picker.png" width="360" alt="TabTint sidebar with the color picker open on the Contoso sub-category">
</p>

- **+ Category** adds a top-level category. Each new one gets the next unused color.
- Hover over a category to see its actions:
  - **+tab** moves the active tab into it.
  - **+sub** adds a sub-category (two levels at most).
  - **rename** renames it (double-clicking the name does the same).
  - **del** deletes it after a second click to confirm. Its tabs are ungrouped, never closed.
- Click a category's **color dot** to recolor it (right-hand picture). A sub-category uses its parent's color until you give it its own. The dashed circle sets it back to "inherit".
- **Drag a tab** from the tree onto a category to file it. Click a tab, or focus it and press Enter, to switch to it.
- **Filter tabs** narrows the tree by title or URL.
- Below the categories, the tree lists your other tab groups and the tabs that aren't in a category.

You can also file the current tab from the popup's **Category** list.

**How it maps to the tab strip.** Native tab groups can't be nested, so each category that holds tabs becomes one real tab group per window, named `Category › Sub` and placed next to the rest of its family. Renaming, recoloring, collapsing and deleting in the sidebar carry through to those groups. Collapse **Clients** in the sidebar, for example, and both of its groups collapse in the tab strip:

![Clients collapsed in the sidebar; its two groups, Clients › Northwind and Clients › Contoso, are collapsed in the vertical tab strip](docs/screenshots/collapse.png)

**The group's name is its identity.** A group named exactly like a category's path belongs to that category, so categories survive a browser restart, a reopened window, a restored saved group, or a group dragged to another window. If you rename a category's group in the tab strip, it becomes an ordinary group again and TabTint leaves it alone.

The first time you open the sidebar it may say *Tab titles are hidden until TabTint may read them*. Click **Allow** to grant the optional `tabs` permission so it can show every tab's title.

## 3. Site rules (every tab on a site)

Set things up once, and every tab on a site gets them automatically, including tabs that are already open.

<p align="center"><img src="docs/screenshots/popup-site-rule.png" width="420" alt="TabTint popup on billing.staging.test: title 'STAGING · {title}', category Staging, 'Apply to every tab on *.staging.test' checked, and the Site rules list showing '*.staging.test → STAGING · {title} · Staging'"></p>

1. Open a tab on the site and open the popup.
2. Set a title template, a category and/or a color.
3. Tick **Apply to every tab on** and choose the scope: the exact host (`billing.staging.test`), the host and its subdomains, or the whole main domain (`*.staging.test`).
4. Click **Apply**. The browser asks for access to that site the first time.

In the screenshot, the rule renames every `*.staging.test` tab to `STAGING · {title}` and files it under the **Staging** category. Both staging tabs in the [hero picture](#aip-edgenestedtabs-tabtint) got that from this one rule.

- The rule reaches tabs that are already open as soon as you save it, and new tabs as they load.
- A tab that leaves the site, or whose rule you delete, goes back to normal.
- Settings made directly on a tab beat the rule for that tab only.
- **Tip: file the rule into a category if you want all of the site's tabs in one group.** With a color-only rule (no category), the tab you created the rule from keeps its own settings and its own group, and every *other* matching tab shares a second group with the same name and color. Filing into a category puts them all in the category's single group, as above.
- Open **Site rules (n)** at the bottom of the popup to see your rules or **remove** one. A rule saved without site access is listed as *off*, with an **allow** button.

## 4. Vertical tabs

Groups read most like a tree with vertical tabs: Edge has them built in, and Chrome offers them as **Show tabs vertically** when you right-click the tab strip. Each `Category › Sub` group becomes a colored header with its tabs listed under it, full titles included.

![Chrome with vertical tabs: PROD, Staging, Clients › Northwind, Clients › Contoso and Ops › Incidents group headers with their renamed, favicon-tinted tabs, and the TabTint sidebar open on the right](docs/screenshots/vertical-tabs.png)

## 5. Check that it works: the self-test

Do this once in each browser you use:

1. Open a normal website (not a browser page).
2. Open the TabTint popup and click **Self-test** at the bottom.
3. Click **Run self-test**.

It runs TabTint's real code in your browser:

- the APIs it needs and the shortcuts that actually registered;
- rename and favicon tint;
- a temporary category with native groups (file, join, order, rename, recolor, collapse, re-adopt, delete);
- the same rename and tint on the website you came from;
- opening the sidebar.

It removes everything it creates. **Copy results** puts a plain-text report on the clipboard.

<p align="center"><img src="docs/screenshots/selftest.png" width="600" alt="TabTint self-test page: All checks passed: 18 passed, 0 failed, 0 skipped, with sections This browser, Rename and favicon, Categories on native tab groups, On a real website, and Sidebar"></p>

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| **Alt+Shift+K** | Open the TabTint popup for the current tab |
| **Alt+Shift+L** | Open the categories sidebar |

If another extension already uses a key, the browser leaves that shortcut unassigned, and the self-test shows it as *not assigned*. You can change both shortcuts at `edge://extensions/shortcuts` or `chrome://extensions/shortcuts`.

## What the browser does not allow

TabTint uses only the browser's public extension APIs, so a few things aren't possible. [`tabtint/README.md` §2](tabtint/README.md#2-what-the-platform-allows) has the details with sources.

- **No nested groups in the tab strip.** A native group has a title, a color and a collapsed flag, but no parent. That's why sub-categories show up as `Category › Sub` groups and the real tree lives in the sidebar.
- **Nine colors only.** Group colors are a fixed set, and each browser paints them in its own shades.
- **Browser and store pages can't be renamed.** You can still group and categorize them.
- **Pinned tabs can't be in a group.**
- **Renames last until the tab closes.** To have them come back after a browser restart, use a site rule. Categories survive restarts on their own.
- **The page can see its renamed title.** The page can read and overwrite its own title; TabTint puts yours back.

## Permissions and privacy

| Permission | Why |
|---|---|
| `tabGroups` | Create and color the groups. This is the only install-time warning: "View and manage your tab groups". |
| `activeTab`, `scripting` | Rename and tint the tab you clicked TabTint on. |
| `storage` | Keep categories, rules and per-tab settings. |
| `sidePanel` | The categories sidebar. |
| `tabs` *(optional)* | Show every tab's title in the sidebar. Asked for by its **Allow** banner. |
| Site access *(optional, one site at a time)* | Needed for **Keep after reload** and site rules. Asked for per site, never for all sites at install. |

TabTint makes **no network requests**. It has no `host_permissions`, no content scripts that run on their own, and nothing a web page can reach. Categories and rules live in the browser profile's local extension storage, and per-tab state is cleared when the browser closes. Nothing leaves the machine. For how the injected script avoids loading anything a page's Content Security Policy would block, see [tabtint/README.md §3 and §6](tabtint/README.md#6-design).

## Repository layout

```
release/tabtint-1.2.0-store.zip   Ready-to-install package (identical to tabtint/src)
tabtint/src/                      Extension source: load this folder unpacked to develop
tabtint/tests/                    100 end-to-end tests (Playwright + real Chromium)
tabtint/scripts/package.py        Builds the store zip, or a signed CRX + update.xml
tabtint/scripts/screenshots.py    Regenerates the screenshots in docs/screenshots
tabtint/README.md                 Engineering notes: platform limits with sources, design,
                                  packaging, store and policy deployment
tabtint/CHANGELOG.md              What changed in 1.2.0 and why
docs/screenshots/                 Images used in this README (made by screenshots.py)
```

## Develop and test

The test suite drives a real Chromium through Playwright. It needs **Chrome for Testing** or **Chromium**, because branded Chrome no longer accepts `--load-extension`. From the `tabtint/` folder:

```bash
python3 -m pip install playwright pytest pytest-timeout pillow
```

```bash
CHROME=/path/to/chrome-for-testing/chrome python3 -m pytest -q
```

On the commit that added this README, the suite ran against Chrome for Testing 158.0.8127.88 on Linux: **100 passed** in 2 min 21 s.

To build the package for the stores:

```bash
python3 scripts/package.py
```

The command writes `dist/tabtint-<version>.zip`. `--crx` also builds a signed CRX for self-hosting and creates `keys/tabtint.pem`. **That key is the extension ID: keep it out of git** (`.gitignore` already excludes `keys/`, `dist/`, `build/` and `*.pem`). The full instructions for Windows, macOS and Linux are in [tabtint/README.md §7 and §8](tabtint/README.md#7-develop-and-test).

### Regenerate the screenshots

`scripts/screenshots.py` rebuilds every picture in this README from the current `src/`. It runs on Linux, in a private virtual display, so it doesn't touch your desktop. It needs Xvfb, xdotool, Playwright, Pillow, and Chrome for Testing or Chromium. From the `tabtint/` folder:

```bash
sudo apt-get install -y xvfb xdotool
```

```bash
python3 -m pip install playwright pillow
```

```bash
CHROME=/path/to/chrome-for-testing/chrome python3 scripts/screenshots.py --out ../docs/screenshots
```

Without `--out`, the images go to `dist/screenshots/`, so you can compare them before replacing the ones in `docs/`. A run takes about 25 seconds. It stops with an error, instead of saving misleading pictures, if the in-browser self-test fails or the tabs don't end up grouped, renamed and tinted as expected. Apart from the self-test's random temporary category name, two runs on the same browser build give pixel-identical images.

Edge isn't covered: the script needs a browser that accepts `--load-extension` on Linux.

## About the screenshots

All of the pictures are real captures of TabTint 1.2.0 running in Chrome for Testing 158 on Linux at 2x scale. [`tabtint/scripts/screenshots.py`](tabtint/scripts/screenshots.py) makes all of them, so they can be redone for every release (see [Regenerate the screenshots](#regenerate-the-screenshots)).

- **How they were taken.** The extension was loaded unpacked from `tabtint/src`. The popup and sidebar were opened with their real shortcuts, and the settings were entered through TabTint's own popup.
- **The websites are fake.** They're local demo pages on reserved names (`*.example.com`, `*.staging.test`, RFC 2606), so no real site or brand appears.
- **One setup step was skipped.** Automation can't click the browser's permission prompt, so site access and the optional `tabs` permission were granted in advance, the same way the test suite does it. With the normal build you'll see that prompt the first time you tick **Keep after reload** or save a site rule, plus the **Allow** banner in the sidebar.
- **Edge looks slightly different.** It shows the same TabTint UI inside its own browser chrome and with its own shades of the group colors.

## License

[MIT](LICENSE)
