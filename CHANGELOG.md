# Changelog

Each release's section below becomes its GitHub Release notes. A release needs a section here
before it can be published (see RELEASING.md).

## v0.7.0

**New**
- **PoeGoat in the Claude app is back.** Turn it on in **Settings → Use PoeGoat in the Claude app**, then restart the Claude app. Claude there can search the trade site through your signed-in PoeGoat window and see the actual listings, and use price checks, your character, Path of Building and the passive tree. It's off until you add it, and PoeGoat needs to be open.
- **Daggers and traps** can be searched, in Trade Finder and by Claude.
- **Melee stats:** melee skill levels, added physical and lightning damage to attacks, mana leech, and added lightning and cold damage on weapons.
- **Gear for another character.** Claude can search for a character that isn't the one loaded in PoeGoat, such as a new one you're levelling. It can limit results to a required level and a minimum physical DPS, and nothing is scored against your main.

**Fixed**
- Updating PoeGoat no longer gets stuck on `poegoat-mcp.exe` when the Claude app is using it. Restart the Claude app after an update to reconnect it.

**Good to know**
- PoeGoat doesn't score daggers and traps against your build yet. Results are sorted by price, or by the stat weights you or Claude choose.

## v0.6.2

**Fixed**
- **Claude answers what you asked instead of going shopping.** It now searches trade only when you ask to buy, find or upgrade an item, or agree to its offer to look. Passive tree, skill and mechanics questions are answered with the tree, gems and gear you already have.
- **Respec answers failed for builds exported by newer Path of Building versions.** Campaign quest rewards are now part of the export, and PoeGoat took them for disconnected passives and refused every respec.
- **Spirit was 100 too high for those builds.** The export already includes the quest Spirit, and PoeGoat added it again.
- **Attribute passives in a respec had no effect** in the Path of Building numbers. They do now.

**New**
- **Attribute fixer.** Ask "my dex is too low for this skill" and Claude works out the cheapest fix on your tree: which attribute passives to switch, or which nearby ones to add, checked in Path of Building on both weapon sets.

## v0.6.1

**Fixed**
- **Claude plan setup notices by itself.** After you install or sign in to Claude Code, PoeGoat picks it up within a few seconds and opens the chat. Before, it kept showing the old step until you clicked Check again.
- If you click Check again and it still isn't ready, PoeGoat now says why.

## v0.6.0

**New**
- **Ask Claude on your own Claude plan.** PoeGoat's chat can now use the paid Claude plan you already have instead of an API key. It does this through Claude Code, Anthropic's own program: install it, sign in to it once, and choose **Settings → Ask Claude → My Claude plan**. PoeGoat walks you through it and never sees your Claude login. Usage counts towards your plan's limits.
- On your plan, Claude can also **search the web and read pages** (patch notes, guides, mechanics), and long chats are summarised automatically instead of running out of room.
- PoeGoat's own tools all work as before: your character, Path of Building, trade search, price checks and the passive tree. Claude Code gets only those and web access: no files, no commands.
- The API key still works, and you can switch between the two in the middle of a chat.

**Removed**
- The Claude desktop app connector from v0.5.0. If you had added it, PoeGoat takes its entry out of the Claude app's settings by itself.

## v0.5.0

**New**
- **Use PoeGoat in the Claude app.** The Claude desktop app, signed in with your Claude account, can now use PoeGoat's tools: your character and gear on both weapon sets, Path of Building damage and EHP for any item or respec, price checks, trade search through your signed-in session, the passive tree, build diffs and respec suggestions. You get the full Claude app (web search, long chats, files, projects, memory) and it runs on your Claude plan instead of an API key.
  - Set it up in **Settings → Use PoeGoat in the Claude app → Add to the Claude app**, then restart the Claude app (right-click its tray icon → Quit, then open it). Ask it something like "Using PoeGoat, what should I upgrade next?"
  - PoeGoat needs to be open. If it isn't, it's started the first time Claude uses one of its tools.
  - It only reads and calculates: nothing buys, travels to hideouts or touches the game, and Claude asks before using a PoeGoat tool the first time.
  - How it works: PoeGoat now ships a small `poegoat-mcp.exe`. The Claude app starts it, and it passes requests to PoeGoat on this PC only (127.0.0.1, with a secret key that changes every time PoeGoat starts).
- Ask Claude inside PoeGoat stays as it is (API key) for quick questions.

## v0.4.11

**Fixed**
- **Ask Claude stuck on "Answer cut off" after you paste a PoB code.** A pasted code (about 15,000 characters) was sent to Claude as text. Claude then tried to copy the whole code into a tool call, ran out of room part-way through, and every answer after that came back empty. Pasted codes now stay in PoeGoat as a short id (like `paste:e7c00d95`) with a one-line summary, and Claude reads the build through its tools. Chats already stuck this way work again as soon as you send the next message.
- If an answer ever runs out of room before writing anything, PoeGoat now asks for a written answer straight away instead of showing an empty "cut off" message.
- Answers have twice the room (16,000 tokens) before they're cut off.
- A pasted PoB code shows in the chat as a small "📋 PoB code" chip instead of a wall of text.

## v0.4.10

**Fixed**
- **No more scrollbars while Claude answers.** The Ask Claude page was sized a few pixels too tall, so the whole window grew horizontal and vertical scrollbars while an answer streamed in. The chat now fills the window exactly and only the conversation scrolls. Spinners and long unbroken text can't widen it any more.
- **Scroll up while Claude is answering.** The chat used to pull you back to the bottom every time new text arrived. Now it only follows the answer while you're at the bottom: scroll up to read earlier messages and it stays where you are, with a **Jump to latest** button to get back. Sending a question or opening a chat still takes you to the bottom.
- Shorter placeholder in the question box, so it no longer shows its own scrollbar in a small window.

## v0.4.9

**New**
- **Screenshots in Ask Claude.** Paste a screenshot straight into the question box with **Ctrl+V** (Win+Shift+S works well for grabbing an item tooltip), drop an image onto the chat, or use the 🖼 button. Up to 5 per question, with a thumbnail you can remove before sending. You can send a screenshot without typing anything. Claude reads the item's name and mods from the image, says what it read, then checks it with Path of Building, the price checker or a trade search as usual.
- Screenshots show in the chat (click one to enlarge, Esc to close) and are kept in saved chats. Big screenshots are shrunk before sending so questions stay quick and cheap.

## v0.4.8

**Fixed**
- **Missing reference medians.** Key stats showed no reference median for Mana, Combined DPS and fire / cold / lightning res, because only the stats the scorer uses were compared. Every row now shows the median of your reference builds (with its bar and colour).

## v0.4.7

**Fixed**
- **Key stats colours.** Every value in Character → Key stats showed green, even when it was behind the reference builds. Now plain text means fine, orange means clearly behind the reference median (more than 10%), green means ahead of it, and red still means a real problem (uncapped resistance, unmet attribute requirement, Spirit over-reserved).
- **Where the numbers come from.** The note under Key stats now says the numbers come from the PoB code you last pasted into PoeGoat, not from the build file saved in Path of Building, so a gear change you haven't synced (or haven't saved in PoB) no longer looks like a wrong number.

## v0.4.6

**New**
- **Passive tree.** Character → **Passive tree** shows your notables and keystones by area of the tree, small passives summed up ("Armour ×7"), ascendancy, jewel sockets with their jewels, weapon-set passives and points used / available. Ask Claude sees all of it too.
- **Compare.** Character → **Compare** puts your build next to a reference build, a saved snapshot or a pasted PoB code: passive clusters only one of you has (with their points), gear per slot with the mods that differ, skills and supports added / removed / changed, and every Path of Building stat with the difference.
- **How am I progressing?** Every sync now keeps the build, so you can tick any two snapshots and compare them.
- **What should I copy?** PoeGoat adds each of the other build's clusters to your tree in Path of Building, refunds your least useful passives one by one, and shows the best respecs with the real before → after: EHP, armour, max hit and the DPS of each skill with its own weapon set. Every suggestion keeps your tree connected and within your points.
- **Ask Claude plans respecs.** It can read your tree, find the path to a notable ("Heavy Armour: 3 points"), compare builds, and checks every respec in Path of Building before recommending it, with the points it costs. Refunds cost gold in game; PoeGoat shows the points.
- **Saved chats.** Ask Claude keeps your conversations: a list on the left with **New chat**, rename, delete and **Delete all**. Your API key is never saved in them. Turn it off in Settings → Ask Claude → **Save chats**.
- **🎤 Voice typing.** The mic next to Send starts Windows voice typing (Win+H) in the chat box. The first time, Windows may ask you to turn it on.

**Fixes**
- The character sheet counted your class's start node as a small passive.

## v0.4.5

**New**
- **Best for my build.** Ask Claude and the Trade Finder now search for the best items for your build within your budget (like Path of Building's "Find better item"), not the cheapest listings. The trade site ranks listings by the stats that matter for that slot: for a ring your life, chaos res and the attributes you're short of; for a weapon the damage stats of the skills on that weapon set (for your swap cannon: physical damage, grenade mods and projectile levels for Oil Grenade). Resistances you need to stay capped and your budget remain hard limits.
- Weapon weights come from Path of Building: PoeGoat adds one typical roll of each stat to your current weapon and measures the DPS change, so stats that don't help your skills (attack speed for cooldown grenades, crit on Redemption) aren't searched for.
- **Sort: Best for my build / Cheapest first** in the Trade Finder's search bar. Filling from your build picks Best. An **Optimising for: …** line above the results shows what the search ranked by and where the weights came from; open it to change a weight and search again.
- Ask Claude scores the top 20 listings of a best search (weapons also get Path of Building's DPS change), tells you what it optimised for, and checks its top weapon picks in Path of Building before recommending one. Ask for "the cheapest" to get a price-sorted search.

**Fixes**
- Ask Claude no longer fails with "Invalid `signature` in `thinking` block" after you sync your build (or switch model) in the middle of a chat.
- Ask Claude kept recommending weak weapons: it only ever saw the 10 cheapest listings that barely met the minimums. Its searches are now best-first.
- Ask Claude's progress lines say what it's doing ('Read your character', 'Checked Path of Building') instead of tool names, and the update notice no longer covers Save settings.
- Ask Claude can now search for a specific unique, like **Redemption**, and compare rolls (for example "Redemption with 355%+ increased Physical Damage under 60 ex"). It used to say its search couldn't filter uniques.
- Ask Claude's searches can set a maximum as well as a minimum for a stat, and search by exact base type (such as Trarthan Cannon).
- New weapon stats for searches: % increased Physical Damage and Adds Physical Damage on the weapon itself, which matter for Oil Grenade (it turns physical damage into fire).
- Tables in Ask Claude's answers now show as proper tables instead of lines of `| … |` text.

## v0.4.4

**New**
- **Ask Claude knows your whole character.** It sees every item you have equipped, including your second weapon set (swap), flasks, charms, jewels and runes, with the full mod text, plus every skill and its supports, which weapon set each skill is used with, your ascendancy, keystones and notables, weapon-set passives, every stat Path of Building exports and your PoB config.
- **Exact DPS and EHP from Path of Building.** PoeGoat now includes Path of Building's own calculation engine. Ask Claude about a weapon or an upgrade and it puts the item on your character in PoB and quotes the real before → after numbers: DPS of the skills that use that weapon, effective HP, max hit, life, resistances and attributes. It no longer guesses DPS. Plans you check with Claude get PoB numbers too.
- **Weapon set 2 everywhere.** A weapon is now compared with the weapon in the same weapon set (a cannon with the Redemption on your swap, not with the crossbow on your first set), for the skills you use with that set (your grenades, say), on your character as it is with that set active. Slot needs, scores and the plan simulator all handle the swap set.
- Grenade weapon mods are understood: extra grenade projectiles, the chance for grenades to activate a second time, grenade cooldown recovery, uses and duration. Oil Grenade's physical-to-fire conversion makes physical weapon damage count for ignite.

**Fixes**
- Cannon listings were scored against the crossbow in weapon set 1 and marked down for the crossbow mods they don't have (such as "% increased Elemental Damage with Attacks"). They're now scored against the weapon in the same weapon set.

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
