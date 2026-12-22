# PoE2 item scorer (`scorer.py`)

Rates Path of Exile 2 (1.0) items **0–10 against your own Path of Building build**, explains the maths
step by step, checks hard constraints (resistance caps, attributes, spirit), compares you with
**builds like yours**, and drafts trade2 search queries per slot. Pure Python 3 standard library
(tested on 3.13; should work on 3.9+). Works on Windows: use `py scorer.py ...` or `python scorer.py ...`.

```
scorer/
  scorer.py            the tool (CONFIG weights dict at the top — tune it)
  bases.json           base type → item category (generated from Exiled-Exchange-2 data)
  refs/                stored reference builds (*.xml + optional *.meta.json) and similar_<date>.json caches
  tests/               unit tests, sample items (samples/), fixtures (your build9.xml, mock poe.ninja JSON)
```

## 1. How it finds similar builds

`python scorer.py similar --pob <code|file|url>`

1. **Detects your archetype** from the PoB export: class/ascendancy, main damage skills (groups with
   supports, ranked by support count), their supports, weapon categories, uniques. Printed as e.g.
   `Detected: Mercenary / Gemling Legionnaire L85 — Incendiary Shot + Oil Grenade (+Explosive Grenade); fire ignite; weapons: Engraved Crossbow [Crossbow] / swap: Redemption [Crossbow]`.
2. **Collects candidate builds** from:
   * `refs/*.xml`. These are saved reference builds, seeded with three Gemling ignite builds: Redviles' Mobalytics
     "Ignite Grenade Gemling" (L94), a YouTuber's L92 Redemption/Infernal build, and a L97 poe.ninja "dream" build.
     Add more with `python scorer.py refs add <code|file|url> [--name x]`.
   * `--from FILE`: one build per line, written as `name | page-url | PoB code`, a bare code, a pobb.in link, or a file
     path. It also accepts **JSON saved from a poe.ninja character page** (fields `account`, `name`, `level`, `league`,
     `pathOfBuildingExport`). See `tests/fixtures/ninja_character_mock.json`.
   * `--ref SRC` (repeatable): same, one at a time.
3. **Scores similarity**. It is a weighted sum: ascendancy 0.25, main skills (Jaccard) 0.35, supports 0.15, weapon
   types 0.15, uniques 0.10. It drops builds below `--min-level` (default 90) and keeps the `--top` (default 15) closest.
4. **Aggregates per slot**. For each slot you get unique usage ("Headhunter 1/3") and the rare mod pattern, which is the median
   life, total elemental res, number of res types, chaos res, armour, attributes, spirit and projectile levels across the rares. It also gives stat medians
   across the similar builds (life, armour, chaos res, ES, spirit, Str/Dex/Int, max hit, EHP).
5. **Caches** the result in `refs/similar_<date>.json`. `score` and `rank` automatically load the newest cache and
   print, under each candidate, what similar builds wear in that slot, with 2–3 named example builds and their links
   (`--no-similar` turns it off).

### What about crawling poe.ninja automatically?

I researched this. I **did not build an automatic poe.ninja crawler**, on purpose:

* poe.ninja's API page says only the economy endpoints are supported, and that the builds/character endpoints are
  *"undocumented, unsupported, and not available for third-party use"*. It adds that serving that data to third parties would bypass players' privacy settings
  ([poe.ninja/docs/api](https://poe.ninja/docs/api)).
* The internal endpoints that third-party code uses (`/poe2/api/data/index-state`,
  `/poe2/api/builds/{version}/character?account=&name=&overview=`, character JSON with `items`, `skills`,
  `pathOfBuildingExport`, `defensiveStats`) are documented only by reverse-engineering projects such as
  [HivemindOverlord/poe2-mcp](https://glama.ai/mcp/servers/@HivemindOverlord/poe2-mcp/blob/20a542602c458050a11aaf36584363dc53470d40/src/api/poe_ninja_api.py).
  I could not verify them: the sandbox can't reach poe.ninja, and the builds page returns only a JS shell.
* GGG's official API doesn't let you read other players' gear without OAuth scopes you can't get for that purpose.

**Supported workflow (about 5 minutes):** open <https://poe.ninja/poe2/builds> in your browser and filter
Class = Gemling Legionnaire, Skills = Incendiary Shot / Oil Grenade. For 10–20 characters, open the page and click
**Copy PoB code**. Paste one line per character into `similar.txt`:

```
SomeAccount/CharName | https://poe.ninja/poe2/builds/<league>/character/SomeAccount/CharName | eNrtfWuT2ziS...
```

then run `python scorer.py similar --pob my_build.txt --from similar.txt`. pobb.in links also work as lines (the
tool tries `https://pobb.in/<id>/raw`) when your PC can reach pobb.in. URL fetching is polite: it waits at least 1 s between
requests, retries with backoff, and sends a descriptive User-Agent. If a URL fails, it tells you to paste the code instead. `--offline` never touches the network.

## 2. Commands

```bash
cd tradefinder/scorer
# your build: raw PoB code, a file containing the code (any surrounding text is fine), PoB XML, or a pobb.in URL
python scorer.py profile --pob ../../pob/build9.xml [--weights]
python scorer.py similar --pob "eNrtfW..." [--from similar.txt] [--offline]
python scorer.py rank    --pob build9.xml tests/samples/candidates.txt tests/samples/trade_fetch.json --rate divine=100
python scorer.py score   --pob build9.xml my_ring.txt --slot "Ring 2" --price "8 ex"
python scorer.py needs   --pob build9.xml [--slot Belt] [--out queries/]
python scorer.py refs add "eN...code..." --name some-build ; python scorer.py refs list ; python scorer.py refs rm some-build
python -m unittest discover -s tests -v
```

Common options: `--ref SRC` (adds and stores a reference build), `--no-bench`, `--no-stored-refs`,
`--rate divine=NNN` (currency → exalted), `--spirit-bonus N` (spirit PoB doesn't count), `--no-bonded`
(ignore `Bonded:` rune lines), `--brief` (table only), `--json`.

### Candidate input formats
* **In-game copy** (Ctrl+C or Ctrl+Alt+C). Put several items in one file. Each new item starts at an `Item Class:` / `Rarity:`
  line; the in-item `--------` separators are fine. A `Note: ~price 8 exalted` line is used as the price.
* **trade2 fetch JSON** (`api/trade2/fetch/...` response, a list of results, or one result). Mods come from
  `implicitMods/explicitMods/runeMods/enchantMods/craftedMods/fracturedMods/desecratedMods`. The `[Tag|Text]` markup is
  stripped. The price comes from `listing.price {amount, currency}`.
* **PoB raw item text** (the `{range:..}`, `{enchant}{rune}`, `(7-13)` and `Bonded:` syntax is handled).

## 3. How the score works

1. Each item's mods are parsed with a regex → stat table (`MOD_RULES`). Lines that don't match are listed as "not scored".
2. Both the candidate and your current item in that slot are converted to **effective** values:
   * flat life × (1 + your %inc life);
   * item armour+evasion × (1 + your %inc). Evasion counts as armour (`evasion_counts_as_armour`), because the build converts it;
   * Str also adds 2 base life per point (`str_life_per_point`).
3. **Per-stat points** = weight × delta. Weights live in `CONFIG["weights"]` and are then adjusted from the build:
   * mechanics the build doesn't use (crit here) are multiplied by `irrelevant_factor` 0.2;
   * pain points are boosted: life < 3500 → life ×1.3; chaos < 40 → chaos ×1.5; phys max hit < 5000 → armour ×1.3 and stun ×1.4.
4. **Resistances** are judged on *uncapped* totals (`FireResist + FireResistOverCap`):
   * dropping below the cap is a **hard fail**;
   * losing overcap costs only a little (0.8/pt, inside a 15% buffer).
5. **Hard constraints** (fail → score capped at 3, −0.25 per extra fail):
   * elemental res under the cap;
   * an attribute shortfall grows (you're already short: Str 99/103, Dex 78/80, Int 101/103);
   * spirit drops below reserved;
   * you can't meet the item's own Str/Dex/Int or level requirement.
6. **Benchmark** bonus, from refs similar to you:
   * closing the gap to the ref median (life, armour, chaos, attributes, spirit) earns `gap_points`, with
     `gap_floor` so that a tiny gap can't pay out the whole bonus;
   * matching the ref "slot profile" earns `slot_profile_points`.
7. `score = 5 + 5·tanh(total_points / 250)`. **5.0 = sidegrade**, ≥5.75 upgrade, ≥7 clear upgrade, <4.25 downgrade.
   Each stat's line shows its points and its share of the score change, and those shares add up exactly to `score − 5`.
8. **Price efficiency**: points per exalted and (score − 5) per exalted. Rates are placeholders, so set yours with `--rate`.

### Weapon sets (v0.4.4)

PoB exports each skill group's `set1`/`set2`/`set3` flags, the weapon-set-only passives (`<WeaponSet1/2 nodes>`)
and its numbers for ONE set: the set the main skill uses (`Profile.computed_weapon_set`). A weapon candidate is
scored against the weapon **in that set** (`Weapon 1 Swap` is weapon set 2): a cannon goes to the set holding your
Redemption, a crossbow to the crossbow set (`resolve_weapon_slot`). For a set other than the computed one, the
character's res/attributes/Spirit/life are re-based for that set (`set_view`: swap that set's weapons and set-only
passives for the other's), and damage weights come only from skills usable with the set (`derive_weights(p, ws)`).
Grenade mods (`grenade_proj`, `grenade_twice`, `grenade_cdr`, `grenade_duration`, `grenade_cd_uses`,
`grenade_levels`) use the 1.0 wording from Exiled-Exchange-2's stat data; Oil Grenade's oil converts physical to
fire, so physical weapon weights on its set are raised. `simulate_plan` reports a `weapon_sets` sheet for any
other set a plan touches. For exact DPS/EHP PoeGoat runs Path of Building itself (`app/tradefinder_app/pob_engine.py`).

### Character sheet

`character_sheet(src, section)` returns everything in a PoB export: items in every slot (both weapon sets, flasks,
charms, jewels; runes; mods grouped implicit/rune/enchant/explicit/corrupted with rolled values; base,
requirements and weapon base stats from `pob_bases.json`), skills per weapon set, passives by name
(`tree_nodes.json`: ascendancy, keystones, notables, weapon-set passives with totals, jewel sockets), every
PlayerStat and the config. `character_sheet_text()` / `character_sheet_compact()` render it for Ask Claude.
Both JSON files are generated from Path of Building's data by `scripts/gen_tree_nodes.lua` / `gen_pob_bases.lua`.

## 4. Worked examples (actual output against build9.xml)

These come from `python scorer.py score --pob tests/fixtures/build9.xml tests/samples/candidates.txt`.

### A. Clear upgrade: Doom Loop (Amethyst Ring)
```
Ring 1 candidate 'Doom Loop (Amethyst Ring)' — 8 exalted (≈8 ex)
  - Replaces Rune Whorl (Topaz Ring): +136 life, +7% fire res, +32% cold res, +29% lightning res, +25 evasion, +17 mana, +17 % mana regen
  - Candidate: +131 life, +29% cold res, +34% lightning res, +27% chaos res, +13 avg added fire to attacks
  - Chaos res +27 → 19% → 46%  → +141.6 pts → +2.53
  - avg added fire to attacks +13  → +20.8 pts → +0.37
  - Ref ring profile match 67% → 100% (ref medians: chaos_res 10, ele_res 48, life 99)  → +13.3 pts → +0.24
  - Life -5 on item (≈-6 effective with 28% inc) → 2,656 → 2,650  → -9.2 pts → -0.16
  - Armour/evasion ≈-37 effective → 3,857 → 3,820  → -5.8 pts → -0.10
  - Fire res -7 → uncapped 83% → 76%, i.e. 75% (+1 over)  → -5.6 pts → -0.10
  - Lightning res +5 → uncapped 75% → 80%, i.e. 75% (+5 over)  → +4.0 pts → +0.07
  - % mana regen -17  → -3.4 pts → -0.06
  - Cold res -3 → uncapped 80% → 77%, i.e. 75% (+2 over)  → -2.4 pts → -0.04
  - mana -17  → -1.7 pts → -0.03
  - Benchmark ChaosResist: you 19 vs ref median 20 — this closes 100% of the gap  → +1.5 pts → +0.03
  - Benchmark Life: you 2,656 vs ref median 2,974 — this widens 2% of the gap  → -1.2 pts → -0.02
  - Benchmark Armour: you 3,857 vs ref median 11,077 — this widens 1% of the gap  → -0.2 pts → -0.00
  - note: also checked Ring 2: 6.6
  = total +151.8 pts → 5 + 5·tanh(151.8/250) = 7.7
  Verdict 7.7/10 — clear upgrade: +27 chaos res, +13 avg added fire to attacks, keeps res capped, -5 life, -37 armour, -7 fire overcap, +5% lightning res
  Price efficiency: 19.0 pts/ex, 0.339 score-above-sidegrade/ex
  Similar builds (3): 1/6 use Kalandra's Touch; rare rings (5/6) median: 99 life, 48 total ele res, 3× ele res, 10 chaos res
      e.g. YouTuber L92 Redemption/Infernal swap build L92: rare Amethyst Ring: +99 life, +16% fire res, +16% cold res, +16% lightning res, +10% chaos res; Redviles 'Ignite Grenade Gemling' (Mobalytics, L94) L94: rare Amethyst Ring: +99 life, +16% fire res, +16% cold res, +16% lightning res, +10% chaos res <https://mobalytics.gg/poe-2/builds/redviles-ignite-grenade-gemling>; poe.ninja L97 'dream' build (HH/Kalandra/Morior) L97: rare Gold Ring: +136 life, +39% fire res, +19% cold res, +19% lightning res, +20% chaos res ...
```
How to read it: life is about flat and two resistances are kept capped, but chaos res goes 19% → 46%. At 6 pts per %
(base 4 × pain-point 1.5) that's +141.6 pts. Total +151.8 → 5 + 5·tanh(151.8/250) = **7.7**.

### B. Looks great, breaks the caps: Viper Coil (Amethyst Ring)
```
Ring 2 candidate 'Viper Coil (Amethyst Ring)' — 12 exalted (≈12 ex)
  - Replaces Cataclysm Grasp (Lazuli Ring): +123 life, +22% cold res, +21% lightning res, +19% chaos res, +316 accuracy, +35 mana
  - Candidate: +158 life, +38% fire res, +39% chaos res, +24 Str
  - Lightning res -21 → uncapped 75% → 54%, i.e. 54% — under the 75% cap ✗ HARD FAIL  → -168.0 pts → -3.35
  - Cold res -22 → uncapped 80% → 58%, i.e. 58% — under the 75% cap ✗ HARD FAIL  → -140.0 pts → -2.79
  - Str +24 → 99 → 123 (gems/gear need 103) incl. ≈+61 life from Str  → +131.9 pts → +2.63
  - Chaos res +20 → 19% → 39%  → +120.0 pts → +2.39
  - Life +35 on item (≈+45 effective with 28% inc) → 2,656 → 2,701  → +64.1 pts → +1.28
  - Benchmark Life: you 2,656 vs ref median 2,974 — this closes 33% of the gap  → +20.0 pts → +0.40
  - accuracy -316  → -15.8 pts → -0.32
  - Benchmark Str: you 99 vs ref median 135 — this closes 67% of the gap  → +10.0 pts → +0.20
  - Fire res +38 → uncapped 83% → 121%, i.e. 75% (+46 over)  → +5.6 pts → +0.11
  - mana -35  → -3.5 pts → -0.07
  - Benchmark ChaosResist: you 19 vs ref median 20 — this closes 100% of the gap  → +1.5 pts → +0.03
  - Ref ring profile match 97% → 93% (ref medians: chaos_res 10, ele_res 48, life 99)  → -1.4 pts → -0.03
  - note: also checked Ring 1: 2.8
  = total +24.4 pts → 5 + 5·tanh(24.4/250) = 5.5
  Verdict 2.8/10 ✗ HARD FAIL (capped at 3): cold res would be 58% (< 75% cap by 17); lightning res would be 54% (< 75% cap by 21) (on paper, ignoring the lost res, it would rate 9.3). Fix: need +17% more cold res elsewhere (e.g. a Greater Glacial Rune (cold res) in a gear socket, or pick a ring with 17+ cold res); need +21% more lightning res elsewhere (e.g. a Greater Storm Rune (lightning res) in a gear socket, or pick a ring with 21+ lightning res)
  Price efficiency: n/a (fails constraints)
  Similar builds (3): 1/6 use Kalandra's Touch; rare rings (5/6) median: 99 life, 48 total ele res, 3× ele res, 10 chaos res
      e.g. YouTuber L92 Redemption/Infernal swap build L92: rare Amethyst Ring: +99 life, +16% fire res, +16% cold res, +16% lightning res, +10% chaos res; Redviles 'Ignite Grenade Gemling' (Mobalytics, L94) L94: rare Amethyst Ring: +99 life, +16% fire res, +16% cold res, +16% lightning res, +10% chaos res <https://mobalytics.gg/poe-2/builds/redviles-ignite-grenade-gemling>; poe.ninja L97 'dream' build (HH/Kalandra/Morior) L97: rare Gold Ring: +136 life, +39% fire res, +19% cold res, +19% lightning res, +20% chaos res ...
```
On paper it rates 9.3 (+158 life, +39 chaos, +24 Str). But it takes away the 22% cold and 21% lightning that
Cataclysm Grasp provides and your overcap can't absorb that, so it's a **hard fail (2.8)**, with the shortfall and a fix spelled out.

### C. Sidegrade: Brood Cord (Rawhide Belt)
```
Belt candidate 'Brood Cord (Rawhide Belt)' — 3 exalted (≈3 ex)
  - Replaces Invasion Locket (Rawhide Belt): +123 life, +20% fire res, +31% lightning res, +1 charm slots, +34 % flask life
  - Candidate: +126 life, +22% fire res, +32% lightning res, +2 charm slots, +31 % flask life, +8 % rarity
  - charm slots +1  → +12.0 pts → +0.24
  - Life +3 on item (≈+4 effective with 28% inc) → 2,656 → 2,660  → +5.5 pts → +0.11
  - Fire res +2 → uncapped 83% → 85%, i.e. 75% (+10 over)  → +1.6 pts → +0.03
  - % rarity +8  → +1.6 pts → +0.03
  - % flask life -3  → -1.2 pts → -0.02
  - Lightning res +1 → uncapped 75% → 76%, i.e. 75% (+1 over)  → +0.8 pts → +0.02
  - Benchmark Life: you 2,656 vs ref median 2,974 — this closes 1% of the gap  → +0.7 pts → +0.01
  = total +21.0 pts → 5 + 5·tanh(21.0/250) = 5.4
  Verdict 5.4/10 — sidegrade: +3 life, +2% fire res, keeps res capped, +1% lightning res
  Price efficiency: 7.0 pts/ex, 0.140 score-above-sidegrade/ex
  Similar builds (3): 1/3 use Headhunter; rare belts (2/3) median: 102 life, 43 total ele res, 1× ele res, 32 attributes
      e.g. YouTuber L92 Redemption/Infernal swap build L92: rare Rawhide Belt: +102 life, +43% fire res, +32 Str, +35 % flask life; Redviles 'Ignite Grenade Gemling' (Mobalytics, L94) L94: rare Rawhide Belt: +102 life, +43% fire res, +32 Str, +35 % flask life <https://mobalytics.gg/poe-2/builds/redviles-ignite-grenade-gemling>; poe.ninja L97 'dream' build (HH/Kalandra/Morior) L97: Headhunter (Heavy Belt)
```

### Ranking all samples (`rank`, including two trade2 JSON listings)
```
Detected: Mercenary / Gemling Legionnaire L85 — Incendiary Shot + Oil Grenade (+Explosive Grenade); fire ignite; weapons: Engraved Crossbow [Crossbow] / swap: Redemption [Crossbow]

#  score  slot    item                          price       pts/ex  why
----------------------------------------------------------------------------------------
1  8.6    Belt    Corpse Cord (Heavy Belt)      1 divine    2.3     +19 chaos res, +268 armour, keeps res capped, +18 life, +64 stun thr
2  7.7    Ring 1  Doom Loop (Amethyst Ring)     8 exalted   19.0    +27 chaos res, +13 avg added fire to attacks, keeps res capped, -5 life, -37 armour
3  5.4    Belt    Brood Cord (Rawhide Belt)     3 exalted   7.0     +3 life, +2% fire res, keeps res capped, +1% lightning res
4  3.4    Ring 2  Tempest Band (Sapphire Ring)  2 divine    -0.4    -8 chaos res, -26 life, keeps res capped, +21 Dex, -316 accuracy
5  2.8    Ring 2  Viper Coil (Amethyst Ring)    12 exalted  -       FAIL: cold res would be 58% (< 75% cap by 17); lightning res would be 54% (< 75% cap by 21
```

## 5. `needs` (what to buy per slot) — actual output, queries omitted
```
Detected: Mercenary / Gemling Legionnaire L85 — Incendiary Shot + Oil Grenade (+Explosive Grenade); fire ignite; weapons: Engraved Crossbow [Crossbow] / swap: Redemption [Crossbow]

Weapon 1: (now: Gloom Core (Engraved Crossbow))
    - +4 projectile skill levels (keep)
    - added fire ≥ 148 avg, physical/ele-with-attacks %, ignite magnitude
    - ref builds' rares here: added_fire ~135, ignite_mag ~24, phys_pct ~180, proj_levels ~4
    - ref uniques here: Redemption (youtuber-l92-redemption)
Helmet: (now: Blood Visage (Cryptic Helm))
    - fire res 18+ to keep the cap (current item gives 26, overcap 8)
    - cold res 25+ to keep the cap (current item gives 30, overcap 5)
    - lightning res 18+ to keep the cap (current item gives 18, overcap 0)
    - life 213+ (ref median for this slot; yours 102)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - armour+evasion 359+ on the item (current), armour-applies-to-ele is a bonus
    - ref builds' rares here: defence ~428, ele_res ~80, life ~213
    - ref uniques here: Alpha's Howl (poeninja-l97-dream)
Body Armour: (now: Armageddon Coat (Dastard Armour))
    - fire res 19+ to keep the cap (current item gives 27, overcap 8)
    - lightning res 18+ to keep the cap (current item gives 18, overcap 0)
    - life 170+ (match current; ref median 115)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - spirit 54+ (reserved 182 vs available 54 in PoB)
    - armour+evasion 948+ on the item (current), armour-applies-to-ele is a bonus
    - stun threshold 302+ helps vs stuns
    - NOTE: current body has 35% reduced attribute requirements; losing it raises gem requirements
    - ref builds' rares here: defence ~1779, ele_res ~43, life ~115, spirit ~48
    - ref uniques here: Morior Invictus (poeninja-l97-dream)
Gloves: (now: Woe Grasp (Blacksteel Gauntlets))
    - fire res 32+ to keep the cap (current item gives 40, overcap 8)
    - cold res 33+ to keep the cap (current item gives 38, overcap 5)
    - lightning res 18+ to keep the cap (current item gives 18, overcap 0)
    - life 131+ (match current; ref median 128)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - armour+evasion 356+ on the item (current), armour-applies-to-ele is a bonus
    - ref builds' rares here: defence ~215, ele_res ~80, ignite_mag ~44, life ~128
Boots: (now: Decree of Flight (Ancient Leggings))
    - cold res 13+ to keep the cap (current item gives 18, overcap 5)
    - life 134+ (ref median for this slot; yours 20)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - movement speed 30%+
    - armour+evasion 401+ on the item (current), armour-applies-to-ele is a bonus
    - ref builds' rares here: chaos_res ~16, defence ~580, ele_res ~57, life ~134, move_speed ~45
    - ref uniques here: Decree of Flight (redviles-ignite-grenade-mobalytics), Decree of Flight (youtuber-l92-redemption)
Amulet: (now: Spirit Idol (Jade Amulet))
    - fire res 15+ to keep the cap (current item gives 23, overcap 8)
    - life 136+ (match current; ref median 70)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - Dex 14+ (current item provides it; you're 2 short of gem reqs)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - +2 projectile skill levels (keep)
    - ref builds' rares here: attributes ~42, life ~70, proj_levels ~2
    - ref uniques here: Defiance of Destiny (poeninja-l97-dream)
Ring 1: (now: Rune Whorl (Topaz Ring))
    - cold res 27+ to keep the cap (current item gives 32, overcap 5)
    - lightning res 29+ to keep the cap (current item gives 29, overcap 0)
    - life 136+ (match current; ref median 99)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - ref builds' rares here: chaos_res ~10, ele_res ~48, life ~99
    - ref uniques here: Kalandra's Touch (poeninja-l97-dream)
Ring 2: (now: Cataclysm Grasp (Lazuli Ring))
    - cold res 17+ to keep the cap (current item gives 22, overcap 5)
    - lightning res 21+ to keep the cap (current item gives 21, overcap 0)
    - life 123+ (match current; ref median 99)
    - chaos res 19+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - ref builds' rares here: chaos_res ~10, ele_res ~48, life ~99
    - ref uniques here: Kalandra's Touch (poeninja-l97-dream)
Belt: (now: Invasion Locket (Rawhide Belt))
    - fire res 12+ to keep the cap (current item gives 20, overcap 8)
    - lightning res 31+ to keep the cap (current item gives 31, overcap 0)
    - life 123+ (match current; ref median 102)
    - chaos res 10+ (you're at 19%; every slot that can roll it helps)
    - bonus: attributes (short by Str 4, Dex 2, Int 2)
    - ref builds' rares here: attributes ~32, ele_res ~43, life ~102
    - ref uniques here: Headhunter (poeninja-l97-dream)

NOTE: res needs assume only that one slot changes (overcap is shared between slots).

BENCHMARK (reference builds similar to yours)
  ref poeninja-l97-dream: Mercenary / Gemling Legionnaire L97 — Incendiary Shot + Oil Grenade (+Rapid Shot); fire ignite; weapons: Siege Crossbow [Crossbow]  [similarity 0.63, used]
  ref redviles-ignite-grenade-mobalytics: Mercenary / Gemling Legionnaire L94 — Incendiary Shot + Grenade (+Oil Grenade); fire ignite; weapons: Infernal Crossbow [Crossbow] / swap: Infernal Crossbow [Crossbow]  [similarity 0.73, used]
  ref youtuber-l92-redemption: Mercenary / Gemling Legionnaire L92 — Grenade + Incendiary Shot (+Oil Grenade); fire ignite; weapons: Redemption [Crossbow] / swap: Infernal Crossbow [Crossbow]  [similarity 0.78, used]
  stat                          you  ref median         ref range   gap
  Life                        2,656       2,974       2,797–3,600   +318  ← behind
  Armour                      3,857      11,077      7,251–11,401   +7,220  ← behind
  ChaosResist                    19          20             20–56   +1
  Str                            99         135           126–140   +36  ← behind
  Dex                            78          93             93–99   +15  ← behind
  Int                           101         120           120–159   +19  ← behind
  Spirit                         54         148           148–230   +94  ← behind
  PhysicalMaximumHitTaken     3,149       4,000       3,847–6,668   +851  ← behind
  TotalEHP                    6,702       9,754      9,565–16,984   +3,052  ← behind
  EnergyShield                  150         171           159–431   +21  ← behind
  ref main skills: Incendiary Shot (3/3), Oil Grenade (3/3), Grenade (2/3), Rapid Shot (1/3)
  ref key uniques: Alpha's Howl (poeninja-l97-dream); Decree of Flight (redviles-ignite-grenade-mobalytics); Decree of Flight (youtuber-l92-redemption); Defiance of Destiny (poeninja-l97-dream); Headhunter (poeninja-l97-dream); Kalandra's Touch (poeninja-l97-dream); Morior Invictus (poeninja-l97-dream); Redemption (youtuber-l92-redemption)
```
With queries, each slot also prints a draft trade2 query. Ring 2 example:
```
# Ring 2
{"query":{"status":{"option":"online"},"stats":[{"type":"and","filters":[{"id":"pseudo.pseudo_total_cold_resistance","text":"+#% total to Cold Resistance","value":{"min":17}},{"id":"pseudo.pseudo_total_lightning_resistance","text":"+#% total to Lightning Resistance","value":{"min":21}},{"id":"pseudo.pseudo_total_life","text":"+# total maximum Life","value":{"min":117}}]},{"type":"count","value":{"min":1},"filters":[{"id":"pseudo.pseudo_total_chaos_resistance","text":"+#% total to Chaos Resistance","value":{"min":19}},{"id":"pseudo.pseudo_total_strength","text":"+# total to Strength","value":{"min":10}},{"id":"pseudo.pseudo_total_dexterity","text":"+# total to Dexterity","value":{"min":10}},{"id":"pseudo.pseudo_total_intelligence","text":"+# total to Intelligence","value":{"min":10}},{"id":"explicit.stat_1573130764","text":"Adds # to # Fire damage to Attacks","value":{"min":1}}]}],"filters":{"type_filters":{"filters":{"category":{"option":"accessory.ring"}}},"req_filters":{"filters":{"lvl":{"max":85}}}}},"sort":{"price":"asc"}}
```
Stat ids were verified against Exiled-Exchange-2's `renderer/public/data/en/stats.ndjson` (commit a025aeb,
2026-12-17), e.g. `pseudo.pseudo_total_life`, `pseudo.pseudo_total_{fire,cold,lightning,chaos}_resistance`,
`explicit.stat_3981240776` (+# to Spirit) and `explicit.stat_1202301673` (+# to Level of all Projectile Skills).
The one unverified id is marked `TODO:` (armour applies to elemental damage; it isn't emitted in the current queries).
POST to `https://www.pathofexile.com/api/trade2/search/poe2/<league>`, or paste the JSON into the trade site's
import box if your tool supports that.

## 6. Research: what top builds of this archetype prioritise (Dec 2026, PoE2 1.0)

* **conquestcapped (updated 16 Dec 2026)**:
  * gear: crossbow with phys %, added phys/fire, +projectile levels and attack speed; amulet with life, +projectile levels,
    spirit, res and attributes; rings and gloves with added phys/fire to attacks, % fire, life and res; helmet/body/boots with life, armour,
    armour-applies-to-elemental and res, plus movement speed on boots; belt with life, armour, res and Str;
  * jewels: ignite magnitude, ailment magnitude, faster ailments;
  * cap res, then chaos;
  * Redemption is listed as weapon set II and Defiance of Destiny as a mid-budget option. Cold/lightning damage doesn't help ignite.
  * [Incendiary Shot Gemling guide](https://conquestcapped.com/guides/path-of-exile-2/incendiary-shot-gemling-build/)
* **Mobalytics, Redviles "Ignite Grenade Gemling"** (1.0, budget tiers 5→1000+ div; same as `refs/redviles-...xml`):
  * gear: Redemption, Stellar Amulet (spirit), 2× Amethyst Ring;
  * spirit is a recurring concern (~160 total);
  * [page](https://mobalytics.gg/poe-2/builds/redviles-ignite-grenade-gemling)
* **Mobalytics, "1.0 Incendiary Gemling" starter** (josiahyeet): fire/phys-only crossbow, +projectile amulet, flat
  fire/phys on rings and gloves. [page](https://mobalytics.gg/poe-2/profile/josiahyeet/builds/1-0-incendiary-gemling-cheapest-and-strongest-starter-ever)
* **poe.ninja builds**: the page is JS-rendered and its builds API isn't for third-party use (see §1), so I pulled no live
  ladder stats. Use the browser workflow in §1.
* **Local refs** (medians of the 3 builds):
  * stats: life 2,974, armour 11,077, chaos 20%, Str/Dex/Int 135/93/120, spirit 148;
  * rings: 99 life, 16% all-res (≈48 total), ~10 chaos;
  * uniques: Decree of Flight 2/3, plus Headhunter, Kalandra's Touch, Morior Invictus, Defiance of Destiny and Alpha's Howl in the dream build.

## 7. Known limitations
* **No full PoB recalculation here.** (The app's `pob_engine.py` runs PoB itself for exact numbers.) Deltas are linear approximations. Things like % increased life, global
  armour %, conversion and more multipliers are estimated from PoB's `Spec:*Inc` stats, and **weapon DPS isn't simulated**: the weapon's
  base damage and APS are ignored, so it's judged on its mods only.
* **Spirit:** PoB reports 54 spirit vs 182 reserved for this build, probably missing quest spirit. Any spirit loss is treated as a
  hard fail. Use `--spirit-bonus N` once you know your in-game number.
* **Attribute requirements:** these come from PoB's `ReqStr/Dex/Int`. Losing "% reduced Attribute Requirements" (your body
  armour has 35%) is modelled approximately.
* **Overcap is shared.** `needs` assumes only one slot changes. If you buy two items, re-score the second against an updated PoB.
* **Bonded rune mods** are counted by default. Use `--no-bonded` if yours aren't active.
* **Unique special mods** (Headhunter, Kalandra's, Decree of Flight's guard and the like) aren't valued. They show as "not scored".
* **Currency rates** in CONFIG are placeholders.
* **Benchmarks** are only as good as the refs. Chaos median is 20% because 2 of the 3 refs run low chaos. Add more refs via `similar --from`.
* **Ring slot:** a ring is tested against both ring slots and the better one is reported (the other is noted).
* **Item categories** come from `bases.json` (EE2 data, Dec 2026). New bases fall back to keyword guesses or `--slot`.
* **poe.ninja:** no automatic discovery (see §1). The mock JSON fixture shape is unverified.
