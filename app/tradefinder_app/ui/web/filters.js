/* Trade Finder filter state: plain data and pure functions, no DOM.
   index.html loads it before app.js (window.TF); the tests run it in node (app/tests/js/filters.test.js).
   The UI keeps one state object, renders it, and sends toRequest(state) to Python. */
(function (root) {
  'use strict';

  const GROUP_TYPES = ['and', 'count', 'not'];        // the site's "weighted" groups aren't supported yet
  const SECTIONS = ['type', 'req', 'stats', 'trade'];

  function emptyGroup(type = 'and'){ return {type, min: type === 'count' ? 1 : null, stats: []}; }

  /* The "Clear" state: every filter empty, like a fresh trade-site search. Keep-res-capped stays on (its default). */
  function emptyFilters(){
    return {slot: 'any', base_type: null, name: null, target_slot: null,
      rarity: 'any', ilvl_min: null, ilvl_max: null, quality_min: null, explicit_only: false,
      req_level_max: null, corrupted: 'any',
      groups: [emptyGroup()], keep_caps: true,
      sale: 'instant', price_min: null, price_max: null, currency: '', collapse: false,
      sort: 'cheapest', weights: []};          // sort 'best' = Best for my build; weights = your edits on top
  }

  const clone = f => JSON.parse(JSON.stringify(f));
  const num = v => (v === '' || v == null || isNaN(Number(v))) ? null : Number(v);
  const statRow = (s, why = {}) => ({key: s.key, min: s.min ?? null, max: s.max ?? null, enabled: s.enabled !== false,
    why: s.why || why[s.key] || ''});

  /* Clear: one function, returns the new state and what Undo puts back. */
  function clear(f){ return {filters: emptyFilters(), undo: clone(f)}; }

  function isEmpty(f){
    const strip = x => JSON.stringify({...x, groups: x.groups.map(g => ({...g, stats: g.stats.map(s => ({...s, why: ''}))}))});
    return strip(f) === strip(emptyFilters());
  }

  /* Active filters per section (the count badges; sections with a count start expanded). */
  function sectionCounts(f){
    const n = x => (x ? 1 : 0);
    return {
      type: n(f.rarity !== 'any') + n(f.ilvl_min != null) + n(f.ilvl_max != null) + n(f.quality_min != null) + n(f.explicit_only),
      req: n(f.req_level_max != null) + n(f.corrupted !== 'any'),
      stats: f.groups.reduce((a, g) => a + g.stats.filter(s => s.enabled !== false).length, 0),
      trade: n(f.sale !== 'instant') + n(f.price_min != null) + n(f.price_max != null) + n(f.collapse),
    };
  }
  const openSections = f => { const c = sectionCounts(f); return SECTIONS.filter(k => c[k] > 0); };

  /* State -> the request dict Python's SearchRequest.from_dict reads. */
  function toRequest(f){
    const groups = [], stats = [];
    f.groups.forEach(g => {
      const gi = groups.length, on = g.stats.filter(s => s.enabled !== false).length;
      let min = null;
      if (g.type === 'count') min = Math.max(1, Math.min(num(g.min) ?? 1, on || 1));   // never more than the ticked rows
      groups.push({type: g.type, min});
      g.stats.forEach(s => stats.push({key: s.key, min: num(s.min), max: num(s.max), enabled: s.enabled !== false, group: gi}));
    });
    return {slot: f.slot || 'any', base_type: f.base_type || null, name: f.name || null, target_slot: f.target_slot || null,
      rarity: f.rarity, min_item_level: num(f.ilvl_min), max_item_level: num(f.ilvl_max), min_quality: num(f.quality_min),
      explicit_only: !!f.explicit_only, max_req_level: num(f.req_level_max),
      corrupted: f.corrupted === 'any' ? null : f.corrupted === 'yes',
      groups, stats, keep_caps: !!f.keep_caps, match: 'all',
      instant_only: f.sale !== 'any', min_price: num(f.price_min), max_price: num(f.price_max),
      currency: f.currency || null, collapse: !!f.collapse,
      sort: f.sort === 'best' ? 'best' : 'cheapest',
      weights: (f.weights || []).filter(w => num(w.weight) != null).map(w => ({key: w.key, weight: num(w.weight)})),
      weights_auto: true};
  }

  /* Request dict (recent searches, quick request, Plan "Find fix", older versions' requests) -> state. */
  function fromRequest(r, why = {}){
    r = r || {};
    const f = emptyFilters();
    f.slot = r.slot || 'any'; f.base_type = r.base_type || null; f.name = r.name || null; f.target_slot = r.target_slot || null;
    f.rarity = r.rarity || 'any';
    f.ilvl_min = r.min_item_level ?? null; f.ilvl_max = r.max_item_level ?? null; f.quality_min = r.min_quality ?? null;
    f.explicit_only = !!r.explicit_only; f.req_level_max = r.max_req_level ?? null;
    f.corrupted = r.corrupted === true ? 'yes' : (r.corrupted === false || r.exclude_corrupted) ? 'no' : 'any';
    f.sale = r.instant_only === false ? 'any' : 'instant';
    f.price_min = r.min_price ?? null; f.price_max = r.max_price ?? null;
    f.currency = r.currency && r.currency !== 'exalted_equivalent' ? r.currency : '';
    f.collapse = !!r.collapse; if (r.keep_caps != null) f.keep_caps = !!r.keep_caps;
    f.sort = r.sort === 'best' ? 'best' : 'cheapest';
    f.weights = (r.weights || []).map(w => ({key: w.key, weight: w.weight}));
    const stats = r.stats || [];
    if (r.groups && r.groups.length) {
      f.groups = r.groups.map(g => ({type: GROUP_TYPES.includes(g.type) ? g.type : 'and', min: g.type === 'count' ? (g.min ?? 1) : null, stats: []}));
      stats.forEach(s => (f.groups[s.group || 0] || f.groups[0]).stats.push(statRow(s, why)));
    } else {                                   // older model: required stats + "nice to have" (at least one)
      const need = stats.filter(s => !s.optional), nice = stats.filter(s => s.optional);
      const count = r.match === 'count';
      f.groups = [{type: count ? 'count' : 'and', min: count ? (r.count_min || 1) : null, stats: need.map(s => statRow(s, why))}];
      if (nice.length) f.groups.push({type: 'count', min: 1, stats: nice.map(s => statRow(s, why))});
    }
    return f;
  }

  /* "Fill from my build": the slot's stats become ordinary rows (with their reasons); trade filters stay. */
  function fillFromChip(f, chip, level){
    const n = clone(f), req = chip.request || {}, why = chip.why || {};
    const filled = fromRequest({...req, keep_caps: f.keep_caps}, why);
    n.slot = req.slot || chip.trade_slot || n.slot; n.target_slot = req.target_slot || chip.scorer_slot || null;
    n.base_type = n.name = null; n.rarity = 'nonunique';
    n.req_level_max = level || null;
    n.groups = filled.groups;
    n.sort = 'best'; n.weights = [];           // filled from the build: rank by what this slot needs
    return n;
  }

  /* Small edits (each returns a new state) */
  function addStat(f, gi, key){
    const n = clone(f), g = n.groups[gi]; if (!g || g.stats.some(s => s.key === key)) return n;
    g.stats.push({key, min: null, max: null, enabled: true, why: ''}); return n;
  }
  function removeStat(f, gi, si){ const n = clone(f); n.groups[gi].stats.splice(si, 1); return n; }
  function addGroup(f, type = 'and'){ const n = clone(f); n.groups.push(emptyGroup(type)); return n; }
  function removeGroup(f, gi){ const n = clone(f); n.groups.splice(gi, 1); if (!n.groups.length) n.groups.push(emptyGroup()); return n; }
  /* "Optimising for" edits: set one stat's weight (null = back to the build's own). */
  function setWeight(f, key, weight){
    const n = clone(f); n.weights = (n.weights || []).filter(w => w.key !== key);
    const v = num(weight); if (v != null) n.weights.push({key, weight: Math.max(0, v)}); return n;
  }

  function setGroupType(f, gi, type){
    const n = clone(f), g = n.groups[gi]; if (!g || !GROUP_TYPES.includes(type)) return n;
    g.type = type; g.min = type === 'count' ? Math.max(1, Math.min(g.min || 1, g.stats.length || 1)) : null; return n;
  }

  const TF = {GROUP_TYPES, SECTIONS, emptyFilters, emptyGroup, clear, isEmpty, sectionCounts, openSections, toRequest,
    fromRequest, fillFromChip, addStat, removeStat, addGroup, removeGroup, setGroupType, setWeight, clone};
  if (typeof module !== 'undefined' && module.exports) module.exports = TF;
  else root.TF = TF;
})(typeof window !== 'undefined' ? window : globalThis);
