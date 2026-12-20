; =============================================================================
;  PoE2 Price Check overlay  —  AutoHotkey v2, single file
;
;  Hover an item in Path of Exile 2, press the hotkey (default F1) and a small
;  tooltip shows its poe.ninja price in divine / chaos / exalted.
;
;  Fair-play rules this script follows:
;    * It only does something when YOU press the hotkey while PoE2 is focused.
;    * Each press sends exactly ONE Ctrl+C (the game's own "copy item" action).
;    * No OCR, no memory reading, no automatic input of any kind.
;
;  Price data: https://poe.ninja (PoE2 economy API). Please be kind to it:
;  the default refresh is every 15 minutes (PoE2 data only changes ~hourly).
; =============================================================================
#Requires AutoHotkey v2.0
#SingleInstance Force
Persistent()

; ============================ SETTINGS (edit me) =============================
; Hotkey that triggers a price check. Examples: "F1", "F2", "^d" (Ctrl+D),
; "!q" (Alt+Q), "XButton1" (mouse side button). Called PRICE_HOTKEY because
; "Hotkey" is a reserved AutoHotkey function name.
global PRICE_HOTKEY := "F1"

; League to price for. "auto" = ask poe.ninja for the current challenge league.
; Or type the exact name, e.g. "Conquerors of Wraeclast", "HC Conquerors of Wraeclast", "Standard".
; (A league picked from the tray menu is remembered in PoE2PriceCheck.ini and wins over this.)
global LEAGUE := "auto"

; Used only if LEAGUE is "auto" and poe.ninja's league list can't be downloaded.
global FALLBACK_LEAGUE := "Conquerors of Wraeclast"

; How often to re-download prices (minutes). Don't go below 10.
global REFRESH_MINUTES := 30

; Tooltip behaviour.
global TOOLTIP_TIMEOUT_MS := 6000   ; hide after this many ms
global TOOLTIP_MOVE_PX    := 40     ; ...or when the mouse moves this far

; How long to wait for the game to put the item text on the clipboard (seconds).
global CLIP_TIMEOUT_S := 0.6

; Process names that count as "the game". Regex; covers PathOfExile.exe,
; PathOfExileSteam.exe, PathOfExile_x64.exe, PathOfExile_x64Steam.exe,
; PathOfExile_x64EGS.exe, PathOfExile_KG.exe ...
global POE_EXE_REGEX := "i)^PathOfExile\w*\.exe$"

; Optional extra check on the window title (PoE1 and PoE2 share exe names).
; Leave "" to disable. Set to "Path of Exile 2" if you also play PoE1.
global WINDOW_TITLE_MUST_CONTAIN := ""

; Keep a copy of the last good prices in %TEMP% so they're available instantly
; on the next start (used only until the first fresh download succeeds).
global USE_CACHE_FILE := true
global CACHE_MAX_AGE_HOURS := 6
; =============================================================================


; ----------------------------- constants -------------------------------------
global NINJA_API  := "https://poe.ninja/poe2/api"
global USER_AGENT := "PoE2PriceCheck.ahk/1.0 (AutoHotkey v2 personal price overlay)"
global INI_FILE   := A_ScriptDir "\PoE2PriceCheck.ini"
global CACHE_FILE := A_Temp "\PoE2PriceCheck_cache.tsv"

; poe.ninja "exchange" overview types (currency-like, priced by name).
; Source: https://poe.ninja/docs/api + real consumers (see README).
; Types that don't exist for a league just fail quietly and are skipped.
global EXCHANGE_TYPES := ["Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems"
    , "Essences", "SoulCores", "Idols", "Runes", "Ritual", "Expedition", "Delirium", "Breach"
    , "Verisium", "Forgemarks", "Talismans"]

; poe.ninja "stash item" overview types (uniques, priced by name + base type).
global UNIQUE_TYPES := ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks"
    , "UniqueCharms", "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets"]

; Item classes that are equipment (rares/magic/normal of these have no fixed price).
global GEAR_CLASS_REGEX := "i)Bows|Crossbows|Wands|Staves|Quarterstaves|Sceptres|Maces|Swords|Axes"
    . "|Daggers|Claws|Spears|Flails|Talismans|Foci|Shields|Bucklers|Targes|Helmets|Gloves|Boots"
    . "|Body Armours|Rings|Amulets|Belts|Quivers|Jewels|Charms|Flasks|Waystones|Tablet|Relics|Traps"

; ------------------------------ state ----------------------------------------
global gDB := NewDB()           ; live price database (swapped atomically after a refresh)
global gRefreshing := false
global gLastError := ""
global gLastAttempt := ""
global gEtags := Map()          ; url -> ETag (lets poe.ninja answer "304 Not Modified")
global gRaw := Map()            ; url -> last body (re-used on 304)
global gTipX := 0, gTipY := 0, gTipStart := 0

; League chosen via the tray menu (persisted) overrides the setting above.
global gLeagueSetting := IniRead(INI_FILE, "Settings", "League", LEAGUE)

; ------------------------------ startup --------------------------------------
CoordMode("Mouse", "Screen")
CoordMode("ToolTip", "Screen")

BuildTrayMenu()

HotIf(IsPoE2Active)             ; hotkey only exists while the game window is focused
try {
    Hotkey(PRICE_HOTKEY, OnPriceHotkey)
} catch as err {
    MsgBox("Invalid PRICE_HOTKEY setting: " PRICE_HOTKEY "`n`n" err.Message, "PoE2 Price Check", "Icon!")
    ExitApp()
}
HotIf()

if USE_CACHE_FILE
    LoadCacheFile()

; (two different callbacks: SetTimer on the SAME function would replace the first timer)
SetTimer(RetryRefresh, -500)                                 ; first download right away
SetTimer(RefreshPrices, Max(5, REFRESH_MINUTES) * 60000)     ; then periodically
return


; =============================================================================
;  Hotkey handling
; =============================================================================

; HotIf callback: true only when a Path of Exile window is the active window.
IsPoE2Active(HotkeyName := "") {
    try {
        hwnd := WinActive("A")
        if !hwnd
            return false
        if !RegExMatch(WinGetProcessName(hwnd), POE_EXE_REGEX)
            return false
        if (WINDOW_TITLE_MUST_CONTAIN != "" && !InStr(WinGetTitle(hwnd), WINDOW_TITLE_MUST_CONTAIN))
            return false
        return true
    } catch {
        return false
    }
}

; Runs once per physical key press (held-down key repeat is ignored, see KeyWait).
OnPriceHotkey(HotkeyName) {
    try {
        if !gDB.loaded {
            ; No prices -> don't even send Ctrl+C.
            msg := "Prices not loaded yet"
            msg .= gRefreshing ? " (downloading from poe.ninja…)" : ""
            msg .= (gLastError != "") ? "`n" gLastError : ""
            ShowTip(msg)
        } else {
            text := CopyItemText()          ; <- the ONE input this key press causes
            if (text = "")
                ShowTip("No item text copied. Hover an item and try again.")
            else
                ShowTip(BuildPriceText(ParseItem(text)))
        }
    } catch as err {
        ShowTip("Price check error: " err.Message)
    }
    ; Wait for the key to be released so holding it down can't repeat the copy.
    keyName := RegExReplace(HotkeyName, "^.*&\s*|[~*$#!^+<>]")
    if (keyName != "")
        try KeyWait(keyName, "T5")
}

; Sends a single Ctrl+C, waits for the item text, restores the old clipboard.
CopyItemText() {
    saved := ClipboardAll()
    A_Clipboard := ""
    Send("^c")
    text := ClipWait(CLIP_TIMEOUT_S) ? A_Clipboard : ""
    A_Clipboard := saved            ; put back whatever the user had copied
    saved := ""
    return text
}


; =============================================================================
;  Item text parsing (English client)
; =============================================================================
; Example clipboard text:
;   Item Class: Foci            <- missing on some gems
;   Rarity: Unique
;   The Eternal Spark           <- name lines until the first "--------"
;   Crystal Focus
;   --------
;   Stack Size: 12/40   |   Level: 14   |   Unidentified   |   Corrupted
ParseItem(text) {
    item := {itemClass: "", rarity: "", names: [], name: "", baseType: ""
        , stack: 1, gemLevel: 0, unidentified: false, corrupted: false}
    rows := StrSplit(StrReplace(text, "`r"), "`n")
    rarityRow := 0
    for i, row in rows {
        row := Trim(row)
        if (SubStr(row, 1, 11) = "Item Class:")
            item.itemClass := Trim(SubStr(row, 12))
        else if (!rarityRow && SubStr(row, 1, 7) = "Rarity:")
            item.rarity := Trim(SubStr(row, 8)), rarityRow := i
        else if RegExMatch(row, "^Stack Size:\s*([^/]+)/", &m) {
            digits := RegExReplace(m[1], "\D")
            if (digits != "")
                item.stack := Integer(digits)
        }
        else if (!item.gemLevel && RegExMatch(row, "^Level:\s*(\d+)", &m))
            item.gemLevel := Integer(m[1])
        else if (row = "Unidentified")
            item.unidentified := true
        else if (row = "Corrupted")
            item.corrupted := true
    }
    if !rarityRow
        return item
    ; Name lines: everything after "Rarity:" up to the first separator.
    i := rarityRow + 1
    while (i <= rows.Length) {
        row := Trim(rows[i])
        if InStr(row, "--------")
            break
        if (row != "")
            item.names.Push(row)
        i++
    }
    n := item.names.Length
    if (n = 0)
        return item
    if (n >= 2) {
        item.name := item.names[1], item.baseType := item.names[n]
    } else {
        item.name := item.names[1], item.baseType := item.names[1]
    }
    ; Normal items with quality show "Superior <base>".
    item.name := RegExReplace(item.name, "^Superior\s+")
    item.baseType := RegExReplace(item.baseType, "^Superior\s+")
    ; Uncut gems are priced per level: "Uncut Skill Gem (Level 19)".
    if (item.gemLevel && InStr(item.name, "Uncut ") = 1 && !InStr(item.name, "(Level"))
        item.name .= " (Level " item.gemLevel ")"
    return item
}

; Decides how to price the parsed item and returns the tooltip text.
BuildPriceText(item) {
    if (item.rarity = "")
        return "Not a PoE item (no 'Rarity:' line found)."
    rarity := item.rarity
    label := (item.name != "") ? item.name : item.baseType

    if (rarity = "Unique") {
        if (item.unidentified || item.names.Length = 1)
            return UnidentifiedUniqueText(item.baseType)
        e := FindUnique(item.name, item.baseType)
        if !e
            return label "`nNo price found" Footer()
        return label " — " PriceLine(e.ex) ConfidenceNote(e) Footer()
    }

    ; Currency, runes, soul cores, essences, omens, fragments, catalysts,
    ; uncut/lineage gems ... are all looked up by name in the exchange data.
    candidates := [item.name]
    if (rarity = "Rare" || rarity = "Normal")
        candidates.Push(item.baseType)
    for cand in candidates {
        e := FindExchange(cand)
        if e {
            out := cand " — " PriceLine(e.ex)
            if (item.stack > 1)
                out .= "`nStack of " FormatNum(item.stack) ": " PriceLine(e.ex * item.stack)
            return out Footer()
        }
    }

    if (rarity = "Rare" || rarity = "Magic" || (rarity = "Normal" && RegExMatch(item.itemClass, GEAR_CLASS_REGEX)))
        return rarity " item — no fixed price. Use Exiled Exchange 2 (Ctrl+D) or trade site."
    if (rarity = "Gem")
        return label "`nNo price found (poe.ninja only tracks uncut and lineage gems)" Footer()
    return label "`nNo price found" Footer()
}

UnidentifiedUniqueText(baseType) {
    k := NormName(baseType)
    if !gDB.uByBase.Has(k)
        return "Unidentified " baseType "`nNo price found" Footer()
    list := []
    for _, e in gDB.uByBase[k]
        list.Push(e)
    ; sort by price, highest first (small list -> insertion sort)
    i := 2
    while (i <= list.Length) {
        cur := list[i], j := i - 1
        while (j >= 1 && list[j].ex < cur.ex) {
            list[j + 1] := list[j], j--
        }
        list[j + 1] := cur, i++
    }
    out := "Unidentified " baseType " — could be:"
    for idx, e in list {
        if (idx > 5) {
            out .= "`n  … and " (list.Length - 5) " more"
            break
        }
        out .= "`n  " e.name " — " PriceLine(e.ex)
    }
    return out Footer()
}


; =============================================================================
;  Price lookup + formatting
; =============================================================================
FindExchange(name) {
    k := NormName(name)
    return (k != "" && gDB.exchange.Has(k)) ? gDB.exchange[k] : ""
}

FindUnique(name, baseType) {
    k := NormName(name)
    if (k = "")
        return ""
    kb := k "|" NormName(baseType)
    if gDB.uByNameBase.Has(kb)
        return gDB.uByNameBase[kb]
    return gDB.uByName.Has(k) ? gDB.uByName[k] : ""
}

; "312 div | 4,368 chaos | 61,000 ex"
PriceLine(ex) {
    if (gDB.exPerDiv > 0 && gDB.exPerChaos > 0)
        return FormatNum(ex / gDB.exPerDiv) " div | " FormatNum(ex / gDB.exPerChaos) " chaos | " FormatNum(ex) " ex"
    return FormatNum(ex) " ex"
}

ConfidenceNote(e) {
    if (e.HasOwnProp("count") && e.count > 0 && e.count < 5)
        return "`n(low confidence: only " e.count " listings)"
    return ""
}

Footer() {
    age := ""
    if (gDB.updated != "") {
        mins := DateDiff(A_Now, gDB.updated, "Minutes")
        age := (mins < 1) ? "just now" : mins " min ago"
    }
    return "`npoe.ninja · " gDB.league " · " age (gDB.fromCache ? " (cached)" : "")
}

; Human-friendly number: 61,000 / 312 / 12.5 / 1.25 / 0.05 / <0.01
FormatNum(n) {
    if (n >= 100)
        s := Format("{:d}", Round(n))
    else if (n >= 10)
        s := Format("{:.1f}", n)
    else if (n >= 0.01)
        s := Format("{:.2f}", n)
    else if (n > 0)
        return "<0.01"
    else
        return "0"
    if InStr(s, ".")
        s := RTrim(RTrim(s, "0"), ".")
    ; thousands separators on the integer part
    return RegExReplace(s, "\G\d+?(?=(\d{3})+(?:\D|$))", "$0,")
}

NormName(s) {
    s := StrReplace(s, "’", "'")
    s := RegExReplace(s, "\s+", " ")
    return Trim(s)
}


; =============================================================================
;  Price database
; =============================================================================
MapCI() {
    m := Map()
    m.CaseSense := "Off"
    return m
}

NewDB() {
    return {loaded: false, fromCache: false, league: "", updated: ""
        , exPerDiv: 0, exPerChaos: 0          ; 1 divine = exPerDiv ex, 1 chaos = exPerChaos ex
        , exchange: MapCI()                   ; name -> {name, ex, vol, cat}
        , uByName: MapCI()                    ; unique name -> best entry
        , uByNameBase: MapCI()                ; "name|base" -> best entry
        , uByBase: MapCI()                    ; base -> Map(name -> best entry) (for unidentified)
        , rows: []}                           ; raw rows, for the cache file
}

AddExchange(db, name, ex, vol, cat) {
    db.rows.Push("X`t" CleanField(name) "`t`t" ex "`t" vol "`t" cat "`t0")
    k := NormName(name)
    if (k = "" || ex <= 0)
        return
    if (db.exchange.Has(k) && db.exchange[k].vol >= vol)
        return
    db.exchange[k] := {name: name, ex: ex, vol: vol, cat: cat}
}

AddUnique(db, name, baseType, ex, listings, corrupted, cat) {
    db.rows.Push("U`t" CleanField(name) "`t" CleanField(baseType) "`t" ex "`t" listings "`t" cat "`t" (corrupted ? 1 : 0))
    k := NormName(name)
    if (k = "" || ex <= 0)
        return
    e := {name: name, baseType: baseType, ex: ex, count: listings, corrupted: corrupted, cat: cat}
    UpsertUnique(db.uByName, k, e)
    if (baseType != "") {
        UpsertUnique(db.uByNameBase, k "|" NormName(baseType), e)
        kb := NormName(baseType)
        if !db.uByBase.Has(kb)
            db.uByBase[kb] := MapCI()
        UpsertUnique(db.uByBase[kb], k, e)
    }
}

; Several rows can share a name (variants, corrupted copies...).
; Prefer non-corrupted, then the one with the most listings.
UpsertUnique(m, k, e) {
    if !m.Has(k) {
        m[k] := e
        return
    }
    old := m[k]
    if (old.corrupted && !e.corrupted) || (old.corrupted = e.corrupted && e.count > old.count)
        m[k] := e
}

CleanField(s) => RegExReplace(s, "[\t\r\n]", " ")

; How many units of `cur` one unit of the response's primary currency is worth.
UnitsPerPrimary(core, cur) {
    primary := StrLower(core.Get("primary", "divine"))
    if (cur = primary)
        return 1
    rates := core.Get("rates", "")
    if (rates is Map && rates.Has(cur) && IsNumber(rates[cur]) && rates[cur] > 0)
        return rates[cur]
    return 0
}

; Exchange overview JSON:
;   { core: { primary:"divine", rates:{exalted:N, chaos:N}, items:[{id,name,..}] },
;     lines: [{ id, primaryValue, volumePrimaryValue, ... }],
;     items: [{ id, name, category, detailsId, ... }] }
IngestExchange(db, j, cat) {
    if !(j is Map)
        throw Error("unexpected JSON")
    core := j.Get("core", "")
    if !(core is Map)
        core := Map()
    exPP := UnitsPerPrimary(core, "exalted")
    if !(exPP > 0)
        throw Error("no exalted rate")
    UpdateRates(db, core)

    ; id -> display name, from core.items and the top-level items list
    names := Map()
    for src in [core, j] {
        list := src.Get("items", "")
        if !(list is Array)
            continue
        for it in list {
            if (it is Map && it.Get("id", "") != "")
                names[String(it["id"])] := it.Get("name", "")
        }
    }
    count := 0
    seen := Map()
    lines := j.Get("lines", "")
    if (lines is Array) {
        for line in lines {
            if !(line is Map)
                continue
            id := String(line.Get("id", ""))
            v := line.Get("primaryValue", "")
            if (id = "" || !IsNumber(v) || v <= 0 || !names.Has(id) || names[id] = "")
                continue
            vol := line.Get("volumePrimaryValue", 0)
            AddExchange(db, names[id], v * exPP, IsNumber(vol) ? vol : 0, cat)
            seen[id] := true, count++
        }
    }
    ; The core currencies (divine/exalted/chaos) may not have their own line.
    coreItems := core.Get("items", "")
    if (coreItems is Array) {
        for it in coreItems {
            if !(it is Map)
                continue
            id := String(it.Get("id", ""))
            upp := UnitsPerPrimary(core, id)
            if (id != "" && !seen.Has(id) && upp > 0)
                AddExchange(db, it.Get("name", ""), exPP / upp, 0, cat)
        }
    }
    return count
}

; Stash item overview JSON (uniques):
;   { core: {...same...}, lines: [{ name, baseType, primaryValue, listingCount, corrupted, ... }] }
IngestUniques(db, j, cat) {
    if !(j is Map)
        throw Error("unexpected JSON")
    core := j.Get("core", "")
    if !(core is Map)
        core := Map()
    exPP := UnitsPerPrimary(core, "exalted")
    if !(exPP > 0) {
        ; Fall back to rates learned from the exchange data (both use divine as primary).
        if (db.exPerDiv > 0 && StrLower(core.Get("primary", "divine")) = "divine")
            exPP := db.exPerDiv
        else
            throw Error("no exalted rate")
    }
    UpdateRates(db, core)
    count := 0
    lines := j.Get("lines", "")
    if (lines is Array) {
        for line in lines {
            if !(line is Map)
                continue
            name := line.Get("name", "")
            v := line.Get("primaryValue", "")
            if (name = "" || !IsNumber(v) || v <= 0)
                continue
            lc := line.Get("listingCount", 0)
            AddUnique(db, name, line.Get("baseType", ""), v * exPP, IsNumber(lc) ? lc : 0
                , line.Get("corrupted", false) = true, cat)
            count++
        }
    }
    return count
}

UpdateRates(db, core) {
    exPP := UnitsPerPrimary(core, "exalted")
    divPP := UnitsPerPrimary(core, "divine")
    chaosPP := UnitsPerPrimary(core, "chaos")
    if (!db.exPerDiv && exPP > 0 && divPP > 0)
        db.exPerDiv := exPP / divPP
    if (!db.exPerChaos && exPP > 0 && chaosPP > 0)
        db.exPerChaos := exPP / chaosPP
}


; =============================================================================
;  Downloading
; =============================================================================
RefreshPrices(*) {
    global gDB, gRefreshing, gLastError, gLastAttempt, gEtags, gRaw
    if gRefreshing
        return
    gRefreshing := true
    gLastAttempt := A_Now
    try {
        league := ResolveLeague()
        if (gDB.loaded && gDB.league != league) {
            gEtags := Map(), gRaw := Map()   ; league changed: forget old responses
        }
        db := NewDB()
        db.league := league
        ok := 0, failed := []
        q := "?league=" UriEncode(league) "&type="

        for cat in EXCHANGE_TYPES {
            body := HttpGet(NINJA_API "/economy/exchange/current/overview" q cat, &status)
            if (body = "") {
                failed.Push(cat " (" status ")")
            } else {
                try {
                    IngestExchange(db, JsonParse(body), cat), ok++
                } catch as err {
                    failed.Push(cat " (" err.Message ")")
                }
            }
            Sleep(250)   ; be polite to poe.ninja; also lets hotkeys run
        }
        for cat in UNIQUE_TYPES {
            body := HttpGet(NINJA_API "/economy/stash/current/item/overview" q cat, &status)
            if (body = "") {
                failed.Push(cat " (" status ")")
            } else {
                try {
                    IngestUniques(db, JsonParse(body), cat), ok++
                } catch as err {
                    failed.Push(cat " (" err.Message ")")
                }
            }
            Sleep(250)
        }

        if (ok > 0 && db.exPerDiv > 0 && db.exPerChaos > 0) {
            db.loaded := true
            db.updated := A_Now
            gDB := db                       ; atomic swap: hotkey never sees a half-built DB
            gLastError := ""
            if failed.Length
                gLastError := "Some categories unavailable: " JoinArr(failed, ", ", 6)
            if USE_CACHE_FILE
                SaveCacheFile(db)
        } else {
            gLastError := "Could not download prices for league '" league "'"
                . (failed.Length ? " — " JoinArr(failed, ", ", 4) : "")
            SetTimer(RetryRefresh, -120000)  ; try again in 2 minutes
        }
    } catch as err {
        gLastError := "Price download failed: " err.Message
        SetTimer(RetryRefresh, -120000)
    } finally {
        gRefreshing := false
    }
}

RetryRefresh() {
    RefreshPrices()
}

; Turns the LEAGUE setting into the id poe.ninja expects.
; GET /poe2/api/economy/leagues -> [{ "id": "...", "name": "..." }, ...]
; (first entry = current challenge league, per poe.ninja docs)
ResolveLeague() {
    want := Trim(gLeagueSetting)
    isAuto := (want = "" || want = "auto")
    list := ""
    try {
        body := HttpGet(NINJA_API "/economy/leagues", &status)
        if (body != "") {
            list := JsonParse(body)
            if (list is Map)                ; tolerate a wrapped shape
                list := list.Get("leagues", list.Get("economyLeagues", ""))
        }
    }
    if (list is Array && list.Length) {
        if isAuto {
            first := list[1]
            if (first is Map && first.Get("id", "") != "")
                return first["id"]
        } else {
            for lg in list {
                if !(lg is Map)
                    continue
                if (lg.Get("id", "") = want || lg.Get("name", "") = want)   ; = is case-insensitive
                    return lg.Get("id", want)
            }
        }
    }
    return isAuto ? FALLBACK_LEAGUE : want
}

; Async WinHTTP GET so the script stays responsive while downloading.
; Returns the body ("" on failure); `status` gets the HTTP status or an error word.
HttpGet(url, &status) {
    global gEtags, gRaw
    status := "error"
    whr := ComObject("WinHttp.WinHttpRequest.5.1")
    try {
        whr.Open("GET", url, true)
        whr.SetTimeouts(10000, 10000, 15000, 60000)
        whr.SetRequestHeader("User-Agent", USER_AGENT)
        whr.SetRequestHeader("Accept", "application/json")
        if (gEtags.Has(url) && gRaw.Has(url))
            whr.SetRequestHeader("If-None-Match", gEtags[url])
        whr.Send()
        start := A_TickCount
        while !whr.WaitForResponse(0) {
            if (A_TickCount - start > 60000) {
                whr.Abort()
                status := "timeout"
                return ""
            }
            Sleep(30)
        }
        status := whr.Status
    } catch as err {
        status := "network error"
        return ""
    }
    if (status = 304 && gRaw.Has(url))
        return gRaw[url]
    if (status != 200)
        return ""
    body := ResponseUtf8(whr)
    if (body = "")
        return ""
    try {
        etag := whr.GetResponseHeader("ETag")
        if (etag != "")
            gEtags[url] := etag, gRaw[url] := body
    }
    return body
}

; Decode the raw response bytes as UTF-8 (ResponseText may guess the charset wrong).
ResponseUtf8(whr) {
    try {
        arr := whr.ResponseBody                 ; SAFEARRAY of bytes
        size := arr.MaxIndex() + 1
        if (size <= 0)
            return ""
        psa := ComObjValue(arr)
        pData := 0
        DllCall("OleAut32\SafeArrayAccessData", "Ptr", psa, "Ptr*", &pData)
        text := StrGet(pData, size, "UTF-8")
        DllCall("OleAut32\SafeArrayUnaccessData", "Ptr", psa)
        return text
    } catch {
        try return whr.ResponseText
        return ""
    }
}

UriEncode(s) {
    buf := Buffer(StrPut(s, "UTF-8"))
    StrPut(s, buf, "UTF-8")
    out := ""
    loop buf.Size - 1 {
        b := NumGet(buf, A_Index - 1, "UChar")
        if (b >= 0x30 && b <= 0x39) || (b >= 0x41 && b <= 0x5A) || (b >= 0x61 && b <= 0x7A) || b = 0x2D || b = 0x2E || b = 0x5F || b = 0x7E
            out .= Chr(b)
        else
            out .= Format("%{:02X}", b)
    }
    return out
}

JoinArr(arr, sep, limit := 0) {
    out := ""
    for i, v in arr {
        if (limit && i > limit) {
            out .= sep "…"
            break
        }
        out .= (i > 1 ? sep : "") v
    }
    return out
}


; =============================================================================
;  Cache file (%TEMP%\PoE2PriceCheck_cache.tsv)
; =============================================================================
SaveCacheFile(db) {
    try {
        fh := FileOpen(CACHE_FILE, "w", "UTF-8")
        fh.WriteLine("#v1`t" db.league "`t" db.updated "`t" db.exPerDiv "`t" db.exPerChaos)
        for row in db.rows
            fh.WriteLine(row)
        fh.Close()
    }
}

LoadCacheFile() {
    global gDB
    try {
        if !FileExist(CACHE_FILE)
            return
        rows := StrSplit(FileRead(CACHE_FILE, "UTF-8"), "`n", "`r")
        hdr := StrSplit(rows[1], "`t")
        if (hdr.Length < 5 || hdr[1] != "#v1")
            return
        want := Trim(gLeagueSetting)
        if !(want = "" || want = "auto" || want = hdr[2])
            return
        if (DateDiff(A_Now, hdr[3], "Hours") > CACHE_MAX_AGE_HOURS)
            return
        db := NewDB()
        db.league := hdr[2], db.updated := hdr[3]
        db.exPerDiv := Number(hdr[4]), db.exPerChaos := Number(hdr[5])
        for i, row in rows {
            if (i = 1 || row = "")
                continue
            f := StrSplit(row, "`t")
            if (f.Length < 7 || !IsNumber(f[4]) || !IsNumber(f[5]))
                continue
            if (f[1] = "X")
                AddExchange(db, f[2], Number(f[4]), Number(f[5]), f[6])
            else if (f[1] = "U")
                AddUnique(db, f[2], f[3], Number(f[4]), Number(f[5]), f[7] = "1", f[6])
        }
        if (db.exPerDiv > 0 && db.exPerChaos > 0 && (db.exchange.Count || db.uByName.Count)) {
            db.loaded := true, db.fromCache := true
            gDB := db
        }
    }
}


; =============================================================================
;  Tooltip
; =============================================================================
ShowTip(text) {
    global gTipX, gTipY, gTipStart
    MouseGetPos(&x, &y)
    gTipX := x, gTipY := y, gTipStart := A_TickCount
    ToolTip(text, x + 18, y + 18)
    SetTimer(WatchTip, 100)
}

; Polls the mouse position (not game input) and hides the tooltip when needed.
WatchTip() {
    MouseGetPos(&x, &y)
    dx := x - gTipX, dy := y - gTipY
    if (Sqrt(dx * dx + dy * dy) > TOOLTIP_MOVE_PX || A_TickCount - gTipStart > TOOLTIP_TIMEOUT_MS) {
        ToolTip()
        SetTimer(WatchTip, 0)
    }
}


; =============================================================================
;  Tray menu
; =============================================================================
BuildTrayMenu() {
    A_IconTip := "PoE2 Price Check (" PRICE_HOTKEY ")"
    tm := A_TrayMenu
    tm.Delete()
    tm.Add("Refresh prices now", TrayRefresh)
    tm.Add("Change league…", TrayChangeLeague)
    tm.Add("Show status", TrayStatus)
    tm.Add()
    tm.Add("Exit", (*) => ExitApp())
    tm.Default := "Show status"
}

TrayRefresh(*) {
    if gRefreshing {
        TrayTip("Already downloading prices…", "PoE2 Price Check")
        return
    }
    TrayTip("Downloading prices from poe.ninja…", "PoE2 Price Check")
    RefreshPrices()
    TrayStatus()
}

TrayChangeLeague(*) {
    global gLeagueSetting
    ib := InputBox("League name exactly as shown on the trade site / poe.ninja,`n"
        . "e.g.  Conquerors of Wraeclast   or   HC Conquerors of Wraeclast   or   Standard`n"
        . "Type  auto  to always use poe.ninja's current league."
        , "PoE2 Price Check — League", "w460 h170", gLeagueSetting)
    if (ib.Result != "OK" || Trim(ib.Value) = "")
        return
    gLeagueSetting := Trim(ib.Value)
    try IniWrite(gLeagueSetting, INI_FILE, "Settings", "League")
    TrayRefresh()
}

TrayStatus(*) {
    s := "League setting: " gLeagueSetting "`n"
    if gDB.loaded {
        s .= "Prices for: " gDB.league (gDB.fromCache ? " (from cache)" : "") "`n"
        s .= "Updated: " FormatTime(gDB.updated, "yyyy-MM-dd HH:mm") "`n"
        s .= "Items: " gDB.exchange.Count " currency-like, " gDB.uByName.Count " uniques`n"
        s .= "1 divine = " FormatNum(gDB.exPerDiv) " ex,  1 chaos = " FormatNum(gDB.exPerChaos) " ex`n"
    } else {
        s .= "Prices: not loaded yet`n"
    }
    if gRefreshing
        s .= "Downloading now…`n"
    if (gLastError != "")
        s .= "`nLast problem: " gLastError "`n"
    s .= "`nHotkey: " PRICE_HOTKEY " (only while Path of Exile is the active window)"
    MsgBox(s, "PoE2 Price Check — status", "Iconi")
}


; =============================================================================
;  Minimal JSON parser
;  Iterative (no recursion, no string copies). Objects -> Map, arrays -> Array,
;  true/false -> 1/0, null -> "". One regex call per token, so multi-MB
;  responses parse in a second or two.
; =============================================================================
JsonParse(s) {
    static re := 'S)\G\s*([{}\[\],:]|"[^"\\]*(?:\\.[^"\\]*)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null)'
    pos := 1, root := "", stack := [], keyStack := [], expectKey := false, done := false
    while RegExMatch(s, re, &m, pos) {
        pos += m.Len[0]
        t := m[1]
        c := SubStr(t, 1, 1)
        if (c = ",") {
            if (stack.Length && stack[-1] is Map)
                expectKey := true
            continue
        }
        if (c = ":")
            continue
        if (c = "}" || c = "]") {
            stack.Pop(), keyStack.Pop()
            expectKey := false
            if !stack.Length {
                done := true
                break
            }
            continue
        }
        if (c = '"') {
            v := SubStr(t, 2, -1)
            if InStr(v, "\")
                v := JsonUnescape(v)
            if expectKey {
                keyStack[-1] := v
                expectKey := false
                continue
            }
        }
        else if (c = "{")
            v := Map()
        else if (c = "[")
            v := []
        else if (t = "true")
            v := true
        else if (t = "false")
            v := false
        else if (t = "null")
            v := ""
        else
            v := JsonNumber(t)

        if !stack.Length
            root := v
        else if (stack[-1] is Array)
            stack[-1].Push(v)
        else
            stack[-1][keyStack[-1]] := v

        if (c = "{") {
            stack.Push(v), keyStack.Push(""), expectKey := true
        } else if (c = "[") {
            stack.Push(v), keyStack.Push("")
        } else if !stack.Length {
            done := true          ; bare scalar document
            break
        }
    }
    if !done
        throw Error("invalid or truncated JSON")
    return root
}

JsonNumber(t) {
    if (RegExMatch(t, "[eE]") && !InStr(t, "."))
        t := RegExReplace(t, "[eE]", ".0e")
    try return Number(t)
    return 0
}

JsonUnescape(v) {
    out := "", i := 1
    while (p := InStr(v, "\", true, i)) {
        out .= SubStr(v, i, p - i)
        c := SubStr(v, p + 1, 1)
        switch c, true {
            case "n": out .= "`n"
            case "t": out .= "`t"
            case "r": out .= "`r"
            case "b": out .= "`b"
            case "f": out .= "`f"
            case "u":
                out .= Chr(Integer("0x" SubStr(v, p + 2, 4)))
                i := p + 6
                continue
            default: out .= c      ; \" \\ \/
        }
        i := p + 2
    }
    return out SubStr(v, i)
}
