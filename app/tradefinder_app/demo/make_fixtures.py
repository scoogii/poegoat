"""Generates listings.json: realistic (made-up) trade2 fetch results for the demo and tests.
Run: python -m tradefinder_app.demo.make_fixtures"""
import hashlib
import json
from pathlib import Path

R = "[Resistances|{} Resistance]"


def res(kind, v):
    return f"+{v}% to {R.format(kind)}"


RINGS = [
    # name, base, implicit, explicits, price(amount, currency), seller, ilvl, minutes ago
    ("Doom Loop", "Amethyst Ring", [res("Chaos", 9)],
     ["+131 to maximum [Life|Life]", res("Cold", 29), res("Lightning", 34), res("Chaos", 18),
      "Adds 9 to 17 [Fire|Fire] damage to [Attack|Attacks]"], (8, "exalted"), "Kaelthas#4412", 81, 12),
    ("Viper Coil", "Amethyst Ring", [res("Chaos", 11)],
     ["+158 to maximum [Life|Life]", res("Fire", 38), res("Chaos", 28), "+24 to [Strength|Strength]"],
     (12, "exalted"), "MiraLuna#0921", 82, 45),
    ("Storm Knot", "Sapphire Ring", [res("Cold", 20)],
     ["+118 to maximum [Life|Life]", res("Lightning", 41), res("Chaos", 23), "+19 to [Dexterity|Dexterity]"],
     (25, "exalted"), "Oriath_Trader#7781", 80, 8),
    ("Grim Band", "Ruby Ring", [res("Fire", 22)],
     ["+142 to maximum [Life|Life]", res("Cold", 35), res("Lightning", 37), "+17 to [Intelligence|Intelligence]"],
     (40, "exalted"), "Sekhema#1290", 83, 3),
    ("Rune Spiral", "Topaz Ring", [res("Lightning", 21)],
     ["+97 to maximum [Life|Life]", res("Cold", 31), res("Chaos", 14), "+12 to all [Attributes|Attributes]"],
     (15, "exalted"), "Zarokh#3301", 79, 60),
    ("Ember Grip", "Gold Ring", ["+8% increased Rarity of Items found"],
     ["+65 to maximum [Life|Life]", res("Fire", 30), "Adds 12 to 22 [Fire|Fire] damage to [Attack|Attacks]",
      "+60 to maximum [Mana|Mana]"], (3, "exalted"), "Tibbs#0007", 74, 20),
    ("Woe Circle", "Lazuli Ring", ["+20 to maximum [Mana|Mana]"],
     ["+125 to maximum [Life|Life]", res("Cold", 26), res("Lightning", 30), res("Chaos", 21),
      "+18 to [Strength|Strength]"], (1, "divine"), "Valako#5550", 82, 15),
    ("Hollow Turn", "Iron Ring", ["Adds 1 to 4 [Physical|Physical] Damage to [Attack|Attacks]"],
     ["+88 to maximum [Life|Life]", res("Lightning", 27), res("Cold", 25)], (2, "exalted"), "Hargan#8000", 70, 90),
    ("Cinder Whorl", "Ruby Ring", [res("Fire", 25)],
     [res("Cold", 40), res("Lightning", 40), res("Chaos", 25), "+21 to [Dexterity|Dexterity]"],
     (18, "exalted"), "Doryani#4040", 81, 33),
    ("Dread Coil", "Amethyst Ring", [res("Chaos", 13)],
     ["+149 to maximum [Life|Life]", res("Cold", 33), res("Lightning", 36), res("Chaos", 30),
      "+15 to [Intelligence|Intelligence]"], (2, "divine"), "Ange_Fan#2121", 84, 5),
]


def listing(i, name, base, implicit, explicit, price, seller, ilvl, mins):
    lid = hashlib.sha256(f"{name}{i}".encode()).hexdigest()
    hh, mm = divmod(600 - mins, 60)
    return {
        "id": lid,
        "listing": {"method": "psapi", "indexed": f"2026-12-20T{hh:02d}:{mm:02d}:00Z",
                    "account": {"name": seller, "online": None},
                    "price": {"type": "~price", "amount": price[0], "currency": price[1]},
                    "hideout_token": "DEMO-TOKEN-SHOULD-BE-STRIPPED"},
        "item": {"verified": True, "frameType": 2, "rarity": "Rare", "ilvl": ilvl, "identified": True,
                 "name": name, "typeLine": base, "baseType": base,
                 "requirements": [{"name": "Level", "values": [[str(min(ilvl - 10, 70)), 0]], "displayMode": 0}],
                 "implicitMods": implicit, "explicitMods": explicit},
    }


def main():
    out = [listing(i, *r) for i, r in enumerate(RINGS)]
    Path(__file__).with_name("listings.json").write_text(json.dumps({"result": out}, indent=1), encoding="utf-8")
    print(f"wrote {len(out)} listings")


if __name__ == "__main__":
    main()


INV = {"Weapon 1": "Weapon", "Weapon 1 Swap": "Weapon2", "Helmet": "Helm", "Body Armour": "BodyArmour",
       "Gloves": "Gloves", "Boots": "Boots", "Amulet": "Amulet", "Ring 1": "Ring", "Ring 2": "Ring2", "Belt": "Belt"}


def make_account():
    """Mock get-characters / get-items built from build9.xml's gear (so stats stay consistent)."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scorer"))
    import scorer
    xml = Path(__file__).with_name("build9.xml").read_text(encoding="utf-8")
    p = scorer.Profile(xml)
    items = []
    for slot, inv in INV.items():
        it = p.slots.get(slot)
        if not it:
            continue
        lines = [l for l in (scorer.normalise_line(x) for x in it.mod_lines) if l] if it.mod_lines else []
        items.append({"inventoryId": inv, "name": it.name if it.name != it.base else "", "typeLine": it.base,
                      "baseType": it.base, "rarity": it.rarity, "frameType": 3 if it.rarity == "Unique" else 2,
                      "explicitMods": lines,
                      "properties": [{"name": n, "values": [[str(int(it.props[k])), 0]]}
                                     for k, n in (("armour", "Armour"), ("evasion", "Evasion Rating"),
                                                  ("es", "Energy Shield")) if it.props.get(k)]})
    chars = [{"name": "GemlingGrenadier", "level": 85, "class": "Gemling Legionnaire", "league": "Conquerors of Wraeclast",
              "current": True},
             {"name": "SparkyBoi", "level": 41, "class": "Stormweaver", "league": "Conquerors of Wraeclast"}]
    acct = {"characters": chars, "items": {"character": {"name": "GemlingGrenadier", "level": 85,
                                                           "class": "Gemling Legionnaire"}, "items": items}}
    Path(__file__).with_name("account.json").write_text(json.dumps(acct, indent=1), encoding="utf-8")


def make_ninja():
    core = {"primary": "divine", "rates": {"exalted": 150, "chaos": 12},
            "items": [{"id": "divine", "name": "Divine Orb"}, {"id": "exalted", "name": "Exalted Orb"},
                      {"id": "chaos", "name": "Chaos Orb"}]}

    def ex(rows):
        return {"core": core, "lines": [{"id": i, "primaryValue": v, "volumePrimaryValue": vol} for i, _, v, vol in rows],
                "items": [{"id": i, "name": n} for i, n, _, _ in rows]}
    data = {
        "leagues": [{"id": "Conquerors of Wraeclast", "name": "Conquerors of Wraeclast"},
                    {"id": "Standard", "name": "Standard"}],
        "core": core,
        "exchange": {
            "Currency": ex([("annul", "Orb of Annulment", 0.08, 900), ("alch", "Orb of Alchemy", 0.004, 3000),
                            ("regal", "Regal Orb", 0.006, 2500), ("vaal", "Vaal Orb", 0.01, 1500),
                            ("mirror", "Mirror of Kalandra", 610, 3)]),
            "Runes": ex([("glacial", "Greater Glacial Rune", 0.05, 200), ("storm", "Greater Storm Rune", 0.06, 180),
                         ("desert", "Greater Desert Rune", 0.04, 210)]),
            "SoulCores": ex([("atmohua", "Soul Core of Atmohua", 0.3, 40)]),
        },
        "uniques": {
            "UniqueAccessories": {"core": core, "lines": [
                {"name": "Headhunter", "baseType": "Heavy Belt", "primaryValue": 312, "listingCount": 41},
                {"name": "Defiance of Destiny", "baseType": "Jade Amulet", "primaryValue": 4.2, "listingCount": 63},
                {"name": "Astramentis", "baseType": "Jade Amulet", "primaryValue": 9.5, "listingCount": 22},
                {"name": "Revered Resin", "baseType": "Jade Amulet", "primaryValue": 0.02, "listingCount": 150},
                {"name": "Kalandra's Touch", "baseType": "Ring", "primaryValue": 1.8, "listingCount": 30}]},
            "UniqueArmours": {"core": core, "lines": [
                {"name": "Morior Invictus", "baseType": "Lamellar Mail", "primaryValue": 2.6, "listingCount": 12}]},
        },
    }
    Path(__file__).with_name("ninja.json").write_text(json.dumps(data, indent=1), encoding="utf-8")


if __name__ == "__main__":
    make_account()
    make_ninja()
