# PoE2 Trade Finder: Design Report

*Researched 2026-12-20. Path of Exile 2 1.0, league "Conquerors of Wraeclast" (launched 11 Dec 2026).*

**Status legend:** ✅ **Verified**: read in current open-source code or official docs. 🟡 **Likely**: several sources agree but it has not been tested against the live site. ❓ **Unverified**: a guess, or the sources disagree. Test it before relying on it.

> **Testing caveat.** This research sandbox **cannot reach pathofexile.com** (its network allowlist rejects the host). So none of the endpoints below were called live. Everything comes from source code (Exiled-Exchange-2, Sidekick, Path of Building PoE2) and from documentation. The first job of Phase 1 is a 10-minute manual check in the user's own browser (see §7).

---

## 0. TL;DR

1. **A prefilled trade link is all the user needs, and it can be built offline.** Two URL formats are used in current code:
   - `https://www.pathofexile.com/trade2/search/poe2/<League>?q=<url-encoded JSON {query, sort}>`. Exiled-Exchange-2 uses this. ✅ (in code)
   - `https://www.pathofexile.com/trade2/search/poe2/<League>/<base64url(gzip(JSON of the query object))>`. Path of Building PoE2 uses this. ✅ (in code)

   The user clicks the link in their own logged-in browser and lands on a fully filtered search. "Travel to Hideout" then works as usual.
2. **The search and fetch APIs are internal and undocumented, they sit behind Cloudflare, and calling them from code is getting harder.**
   - PoB2 makes no API calls unless the user is logged in through OAuth. Otherwise it only builds a link.
   - Sidekick added "log in to the trade API" on 2026-11-01. It solves Cloudflare challenges in an embedded WebView2 window.
   - A local app on a home (residential) IP can still work. It must handle login and Cloudflare, and it must stay polite on rate limits.
3. **A Claude artifact cannot call pathofexile.com.** Its sandbox blocks `fetch` to other hosts. It *can* show a form that generates links, because plain `<a href>` links open normally.
4. **Buying must stay a human click.** No documented API exists for buyout. GGG's terms require actions to be "invoked manually by the user", so this design never automates "Travel to Hideout".
5. **Recommendation:**
   - **Phase 1 (now):** Claude builds the query and link in chat from the PoB code plus a plain-English request. Optionally, the user pastes listings back and Claude rates them.
   - **Phase 2:** a small local Windows app (Python plus a local web UI) that runs search and fetch at a polite rate from the user's IP, scores results by recomputing the build in headless PoB, and shows a ranked list with "Open on trade site" buttons.
   - **Phase 3+:** this grows into the account companion described in §9.

---

## 1. The trade2 API: shape of the requests

### 1.1 Endpoints

| Purpose | Method and URL | Status | Source |
|---|---|---|---|
| Search | `POST https://www.pathofexile.com/api/trade2/search/poe2/{league}`. The body is JSON `{query, sort}`. Returns `{id, result:[hashes], total, inexact?}` | ✅ | PoB2 `TradeQueryRequests.lua` `PerformSearch` (the test asserts `https://www.pathofexile.com/api/trade2/search/poe2/Standard`); poe2-agent `trade.rs` [docs.rs](https://docs.rs/crate/poe2-agent/0.5.0/source/src/trade.rs) |
| Search, alternative path | `POST /api/trade2/search/{league}` with no realm segment | ✅ in code (EE2 and Sidekick both use it) | EE2 `pathofexile-trade.ts` L1310; Sidekick `ItemTradeService.cs` L50 |
| Fetch | `GET /api/trade2/fetch/{h1,h2,…,h10}?query={searchId}`. **At most 10 hashes per call.** | ✅ | EE2 L1354; PoB2 `FetchResults` (`max_block_size = 10`) |
| Leagues | `GET /api/trade2/data/leagues` | ✅ | EE2 `Leagues.ts` |
| Stat ids | `GET /api/trade2/data/stats` | ✅ | EE2 `TradeData.ts`; PoB2 `TradeQueryGenerator.lua` L417 |
| Base items | `GET /api/trade2/data/items` | ✅ | EE2 `TradeData.ts` |
| Static data (currency ids and icons) | `GET /api/trade2/data/static` | ✅ | PoB2 `TradeQuery.lua` L136 |
| Filter definitions (e.g. `status_filters`) | Probably `GET /api/trade2/data/filters` | 🟡 | Sidekick reads `GetApiFilter("status_filters","status")` but I did not find the exact URL |
| Bulk / currency exchange | `POST /api/trade2/exchange/{league}` | ✅ | EE2 `pathofexile-bulk.ts` L79 |

A search returns up to about 100 hashes 🟡 (per a [r/pathofexiledev thread](https://axebps-redlib.hf.space/r/pathofexiledev/comments/1hwr2ma/is_poe2_trade_api_avalaible)). Fetch them in blocks of 10.

### 1.2 Request JSON: ground truth from Exiled-Exchange-2

These come from the `TradeRequest` and `TradeStatFilterGroup` interfaces in [`renderer/src/web/price-check/trade/pathofexile-trade.ts`](https://github.com/Kvan7/Exiled-Exchange-2/blob/master/renderer/src/web/price-check/trade/pathofexile-trade.ts), at commit `a025aeb` (17 Dec 2026).

```ts
interface TradeRequest {
  query: {
    status: { option: "available" | "securable" | "online" | "any" };
    name?: string | { discriminator: string; option: string };
    type?: string | { discriminator: string; option: string };   // base type, e.g. "Sapphire Ring"
    stats: TradeStatFilterGroup[];
    filters: {
      type_filters?:  { filters: { rarity?: {option?: "nonunique"|"uniquefoil"|...}; category?: {option?: string}; ilvl?: {min,max}; quality?: {min,max} } };
      equipment_filters?: { filters: { aps, ar, block, crit, dps, edps, es, ev, pdps, rune_sockets, spirit, reload_time } };
      req_filters?:   { filters: { dex, int, lvl, str } };
      misc_filters?:  { filters: { corrupted?: {option:"true"|"false"}; identified; mirrored; sanctified; fractured_item; ... } };
      trade_filters?: { filters: { collapse?: {option}; indexed?: {option:"1day"|...}; price?: {min?, max?, option?: string} } };
    };
  };
  sort: { price: "asc" };
}
interface TradeStatFilterGroup {
  type: "and" | "if" | "count" | "not";        // plus "weight" / "weight2" (see below)
  value?: { min?: number; max?: number };       // used by count / weight groups
  filters: Array<{ id: string; value?: { min?: number; max?: number; option?: number|string }; disabled?: boolean }>;
  disabled?: boolean;
}
```

**`query.status.option`** ✅. EE2's UI labels them as follows (`OnlineFilterCore.vue`):

- `"securable"` = **Instant** (buyout from a Merchant tab). This is what we want. EE2 and Sidekick both default to it.
- `"available"` = "Instant or Online"
- `"online"` = online sellers only (in-person trades)
- `"any"` = includes offline sellers
- `"onlineleague"` exists in PoB2's list too.

Background on instant buyout: Merchant-tab trades do not involve messaging. The buyer travels to the seller's hideout and buys from the NPC Ange, paying a gold fee. Sources: [forum thread 3851477](https://de.pathofexile.com/forum/view-thread/3851477) and the [Async Trade FAQ](https://www.pathofexile.com/forum/view-thread/3828185).

**Price filter** ✅ `query.filters.trade_filters.filters.price = { max: 50, option: <currency> }`:

- **Omit `option`** to mean "Exalted Orb Equivalent". PoB2's `currencyTable` has `{ name = "Exalted Orb Equivalent", id = nil }`.
- Specific currencies: `"exalted"`, `"chaos"`, `"divine"`, `"aug"`, `"transmute"`, `"regal"`, `"vaal"`, `"annul"`, `"alch"`, `"mirror"` (PoB2 `TradeQueryGenerator.lua` ~L814).
- `"exalted_divine"` = "Ex/Div Orbs" (EE2 `OnlineFilterCore.vue`).
- PoB2 writes `price = { option = maxPriceType, max = maxPrice }`.

**Sort** ✅:

- `{"price":"asc"}` is the normal sort.
- For a weighted-sum search, PoB2 sorts by the group's sum: `{"statgroup.0":"desc"}`, with the weight group placed first.

**Stat-group types** ✅:

- `and`, `if`, `count` (with `value.min/max`), and `not` (EE2).
- Weighted sum:
  - PoB2 uses `"type":"weight"` with `value:{min}` and per-filter `value:{weight:<number>}`.
  - Sidekick's `StatType` enum maps "WeightedSum" to `"weight2"` (= "Weighted Sum v2" in the site's UI).
  - V1 behaves like an IF group (min/max are enforced first). V2 only requires that at least one of the stats exists. See [Novynn on forum 3665545](https://www.pathofexile.com/forum/view-thread/3665545).

**Query complexity limit** ✅:

- PoB2: "the trade site has a maximum complexity of 200 for each query". It budgets about 4 points per stat filter, about 54 for a weight group, and about 3 per extra filter.
- Sidekick handles the error message `"Query is too complex."`.
- Our query builder should estimate complexity and drop the lowest-weight stats first.

**Category ids** ✅ (EE2 `CATEGORY_TO_TRADE_ID`): `accessory.ring`, `accessory.amulet`, `accessory.belt`, `armour.chest|boots|gloves|helmet|focus|buckler|quiver`, `weapon.bow|crossbow|spear|sceptre|staff|warstaff|wand|onemace|twomace|talisman|flail|…`, `jewel`, `flask`, `flask.charm`, `map.waystone`, `map.tablet`, `gem.activegem|supportgem|metagem`.

### 1.3 Fetch response (what we score)

Source: EE2 `FetchResult`. Each result has:

- `item`, which contains:
  - `name`, `typeLine`, `baseType`, `rarity`, `ilvl`, `corrupted`, `properties`, `requirements`, `sockets`
  - `implicitMods`, `explicitMods`, `runeMods`, `desecratedMods`, `fracturedMods`, `enchantMods`, `pseudoMods`
  - `extended` (`dps`, `pdps`, `edps`, `ar`, `ev`, `es`, plus `mods`/`hashes` with tiers and magnitudes)
- `listing`: `{indexed, price:{amount, currency, type:"~price"}, account:{name, lastCharacterName, online}, fee?}`

PoB2 also reads `listing.whisper` and the "Sum: N" line from `pseudoMods` (the weighted-sum value).

### 1.4 Where stat ids come from

- **Authoritative:** `GET /api/trade2/data/stats`. It returns `{result:[{id:"explicit"|"implicit"|"pseudo"|"rune"|"desecrated"|..., entries:[{id, text, type, option?}]}]}`.
- **Offline copies, refreshed by maintainers:**
  - EE2 `renderer/public/data/en/stats.ndjson`. Each line maps a `ref` text to `trade.ids` per mod type.
  - PoB2 `src/Data/TradeSiteStats.lua`. This is a dump of `api/trade2/data/stats`.
  - Our tool should bundle one of these and refresh it from the API when it can.

Ids **verified** in EE2 `stats.ndjson` (commit a025aeb, 17 Dec 2026):

| Stat | Explicit id | Pseudo id |
|---|---|---|
| +# to maximum Life | `explicit.stat_3299347043` | `pseudo.pseudo_total_life` |
| +#% to Fire Resistance | `explicit.stat_3372524247` | `pseudo.pseudo_total_fire_resistance` |
| +#% to Cold Resistance | `explicit.stat_4220027924` | `pseudo.pseudo_total_cold_resistance` |
| +#% to Lightning Resistance | `explicit.stat_1671376347` | `pseudo.pseudo_total_lightning_resistance` |
| +#% to Chaos Resistance | `explicit.stat_2923486259` | `pseudo.pseudo_total_chaos_resistance` |
| +#% to all Elemental Resistances | `explicit.stat_2901986750` | `pseudo.pseudo_total_all_elemental_resistances` |
| (sum of all ele res) | | `pseudo.pseudo_total_elemental_resistance` |
| (sum of all res) | | `pseudo.pseudo_total_resistance` |
| +# to maximum Mana | `explicit.stat_1050105434` | `pseudo.pseudo_total_mana` |
| +# to Strength / Dexterity / Intelligence | `explicit.stat_4080418644` / `_3261801346` / `_328541901` | `pseudo.pseudo_total_strength` / `_dexterity` / `_intelligence` |
| #% increased Cast Speed | `explicit.stat_2891184298` | |

Other pseudo ids available: `pseudo_total_energy_shield`, `pseudo_total_all_attributes`, `pseudo_count_elemental_resistances`, `pseudo_number_of_empty_prefix_mods` / `_suffix_mods`, `pseudo_increased_movement_speed`.

⚠️ **Some mods have a different id per item class** ✅ (EE2 `stats.ndjson` "resolve" entries, commit a025aeb; re-checked 2026-12-21 after real searches returned 0):

| Mod | Weapons / armour pieces / body armour | Everything else |
|---|---|---|
| Adds # to # Fire Damage | weapons roll the **local** `explicit.stat_709508406` | `…Fire damage to Attacks` = `explicit.stat_1573130764` (rings, gloves, quivers) |
| +# to Spirit | body armour: **local** `explicit.stat_2704225257` | `explicit.stat_3981240776` |
| +# to Armour | armour pieces: **local** `explicit.stat_3484657501` | `explicit.stat_809229260` (belts, …) |
| +# to Level of all Projectile Skills | `explicit.stat_1202301673` on every class | same |

`trade/stats.py` (`StatDef.by_category`, `resolve_stat`) picks the right one; `tests/test_query.py` checks it per slot.

⚠️ **Pseudo caveat.** PoB2 deliberately disables pseudo stats in its generator: "pseudo stats are disabled for PoE2 due to the trade site counting augment mods in them" (`TradeQueryGenerator.lua`). For rings this rarely matters. For socketable gear (weapons, armour), a res total may include rune or soul-core mods that the buyer could swap out. Either use explicit ids, or show the source of each mod when scoring.

---

## 2. Prefilled search links

**Format A, `?q=` JSON** ✅ (in code). EE2 builds trade links like this:

```ts
// CheckedItem.vue L358 / TradeListing.vue L202
`https://${getTradeEndpoint()}/trade2/search/poe2/${league}?q=${JSON.stringify(createTradeRequest(...))}`
```

The payload is the **whole body**, `{query, sort}`. EE2 doesn't even url-encode it. A browser tolerates that, but we should encode it. EE2 opens the link in the user's external browser (`window.open(link)`, in `TradeLinks.vue`). The bulk exchange uses `/trade2/exchange/poe2/{league}?q=…` the same way.

**Format B, encoded path segment** ✅ (in code). PoB2 builds:

```lua
-- TradeQuery.lua L1137 (when not logged in it ONLY builds this link, no API call)
url = buildUrl(hostName .. "trade2/search", realm, league) .. "/" .. tradeHelpers.B64GzipEncode(dkjson.encode(query))
-- TradeHelpers.lua: B64GzipEncode = base64( Deflate(str, true /*gzip*/) ) with + → -  and / → _
```

This format was added in PoB2 commit `2450f2fc` "Add trader Gzip link support (#2502)" on 2026-09-30. Login-gated searching came earlier, in `6589172e` "Trader tool: OAuth support…" (#1801, 2026-05-25). The payload is **only the `query` object**, with no `sort`. PoB2 comments that "the query that can be included in the url only contains the filters". PoB2's `SearchWithURL` decodes such links back into JSON, which is handy for round-tripping links the user pastes.

**Which format to use.** Format A is human-readable and easy for Claude to write in chat. Format B is shorter and better for queries with many weighted stats; it needs gzip, so it needs a script. Format B also supports a weighted sort; Format A carries `sort` too. ❓ I have not confirmed live that either format still renders correctly on today's site. Both appear in code updated this week, which is strong evidence that they do.

**League segment.** Use the trade league id as it appears in the trade URL. It is probably `Conquerors%20of%20Wraeclast` (realm `poe2`). ❓ Confirm the exact id from the address bar or from `/api/trade2/data/leagues`; it might carry a suffix. Launch-league details: [poe2db](https://poe2db.tw/Conquerors_of_Wraeclast_league).

---

## 3. Auth, limits, Cloudflare, terms

### 3.1 Login

- **Opening a link:** the user's own browser session handles it. Travel to Hideout requires the user to be logged in on the site. 🟡 This is a UI fact, not checked against docs.
- **API calls from code:**
  - **PoB2 (current):** the search button is disabled unless `main.api.authToken` is set ("You must log in to use the search feature"). It authenticates through **official OAuth with PKCE** (`client_id=pob`), using scopes `account:profile account:leagues account:characters account:trade`. It sends `Authorization: Bearer <token>` on trade calls. It maps the API error *"Logging in will increase this limit"* to a re-login prompt. ✅ (`PoEAPI.lua`, `TradeQuery.lua`, `TradeQueryRequests.lua`)
  - **`account:trade` is not in GGG's public scope list** ([authorization docs](https://fr.pathofexile.com/developer/docs/authorization)). It appears to be granted to partner clients such as PoB. So **we cannot get it**, because GGG is "currently unable to process new applications" ([developer docs](https://fr.pathofexile.com/developer/docs)).
  - **Sidekick (19 Dec 2026):** login is optional. It opens the trade site in a WebView2 window, lets the user log in, then stores the site cookies, including a JWT cookie named `POETOKEN`. It deliberately **skips `POESESSID`**. Commit `bd11591` "Added ability to authenticate with the trade API", 2026-11-01. ✅
  - **EE2:** sends no explicit auth. It routes requests through Electron `net.request` with `useSessionCookies: true` and Electron's Chrome User-Agent. So if the user has logged in or passed Cloudflare in EE2's built-in browser, those cookies go along. ✅ (`main/src/proxy.ts`)
  - **Older guidance:** "Use POESESSID for better rate limiting" ([poedb API:Trade](https://poedb.tw/API%3ATrade)). GGG staff (2018, PoE1) said a session id switches limits from per-IP to per-account ([forum 2079853](https://pathofexile.com/forum/view-thread/2079853/filter-account-type/staff)). One user report shows a 403 "code 6 Forbidden" when calling trade2 from a script ([r/pathofexiledev](https://axebps-redlib.hf.space/r/pathofexiledev/comments/1hwr2ma/is_poe2_trade_api_avalaible)).
- **Conclusion** 🟡:
  - Anonymous search and fetch from a residential IP probably still works at low limits; EE2 and Sidekick are used by thousands this way.
  - Logged-in cookies (from an embedded-browser login) are the robust path.
  - Never ask the user to paste `POESESSID` into chat or a hosted page. It is a full account session.

### 3.2 Rate limits ✅ (mechanism) / ❓ (current numbers)

The server sends:

- `X-Rate-Limit-Policy`
- `X-Rate-Limit-Rules` (e.g. `Ip,Account`)
- `X-Rate-Limit-{Rule}` = `hits:period:timeout,...`
- `X-Rate-Limit-{Rule}-State`
- `Retry-After` on 429

Sources: [developer docs](https://fr.pathofexile.com/developer/docs) and Novynn ([forum 2079853](https://pathofexile.com/forum/view-thread/2079853/filter-account-type/staff)).

How current tools handle it:

- **EE2** starts with a conservative 1 request per 5 s for each of search and fetch, then adapts to the header values (`common.ts adjustRateLimits`).
- **poe2-agent** tracks policies `trade-search-request-limit` and `trade-fetch-request-limit`, and defaults to 60 s on a 429.
- **PoB2** backs off exponentially (`2^attempts`, capped at 60 s, with `Retry-After` as the floor).

The 2018 figure of "20 requests per 5 s, 60 s timeout" is PoE1 and outdated. **Design rule:** always parse the headers, never exceed what they allow, and stop for good on repeated 429s. "Exceeding these limits frequently will result in your application access being revoked."

### 3.3 User-Agent

- **Official API:** `User-Agent: OAuth {clientId}/{version} (contact: {contact})` ([developer docs](https://fr.pathofexile.com/developer/docs)). poe2-agent uses `OAuth poe2-agent/0.4.0 (contact: github.com/…)`.
- **Trade site behind Cloudflare:** EE2 and Sidekick send a browser UA, and Sidekick reuses the exact UA of the WebView that passed the challenge, because `cf_clearance` is tied to the UA.
- **Our approach:** an honest identifiable UA if anonymous calls work. Otherwise reuse the WebView's UA plus cookies, as Sidekick does, and add an `X-Powered-By: tradefinder` header (Sidekick sends `X-Powered-By: Sidekick`).

### 3.4 Cloudflare ✅

- **EE2 docs** ([failed-load-leagues.md](https://github.com/Kvan7/Exiled-Exchange-2/blob/master/docs/failed-load-leagues.md)): "GGG uses Cloudflare's bot protection services to ensure fair access to the trade site, especially during league launch". The fix is to open the built-in browser and solve a CAPTCHA "every ~15 minutes", or change IP. EE2 also strips Cloudflare's `Partitioned` cookie attribute so `net.request` can reuse the clearance cookie (`proxy.ts`).
- **Sidekick:** on a 403 it opens a WebView2 window, waits for the challenge to complete, stores the cookies and UA, and retries (`TradeApiHandler.HandleForbidden`, `CloudflareService`).
- **Implications:**
  - Datacenter IPs (Claude's sandbox, cloud functions) are blocked or challenged.
  - The embedded browser block the user saw matches this.
  - A residential IP with a real browser engine for the challenge works.
  - **League launch week (now) is the worst time.**

### 3.5 Terms of use and buyout automation

From the [developer docs](https://fr.pathofexile.com/developer/docs):

- "It is against our Terms of Use (section 7i) to reverse-engineer endpoints outside of this documentation."
- "We can only support resources defined in our API Reference."
- "Macros must be invoked manually by the user."

GGG staff on the trade API: "not officially supported for third-party use and can be changed or restricted at any time … won't hesitate to deny access to parties that are misusing our online resources" (Novynn, quoted in [r/pathofexiledev 2018](https://axebps-redlib.hf.space/r/pathofexiledev/comments/7xw0cl/trade_api_cors_and_rate_limiting)).

So **trade2 search and fetch are a tolerated grey area**: widely used by EE2, Sidekick and PoB, but unsupported. Our posture:

- Prefer links (zero API use).
- For API mode, make low-volume searches only when the user asks, cache results, and never poll or run live searches.
- **Never automate Travel to Hideout or any buy action.** The fetch payload includes a listing token (`listing.whisper`, and presumably a hideout token), and the site calls an internal endpoint (`/api/trade2/whisper` was mentioned in the r/pathofexiledev snippet). We will not call it. The "Buy" button in our UI only opens the item's search page.

---

## 4. Delivery options

### a) Claude chat workflow (Phase 1)

How it works:

1. The user pastes a PoB code (or exported XML) and a request.
2. Claude decodes the PoB code: base64url, then zlib-inflate, then XML. Source: PoB2 `Common.lua`: `Inflate(common.base64.decode(code:gsub("-","+"):gsub("_","/")))`.
3. Claude reads the build's needs: resists vs cap, attribute shortfalls, life/ES base, key stats.
4. Claude maps the request to stat ids using the table in §1.4. A bundled `stats.ndjson` copy lets Claude look up any id.
5. Claude emits the query JSON and a Format A link. If a sandbox is available, it also emits a Format B link via `examples/make_links.py`.

Optional extras:

- **Rating listings.** The user copies listings from the trade site (Ctrl+C on an item gives item text; "Copy" on results) and pastes them back. Claude parses them and rates each out of 10 against the build (§6).

Pros and cons:

- ✅ Works today with no network access and no ToS exposure.
- ✅ Travel to Hideout happens in the user's real session.
- ❌ Claude cannot see live prices or listings, so it cannot know what is cheap. Thresholds are guesses until the user reports back.
- ❌ Pasting listings back is manual.
- ❌ Stat-id accuracy depends on the bundled data being current. Patch 1.0 is a week old; EE2's data was refreshed 17 Dec.

### b) Claude artifact (hosted page)

- ❌ **It cannot call the API.** The artifact sandbox's CSP says "fetch, XMLHttpRequest and WebSocket to other hosts are blocked". GGG made trade CORS permissive in 2018 (PoE1), but that doesn't help: the artifact blocks the request on its own side, and Cloudflare would challenge it anyway. ❓ Current CORS headers are unknown and irrelevant here.
- ✅ **It can be a link generator:** a form with slot, stats, mins and max price, which outputs a Format A link. Format B also works, because `CompressionStream('gzip')` is available in browsers. "Link to other sites with a plain `<a href>`, which the viewer opens outside the page."
- **Verdict:** a nice-to-have UI for Phase 1. It adds nothing that chat can't do, except convenience and saved presets via `localStorage`.

### c) Local Windows app (Phase 2)

Running on the user's PC with his residential IP:

1. Run the search.
2. Fetch the top N results (at most 10 per call) at a polite, header-driven rate.
3. Score each listing against the PoB build.
4. Show a ranked list. Each row has **"Open on trade site"**, a Format B link narrowed to that listing.

PoB2's trick for step 4 is to add `trade_filters.filters.account = {input: seller}` and pin the weighted-sum range, so the search lands on that exact item. The user then clicks Travel to Hideout there.

Feasibility:

- 🟡 **Cloudflare:** good from a residential IP. Embed WebView2 (Tauri uses it natively; with Python, `pywebview` uses it) to solve challenges and to let the user log in. Then reuse the cookies and UA for `httpx` calls, as Sidekick does.
- 🟡 **POESESSID:** not needed. Capture cookies from the WebView login instead (POETOKEN plus Cloudflare cookies). Never ask for a pasted session id.
- ✅ **Scoring with real numbers:** PoB2 runs headless (`src/HeadlessWrapper.lua`, LuaJIT). PoB's CI runs it, and it has `loadBuildFromXML`. So the app can swap a candidate item into the build and read the change in DPS, EHP and resists. This is the same approach as PoB's own "Find best" generator (§6).
- **Risks:**
  - The API is unsupported and could change or be restricted.
  - Launch-week Cloudflare is aggressive.
  - Keep request volume tiny: one search plus 1–3 fetches per user request.

### d) Other options

- **Browser extension (Chrome/Edge MV3).**
  - ✅ It runs inside the user's real logged-in session on pathofexile.com, so it has no Cloudflare or login problems.
  - ✅ A content script on `/trade2/search/*` could overlay a "build fit X/10" badge on each result, scoring the items the page has already fetched. This needs **zero extra API calls**; it only reads the DOM or intercepts the page's own fetch responses.
  - ✅ The user still clicks Travel to Hideout themselves.
  - ❌ PoB recomputation must run elsewhere: a native-messaging host or a local app on localhost. Alternatively, use a lighter heuristic score written in JS.
  - This is arguably the **most ToS-friendly scoring path**: it adds no traffic, just like userscripts such as [POE Trade Improvements](https://greasyfork.org/scripts/531836-poe-trade-improvements/code) or the [PoE2 Auto Filter Firefox add-on](https://addons.mozilla.org/firefox/addon/poe2-auto-filter-price-checker).
  - It is a strong Phase 2b candidate, or an alternative to the local app's fetch path.
- **Use PoB2 itself.** PoB2's Trade tab ("Find best") already generates weighted-sum queries from the build. It gives links when the user is logged out, and searches when logged in through its partner OAuth. Our tool should complement it with natural-language requests, cross-slot reasoning and progression advice, not duplicate it.
- **MCP server.** A local MCP server wrapping the Phase 2 engine would let Claude (desktop app) call `search_trade(...)` from chat on the user's PC and IP. This merges options a) and c).

---

## 5. Recommended architecture

```
Phase 1 (now, no network)                Phase 2 (local app on Windows, user's IP)
┌──────────────┐  PoB code + request     ┌───────────────────────────────────────────┐
│ Claude chat  │ ─────────────────────▶  │ tradefinder.exe (Python + local web UI)    │
│  • decode PoB│                         │  ├ query-builder (shared lib, same as Ph1) │
│  • build JSON│  link (Format A/B)      │  ├ trade client: WebView2 login/CF,       │
│  • make link │ ─────▶ user's browser   │  │   header-driven rate limiter, cache     │
│  • rate pasted│       (Travel to HO)   │  ├ scorer: heuristic + headless PoB2 (LuaJIT)│
│    listings  │                         │  ├ UI: ranked list, "Open on trade site"   │
└──────────────┘                         │  └ optional MCP endpoint for Claude        │
                                         └───────────────────────────────────────────┘
```

**Shared core**, a Python package `tradefinder_core`:

- `stats.py`: loads `stats.ndjson` or a `data/stats` dump, and maps text to ids.
- `query.py`: builds `TradeRequest` dicts, with a complexity estimator and weight groups.
- `links.py`: Format A and Format B builders (already in `examples/make_links.py`).
- `pob.py`: decodes PoB codes and extracts `PlayerStat`, items, config and requirements.
- `score.py`: the scoring model.

Phase 1 Claude can run the same code in its sandbox, so outputs stay identical across phases.

---

## 6. Rating listings out of 10

Two tiers:

1. **Heuristic (Phase 1, chat).** Derive a need vector from the PoB export:
   - resist gaps to 75% (and chaos)
   - attribute shortfalls (`Str` vs `ReqStr` and so on)
   - life/ES priority
   - DPS-relevant stats for the main skill

   Score = Σ (weight × min(value, gap) / gap), plus a bonus for open affixes. Hard fail if the item introduces a new resist or attribute hole relative to the item it replaces. Then scale by price relative to the cheapest listing that passes. Map the result to 0–10.

2. **PoB recompute (Phase 2).** Load the build XML in headless PoB2, swap in the candidate item, and recompute. Report ΔCombinedDPS, ΔTotalEHP, Δres and attribute or requirement breakage.

   PoB2's own generator does the same thing in reverse: it computes per-stat weights from stat diffs, then builds a `weight` group with `value.min = currentStatDiff × 0.5` (`TradeQueryGenerator.lua`). We can reuse those weights both to *generate* the search (weighted sum, sorted by `statgroup.0` desc) and to *rank* the fetched results.

---

## 7. Example query and links (ring)

The request was "ring with life, chaos res and lightning res under 50 exalted, instant buyout". The files are in `examples/`.

**Simple version** (`ring_simple.json`), priced in Exalted Orb *equivalent*, so `option` is omitted:

```json
{
  "query": {
    "status": { "option": "securable" },
    "stats": [
      { "type": "and", "filters": [
        { "id": "pseudo.pseudo_total_life", "value": { "min": 50 } },
        { "id": "pseudo.pseudo_total_chaos_resistance", "value": { "min": 15 } },
        { "id": "pseudo.pseudo_total_lightning_resistance", "value": { "min": 25 } }
      ] }
    ],
    "filters": {
      "type_filters": { "filters": {
        "category": { "option": "accessory.ring" },
        "rarity": { "option": "nonunique" }
      } },
      "trade_filters": { "filters": { "price": { "max": 50 } } }
    }
  },
  "sort": { "price": "asc" }
}
```

**Full version** (`ring_full.json`):

- life ≥ 50 and chaos res ≥ 10
- a **count group** requiring at least 2 of fire, cold and lightning res ≥ 20. A ring has only 3 suffixes, so demanding life + 3 elemental res + chaos on one ring would return almost nothing.
- not corrupted
- priced in actual Exalted Orbs (`option: "exalted"`)

```json
{
  "query": {
    "status": { "option": "securable" },
    "stats": [
      { "type": "and", "filters": [
        { "id": "pseudo.pseudo_total_life", "value": { "min": 50 } },
        { "id": "pseudo.pseudo_total_chaos_resistance", "value": { "min": 10 } }
      ] },
      { "type": "count", "value": { "min": 2 }, "filters": [
        { "id": "pseudo.pseudo_total_fire_resistance", "value": { "min": 20 } },
        { "id": "pseudo.pseudo_total_cold_resistance", "value": { "min": 20 } },
        { "id": "pseudo.pseudo_total_lightning_resistance", "value": { "min": 20 } }
      ] }
    ],
    "filters": {
      "type_filters": { "filters": { "category": { "option": "accessory.ring" }, "rarity": { "option": "nonunique" } } },
      "misc_filters": { "filters": { "corrupted": { "option": "false" } } },
      "trade_filters": { "filters": { "price": { "option": "exalted", "max": 50 } } }
    }
  },
  "sort": { "price": "asc" }
}
```

**Generated links for the simple version** (`python3 examples/make_links.py examples/ring_simple.json`):

- Format A:
  `https://www.pathofexile.com/trade2/search/poe2/Conquerors%20of%20Wraeclast?q=%7B%22query%22%3A%7B%22status%22%3A%7B%22option%22%3A%22securable%22%7D%2C%22stats%22%3A%5B%7B%22type%22%3A%22and%22%2C%22filters%22%3A%5B%7B%22id%22%3A%22pseudo.pseudo_total_life%22%2C%22value%22%3A%7B%22min%22%3A50%7D%7D%2C%7B%22id%22%3A%22pseudo.pseudo_total_chaos_resistance%22%2C%22value%22%3A%7B%22min%22%3A15%7D%7D%2C%7B%22id%22%3A%22pseudo.pseudo_total_lightning_resistance%22%2C%22value%22%3A%7B%22min%22%3A25%7D%7D%5D%7D%5D%2C%22filters%22%3A%7B%22type_filters%22%3A%7B%22filters%22%3A%7B%22category%22%3A%7B%22option%22%3A%22accessory.ring%22%7D%2C%22rarity%22%3A%7B%22option%22%3A%22nonunique%22%7D%7D%7D%2C%22trade_filters%22%3A%7B%22filters%22%3A%7B%22price%22%3A%7B%22max%22%3A50%7D%7D%7D%7D%7D%2C%22sort%22%3A%7B%22price%22%3A%22asc%22%7D%7D`
- Format B (gzip and base64url; the bytes vary with the gzip timestamp):
  `https://www.pathofexile.com/trade2/search/poe2/Conquerors%20of%20Wraeclast/H4sIAMi8J2sC_32Q0QrCMAxF_yXPQ1TwxV8RGbGLW6C2M01FGf13o33ZEPfUNjc9N7kTJEXNCY4TxFE5BjhCIpcFL56gNF_d5NME-hrJVAwdNHBlryRV4M7KY6LcxU09Wo2KvvV8Jet9oM_0cbix4Q_bUpqVT27AmFqhxGYd3C9gd1gHeO4HDRz6NcjeIOdyni1SF2xn79nVoVIf5bXICZ2jlKy6EXP7hCUorMumEEMOfDfrYmODCnb_TEZhVyfEZ82plPIGSnVs-KIBAAA=`

**What is verified and what is not:**

| Item | Status |
|---|---|
| `status.option: "securable"` = Instant buyout | ✅ EE2 UI label "Instant"; PoB2 comment "what the trade site API uses for instant buyout" |
| `accessory.ring`, `rarity: nonunique` | ✅ EE2 / PoB2 |
| `pseudo.pseudo_total_life / _fire_ / _cold_ / _lightning_ / _chaos_resistance` | ✅ EE2 stats.ndjson (17 Dec 2026) |
| `count` group with `value.min` | ✅ EE2 interface and usage |
| `misc_filters.corrupted.option: "false"` | ✅ EE2 interface; poedb example |
| price `max` with no `option` = Exalted Orb Equivalent | ✅ PoB2 currencyTable (`id = nil`) |
| price `option: "exalted"` | ✅ EE2 and PoB2 |
| `?q=` link format | ✅ EE2 code; ❓ not tested live this league |
| Base64-gzip path format, padding `=` tolerated | ✅ PoB2 code; ❓ padding and acceptance not tested live |
| League id `Conquerors of Wraeclast` | ❓ check the address bar or `/api/trade2/data/leagues` |
| Thresholds (50 life, 15/25 res) | Placeholder. Tune to the build's gaps. |

**First manual test (5–10 min, user's browser):**

1. Open the Format A link and confirm the filters render.
2. Open the Format B link and confirm the same.
3. Copy the league id from the URL.
4. On any result, confirm the Travel to Hideout button appears.
5. Optional: open DevTools → Network on a search, and record the `x-rate-limit-*` headers and whether the request carries a `POETOKEN` cookie.

---

## 8. Open questions and risks

- ❓ Current numeric rate limits for trade2 search and fetch, anonymous vs logged in.
- ❓ Whether anonymous API search from a residential IP works this league, or returns 401/403 "Logging in will increase this limit".
- ❓ Whether `weight` (V1) or `weight2` (V2) is the better default on trade2. A forum report says V2 behaved like V1 on the PoE2 site.
- ❓ The exact filters endpoint (`/api/trade2/data/filters`).
- ⚠️ GGG's position. The API is unsupported, and reverse-engineering is against ToS section 7i. Keep volume minimal, keep humans in the loop, and prefer links or the browser extension.
- ⚠️ Pseudo stats include augment (rune) mods on socketable items.

---

## 9. Long-term: PoE2 account companion

The goal is to keep the trade finder as Phase 1, with modules (Trade, Grades, Progress, Price check) sharing one core, one local database and one UI.

### 9.1 Account sync options

| Option | PoE2 support | Effort and feasibility | Notes |
|---|---|---|---|
| **Official OAuth API** | `GET /character/poe2` and `/character/poe2/<name>` return equipment, inventory, passives and PoE2-only `skills`/`quest_stats` (scope `account:characters`) ✅ [reference](https://fr.pathofexile.com/developer/docs/reference). **Account Stashes are "PoE1 only"** ✅. `account:profile` and `account:leagues` exist. Atlas passives (`account:league_accounts`) belong to the PoE1-only League Accounts section. | ❌ **Blocked for us right now:** "We are currently unable to process new applications" ([docs](https://fr.pathofexile.com/developer/docs)). If it reopens, a desktop app must be a **public client**: Authorization Code with PKCE, a local redirect such as `http://127.0.0.1:8080/callback`, 10 h access and 7-day refresh tokens, no `service:*` scopes, and an "authenticity unverifiable" warning shown to users ([authorization](https://fr.pathofexile.com/developer/docs/authorization)). | OAuth 2.1. UA format `OAuth {clientId}/{version} (contact: …)`. `account:trade` (used by PoB) is **not** a public scope. |
| **Borrow PoB2's import** | PoB2 imports PoE2 characters through its partner OAuth (`client_id=pob`, scopes `account:profile account:leagues account:characters account:trade`) ✅ `PoEAPI.lua` | ✅ **Best fallback.** The user clicks "Import from account" in PoB2 and our app reads the saved build XML from PoB2's builds folder (`Documents\Path of Building (PoE2)\Builds` 🟡 path to confirm), or the user pastes the code. | No credentials are handled by us. Snapshots come from PoB files, with the stats already computed. |
| **Public profile "character-window" endpoints** | ❓ These are PoE1 legacy endpoints. I found no evidence of PoE2 equivalents; PoB2 and poe.ninja use OAuth or ladder data. | ❌ Don't plan on them. | The ToS forbids undocumented endpoints anyway. |
| **Paste a PoB code** | ✅ | ✅ Trivial. Already in Phase 1. | Works everywhere, including chat. |
| **poe.ninja character pages** | poe.ninja indexes ladder or public PoE2 characters and can export Build Planner files ([post](https://poe.ninja/posts/poe2-build-planner-prototype)) | 🟡 Useful for "similar top builds" (the scorer agent is working on this). | Respect poe.ninja's terms and rate limits. |

**Plan:** PoB2 files or pasted codes now. Official OAuth (public client) later, if GGG reopens registrations. Design a `CharacterSource` interface so either can plug in.

### 9.2 Grading engine

**Inputs.** The PoB export already contains computed `PlayerStat` values. These were found in the sample export `app/tradefinder_app/demo/build9.xml` (Mercenary / Gemling Legionnaire, level 85):

- **Offence:** `CombinedDPS` 2552.6, `TotalDPS` 2063.4, `IgniteDPS` / `WithIgniteDPS`, `AverageDamage`, `Speed`, `CritChance` 5, `CritMultiplier` 2.27, `HitChance`, `MainHandAccuracy` 1602, `FullDPS` (0, meaning not configured), `AreaOfEffectRadiusMetres`, `Cooldown`, mana costs (`ManaCost` 168, `ManaPerSecondCost` 88.6).
- **Defence:**
  - `TotalEHP` 6702
  - `PhysicalMaximumHitTaken` 3149 and `ChaosMaximumHitTaken` 3372, vs 10173 for each element
  - `Life` 2656 (`Spec:LifeInc` 28), `EnergyShield` 150, `Mana` 624
  - `Armour` 3857, `PhysicalDamageReduction` 28, `Evasion` 0, `EvadeChance`, `DeflectChance`, `EffectiveBlockChance` 0
  - `FireResist` / `ColdResist` / `LightningResist` 75 (overcap 8/5/0), `ChaosResist` 19
- **Recovery:** `LifeRegenRecovery` 84.6, `ManaRegenRecovery` 36.7, leech stats, `EnergyShieldRegenRecovery`.
- **Resources and requirements:**
  - `Str` 99 vs `ReqStr` 103, `Dex` 78 vs `ReqDex` 80, `Int` 101 vs `ReqInt` 103. **All three are below requirement.**
  - `Spirit` 54, `SpiritUnreserved` **−128** (over-reserved).
- **Other:** `EffectiveMovementSpeedMod` 1.248, charges (power/frenzy/endurance current and max).
- **Not present:** stun and ailment thresholds. These need the headless engine or the XML `<Config>` section. Atlas progress isn't in PoB at all.

**Scorecard (0–10 per category, with an overall weighted grade):**

| Category | Metrics | Example benchmark (to calibrate against poe.ninja top builds per tier) |
|---|---|---|
| Damage | CombinedDPS (or FullDPS), against the median of similar builds | Percentile vs similar builds |
| Survivability | TotalEHP, min(MaximumHitTaken across types), PDR | e.g. EHP ≥ ~X k for T15 waystones (❓ calibrate) |
| Resistances | Ele res capped (75) plus overcap headroom; chaos res | Chaos ≥ 0 early, ≥ 30–40 endgame (heuristic) |
| Mitigation | Armour / Evasion / Deflect / Block mix | Relative to similar builds |
| Ailment and stun | Stun threshold, ailment threshold (headless engine) | ❓ |
| Recovery | Life/ES regen, leech, flask uptime | Relative |
| Resources | Spirit unreserved ≥ 0, attributes ≥ requirements, mana sustain (regen vs cost/s) | Hard blockers if negative |
| Skills | Gem levels and quality vs max; supports socketed | Hard blocker if attributes cap gem levels |

**Headless PoB for what-if analysis.** PathOfBuilding-PoE2 ships `src/HeadlessWrapper.lua`. Its header says it "allows the program to run headless on any OS … LuaJIT is preferable", and it exposes `newBuild()`, `loadBuildFromXML(xml, name)` and `loadBuildFromJSON(characterJSON)`. CI runs it with `cd src; luajit HeadlessWrapper.lua` and runs the specs with `busted --lua=luajit` (`.github/workflows/test.yml`) ✅.

There is no official CLI. We would write a small Lua driver that:

1. loads the XML,
2. replaces the item in a slot with the candidate's raw item text, which PoB parses using the same `Item(raw)` path as its trade tab,
3. recalculates and prints JSON of `build.calcsTab.mainOutput`.

Wrap it with a persistent LuaJIT subprocess (JSON over stdin and stdout) to avoid the per-call startup cost. 🟡 Effort is roughly 1–2 days. Keep PoB2 pinned to a release tag, because data changes every patch.

### 9.3 Progression tracking

- **Snapshots.** On each PoB import or OAuth pull, store:
  - `level`, `ascendClassName`, ascendancy points (from the tree's ascendancy nodes)
  - all `PlayerStat` values and an item hash per slot
  - gem levels
  - a timestamp
- **Charts.** Show trends for DPS, EHP, res, life and spirit.
- **Atlas progress.** The official `account:league_accounts` endpoint is PoE1-only, so this must be manual entry for now ❓.
- **Similar builds.** Compare against the scorer agent's poe.ninja similar-build discovery, by class, ascendancy and main skill, at the same level band. Report percentiles per metric and the gear slots where top builds differ most.
- **Blocker rules engine.** Declarative rules such as these, run on every snapshot:

  ```yaml
  - id: chaos_res_low;    when: ChaosResist < 0 (pre-T10) or < 30 (T15+); fix: [search chaos-res on rings/amulet/belt with ele res kept ≥ cap]
  - id: ele_res_uncapped; when: any of Fire/Cold/LightningResist < 75
  - id: ehp_low;          when: TotalEHP < benchmark[tier]      (benchmark from similar-build percentiles)
  - id: phys_hit_low;     when: PhysicalMaximumHitTaken < k * benchmark
  - id: attr_short;       when: Str<ReqStr or Dex<ReqDex or Int<ReqInt   → gems/items disabled or gem levels capped
  - id: spirit_over;      when: SpiritUnreserved < 0
  - id: ascendancy_incomplete; when: ascendancy points < expected for level/content
  - id: mana_sustain;     when: ManaPerSecondCost > ManaRegenRecovery + leech
  ```

  Each rule emits a remediation:
  - a **cost estimate**: run the trade query, take the median of the cheapest 5 instant-buyout listings, or use poe.ninja and Currency Exchange data for currency ([official CX history API, PoE2 supported, hourly](https://fr.pathofexile.com/developer/docs/reference))
  - a **prefilled trade link** for the fix.

  build9.xml would currently trigger `attr_short` (all three attributes), `spirit_over` (−128) and probably `chaos_res_low` (19%).

### 9.4 App shape

- **One Windows `.exe`.** Recommended: **Python 3.12 + FastAPI + a local web UI (Svelte or HTMX) + `pywebview` (WebView2)**, packaged with PyInstaller.
  - Python matches the Phase 1 code, and `pywebview` provides the embedded browser for Cloudflare and login.
  - Alternative: **Tauri** (Rust shell, WebView2 native, smaller binary). Choose it if a JS/TS front-end and a Rust sidecar are preferred. The Python core could then run as a sidecar.
- **Modules:**
  - **Trade:** natural-language request → query → links / API search → ranked list.
  - **Grades:** scorecard and what-ifs.
  - **Progress:** snapshots, charts and blockers.
  - **Price check:** paste item text (Ctrl+C in game) → query → listing comparisons. EE2 already does an overlay version; we only do the build-aware part.
- **Storage:** SQLite (`characters`, `snapshots`, `items`, `stat_values`, `queries`, `listings_cache`, `rules_state`, `benchmarks`), with a WAL journal, kept in `%LOCALAPPDATA%\tradefinder`.
- **Bundled LuaJIT plus a pinned PoB2 checkout** for the headless engine.
- **Optional local MCP server**, so Claude Desktop can call `grade_character`, `find_upgrades(slot, budget)` and `trade_search(query)`.
- **Security:**
  - Cookies are stored with Windows DPAPI.
  - No `POESESSID` pasting.
  - No buy automation.
  - The rate limiter is driven by the headers, with a cache TTL of at least 60 s per identical query.
    *(v0.4.1: one request queue for the whole app, per-policy windows kept at ≤80%, 5-minute cache, 10 listings per page; see `trade/ratelimit.py` and `trade/scheduler.py`.)*

### 9.5 Phased roadmap

| Phase | Scope | Deliverable | Rough effort |
|---|---|---|---|
| **1 (now)** | Chat workflow: PoB decode, query builder, Format A/B links, paste-back rating; `tradefinder_core` Python package; manual live check (§7) | Links that land on fully filtered instant-buyout searches | 1–2 days |
| 1b | Artifact link-generator form (optional) | Presets per slot | ½ day |
| **2** | Local app: WebView2 login/Cloudflare, polite search and fetch, heuristic scoring, ranked list with "Open on trade site" | `tradefinder.exe` v0.1 (Trade module) | 1–2 weeks |
| 2b | Headless PoB2 driver for ΔDPS/ΔEHP scoring; weighted-sum query generation (PoB-style) | Build-aware 0–10 ratings | 1 week |
| 2c (alternative) | Browser extension overlaying fit scores on the official results page (zero extra API calls) | Edge/Chrome extension | 1 week |
| **3** | Grades module: scorecard, blocker rules, remediation with trade links and cost estimates | Grades tab | 1–2 weeks |
| **4** | Progress module: SQLite snapshots from PoB2 build files, trends, similar-build comparison (scorer agent's poe.ninja discovery) | Progress tab | 1–2 weeks |
| 5 | Price-check module (paste item text) and MCP server for Claude Desktop | Feature-complete companion | 1 week |
| 6 (contingent) | Official OAuth public client if GGG reopens registrations: direct `account:characters` sync for `/character/poe2` | Automatic sync | 2–3 days once approved |

---

## Sources

- Exiled-Exchange-2 (commit a025aeb, 2026-12-17): `renderer/src/web/price-check/trade/pathofexile-trade.ts`, `common.ts`, `TradeLinks.vue`, `OnlineFilterCore.vue`, `CheckedItem.vue`, `TradeListing.vue`, `TradeBulk.vue`, `background/Leagues.ts`, `background/TradeData.ts`, `main/src/proxy.ts`, `docs/failed-load-leagues.md`, `renderer/public/data/en/stats.ndjson`. https://github.com/Kvan7/Exiled-Exchange-2
- Sidekick (commit 7b9dce2, 2026-12-19): `Sidekick.Apis.Poe.Trade/ItemTradeService.cs`, `Clients/TradeApiHandler.cs`, `Authentication/AuthenticationService.cs`, `Sidekick.Apis.Common/Cloudflare/CloudflareService.cs`, `Sidekick.Common.Dialogs/BrowserDialogProvider.cs`, `Trade/Requests/Filters/StatType.cs`, `Filters/Definitions/PlayerStatusFilter.cs`; commit bd11591 (2026-11-01). https://github.com/Sidekick-Poe/Sidekick
- Path of Building PoE2 (dev, cloned 2026-12-20): `src/Classes/TradeQuery.lua`, `TradeQueryGenerator.lua`, `TradeQueryRequests.lua`, `TradeHelpers.lua`, `PoEAPI.lua`, `src/Modules/Common.lua`, `src/HeadlessWrapper.lua`, `.github/workflows/test.yml`, `spec/System/TestTradeQueryRequests_spec.lua`. https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2
- poe2-agent trade.rs: https://docs.rs/crate/poe2-agent/0.5.0/source/src/trade.rs
- GGG developer docs: https://fr.pathofexile.com/developer/docs · authorization: https://fr.pathofexile.com/developer/docs/authorization · reference: https://fr.pathofexile.com/developer/docs/reference
- GGG staff on trade rate limits and sessions (2018): https://pathofexile.com/forum/view-thread/2079853/filter-account-type/staff
- Trade API CORS and staff warning (2018): https://axebps-redlib.hf.space/r/pathofexiledev/comments/7xw0cl/trade_api_cors_and_rate_limiting
- PoE2 trade API discussion (2025): https://axebps-redlib.hf.space/r/pathofexiledev/comments/1hwr2ma/is_poe2_trade_api_avalaible
- poedb API:Trade: https://poedb.tw/API%3ATrade
- Weighted Sum V1 vs V2: https://www.pathofexile.com/forum/view-thread/3665545
- Merchant tabs / Travel to Hideout: https://de.pathofexile.com/forum/view-thread/3851477 · Async Trade FAQ: https://www.pathofexile.com/forum/view-thread/3828185
- poe.ninja Build Planner export: https://poe.ninja/posts/poe2-build-planner-prototype
- League: https://poe2db.tw/Conquerors_of_Wraeclast_league
- Claude artifact sandbox rules: claude-artifacts `guide(pages)`, which says "fetch, XMLHttpRequest and WebSocket to other hosts are blocked" and "Link to other sites with a plain `<a href>`".
