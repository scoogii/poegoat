/* Headless tests for the Trade Finder filter state (ui/web/filters.js). Run: node app/tests/js/filters.test.js
   test_filters_js.py runs this from the Python suite and also checks the printed requests against build_query.
   With --requests it prints sample requests as JSON instead of running the tests. */
'use strict';
const assert = require('assert');
const path = require('path');
const TF = require(path.join(__dirname, '..', '..', 'tradefinder_app', 'ui', 'web', 'filters.js'));

const CHIP = {key: 'ring2', label: 'Ring 2', trade_slot: 'ring', scorer_slot: 'Ring 2',
  request: {slot: 'ring', target_slot: 'Ring 2', match: 'all', instant_only: true, rarity: 'nonunique',
    stats: [{key: 'life', min: 117, optional: false}, {key: 'cold_res', min: 17, optional: false}, {key: 'chaos_res', min: 19, optional: true}]},
  why: {life: "don't lose life", cold_res: 'keeps cold at 75%', chaos_res: "you're at 19% chaos res"}};

function filled(){
  let f = TF.fillFromChip(TF.emptyFilters(), CHIP, 85);
  f.price_max = 60; f.currency = 'divine'; f.rarity = 'rare'; f.ilvl_min = 75;
  f = TF.addGroup(f, 'not'); f = TF.addStat(f, 2, 'mana');
  return f;
}

if (process.argv.includes('--requests')) {
  const f = filled(); f.groups[0].stats[0].max = 200; f.groups[1].stats.push({key: 'str', min: 5, max: null, enabled: false});
  process.stdout.write(JSON.stringify({empty: TF.toRequest(TF.emptyFilters()), filled: TF.toRequest(f),
    base: TF.toRequest({...TF.emptyFilters(), base_type: 'Amethyst Ring', slot: 'ring'})}));
  process.exit(0);
}

const tests = {
  'empty state has no active filters and one empty And group'(){
    const f = TF.emptyFilters();
    assert.deepStrictEqual(TF.sectionCounts(f), {type: 0, req: 0, stats: 0, trade: 0});
    assert.deepStrictEqual(TF.openSections(f), []);
    assert.strictEqual(f.groups.length, 1); assert.strictEqual(f.groups[0].type, 'and');
    assert.ok(TF.isEmpty(f)); assert.strictEqual(f.keep_caps, true);
  },
  'clear resets everything and undo gives back the exact state'(){
    const before = filled(), snapshot = JSON.stringify(before);
    const {filters, undo} = TF.clear(before);
    assert.ok(TF.isEmpty(filters));
    assert.deepStrictEqual(filters, TF.emptyFilters());
    assert.strictEqual(JSON.stringify(undo), snapshot);           // undo = the state before Clear
    undo.groups[0].stats[0].min = 1;                              // a copy: editing it doesn't touch the original
    assert.strictEqual(JSON.stringify(before), snapshot);
  },
  'clear keeps keep-res-capped on even when it was off'(){
    const f = TF.emptyFilters(); f.keep_caps = false;
    assert.strictEqual(TF.clear(f).filters.keep_caps, true);
    assert.strictEqual(TF.clear(f).undo.keep_caps, false);
  },
  'fill from build: rows with reasons, nice-to-haves in a Count group, trade filters kept'(){
    let f = TF.emptyFilters(); f.price_max = 60; f.base_type = 'Amethyst Ring';
    f = TF.fillFromChip(f, CHIP, 85);
    assert.strictEqual(f.slot, 'ring'); assert.strictEqual(f.target_slot, 'Ring 2'); assert.strictEqual(f.rarity, 'nonunique');
    assert.strictEqual(f.req_level_max, 85); assert.strictEqual(f.price_max, 60); assert.strictEqual(f.base_type, null);
    assert.deepStrictEqual(f.groups.map(g => [g.type, g.min, g.stats.map(s => s.key)]),
      [['and', null, ['life', 'cold_res']], ['count', 1, ['chaos_res']]]);
    assert.strictEqual(f.groups[0].stats[1].why, 'keeps cold at 75%');
    assert.deepStrictEqual(TF.openSections(f), ['type', 'req', 'stats', 'trade']);
  },
  'section counts follow the filters'(){
    const f = filled();
    assert.deepStrictEqual(TF.sectionCounts(f), {type: 2, req: 1, stats: 4, trade: 1});
    f.groups[0].stats[0].enabled = false; f.corrupted = 'no'; f.collapse = true; f.sale = 'any';
    assert.deepStrictEqual(TF.sectionCounts(f), {type: 2, req: 2, stats: 3, trade: 3});
  },
  'toRequest maps groups, min/max, disabled rows and trade filters'(){
    const f = filled(); f.groups[0].stats[0].max = '200'; f.groups[0].stats[1].enabled = false; f.corrupted = 'yes';
    const r = TF.toRequest(f);
    assert.deepStrictEqual(r.groups, [{type: 'and', min: null}, {type: 'count', min: 1}, {type: 'not', min: null}]);
    assert.deepStrictEqual(r.stats[0], {key: 'life', min: 117, max: 200, enabled: true, group: 0});
    assert.strictEqual(r.stats[1].enabled, false);
    assert.deepStrictEqual(r.stats[3], {key: 'mana', min: null, max: null, enabled: true, group: 2});
    assert.strictEqual(r.max_price, 60); assert.strictEqual(r.currency, 'divine'); assert.strictEqual(r.instant_only, true);
    assert.strictEqual(r.corrupted, true); assert.strictEqual(r.max_req_level, 85); assert.strictEqual(r.target_slot, 'Ring 2');
    assert.strictEqual(TF.toRequest(TF.emptyFilters()).corrupted, null);
  },
  'count minimum never exceeds the ticked rows'(){
    let f = TF.emptyFilters(); f = TF.setGroupType(f, 0, 'count'); f = TF.addStat(f, 0, 'life'); f = TF.addStat(f, 0, 'mana');
    f.groups[0].min = 5; f.groups[0].stats[1].enabled = false;
    assert.strictEqual(TF.toRequest(f).groups[0].min, 1);
  },
  'fromRequest(toRequest(x)) round-trips (reasons aside)'(){
    const f = filled(); f.groups[0].stats[0].max = 200; f.corrupted = 'no'; f.collapse = true; f.sale = 'any'; f.price_min = 2;
    const back = TF.fromRequest(TF.toRequest(f), CHIP.why);
    assert.deepStrictEqual(back, f);
  },
  'fromRequest reads older requests (match/optional, exclude_corrupted)'(){
    const f = TF.fromRequest({slot: 'ring', match: 'count', count_min: 2, exclude_corrupted: true, instant_only: false,
      stats: [{key: 'life', min: 50}, {key: 'mana'}, {key: 'str', min: 5, optional: true}], currency: 'exalted_equivalent'});
    assert.deepStrictEqual(f.groups.map(g => [g.type, g.min, g.stats.length]), [['count', 2, 2], ['count', 1, 1]]);
    assert.strictEqual(f.corrupted, 'no'); assert.strictEqual(f.sale, 'any'); assert.strictEqual(f.currency, '');
    assert.strictEqual(f.keep_caps, true);
  },
  'Fill from my build sorts by Best; weight edits round-trip; Clear goes back to cheapest'(){
    let f = TF.emptyFilters();
    assert.strictEqual(f.sort, 'cheapest'); assert.strictEqual(TF.toRequest(f).sort, 'cheapest');
    f = TF.fillFromChip(f, CHIP, 85);
    assert.strictEqual(f.sort, 'best');
    f = TF.setWeight(f, 'life', '2.5'); f = TF.setWeight(f, 'chaos_res', 0); f = TF.setWeight(f, 'life', 3);
    const r = TF.toRequest(f);
    assert.deepStrictEqual(r.weights, [{key: 'chaos_res', weight: 0}, {key: 'life', weight: 3}]);
    assert.strictEqual(r.weights_auto, true); assert.strictEqual(r.sort, 'best');
    assert.deepStrictEqual(TF.fromRequest(r, CHIP.why), f);
    assert.deepStrictEqual(TF.setWeight(f, 'life', '').weights, [{key: 'chaos_res', weight: 0}]);   // empty = the build's
    assert.strictEqual(TF.clear(f).filters.sort, 'cheapest');
    assert.deepStrictEqual(TF.sectionCounts(f), TF.sectionCounts({...f, sort: 'cheapest'}));       // a sort, not a filter
  },
  'group edits'(){
    let f = TF.emptyFilters();
    f = TF.addStat(f, 0, 'life'); f = TF.addStat(f, 0, 'life');
    assert.strictEqual(f.groups[0].stats.length, 1);                // no duplicates within a group
    f = TF.addGroup(f, 'count'); assert.strictEqual(f.groups[1].min, 1);
    f = TF.removeGroup(TF.removeGroup(f, 1), 0);
    assert.strictEqual(f.groups.length, 1);                         // always at least one group
    f = TF.addStat(f, 0, 'mana'); f = TF.removeStat(f, 0, 0); assert.strictEqual(f.groups[0].stats.length, 0);
    assert.strictEqual(TF.setGroupType(f, 0, 'weighted').groups[0].type, 'and');
  },
};

let failed = 0;
for (const [name, fn] of Object.entries(tests)) {
  try { fn(); console.log('ok   ' + name); }
  catch (e) { failed++; console.log('FAIL ' + name + '\n     ' + (e && e.message)); }
}
console.log(`${Object.keys(tests).length - failed}/${Object.keys(tests).length} passed`);
process.exit(failed ? 1 : 0);
