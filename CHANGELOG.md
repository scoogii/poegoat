# Changelog

Each release's section below becomes its GitHub Release notes. A release needs a section here
before it can be published (see RELEASING.md).

## v0.4.1

**Fixes**
- After updating, PoeGoat could keep showing the previous version's screens (no Ask Claude, no Sign out). Updates now always load the new interface.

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
