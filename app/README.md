# PoeGoat — PoE2 companion (all-in-one)

A small Windows app for **Path of Exile 2** that does three things in one window:

| Page | What it does |
|---|---|
| **Character** | Your build at a glance: key stats compared with similar builds, blockers (uncapped res, missing attributes, over-reserved spirit), and a shopping list for every gear slot. |
| **Trade Finder** | Searches the official trade site for the slot and stats you choose, then scores every listing **0–10 against your own build** and explains why. You buy it yourself on the trade site. |
| **Price Check** | Hover an item in game, press **F1**, and a small tooltip shows its poe.ninja price. |
| **Ask Claude** | Optional chat with Claude using your own API key: it reads your build, runs trade searches, checks plans with the simulator, and shows scored listings. |

![Character page](screenshots/01-character.png)

---

## 1. Install

**You need:** Windows 10 or 11. The page viewer it uses (Microsoft **WebView2**) is already part of Windows 11 and of up-to-date Windows 10.

### Option A: installer (recommended)

1. Open the **[latest release](https://github.com/scoogii/poegoat/releases/latest)** and download **`PoeGoat-Setup-X.Y.Z.exe`**.
2. Run it. It installs for your Windows user only (no admin prompt) into `%LOCALAPPDATA%\Programs\PoeGoat` and adds **PoeGoat** to the Start menu: press the Windows key and type "PoeGoat".
3. PoeGoat updates itself: when a new version is out it shows **Update to vX.Y.Z**; one click downloads it, checks its SHA-256 checksum and reinstalls in a few seconds.

> Windows may say **"Windows protected your PC"** the first time, because the installer isn't code-signed yet. Click **More info → Run anyway**.

### Option B: run from source (developers)

```
cd app
py -m pip install -r requirements.txt
py main.py
```

---

## 2. First run

1. Start **PoeGoat.exe**. The main window opens on **Character**.
2. Click **Sync character**, then use **Paste new PoB code**:
   - In Path of Building: **Import/Export Build → Generate → Copy**.
   - Paste it in the box and click **Use this PoB code**.
   - The code is saved on your PC, so you only do this again when your build changes.
3. Your class, skills, stats and per-slot shopping list appear.

### Sign in (needed for Trade Finder searches)

1. Click **Open sign-in window** (bottom left). A second window opens on **pathofexile.com**.
2. **Sign in there yourself.** If a Cloudflare "are you human" check appears, complete it there.
3. Once you're signed in, the window **hides by itself**, the dot at the bottom left turns green and you get a "Signed in" message. Closing it with X only hides it: your session stays and searches keep working. **Show window** brings it back; **Sign out** signs you out.
4. You stay signed in between launches. At startup PoeGoat loads the site in the hidden window to check (Settings → Account & privacy can turn that off). If the dot says **Verification needed**, click **Open window to verify** and complete the Cloudflare check.

**The app never sees, types or stores your password.** Searches run *inside* that window, as if you had clicked Search on the trade site yourself. They use your own session and your own internet connection.

---

## 3. Find upgrades (Trade Finder)

![Trade Finder, cleared](screenshots/02-trade-cleared.png)

The Trade Finder is laid out like the official trade site (pathofexile.com/trade2), in PoeGoat's colours.

1. Go to **Trade Finder**. You can also click **Find upgrade →** on any slot on the Character page.
2. **Search bar:** type an item name (base types like *Amethyst Ring*, and unique names from poe.ninja) and pick it from the list, or choose an **Item Category**. Press **/** to jump to the box. **Type it instead…** swaps the box for a quick request in your own words, for example `ring with life and chaos res under 50 ex` or `helm 90+ hp, light res 30, 2 div`.
3. **Filters** sit in sections like on the trade site: **Type Filters** (rarity, item level, quality), **Equipment / Requirements** (required level, with a **Wearable at my level** link, and corrupted yes/no/any), **Stat Filters** and **Trade Filters** (instant buyout or any, buyout price min/max with a currency, collapse listings by account). Click a section header to open or close it; a number shows how many filters it holds. **Hide filters** folds them all away.
4. **Stat Filters** work like the trade site's: each group is **And** (every stat), **Count** (at least N of them) or **Not** (none of them). Each row has a tick box, the stat, **min** and **max** and **×**. **+ Add Stat Filter** finds any stat (common ones for the category come first); **+ Add group** adds another group.

   ![Fill from my build](screenshots/02a-trade-fill-from-build.png)

5. **Fill from my build ▾** (in the Stat Filters header) lists your gear slots. Small badges flag slots worth a look: **↑** similar builds have more life there, **res** your item there holds a resistance cap, **empty** nothing equipped. Your blockers are listed at the top. Picking a slot fills in the stats that slot needs as ordinary rows; point at the small **ⓘ** to see why each is there (for example "keeps lightning at 75% when you swap out your current belt"). Listings are then scored against that slot (**vs your Ring 2**).

   ![Stat filters filled from Ring 2](screenshots/02b-trade-stat-filters.png)

6. **Keep my resistances capped** (in the Stat Filters header, on by default) adds the resistance minimums a replacement needs so no resistance drops below its cap.
7. Press **Search** (or **Enter**). The 10 cheapest matches are fetched and scored first; **Load more** (or scrolling down) fetches 10 more, up to **Settings → Results per search** (20). Nothing searches until you press it.
8. **Clear** empties every filter in one go; the toast's **Undo** puts them back. Your results stay until the next search. If a search is running, Clear cancels it first.

![Trade Finder results](screenshots/03-trade-results-expanded.png)

Each listing looks like the item's in-game tooltip: the name and base in its rarity colour, then implicit, rune and explicit mods, with the asking price, when it was listed and the buttons on the right. PoeGoat's part is the strip on top: the **score (0–10)**, which item it would replace (**vs Ring 2: …**), the key changes (+27 chaos res, −5 life) and whether it keeps your **res capped ✓**. Click anywhere on a card (or **Why**) to see every reason. Above the list: **Showing 10 of 1,667**, **Sort** by score, price or score per ex, **Hide failing** and **Only upgrades**. If every listing breaks a cap, a banner offers the exact fix ("Add Cold res ≥ 17") in one click.

Click **Open on trade site** on the item you like. You land on the trade site, already filtered to that seller and your stats. Click **Travel to Hideout** there yourself. **+ Plan** adds it to the what-if plan; **Copy** copies its link.

**Cancel:** while a search runs, **Search** turns into **Cancel** (or press **Esc**). It stops at once and keeps whatever was already scored. Starting a new search cancels the old one.

![A search waiting for the trade site's limit, with Cancel](screenshots/02c-trade-running.png)

**Trade budget:** the small meter at the right of the results bar shows how much of the trade site's limit is used ("Searches: 3/4 per 10s · fetches ok"). PoeGoat reads the site's rate-limit headers, stays under 80% of every limit, and queues every request (yours and Ask Claude's) in one line. A countdown appears only when it actually has to wait. The same search, a recent search or Load more within 5 minutes makes no new requests (**Recent ▾** in the search bar re-runs one with a click).

Other buttons, at the bottom of the filters:
- **Copy trade link** copies a ready-made trade-site link for your search, so you can paste it into Discord or your browser.
- **Open on trade site** opens the whole search.

In a smaller window the search bar wraps onto two lines and the filter sections stack ([screenshot](screenshots/02b-trade-stat-filters-narrow.png)).

**The app never buys, whispers or travels for you.** It doesn't even keep the buy tokens the trade site sends.

### What-if plan

![Plan tray](screenshots/08-plan-tray.png)

Click **+ Plan** on any result to add it to the **Plan** tray above the results. Add as many items as you like (one per slot); the tray recomputes your whole character every time:
- **Now → With plan** for life, armour, each resistance (uncapped; the cap is 75%), chaos res, Str/Dex/Int against what your gems and gear need, Spirit against what you reserve (including quest Spirit), and mana. Red rows are short.
- **Violations**, each with the exact shortfall ("lightning 54%: needs +21"), marked *worse* or *already before* when you were already short.
- A combined **plan score** and the stat changes of each item.
- **Find fix**: for each new problem, the slots that could carry the missing stat (weakest first), with a button that fills in a Trade Finder search for it.

The plan is saved on your PC. Swaps that break a cap on their own but fix each other are fine: the simulator looks at all changes together. Command line: `python scorer/scorer.py plan --pob <code or file> plan.json`.

---

## 3b. Ask Claude

![Ask Claude](screenshots/09-ask-claude.png)

Optional. Set it up once: **Ask Claude** (sidebar) → paste a Claude API key from [console.anthropic.com](https://console.anthropic.com) → **Save** (PoeGoat tests it first). Each user brings their own key, and **Anthropic bills your Anthropic account for usage**. Change the model or remove the key in **Settings → Ask Claude**.

Ask in plain words, or click a suggestion ("What should I upgrade next?", "Find a belt that fixes my chaos res under 100 ex", "Why am I dying at T15?"). Claude can:
- read your build summary and per-slot needs;
- **search the trade site** through your signed-in window (same polite, rate-limited path as the Search button) and show the scored results as cards with **Open on trade site**;
- **simulate plans**: before it recommends anything that touches resistances, attributes or Spirit, it must run the simulator on all proposed changes together and quote its numbers;
- look up poe.ninja prices by name and build trade-site links;
- **read your passive tree, find paths and plan respecs** (v0.4.6): `get_tree`, `find_path` ("Heavy Armour: path 3 points"), `diff_builds` (vs a reference build, a snapshot or a PoB code), `suggest_respec` (PoB-measured options for EHP / DPS / balanced) and `simulate_respec`, which it must run before recommending any respec, quoting Path of Building's before → after and the points it costs.

It shows what it's doing ("Searching trade…"), you can **Stop** it, and **+ New chat** starts over. Chats are saved on this PC (list on the left: open, rename ✎, delete ✕, **Delete all chats**); turn **Settings → Ask Claude → Save chats** off to keep them in memory only. The 🎤 button next to Send starts **Windows voice typing** (Win+H) in the chat box; the first time, Windows may ask you to enable it. Claude never buys anything: you open the listing and click Travel to Hideout yourself. Privacy and key storage: see [SECURITY.md](../SECURITY.md#ask-claude-api-key).

---

## 4. Price check (F1 in game)

![Price check page](screenshots/04-price-check.png)

1. Keep the app running while you play. Windowed or borderless fullscreen works best.
2. Hover an item and press **F1**. A small tooltip shows next to the mouse:

   ![Tooltip](screenshots/07-ingame-tooltip.png)

3. It disappears when you move the mouse about 40 pixels away or after 6 seconds.

| Item | What you see |
|---|---|
| Uniques | The price of that unique |
| Unidentified uniques | The uniques that use that base, most expensive first |
| Currency, runes, soul cores, essences, omens, fragments… | The price of one, and of the whole stack |
| Rare or magic gear | "No fixed price": use Trade Finder instead |

How the hotkey behaves:
- **F1 only does something while Path of Exile is the active window.** In every other program F1 works normally.
- Each press sends exactly **one Ctrl+C** (the game's own "copy item" key), reads the text, then puts your clipboard back the way it was. It never presses anything else, never reads the screen (no OCR) and never reads game memory.
- Prices come from **poe.ninja** and refresh every 30 minutes. The **Price Check** page shows the league, when prices were last refreshed, and your recent checks. You can also paste item text there to test it.
- To change the key, go to **Settings → Price check → Hotkey**. Examples: `F2`, `ctrl+d`, `alt+q`. Don't use `ctrl+d` if you use Exiled Exchange 2.

**Lightweight alternative:** `app/extras/PoE2PriceCheck.ahk` (AutoHotkey v2, instructions in `extras/PoE2PriceCheck-README.md`) does the same price check on its own, with no app window. Use it if you only want prices. Run **one** of the two, not both, or F1 will be caught twice.

---

## 5. Sync character

![Sync dialog](screenshots/06-sync-dialog.png)

Click **Sync character**, the ↻ icon at the top, or press **Ctrl+R**. The time of the last sync shows next to the icon. Every sync rebuilds your profile, the comparison with similar builds and the shopping list, and saves a snapshot with the build, so **Character → Compare** can diff any two snapshots ("how am I progressing").

**Passive tree** (Character tab): notables and keystones by area, small passives with counts, ascendancy, jewel sockets, weapon-set passives and points. **Compare** (Character tab): your build vs a reference build, a snapshot or a pasted code: tree clusters, gear mods, skills and every stat, side by side. **What should I copy?** measures respecs in Path of Building (each of their clusters added, each of your removable branches refunded, the best combinations recalculated) and shows EHP / armour / max hit / DPS per skill before → after.

- **Paste new PoB code** *(always works, full stats)*: the best option after you change gear or passives.
- **From your account** *(experimental)*: reads your equipped gear through the sign-in window. This updates **gear only**. DPS, EHP, resistances and attributes stay **from your last PoB import**, and the page says so. If it says "not available for PoE2", that's expected (see "What's verified" below); use the PoB code instead.

**Reference builds** (bottom of the Character page): click **Add reference builds (paste PoB codes)** and paste codes of builds like yours, one per line. To get them, open <https://poe.ninja/poe2/builds> in your browser, filter by your class and skills, and use **Copy PoB code** on 10–20 characters. The app compares you with these. It doesn't collect them automatically, because poe.ninja doesn't allow its builds data to be used by other tools.

---

## 6. Settings

![Settings](screenshots/05-settings.png)

- **League:** as it appears in the trade site's address bar. **Load from site** lists the leagues the trade site knows about.
- **Results per search:** 30 by default, 50 at most.
- **Open trade links in:** your normal browser (default) or the sign-in window.
- **Currency rates:** taken from poe.ninja automatically (with the price data); tick **Override** to use your own.
- **Ask Claude:** API key (Test / Save / Remove key) and model.
- **Build:** **Quest Spirit (added to PoB)**, 100 by default: PoB exports often miss the campaign's quest Spirit, so the app adds it before blockers and scores. Set 0 if your PoB already counts it. **Clipboard check:** offer to update the build when you copy a new PoB code.
- **Account name (e.g. name#1234) / Character name (e.g. MyCharacter):** optional. The character name is the one you chose, not the class; the app warns if you type a class.
- **Debug logging / Copy diagnostics / Open logs folder:** for bug reports. Logs are in `%LOCALAPPDATA%\PoeGoat\logs`.
- **Price check:** on/off, hotkey, price league ("auto" = current league), refresh interval, tooltip timing.
- **Stay signed in between launches:** WebView2 keeps its own cookies in `%LOCALAPPDATA%\PoeGoat\webview-profile`, like a normal browser. To sign out completely, untick this and restart, or delete that folder.

Your data (build code, searches, price history, snapshots) is in `%LOCALAPPDATA%\PoeGoat\tradefinder.sqlite3` (data from the older `%LOCALAPPDATA%\TradeFinder` folder is copied over once; the old folder is left alone). Uninstalling PoeGoat keeps this folder; delete it by hand to remove everything.

---

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| **"Cloudflare check needed"** | Bring the sign-in window to the front, complete the check, then search again. During league launch this can happen every ~15 minutes. |
| **"Pacing to stay under the trade limit: next search in Ns"** | Normal. PoeGoat waits before the site's limit is reached. Press **Cancel** (Esc) if you'd rather not wait. |
| **"Rate limited by the trade site, waiting Ns"** (orange) | The site asked PoeGoat to slow down; it waits as long as the site says. After 3 in a row it pauses searches for 5 minutes to protect your account. |
| **"Stopped after repeated rate-limit errors"** | The app stops by itself after 3 refusals in a row to protect your account. Wait 5–10 minutes, then restart the app. |
| **"Sign-in window is not open" / "not on pathofexile.com"** | Click **Open sign-in window** and make sure it shows www.pathofexile.com, not some other site. |
| **"Not signed in / session expired"** | Sign in again in the sign-in window. |
| **The app window is blank or won't start** | WebView2 is missing. Install the **Evergreen Bootstrapper** from <https://developer.microsoft.com/microsoft-edge/webview2/>, then start the app again. |
| **F1 does nothing** | (1) The game must be the active window. (2) If you run PoE2 as administrator, run PoeGoat as administrator too. (3) Check the Price Check page: the hotkey should say *active*. (4) Make sure the AHK script isn't also running. |
| **Tooltip doesn't show in game** | Use **windowed** or **borderless fullscreen**. Exclusive fullscreen hides other windows. |
| **"Prices not loaded yet"** | Wait 30 seconds after starting the app. If it stays, check the error on the Price Check page and the price league in Settings. |
| **Antivirus warns about the .exe** | PyInstaller apps with a keyboard hook (for F1) are occasionally flagged. The release is built by GitHub Actions from this public source; check the SHA-256 in the release's `SHA256SUMS.txt`, then allow it. |
| **The sign-in window stays open / dot not green** | Make sure you finished signing in (the page should no longer be the login form). The app checks every 2 seconds. If it still says not signed in, click **Copy diagnostics** in Settings and send it. |
| **"Search failed" with an unexpected error** | Settings → **Copy diagnostics** and send it; turn on **Debug logging** first to include the last raw search (seller names are removed). |
| **Ask Claude: "rejected the API key" / "rate limit" / "overloaded"** | Check or replace the key in Settings → Ask Claude; for 429 wait a minute or check your limits in the Claude Console; 529 means Anthropic is busy, try again shortly. |
| **Spirit blocker although your skills work in game** | PoB probably misses quest Spirit: adjust **Settings → Build → Quest Spirit**. |
| **Scores say "Not scored"** | Paste your PoB code (Character → Sync → Paste new PoB code). Items the scorer can't rate yet (jewels, flasks, some weapons) are sorted by price instead. |

---

## 8. Risks (please read)

- **The trade search API is unofficial.** pathofexile.com's trade pages use it, and so do Exiled Exchange 2, Sidekick and Path of Building, but Grinding Gear Games doesn't support third-party use of it. Their terms (section 7i) forbid reverse-engineering undocumented endpoints, and they can change or block them at any time. This app keeps use small and human-paced to stay in the same tolerated space as those tools:
  - It searches only when you click.
  - It makes at most 1 search and a few small fetches at a time, spaced several seconds apart.
  - It obeys the site's rate-limit headers and stops on repeated refusals.
  - It reuses results for 2 minutes instead of searching again.
  - It never polls and never runs live searches.
- **Use it at a human pace.** Don't hammer the Search button. If you get rate-limited often, slow down.
- **Account sync** uses an old, undocumented endpoint. It's read-only and runs only when you click.
- **Buying stays manual.** The app never automates Travel to Hideout, whispers or purchases.
- **The F1 hotkey** follows the usual one-action-per-key-press rule: one key press sends one Ctrl+C, and nothing else is sent.

The tool isn't affiliated with Grinding Gear Games or poe.ninja.

---

## 9. For developers

### Run, test, preview

```
cd app
python -m unittest discover -s tests          # headless, no network
python main.py --demo-server                    # UI in your browser with mock data: http://127.0.0.1:8765/
cd .. && python -m app --demo-server            # same, from the repo root
python tools/screenshots.py                     # re-capture screenshots/ (needs playwright + Chrome/Chromium)
```

Demo mode runs the **real** code paths against mocked network responses:
- the real scorer rates mock listings against the **demo** build `tradefinder_app/demo/build9.xml` (sample data, never shipped or used for real users);
- the real price-check code parses mock poe.ninja JSON;
- the real character-sync code reads mock account JSON;
- the first search gets a mock 429, so the rate-limit toast shows.

### Layout (DESIGN.md §9 modules)

```
app/
  main.py                     entry: GUI (default) or --demo-server
  poegoat.spec  requirements.txt  requirements-build.txt  README.md
  tradefinder_app/
    trade/      stats.py (slots, verified stat ids) · query.py (request → {query,sort}, text parser, complexity)
                links.py (Format A ?q= / Format B gzip) · ratelimit.py (X-Rate-Limit-*, Retry-After)
                client.py (search, fetch ≤10/call, cap 30) · transport.py (fetch() inside the sign-in webview)
                match.py (checks a listing against the query's and/count stat filters, via the scorer's mod parser)
    scoring/    adapter.py: thin adapter over ../scorer/scorer.py (+ character overview / refs / snapshots)
    pricecheck/ parser.py · ninja.py (poe.ninja, ETag) · service.py (refresh, history) · winhook.py (Windows only)
    updater.py  auto-update from GitHub Releases (SHA-256 checked; see ../SECURITY.md)
    character.py  account item sync (experimental) → overlay on the PoB profile
    pob.py      PoB code decode / summary          storage.py  SQLite (WAL) in %LOCALAPPDATA%\PoeGoat
    service.py  orchestration: search → fetch → score → rank, jobs, sync, refs, what-if plan, clipboard PoB
    rates.py    currency rates (poe.ninja → last seen → defaults, optional override)
    applog.py   rotating log + scrubbing, debug dump of the last search
    assistant/  Ask Claude: keystore.py (Credential Manager / DPAPI) · claude_api.py (Messages API, SSE)
                tools.py (Claude tools → services) · chat.py (tool loop, system prompt)
    ui/signin.py  sign-in window state machine     ui/winstyle.py  one-taskbar-button window styles
    context.py  wiring           ui/api.py  the one JS-facing API: call(method, args)
    ui/gui.py   pywebview shell (main, sign-in, tooltip windows)      ui/demo_server.py  browser preview
    ui/web/     index.html · app.css · app.js · tooltip.html (no CDN, no external assets)
    demo/       build9.xml, mock listings / account / poe.ninja JSON (make_fixtures.py regenerates them),
                fake_anthropic.py (a fake api.anthropic.com for tests and the demo; not bundled)
  tests/        query, rate-limit, transport, search+ranking (real scorer), price check, character + API
  tools/screenshots.py
  extras/       PoE2PriceCheck.ahk (standalone AutoHotkey price check)
  screenshots/  UI captures from the demo server
```

### Scorer integration (`scoring/adapter.py`)

- **Import.** The adapter imports `scorer` from `../scorer`, from `$TRADEFINDER_SCORER_DIR`, or from the PyInstaller bundle.
- **Modes.** It works in one of three modes:
  - **native:** used if `scorer.build_profile(pob)` and `scorer.score_listing(profile, listing_json, slot) -> {score, reasons, ...}` exist.
  - **internal:** today's scorer. It wraps `load_pob_xml → Profile → derive_weights → Benchmark(load_ref_profiles)`, then `parse_trade_json → best_evaluation → explain`.
  - **stub:** if the scorer is missing or broken. Results are not scored and are sorted by price.
- **Character page.** It uses `Profile.archetype/main_skills/stats`, `Benchmark.median`, and `slot_needs` (the scorer's `needs`) for each of the `GEAR_SLOTS`.
- **Reference builds.** These use `save_ref` and `load_ref_profiles`. `scorer.REFS_DIR` is redirected to `%LOCALAPPDATA%\PoeGoat\refs` so it stays writable inside the .exe. Only a source checkout seeds it from `scorer/refs`; the installed app ships no reference builds, so every player adds their own.
- **Currency rates.** Rates from Settings are pushed into `scorer.CONFIG["currency_to_exalted"]`.
- **Weights.** Tune scoring weights in `scorer.py` → `CONFIG["weights"]`.

### What's verified and what isn't

| Item | Status |
|---|---|
| Query JSON, stat ids, links, rate-limit parsing, ranking, price-check parsing/formatting, character overlay, SQLite | ✅ unit-tested (59 tests), incl. client-side over-budget and stat-filter checks |
| Scorer integration with the real `scorer.py` + `build9.xml` (Doom Loop 7.7, Viper Coil hard fail, as in the scorer README) | ✅ tested |
| UI renders and works in Chrome (demo server), all pages, dialogs, toasts | ✅ screenshots in `screenshots/` |
| PyInstaller one-file bundle finds scorer, refs and web assets | ✅ tested on **Linux** (demo mode); ❓ Windows build not run |
| pywebview window/start arguments | ✅ checked against pywebview 6.2.1's signatures; ❓ never launched (no display here) |
| `fetch()` from the sign-in page via `evaluate_js` (start + poll protocol) | ✅ protocol unit-tested with a fake window; ❓ **not tried against the live site.** Expected to work (same-origin, the user's own cookies), but Cloudflare or the site's CSP could interfere. |
| Live trade2 responses and limits this league | ❓ not tested (this sandbox can't reach pathofexile.com) |
| Account sync via `character-window/get-characters|get-items?realm=poe2` | ❓ **unverified, probably fails.** PoB2 dropped these endpoints in commit `4e32fb13` (2025-04-05) for OAuth `/character/poe2`, and they only ever served pc/xbox/sony realms. The PoB-code path is the supported one. |
| `trade_filters.filters.account` narrowing on "Open on trade site" | 🟡 from PoB2 code, not tested live; if ignored, you land on the full search |
| Hotkey hook (pynput `win32_event_filter` + `suppress_event`), focus check, clipboard save/restore, click-through tooltip | ❓ Windows-only, written against the pynput 1.8.2 and Win32 APIs, **not run**. The clipboard restore keeps text, HTML, files and other memory-based formats; bitmaps are skipped. |
| poe.ninja endpoints and response parsing | ✅ same logic as the AHK script (unit-tested on mock JSON); ❓ not fetched live here |

### If `evaluate_js` fetch doesn't work (fallback, not implemented)

- The app still builds links: **Copy search link** and **Open on trade site** need no API access at all.
- Next option: inject a script into the trade page that reads the results the page itself fetched, so the app adds zero extra requests (DESIGN.md §4d, the browser-extension idea).
- Cookie extraction into a separate HTTP client is deliberately **not** implemented.
