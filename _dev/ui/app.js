'use strict';
/* ======================================================================================
   VOLT 4 UI (v3 base + ui/js pages). Single file, vanilla JS (ES2018), no external resources.
   Talks to the elevated backend JSON API (/api/*), live updates via SSE with polling fallback.
   ====================================================================================== */

// ---------- tiny helpers ----------
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.prototype.slice.call((r || document).querySelectorAll(s));
const ESC = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, c => ESC[c]); }
function isNum(v) { return v !== null && v !== undefined && v !== '' && isFinite(+v); }
function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
function arr(v) { return Array.isArray(v) ? v : []; }
function obj(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
function first() { for (let i = 0; i < arguments.length; i++) { const v = arguments[i]; if (v !== undefined && v !== null && v !== '') return v; } return null; }
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function median(a) { const s = a.filter(isNum).map(Number).sort((x, y) => x - y); if (!s.length) return null; const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; }

// ---------- i18n: chrome strings live here as {pt, en}; backend texts arrive as {en, pt} ----------
const P = (pt, en) => ({pt: pt, en: en});
const STR = {};
function addStr(o) { Object.assign(STR, o); }
const MISSING = [];
window.__voltMissing = MISSING;
function t(k) {
  const e = STR[k];
  let s;
  if (!e) { if (MISSING.indexOf(k) < 0) MISSING.push(k); s = k; } else s = e[S.lang] || e.pt;
  if (arguments.length > 1) { const a = arguments; s = s.replace(/\{(\d)\}/g, (m, i) => (a[+i + 1] != null ? a[+i + 1] : '')); }
  return s;
}
function tx(o) {
  if (o == null) return '';
  if (typeof o === 'string' || typeof o === 'number') return String(o);
  if (typeof o === 'object') return o[S.lang] || o.pt || o.en || '';
  return String(o);
}

// ---------- number, size and date formatting (pt-BR decimal comma, tabular mono, unit in tertiary) ----------
function fmtN(v, dec) {
  if (!isNum(v)) return null;
  v = +v;
  const a = Math.abs(v);
  if (dec == null) dec = a >= 100 ? 0 : a >= 10 ? 1 : 2;
  let s = v.toFixed(dec);
  let neg = s[0] === '-';
  if (neg) s = s.slice(1);
  let parts = s.split('.');
  if (a >= 100000) parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, S.lang === 'pt' ? '.' : ',');
  if (neg && /^[0.,]+$/.test(parts.join(''))) neg = false;
  return (neg ? '-' : '') + parts[0] + (parts[1] ? (S.lang === 'pt' ? ',' : '.') + parts[1] : '');
}
function N(v, dec, unit, missing) {
  const s = fmtN(v, dec);
  if (s == null) return '<span class="nm">' + esc(missing || t('not_measured')) + '</span>';
  return '<span class="q"><span class="num">' + s + '</span>' + (unit ? '<span class="unit">&thinsp;' + esc(unit) + '</span>' : '') + '</span>';
}
function cap1(s) { s = String(s || ''); return s.charAt(0).toUpperCase() + s.slice(1); }
function sgn(v, dec) { const s = fmtN(v, dec); return s == null ? null : (+v > 0 && s.replace(/[0.,]/g, '') !== '' ? '+' + s : s); }
function bytesParts(b) {
  if (!isNum(b)) return null;
  b = +b;
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (Math.abs(b) >= 1024 && i < u.length - 1) { b /= 1024; i++; }
  return [fmtN(b, i === 0 ? 0 : b >= 100 ? 0 : 1), u[i]];
}
function B(b, missing) {
  const p = bytesParts(b);
  if (!p) return '<span class="nm">' + esc(missing || t('not_measured')) + '</span>';
  return '<span class="q"><span class="num">' + p[0] + '</span><span class="unit">&thinsp;' + p[1] + '</span></span>';
}
function Btxt(b) { const p = bytesParts(b); return p ? p[0] + ' ' + p[1] : ''; }
function parseDate(s) {
  if (!s) return null;
  if (typeof s === 'number') return new Date(s > 1e12 ? s : s * 1000);
  let d = new Date(String(s).replace(' ', 'T'));
  return isNaN(d.getTime()) ? null : d;
}
const MON_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function p2(n) { return (n < 10 ? '0' : '') + n; }
function fmtDate(s, withTime) {
  const d = parseDate(s);
  if (!d) return s ? esc(s) : '';
  const now = new Date();
  const time = withTime === false ? '' : ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes());
  const yr = d.getFullYear() !== now.getFullYear() ? (S.lang === 'pt' ? '/' + d.getFullYear() : ' ' + d.getFullYear()) : '';
  if (S.lang === 'pt') return p2(d.getDate()) + '/' + p2(d.getMonth() + 1) + yr + time;
  return MON_EN[d.getMonth()] + ' ' + d.getDate() + yr + time;
}
function rel(s) {
  const d = parseDate(s);
  if (!d) return '';
  const sec = Math.max(0, (Date.now() - d.getTime()) / 1000);
  if (sec < 45) return t('rel_now');
  if (sec < 3600) return t('rel_min', Math.round(sec / 60));
  if (sec < 86400) return t('rel_h', Math.round(sec / 3600));
  return t('rel_d', Math.round(sec / 86400));
}

// ---------- icons (inline SVG, 16px, 1.5px stroke) ----------
const ICONS = {
  home: '<path d="M2.5 7.2 8 2.8l5.5 4.4V13a.5.5 0 0 1-.5.5H9.6V9.8H6.4v3.7H3a.5.5 0 0 1-.5-.5z"/>',
  tune: '<path d="M2.5 4h11M2.5 8h11M2.5 12h11"/><circle cx="10.5" cy="4" r="1.6" fill="#1A1D22"/><circle cx="5.5" cy="8" r="1.6" fill="#1A1D22"/><circle cx="9" cy="12" r="1.6" fill="#1A1D22"/>',
  gauge: '<path d="M2.2 11.5a5.8 5.8 0 1 1 11.6 0"/><path d="M8 11.5l2.8-3.8"/><path d="M4.2 7.3l.8.6M8 4.6v1M11.8 7.3l-.8.6"/>',
  clean: '<path d="M3 4.5h10M6.4 4.5V2.8h3.2v1.7M4.4 4.5l.7 8.7h5.8l.7-8.7M6.8 7v4M9.2 7v4"/>',
  report: '<path d="M4 2.5h5l3 3v8H4z"/><path d="M9 2.5v3h3M6 8.5h4M6 11h4"/>',
  gear: '<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v2M8 12.2v2M1.8 8h2M12.2 8h2M3.6 3.6 5 5M11 11l1.4 1.4M3.6 12.4 5 11M11 5l1.4-1.4"/>',
  chev: '<path d="M6 3.5 10.5 8 6 12.5"/>',
  chevd: '<path d="M3.5 6 8 10.5 12.5 6"/>',
  ext: '<path d="M9.2 2.5h4.3v4.3M13.5 2.5 7.6 8.4M11.5 9.6v3.9h-9v-9h3.9"/>',
  x: '<path d="M4 4l8 8M12 4l-8 8"/>',
  copy: '<rect x="5.5" y="5.5" width="8" height="8" rx="1"/><path d="M10.5 5.5v-3h-8v8h3"/>',
  folder: '<path d="M2 4h4.2l1.5 1.6H14V13H2z"/>',
  play: '<path d="M5 3.4v9.2l7.2-4.6z"/>',
  refresh: '<path d="M13.2 8A5.2 5.2 0 1 1 11.6 4.3"/><path d="M13.2 2.6v2.7h-2.7"/>',
  shield: '<path d="M8 1.8 13 3.7v4c0 3-2.2 5.3-5 6.5-2.8-1.2-5-3.5-5-6.5v-4z"/>',
  plug: '<path d="M6 1.8v3M10 1.8v3M4.4 4.8h7.2v2.6a3.6 3.6 0 0 1-7.2 0zM8 11v3.2"/>',
  bat: '<rect x="1.8" y="4.8" width="11" height="6.4" rx="1"/><path d="M14.2 7v2"/>',
  search: '<circle cx="7" cy="7" r="4.4"/><path d="M10.4 10.4 14 14"/>',
  list: '<path d="M2.5 4h11M2.5 8h11M2.5 12h7"/>',
  undo: '<path d="M5.4 6.4H10a3.4 3.4 0 0 1 0 6.8H6.2"/><path d="M7.9 3.9 5.4 6.4l2.5 2.5"/>',
  timer: '<circle cx="8" cy="9" r="5"/><path d="M8 6.5V9l1.6 1.2M6.5 2h3"/>',
  bolt: '<path d="M9.2 1.2 3.2 9.1h4.4l-1 5.7 6.2-8.2H8.3z"/>',
  info: '<circle cx="8" cy="8" r="6"/><path d="M8 7.2v4M8 4.9v.1"/>'
};
function ic(n, cls) { return '<svg class="ic ' + (cls || '') + '" viewBox="0 0 16 16" aria-hidden="true">' + (ICONS[n] || '') + '</svg>'; }

// ---------- global state ----------
const S = {
  lang: 'pt', booted: false, offline: false, authLost: false,
  st: null, scan: null, catalog: null, fixes: null, plan: null, journal: null, runs: null, ab: null, net: null,
  stressHist: null, tools: null, startup: null, programs: null, disk: null, games: null, reportHist: null,
  summary: null, settings: null, log: null, scanHist: null, mon: null,
  clean: null, cleanSel: null, lastReport: null,
  jobs: {}, jobOrder: [], events: [], staged: {}, profile: null, tele: [], loading: {},
  route: {page: 'inicio', tab: null, q: {}},
  ui: {open: {}, area: '', q: '', checks: 'all', checksAll: false, specOpen: false, drawer: false, actF: 'all',
       abSel: null, capSel: null, stressKind: 'cpu', stressSec: 120, capSec: 60, capProc: '', capCountdown: true,
       abRounds: 3, abWork: 'cpu_sustained', abTarget: '', diskRoot: '', rptOpt: {frames: true, programs: true, mask: true, log: true}}
};

// CSRF token injected by the server as <meta name="volt-csrf" content="...">; read once, sent on every non-GET.
let CSRF = null;
function csrf() {
  if (CSRF == null) { CSRF = ''; $$('meta[name="volt-csrf"]').forEach(m => { if (!CSRF && m.content) CSRF = m.content; }); }
  return CSRF;
}
// ---------- API layer (cookie auth is automatic; JSON bodies; errors become toasts) ----------
async function api(path, opt) {
  opt = opt || {};
  const init = {method: opt.method || 'GET', headers: {}, credentials: 'same-origin', cache: 'no-store'};
  if (opt.body !== undefined) {
    init.method = opt.method || 'POST';
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opt.body);
  }
  if (init.method !== 'GET') init.headers['X-Volt-CSRF'] = csrf();
  let r;
  try {
    r = await fetch(path, init);
  } catch (e) {
    if (!S.offline) { S.offline = true; renderBanners(); }
    if (!opt.quiet) toast(t('err_offline'), 'err', String(e && e.message || e));
    return null;
  }
  if (S.offline) { S.offline = false; renderBanners(); }
  let data = null;
  try { const txt = await r.text(); data = txt ? JSON.parse(txt) : {}; } catch (e) { data = {}; }
  if (!r.ok) {
    if (r.status === 401 || r.status === 403) { if (!S.authLost) { S.authLost = true; renderBanners(); } }
    if (!opt.quiet) toast(data && data.error ? tx(data.error) : t('err_http', r.status), 'err', data && data.detail ? String(data.detail) : path);
    return null;
  }
  return data;
}
const LOADERS = {
  st: '/api/state', scan: '/api/scan/latest', catalog: '/api/catalog', fixes: '/api/fixes',
  plan: () => '/api/plan' + (S.ui.profile ? '?profile=' + encodeURIComponent(S.ui.profile) : ''),
  journal: '/api/journal', runs: '/api/bench/runs', ab: '/api/bench/ab/results', procs: '/api/bench/processes',
  net: '/api/net/last', stressHist: '/api/stress/history', tools: '/api/tools', startup: '/api/startup',
  programs: '/api/programs', games: '/api/games', reportHist: '/api/report/list', summary: '/api/report/summary',
  settings: '/api/settings', log: '/api/log?tail=200', scanHist: '/api/scan/history', guides: '/api/guides',
  cleanItems: '/api/cleaner/items', disk: '/api/disk'
};
const QUIET = {fixes: 1, net: 1, reportHist: 1, scanHist: 1, log: 1, summary: 1, guides: 1, procs: 1, cleanItems: 1};
function load(keys, force) {
  return Promise.all(keys.map(k => {
    if (!force && S[k] != null) return null;
    if (S.loading[k]) return S.loading[k];
    const url = typeof LOADERS[k] === 'function' ? LOADERS[k]() : LOADERS[k];
    S.loading[k] = api(url, {quiet: !!QUIET[k]}).then(d => {
      S[k] = d == null ? (S[k] && !S[k]._err ? S[k] : {_err: true}) : d;
      S.loading[k] = null;
      if (k === 'settings' && d) applySettings(d);
      if (k === 'st' && d) applyState(d);
      if (k === 'cleanItems' && d && d.last_analysis && !S.clean) { S.clean = d.last_analysis; S.cleanSel = null; }
    });
    return S.loading[k];
  }));
}
function applyState(st) { if (st.lang && !S.langFixed) setLangLocal(st.lang); }
function applySettings(se) { if (se.lang && !S.langFixed) setLangLocal(se.lang); }
function setLangLocal(l) { S.lang = l === 'en' ? 'en' : 'pt'; document.documentElement.lang = S.lang === 'pt' ? 'pt-BR' : 'en'; }

// ---------- data normalization (tolerates ARCHITECTURE section 5 and U1 section 3.5 shapes) ----------
function listOf(d, key) { if (Array.isArray(d)) return d; const o = obj(d); return arr(o[key] || o.items || o.results || o.entries || o.list); }
const RISK_LV = {none: 0, low: 1, medium: 2, med: 2, high: 3};
function normItem(r, src) {
  if (!r || typeof r !== 'object' || !r.id) return null;
  const it = {raw: r, src: src || 'catalog', id: String(r.id)};
  it.title = r.title || r.name || it.id;
  it.area = String(r.area || r.cat || 'sistema').toLowerCase();
  it.kind = r.kind || (src === 'fix' ? 'fix' : 'change');
  if (r.recommend === 'no' || r.placebo === true) it.kind = 'no';
  it.why = r.why || r.what || null;
  it.what = r.what && r.why ? r.what : null;
  it.params = arr(r.params);
  if (!it.params.length && r.param) it.params = [{name: tx(r.param)}];
  const ev = r.evidence;
  it.evidence = ev && typeof ev === 'object' ? {level: ev.level || null, sources: arr(ev.sources).slice(), text: ev.text || null} : {level: ev || null, sources: []};
  const e = r.expected;
  if (e && typeof e === 'object' && (e.en != null || e.pt != null)) it.expected = {text: e, basis: r.basis || null};
  else if (e && typeof e === 'object') {
    it.expected = {metric: e.metric || null, low: first(e.low_pct, e.low), high: first(e.high_pct, e.high), unit: e.unit || '%', note: e.note || null, basis: e.basis || 'literature', text: e.text || null};
    arr(e.sources).forEach(u => it.evidence.sources.push(typeof u === 'string' ? {url: u, title: u} : u));
  } else it.expected = e ? {text: e} : null;
  const m = r.measured;
  if (m && typeof m === 'object' && (isNum(m.delta_pct) || m.verdict || m.exact)) {
    it.measured = {metric: m.metric || (it.expected && it.expected.metric), delta: m.delta_pct, noise: m.noise_pct,
      lo: m.ci_low, hi: m.ci_high, nOn: first(m.runs_on, m.n), nOff: first(m.runs_off, m.n), verdict: m.verdict || null,
      when: m.when || null, method: m.method || null, exact: m.exact || null, unit: m.unit || '%'};
    if (!it.measured.verdict && isNum(m.delta_pct)) {
      const nz = Math.max(3, +m.noise_pct || 0);
      it.measured.verdict = Math.abs(m.delta_pct) <= nz ? 'no_effect' : (m.delta_pct > 0 ? 'gain' : 'loss');
    }
  } else it.measured = null;
  it.exact = r.exact || null;
  it.measurable = r.measurable || null;
  const rk = r.risk;
  it.risk = rk && typeof rk === 'object' ? {level: rk.level || 'low', text: rk.text || null} : {level: rk || 'low', text: r.risk_text || null};
  it.riskLv = RISK_LV[it.risk.level] != null ? RISK_LV[it.risk.level] : 1;
  const nd = obj(r.needs);
  it.needs = {admin: !!first(nd.admin, r.admin), reboot: !!first(nd.reboot, r.reboot), relogin: !!nd.relogin, ac: !!nd.ac_power};
  it.anticheat = r.anticheat || null;
  it.undo = r.undo || null;
  it.conflicts = arr(r.conflicts);
  let s = r.state || 'unknown';
  if (s === 'on') s = r.by_volt ? 'applied' : 'at_target';
  else if (s === 'off') s = 'original';
  if (r.applicable === false) s = 'na';
  it.state = s;
  it.recommended = r.recommended != null ? !!r.recommended : !!r.auto_safe;
  it.rank = isNum(r.rank) ? +r.rank : 999;
  it.whyNot = r.why_not || null;
  it.now = r.current_text || null;
  it.goal = r.target_text || null;
  it.steps = arr(r.steps);
  it.links = arr(r.links);
  it.verify = r.verify || null;
  it.experimental = !!r.experimental;
  it.cost = r.cost || null;
  it.legacy = !!(r.legacy || r.legacy_v2);
  it.hidden = !!r.hidden;
  it.family = r.dynamic && r.family ? String(r.family) : null;
  it.todo = !!r.todo;
  it.worse = !!r.worse_here;
  if (!it.cost && r.effort_label) it.cost = r.effort_label;
  const dis = obj(obj(S.settings).cat_dismissed)[it.id] || obj(obj(S.settings).dismissed)[it.id];
  it.dismissed = r.dismissed || dis || null;
  return it;
}
function items() {
  if (S._itemsCache && S._itemsCache.c === S.catalog && S._itemsCache.f === S.fixes && S._itemsCache.s === S.settings) return S._itemsCache.v;
  const out = [];
  const seen = {};
  listOf(S.catalog, 'items').forEach(r => { const it = normItem(r, 'catalog'); if (it && !it.hidden && !seen[it.id]) { seen[it.id] = 1; out.push(it); } });
  listOf(S.fixes, 'fixes').forEach(r => { const it = normItem(r, 'fix'); if (it && !it.hidden && !seen[it.id]) { seen[it.id] = 1; out.push(it); } });
  S._itemsCache = {c: S.catalog, f: S.fixes, s: S.settings, v: out};
  return out;
}
function itemById(id) { return items().filter(i => i.id === id)[0] || guideItems().filter(i => i.id === id)[0] || null; }
function famChildren(f) { return items().filter(i => i.family === f && !i.dismissed); }
function guideItems() {
  if (S._gCache && S._gCache.p === S.plan && S._gCache.g === S.guides && S._gCache.c === S.catalog) return S._gCache.v;
  const out = [], seen = {};
  const add = (r, src) => { const it = normItem(r, src); if (!it || seen[it.id]) return; seen[it.id] = 1; it.kind = 'guide'; out.push(it); };
  listOf(S.plan, 'items').filter(p => p && p.kind === 'guide' && p.ref).forEach(p => { add(Object.assign({}, p, {id: p.ref, rank: isNum(p.order) ? p.order : 900}), 'plan'); seen['guide_' + p.ref] = 1; });
  listOf(S.guides, 'items').forEach(g => { if (g && g.id) { add(Object.assign({}, g, {rank: 900}), 'advisor'); seen['guide_' + g.id] = 1; } });
  listOf(S.catalog, 'items').forEach(r => { if (r && r.kind === 'guide' && r.id && !seen[r.id] && !seen[String(r.id).replace(/^guide_/, '')]) add(Object.assign({}, r, {rank: 950 + (+r.rank || 0)}), 'catalog'); });
  S._gCache = {p: S.plan, g: S.guides, c: S.catalog, v: out};
  return out;
}
function checkById(id) { return arr(obj(S.scan).checks).filter(c => c && c.id === id)[0] || null; }
const SEV = {pass: 'ok', ok: 'ok', good: 'ok', info: 'info', warn: 'minor', minor: 'minor', fail: 'major', major: 'major',
  critical: 'critical', crit: 'critical', skip: 'unknown', unknown: 'unknown', na: 'na', error: 'error'};
const SEV_ORDER = {critical: 0, major: 1, error: 2, minor: 3, unknown: 4, info: 5, ok: 6, na: 7};
function sevOf(c) { return SEV[String(c.severity || c.status || 'unknown').toLowerCase()] || 'unknown'; }
function hasScan() { return !!(S.scan && !S.scan._err && (S.scan.when || arr(S.scan.checks).length)); }
function jobsArr() { return S.jobOrder.map(id => S.jobs[id]).filter(Boolean); }
function runningJobs() { return jobsArr().filter(j => j.status === 'running'); }
function queuedJobs() { return jobsArr().filter(j => j.status === 'queued'); }
function jobOfKind(re) { return jobsArr().filter(j => (j.status === 'running' || j.status === 'queued') && re.test(j.kind || ''))[0] || null; }

// ---------- strings: shell, generic, home, optimize ----------
addStr({
  nav_inicio: P('Início', 'Home'), nav_otimizar: P('Otimizar', 'Optimize'), nav_medir: P('Medir', 'Measure'),
  nav_limpar: P('Limpar', 'Clean'), nav_relatorio: P('Relatório', 'Report'), nav_config: P('Configurações', 'Settings'),
  pill_admin: P('Administrador', 'Administrator'), pill_limited: P('Modo limitado', 'Limited mode'),
  pill_ac: P('Na tomada', 'On AC'), pill_bat: P('Na bateria {0}%', 'On battery {0}%'),
  pw_best_performance: P('Melhor desempenho', 'Best performance'), pw_better_performance: P('Desempenho melhor', 'Better performance'),
  pw_balanced: P('Equilibrado', 'Balanced'), pw_best_efficiency: P('Melhor eficiência', 'Best efficiency'),
  pill_timer: P('Timer {0} ms ativo', 'Timer {0} ms active'), pill_demo: P('Demonstração', 'Demo'), pill_dry: P('Simulação', 'Dry run'),
  job_queue: P('{0} na fila', '{0} queued'), job_idle: P('Nada rodando', 'Idle'),
  banner_demo: P('Modo demonstração: dados de exemplo do seu notebook. Nada é alterado no Windows.', 'Demo mode: sample data from your laptop. Nothing is changed in Windows.'),
  banner_dry: P('Modo simulação: as mudanças são só registradas, o Windows não é alterado.', 'Dry run: changes are only recorded, Windows is not touched.'),
  banner_limited: P('Modo limitado: sem administrador o VOLT só lê. Mudanças, serviços e parte da verificação ficam bloqueados.', 'Limited mode: without administrator rights VOLT only reads. Changes, services and part of the check are blocked.'),
  btn_elevate: P('Reiniciar como administrador', 'Restart as administrator'),
  elevate_sent: P('Pedido enviado. Aceite o aviso do Windows; esta janela reconecta sozinha.', 'Request sent. Accept the Windows prompt; this window reconnects by itself.'),
  banner_offline: P('Sem conexão com o VOLT. Tentando de novo; se o VOLT foi fechado, abra o VOLT.bat.', 'Lost connection to VOLT. Retrying; if VOLT was closed, run VOLT.bat again.'),
  banner_auth: P('Sessão expirada. Feche esta janela e abra o VOLT.bat de novo.', 'Session expired. Close this window and run VOLT.bat again.'),
  banner_reboot: P('Algumas mudanças do VOLT só valem depois de reiniciar o PC.', 'Some VOLT changes take effect only after a restart.'),
  act_view: P('Ver atividade ({0})', 'View activity ({0})'), act_none: P('Nenhuma atividade nesta sessão.', 'No activity in this session.'),
  rel_now: P('agora', 'just now'), rel_min: P('há {0} min', '{0} min ago'), rel_h: P('há {0} h', '{0} h ago'), rel_d: P('há {0} d', '{0} d ago'),
  not_measured: P('não medido', 'not measured'), no_sensor: P('sem sensor', 'no sensor'), no_sensor_hwinfo: P('sem sensor (abra o HWiNFO64)', 'no sensor (open HWiNFO64)'), cpu_temp_hint: P('Abra o HWiNFO64 com a opção Shared Memory Support ligada: o VOLT lê a temperatura da CPU de lá.', 'Open HWiNFO64 with Shared Memory Support on: VOLT reads the CPU temperature from it.'), unknown: P('desconhecido', 'unknown'),
  err_offline: P('O VOLT não respondeu.', 'VOLT did not respond.'), err_http: P('Erro {0} do VOLT.', 'VOLT error {0}.'),
  err_render: P('Esta página falhou ao desenhar. O resto do VOLT continua funcionando.', 'This page failed to render. The rest of VOLT keeps working.'),
  retry: P('Tentar de novo', 'Try again'), loading: P('Carregando', 'Loading'), close: P('Fechar', 'Close'), confirm: P('Confirmar', 'Confirm'),
  cancel: P('Cancelar', 'Cancel'), copied: P('Copiado para a área de transferência.', 'Copied to the clipboard.'), open: P('Abrir', 'Open'),
  see: P('Ver', 'View'), details: P('Detalhes', 'Details'), hide: P('Ocultar', 'Hide'), see_all: P('Ver todos ({0})', 'Show all ({0})'),
  show_less: P('Mostrar menos', 'Show less'), to: P('a', 'to'), of: P('de', 'of'), yes: P('sim', 'yes'), no: P('não', 'no'),
  copy_fail: P('Não consegui copiar. Selecione o texto e use Ctrl+C.', 'Could not copy. Select the text and press Ctrl+C.'),
  dr_title: P('Atividade', 'Activity'), dr_running: P('Rodando', 'Running'), dr_queue: P('Na fila', 'Queued'), dr_history: P('Histórico', 'History'),
  f_all: P('Tudo', 'All'), f_changes: P('Mudanças', 'Changes'), f_measure: P('Medições', 'Measurements'), f_clean: P('Limpeza', 'Cleanup'), f_errors: P('Erros', 'Errors'),
  undo: P('Desfazer', 'Undo'), undo_all_n: P('Desfazer todas ({0})', 'Undo all ({0})'), restore_all: P('Restaurar tudo que o VOLT mudou', 'Restore everything VOLT changed'),
  js_applied: P('mantido', 'kept'), js_failed: P('falhou', 'failed'), js_reverted: P('desfeito', 'undone'), js_pending: P('pendente', 'pending'),
  js_drifted: P('Windows não manteve', 'Windows did not keep it'), js_reboot: P('pede reinício', 'needs restart'), js_legacy: P('VOLT 2, mantido', 'VOLT 2, kept'),
  job_done: P('concluído', 'done'), job_error: P('erro', 'error'), job_cancelled: P('cancelado', 'cancelled'), job_queued: P('na fila', 'queued'), job_running: P('rodando', 'running'),
  pos_queue: P('{0}º na fila', '#{0} in queue'), copy_details: P('Copiar detalhes', 'Copy details'), dr_empty: P('Nada aqui ainda.', 'Nothing here yet.'),
  undo_sent: P('Desfazendo. Acompanhe em Atividade.', 'Undoing. Follow it in Activity.'),
  ra_title: P('Restaurar tudo?', 'Restore everything?'),
  ra_body: P('Desfaz cada mudança que o VOLT fez, inclusive as {0} importadas do VOLT 2. Itens que você mudou depois por conta própria não são tocados e aparecem no relatório.', 'Undoes every change VOLT made, including the {0} imported from VOLT 2. Items you changed yourself afterwards are left alone and listed in the report.'),
  ra_btn: P('Restaurar tudo', 'Restore everything'),
  job_ok_toast: P('{0}: concluído.', '{0}: done.'), job_err_toast: P('{0}: falhou.', '{0}: failed.'),
  job_started: P('{0}: na fila.', '{0}: queued.'),

  home_lever: P('O que mais segura este PC', 'What holds this PC back the most'), checked_at: P('verificado {0}', 'checked {0}'),
  ev: P('Evidência', 'Evidence'), gain: P('Ganho', 'Gain'), cost: P('Custo', 'Cost'),
  see_how: P('Ver passo a passo', 'See the steps'), see_change: P('Ver a mudança', 'See the change'), all_rec: P('Todas as recomendações', 'All recommendations'),
  score: P('Pontuação', 'Score'), band_exc: P('Excelente', 'Excellent'), band_good: P('Bom', 'Good'), band_work: P('Precisa de ajustes', 'Needs work'), band_prob: P('Problema', 'Problem'),
  coverage: P('Medido: {0}% das verificações.', 'Measured: {0}% of checks.'),
  cov_rule: P('O que não foi medido nunca conta como aprovado.', 'Anything not measured never counts as passed.'),
  pil_fps: P('FPS (desempenho)', 'FPS (throughput)'), pil_lat: P('Latência e fluidez', 'Latency and smoothness'), pil_stb: P('Estabilidade', 'Stability'),
  pil_mnt: P('Manutenção', 'Maintenance'), pil_cmp: P('Segurança e anti-cheat', 'Security and anti-cheat'), weight: P('{0}%', '{0}%'),
  cap_note: P('Nota limitada a {0}: {1}', 'Score capped at {0}: {1}'),
  next_actions: P('Próximas ações', 'Next actions'), kind_guide: P('Guia', 'Guide'), kind_tweak: P('Mudança', 'Change'), kind_change: P('Mudança', 'Change'),
  kind_fix: P('Correção', 'Fix'), kind_tool: P('Ferramenta', 'Tool'), kind_clean: P('Limpeza', 'Cleanup'), kind_measure: P('Medição', 'Measurement'), kind_no: P('Não aplicar', 'Do not apply'),
  no_actions: P('Nenhuma outra ação pendente.', 'No other pending action.'),
  flow_title: P('Otimizar automaticamente', 'Optimize automatically'), st_verify: P('Verificar', 'Check'), st_plan: P('Plano', 'Plan'),
  st_apply: P('Aplicar', 'Apply'), st_measure: P('Medir', 'Measure'), st_report: P('Relatório', 'Report'),
  fl_verify_msg: P('A verificação leva 1 a 2 minutos e não muda nada no PC.', 'The check takes 1 to 2 minutes and changes nothing on the PC.'),
  fl_verify_btn: P('Verificar agora', 'Check now'),
  fl_plan_msg: P('{0} mudanças recomendadas. Pedem reinício: {1}.', '{0} recommended changes. Need a restart: {1}.'),
  fl_plan_btn: P('Revisar plano ({0})', 'Review plan ({0})'),
  fl_apply_msg: P('Reinicie o PC para concluir: {0} mudança(s) aguardam reinício. Depois o VOLT segue para a medição.', 'Restart the PC to finish: {0} change(s) wait for a restart. VOLT then moves on to measuring.'),
  fl_measure_msg: P('Meça ligado x desligado para saber o que ganhou de verdade neste PC.', 'Measure on vs off to learn what really helped on this PC.'),
  fl_measure_btn: P('Medir ligado x desligado', 'Measure on vs off'),
  fl_report_msg: P('Monte o pacote com tudo o que o Claude precisa para sugerir o próximo passo.', 'Build the bundle with everything Claude needs to suggest the next step.'),
  fl_report_btn: P('Criar pacote para o Claude', 'Build bundle for Claude'),
  fl_done_msg: P('Fluxo completo. Rode de novo depois de atualizar o Windows ou o driver de vídeo.', 'Flow complete. Run it again after Windows or graphics driver updates.'),
  fl_again: P('Verificar de novo', 'Check again'),
  tl_stab: P('Estabilidade', 'Stability'), tl_changes: P('Mudanças do VOLT', 'VOLT changes'), tl_gain: P('Ganho medido', 'Measured gain'), tl_health: P('Saúde', 'Health'),
  tl_stab_none: P('Nenhum teste ainda', 'No test yet'), tl_open_stab: P('Abrir Estabilidade', 'Open Stability'),
  tl_active: P('{0} ativas', '{0} active'), tl_legacy: P('{0} do VOLT 2 mantidas', '{0} kept from VOLT 2'),
  tl_drift: P('{0} voltaram sozinhas', '{0} reverted by Windows'), tl_nodrift: P('nenhuma voltou sozinha', 'none reverted by Windows'),
  tl_gain_none: P('Nada medido ainda', 'Nothing measured yet'), tl_measure_now: P('Medir agora', 'Measure now'),
  tl_disk: P('{0}: {1}% cheio', '{0}: {1}% full'), tl_free: P('livres', 'free'), tl_idle: P('CPU em repouso', 'CPU at idle'),
  tl_open_clean: P('Abrir Limpar', 'Open Clean'), tl_view_act: P('Ver atividade', 'View activity'), tl_open_lab: P('Abrir resultados', 'Open results'),
  tl_ab_n: P('{0} teste(s) A/B no total', '{0} A/B test(s) in total'),
  live_now: P('Agora', 'Now'), live_of: P('de', 'of'), cpu_temp: P('CPU °C', 'CPU °C'),
  pc_title: P('Este PC', 'This PC'), pc_cpu: P('Processador', 'Processor'), pc_gpu: P('Placa de vídeo', 'Graphics'), pc_ram: P('Memória', 'Memory'),
  pc_os: P('Sistema', 'System'), pc_disp: P('Telas', 'Displays'), pc_power: P('Energia', 'Power'), pc_sec: P('Segurança', 'Security'),
  pc_ac: P('Anti-cheat', 'Anti-cheat'), pc_py: P('Python em uso', 'Python in use'), pc_model: P('Modelo', 'Model'),
  pc_cores: P('{0} núcleos ({1}P + {2}E), {3} threads', '{0} cores ({1}P + {2}E), {3} threads'), pc_hybrid: P('híbrido', 'hybrid'),
  pc_ram_max: P('máximo deste processador', "this CPU's maximum"), pc_sticks: P('{0} pentes', '{0} sticks'), pc_driver: P('driver {0}', 'driver {0}'),
  pc_primary: P('principal', 'primary'), via: P('via', 'via'), on_ac: P('na tomada', 'on AC'), on_bat: P('na bateria', 'on battery'),
  out_hdmi: P('HDMI', 'HDMI'), out_dp: P('DisplayPort', 'DisplayPort'), out_dp_ext: P('USB-C / DisplayPort', 'USB-C / DisplayPort'),
  out_internal: P('painel interno', 'built-in panel'), out_unknown: P('conexão desconhecida', 'unknown connection'),
  hvci_on: P('Integridade da memória ligada', 'Memory integrity on'), hvci_off: P('Integridade da memória desligada', 'Memory integrity off'),
  disp_name: P('Tela', 'Display'), disp_adapter: P('Adaptador', 'Adapter'), disp_conn: P('Conexão', 'Connection'), disp_res: P('Resolução', 'Resolution'),
  disp_hz: P('Atual', 'Current'), disp_max: P('Máximo', 'Max'),
  ck_title: P('Achados da verificação', 'Check findings'), sev_critical: P('Crítico', 'Critical'), sev_major: P('Importante', 'Major'),
  sev_minor: P('Leve', 'Minor'), sev_ok: P('OK', 'OK'), sev_info: P('Info', 'Info'), sev_unknown: P('Não medido', 'Not measured'), sev_error: P('Erro', 'Error'), sev_na: P('Não se aplica', 'N/A'),
  ck_f_all: P('Todos', 'All'), ck_f_prob: P('Problemas', 'Problems'), ck_f_ok: P('OK', 'OK'), ck_f_unk: P('Não medidos', 'Not measured'),
  ck_expected: P('esperado', 'expected'), ck_fix: P('Resolver', 'Fix it'), ck_none: P('Nenhum item neste filtro.', 'No item in this filter.'),
  fr_title: P('Ainda não verifiquei este PC.', 'I have not checked this PC yet.'),
  fr_body: P('A verificação leva 1 a 2 minutos e não muda nada. Depois dela eu mostro o que mais segura o desempenho, com a evidência de cada achado.', 'The check takes 1 to 2 minutes and changes nothing. Afterwards I show what holds performance back the most, with the evidence for every finding.'),

  tab_rec: P('Recomendações', 'Recommendations'), tab_aplicadas: P('Aplicadas', 'Applied'), tab_todas: P('Todas', 'All'),
  tab_jogos: P('Jogos', 'Games'), tab_guias: P('Guias', 'Guides'), tab_dispensadas: P('Dispensadas', 'Dismissed'),
  profiles: P('Perfis', 'Profiles'), prof_original: P('Original', 'Original'), prof_recommended: P('Recomendado para este PC', 'Recommended for this PC'),
  prof_competitive: P('Competitivo', 'Competitive'), search_ph: P('Buscar mudança', 'Search changes'),
  lg_orig: P('original', 'original'), lg_on: P('VOLT ativo', 'VOLT active'), lg_target: P('já estava assim', 'already set'),
  lg_apply: P('aplicar', 'apply'), lg_restore: P('restaurar', 'restore'), lg_drift: P('voltou sozinho', 'reverted by Windows'), lg_wait: P('aguardando reinício', 'waiting for restart'),
  col_change: P('Mudança', 'Change'), col_now: P('Atual → alvo', 'Current → target'), col_pc: P('No seu PC', 'On your PC'), col_risk: P('Risco', 'Risk'),
  area_all: P('Todas', 'All'), area_energia: P('Energia', 'Power'), area_jogos: P('Jogos', 'Games'), area_entrada: P('Entrada', 'Input'),
  area_timer: P('Timer', 'Timer'), area_rede: P('Rede', 'Network'), area_visual: P('Visual', 'Visual'), area_sistema: P('Sistema', 'System'),
  area_servicos: P('Serviços', 'Services'), area_gpu: P('GPU', 'GPU'), area_telas: P('Telas', 'Displays'), area_armazenamento: P('Armazenamento', 'Storage'),
  area_inicializacao: P('Inicialização', 'Startup'), area_seguranca: P('Segurança', 'Security'), area_cpu: P('CPU', 'CPU'),
  risk_none: P('nenhum', 'none'), risk_low: P('baixo', 'low'), risk_medium: P('médio', 'medium'), risk_high: P('alto', 'high'),
  needs_reboot: P('Pede reinício', 'Needs restart'), needs_admin: P('Pede administrador', 'Needs administrator'), experimental: P('Experimental', 'Experimental'),
  legacy_tag: P('do VOLT 2', 'from VOLT 2'), gain_est: P('estimativa', 'estimate'), g_inconcl: P('inconclusivo', 'inconclusive'),
  m_needs_game_capture: P('precisa de captura de jogo', 'needs a game capture'), m_needs_reboot: P('não mensurável sem reiniciar', 'not measurable without a restart'),
  m_not_performance: P('não afeta FPS', 'does not affect FPS'), m_in_session: P('mensurável aqui', 'measurable here'), m_exact: P('efeito exato', 'exact effect'),
  no_estimate: P('sem estimativa', 'no estimate'), g_worse: P('piora no seu PC', 'worse on your PC'), g_below_noise: P('abaixo do ruído', 'below noise'),
  met_avg_fps: P('FPS médio', 'average FPS'), met_low1: P('1% low', '1% low'), met_low01: P('0,1% low', '0.1% low'), met_ft_p99: P('tempo de quadro p99', 'frame time p99'),
  met_cpu_sustained: P('CPU sustentada', 'sustained CPU'), met_latency: P('latência', 'latency'), met_input: P('latência de entrada', 'input latency'),
  met_stutter: P('engasgos', 'stutter'), met_pacing: P('ritmo de quadros', 'frame pacing'), met_disk_free: P('espaço livre', 'free space'),
  met_ram: P('RAM em uso', 'RAM in use'), met_bg_cpu: P('CPU em segundo plano', 'background CPU'), met_timer: P('precisão do timer', 'timer precision'),
  met_gpu_clock: P('clock da GPU', 'GPU clock'), met_score: P('pontuação sintética', 'synthetic score'),
  d_what: P('O que muda', 'What changes'), d_why: P('Por quê', 'Why'), d_evidence: P('Evidência', 'Evidence'), d_expected: P('Esperado', 'Expected'),
  d_onpc: P('No seu PC', 'On your PC'), d_risk: P('Risco', 'Risk'), d_undo: P('Desfazer', 'Undo'), d_conflicts: P('Conflitos', 'Conflicts'),
  d_anticheat: P('Anti-cheat', 'Anti-cheat'), d_whynot: P('Por que não', 'Why not'),
  p_where: P('Onde', 'Where'), p_name: P('Parâmetro', 'Parameter'), p_orig: P('Original', 'Original'), p_cur: P('Atual', 'Current'), p_target: P('Alvo', 'Target'),
  empty_val: P('(vazio)', '(empty)'), ev_strong: P('Forte', 'Strong'), ev_mixed: P('Mista', 'Mixed'), ev_weak: P('Fraca', 'Weak'), ev_measured: P('Medida no seu PC', 'Measured on your PC'),
  ev_vendor: P('Documentação do fabricante', 'Vendor documentation'),
  est_label: P('estimativa da literatura, não medido aqui', 'literature estimate, not measured here'), meas_none: P('Não medido ainda.', 'Not measured yet.'),
  meas_ci: P('faixa {0} a {1}%', 'range {0} to {1}%'), meas_noise: P('ruído ±{0}%', 'noise ±{0}%'), meas_runs: P('{0} rodadas ligado, {1} desligado', '{0} runs on, {1} off'),
  undo_volt_backup: P('Automático (backup do VOLT).', 'Automatic (VOLT backup).'), undo_restore_point: P('Ponto de restauração do Windows.', 'Windows restore point.'),
  undo_manual: P('Manual, veja os passos.', 'Manual, see the steps.'), undo_reboot: P('Pede reinício.', 'Needs a restart.'), undo_noreboot: P('Sem reinício.', 'No restart.'),
  no_conflicts: P('Nenhum.', 'None.'),
  act_stage: P('Marcar para aplicar', 'Mark to apply'), act_unstage: P('Desmarcar', 'Unmark'), act_restore: P('Restaurar original', 'Restore original'),
  act_measure: P('Medir ligado x desligado', 'Measure on vs off'), act_dismiss: P('Dispensar', 'Dismiss'), act_undismiss: P('Trazer de volta', 'Bring back'),
  dismiss_title: P('Dispensar "{0}"', 'Dismiss "{0}"'),
  dismiss_reason: P('Motivo (opcional). Aparece no relatório para o Claude não sugerir de novo.', 'Reason (optional). It goes into the report so Claude does not suggest it again.'),
  dismiss_ph: P('ex.: desinstalei o OMEN Hub de propósito', 'e.g. I removed OMEN Hub on purpose'), dismissed_on: P('Dispensado {0}', 'Dismissed {0}'),
  at_target_toast: P('Já está no alvo. Nada a aplicar.', 'Already at target. Nothing to apply.'), na_toast: P('Não se aplica a este PC.', 'Does not apply to this PC.'),
  no_toast: P('Este item nunca é aplicado pelo VOLT.', 'VOLT never applies this item.'),
  stage_bar: P('{0} para aplicar, {1} para restaurar.', '{0} to apply, {1} to restore.'), stage_flags: P('Pedem reinício: {0}.', 'Need a restart: {0}.'),
  stage_review: P('Revisar e aplicar ({0})', 'Review and apply ({0})'), stage_clear: P('Limpar seleção', 'Clear selection'),
  k_move: P('mover', 'move'), k_space: P('marcar', 'mark'), k_enter: P('detalhes', 'details'), k_m: P('medir', 'measure'), k_search: P('buscar', 'search'), k_esc: P('fechar', 'close'),
  empty_rec: P('Nenhuma recomendação pendente. O que vale a pena já está aplicado ou no alvo.', 'No pending recommendation. Everything worth doing is applied or already at target.'),
  empty_list: P('Nada nesta lista.', 'Nothing in this list.'), empty_dismissed: P('Nada dispensado.', 'Nothing dismissed.'),
  empty_catalog: P('O catálogo ainda não carregou. Faça uma verificação para o VOLT ler o estado real do Windows.', 'The catalog has not loaded yet. Run a check so VOLT reads the real Windows state.'),
  g_title: P('Jogos encontrados', 'Games found'), g_name: P('Jogo', 'Game'), g_store: P('Loja', 'Store'), g_disk: P('Disco', 'Drive'), g_gpu: P('GPU usada', 'GPU used'),
  g_origin: P('Definido por', 'Set by'), g_win: P('Windows decide', 'Windows decides'), g_save: P('Economia (Intel)', 'Power saving (Intel)'),
  g_perf: P('Alto desempenho (RTX)', 'High performance (RTX)'), g_pin_all: P('Fixar todos na GPU dedicada', 'Pin all to the dedicated GPU'),
  g_running: P('rodando agora', 'running now'), g_none: P('Nenhum jogo encontrado nas pastas da Steam, Epic e Riot.', 'No game found in the Steam, Epic or Riot folders.'),
  g_note: P('Num notebook híbrido o Windows pode rodar o jogo na Intel. Fixar na GPU dedicada garante a RTX 4060. Cada troca fica registrada e pode ser desfeita.', 'On a hybrid laptop Windows may run the game on the Intel GPU. Pinning it to the dedicated GPU guarantees the RTX 4060. Every switch is logged and can be undone.'),
  g_count: P('{0} de {1} na GPU dedicada', '{0} of {1} on the dedicated GPU'), g_set_ok: P('Preferência de GPU salva.', 'GPU preference saved.'),
  or_volt2: P('VOLT 2', 'VOLT 2'), or_volt: P('VOLT', 'VOLT'), or_windows: P('Windows', 'Windows'), or_user: P('você', 'you'),
  gd_steps: P('Passo a passo', 'Steps'), gd_links: P('Links', 'Links'), gd_verify: P('Como o VOLT confere', 'How VOLT verifies'),
  gd_measure: P('Medir antes e depois', 'Measure before and after'), gd_recheck: P('Verificar de novo', 'Check again'), gd_none: P('Nenhum guia para este PC.', 'No guide for this PC.'),
  ps_title: P('Revisar e aplicar', 'Review and apply'),
  ps_sub: P('Nada muda até você confirmar. Cada mudança é registrada antes de ser feita e pode ser desfeita.', 'Nothing changes until you confirm. Every change is logged before it happens and can be undone.'),
  ps_apply_grp: P('Aplicar ({0})', 'Apply ({0})'), ps_restore_grp: P('Restaurar ({0})', 'Restore ({0})'),
  ps_rp: P('Criar ponto de restauração antes', 'Create a restore point first'),
  ps_rp_note: P('O Windows só cria 1 ponto a cada 24 h; o backup do VOLT cobre estas mudanças de qualquer jeito.', 'Windows creates only 1 point every 24 h; the VOLT backup covers these changes anyway.'),
  ps_rp_last: P('Último ponto: {0}.', 'Last point: {0}.'), ps_btn_one: P('Aplicar 1 mudança', 'Apply 1 change'), ps_btn: P('Aplicar {0} mudanças', 'Apply {0} changes'),
  ps_limited: P('{0} de {1} mudanças pedem administrador e vão falhar no modo limitado.', '{0} of {1} changes need administrator and will fail in limited mode.'),
  ps_reboot: P('Pedem reinício para valer: {0}.', 'Need a restart to take effect: {0}.'),
  ps_empty: P('Nada marcado. Marque mudanças na lista ou escolha um perfil.', 'Nothing marked. Mark changes in the list or pick a profile.'),
  ps_sent: P('Aplicando {0} mudança(s). Acompanhe em Atividade.', 'Applying {0} change(s). Follow it in Activity.'),
  ps_restore_to: P('volta para', 'back to'),
  prof_staged: P('{0} mudança(s) marcadas pelo perfil "{1}".', '{0} change(s) marked by the "{1}" profile.'), prof_nothing: P('O perfil "{0}" não tem nada a mudar agora.', 'The "{0}" profile has nothing to change right now.')
});

addStr({
  banner_shutdown: P('O VOLT foi fechado. Abra o VOLT.bat para continuar.', 'VOLT was closed. Run VOLT.bat to continue.'),
  elevated_ok: P('VOLT reabriu como administrador.', 'VOLT reopened as administrator.'), elevated_fail: P('Não deu para reabrir como administrador.', 'Could not reopen as administrator.'),
  elevate_sim: P('No modo demonstração o VOLT não reabre como administrador.', 'In demo mode VOLT does not reopen as administrator.'),
  upto: P('até {0}', 'up to {0}'), atleast: P('a partir de {0}', 'from {0}'), est_unq: P('sem número publicado', 'no published number'),
  affects: P('Afeta', 'Affects'), ev_documented: P('Documentada', 'Documented'), ev_placebo: P('Placebo (sem efeito medido)', 'Placebo (no measured effect)'),
  ev_community: P('Comunidade', 'Community'), ev_estimate: P('Estimativa', 'Estimate'),
  met_background_ram_cpu: P('RAM e CPU em segundo plano', 'background RAM and CPU'), met_frametime_ms: P('tempo de quadro', 'frame time'), met_which_gpu: P('qual GPU roda o jogo', 'which GPU runs the game'),
  met_pc_latency_ms: P('latência do PC', 'PC latency'), met_disk_free_gb: P('espaço livre', 'free space'), met_cpu_sustained_clock: P('clock sustentado da CPU', 'sustained CPU clock'),
  met_sleep_precision_ms: P('precisão do timer', 'timer precision'), met_upload_queue_ms: P('fila de upload', 'upload queue'), met_temps_c: P('temperaturas', 'temperatures'),
  met_aim_consistency: P('consistência da mira', 'aim consistency'), met_nic_latency_us: P('latência da placa de rede', 'network card latency'), met_desktop_feel: P('fluidez da área de trabalho', 'desktop feel'),
  met_stability: P('estabilidade', 'stability'), met_security: P('segurança', 'security'),
  fam_game_gpu_pref: P('Jogos na GPU dedicada ({0})', 'Games on the dedicated GPU ({0})'), fam_fse_off: P('Otimizações de tela cheia por jogo ({0})', 'Fullscreen optimizations per game ({0})'),
  fam_startup: P('Programas na inicialização ({0})', 'Startup programs ({0})'), fam_service: P('Serviços em segundo plano ({0})', 'Background services ({0})'),
  fam_count: P('{0} de {1} no alvo', '{0} of {1} at target'), fam_marked: P('{0} marcados', '{0} marked'), fam_all: P('Marcar os pendentes', 'Mark pending ones'),
  fam_none: P('Desmarcar todos', 'Unmark all'), fam_more: P('e mais {0}', 'and {0} more'),
  v_noise_only: P('só ruído', 'noise only'), w_cpu: P('CPU sustentada (60 s por rodada)', 'Sustained CPU (60 s per run)'), w_combo: P('CPU + GPU (60 s por rodada)', 'CPU + GPU (60 s per run)'),
  lab_continue: P('Continuar', 'Continue'), lab_continue_hint: P('Troque de cena ou volte ao jogo e clique em Continuar entre as rodadas.', 'Switch scene or go back to the game and click Continue between runs.'),
  lab_method: P('Método', 'Method'), cap_running: P('Processos de jogo rodando', 'Game processes running'), cap_detected: P('Jogos encontrados', 'Games found'),
  cap_none_running: P('Nenhum jogo rodando agora. Abra o jogo e clique em Atualizar.', 'No game running now. Open the game and click Refresh.'), cap_refresh: P('Atualizar', 'Refresh'),
  q_sha1: P('CPU, 1 thread (SHA-256)', 'CPU, 1 thread (SHA-256)'), q_shan: P('CPU, todas as threads (SHA-256)', 'CPU, all threads (SHA-256)'), q_zlib1: P('Compressão, 1 thread (zlib)', 'Compression, 1 thread (zlib)'),
  q_zlibn: P('Compressão, todas as threads (zlib)', 'Compression, all threads (zlib)'), q_np: P('Cálculo de matrizes (numpy)', 'Matrix math (numpy)'), q_copy1: P('Cópia de memória, 1 thread (Python)', 'Memory copy, 1 thread (Python)'),
  q_copyn: P('Cópia de memória, várias threads (Python)', 'Memory copy, many threads (Python)'), q_iops: P('Disco, 4K aleatório', 'Disk, 4K random'), q_tdef: P('Timer: Sleep(1) padrão do Windows, p99', 'Timer: default Windows Sleep(1), p99'),
  q_tpy: P('Timer: Sleep(1) do Python, p99', 'Timer: Python Sleep(1), p99'), n_unbuf: P('sem cache (leitura real)', 'unbuffered (real read)'),
  net_best: P('Melhor relay de São Paulo', 'Best São Paulo relay'), net_find: P('O que o teste diz', 'What the test says'), net_sim: P('simulado', 'simulated'),
  k_full: P('Completo', 'Full'), stb_step: P('Degrau da CPU aos {0} s: {1} → {2} MHz ({3}%)', 'CPU step at {0} s: {1} → {2} MHz ({3}%)'), stb_gpuw: P('GPU: {0} W de {1} W permitidos', 'GPU: {0} W of {1} W allowed'),
  stb_errors: P('Erros: CPU {0}, RAM {1}, GPU {2}', 'Errors: CPU {0}, RAM {1}, GPU {2}'), stb_running_note: P('Teste rodando: a telemetria abaixo mostra a carga.', 'Test running: the telemetry below shows the load.'),
  cl_irrev: P('não tem volta', 'cannot be undone'), su_v_maybe: P('talvez', 'maybe'), su_rule_n: P('Sua regra: manter {0} fora da inicialização. O VOLT avisa se algum voltar.', 'Your rule: keep {0} out of startup. VOLT warns if any comes back.'),
  pg_v_offer: P('pode remover', 'can remove'), pg_v_maybe: P('talvez', 'maybe'), dk_specials: P('Itens grandes', 'Large items'), dk_items: P('{0} itens', '{0} items'),
  dk_back: P('Voltar', 'Back'), dk_largest: P('Maiores arquivos', 'Largest files'), dk_pick: P('Escolha uma pasta e clique em Analisar.', 'Pick a folder and click Analyze.'), dk_power_on: P('{0} h ligado', '{0} h powered on'),
  tl_web: P('site, sem instalar', 'website, no install'), tl_page: P('Página', 'Page'), adv_rp_auto: P('Criar ponto de restauração antes de aplicar mudanças', 'Create a restore point before applying changes'),
  adv_confirm: P('Pedir confirmação para itens de risco', 'Ask for confirmation on risky items'), g_cap: P('Limite sugerido: {0} FPS ({1} Hz)', 'Suggested cap: {0} FPS ({1} Hz)'),
  prof_default: P('Perfil', 'Profile'), hib_full: P('completo', 'full'), hib_reduced: P('reduzido', 'reduced')
});

// ---------- small helpers bound to state ----------
const C = (() => {
  // VOLT 4: chart colours come from the design tokens (ui/css/00_tokens.css), with v3 values as fallback.
  const fb = {gain: '#4FD688', loss: '#FF5466', t1: '#ECEAE3', t2: '#A3A199', t3: '#86847C', line: '#2C3138', lineS: '#3D434D', accent: '#FFD91A', caution: '#FF8F3A', surface: '#111316', bg: '#0A0B0D'};
  try {
    const st = getComputedStyle(document.documentElement), v = (n, d) => (st.getPropertyValue(n) || '').trim() || d;
    return {gain: v('--ok', fb.gain), loss: v('--bad', fb.loss), t1: v('--text', fb.t1), t2: v('--text-2', fb.t2), t3: v('--text-3', fb.t3), line: v('--line', fb.line), lineS: v('--line-strong', fb.lineS), accent: v('--ch1', fb.accent), caution: v('--warn', fb.caution), surface: v('--surface', fb.surface), bg: v('--bg', fb.bg)};
  } catch (e) { return fb; }
})();
let SVGID = 0;
function limited() { return !!(S.st && !S.st._err && (S.st.limited === true || S.st.admin === false)); }
function cssq(s) { return String(s).replace(/["\\]/g, '\\$&'); }
function pageHead(title, meta) { return '<div class="ph"><h1>' + esc(title) + '</h1>' + (meta ? '<span class="meta">' + meta + '</span>' : '') + '</div>'; }
function tabsHtml(page, counts) {
  return '<div class="tabs" role="tablist">' + TABS[page].map(tb => {
    if (counts && counts[tb] === -1) return '';
    const c = counts && isNum(counts[tb]) ? '<span class="c">' + counts[tb] + '</span>' : '';
    return '<button class="tab' + (S.route.tab === tb ? ' sel' : '') + '" role="tab" data-act="go" data-to="#/' + page + '/' + tb + '">' + esc(t('tab_' + tb)) + c + '</button>';
  }).join('') + '</div>';
}
function emptyState(msg, btn) { return '<div class="empty"><p>' + esc(msg) + '</p>' + (btn || '') + '</div>'; }
function skel(n) { let h = ''; for (let i = 0; i < (n || 4); i++) h += '<div class="skel" style="width:' + (92 - i * 9) + '%"></div>'; return h; }
function errPanel(e) {
  return '<div class="page"><div class="errbox"><p>' + esc(t('err_render')) + '</p><p class="mono small faint" style="margin:8px 0 12px">' +
    esc(String(e && (e.stack || e.message) || e).slice(0, 600)) + '</p><button class="btn" data-act="rerender">' + ic('refresh') + esc(t('retry')) + '</button></div></div>';
}
function btn(label, act, cls, attrs, icon) { return '<button class="btn ' + (cls || '') + '" data-act="' + act + '" ' + (attrs || '') + '>' + (icon ? ic(icon) : '') + esc(label) + '</button>'; }
function kindTag(k) { const key = 'kind_' + (k || 'change'); return STR[key] ? '<span class="tag">' + esc(t(key)) + '</span>' : ''; }
function sevTag(sev) {
  const cls = {critical: 'loss', major: 'caution', minor: '', error: 'loss', unknown: 'line', ok: '', info: '', na: 'line'}[sev] || '';
  const g = {critical: '!!', major: '!', minor: '·', ok: '', info: 'i', unknown: '?', error: 'x', na: ''}[sev] || '';
  return '<span class="tag ' + cls + '">' + (g ? '<span class="mono">' + esc(g) + '</span>' : '') + esc(t('sev_' + sev)) + '</span>';
}
function metName(m) {
  if (!m) return '';
  if (typeof m === 'object') return tx(m);
  const k = String(m).toLowerCase();
  const map = {avg_fps: 'avg_fps', fps: 'avg_fps', low1_fps: 'low1', p1_low: 'low1', low1: 'low1', p1_low_avg: 'low1', one_low: 'low1',
    p01_low: 'low01', low01_fps: 'low01', p01_low_avg: 'low01', frametime_p99: 'ft_p99', ft_p99: 'ft_p99', cpu_sustained: 'cpu_sustained',
    cpu_sustained_score: 'cpu_sustained', latency_ms: 'latency', latency: 'latency', input_latency: 'input', stutter_pct: 'stutter', stutter: 'stutter',
    pacing: 'pacing', frame_pacing: 'pacing', disk_free: 'disk_free', ram_used: 'ram', bg_cpu: 'bg_cpu', timer: 'timer', timer_ms: 'timer',
    gpu_clock: 'gpu_clock', score: 'score', synthetic: 'score'};
  if (map[k]) return t('met_' + map[k]);
  return STR['met_' + k] ? t('met_' + k) : k.replace(/_/g, ' ');
}
function fmtRange(lo, hi, unit) {
  const d = v => (isNum(v) && Math.abs(v - Math.round(v)) > 0.01 ? 1 : 0);
  const a = fmtN(lo, d(lo)), b = fmtN(hi, d(hi));
  const u = unit === '%' || !unit ? '%' : ' ' + unit;
  if (a != null && b != null) return a === b ? a + u : a + ' ' + t('to') + ' ' + b + u;
  return (a != null ? a : b) + u;
}
function estText(e) {
  if (isNum(e.low) && isNum(e.high)) return fmtRange(e.low, e.high, e.unit);
  if (isNum(e.high)) return t('upto', fmtRange(e.high, e.high, e.unit));
  if (+e.low > 0) return t('atleast', fmtRange(e.low, e.low, e.unit));
  return t('est_unq');
}
function riskMeter(it) {
  const lv = it.riskLv;
  return '<span class="risk l' + lv + '"><span class="meter l' + lv + '"><i></i><i></i><i></i></span>' + esc(t('risk_' + ['none', 'low', 'medium', 'high'][lv])) + '</span>';
}
function gainCell(it) {
  const m = it.measured;
  if (m && m.exact) return '<div class="gc exact" title="' + esc(tx(m.exact)) + '"><span class="v">● ' + esc(tx(m.exact)) + '</span><span class="m">' + esc(t('m_exact')) + '</span></div>';
  if (m && m.verdict) {
    const meta = [isNum(m.noise) ? '±' + fmtN(m.noise, 1) + '%' : '', isNum(m.nOn) ? m.nOn + 'x' + (m.nOff || m.nOn) : ''].filter(Boolean).join(', ');
    const met = esc(metName(m.metric)) + (meta ? ' (' + meta + ')' : '');
    if (m.verdict === 'gain' || m.verdict === 'loss') {
      return '<div class="gc ' + m.verdict + '"><span class="v">● ' + esc(sgn(m.delta, 1)) + '%</span>' + (m.verdict === 'loss' ? ' <span class="small c-loss">' + esc(t('g_worse')) + '</span>' : '') + '<span class="m">' + met + '</span></div>';
    }
    if (m.verdict === 'no_effect') return '<div class="gc flat"><span class="v">● ≈0</span> <span class="small faint">' + esc(t('g_below_noise')) + '</span><span class="m">' + met + '</span></div>';
    return '<div class="gc flat"><span class="v">● ' + esc(t('g_inconcl')) + '</span><span class="m">' + met + '</span></div>';
  }
  if (it.exact) return '<div class="gc exact" title="' + esc(tx(it.exact)) + '"><span class="v">● ' + esc(tx(it.exact)) + '</span><span class="m">' + esc(t('m_exact')) + '</span></div>';
  const e = it.expected;
  if (e && (isNum(e.low) || isNum(e.high))) {
    return '<div class="gc est"><span class="v">○ ' + esc(estText(e)) + '</span> <span class="small faint">(' + esc(t('gain_est')) + ')</span><span class="m">' + esc(metName(e.metric)) + '</span></div>';
  }
  if (e && e.text) return '<div class="gc est"><span class="v">○</span> ' + esc(tx(e.text)) + '<span class="m">' + esc(t('gain_est')) + '</span></div>';
  if (it.measurable && STR['m_' + it.measurable]) return '<div class="gc na">' + esc(t('m_' + it.measurable)) + '</div>';
  return '<div class="gc na">' + esc(t('no_estimate')) + '</div>';
}
function glyphOf(it) {
  const sg = S.staged[it.id];
  if (sg === 'apply') return ['[+]', 'stg', t('lg_apply')];
  if (sg === 'restore') return ['[-]', 'stg', t('lg_restore')];
  switch (it.state) {
    case 'applied': return ['[x]', 'on', t('lg_on')];
    case 'at_target': return ['[=]', 'dim', t('lg_target')];
    case 'drifted': return ['[!]', 'drift', t('lg_drift')];
    case 'pending_reboot': return ['[~]', 'wait', t('lg_wait')];
    case 'partial': return ['[/]', '', t('lg_orig')];
    case 'na': return [' · ', 'dim', t('sev_na')];
    default: return ['[ ]', it.kind === 'no' ? 'dim' : '', t('lg_orig')];
  }
}
function pv(v) { if (v === null || v === undefined || v === '') return t('empty_val'); if (typeof v === 'object') return tx(v); return String(v); }
function pvt(p, k) { return p && p[k + '_text'] ? tx(p[k + '_text']) : pv(p ? p[k] : null); }
function curCell(it) {
  let a = it.now ? tx(it.now) : null, b = it.goal ? tx(it.goal) : null;
  if (a == null && b == null && it.params.length && ('current' in it.params[0] || 'target' in it.params[0])) { a = pvt(it.params[0], 'current'); b = pvt(it.params[0], 'target'); }
  if (a == null && b == null) return '<div class="cur faint">·</div>';
  if (it.state === 'at_target' || a === b) return '<div class="cur ell" title="' + esc(b || a) + '"><span class="to">' + esc(b || a) + '</span></div>';
  return '<div class="cur ell" title="' + esc((a || '?') + ' → ' + (b || '?')) + '"><span>' + esc(a || '?') + '</span><span class="a">→</span><span class="to">' + esc(b || '?') + '</span></div>';
}
function paramTable(params, mode) {
  if (!params.length) return '';
  let h = '<table class="ptable"><tr><th>' + esc(t('p_where')) + '</th>';
  if (mode === 'sheet' || mode === 'restore') h += '<th>' + esc(t('p_cur')) + '</th><th></th><th>' + esc(mode === 'restore' ? t('p_orig') : t('p_target')) + '</th></tr>';
  else h += '<th>' + esc(t('p_orig')) + '</th><th>' + esc(t('p_cur')) + '</th><th>' + esc(t('p_target')) + '</th></tr>';
  params.slice(0, 12).forEach(p => {
    const where = (p.where || p.path || '') + (p.name && String(p.where || '').indexOf(p.name) < 0 ? ' ' + p.name : '');
    const w = '<td class="w">' + esc(where || tx(p.label)) + '</td>';
    if (mode === 'sheet') h += '<tr>' + w + '<td>' + esc(pvt(p, 'current')) + '</td><td class="faint">→</td><td>' + esc(pvt(p, 'target')) + '</td></tr>';
    else if (mode === 'restore') h += '<tr>' + w + '<td>' + esc(pvt(p, 'current')) + '</td><td class="faint">→</td><td>' + esc(pvt(p, 'original')) + '</td></tr>';
    else h += '<tr>' + w + '<td>' + esc(pvt(p, 'original')) + '</td><td>' + esc(pvt(p, 'current')) + '</td><td>' + esc(pvt(p, 'target')) + '</td></tr>';
  });
  return h + '</table>';
}
function deltaBar(d, lo, hi, noise, verdict, w) {
  if (!isNum(d)) return '';
  w = w || 440;
  const H = 46, pad = 16, cx = w / 2;
  let R = Math.max(5, Math.abs(d) * 2, Math.abs(+lo || 0) * 1.25, Math.abs(+hi || 0) * 1.25, (+noise || 0) * 1.6);
  R = Math.ceil(R);
  const X = v => (cx + (clamp(v, -R, R) / R) * (cx - pad)).toFixed(1);
  const id = 'hz' + (++SVGID);
  const col = verdict === 'gain' ? C.gain : verdict === 'loss' ? C.loss : C.t2;
  let s = '<svg viewBox="0 0 ' + w + ' ' + H + '" height="' + H + '" role="img" aria-label="delta ' + esc(sgn(d, 1)) + '%"><defs><pattern id="' + id + '" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="2" height="5" fill="' + C.lineS + '"/></pattern></defs>';
  s += '<line x1="' + pad + '" x2="' + (w - pad) + '" y1="18" y2="18" stroke="' + C.lineS + '"/>';
  if (isNum(noise)) s += '<rect x="' + X(-noise) + '" y="9" width="' + (X(noise) - X(-noise)).toFixed(1) + '" height="18" fill="url(#' + id + ')"/>';
  s += '<line x1="' + cx + '" x2="' + cx + '" y1="6" y2="30" stroke="' + C.t3 + '"/>';
  if (isNum(lo) && isNum(hi)) s += '<line x1="' + X(lo) + '" x2="' + X(hi) + '" y1="18" y2="18" stroke="' + col + '" stroke-width="3" stroke-linecap="round" opacity=".75"/>';
  s += '<circle cx="' + X(d) + '" cy="18" r="5.5" fill="' + col + '" stroke="' + C.surface + '" stroke-width="2"/>';
  [[-R, pad, 'start'], [0, cx, 'middle'], [R, w - pad, 'end']].forEach(a => {
    s += '<text x="' + a[1] + '" y="43" fill="' + C.t3 + '" font-size="10.5" font-family="Cascadia Mono, Consolas, monospace" text-anchor="' + a[2] + '">' + esc((a[0] > 0 ? '+' : '') + fmtN(a[0], 0)) + '%</text>';
  });
  return s + '</svg>';
}
function spark(vals, opt) {
  opt = opt || {};
  const W = 300, H = opt.h || 64;
  const v = vals.filter(isNum).map(Number);
  const col = opt.color || C.accent;
  let s = '<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" height="' + H + '">';
  s += '<line x1="0" x2="' + W + '" y1="' + (H - 0.5) + '" y2="' + (H - 0.5) + '" stroke="' + C.line + '" vector-effect="non-scaling-stroke"/>';
  if (v.length < 2) return s + '</svg>';
  let mn = opt.min != null ? opt.min : Math.min.apply(null, v), mx = opt.max != null ? opt.max : Math.max.apply(null, v);
  if (opt.limit != null) mx = Math.max(mx, opt.limit);
  if (opt.ref != null) mx = Math.max(mx, opt.ref);
  if (mx - mn < 1e-9) { mx += 1; mn = Math.max(0, mn - 1); }
  const n = Math.max(opt.n || vals.length, 2);
  const X = i => (i / (n - 1) * W).toFixed(1), Y = x => (H - 2 - (x - mn) / (mx - mn) * (H - 6)).toFixed(1);
  let d = '', pen = false;
  vals.forEach((x, i) => { if (isNum(x)) { d += (pen ? 'L' : 'M') + X(i) + ' ' + Y(+x); pen = true; } else pen = false; });
  [['limit', C.caution], ['ref', C.t3]].forEach(a => { if (opt[a[0]] != null) s += '<line x1="0" x2="' + W + '" y1="' + Y(opt[a[0]]) + '" y2="' + Y(opt[a[0]]) + '" stroke="' + a[1] + '" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/>'; });
  s += '<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="1.5" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>';
  return s + '</svg>';
}
function smallMult(label, vals, unit, dec, opt) {
  const v = vals.filter(isNum).map(Number);
  const cur = vals.length ? vals[vals.length - 1] : null;
  const mn = v.length ? Math.min.apply(null, v) : null, mx = v.length ? Math.max.apply(null, v) : null;
  return '<div class="sm"><div class="h">' + esc(label) + '<span class="cv">' + N(cur, dec, unit, t('no_sensor')) + '</span></div><div class="chart">' + spark(vals, opt) +
    '</div><div class="f"><span>min ' + (fmtN(mn, dec) || '·') + '</span><span>max ' + (fmtN(mx, dec) || '·') + '</span></div></div>';
}

// ---------- router ----------
const PAGES_ORDER = ['inicio', 'otimizar', 'medir', 'limpar', 'relatorio', 'config'];
const TABS = {
  otimizar: ['rec', 'aplicadas', 'todas', 'jogos', 'guias', 'dispensadas'],
  medir: ['comparar', 'jogo', 'rapido', 'rede', 'estabilidade', 'historico'],
  limpar: ['arquivos', 'inicializacao', 'programas', 'disco'],
  config: ['idioma', 'ferramentas', 'pastas', 'avancado', 'sobre']
};
const PAGE_ICON = {inicio: 'home', otimizar: 'tune', medir: 'gauge', limpar: 'clean', relatorio: 'report', config: 'gear'};
const PAGES = {};
function parseHash() {
  let h = location.hash.replace(/^#\/?/, '');
  const q = {};
  const qi = h.indexOf('?');
  if (qi >= 0) {
    h.slice(qi + 1).split('&').forEach(kv => { const i = kv.indexOf('='); const k = i < 0 ? kv : kv.slice(0, i); if (k) q[decodeURIComponent(k)] = decodeURIComponent(i < 0 ? '' : kv.slice(i + 1)); });
    h = h.slice(0, qi);
  }
  const parts = h.split('/');
  const page = PAGES_ORDER.indexOf(parts[0]) >= 0 ? parts[0] : 'inicio';
  let tab = parts[1] || null;
  if (TABS[page]) { if (TABS[page].indexOf(tab) < 0) tab = TABS[page][0]; } else tab = null;
  return {page: page, tab: tab, q: q};
}
function go(page, tab, q) {
  let h = '#/' + page + (tab ? '/' + tab : '');
  if (q) { const s = Object.keys(q).map(k => encodeURIComponent(k) + '=' + encodeURIComponent(q[k])).join('&'); if (s) h += '?' + s; }
  if (location.hash === h) onRoute(); else location.hash = h;
}
function onRoute() {
  const prev = S.route;
  S.route = parseHash();
  if (S.route.q.item) { S.ui.open[S.route.q.item] = true; S.pendingScroll = S.route.q.item; }
  if (prev.page !== S.route.page || prev.tab !== S.route.tab) $('#main').scrollTop = 0;
  renderRail(); renderHeader(); renderPage(); ensureData(); monitorSchedule();
}
function pageKeys() {
  const r = S.route;
  switch (r.page) {
    case 'inicio': return ['st', 'scan', 'catalog', 'journal', 'ab', 'stressHist', 'reportHist', 'settings', 'plan'];
    case 'otimizar': return r.tab === 'jogos' ? ['games', 'catalog', 'settings'] : r.tab === 'guias' ? ['plan', 'guides', 'catalog', 'settings'] : ['catalog', 'fixes', 'plan', 'journal', 'settings'];
    case 'medir': return ({comparar: ['ab', 'catalog', 'st'], jogo: ['runs', 'games', 'tools', 'st', 'procs', 'catalog'], rapido: ['runs'], rede: ['net'],
      estabilidade: ['stressHist', 'st'], historico: ['runs', 'stressHist', 'ab', 'catalog']})[r.tab] || [];
    case 'limpar': return ({arquivos: ['st', 'cleanItems'], inicializacao: ['startup'], programas: ['programs'], disco: ['disk', 'scan', 'catalog']})[r.tab] || [];
    case 'relatorio': return ['reportHist', 'summary', 'st'];
    case 'config': return ({idioma: ['settings'], ferramentas: ['tools'], pastas: ['st', 'log'], avancado: ['st', 'settings'], sobre: ['st']})[r.tab] || [];
  }
  return [];
}
async function ensureData() {
  const keys = pageKeys().filter(k => S[k] == null);
  if (!keys.length) return;
  const page = S.route.page, tab = S.route.tab;
  await load(keys);
  if (S.route.page === page && S.route.tab === tab) renderPage();
}

// ---------- shell rendering ----------
function renderHeader() {
  const st = obj(S.st), pw = obj(st.power);
  let h = '<div class="wordmark">' + ic('bolt', 'bolt') + 'VOLT</div><div class="pagename">' + esc(t('nav_' + S.route.page)) + '</div><div class="pills">';
  if (S.st && !S.st._err) {
    h += limited() ? '<button class="pill caution" data-act="elevate" title="' + esc(t('btn_elevate')) + '">' + ic('shield') + esc(t('pill_limited')) + '</button>'
      : '<span class="pill opt">' + ic('shield') + esc(t('pill_admin')) + '</span>';
    if (pw.on_ac === false) h += '<span class="pill caution">' + ic('bat') + esc(t('pill_bat', isNum(pw.battery_pct) ? fmtN(pw.battery_pct, 0) : '?')) + '</span>';
    else if (pw.on_ac === true) {
      const ov = pw.overlay && STR['pw_' + pw.overlay] ? t('pw_' + pw.overlay) : null;
      h += '<span class="pill">' + ic('plug') + '<span>' + esc(t('pill_ac')) + (ov ? '<span class="opt">:&nbsp;<b>' + esc(ov) + '</b></span>' : '') + '</span></span>';
    }
    const tm = obj(st.timer);
    if (tm.pinned) h += '<span class="pill">' + ic('timer') + esc(t('pill_timer', fmtN(first(tm.cur_ms, tm.ms), 1))) + '</span>';
    if (st.demo) h += '<span class="pill caution">' + esc(t('pill_demo')) + '</span>';
    else if (st.dry) h += '<span class="pill caution">' + esc(t('pill_dry')) + '</span>';
  }
  const run = runningJobs()[0], q = queuedJobs().length;
  if (run) {
    const pct = isNum(run.pct) ? run.pct : 0;
    h += '<button class="pill job" data-act="drawer" data-jobpill="1"><b class="ell" style="max-width:220px">' + esc(tx(run.title)) + '</b><span class="num">' + fmtN(pct, 0) + '%</span>' +
      (q ? '<span>' + esc(t('job_queue', q)) + '</span>' : '') + '<span class="bar" style="width:' + pct + '%"></span></button>';
  } else h += '<button class="pill job" data-act="drawer">' + ic('list') + esc(q ? t('job_queue', q) : t('job_idle')) + '</button>';
  h += '<div class="seg" role="group" aria-label="Idioma / Language"><button class="' + (S.lang === 'pt' ? 'on' : '') + '" data-act="lang" data-v="pt">PT</button><button class="' + (S.lang === 'en' ? 'on' : '') + '" data-act="lang" data-v="en">EN</button></div>';
  $('#hdr').innerHTML = h + '</div>';
}
function renderBanners() {
  const st = obj(S.st);
  let h = '';
  if (S.shutdown) h += '<div class="banner loss">' + ic('info') + esc(t('banner_shutdown')) + '</div>';
  else if (S.authLost) h += '<div class="banner loss">' + ic('info') + esc(t('banner_auth')) + '</div>';
  else if (S.offline) h += '<div class="banner loss">' + ic('info') + esc(t('banner_offline')) + '</div>';
  if (st.demo) h += '<div class="banner">' + ic('info') + esc(t('banner_demo')) + '</div>';
  else if (st.dry) h += '<div class="banner">' + ic('info') + esc(t('banner_dry')) + '</div>';
  if (limited()) h += '<div class="banner">' + ic('shield') + esc(t('banner_limited')) + '<button class="btn sm" data-act="elevate">' + esc(t('btn_elevate')) + '</button></div>';
  if (st.reboot_pending_by_volt) h += '<div class="banner">' + ic('refresh') + esc(t('banner_reboot')) + '</div>';
  const el = $('#banners');
  if (el.innerHTML !== h) el.innerHTML = h;
}
function renderRail() {
  const st = obj(S.st), py = obj(st.python);
  let h = PAGES_ORDER.map((p, i) => '<button class="rail-item' + (S.route.page === p ? ' sel' : '') + '" data-act="go" data-to="#/' + p + '"' + (S.route.page === p ? ' aria-current="page"' : '') + '>' +
    ic(PAGE_ICON[p]) + '<span>' + esc(t('nav_' + p)) + '</span><span class="k">' + (i + 1) + '</span></button>').join('');
  h += '<div class="rail-foot">VOLT <span class="mono">' + esc(st.version || '3') + '</span>' + (py.version ? '<br>Python <span class="mono">' + esc(py.version) + '</span>' : '') +
    '<br><span class="faint">' + esc(t('kb_title')) + ' (?)</span></div>';
  $('#rail').innerHTML = h;
}
function renderActbar() {
  const ev = S.events[0];
  const n = runningJobs().length + queuedJobs().length;
  const txt = ev ? esc(ev.text) + ' <span class="faint">· ' + esc(rel(ev.when)) + '</span>' : esc(t('act_none'));
  $('#actbar').innerHTML = '<span class="last">' + txt + '</span><button class="btn ghost sm" data-act="drawer">' + ic('list') + esc(t('act_view', n || jobsArr().length)) + '</button>';
}
function pushEvent(text, kind) { S.events.unshift({text: text, kind: kind || 'info', when: new Date().toISOString()}); S.events.length = Math.min(S.events.length, 50); renderActbar(); }

// ---------- activity drawer: job queue + change journal with undo ----------
const KIND_CLASS = [[/clean/, 'clean'], [/scan|bench|ab|capture|synthetic|stress|net|lab|import/, 'measure'], [/apply|revert|undo|restore|plan|catalog|fix|journal|startup|service|gpu|game|program/, 'changes'], [/report/, 'report']];
function jobClass(kind) { for (let i = 0; i < KIND_CLASS.length; i++) if (KIND_CLASS[i][0].test(kind || '')) return KIND_CLASS[i][1]; return 'other'; }
function journalTitle(e) {
  if (e.title) return tx(e.title);
  if (e.label) return tx(e.label);
  const src = String(e.source || '');
  const id = src.indexOf(':') > 0 ? src.split(':')[1] : null;
  const it = id ? itemById(id) : null;
  if (it) return tx(it.title);
  return (e.kind ? e.kind + ': ' : '') + String(e.target || e.id || '');
}
function journalStatusTag(e) {
  const s = e.status || 'pending';
  if (/legacy/.test(String(e.source || '')) && s === 'applied') return '<span class="tag">' + esc(t('js_legacy')) + '</span>';
  if (e.changed_since) return '<span class="tag caution">' + esc(t('js_drifted')) + '</span>';
  const cls = {applied: '', failed: 'loss', reverted: 'line', pending: 'caution', drifted: 'caution'}[s] || '';
  let h = '<span class="tag ' + cls + '">' + esc(STR['js_' + s] ? t('js_' + s) : s) + '</span>';
  if ((e.pending_reboot || e.reboot) && s === 'applied') h += ' <span class="tag caution">' + esc(t('js_reboot')) + '</span>';
  return h;
}
function renderDrawer() {
  const dr = $('#drawer');
  dr.classList.toggle('open', !!S.ui.drawer);
  dr.setAttribute('aria-hidden', S.ui.drawer ? 'false' : 'true');
  if (!S.ui.drawer) return;
  const f = S.ui.actF;
  let h = '<div class="dr-h"><h2>' + esc(t('dr_title')) + '</h2><span class="spacer"></span><button class="icbtn" data-act="drawer" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button></div>';
  h += '<div class="dr-b">';
  const run = runningJobs(), q = queuedJobs();
  if (run.length) {
    h += '<div class="dr-sec">' + esc(t('dr_running')) + '</div>';
    run.forEach(j => {
      h += '<div class="job" data-job="' + esc(j.id) + '"><div class="t1"><b style="font-weight:600">' + esc(tx(j.title)) + '</b><span class="spacer"></span><span class="num faint" data-jpct>' + fmtN(j.pct || 0, 0) + '%</span>' +
        '<button class="btn sm" data-act="cancelJob" data-id="' + esc(j.id) + '">' + esc(t('cancel')) + '</button></div><div class="t2" data-jmsg>' + esc(tx(j.message)) + '</div><div class="prog"><i data-jbar style="width:' + (j.pct || 0) + '%"></i></div></div>';
    });
  }
  if (q.length) {
    h += '<div class="dr-sec">' + esc(t('dr_queue')) + '</div>';
    q.forEach((j, i) => { h += '<div class="job"><div class="t1">' + esc(tx(j.title)) + '<span class="spacer"></span><span class="faint small">' + esc(t('pos_queue', i + 1)) + '</span><button class="btn sm" data-act="cancelJob" data-id="' + esc(j.id) + '">' + esc(t('cancel')) + '</button></div></div>'; });
  }
  h += '<div class="dr-sec">' + esc(t('dr_history')) + '<span class="spacer"></span></div><div class="chips" style="margin-bottom:6px">' +
    ['all', 'changes', 'measure', 'clean', 'errors'].map(k => '<button class="chip' + (f === k ? ' on' : '') + '" data-act="actF" data-v="' + k + '">' + esc(t('f_' + k)) + '</button>').join('') + '</div>';
  // merge finished jobs and journal groups
  const hist = [];
  jobsArr().filter(j => /done|error|cancelled/.test(j.status)).forEach(j => hist.push({t: j.ended || j.created || '', job: j}));
  const groups = {};
  const order = [];
  listOf(S.journal, 'entries').forEach(e => { if (!e) return; const g = e.group || e.id; if (!groups[g]) { groups[g] = []; order.push(g); } groups[g].push(e); });
  order.forEach(g => hist.push({t: groups[g][0].when || '', grp: g, entries: groups[g]}));
  hist.sort((a, b) => String(b.t).localeCompare(String(a.t)));
  let shown = 0;
  hist.forEach(x => {
    if (x.job) {
      const j = x.job, cls = jobClass(j.kind);
      if (f === 'errors' && j.status !== 'error') return;
      if (f !== 'all' && f !== 'errors' && cls !== f) return;
      shown++;
      const tag = j.status === 'error' ? '<span class="tag loss">' + esc(t('job_error')) + '</span>' : j.status === 'cancelled' ? '<span class="tag line">' + esc(t('job_cancelled')) + '</span>' : '<span class="tag">' + esc(t('job_done')) + '</span>';
      h += '<div class="jent"><div class="h">' + tag + '<span>' + esc(tx(j.title)) + '</span><span class="tm">' + esc(fmtDate(j.ended || j.created)) + '</span></div>';
      const msg = j.status === 'error' ? tx(j.error) : tx(j.message);
      if (msg) h += '<div class="t2 small muted" style="margin-top:3px">' + esc(msg) + '</div>';
      if (j.status === 'error') h += '<div class="x"><button class="btn sm" data-act="copyJob" data-id="' + esc(j.id) + '">' + ic('copy') + esc(t('copy_details')) + '</button></div>';
      h += '</div>';
    } else {
      const es = x.entries;
      const anyErr = es.some(e => e.status === 'failed');
      if (f === 'errors' && !anyErr) return;
      if (f !== 'all' && f !== 'errors' && f !== 'changes') return;
      shown++;
      const undoable = es.filter(e => e.can_undo != null ? e.can_undo : e.status === 'applied');
      if (es.length === 1) {
        const e = es[0];
        h += '<div class="jent"><div class="h">' + journalStatusTag(e) + '<span>' + esc(journalTitle(e)) + '</span><span class="tm">' + esc(fmtDate(e.when)) + '</span></div>' +
          '<div class="p">' + esc(e.target || '') + (e.before !== undefined || e.after !== undefined ? '  ' + esc(pvt(e, 'before')) + ' → ' + esc(pvt(e, 'after')) : '') + '</div>' +
          (e.error ? '<div class="small c-loss" style="margin-top:3px">' + esc(tx(e.error)) + '</div>' : '') +
          (undoable.length ? '<div class="x"><button class="btn sm" data-act="undo" data-ids="' + esc(e.id) + '">' + ic('undo') + esc(t('undo')) + '</button></div>' : '') + '</div>';
      } else {
        const open = S.ui.open['grp:' + x.grp];
        const title = es[0].group_title ? tx(es[0].group_title) + ' (' + es.length + ')' : (/legacy/.test(String(es[0].source || '')) ? t('js_legacy') + ': ' + es.length : journalTitle(es[0]) + ' +' + (es.length - 1));
        h += '<div class="jent"><div class="h">' + journalStatusTag(es[0]) + '<span>' + esc(title) + '</span><span class="tm">' + esc(fmtDate(es[0].when)) + '</span></div>';
        if (open) es.forEach(e => { h += '<div class="p">' + esc(journalTitle(e)) + ' · ' + esc(e.target || '') + '  ' + esc(pvt(e, 'before')) + ' → ' + esc(pvt(e, 'after')) + '</div>'; });
        h += '<div class="x"><button class="btn sm" data-act="toggleOpen" data-k="grp:' + esc(x.grp) + '">' + esc(open ? t('hide') : t('details')) + '</button>' +
          (undoable.length ? '<button class="btn sm" data-act="undo" data-ids="' + esc(undoable.map(e => e.id).join(',')) + '">' + ic('undo') + esc(t('undo_all_n', undoable.length)) + '</button>' : '') + '</div></div>';
      }
    }
  });
  if (!shown) h += '<p class="faint small" style="padding:12px 0">' + esc(t('dr_empty')) + '</p>';
  h += '</div><div class="dr-f"><button class="btn danger sm" data-act="restoreAll">' + ic('undo') + esc(t('restore_all')) + '</button></div>';
  dr.innerHTML = h;
}

// ---------- Início (decision first) ----------
function scoreBand(n) { if (!isNum(n)) return ['', '']; n = +n; if (n >= 85) return [t('band_exc'), '']; if (n >= 70) return [t('band_good'), '']; if (n >= 50) return [t('band_work'), 'c-caution']; return [t('band_prob'), 'c-loss']; }
function leverTarget(a) {
  const k = a.kind || 'tweak', ref = a.ref || '';
  if (k === 'guide') { const gi = guideItems(); const g = gi.filter(x => x.id === ref)[0] || gi.filter(x => x.id === 'guide_' + ref)[0]; return ['otimizar', 'guias', g ? {item: g.id} : null]; }
  if (k === 'tool') return ['config', 'ferramentas', null];
  if (k === 'clean') return ['limpar', 'arquivos', null];
  if (k === 'measure') return ['medir', ref || 'comparar', null];
  if (k === 'stress') return ['medir', 'estabilidade', null];
  let it = ref ? itemById(ref) : null;
  if (!it && ref && famChildren(ref).length) return ['otimizar', 'todas', {item: 'fam:' + ref}];
  if (it && it.family) return ['otimizar', 'todas', {item: 'fam:' + it.family}];
  return ['otimizar', it && it.recommended && !it.dismissed ? 'rec' : 'todas', ref ? {item: ref} : null];
}
function leverBtn(a, cls, label) { const tg = leverTarget(a); return '<button class="btn ' + (cls || '') + '" data-act="goto" data-p="' + tg[0] + '" data-t="' + tg[1] + '" data-item="' + esc(tg[2] ? tg[2].item : '') + '">' + esc(label) + '</button>'; }
function heroHtml(sc) {
  const acts = arr(sc.top_actions);
  const lever = acts[0];
  const sco = obj(sc.score);
  const band = scoreBand(sco.total);
  const bandTxt = sco.band_label ? tx(sco.band_label) : band[0];
  const verdict = isNum(sco.total) ? '<span class="verdict"><span class="mono">' + fmtN(sco.total, 0) + '</span><span class="faint">/100</span> · <b class="' + band[1] + '">' + esc(bandTxt) + '</b></span>' : '';
  if (!lever) return '<section class="panel hero"><div class="top"><span class="lbl">' + esc(t('home_lever')) + '</span>' + verdict + '</div><h2>' + esc(t('no_actions')) + '</h2><p class="why">' + esc(tx(sc.verdict)) + '</p></section>';
  const ck = lever.check ? checkById(lever.check) : null;
  const it = lever.ref ? itemById(lever.ref) : null;
  let h = '<section class="panel hero"><div class="top"><span class="lbl">' + esc(t('home_lever')) + '</span>' + verdict + '</div>';
  h += '<h2>' + esc(tx(lever.title)) + '</h2>';
  if (lever.why) h += '<p class="why">' + esc(tx(lever.why)) + '</p>';
  h += '<dl class="dl">';
  const ev = lever.evidence || (ck && ck.evidence);
  if (ev) h += '<dt>' + esc(t('ev')) + '</dt><dd class="mono" style="font-size:12.5px">' + esc(tx(ev)) + '</dd>';
  if (lever.param) h += '<dt>' + esc(t('affects')) + '</dt><dd class="muted">' + esc(tx(lever.param)) + '</dd>';
  const gain = lever.expected || lever.gain;
  const meas = lever.basis === 'measured';
  if (gain) h += '<dt>' + esc(t('gain')) + '</dt><dd><span class="' + (meas ? 'c-gain' : 'muted') + '">' + (meas ? '● ' : '○ ') + esc(tx(gain)) + '</span></dd>';
  else if (it) h += '<dt>' + esc(t('gain')) + '</dt><dd>' + gainCell(it) + '</dd>';
  const cost = lever.cost || lever.effort_label;
  if (cost) h += '<dt>' + esc(t('cost')) + '</dt><dd class="muted">' + esc(tx(cost)) + '</dd>';
  h += '</dl><div class="row">' + leverBtn(lever, 'primary', lever.kind === 'guide' ? t('see_how') : t('see_change')) +
    '<button class="btn ghost" data-act="go" data-to="#/otimizar/rec">' + esc(t('all_rec')) + '</button></div></section>';
  return h;
}
const PILLARS = [['fps', 35], ['lat', 20], ['stb', 25], ['mnt', 10], ['cmp', 10]];
function coverageOf(sc) {
  const s = obj(sc.score);
  if (isNum(s.coverage)) return s.coverage <= 1 ? s.coverage * 100 : +s.coverage;
  if (isNum(s.coverage_pct)) return +s.coverage_pct;
  const cs = arr(sc.checks).filter(c => sevOf(c) !== 'na');
  if (!cs.length) return null;
  return 100 * cs.filter(c => sevOf(c) !== 'unknown' && sevOf(c) !== 'error').length / cs.length;
}
function scorePanel(sc) {
  const s = obj(sc.score), by = obj(s.by_cat || s.sub);
  const band = scoreBand(s.total);
  const cov = coverageOf(sc);
  let rows = arr(s.pillars).filter(p => p && p.id).map(p => [p.id, first(p.weight_pct, p.weight), p.score, p.label]);
  if (!rows.length) rows = PILLARS.map(p => { const raw = by[p[0]]; const o = raw && typeof raw === 'object'; return [p[0], o && isNum(raw.weight) ? raw.weight : p[1], o ? first(raw.score, raw.value) : raw, null]; });
  let h = '<section class="panel"><div class="ptitle">' + esc(t('score')) + '</div><div class="score-big"><span class="n">' + (fmtN(s.total, 0) || '·') + '</span><span class="of">/100</span><span class="band ' + band[1] + '">' + esc(s.band_label ? tx(s.band_label) : band[0]) + '</span></div>';
  h += '<div class="cov">' + (cov != null ? esc(t('coverage', fmtN(cov, 0))) + ' ' : '') + esc(s.coverage_note ? tx(s.coverage_note) : t('cov_rule')) + '</div><div class="bars">';
  rows.forEach(r => {
    const v = r[2];
    const cls = !isNum(v) ? 'none' : v < 50 ? 'bad' : v < 70 ? 'warn' : '';
    h += '<div class="b"><span>' + esc(STR['pil_' + r[0]] ? t('pil_' + r[0]) : tx(r[3]) || r[0]) + '<span class="w">' + esc(t('weight', fmtN(r[1], 0) || '?')) + '</span></span><span class="track ' + cls + '">' + (isNum(v) ? '<i style="width:' + clamp(+v, 0, 100) + '%"></i>' : '') + '</span><span class="r">' + N(v, 0, '', '·') + '</span></div>';
  });
  h += '</div>';
  if (isNum(s.capped_at)) h += '<p class="small c-caution" style="margin-top:8px">' + esc(t('cap_note', fmtN(s.capped_at, 0), tx(s.cap_rule))) + '</p>';
  arr(s.caps).forEach(c => { h += '<p class="small c-caution" style="margin-top:8px">' + esc(t('cap_note', c.cap || c.value || '', tx(c.reason || c.text))) + '</p>'; });
  if (sc.verdict) h += '<p class="small muted" style="margin-top:10px;max-width:72ch">' + esc(tx(sc.verdict)) + '</p>';
  return h + '</section>';
}
function actionsPanel(sc) {
  const acts = arr(sc.top_actions).slice(1, 6);
  let h = '<section class="panel"><div class="ptitle">' + esc(t('next_actions')) + '</div>';
  if (!acts.length) return h + '<p class="muted">' + esc(t('no_actions')) + '</p></section>';
  h += '<div class="alist">';
  acts.forEach((a, i) => {
    const it = a.ref ? itemById(a.ref) : null;
    const g = a.expected || a.gain_short || a.gain;
    const meas = a.basis === 'measured';
    const gc = g ? '<div class="gc txt ' + (meas ? 'gain' : 'est') + '"><span class="v">' + (meas ? '● ' : '○ ') + esc(tx(g)) + '</span>' + (a.param ? '<span class="m">' + esc(tx(a.param)) + '</span>' : '') + '</div>' : it ? gainCell(it) : '';
    h += '<div class="a"><span class="rk">' + (i + 2) + '</span><div><div class="t1">' + esc(tx(a.title)) + '</div>' + gc + '</div>' +
      '<div class="side">' + kindTag(a.kind) + (a.effort_label ? '<span class="small faint">' + esc(tx(a.effort_label)) + '</span>' : '') + leverBtn(a, 'sm', t('see')) + '</div></div>';
  });
  return h + '</div></section>';
}
function flowState() {
  const its = items();
  const rec = its.filter(i => i.recommended && (i.kind === 'change' || i.kind === 'fix') && !i.dismissed);
  const pend = rec.filter(i => /original|drifted|unknown|partial/.test(i.state));
  const waiting = its.filter(i => i.state === 'pending_reboot');
  const ab = listOf(S.ab, 'results');
  const rh = listOf(S.reportHist, 'reports');
  const done = [hasScan(), hasScan() && pend.length === 0, hasScan() && pend.length === 0 && waiting.length === 0, ab.length > 0, rh.length > 0];
  if (done[4] && ab.length) { const lastAb = ab.map(a => a.when || '').sort().pop(); const lastR = rh.map(r => r.when || '').sort().pop(); if (lastAb > lastR) done[4] = false; }
  return {done: done, cur: done.indexOf(false), rec: rec, pend: pend, groups: groupFamilies(pend).length, waiting: waiting};
}
function flowPanel() {
  const fs = flowState();
  const names = ['verify', 'plan', 'apply', 'measure', 'report'];
  let h = '<section class="panel"><div class="ptitle">' + esc(t('flow_title')) + '</div><div class="stepper">';
  names.forEach((n, i) => {
    const d = fs.done[i], c = fs.cur === i;
    if (i) h += '<span class="step-sep"></span>';
    h += '<button class="step' + (d ? ' done' : '') + (c ? ' cur' : '') + '" data-act="step" data-i="' + i + '"><span class="g">' + (d ? '[x]' : c ? '[>]' : '[ ]') + '</span>' + (i + 1) + ' ' + esc(t('st_' + n)) + '</button>';
  });
  h += '</div><div class="flowline">';
  const scanJob = jobOfKind(/^scan$/);
  if (scanJob) {
    h += '<span class="msg" data-job-inline="' + esc(scanJob.id) + '"><b>' + esc(tx(scanJob.title)) + '</b> <span class="num" data-jpct>' + fmtN(scanJob.pct || 0, 0) + '%</span> <span data-jmsg>' + esc(tx(scanJob.message)) + '</span></span>';
    h += '<span class="spacer"></span><button class="btn" data-act="cancelJob" data-id="' + esc(scanJob.id) + '">' + esc(t('cancel')) + '</button>';
  } else if (fs.cur === 0) h += '<span class="msg">' + esc(t('fl_verify_msg')) + '</span><span class="spacer"></span>' + btn(t('fl_verify_btn'), 'scan', 'primary', '', 'play');
  else if (fs.cur === 1) h += '<span class="msg">' + esc(t('fl_plan_msg', fs.groups, fs.pend.filter(i => i.needs.reboot).length)) + '</span><span class="spacer"></span>' + btn(t('fl_plan_btn', fs.groups), 'profile', 'primary', 'data-v=""');
  else if (fs.cur === 2) h += '<span class="msg">' + esc(t('fl_apply_msg', fs.waiting.length)) + '</span>';
  else if (fs.cur === 3) h += '<span class="msg">' + esc(t('fl_measure_msg')) + '</span><span class="spacer"></span><button class="btn primary" data-act="go" data-to="#/medir/comparar">' + esc(t('fl_measure_btn')) + '</button>';
  else if (fs.cur === 4) h += '<span class="msg">' + esc(t('fl_report_msg')) + '</span><span class="spacer"></span>' + btn(t('fl_report_btn'), 'report', 'primary');
  else h += '<span class="msg">' + esc(t('fl_done_msg')) + '</span><span class="spacer"></span>' + btn(t('fl_again'), 'scan', '', '', 'refresh');
  return h + '</div></section>';
}
function tilesHtml() {
  const sh = listOf(S.stressHist, 'items');
  const last = sh.slice().sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')))[0];
  let h = '<div class="grid g4">';
  // stability
  h += '<div class="tile"><span class="tt">' + esc(t('tl_stab')) + '</span>';
  if (last) {
    const fs = arr(last.findings);
    const stb = fs.filter(f => f.part === 'stability')[0], bad = fs.filter(f => f.status && f.status !== 'pass' && f.status !== 'info')[0];
    h += '<span class="tv">' + esc(tx(last.headline) || (stb ? tx(stb.title) : tx(last.title))) + '</span><span class="ts ' + (bad ? 'c-caution' : '') + '">' + esc(tx(last.subline) || (bad ? tx(bad.title) : '')) + '</span><span class="ts">' + esc(fmtDate(last.when)) + '</span>';
  } else h += '<span class="tv nm">' + esc(t('tl_stab_none')) + '</span>';
  h += '<span class="ta"><button class="btn ghost sm" data-act="go" data-to="#/medir/estabilidade">' + esc(t('tl_open_stab')) + '</button></span></div>';
  // VOLT changes
  const its = items();
  const active = its.filter(i => i.state === 'applied' || i.state === 'pending_reboot').length;
  const drift = its.filter(i => i.state === 'drifted').length;
  const legacy = listOf(S.journal, 'entries').filter(e => e && /legacy/.test(String(e.source || '')) && e.status === 'applied').length;
  h += '<div class="tile"><span class="tt">' + esc(t('tl_changes')) + '</span><span class="tv">' + esc(t('tl_active', active)) + '</span>';
  if (legacy) h += '<span class="ts">' + esc(t('tl_legacy', legacy)) + '</span>';
  h += '<span class="ts ' + (drift ? 'c-caution' : '') + '">' + esc(drift ? t('tl_drift', drift) : t('tl_nodrift')) + '</span>';
  h += '<span class="ta"><button class="btn ghost sm" data-act="drawer">' + esc(t('tl_view_act')) + '</button></span></div>';
  // measured gain
  const ab = listOf(S.ab, 'results').filter(r => r.verdict === 'gain').sort((a, b) => (b.delta_pct || 0) - (a.delta_pct || 0));
  h += '<div class="tile"><span class="tt">' + esc(t('tl_gain')) + '</span>';
  if (ab.length) {
    const r = ab[0], it = itemById(r.target);
    h += '<span class="tv c-gain"><span class="mono">● ' + esc(sgn(r.delta_pct, 1)) + '%</span> <span style="color:var(--text)">' + esc(metName(r.metric)) + '</span></span><span class="ts">' + esc(abTitle(r)) + '</span>' +
      '<span class="ts">' + esc(t('tl_ab_n', listOf(S.ab, 'results').length)) + '</span><span class="ta"><button class="btn ghost sm" data-act="go" data-to="#/medir/comparar">' + esc(t('tl_open_lab')) + '</button></span>';
  } else h += '<span class="tv nm">' + esc(t('tl_gain_none')) + '</span><span class="ta"><button class="btn ghost sm" data-act="go" data-to="#/medir/comparar">' + esc(t('tl_measure_now')) + '</button></span>';
  h += '</div>';
  // health
  const f = obj(obj(S.scan).facts), drv = arr(obj(f.storage).drives)[0], bg = obj(f.background);
  h += '<div class="tile"><span class="tt">' + esc(t('tl_health')) + '</span>';
  if (drv) {
    const pct = first(drv.pct, drv.total ? 100 * (drv.total - drv.free) / drv.total : null);
    h += '<span class="tv ' + (pct > 85 ? 'c-caution' : '') + '">' + esc(t('tl_disk', drv.letter || 'C', fmtN(pct, 1))) + '</span><span class="ts">' + B(drv.free) + ' ' + esc(t('tl_free')) + '</span>';
  } else h += '<span class="tv nm">' + esc(t('not_measured')) + '</span>';
  if (isNum(bg.cpu_total)) h += '<span class="ts">' + esc(t('tl_idle')) + ' ' + N(bg.cpu_total, 0, '%') + '</span>';
  h += '<span class="ta"><button class="btn ghost sm" data-act="go" data-to="#/limpar/arquivos">' + esc(t('tl_open_clean')) + '</button></span></div>';
  return h + '</div>';
}
function liveHtml() {
  const m = S.mon;
  const k = l => '<span class="k">' + esc(l) + '</span>';
  if (!m) return '<div class="live" id="live"><span class="lead">' + esc(t('live_now')) + '</span><span class="faint">' + esc(t('loading')) + '</span></div>';
  const ghz = isNum(m.cpu_eff_mhz) ? m.cpu_eff_mhz / 1000 : null;
  let h = '<div class="live" id="live"><span class="lead">' + esc(t('live_now')) + '</span>';
  h += '<span>' + k('CPU') + N(m.cpu_util, 0, '%', t('no_sensor')) + ' ' + N(ghz, 1, 'GHz', '') + '</span>';
  h += '<span>' + k('GPU') + N(m.gpu_util, 0, '%', t('no_sensor')) + ' ' + N(m.gpu_clock, 0, 'MHz', '') + ' ' + N(m.gpu_temp, 0, '°C', '') + ' ' + N(m.gpu_power_w, 0, 'W', '') + '</span>';
  h += '<span>' + k('RAM') + N(m.ram_used_gb, 1, '', t('no_sensor')) + (isNum(m.ram_total_gb) ? ' <span class="faint">' + esc(t('live_of')) + '</span> ' + N(m.ram_total_gb, 1, 'GB') : '') + '</span>';
  h += '<span' + (isNum(m.cpu_temp) ? '' : ' title="' + esc(t('cpu_temp_hint')) + '"') + '>' + k(t('cpu_temp')) + N(m.cpu_temp, 0, '°C', t('no_sensor_hwinfo')) + '</span>';
  return h + '</div>';
}
function outName(o) { o = String(o || '').toLowerCase(); if (!o) return ''; if (/internal|interno|embedded/.test(o)) return t('out_internal'); if (/hdmi/.test(o)) return t('out_hdmi'); if (/displayport_external|usb|ext/.test(o)) return t('out_dp_ext'); if (/dp|displayport/.test(o)) return t('out_dp'); return t('out_unknown'); }
const PLAN_NAMES = {balanced: P('Equilibrado', 'Balanced'), 'high performance': P('Alto desempenho', 'High performance'), 'power saver': P('Economia de energia', 'Power saver'), 'ultimate performance': P('Desempenho máximo', 'Ultimate performance')};
function planName(pw) { const n = tx(pw.plan_name) || pw.scheme_name || ''; const m = PLAN_NAMES[String(n).toLowerCase()]; return m ? m[S.lang] : n; }
function shortGpu(n) { return String(n || '').replace(/\(R\)|\(TM\)|NVIDIA GeForce |Graphics|GPU/gi, '').replace(/\s+/g, ' ').trim(); }
function thisPcHtml() {
  const st = obj(S.st), f = obj(obj(S.scan).facts), hw = Object.assign({}, obj(obj(S.scan).hw), obj(st.hw)), py = obj(st.python), pw = obj(st.power), sec = obj(f.security || f.vbs);
  if (!arr(hw.displays).length) hw.displays = arr(obj(obj(S.scan).hw).displays).length ? obj(S.scan).hw.displays : arr(f.displays);
  if (!arr(hw.anticheats).length) hw.anticheats = arr(f.anticheats);
  if (!Object.keys(hw).length) return '';
  const gpus = arr(hw.gpus);
  const dgpu = gpus.filter(g => g.discrete)[0], igpu = gpus.filter(g => !g.discrete)[0];
  const disp = arr(hw.displays);
  const cpu = String(hw.cpu || '').replace(/13th Gen |\(R\)|\(TM\)/g, '').replace(/\s+/g, ' ').trim();
  const L2 = [];
  L2.push([t('pc_cpu'), esc(cpu) + (hw.cores ? '<br><span class="muted">' + esc(t('pc_cores', hw.cores, first(hw.p_cores, '?'), first(hw.e_cores, '?'), first(hw.threads, '?'))) + '</span>' : '')]);
  L2.push([t('pc_gpu'), esc(dgpu ? shortGpu(dgpu.name) : (gpus[0] ? shortGpu(gpus[0].name) : '')) + (igpu ? ' + ' + esc(shortGpu(igpu.name)) : '') + (hw.hybrid ? ' <span class="muted">(' + esc(t('pc_hybrid')) + ')</span>' : '') +
    (dgpu && dgpu.driver ? '<br><span class="muted">' + esc(t('pc_driver', dgpu.driver)) + (dgpu.driver_date ? ', ' + esc(fmtDate(dgpu.driver_date, false)) : '') + '</span>' : '')]);
  L2.push([t('pc_ram'), N(hw.ram_gb, 0, 'GB') + ' DDR5-' + esc(first(hw.ram_mts, '?')) + (hw.cpu_max_mem_mts && hw.ram_mts >= hw.cpu_max_mem_mts ? ' <span class="muted">(' + esc(t('pc_ram_max')) + ')</span>' : '') + (hw.ram_sticks ? '<br><span class="muted">' + esc(t('pc_sticks', hw.ram_sticks)) + '</span>' : '')]);
  L2.push([t('pc_os'), esc(String(hw.os_caption || '').replace('Microsoft ', '')) + ' <span class="muted mono">' + esc(hw.os_build || '') + (hw.os_ubr ? '.' + esc(hw.os_ubr) : '') + '</span>']);
  L2.push([t('pc_disp'), disp.map(d => '<span class="mono">' + esc(first(d.hz, '?')) + '&thinsp;Hz</span> ' + esc(outName(d.output_tech || (d.internal ? 'internal' : ''))) + (outName(d.output_tech || (d.internal ? 'internal' : '')) ? ' ' : '') + esc(t('via')) + ' ' + esc(/nvidia/i.test(d.adapter_vendor || d.adapter || '') ? 'NVIDIA' : /intel/i.test(d.adapter_vendor || d.adapter || '') ? 'Intel' : (d.adapter || '?')) + (d.primary ? ' <span class="muted">(' + esc(t('pc_primary')) + ')</span>' : '')).join('<br>')]);
  L2.push([t('pc_power'), esc(planName(pw)) + (pw.overlay && STR['pw_' + pw.overlay] ? ' + ' + esc(t('pw_' + pw.overlay)) : '') + (pw.on_ac != null ? ', ' + esc(pw.on_ac ? t('on_ac') : t('on_bat')) : '')]);
  if (sec.hvci != null) L2.push([t('pc_sec'), esc(sec.hvci ? t('hvci_on') : t('hvci_off')) + (sec.note ? '<br><span class="muted">' + esc(tx(sec.note)) + '</span>' : '')]);
  const acs = arr(hw.anticheats).filter(a => a.present !== false).map(a => a.name || a.id);
  if (acs.length) L2.push([t('pc_ac'), esc(acs.join(', '))]);
  if (py.exe) L2.push([t('pc_py'), '<span class="mono small">' + esc(py.exe) + '</span> <span class="mono muted small">' + esc(py.version || '') + '</span>']);
  const half = Math.ceil(L2.length / 2);
  const dl = rows => '<dl class="dl">' + rows.map(r => '<dt>' + esc(r[0]) + '</dt><dd>' + r[1] + '</dd>').join('') + '</dl>';
  let h = '<section class="panel"><div class="ptitle">' + esc(t('pc_title')) + '<span class="sp">' + esc(hw.model || '') + '<button class="btn ghost sm" data-act="toggleUi" data-k="specOpen">' + esc(S.ui.specOpen ? t('hide') : t('details')) + '</button></span></div>';
  h += '<div class="spec">' + dl(L2.slice(0, half)) + dl(L2.slice(half)) + '</div>';
  if (S.ui.specOpen && disp.length) {
    h += '<div class="hr"></div><div class="tw"><table class="t"><thead><tr><th>' + esc(t('disp_name')) + '</th><th>' + esc(t('disp_adapter')) + '</th><th>' + esc(t('disp_conn')) + '</th><th class="r">' + esc(t('disp_res')) + '</th><th class="r">' + esc(t('disp_hz')) + '</th><th class="r">' + esc(t('disp_max')) + '</th></tr></thead><tbody>';
    disp.forEach(d => { h += '<tr><td><span class="mono small">' + esc(String(d.device || '').replace(/^\\\\\.\\/, '')) + '</span> ' + esc(d.name || '') + (d.primary ? ' <span class="tag">' + esc(t('pc_primary')) + '</span>' : '') + '</td><td>' + esc(d.adapter || '') + '</td><td>' + esc(outName(d.output_tech || (d.internal ? 'internal' : '')) || '·') + '</td><td class="r mono">' + esc((d.width || '?') + 'x' + (d.height || '?')) + '</td><td class="r">' + N(d.hz, 0, 'Hz') + '</td><td class="r">' + N(d.max_hz, 0, 'Hz') + '</td></tr>'; });
    h += '</tbody></table></div>';
  }
  return h + '</section>';
}
function checksHtml(sc) {
  const cs = arr(sc.checks).slice().sort((a, b) => (SEV_ORDER[sevOf(a)] - SEV_ORDER[sevOf(b)]) || ((b.impact || 0) - (a.impact || 0)));
  if (!cs.length) return '';
  const f = S.ui.checks;
  const isProb = c => /critical|major|minor|error/.test(sevOf(c));
  const cnt = {all: cs.length, prob: cs.filter(isProb).length, ok: cs.filter(c => /ok|info/.test(sevOf(c))).length, unk: cs.filter(c => sevOf(c) === 'unknown').length};
  const fl = cs.filter(c => f === 'all' || (f === 'prob' && isProb(c)) || (f === 'ok' && /ok|info/.test(sevOf(c))) || (f === 'unk' && sevOf(c) === 'unknown'));
  const lim = S.ui.checksAll ? fl.length : Math.min(fl.length, 8);
  let h = '<section class="panel checks"><div class="ptitle">' + esc(t('ck_title')) + '<span class="sp"><span class="chips">' +
    ['all', 'prob', 'ok', 'unk'].map(k => '<button class="chip' + (f === k ? ' on' : '') + '" data-act="ckF" data-v="' + k + '">' + esc(t('ck_f_' + k)) + ' <span class="c">' + cnt[k] + '</span></button>').join('') + '</span></span></div>';
  if (!fl.length) h += '<p class="muted">' + esc(t('ck_none')) + '</p>';
  fl.slice(0, lim).forEach(c => {
    const sev = sevOf(c);
    const val = c.value != null && typeof c.value !== 'object' ? String(c.value) : (c.value && typeof c.value === 'object' && !Array.isArray(c.value) && (c.value.pt || c.value.en) ? tx(c.value) : '');
    const exp = c.expected != null ? (typeof c.expected === 'object' ? tx(c.expected) : String(c.expected)) : '';
    const fix = c.fix && c.fix.kind ? c.fix : null;
    const det = c.detail || c.unknown_reason;
    h += '<div class="ck">' + sevTag(sev) + '<div><div>' + esc(tx(c.title)) + '</div>' + (det ? '<div class="t2">' + esc(tx(det)) + '</div>' : '') + '</div>' +
      '<div class="vv">' + esc(val || '·') + (exp ? '<div class="faint">' + esc(t('ck_expected')) + ': ' + esc(exp) + '</div>' : '') + '</div>' +
      '<div class="ev">' + esc(tx(c.evidence)) + '</div>' +
      '<div>' + (fix ? leverBtn({kind: fix.kind === 'tweak' || fix.kind === 'fix' ? 'tweak' : fix.kind, ref: fix.ref}, 'sm', fix.label ? tx(fix.label) : t('ck_fix')) : '') + '</div></div>';
  });
  if (fl.length > 8) h += '<div style="padding-top:8px"><button class="btn ghost sm" data-act="toggleUi" data-k="checksAll">' + esc(S.ui.checksAll ? t('show_less') : t('see_all', fl.length)) + '</button></div>';
  return h + '</section>';
}
PAGES.inicio = function () {
  const sc = S.scan;
  let h = '<div class="page stack">';
  h += pageHead(t('nav_inicio'), hasScan() ? esc(t('checked_at', fmtDate(sc.when))) : '');
  if (S.scan == null || (S.st == null)) return h + '<section class="panel">' + skel(5) + '</section></div>';
  if (!hasScan()) {
    const sj = jobOfKind(/^scan$/);
    h += '<section class="panel firstrun"><h2>' + esc(t('fr_title')) + '</h2><p class="prose" style="margin-bottom:16px">' + esc(t('fr_body')) + '</p>' +
      (sj ? '<div class="job" data-job="' + esc(sj.id) + '" style="border:0;max-width:520px"><div class="t1"><b>' + esc(tx(sj.title)) + '</b><span class="spacer"></span><span class="num" data-jpct>' + fmtN(sj.pct || 0, 0) + '%</span></div><div class="t2" data-jmsg>' + esc(tx(sj.message)) + '</div><div class="prog"><i data-jbar style="width:' + (sj.pct || 0) + '%"></i></div></div>' : btn(t('fl_verify_btn'), 'scan', 'primary', '', 'play')) + '</section>';
    h += liveHtml() + thisPcHtml();
    return h + '</div>';
  }
  h += heroHtml(sc);
  h += '<div class="grid g57">' + scorePanel(sc) + actionsPanel(sc) + '</div>';
  h += flowPanel() + tilesHtml() + liveHtml() + thisPcHtml() + checksHtml(sc);
  return h + '</div>';
};

// ---------- Otimizar: the trainer menu ----------
function famLabel(f, n) { return STR['fam_' + f] ? t('fam_' + f, n) : f.replace(/_/g, ' ') + ' (' + n + ')'; }
function groupFamilies(l) {
  const out = [], fams = {};
  l.forEach(it => {
    if (!it.family) { out.push(it); return; }
    let g = fams[it.family];
    if (!g) { g = fams[it.family] = {isGroup: true, id: 'fam:' + it.family, family: it.family, children: [], rank: it.rank, kind: it.kind, area: it.area}; out.push(g); }
    g.children.push(it);
    g.rank = Math.min(g.rank, it.rank);
  });
  return out;
}
function listFor(tab) {
  if (tab === 'guias') {
    const q0 = S.ui.q.trim().toLowerCase();
    return guideItems().filter(i => !i.dismissed && (!q0 || (tx(i.title) + ' ' + tx(i.why)).toLowerCase().indexOf(q0) >= 0)).sort((a, b) => (a.rank - b.rank) || tx(a.title).localeCompare(tx(b.title)));
  }
  const its = items();
  const q = S.ui.q.trim().toLowerCase();
  let l;
  if (tab === 'rec') l = its.filter(i => i.recommended && (i.kind === 'change' || i.kind === 'fix') && !i.dismissed && i.state !== 'na');
  else if (tab === 'aplicadas') l = its.filter(i => /applied|pending_reboot|drifted/.test(i.state));
  else if (tab === 'todas') l = its.filter(i => i.kind !== 'guide' && !i.dismissed);
  else if (tab === 'dispensadas') l = its.filter(i => i.dismissed);
  else l = [];
  if (S.ui.area) l = l.filter(i => i.area === S.ui.area);
  if (q) l = l.filter(i => (tx(i.title) + ' ' + tx(i.why) + ' ' + i.id).toLowerCase().indexOf(q) >= 0);
  const kindRank = {change: 0, fix: 0, no: 2};
  const naRank = i => (i.state === 'na' ? 1 : 0);
  l.sort((a, b) => ((kindRank[a.kind] || 0) - (kindRank[b.kind] || 0)) || (naRank(a) - naRank(b)) || (a.rank - b.rank) || tx(a.title).localeCompare(tx(b.title)));
  return tab === 'dispensadas' ? l : groupFamilies(l);
}
function detailHtml(it) {
  const row = (k, v) => v ? '<dt>' + esc(t(k)) + '</dt><dd>' + v + '</dd>' : '';
  let h = '<div class="mdet"><dl class="dl">';
  if (it.params.length) h += row('d_what', paramTable(it.params));
  else if (it.what) h += row('d_what', esc(tx(it.what)));
  if (it.why) h += row('d_why', esc(tx(it.why)));
  if (it.whyNot) h += row('d_whynot', '<span class="c-caution">' + esc(tx(it.whyNot)) + '</span>');
  if (it.steps.length) h += row('gd_steps', '<ol style="margin:0;padding-left:18px">' + it.steps.map(s => '<li>' + esc(tx(s)) + '</li>').join('') + '</ol>');
  const ev = it.evidence;
  if (ev.level || ev.sources.length || ev.text) {
    const lv = ev.level && STR['ev_' + ev.level] ? t('ev_' + ev.level) : (ev.level ? String(ev.level) : '');
    h += row('d_evidence', esc(lv) + (ev.text ? (lv ? '. ' : '') + esc(tx(ev.text)) : '') + (ev.sources.length ? '<div style="margin-top:4px">' + ev.sources.map(s => '<a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(tx(s.title) || s.url) + ' ' + ic('ext') + '</a>').join('<br>') + '</div>' : ''));
  }
  if (it.links.length) h += row('gd_links', it.links.map(s => '<a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(tx(s.title) || s.url) + ' ' + ic('ext') + '</a>').join('<br>'));
  const e = it.expected;
  if (e && (isNum(e.low) || isNum(e.high) || e.text || e.note)) h += row('d_expected', '<span class="muted">○ ' + esc(isNum(e.low) || isNum(e.high) ? estText(e) + ' ' + metName(e.metric) : (e.text ? tx(e.text) : t('est_unq'))) + ' (' + esc(t('est_label')) + ')' + (e.note ? '. ' + esc(tx(e.note)) : '') + '</span>');
  const m = it.measured;
  let onpc;
  if (m && m.verdict && isNum(m.delta)) {
    const bits = [isNum(m.lo) && isNum(m.hi) ? t('meas_ci', fmtN(m.lo, 1), fmtN(m.hi, 1)) : '', isNum(m.noise) ? t('meas_noise', fmtN(m.noise, 1)) : '', isNum(m.nOn) ? t('meas_runs', m.nOn, m.nOff || m.nOn) : '', m.method ? tx(m.method) : '', m.when ? fmtDate(m.when) : ''].filter(Boolean);
    onpc = gainCell(it) + '<div class="small muted" style="margin:4px 0 2px">' + esc(bits.join(' · ')) + '</div><div class="dbar">' + deltaBar(m.delta, m.lo, m.hi, m.noise, m.verdict, 420) + '</div>';
  } else if (it.exact || (m && m.exact)) onpc = gainCell(it);
  else onpc = '<span class="muted">' + esc(t('meas_none')) + (it.measurable && STR['m_' + it.measurable] ? ' ' + esc(cap1(t('m_' + it.measurable))) + '.' : '') + '</span>';
  h += row('d_onpc', onpc);
  h += row('d_risk', riskMeter(it) + (it.risk.text ? ' <span class="muted">' + esc(tx(it.risk.text)) + '</span>' : ''));
  if (it.anticheat) h += row('d_anticheat', '<span class="c-caution">' + esc(tx(it.anticheat)) + '</span>');
  if (it.kind !== 'no' && it.kind !== 'guide') {
    const u = it.undo && STR['undo_' + it.undo] ? t('undo_' + it.undo) : (it.undo ? tx(it.undo) : t('undo_volt_backup'));
    h += row('d_undo', esc(u) + ' ' + esc(it.needs.reboot ? t('undo_reboot') : t('undo_noreboot')));
    h += row('d_conflicts', it.conflicts.length ? it.conflicts.map(c => esc(typeof c === 'string' ? (itemById(c) ? tx(itemById(c).title) : c) : tx(c.text || c))).join('<br>') : '<span class="muted">' + esc(t('no_conflicts')) + '</span>');
  }
  if (it.verify) h += row('gd_verify', '<span class="muted">' + esc(tx(it.verify)) + '</span>');
  h += '</dl><div class="det-act">';
  const sg = S.staged[it.id];
  if (it.kind === 'change' || it.kind === 'fix') {
    if (sg) h += btn(t('act_unstage'), 'stage', '', 'data-id="' + esc(it.id) + '"');
    else if (/applied|pending_reboot|drifted/.test(it.state)) h += btn(t('act_restore'), 'stage', '', 'data-id="' + esc(it.id) + '" data-mode="restore"', 'undo');
    else if (it.state !== 'at_target' && it.state !== 'na') h += btn(t('act_stage'), 'stage', 'primary', 'data-id="' + esc(it.id) + '"');
    if (/in_session|needs_game_capture/.test(it.measurable || '') && it.state !== 'na') h += btn(t('act_measure'), 'measureItem', '', 'data-id="' + esc(it.id) + '"', 'gauge');
  }
  if (it.kind === 'guide') h += btn(t('gd_measure'), 'go', '', 'data-to="#/medir/jogo"', 'gauge') + btn(t('gd_recheck'), 'scan', '', '', 'refresh');
  h += it.dismissed ? btn(t('act_undismiss'), 'undismiss', 'ghost', 'data-id="' + esc(it.id) + '"') : btn(t('act_dismiss'), 'dismiss', 'ghost', 'data-id="' + esc(it.id) + '"');
  if (it.dismissed) h += '<span class="small faint" style="align-self:center">' + esc(t('dismissed_on', fmtDate(it.dismissed.when))) + (it.dismissed.reason ? ': ' + esc(it.dismissed.reason) : '') + '</span>';
  return h + '</div></div>';
}
function mrowHtml(it, rank, child) {
  const g = glyphOf(it);
  const open = !!S.ui.open[it.id];
  let tags = '';
  if (it.experimental) tags += '<span class="tag caution">' + esc(t('experimental')) + '</span>';
  if (it.kind === 'no') tags += '<span class="tag line">' + esc(t('kind_no')) + '</span>';
  if (it.kind === 'fix') tags += '<span class="tag">' + esc(t('kind_fix')) + '</span>';
  if (it.legacy) tags += '<span class="tag">' + esc(t('legacy_tag')) + '</span>';
  const flags = [];
  if (it.needs.reboot) flags.push(t('needs_reboot'));
  if (it.needs.admin && limited()) flags.push(t('needs_admin'));
  const line2 = child ? (flags.length ? '<span class="flags">' + esc(flags.join(' · ')) + '</span>' : '') : (flags.length ? '<span class="flags">' + esc(flags.join(' · ')) + '</span> · ' : '') + esc(tx(it.kind === 'no' && it.whyNot ? it.whyNot : it.why));
  if (it.worse) tags += '<span class="tag loss">' + esc(t('g_worse')) + '</span>';
  return '<div class="mrow' + (child ? ' child' : '') + (open ? ' open' : '') + (it.state === 'na' ? ' na' : '') + '" tabindex="0" role="button" aria-expanded="' + open + '" data-row="' + esc(it.id) + '" data-act="toggleRow" data-id="' + esc(it.id) + '">' +
    '<div class="rk">' + (rank != null ? rank : '') + '</div>' +
    '<button class="glyph ' + g[1] + '" tabindex="-1" data-act="stage" data-id="' + esc(it.id) + '" title="' + esc(g[2]) + '">' + g[0] + '</button>' +
    '<div class="mname"><div class="t1"><span class="n">' + esc(tx(it.title)) + '</span>' + tags + '</div>' + (line2 ? '<div class="t2">' + line2 + '</div>' : '') + '</div>' +
    curCell(it) + gainCell(it) + riskMeter(it) + '</div>' + (open ? detailHtml(it) : '');
}
function guideRowHtml(it, idx) {
  const open = !!S.ui.open[it.id];
  const flags = [];
  if (it.needs.reboot) flags.push(t('needs_reboot'));
  return '<div class="mrow' + (open ? ' open' : '') + '" tabindex="0" role="button" aria-expanded="' + open + '" data-row="' + esc(it.id) + '" data-act="toggleRow" data-id="' + esc(it.id) + '">' +
    '<div class="rk">' + (idx || '') + '</div><span class="glyph dim">' + ic(open ? 'chevd' : 'chev') + '</span>' +
    '<div class="mname"><div class="t1"><span class="n">' + esc(tx(it.title)) + '</span>' + (it.experimental ? '<span class="tag caution">' + esc(t('experimental')) + '</span>' : '') + '</div><div class="t2">' + (flags.length ? '<span class="flags">' + esc(flags.join(' · ')) + '</span> · ' : '') + esc(tx(it.why)) + '</div></div>' +
    '<div class="cur muted">' + esc(tx(it.cost) || '') + '</div>' + gainCell(it) + riskMeter(it) + '</div>' + (open ? detailHtml(it) : '');
}
function listHtml() {
  const tab = S.route.tab;
  if (S.catalog == null) return skel(6);
  if (S.catalog._err) return emptyState(t('empty_catalog'), btn(t('fl_verify_btn'), 'scan', 'primary'));
  const l = listFor(tab);
  if (!l.length) return emptyState(tab === 'rec' ? t('empty_rec') : tab === 'dispensadas' ? t('empty_dismissed') : tab === 'guias' ? t('gd_none') : t('empty_list'));
  let h = '<div class="mhead"><span class="rk">#</span><span>VOLT</span><span>' + esc(tab === 'guias' ? t('tab_guias') : t('col_change')) + '</span><span>' + esc(tab === 'guias' ? t('cost') : t('col_now')) + '</span><span>' + esc(t('col_pc')) + '</span><span>' + esc(t('col_risk')) + '</span></div>';
  l.forEach((it, i) => { h += tab === 'guias' ? guideRowHtml(it, i + 1) : it.isGroup ? groupRowHtml(it, tab === 'rec' ? i + 1 : null) : mrowHtml(it, tab === 'rec' ? i + 1 : null); });
  return h;
}
function famStats(g) {
  const c = g.children;
  const st = {n: c.length, on: 0, target: 0, pend: 0, apply: 0, restore: 0, na: 0, risk: 0};
  c.forEach(i => {
    if (/applied|pending_reboot/.test(i.state)) st.on++; else if (i.state === 'at_target') st.target++; else if (i.state === 'na') st.na++; else st.pend++;
    if (S.staged[i.id] === 'apply') st.apply++; else if (S.staged[i.id] === 'restore') st.restore++;
    st.risk = Math.max(st.risk, i.riskLv);
  });
  return st;
}
function groupRowHtml(g, rank) {
  const s = famStats(g);
  const open = !!S.ui.open[g.id];
  let gl = ['[ ]', ''];
  if (s.apply) gl = ['[+]', 'stg']; else if (s.restore) gl = ['[-]', 'stg'];
  else if (s.on === s.n) gl = ['[x]', 'on']; else if (s.on + s.target + s.na === s.n) gl = [s.on ? '[x]' : '[=]', s.on ? 'on' : 'dim']; else if (s.on) gl = ['[/]', ''];
  const c0 = g.children[0];
  const meta = [t('fam_count', s.on + s.target, s.n)];
  if (s.apply || s.restore) meta.push(t('fam_marked', s.apply + s.restore));
  const rl = s.risk;
  let h = '<div class="mrow grp' + (open ? ' open' : '') + '" tabindex="0" role="button" aria-expanded="' + open + '" data-row="' + esc(g.id) + '" data-act="toggleRow" data-id="' + esc(g.id) + '">' +
    '<div class="rk">' + (rank != null ? rank : '') + '</div><button class="glyph ' + gl[1] + '" tabindex="-1" data-act="stage" data-id="' + esc(g.id) + '">' + gl[0] + '</button>' +
    '<div class="mname"><div class="t1">' + ic(open ? 'chevd' : 'chev') + '<span class="n">' + esc(famLabel(g.family, s.n)) + '</span></div><div class="t2">' + esc(tx(c0.why)) + '</div></div>' +
    '<div class="cur">' + esc(meta.join(' · ')) + '</div>' + gainCell(c0) + '<span class="risk l' + rl + '"><span class="meter l' + rl + '"><i></i><i></i><i></i></span>' + esc(t('risk_' + ['none', 'low', 'medium', 'high'][rl])) + '</span></div>';
  if (open) {
    h += '<div class="famkids"><div class="famact">' + btn(t('fam_all'), 'famStage', 'sm', 'data-f="' + esc(g.family) + '" data-v="apply"') + btn(t('fam_none'), 'famStage', 'sm ghost', 'data-f="' + esc(g.family) + '" data-v=""') + '</div>';
    g.children.forEach(c => { h += mrowHtml(c, null, true); });
    h += '</div>';
  }
  return h;
}
function gamesHtml() {
  const gs = listOf(S.games, 'games');
  if (S.games == null) return '<section class="panel">' + skel(6) + '</section>';
  if (!gs.length) return '<section class="panel">' + emptyState(t('g_none')) + '</section>';
  const prefOf = g => +first(g.pref, g.gpu_pref, 0) || 0;
  const pinned = gs.filter(g => prefOf(g) === 2).length;
  const cap = obj(obj(S.games).fps_cap);
  const pend = famChildren('game_gpu_pref').filter(i => /original|drifted|partial|unknown/.test(i.state)).length;
  let h = '<section class="panel"><div class="ptitle">' + esc(t('g_title')) + '<span class="sp"><span class="num">' + esc(t('g_count', pinned, gs.length)) + '</span>' +
    (isNum(cap.cap) ? '<span>' + esc(t('g_cap', cap.cap, first(cap.refresh, obj(S.games).hz, '?'))) + '</span>' : '') +
    (pend ? btn(t('g_pin_all'), 'stagePin', 'sm') : '') + '</span></div><p class="note" style="margin-bottom:12px">' + esc(t('g_note')) + '</p>';
  h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('g_name')) + '</th><th>' + esc(t('g_store')) + '</th><th>' + esc(t('g_origin')) + '</th><th>' + esc(t('g_gpu')) + '</th></tr></thead><tbody>';
  gs.slice().sort((a, b) => (b.running ? 1 : 0) - (a.running ? 1 : 0) || String(a.name).localeCompare(String(b.name))).forEach(g => {
    const pref = prefOf(g);
    const origin = g.set_by === 'legacy_v2' || g.legacy_v2 || g.legacy ? t('or_volt2') : g.set_by === 'volt' || g.changed_by_volt ? t('or_volt') : g.set_by === 'user' ? t('or_user') : t('or_windows');
    const adv = arr(g.advice).map(a => tx(a)).join(' ');
    h += '<tr><td>' + esc(g.name) + (g.running ? ' <span class="tag accent">' + esc(t('g_running')) + '</span>' : '') + '<div class="mono small faint ell" style="max-width:520px" title="' + esc(g.exe || '') + '">' + esc(g.exe || '') + '</div>' + (adv ? '<div class="small muted" style="max-width:620px">' + esc(adv) + '</div>' : '') + '</td><td>' + esc(g.source || '') + '</td><td>' + esc(origin) + '</td>' +
      '<td><select data-act="gpuPref" data-id="' + esc(g.id || g.exe) + '" aria-label="' + esc(t('g_gpu')) + '">' + [[0, t('g_win')], [1, t('g_save')], [2, t('g_perf')]].map(o => '<option value="' + o[0] + '"' + (pref === o[0] ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('') + '</select></td></tr>';
  });
  return h + '</tbody></table></div></section>';
}
PAGES.otimizar = function () {
  const tab = S.route.tab;
  const its = items();
  const counts = {rec: listFor('rec').length, aplicadas: its.filter(i => /applied|pending_reboot|drifted/.test(i.state)).length, todas: its.filter(i => i.kind !== 'guide' && !i.dismissed).length,
    jogos: S.games ? listOf(S.games, 'games').length : null, guias: guideItems().filter(i => !i.dismissed).length, dispensadas: its.filter(i => i.dismissed).length};
  if (S.ui.area || S.ui.q) { counts.rec = null; }
  if (!counts.dispensadas && tab !== 'dispensadas') counts.dispensadas = -1;
  let h = '<div class="page">' + pageHead(t('nav_otimizar'), '') + tabsHtml('otimizar', counts);
  if (tab === 'jogos') return h + gamesHtml() + '</div>';
  if (tab !== 'guias' && tab !== 'dispensadas') {
    h += '<div class="toolbar"><span class="lbl">' + esc(t('profiles')) + '</span><div class="row">' +
      ['original'].concat(profileList().map(p => p.id)).map(p => '<button class="btn sm' + (S.profile === p ? ' primary' : '') + '" data-act="profile" data-v="' + esc(p) + '" title="' + esc(profLabel(p, true)) + '">' + esc(profLabel(p)) + '</button>').join('') + '</div><span class="spacer"></span>' +
      '<label class="search">' + ic('search') + '<input type="text" id="q" data-fid="q" placeholder="' + esc(t('search_ph')) + '" value="' + esc(S.ui.q) + '" autocomplete="off"><kbd>/</kbd></label></div>';
    const areas = [];
    its.forEach(i => { if (i.kind !== 'guide' && !i.dismissed && areas.indexOf(i.area) < 0) areas.push(i.area); });
    h += '<div class="chips" style="margin-bottom:4px"><button class="chip' + (!S.ui.area ? ' on' : '') + '" data-act="area" data-v="">' + esc(t('area_all')) + '</button>' +
      areas.map(a => '<button class="chip' + (S.ui.area === a ? ' on' : '') + '" data-act="area" data-v="' + esc(a) + '">' + esc(STR['area_' + a] ? t('area_' + a) : a) + '</button>').join('') + '</div>';
    h += '<div class="legend">' + [['[ ]', 'lg_orig'], ['[x]', 'lg_on'], ['[=]', 'lg_target'], ['[+]', 'lg_apply'], ['[-]', 'lg_restore'], ['[!]', 'lg_drift'], ['[~]', 'lg_wait']].map(x => '<span><b>' + x[0] + '</b>' + esc(t(x[1])) + '</span>').join('') + '</div>';
  }
  h += '<div class="mlist" id="mlist">' + listHtml() + '</div>';
  h += '<div class="keys"><span><kbd>↑</kbd><kbd>↓</kbd>' + esc(t('k_move')) + '</span><span><kbd>Espaço</kbd>' + esc(t('k_space')) + '</span><span><kbd>Enter</kbd>' + esc(t('k_enter')) + '</span><span><kbd>m</kbd>' + esc(t('k_m')) + '</span><span><kbd>/</kbd>' + esc(t('k_search')) + '</span><span><kbd>Esc</kbd>' + esc(t('k_esc')) + '</span></div>';
  return h + '</div>';
};
const PROFILES_FALLBACK = [{id: 'competitive', label: P('Competitivo (máximo FPS, menor latência)', 'Competitive (max FPS, lowest latency)')},
  {id: 'balanced', label: P('Equilibrado', 'Balanced')}, {id: 'quiet', label: P('Silencioso', 'Quiet')}];
function profileList() { const l = arr(obj(S.plan).profiles).filter(p => p && p.id); return l.length ? l : PROFILES_FALLBACK; }
function profLabel(id, full) {
  if (id === 'original') return t('prof_original');
  const p = profileList().filter(x => x.id === id)[0];
  const s = p ? tx(p.label) : id;
  return full ? s : s.replace(/\s*\(.*$/, '');
}
function stagedLists() {
  const a = [], r = [];
  Object.keys(S.staged).forEach(id => { const it = itemById(id); if (!it) return; (S.staged[id] === 'restore' ? r : a).push(it); });
  return {apply: a, restore: r};
}
function renderStageBar() {
  let el = $('#stagebar');
  const sl = stagedLists();
  const n = sl.apply.length + sl.restore.length;
  if (!n || S.route.page !== 'otimizar') { if (el) el.remove(); return; }
  if (!el) { el = document.createElement('div'); el.id = 'stagebar'; el.className = 'stagebar'; document.body.appendChild(el); }
  const rb = sl.apply.concat(sl.restore).filter(i => i.needs.reboot).length;
  el.innerHTML = '<span><b>' + esc(t('stage_bar', sl.apply.length, sl.restore.length)) + '</b>' + (rb ? ' <span class="c-caution">' + esc(t('stage_flags', rb)) + '</span>' : '') + '</span><span class="spacer"></span>' +
    btn(t('stage_clear'), 'clearStage', 'ghost sm') + btn(t('stage_review', n), 'planSheet', 'primary');
}

// ---------- modal infrastructure + plan sheet ----------
let MODAL_RESOLVE = null;
function openModal(html, onClose) {
  const m = $('#modal');
  m.innerHTML = html;
  m.classList.add('open');
  m._onClose = onClose || null;
  const f = m.querySelector('[data-autofocus]') || m.querySelector('.btn.primary') || m.querySelector('button');
  if (f) setTimeout(() => f.focus(), 30);
}
function closeModal(val) {
  const m = $('#modal');
  if (!m.classList.contains('open')) return;
  m.classList.remove('open');
  m.innerHTML = '';
  const r = MODAL_RESOLVE; MODAL_RESOLVE = null;
  if (r) r(val);
  if (m._onClose) { const c = m._onClose; m._onClose = null; c(val); }
}
function confirmBox(title, bodyHtml, okLabel, danger, extraHtml) {
  return new Promise(res => {
    openModal('<div class="sheet"><div class="sh-h"><div><h2>' + esc(title) + '</h2></div><span class="spacer"></span><button class="icbtn" data-act="modalClose" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button></div>' +
      '<div class="sh-b" style="padding-top:14px"><div class="prose">' + bodyHtml + '</div>' + (extraHtml || '') + '</div><div class="sh-f"><div class="row end"><button class="btn" data-act="modalClose">' + esc(t('cancel')) + '</button>' +
      '<button class="btn ' + (danger ? 'danger' : 'primary') + '" data-act="modalOk" data-autofocus>' + esc(okLabel || t('confirm')) + '</button></div></div></div>');
    MODAL_RESOLVE = res;
  });
}
function planSheetHtml() {
  const sl = stagedLists();
  const n = sl.apply.length + sl.restore.length;
  const rp = obj(obj(S.plan).restore_point || obj(S.st).restore_point);
  if (rp.enabled == null && obj(S.settings).auto_restore_point === false) rp.unchecked = true;
  let h = '<div class="sheet wide"><div class="sh-h"><div><h2>' + esc(t('ps_title')) + '</h2><div class="sub">' + esc(t('ps_sub')) + (S.profile ? ' ' + esc(t('ps_profile', profLabel(S.profile))) : '') + '</div></div><span class="spacer"></span><button class="icbtn" data-act="modalClose" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button></div><div class="sh-b">';
  if (!n) h += '<p class="muted" style="padding:16px 0">' + esc(t('ps_empty')) + '</p>';
  const line = (it, mode) => {
    const fl = [];
    if (it.needs.reboot) fl.push(t('needs_reboot'));
    if (it.needs.admin && limited()) fl.push(t('needs_admin'));
    let ps = '';
    if (it.params.length) ps = paramTable(it.params, mode === 'restore' ? 'restore' : 'sheet');
    else if (it.now || it.goal) ps = '<div class="cur" style="margin:4px 0 2px 28px">' + (mode === 'restore' ? esc(tx(it.goal)) + '<span class="a">→</span><span class="to">' + esc(tx(it.now) || t('p_orig')) + '</span>' : esc(tx(it.now)) + '<span class="a">→</span><span class="to">' + esc(tx(it.goal)) + '</span>') + '</div>';
    return '<div class="pl"><div class="h"><span class="g">' + (mode === 'restore' ? '[-]' : '[+]') + '</span><span class="t">' + esc(tx(it.title)) + '</span>' + (it.experimental ? '<span class="tag caution">' + esc(t('experimental')) + '</span>' : '') + '<span class="f">' + esc(fl.join(' · ')) + '</span></div>' + ps + (mode === 'restore' ? '' : gainCell(it)) + '</div>';
  };
  const famLine = (g, mode) => {
    const names = g.children.map(c => tx(c.title));
    return '<div class="pl"><div class="h"><span class="g">' + (mode === 'restore' ? '[-]' : '[+]') + '</span><span class="t">' + esc(famLabel(g.family, g.children.length)) + '</span><span class="f">' + esc(g.children.some(c => c.needs.reboot) ? t('needs_reboot') : '') + '</span></div>' +
      '<div class="small muted" style="margin:4px 0 0 28px">' + esc(names.slice(0, 6).join(', ') + (names.length > 6 ? ', ' + t('fam_more', names.length - 6) : '')) + '</div>' + (mode === 'restore' ? '' : gainCell(g.children[0])) + '</div>';
  };
  const block = (list, mode) => groupFamilies(list).forEach(x => { h += x.isGroup && x.children.length > 1 ? famLine(x, mode) : line(x.isGroup ? x.children[0] : x, mode); });
  if (sl.apply.length) { h += '<div class="pl-grp">' + esc(t('ps_apply_grp', sl.apply.length)) + '</div>'; block(sl.apply, 'apply'); }
  if (sl.restore.length) { h += '<div class="pl-grp">' + esc(t('ps_restore_grp', sl.restore.length)) + '</div>'; block(sl.restore, 'restore'); }
  h += '</div><div class="sh-f">';
  const rb = sl.apply.concat(sl.restore).filter(i => i.needs.reboot).length;
  const adm = sl.apply.concat(sl.restore).filter(i => i.needs.admin).length;
  h += '<label class="chk"><input type="checkbox" id="ps-rp"' + (rp.enabled === false ? ' disabled' : rp.unchecked ? '' : ' checked') + '> ' + esc(t('ps_rp')) + '</label>';
  h += '<p class="small faint">' + esc(t('ps_rp_note')) + (rp.last ? ' ' + esc(t('ps_rp_last', fmtDate(rp.last))) : '') + (rp.note ? ' ' + esc(tx(rp.note)) : '') + '</p>';
  if (limited() && adm) h += '<p class="small c-caution">' + esc(t('ps_limited', adm, n)) + '</p>';
  h += '<div class="row">' + (rb ? '<span class="small c-caution">' + esc(t('ps_reboot', rb)) + '</span>' : '') + '<span class="spacer"></span><button class="btn" data-act="modalClose">' + esc(t('cancel')) + '</button>' +
    '<button class="btn primary" data-act="planApply"' + (n ? '' : ' disabled') + '>' + esc(n === 1 ? t('ps_btn_one') : t('ps_btn', n)) + '</button></div></div></div>';
  return h;
}

// ---------- strings: measure, clean, report, settings, keyboard ----------
addStr({
  ps_profile: P('Perfil: {0}.', 'Profile: {0}.'), kb_title: P('Atalhos', 'Shortcuts'), kb_pages: P('Ir para a página', 'Go to page'),
  kb_search: P('Buscar no catálogo', 'Search the catalog'), kb_help: P('Mostrar atalhos', 'Show shortcuts'), kb_esc: P('Fechar janela, gaveta ou detalhe', 'Close dialog, drawer or detail'),
  kb_list: P('Na lista: mover, marcar, abrir, medir', 'In the list: move, mark, open, measure'),
  scan_sent: P('Verificação na fila.', 'Check queued.'),
  tab_comparar: P('Comparar', 'Compare'), tab_jogo: P('Jogo', 'Game'), tab_rapido: P('Teste rápido', 'Quick test'), tab_rede: P('Rede', 'Network'),
  tab_estabilidade: P('Estabilidade', 'Stability'), tab_historico: P('Histórico', 'History'),
  lab_results: P('Testes A/B', 'A/B tests'),
  lab_none: P('Nenhum teste A/B ainda. Escolha uma mudança abaixo: o VOLT mede com ela ligada e desligada, alternando a ordem (ABBA), e só chama de ganho o que passa do ruído.', 'No A/B test yet. Pick a change below: VOLT measures it on and off, alternating the order (ABBA), and only calls a gain what clears the noise.'),
  lab_protocol: P('Teste', 'Test'), lab_order: P('ordem', 'order'), lab_cond: P('Condições', 'Conditions'),
  cond_ac: P('na tomada', 'on AC'), cond_bat: P('na bateria', 'on battery'), cond_bg: P('CPU antes {0}%', 'CPU before {0}%'), cond_temp: P('início {0} °C', 'start {0} °C'), cond_scene: P('mesma cena', 'same scene'),
  col_metric: P('Métrica', 'Metric'), col_orig: P('Original', 'Original'), col_volt: P('VOLT', 'VOLT'), col_diff: P('Diferença', 'Difference'),
  col_noise: P('Ruído', 'Noise'), col_verdict: P('Veredito', 'Verdict'),
  v_gain: P('ganho', 'gain'), v_loss: P('piora', 'loss'), v_no_effect: P('sem diferença medível', 'no measurable difference'), v_inconclusive: P('inconclusivo', 'inconclusive'),
  lab_runs: P('Rodadas na ordem em que rodaram', 'Runs in the order they ran'),
  lab_legend: P('Faixa hachurada = ruído medido. Ponto = diferença mediana. Barra = intervalo de 95%.', 'Hatched band = measured noise. Dot = median difference. Bar = 95% interval.'),
  lab_revert: P('Voltar ao original', 'Back to original'), lab_again: P('Medir de novo', 'Measure again'),
  lab_new: P('Novo teste ligado x desligado', 'New on vs off test'), lab_target: P('Mudança', 'Change'), lab_work: P('Carga', 'Workload'),
  w_cpu_sustained: P('CPU sustentada (60 s por rodada)', 'Sustained CPU (60 s per run)'), w_synthetic: P('Teste rápido sintético (45 s)', 'Synthetic quick test (45 s)'),
  w_game: P('Captura de jogo (você joga)', 'Game capture (you play)'), lab_rounds: P('Blocos ABBA', 'ABBA blocks'),
  lab_eta: P('Cerca de {0} min, com 3 min de aquecimento. {1} rodadas no total.', 'About {0} min, including a 3 min warm-up. {1} runs in total.'),
  lab_start: P('Iniciar teste A/B', 'Start A/B test'), pre_title: P('Antes de medir', 'Before measuring'), pre_ac: P('Na tomada', 'On AC'),
  pre_jobs: P('Nenhuma outra tarefa rodando', 'No other task running'), pre_bg: P('CPU em segundo plano abaixo de 10%', 'Background CPU below 10%'),
  pre_anyway: P('Dá para medir mesmo assim; o resultado fica marcado com a condição que falhou.', 'You can measure anyway; the result is tagged with the failed condition.'),
  lab_no_target: P('Nenhuma mudança mensurável neste PC agora.', 'No measurable change on this PC right now.'), lab_sent: P('Teste A/B na fila.', 'A/B test queued.'),
  lab_rule: P('Abaixo do ruído deste teste o VOLT diz "sem diferença medível", nunca ganho.', 'Below the noise of this test VOLT says "no measurable difference", never a gain.'),
  cap_title: P('Capturar um jogo', 'Capture a game'), cap_proc: P('Processo', 'Process'), cap_other: P('Outro processo (.exe)', 'Other process (.exe)'),
  cap_secs: P('Duração', 'Duration'), cap_cd: P('Contagem de 10 s para voltar ao jogo', '10 s countdown to switch back to the game'),
  cap_label: P('Rótulo', 'Label'), cap_btn: P('Capturar {0} s', 'Capture {0} s'), cap_proc_none: P('Escolha um processo.', 'Pick a process.'),
  cap_tip: P('CS2: o mapa de benchmark da oficina foi removido. Use uma demo sua com +timedemoquit, ou capture enquanto joga sempre a mesma situação.', 'CS2: the workshop benchmark map was removed. Use your own demo with +timedemoquit, or capture while playing the same situation every time.'),
  cap_pm_missing: P('PresentMon não encontrado. Sem ele não há captura de jogo. Veja Configurações > Ferramentas.', 'PresentMon not found. Without it there is no game capture. See Settings > Tools.'),
  cap_pm_ok: P('Captura com {0} {1}.', 'Capturing with {0} {1}.'), cap_label_auto: P('VOLT: {0} mudanças ativas', 'VOLT: {0} changes active'),
  imp_title: P('Importar CSV', 'Import CSV'), imp_body: P('Arquivos do PresentMon, CapFrameX ou FrameView. Cole o caminho completo.', 'Files from PresentMon, CapFrameX or FrameView. Paste the full path.'),
  imp_btn: P('Importar', 'Import'), imp_sent: P('Importação na fila.', 'Import queued.'),
  cap_last: P('Capturas', 'Captures'), cap_none: P('Nenhuma captura ainda.', 'No capture yet.'),
  m_avg: P('FPS médio', 'Average FPS'), m_low1_avg: P('1% low (média dos 1% mais lentos)', '1% low (average of slowest 1%)'), m_low1_pct: P('1% low (percentil 99)', '1% low (99th percentile)'),
  m_low01: P('0,1% low (média)', '0.1% low (average)'), m_ft: P('Tempo de quadro p99', 'Frame time p99'), m_stutter: P('Engasgos', 'Stutter'),
  m_frames: P('Quadros', 'Frames'), m_secs: P('Duração', 'Duration'), ft_chart: P('Tempo de quadro (ms). Tracejado = p99.', 'Frame time (ms). Dashed = p99.'),
  cap_sent: P('Captura na fila. Volte para o jogo.', 'Capture queued. Switch back to the game.'),
  col_when: P('Quando', 'When'), col_label: P('Rótulo', 'Label'), col_game: P('Jogo', 'Game'), col_type: P('Tipo', 'Type'), col_result: P('Resultado principal', 'Main result'),
  qt_title: P('Teste rápido sintético', 'Synthetic quick test'),
  qt_body: P('Mede CPU, cópia de memória, disco e precisão do timer em cerca de 45 s. Serve para comparar o PC com ele mesmo ao longo do tempo, não com outros PCs.', 'Measures CPU, memory copy, disk and timer precision in about 45 s. It compares the PC with itself over time, not with other PCs.'),
  qt_btn: P('Rodar teste rápido', 'Run quick test'), qt_none: P('Nenhum teste rápido ainda.', 'No quick test yet.'), qt_sent: P('Teste rápido na fila.', 'Quick test queued.'),
  col_test: P('Teste', 'Test'), qt_now: P('Agora', 'Now'), qt_ref: P('Referência ({0})', 'Baseline ({0})'), qt_note: P('Observação', 'Note'),
  q_cpu1: P('CPU, 1 núcleo', 'CPU, 1 core'), q_cpun: P('CPU, todos os núcleos', 'CPU, all cores'), q_copy: P('Cópia de memória (Python)', 'Memory copy (Python)'),
  q_dr: P('Disco, leitura', 'Disk, read'), q_dw: P('Disco, escrita', 'Disk, write'), q_tm: P('Timer: Sleep(1) médio', 'Timer: Sleep(1) mean'),
  q_tp: P('Timer: Sleep(1) p99', 'Timer: Sleep(1) p99'), q_tr: P('Resolução do timer', 'Timer resolution'), qt_pts: P('pts', 'pts'),
  n_copy: P('não é a banda da RAM', 'not RAM bandwidth'), n_cached: P('com cache do Windows', 'with Windows cache'), n_lower: P('menor é melhor', 'lower is better'),
  qt_single: P('Uma rodada contra a referência, sem faixa de ruído: diferenças pequenas não querem dizer nada. Para decidir se uma mudança ajuda, use Comparar.', 'One run against the baseline, no noise band: small differences mean nothing. To decide whether a change helps, use Compare.'),
  net_title: P('Teste de rede', 'Network test'),
  net_body: P('Ping até o roteador e até os servidores da Valve (CS2 e Deadlock), mais bufferbloat: quanto a latência sobe quando a internet está ocupada. Leva cerca de 40 s e baixa até 2 GB.', 'Ping to the router and to Valve servers (CS2 and Deadlock), plus bufferbloat: how much latency rises while the connection is busy. Takes about 40 s and downloads up to 2 GB.'),
  net_btn: P('Testar rede', 'Test network'), net_none: P('Nenhum teste de rede ainda.', 'No network test yet.'), net_sent: P('Teste de rede na fila.', 'Network test queued.'),
  net_gw: P('Roteador', 'Router'), net_conn: P('Conexão', 'Connection'), net_wired: P('Cabo', 'Wired'), net_wifi: P('Wi-Fi', 'Wi-Fi'), net_bb: P('Bufferbloat', 'Bufferbloat'),
  net_relays: P('Servidores da Valve (relays SDR)', 'Valve servers (SDR relays)'), net_home: P('mais perto', 'closest'),
  avg: P('média', 'avg'), jitter: P('jitter', 'jitter'), loss: P('perda', 'loss'), net_idle: P('Parado', 'Idle'), net_down: P('Baixando', 'Downloading'), net_up: P('Enviando', 'Uploading'),
  net_added: P('+{0} ms sob carga', '+{0} ms under load'), net_lat: P('latência', 'latency'),
  net_bb_advice: P('A latência sobe muito quando alguém baixa ou envia algo. A correção é SQM (Smart Queue Management) no roteador; o Windows não resolve isso.', 'Latency rises a lot when something downloads or uploads. The fix is SQM (Smart Queue Management) on the router; Windows cannot fix this.'),
  net_bb_ok: P('Latência estável sob carga.', 'Latency stays stable under load.'), net_grade: P('Nota', 'Grade'), net_incomplete: P('incompleto', 'incomplete'),
  stb_title: P('Teste de estabilidade', 'Stability test'), stb_kind: P('Componente', 'Component'), k_cpu: P('CPU', 'CPU'), k_ram: P('RAM', 'RAM'), k_gpu: P('GPU', 'GPU'), k_combo: P('CPU + GPU', 'CPU + GPU'),
  stb_dur: P('Duração', 'Duration'), stb_start: P('Iniciar teste de {0}', 'Start {0} test'), stb_sent: P('Teste de estabilidade na fila.', 'Stability test queued.'),
  stb_body: P('Carga pesada com verificação dos resultados: erro de cálculo ou de memória aparece como erro, não como travamento silencioso.', 'Heavy load with result verification: a calculation or memory error shows up as an error, not a silent crash.'),
  stb_gpu_title: P('Teste de GPU', 'GPU test'),
  stb_gpu_body: P('Abre uma janela com carga WebGL2 pesada e confere cada quadro fora da tela, então diferença de imagem é erro de verdade. Deixe a janela em primeiro plano; a telemetria aparece aqui.', 'Opens a window with a heavy WebGL2 load and checks every frame off screen, so an image difference is a real error. Keep the window in front; telemetry shows here.'),
  stb_gpu_btn: P('Abrir teste de GPU', 'Open GPU test'), stb_live: P('Telemetria ao vivo', 'Live telemetry'),
  stb_live_idle: P('Uma amostra por segundo enquanto esta aba está aberta.', 'One sample per second while this tab is open.'),
  tl_cpu_clk: P('CPU, clock efetivo', 'CPU, effective clock'), tl_cpu_use: P('CPU, uso', 'CPU, usage'), tl_ram: P('RAM em uso', 'RAM in use'),
  tl_gpu_clk: P('GPU, clock', 'GPU, clock'), tl_gpu_pw: P('GPU, potência (tracejado = limite)', 'GPU, power (dashed = limit)'), tl_gpu_t: P('GPU, temperatura', 'GPU, temperature'),
  stb_hist: P('Resultados anteriores', 'Previous results'), stb_none: P('Nenhum teste de estabilidade ainda.', 'No stability test yet.'),
  stv_pass: P('sem erros', 'no errors'), stv_fail: P('erros encontrados', 'errors found'), stv_ok: P('ok', 'ok'), stv_power_step: P('degrau de potência', 'power step'),
  stv_throttle: P('limitação térmica', 'thermal limit'), stv_light: P('carga leve, refazer', 'light load, redo'), stv_heavy: P('queda sustentada', 'sustained drop'),
  hist_title: P('Histórico de medições', 'Measurement history'), ty_synthetic: P('Teste rápido', 'Quick test'), ty_capture: P('Captura', 'Capture'),
  ty_import: P('Importado', 'Imported'), ty_ab: P('A/B', 'A/B'), ty_stress: P('Estabilidade', 'Stability'), hist_none: P('Nada medido ainda.', 'Nothing measured yet.'),
  tab_arquivos: P('Arquivos', 'Files'), tab_inicializacao: P('Inicialização', 'Startup'), tab_programas: P('Programas', 'Programs'), tab_disco: P('Disco', 'Disk'),
  cl_title: P('Arquivos temporários e caches', 'Temporary files and caches'), cl_body: P('A análise só lê. Nada é apagado sem você confirmar.', 'Analysis only reads. Nothing is deleted until you confirm.'),
  cl_analyze: P('Analisar', 'Analyze'), cl_reanalyze: P('Analisar de novo', 'Analyze again'),
  cl_none: P('Clique em Analisar para ver quanto espaço dá para liberar e de onde.', 'Click Analyze to see how much space can be freed and from where.'),
  cl_col_item: P('Item', 'Item'), cl_col_files: P('Arquivos', 'Files'), cl_col_size: P('Tamanho', 'Size'), cl_admin: P('pede administrador', 'needs administrator'),
  cl_running: P('feche {0} antes', 'close {0} first'), cl_recycle_note: P('Nunca vem marcada. Esvaziar não tem volta.', 'Never pre-selected. Emptying cannot be undone.'),
  cl_sel: P('Selecionado: {0} em {1} itens.', 'Selected: {0} in {1} items.'), cl_run: P('Limpar selecionados', 'Clean selected'),
  cl_conf_title: P('Apagar {0}?', 'Delete {0}?'), cl_conf_body: P('Os arquivos selecionados são apagados de vez (não vão para a Lixeira). Arquivos em uso são pulados.', 'Selected files are deleted for good (they do not go to the Recycle Bin). Files in use are skipped.'),
  cl_conf_recycle: P('Inclui esvaziar a Lixeira ({0}). Isso não tem volta.', 'Includes emptying the Recycle Bin ({0}). This cannot be undone.'),
  cl_conf_btn: P('Apagar {0}', 'Delete {0}'), cl_sent: P('Limpeza na fila.', 'Cleanup queued.'), cl_total: P('Encontrado: {0}', 'Found: {0}'),
  cl_grp_system: P('Windows', 'Windows'), cl_grp_browser: P('Navegadores', 'Browsers'), cl_grp_apps: P('Aplicativos', 'Apps'), cl_grp_dev: P('Desenvolvimento', 'Development'),
  cl_grp_recycle: P('Lixeira', 'Recycle Bin'), cl_grp_other: P('Outros', 'Other'), cl_analyzed: P('analisado {0}', 'analyzed {0}'),
  su_title: P('Programas que iniciam com o Windows', 'Programs that start with Windows'),
  su_rule: P('Regra sua: manter Epic, CurseForge, HyperX NGenuity e Teams fora da inicialização. O VOLT avisa se algum voltar.', 'Your rule: keep Epic, CurseForge, HyperX NGenuity and Teams out of startup. VOLT warns if any comes back.'),
  su_col_name: P('Nome', 'Name'), su_col_on: P('Inicia com o Windows', 'Starts with Windows'), su_col_src: P('Fonte', 'Source'), su_col_mem: P('Memória agora', 'Memory now'),
  su_col_verdict: P('Veredito', 'Verdict'), su_enabled: P('Habilitado', 'Enabled'), su_disabled: P('Desabilitado', 'Disabled'), su_keep_off: P('manter desligado (sua regra)', 'keep off (your rule)'),
  su_rule_broken: P('voltou a ligar', 'turned back on'), su_v_off: P('pode desligar', 'can be turned off'), su_v_keep: P('manter', 'keep'), su_v_system: P('sistema', 'system'),
  su_none: P('Nenhum programa de inicialização encontrado.', 'No startup program found.'), su_ok: P('Inicialização atualizada.', 'Startup updated.'), su_count: P('{0} habilitados de {1}', '{0} enabled of {1}'),
  pg_title: P('Programas instalados', 'Installed programs'), pg_store: P('Apps da Microsoft Store', 'Microsoft Store apps'), pg_col_pub: P('Editor', 'Publisher'),
  pg_col_ver: P('Versão', 'Version'), pg_col_size: P('Tamanho', 'Size'), pg_col_date: P('Instalado', 'Installed'), pg_uninstall: P('Desinstalar', 'Uninstall'),
  pg_v_off: P('pode remover', 'can remove'), pg_v_keep: P('manter', 'keep'), pg_conf_title: P('Desinstalar {0}?', 'Uninstall {0}?'),
  pg_conf_body: P('O desinstalador do próprio programa vai abrir. Siga as telas dele. O VOLT não força nada.', 'The program\u2019s own uninstaller opens. Follow its screens. VOLT forces nothing.'),
  pg_none: P('Nenhum programa na lista.', 'No program in the list.'), pg_sent: P('Desinstalação iniciada.', 'Uninstall started.'),
  pg_note: P('"Pode remover" vem da pesquisa de bloatware para o seu notebook HP. O resto fica como está.', '"Can remove" comes from the bloatware research for your HP laptop. Everything else stays as it is.'),
  dk_title: P('Unidades', 'Drives'), dk_used: P('usado', 'used'), dk_free: P('livre', 'free'), dk_health: P('Saúde', 'Health'), dk_temp: P('Temperatura', 'Temperature'),
  dk_wear: P('Desgaste', 'Wear'), dk_an: P('O que ocupa espaço em {0}', 'What uses space on {0}'), dk_an_btn: P('Analisar', 'Analyze'),
  dk_hib: P('Arquivo de hibernação', 'Hibernation file'), dk_hib_hint: P('O modo reduzido libera a maior parte e mantém a inicialização rápida.', 'Reduced mode frees most of it and keeps Fast Startup.'),
  dk_none: P('Sem dados de disco.', 'No disk data.'), dk_on: P('ligado', 'on'), dk_off: P('desligado', 'off'), dk_see: P('Ver a mudança', 'See the change'),
  dk_folder: P('Pasta', 'Folder'), dk_size: P('Tamanho', 'Size'), dk_share: P('Parte', 'Share'), dk_pagefile: P('Arquivo de paginação', 'Page file'),
  rp_title: P('Pacote para o Claude', 'Bundle for Claude'),
  rp_body: P('Um .zip com o resumo, a verificação, as mudanças, as medições e o log. Os caminhos saem sem o seu nome de usuário. Mande o .zip na conversa ou cole o resumo.', 'A .zip with the summary, the check, the changes, the measurements and the log. Paths leave without your user name. Send the .zip in the chat or paste the summary.'),
  rp_build: P('Criar pacote para o Claude', 'Build bundle for Claude'), rp_copy: P('Copiar resumo para o Claude', 'Copy summary for Claude'), rp_open: P('Abrir pasta', 'Open folder'),
  rp_opts: P('Incluir no pacote', 'Include in the bundle'), rp_o_frames: P('tempos de quadro brutos', 'raw frame times'), rp_o_programs: P('lista de programas', 'program list'),
  rp_o_mask: P('mascarar o nome de usuário nos caminhos', 'mask the user name in paths'), rp_o_log: P('últimas 2000 linhas do log', 'last 2000 log lines'),
  rp_preview: P('Prévia do resumo', 'Summary preview'), rp_hist: P('Pacotes criados', 'Bundles created'), rp_none: P('Nenhum pacote ainda.', 'No bundle yet.'),
  rp_sent: P('Montando o pacote.', 'Building the bundle.'), rp_last: P('Último pacote', 'Latest bundle'),
  rp_no_summary: P('O resumo aparece aqui depois da primeira verificação.', 'The summary shows here after the first check.'), col_file: P('Arquivo', 'File'), col_size: P('Tamanho', 'Size'),
  tab_idioma: P('Idioma', 'Language'), tab_ferramentas: P('Ferramentas', 'Tools'), tab_pastas: P('Pastas e dados', 'Folders and data'), tab_avancado: P('Avançado', 'Advanced'), tab_sobre: P('Sobre', 'About'),
  lang_title: P('Idioma da interface', 'Interface language'), lang_body: P('Vale para esta janela e para o relatório. O padrão é português.', 'Applies to this window and to the report. The default is Portuguese.'),
  lang_saved: P('Idioma salvo.', 'Language saved.'),
  tools_title: P('Ferramentas externas', 'External tools'),
  tools_body: P('Todas opcionais. Coloque na pasta tools do VOLT ou instale normalmente: o VOLT encontra sozinho. Nada é baixado automaticamente.', 'All optional. Drop them in the VOLT tools folder or install them normally: VOLT finds them by itself. Nothing is downloaded automatically.'),
  tl_col_tool: P('Ferramenta', 'Tool'), tl_col_for: P('Para quê', 'What for'), tl_col_status: P('Situação', 'Status'), tl_found: P('encontrado', 'found'), tl_missing: P('não encontrado', 'not found'),
  tl_download: P('Baixar', 'Download'), tl_launch: P('Abrir', 'Open'), tl_recheck: P('Procurar de novo', 'Search again'), tools_summary: P('{0} de {1} encontradas', '{0} of {1} found'),
  tl_needed: P('usado em: {0}', 'used by: {0}'),
  folders_title: P('Pastas', 'Folders'), fd_data: P('Dados do VOLT', 'VOLT data'), fd_reports: P('Relatórios', 'Reports'), fd_tools: P('Ferramentas', 'Tools'),
  log_title: P('Log (últimas 200 linhas)', 'Log (last 200 lines)'), log_refresh: P('Atualizar', 'Refresh'), log_empty: P('Log vazio.', 'Log is empty.'),
  adv_mode: P('Modo de execução', 'Run mode'), adv_demo: P('Demonstração: dados de exemplo, nada é alterado no Windows.', 'Demo: sample data, nothing is changed in Windows.'),
  adv_dry: P('Simulação: mudanças só registradas, o Windows não é alterado.', 'Dry run: changes are only recorded, Windows is not touched.'),
  adv_real: P('Normal: as mudanças vão para o Windows, sempre com registro antes e desfazer depois.', 'Normal: changes go to Windows, always logged first and undoable later.'),
  adv_mon: P('Intervalo do monitor', 'Monitor interval'), adv_safety: P('Segurança', 'Safety'), adv_rp: P('Criar ponto de restauração agora', 'Create a restore point now'),
  adv_ra_body: P('Também funciona sem esta janela: RESTAURAR_TUDO.bat na pasta do VOLT.', 'Also works without this window: RESTAURAR_TUDO.bat in the VOLT folder.'),
  adv_saved: P('Configuração salva.', 'Setting saved.'), adv_rp_sent: P('Ponto de restauração na fila.', 'Restore point queued.'),
  about_title: P('Sobre o VOLT', 'About VOLT'), ab_version: P('Versão', 'Version'), ab_python: P('Python', 'Python'), ab_backend: P('Backend', 'Backend'),
  ab_backend_v: P('servidor local em 127.0.0.1, só esta máquina, sem nada instalado', 'local server on 127.0.0.1, this machine only, nothing installed'),
  ab_manual: P('Manual', 'Manual'), ab_open_manual: P('Abrir manual', 'Open manual'), ab_data: P('Pasta de dados', 'Data folder'), ab_mode: P('Modo', 'Mode'),
  ab_hw: P('Máquina', 'Machine'), mode_demo: P('demonstração', 'demo'), mode_dry: P('simulação', 'dry run'), mode_real: P('normal', 'normal')
});

// ---------- Medir ----------
function jobInline(j) {
  const cont = /lab_ab/.test(j.kind || '') && S.gameAb && S.gameAb[j.id] && j.status === 'running';
  return '<div class="job" data-job="' + esc(j.id) + '"><div class="t1"><b style="font-weight:600">' + esc(tx(j.title)) + '</b><span class="faint small">' + esc(j.status === 'queued' ? t('job_queued') : '') + '</span><span class="spacer"></span><span class="num" data-jpct>' + fmtN(j.pct || 0, 0) + '%</span>' +
    (cont ? '<button class="btn sm primary" data-act="abContinue" data-id="' + esc(j.id) + '">' + esc(t('lab_continue')) + '</button>' : '') +
    '<button class="btn sm" data-act="cancelJob" data-id="' + esc(j.id) + '">' + esc(t('cancel')) + '</button></div><div class="t2" data-jmsg>' + esc(tx(j.message)) + '</div><div class="prog"><i data-jbar style="width:' + (j.pct || 0) + '%"></i></div>' +
    (cont ? '<p class="small faint" style="margin-top:6px">' + esc(t('lab_continue_hint')) + '</p>' : '') + '</div>';
}
function abList() { return listOf(S.ab, 'results').slice().sort((a, b) => String(b.when || '').localeCompare(String(a.when || ''))); }
function abTitle(r) { const it = itemById(r.target); return it ? tx(it.title) : r.target_name ? tx(r.target_name) : (r.title ? tx(r.title) : String(r.target || '')); }
function verdictTag(v) { const cls = {gain: 'gain', loss: 'loss', inconclusive: 'line'}[v] || ''; return '<span class="tag ' + cls + '">' + esc(STR['v_' + v] ? t('v_' + v) : t('v_inconclusive')) + '</span>'; }
function armOf(x) { const a = String(x.arm || '').toLowerCase(); return a === 'b' || a === 'on' || a === 'volt' ? 'B' : 'A'; }
function runsStrip(runs, unit) {
  if (runs.length < 2) return '';
  const W = 520, H = 92, pad = 18;
  const v = runs.map(r => +r.value).filter(isFinite);
  let mn = Math.min.apply(null, v), mx = Math.max.apply(null, v);
  const sp = (mx - mn) || Math.abs(mx) * 0.02 || 1; mn -= sp * 0.25; mx += sp * 0.25;
  const X = i => pad + i * (W - 2 * pad) / Math.max(1, runs.length - 1), Y = x => (H - 22) - (x - mn) / (mx - mn) * (H - 34);
  let s = '<svg viewBox="0 0 ' + W + ' ' + H + '" style="max-width:' + W + 'px" role="img" aria-label="runs">';
  ['A', 'B'].forEach(arm => {
    const md = median(runs.filter(r => armOf(r) === arm).map(r => r.value));
    if (md != null) s += '<line x1="' + pad + '" x2="' + (W - pad) + '" y1="' + Y(md).toFixed(1) + '" y2="' + Y(md).toFixed(1) + '" stroke="' + (arm === 'B' ? C.accent : C.t3) + '" stroke-dasharray="3 4" opacity=".6"/>';
  });
  runs.forEach((r, i) => {
    const b = armOf(r) === 'B';
    s += '<circle cx="' + X(i).toFixed(1) + '" cy="' + Y(+r.value).toFixed(1) + '" r="5" fill="' + (b ? C.accent : C.t3) + '"/>';
    s += '<text x="' + X(i).toFixed(1) + '" y="' + (H - 4) + '" fill="' + C.t3 + '" font-size="10.5" text-anchor="middle" font-family="Cascadia Mono, Consolas, monospace">' + (b ? 'V' : 'O') + '</text>';
  });
  return '<div class="lbl" style="margin:14px 0 4px">' + esc(t('lab_runs')) + ' <span class="faint">(O = ' + esc(t('col_orig')) + ', V = VOLT)</span></div><div class="chart">' + s + '</svg></div>';
}
function abDetail(r) {
  const runs = arr(r.runs);
  const A = runs.filter(x => armOf(x) === 'A').map(x => x.value), Bv = runs.filter(x => armOf(x) === 'B').map(x => x.value);
  const c = obj(r.conditions);
  let h = '<section class="panel"><div class="ptitle">' + esc(abTitle(r)) + '<span class="sp">' + esc(fmtDate(r.when)) + '</span></div>';
  h += '<p class="muted" style="margin:-6px 0 12px">' + esc(tx(r.b_label) || 'VOLT') + ' x ' + esc(tx(r.a_label) || t('col_orig')) + '</p><dl class="dl" style="margin-bottom:14px">';
  h += '<dt>' + esc(t('lab_protocol')) + '</dt><dd>' + esc(tx(r.workload_text) || (STR['w_' + r.workload] ? t('w_' + r.workload) : r.workload || '')) + (r.order ? ' · ' + esc(t('lab_order')) + ' <span class="mono">' + esc(r.order) + '</span>' : '') + '</dd>';
  const chips = [];
  if (c.on_ac != null) chips.push(c.on_ac ? '<span class="tag">' + esc(t('cond_ac')) + '</span>' : '<span class="tag caution">' + esc(t('cond_bat')) + '</span>');
  if (isNum(c.bg_cpu_pct)) chips.push('<span class="tag' + (c.bg_cpu_pct > 10 ? ' caution' : '') + '">' + esc(t('cond_bg', fmtN(c.bg_cpu_pct, 0))) + '</span>');
  if (isNum(c.start_temp_c)) chips.push('<span class="tag">' + esc(t('cond_temp', fmtN(c.start_temp_c, 0))) + '</span>');
  if (c.same_scene) chips.push('<span class="tag">' + esc(t('cond_scene')) + '</span>');
  if (chips.length) h += '<dt>' + esc(t('lab_cond')) + '</dt><dd class="row">' + chips.join('') + '</dd>';
  h += '</dl>';
  const mets = arr(r.metrics).length ? r.metrics : [{metric: r.metric, a: first(r.a_value, r.mean_a, median(A)), b: first(r.b_value, r.mean_b, median(Bv)), delta_pct: r.delta_pct, noise_pct: r.noise_pct, verdict: r.verdict, unit: r.unit}];
  h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('col_metric')) + '</th><th class="r">' + esc(t('col_orig')) + ' (' + first(r.n_a, A.length) + ')</th><th class="r">' + esc(t('col_volt')) + ' (' + first(r.n_b, Bv.length) + ')</th><th class="r">' + esc(t('col_diff')) + '</th><th class="r">' + esc(t('col_noise')) + '</th><th>' + esc(t('col_verdict')) + '</th></tr></thead><tbody>';
  mets.forEach(m => {
    const cls = m.verdict === 'gain' ? 'c-gain' : m.verdict === 'loss' ? 'c-loss' : 'muted';
    const d = m.verdict === 'no_effect' ? '● ≈0' : '● ' + (sgn(m.delta_pct, 1) || '?') + '%';
    h += '<tr><td>' + esc(metName(m.metric)) + '</td><td class="r">' + N(m.a, null, m.unit) + '</td><td class="r">' + N(m.b, null, m.unit) + '</td><td class="r mono ' + cls + '">' + esc(d) + '</td><td class="r">' + (isNum(m.noise_pct) ? '<span class="num">±' + fmtN(m.noise_pct, 1) + '%</span>' : '<span class="nm">·</span>') + '</td><td>' + verdictTag(m.verdict) + '</td></tr>';
  });
  h += '</tbody></table></div>';
  if (r.verdict_text) h += '<p class="note ' + (r.verdict === 'loss' ? 'caution' : 'accent') + '" style="margin-top:10px">' + esc(tx(r.verdict_text)) + '</p>';
  if (r.method) h += '<p class="small faint" style="margin-top:8px">' + esc(t('lab_method')) + ': ' + esc(tx(r.method)) + '</p>';
  h += '<div class="lbl" style="margin:16px 0 2px">' + esc(metName(r.metric)) + '</div><div class="dbar">' + deltaBar(r.delta_pct, r.ci_low, r.ci_high, r.noise_pct, r.verdict, 520) + '</div><p class="small faint">' + esc(t('lab_legend')) + '</p>';
  h += runsStrip(runs, r.unit);
  const it = itemById(r.target);
  h += '<div class="row" style="margin-top:14px">' + (it ? btn(t('lab_again'), 'measureItem', '', 'data-id="' + esc(it.id) + '"', 'refresh') : '') +
    (it && /applied|pending_reboot/.test(it.state) && r.verdict !== 'gain' ? btn(t('lab_revert'), 'stage', '', 'data-id="' + esc(it.id) + '" data-mode="restore" data-sheet="1"', 'undo') : '') + '<span class="spacer"></span><span class="small faint">' + esc(t('lab_rule')) + '</span></div>';
  return h + '</section>';
}
function preRow(state, label) {
  const g = state === true ? '<span class="mono muted">[ok]</span>' : state === false ? '<span class="mono c-caution">[!] </span>' : '<span class="mono faint">[?] </span>';
  return '<div class="row small" style="gap:10px;padding:3px 0">' + g + '<span class="' + (state === false ? 'c-caution' : 'muted') + '">' + esc(label) + '</span></div>';
}
function abForm() {
  const cands = items().filter(i => /in_session|needs_game_capture/.test(i.measurable || '') && i.state !== 'na' && i.kind !== 'no' && i.kind !== 'guide');
  if (cands.length && !cands.some(i => i.id === S.ui.abTarget)) S.ui.abTarget = cands[0].id;
  const tgt = itemById(S.ui.abTarget);
  if (tgt && tgt.measurable === 'needs_game_capture' && S.ui.abWork !== 'game') S.ui.abWork = 'game';
  if (['cpu', 'combo', 'game'].indexOf(S.ui.abWork) < 0) S.ui.abWork = 'cpu';
  const per = {cpu: 60, combo: 60, game: 90}[S.ui.abWork] || 60;
  const nRuns = S.ui.abRounds * 4;
  const eta = Math.ceil((180 + nRuns * (per + 15)) / 60);
  const pw = obj(obj(S.st).power), bg = S.mon ? S.mon.cpu_util : null;
  const busy = runningJobs().concat(queuedJobs());
  const abJob = jobOfKind(/(^|_)ab($|_)|lab/);
  let h = '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('lab_new')) + '</div>';
  if (!cands.length) return h + '<p class="muted">' + esc(t('lab_no_target')) + '</p></section>';
  h += '<div class="grid g3" style="align-items:end"><label class="field"><span>' + esc(t('lab_target')) + '</span><select data-act="uiSet" data-k="abTarget">' + cands.map(i => '<option value="' + esc(i.id) + '"' + (i.id === S.ui.abTarget ? ' selected' : '') + '>' + esc(tx(i.title)) + '</option>').join('') + '</select></label>';
  h += '<label class="field"><span>' + esc(t('lab_work')) + '</span><select data-act="uiSet" data-k="abWork">' + ['cpu', 'combo', 'game'].map(w => '<option value="' + w + '"' + (w === S.ui.abWork ? ' selected' : '') + '>' + esc(t('w_' + w)) + '</option>').join('') + '</select></label>';
  h += '<label class="field"><span>' + esc(t('lab_rounds')) + '</span><select data-act="uiSet" data-k="abRounds" data-num="1">' + [2, 3, 4, 6].map(n => '<option value="' + n + '"' + (n === S.ui.abRounds ? ' selected' : '') + '>' + n + ' (' + n * 4 + ')</option>').join('') + '</select></label></div>';
  h += '<p class="small muted" style="margin:10px 0 12px">' + esc(t('lab_eta', eta, nRuns)) + '</p>';
  h += '<div class="grid g2" style="align-items:start"><div><div class="lbl" style="margin-bottom:4px">' + esc(t('pre_title')) + '</div>' + preRow(pw.on_ac === true ? true : pw.on_ac === false ? false : null, t('pre_ac')) +
    preRow(busy.length === 0, t('pre_jobs')) + preRow(isNum(bg) ? bg < 10 : null, t('pre_bg') + (isNum(bg) ? ' (' + fmtN(bg, 0) + '%)' : '')) + '<p class="small faint" style="margin-top:6px">' + esc(t('pre_anyway')) + '</p></div>';
  h += '<div>' + (abJob ? jobInline(abJob) : '<div class="row end">' + btn(t('lab_start'), 'abStart', 'primary', '', 'play') + '</div>') + '</div></div>';
  return h + '</section>';
}
function labHtml() {
  if (S.ab == null) return '<section class="panel">' + skel(5) + '</section>';
  const L = abList();
  let h = '';
  if (L.length) {
    const sel = L.filter(r => r.id === S.ui.abSel)[0] || L[0];
    h += '<div class="grid g-side"><section class="panel" style="padding:12px 0 6px"><div class="ptitle" style="padding:0 16px">' + esc(t('lab_results')) + '</div><div>';
    L.forEach(r => {
      h += '<button class="abrow' + (r === sel ? ' sel' : '') + '" data-act="abSel" data-id="' + esc(r.id) + '"><span class="t1">' + esc(abTitle(r)) + '</span><span class="t2">' + verdictTag(r.verdict) +
        ' <span class="mono">' + esc(r.verdict === 'no_effect' ? '≈0' : (sgn(r.delta_pct, 1) || '?') + '%') + '</span> ' + esc(metName(r.metric)) + '</span><span class="t3">' + esc(fmtDate(r.when)) + '</span></button>';
    });
    h += '</div></section>' + abDetail(sel) + '</div>';
  } else h += '<section class="panel">' + emptyState(t('lab_none')) + '</section>';
  return h + abForm();
}
function toolById(id) { return listOf(S.tools, 'tools').filter(x => x.id === id)[0] || null; }
function exeName(p) { return String(p || '').split(/[\\/]/).pop(); }
function captureHtml() {
  const games = listOf(S.games, 'games');
  const procs = listOf(S.procs, 'processes');
  const runningGames = procs.filter(p => p.game);
  const runningNames = {};
  procs.forEach(p => { runningNames[String(p.name || '').toLowerCase()] = p; });
  if (!S.ui.capProc && runningGames.length) { S.ui.capProc = runningGames[0].name; S.ui.capPid = runningGames[0].pid; }
  const pm = toolById('presentmon');
  const pmOk = pm && pm.found;
  const capJob = jobOfKind(/capture|import/);
  const active = items().filter(i => /applied|pending_reboot/.test(i.state)).length;
  const sel = String(S.ui.capProc || '').toLowerCase();
  let h = '<div class="grid g57"><section class="panel"><div class="ptitle">' + esc(t('cap_title')) + '<span class="sp">' + btn(t('cap_refresh'), 'procRefresh', 'sm ghost', '', 'refresh') + '</span></div>';
  if (S.tools) h += pmOk ? '<p class="small muted" style="margin-bottom:10px">' + esc(t('cap_pm_ok', pm.name || 'PresentMon', pm.version || '')) + '</p>' : '<p class="note caution" style="margin-bottom:12px">' + esc(t('cap_pm_missing')) + '</p>';
  h += '<div class="lbl" style="margin-bottom:4px">' + esc(t('cap_running')) + '</div><div class="pick">';
  if (!runningGames.length) h += '<label class="faint" style="cursor:default">' + esc(t('cap_none_running')) + '</label>';
  runningGames.forEach(p => {
    h += '<label><input type="radio" name="capproc" data-act="capProc" data-pid="' + esc(p.pid) + '" value="' + esc(p.name) + '"' + (String(p.name).toLowerCase() === sel ? ' checked' : '') + '>' + esc(p.title || p.name) + ' <span class="tag accent">' + esc(t('g_running')) + '</span><span class="ex">PID ' + esc(p.pid) + ' · ' + (fmtN(p.mem_mb, 0) || '?') + ' MB</span></label>';
  });
  h += '</div>';
  const idle = games.filter(g => !runningNames[exeName(g.exe).toLowerCase()]);
  if (idle.length) {
    h += '<div class="lbl" style="margin:12px 0 4px">' + esc(t('cap_detected')) + '</div><div class="pick" style="max-height:170px">';
    idle.slice().sort((a, b) => String(a.name).localeCompare(String(b.name))).forEach(g => {
      const ex = exeName(g.exe);
      h += '<label><input type="radio" name="capproc" data-act="capProc" data-pid="" value="' + esc(ex) + '"' + (ex.toLowerCase() === sel ? ' checked' : '') + '>' + esc(g.name) + '<span class="ex">' + esc(ex) + '</span></label>';
    });
    h += '</div>';
  }
  const inList = runningGames.some(p => String(p.name).toLowerCase() === sel) || games.some(g => exeName(g.exe).toLowerCase() === sel);
  h += '<div class="grid g3" style="margin-top:12px;align-items:end"><label class="field"><span>' + esc(t('cap_other')) + '</span><input type="text" id="cap-other" placeholder="cs2.exe" value="' + esc(inList ? '' : S.ui.capProc) + '"></label>';
  h += '<label class="field"><span>' + esc(t('cap_secs')) + '</span><select data-act="uiSet" data-k="capSec" data-num="1">' + [30, 60, 90, 120, 180].map(n => '<option value="' + n + '"' + (n === S.ui.capSec ? ' selected' : '') + '>' + n + ' s</option>').join('') + '</select></label>';
  h += '<label class="field"><span>' + esc(t('cap_label')) + '</span><input type="text" id="cap-label" value="' + esc(S.ui.capLabel || t('cap_label_auto', active)) + '"></label></div>';
  h += '<div class="row" style="margin-top:12px"><label class="chk"><input type="checkbox" data-act="uiChk" data-k="capCountdown"' + (S.ui.capCountdown ? ' checked' : '') + '>' + esc(t('cap_cd')) + '</label><span class="spacer"></span>' +
    (capJob ? '' : btn(t('cap_btn', S.ui.capSec), 'capStart', 'primary', '', 'play')) + '</div>' + (capJob ? jobInline(capJob) : '');
  h += '<p class="note accent" style="margin-top:14px">' + esc(t('cap_tip')) + '</p></section>';
  h += '<section class="panel"><div class="ptitle">' + esc(t('imp_title')) + '</div><p class="small muted" style="margin-bottom:10px">' + esc(t('imp_body')) + '</p><div class="row" style="flex-wrap:nowrap"><input type="text" id="imp-path" style="flex:1" placeholder="C:\\Users\\...\\captura.csv">' + btn(t('imp_btn'), 'importCsv', '') + '</div></section></div>';
  const caps = listOf(S.runs, 'runs').filter(r => r.type === 'capture' || r.type === 'import' || r.type === 'manual').sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));
  h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('cap_last')) + '</div>';
  if (S.runs == null) return h + skel(4) + '</section>';
  if (!caps.length) return h + '<p class="muted">' + esc(t('cap_none')) + '</p></section>';
  const r0 = caps.filter(r => r.id === S.ui.capSel)[0] || caps[0];
  const m = obj(r0.metrics), ft = obj(m.frametime_ms);
  h += '<div class="row" style="margin:-4px 0 12px"><b style="font-weight:600">' + esc(r0.game || r0.label || '') + '</b><span class="muted">' + esc(r0.label && r0.game ? r0.label : '') + '</span><span class="spacer"></span><span class="small faint">' + esc(fmtDate(r0.when)) + (r0.demo || r0.simulated ? ' · demo' : '') + '</span></div>';
  h += '<div class="kv">' + [[t('m_avg'), N(m.avg_fps, 0, 'FPS'), ''], [t('m_low1_avg'), N(first(m.p1_low_avg, m.p1_low), 0, 'FPS'), ''], [t('m_low1_pct'), N(m.p1_low_pct, 0, 'FPS', '·'), ''], [t('m_low01'), N(first(m.p01_low_avg, m.p01_low), 0, 'FPS', '·'), ''],
    [t('m_ft'), N(ft.p99, 1, 'ms'), 'p50 ' + (fmtN(ft.p50, 1) || '·') + ' · p95 ' + (fmtN(ft.p95, 1) || '·') + ' · p99,9 ' + (fmtN(ft.p999, 1) || '·')], [t('m_stutter'), N(m.stutter_pct, 1, '%'), ''],
    [t('m_frames'), N(m.n_frames, 0), ''], [t('m_secs'), N(m.seconds, 0, 's'), '']].map(x => '<div><div class="k">' + esc(x[0]) + '</div><div class="v">' + x[1] + '</div>' + (x[2] ? '<div class="s">' + esc(x[2]) + '</div>' : '') + '</div>').join('') + '</div>';
  const fts = arr(r0.frametimes);
  if (fts.length > 2) h += '<div class="lbl" style="margin:16px 0 6px">' + esc(t('ft_chart')) + '</div><div class="sm"><div class="chart">' + spark(fts, {h: 130, min: 0, ref: ft.p99, color: C.accent}) + '</div><div class="f"><span>0 s</span><span>max ' + (fmtN(Math.max.apply(null, fts.filter(isNum)), 1) || '·') + ' ms</span><span>' + (fmtN(m.seconds, 0) || '·') + ' s</span></div></div>';
  if (caps.length > 1) {
    h += '<div class="tw" style="margin-top:14px"><table class="t"><thead><tr><th>' + esc(t('col_when')) + '</th><th>' + esc(t('col_game')) + '</th><th>' + esc(t('col_label')) + '</th><th class="r">' + esc(t('m_avg')) + '</th><th class="r">1% low</th><th class="r">p99</th></tr></thead><tbody>';
    caps.forEach(r => { const mm = obj(r.metrics); h += '<tr class="click' + (r === r0 ? ' sel' : '') + '" data-act="capSel" data-id="' + esc(r.id) + '"><td class="mono">' + esc(fmtDate(r.when)) + '</td><td>' + esc(r.game || '') + '</td><td>' + esc(r.label || '') + '</td><td class="r">' + N(mm.avg_fps, 0) + '</td><td class="r">' + N(first(mm.p1_low_avg, mm.p1_low), 0) + '</td><td class="r">' + N(obj(mm.frametime_ms).p99, 1, 'ms') + '</td></tr>'; });
    h += '</tbody></table></div>';
  }
  return h + '</section>';
}
const QT_ROWS = [['cpu.sha256_1t_mbs', 'q_sha1', 'MB/s', 0, ''], ['cpu.sha256_nt_mbs', 'q_shan', 'MB/s', 0, ''], ['cpu.zlib_1t_mbs', 'q_zlib1', 'MB/s', 0, ''],
  ['cpu.zlib_nt_mbs', 'q_zlibn', 'MB/s', 0, ''], ['cpu.numpy_gflops', 'q_np', 'GFLOPS', 1, ''], ['memory.copy_1t_gbs', 'q_copy1', 'GB/s', 1, 'n_copy'],
  ['memory.copy_nt_gbs', 'q_copyn', 'GB/s', 1, 'n_copy'], ['disk.seq_read_mbs', 'q_dr', 'MB/s', 0, 'disk'], ['disk.seq_write_mbs', 'q_dw', 'MB/s', 0, 'disk'],
  ['disk.rnd4k_q1_iops', 'q_iops', 'IOPS', 0, 'disk'], ['timer.resolution.cur_ms', 'q_tr', 'ms', 3, ''], ['timer.sleep1_default.p99_ms', 'q_tdef', 'ms', 2, 'n_lower'],
  ['timer.sleep1_python.p99_ms', 'q_tpy', 'ms', 2, 'n_lower']];
function synthVal(r, path) { let v = obj(r.synthetic || r.metrics || r.synth); path.split('.').forEach(k => { v = v == null ? null : v[k]; }); return v; }
function quickHtml() {
  const syn = listOf(S.runs, 'runs').filter(r => r.type === 'synthetic').sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));
  const qj = jobOfKind(/synthetic/);
  let h = '<section class="panel"><div class="ptitle">' + esc(t('qt_title')) + '</div><div class="row" style="flex-wrap:nowrap;align-items:flex-start;gap:24px"><p class="prose">' + esc(t('qt_body')) + '</p><span class="spacer"></span>' + (qj ? '' : btn(t('qt_btn'), 'quickStart', 'primary', '', 'play')) + '</div>' + (qj ? jobInline(qj) : '') + '</section>';
  h += '<section class="panel" style="margin-top:16px">';
  if (S.runs == null) return h + skel(6) + '</section>';
  if (!syn.length) return h + emptyState(t('qt_none')) + '</section>';
  const cur = syn[0], ref = syn.filter(r => r.baseline)[0] || syn[syn.length - 1];
  const method = String(synthVal(cur, 'disk.method') || '');
  h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('col_test')) + '</th><th class="r">' + esc(t('qt_now')) + ' <span class="faint">' + esc(fmtDate(cur.when)) + '</span></th><th class="r">' + esc(t('qt_ref', ref === cur ? '·' : fmtDate(ref.when))) + '</th><th class="r">' + esc(t('col_diff')) + '</th><th>' + esc(t('qt_note')) + '</th></tr></thead><tbody>';
  let shown = 0;
  QT_ROWS.forEach(row => {
    const a = synthVal(cur, row[0]), b = synthVal(ref, row[0]);
    if (!isNum(a) && !isNum(b)) return;
    shown++;
    const d = ref !== cur && isNum(a) && isNum(b) && +b !== 0 ? (a - b) / b * 100 : null;
    const note = row[4] === 'disk' ? (/unbuf|direct|diskspd/.test(method) ? t('n_unbuf') : t('n_cached')) : row[4] ? t(row[4]) : '';
    h += '<tr><td>' + esc(t(row[1])) + '</td><td class="r">' + N(a, row[3], row[2]) + '</td><td class="r">' + N(b, row[3], row[2], '·') + '</td><td class="r mono muted">' + esc(d == null ? '·' : sgn(d, 1) + '%') + '</td><td class="small faint">' + esc(note) + '</td></tr>';
  });
  if (!shown) h += '<tr><td colspan="5" class="muted">' + esc(t('qt_none')) + '</td></tr>';
  h += '</tbody></table></div><p class="note" style="margin-top:12px">' + esc(t('qt_single')) + '</p>';
  return h + '</section>';
}
function gradeClass(g) { g = String(g || '').toUpperCase(); if (/^A/.test(g) || g === 'B') return ''; if (g === 'C' || g === 'D') return 'c-caution'; return 'c-loss'; }
function netStat(x) { x = obj(x); const s = obj(x.stats || x.latency || x); return {avg: first(s.p50, s.mean, s.avg), p95: s.p95, jit: first(s.jitter_ms, s.jitter), loss: first(s.loss_pct, s.loss, 0)}; }
function netHtml() {
  const raw = S.net;
  const n = raw && raw.last !== undefined ? raw.last : raw;
  const nj = jobOfKind(/net/);
  let h = '<section class="panel"><div class="ptitle">' + esc(t('net_title')) + (n && n.when ? '<span class="sp">' + esc(fmtDate(n.when)) + (n.simulated ? ' · ' + esc(t('net_sim')) : '') + '</span>' : '') + '</div><div class="row" style="flex-wrap:nowrap;align-items:flex-start;gap:24px"><p class="prose">' + esc(t('net_body')) + '</p><span class="spacer"></span>' + (nj ? '' : btn(t('net_btn'), 'netStart', 'primary', '', 'play')) + '</div>' + (nj ? jobInline(nj) : '') + '</section>';
  if (raw == null) return h + '<section class="panel" style="margin-top:16px">' + skel(5) + '</section>';
  if (!n || raw._err || !n.when) return h + '<section class="panel" style="margin-top:16px">' + emptyState(t('net_none')) + '</section>';
  const gw = obj(n.gateway), gs = netStat(gw), bb = obj(n.bufferbloat), ad = obj(n.adapter);
  const pops = arr(n.pops || n.relays);
  const home = pops.filter(p => p.home).map(p => netStat(p)).sort((a, b) => (a.avg || 999) - (b.avg || 999))[0];
  const gradeOf = k => obj(bb[k]).grade;
  const grade = bb.grade || gradeOf('up') || gradeOf('down');
  const added = k => first(obj(bb[k]).added_p50_ms, obj(bb[k]).added_ms);
  const small = x => '<div class="s">p95 ' + (fmtN(x.p95, 1) || '·') + ' ms · ' + esc(t('jitter')) + ' ' + (fmtN(x.jit, 1) || '·') + ' ms · ' + esc(t('loss')) + ' ' + (fmtN(x.loss, 1) || '0') + '%</div>';
  h += '<div class="grid g3" style="margin-top:16px">';
  h += '<section class="panel"><div class="lbl">' + esc(t('net_gw')) + ' <span class="mono faint">' + esc(gw.ip || '') + '</span></div><div class="kv" style="grid-template-columns:1fr;margin-top:6px"><div><div class="v">' + N(gs.avg, 1, 'ms') + '</div>' + small(gs) + '</div></div></section>';
  if (ad.desc || ad.name) h += '<section class="panel"><div class="lbl">' + esc(t('net_conn')) + '</div><div class="kv" style="grid-template-columns:1fr;margin-top:6px"><div><div class="v" style="font-family:var(--ui)">' + esc(ad.wifi ? t('net_wifi') : t('net_wired')) + ' <span class="unit">' + esc(ad.speed || '') + '</span></div><div class="s">' + esc(ad.desc || ad.name || '') + '</div></div></div></section>';
  else h += '<section class="panel"><div class="lbl">' + esc(t('net_best')) + '</div><div class="kv" style="grid-template-columns:1fr;margin-top:6px"><div><div class="v">' + N(home && home.avg, 1, 'ms') + '</div>' + (home ? small(home) : '') + '</div></div></section>';
  h += '<section class="panel"><div class="lbl">' + esc(t('net_bb')) + '</div><div class="row" style="gap:16px;margin-top:2px"><span class="grade ' + gradeClass(grade) + '">' + esc(grade || '?') + '</span><div class="small muted">' +
    esc(t('net_down')) + ' ' + esc(t('net_added', fmtN(added('down'), 0) || '?')) + '<br>' + esc(t('net_up')) + ' ' + esc(t('net_added', fmtN(added('up'), 0) || '?')) + '</div></div></section></div>';
  if (pops.length) {
    const st = pops.map(p => [p, netStat(p)]);
    const mx = Math.max.apply(null, st.map(x => +x[1].avg || 0).concat([1])) * 1.1;
    h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('net_relays')) + (n.game ? '<span class="sp">' + esc(n.game) + '</span>' : '') + '</div><div class="hbars">';
    st.sort((a, b) => (a[1].avg || 999) - (b[1].avg || 999)).forEach(x => {
      const p = x[0], v = x[1];
      h += '<div class="hb"><span>' + esc(tx(p.name) || tx(p.desc) || p.code) + ' <span class="mono faint">' + esc(p.code || '') + '</span>' + (p.home ? ' <span class="tag accent">' + esc(t('net_home')) + '</span>' : '') + '</span><span class="track ' + (p.home ? 'acc' : '') + '"><i style="width:' + clamp(100 * (+v.avg || 0) / mx, 1, 100) + '%"></i></span><span class="small">' + N(v.avg, 1, 'ms') + ' <span class="faint small">p95 ' + (fmtN(v.p95, 1) || '·') + ' · ' + esc(t('loss')) + ' ' + (fmtN(v.loss, 1) || '0') + '%</span></span></div>';
    });
    h += '</div></section>';
  }
  const ph = [['idle', t('net_idle')], ['down', t('net_down')], ['up', t('net_up')]];
  const latOf = k => k === 'idle' ? netStat(bb.idle).avg : first(netStat(obj(bb[k]).latency || bb[k]).avg, isNum(netStat(bb.idle).avg) && isNum(added(k)) ? netStat(bb.idle).avg + added(k) : null);
  const lmx = Math.max.apply(null, ph.map(p => +latOf(p[0]) || 0).concat([1])) * 1.1;
  h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('net_bb')) + '<span class="sp">' + esc(t('net_grade')) + ' <b class="mono ' + gradeClass(grade) + '" style="font-size:14px">' + esc(grade || '?') + '</b></span></div><div class="hbars">';
  ph.forEach(p => {
    const x = obj(bb[p[0]]), lat = latOf(p[0]);
    const mbps = first(obj(x.throughput).mbps, x.mbps);
    h += '<div class="hb"><span>' + esc(p[1]) + (x.grade ? ' <span class="mono faint">' + esc(x.grade) + '</span>' : '') + '</span><span class="track ' + (p[0] !== 'idle' && added(p[0]) > 30 ? 'warn' : '') + '"><i style="width:' + clamp(100 * (+lat || 0) / lmx, 1, 100) + '%"></i></span><span class="small">' + N(lat, 0, 'ms') +
      (p[0] !== 'idle' ? ' <span class="faint">(' + esc(t('net_added', fmtN(added(p[0]), 0) || '?')) + ') · ' + (fmtN(mbps, 0) || '?') + ' Mbps</span>' : '') + (x.incomplete ? ' <span class="tag line">' + esc(t('net_incomplete')) + '</span>' : '') + '</span></div>';
  });
  h += '</div><p class="note ' + (gradeClass(grade) ? 'caution' : '') + '" style="margin-top:10px">' + esc(gradeClass(grade) ? t('net_bb_advice') : t('net_bb_ok')) + '</p></section>';
  const fnd = arr(n.findings);
  if (fnd.length) h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('net_find')) + '</div>' + fnd.map(f => '<p class="note accent" style="margin-bottom:8px">' + esc(tx(f.text || f)) + '</p>').join('') + '</section>';
  return h;
}
function teleHtml() {
  const tl = S.tele.slice(-120);
  const col = k => tl.map(s => s[k]);
  const lim = tl.length ? tl[tl.length - 1].gpu_power_limit_w : null;
  return '<div class="grid g3" id="tele">' + smallMult(t('tl_cpu_clk'), col('cpu_eff_mhz'), 'MHz', 0, {min: 0}) + smallMult(t('tl_cpu_use'), col('cpu_util'), '%', 0, {min: 0, max: 100}) +
    smallMult(t('tl_ram'), col('ram_used_gb'), 'GB', 1, {min: 0}) + smallMult(t('tl_gpu_clk'), col('gpu_clock'), 'MHz', 0, {min: 0, color: C.t1}) +
    smallMult(t('tl_gpu_pw'), col('gpu_power_w'), 'W', 0, {min: 0, limit: isNum(lim) ? +lim : null, color: C.t1}) + smallMult(t('tl_gpu_t'), col('gpu_temp'), '°C', 0, {min: 30, max: 95, color: C.t1}) + '</div>';
}
function stabHtml() {
  const kinds = arr(obj(S.stressHist).kinds).filter(k => k !== 'gpu');
  const ks = kinds.length ? kinds : ['cpu', 'ram', 'combo', 'full'];
  if (ks.indexOf(S.ui.stressKind) < 0) S.ui.stressKind = ks[0];
  const sj = jobOfKind(/stress/);
  let h = '<div class="grid g57"><section class="panel"><div class="ptitle">' + esc(t('stb_title')) + '</div><p class="small muted" style="margin-bottom:12px">' + esc(t('stb_body')) + '</p>';
  h += '<div class="row" style="align-items:end;gap:16px"><div class="field"><span>' + esc(t('stb_kind')) + '</span><div class="seg lg">' + ks.map(k => '<button class="' + (S.ui.stressKind === k ? 'on' : '') + '" data-act="stressKind" data-v="' + esc(k) + '">' + esc(STR['k_' + k] ? t('k_' + k) : k) + '</button>').join('') + '</div></div>';
  h += '<label class="field"><span>' + esc(t('stb_dur')) + '</span><select data-act="uiSet" data-k="stressSec" data-num="1">' + [60, 120, 300, 600, 1200].map(n => '<option value="' + n + '"' + (n === S.ui.stressSec ? ' selected' : '') + '>' + (n < 120 ? n + ' s' : n / 60 + ' min') + '</option>').join('') + '</select></label><span class="spacer"></span>' +
    (sj ? '' : btn(t('stb_start', STR['k_' + S.ui.stressKind] ? t('k_' + S.ui.stressKind) : S.ui.stressKind), 'stressStart', 'primary', '', 'play')) + '</div>' + (sj ? jobInline(sj) : '') + '</section>';
  h += '<section class="panel"><div class="ptitle">' + esc(t('stb_gpu_title')) + '</div><p class="small muted" style="margin-bottom:12px">' + esc(t('stb_gpu_body')) + '</p>' + btn(t('stb_gpu_btn'), 'gpuWindow', '', '', 'ext') + '</section></div>';
  h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('stb_live')) + '<span class="sp">' + esc(sj ? t('stb_running_note') : t('stb_live_idle')) + '</span></div>' + teleHtml() + '</section>';
  const rec = listOf(S.stressHist, 'items').slice().sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));
  h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('stb_hist')) + '</div>';
  if (S.stressHist == null) return h + skel(3) + '</section>';
  if (!rec.length) return h + '<p class="muted">' + esc(t('stb_none')) + '</p></section>';
  const fsev = st => ({pass: 'ok', ok: 'ok', warn: 'minor', fail: 'major', error: 'error', info: 'info', skip: 'unknown'})[st] || 'info';
  rec.slice(0, 6).forEach((r, i) => {
    const sm = obj(r.summary), step = obj(sm.cpu_step), er = obj(r.errors);
    const facts = [];
    if (isNum(step.drop_pct)) facts.push(t('stb_step', fmtN(step.t, 0), fmtN(step.before_mhz, 0), fmtN(step.after_mhz, 0), '-' + fmtN(step.drop_pct, 1)));
    if (isNum(sm.gpu_power_med)) facts.push(t('stb_gpuw', fmtN(sm.gpu_power_med, 0), fmtN(first(sm.gpu_enforced_w, obj(r.limits).enforced_w), 0) || '?'));
    if (Object.keys(er).length) facts.push(t('stb_errors', first(er.cpu, 0), first(er.ram, 0), first(er.gpu, 0)));
    h += '<div style="padding:12px 0;' + (i ? 'border-top:1px solid var(--line)' : '') + '"><div class="row"><b style="font-weight:600">' + esc(tx(r.headline) || tx(r.title) || r.kind) + '</b>' + (r.status ? sevTag(fsev(r.status)) : '') + '<span class="spacer"></span><span class="small faint mono">' + esc(fmtDate(r.when)) + '</span></div>';
    if (facts.length) h += '<p class="small mono muted" style="margin-top:6px">' + esc(facts.join(' · ')) + '</p>';
    arr(r.findings).forEach(f => {
      const title = tx(f.title || f.text), det = f.title ? tx(f.detail) : '';
      h += '<div class="row" style="margin-top:8px;align-items:flex-start;flex-wrap:nowrap">' + sevTag(fsev(f.status || f.sev)) + '<div><div class="small" style="color:var(--text)">' + esc(title) + '</div>' + (det ? '<div class="small muted" style="max-width:110ch">' + esc(det) + '</div>' : '') + '</div></div>';
    });
    h += '</div>';
  });
  return h + '</section>';
}
function histHtml() {
  const rows = [];
  listOf(S.runs, 'runs').forEach(r => {
    const m = obj(r.metrics || r.synth);
    let res = '';
    if (r.type === 'synthetic') { const v = synthVal(r, 'cpu.sha256_nt_mbs'); res = isNum(v) ? t('q_shan') + ' ' + fmtN(v, 0) + ' MB/s' : t('q_cpun') + ' ' + (fmtN(m.cpu_multi, 0) || '·') + ' ' + t('qt_pts'); }
    else res = (fmtN(m.avg_fps, 0) || '·') + ' FPS · 1% low ' + (fmtN(first(m.p1_low_avg, m.p1_low), 0) || '·');
    rows.push({when: r.when, type: t('ty_' + (STR['ty_' + r.type] ? r.type : 'capture')), label: r.label || r.game || '', res: res});
  });
  listOf(S.ab, 'results').forEach(r => rows.push({when: r.when, type: t('ty_ab'), label: abTitle(r), res: (r.verdict === 'no_effect' ? '≈0' : (sgn(r.delta_pct, 1) || '?') + '%') + ' ' + metName(r.metric) + ' (' + t('v_' + (r.verdict || 'inconclusive')) + ')'}));
  listOf(S.stressHist, 'items').forEach(r => { const f0 = arr(r.findings)[0]; rows.push({when: r.when, type: t('ty_stress'), label: STR['k_' + r.kind] ? t('k_' + r.kind) : r.kind, res: tx(r.headline) || (f0 ? tx(f0.title || f0.text) : tx(r.title))}); });
  rows.sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));
  let h = '<section class="panel"><div class="ptitle">' + esc(t('hist_title')) + '</div>';
  if (S.runs == null) return h + skel(5) + '</section>';
  if (!rows.length) return h + '<p class="muted">' + esc(t('hist_none')) + '</p></section>';
  h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('col_when')) + '</th><th>' + esc(t('col_type')) + '</th><th>' + esc(t('col_label')) + '</th><th>' + esc(t('col_result')) + '</th></tr></thead><tbody>';
  rows.forEach(r => { h += '<tr><td class="mono">' + esc(fmtDate(r.when)) + '</td><td>' + esc(r.type) + '</td><td>' + esc(r.label) + '</td><td>' + esc(r.res) + '</td></tr>'; });
  return h + '</tbody></table></div></section>';
}
PAGES.medir = function () {
  const tab = S.route.tab;
  const f = {comparar: labHtml, jogo: captureHtml, rapido: quickHtml, rede: netHtml, estabilidade: stabHtml, historico: histHtml}[tab];
  return '<div class="page">' + pageHead(t('nav_medir'), '') + tabsHtml('medir') + f() + '</div>';
};

// ---------- Limpar ----------
function cleanItemsOf(cl) { return arr(obj(cl).items || obj(cl).groups); }
function isRecycle(g) { return /^recycle/.test(String(g.id || '')) || g.cat === 'recycle'; }
function initCleanSel() {
  S.cleanSel = {};
  cleanItemsOf(S.clean).forEach(g => { S.cleanSel[g.id] = !!g.default && !isRecycle(g) && !(g.admin_needed && limited()) && arr(g.running).length === 0 && (+g.bytes || 0) > 0; });
}
function cleanSelInfo() {
  const gs = cleanItemsOf(S.clean).filter(g => S.cleanSel && S.cleanSel[g.id]);
  return {groups: gs, bytes: gs.reduce((s, g) => s + (+g.bytes || 0), 0), recycle: gs.filter(isRecycle)[0] || null};
}
function cleanHtml() {
  const aj = jobOfKind(/analyze/), rj = jobOfKind(/clean_run|cleaner_run/);
  const cl = S.clean;
  let h = '<section class="panel"><div class="ptitle">' + esc(t('cl_title')) + '<span class="sp">' + (cl && cl.when ? esc(t('cl_analyzed', fmtDate(cl.when))) : '') + (cl && !aj ? btn(t('cl_reanalyze'), 'cleanAnalyze', 'sm', '', 'refresh') : '') + '</span></div><p class="small muted" style="margin:-4px 0 12px">' + esc(t('cl_body')) + '</p>';
  if (aj) return h + jobInline(aj) + '</section>';
  if (!cl) return h + emptyState(t('cl_none'), btn(t('cl_analyze'), 'cleanAnalyze', 'primary', '', 'search')) + '</section>';
  if (!S.cleanSel) initCleanSel();
  const all = cleanItemsOf(cl).filter(g => (+g.bytes || 0) > 0 || g.status === 'refused');
  const order = arr(obj(S.cleanItems).groups);
  const gname = obj(obj(S.cleanItems).group_names);
  const grpOf = g => g.group || g.cat || 'other';
  const groups = [];
  order.concat(all.map(grpOf)).forEach(x => { if (groups.indexOf(x) < 0 && all.some(g => grpOf(g) === x)) groups.push(x); });
  const total = all.reduce((a, g) => a + (+g.bytes || 0), 0);
  h += '<div class="tw"><table class="t"><thead><tr><th style="width:32px"></th><th>' + esc(t('cl_col_item')) + '</th><th></th><th class="r">' + esc(t('cl_col_files')) + '</th><th class="r">' + esc(t('cl_col_size')) + '</th></tr></thead><tbody>';
  groups.forEach(gk => {
    const gs = all.filter(g => grpOf(g) === gk);
    const name = gs[0] && gs[0].group_name ? tx(gs[0].group_name) : gname[gk] ? tx(gname[gk]) : STR['cl_grp_' + gk] ? t('cl_grp_' + gk) : gk;
    h += '<tr><td colspan="5" class="lbl" style="padding-top:14px;background:transparent">' + esc(name) + '</td></tr>';
    gs.forEach(g => {
      const lockAdm = g.admin_needed && limited();
      const run = arr(g.running);
      const dis = lockAdm || !(+g.bytes > 0);
      const flags = [];
      if (g.admin_needed) flags.push('<span class="tag' + (lockAdm ? ' caution' : '') + '">' + esc(t('cl_admin')) + '</span>');
      if (run.length) flags.push('<span class="tag caution">' + esc(t('cl_running', run.join(', '))) + '</span>');
      if (isRecycle(g)) flags.push('<span class="tag loss">' + esc(t('cl_recycle_note')) + '</span>');
      else if (g.irreversible) flags.push('<span class="tag">' + esc(t('cl_irrev')) + '</span>');
      const note = g.desc || g.note;
      h += '<tr><td><input type="checkbox" data-act="cleanToggle" data-id="' + esc(g.id) + '"' + (S.cleanSel[g.id] ? ' checked' : '') + (dis ? ' disabled' : '') + ' aria-label="' + esc(tx(g.name)) + '" style="accent-color:var(--accent)"></td><td>' + esc(tx(g.name)) + (note ? '<div class="small faint" style="max-width:70ch">' + esc(tx(note)) + '</div>' : '') + '</td><td>' + flags.join(' ') + '</td><td class="r">' + N(g.files, 0, '', '·') + '</td><td class="r">' + B(g.bytes, '·') + '</td></tr>';
    });
  });
  h += '</tbody></table></div>';
  if (cl.recycle_note) h += '<p class="note caution" style="margin-top:12px">' + esc(tx(cl.recycle_note)) + '</p>';
  const si = cleanSelInfo();
  h += '<div class="row" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line)"><span class="muted">' + esc(t('cl_total', Btxt(total))) + '</span><span class="spacer"></span><b style="font-weight:600">' + esc(t('cl_sel', Btxt(si.bytes) || '0 B', si.groups.length)) + '</b>' +
    (rj ? '' : '<button class="btn primary" data-act="cleanRun"' + (si.groups.length ? '' : ' disabled') + '>' + ic('clean') + esc(t('cl_run')) + '</button>') + '</div>' + (rj ? jobInline(rj) : '');
  return h + '</section>';
}
function startupHtml() {
  const d = obj(S.startup);
  const L = listOf(S.startup, 'entries');
  const names = arr(d.wanted_off_names);
  const enabled = first(d.enabled, L.filter(e => e.enabled).length), total = first(d.total, L.length);
  let h = '<section class="panel"><div class="ptitle">' + esc(t('su_title')) + (L.length ? '<span class="sp">' + esc(t('su_count', enabled, total)) + '</span>' : '') + '</div><p class="note accent" style="margin-bottom:' + (d.verdict ? '6px' : '12px') + '">' + esc(names.length ? t('su_rule_n', names.join(', ')) : t('su_rule')) + '</p>';
  if (d.verdict) h += '<p class="small ' + (arr(d.violations).length ? 'c-caution' : 'muted') + '" style="margin:0 0 12px 14px">' + esc(tx(d.verdict)) + '</p>';
  if (S.startup == null) return h + skel(8) + '</section>';
  if (!L.length) return h + emptyState(t('su_none')) + '</section>';
  const mem = L.some(e => isNum(e.mem_mb));
  h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('su_col_name')) + '</th><th>' + esc(t('su_col_on')) + '</th><th>' + esc(t('su_col_src')) + '</th>' + (mem ? '<th class="r">' + esc(t('su_col_mem')) + '</th>' : '') + '<th>' + esc(t('su_col_verdict')) + '</th></tr></thead><tbody>';
  L.slice().sort((a, b) => (b.enabled ? 1 : 0) - (a.enabled ? 1 : 0) || String(a.name).localeCompare(String(b.name))).forEach(e => {
    let v = '';
    const keepOff = e.wanted_off || e.rule === 'keep_off';
    if (keepOff) v = (e.enabled || e.violation ? '<span class="tag caution">' + esc(t('su_rule_broken')) + '</span> ' : '') + '<span class="small ' + (e.enabled ? 'faint' : 'muted') + '">' + esc(t('su_keep_off')) + '</span>';
    else if (e.verdict && STR['su_v_' + e.verdict]) v = '<span class="small ' + (e.verdict === 'off' && e.enabled ? '' : 'faint') + '">' + esc(t('su_v_' + e.verdict)) + '</span>';
    const why = e.reason || e.note;
    if (why) v += '<div class="small faint" style="max-width:56ch">' + esc(tx(why)) + '</div>';
    const lock = e.can_toggle === false || (e.needs_admin && limited());
    h += '<tr><td>' + esc(e.display || e.name) + (e.publisher ? '<div class="small faint">' + esc(e.publisher) + '</div>' : '') + '</td><td><div class="seg"><button class="' + (e.enabled ? 'on' : '') + '" data-act="startupSet" data-id="' + esc(e.id) + '" data-v="1"' + (lock ? ' disabled' : '') + '>' + esc(t('su_enabled')) + '</button><button class="' + (!e.enabled ? 'on' : '') + '" data-act="startupSet" data-id="' + esc(e.id) + '" data-v="0"' + (lock ? ' disabled' : '') + '>' + esc(t('su_disabled')) + '</button></div></td>' +
      '<td class="small muted">' + esc(e.source || e.location || e.kind || '') + '</td>' + (mem ? '<td class="r">' + N(e.mem_mb, 0, 'MB', '·') + '</td>' : '') + '<td>' + v + '</td></tr>';
  });
  return h + '</tbody></table></div></section>';
}
function programsHtml() {
  const d = S.programs;
  if (d == null) return '<section class="panel">' + skel(6) + '</section>';
  const all = Array.isArray(d) ? d : arr(obj(d).programs);
  const progs = all.filter(p => p.type !== 'appx'), appx = all.filter(p => p.type === 'appx').concat(arr(obj(d).appx));
  const vtag = v => v === 'offer' || v === 'off' ? '<span class="tag">' + esc(t('pg_v_offer')) + '</span>' : v === 'maybe' ? '<span class="small muted">' + esc(t('pg_v_maybe')) + '</span>' : '<span class="small faint">' + esc(t('pg_v_keep')) + '</span>';
  const canU = p => p.can_uninstall !== false && p.removable !== false && p.uninstallable !== false;
  let h = '<section class="panel"><div class="ptitle">' + esc(t('pg_title')) + '</div><p class="note" style="margin-bottom:' + (obj(d).vpn_note ? '6px' : '12px') + '">' + esc(t('pg_note')) + '</p>';
  if (obj(d).vpn_note) h += '<p class="small muted" style="margin:0 0 12px 14px">' + esc(tx(d.vpn_note)) + '</p>';
  if (!progs.length) h += '<p class="muted">' + esc(t('pg_none')) + '</p>';
  else {
    h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('su_col_name')) + '</th><th>' + esc(t('pg_col_pub')) + '</th><th>' + esc(t('pg_col_ver')) + '</th><th>' + esc(t('pg_col_date')) + '</th><th>' + esc(t('su_col_verdict')) + '</th><th></th></tr></thead><tbody>';
    progs.slice().sort((a, b) => ({offer: 0, off: 0, maybe: 1}[a.verdict] != null ? {offer: 0, off: 0, maybe: 1}[a.verdict] : 2) - ({offer: 0, off: 0, maybe: 1}[b.verdict] != null ? {offer: 0, off: 0, maybe: 1}[b.verdict] : 2) || String(a.name).localeCompare(String(b.name))).forEach(p => {
      const why = p.why || p.note;
      h += '<tr><td>' + esc(p.name) + (why ? '<div class="small faint" style="max-width:60ch">' + esc(tx(why)) + '</div>' : '') + '</td><td class="muted">' + esc(p.publisher || '') + '</td><td class="mono small">' + esc(p.version || '') + '</td><td class="mono small">' + esc(p.installed ? fmtDate(p.installed, false) : '') + '</td>' +
        '<td>' + vtag(p.verdict) + '</td><td class="r">' + (canU(p) ? btn(t('pg_uninstall'), 'uninstall', 'sm', 'data-id="' + esc(p.id) + '" data-name="' + esc(p.name) + '"') : '') + '</td></tr>';
    });
    h += '</tbody></table></div>';
  }
  if (appx.length) {
    h += '<h3 style="margin-top:18px">' + esc(t('pg_store')) + '</h3><div class="tw"><table class="t"><thead><tr><th>' + esc(t('su_col_name')) + '</th><th>' + esc(t('pg_col_ver')) + '</th><th>' + esc(t('su_col_verdict')) + '</th><th></th></tr></thead><tbody>';
    appx.forEach(a => { const why = a.why || a.note; h += '<tr><td>' + esc(a.nice || a.name) + '<div class="small faint mono">' + esc(a.package || (a.nice ? a.name : '')) + '</div>' + (why ? '<div class="small faint">' + esc(tx(why)) + '</div>' : '') + '</td><td class="mono small">' + esc(a.version || '') + '</td><td>' + vtag(a.verdict) + '</td><td class="r">' + (canU(a) ? btn(t('pg_uninstall'), 'uninstall', 'sm', 'data-id="' + esc(a.id || a.name) + '" data-name="' + esc(a.nice || a.name) + '"') : '') + '</td></tr>'; });
    h += '</tbody></table></div>';
  }
  return h + '</section>';
}
function diskHtml() {
  const d = S.disk;
  if (d == null) return '<section class="panel">' + skel(6) + '</section>';
  const drives = arr(obj(d).drives);
  const trim = first(obj(d).trim, obj(obj(obj(S.scan).facts).storage).trim);
  let h = '<section class="panel"><div class="ptitle">' + esc(t('dk_title')) + '</div>';
  if (!drives.length) h += '<p class="muted">' + esc(t('dk_none')) + '</p>';
  drives.forEach(v => {
    const used = isNum(v.used) ? v.used : isNum(v.total) && isNum(v.free) ? v.total - v.free : null;
    const pct = isNum(v.pct) ? v.pct : isNum(v.total) && v.total > 0 && isNum(used) ? 100 * used / v.total : null;
    h += '<div style="padding:6px 0 10px"><div class="row"><b style="font-weight:600" class="mono">' + esc((v.letter || '?') + ':') + '</b><span>' + esc(v.model || '') + '</span><span class="small faint">' + esc([v.bus, v.media, v.fstype].filter(Boolean).join(' · ')) + '</span><span class="spacer"></span><span>' + B(used) + ' <span class="faint">' + esc(t('dk_used')) + '</span> · ' + B(v.free) + ' <span class="faint">' + esc(t('dk_free')) + '</span> · ' + B(v.total) + '</span></div>' +
      '<div class="track ' + (pct > 85 ? 'warn' : '') + '" style="height:10px;margin:8px 0"><i style="width:' + clamp(+pct || 0, 0, 100) + '%"></i></div>' +
      '<div class="row small muted" style="gap:20px"><span>' + esc(t('dk_health')) + ': <span style="color:var(--text)">' + esc(v.health || t('unknown')) + '</span></span><span>' + esc(t('dk_temp')) + ': ' + N(v.temp_c, 0, '°C') + '</span><span>' + esc(t('dk_wear')) + ': ' + N(v.wear_pct, 0, '%') + '</span>' +
      (isNum(v.power_on_hours) ? '<span>' + esc(t('dk_power_on', fmtN(v.power_on_hours, 0))) + '</span>' : '') + (trim != null ? '<span>TRIM: <span style="color:var(--text)">' + esc(trim ? t('dk_on') : t('dk_off')) + '</span></span>' : '') + '<span class="spacer"></span><span class="mono">' + esc(fmtN(pct, 1) || '?') + '%</span></div></div>';
  });
  const sp = arr(obj(d).specials);
  if (sp.length) {
    h += '<div class="hr"></div><div class="lbl" style="margin-bottom:4px">' + esc(t('dk_specials')) + '</div>';
    sp.forEach(x => {
      const hib = /hiber/i.test(tx(x.name));
      const ty = x.type ? (STR['hib_' + x.type] ? t('hib_' + x.type) : tx(x.type)) : '';
      h += '<div class="row" style="padding:5px 0"><span>' + esc(tx(x.name)) + '</span>' + (ty ? '<span class="tag">' + esc(ty) + '</span>' : '') + (isNum(x.items) ? '<span class="small faint">' + esc(t('dk_items', x.items)) + '</span>' : '') + '<span class="spacer"></span>' + B(x.bytes, '·') +
        (hib && itemById('hibernate_reduced') ? '<button class="btn ghost sm" data-act="goto" data-p="otimizar" data-t="todas" data-item="hibernate_reduced">' + esc(t('dk_see')) + '</button>' : '') + (!hib ? '<button class="btn ghost sm" data-act="go" data-to="#/limpar/arquivos">' + esc(t('tl_open_clean')) + '</button>' : '') + '</div>';
    });
    h += '<p class="small faint" style="margin-top:4px">' + esc(t('dk_hib_hint')) + '</p>';
  }
  h += '</section>';
  const roots = arr(obj(d).roots);
  if (!S.ui.diskRoot && roots.length) S.ui.diskRoot = roots[0].id;
  const scan = S.diskScan || obj(d).last;
  const dj = jobOfKind(/disk/);
  h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('dk_an', scan && scan.root ? scan.root : (roots.filter(r => r.id === S.ui.diskRoot)[0] || {}).path || 'C:\\')) + '<span class="sp">' +
    (S.diskStack && S.diskStack.length ? btn(t('dk_back'), 'diskBack', 'sm ghost', '', 'undo') : '') +
    '<select data-act="uiSet" data-k="diskRoot">' + roots.map(r => '<option value="' + esc(r.id) + '"' + (r.id === S.ui.diskRoot ? ' selected' : '') + '>' + esc(tx(r.label) || r.path) + '</option>').join('') + '</select>' + (dj ? '' : btn(t('dk_an_btn'), 'diskAnalyze', 'sm', '', 'search')) + '</span></div>';
  if (dj) h += jobInline(dj);
  const kids = arr(scan && (scan.children || scan.top));
  if (!kids.length) h += dj ? '' : '<p class="muted">' + esc(t('dk_pick')) + '</p>';
  else {
    const mx = Math.max.apply(null, kids.map(x => +x.bytes || 0).concat([1]));
    h += '<div class="hbars">';
    kids.slice().sort((a, b) => (b.bytes || 0) - (a.bytes || 0)).slice(0, 20).forEach(x => {
      const lbl = tx(x.label) || x.path;
      h += '<div class="hb" style="grid-template-columns:minmax(0,1.4fr) minmax(0,1fr) 90px">' + (x.id ? '<button class="btn ghost sm ell" style="justify-content:flex-start;max-width:100%" data-act="diskDrill" data-id="' + esc(x.id) + '" title="' + esc(x.path || lbl) + '">' + ic('folder') + esc(lbl) + '</button>' : '<span class="mono small ell" title="' + esc(x.path) + '">' + esc(lbl) + '</span>') +
        '<span class="track"><i style="width:' + clamp(100 * (+x.bytes || 0) / mx, 1, 100) + '%"></i></span><span class="r">' + B(x.bytes) + '</span></div>';
    });
    h += '</div>';
    const big = arr(scan.largest);
    if (big.length) {
      h += '<div class="lbl" style="margin:14px 0 4px">' + esc(t('dk_largest')) + '</div><div class="tw"><table class="t"><tbody>';
      big.slice(0, 8).forEach(x => { h += '<tr><td class="mono small">' + esc(x.path) + '</td><td class="r">' + B(x.bytes) + '</td></tr>'; });
      h += '</tbody></table></div>';
    }
  }
  return h + '</section>';
}
PAGES.limpar = function () {
  const tab = S.route.tab;
  const f = {arquivos: cleanHtml, inicializacao: startupHtml, programas: programsHtml, disco: diskHtml}[tab];
  return '<div class="page">' + pageHead(t('nav_limpar'), '') + tabsHtml('limpar') + f() + '</div>';
};

// ---------- Relatório ----------
function mdRender(src) {
  const lines = String(src || '').replace(/\r/g, '').split('\n');
  let h = '', code = false, list = false, tbl = [];
  const inl = s => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  const fl = () => { if (list) { h += '</ul>'; list = false; } };
  const ft = () => {
    if (!tbl.length) return;
    h += '<table>' + tbl.filter(r => !/^\s*\|?\s*:?-{2,}/.test(r)).map((r, i) => '<tr>' + r.replace(/^\s*\||\|\s*$/g, '').split('|').map(c => (i ? '<td>' : '<th>') + inl(c.trim()) + (i ? '</td>' : '</th>')).join('') + '</tr>').join('') + '</table>';
    tbl = [];
  };
  lines.forEach(l => {
    if (/^```/.test(l)) { fl(); ft(); h += code ? '</pre>' : '<pre>'; code = !code; return; }
    if (code) { h += esc(l) + '\n'; return; }
    if (/^\s*\|/.test(l)) { fl(); tbl.push(l); return; }
    ft();
    let m = /^(#{1,3})\s+(.*)/.exec(l);
    if (m) { fl(); h += '<h' + m[1].length + '>' + inl(m[2]) + '</h' + m[1].length + '>'; return; }
    m = /^\s*[-*]\s+(.*)/.exec(l);
    if (m) { if (!list) { h += '<ul>'; list = true; } h += '<li>' + inl(m[1]) + '</li>'; return; }
    fl();
    if (l.trim()) h += '<p>' + inl(l) + '</p>';
  });
  fl(); ft();
  if (code) h += '</pre>';
  return h;
}
function summaryText() { const s = S.summary; if (!s) return ''; if (typeof s === 'string') return s; return s.text || s.md || s.summary_md || ''; }
PAGES.relatorio = function () {
  const rj = jobOfKind(/report/);
  const hist = listOf(S.reportHist, 'reports').slice().sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));
  const o = S.ui.rptOpt;
  let h = '<div class="page">' + pageHead(t('nav_relatorio'), '') + '<div class="grid g57" style="align-items:start"><div class="stack">';
  h += '<section class="panel"><div class="ptitle">' + esc(t('rp_title')) + '</div><p class="prose" style="margin-bottom:14px">' + esc(t('rp_body')) + '</p>';
  h += '<div class="row" style="margin-bottom:14px">' + (rj ? '' : btn(t('rp_build'), 'report', 'primary', '', 'report')) + btn(t('rp_copy'), 'copySummary', '', '', 'copy') + btn(t('rp_open'), 'openFolder', 'ghost', 'data-v="reports"', 'folder') + '</div>' + (rj ? jobInline(rj) : '');
  h += '<div class="lbl" style="margin:6px 0 6px">' + esc(t('rp_opts')) + '</div><div style="display:grid;gap:6px">' +
    [['frames', 'rp_o_frames'], ['programs', 'rp_o_programs'], ['mask', 'rp_o_mask'], ['log', 'rp_o_log']].map(x => '<label class="chk"><input type="checkbox" data-act="rptOpt" data-k="' + x[0] + '"' + (o[x[0]] ? ' checked' : '') + '>' + esc(t(x[1])) + '</label>').join('') + '</div></section>';
  h += '<section class="panel"><div class="ptitle">' + esc(t('rp_hist')) + '</div>';
  if (S.reportHist == null) h += skel(3);
  else if (!hist.length) h += '<p class="muted">' + esc(t('rp_none')) + '</p>';
  else {
    h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('col_when')) + '</th><th>' + esc(t('col_file')) + '</th><th class="r">' + esc(t('col_size')) + '</th></tr></thead><tbody>';
    hist.forEach(b => { h += '<tr><td class="mono">' + esc(fmtDate(b.when)) + '</td><td class="mono small ell" style="max-width:320px" title="' + esc(b.path || b.name || '') + '">' + esc(b.name || exeName(b.path)) + '</td><td class="r">' + B(first(b.bytes, b.size), '·') + '</td></tr>'; });
    h += '</tbody></table></div>';
  }
  h += '</section></div>';
  const txt = summaryText();
  h += '<section class="panel"><div class="ptitle">' + esc(t('rp_preview')) + '<span class="sp">RESUMO_PARA_CLAUDE.md</span></div>' + (txt ? '<div class="md">' + mdRender(txt) + '</div>' : (S.summary == null ? skel(8) : '<p class="muted">' + esc(t('rp_no_summary')) + '</p>')) + '</section>';
  return h + '</div></div>';
};

// ---------- Configurações ----------
PAGES.config = function () {
  const tab = S.route.tab, st = obj(S.st), py = obj(st.python), paths = obj(st.paths);
  let h = '<div class="page">' + pageHead(t('nav_config'), '') + tabsHtml('config');
  if (tab === 'idioma') {
    h += '<section class="panel" style="max-width:720px"><div class="ptitle">' + esc(t('lang_title')) + '</div><p class="muted" style="margin-bottom:14px">' + esc(t('lang_body')) + '</p><div class="seg lg"><button class="' + (S.lang === 'pt' ? 'on' : '') + '" data-act="lang" data-v="pt">Português (Brasil)</button><button class="' + (S.lang === 'en' ? 'on' : '') + '" data-act="lang" data-v="en">English</button></div></section>';
  } else if (tab === 'ferramentas') {
    const L = listOf(S.tools, 'tools');
    h += '<section class="panel"><div class="ptitle">' + esc(t('tools_title')) + '<span class="sp">' + (L.length ? esc(t('tools_summary', L.filter(x => x.found).length, L.length)) : '') + btn(t('tl_recheck'), 'toolsRecheck', 'sm', '', 'refresh') + '</span></div><p class="note" style="margin-bottom:12px">' + esc(t('tools_body')) + '</p>';
    if (S.tools == null) h += skel(6);
    else if (!L.length) h += '<p class="muted">' + esc(t('empty_list')) + '</p>';
    else {
      h += '<div class="tw"><table class="t"><thead><tr><th>' + esc(t('tl_col_tool')) + '</th><th>' + esc(t('tl_col_for')) + '</th><th>' + esc(t('tl_col_status')) + '</th><th></th></tr></thead><tbody>';
      L.forEach(x => {
        const req = arr(x.required_for).map(r => tx(r));
        h += '<tr><td><b style="font-weight:600">' + esc(x.name || x.id) + '</b>' + (req.length ? '<div class="small faint">' + esc(t('tl_needed', req.join(', '))) + '</div>' : '') + '</td><td class="small muted" style="max-width:460px">' + esc(tx(x.purpose)) + (x.uses ? '<div class="faint">' + esc(tx(x.uses)) + '</div>' : '') + (x.note ? '<div class="c-caution">' + esc(tx(x.note)) + '</div>' : '') + (x.anticheat ? '<div class="c-caution">' + esc(tx(x.anticheat)) + '</div>' : '') + '</td>' +
          '<td>' + (x.found ? '<span class="tag accent">' + esc(t('tl_found')) + '</span> <span class="mono small">' + esc(x.version || '') + '</span><div class="mono small faint ell" style="max-width:300px" title="' + esc(x.path || '') + '">' + esc(x.path || '') + '</div>' : x.found === null ? '<span class="tag">' + esc(t('tl_web')) + '</span>' : '<span class="tag line">' + esc(t('tl_missing')) + '</span>') + '</td>' +
          '<td class="r nowrap">' + (x.found && x.launchable !== false ? btn(t('tl_launch'), 'toolLaunch', 'sm', 'data-id="' + esc(x.id) + '"') + ' ' : '') + (x.url ? '<a class="btn sm" href="' + esc(x.url) + '" target="_blank" rel="noopener">' + ic('ext') + esc(x.found === null ? t('open') : t('tl_download')) + '</a>' : '') + (x.page && x.page !== x.url ? ' <a class="btn sm ghost" href="' + esc(x.page) + '" target="_blank" rel="noopener">' + esc(t('tl_page')) + '</a>' : '') + '</td></tr>';
      });
      h += '</tbody></table></div>';
    }
    h += '</section>';
  } else if (tab === 'pastas') {
    h += '<section class="panel"><div class="ptitle">' + esc(t('folders_title')) + '</div><dl class="dl" style="grid-template-columns:160px minmax(0,1fr) auto;align-items:center">' +
      [['data', 'fd_data'], ['reports', 'fd_reports'], ['tools', 'fd_tools']].map(x => '<dt>' + esc(t(x[1])) + '</dt><dd class="mono small ell">' + esc(paths[x[0]] || (x[0] === 'reports' && obj(S.reportHist).folder) || (x[0] === 'tools' && obj(S.tools).tools_dir) || '') + '</dd><dd>' + btn(t('open'), 'openFolder', 'sm', 'data-v="' + x[0] + '"', 'folder') + '</dd>').join('') + '</dl></section>';
    const lines = arr(obj(S.log).lines);
    h += '<section class="panel" style="margin-top:16px"><div class="ptitle">' + esc(t('log_title')) + '<span class="sp">' + btn(t('log_refresh'), 'logRefresh', 'sm', '', 'refresh') + '</span></div>' +
      (S.log == null ? skel(6) : '<div class="logbox">' + (lines.length ? lines.map(l => esc(typeof l === 'string' ? l : (l.t || '') + ' ' + (l.level || '') + ' ' + (l.msg || ''))).join('\n') : esc(t('log_empty'))) + '</div>') + '</section>';
  } else if (tab === 'avancado') {
    const mode = st.demo ? 'demo' : st.dry ? 'dry' : 'real';
    const iv = obj(S.settings).monitor_interval_ms || 1000;
    h += '<section class="panel" style="max-width:860px"><div class="ptitle">' + esc(t('adv_mode')) + '</div><p class="' + (mode === 'real' ? 'muted' : 'c-caution') + '">' + esc(t('adv_' + mode)) + '</p>' +
      '<div class="hr"></div><div style="display:grid;gap:8px;margin-bottom:12px"><label class="chk"><input type="checkbox" data-act="setBool" data-k="auto_restore_point"' + (obj(S.settings).auto_restore_point !== false ? ' checked' : '') + '>' + esc(t('adv_rp_auto')) + '</label>' +
      '<label class="chk"><input type="checkbox" data-act="setBool" data-k="confirm_risky"' + (obj(S.settings).confirm_risky !== false ? ' checked' : '') + '>' + esc(t('adv_confirm')) + '</label></div><label class="field" style="max-width:260px"><span>' + esc(t('adv_mon')) + '</span><select data-act="setMon">' + [500, 1000, 2000].map(v => '<option value="' + v + '"' + (v === iv ? ' selected' : '') + '>' + fmtN(v / 1000, v < 1000 ? 1 : 0) + ' s</option>').join('') + '</select></label></section>';
    h += '<section class="panel" style="max-width:860px;margin-top:16px"><div class="ptitle">' + esc(t('adv_safety')) + '</div><div class="row" style="margin-bottom:10px">' + btn(t('adv_rp'), 'restorePoint', '', '', 'shield') + btn(t('restore_all'), 'restoreAll', 'danger', '', 'undo') + '</div><p class="small faint">' + esc(t('adv_ra_body')) + '</p></section>';
  } else {
    const hw = obj(st.hw);
    h += '<section class="panel" style="max-width:860px"><div class="ptitle">' + esc(t('about_title')) + '</div><dl class="dl" style="grid-template-columns:140px minmax(0,1fr)">' +
      '<dt>' + esc(t('ab_version')) + '</dt><dd class="mono">VOLT ' + esc(st.version || '3') + '</dd>' +
      '<dt>' + esc(t('ab_mode')) + '</dt><dd>' + esc(t('mode_' + (st.demo ? 'demo' : st.dry ? 'dry' : 'real'))) + '</dd>' +
      '<dt>' + esc(t('ab_python')) + '</dt><dd><span class="mono small">' + esc(py.exe || '·') + '</span> <span class="mono muted small">' + esc(py.version || '') + '</span></dd>' +
      '<dt>' + esc(t('ab_backend')) + '</dt><dd class="muted">' + esc(t('ab_backend_v')) + '</dd>' +
      '<dt>' + esc(t('ab_hw')) + '</dt><dd>' + esc(hw.model || '') + '</dd>' +
      '<dt>' + esc(t('ab_data')) + '</dt><dd class="mono small">' + esc(paths.data || '·') + '</dd>' +
      '<dt>' + esc(t('ab_manual')) + '</dt><dd>' + btn(t('ab_open_manual'), 'openManual', 'sm', '', 'ext') + '</dd></dl></section>';
  }
  return h + '</div>';
};

// ---------- rendering entry points ----------
function renderPage() {
  const main = $('#main');
  const st = main.scrollTop;
  const ae = document.activeElement;
  const fid = ae && ae.id && main.contains(ae) ? ae.id : null;
  const frow = ae && ae.closest && ae.closest('.mrow') ? ae.closest('.mrow').dataset.row : null;
  let html;
  try { html = PAGES[S.route.page](); } catch (e) { console.error('VOLT render failed', e); html = errPanel(e); }
  main.innerHTML = html;
  main.scrollTop = st;
  if (fid) { const el = document.getElementById(fid); if (el) { el.focus({preventScroll: true}); if (el.setSelectionRange && el.value) { try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* not a text input */ } } } }
  else if (frow) { const el = $('[data-row="' + cssq(frow) + '"]'); if (el) el.focus({preventScroll: true}); }
  renderStageBar();
  if (S.pendingScroll) {
    const el = $('[data-row="' + cssq(S.pendingScroll) + '"]');
    if (el) { el.scrollIntoView({block: 'center'}); el.focus({preventScroll: true}); S.pendingScroll = null; }
  }
}
function renderListOnly() {
  const el = $('#mlist');
  if (!el) return renderPage();
  const ae = document.activeElement;
  const fr = ae && ae.closest ? ae.closest('.mrow') : null;
  const fid = fr && fr.dataset.row;
  el.innerHTML = listHtml();
  renderStageBar();
  if (fid) { const n = $('[data-row="' + cssq(fid) + '"]'); if (n) n.focus({preventScroll: true}); }
}
function renderAll() { renderHeader(); renderBanners(); renderRail(); renderActbar(); renderDrawer(); renderPage(); }

// ---------- toasts, clipboard ----------
function toast(msg, kind, detail) {
  const box = $('#toasts');
  const el = document.createElement('div');
  el.className = 'toast ' + (kind === 'err' ? 'err' : kind === 'warn' ? 'warn' : '');
  el.setAttribute('role', kind === 'err' ? 'alert' : 'status');
  el.innerHTML = '<div class="b">' + esc(msg) + (detail ? '<div class="d">' + esc(detail) + '</div>' : '') + '</div><button class="icbtn" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button>';
  el.querySelector('button').onclick = () => el.remove();
  box.appendChild(el);
  while (box.children.length > 4) box.removeChild(box.firstChild);
  setTimeout(() => el.remove(), kind === 'err' ? 9000 : 4500);
}
async function copyText(txt) {
  try { await navigator.clipboard.writeText(txt); return true; } catch (e) { /* fall back below */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch (e) { return false; }
}

// ---------- jobs ----------
const DONE = {done: 1, error: 1, cancelled: 1};
function onJob(j, initial) {
  if (!j || !j.id) return;
  const prev = S.jobs[j.id];
  if (!prev) S.jobOrder.push(j.id);
  S.jobs[j.id] = Object.assign({}, prev || {}, j);
  const cur = S.jobs[j.id];
  const statusChanged = !prev || prev.status !== cur.status;
  renderHeader();
  $$('[data-job="' + cssq(j.id) + '"],[data-job-inline="' + cssq(j.id) + '"]').forEach(el => {
    const p = el.querySelector('[data-jpct]'); if (p) p.textContent = fmtN(cur.pct || 0, 0) + '%';
    const b = el.querySelector('[data-jbar]'); if (b) b.style.width = (cur.pct || 0) + '%';
    const m = el.querySelector('[data-jmsg]'); if (m) m.textContent = tx(cur.message);
  });
  if (statusChanged) {
    renderActbar();
    if (S.ui.drawer) renderDrawer();
    if (!initial && DONE[cur.status] && (!prev || !DONE[prev.status])) onJobDone(cur);
    else if (!initial) renderPage();
  }
}
function onJobDone(j) {
  const k = String(j.kind || '');
  const title = tx(j.title);
  if (j.status === 'error') { toast(t('job_err_toast', title), 'err', tx(j.error) + (j.detail ? '\n' + String(j.detail).slice(0, 400) : '')); pushEvent(t('job_err_toast', title) + ' ' + tx(j.error), 'err'); }
  else if (j.status === 'cancelled') pushEvent(title + ': ' + t('job_cancelled'));
  else { const msg = tx(j.message); pushEvent(title + ': ' + (msg || t('job_done'))); toast(msg ? title + ': ' + msg : t('job_ok_toast', title)); }
  const rl = [];
  if (/^scan$/.test(k)) rl.push('scan', 'catalog', 'fixes', 'plan', 'st', 'summary', 'scanHist');
  if (/apply|revert|undo|restore_all|plan|catalog|fix|journal/.test(k)) rl.push('catalog', 'fixes', 'plan', 'journal', 'st', 'games');
  if (/restore_point/.test(k)) rl.push('st', 'plan');
  if (/bench|(^|_)ab($|_)|capture|synthetic|import|lab/.test(k)) rl.push('runs', 'ab', 'catalog');
  if (/stress/.test(k)) rl.push('stressHist');
  if (/(^|_)net/.test(k)) rl.push('net');
  if (/disk/.test(k)) { if (j.status === 'done' && j.result) S.diskScan = j.result; }
  else if (/analyze/.test(k)) { if (j.status === 'done' && j.result) { S.clean = j.result; initCleanSel(); } }
  else if (/clean/.test(k)) { rl.push('st', 'disk'); if (j.status === 'done') S.clean = null; }
  if (/report/.test(k)) { rl.push('reportHist', 'summary'); if (j.status === 'done') S.lastReport = j.result; }
  if (/capture|import/.test(k)) rl.push('procs');
  if (/startup/.test(k)) rl.push('startup');
  if (/program|uninstall/.test(k)) rl.push('programs');
  if (/game|gpu_pref/.test(k)) rl.push('games');
  if (/disk/.test(k)) { renderPage(); return; }
  const need = rl.filter((x, i) => rl.indexOf(x) === i && (S[x] != null || pageKeys().indexOf(x) >= 0));
  load(need, true).then(() => { renderHeader(); renderBanners(); renderPage(); if (S.ui.drawer) renderDrawer(); });
}
async function startJob(path, body, okMsg, method) {
  const res = await api(path, method === 'GET' ? {} : {body: body || {}});
  if (!res) return null;
  const j = res.job || (res.id && res.status ? res : null);
  if (j) onJob(j);
  if (okMsg) toast(okMsg);
  return j || res;
}

// ---------- actions (event delegation via data-act) ----------
function toggleRow(id) { S.ui.open[id] = !S.ui.open[id]; if (S.route.page === 'otimizar') renderListOnly(); else renderPage(); }
function stageFamily(f, mode) {
  const kids = famChildren(f);
  const any = kids.some(i => S.staged[i.id]);
  if (mode === '' || (mode == null && any)) kids.forEach(i => { delete S.staged[i.id]; });
  else {
    const pend = kids.filter(i => /original|drifted|unknown|partial/.test(i.state));
    if (pend.length) pend.forEach(i => { S.staged[i.id] = 'apply'; });
    else kids.filter(i => /applied|pending_reboot/.test(i.state)).forEach(i => { S.staged[i.id] = 'restore'; });
  }
  S.profile = null;
}
function stageToggle(id, mode, sheet) {
  if (String(id).indexOf('fam:') === 0) {
    stageFamily(id.slice(4), mode);
    if (sheet) { openModal(planSheetHtml()); return; }
    if (S.route.page === 'otimizar') renderListOnly(); else renderPage();
    return;
  }
  const it = itemById(id);
  if (!it) return;
  if (it.kind === 'guide') return toggleRow(id);
  if (it.kind === 'no') { toast(t('no_toast'), 'warn'); return; }
  if (S.staged[id] && !mode) delete S.staged[id];
  else if (mode === 'restore' || (/applied|pending_reboot/.test(it.state))) S.staged[id] = 'restore';
  else if (it.state === 'at_target') { toast(t('at_target_toast')); return; }
  else if (it.state === 'na') { toast(t('na_toast')); return; }
  else S.staged[id] = 'apply';
  S.profile = null;
  if (sheet) { openModal(planSheetHtml()); return; }
  if (S.route.page === 'otimizar') renderListOnly(); else renderPage();
}
async function applyProfile(v) {
  if (!v) v = S.ui.profile || obj(S.settings).profile || obj(S.plan).profile || 'competitive';
  const its = items();
  S.staged = {};
  if (v === 'original') its.filter(i => /applied|pending_reboot|drifted/.test(i.state) && i.kind !== 'guide').forEach(i => { S.staged[i.id] = 'restore'; });
  else {
    if (S.ui.profile !== v || !S.plan || S.plan._err) { S.ui.profile = v; await load(['plan'], true); }
    const pend = items().filter(i => (i.kind === 'change' || i.kind === 'fix') && !i.dismissed && /original|drifted|unknown|partial/.test(i.state));
    const ids = {};
    listOf(S.plan, 'items').forEach(p => {
      if (!p || p.auto === false || p.kind === 'guide') return;
      arr(p.ids).concat(p.ref ? [p.ref] : []).forEach(x => { ids[x] = 1; });
    });
    let sel = pend.filter(i => ids[i.id] || (i.family && ids[i.family]));
    if (!Object.keys(ids).length) sel = pend.filter(i => i.recommended);
    sel.forEach(i => { S.staged[i.id] = 'apply'; });
  }
  const n = Object.keys(S.staged).length;
  if (!n) { S.profile = null; toast(t('prof_nothing', profLabel(v))); if (S.route.page === 'otimizar') renderPage(); return; }
  S.profile = v;
  if (S.route.page === 'otimizar') renderPage();
  openModal(planSheetHtml());
}
async function doPlanApply() {
  const sl = stagedLists();
  const rp = $('#ps-rp');
  const wantRp = !!(rp && rp.checked && !rp.disabled);
  const a = sl.apply.map(i => i.id), r = sl.restore.map(i => i.id);
  const prof = S.profile;
  closeModal(true);
  S.staged = {}; S.profile = null;
  if (S.route.page === 'otimizar') renderPage(); else renderStageBar();
  if (a.length) await startJob('/api/plan/apply', {profile: prof || 'custom', ids: a, restore_point: wantRp});
  if (r.length) await startJob('/api/catalog/revert', {ids: r});
  toast(t('ps_sent', a.length + r.length));
  S.ui.drawer = true; renderDrawer();
}
async function saveDismiss(id, reason) {
  const res = await api('/api/catalog/dismiss', {body: {id: id, reason: reason == null ? null : String(reason)}});
  if (res == null) return;
  delete S.staged[id];
  S._itemsCache = null;
  await load(['catalog', 'fixes', 'settings'], true);
  renderPage();
}
function showKeys() {
  openModal('<div class="sheet"><div class="sh-h"><h2>' + esc(t('kb_title')) + '</h2><span class="spacer"></span><button class="icbtn" data-act="modalClose" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button></div><div class="sh-b" style="padding:14px 20px 18px"><div class="overlay-keys">' +
    '<span><kbd>1</kbd> ... <kbd>0</kbd></span><span>' + esc(t('kb_pages')) + ': ' + PAGES_ORDER.map(p => esc(t('nav_' + p))).join(', ') + '</span>' +
    '<span><kbd>/</kbd></span><span>' + esc(t('kb_search')) + '</span><span><kbd>?</kbd></span><span>' + esc(t('kb_help')) + '</span><span><kbd>Esc</kbd></span><span>' + esc(t('kb_esc')) + '</span>' +
    '<span><kbd>↑</kbd><kbd>↓</kbd> <kbd>Espaço</kbd> <kbd>Enter</kbd> <kbd>m</kbd></span><span>' + esc(t('kb_list')) + '</span></div></div></div>');
}
function setLang(l) {
  S.langFixed = true;
  setLangLocal(l);
  try { localStorage.setItem('volt_lang', S.lang); } catch (e) { /* storage blocked */ }
  api('/api/settings', {body: {lang: S.lang}, quiet: true}).then(r => { if (r) S.settings = Object.assign({}, obj(S.settings), {lang: S.lang}); });
  renderAll();
}
const ACT = {
  go: el => { location.hash = el.dataset.to; },
  goto: el => go(el.dataset.p, el.dataset.t, el.dataset.item ? {item: el.dataset.item} : null),
  rerender: () => renderPage(),
  lang: el => setLang(el.dataset.v),
  drawer: () => { S.ui.drawer = !S.ui.drawer; if (S.ui.drawer && S.journal == null) load(['journal', 'catalog']).then(renderDrawer); renderDrawer(); },
  elevate: async () => { const r = await api('/api/elevate', {body: {}}); if (!r) return; if (r.ok === false) toast(r.message ? tx(r.message) : t('elevate_sim'), 'warn'); else if (!r.already) toast(t('elevate_sent')); },
  toggleRow: el => toggleRow(el.dataset.id),
  stage: el => stageToggle(el.dataset.id, el.dataset.mode || null, !!el.dataset.sheet),
  clearStage: () => { S.staged = {}; S.profile = null; renderPage(); },
  planSheet: () => openModal(planSheetHtml()),
  planApply: () => doPlanApply(),
  modalClose: () => closeModal(false),
  modalOk: () => { const d = {}; $$('#modal input').forEach(i => { d[i.id] = i.type === 'checkbox' ? i.checked : i.value; }); S.modalData = d; closeModal(true); },
  profile: el => applyProfile(el.dataset.v),
  area: el => { S.ui.area = el.dataset.v; renderPage(); },
  ckF: el => { S.ui.checks = el.dataset.v; S.ui.checksAll = false; renderPage(); },
  toggleUi: el => { S.ui[el.dataset.k] = !S.ui[el.dataset.k]; renderPage(); },
  toggleOpen: el => { const k = el.dataset.k; S.ui.open[k] = !S.ui.open[k]; if (/^grp:/.test(k)) renderDrawer(); else renderPage(); },
  actF: el => { S.ui.actF = el.dataset.v; renderDrawer(); },
  cancelJob: el => api('/api/jobs/' + encodeURIComponent(el.dataset.id) + '/cancel', {body: {}}),
  undo: async el => { const ids = el.dataset.ids.split(',').filter(Boolean); if (await startJob('/api/journal/undo', {ids: ids})) toast(t('undo_sent')); },
  restoreAll: async () => {
    const legacy = listOf(S.journal, 'entries').filter(e => e && /legacy/.test(String(e.source || '')) && e.status === 'applied').length;
    if (await confirmBox(t('ra_title'), esc(t('ra_body', legacy)), t('ra_btn'), true)) startJob('/api/restore_all', {}, t('undo_sent'));
  },
  copyJob: async el => { const j = S.jobs[el.dataset.id]; if (j && await copyText(tx(j.title) + '\n' + tx(j.error) + '\n' + (j.detail || ''))) toast(t('copied')); },
  scan: () => { if (!jobOfKind(/^scan$/)) startJob('/api/scan', {}, t('scan_sent')); },
  report: () => startJob('/api/report', {options: S.ui.rptOpt}, t('rp_sent')),
  copySummary: async () => {
    const d = await api('/api/report/summary');
    const txt = d ? (typeof d === 'string' ? d : d.text || d.md || d.summary_md || '') : '';
    if (!txt) return;
    S.summary = d;
    toast((await copyText(txt)) ? t('copied') : t('copy_fail'), 'info');
  },
  openFolder: el => api('/api/open', {body: {what: el.dataset.v}}),
  dismiss: async el => {
    const it = itemById(el.dataset.id);
    if (!it) return;
    const ok = await confirmBox(t('dismiss_title', tx(it.title)), esc(t('dismiss_reason')), t('act_dismiss'), false, '<input type="text" id="dis-reason" style="width:100%;margin-top:12px" placeholder="' + esc(t('dismiss_ph')) + '">');
    if (ok) saveDismiss(it.id, obj(S.modalData)['dis-reason'] || '');
  },
  undismiss: el => saveDismiss(el.dataset.id, null),
  measureItem: el => { S.ui.abTarget = el.dataset.id; const it = itemById(el.dataset.id); if (it && it.measurable === 'needs_game_capture') S.ui.abWork = 'game'; go('medir', 'comparar'); setTimeout(() => { const p = $$('.panel').pop(); if (p) p.scrollIntoView({block: 'start'}); }, 80); },
  stagePin: () => { S.staged = {}; stageFamily('game_gpu_pref', 'apply'); const gp = itemById('game_gpu_pref'); if (gp && /original|drifted|partial|unknown/.test(gp.state)) S.staged.game_gpu_pref = 'apply'; openModal(planSheetHtml()); },
  famStage: el => { stageFamily(el.dataset.f, el.dataset.v || ''); renderListOnly(); },
  abSel: el => { S.ui.abSel = el.dataset.id; renderPage(); },
  abStart: async () => {
    const body = {target: S.ui.abTarget, workload: S.ui.abWork, rounds: S.ui.abRounds};
    if (S.ui.abWork === 'game') { body.process = S.ui.capProc || undefined; body.pid = S.ui.capPid || undefined; }
    const j = await startJob('/api/bench/ab', body, t('lab_sent'));
    if (j && j.id && S.ui.abWork === 'game') { S.gameAb = S.gameAb || {}; S.gameAb[j.id] = 1; renderPage(); }
  },
  abContinue: el => api('/api/bench/ab/continue', {body: {job: el.dataset.id}}),
  procRefresh: async () => { await load(['procs', 'games'], true); renderPage(); },
  capSel: el => { S.ui.capSel = el.dataset.id; renderPage(); },
  capStart: () => {
    const lbl = $('#cap-label');
    if (!S.ui.capProc) { toast(t('cap_proc_none'), 'warn'); return; }
    startJob('/api/bench/capture', {pid: S.ui.capPid || undefined, process: S.ui.capProc, seconds: S.ui.capSec, delay: S.ui.capCountdown ? 10 : 3, label: lbl ? lbl.value : ''}, t('cap_sent'));
  },
  importCsv: () => { const p = $('#imp-path'); if (p && p.value.trim()) startJob('/api/bench/import', {path: p.value.trim()}, t('imp_sent')); },
  quickStart: () => startJob('/api/bench/synthetic', {}, t('qt_sent')),
  netStart: () => startJob('/api/net/test', {}, t('net_sent')),
  stressKind: el => { S.ui.stressKind = el.dataset.v; renderPage(); },
  stressStart: () => startJob('/api/stress', {kind: S.ui.stressKind, seconds: S.ui.stressSec}, t('stb_sent')),
  gpuWindow: () => startJob('/api/stress', {kind: 'gpu', seconds: S.ui.stressSec || 120}, t('stb_sent')),
  cleanAnalyze: () => startJob('/api/cleaner/analyze', null, null, 'GET'),
  cleanRun: async () => {
    const si = cleanSelInfo();
    if (!si.groups.length) return;
    const extra = si.recycle ? '<p class="note caution" style="margin-top:12px">' + esc(t('cl_conf_recycle', Btxt(si.recycle.bytes))) + '</p>' : '';
    if (await confirmBox(t('cl_conf_title', Btxt(si.bytes)), esc(t('cl_conf_body')), t('cl_conf_btn', Btxt(si.bytes)), true, extra)) startJob('/api/cleaner/run', {ids: si.groups.map(g => g.id)}, t('cl_sent'));
  },
  startupSet: async el => {
    const on = el.dataset.v === '1';
    const e = listOf(S.startup, 'entries').filter(x => x.id === el.dataset.id)[0];
    if (!e || !!e.enabled === on) return;
    const r = await api('/api/startup/set', {body: {id: el.dataset.id, enabled: on}});
    if (r == null) return;
    const j = r.job || (r.id && r.status ? r : null);
    if (j) onJob(j);
    else { toast(t('su_ok')); await load(['startup'], true); renderPage(); }
  },
  uninstall: async el => { if (await confirmBox(t('pg_conf_title', el.dataset.name), esc(t('pg_conf_body')), t('pg_uninstall'), true)) startJob('/api/programs/uninstall', {id: el.dataset.id}, t('pg_sent')); },
  diskAnalyze: () => { S.diskStack = []; startJob('/api/disk?root=' + encodeURIComponent(S.ui.diskRoot || ''), null, null, 'GET'); },
  diskDrill: el => { if (S.diskScan) { S.diskStack = (S.diskStack || []).concat([S.diskScan]); } startJob('/api/disk?root=' + encodeURIComponent(el.dataset.id), null, null, 'GET'); },
  diskBack: () => { const st = S.diskStack || []; if (st.length) { S.diskScan = st.pop(); S.diskStack = st; renderPage(); } },
  toolLaunch: el => api('/api/tools/launch', {body: {id: el.dataset.id}}),
  toolsRecheck: async () => { S.tools = null; renderPage(); await load(['tools'], true); renderPage(); },
  logRefresh: async () => { await load(['log'], true); renderPage(); },
  restorePoint: () => startJob('/api/restore_point', {}, t('adv_rp_sent')),
  openManual: () => { window.open('/manual', 'volt_manual'); },
  step: el => {
    const i = +el.dataset.i;
    if (i === 0) ACT.scan(); else if (i === 1) applyProfile('recommended'); else if (i === 2) { S.ui.drawer = true; renderDrawer(); }
    else if (i === 3) go('medir', 'comparar'); else go('relatorio');
  }
};
const CHG = {
  uiSet: el => { S.ui[el.dataset.k] = el.dataset.num ? +el.value : el.value; if (el.dataset.k === 'diskRoot') return; renderPage(); },
  uiChk: el => { S.ui[el.dataset.k] = el.checked; },
  capProc: el => { S.ui.capProc = el.value; S.ui.capPid = el.dataset.pid ? +el.dataset.pid : null; const o = $('#cap-other'); if (o) o.value = ''; },
  capOther: el => { if (el.value.trim()) { S.ui.capProc = el.value.trim(); S.ui.capPid = null; $$('input[name=capproc]').forEach(r => { r.checked = false; }); } },
  setBool: async el => { const k = el.dataset.k, v = el.checked; const body = {}; body[k] = v; if (await api('/api/settings', {body: body})) { S.settings = Object.assign({}, obj(S.settings), body); toast(t('adv_saved')); } },
  cleanToggle: el => { S.cleanSel[el.dataset.id] = el.checked; renderPage(); },
  rptOpt: el => { S.ui.rptOpt[el.dataset.k] = el.checked; },
  gpuPref: async el => {
    const g = listOf(S.games, 'games').filter(x => (x.id || x.exe) === el.dataset.id)[0] || {};
    const r = await api('/api/games/gpu_pref', {body: {id: el.dataset.id, exe: g.exe, pref: +el.value}});
    if (r == null) { renderPage(); return; }
    const j = r.job || (r.id && r.status ? r : null);
    if (j) onJob(j); else { toast(t('g_set_ok')); await load(['games'], true); renderPage(); }
  },
  setMon: async el => { const v = +el.value; if (await api('/api/settings', {body: {monitor_interval_ms: v}})) { S.settings = Object.assign({}, obj(S.settings), {monitor_interval_ms: v}); toast(t('adv_saved')); monitorSchedule(); } }
};
document.addEventListener('click', e => {
  const m = $('#modal');
  if (e.target === m) { closeModal(false); return; }
  const el = e.target.closest ? e.target.closest('[data-act]') : null;
  if (!el || el.tagName === 'SELECT' || (el.tagName === 'INPUT')) return;
  const fn = ACT[el.dataset.act];
  if (!fn) return;
  try { const r = fn(el, e); if (r && r.catch) r.catch(err => { console.error(err); toast(String(err && err.message || err), 'err'); }); } catch (err) { console.error(err); toast(String(err && err.message || err), 'err'); }
});
document.addEventListener('change', e => { const el = e.target; const a = el && el.dataset ? el.dataset.act : null; if (a && CHG[a]) { try { CHG[a](el, e); } catch (err) { console.error(err); } } });
document.addEventListener('input', e => {
  if (e.target.id === 'q') { S.ui.q = e.target.value; renderListOnly(); }
  else if (e.target.id === 'cap-other') CHG.capOther(e.target);
  else if (e.target.id === 'cap-label') S.ui.capLabel = e.target.value;
});
document.addEventListener('keydown', e => {
  const tg = (e.target.tagName || '').toLowerCase();
  const typing = tg === 'input' || tg === 'textarea' || tg === 'select' || e.target.isContentEditable;
  const modalOpen = $('#modal').classList.contains('open');
  if (e.key === 'Escape') {
    if (modalOpen) { closeModal(false); e.preventDefault(); return; }
    if (S.ui.drawer) { S.ui.drawer = false; renderDrawer(); return; }
    if (typing) { e.target.blur(); return; }
    const op = Object.keys(S.ui.open).filter(k => S.ui.open[k] && !/^grp:/.test(k));
    if (op.length) { op.forEach(k => { delete S.ui.open[k]; }); renderPage(); }
    return;
  }
  if (modalOpen) { if (e.key === 'Enter' && tg === 'input' && e.target.id === 'dis-reason') ACT.modalOk(); return; }
  if (typing || e.ctrlKey || e.altKey || e.metaKey) return;
  if (/^[0-9]$/.test(e.key)) { const ix = e.key === '0' ? 9 : +e.key - 1; if (PAGES_ORDER[ix]) { e.preventDefault(); go(PAGES_ORDER[ix]); } return; }
  if (e.key === '/') { e.preventDefault(); if (S.route.page !== 'otimizar' || /jogos|guias|dispensadas/.test(S.route.tab)) go('otimizar', 'todas'); setTimeout(() => { const q = $('#q'); if (q) q.focus(); }, 60); return; }
  if (e.key === '?') { e.preventDefault(); showKeys(); return; }
  const row = e.target.closest ? e.target.closest('.mrow') : null;
  if (row) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const rows = $$('.mrow'); const i = rows.indexOf(row); const n = rows[clamp(i + (e.key === 'ArrowDown' ? 1 : -1), 0, rows.length - 1)]; if (n) n.focus(); }
    else if (e.key === ' ') { e.preventDefault(); stageToggle(row.dataset.id); }
    else if (e.key === 'Enter') { e.preventDefault(); toggleRow(row.dataset.id); }
    else if (e.key === 'm') { const it = itemById(row.dataset.id); if (it && /in_session|needs_game_capture/.test(it.measurable || '')) ACT.measureItem({dataset: {id: it.id}}); }
  } else if (e.key === 'ArrowDown' && S.route.page === 'otimizar') { const r = $('.mrow'); if (r) { e.preventDefault(); r.focus(); } }
});

// ---------- live updates: one EventSource, polling fallback, heartbeat, monitor ----------
let ES = null, esFails = 0, pollTimer = null, monTimer = null, lastSeq = 0, reloadTimer = null;
const PENDING_RELOAD = {};
function scheduleReload(keys) {
  keys.forEach(k => { if (S[k] != null) PENDING_RELOAD[k] = 1; });
  if (reloadTimer) return;
  reloadTimer = setTimeout(() => {
    reloadTimer = null;
    const ks = Object.keys(PENDING_RELOAD);
    ks.forEach(k => { delete PENDING_RELOAD[k]; });
    if (ks.length) load(ks, true).then(() => { renderHeader(); renderBanners(); renderPage(); if (S.ui.drawer) renderDrawer(); });
  }, 400);
}
function resync() {
  const ks = Object.keys(LOADERS).filter(k => S[k] != null && !S.loading[k]);
  load(ks, true).then(renderAll);
  api('/api/jobs', {quiet: true}).then(d => { if (d) listOf(d, 'jobs').forEach(j => onJob(j)); });
}
function handleEvent(e) {
  if (!e || typeof e !== 'object') return;
  if (isNum(e.seq)) lastSeq = Math.max(lastSeq, +e.seq);
  const kind = e.kind || (e.status && e.id ? 'job' : null);
  const data = e.kind ? e.data : e;
  if ((kind === 'oc' || kind === 'overlay' || kind === 'session') && typeof window.__voltEvent === 'function') { try { window.__voltEvent(kind, data); } catch (err) { console.error(err); } }
  switch (kind) {
    case 'snapshot': {
      const d = obj(data);
      S.st = Object.assign({}, obj(S.st), {admin: d.admin, limited: d.limited, demo: d.demo, dry: d.dry});
      arr(d.jobs).forEach(j => onJob(j, true));
      if (d.lang && !S.langFixed && d.lang !== S.lang) { setLangLocal(d.lang); renderAll(); } else { renderHeader(); renderBanners(); }
      if (S.shutdown) { S.shutdown = false; renderBanners(); }
      break;
    }
    case 'job': onJob(data); break;
    case 'sensor': case 'monitor': onMonitor(data); break;
    case 'state': S.st = Object.assign({}, obj(S.st), obj(data)); renderHeader(); renderBanners(); break;
    case 'settings':
      S.settings = Object.assign({}, obj(S.settings), obj(data)); S._itemsCache = null;
      if (data && data.lang && !S.langFixed && data.lang !== S.lang) { setLangLocal(data.lang); renderAll(); }
      break;
    case 'resync': resync(); break;
    case 'shutdown': S.shutdown = true; renderBanners(); break;
    case 'elevated': if (data && data.ok) toast(t('elevated_ok')); else toast(t('elevated_fail'), 'err', data ? tx(data.error) : ''); break;
    case 'log': if (data && (data.level === 'error' || data.level === 'warn')) pushEvent(String(data.msg || data.message || ''), data.level); break;
    case 'journal': scheduleReload(['journal', 'catalog']); break;
    case 'catalog': scheduleReload(['catalog', 'fixes', 'plan']); break;
    case 'scan': scheduleReload(['scan', 'catalog', 'plan', 'st']); break;
    case 'bench_run': scheduleReload(['runs', 'ab']); break;
    case 'report': scheduleReload(['reportHist', 'summary']); break;
    default: break;
  }
}
function startEvents() {
  if (ES) return;
  if (!window.EventSource) { startPolling(); return; }
  try { ES = new EventSource('/api/events'); } catch (err) { ES = null; startPolling(); return; }
  ES.onopen = () => { esFails = 0; stopPolling(); if (S.offline) { S.offline = false; renderBanners(); } };
  ES.onmessage = ev => { let e; try { e = JSON.parse(ev.data); } catch (err) { return; } handleEvent(e); };
  ES.onerror = () => {
    esFails++;
    if (esFails >= 3 || ES.readyState === 2) {
      ES.close(); ES = null;
      startPolling();
      setTimeout(startEvents, 20000);
    }
  };
}
function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(async () => {
    const d = await api('/api/events?poll=1&since=' + lastSeq, {quiet: true});
    if (!d) return;
    if (d.resync) resync();
    listOf(d, 'events').forEach(handleEvent);
    if (isNum(d.seq)) lastSeq = Math.max(lastSeq, +d.seq);
  }, 1500);
}
function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }
function onMonitor(s) {
  if (!s || typeof s !== 'object') return;
  S.mon = s;
  S.tele.push(s);
  if (S.tele.length > 240) S.tele.splice(0, S.tele.length - 240);
  const live = $('#live');
  if (live) live.outerHTML = liveHtml();
  const tele = $('#tele');
  if (tele) tele.outerHTML = teleHtml();
}
function monitorSchedule() {
  if (monTimer) { clearInterval(monTimer); monTimer = null; }
  const r = S.route;
  const base = +obj(S.settings).monitor_interval_ms || 1000;
  let iv = 0;
  if (r.page === 'medir' && (r.tab === 'estabilidade' || r.tab === 'comparar')) iv = base;
  else if (r.page === 'inicio') iv = Math.max(2000, base);
  else if (jobOfKind(/stress/)) iv = base;
  if (!iv) return;
  const tick = async () => { if (document.hidden) return; const s = await api('/api/monitor', {quiet: true}); if (s) onMonitor(s); };
  tick();
  monTimer = setInterval(tick, iv);
}

// ---------- boot ----------
async function boot() {
  try { const l = localStorage.getItem('volt_lang'); if (l) setLangLocal(l); } catch (e) { /* storage blocked */ }
  S.route = parseHash();
  renderAll();
  window.addEventListener('hashchange', onRoute);
  await load(['st', 'settings']);
  const jl = await api('/api/jobs', {quiet: true});
  if (jl) listOf(jl, 'jobs').forEach(j => onJob(j, true));
  renderAll();
  await ensureData();
  startEvents();
  setInterval(() => { api('/api/heartbeat', {body: {}, quiet: true}); }, 5000);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    api('/api/heartbeat', {body: {}, quiet: true});
    if (!ES || ES.readyState === 2) { if (ES) { try { ES.close(); } catch (e) { /* already closed */ } ES = null; } startEvents(); }
  });
  window.addEventListener('pagehide', () => { try { navigator.sendBeacon('/api/bye'); } catch (e) { /* beacon unsupported */ } });
  setInterval(renderActbar, 30000);
  monitorSchedule();
  S.booted = true;
  window.__voltReady = true;
}
window.addEventListener('error', ev => { try { toast(t('err_render'), 'err', String(ev.message || '')); } catch (e) { /* toast itself failed */ } });
// boot() runs from app_tail.html, after the VOLT 4 page files in ui/js/ have registered.


