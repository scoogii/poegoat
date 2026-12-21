# Changelog

Each release's section below becomes its GitHub Release notes. A release needs a section here
before it can be published (see RELEASING.md).

## v0.4.3

**New**
- The Trade Finder now works like the official trade site: a search bar with item names (bases and uniques), **Item Category**, **Search**, **Clear** and **Show/Hide filters**, then filter sections you can open and close (Type, Equipment / Requirements, Stat and Trade Filters). Sections in use show a count.
- **Clear** empties every filter in one click, with **Undo**. Your results stay until the next search.
- Stat filters work like the site's: **And**, **Count** and **Not** groups, with min *and* max for every stat, a tick box to switch one off, and **+ Add group**.
- More filters: rarity (normal, magic, rare, unique), item level max, quality, corrupted yes/no/any, a minimum price, and collapse listings by account.
- Listings look like the in-game tooltip: rarity-coloured name, implicit / rune / explicit mods, the asking price and when it was listed. PoeGoat's score, "vs Ring 2", the key changes and res capped ✓ sit in a slim strip on top; **Why** opens on demand.

**Fixes**
- A much calmer form: the build helper is one **Fill from my build ▾** menu (blockers are listed there), each stat's reason is a small ⓘ instead of lines of text, and the quick request is a small **Type it instead…** link.
- Clicking anywhere on a listing opens its **Why**, not just the arrow.
- After **Fill from my build** with Ring 2, listings are now scored against Ring 2, not whichever ring they'd improve most.
- Fits a smaller window: the search bar and filters wrap instead of crowding.

## v0.4.2

**Fixes**
- Trade Finder no longer marks good listings as "doesn't match filter". PoeGoat was re-checking the trade site's own totals (like total life) and counting them slightly differently; it now trusts the site for those and only double-checks the item's own mods.
- The "doesn't match filter" tag is no longer cut off next to long item names.

## v0.4.1

**Fixes**
- After updating, PoeGoat could keep showing the previous version's screens (no Ask Claude, no Sign out). Updates now always load the new interface.
- Trade Finder hits the trade site's rate limit far less often. PoeGoat now paces itself before reaching the limit, sends every request (yours and Ask Claude's) through one queue, fetches 10 listings at a time and reuses results from the last 5 minutes. A countdown shows only when it really has to wait.
- Searches for crossbow added fire damage, and for Spirit on body armour, returned nothing because the wrong stat was searched for those items. They now use the right one.
- Ring and other searches no longer fill up with listings that break your resistance caps: **Keep my resistances capped** (on by default) adds the resistance you need, and if every result still fails, one click adds the fix.
- Ask Claude always ends with an answer and a recommendation, even after many searches. It now does at most 4 trade searches per question.
- The budget now says what it counts: "ex (any currency)", the default, includes listings priced in divine or chaos; "exalted only" skips them.

**New**
- **Cancel** a search with the button or **Esc**. You keep whatever was already scored. Starting a new search cancels the old one.
- A new search form: pick a gear slot from your build and the stats it needs are filled in, each with a short reason. Edit stats as chips, add any stat by typing, and set one budget with a currency picker and a live ≈ conversion.
- The quick request understands more ways of writing things ("hp", "light res", "30%", "1.5 div", "ring 2").
- Results show which item each listing replaces, the key changes (+27 chaos res, −5 life) and whether your res stays capped. Sort by score, price or score per ex, hide failing listings, and **Load more** when you want more.
- A small trade budget meter, recent searches you can re-run with one click, and rate-limit details in Settings → Copy diagnostics.

## v0.4.0

**Fixes**
- Trade Finder searches no longer fail with `'dict' object has no attribute 'strip'`. Mods the trade site sends as objects are read safely, and one unreadable listing shows as "not scored" instead of failing the whole search.
- Sign-in window: PoeGoat now notices when you've signed in, hides the window and shows "Signed in". Closing it with X only hides it, your login is remembered after restarting, and there's a Sign out button.
- The price tooltip no longer shows as a second PoeGoat in the taskbar, Alt+Tab or Task View.
- Quest Spirit setting (default 100) removes the false "Spirit over-reserved" blocker; PoB exports often leave out campaign Spirit.
- The character header shows the class once instead of twice.

**New**
- **Ask Claude**: chat about your build. Add your own Claude API key in Settings (stored in Windows Credential Manager, only sent to Anthropic). Claude can run real trade searches, score results and check upgrade plans.
- **Plan simulator**: add several items to a plan and see resistances, attributes, Spirit and life before and after, with "Find fix" searches for anything that breaks.
- Currency rates (divine/chaos to exalted) come from poe.ninja automatically, with an optional override.
- PoeGoat offers to update your build when you copy a new PoB code.
- Clearer account sync labels, and an "Add reference builds" prompt when you have none.
- Settings → Copy diagnostics and a log file, to make bug reports easy.

## v0.3.0

First public release: Character page, Trade Finder with build-based scores, F1 price check, installer and auto-updates.
