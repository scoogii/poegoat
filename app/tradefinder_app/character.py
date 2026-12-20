"""Character sync: account items (experimental) or a fresh PoB code, plus snapshots.

Research (2026-12-20, PathOfBuilding-PoE2 source):
  * PoB2's ImportTab used the legacy `character-window/get-characters|get-items|get-passive-skills`
    endpoints (with a POESESSID cookie) only for PoE1 realms pc/xbox/sony. Commit 4e32fb13
    "Support importing characters from PoE API (#845)", 2025-04-05, removed them and switched to
    the official OAuth API `GET https://api.pathofexile.com/character/poe2[/<name>]` (scope
    account:characters, client_id=pob). PoB2 0.27.0 (fe64d19, 2026-12-20) still does it that way.
  * We can't get an OAuth client (GGG isn't accepting new applications; DESIGN.md §9.1).
  * So the account path below tries the legacy endpoints with realm=poe2 from inside the logged-in
    webview (same-origin, the user's own session). ❓ UNVERIFIED: nobody's code uses realm=poe2 there;
    expect 403/404. If it fails, the dialog falls back to "Paste new PoB code" (✅ always works).
  * Item JSON from either API has the same shape as trade2 fetch items, keyed by `inventoryId`.
    Items only: computed stats (DPS, EHP, resists, attributes) stay "from last PoB import".
"""
from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List, Optional

INVENTORY_TO_SLOT = {
    "Weapon": "Weapon 1", "Offhand": "Weapon 2", "Weapon2": "Weapon 1 Swap", "Offhand2": "Weapon 2 Swap",
    "Helm": "Helmet", "BodyArmour": "Body Armour", "Gloves": "Gloves", "Boots": "Boots",
    "Amulet": "Amulet", "Ring": "Ring 1", "Ring2": "Ring 2", "Belt": "Belt",
}


class CharacterSyncError(RuntimeError):
    pass


def characters_path(account: Optional[str] = None) -> str:
    q = {"realm": "poe2"}
    if account:
        q["accountName"] = account
    return "/character-window/get-characters?" + urllib.parse.urlencode(q)


def items_path(character: str, account: Optional[str] = None) -> str:
    q = {"character": character, "realm": "poe2"}
    if account:
        q["accountName"] = account
    return "/character-window/get-items?" + urllib.parse.urlencode(q)


def parse_character_list(data: Any) -> List[Dict[str, Any]]:
    """Accepts the legacy list shape or the OAuth {characters:[...]} shape."""
    lst = data.get("characters") if isinstance(data, dict) else data
    out = []
    for c in lst or []:
        if isinstance(c, dict) and c.get("name"):
            out.append({"name": c["name"], "level": c.get("level"), "class": c.get("class"),
                        "league": c.get("league"), "current": bool(c.get("current") or c.get("lastActive"))})
    return out


def equipped_items(data: Any) -> Dict[str, Dict[str, Any]]:
    """{PoB slot name: item json} from get-items ({items:[..]}) or OAuth ({character:{equipment:[..]}})."""
    if isinstance(data, dict) and isinstance(data.get("character"), dict) and "equipment" in data["character"]:
        items = data["character"]["equipment"]
    elif isinstance(data, dict):
        items = data.get("items") or []
    else:
        items = []
    out: Dict[str, Dict[str, Any]] = {}
    for it in items:
        slot = INVENTORY_TO_SLOT.get(str(it.get("inventoryId", "")))
        if slot:
            out[slot] = it
    return out


def character_meta(data: Any) -> Dict[str, Any]:
    c = data.get("character") if isinstance(data, dict) else None
    if not isinstance(c, dict):
        return {}
    return {"name": c.get("name"), "level": c.get("level"), "class": c.get("class"), "league": c.get("league")}


def fetch_account_items(transport, account: Optional[str], character: Optional[str]) -> Dict[str, Any]:
    """Run the (unverified) legacy endpoints through the webview transport. Returns
    {"characters": [...], "character": name, "items": {slot: json}, "meta": {...}}. Raises CharacterSyncError."""
    def get(path: str) -> Any:
        resp = transport.request("GET", path)
        if resp.status != 200:
            hint = {401: "not signed in", 403: "forbidden (private profile or endpoint not available for PoE2)",
                    404: "not found (endpoint not available for PoE2, or wrong account name)",
                    429: "rate limited"}.get(resp.status, f"HTTP {resp.status}")
            raise CharacterSyncError(f"pathofexile.com said: {hint}")
        try:
            return resp.json()
        except ValueError:
            raise CharacterSyncError("pathofexile.com returned a page instead of data (Cloudflare or sign-in page?)")

    chars = parse_character_list(get(characters_path(account)))
    if not chars:
        raise CharacterSyncError("No PoE2 characters returned for this account")
    name = character or next((c["name"] for c in chars if c["current"]), None) or chars[0]["name"]
    data = get(items_path(name, account))
    items = equipped_items(data)
    if not items:
        raise CharacterSyncError(f"No equipped items returned for {name}")
    return {"characters": chars, "character": name, "items": items, "meta": character_meta(data)}


# ---------------------------------------------------------------------------- input sanity checks
# PoE2 classes and ascendancies (1.0). Used only to catch a common mistake: typing the class into
# the "Character name" field (PoB exports have no character name, only the class).
CLASS_NAMES = [
    "Warrior", "Ranger", "Witch", "Sorceress", "Mercenary", "Monk", "Huntress", "Druid",
    "Marauder", "Duelist", "Shadow", "Templar",
    "Titan", "Warbringer", "Smith of Kitava", "Deadeye", "Pathfinder", "Infernalist", "Blood Mage", "Lich",
    "Abyssal Lich", "Stormweaver", "Chronomancer", "Disciple of Varashta", "Witchhunter", "Gemling Legionnaire",
    "Tactician", "Invoker", "Acolyte of Chayula", "Amazon", "Ritualist", "Shaman", "Oracle",
]
_CLASS_NORM = {"".join(ch for ch in c.lower() if ch.isalnum()): c for c in CLASS_NAMES}


def looks_like_class_name(name: Optional[str]) -> Optional[str]:
    """The class/ascendancy `name` matches, or None. 'Gemling Legionnaire', 'gemling', 'Mercenary' -> match."""
    n = "".join(ch for ch in (name or "").lower() if ch.isalnum())
    if not n:
        return None
    if n in _CLASS_NORM:
        return _CLASS_NORM[n]
    for k, c in _CLASS_NORM.items():
        if len(n) >= 5 and " " in c and k.startswith(n):        # "gemling" -> Gemling Legionnaire
            return c
    return None


def class_name_warning(name: Optional[str]) -> Optional[str]:
    c = looks_like_class_name(name)
    if not c:
        return None
    return (f"\"{name}\" looks like a class, not a character name. Use the name you picked when you created "
            f"the character (shown on the character select screen), e.g. MyCharacter.")
