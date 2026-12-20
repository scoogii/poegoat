# PoE2 Price Check (AutoHotkey v2)

A tiny price-check tooltip for **Path of Exile 2**. Hover an item, press **F1**, and you'll see something like:

```
Headhunter — 312 div | 4,368 chaos | 61,000 ex
poe.ninja · Conquerors of Wraeclast · 7 min ago
```

Prices come from **poe.ninja** and are re-downloaded every 15 minutes.

---

## 1. Install (one time)

1. Go to **https://www.autohotkey.com** and click **Download**. Pick **v2.0** (not v1.1).
2. Run the installer with the default options.
3. Put `PoE2PriceCheck.ahk` somewhere easy to find, like your Documents folder.

## 2. Start it

- **Double-click `PoE2PriceCheck.ahk`.** A green **H** icon shows up in your system tray (bottom right, next to the clock; you may need to click the `^` arrow).
- Wait about 10–30 seconds for the first price download to finish.
- To start it automatically with Windows: press `Win + R`, type `shell:startup`, press Enter, and put a **shortcut** to the script in that folder.

## 3. Use it

1. Play PoE2. The window can be windowed or borderless fullscreen. Exclusive fullscreen may hide the tooltip.
2. Hover over an item in your inventory, stash or on the ground (with labels).
3. Press **F1**.
4. A tooltip appears next to the mouse. It disappears after 6 seconds or when you move the mouse away.

What you'll see:

| Item | Result |
|---|---|
| Uniques | Price for that unique, matched by name and base type |
| Unidentified uniques | A list of the uniques that use that base, with their prices |
| Currency, runes, soul cores, essences, omens, fragments, catalysts, uncut gems, lineage gems, etc. | Price per item, plus the total for the stack |
| Rare / magic / normal gear | "no fixed price": use Exiled Exchange 2 (Ctrl+D) or the trade site |
| Anything poe.ninja doesn't track | "No price found" |
| Script just started / no internet | "Prices not loaded yet" |

The hotkey **only works while Path of Exile is the active window**. In every other program, F1 works as normal.

## 4. Tray menu (right-click the green H icon)

- **Refresh prices now**: downloads fresh prices immediately.
- **Change league…**: type your league, e.g. `Conquerors of Wraeclast`, `HC Conquerors of Wraeclast` or `Standard`. Type `auto` to always use poe.ninja's current league. Your choice is saved in `PoE2PriceCheck.ini` next to the script.
- **Show status**: shows which league is loaded, when prices were last updated, how many items are known, and any errors. This is also what you get by double-clicking the icon.
- **Exit**: closes the script.

## 5. Change the hotkey or other settings

Right-click `PoE2PriceCheck.ahk` → **Open with** → **Notepad**. The settings are at the top:

```ahk
global PRICE_HOTKEY := "F1"        ; e.g. "F2", "^d" (Ctrl+D), "!q" (Alt+Q), "XButton1" (mouse side button)
global LEAGUE := "auto"            ; or "Conquerors of Wraeclast", "Standard", ...
global REFRESH_MINUTES := 15
global TOOLTIP_TIMEOUT_MS := 6000
global TOOLTIP_MOVE_PX := 40
global WINDOW_TITLE_MUST_CONTAIN := ""   ; set to "Path of Exile 2" if you also play PoE1
```

Save the file, then right-click the tray icon → **Exit** and double-click the script again. In the key names, `^` = Ctrl, `!` = Alt, `+` = Shift, `#` = Win. Don't pick **Ctrl+D**, because that's Exiled Exchange 2's key. Also avoid keys you use in the game.

> If you changed the league in the tray menu, that choice wins over `LEAGUE` in the file. Set it back to `auto` from the tray, or delete `PoE2PriceCheck.ini`.

## 6. Is this allowed?

This script follows the same rules as other common PoE tools:
- It does **one** thing per key press: it sends **Ctrl+C** (the game's own "copy item text" shortcut) and reads the text.
- It never presses keys or clicks by itself, and it doesn't read game memory or the screen.
- It puts your previous clipboard contents back afterwards.

## 7. Troubleshooting

- **Nothing happens when I press F1.** Make sure the script is running (tray icon) and that the game window is focused. If you run PoE2 as administrator, run the script as administrator too: right-click → *Run as administrator*.
- **"Prices not loaded yet".** Wait 30 seconds. If it keeps happening, open **Show status** to see the error. Check your internet or firewall, and that the league name is correct.
- **"No item text copied".** Hover the item first. Some screens, like the passive tree, don't copy anything.
- **Wrong league / prices look off.** Use **Change league…** and type your league name exactly as it appears on the trade site.
- **Only English game clients are supported**, because the script reads English item text.

Prices: [poe.ninja](https://poe.ninja). This is a community tool and is not affiliated with Grinding Gear Games or poe.ninja.
