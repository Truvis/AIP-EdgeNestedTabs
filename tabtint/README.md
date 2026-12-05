# TabTint — rename, color and categorize tabs in Chrome and Edge

Manifest V3 extension. One package, unmodified, for Google Chrome and Microsoft Edge on desktop. It renames tabs with templates such as `PROD · {title}`, color-codes them through native tab groups and a tinted favicon, files them into categories and sub-categories shown in a sidebar tree, and can apply all of that per tab or per site ("every `*.portal.azure.com` tab is red and filed under Clients › FIS").

Tags used below: **[VERIFIED: url]** confirmed against a primary doc. **[TESTED]** exercised by the automated suite in a real Chromium (Chrome for Testing 158). **[INFERENCE]** and **[ASSUMPTION]** mean what they say. What changed in 1.2.0, and why, is in `CHANGELOG.md`.

## 1. Chrome and Edge

Both browsers are Chromium and expose the same `chrome.*` extension APIs for everything TabTint uses. Edge lists `tabGroups`, `sidePanel`, `scripting`, `storage`, `tabs`, `permissions`, `commands`, `action`, `windows` and `runtime` as supported on Windows, macOS and Linux; none is on its unsupported list [VERIFIED: https://learn.microsoft.com/microsoft-edge/extensions/developer-guide/api-support].

| | Chrome | Edge |
|---|---|---|
| Automated suite (100 tests) | Passes on Chrome for Testing 158 [TESTED] | **Not run**: the sandbox this was built in cannot download Edge (Microsoft's package host is blocked). Same engine, so expected to pass [INFERENCE]. Use the built-in self-test (§5) to confirm on your machine. |
| Manifest accepted, no warnings | Yes: the browser reports no install warnings, manifest errors or runtime errors [TESTED] | Self-test |
| Tab groups (color, title, collapse, move) | [TESTED] | Supported API [VERIFIED: api-support URL above]; self-test |
| Sidebar | `sidePanel.open()` from a click [TESTED]; a keyboard shortcut is a permitted trigger [VERIFIED: https://developer.chrome.com/docs/extensions/reference/api/sidePanel] | `sidePanel.open()` after a user gesture is documented [VERIFIED: https://learn.microsoft.com/microsoft-edge/extensions-chromium/developer-guide/sidebar]; opening it from TabTint's own shortcut is untested [INFERENCE] |
| Which side the sidebar docks on | A browser setting; readable since Chrome 140, not settable [VERIFIED: sidePanel URL above] | Not documented [ASSUMPTION: right] |
| Shortcuts `Alt+Shift+K` (popup), `Alt+Shift+L` (sidebar) | Not used by Chrome [VERIFIED: https://support.google.com/chrome/answer/157179]; both register [TESTED] | Not used by Edge [VERIFIED: https://support.microsoft.com/en-us/microsoft-edge/keyboard-shortcuts-in-microsoft-edge-50d3edab-30d9-c7e4-21ce-37fe2713cfad]; self-test shows what registered |
| Vertical tabs (groups listed on the left) | "Show Tabs Vertically", rolling out since April 2026 [VERIFIED: https://blog.google/products-and-platforms/products/chrome/new-chrome-productivity-features/] | Built in |
| Pages no extension may touch | `chrome://` [TESTED]; the Chrome Web Store (refusal seen in a manual probe) | `edge://`, the Edge Add-ons store [INFERENCE] |
| Phones | Not applicable. Tab groups, the side panel and shortcuts are desktop APIs [VERIFIED: api-support URL above]. | |

TabTint keeps no list of store or blocked pages. It tries to reach the page and reports the browser's own answer, so the result is right in either browser and on machines where policy blocks extensions on some sites [TESTED on Chrome].

## 2. What the platform allows

| Want | Possible? | How / why not |
|---|---|---|
| Rename a tab | **Yes, on normal web pages.** | No API sets a tab's title, so an injected script writes `document.title` and the tab strip follows [TESTED]. It puts the name back when the page changes its title [TESTED]. |
| Rename browser or store pages | **No.** | The browser refuses script injection there [TESTED]. Group color and categories still work on them [TESTED]. |
| Color a tab | **Yes, via a tab group.** | `chrome.tabGroups.update(id, {color, title})` [VERIFIED: https://developer.chrome.com/docs/extensions/reference/api/tabGroups]. |
| Any hex color | **No.** | Group color is a fixed set of nine: grey, blue, red, yellow, green, pink, purple, cyan, orange [VERIFIED: same URL]. Each browser paints them in its own shades. |
| Color one tab without a group | **Only by tinting its favicon.** | Color is a group property. TabTint draws the site's own icon with a colored dot [TESTED]. |
| A pinned tab in a group | **No.** | Grouping a pinned tab silently unpins it [TESTED], so TabTint never groups pinned tabs. Rename and favicon tint still work on them [TESTED]. |
| Nested groups in the tab strip | **No.** | A group has a title, a color and a collapsed flag, no parent [VERIFIED: same URL]. TabTint names groups `Category › Sub` and shows the real tree in its sidebar (§4). |
| Keep a rename across reloads | **Yes, with access to the site.** | Asked for per site when you tick *Keep after reload* [TESTED with access granted]. |
| Keep a rename across a browser restart | **Only through a site rule.** | Tab and group IDs last one session [VERIFIED: same URL: "Group IDs are unique within a browser session"]. Categories survive, because restored groups are matched by title [TESTED]. |
| Hide the rename from the page | **No.** | The page can read and overwrite its title; TabTint re-applies. |

## 3. Using it

**Popup** (toolbar icon or `Alt+Shift+K`): title, category, color, *Color via tab group*, *Tint favicon*, *Keep after reload (this site)*, *Apply to every tab on …*.

- `{title}` is the page's own title, `{host}` its hostname. A name without `{title}` is fixed.
- A tab that is in a category takes the category's group and color; the color row is then off.
- *Apply to every tab on …* saves a site rule. It reaches tabs that are already open as soon as it is saved [TESTED], files them into the chosen category if one is selected [TESTED], and puts them in **one** group per window [TESTED]. A tab that leaves the site, or whose rule is deleted, is released again [TESTED]. Settings made on one tab beat the rule for that tab only [TESTED].
- A rule saved without site access is listed as *off* with an **allow** button [TESTED].

**Site access.** On install TabTint can touch no page. Clicking it on a page grants access to that tab until it leaves the site (`activeTab`) [VERIFIED: https://developer.chrome.com/docs/extensions/develop/concepts/activeTab]. Lasting access is asked for one site at a time. The work is handed to the background worker before the browser's permission prompt appears, so it completes even if the prompt closes the popup, and it is re-applied when access is granted later. I could not confirm from documentation whether Chrome or Edge closes the popup at that prompt, so the code does not depend on it [ASSUMPTION].

**How the tinted favicon behaves**

- It tints only an icon the browser has already shown for that tab. Image loads made by an injected script bypass the page's Content Security Policy [TESTED], so loading whatever the page's markup names would let injected markup reach an outside server through TabTint. After a reload you therefore see the site's own icon for a moment before the tint. An icon the browser never shows (missing, or refused by the site's policy) gets a colored letter tile after 2 seconds, and nothing is fetched for it [TESTED].
- On a page that declares several icons (sizes, light/dark), the one the browser chose is the one tinted [TESTED]. When a page swaps its icon (an unread badge), the new one is tinted once the browser has shown it [TESTED].
- An icon on another origin that does not allow cross-origin reads falls back to the letter tile [TESTED].
- A site whose Content Security Policy refuses `data:` images refuses the tinted icon, and the browser gives the page no signal. A few seconds after tinting, TabTint checks whether the tab is still showing the site's own icon; if so it puts the site's icon element back and stops trying on that site for the session [TESTED]. The popup says so.
- While a tinted icon is shown, the browser may store it as that page's icon in history and bookmarks [INFERENCE].

**Pages that fight back.** A page that resets its own title or icon in a loop is retried on a back-off (after 0.5 s, 1 s, 2 s, … up to 16 s) instead of being fought; 1.1.0 froze such a tab [TESTED]. A page that builds its title from the current one (a scrolling title) cannot be combined with `{title}`; TabTint stops renaming it once the title passes 400 characters, and a fixed name holds [TESTED]. The popup reports both.

## 4. Categories and sub-categories

Two levels: **Category › Sub-category**. Manage them in the sidebar (`Alt+Shift+L`, or **Sidebar** in the popup) or pick one in the popup.

In the tab strip, each category that holds tabs is one real tab group per window, titled `Category › Sub`. Sub-categories take the parent's color unless given their own. A new group is placed next to its family, parent first [TESTED]. Rename, recolor, collapse and delete carry through to the groups; deleting a category ungroups its tabs and never closes them [TESTED]. Expanding a category leaves a sub-category that you collapsed separately collapsed [TESTED].

In the sidebar, the tree is Category → Sub-category → Tabs, followed by other groups and uncategorized tabs. Drag a tab onto a category, or use **+tab** for the active tab. Click a tab, or focus it and press Enter, to switch to it [TESTED]. The tree updates live, and it does not redraw under a click, a drag or a name you are typing [TESTED].

The group's **title is its identity**. A group whose title is a category's path belongs to that category whenever it appears: after a restart, after reopening a closed window or a saved group, after being dragged to another window [TESTED by simulation]. Rename a category's group in the tab strip and it becomes an ordinary group; TabTint does not rename it back [TESTED]. A group you made yourself with exactly a category's name is adopted and takes the category's color.

Showing every tab's title in the sidebar needs the optional `tabs` permission, asked for by the sidebar's **Allow** banner [TESTED]. At install the only permission warning is "View and manage your tab groups" [TESTED].

Limits: two levels only. Pinned tabs are skipped [TESTED]. Group order is set when a group is created and then left alone. Each window has its own group per category; tabs are never moved between windows [TESTED]. In Edge the sidebar does not reopen by itself when you return to a tab [VERIFIED: Edge sidebar URL above, issue #142].

## 5. Install locally, and check that it works

**Edge:** `edge://extensions` → turn on **Developer mode** → **Load unpacked** → pick the unzipped folder [VERIFIED: https://learn.microsoft.com/microsoft-edge/extensions/getting-started/extension-sideloading].
**Chrome:** `chrome://extensions` → **Developer mode** → **Load unpacked** → same folder [VERIFIED: https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world]. Chrome may remind you at startup that developer-mode extensions are on [INFERENCE].

Keep the folder outside Downloads and OneDrive, and don't move it: an unpacked extension is loaded from that path, and its ID follows the path [INFERENCE]. To update, replace the folder's contents and click the reload icon on TabTint's card. Tabs renamed by an older version stay renamed; the new version takes over the next time it touches them [TESTED].

Windows (PowerShell 7), unzip into place:
```powershell
$dest = "$env:USERPROFILE\Extensions\tabtint"
New-Item -ItemType Directory -Path $dest -Force | Out-Null
Remove-Item "$dest\*" -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive "$env:USERPROFILE\Downloads\tabtint-1.2.0-store.zip" -DestinationPath $dest -Force
```
macOS (zsh/bash):
```bash
mkdir -p ~/Extensions/tabtint && rm -rf ~/Extensions/tabtint/* && unzip -o ~/Downloads/tabtint-1.2.0-store.zip -d ~/Extensions/tabtint
```
Linux (bash): identical to the macOS line.
Linux (fish):
```fish
mkdir -p ~/Extensions/tabtint; and rm -rf ~/Extensions/tabtint/*; and unzip -o ~/Downloads/tabtint-1.2.0-store.zip -d ~/Extensions/tabtint
```

**Self-test (do this once in each browser).** Open a normal website, click TabTint, click **Self-test** at the bottom of the popup, then **Run self-test**. It runs the extension's real code in that browser: the APIs it needs, the shortcuts that actually registered, rename and favicon tint, a temporary category with native groups (file, join, order, rename, recolor, collapse, re-adoption, delete), the same rename and tint on the website you came from, and opening the sidebar. It removes everything it creates and has a **Copy results** button. In the automated suite it reports 18 passed, 0 failed [TESTED].

What only your eyes can check: how group colors look in vertical tabs, and the wording of the browser's permission prompt.

## 6. Design

Permissions: `activeTab`, `scripting`, `storage`, `tabGroups`, `sidePanel`. Optional: `tabs`, and `*://*/*` asked for one site at a time. No `host_permissions`, no static content scripts, nothing web-accessible, no network requests.

- **`background.js`**: the service worker. One job at a time per tab; applies and re-applies state (on load, on a title change during load, when a sleeping tab wakes); site rules and their shared groups; checks that a tinted icon was actually accepted. Accepts messages only from the extension's own pages.
- **`keeper.js`**: injected into the page's isolated world. Holds the wanted title and favicon, watches only `<head>`, and backs off instead of fighting. Uses no `innerHTML`; titles are literal text [TESTED]. It makes no request of its own choosing: the only network icon it loads is one the worker reports the browser already showing [TESTED]. A newer keeper retires an older one left in the page [TESTED].
- **`categories.js`**: the category tree and its mapping to native groups. Every read-modify-write is serialized.
- **`popup.*`**, **`sidepanel.*`**, **`selftest.*`**: the UI pages.

State: per-tab settings and the group map live in `storage.session`; site rules and categories in `storage.local`. Nothing leaves the machine.

## 7. Develop and test

100 end-to-end tests drive a real Chromium through Playwright. After every test the suite also asks the browser for the errors it recorded against the extension (uncaught exceptions, unhandled rejections, refused loads) and fails on any; a canary test proves that check can fail. `tests/test_package.py` loads the packaged zip unmodified and runs the self-test in it.

The tests need **Chrome for Testing or Chromium**, because branded Chrome removed `--load-extension` [VERIFIED: https://groups.google.com/a/chromium.org/g/chromium-extensions/c/1-g8EFx2BBY/m/S0ET5wPjCAAJ]. Whether branded Edge still accepts the flag is unverified; point `CHROME` at `msedge` to find out. `npx @puppeteer/browsers install chrome@stable` fetches Chrome for Testing.

macOS (zsh/bash):
```bash
python3 -m pip install playwright pytest pytest-timeout pillow
CHROME="$HOME/chrome-for-testing/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing" python3 -m pytest -q
```
Windows (PowerShell 7):
```powershell
py -m pip install playwright pytest pytest-timeout pillow
$env:CHROME = "$env:USERPROFILE\chrome-for-testing\chrome.exe"
py -m pytest -q
```
Linux (bash):
```bash
python3 -m pip install playwright pytest pytest-timeout pillow
CHROME=/usr/bin/google-chrome python3 -m pytest -q
```
Linux (fish):
```fish
python3 -m pip install playwright pytest pytest-timeout pillow
set -gx CHROME /usr/bin/google-chrome
python3 -m pytest -q
```

Two builds are tested: the shipping manifest as is, and one with site access pre-granted, because automation cannot click a permission prompt. Not covered by automation: the prompt itself and its declined path, pressing the shortcuts, the `activeTab` grant from a real toolbar click, and anything in Edge.

## 8. Package

```bash
python3 scripts/package.py                       # dist/tabtint-<ver>.zip, for both stores or Load unpacked
python3 scripts/package.py --crx --base-url https://ext.contoso.internal/tabtint
                                                 # + signed .crx, update.xml, extension ID
```
The lines are the same in macOS and Linux shells (bash, zsh, fish). On Windows use `py scripts\package.py …` and pass `--chrome` with the path to `chrome.exe` or `msedge.exe`. The script refuses to build if the manifest carries `key` or `update_url`, points at a missing file, or if test code is present.

`--crx` creates `keys/tabtint.pem` on first use. **That key is the extension ID.** Keep it out of git and in a secrets store.

## 9. Deploy

**Chrome Web Store.** Register (a one-time fee) [VERIFIED: https://developer.chrome.com/docs/webstore/register], upload the zip in the Developer Dashboard, fill in the listing and the Privacy tab (single purpose, data use), submit for review [VERIFIED: https://developer.chrome.com/docs/webstore/publish]. Visibility **Unlisted** means no store listing, installable by anyone with the link [VERIFIED: https://developer.chrome.com/docs/webstore/cws-dashboard-distribution].

**Edge Add-ons.** Register in Partner Center, upload the same zip, fill in the listing and privacy sections, set visibility to **Hidden**. Certification can take up to 7 business days [VERIFIED: https://learn.microsoft.com/microsoft-edge/extensions/publish/publish-extension].

The two stores assign different extension IDs. Categories and rules are stored per browser profile either way.

**Managed machines.** Force-install the store listing by ID with each browser's `ExtensionInstallForcelist` policy. For Edge this works without domain join when the extension comes from the Add-ons store, while a self-hosted CRX needs AD domain-joined Windows or MDM-managed macOS, and the policy's update URL is used only for the first install [VERIFIED: https://learn.microsoft.com/deployedge/microsoft-edge-policies/extensioninstallforcelist]. For Chrome, installs on Windows and macOS must come from the Chrome Web Store [VERIFIED: https://developer.chrome.com/docs/extensions/how-to/distribute/install-extensions]. A forced install grants all permissions silently, future ones included, so review every version bump.

Edge registry value for a local pilot of a self-hosted build (PowerShell, elevated):
```powershell
$k = 'HKLM:\SOFTWARE\Policies\Microsoft\Edge\ExtensionInstallForcelist'
New-Item -Path $k -Force | Out-Null
Set-ItemProperty -Path $k -Name '1' -Value '<id>;https://ext.contoso.internal/tabtint/update.xml'
```
The Chrome key is `HKLM:\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist` with a store ID [INFERENCE: standard Chrome policy path; the policy page did not load for verification]. On macOS both browsers take the list from an MDM configuration profile; a local `defaults write` is not treated as managed. Linux uses a JSON policy file whose path is distro-dependent.

**Updating an Edge listing from CI.** The first publish is manual; after that the Add-ons Update REST API v1.1 uploads and publishes with a Client ID and API key from Partner Center [VERIFIED: https://learn.microsoft.com/microsoft-edge/extensions/update/api/using-addons-api].

bash / zsh:
```bash
API=https://api.addons.microsoftedge.microsoft.com
curl -sS -i -H "Authorization: ApiKey $EDGE_API_KEY" -H "X-ClientID: $EDGE_CLIENT_ID" \
  -H "Content-Type: application/zip" -X POST -T dist/tabtint-1.2.0.zip \
  "$API/v1/products/$EDGE_PRODUCT_ID/submissions/draft/package"
curl -sS -i -H "Authorization: ApiKey $EDGE_API_KEY" -H "X-ClientID: $EDGE_CLIENT_ID" \
  -X POST -d '{"notes":"automated release"}' "$API/v1/products/$EDGE_PRODUCT_ID/submissions"
```
fish: the same two `curl` commands after `set -gx API https://api.addons.microsoftedge.microsoft.com`.
PowerShell 7:
```powershell
$api = 'https://api.addons.microsoftedge.microsoft.com'
$h = @{ Authorization = "ApiKey $env:EDGE_API_KEY"; 'X-ClientID' = $env:EDGE_CLIENT_ID }
Invoke-WebRequest -Method Post -Headers $h -ContentType 'application/zip' `
  -InFile dist\tabtint-1.2.0.zip "$api/v1/products/$env:EDGE_PRODUCT_ID/submissions/draft/package"
Invoke-WebRequest -Method Post -Headers $h -Body '{"notes":"automated release"}' `
  "$api/v1/products/$env:EDGE_PRODUCT_ID/submissions"
```
Poll the operation URL each call returns before going on, and bump `version` in `manifest.json` for every upload.
