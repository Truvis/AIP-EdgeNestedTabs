# Changelog

## 1.2.0 — code review of 1.1.0

Each item has a regression test in `tests/test_review.py`. Most were reproduced as a failing test or probe before being fixed; several of the rest were confirmed afterwards by removing the fix and watching the test fail. Items marked *(read)* were found by reading the code and have a test, but were not seen failing on 1.1.0.

### Defects that could hurt

- **A tab could freeze.** On a page that re-asserts its own title from a `MutationObserver`, TabTint and the page undid each other without ever yielding to the browser, and the tab hung. The same could happen with the favicon. Re-asserting now goes through a limiter that backs off (0.5 s, 1 s, 2 s … 16 s).
- **Tabs jumped to another window.** Creating a group without naming the window makes Chromium create it in the *focused* window and move the tab there. Any tab styled in a background window (a site rule, a re-apply after reload) was dragged into the window you were looking at. Groups are now always created in the tab's own window.
- **A pinned tab was silently unpinned** by "Color via tab group". Pinned tabs are no longer grouped; rename and favicon tint still apply, and the popup says why the group options are off.
- **Titles containing `$` were mangled.** `$$`, `$&` and similar in a page's own title were interpreted as replacement patterns ("Cost $$5" became "Cost $5"), and a literal `{host}` in a page title was replaced.
- **Prefixes piled up.** A page that saves its title on blur and restores it on focus got `P · P · P · …`. A page that decorates the current title (`(3) ` + title) made it grow without limit; now both the page's decoration and your prefix are kept, once each.

### Favicon tint

- **After a reload the tinted site icon often became a letter tile.** The worker read the tab's icon URL at "load complete", when it is frequently still empty. The icon is now composed in the page, as soon as the browser reports which icon it is showing.
- **SVG icons were never tinted** (the worker cannot decode SVG); they always got the letter tile. They are tinted now.
- **Recoloring a letter tile kept the old tile color** under the new dot.
- **A page that swaps its icon (unread badge) lost the tint** for good. The new icon is now tinted too, including when the page updates an icon element it kept a reference to.
- **Sites whose security policy refuses `data:` images** got a tinted icon that the browser silently dropped. Found by reading the browser's own extension error log. TabTint now checks that the tab actually took the icon, restores the site's own icon if not, and stops trying on that site for the session.
- Tinting no longer needs lasting site access: 1.1.0 fetched the icon from the worker, which only works with it *(read)*. Icons behind a login should now tint too, since the page loads its own icon *(not tested)*.
- **Guard added during this review:** image loads from an injected script bypass the page's Content Security Policy. My first version of the in-page composer loaded whatever icon URL the page's markup named, which would have let injected markup on a locked-down page reach an outside server through TabTint. It never shipped. The composer now loads only an icon the browser has already shown for the tab, and `test_keeper_never_fetches_an_icon_the_browser_refused` fails if that ever regresses.

### Site rules

- Every tab matching a rule got **its own single-tab group**. They now share one group per window.
- A tab that **left the site kept the rule's group and color**. So did every tab after the rule was deleted. Both are released now.
- "Apply to every tab on …" **did nothing for tabs that were already open** until each was reloaded *(read)*.
- A rule saved with a **category selected silently ignored the category**. Rules can now file tabs into a category.
- A wildcard rule (`*.example.com`) **beat the exact rule** for `example.com`, because rules were ranked by string length and the wildcard is two characters longer *(read)*. The exact host now wins.
- A rule **recolored a group you had made yourself** when a matching tab sat in it *(read)*. Rules now leave your groups alone and still rename the tab.

### Popup

- **Apply depended on the popup staying open** through the browser's permission prompt. The work is now handed to the background worker in one message before the prompt, and re-applied when access arrives later. (Not reproduced: I could not confirm whether Chrome or Edge closes the popup there. The code no longer depends on it.)
- **Opening the popup on a page that was still loading stalled** until the page finished. Injection no longer waits for the load.
- A renamed tab **kept the page's own title for the whole load** of a slow page. It is now renamed as soon as the new document has a title.
- Store and blocked pages were recognised from a hard-coded URL list covering both browsers' stores in both browsers. The popup now asks the browser, which is also right under enterprise policy.
- A category-colored favicon was **not re-applied after a reload** *(read)*.
- "Apply to every tab on …" offered `*.co.uk` for `example.co.uk` *(read)*.
- The sidebar button's tooltip showed a fixed shortcut; it now shows the one the browser actually registered.
- After an extension update or reload the popup showed an empty form for a tab that was still renamed. It now shows what is live in the page.

### Categories and sidebar

- A group that **reappeared with a category's title** (restored session, reopened window or saved group, group dragged to another window) was not recognised until the sidebar was opened, and filing another tab created a duplicate group. Groups are now matched by title the moment they appear.
- **Expanding a category expanded sub-categories you had collapsed separately.**
- **The tree redrew under the mouse.** A redraw between mouse-down and mouse-up swallowed the click; one during a drag lost the drag. Tab events cause redraws constantly while pages load. Found when a test turned out flaky.
- A name being typed was **committed early** when the tree redrew.
- Tab rows could not be reached or activated from the keyboard *(read)*.
- Browser-page favicons (`chrome://…`) were requested by the sidebar and popup and refused, leaving errors in the extension's error list.

### Robustness

- Work on one tab is serialized, so a reload, a title change and a popup Apply cannot overlap and create two groups.
- Injection has a 4-second timeout; unloaded and sleeping tabs are skipped and picked up when they wake.
- The injected script watches only `<head>` instead of the whole document.
- A keeper left in a page by an older version is retired by the new one.
- The test hook is no longer in the shipping worker.

### New

- **Self-test page** (link at the bottom of the popup): runs the real code in whatever browser the extension is installed in and reports pass or fail per feature.
- `scripts/package.py` refuses to build a package that contains `key`, `update_url`, a missing file or test code.

### Behaviour you may notice

- Site-rule tabs now sit in one shared group per window instead of one group each. Changing the settings of one of them in the popup moves that tab into a group of its own. Editing the rule recolors the shared group in place.
- A group you created with exactly a category's name is adopted by that category and takes its color.
- A rule saved without site access is kept and shown as *off*, instead of not being saved.

## 1.1.0

Categories and sub-categories on native tab groups, with a sidebar tree.

## 1.0.0

Rename tabs, color via tab groups, favicon tint, site rules.
