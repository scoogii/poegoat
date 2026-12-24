/* PoE2 Trade Finder UI. Talks to Python only via backend.call(method, args). No external assets. */
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (n, d = 0) => n == null || isNaN(n) ? '—' : Number(n).toLocaleString('en-US', {maximumFractionDigits: d, minimumFractionDigits: 0});
function ago(ts){ if(!ts) return 'never'; const s = Math.max(0, Date.now()/1000 - ts);
  if (s < 60) return 'just now'; if (s < 3600) return Math.floor(s/60) + ' min ago';
  if (s < 86400) return Math.floor(s/3600) + ' h ago'; return Math.floor(s/86400) + ' d ago'; }
function classWarning(name){
  const n = String(name || '').toLowerCase().replace(/[^a-z0-9]/g, ''); if (!n || !S.state) return '';
  const hit = (S.state.class_names || []).find(c => { const k = c.toLowerCase().replace(/[^a-z0-9]/g, ''); return k === n || (n.length >= 5 && c.includes(' ') && k.startsWith(n)); });
  return hit ? `"${name}" looks like a class (${hit}), not a character name. Use the name from the character select screen, e.g. MyCharacter.` : '';
}
function ratesLine(r){
  if (!r) return '';
  const src = {'poe.ninja': `poe.ninja, updated ${ago(r.updated)}`, cache: `poe.ninja (saved), from ${ago(r.updated)}`, default: 'built-in defaults until poe.ninja answers', override: 'your override'}[r.source] || r.source;
  return `Currency rates: <b>1 div = ${fmt(r.divine, 1)} ex</b> · <b>1 chaos = ${fmt(r.chaos, r.chaos < 1 ? 3 : 2)} ex</b> <span class="dim">(${esc(src)})</span>`;
}
function clock(ts){ return new Date(ts*1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}); }

/* ---------------------------------------------------------------- backend */
const backend = {
  mode: 'http',
  async ready(){
    if (window.pywebview && window.pywebview.api) { this.mode = 'pywebview'; return; }
    await new Promise(res => { window.addEventListener('pywebviewready', res, {once: true}); setTimeout(res, 700); });
    if (window.pywebview && window.pywebview.api) this.mode = 'pywebview';
  },
  async call(method, args = {}){
    let r;
    if (this.mode === 'pywebview') r = await window.pywebview.api.call(method, args);
    else { const res = await fetch('/api/call', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({method, args})}); r = await res.json(); }
    if (!r.ok) { const e = new Error(r.error || 'Unknown error'); e.kind = r.kind; throw e; }
    return r.data;
  }
};

/* ---------------------------------------------------------------- toasts */
/* action: {label, fn} adds a button (e.g. Undo) that runs fn and closes the toast. */
function toast(title, msg = '', type = 'info', ms = 5000, key = null, action = null){
  const box = $('#toasts');
  if (key) { const old = box.querySelector(`[data-key="${key}"]`);
    if (old && action) old.remove();
    else if (old) { old.querySelector('b').textContent = title; old.querySelector('span').textContent = msg; return old; } }
  const t = document.createElement('div'); t.className = 'toast ' + type; if (key) t.dataset.key = key;
  t.setAttribute('role', 'status');
  t.innerHTML = `<div><b></b><span></span></div>${action ? '<button type="button" class="btn btn-sm toast-act"></button>' : ''}<button type="button" class="x" aria-label="Dismiss">✕</button>`;
  t.querySelector('b').textContent = title; t.querySelector('span').textContent = msg;
  if (action) { const b = t.querySelector('.toast-act'); b.textContent = action.label; b.onclick = () => { t.remove(); action.fn(); }; }
  t.querySelector('.x').onclick = () => t.remove();
  box.appendChild(t); if (ms) setTimeout(() => t.remove(), ms); return t;
}

/* ---------------------------------------------------------------- state */
const S = { state: null, character: null, page: 'character', results: null, open: new Set(), job: null, lastWaitToast: 0 };
const TITLES = {character: 'Character', trade: 'Trade Finder', prices: 'Price Check', claude: 'Ask Claude', settings: 'Settings'};

async function loadState(){
  S.state = await backend.call('get_state');
  const st = S.state;
  $('#league-chip').textContent = st.settings.league;
  $('#demo-chip').hidden = !st.demo;
  $('#foot-version').textContent = `v${st.version} · scorer: ${st.scorer.mode}`;
  setSignin(st.signin); setSyncMeta();
}
function setSignin(si){
  S.signin = si || {};
  const chip = $('#signin-chip'); chip.className = 'chip';
  const st = (si && si.state) || (si && si.logged_in ? 'signed_in' : 'none');
  const TXT = {signed_in: 'Signed in', loading: 'Checking sign-in…', challenge: 'Verification needed', off_site: 'Window off-site', error: 'Sign-in window not responding'};
  let txt = TXT[st] || 'Not signed in';
  if (st === 'signed_in') { chip.classList.add('ok'); if (si.demo) txt += ' (demo)'; }
  else if (st === 'challenge' || st === 'off_site' || st === 'error') chip.classList.add('warn');
  else if (st === 'loading') chip.classList.add('busy');
  chip.querySelector('.chip-text').textContent = txt;
  $('#btn-signin').textContent = st === 'signed_in' ? 'Show window' : (st === 'challenge' ? 'Open window to verify' : 'Open sign-in window');
  $('#btn-signout').hidden = st !== 'signed_in';
}
/* Python pushes sign-in changes here the moment they happen (ui/signin.py -> gui.py). */
window.onSigninChange = (si, event) => {
  setSignin(si);
  if (event === 'signed_in_hidden' || (event === 'signed_in' && !si.visible)) toast('Signed in', 'pathofexile.com sign-in detected. Trade searches are ready.', 'ok', 4000, 'signin');
  else if (event === 'signed_in') toast('Signed in', 'You can close the sign-in window; PoeGoat keeps it in the background.', 'ok', 4000, 'signin');
  else if (event === 'challenge') toast('Verification needed', 'pathofexile.com wants a Cloudflare check. Click "Open window to verify".', 'warn', 8000, 'signin');
  else if (event === 'signed_out') toast('Signed out', 'Not signed in to pathofexile.com any more.', 'info', 4000, 'signin');
};
async function signOut(){
  if (!confirm('Sign out of pathofexile.com in PoeGoat?')) return;
  try { setSignin(await backend.call('sign_out')); toast('Signed out', '', 'ok', 3000, 'signin'); } catch (e) { toast('Could not sign out', e.message, 'error'); }
}
function setSyncMeta(){
  const s = S.state.settings;
  $('#sync-meta').textContent = s.last_synced ? `Synced ${ago(s.last_synced)} · ${s.last_sync_source === 'account' ? 'account' : 'PoB'}` : 'Never synced';
  $('#btn-sync').title = $('#sync-meta').textContent + ' (Ctrl+R)';                // the line hides in a narrow window
}

/* ---------------------------------------------------------------- routing */
function go(page){
  if (!TITLES[page]) page = 'character';
  S.page = page;
  $$('.page').forEach(p => p.hidden = p.id !== 'page-' + page);
  document.body.dataset.page = page;            // CSS: toasts sit above Settings' Save button
  $$('.nav-item').forEach(a => a.classList.toggle('active', a.dataset.page === page));
  $('#page-title').textContent = TITLES[page];
  if (location.hash !== '#' + page) history.replaceState(null, '', '#' + page);
  ({character: renderCharacter, trade: renderTradeIfNeeded, prices: renderPrices, claude: renderClaude, settings: renderSettings})[page]();
}
window.addEventListener('hashchange', () => go(location.hash.slice(1)));

/* ---------------------------------------------------------------- character */
const SCORE_FMT = {Life:0, EnergyShield:0, Mana:0, TotalEHP:0, PhysicalMaximumHitTaken:0, Armour:0, CombinedDPS:0};
async function renderCharacter(force){
  const el = $('#page-character');
  if (!S.character || force) {
    if (!S.character) el.innerHTML = `<div class="grid"><div class="skeleton" style="height:140px"></div><div class="skeleton" style="height:260px"></div></div>`;
    try { S.character = await backend.call('character'); } catch (e) { el.innerHTML = errorCard('Could not load character', e.message); return; }
  }
  const c = S.character;
  if (!c.has_build) {
    el.innerHTML = `<div class="empty"><svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/></svg>
      <h3>No build yet</h3><p>Paste your Path of Building code once. It's saved on this PC, and every listing gets scored against it.</p>
      <button class="btn btn-gold" onclick="openSync()">Paste PoB code</button></div>`; return;
  }
  if (!c.available) { el.innerHTML = errorCard('Scorer unavailable', (c.scorer && c.scorer.error) || 'The scorer could not be loaded; trade results will be sorted by price.'); return; }
  if (S.charTab !== 'overview') { el.innerHTML = charTabs() + '<div id="ctab-body"></div>'; wireCharTabs(el);
    (S.charTab === 'tree' ? renderTreeTab : renderCompareTab)($('#ctab-body')); return; }
  const srcTag = c.source === 'account' ? `<span class="tag tag-warn">gear from account</span>` : `<span class="tag tag-ok">PoB import</span>`;
  const nRefs = (c.refs || []).filter(r => r.used).length;
  const statsRows = c.stats.filter(s => s.value != null).map(s => statRow(s, nRefs > 0)).join('');
  const needs = c.needs.filter(n => n.current || n.lines.length).map(n => `
    <div class="need"><div class="need-head"><b>${esc(n.slot)}</b>${n.lines.some(l => /keep the cap/.test(l)) ? '<span class="tag tag-muted">res-critical</span>' : ''}</div>
      <div class="cur">${esc(n.current || 'empty')}</div>
      <ul>${n.lines.slice(0, 5).map(l => `<li>${esc(l)}</li>`).join('')}</ul>
      ${slotKey(n.slot) ? `<button class="btn btn-sm btn-ghost" data-find="${esc(n.slot)}">Find upgrade →</button>` : ''}</div>`).join('');
  const refs = (c.refs || []).map(r => `<div class="ref"><div><div>${esc(r.name)}</div><div class="arch">${esc(r.archetype)}</div></div>
      <span class="sim ${r.used ? '' : 'dim'}" title="similarity to your build">${r.similarity.toFixed(2)}${r.used ? '' : ' · unused'}</span>
      <button class="btn btn-sm btn-ghost btn-danger" data-delref="${esc(r.name)}" aria-label="Remove ${esc(r.name)}">Remove</button></div>`).join('') || '<div class="muted">No reference builds yet.</div>';
  const snaps = (c.snapshots || []).slice(0, 6).map(s => `<div><span>${esc(s.source === 'account' ? 'Account sync' : 'PoB import')}${s.character ? ' · ' + esc(s.character) : ''}</span><span>${ago(s.created_at)}</span></div>`).join('');
  // PoB exports have no character name: show the class once, plus a real character name if we know one.
  const title = c.ascendancy && c.ascendancy !== '?' ? c.ascendancy : c.class;
  const name = c.character_name && ![c.class, c.ascendancy].some(x => x && x.toLowerCase() === c.character_name.toLowerCase()) ? c.character_name : null;
  const refsPrompt = nRefs ? '' : `<div class="refs-prompt"><div><b>Compare with builds like yours.</b> On poe.ninja (PoE2 builds) filter your ascendancy and main skill, open a character and click <b>Copy PoB code</b>; paste 10–20 of them here.</div>
      <button class="btn btn-sm btn-gold" onclick="openModal('#refs-modal')">Add reference builds</button></div>`;
  el.innerHTML = charTabs() + `
  <div class="grid">
    <div class="panel hero">
      <div><div class="hero-title"><span class="lvl">${c.level}</span><div><h2>${esc(title)}${name ? ` <span class="muted" style="font-size:16px">· ${esc(name)}</span>` : ''}</h2>
        <div class="arch">${esc(c.main_skills.slice(0, 3).join(' · ') || c.archetype)}</div></div></div>
        <div class="meta">${srcTag}${c.class && c.class !== title ? `<span class="pill">${esc(c.class)}</span>` : ''}<span class="pill">Synced ${ago(c.last_synced)}</span><span class="pill">${nRefs} reference build${nRefs === 1 ? '' : 's'}</span>
        ${c.character_name_warning ? `<span class="pill pill-warn" title="${esc(c.character_name_warning)}">Character name looks like a class · <a href="#settings" onclick="setTimeout(()=>focusSetting('s-char'),50)">fix</a></span>` : ''}</div></div>
      <div class="hero-actions"><button class="btn btn-gold" onclick="openSync()">Sync character</button><button class="btn btn-ghost" onclick="go('trade')">Find upgrades</button></div>
    </div>
    <div class="grid cols-3">
      <div class="panel span-2"><div class="panel-head"><h2>${nRefs ? 'Key stats vs similar builds' : 'Key stats'}</h2>${nRefs ? '<span class="dim" style="font-size:12px">median of your reference builds</span>' : ''}</div>
        ${refsPrompt}
        <table class="stat-table${nRefs ? '' : ' no-refs'}"><thead><tr><th>Stat</th><th>You</th>${nRefs ? '<th>Ref median</th><th></th>' : ''}</tr></thead><tbody>${statsRows}</tbody></table>
        <div class="src-note">${esc(c.stats_note)}${c.quest_spirit ? ` Spirit includes +${fmt(c.quest_spirit)} quest Spirit (Settings).` : ''}</div></div>
      <div class="grid" style="align-content:start">
        <div class="panel"><div class="panel-head"><h2>Blockers</h2><span class="dim" style="font-size:12px">${c.blockers.length}</span></div>
          <div class="blockers">${c.blockers.map(b => `<div class="blocker ${b.level}"><i></i><span>${esc(b.text)}${b.hint ? `<span class="blocker-hint">${esc(b.hint.split('?')[0])}? <a href="#settings" data-action="${esc(b.action || '')}">Set quest Spirit</a></span>` : ''}</span></div>`).join('') || '<div class="muted">Nothing blocking. Nice.</div>'}</div></div>
        <div class="panel"><div class="panel-head"><h2>Snapshots</h2>${(c.snapshots || []).length > 1 ? '<button class="link-btn" data-ctab-go="compare">Compare snapshots →</button>' : ''}</div><div class="snap-list">${snaps || '<div>None yet</div>'}</div></div>
      </div>
    </div>
    <div class="panel"><div class="panel-head"><h2>Shopping list per slot</h2><span class="dim" style="font-size:12px">from the scorer's needs</span></div><div class="needs-grid">${needs}</div></div>
    <div class="panel"><div class="panel-head"><h2>Reference builds</h2><button class="btn btn-sm" onclick="openModal('#refs-modal')">Add reference builds (paste PoB codes)</button></div><div class="refs-list">${refs}</div></div>
  </div>`;
  wireCharTabs(el);
  $$('[data-action^="settings:"]', el).forEach(a => a.onclick = e => { e.preventDefault(); go('settings'); setTimeout(() => focusSetting(a.dataset.action.split(':')[1]), 50); });
  $$('[data-find]', el).forEach(b => b.onclick = async () => { go('trade'); await waitTrade(); pickChipByScorer(b.dataset.find); });
  $$('[data-delref]', el).forEach(b => b.onclick = async () => { try { S.character = await backend.call('remove_reference', {name: b.dataset.delref}); renderCharacter(); toast('Reference removed', b.dataset.delref, 'ok', 3000); } catch (e) { toast('Could not remove', e.message, 'error'); } });
}
function focusSetting(id){ const x = $('#' + id); if (!x) return; x.scrollIntoView({block: 'center'}); x.focus(); x.closest('.field')?.classList.add('flash'); setTimeout(() => x.closest('.field')?.classList.remove('flash'), 1600); }
const CAPPED_STATS = new Set(['FireResist', 'ColdResist', 'LightningResist', 'Spirit']);   // judged by cap / budget, not by the median
function statRow(s, withRefs = true){
  // No class = plain text. Colours mean something: red = broken (uncapped res, unmet requirement, Spirit over-reserved),
  // orange = clearly behind the reference median, green = clearly ahead of it.
  const unit = s.unit || ''; let val = fmt(s.value, 0) + unit, cls = '';
  if (['FireResist','ColdResist','LightningResist'].includes(s.key)) { if (s.value < 75) cls = 'v-bad'; if (s.overcap) val += ` <span class="dim">(+${fmt(s.overcap)})</span>`; }
  if (s.key === 'ChaosResist' && s.value < 30) cls = s.value < 0 ? 'v-bad' : 'v-warn';
  if (s.req != null) { if (s.value < s.req) cls = 'v-bad'; val += ` <span class="dim">/ ${fmt(s.req)}</span>`; }
  if (s.key === 'Spirit' && s.unreserved != null) { if (s.unreserved < 0) cls = 'v-bad'; val += ` <span class="dim">(${fmt(s.unreserved)} free${s.bonus ? `, incl. +${fmt(s.bonus)} quest` : ''})</span>`; }
  let bar = '', bench = '—';
  if (s.bench != null && s.bench > 0) { bench = fmt(s.bench, 0) + unit; const r = s.value / s.bench, pct = Math.max(4, Math.min(100, r * 100));
    if (!cls && !CAPPED_STATS.has(s.key) && s.req == null) cls = r < .9 ? 'v-warn' : r > 1.05 ? 'v-ok' : '';
    bar = `<div class="bench-bar ${r < .95 ? 'behind' : r > 1.05 ? 'ahead' : ''}" title="${Math.round(r*100)}% of median"><i style="width:${pct}%"></i></div>`; }
  return `<tr><td>${esc(s.label)}</td><td class="${cls}">${val}</td>${withRefs ? `<td>${bench}</td><td class="bar">${bar}</td>` : ''}</tr>`;
}

/* ---------------------------------------------------------------- trade finder
   Laid out like the PoE2 trade site: a search bar (item name, category, Clear, Show/Hide filters, Search),
   collapsible filter sections, then tooltip-shaped listings with PoeGoat's score strip.
   The filters live in T.f (plain data, see filters.js). Edits only change T.f: nothing searches until
   Search / Enter. The Search button turns into Cancel while a search runs; Esc cancels too. */
const SLOT_MAP = {'Ring 1': 'ring1', 'Ring 2': 'ring2', 'Amulet': 'amulet', 'Belt': 'belt', 'Helmet': 'helmet', 'Body Armour': 'body', 'Gloves': 'gloves', 'Boots': 'boots', 'Weapon 1': 'weapon', 'Weapon 1 Swap': 'weapon', 'Weapon 2': 'offhand'};
const slotKey = s => SLOT_MAP[s];
const T = {f: TF.emptyFilters(), open: new Set(), picker: null, items: null, job: null, running: false, results: null, lastJob: null,
  sort: 'score', hideFail: false, onlyUp: false, recent: [], budget: null, userScrolled: false, autoMore: false, parseTimer: null,
  budgetTimer: null, typeit: false};
let tradeInit = false;
function renderTradeIfNeeded(){ if (!tradeInit) T.ready = initTrade(); else { refreshBudget(); } }
const waitTrade = () => T.ready || Promise.resolve();
const statDef = k => S.state.stats.find(s => s.key === k) || {key: k, label: k, short: k, unit: ''};
const slotDef = k => S.state.slots.find(s => s.key === (k || T.f.slot)) || S.state.slots[0];
const chipDef = k => ((T.picker && T.picker.chips) || []).find(c => c.key === k);
const myLevel = () => (S.character && S.character.level) || (T.picker && T.picker.level) || null;
const SEC_TITLES = {type: 'Type Filters', req: 'Equipment / Requirements', stats: 'Stat Filters', trade: 'Trade Filters'};
const GROUP_HINT = {and: 'every stat must match', count: 'of these must match', not: 'none of these may match'};

async function initTrade(){
  tradeInit = true;
  const sel = $('#f-slot'), groups = {};
  S.state.slots.forEach(s => (groups[s.group] = groups[s.group] || []).push(s));
  sel.innerHTML = Object.entries(groups).map(([g, list]) => g === 'Any' ? list.map(s => `<option value="${s.key}">Any category</option>`).join('')
    : `<optgroup label="${esc(g)}">${list.map(s => `<option value="${s.key}">${esc(s.label)}</option>`).join('')}</optgroup>`).join('');
  sel.onchange = () => { T.f.slot = sel.value;
    if (T.f.slot !== 'any' && (T.f.base_type || T.f.name) && itemSlot() !== T.f.slot) T.f.base_type = T.f.name = null;   // the name no longer fits
    const c = Object.values(SLOT_MAP).map(chipDef).find(c => c && c.scorer_slot === T.f.target_slot);
    if (T.f.target_slot && (!c || c.trade_slot !== T.f.slot)) T.f.target_slot = null;
    renderFilters(); };
  // static filter inputs: [data-f] = a key of T.f
  $$('#filters [data-f]').forEach(el => el.addEventListener(el.type === 'checkbox' ? 'change' : 'input', () => setField(el)));
  $$('.fsec-toggle').forEach(b => b.onclick = () => { const k = b.closest('.fsec').dataset.sec; T.open.has(k) ? T.open.delete(k) : T.open.add(k); applySections(); });
  $('#trade-form').onsubmit = e => { e.preventDefault(); T.running ? cancelSearch() : startSearch(); };
  $('#btn-clear').onclick = () => clearFilters();
  $('#btn-filters').onclick = () => showFilters($('#filters').hidden);
  $('#btn-add-group').onclick = () => { T.f = TF.addGroup(T.f); renderGroups(); $$('#stat-groups .sgroup').pop().querySelector('[data-gtype]').focus(); };
  $('#btn-mylevel').onclick = () => { const l = myLevel(); if (!l) { toast('No level yet', 'Sync your character first.', 'info', 3000); return; } T.f.req_level_max = l; renderFilters(); };
  $('#btn-typeit').onclick = () => setTypeit(!T.typeit, true);
  $('#sb-picked-x').onclick = () => { T.f.base_type = T.f.name = null; if (T.f.rarity === 'unique') T.f.rarity = 'any'; renderFilters(); $('#item-search').focus(); };
  $('#req-text').addEventListener('input', () => { clearTimeout(T.parseTimer); T.parseTimer = setTimeout(() => parseText(false), 450); });
  $('#req-text').addEventListener('keydown', async e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(T.parseTimer); if (await parseText(true)) startSearch(); } });
  $('#btn-copylink').onclick = async () => { try { const p = await backend.call('preview_query', {request: readForm()}); copy(p.link, 'Trade link copied'); } catch (e) { toast('Check the filters', e.message, 'error'); } };
  $('#btn-opensearch').onclick = async () => { try { const p = await backend.call('preview_query', {request: readForm()}); toast(await backend.call('open_link', {url: p.link}), '', 'ok', 3000); } catch (e) { toast('Check the filters', e.message, 'error'); } };
  $('#r-sort').onchange = e => { T.sort = e.target.value; renderResults(); };
  $('#f-sort').onchange = e => { T.f.sort = e.target.value; renderOpt(); };
  $('#r-hidefail').onchange = e => { T.hideFail = e.target.checked; renderResults(); };
  $('#r-onlyup').onchange = e => { T.onlyUp = e.target.checked; renderResults(); };
  $('#results').addEventListener('click', resultClick);
  menu($('#btn-fill'), $('#fill-menu'), renderFillMenu);
  menu($('#btn-recent'), $('#recent-menu'), () => loadRecent());
  typeahead($('#item-search'), $('#item-list'), itemMatches, pickItem, loadItems);
  $('#content').addEventListener('wheel', () => { T.userScrolled = true; }, {passive: true});
  $('#content').addEventListener('keydown', e => { if (['PageDown', 'ArrowDown', 'End', ' '].includes(e.key)) T.userScrolled = true; });
  showFilters(localStorage.getItem('tf.filtersHidden') !== '1', false);
  try { T.picker = await backend.call('slot_picker'); } catch (_) { T.picker = {chips: []}; }
  const last = S.state.settings.last_request;
  if (last) applyRequest(last); else renderFilters(true);
  if (!T.results) renderResults();
  loadPlan(); refreshBudget();
  clearInterval(T.budgetTimer); T.budgetTimer = setInterval(() => { if (S.page === 'trade' && !T.running) refreshBudget(); }, 4000);
}
function showFilters(on, save = true){
  $('#filters').hidden = !on; const b = $('#btn-filters'); b.textContent = on ? 'Hide filters' : 'Show filters'; b.setAttribute('aria-expanded', on);
  if (save) { try { localStorage.setItem('tf.filtersHidden', on ? '0' : '1'); } catch (_) {} }
}
function setTypeit(on, focus){
  T.typeit = on; $('#item-search').hidden = on; $('#req-text').hidden = !on; $('#sb-picked').hidden = on || !(T.f.base_type || T.f.name);
  const b = $('#btn-typeit'); b.textContent = on ? 'Search by item name' : 'Type it instead…'; b.setAttribute('aria-pressed', on);
  $('#parse-notes').hidden = !on || !$('#parse-notes').textContent;
  if (focus) (on ? $('#req-text') : $('#item-search')).focus();
}

/* ------------------------------ filters <-> T.f */
function setField(el){
  const k = el.dataset.f;
  T.f[k] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? (el.value === '' ? null : Number(el.value)) : el.value;
  updateCounts(); if (k === 'price_max' || k === 'currency') budgetConv();
}
/* Draws T.f into the form. autoOpen: sections with active filters open, empty ones close (after Clear, Fill, a recent search). */
function renderFilters(autoOpen){
  const f = T.f;
  $('#f-slot').value = f.slot;
  $('#f-sort').value = f.sort === 'best' ? 'best' : 'cheapest';
  $$('#filters [data-f]').forEach(el => { const v = f[el.dataset.f]; if (el.type === 'checkbox') el.checked = !!v; else el.value = v ?? ''; });
  const picked = f.name ? `${f.name}${f.base_type ? ' · ' + f.base_type : ''}` : f.base_type;
  const lvl = myLevel(); $('#btn-mylevel').textContent = lvl ? `Wearable at my level (${lvl})` : 'Wearable at my level';
  $('#sb-picked-text').textContent = picked || ''; $('#sb-picked').hidden = T.typeit || !picked;
  $('#item-search').placeholder = picked ? '' : 'Search items…';
  const tp = $('#target-pill');
  tp.hidden = !f.target_slot;
  if (f.target_slot) { tp.innerHTML = `vs your ${esc(f.target_slot)}<button type="button" class="x" aria-label="Stop comparing with your ${esc(f.target_slot)}" title="Score against the best slot instead">×</button>`;
    tp.querySelector('button').onclick = () => { T.f.target_slot = null; renderFilters(); }; }
  renderGroups();
  if (autoOpen) T.open = new Set(TF.openSections(f));
  updateCounts(); budgetConv();
}
function updateCounts(){
  const c = TF.sectionCounts(T.f);
  $$('.fsec').forEach(sec => { const k = sec.dataset.sec, n = c[k] || 0, badge = sec.querySelector('.count');
    badge.hidden = !n; badge.textContent = n; sec.querySelector('.fsec-toggle').setAttribute('aria-label', `${SEC_TITLES[k]}${n ? `, ${n} active` : ''}`); });
  applySections();
}
function applySections(){
  $$('.fsec').forEach(sec => { const on = T.open.has(sec.dataset.sec);
    sec.classList.toggle('open', on); sec.querySelector('.fsec-toggle').setAttribute('aria-expanded', on); sec.querySelector('.fsec-body').hidden = !on; });
}
function readForm(){ return TF.toRequest(T.f); }
function applyRequest(r, why){ T.f = TF.fromRequest(r, why); renderFilters(true); }

/* ------------------------------ stat filter groups */
function whyIcon(why, label){
  return `<button type="button" class="why-i" data-tip="${esc(why)}" aria-label="Why ${esc(label)}: ${esc(why)}">i</button>`;
}
function renderGroups(){
  const box = $('#stat-groups'), many = T.f.groups.length > 1;
  box.innerHTML = T.f.groups.map((g, gi) => {
    const n = gi + 1;
    const rows = g.stats.map((s, si) => { const d = statDef(s.key), on = s.enabled !== false, id = `${gi}:${si}`;
      return `<div class="srow${on ? '' : ' off'}"><input type="checkbox" ${on ? 'checked' : ''} data-on="${id}" aria-label="Use ${esc(d.label)}">
        <span class="sname"><span class="sname-t" title="${esc(d.label)}">${esc(d.label)}</span>${s.why ? whyIcon(s.why, d.label) : ''}</span>
        <input type="number" step="any" placeholder="min" value="${s.min ?? ''}" data-min="${id}" aria-label="${esc(d.label)} min">
        <input type="number" step="any" placeholder="max" value="${s.max ?? ''}" data-max="${id}" aria-label="${esc(d.label)} max">
        <button type="button" class="icon-x" data-rm="${id}" aria-label="Remove ${esc(d.label)}" title="Remove">×</button></div>`; }).join('');
    return `<div class="sgroup" role="group" aria-label="Stat group ${n}">
      <div class="sgroup-head"><select class="sel-sm" data-gtype="${gi}" aria-label="Stat group ${n} type">${TF.GROUP_TYPES.map(t => `<option value="${t}" ${t === g.type ? 'selected' : ''}>${t === 'and' ? 'And' : t === 'count' ? 'Count' : 'Not'}</option>`).join('')}</select>
        ${g.type === 'count' ? `<label class="cnt">at least <input type="number" min="1" value="${g.min ?? 1}" data-gmin="${gi}" aria-label="Stat group ${n}: at least how many"></label>` : ''}
        <span class="ghint">${GROUP_HINT[g.type]}</span>
        ${many ? `<button type="button" class="link-btn danger" data-grm="${gi}" aria-label="Remove stat group ${n}">Remove group</button>` : ''}</div>
      ${rows}
      <div class="add-stat"><input type="text" placeholder="+ Add Stat Filter" data-add="${gi}" aria-label="Add a stat filter to group ${n}" role="combobox" aria-expanded="false" aria-controls="stat-ta-${gi}" aria-autocomplete="list">
        <ul class="typeahead" id="stat-ta-${gi}" role="listbox" aria-label="Stats" hidden></ul></div></div>`; }).join('');
  const at = el => el.split(':').map(Number);
  $$('[data-on]', box).forEach(c => c.onchange = () => { const [g, s] = at(c.dataset.on); T.f.groups[g].stats[s].enabled = c.checked; c.closest('.srow').classList.toggle('off', !c.checked); updateCounts(); });
  $$('[data-min]', box).forEach(i => i.oninput = () => { const [g, s] = at(i.dataset.min); T.f.groups[g].stats[s].min = i.value === '' ? null : Number(i.value); });
  $$('[data-max]', box).forEach(i => i.oninput = () => { const [g, s] = at(i.dataset.max); T.f.groups[g].stats[s].max = i.value === '' ? null : Number(i.value); });
  $$('[data-rm]', box).forEach(b => b.onclick = () => { const [g, s] = at(b.dataset.rm); T.f = TF.removeStat(T.f, g, s); renderGroups(); updateCounts(); $(`[data-add="${g}"]`).focus(); });
  $$('[data-gtype]', box).forEach(s => s.onchange = () => { T.f = TF.setGroupType(T.f, +s.dataset.gtype, s.value); renderGroups(); $(`[data-gtype="${s.dataset.gtype}"]`).focus(); });
  $$('[data-gmin]', box).forEach(i => i.oninput = () => { T.f.groups[+i.dataset.gmin].min = i.value === '' ? null : Number(i.value); });
  $$('[data-grm]', box).forEach(b => b.onclick = () => { T.f = TF.removeGroup(T.f, +b.dataset.grm); renderGroups(); updateCounts(); });
  $$('[data-add]', box).forEach(inp => { const gi = +inp.dataset.add;
    typeahead(inp, inp.nextElementSibling, q => statMatches(q, gi), it => { T.f = TF.addStat(T.f, gi, it.key); renderGroups(); updateCounts();
      const rows = $$(`[data-min^="${gi}:"]`); if (rows.length) rows[rows.length - 1].focus(); }); });
}
function statMatches(q, gi){
  const have = new Set(T.f.groups[gi].stats.map(s => s.key)), common = slotDef().stats || [];
  const pool = S.state.stats.filter(s => !have.has(s.key));
  const items = q ? pool.filter(s => (s.label + ' ' + (s.short || '') + ' ' + s.key.replace(/_/g, ' ')).toLowerCase().includes(q))
                      .sort((a, b) => (common.includes(b.key) - common.includes(a.key)))
                  : pool.filter(s => common.includes(s.key));
  return items.map(s => ({key: s.key, html: `${esc(s.label)}${common.includes(s.key) ? '<span class="dim"> · common here</span>' : ''}`}));
}
/* ensure a minimum in the first And group (the "keep res capped" fix button) */
function ensureMin(key, min, why){
  let gi = T.f.groups.findIndex(g => g.type === 'and'); if (gi < 0) { T.f = TF.addGroup(T.f, 'and'); gi = T.f.groups.length - 1; }
  const have = T.f.groups[gi].stats.find(s => s.key === key);
  if (have) { have.min = Math.max(have.min || 0, min); have.enabled = true; } else T.f.groups[gi].stats.push({key, min, max: null, enabled: true, why});
}

/* ------------------------------ typeahead + menus (shared) */
function typeahead(inp, list, source, pick, onFirstFocus){
  let idx = 0, items = [];
  const mark = () => { $$('li[data-i]', list).forEach((li, i) => { li.classList.toggle('on', i === idx); li.setAttribute('aria-selected', i === idx); });
    inp.setAttribute('aria-activedescendant', items.length ? `${list.id}-o${idx}` : ''); };
  const hide = () => { list.hidden = true; inp.setAttribute('aria-expanded', 'false'); inp.removeAttribute('aria-activedescendant'); };
  const show = async () => {
    if (onFirstFocus) { await onFirstFocus(); onFirstFocus = null; }
    const q = inp.value.trim().toLowerCase();
    items = source(q).slice(0, 10); idx = 0;
    if (!items.length && !q) { hide(); return; }
    list.innerHTML = items.map((it, i) => `<li role="option" id="${list.id}-o${i}" data-i="${i}">${it.html}</li>`).join('') || '<li class="dim" role="option" aria-disabled="true">No match</li>';
    list.hidden = false; inp.setAttribute('aria-expanded', 'true'); mark();
    $$('li[data-i]', list).forEach(li => li.onmousedown = e => { e.preventDefault(); choose(+li.dataset.i); });
  };
  const choose = i => { const it = items[i]; if (!it) return; inp.value = ''; hide(); pick(it); };
  inp.addEventListener('focus', show); inp.addEventListener('input', show); inp.addEventListener('blur', () => setTimeout(hide, 120));
  inp.addEventListener('keydown', e => {
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !list.hidden && items.length) { e.preventDefault(); idx = (idx + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length; mark(); }
    else if (e.key === 'Enter' && inp.value.trim() && !list.hidden) { e.preventDefault(); if (items[idx]) choose(idx); }   // empty box: Enter searches
    else if (e.key === 'Escape' && !list.hidden) { e.stopPropagation(); hide(); }
  });
}
const MENUS = [];
function menu(btn, box, onOpen){
  const close = (focusBtn) => { box.hidden = true; btn.setAttribute('aria-expanded', 'false'); if (focusBtn) btn.focus(); };
  const open = async () => { MENUS.forEach(m => m.close()); if (onOpen) await onOpen(); box.hidden = false; btn.setAttribute('aria-expanded', 'true');
    const first = box.querySelector('[role=menuitem]:not([aria-disabled=true])'); if (first) first.focus(); };
  btn.onclick = () => box.hidden ? open() : close();
  box.addEventListener('keydown', e => {
    const items = $$('[role=menuitem]', box), i = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]; if (n) n.focus(); }
    else if (e.key === 'Escape') { e.stopPropagation(); close(true); }
    else if (e.key === 'Tab') close();
  });
  box.addEventListener('click', e => { if (e.target.closest('[role=menuitem]')) close(); });
  document.addEventListener('mousedown', e => { if (!box.hidden && !box.contains(e.target) && !btn.contains(e.target)) close(); });
  MENUS.push({close, isOpen: () => !box.hidden});
}
function closeMenus(){ const open = MENUS.filter(m => m.isOpen()); open.forEach(m => m.close()); return open.length > 0; }

/* ------------------------------ item search (base types + unique names) */
async function loadItems(){ if (T.items) return; try { T.items = await backend.call('item_names'); } catch (_) { T.items = {bases: [], uniques: []}; } }
function itemSlot(){ const it = T.items && (T.f.name ? T.items.uniques.find(u => u.name === T.f.name) : T.items.bases.find(b => b.name === T.f.base_type)); return it ? it.slot : null; }
function itemMatches(q){
  if (!q || !T.items) return [];
  const score = n => { const l = n.toLowerCase(); return l.startsWith(q) ? 0 : l.includes(' ' + q) ? 1 : l.includes(q) ? 2 : 9; };
  const u = T.items.uniques.map(x => ({...x, kind: 'unique', s: score(x.name)})), b = T.items.bases.map(x => ({...x, kind: 'base', s: score(x.name)}));
  return [...u, ...b].filter(x => x.s < 9).sort((a, c) => a.s - c.s || (a.kind === 'unique' ? -1 : 1) - (c.kind === 'unique' ? -1 : 1) || a.name.localeCompare(c.name))
    .map(x => ({...x, html: `<span class="${x.kind === 'unique' ? 'rar-u' : ''}">${esc(x.name)}</span> <span class="dim">${x.kind === 'unique' ? 'Unique · ' + esc(x.base) : esc(slotDef(x.slot).label)}</span>`}));
}
function pickItem(it){
  if (it.kind === 'unique') { T.f.name = it.name; T.f.base_type = it.base || null; T.f.rarity = 'unique'; }
  else { T.f.base_type = it.name; T.f.name = null; if (T.f.rarity === 'unique') T.f.rarity = 'any'; }
  if (T.f.slot !== it.slot) { T.f.slot = it.slot; T.f.target_slot = null; }
  renderFilters(); updateCounts();
}

/* ------------------------------ fill from my build */
function renderFillMenu(){
  const p = T.picker || {chips: []}, m = $('#fill-menu'), bl = p.blockers || [];
  const note = bl.length ? `<div class="menu-note"><b>${bl.length} blocker${bl.length > 1 ? 's' : ''}</b>${bl.map(b => `<div>${esc(b)}</div>`).join('')}</div>` : '';
  m.innerHTML = note + (p.chips.length ? p.chips.map(c => {
    const sub = c.disabled || (c.current ? c.current : 'empty slot');
    const tip = c.disabled || ((c.current ? 'Now: ' + c.current : 'Empty slot') + (c.badge ? '. ' + c.badge.title : ''));
    return `<button type="button" role="menuitem" class="menu-item" data-chip="${c.key}" ${c.disabled ? 'aria-disabled="true"' : ''} aria-label="${esc(c.label + ': ' + tip)}" title="${esc(tip)}">
      <span class="mi-main">${esc(c.label)}${c.badge ? `<i class="badge b-${c.badge.kind}" aria-hidden="true">${esc(c.badge.text)}</i>` : ''}</span><span class="mi-sub">${esc(sub)}</span></button>`; }).join('')
    : `<div class="menu-note">${p.has_build === false ? 'Paste your PoB code (Sync character) to fill filters from your build.' : 'No build data.'}</div>`);
  $$('[data-chip]', m).forEach(b => b.onclick = () => fillFromBuild(b.dataset.chip));
}
function fillFromBuild(key){
  const c = chipDef(key); if (!c) return;
  if (c.disabled) { toast(c.label, c.disabled, 'info', 4000); return; }
  const prev = TF.clone(T.f);
  T.f = TF.fillFromChip(T.f, c, myLevel()); renderFilters(true);
  if (S.page === 'trade') $('#btn-fill').focus();                  // the menu item that had focus is gone
  const n = T.f.groups.reduce((a, g) => a + g.stats.length, 0);
  toast(`Filled from your ${c.label}`, `${n} stat filter${n === 1 ? '' : 's'}. Point at ⓘ to see why.`, 'info', 6000, 'fill',
    {label: 'Undo', fn: () => { T.f = prev; renderFilters(true); }});
}
function pickChipByScorer(slot){ const k = slotKey(slot); if (k) fillFromBuild(k); }

/* ------------------------------ Clear */
async function clearFilters(){
  const wasRunning = T.running;
  if (wasRunning) await cancelSearch();               // never leave a search running for filters that are gone
  const {filters, undo} = TF.clear(T.f);
  const undoText = $('#req-text').value;
  T.f = filters; $('#req-text').value = ''; $('#item-search').value = ''; $('#parse-notes').textContent = ''; $('#parse-notes').hidden = true;
  renderFilters(true);
  toast('Filters cleared', wasRunning ? 'The running search was cancelled first. Results stay until your next search.' : '', 'info', 8000, 'clear',
    {label: 'Undo', fn: () => { T.f = undo; $('#req-text').value = undoText; renderFilters(true); }});
}

/* ------------------------------ quick request ("Type it instead…") */
async function parseText(fromEnter){
  const text = $('#req-text').value.trim(), notes = $('#parse-notes');
  if (!text) { notes.textContent = ''; notes.hidden = true; return fromEnter; }
  try { const r = await backend.call('parse_request', {text, base: readForm()}); applyRequest(r.request);
    const st = r.request.stats.map(s => statDef(s.key).short + (s.min != null ? ' ' + s.min + '+' : '')).join(', ');
    const price = r.request.max_price != null ? ` · ≤ ${r.request.max_price} ${({divine: 'div', chaos: 'chaos', exalted: 'ex only'})[r.request.currency] || 'ex'}` : '';
    notes.innerHTML = `<span class="ok-mark">✓</span> ${esc(slotDef().label)}${r.request.target_slot ? ' (' + esc(r.request.target_slot) + ')' : ''}: ${esc(st || 'any stats')}${esc(price)}${r.notes.length ? ` <span class="dim">· ${esc(r.notes.join(' '))}</span>` : ''}${fromEnter ? '' : ' <span class="dim">· Enter to search</span>'}`;
    notes.hidden = false; return true; }
  catch (e) { notes.textContent = e.message; notes.hidden = false; return false; }
}
function budgetConv(){
  const v = parseFloat(T.f.price_max), cur = T.f.currency, r = S.state.rates || {};
  let t = '';
  if (v > 0 && r.divine) {
    const ex = cur === 'divine' ? v * r.divine : cur === 'chaos' ? v * (r.chaos || 0) : v;
    t = cur === 'divine' ? `≈ ${fmt(ex)} ex` : ex >= r.divine * 0.5 ? `≈ ${fmt(ex / r.divine, 1)} div` : (cur === 'chaos' ? `≈ ${fmt(ex, 1)} ex` : '');
  }
  $('#budget-conv').textContent = t;
}

/* ------------------------------ search, cancel, load more */
async function startSearch(){
  closeMenus();
  const req = readForm();
  let r; try { r = await backend.call('start_search', {request: req}); } catch (e) { toast('Check the filters', e.message, 'error'); return; }
  T.job = T.lastJob = r.job_id; T.autoMore = false; S.open.clear(); setRunning(true, 'Starting…');
  if (!T.results || T.results._job !== r.job_id) $('#results').innerHTML = '<div class="result-list">' + '<div class="skeleton"></div>'.repeat(3) + '</div>';
  pollJob();
}
async function loadMore(){
  if (T.running || !T.lastJob) return;
  try { await backend.call('load_more', {job_id: T.lastJob}); } catch (e) { toast('Could not load more', e.message, 'warn'); return; }
  T.job = T.lastJob; setRunning(true, 'Loading more…'); pollJob();
}
async function cancelSearch(){
  if (!T.job) return;
  const id = T.job; T.job = null;
  let st; try { st = await backend.call('cancel_search', {job_id: id}); } catch (_) { st = {state: 'cancelled', message: 'Search cancelled'}; }
  finishJob(st);
}
function setRunning(on, msg){
  T.running = on;
  const b = $('#btn-search'); b.classList.toggle('btn-gold', !on); b.classList.toggle('btn-stop', on);
  b.querySelector('span').textContent = on ? 'Cancel' : 'Search'; b.querySelector('kbd').textContent = on ? 'Esc' : 'Enter';
  b.title = on ? 'Stop this search (Esc)' : 'Search the trade site and score every listing against your build (Enter)';
  $('#search-status').hidden = !on; if (on) { $('#search-status-text').textContent = msg || ''; $('#search-countdown').hidden = true; $('#search-status').classList.remove('wait'); }
}
async function pollJob(){
  if (!T.job) return;
  const id = T.job;
  let j; try { j = await backend.call('job_status', {job_id: id}); } catch (e) { j = {state: 'error', error: e.message}; }
  if (T.job !== id) return;                                   // cancelled or replaced meanwhile
  if (j.budget) showBudget(j.budget);
  if (j.state === 'running') {
    const waiting = j.wait_s != null && j.wait_s >= 1, bar = $('#search-status'), cd = $('#search-countdown');
    $('#search-status-text').textContent = waiting ? j.message.replace(/,? (?:waiting|in) \d+s$/, '') : j.message;   // the pill shows the countdown
    bar.classList.toggle('wait', waiting && ['retry', 'penalty'].includes(j.wait_reason));
    cd.hidden = !waiting; if (waiting) cd.textContent = `${Math.ceil(j.wait_s)}s`;
    if (j.result && j.result.rows && j.result.rows.length && (!T.results || T.results.fetched < j.result.fetched)) { T.results = {...j.result, _job: id}; renderResults(); }
    setTimeout(pollJob, 300); return;
  }
  T.job = null; finishJob(j);
}
function finishJob(j){
  setRunning(false);
  if (j.budget) showBudget(j.budget);
  if (j.state === 'error') { renderSearchError(j); return; }
  if (j.state === 'cancelled') {
    T.results = j.result ? {...j.result, cancelled: true, _job: j.id} : {cancelled: true, rows: [], none: true, _job: j.id};
    renderResults(); return;
  }
  if (j.state === 'done' && j.result) {
    T.results = {...j.result, _job: j.id}; renderResults();
    if (j.result.caps_added && j.result.caps_added.length) toast('Kept your res capped', 'Added ' + j.result.caps_added.map(a => a.label).join(', '), 'info', 4000);
  }
}
async function refreshBudget(){ try { showBudget(await backend.call('trade_budget')); } catch (_) {} }
function showBudget(b){
  T.budget = b;
  const lvl = b.level || 'ok', txt = b.text || '';
  const bp = $('#budget-pill'); if (!bp) return;
  bp.innerHTML = `<span class="meter m-${lvl}" aria-hidden="true"><i></i><i></i><i></i></span><span>${esc(txt)}</span>`;
  bp.title = `Trade-site limits, tracked from its rate-limit headers. PoeGoat stays under 80% of every window.${b.queued ? `\n${b.queued} request(s) queued` : ''}`;
  bp.setAttribute('aria-label', 'Trade budget: ' + txt);
}
function renderSearchError(j){
  const hints = {cloudflare: 'Switch to the sign-in window, finish the Cloudflare check, then search again.', auth: 'Open the sign-in window and sign in to pathofexile.com.',
    transport: 'Make sure the sign-in window is open on www.pathofexile.com.', rate_limit: 'PoeGoat paused to protect your account. Wait for the pause to end; your last results are cached.',
    query: 'Remove a stat or check the league in Settings.', input: 'Check the filters.'};
  T.results = null; $('#res-tools').hidden = true; $('#res-count').textContent = '';
  $('#results').innerHTML = errorCard('Search failed', j.error, hints[j.error_kind] || 'Try again in a moment.', j.error_kind === 'auth' || j.error_kind === 'transport' || j.error_kind === 'cloudflare');
}
function errorCard(title, msg, hint = '', signinBtn = false){
  return `<div class="error-card"><h3>${esc(title)}</h3><div>${esc(msg)}</div>${hint ? `<div class="fine" style="color:var(--muted)">${esc(hint)}</div>` : ''}
    ${signinBtn ? '<div style="margin-top:10px"><button class="btn btn-sm" onclick="openSignin()">Open sign-in window</button></div>' : ''}</div>`;
}

/* ------------------------------ results: tooltip-shaped listings */
function scoreClass(s){ if (s == null) return 's-none'; if (s < 3.5) return 's-bad'; if (s < 4.75) return 's-low'; if (s < 5.75) return 's-mid'; if (s < 7) return 's-good'; return 's-great'; }
const VERDICT_SHORT = {'clear upgrade': 'UPGRADE+', 'upgrade': 'UPGRADE', 'sidegrade': 'SIDE', 'downgrade': 'WORSE', 'hard fail': 'FAIL'};
const CURRENCY = {exalted: 'Exalted', divine: 'Divine', chaos: 'Chaos'};
function sortedRows(r){
  let rows = r.rows.slice();
  if (T.hideFail) rows = rows.filter(x => x.caps !== 'fail' && !(x.filter_mismatch || []).length);
  if (T.onlyUp) rows = rows.filter(x => x.score != null && x.score > 5);
  const px = x => x.price_ex == null ? Infinity : x.price_ex;
  if (T.sort === 'price') rows.sort((a, b) => px(a) - px(b) || (b.score || 0) - (a.score || 0));
  else if (T.sort === 'value') rows.sort((a, b) => ((b.score || 0) / Math.max(px(b), 0.5)) - ((a.score || 0) / Math.max(px(a), 0.5)));
  return rows;
}
/* "Optimising for: Phys dmg % ×1.8, …" under the results bar (Best for my build). Click to open; each weight is
   editable (your edits go on top of the build's weights on the next search). */
function renderOpt(){
  const box = $('#opt-line'), r = T.results, w = r && r.weights;
  if (T.f.sort !== 'best' || !w) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  if (!w.active) { box.innerHTML = `<div class="opt-note">${esc(w.note || 'Sorted by price.')}</div>`; return; }
  const mine = Object.fromEntries((T.f.weights || []).map(x => [x.key, x.weight]));
  const items = w.weights.slice();
  Object.keys(mine).forEach(k => { if (!items.some(x => x.key === k)) items.push({key: k, weight: mine[k], short: statDef(k).short}); });
  const val = x => mine[x.key] ?? x.weight, edited = Object.keys(mine).length > 0;
  const top = items.filter(x => val(x) > 0).sort((a, b) => val(b) - val(a));
  const sum = top.slice(0, 5).map(x => `<b>${esc(x.short || statDef(x.key).short)}</b> ×${fmt(val(x), 2)}`).join(', ') + (top.length > 5 ? `, +${top.length - 5} more` : '');
  const why = w.why || {};
  const rows = items.map(x => `<label class="ow-row${mine[x.key] != null ? ' edited' : ''}"><span class="ow-name">${esc(x.short || statDef(x.key).short)}${why[x.key] ? whyIcon(why[x.key], x.short || x.key) : ''}</span>
      <input type="number" min="0" max="100" step="0.1" value="${val(x)}" data-wkey="${esc(x.key)}" aria-label="Weight for ${esc(x.label || statDef(x.key).label)}"></label>`).join('');
  const minNote = w.min ? `Listings must reach at least <b>${fmt(w.min, 0)}</b>${w.auto_min && w.current ? ` (half of your ${esc(w.current)})` : ''}. ` : '';
  box.innerHTML = `<details class="opt" ${T.optOpen ? 'open' : ''}><summary><span class="opt-k">Optimising for:</span> ${sum} <span class="dim">· from ${esc(w.source_label)}</span>${edited ? ' <span class="tag tag-muted">edited</span>' : ''}</summary>
    <div class="opt-body"><div class="ow-grid">${rows}</div>
      <div class="opt-foot"><span class="fine">${minNote}${w.note ? esc(w.note) + ' ' : ''}Weights: 1 = an average stat of this search. 0 ignores a stat.</span>
        <span class="foot-btns">${edited ? '<button type="button" class="link-btn" id="opt-reset">Reset to my build</button>' : ''}<button type="button" class="btn btn-sm btn-gold" id="opt-apply"${edited ? '' : ' disabled'}>Search again</button></span></div></div></details>`;
  const d = $('details', box); d.ontoggle = () => { T.optOpen = d.open; };
  $$('[data-wkey]', box).forEach(inp => inp.onchange = () => { T.f = TF.setWeight(T.f, inp.dataset.wkey, inp.value); renderOpt(); });
  if ($('#opt-reset', box)) $('#opt-reset', box).onclick = () => { T.f.weights = []; renderOpt(); };
  $('#opt-apply', box).onclick = () => startSearch();
}
function renderResults(){
  const box = $('#results'), r = T.results, tools = $('#res-tools'), cnt = $('#res-count');
  renderOpt();
  tools.hidden = !(r && r.rows && r.rows.length);
  if (!r) { cnt.textContent = '';
    box.innerHTML = `<div class="empty"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/></svg><h3>Search like on the trade site</h3>
    <p>Type an item name or pick a category, add stat filters (or <b>Fill from my build</b>), then <b>Search</b> (Enter).<br>Every listing gets a 0–10 score against your build.</p></div>`; return; }
  if (r.none) { cnt.textContent = ''; box.innerHTML = `<div class="banner b-cancel"><span><b>Search cancelled.</b> Nothing was scored yet. Change the filters or press <b>Search</b> to try again.</span></div>`; return; }
  const banners = [];
  if (r.cancelled) banners.push(`<div class="banner b-cancel"><span><b>Search cancelled.</b> Showing the ${r.shown} listing${r.shown === 1 ? '' : 's'} already scored.</span>${r.can_load_more ? '<button type="button" class="btn btn-sm" id="btn-more2">Load more</button>' : ''}</div>`);
  if (r.cap_fix) banners.push(`<div class="banner b-bad"><span>${esc(r.cap_fix.text)}</span><button type="button" class="btn btn-sm btn-gold" id="btn-capfix">Add ${esc(r.cap_fix.stats.map(s => s.label).join(', '))} and search</button></div>`);
  else if (r.caps_added && r.caps_added.length) banners.push(`<div class="banner b-info" title="${esc(r.caps_added.map(a => a.label + ': ' + a.why).join('\n'))}">Keeping your res capped: added <b>${esc(r.caps_added.map(a => a.label).join(', '))}</b> (vs your ${esc(r.caps_added[0].slot)}).</div>`);
  if (!r.rows.length) {
    cnt.innerHTML = `Showing 0 of ${fmt(r.total)}`;
    const hints = (r.zero_hints || []).slice(0, 4).map(h => `<li>${esc(h)}</li>`).join('');
    box.innerHTML = banners.join('') + `<div class="empty"><h3>${r.total ? 'Nothing within budget' : 'No listings matched'}</h3><p>${r.total ? `The site found ${fmt(r.total)}, but none within your budget. Raise the price or set the currency to "Exalted Orb Equivalent".` : 'Loosen one filter at a time, most likely culprit first:'}</p>${hints ? `<ul class="hint-list">${hints}</ul>` : ''}<p class="dim">Or open the search on the trade site to browse it yourself.</p></div>`;
    wireBanners(box); return;
  }
  const rows = sortedRows(r), hidden = r.rows.length - rows.length;
  const slots = new Set(r.rows.map(x => x.scored_slot).filter(Boolean));
  const meta = [r.cached ? '<span class="tag tag-muted" title="From the last 5 minutes: no requests made">cached</span>' : '',
    slots.size === 1 ? `scored against your ${esc([...slots][0])}` : '', r.over_budget_dropped ? `${r.over_budget_dropped} over budget hidden` : '',
    r.unreadable ? `${r.unreadable} unreadable` : '', r.build_loaded ? '' : '<b>no build loaded</b>'].filter(Boolean).join(' · ');
  cnt.innerHTML = `Showing <b>${rows.length}</b> of ${fmt(r.total)}${meta ? ` <span class="dim">· ${meta}</span>` : ''}`;
  $('#r-sort').value = T.sort; $('#r-hidefail').checked = T.hideFail; $('#r-onlyup').checked = T.onlyUp;
  const more = r.can_load_more ? `<button type="button" class="btn load-more" id="btn-more">Load ${Math.min(10, r.available - r.fetched)} more <span class="dim">(${r.fetched + 1}–${Math.min(r.fetched + 10, r.available)} of ${fmt(r.total)})</span></button><div id="more-sentinel"></div>`
    : (r.fetched >= r.cap && r.total > r.fetched ? `<div class="fine center">Showing the ${r.sort === 'best' ? 'best' : 'cheapest'} ${r.fetched} of ${fmt(r.total)}. Narrow the stats, or raise <b>Results per search</b> in Settings.</div>` : '');
  box.innerHTML = banners.join('') + `<div class="result-list">${rows.map(resultCard).join('')}</div>
    ${hidden ? `<div class="fine center">${hidden} hidden by Hide failing / Only upgrades · <button type="button" class="link-btn" id="r-showall">show all</button></div>` : ''}${more}`;
  if ($('#r-showall')) $('#r-showall').onclick = () => { T.hideFail = T.onlyUp = false; renderResults(); };
  if ($('#btn-more')) { $('#btn-more').onclick = loadMore; watchMore(); }
  if ($('#btn-more2')) $('#btn-more2').onclick = loadMore;
  wireBanners(box);
}
/* One handler for every card: buttons do their thing; a click anywhere else on the card (header, mods,
   strip, price column, empty space) opens or closes "Why". Selecting text doesn't toggle. */
async function resultClick(e){
  const card = e.target.closest('.result'); if (!card) return;
  const id = card.dataset.id, act = e.target.closest('[data-act]');
  if (act) { e.stopPropagation(); const row = T.results.rows.find(x => x.listing_id === id); if (!row) return;
    if (act.dataset.act === 'open') { try { toast(await backend.call('open_link', {url: row.open_link}), 'Click Travel to Hideout there yourself.', 'ok', 3500); } catch (err) { toast('Could not open', err.message, 'error'); } }
    else if (act.dataset.act === 'plan') addToPlan(row);
    else if (act.dataset.act === 'copy') copy(row.open_link, 'Listing link copied');
    else if (act.dataset.act === 'why') toggleRow(card);
    return; }
  if (e.target.closest('.why, a, input, select, textarea, button')) return;
  const sel = window.getSelection && String(window.getSelection()); if (sel && sel.trim()) return;
  toggleRow(card);
}
function wireBanners(box){
  const b = $('#btn-capfix', box); if (!b) return;
  b.onclick = () => { const fix = T.results.cap_fix;
    fix.stats.forEach(s => ensureMin(s.key, s.min, `keeps your ${s.key.replace('_res', '')} res capped (${fix.slot})`));
    renderFilters(true); startSearch(); };
}
function watchMore(){
  const s = $('#more-sentinel'); if (!s || !window.IntersectionObserver) return;
  const io = new IntersectionObserver(es => { if (es.some(x => x.isIntersecting) && T.userScrolled && !T.running && !T.autoMore) { T.autoMore = true; io.disconnect(); loadMore(); } }, {root: $('#content'), rootMargin: '0px 0px 120px 0px'});
  io.observe(s);
}
function toggleRow(card){
  const id = card.dataset.id; if (S.open.has(id)) S.open.delete(id); else S.open.add(id);
  const on = S.open.has(id); card.classList.toggle('open', on); card.querySelector('.why').hidden = !on;
  const b = card.querySelector('.why-btn'); b.setAttribute('aria-expanded', on); b.querySelector('span').textContent = on ? 'Hide why' : 'Why';
}
function listedAgo(iso){ const t = Date.parse(iso || ''); return isNaN(t) ? '' : ago(t / 1000); }
function resultCard(x, i){
  const open = S.open.has(x.listing_id), r = S.state.rates || {}, rar = String(x.rarity || '').toLowerCase();
  const cur = CURRENCY[x.price_currency] || x.price_currency || '';
  const price = x.price_amount != null ? `<b>${fmt(x.price_amount, 2)}</b> × ${esc(cur)}` : '<span class="dim">no price</span>';
  const eq = x.price_ex != null && x.price_currency !== 'exalted' ? `≈ ${fmt(x.price_ex, 0)} ex` : (x.price_ex != null && r.divine && x.price_ex >= r.divine * 0.5 ? `≈ ${fmt(x.price_ex / r.divine, 1)} div` : '');
  const deltas = (x.deltas || []).slice(0, 3).map(d => { const neg = /^[-−]/.test(d); return `<span class="chip-delta ${neg ? 'n' : 'p'}">${esc(d.replace(/^-/, '−'))}</span>`; }).join('');
  const caps = x.caps === 'fail' ? `<span class="caps fail" title="${esc(x.fails.join('; '))}">✗ ${esc(x.fails[0] || 'breaks a cap')}</span>` : x.caps === 'ok' ? '<span class="caps ok">res capped ✓</span>' : '';
  const mism = (x.filter_mismatch || []).length ? `<span class="tag tag-bad" title="${esc(x.filter_mismatch.join('; '))}">doesn't match filter</span>` : '';
  const vs = x.replaces ? `<span class="vs">vs <b>${esc(x.replaces.split(':')[0])}</b>${x.replaces.includes(':') ? ': ' + esc(x.replaces.split(':').slice(1).join(':').trim().replace(/\s*\(.*\)$/, '')) : ''}</span>` : (x.score == null ? `<span class="vs">${esc(x.summary || 'not scored')}</span>` : '');
  const secs = (x.mod_sections && x.mod_sections.length ? x.mod_sections : [{kind: 'explicit', lines: (x.mods || []).map(m => ({text: m, tag: ''}))}])
    .map(s => `<div class="tip-sec k-${esc(s.kind)}">${s.lines.map(l => `<div>${esc(l.text)}${l.tag && l.tag !== s.kind ? ` <span class="mtag">${esc(l.tag)}</span>` : ''}</div>`).join('')}</div>`).join('');
  const props = [x.ilvl ? `Item Level: <b>${x.ilvl}</b>` : '', x.req_level ? `Requires Level <b>${x.req_level}</b>` : ''].filter(Boolean).join('<span class="sep">·</span>');
  const reasons = (x.reasons || []).map(t => { const m = t.match(/→\s*([+-]\d+(?:\.\d+)?)\s*$/); const d = m ? parseFloat(m[1]) : null;
    const cls = /^(FAIL:|Doesn't match filter)/.test(t) ? 'fail' : /^Fix:/.test(t) ? 'fix' : /^(Compared with|Your .* slot is empty|Note:|Not scored)/.test(t) ? 'head' : d > 0 ? 'pos' : d < 0 ? 'neg' : '';
    const text = m ? t.slice(0, m.index).trim() : t;
    return `<li class="${cls}"><span>${esc(text)}</span>${m ? `<span class="delta ${d > 0 ? 'p' : d < 0 ? 'n' : ''}">${d > 0 ? '+' : ''}${d.toFixed(2)}</span>` : ''}</li>`; }).join('');
  const wid = 'why-' + i;
  return `<article class="result rar-${esc(rar || 'none')}${open ? ' open' : ''}${mism ? ' mismatch' : ''}${x.caps === 'fail' ? ' failing' : ''}" data-id="${esc(x.listing_id)}" aria-label="${esc(x.name || x.base)}">
    <div class="strip"><span class="strip-main">
      <span class="score score-xs ${scoreClass(x.score)}" title="${esc(x.verdict || 'not scored')}">${x.score == null ? '–' : x.score.toFixed(1)}</span>
      <span class="verdict-s">${esc(VERDICT_SHORT[x.verdict] || (x.score == null ? 'N/A' : ''))}</span>
      ${vs}${deltas ? `<span class="deltas">${deltas}</span>` : ''}${caps}${mism}</span>
      <button type="button" class="why-btn" data-act="why" aria-expanded="${open}" aria-controls="${wid}"><span>${open ? 'Hide why' : 'Why'}</span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>
    </div>
    <div class="card">
      <div class="tip">
        <div class="tip-head">${x.name ? `<div class="tip-name">${esc(x.name)}</div>` : ''}<div class="tip-base">${esc(x.base)}</div></div>
        ${props ? `<div class="tip-props">${props}</div>` : ''}
        ${secs}
        ${x.corrupted ? '<div class="tip-corrupt">Corrupted</div>' : ''}
      </div>
      <div class="offer">
        <div class="ask-label">Asking price</div><div class="ask">${price}</div>${eq ? `<div class="eq">${eq}</div>` : ''}
        <div class="listed">${x.indexed ? 'Listed ' + esc(listedAgo(x.indexed)) : ''}${x.seller ? `<span class="seller">${esc(x.seller)}</span>` : ''}</div>
        <div class="offer-btns"><button type="button" class="btn btn-sm btn-gold" data-act="open" title="Open this listing's search on the trade site">Open on trade site</button>
          <span class="offer-sub"><button type="button" class="btn btn-sm" data-act="plan" title="Add to the what-if plan: checks caps, attributes and Spirit with your other planned changes">+ Plan</button>
          <button type="button" class="btn btn-sm btn-ghost" data-act="copy" title="Copy the listing's trade link">Copy</button></span></div>
      </div>
    </div>
    <div class="why" id="${wid}" ${open ? '' : 'hidden'}><h4 class="label">Why ${x.score == null ? 'unscored' : x.score.toFixed(1) + '/10'}</h4><ul class="reasons">${reasons}</ul></div>
  </article>`;
}

/* ------------------------------ recent searches ("Recent ▾") */
async function loadRecent(){
  try { T.recent = await backend.call('recent_searches'); } catch (_) { T.recent = []; }
  const box = $('#recent-menu');
  box.innerHTML = T.recent.length ? T.recent.map((x, i) => `<button type="button" role="menuitem" class="menu-item" data-recent="${i}" title="Run again${x.cached ? ' (cached: no requests)' : ''}">
      <span class="mi-main">${esc(x.label)}</span><span class="mi-sub">${x.cached ? 'cached · ' : ''}${ago(x.at)}</span></button>`).join('')
    : '<div class="menu-note">No searches yet.</div>';
  $$('[data-recent]', box).forEach(b => b.onclick = () => { applyRequest(T.recent[+b.dataset.recent].request); startSearch(); });
}

/* ---------------------------------------------------------------- what-if plan tray */
const SHEET_ROWS = [['life', 'Life', ''], ['defence', 'Armour/evasion', ''], ['fire_res', 'Fire res', '%'], ['cold_res', 'Cold res', '%'],
  ['light_res', 'Lightning res', '%'], ['chaos_res', 'Chaos res', '%'], ['str', 'Strength', ''], ['dex', 'Dexterity', ''], ['int', 'Intelligence', ''],
  ['spirit', 'Spirit', ''], ['mana', 'Mana', '']];
S.plan = null; S.planOpen = true;
async function loadPlan(){ try { S.plan = await backend.call('plan'); renderPlan(); } catch (_) {} }
async function addToPlan(row){
  try { S.plan = await backend.call('plan_add_listing', {listing_id: row.listing_id}); S.planOpen = true; renderPlan();
    const r = S.plan.result; toast('Added to plan', r ? (r.ok ? `Plan score ${r.score.toFixed(1)} · caps and requirements OK` : `${r.blocking} violation(s): see the Plan tray`) : '', r && !r.ok ? 'warn' : 'ok', 4000); }
  catch (e) { toast('Could not add to plan', e.message, 'error'); }
}
function sheetCell(key, v){
  if (v == null) return '—';
  if (typeof v === 'number') return fmt(v);
  if ('uncapped' in v) return `${fmt(v.uncapped)}%`;
  if ('reserved' in v) return `${fmt(v.value)} <span class="dim">/ ${fmt(v.reserved)}</span>`;
  if ('req' in v) return `${fmt(v.value)} <span class="dim">/ ${fmt(v.req)}</span>`;
  return fmt(v.value);
}
function sheetBad(key, v){
  if (!v || typeof v !== 'object') return false;
  if ('uncapped' in v) return key !== 'chaos_res' && v.uncapped < v.cap - 0.5;
  if ('reserved' in v) return v.value < v.reserved - 0.5;
  if ('req' in v) return v.value < v.req - 0.5;
  return false;
}
function renderPlan(){
  const box = $('#plan-tray'); if (!box) return;
  const p = S.plan;
  if (!p || !p.changes.length) { box.innerHTML = ''; return; }
  const r = p.result;
  const head = `<div class="plan-head">
      <button type="button" class="plan-toggle" aria-expanded="${S.planOpen}" aria-controls="plan-body"><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
      <h2>Plan</h2><span class="dim">${p.changes.length} change${p.changes.length === 1 ? '' : 's'}${p.total_ex ? ` · ≈ ${fmt(p.total_ex)} ex` : ''}</span></button>
      ${r ? `<div class="score ${scoreClass(r.score)} score-sm" title="combined plan score"><b>${r.score.toFixed(1)}</b></div>
        ${r.ok ? '<span class="tag tag-ok">no new problems</span>' : `<span class="tag tag-bad">${r.blocking} violation${r.blocking === 1 ? '' : 's'}</span>`}` : ''}
      ${p.error ? `<span class="tag tag-bad">${esc(p.error)}</span>` : ''}
      <span style="flex:1"></span><button class="btn btn-sm btn-ghost" data-plan="clear">Clear plan</button></div>`;
  if (!S.planOpen || !r) { box.innerHTML = `<div class="panel plan-tray ${S.planOpen ? '' : 'collapsed'}">${head}</div>`; wirePlan(box); return; }
  const changes = p.changes.map((c, i) => { const d = (r.changes[i] || {}).delta || {};
    const chips = Object.entries(d).filter(([k]) => k !== 'defence' || Math.abs(d[k]) >= 1).slice(0, 6).map(([k, v]) => `<span class="chip-delta ${v > 0 ? 'p' : 'n'}">${v > 0 ? '+' : ''}${fmt(v)} ${esc(STAT_SHORT[k] || k)}</span>`).join('');
    return `<li><div class="pc-main"><b>${esc(c.label || '')}</b>${c.price ? ` <span class="dim">· ${esc(c.price)}</span>` : ''}<div class="pc-chips">${chips || '<span class="dim">no stat change</span>'}</div></div>
      ${c.open_link ? `<button class="btn btn-sm btn-ghost" data-plan-open="${i}">Open on trade site</button>` : ''}
      <button class="icon-btn" data-plan-rm="${i}" aria-label="Remove from plan" title="Remove">✕</button></li>`; }).join('');
  const rows = SHEET_ROWS.map(([k, label]) => { const b = r.before[k], a = r.after[k]; const bad = sheetBad(k, a), wasBad = sheetBad(k, b);
    const num = x => x == null ? 0 : typeof x === 'number' ? x : ('uncapped' in x ? x.uncapped : x.value); const dv = num(a) - num(b);
    const cls = bad ? 'v-bad' : (wasBad && !bad) || dv > 0.5 ? 'v-ok' : ''; 
    return `<tr class="${bad ? 'row-bad' : ''}"><td>${label}</td><td>${sheetCell(k, b)}</td><td class="${cls}">${sheetCell(k, a)}</td><td class="${dv > 0.5 ? 'v-ok' : dv < -0.5 ? 'v-bad' : 'dim'}">${Math.abs(dv) >= 0.5 ? (dv > 0 ? '+' : '') + fmt(dv) : ''}</td></tr>`; }).join('');
  const viol = r.violations.map(v => `<li class="${v.new || v.worse ? 'bad' : 'old'}">${esc(v.text)}${v.new ? '' : v.worse ? ' <span class="tag tag-bad">worse</span>' : ' <span class="tag tag-muted">already before</span>'}</li>`).join('');
  const fixes = (r.fixes || []).filter(f => r.violations.some(v => v.text === f.violation && (v.new || v.worse))).map(f => `<div class="fix"><div class="fix-head">Fix: ${esc(f.violation)}</div>
      ${f.slots.map((s, j) => `<div class="fix-row"><span>${esc(s.text)}${s.keep && s.keep.length ? `<span class="dim"> · keep: ${esc(s.keep[0])}</span>` : ''}</span>${s.request ? `<button class="btn btn-sm btn-gold" data-fix='${esc(JSON.stringify(s.request))}' data-fix-label="${esc(s.slot)}">Find fix</button>` : ''}</div>`).join('')}
      ${f.other.map(o => `<div class="fix-row dim">${esc(o)}</div>`).join('')}</div>`).join('');
  box.innerHTML = `<div class="panel plan-tray">${head}
    <div class="plan-body" id="plan-body"><div><ol class="plan-changes">${changes}</ol>
      ${viol ? `<h4 class="label">Violations</h4><ul class="plan-viol">${viol}</ul>` : ''}${fixes}</div>
      <div><table class="stat-table plan-sheet"><thead><tr><th>Stat</th><th>Now</th><th>With plan</th><th></th></tr></thead><tbody>${rows}</tbody></table>
        <div class="src-note">Simulated from your PoB totals${r.quest_spirit ? ` (Spirit incl. +${fmt(r.quest_spirit)} quest)` : ''}. Res shown uncapped; cap 75%.</div></div></div></div>`;
  wirePlan(box);
}
const STAT_SHORT = {life: 'life', defence: 'armour', es: 'ES', mana: 'mana', fire_res: 'fire', cold_res: 'cold', light_res: 'lightning', chaos_res: 'chaos', str: 'Str', dex: 'Dex', int: 'Int', spirit: 'spirit'};
function wirePlan(box){
  const h = box.querySelector('.plan-head');
  if (h) { h.onclick = e => { if (e.target.closest('button:not(.plan-toggle)')) return; S.planOpen = !S.planOpen; renderPlan(); const t = $('#plan-tray .plan-toggle'); if (t) t.focus(); }; }
  $$('[data-plan="clear"]', box).forEach(b => b.onclick = async () => { S.plan = await backend.call('plan_clear'); renderPlan(); });
  $$('[data-plan-rm]', box).forEach(b => b.onclick = async () => { S.plan = await backend.call('plan_remove', {index: +b.dataset.planRm}); renderPlan(); });
  $$('[data-plan-open]', box).forEach(b => b.onclick = async () => { const c = S.plan.changes[+b.dataset.planOpen]; try { toast(await backend.call('open_link', {url: c.open_link}), 'Click Travel to Hideout there yourself.', 'ok', 3500); } catch (e) { toast('Could not open', e.message, 'error'); } });
  $$('[data-fix]', box).forEach(b => b.onclick = () => { const req = JSON.parse(b.dataset.fix); applyRequest({...readForm(), groups: [], match: 'all', ...req, target_slot: b.dataset.fixLabel});
    $('#trade-form').scrollIntoView({block: 'start'}); const st = req.stats.filter(x => x.min != null).map(x => `${x.min}+ ${statDef(x.key).short}`).join(', ');
    toast('Search pre-filled', `${b.dataset.fixLabel}: ${st}. Check the price, then Search.`, 'info', 5000); });
}

/* ---------------------------------------------------------------- price check */
async function renderPrices(){
  const el = $('#page-prices');
  let d; try { d = await backend.call('prices'); } catch (e) { el.innerHTML = errorCard('Price check unavailable', e.message); return; }
  const st = d.status, hk = st.hotkey || {}, exDiv = (d.rates && d.rates.divine) || st.ex_per_div;
  const hist = d.history.map(h => `<tr><td class="dim">${clock(h.created_at)}</td><td><div>${esc(h.item)}</div><div class="sub">${esc(h.title)}${h.lines.length ? ' · ' + esc(h.lines[0]) : ''}</div></td>
     <td><span class="rar rar-${esc(h.rarity)}">${esc(h.rarity)}</span></td><td class="num">${h.ex != null ? (h.kind === 'unid' ? 'up to ' : '') + fmt(h.ex, h.ex < 10 ? 2 : 0) + ' ex' : '—'}</td>
     <td class="num">${h.ex != null && exDiv ? fmt(h.ex / exDiv, 2) + ' div' : ''}</td></tr>`).join('');
  el.innerHTML = `<div class="grid">
    <div class="grid cols-3">
      <div class="panel kpi"><h2>Hotkey</h2><div class="big"><span class="keycap">${esc(hk.key || S.state.settings.hotkey)}</span> <span style="font-size:14px" class="${hk.active ? '' : 'v-warn'}">${hk.active ? 'active' : 'inactive'}</span></div>
        <div class="sub">${esc(hk.message || '')}</div><div class="sub">Works only while Path of Exile is the focused window. One key press = one Ctrl+C.</div></div>
      <div class="panel kpi"><h2>League</h2><div class="big">${esc(st.league || '—')}</div><div class="sub">setting: ${esc(S.state.settings.pricecheck_league)} · 1 div = ${fmt(exDiv, 1)} ex${d.rates && d.rates.source === 'override' ? ' (override)' : ''}</div>
        <div class="sub">${fmt(st.n_exchange)} currency-like items · ${fmt(st.n_uniques)} uniques</div></div>
      <div class="panel kpi"><h2>Last price refresh</h2><div class="big">${st.updated ? ago(st.updated) : (st.refreshing ? 'downloading…' : 'not loaded')}</div>
        <div class="sub">${st.from_cache ? 'from cache · ' : ''}poe.ninja every ${S.state.settings.refresh_minutes} min (ETag cached)</div>
        ${st.last_error ? `<div class="sub v-warn">${esc(st.last_error)}</div>` : ''}<div><button class="btn btn-sm" id="btn-pc-refresh" style="margin-top:6px">Refresh now</button></div></div>
    </div>
    <div class="grid cols-3">
      <div class="panel span-2"><div class="panel-head"><h2>Recent checks</h2><span class="dim" style="font-size:12px">${d.history.length}</span></div>
        ${hist ? `<table class="hist"><thead><tr><th>Time</th><th>Item</th><th>Rarity</th><th style="text-align:right">Each</th><th></th></tr></thead><tbody>${hist}</tbody></table>`
               : `<div class="empty" style="padding:30px"><h3>No checks yet</h3><p>Hover an item in game and press <span class="keycap">${esc(S.state.settings.hotkey)}</span>.</p></div>`}</div>
      <div class="panel"><div class="panel-head"><h2>Try it here</h2></div>
        <p class="muted" style="margin-top:0;font-size:13px">Paste item text (Ctrl+C in game) to check without the hotkey.</p>
        <textarea id="pc-text" rows="6" placeholder="Item Class: Belts&#10;Rarity: Unique&#10;Headhunter&#10;Heavy Belt"></textarea>
        <div class="form-actions" style="margin:10px 0"><button class="btn btn-gold btn-sm" id="btn-pc-check">Check price</button></div>
        <div id="pc-out" class="tt-preview"></div></div>
    </div></div>`;
  $('#btn-pc-refresh').onclick = async () => { await backend.call('prices_refresh'); toast('Refreshing prices', 'Downloading from poe.ninja…', 'info', 3000); setTimeout(renderPrices, 2500); };
  $('#btn-pc-check').onclick = async () => { const r = await backend.call('price_check_text', {text: $('#pc-text').value}); $('#pc-out').innerHTML = tipHtml(r); setTimeout(renderPricesHistoryOnly, 50); };
}
async function renderPricesHistoryOnly(){ const keep = $('#pc-text').value, out = $('#pc-out').innerHTML; await renderPrices(); $('#pc-text').value = keep; $('#pc-out').innerHTML = out; }
function tipHtml(r){ return `<div class="pc-tip k-${esc(r.kind)}"><div class="t">${esc(r.title)}</div>${(r.lines || []).map(l => `<div class="l">${esc(l)}</div>`).join('')}${r.footer ? `<div class="f">${esc(r.footer)}</div>` : ''}</div>`; }

/* ---------------------------------------------------------------- tiny safe markdown */
// Escapes ALL HTML first, then adds a small set of tags. Links render only for https:// URLs and
// open through the backend (trade-site links) or as plain text otherwise. No external assets.
function md(src){
  const blocks = String(src ?? '').replace(/\r\n/g, '\n').split(/```/);
  return blocks.map((b, i) => i % 2 ? `<pre><code>${esc(b.replace(/^[a-z]*\n/, ''))}</code></pre>` : mdBlocks(b)).join('');
}
function mdInline(t){
  let h = esc(t);
  h = h.replace(/`([^`]+)`/g, '<code>$1</code>');
  h = h.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<i>$2</i>');
  h = h.replace(/\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g, (m, txt, url) => /^https:\/\/www\.pathofexile\.com\/trade2\//.test(url.replace(/&amp;/g, '&'))
    ? `<a href="#" data-trade-url="${url}">${txt}</a>` : `${txt} <span class="dim">(${url})</span>`);
  return h;
}
const isTableRow = l => /^\s*\|.*\|\s*$/.test(l);
const isTableSep = l => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const tableCells = l => l.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
function mdTable(rows){
  const [head, , ...body] = rows;
  const th = tableCells(head).map(c => `<th>${mdInline(c)}</th>`).join('');
  const tb = body.map(r => `<tr>${tableCells(r).map(c => `<td>${mdInline(c)}</td>`).join('')}</tr>`).join('');
  return `<div class="md-table"><table><thead><tr>${th}</tr></thead><tbody>${tb}</tbody></table></div>`;
}
function mdBlocks(text){
  const out = []; let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trimEnd();
    let m;
    if (!line.trim()) { close(); continue; }
    // GitHub-style table: header row, separator row (|---|---|), then body rows
    if (isTableRow(line) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      close(); const rows = [line, lines[i + 1]]; i += 2;
      while (i < lines.length && isTableRow(lines[i])) rows.push(lines[i++].trimEnd());
      i--; out.push(mdTable(rows)); continue;
    }
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { close(); out.push(`<h${Math.min(6, m[1].length + 2)}>${mdInline(m[2])}</h${Math.min(6, m[1].length + 2)}>`); continue; }
    if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (list !== 'ul') { close(); out.push('<ul>'); list = 'ul'; } out.push(`<li>${mdInline(m[1])}</li>`); continue; }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { if (list !== 'ol') { close(); out.push('<ol>'); list = 'ol'; } out.push(`<li>${mdInline(m[1])}</li>`); continue; }
    close(); out.push(`<p>${mdInline(line)}</p>`);
  }
  close(); return out.join('');
}

/* ---------------------------------------------------------------- character: passive tree, compare, respec (v0.4.6) */
S.charTab = 'overview'; S.tree = null;
S.cmp = {other: '', base: 'me', diff: null, sources: null, busy: false, sugg: null, suggBusy: false, goal: 'ehp', allStats: false, picked: []};
const CTABS = [['overview', 'Overview'], ['tree', 'Passive tree'], ['compare', 'Compare']];
function charTabs(){ return `<div class="tabs" role="tablist" aria-label="Character views">${CTABS.map(([k, l]) => `<button type="button" role="tab" class="tab${S.charTab === k ? ' active' : ''}" aria-selected="${S.charTab === k}" data-ctab="${k}">${l}</button>`).join('')}</div>`; }
function wireCharTabs(el){ $$('[data-ctab],[data-ctab-go]', el).forEach(b => b.onclick = () => { S.charTab = b.dataset.ctab || b.dataset.ctabGo; renderCharacter(); $('#content').scrollTo(0, 0); }); }
const nodeTip = n => `${n.name}${n.weapon_set ? ` (weapon set ${n.weapon_set})` : ''}${n.stats && n.stats.length ? '\n' + n.stats.join('\n') : ''}`;
const smallChips = (arr, max = 99) => (arr || []).slice(0, max).map(x => `<span class="nchip">${esc(x.name)}${x.count > 1 ? ` <b>×${x.count}</b>` : ''}</span>`).join('') + ((arr || []).length > max ? `<span class="nchip dim">+${arr.length - max} more</span>` : '');
async function renderTreeTab(box){
  if (!S.tree) { box.innerHTML = `<div class="skeleton" style="height:220px"></div>`;
    try { S.tree = await backend.call('passive_tree'); } catch (e) { box.innerHTML = errorCard('Could not read the passive tree', e.message); return; } }
  const t = S.tree, p = t.points;
  const ws = Object.entries(p.weapon_set || {}).map(([k, v]) => `<span class="pill">Weapon set ${k}: ${v}/${p.weapon_set_max}</span>`).join('');
  const areas = t.areas.map(a => `<div class="area"><div class="area-head"><b>${esc(a.name)}</b><span class="dim">${a.points} pt${a.points === 1 ? '' : 's'}</span></div>
      ${a.notables.map(n => `<div class="nrow" title="${esc(nodeTip(n))}"><span class="nk k-${esc(n.kind.split(' ')[0])}">${n.kind === 'keystone' ? 'K' : n.kind === 'jewel socket' ? 'J' : 'N'}</span><span class="nn">${esc(n.name)}${n.weapon_set ? ` <span class="tag tag-muted">set ${n.weapon_set}</span>` : ''}</span><span class="ns">${esc((n.stats || []).join(' · '))}</span></div>`).join('')}
      ${a.small.length ? `<div class="nchips">${smallChips(a.small, 6)}</div>` : ''}</div>`).join('');
  const asc = t.ascendancy_nodes.map(n => `<div class="nrow" title="${esc(nodeTip(n))}"><span class="nk k-asc">${n.kind === 'ascendancy notable' ? 'A' : 'a'}</span><span class="nn">${esc(n.name)}</span><span class="ns">${esc((n.stats || []).join(' · '))}</span></div>`).join('') || '<div class="muted">None</div>';
  const keys = t.keystones.map(n => `<div class="nrow"><span class="nk k-keystone">K</span><span class="nn">${esc(n.name)}</span><span class="ns">${esc(n.stats.join(' · '))}</span></div>`).join('') || '<div class="muted">None</div>';
  const socks = t.jewel_sockets.map(j => `<div class="nrow"><span class="nk k-jewel">J</span><span class="nn">${esc(j.jewel || 'Empty socket')}</span><span class="ns">${esc((j.jewel_mods || []).join(' · ') || ('node ' + j.id))}</span></div>`).join('') || '<div class="muted">No jewel sockets allocated.</div>';
  const wsets = Object.entries(t.weapon_sets || {}).map(([k, d]) => `<div class="wsset"><div class="area-head"><b>Weapon set ${k} only</b><span class="dim">${d.points} pts</span></div>
      <div class="nchips">${d.notables.map(n => `<span class="nchip gold" title="${esc(nodeTip(n))}">${esc(n.name)}</span>`).join('')}</div>
      ${d.stat_lines.length ? `<div class="fine" style="margin-top:6px">${esc(d.stat_lines.slice(0, 8).join(' · '))}${d.stat_lines.length > 8 ? ' …' : ''}</div>` : ''}</div>`).join('');
  box.innerHTML = `<div class="grid">
    <div class="panel tree-head"><div><h2 class="th-title">${esc(t.ascendancy || t.class)} <span class="muted">· level ${t.level}</span></h2>
        <div class="th-pills"><span class="pill pill-gold">${p.used} / ${p.available} points</span>${p.unspent ? `<span class="pill ${p.unspent < 0 ? 'pill-warn' : ''}">${p.unspent > 0 ? p.unspent + ' unspent' : -p.unspent + ' over'}</span>` : ''}<span class="pill">Ascendancy ${p.ascendancy}/${p.ascendancy_max}</span>${ws}<span class="pill">${t.jewel_sockets.length} jewel socket${t.jewel_sockets.length === 1 ? '' : 's'}</span></div></div>
      <div class="hero-actions"><button class="btn btn-ghost" data-ctab-go="compare">Compare with another build</button><button class="btn btn-gold" id="tree-ask">Ask Claude about my tree</button></div></div>
    <div class="grid cols-3 tree-grid">
      <div class="panel span-2"><div class="panel-head"><h2>Notables by area</h2><span class="dim" style="font-size:12px">${t.areas.length} areas · hover a notable for its stats</span></div><div class="areas">${areas}</div></div>
      <div class="grid" style="align-content:start">
        <div class="panel"><div class="panel-head"><h2>Ascendancy</h2><span class="dim" style="font-size:12px">${p.ascendancy}/${p.ascendancy_max}</span></div>${asc}</div>
        <div class="panel"><div class="panel-head"><h2>Keystones</h2></div>${keys}</div>
        <div class="panel"><div class="panel-head"><h2>Jewel sockets</h2></div>${socks}</div>
        ${wsets ? `<div class="panel"><div class="panel-head"><h2>Weapon set passives</h2></div>${wsets}</div>` : ''}
        <div class="panel"><div class="panel-head"><h2>Small passives</h2></div><div class="nchips">${smallChips(t.small_totals, 24)}</div></div>
      </div></div></div>`;
  wireCharTabs(box);
  $('#tree-ask').onclick = () => askClaude('Look at my passive tree (get_tree). Which notables are pulling the least weight, and what would you respec for more EHP without losing much DPS? Simulate it in Path of Building before recommending.');
}
function resetTreeViews(){ S.tree = null; Object.assign(S.cmp, {sources: null, diff: null, sugg: null, picked: []}); }
function askClaude(text){ go('claude'); setTimeout(() => { const t = $('#chat-text'); if (t) { t.value = text; t.focus(); } }, 150); }
const deltaCls = (d, up = true) => d == null || Math.abs(d) < 1e-9 ? '' : ((d > 0) === up ? 'v-ok' : 'v-bad');
const LOWER_BETTER = /^Req|Cost|PerSecondCost|Penalty/;
async function renderCompareTab(box){
  if (!S.cmp.sources) { try { S.cmp.sources = await backend.call('compare_sources'); } catch (e) { box.innerHTML = errorCard('Could not list builds', e.message); return; } }
  const src = S.cmp.sources, refs = src.sources.filter(x => x.kind === 'reference'), snaps = src.snapshots || [];
  const opt = (v, l) => `<option value="${esc(v)}" ${S.cmp.other === v ? 'selected' : ''}>${esc(l)}</option>`;
  const snapLabel = s => `${new Date(s.created_at * 1000).toLocaleDateString([], {day: 'numeric', month: 'short'})} ${clock(s.created_at)} · L${s.level || '?'} · ${s.source === 'account' ? 'account sync' : 'PoB import'}`;
  const pick = `<div class="cmp-pick"><label class="field"><span class="label">Compare your build with</span>
      <select id="cmp-other"><option value="">Choose a build…</option>${refs.length ? `<optgroup label="Reference builds">${refs.map(r => opt(r.id, r.label)).join('')}</optgroup>` : ''}
        ${snaps.some(s => s.has_code) ? `<optgroup label="Your snapshots">${snaps.filter(s => s.has_code).map(s => opt('snapshot:' + s.id, snapLabel(s))).join('')}</optgroup>` : ''}<option value="paste" ${S.cmp.other === 'paste' ? 'selected' : ''}>Paste a PoB code…</option></select></label>
      <textarea id="cmp-code" rows="2" placeholder="Paste a Path of Building code" spellcheck="false" ${S.cmp.other === 'paste' ? '' : 'hidden'}></textarea>
      <div class="form-actions"><button class="btn btn-gold" id="cmp-go" ${S.cmp.busy ? 'disabled' : ''}>${S.cmp.busy ? 'Comparing…' : 'Compare'}</button>
        ${refs.length ? '' : '<span class="fine" style="margin:0">No reference builds yet: add some on the Overview tab, or paste a code.</span>'}</div></div>`;
  const snapRows = snaps.map(s => `<label class="snap-row${s.has_code ? '' : ' off'}" title="${s.has_code ? 'Tick two snapshots to compare them' : 'Saved before v0.4.6: no build to compare'}"><input type="checkbox" data-snap="${s.id}" ${s.has_code ? '' : 'disabled'} ${S.cmp.picked.includes(s.id) ? 'checked' : ''}>
      <span>${esc(snapLabel(s))}</span><span class="dim">${esc(s.archetype || '')}</span></label>`).join('') || '<div class="muted">No snapshots yet. Every sync saves one.</div>';
  box.innerHTML = `<div class="grid"><div class="grid cols-2 cmp-top">
      <div class="panel"><div class="panel-head"><h2>Compare</h2><span class="dim" style="font-size:12px">tree · gear · skills · stats</span></div>${pick}</div>
      <div class="panel"><div class="panel-head"><h2>Snapshots</h2><button class="btn btn-sm" id="cmp-snaps" ${S.cmp.picked.length === 2 ? '' : 'disabled'}>Compare the 2 ticked</button></div>
        <p class="fine" style="margin:0 0 8px">How am I progressing? Tick two snapshots (older → newer), or pick one above to compare it with your build now.</p><div class="snap-rows">${snapRows}</div></div></div>
    <div id="cmp-out">${S.cmp.diff ? diffHtml(S.cmp.diff) : ''}</div></div>`;
  wireCharTabs(box);
  $('#cmp-other').onchange = e => { S.cmp.other = e.target.value; $('#cmp-code').hidden = S.cmp.other !== 'paste'; if (S.cmp.other === 'paste') $('#cmp-code').focus(); };
  $('#cmp-go').onclick = () => { const o = S.cmp.other === 'paste' ? $('#cmp-code').value.trim() : S.cmp.other; if (!o) { toast('Pick a build first', 'A reference build, a snapshot, or paste a PoB code.', 'warn', 3500); return; } runDiff(o, 'me'); };
  $$('[data-snap]', box).forEach(c => c.onchange = () => { const id = Number(c.dataset.snap); S.cmp.picked = c.checked ? [...S.cmp.picked.filter(x => x !== id), id].slice(-2) : S.cmp.picked.filter(x => x !== id);
    $$('[data-snap]', box).forEach(x => x.checked = S.cmp.picked.includes(Number(x.dataset.snap))); $('#cmp-snaps').disabled = S.cmp.picked.length !== 2; });
  $('#cmp-snaps').onclick = () => { const when = id => (snaps.find(s => s.id === id) || {}).created_at || id;
    const [a, b] = [...S.cmp.picked].sort((x, y) => when(x) - when(y)); runDiff('snapshot:' + b, 'snapshot:' + a); };
  wireDiff(box);
}
async function runDiff(other, base){
  S.cmp.busy = true; S.cmp.sugg = null; const b = $('#cmp-go'); if (b) { b.disabled = true; b.textContent = 'Comparing…'; }
  try { S.cmp.diff = await backend.call('build_diff', {other, base}); S.cmp.diff._other = other; S.cmp.diff._base = base; }
  catch (e) { toast('Could not compare', e.message, 'error'); }
  finally { S.cmp.busy = false; if (S.page === 'character' && S.charTab === 'compare') { renderCompareTab($('#ctab-body')); setTimeout(() => $('#cmp-out') && $('#cmp-out').scrollIntoView({block: 'start', behavior: 'smooth'}), 50); } }
}
function clusterList(list, sign){
  return list.length ? list.map(c => `<div class="dcl ${sign === '+' ? 'add' : 'rem'}"><div class="area-head"><b>${sign} ${esc(c.name)}</b><span class="dim">${c.points} pt${c.points === 1 ? '' : 's'}</span></div>
    ${c.notables.map(n => `<div class="ns2" title="${esc(nodeTip(n))}"><b>${esc(n.name)}</b> ${esc((n.stats || []).join(' · '))}</div>`).join('')}
    ${c.small.length ? `<div class="nchips">${smallChips(c.small, 5)}</div>` : ''}</div>`).join('') : '<div class="muted">Nothing</div>';
}
function fmtStat(v){ return v == null ? '—' : typeof v === 'number' ? fmt(v, Math.abs(v) < 10 && v % 1 ? 2 : Math.abs(v) < 100 && v % 1 ? 1 : 0) : esc(v); }
function diffHtml(d){
  const A = d.labels.a, B = d.labels.b, t = d.tree, asc = d.ascendancy;
  const sa = d.summary.a, sb = d.summary.b;
  const stats = d.stats.filter(x => S.cmp.allStats ? x.delta : x.key && (x.a != null || x.b != null));
  const srow = x => `<tr><td>${esc(x.label)}</td><td>${fmtStat(x.a)}</td><td>${fmtStat(x.b)}</td><td class="${deltaCls(x.delta, !LOWER_BETTER.test(x.stat))}">${x.delta ? (x.delta > 0 ? '+' : '') + fmtStat(x.delta) : ''}${x.pct != null && x.delta ? ` <span class="dim">(${x.pct > 0 ? '+' : ''}${x.pct}%)</span>` : ''}</td></tr>`;
  const gear = d.gear.map(g => g.same ? `<tr class="same"><td>${esc(g.slot)}</td><td colspan="2" class="dim">${esc(g.a)} · same</td></tr>`
    : `<tr><td>${esc(g.slot)}</td><td><div class="gi">${esc(g.a || 'empty')}</div><div class="gi">${esc(g.b || 'empty')}</div></td><td class="mods">${(g.mods || []).slice(0, 5).map(m => m.a && m.b ? `<div>${esc(m.a)} <span class="dim">→</span> <span class="${m.delta == null ? '' : m.delta > 0 ? 'v-ok' : 'v-bad'}">${esc(m.b)}</span></div>`
        : m.b ? `<div class="v-ok">+ ${esc(m.b)}</div>` : `<div class="v-bad">− ${esc(m.a)}</div>`).join('')}${(g.mods || []).length > 5 ? `<div class="dim">+${g.mods.length - 5} more</div>` : ''}</td></tr>`).join('');
  const gem = x => `<b>${esc(x.skill)}</b> <span class="dim">${x.level ? 'L' + x.level : ''}${x.quality ? ' Q' + x.quality : ''} · set ${(x.sets || []).join(',')}</span>${x.supports.length ? ` <span class="dim">+ ${esc(x.supports.join(', '))}</span>` : ''}`;
  const chg = x => { const p = []; ['level', 'quality', 'sets', 'enabled'].forEach(f => { if (x[f]) p.push(`${f} ${esc(String(x[f].a))} → ${esc(String(x[f].b))}`); });
    if (x.supports_added && x.supports_added.length) p.push(`<span class="v-ok">+ ${esc(x.supports_added.join(', '))}</span>`);
    if (x.supports_removed && x.supports_removed.length) p.push(`<span class="v-bad">− ${esc(x.supports_removed.join(', '))}</span>`);
    if (x.support_levels) p.push('supports ' + Object.entries(x.support_levels).map(([k, v]) => `${esc(k)} ${v.a}→${v.b}`).join(', '));
    return `<b>${esc(x.skill)}</b> <span class="dim">${p.join(' · ')}</span>`; };
  const sk = d.skills;
  const respec = S.cmp.sugg ? respecResults(S.cmp.sugg) : '';
  return `<div class="grid diff">
    <div class="panel diff-head"><div><h2 class="th-title">${esc(A)} <span class="muted">vs</span> ${esc(B)}</h2>
      <div class="fine" style="margin-top:4px">${esc(sa.ascendancy || sa.class)} L${sa.level} (${esc(sa.main_skills.slice(0, 3).join(', '))}) vs ${esc(sb.ascendancy || sb.class)} L${sb.level} (${esc(sb.main_skills.slice(0, 3).join(', '))}). <span class="v-ok">Green</span> = only ${esc(B)} has it, <span class="v-bad">red</span> = only ${esc(A)}. Deltas are ${esc(B)} minus ${esc(A)}.</div></div>
      <div class="copy-actions" ${d._base && d._base !== 'me' ? 'hidden' : ''}><label class="sel-label">Goal <select id="sugg-goal" class="sel-sm"><option value="ehp">More EHP</option><option value="balanced">Balanced</option><option value="dps">More DPS</option></select></label>
        <button class="btn btn-ghost" id="copy-claude">Ask Claude</button><button class="btn btn-gold" id="copy-pob" ${S.cmp.suggBusy ? 'disabled' : ''}>${S.cmp.suggBusy ? 'Measuring in PoB…' : 'What should I copy?'}</button></div></div>
    <div id="sugg-out">${S.cmp.suggBusy ? `<div class="panel status-inline"><div class="spinner"></div>Path of Building is adding each of their clusters and refunding your least valuable passives, one at a time (10–20 s the first time)…</div>` : respec}</div>
    <div class="panel"><div class="panel-head"><h2>Passive tree</h2><span class="dim" style="font-size:12px">${esc(A)} ${t.points_a.used} pts · ${esc(B)} ${t.points_b.used} pts · ${t.shared_points} shared</span></div>
      <div class="grid cols-2 dcols"><div><div class="dcol-h v-ok">Only ${esc(B)} · ${t.only_b_points} pts</div>${clusterList(t.only_b, '+')}</div><div><div class="dcol-h v-bad">Only ${esc(A)} · ${t.only_a_points} pts</div>${clusterList(t.only_a, '−')}</div></div>
      <div class="asc-line"><b>Ascendancy</b> ${esc(asc.a || '—')}${asc.same_class ? '' : ` vs ${esc(asc.b || '—')}`}: ${asc.only_b.map(x => `<span class="nchip add">+ ${esc(x)}</span>`).join('')}${asc.only_a.map(x => `<span class="nchip rem">− ${esc(x)}</span>`).join('')}${!asc.only_a.length && !asc.only_b.length ? '<span class="dim">same nodes</span>' : ''}</div></div>
    <div class="grid cols-2">
      <div class="panel"><div class="panel-head"><h2>Stats</h2><label class="check sm"><input type="checkbox" id="cmp-all" ${S.cmp.allStats ? 'checked' : ''}> All ${d.stats.filter(x => x.delta).length} that differ</label></div>
        <table class="stat-table diff-stats"><colgroup><col style="width:34%"><col style="width:19%"><col style="width:19%"><col style="width:28%"></colgroup><thead><tr><th>Stat</th><th title="${esc(A)}">${esc(A)}</th><th title="${esc(B)}">${esc(B)}</th><th>Δ</th></tr></thead><tbody>${stats.map(srow).join('')}</tbody></table>
        <div class="src-note">From each build's own PoB export (its main skill).</div></div>
      <div class="panel"><div class="panel-head"><h2>Skills</h2></div><div class="skl">
        ${sk.added.map(x => `<div class="add">+ ${gem(x)}</div>`).join('')}${sk.removed.map(x => `<div class="rem">− ${gem(x)}</div>`).join('')}${sk.changed.map(x => `<div class="chg">~ ${chg(x)}</div>`).join('')}
        ${sk.same.length ? `<div class="dim" style="margin-top:6px">Same: ${esc(sk.same.join(', '))}</div>` : ''}</div></div></div>
    <div class="panel"><div class="panel-head"><h2>Gear</h2><span class="dim" style="font-size:12px">top: ${esc(A)} · below: ${esc(B)}</span></div><table class="stat-table gear-diff"><tbody>${gear}</tbody></table></div></div>`;
}
function wireDiff(box){
  const d = S.cmp.diff; if (!d) return;
  const all = $('#cmp-all', box); if (all) all.onchange = () => { S.cmp.allStats = all.checked; $('#cmp-out').innerHTML = diffHtml(d); wireDiff(box); };
  const g = $('#sugg-goal', box); if (g) { g.value = S.cmp.goal; g.onchange = () => S.cmp.goal = g.value; }
  const ref = d._base === 'me' ? d._other : null;
  const cc = $('#copy-claude', box); if (cc) cc.onclick = () => askClaude(`Compare my build with ${ref && ref.length < 80 ? ref : 'the build I just compared'} (diff_builds${ref && ref.length < 80 ? ` reference="${ref}"` : ''}). What should I copy for ${({ehp: 'more EHP', dps: 'more DPS', balanced: 'more EHP and DPS'})[S.cmp.goal]}? Use suggest_respec and simulate_respec in Path of Building, and tell me the points and refund cost.`);
  const cp = $('#copy-pob', box); if (cp) cp.onclick = async () => {
    if (!ref) { toast('Compare with your build first', '"What should I copy?" works on your build now vs another build.', 'warn', 4500); return; }
    S.cmp.suggBusy = true; $('#cmp-out').innerHTML = diffHtml(d); wireDiff(box);
    try { S.cmp.sugg = await backend.call('suggest_respec', {goal: S.cmp.goal, reference: ref}); }
    catch (e) { toast('Path of Building could not measure this', e.message, 'error', 8000); }
    finally { S.cmp.suggBusy = false; if ($('#cmp-out')) { $('#cmp-out').innerHTML = diffHtml(d); wireDiff(box); } }
  };
}
function respecCard(s, i){
  const pob = s.pob || {}, def = pob.defence_and_attributes || {};
  const pct = v => { const m = /\(([+-][\d.]+)%\)/.exec(v || ''); return m ? Number(m[1]) : null; };
  const row = (label, v, up = true, always = false) => !v || (!always && !pct(v)) ? '' : `<tr><td>${esc(label)}</td><td class="rc-v">${esc(v.split('(')[0].trim())}</td><td class="${deltaCls(pct(v), up)}">${pct(v) != null ? (pct(v) > 0 ? '+' : '') + pct(v) + '%' : ''}</td></tr>`;
  const keys = [['effective HP', 'EHP'], ['armour', 'Armour'], ['max phys hit', 'Max phys hit'], ['life', 'Life'], ['life regen /s', 'Life regen']];
  const big = names => names.filter((n, k, a) => a.indexOf(n) === k);
  return `<div class="respec-card"><div class="rc-head">${i != null ? `<span class="rc-n">${i + 1}</span>` : ''}<b>${esc(s.title)}</b><span class="pill">+${s.points_added} / −${s.points_refunded} pts</span></div>
    <div class="rc-nodes">${big(s.add_names || []).map(n => `<span class="nchip add">+ ${esc(n)}</span>`).join('')}${big(s.remove_names || []).map(n => `<span class="nchip rem">− ${esc(n)}</span>`).join('')}</div>
    <table class="stat-table mini rc-table"><tbody>${keys.map(([k, l]) => row(l, def[k], true, k === 'effective HP')).join('')}${(pob.damage || []).map(x => row(`${x.skill} DPS${x.weapon_set ? ' (set ' + x.weapon_set + ')' : ''}`, x.DPS, true, true)).join('')}</tbody></table>
    ${(pob.requirement_problems || []).map(x => `<div class="v-bad" style="font-size:12.5px">⚠ ${esc(x)}</div>`).join('')}
    <div class="fine" style="margin-top:6px">${s.points_refunded ? `Refund ${s.points_refunded} point${s.points_refunded === 1 ? '' : 's'}: costs gold at the Hooded One (the game shows the amount).` : 'Uses unspent points.'} ${esc(pob.engine || '')}</div></div>`;
}
function respecResults(r){
  if (!r.suggestions || !r.suggestions.length) return `<div class="panel"><div class="muted">${esc(r.note || 'No respec improved this goal.')}</div></div>`;
  return `<div class="panel"><div class="panel-head"><h2>What to copy · ${esc({ehp: 'more EHP', dps: 'more DPS', balanced: 'balanced'}[r.goal])}</h2><span class="dim" style="font-size:12px">measured in Path of Building · ${r.candidates_measured} clusters, ${r.removals_measured} refunds · ${r.seconds}s</span></div>
    <div class="respec-grid">${r.suggestions.map(respecCard).join('')}</div>
    <p class="fine">Skills measured: ${esc(r.skills_measured.join(', '))}. Each suggestion keeps the tree connected and within your points. ${esc(r.caveat || '')}</p></div>`;
}

/* ---------------------------------------------------------------- Ask Claude */
const SUGGESTED = ['What should I upgrade next?', 'Find a belt that fixes my chaos res under 100 ex', 'Why am I dying at T15?'];
const TOOL_LABEL = {search_trade: 'Searched trade', simulate_plan: 'Simulated plan', price_check: 'Checked poe.ninja', get_build_summary: 'Read your build',
  get_slot_needs: 'Read slot needs', make_trade_link: 'Built a trade link', get_character_detail: 'Read your character',
  pob_compare_item: 'Checked Path of Building', get_tree: 'Read your passive tree', diff_builds: 'Compared builds',
  simulate_respec: 'Simulated a respec in Path of Building', find_path: 'Found a path on the tree', fix_attributes: 'Worked out your attributes', suggest_respec: 'Measured respec options', WebSearch: 'Searched the web', WebFetch: 'Read a web page'};
// any tool without a label: "some_new_tool" -> "Some new tool"
function toolLabel(name){ const n = String(name || ''); return TOOL_LABEL[n] || (n.replace(/_+/g, ' ').trim().replace(/^./, c => c.toUpperCase()) || 'Tool'); }
S.chat = {version: -1, data: null, timer: null};
/* Ask Claude runs on the user's Claude plan (through Claude Code, v0.6.0) or on their API key. */
function claudeKeyForm(withSave){
  const c = S.state.claude || {}, st = S.state.settings || {}, acct = c.provider === 'account';
  const save = withSave ? `<div class="toggles" style="grid-template-columns:1fr;margin-bottom:4px"><label class="toggle"><input type="checkbox" id="s-save-chats" ${st.save_chats !== false ? 'checked' : ''}><span></span>Save chats on this PC (the list in Ask Claude). Off: chats are kept in memory only until PoeGoat closes. Your API key is never saved in them.</label></div>` : '';
  const tab = (id, name, sub) => `<button type="button" class="prov-tab${c.provider === id ? ' on' : ''}" data-prov="${id}" aria-pressed="${c.provider === id}"><b>${name}</b><span>${sub}</span></button>`;
  return `<div class="prov-tabs">${tab('account', 'My Claude plan', 'Pro, Max or other paid plan. Counts towards your plan limits.')}${tab('api', 'API key', 'Pay per use, billed by Anthropic.')}</div>
    <div class="prov-body">${acct ? accountForm() : apiKeyForm()}</div>${save}`;
}
function accountForm(){
  const c = S.state.claude || {}, a = S.acct;
  if (!a) return '<p class="fine">Checking for Claude Code…</p>';
  const cmd = `<div class="input-row"><input type="text" readonly value="${esc(a.install_cmd)}" aria-label="Install command"><button type="button" class="btn btn-ghost" data-acct="copy">Copy</button></div>`;
  const step = (n, done, title, body) => `<li class="${done ? 'done' : ''}"><b>${done ? '✓ ' : ''}${title}</b>${done ? '' : `<div>${body}</div>`}</li>`;
  const recheck = '<button type="button" class="btn btn-gold" data-acct="recheck">Check again</button>';
  if (a.ready) return `<p style="margin:0 0 10px"><span class="tag tag-ok">Ready</span> Signed in to Claude Code${a.email ? ` as <b>${esc(a.email)}</b>` : ''}${a.plan ? ` (${esc(a.plan)})` : ''}, version ${esc(a.version || '?')}.</p>
    <label class="field"><span class="label">Model</span><select class="ck-model">${(c.account_models || []).map(m => `<option value="${esc(m.id)}" ${m.id === c.account_model ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}</select><span class="field-note">${(c.account_models || []).map(m => `${esc(m.label.replace(/^Claude | \(latest\)$/g, ''))}: ${esc(m.note)}`).join(' · ')}</span></label>
    <p class="fine">PoeGoat runs your own copy of Claude Code for each question, with only web search and PoeGoat's tools switched on. PoeGoat never sees your Claude login. <button type="button" class="link-btn" data-acct="recheck">Check again</button></p>`;
  return `${a.problem ? `<p class="fine v-warn">${esc(a.problem)}</p>` : ''}<ol class="setup-steps">
    ${step(1, a.installed && !a.outdated, 'Install Claude Code, Anthropic\'s own program', `Press the Windows key, type <b>PowerShell</b>, open it, paste this and press Enter:${cmd}`)}
    ${step(2, a.logged_in, 'Sign in to Claude Code', `You need a paid Claude plan. This opens Claude Code in its own window, which sends you to Anthropic's sign-in page. PoeGoat never sees your login.<br><button type="button" class="btn btn-ghost" data-acct="signin" ${a.installed ? '' : 'disabled'}>Open Claude Code sign-in</button>`)}
    ${step(3, false, 'Come back here', `PoeGoat notices within a few seconds.<br>${recheck}`)}</ol>`;
}
function wireAccountForm(root, refresh){
  // While setup isn't finished, look again every few seconds: installing and signing in happen outside PoeGoat.
  const load = async (force, asked) => {
    const old = JSON.stringify(S.acct); let a;
    try { a = await backend.call('claude_account_status', {refresh: !!force}); } catch (e) { a = {installed: false, install_cmd: '', problem: e.message}; }
    if (asked && !a.ready && !a.problem) a.problem = a.installed ? 'Claude Code says nobody is signed in on this PC yet. Use the sign-in button below and finish in the window that opens. Being signed in to the Claude app or claude.ai doesn\'t count.'
      : 'PoeGoat can\'t find Claude Code yet. If the installer has finished, restart PoeGoat and check again.';
    if (!asked && S.acct && S.acct.problem && !a.ready && !a.problem && S.acct.installed === a.installed) a.problem = S.acct.problem;
    S.acct = a;
    if (!root.isConnected) return;
    if (asked || JSON.stringify(a) !== old) { if (a.ready) toast('Claude Code is ready', a.email ? `Signed in as ${a.email}` : '', 'ok', 4000); refresh(S.state.claude); }
    else again(); };
  const again = () => { clearTimeout(S.acctTimer); if (S.acct && !S.acct.ready) S.acctTimer = setTimeout(() => { if (root.isConnected) document.hidden ? again() : load(true); }, 4000); };
  if (!S.acct) load(false); else again();
  root.querySelectorAll('[data-acct]').forEach(b => b.onclick = async () => { const act = b.dataset.acct;
    if (act === 'copy') return copy(S.acct.install_cmd, 'Copied. Paste it into PowerShell.');
    if (act === 'recheck') { b.disabled = true; b.textContent = 'Checking…'; return load(true, true); }
    try { await backend.call('claude_account_signin'); toast('Claude Code is opening', 'Finish signing in there. PoeGoat notices by itself.', 'info', 6000); } catch (e) { toast('Could not open Claude Code', e.message, 'error'); } });
}
function apiKeyForm(){
  const c = S.state.claude || {};
  const models = (c.models || []).map(m => `<option value="${esc(m.id)}" ${m.id === c.model ? 'selected' : ''}>${esc(m.label)}</option>`).join('');
  const notes = (c.models || []).map(m => `${esc(m.label.replace('Claude ', ''))}: ${esc(m.note)}`).join(' · ');
  return `<p class="fine" style="margin-top:0">Ask Claude uses <b>your own</b> Claude API key: create one at <b>console.anthropic.com</b> → API keys. Usage is billed to your Anthropic account by Anthropic (PoeGoat adds nothing). The key is stored in Windows Credential Manager, is sent only to api.anthropic.com, and is never shown again.</p>
    <label class="field"><span class="label">Claude API key</span>
      <div class="input-row"><input type="password" class="ck-key" autocomplete="off" spellcheck="false" placeholder="${c.has_key ? esc(c.masked) + ' (saved) · paste a new key to replace it' : 'sk-ant-…'}">
        <button class="btn btn-ghost ck-test" type="button">Test</button><button class="btn btn-gold ck-save" type="button">Save</button></div>
      <span class="field-note ck-note">${c.has_key ? `Saved: <b>${esc(c.masked)}</b> in ${esc(c.backend)}.` : 'No key saved.'}</span></label>
    <div class="grid2"><label class="field"><span class="label">Model</span><select class="ck-model">${models}</select><span class="field-note">${notes}</span></label>
      <div class="field" style="align-self:end">${c.has_key ? '<button class="btn btn-ghost btn-danger ck-remove" type="button">Remove key</button>' : ''}</div></div>`;
}
function wireClaudeKeyForm(root){
  if (!root) return;
  const note = root.querySelector('.ck-note'), keyIn = root.querySelector('.ck-key');
  root.querySelectorAll('[data-prov]').forEach(b => b.onclick = async () => { try { refresh(await backend.call('claude_set_provider', {provider: b.dataset.prov})); } catch (e) { toast('Could not switch', e.message, 'error'); } });
  const say = (html, cls = '') => { note.className = 'field-note ck-note ' + cls; note.innerHTML = html; };
  const refresh = async st => { S.state.claude = st; if (S.page === 'claude') renderClaude(); else { const ws = !!root.querySelector('#s-save-chats'), on = ws && root.querySelector('#s-save-chats').checked;
    root.innerHTML = (root.querySelector('.panel-head') ? root.querySelector('.panel-head').outerHTML : '') + claudeKeyForm(ws); if (ws) root.querySelector('#s-save-chats').checked = on; wireClaudeKeyForm(root); } };
  const mod = root.querySelector('.ck-model');
  if (mod) mod.onchange = async e => { try { S.state.claude = await backend.call('claude_set_model', {model: e.target.value}); toast('Model changed', e.target.selectedOptions[0].textContent, 'ok', 2500); } catch (err) { toast('Could not change model', err.message, 'error'); } };
  if (!keyIn) { wireAccountForm(root, refresh); return; }
  root.querySelector('.ck-test').onclick = async e => { e.target.disabled = true; say('Testing with Anthropic…');
    try { const r = await backend.call('claude_test', {key: keyIn.value.trim() || null, model: root.querySelector('.ck-model').value}); say(`Works: ${esc(r.masked || '')} can use <b>${esc(r.model)}</b>.`, 'v-ok'); }
    catch (err) { say(esc(err.message), 'v-bad'); } finally { e.target.disabled = false; } };
  root.querySelector('.ck-save').onclick = async e => { if (!keyIn.value.trim()) { say('Paste your key first.', 'v-warn'); return; } e.target.disabled = true; say('Checking the key with Anthropic…');
    try { const st = await backend.call('claude_save_key', {key: keyIn.value.trim(), model: root.querySelector('.ck-model').value}); keyIn.value = '';
      toast('Claude API key saved', `${st.masked} in ${st.saved_to}`, 'ok', 4000); if (st.warning) toast('Key saved', st.warning, 'warn', 8000); refresh(st); }
    catch (err) { say(esc(err.message), 'v-bad'); } finally { e.target.disabled = false; } };
  const rm = root.querySelector('.ck-remove');
  if (rm) rm.onclick = async () => { if (!confirm('Remove the Claude API key from this PC?')) return; refresh(await backend.call('claude_remove_key')); toast('Key removed', '', 'ok', 2500); };
}
async function renderClaude(){
  try { S.state.claude = await backend.call('claude_status'); } catch (_) {}
  const el = $('#page-claude'), c = S.state.claude || {}, acct = c.provider === 'account';
  if (acct && !(S.acct && S.acct.ready) && !$('.claude-setup .prov-tabs', el)) { el.innerHTML = '<div class="claude-setup panel"><p class="muted">Checking Claude Code…</p></div>';
    try { S.acct = await backend.call('claude_account_status', {refresh: true}); } catch (e) { S.acct = {installed: false, problem: e.message}; }
    if (S.page !== 'claude') return; }
  if (S.chat.provider !== c.provider) { S.chat.provider = c.provider; if ($('#chat-log', el)) el.innerHTML = ''; }
  if (acct ? !S.acct.ready : !c.has_key) {
    el.innerHTML = `<div class="claude-setup panel"><div class="claude-setup-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11H9l-5 4V5Z"/><path d="M8.5 9.5h7M8.5 12.5h4.5"/></svg>
      <div><h2>Ask Claude about your build</h2><p class="muted">Claude reads your build, searches the trade site through your signed-in window, checks every plan against your caps, attributes and Spirit, and explains what to buy. You always click buy yourself.</p></div></div>
      <div id="claude-setup-form">${claudeKeyForm()}</div></div>`;
    wireClaudeKeyForm($('#claude-setup-form')); return;
  }
  if (!$('#chat-log', el)) {
    const mic = S.state.voice_typing ? `<button class="icon-btn mic" id="chat-mic" type="button" aria-label="Voice typing" title="${esc(VOICE_TIP)}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg></button>` : '';
    el.innerHTML = `<div class="chat-wrap"><aside class="chat-list" aria-label="Saved chats">
        <button class="btn btn-gold btn-sm" id="chat-new" type="button">+ New chat</button>
        <div class="cl-items" id="cl-items"></div>
        <div class="cl-foot"><button class="link-btn danger" id="chat-delall" type="button">Delete all chats</button></div></aside>
      <div class="chat">
      <div class="chat-head"><span class="chat-title" id="chat-title">New chat</span><span style="flex:1"></span><span class="dim">Model</span><select id="chat-model" class="w-auto">${((acct ? c.account_models : c.models) || []).map(m => `<option value="${esc(m.id)}" ${m.id === (acct ? c.account_model : c.model) ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}</select>
        <button type="button" class="link-btn chat-key" id="chat-prov" title="Change in Settings → Ask Claude">${acct ? 'Claude plan' : 'key ' + esc(c.masked || '')}</button></div>
      <div class="chat-main"><div class="chat-log" id="chat-log" aria-live="polite"></div>
        <button class="chat-jump" id="chat-jump" type="button" hidden>↓ Jump to latest</button></div>
      <div class="chat-attach" id="chat-attach" hidden></div>
      <form class="chat-input" id="chat-form" autocomplete="off"><textarea id="chat-text" rows="2" placeholder="Ask about your build, an upgrade or a price… Ctrl+V pastes a screenshot."></textarea>
        <button class="btn btn-ghost btn-icon" id="chat-img" type="button" title="Attach a screenshot (or paste with Ctrl+V, or drop an image here)" aria-label="Attach image">🖼</button><input type="file" id="chat-file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden>
        ${mic}<button class="btn btn-gold" id="chat-send" type="submit">Send</button><button class="btn btn-danger" id="chat-stop" type="button" hidden>Stop</button></form>
      <div class="fine chat-fine" id="chat-fine"></div></div></div>`;
    $('#chat-form').onsubmit = e => { e.preventDefault(); chatSend($('#chat-text').value); };
    $('#chat-text').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); chatSend($('#chat-text').value); } };
    $('#chat-stop').onclick = async () => { renderChat(await backend.call('chat_stop')); };
    $('#chat-new').onclick = async () => { S.chat.version = -1; S.chat.follow = true; S.chat.shownLen = null; renderChat(await backend.call('chat_clear')); loadChatList(); $('#chat-text').focus(); };
    $('#chat-delall').onclick = async () => { if (!S.chat.list || !S.chat.list.chats.length) { toast('No saved chats', '', 'info', 2500); return; }
      if (!confirm(`Delete all ${S.chat.list.chats.length} saved chats? This can't be undone.`)) return;
      try { const r = await backend.call('chat_delete_all'); S.chat.version = -1; renderChat(await backend.call('chat_poll')); showChatList(r); toast('Chats deleted', `${r.deleted} chat${r.deleted === 1 ? '' : 's'}`, 'ok', 3000); } catch (e) { toast('Could not delete', e.message, 'error'); } };
    $('#chat-model').onchange = async e => { S.state.claude = await backend.call('claude_set_model', {model: e.target.value}); };
    $('#chat-prov').onclick = () => goClaudeSettings();
    $('#chat-log').addEventListener('click', chatClick);
    // Follow the answer only while you're at the bottom: scroll up to read and it stays put.
    $('#chat-log').addEventListener('scroll', () => { const l = $('#chat-log'); S.chat.follow = l.scrollHeight - l.scrollTop - l.clientHeight < 40; chatJumpBtn(); }, {passive: true});
    $('#chat-jump').onclick = () => { const l = $('#chat-log'); S.chat.follow = true; l.scrollTop = l.scrollHeight; chatJumpBtn(); };
    $('#cl-items').addEventListener('click', chatListClick);
    if ($('#chat-mic')) $('#chat-mic').onclick = voiceTyping;
    wireChatImages();
  }
  loadChatList();
  S.chat.version = -1; S.chat.follow = true; renderChat(await backend.call('chat_poll'));
}
function goClaudeSettings(){ go('settings'); setTimeout(() => { const p = $('#claude-settings'); if (p) p.scrollIntoView({block: 'start'}); }, 150); }
const VOICE_TIP = 'Windows voice typing (Win+H). First use may ask you to enable it in Windows settings.';
async function voiceTyping(){
  const t = $('#chat-text'); t.focus();
  await new Promise(r => setTimeout(r, 120));          // let the focus land in the box before Win+H
  try { const r = await backend.call('voice_typing'); if (!r.ok || r.demo) toast(r.ok ? 'Voice typing' : 'Voice typing unavailable', r.message, r.ok ? 'info' : 'warn', 5000); }
  catch (e) { toast('Voice typing unavailable', e.message, 'error'); }
}
async function loadChatList(){ try { showChatList(await backend.call('chat_list')); } catch (_) {} }
function chatWhen(ts){ const d = new Date(ts * 1000), now = new Date(); return d.toDateString() === now.toDateString() ? clock(ts) : d.toLocaleDateString([], {day: 'numeric', month: 'short'}); }
function showChatList(r){
  S.chat.list = r; const box = $('#cl-items'); if (!box) return;
  const cur = S.chat.data ? S.chat.data.chat_id : r.current;
  box.innerHTML = r.chats.length ? r.chats.map(c => `<div class="cl-item${c.id === cur ? ' active' : ''}" data-chat="${c.id}">
      <button type="button" class="cl-open" data-open="${c.id}" title="${esc(c.title)}"><span class="cl-t">${esc(c.title)}</span><span class="cl-d">${esc(chatWhen(c.updated_at))}</span></button>
      <span class="cl-acts"><button type="button" class="x" data-ren="${c.id}" aria-label="Rename" title="Rename">✎</button><button type="button" class="x" data-del="${c.id}" aria-label="Delete" title="Delete">✕</button></span></div>`).join('')
    : `<div class="cl-empty">${r.saving ? 'Your chats will appear here.' : 'Saving chats is off (Settings → Ask Claude).'}</div>`;
  $('#chat-delall').hidden = !r.chats.length;
}
async function chatListClick(e){
  const o = e.target.closest('[data-open]'), rn = e.target.closest('[data-ren]'), dl = e.target.closest('[data-del]');
  if (o) { if (S.chat.data && S.chat.data.busy) { toast('Claude is still answering', 'Wait, or press Stop.', 'warn', 3000); return; }
    try { S.chat.version = -1; S.chat.follow = true; S.chat.shownLen = null; renderChat(await backend.call('chat_open', {chat_id: Number(o.dataset.open)})); } catch (err) { toast('Could not open', err.message, 'error'); } return; }
  if (dl) { const c = S.chat.list.chats.find(x => x.id === Number(dl.dataset.del)); if (!confirm(`Delete "${c ? c.title : 'this chat'}"?`)) return;
    try { showChatList(await backend.call('chat_delete', {chat_id: Number(dl.dataset.del)})); S.chat.version = -1; renderChat(await backend.call('chat_poll')); } catch (err) { toast('Could not delete', err.message, 'error'); } return; }
  if (rn) { const item = rn.closest('.cl-item'), id = Number(rn.dataset.ren), c = S.chat.list.chats.find(x => x.id === id);
    item.innerHTML = `<input class="cl-rename" value="${esc(c ? c.title : '')}" aria-label="Chat name" maxlength="120">`;
    const inp = item.querySelector('input'); inp.focus(); inp.select();
    const done = async save => { if (inp.dataset.done) return; inp.dataset.done = '1';
      if (save && inp.value.trim()) { try { showChatList(await backend.call('chat_rename', {chat_id: id, title: inp.value})); renderChat(await backend.call('chat_poll')); return; } catch (err) { toast('Could not rename', err.message, 'error'); } }
      showChatList(S.chat.list); };
    inp.onkeydown = ev => { if (ev.key === 'Enter') { ev.preventDefault(); done(true); } if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); done(false); } };
    inp.onblur = () => done(true); }
}
async function chatSend(text){
  text = String(text || '').trim(); const images = S.chatImgs.slice();
  if (!text && !images.length) return;
  if (S.chat.data && S.chat.data.busy) { toast('Claude is still answering', 'Wait, or press Stop.', 'warn', 3000); return; }
  try { $('#chat-text').value = ''; S.chatImgs = []; showChatImages();
    renderChat(await backend.call('chat_send', {text, images: images.map(i => ({media_type: i.media_type, data: i.data}))})); }
  catch (e) { toast('Could not send', e.message, 'error'); $('#chat-text').value = text; S.chatImgs = images; showChatImages(); }
}

/* Screenshots in Ask Claude (v0.4.9): Ctrl+V in the box, drag and drop onto the chat, or the 🖼 button.
   Images are shrunk here (longest side 1568 px, what Claude reads at full detail) so a 4K screenshot
   doesn't become a 10 MB request and the saved chat stays small. */
S.chatImgs = [];
const CHAT_MAX_IMGS = 5, CHAT_IMG_EDGE = 1568;
document.addEventListener('keydown', e => { const b = $('.chat-img.big'); if (e.key === 'Escape' && b) { e.stopPropagation(); b.classList.remove('big'); S.chatBig = null; } }, true);
function wireChatImages(){
  const box = $('#chat-text'), chat = $('.chat'), file = $('#chat-file');
  box.addEventListener('paste', e => {
    const files = [...(e.clipboardData && e.clipboardData.items || [])].filter(i => i.kind === 'file' && i.type.startsWith('image/')).map(i => i.getAsFile()).filter(Boolean);
    if (!files.length) return;                      // plain text pastes as usual
    e.preventDefault(); addChatImages(files);
  });
  $('#chat-img').onclick = () => file.click();
  file.onchange = () => { addChatImages([...file.files]); file.value = ''; };
  chat.addEventListener('dragover', e => { if ([...(e.dataTransfer.items || [])].some(i => i.type.startsWith('image/'))) { e.preventDefault(); chat.classList.add('drop'); } });
  chat.addEventListener('dragleave', e => { if (!chat.contains(e.relatedTarget)) chat.classList.remove('drop'); });
  chat.addEventListener('drop', e => { chat.classList.remove('drop'); const f = [...e.dataTransfer.files].filter(x => x.type.startsWith('image/'));
    if (f.length) { e.preventDefault(); addChatImages(f); } });
  $('#chat-attach').addEventListener('click', e => { const x = e.target.closest('[data-rmimg]'); if (x) { S.chatImgs.splice(Number(x.dataset.rmimg), 1); showChatImages(); } });
  showChatImages();
}
async function addChatImages(files){
  for (const f of files) {
    if (S.chatImgs.length >= CHAT_MAX_IMGS) { toast('Too many images', `At most ${CHAT_MAX_IMGS} per question.`, 'warn', 3500); break; }
    try { S.chatImgs.push(await shrinkImage(f)); } catch (e) { toast('Could not add image', e.message || String(e), 'error'); }
  }
  showChatImages(); $('#chat-text').focus();
}
function shrinkImage(file){
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file), img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const k = Math.min(1, CHAT_IMG_EDGE / Math.max(img.naturalWidth, img.naturalHeight));
      const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k));
      const cv = document.createElement('canvas'); cv.width = w; cv.height = h; cv.getContext('2d').drawImage(img, 0, 0, w, h);
      // PNG keeps item text crisp; switch to JPEG only when the PNG would be big.
      let mt = 'image/png', url2 = cv.toDataURL(mt);
      if (url2.length > 2.5e6) { mt = 'image/jpeg'; url2 = cv.toDataURL(mt, 0.9); }
      resolve({media_type: mt, data: url2.split(',')[1], w, h});
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("That file isn't an image PoeGoat can read.")); };
    img.src = url;
  });
}
function showChatImages(){
  const el = $('#chat-attach'); if (!el) return;
  el.hidden = !S.chatImgs.length;
  el.innerHTML = S.chatImgs.map((im, i) => `<div class="att"><img src="data:${im.media_type};base64,${im.data}" alt="Screenshot ${i + 1}"><button type="button" class="x" data-rmimg="${i}" aria-label="Remove image" title="Remove">✕</button></div>`).join('');
}
function chatJumpBtn(){ const b = $('#chat-jump'), l = $('#chat-log'); if (!b || !l) return;
  b.hidden = S.chat.follow !== false || l.scrollHeight - l.scrollTop - l.clientHeight < 40;
  b.textContent = S.chat.data && S.chat.data.busy ? '↓ Claude is answering · jump to latest' : '↓ Jump to latest'; }
function chatPollSoon(){ clearTimeout(S.chat.timer); S.chat.timer = setTimeout(async () => { if (S.page !== 'claude') return; try { renderChat(await backend.call('chat_poll')); } catch (_) { chatPollSoon(); } }, 160); }
function renderChat(d){
  const wasBusy = S.chat.data && S.chat.data.busy;
  if (!S.chat.data || S.chat.data.chat_id !== d.chat_id || !d.messages.length) S.chatBig = null;
  S.chat.data = d; const log = $('#chat-log'); if (!log) return;
  $('#chat-send').hidden = d.busy; $('#chat-stop').hidden = !d.busy;
  $('#chat-title').textContent = d.title || 'New chat';
  $('#chat-fine').textContent = 'Claude can be wrong. It never buys anything: buying is your click on the trade site. ' + (d.saving === false
    ? 'Saving is off: this conversation is kept in memory only until PoeGoat closes (Settings → Ask Claude).'
    : 'Chats are saved on this PC (turn off in Settings → Ask Claude); your API key is never saved in them.') + ((S.state.claude || {}).provider === 'account' && d.saving !== false ? ' Claude Code keeps its own copy, removed when you delete the chat.' : '');
  if ((wasBusy && !d.busy) || (S.chat.list && S.chat.list.current !== d.chat_id)) loadChatList();
  if (d.version !== S.chat.version) {
    S.chat.version = d.version;
    const top = log.scrollTop, opened = S.chat.shownLen == null || (S.chat.shownId !== d.chat_id && S.chat.shownId != null) || S.chat.shownLen > d.messages.length;
    const asked = S.chat.shownLen != null && d.messages.length > S.chat.shownLen && d.messages[d.messages.length - 2]?.role === 'user';
    if (opened || asked) S.chat.follow = true;           // a new question or another chat: go to the bottom
    S.chat.shownId = d.chat_id; S.chat.shownLen = d.messages.length;
    log.innerHTML = d.messages.length ? d.messages.map((m, i) => chatMsg(m, d.busy && i === d.messages.length - 1, d.status)).join('')
      : `<div class="chat-empty"><h3>Ask about your build</h3><p class="muted">Claude knows your PoB build, blockers and slot needs. Try one of these:</p>
         <div class="chat-suggest">${SUGGESTED.map(q => `<button class="btn btn-sm btn-ghost" data-q="${esc(q)}">${esc(q)}</button>`).join('')}</div></div>`;
    if (S.chatBig != null) { const im = $$('.chat-img', log)[S.chatBig]; if (im) im.classList.add('big'); else S.chatBig = null; }   // keep an enlarged screenshot open while the answer streams
    log.scrollTop = S.chat.follow !== false ? log.scrollHeight : top;
  }
  chatJumpBtn();
  if (d.busy) chatPollSoon();
}
function chatMsg(m, live, status){
  if (m.role === 'user') {
    const imgs = m.parts.filter(p => p.type === 'image' && /^image\/(png|jpeg|webp|gif)$/.test(p.media_type || ''))
      .map(p => `<img class="chat-img" src="data:${p.media_type};base64,${esc(p.data)}" alt="Screenshot" title="Click to enlarge">`).join('');
    const txt = m.parts.filter(p => (p.type || 'text') === 'text').map(p => p.text).join('\n');
    // A pasted PoB code is shown as a chip, not 15,000 characters of base64.
    const body = esc(txt).replace(/e[AFJN][A-Za-z0-9_\-+\/]{300,}={0,2}/g, c => `<span class="code-chip" title="Path of Building code (${c.length.toLocaleString()} characters). Claude reads it with its tools.">📋 PoB code · ${Math.round(c.length / 1000)}k chars</span>`);
    return `<div class="msg user"><div class="bubble">${imgs ? `<div class="chat-imgs">${imgs}</div>` : ''}${body}</div></div>`;
  }
  const parts = m.parts.map(p => p.type === 'text' ? `<div class="md">${md(p.text)}</div>` : p.type === 'tool' ? toolPart(p)
    : p.type === 'error' ? `<div class="chat-error">${esc(p.text)}${p.kind === 'signin' || p.kind === 'not_installed' ? ' <button type="button" class="btn btn-sm btn-ghost" data-claude-set>Open Settings</button>' : ''}</div>` : `<div class="chat-note">${esc(p.text)}</div>`).join('');
  const st = live ? `<div class="chat-status"><div class="spinner"></div>${esc(status || 'Thinking…')}</div>` : '';
  return `<div class="msg assistant"><div class="avatar" aria-hidden="true">C</div><div class="bubble">${parts}${st}</div></div>`;
}
function toolArgs(p){
  const a = p.input || {};
  if (p.name === 'search_trade') return `${a.slot || ''} ${Object.entries(a.stats || {}).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}+`).join(', ')}${a.max_price_ex ? ` · ≤ ${a.max_price_ex} ex` : ''}`;
  if (p.name === 'simulate_plan') return `${(a.changes || []).length} change${(a.changes || []).length === 1 ? '' : 's'}`;
  if (p.name === 'price_check') return a.item_name || '';
  if (p.name === 'WebSearch') return a.query || '';
  if (p.name === 'WebFetch') return String(a.url || '').replace(/^https?:\/\//, '').slice(0, 80);
  if (p.name === 'get_slot_needs') return a.slot || '';
  if (p.name === 'find_path') return a.notable || '';
  if (p.name === 'suggest_respec') return `${a.goal || ''}${a.reference && a.reference.length < 60 ? ' · ' + a.reference : ''}`;
  if (p.name === 'simulate_respec') return `${(a.add || []).length ? '+ ' + a.add.join(', ') : ''}${(a.remove || []).length ? ' − ' + a.remove.join(', ') : ''}`.trim().slice(0, 90);
  if (p.name === 'diff_builds') return a.reference && a.reference.length < 60 ? a.reference : '';
  return '';
}
function toolPart(p){
  const icon = p.status === 'running' ? '<div class="spinner"></div>' : p.status === 'error' ? '<span class="t-ic bad">!</span>' : '<span class="t-ic ok">✓</span>';
  let card = '';
  if (p.card && p.card.type === 'listings') card = `<div class="tool-card"><div class="tc-head">${esc(p.card.title)}</div>${p.card.weights ? `<div class="tc-weights">${esc(p.card.weights)}</div>` : ''}${p.card.rows.map(chatRow).join('')}</div>`;
  if (p.card && p.card.type === 'plan') card = planCard(p.card);
  if (p.card && p.card.type === 'respec') card = `<div class="tool-card">${respecCard({title: p.card.title, add_names: p.card.add, remove_names: p.card.remove, points_added: p.card.points_added, points_refunded: p.card.points_refunded, pob: p.card.pob})}</div>`;
  if (p.card && p.card.type === 'respec_suggestions') card = `<div class="tool-card"><div class="tc-head">Respec options for ${esc(p.card.goal)}${p.card.reference ? ' from ' + esc(p.card.reference) : ''}</div><div class="respec-grid">${p.card.suggestions.slice(0, 3).map(respecCard).join('')}</div></div>`;
  if (p.card && p.card.type === 'diff') card = `<div class="tool-card"><div class="tc-head">${esc(p.card.a)} vs ${esc(p.card.b)}</div><div class="nchips">${p.card.only_b.map(([n, pts]) => `<span class="nchip add">+ ${esc(n)} · ${pts}</span>`).join('')}${p.card.only_a.map(([n, pts]) => `<span class="nchip rem">− ${esc(n)} · ${pts}</span>`).join('')}</div></div>`;
  if (p.card && p.card.type === 'link') card = `<div class="tool-card"><button class="btn btn-sm" data-trade-url="${esc(p.card.link)}">Open search on trade site</button></div>`;
  return `<div class="tool ${p.status}"><div class="tool-line">${icon}<b>${esc(toolLabel(p.name))}</b><span class="dim">${esc(toolArgs(p))}</span>${p.status === 'error' ? `<span class="v-bad">${esc(toolErr(p.error))}</span>` : ''}</div>${card}</div>`;
}
function toolErr(e){ try { const j = JSON.parse(e); return j.message || j.error || e; } catch (_) { return e || ''; } }
function chatRow(x){
  const price = x.price_amount != null ? `<b>${fmt(x.price_amount, 2)}</b> ${esc(x.price_currency)}${x.price_ex != null && x.price_currency !== 'exalted' ? ` <span class="eq">≈ ${fmt(x.price_ex, 0)} ex</span>` : ''}` : '—';
  return `<div class="chat-row"><div class="score ${scoreClass(x.score)} score-sm" title="${esc(x.verdict || 'not scored')}"><b>${x.score == null ? '–' : x.score.toFixed(1)}</b></div>
    <div class="cr-main"><div class="item-name">${esc(x.name || x.base)}</div>${x.replaces ? `<div class="vs">vs <b>${esc(x.replaces.split(':')[0])}</b> ${esc(x.replaces.split(':').slice(1).join(':').trim())}</div>` : ''}<div class="verdict ${x.fails && x.fails.length ? 'fail' : ''}">${esc(x.summary)}</div></div>
    <div class="price">${price}</div><button class="btn btn-sm" data-trade-url="${esc(x.open_link)}" title="Opens this listing's search. You click Travel to Hideout yourself.">Open on trade site</button></div>`;
}
function planCard(c){
  // red = a new or worse shortfall, amber = a shortfall that was already there, green = improved
  const sh = c.sheet || {}, row = (k, label, unit) => { const v = sh[k]; if (!v) return ''; const lim = k === 'chaos_res' ? null : (v.cap ?? v.required ?? v.reserved);
    const short = lim != null && v.after < lim - 0.5, worse = short && v.after < v.before - 0.5;
    const cls = worse || (short && v.before >= lim - 0.5) ? 'v-bad' : short ? 'v-warn' : v.after > v.before + 0.5 ? 'v-ok' : '';
    return `<tr><td>${label}</td><td>${fmt(v.before)}${unit}</td><td>→</td><td class="${cls}">${fmt(v.after)}${unit}${lim != null ? ` <span class="dim">/ ${fmt(lim)}${unit}</span>` : ''}</td></tr>`; };
  return `<div class="tool-card plan-card"><div class="tc-head"><div class="score ${scoreClass(c.score)} score-sm"><b>${c.score.toFixed(1)}</b></div>
      ${c.ok ? '<span class="tag tag-ok">no new problems</span>' : '<span class="tag tag-bad">violations</span>'}<span class="dim">${esc((c.changes || []).map(x => x.label).join(' + '))}</span></div>
    <table class="stat-table mini"><tbody>${row('fire_res', 'Fire res', '%')}${row('cold_res', 'Cold res', '%')}${row('light_res', 'Lightning res', '%')}${row('chaos_res', 'Chaos res', '%')}${row('str', 'Str', '')}${row('dex', 'Dex', '')}${row('int', 'Int', '')}${row('spirit', 'Spirit', '')}${row('life', 'Life', '')}</tbody></table>
    ${(c.violations || []).filter(v => v.new || v.worse).map(v => `<div class="v-bad" style="font-size:12.5px">⚠ ${esc(v.text)}</div>`).join('')}</div>`;
}
async function chatClick(e){
  if (e.target.closest('[data-claude-set]')) { S.acct = null; goClaudeSettings(); return; }
  const im = e.target.closest('.chat-img'); if (im) { const imgs = $$('.chat-img'), i = imgs.indexOf(im); S.chatBig = S.chatBig === i ? null : i; imgs.forEach((x, j) => x.classList.toggle('big', j === S.chatBig)); return; }
  const q = e.target.closest('[data-q]'); if (q) { chatSend(q.dataset.q); return; }
  const a = e.target.closest('[data-trade-url]'); if (!a) return; e.preventDefault();
  try { toast(await backend.call('open_link', {url: a.dataset.tradeUrl.replace(/&amp;/g, '&')}), 'Click Travel to Hideout there yourself.', 'ok', 3500); } catch (err) { toast('Could not open', err.message, 'error'); }
}

/* ---------------------------------------------------------------- settings */
function renderSettings(){
  const s = S.state.settings, el = $('#page-settings');
  const f = (id, label, input, note = '') => `<label class="field"><span class="label">${label}</span>${input}${note ? `<span class="field-note">${note}</span>` : ''}</label>`;
  const tg = (id, label, on) => `<label class="toggle"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}><span></span>${label}</label>`;
  el.innerHTML = `<div class="settings-grid">
    <div class="panel"><div class="panel-head"><h2>Trade</h2></div>
      ${f('s-league', 'League', `<div class="input-row"><input id="s-league" value="${esc(s.league)}"><button class="btn btn-ghost" id="btn-leagues" type="button">Load from site</button></div>`, 'Exactly as in the trade site address bar.')}
      <div class="grid2">${f('s-max', 'Results per search', `<input id="s-max" type="number" min="5" max="50" value="${s.max_results}">`, 'Up to this many: 10 straight away, 10 more per "Load more". Default 20, max 50.')}
      ${f('s-ttl', 'Reuse results for (s)', `<input id="s-ttl" type="number" min="0" value="${s.cache_ttl_s}">`, 'Repeat searches, recent searches and Load more inside this window make no requests. Default 300 (5 min).')}</div>
      <div class="grid2">${f('s-open', 'Open trade links in', `<select id="s-open"><option value="browser">My default browser</option><option value="signin">The sign-in window</option></select>`)}
      ${f('s-fmt', 'Link format', `<select id="s-fmt"><option value="q">Readable (?q=)</option><option value="b64">Short (PoB style)</option></select>`)}</div></div>
    <div class="panel"><div class="panel-head"><h2>Currency rates</h2></div>
      <p style="margin:0 0 8px" id="rates-line">${ratesLine(S.state.rates)}</p>
      <p class="fine" style="margin-top:0">Used by the budget filter, the scores' price efficiency, prices shown in ex and Ask Claude. Refreshed with the price-check data.</p>
      <details class="override" ${s.rates_override ? 'open' : ''}><summary>Override</summary>
        <div class="toggles" style="grid-template-columns:1fr;margin-top:8px">${tg('s-rates-ovr', 'Use my own rates instead of poe.ninja', s.rates_override)}</div>
        <div class="grid2">${f('s-div', '1 Divine = … Exalted', `<input id="s-div" type="number" step="any" min="0" value="${s.divine_to_ex}">`)}${f('s-chaos', '1 Chaos = … Exalted', `<input id="s-chaos" type="number" step="any" min="0" value="${s.chaos_to_ex}">`)}</div>
      </details></div>
    <div class="panel"><div class="panel-head"><h2>Price check</h2></div>
      <div class="toggles" style="grid-template-columns:1fr">${tg('s-pc-on', 'Enable the in-game price check hotkey', s.pricecheck_enabled)}</div>
      <div class="grid2">${f('s-hotkey', 'Hotkey', `<input id="s-hotkey" value="${esc(s.hotkey)}">`, 'e.g. F1, F2, ctrl+d, alt+q. Avoid Ctrl+D if you use Exiled Exchange 2.')}
      ${f('s-pcl', 'Price league', `<input id="s-pcl" value="${esc(s.pricecheck_league)}">`, '"auto" = poe.ninja\'s current league.')}</div>
      <div class="grid2">${f('s-refresh', 'Refresh every (min)', `<input id="s-refresh" type="number" min="10" value="${s.refresh_minutes}">`)}
      ${f('s-title', 'Window title must contain', `<input id="s-title" value="${esc(s.window_title_must_contain)}" placeholder="(any)">`, 'Set to "Path of Exile 2" if you also play PoE1.')}</div>
      <div class="grid2">${f('s-tt', 'Tooltip hides after (ms)', `<input id="s-tt" type="number" min="1000" value="${s.tooltip_timeout_ms}">`)}${f('s-px', '…or mouse moves (px)', `<input id="s-px" type="number" min="5" value="${s.tooltip_move_px}">`)}</div></div>
    <div class="panel"><div class="panel-head"><h2>Account &amp; privacy</h2></div>
      <div class="grid2">${f('s-acct', 'Account name <span class="ex">(e.g. name#1234)</span>', `<input id="s-acct" value="${esc(s.account_name)}" placeholder="name#1234">`, 'Your pathofexile.com account name with its #1234 tag (top right on the website). Optional.')}
      ${f('s-char', 'Character name <span class="ex">(e.g. MyCharacter)</span>', `<input id="s-char" value="${esc(s.character_name)}" placeholder="MyCharacter">`, '<span id="s-char-note">The name you picked when you created the character, not its class. Shown in the Character header; optional.</span>')}</div>
      <div class="toggles" style="grid-template-columns:1fr">${tg('s-remember', 'Stay signed in between launches (WebView2 keeps its own cookies)', s.remember_signin)}
        ${tg('s-signin-startup', 'Check pathofexile.com sign-in when PoeGoat starts (loads the site in the hidden sign-in window)', s.signin_check_at_startup)}</div>
      <div class="toggles" style="grid-template-columns:1fr">${tg('s-debug', 'Debug logging (also saves the last raw trade search to logs/last_fetch.json, seller names removed)', s.debug_logging)}</div>
      <div class="input-row" style="margin:6px 0 10px"><button class="btn btn-ghost btn-sm" type="button" id="btn-diag">Copy diagnostics</button>
        <button class="btn btn-ghost btn-sm" type="button" id="btn-logs">Open logs folder</button></div>
      <p class="fine">The app never sees or stores your password and never reads cookies. Your PoB code, searches and price history stay in a local SQLite file. The trade API is unofficial: the app searches only when you click, at a human pace.</p></div>
    <div class="panel" id="claude-settings"><div class="panel-head"><h2>Ask Claude</h2><span class="tag tag-muted">optional</span></div>
      ${claudeKeyForm(true)}</div>
    <div class="panel" id="connector-panel"><div class="panel-head"><h2>Use PoeGoat in the Claude app</h2><span class="tag tag-muted">optional</span></div>
      <p style="margin:0 0 10px">Lets the Claude desktop app on this PC use PoeGoat's tools: live trade search through your signed-in window, price checks, your character, Path of Building and the passive tree. What they return goes to Claude as part of your chat there.</p>
      <div id="connector-body" aria-live="polite"><p class="fine">Checking for the Claude app…</p></div></div>
    <div class="panel"><div class="panel-head"><h2>Build</h2></div>
      <div class="grid2">${f('s-quest-spirit', 'Quest Spirit (added to PoB)', `<input id="s-quest-spirit" type="number" min="0" max="500" step="1" value="${esc(s.quest_spirit)}">`, 'Path of Building exports often miss the Spirit from campaign quests (1.0: +30, +30, +40 = 100). It is added before blockers and scores. Set 0 if your PoB already counts it.')}
      <div></div></div>
      <div class="toggles" style="grid-template-columns:1fr">${tg('s-clip', 'Offer to update my build when I copy a new PoB code (checks the clipboard while PoeGoat is in front; never applies it by itself)', s.clipboard_watch)}</div></div>
    <div class="panel" id="about-panel"><div class="panel-head"><h2>About &amp; updates</h2></div>
      <p style="margin:0 0 10px">PoeGoat <b>${esc(S.state.version)}</b></p>
      <div class="input-row"><button class="btn btn-ghost" type="button" id="btn-update-check">Check for updates</button>
        <button class="btn btn-gold" type="button" id="btn-update-install" hidden>Update</button></div>
      <p class="fine" id="update-line">PoeGoat checks GitHub for a new version when it starts (at most every 6 hours).</p></div>
  </div>
  <div class="save-bar"><button class="btn btn-gold btn-lg" id="btn-save-settings">Save settings</button></div>`;
  $('#s-open').value = s.open_links_in; $('#s-fmt').value = s.link_format;
  const charCheck = () => { const w = classWarning($('#s-char').value); const n = $('#s-char-note'); n.classList.toggle('v-warn', !!w);
    n.textContent = w || 'The name you picked when you created the character, not its class. Shown in the Character header; optional.'; };
  $('#s-char').oninput = charCheck; charCheck();
  $('#btn-leagues').onclick = async () => { try { const l = await backend.call('load_leagues'); toast('Leagues on the trade site', l.map(x => x.id).join(' · '), 'info', 8000); } catch (e) { toast('Could not load leagues', e.message, 'error'); } };
  $('#btn-save-settings').onclick = saveSettings;
  wireClaudeKeyForm($('#claude-settings'));
  $('#btn-diag').onclick = async () => { try { copy(await backend.call('diagnostics'), 'Diagnostics copied: paste them into your bug report'); } catch (e) { toast('Could not collect diagnostics', e.message, 'error'); } };
  $('#btn-logs').onclick = async () => { try { toast(await backend.call('open_logs'), '', 'info', 4000); } catch (e) { toast('Could not open logs', e.message, 'error'); } };
  $('#btn-update-check').onclick = () => checkUpdates(true);
  $('#btn-update-install').onclick = installUpdate;
  if (S.update) showUpdateInSettings(S.update);
  loadConnector();
}

/* ---------------------------------------------------------------- PoeGoat in the Claude app (v0.7.0) */
async function loadConnector(on){
  const el = $('#connector-body'); if (!el) return;
  let st;
  try {
    st = on === undefined ? await backend.call('connector_status') : await backend.call('connector_set', {on});
    if (on === true) toast('Added to the Claude app', 'Now quit the Claude app from the system tray (right-click its icon → Quit) and open it again.', 'ok', 9000);
    if (on === false) toast('Removed from the Claude app', 'Restart the Claude app to finish.', 'info', 5000);
  } catch (e) {
    if (on === undefined) { el.innerHTML = `<p class="fine v-warn">${esc(e.message)}</p>`; return; }
    toast(on ? 'Could not add PoeGoat' : 'Could not remove PoeGoat', e.message, 'error', 9000);
    return loadConnector();
  }
  const ready = st.enabled && st.current, warn = st.error ? `<p class="fine v-warn">${esc(st.error)}</p>` : '';
  if (!st.program_found) el.innerHTML = `<p class="fine v-warn">poegoat-mcp.exe is missing from the PoeGoat folder. Reinstall PoeGoat.</p>`;
  else if (!st.claude_found) el.innerHTML = `<p class="fine">The Claude desktop app wasn't found on this PC. Install it from <b>claude.ai/download</b>, open it once, then check again.</p>
    <button class="btn btn-ghost btn-sm" type="button" id="conn-check">Check again</button>`;
  else el.innerHTML = `${warn}${ready ? `<p style="margin:0 0 8px"><span class="tag tag-ok">On</span> ${st.calls ? `Used ${st.calls} time${st.calls === 1 ? '' : 's'} since PoeGoat opened.` : 'Keep PoeGoat open and signed in while you use it.'}</p>` : ''}
    <div class="input-row">${ready ? '' : `<button class="btn btn-gold" type="button" id="conn-on">${st.added ? 'Repair' : 'Add to the Claude app'}</button>`}
      ${st.enabled || st.added ? '<button class="btn btn-ghost" type="button" id="conn-off">Remove</button>' : ''}</div>
    <p class="fine">Adds a "poegoat" entry to the Claude app's settings file and keeps a backup. The tools only read, search and calculate: nothing buys, travels or touches the game.</p>`;
  if ($('#conn-on')) $('#conn-on').onclick = () => loadConnector(true);
  if ($('#conn-off')) $('#conn-off').onclick = () => loadConnector(false);
  if ($('#conn-check')) $('#conn-check').onclick = () => loadConnector();
}

/* ---------------------------------------------------------------- updates */
function showUpdateInSettings(u){
  const line = $('#update-line'), btn = $('#btn-update-install'); if (!line) return;
  line.textContent = u.message || '';
  if (u.status === 'available') { btn.hidden = false; btn.textContent = u.can_install ? `Update to v${u.latest}` : 'Open download page'; }
  else btn.hidden = true;
}
async function checkUpdates(force){
  const b = $('#btn-update-check'); if (b) b.disabled = true;
  if (force && $('#update-line')) $('#update-line').textContent = 'Checking GitHub for a newer version…';
  try {
    const u = S.update = await backend.call('update_check', {force});
    showUpdateInSettings(u);
    if (u.status === 'available') {
      const t = toast(`Update to v${u.latest} available`, u.can_install ? 'Installs in a few seconds; PoeGoat restarts by itself.' : 'Download it from the Releases page.', 'ok', 0, 'update');
      if (t && !t.querySelector('.btn')) { const x = document.createElement('button'); x.className = 'btn btn-gold'; x.style.marginTop = '8px';
        x.textContent = u.can_install ? `Update to v${u.latest}` : 'Open download page'; x.onclick = installUpdate; t.firstElementChild.appendChild(x); }
    } else if (force) toast(u.status === 'up_to_date' ? 'Up to date' : 'Update check', u.message, u.status === 'error' ? 'error' : 'info', 5000);
  } catch (e) { if (force) toast('Update check failed', e.message, 'error'); }
  finally { if (b) b.disabled = false; }
}
async function installUpdate(){
  const u = S.update || {};
  if (!u.can_install) { try { await backend.call('open_releases'); } catch (e) { toast('Open this page', u.releases_url || '', 'info', 10000); } return; }
  $$('#toasts [data-key="update"] .btn, #btn-update-install').forEach(b => b.disabled = true);
  toast('Downloading update…', 'Checking its SHA-256 checksum, then PoeGoat closes and the installer takes over.', 'info', 0, 'update');
  try { await backend.call('update_install'); toast('Installing update…', 'PoeGoat will reopen by itself.', 'ok', 0, 'update'); }
  catch (e) { toast('Update failed', e.message, 'error', 12000, 'update'); $$('#toasts [data-key="update"] .btn, #btn-update-install').forEach(b => b.disabled = false); }
}
async function saveSettings(){
  const v = id => $('#' + id).value, n = id => Number($('#' + id).value), c = id => $('#' + id).checked;
  try {
    const s = await backend.call('save_settings', {values: {league: v('s-league').trim(), max_results: n('s-max'), cache_ttl_s: n('s-ttl'), open_links_in: v('s-open'), link_format: v('s-fmt'),
      rates_override: c('s-rates-ovr'), divine_to_ex: n('s-div'), chaos_to_ex: n('s-chaos'), pricecheck_enabled: c('s-pc-on'), hotkey: v('s-hotkey').trim() || 'F1', pricecheck_league: v('s-pcl').trim() || 'auto',
      refresh_minutes: n('s-refresh'), window_title_must_contain: v('s-title'), tooltip_timeout_ms: n('s-tt'), tooltip_move_px: n('s-px'),
      account_name: v('s-acct').trim(), character_name: v('s-char').trim(), remember_signin: c('s-remember'),
      signin_check_at_startup: c('s-signin-startup'), quest_spirit: n('s-quest-spirit'), clipboard_watch: c('s-clip'),
      debug_logging: c('s-debug'), ...($('#s-save-chats') ? {save_chats: c('s-save-chats')} : {})}});
    const hk = s._hotkey, warn = s._warning; if (s._rates) { S.state.rates = s._rates; const rl = $('#rates-line'); if (rl) rl.innerHTML = ratesLine(s._rates); }
    delete s._hotkey; delete s._warning; delete s._rates; S.state.settings = s; $('#league-chip').textContent = s.league;
    S.character = null;                         // quest Spirit / name may change the Character page
    toast('Settings saved', hk ? hk.message : '', 'ok', 3500);
    if (warn) toast('Check the character name', warn, 'warn', 9000);
  } catch (e) { toast('Could not save', e.message, 'error'); }
}

/* ---------------------------------------------------------------- modals & sync */
let lastFocus = null;
function openModal(sel){ lastFocus = document.activeElement; const m = $(sel); m.hidden = false; const f = m.querySelector('input,textarea,button:not([data-close])'); if (f) f.focus(); }
function closeModal(m){ m.hidden = true; if (lastFocus) lastFocus.focus(); }
function openSync(){ $('#sync-account').value = S.state.settings.account_name || ''; $('#sync-character').value = S.state.settings.character_name || ''; $('#sync-result').hidden = true; openModal('#sync-modal'); }
async function doSync(mode){
  const btn = mode === 'pob' ? $('#btn-sync-pob') : $('#btn-sync-account'), icon = $('#btn-sync-icon'), out = $('#sync-result');
  if (mode === 'account' && classWarning($('#sync-character').value) && !confirm(classWarning($('#sync-character').value) + '\n\nSync anyway?')) return;
  btn.disabled = true; icon.classList.add('spinning'); out.hidden = true;
  try {
    if (mode === 'account') await backend.call('save_settings', {values: {account_name: $('#sync-account').value.trim(), character_name: $('#sync-character').value.trim()}});
    const r = await backend.call('sync_character', {mode, code: $('#sync-pob').value, character: $('#sync-character').value.trim() || null});
    S.character = r.overview; resetTreeViews(); await loadState();
    out.className = 'sync-result ok'; out.hidden = false;
    out.textContent = mode === 'pob' ? `Build updated: ${r.overview.archetype}` : `Synced ${r.overview.character_name}'s gear. Stats are from your last PoB import.`;
    toast('Character synced', mode === 'pob' ? 'From PoB code' : 'Gear from your account', 'ok', 3500);
    if (S.page === 'character') renderCharacter();
    setTimeout(() => closeModal($('#sync-modal')), 900);
  } catch (e) {
    out.className = 'sync-result err'; out.hidden = false;
    out.textContent = (mode === 'account' ? 'Account sync failed: ' : '') + e.message + (mode === 'account' ? ' Use "Paste new PoB code" instead.' : '');
  } finally { btn.disabled = false; icon.classList.remove('spinning'); }
}
async function openSignin(){
  try { const si = await backend.call('open_signin'); setSignin(si);
    if (si.state !== 'signed_in') toast('Sign in to pathofexile.com', 'Use the sign-in window and complete any Cloudflare check there yourself. It hides by itself once you are signed in.', 'info', 7000, 'signin'); }
  catch (e) { toast('Could not open sign-in', e.message, 'error'); } }
async function copy(text, msg){
  let ok = false; try { await navigator.clipboard.writeText(text); ok = true; } catch (e) { try { ok = await backend.call('copy_text', {text}); } catch (_) {} }
  if (!ok) { const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select(); ok = document.execCommand('copy'); ta.remove(); }
  toast(ok ? msg : 'Copy failed', ok ? '' : text, ok ? 'ok' : 'error', 2500);
}

/* ---------------------------------------------------------------- clipboard PoB code */
// Asks Python whether the clipboard holds a NEW PoB code (decoded at most once per copy). Only while
// PoeGoat is the focused window; never applies anything by itself.
let clipBusy = false, clipOffer = null;
async function checkClipboard(){
  if (clipBusy || !S.state || S.state.settings.clipboard_watch === false || document.visibilityState !== 'visible' || !document.hasFocus()) return;
  clipBusy = true;
  try {
    const r = await backend.call('clipboard_pob');
    const bar = $('#clip-banner');
    if (r.found) { clipOffer = r; const sm = r.summary || {};
      $('#clip-what').textContent = `(${[sm.ascendancy && sm.ascendancy !== '?' ? sm.ascendancy : sm.class_name, sm.level ? 'level ' + sm.level : ''].filter(Boolean).join(', ')})`; bar.hidden = false; }
    else if (!r.found && clipOffer) { clipOffer = null; bar.hidden = true; }
  } catch (_) {} finally { clipBusy = false; }
}
$('#btn-clip-apply').onclick = async () => {
  if (!clipOffer) return; const b = $('#btn-clip-apply'); b.disabled = true;
  try { const r = await backend.call('clipboard_pob_apply', {hash: clipOffer.hash}); S.character = r.overview; resetTreeViews(); await loadState();
    $('#clip-banner').hidden = true; clipOffer = null; toast('Build updated', 'From the PoB code on your clipboard', 'ok', 3500); if (S.page === 'character') renderCharacter(); }
  catch (e) { toast('Could not update the build', e.message, 'error'); } finally { b.disabled = false; }
};
$('#btn-clip-dismiss').onclick = async () => { if (clipOffer) { try { await backend.call('clipboard_pob_dismiss', {hash: clipOffer.hash}); } catch (_) {} } clipOffer = null; $('#clip-banner').hidden = true; };
window.addEventListener('focus', () => setTimeout(checkClipboard, 150));
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') setTimeout(checkClipboard, 150); });

/* ---------------------------------------------------------------- boot */
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    const modal = $$('.modal-backdrop').find(m => !m.hidden);
    if (modal) closeModal(modal);
    else if (closeMenus()) e.preventDefault();
    else if (T.running && S.page === 'trade') { e.preventDefault(); cancelSearch(); }   // Esc cancels a running search
  }
  if (e.altKey && ['1','2','3','4','5'].includes(e.key)) { e.preventDefault(); go(['character','trade','prices','claude','settings'][+e.key - 1]); }
  if (e.ctrlKey && e.key.toLowerCase() === 'r') { e.preventDefault(); openSync(); }
  if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); go('trade'); waitTrade().then(() => { const i = T.typeit ? $('#req-text') : $('#item-search'); i.focus(); i.select(); }); }
});
$$('.modal-backdrop').forEach(m => { m.addEventListener('click', e => { if (e.target === m || e.target.closest('[data-close]')) closeModal(m); }); });
$('#btn-sync').onclick = openSync; $('#btn-sync-icon').onclick = openSync; $('#btn-signin').onclick = openSignin; $('#btn-signout').onclick = signOut;
$('#btn-sync-account').onclick = () => doSync('account'); $('#btn-sync-pob').onclick = () => doSync('pob');
$('#sync-character').oninput = () => { const w = classWarning($('#sync-character').value), n = $('#sync-character-note');
  n.classList.toggle('v-warn', !!w); n.textContent = w || 'Optional; empty = the character you played last. Not the class.'; };
$('#btn-refs-add').onclick = async () => { try { const r = await backend.call('add_reference', {code: $('#refs-input').value}); S.character = r.overview; closeModal($('#refs-modal')); renderCharacter(); toast('Reference builds added', r.added.join(', '), 'ok'); } catch (e) { toast('Could not add', e.message, 'error'); } };
(async function boot(){
  await backend.ready();
  try { await loadState(); } catch (e) { document.body.insertAdjacentHTML('afterbegin', errorCard('Backend not reachable', e.message)); return; }
  go(location.hash.slice(1) || (S.state.has_build ? 'character' : 'character'));
  setInterval(async () => { try { setSignin(await backend.call('signin_status')); } catch (_) {} }, 3000);   // cached in Python: cheap
  setInterval(setSyncMeta, 30000);
  if (!S.state.demo) setTimeout(() => checkUpdates(false), 3000);
  setInterval(checkClipboard, 4000); setTimeout(checkClipboard, 1000);
})();
