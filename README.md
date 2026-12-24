<p align="center"><img src="installer/icon-256.png" width="128" alt="PoeGoat"></p>

# PoeGoat

A Windows companion app for **Path of Exile 2**:

- **Price check:** hover an item in game, press **F1**, and see its poe.ninja price in a small tooltip.
- **Trade Finder:** search the official trade site and get every listing scored **0–10 against your own Path of Building build**, with the reasons.
- **What-if plans:** add listings to a **Plan** and see your whole character before → after: every resistance, Str/Dex/Int against requirements, Spirit against what you reserve. Violations come with **Find fix** searches.
- **Ask Claude** *(optional, bring your own API key)*: ask "What should I upgrade next?" and Claude reads your build, runs real trade searches through your signed-in window, checks every suggestion with the plan simulator, and shows scored listings you can open. You always click buy yourself.
- **Character:** your build at a glance, with blockers (uncapped resistances, missing attributes, Spirit) and a shopping list per gear slot; your **passive tree** by area; **Compare** with a reference build or an earlier snapshot (tree, gear, skills, stats), and **What should I copy?**: respecs measured in Path of Building.

PoeGoat installs per user (no admin), shows up in the Start menu, and **updates itself** from this repository's Releases.

---

## For friends: install and first run

### 1. Download and install

1. Go to **[Releases → latest](https://github.com/scoogii/poegoat/releases/latest)**.
2. Download **`PoeGoat-Setup-X.Y.Z.exe`** (under *Assets*).
3. Run it. You'll probably see a blue **"Windows protected your PC"** box. That happens because the installer isn't code-signed yet (signing certificates cost money; it's on the to-do list). Click **More info → Run anyway**.
4. Click through the installer. It installs into your own user folder (`%LOCALAPPDATA%\Programs\PoeGoat`), so it never asks for admin rights.
5. Start **PoeGoat** from the Start menu (press the Windows key and type "PoeGoat").

> Want to double-check the download? Each release also has `SHA256SUMS.txt`. In PowerShell:
> `Get-FileHash .\PoeGoat-Setup-X.Y.Z.exe` must print the same hash.

### 2. First run

1. **Add your build.** In Path of Building: *Import/Export Build → Generate → Copy*. In PoeGoat: **Sync character → Paste new PoB code**, paste, and click **Use this PoB code**. PoeGoat starts empty: it has no build, account or reference builds until you add your own.
2. **Sign in to pathofexile.com yourself** (only needed for Trade Finder and Ask Claude's searches). Click **Open sign-in window** (bottom left) and log in there, completing any Cloudflare check. The window hides itself once you're signed in and the dot turns green; closing it with X only hides it. You stay signed in between launches. PoeGoat never sees or stores your password; searches run inside that window with your own session. **Sign out** is next to the button.
3. **Price check:** play PoE2 in *windowed* or *borderless fullscreen*, hover an item, press **F1**. Change the key in **Settings** if F1 is taken. If you run PoE2 as administrator, run PoeGoat as administrator too.
4. Optional: in **Character**, add a few reference builds (PoB codes of builds like yours) so it can compare your stats.
5. If your Spirit looks too low: PoB exports often miss the +100 Spirit from campaign quests. PoeGoat adds it by default (**Settings → Build → Quest Spirit**); change it if your PoB already counts it.

### Ask Claude (optional)

1. Create an API key at **[console.anthropic.com](https://console.anthropic.com)** → API keys. Each person uses their own key; **usage is billed to your Anthropic account by Anthropic**. PoeGoat adds no fees and has no server of its own.
2. In PoeGoat open **Ask Claude** (or **Settings → Ask Claude**), paste the key and click **Save**. PoeGoat checks it with Anthropic first (this costs nothing) and then stores it.
3. Pick a model: **Claude Sonnet 5.5** (default), **Haiku 5.5** (faster, cheaper) or **Opus 5.5** (most capable, costs more).
4. Ask. Claude can read your build and slot needs, search the trade site (sign in first), price-check by name on poe.ninja, and simulate plans. Before it recommends anything that touches resistances, attributes or Spirit, it must run the plan simulator on the whole set of changes and quote its numbers.

**Privacy:** the key is stored in Windows Credential Manager (or, if that isn't available, in a file encrypted with Windows DPAPI for your user). It is never written to PoeGoat's database or settings, never logged, only shown masked (`sk-ant-…1234`), and sent only to `https://api.anthropic.com`. What you type, your build summary and the tool results (listings, prices, simulated stats) are sent to Anthropic to get answers; your pathofexile.com session and cookies are not. Chats are saved in PoeGoat's local database so you can reopen them (list on the left of Ask Claude: rename, delete, **Delete all**); the key is never saved in them. Turn **Settings → Ask Claude → Save chats** off to keep conversations in memory only until PoeGoat closes. **Remove key** deletes the key from the PC.

### Use PoeGoat in the Claude desktop app (optional)

1. In PoeGoat: **Settings → Use PoeGoat in the Claude app → Add to the Claude app**.
2. Quit the Claude app from the system tray (right-click its icon → **Quit**) and open it again.
3. Keep PoeGoat open and signed in, then ask Claude something like "Using PoeGoat, find two daggers a level 16 character can use, under 10 ex".

Claude can search for characters other than the one loaded in PoeGoat. It can't buy anything: you open the listing yourself. If the trade site shows a Cloudflare check, finish it in PoeGoat's sign-in window. **Remove** in the same panel takes it out again.

### 3. Updates

PoeGoat checks for a new version when it starts (at most every 6 hours). When one is out you'll see **Update to vX.Y.Z**; click it and PoeGoat downloads the new installer, checks its SHA-256 checksum, closes, updates and reopens by itself. You can also click **Settings → Check for updates**.

### Uninstall

Windows Settings → Apps → PoeGoat → Uninstall. Your data (build, settings, history) stays in `%LOCALAPPDATA%\PoeGoat`; delete that folder too if you want everything gone.

### Good to know

- The trade search API is unofficial. PoeGoat searches only when you click, at a human pace, obeys the site's rate limits, and never buys, whispers or travels for you. See [app/README.md §8](app/README.md#8-risks-please-read).
- The F1 hotkey sends exactly one Ctrl+C per key press (the game's own copy-item action) and only while Path of Exile is the active window.
- Currency rates (div/chaos → ex) come from poe.ninja automatically; **Settings → Currency rates → Override** lets you set your own.
- Copy a new PoB code and PoeGoat offers **Update build?** while its window is in front. It never applies it by itself (turn it off in Settings).
- Something broke? **Settings → Copy diagnostics** collects the version, settings (without account names) and the last log lines for a bug report. Logs are in `%LOCALAPPDATA%\PoeGoat\logs`.
- Not affiliated with Grinding Gear Games or poe.ninja.

Full user guide and troubleshooting: **[app/README.md](app/README.md)**.

---

## For the maintainer

- **Releasing a new version:** [RELEASING.md](RELEASING.md) (bump version → commit → tag → push; GitHub Actions does the rest).
- **How updates are secured:** [SECURITY.md](SECURITY.md).
- **Where the GitHub repo name is set:** `GITHUB_REPO` in [`app/tradefinder_app/__init__.py`](app/tradefinder_app/__init__.py) (used by the updater). The workflows use the repository they run in.

## Repository layout

```
app/                 the app: Python backend + web UI (pywebview / WebView2), tests, PyInstaller spec
  tradefinder_app/   package (trade finder, price check, scorer adapter, storage, updater, UI)
  tests/             unit tests (headless, no network)
  poegoat.spec       PyInstaller build (onedir)
scorer/              build/item scorer (scorer.py) and its tests
examples/            sample trade queries
installer/           Inno Setup script, icon, Windows build script, bundle checks
scripts/             bump_version.py
docs/DESIGN.md       design notes and research
.github/workflows/   ci.yml (tests + Windows build on every push), release.yml (installer + Release on a v* tag)
```

## Development

```
cd app
python -m pip install -r requirements.txt     # Windows; the tests need nothing extra
python -m unittest discover -s tests
python -m unittest discover -s ../scorer/tests
python main.py --demo-server                  # browser preview with DEMO data (sample build, mock listings)
python main.py                                # the real app (Windows)
```

You never need to build the installer locally: every push runs the full Windows build in GitHub Actions (download it from the run's *Artifacts*), and tags publish releases.

## License

[MIT](LICENSE)
