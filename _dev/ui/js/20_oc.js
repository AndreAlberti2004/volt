/* ======================================================================================
   VOLT 4 · D3 pages, part 1: shared page kit (window.VD3) + Overclock (#/oc).
   Appended after app.js in the same <script>. Every file is wrapped in an IIFE so its names
   never collide with the base UI or the other agents' files. No inline handlers, no eval.
   ====================================================================================== */
(function () {
  'use strict';
  const VD3 = window.VD3 = window.VD3 || {};
  const RM = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
  VD3.rm = RM;

  // ---------- page registration (rail order, icons, labels) ----------
  Object.assign(ICONS, {
    chip: '<rect x="4" y="4" width="8" height="8" rx="1"/><path d="M6.5 1.8V4M9.5 1.8V4M6.5 12v2.2M9.5 12v2.2M1.8 6.5H4M1.8 9.5H4M12 6.5h2.2M12 9.5h2.2"/><path d="M7.9 5.6 6.6 8.2h2.6L8 10.6"/>',
    layers: '<rect x="2.5" y="3" width="11" height="8" rx="1"/><path d="M4.6 5.4h2.6M4.6 7.4h3.6"/><path d="M5.5 13.5h5"/>',
    wave: '<path d="M1.8 12.5h12.4"/><path d="M2.5 10.5 5 6.5l2.5 2.5 3-5.5 3 4"/>',
    pulse: '<path d="M1.8 8.4h2.6l1.5-3.6 2.4 7 1.8-4.6.9 1.2h3.2"/>',
    grip: '<circle cx="6" cy="4" r=".6"/><circle cx="10" cy="4" r=".6"/><circle cx="6" cy="8" r=".6"/><circle cx="10" cy="8" r=".6"/><circle cx="6" cy="12" r=".6"/><circle cx="10" cy="12" r=".6"/>',
    up: '<path d="M4 9.8 8 5.8l4 4"/>', down: '<path d="M4 6.2 8 10.2l4-4"/>',
    lock: '<rect x="3.5" y="7" width="9" height="6.5" rx="1"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7"/>',
    therm: '<path d="M6.5 9.4V3.5a1.5 1.5 0 0 1 3 0v5.9a2.8 2.8 0 1 1-3 0z"/><path d="M8 6v5"/>',
    stop: '<rect x="4" y="4" width="8" height="8" rx="1"/>', rec: '<circle cx="8" cy="8" r="4.2"/>',
    check: '<path d="M3.4 8.4 6.5 11.4 12.6 4.8"/>', warn: '<path d="M8 2.4 14 13H2z"/><path d="M8 6.6v3M8 11.3v.1"/>'
  });
  Object.assign(PAGE_ICON, {oc: 'chip', overlay: 'layers', sessoes: 'wave', saude: 'pulse'});
  (function insertPages() {
    const at = PAGES_ORDER.indexOf('medir');
    const add = ['oc', 'overlay', 'sessoes', 'saude'].filter(p => PAGES_ORDER.indexOf(p) < 0);
    PAGES_ORDER.splice(at >= 0 ? at + 1 : PAGES_ORDER.length, 0, ...add);
  })();

  addStr({
    nav_oc: P('Overclock', 'Overclock'), nav_overlay: P('Overlay', 'Overlay'), nav_sessoes: P('Sessões', 'Sessions'), nav_saude: P('Saúde', 'Health'),
    d3_sample: P('Dados de exemplo', 'Sample data'),
    d3_sample_tip: P('O serviço desta página ainda não respondeu; mostrando dados de exemplo até ele responder.', 'This page\'s service has not answered yet; showing sample data until it does.'),
    d3_saved: P('Salvo', 'Saved'), d3_saving: P('Salvando…', 'Saving…'),
    d3_sec: P('{0} s', '{0} s'), d3_min: P('{0} min', '{0} min'), d3_hm: P('{0} h {1} min', '{0} h {1} min'),
    d3_cancel: P('Cancelar', 'Cancel'), d3_close: P('Fechar', 'Close'),
    d3_now: P('agora', 'now'), d3_ago: P('há {0}', '{0} ago'), d3_loading: P('Carregando…', 'Loading…')
  });

  // ---------- data: real API first, sample data only when the route is missing (HTTP 404) ----------
  // VD3.fake[feature]: showing sample data. VD3.missing[feature]: the backend answered 404 for it, so sample POSTs
  // are allowed. A 400/403/409/500 is a real answer and is never turned into a pretend success.
  VD3.fake = {}; VD3.missing = {};
  VD3.req = async function (path, body) {
    const init = {method: body === undefined ? 'GET' : 'POST', headers: {}, credentials: 'same-origin', cache: 'no-store'};
    if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); init.headers['X-Volt-CSRF'] = csrf(); }
    let r;
    try { r = await fetch(path, init); } catch (e) { return {status: 0, data: null, err: e}; }
    let data = null;
    try { const txt = await r.text(); data = txt ? JSON.parse(txt) : {}; } catch (e) { data = {}; }
    if ((r.status === 401 || r.status === 403) && !S.authLost) { S.authLost = true; try { renderBanners(); } catch (e) { /* banner is cosmetic */ } }
    return {status: r.status, ok: r.ok, data: data};
  };
  VD3.get = async function (path, feature, fakeFn) {
    const d = await api(path, {quiet: true});
    if (d != null && !(d && d._stub)) { VD3.fake[feature] = false; VD3.missing[feature] = false; return d; }
    VD3.fake[feature] = true;
    return fakeFn ? fakeFn() : null;
  };
  // opt.hw: the POST changes hardware. It never uses sample data and the caller must check r.ok.
  // Returns the JSON body on 2xx; null after an error toast otherwise.
  VD3.post = async function (path, body, feature, fakeFn, opt) {
    opt = opt || {};
    if (!opt.hw && VD3.missing[feature] && fakeFn) return fakeFn(body);
    const r = await VD3.req(path, body || {});
    if (r.status === 404 && fakeFn && !opt.hw) { VD3.missing[feature] = true; VD3.fake[feature] = true; return fakeFn(body); }
    if (r.status === 0) { toast(t('err_offline'), 'err', String(r.err && r.err.message || r.err)); return null; }
    if (!r.ok) { const d = obj(r.data); toast(d.error ? tx(d.error) : t('err_http', r.status), 'err', d.detail ? String(d.detail) : path); return null; }
    return r.data;
  };
  VD3.sampleTag = function (feature) {
    return VD3.fake[feature] ? '<span class="tag line v3-sample" title="' + esc(t('d3_sample_tip')) + '">' + esc(t('d3_sample')) + '</span>' : '';
  };

  // ---------- one ticker for every live page (stops when the page is hidden or left) ----------
  const LOOPS = {};
  VD3.loop = function (page, key, ms, fn) { LOOPS[page + ':' + key] = {page: page, ms: ms, fn: fn, last: 0, busy: false}; };
  VD3.unloop = function (page, key) { delete LOOPS[page + ':' + key]; };
  setInterval(() => {
    if (document.hidden) return;
    const now = Date.now();
    Object.keys(LOOPS).forEach(k => {
      const L = LOOPS[k];
      if (L.page !== S.route.page && L.page !== '*') return;
      if (L.busy || now - L.last < L.ms) return;
      L.last = now; L.busy = true;
      let r;
      try { r = L.fn(); } catch (e) { console.error(e); }
      if (r && r.then) r.then(() => { L.busy = false; }, e => { L.busy = false; console.error(e); }); else L.busy = false;
    });
  }, 100);
  // Run after renderPage() has put the page's html in place (canvas drawing, focus).
  VD3.mount = function (fn) { Promise.resolve().then(() => { try { fn(); } catch (e) { console.error(e); } }); };
  VD3.onPage = p => S.route.page === p;
  VD3.rerender = function (p) { if (S.route.page === p) renderPage(); };

  // ---------- colors (read from tokens once per mount, so the canvas matches the CSS) ----------
  VD3.col = function () {
    const cs = getComputedStyle(document.documentElement);
    const g = (names, fb) => { for (let i = 0; i < names.length; i++) { const v = cs.getPropertyValue(names[i]).trim(); if (v) return v; } return fb; };
    return {
      bg: g(['--bg'], '#14161A'), surface: g(['--surface'], '#1A1D22'), raised: g(['--raised'], '#22262C'),
      line: g(['--line'], '#2C3138'), lineS: g(['--line-strong'], '#3D434D'),
      text: g(['--text'], '#E8EAED'), t2: g(['--text-2'], '#A9AFB8'), t3: g(['--text-3'], '#878E9A'),
      accent: g(['--accent'], '#5CCFFF'), gain: g(['--gain', '--ok'], '#5BD08A'), loss: g(['--loss', '--bad'], '#FF7070'),
      caution: g(['--caution', '--warn'], '#F2B14C'), heat: g(['--heat', '--temp'], '#FF8A4C'),
      mono: g(['--mono'], 'Consolas, monospace'), ui: g(['--ui'], 'Segoe UI, sans-serif'), display: g(['--display'], 'Bahnschrift, Segoe UI, sans-serif'),
      sunken: g(['--sunken'], '#060708'), grid: g(['--grid-major'], 'rgba(255,255,255,.05)'),
      ch1: g(['--ch1'], '#FFD91A'), ch2: g(['--ch2'], '#38CFE0'), ch3: g(['--ch3'], '#F062C8'), ch4: g(['--ch4'], '#8C8CFF'),
      heatStops: [0, 1, 2, 3, 4, 5].map(i => g(['--heat-' + i], ['#2A2F6B', '#6A2A9E', '#C42E6E', '#F05A28', '#FFB21A', '#FFF3C4'][i]))
    };
  };
  // Thermal (iron) ramp from DESIGN.md: 40 / 55 / 70 / 80 / 88 / 95 °C stops.
  const HEAT_T = [40, 55, 70, 80, 88, 95];
  VD3.heat = function (c) {
    const st = VD3.col().heatStops;
    if (!isNum(c)) return st[0];
    c = +c; if (c <= HEAT_T[0]) return st[0]; if (c >= HEAT_T[5]) return st[5];
    let i = 0; while (c > HEAT_T[i + 1]) i++;
    const f = (c - HEAT_T[i]) / (HEAT_T[i + 1] - HEAT_T[i]);
    const hx = h => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
    const a = hx(st[i]), b = hx(st[i + 1]);
    return 'rgb(' + a.map((v, k) => Math.round(v + (b[k] - v) * f)).join(',') + ')';
  };
  VD3.heatPct = c => isNum(c) ? clamp((c - 30) / 70, 0, 1) : 0;
  VD3.alpha = function (hex, a) {
    const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(String(hex).trim());
    if (!m) return hex;
    let h = m[1]; if (h.length === 3) h = h.split('').map(c => c + c).join('');
    return 'rgba(' + parseInt(h.slice(0, 2), 16) + ',' + parseInt(h.slice(2, 4), 16) + ',' + parseInt(h.slice(4, 6), 16) + ',' + a + ')';
  };

  // ---------- canvas helpers (no libraries) ----------
  VD3.canvas = function (cv) {
    if (!cv) return null;
    const r = cv.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(10, Math.round(r.width)), h = Math.max(10, Math.round(r.height));
    if (cv.width !== w * dpr || cv.height !== h * dpr) { cv.width = w * dpr; cv.height = h * dpr; }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return {ctx: ctx, w: w, h: h};
  };
  // series: [{vals:[], color, fill:bool, width, axis:'l'|'r', dash}] ; opt: {min,max,rmin,rmax,grid:n,fmt,rfmt,marks:[{v,color,label,axis}],pad, xlabels:[..]}
  VD3.lines = function (cv, series, opt) {
    const c = VD3.canvas(cv); if (!c) return;
    const K = VD3.col(), ctx = c.ctx; opt = opt || {};
    const padL = opt.padL != null ? opt.padL : 40, padR = opt.padR != null ? opt.padR : (series.some(s => s.axis === 'r') ? 40 : 10), padT = 10, padB = opt.xlabels ? 20 : 8;
    const W = c.w - padL - padR, H = c.h - padT - padB;
    const rng = ax => {
      const vs = []; series.filter(s => (s.axis || 'l') === ax).forEach(s => s.vals.forEach(v => { if (isNum(v)) vs.push(+v); }));
      let lo = ax === 'l' ? opt.min : opt.rmin, hi = ax === 'l' ? opt.max : opt.rmax;
      if (lo == null) lo = vs.length ? Math.min.apply(null, vs) : 0;
      if (hi == null) hi = vs.length ? Math.max.apply(null, vs) : 1;
      if (hi - lo < 1e-6) { hi += 1; lo -= 1; }
      const sp = hi - lo; if (opt.min == null && ax === 'l') lo -= sp * .08; if (opt.max == null && ax === 'l') hi += sp * .08;
      return [lo, hi];
    };
    const RL = rng('l'), RR = rng('r');
    const y = (v, ax) => { const R = ax === 'r' ? RR : RL; return padT + H - (v - R[0]) / (R[1] - R[0]) * H; };
    ctx.fillStyle = K.sunken; ctx.fillRect(padL, padT, W, H);
    ctx.strokeStyle = K.grid; ctx.lineWidth = 1;
    const vx = opt.vgrid || 12;
    for (let i = 1; i < vx; i++) { const xx = Math.round(padL + W * i / vx) + .5; ctx.beginPath(); ctx.moveTo(xx, padT); ctx.lineTo(xx, padT + H); ctx.stroke(); }
    ctx.font = '11px ' + K.mono; ctx.textBaseline = 'middle';
    const gn = opt.grid || 4;
    for (let i = 0; i <= gn; i++) {
      const v = RL[0] + (RL[1] - RL[0]) * i / gn, yy = Math.round(y(v, 'l')) + .5;
      ctx.strokeStyle = K.line; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + W, yy); ctx.stroke();
      ctx.fillStyle = K.t3; ctx.textAlign = 'right'; ctx.fillText((opt.fmt || (x => fmtN(x, 0)))(v), padL - 6, yy);
      if (series.some(s => s.axis === 'r')) { const rv = RR[0] + (RR[1] - RR[0]) * i / gn; ctx.textAlign = 'left'; ctx.fillText((opt.rfmt || (x => fmtN(x, 0)))(rv), padL + W + 6, yy); }
    }
    arr(opt.marks).forEach(m => {
      const yy = Math.round(y(m.v, m.axis || 'l')) + .5; if (yy < padT || yy > padT + H) return;
      ctx.save(); ctx.strokeStyle = m.color || K.caution; ctx.setLineDash([4, 4]); ctx.globalAlpha = .8;
      ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + W, yy); ctx.stroke(); ctx.restore();
      if (m.label) { const rt = m.axis === 'r'; ctx.fillStyle = m.color || K.caution; ctx.textAlign = rt ? 'right' : 'left'; ctx.fillText(m.label, rt ? padL + W - 6 : padL + 6, yy - 8); }
    });
    if (opt.xlabels) {
      ctx.fillStyle = K.t3; ctx.textBaseline = 'alphabetic';
      opt.xlabels.forEach((l, i) => { ctx.textAlign = i === 0 ? 'left' : i === opt.xlabels.length - 1 ? 'right' : 'center'; ctx.fillText(l, padL + W * i / Math.max(1, opt.xlabels.length - 1), c.h - 4); });
    }
    series.forEach(s => {
      const n = s.cap || s.vals.length; if (n < 2) return;
      const ax = s.axis || 'l';
      const X = i => padL + W * i / (n - 1);
      ctx.beginPath(); let started = false, lastX = 0;
      s.vals.forEach((v, i) => { if (!isNum(v)) { started = false; return; } const xx = X(i), yy = y(+v, ax); if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy); lastX = xx; });
      ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      ctx.strokeStyle = s.color; ctx.lineWidth = s.width || 1.6; if (s.dash) ctx.setLineDash(s.dash); ctx.stroke(); ctx.setLineDash([]);
      if (s.fill) {
        ctx.lineTo(lastX, padT + H); ctx.lineTo(padL, padT + H); ctx.closePath();
        const gr = ctx.createLinearGradient(0, padT, 0, padT + H); gr.addColorStop(0, VD3.alpha(s.color, .14)); gr.addColorStop(1, VD3.alpha(s.color, 0));
        ctx.fillStyle = gr; ctx.fill();
      }
      if (s.dot) { const li = s.vals.length - 1; if (isNum(s.vals[li])) { ctx.fillStyle = s.color; ctx.beginPath(); ctx.arc(X(li), y(+s.vals[li], ax), 3, 0, 7); ctx.fill(); } }
    });
  };
  VD3.bars = function (cv, vals, opt) {
    const c = VD3.canvas(cv); if (!c) return;
    const K = VD3.col(), ctx = c.ctx; opt = opt || {};
    const padB = opt.labels ? 18 : 4, H = c.h - padB - 6, n = vals.length; if (!n) return;
    const mx = Math.max.apply(null, vals.map(v => +v || 0).concat([1]));
    const bw = c.w / n;
    vals.forEach((v, i) => {
      const bh = Math.max(1, (+v || 0) / mx * H);
      ctx.fillStyle = opt.colorAt ? opt.colorAt(i) : (opt.color || K.accent);
      const x = i * bw + 1, w = Math.max(1, bw - 2);
      ctx.beginPath(); if (ctx.roundRect) ctx.roundRect(x, 6 + H - bh, w, bh, [2, 2, 0, 0]); else ctx.rect(x, 6 + H - bh, w, bh); ctx.fill();
    });
    if (opt.labels) {
      ctx.font = '11px ' + K.mono; ctx.fillStyle = K.t3; ctx.textBaseline = 'alphabetic';
      opt.labels.forEach((l, i) => { if (l == null) return; ctx.textAlign = 'center'; ctx.fillText(l, i * bw + bw / 2, c.h - 4); });
    }
  };

  // ---------- small markup helpers ----------
  VD3.dur = function (sec) {
    if (!isNum(sec)) return '';
    sec = Math.round(+sec);
    if (sec < 60) return t('d3_sec', sec);
    if (sec < 3600) return t('d3_min', Math.round(sec / 60));
    return t('d3_hm', Math.floor(sec / 3600), Math.round((sec % 3600) / 60));
  };
  VD3.stat = function (status) { return {ok: 'ok', warn: 'warn', bad: 'bad'}[status] || 'unk'; };
  VD3.sheet = function (title, sub, body, foot, wide) {
    return '<div class="sheet v3-sheet' + (wide ? ' wide' : '') + '"><div class="sh-h"><div><h2>' + esc(title) + '</h2>' + (sub ? '<div class="sub">' + esc(sub) + '</div>' : '') +
      '</div><span class="spacer"></span><button class="icbtn" data-act="modalClose" aria-label="' + esc(t('close')) + '">' + ic('x') + '</button></div><div class="sh-b">' + body + '</div><div class="sh-f">' + foot + '</div></div>';
  };
  // Inputs used by the new pages report through data-v3in / data-v3chg / data-v3key, so app.js's own CHG handlers never see them.
  const IN = VD3.IN = {}, CH = VD3.CH = {};
  document.addEventListener('input', e => { const el = e.target, k = el && el.dataset ? el.dataset.v3in : null; if (k && IN[k]) { try { IN[k](el, e); } catch (err) { console.error(err); } } });
  document.addEventListener('change', e => { const el = e.target, k = el && el.dataset ? el.dataset.v3chg : null; if (k && CH[k]) { try { CH[k](el, e); } catch (err) { console.error(err); } } });
  VD3.toggle = function (on, key, attrs, label) {
    return '<button type="button" class="v3-sw' + (on ? ' on' : '') + '" role="switch" aria-checked="' + (on ? 'true' : 'false') + '" data-act="' + key + '" ' + (attrs || '') + (label ? ' aria-label="' + esc(label) + '"' : '') + '><i></i></button>';
  };

  /* ====================================================================================
     OVERCLOCK
     ==================================================================================== */
  addStr({
    oc_title: P('Overclock da GPU', 'GPU overclock'),
    oc_sub: P('Offsets de clock pela interface oficial do driver NVIDIA. Sem voltagem, sem injeção, sem CPU.', 'Clock offsets through the official NVIDIA driver interface. No voltage, no injection, no CPU.'),
    oc_core: P('Clock do núcleo', 'Core clock'), oc_mem: P('Clock da memória', 'Memory clock'), oc_temp: P('Temperatura', 'Temperature'),
    oc_power: P('Consumo', 'Power'), oc_util: P('Uso', 'Load'), oc_fan: P('Ventoinha', 'Fan'), oc_hotspot: P('hotspot {0}', 'hotspot {0}'),
    oc_of_limit: P('de {0} W', 'of {0} W'), oc_fan_auto: P('controlada pela HP', 'HP-controlled'),
    oc_throttle: P('Limitadores agora', 'Limiters now'), oc_thr_none: P('Nada limitando: a GPU está livre.', 'Nothing limiting: the GPU runs free.'),
    thr_sw_power_cap: P('Limite de energia', 'Power limit'), thr_hw_thermal: P('Temperatura', 'Thermal'), thr_sw_thermal: P('Térmico (driver)', 'Thermal (driver)'),
    thr_hw_slowdown: P('Freio de hardware', 'HW slowdown'), thr_hw_power_brake: P('Freio de energia', 'Power brake'), thr_idle: P('Ociosa', 'Idle'),
    thr_app_clocks: P('Clock de aplicação', 'App clocks'), thr_sync_boost: P('Sync boost', 'Sync boost'), thr_display_clock: P('Clock de tela', 'Display clock'),
    ocr_driver_reset: P('o driver reiniciou', 'the driver reset'), ocr_nvml: P('erro do driver NVIDIA', 'NVIDIA driver error'), ocr_artifacts: P('artefatos na imagem', 'image artifacts'),
    ocr_load_lost: P('a carga caiu', 'load dropped'), ocr_clock_collapse: P('o clock despencou', 'the clock collapsed'), ocr_readback: P('o valor não confirmou', 'value did not read back'),
    ocr_write: P('o driver recusou o valor', 'the driver refused the value'), ocr_cancelled: P('cancelado', 'cancelled'), ocr_temp: P('temperatura alta', 'high temperature'), ocr_error: P('erro', 'error'),
    oc_chart: P('Últimos 2 minutos', 'Last 2 minutes'), oc_chart_core: P('núcleo MHz', 'core MHz'), oc_chart_temp: P('°C', '°C'), oc_chart_pw: P('W', 'W'),
    oc_manual: P('Ajuste manual', 'Manual tuning'), oc_offset: P('Offset', 'Offset'), oc_now: P('agora {0}', 'now {0}'),
    oc_range: P('limite {0} a {1} MHz · passo {2}', 'range {0} to {1} MHz · step {2}'),
    oc_apply: P('Revisar e aplicar', 'Review and apply'), oc_reset: P('Voltar ao original', 'Back to stock'),
    oc_nochange: P('Nada mudou em relação ao que já está aplicado.', 'Nothing differs from what is already applied.'),
    oc_keep: P('Manter até reiniciar', 'Keep until reboot'),
    oc_keep_off: P('Desligado: fechar o VOLT volta a GPU ao original.', 'Off: closing VOLT puts the GPU back to stock.'),
    oc_keep_on: P('Ligado: o ajuste fica mesmo com o VOLT fechado, até reiniciar o Windows.', 'On: the tuning stays even with VOLT closed, until Windows restarts.'),
    oc_state_stock: P('Original de fábrica', 'Factory stock'), oc_state_applied: P('Ajuste ativo desde {0}', 'Tuning active since {0}'),
    oc_scan: P('Busca automática', 'Auto search'),
    oc_scan_body: P('Sobe o offset passo a passo com carga real na GPU e confere estabilidade, temperatura e erros a cada degrau. Ao primeiro problema volta ao original na hora. O valor final fica 2 passos abaixo do último estável.', 'Raises the offset one step at a time under real GPU load and checks stability, temperature and errors at every rung. At the first problem it goes back to stock immediately. The final value sits 2 steps below the last stable one.'),
    oc_scan_target: P('O que testar', 'What to test'), oc_scan_step: P('Tempo por degrau', 'Time per rung'),
    oc_scan_go: P('Revisar e iniciar busca', 'Review and start search'), oc_scan_running: P('Buscando · degrau {0}', 'Searching · rung {0}'),
    oc_scan_cancel: P('Parar e voltar ao original', 'Stop and go back to stock'),
    oc_scan_est: P('Cerca de {0} no pior caso. Deixe jogos fechados.', 'About {0} at worst. Keep games closed.'),
    oc_step_ok: P('estável', 'stable'), oc_step_fail: P('falhou', 'failed'), oc_step_run: P('testando', 'testing'), oc_step_next: P('próximo', 'next'),
    oc_scan_result: P('Resultado: {0} MHz', 'Result: {0} MHz'), oc_scan_margin: P('Margem de segurança: {0} MHz abaixo do último degrau estável.', 'Safety margin: {0} MHz below the last stable rung.'),
    oc_scan_aborted: P('A busca parou ({0}). A GPU voltou ao original.', 'The search stopped ({0}). The GPU went back to stock.'),
    oc_scan_use: P('Usar este resultado', 'Use this result'), oc_scan_empty: P('Nenhuma busca feita ainda. O resultado aparece aqui degrau por degrau.', 'No search yet. The result shows up here rung by rung.'),
    oc_profile: P('Perfil salvo', 'Saved profile'), oc_prof_none: P('Nenhum perfil salvo. Salve o ajuste atual para reaplicar com um clique.', 'No saved profile. Save the current tuning to reapply it in one click.'),
    oc_prof_save: P('Salvar ajuste atual', 'Save current tuning'), oc_prof_clear: P('Apagar perfil', 'Delete profile'), oc_prof_load: P('Carregar no ajuste', 'Load into tuning'),
    oc_prof_verified: P('verificado em {0}', 'verified on {0}'), oc_prof_saved: P('Perfil salvo.', 'Profile saved.'), oc_prof_cleared: P('Perfil apagado.', 'Profile deleted.'),
    oc_safety: P('O que o VOLT garante', 'What VOLT guarantees'),
    oc_safe1: P('Nunca mexe em voltagem. Só offsets de clock, dentro de tetos fixos no VOLT.', 'Never touches voltage. Only clock offsets, inside hard ceilings in VOLT.'),
    oc_safe2: P('Reiniciar o Windows sempre volta tudo ao original.', 'Restarting Windows always puts everything back to stock.'),
    oc_safe3: P('Se o VOLT fechar ou travar, o ajuste é desfeito na próxima abertura.', 'If VOLT closes or crashes, the tuning is undone the next time it opens.'),
    oc_safe4: P('Nada é injetado em jogos: FACEIT, BattlEye e EAC não veem o VOLT.', 'Nothing is injected into games: FACEIT, BattlEye and EAC do not see VOLT.'),
    oc_safe5: P('O processador fica como está: a HP trava o i7 e o FACEIT não gosta.', 'The processor stays as is: HP locks the i7 and FACEIT dislikes it.'),
    oc_cf_title: P('Aplicar overclock na GPU?', 'Apply GPU overclock?'), oc_cf_scan_title: P('Iniciar busca automática?', 'Start auto search?'),
    oc_cf_sub: P('Confira exatamente o que muda.', 'Check exactly what changes.'),
    oc_cf_from: P('Agora', 'Now'), oc_cf_to: P('Depois', 'After'),
    oc_cf_life_off: P('Volta ao original quando você fechar o VOLT ou reiniciar.', 'Goes back to stock when you close VOLT or restart.'),
    oc_cf_life_on: P('Fica até reiniciar o Windows, mesmo com o VOLT fechado.', 'Stays until Windows restarts, even with VOLT closed.'),
    oc_cf_check: P('Entendi: é um ajuste de clock, sem voltagem, e posso desfazer a qualquer momento.', 'Understood: it is a clock change, no voltage, and I can undo it any time.'),
    oc_cf_btn: P('Aplicar ajuste', 'Apply tuning'), oc_cf_scan_btn: P('Iniciar busca', 'Start search'),
    oc_cf_scan_what: P('O VOLT vai subir o {0} de {1} em {1} MHz até {2} MHz, {3} por degrau, com a GPU em carga.', 'VOLT will raise the {0} in {1} MHz steps up to {2} MHz, {3} per rung, with the GPU under load.'),
    oc_cf_scan_stop: P('Para no primeiro erro, travamento de driver, artefato ou temperatura acima de 87 °C, e volta ao original.', 'Stops at the first error, driver reset, artifact or temperature above 87 °C, and goes back to stock.'),
    oc_applied_ok: P('Overclock aplicado: núcleo {0}, memória {1}.', 'Overclock applied: core {0}, memory {1}.'), oc_reset_ok: P('GPU de volta ao original.', 'GPU back to stock.'),
    oc_scan_started: P('Busca iniciada. Acompanhe os degraus aqui.', 'Search started. Follow the rungs here.'),
    oc_unsup_title: P('Esta GPU não aceita overclock pelo VOLT', 'This GPU does not accept overclocking through VOLT'),
    oc_unsup_alt: P('O que ainda dá para fazer', 'What you can still do'),
    oc_alt1_t: P('Medir antes de mexer', 'Measure before touching'), oc_alt1_d: P('Grave uma sessão de jogo e veja se a GPU está mesmo no limite ou se o gargalo é outro.', 'Record a game session and see whether the GPU is really maxed or the bottleneck is elsewhere.'),
    oc_alt2_t: P('Ver o limitador ao vivo', 'See the limiter live'), oc_alt2_d: P('O overlay mostra clock, temperatura e consumo dentro do jogo.', 'The overlay shows clock, temperature and power inside the game.'),
    oc_alt3_t: P('Ajustes do Windows', 'Windows tuning'), oc_alt3_d: P('Plano de energia, GPU preferida por jogo e serviços: ganhos medidos sem tocar no clock.', 'Power plan, per-game GPU preference and services: measured gains without touching clocks.'),
    oc_mem_only: P('Só a memória aceita ajuste nesta GPU.', 'Only memory accepts tuning on this GPU.'), oc_core_only: P('Só o núcleo aceita ajuste nesta GPU.', 'Only the core accepts tuning on this GPU.'),
    oc_method_nvml_clock_offsets: P('NVML · offsets de clock', 'NVML · clock offsets'), oc_method_nvml_vf_offset: P('NVML · offset da curva V/F', 'NVML · V/F curve offset'),
    oc_pstate: P('estado {0}', 'state {0}'),
    oc_apply_fail: P('O ajuste não foi aplicado.', 'The tuning was not applied.'),
    oc_reset_fail: P('Não consegui confirmar a volta ao original. Veja o Diário.', 'Could not confirm the return to stock. Check the Journal.'),
    oc_mem_locked: P('Rode a busca automática da memória primeiro (ela confere a unidade do offset).', 'Run the automatic memory search first (it checks the offset unit).'),
    oc_chart_limit: P('limite 87 °C', '87 °C limit'),
    oc_chart_wait: P('Sem carga ainda · coletando amostras', 'No load yet · collecting samples'),
    oc_chart_idle: P('GPU sem carga: clock baixo é normal', 'GPU idle: low clocks are normal')
  });

  const OC = VD3.oc = {st: null, hist: [], tgt: null, scanTarget: 'core', scanSec: 45, lastSave: 0};
  const HIST_N = 120;

  // ---------- sample data (only when /api/oc/status does not answer) ----------
  const FK = {applied: null, profile: {core_mhz: 105, mem_mhz: 400, saved: '2026-12-18T21:40:00', verified_at: '2026-12-18T21:52:00'}, scan: null, t0: Date.now()};
  function fakeStatus() {
    const tt = (Date.now() - FK.t0) / 1000;
    const load = FK.scan && FK.scan.running ? 1 : .62 + .3 * Math.sin(tt / 9);
    const core = FK.applied ? FK.applied.core_mhz : 0, mem = FK.applied ? FK.applied.mem_mhz : 0;
    const temp = 58 + 16 * load + Math.sin(tt / 3) * 1.2 + (core > 0 ? core / 60 : 0);
    const pw = 38 + 66 * load + Math.sin(tt / 2.1) * 2.4;
    const thr = []; if (pw > 100) thr.push('sw_power_cap'); if (load < .4) thr.push('idle');
    if (FK.scan && FK.scan.running) fakeScanTick();
    return {
      supported: {core: true, mem: true, reason: null, method: 'nvml_clock_offsets'},
      gpu: {name: 'NVIDIA GeForce RTX 4060 Laptop GPU', driver: '592.82', vbios: '95.07.36.00.2B', pstate: load > .4 ? 'P0' : 'P8'},
      current: {core_mhz: core, mem_mhz: mem}, stock: {core_mhz: 0, mem_mhz: 0},
      limits: {core_min: -200, core_max: 150, mem_min: -500, mem_max: 500, step_core: 15, step_mem: 50},
      applied: FK.applied, profile: FK.profile, scan: FK.scan || {running: false, job_id: null, target: null, steps: [], result: null},
      live: {core_clock_mhz: Math.round(1890 + 180 * load + core + Math.sin(tt) * 12), mem_clock_mhz: 8001 + mem * 2, temp_c: +temp.toFixed(1), hotspot_c: +(temp + 9.4).toFixed(1),
        power_w: +pw.toFixed(1), power_limit_w: 105, util_pct: Math.round(100 * load), fan_pct: null, throttle: thr},
      warnings: [], keep_until_reboot: !!FK.keep
    };
  }
  function fakeScanTick() {
    const sc = FK.scan, now = Date.now();
    if (now - sc._t < 1600) return;
    sc._t = now;
    const lim = sc.target === 'mem' ? {step: 50, max: 500, fail: 450} : {step: 15, max: 150, fail: 135};
    const next = sc.steps.length ? sc.steps[sc.steps.length - 1].offset + lim.step : lim.step;
    const fail = next >= lim.fail;
    sc.steps.push({offset: next, ok: !fail, seconds: sc.sps, temp_c: +(71 + sc.steps.length * .7).toFixed(1), clock_mhz: 2070 + (sc.target === 'core' ? next : 0), power_w: 102.5, reason: fail ? {en: 'Artifacts detected in the render check', pt: 'Artefatos detectados na conferência de imagem'} : null});
    if (fail || next >= lim.max) {
      const okS = sc.steps.filter(s => s.ok);
      const last = okS.length ? okS[okS.length - 1].offset : 0;
      const fin = Math.max(0, last - 2 * lim.step);
      sc.running = false; sc.result = sc.target === 'mem' ? {core_mhz: null, mem_mhz: fin, margin: 2 * lim.step} : {core_mhz: fin, mem_mhz: null, margin: 2 * lim.step};
      FK.applied = null;
    }
  }
  const fakePost = {
    // apply / reset / scan change hardware: they never get sample answers (see VD3.post opt.hw)
    profile: b => { if (b.action === 'clear') FK.profile = null; else FK.profile = {core_mhz: OC.st.current.core_mhz, mem_mhz: OC.st.current.mem_mhz, saved: new Date().toISOString(), verified_at: null}; return {ok: true}; },
    keep: b => { FK.keep = b.on; return {ok: true}; }
  };

  async function ocLoad() {
    const d = await VD3.get('/api/oc/status', 'oc', fakeStatus);
    if (!d) return;
    ocIngest(d);
  }
  function ocIngest(d) {
    const prev = OC.st;
    OC.st = Object.assign({}, prev || {}, d);
    const lv = obj(OC.st.live);
    OC.hist.push({core: lv.core_clock_mhz, mem: lv.mem_clock_mhz, temp: lv.temp_c, pw: lv.power_w, util: lv.util_pct});
    if (OC.hist.length > HIST_N) OC.hist.splice(0, OC.hist.length - HIST_N);
    if (!OC.tgt) OC.tgt = {core: +obj(OC.st.current).core_mhz || 0, mem: +obj(OC.st.current).mem_mhz || 0};
    if (!VD3.onPage('oc')) return;
    // Structural changes (scan rung, applied, profile, support) re-render; live numbers patch in place.
    const sig = s => JSON.stringify([obj(s).applied, obj(s).profile, obj(obj(s).scan).steps && obj(s).scan.steps.length, obj(obj(s).scan).running, obj(obj(s).scan).result, obj(s).supported, obj(s).keep_until_reboot, obj(s).current, obj(obj(s).zones).scan_when, obj(obj(s).zones).basis, obj(obj(obj(s).measured).best).pair, obj(obj(obj(s).estimate).model).n]);
    if (!prev || sig(prev) !== sig(OC.st)) renderPage(); else ocPatch();
  }
  window.VoltOcEvent = d => { if (d && typeof d === 'object') ocIngest(d); }; // the lead can route SSE kind "oc" here
  VD3.loop('oc', 'status', 1000, ocLoad);

  function lim() { const L = obj(obj(OC.st).limits); return {cmin: first(L.core_min, -200), cmax: first(L.core_max, 150), mmin: first(L.mem_min, -500), mmax: first(L.mem_max, 500), sc: first(L.step_core, 15), sm: first(L.step_mem, 50)}; }
  function sgnMhz(v) { v = +v || 0; return (v > 0 ? '+' : v < 0 ? '−' : '±') + fmtN(Math.abs(v), 0) + ' MHz'; }
  function snap(v, lo, hi, step) { v = Math.round((+v || 0) / step) * step; return clamp(v, lo, hi); }

  function gaugeHtml(id, label, val, unit, sub, pct, cls, dec) {
    return '<div class="oc-g ' + (cls || '') + '" id="ocg-' + id + '"><div class="oc-gl">' + esc(label) + '</div><div class="oc-gv"><span class="num" data-v>' + (fmtN(val, dec == null ? 0 : dec) || '—') + '</span><span class="unit">' + esc(unit) + '</span></div>' +
      '<div class="oc-gs" data-s>' + (sub || '&nbsp;') + '</div><div class="oc-gb"><i data-b style="transform:scaleX(' + clamp((+pct || 0) / 100, 0, 1).toFixed(3) + ')' + (id === 'temp' ? ';background:' + VD3.heat(val) : '') + '"></i></div></div>';
  }
  function tempCls(v) { return !isNum(v) ? '' : v >= 87 ? 'bad' : v >= 80 ? 'warn' : ''; }
  function gaugesHtml() {
    const lv = obj(obj(OC.st).live), st = OC.st, cur = obj(st.current);
    const thr = arr(lv.throttle);
    let h = '<div class="oc-gauges" id="oc-gauges">';
    h += gaugeHtml('core', t('oc_core'), lv.core_clock_mhz, 'MHz', esc(sgnMhz(cur.core_mhz)), (lv.core_clock_mhz - 300) / 2400 * 100, 'acc');
    h += gaugeHtml('mem', t('oc_mem'), lv.mem_clock_mhz, 'MHz', esc(sgnMhz(cur.mem_mhz)), lv.mem_clock_mhz / 9000 * 100);
    h += gaugeHtml('temp', t('oc_temp'), lv.temp_c, '°C', isNum(lv.hotspot_c) ? esc(t('oc_hotspot', fmtN(lv.hotspot_c, 0) + ' °C')) : '', (lv.temp_c - 30) / 60 * 100, 'oc-heat ' + tempCls(lv.temp_c));
    h += gaugeHtml('pw', t('oc_power'), lv.power_w, 'W', isNum(lv.power_limit_w) ? esc(t('oc_of_limit', fmtN(lv.power_limit_w, 0))) : '', isNum(lv.power_limit_w) ? lv.power_w / lv.power_limit_w * 100 : 0, thr.indexOf('sw_power_cap') >= 0 ? 'warn' : '');
    h += gaugeHtml('util', t('oc_util'), lv.util_pct, '%', obj(st.gpu).pstate ? esc(t('oc_pstate', st.gpu.pstate)) : '', lv.util_pct);
    h += gaugeHtml('fan', t('oc_fan'), lv.fan_pct, isNum(lv.fan_pct) ? '%' : '', isNum(lv.fan_pct) ? '' : esc(t('oc_fan_auto')), lv.fan_pct || 0);
    return h + '</div>';
  }
  const THR_ALL = ['sw_power_cap', 'hw_thermal', 'sw_thermal', 'hw_slowdown', 'hw_power_brake', 'idle'];
  function throttleHtml() {
    const thr = arr(obj(obj(OC.st).live).throttle).map(x => String(x).toLowerCase());
    const keys = THR_ALL.concat(thr.filter(x => THR_ALL.indexOf(x) < 0));
    return '<div class="oc-thr" id="oc-thr"><span class="lbl">' + esc(t('oc_throttle')) + '</span>' + keys.map(k => '<span class="oc-chip' + (thr.indexOf(k) >= 0 ? (k === 'idle' ? ' on idle' : ' on') : '') + '">' + esc(STR['thr_' + k] ? t('thr_' + k) : k) + '</span>').join('') +
      '<span class="oc-thr-msg small faint">' + (thr.filter(k => k !== 'idle').length ? '' : esc(t('oc_thr_none'))) + '</span></div>';
  }
  function ocPatch() {
    const lv = obj(obj(OC.st).live);
    const set = (id, v, dec, sub, pct, cls) => {
      const el = document.getElementById('ocg-' + id); if (!el) return;
      el.querySelector('[data-v]').textContent = fmtN(v, dec || 0) || '—';
      if (sub != null) el.querySelector('[data-s]').innerHTML = sub;
      el.querySelector('[data-b]').style.transform = 'scaleX(' + clamp((+pct || 0) / 100, 0, 1).toFixed(3) + ')';
      if (cls != null) { el.classList.remove('warn', 'bad'); if (cls) el.classList.add(cls); }
      if (id === 'temp') el.querySelector('[data-b]').style.background = VD3.heat(v);
    };
    const thr = arr(lv.throttle);
    set('core', lv.core_clock_mhz, 0, null, (lv.core_clock_mhz - 300) / 2400 * 100);
    set('mem', lv.mem_clock_mhz, 0, null, lv.mem_clock_mhz / 9000 * 100);
    set('temp', lv.temp_c, 0, isNum(lv.hotspot_c) ? esc(t('oc_hotspot', fmtN(lv.hotspot_c, 0) + ' °C')) : '', (lv.temp_c - 30) / 60 * 100, tempCls(lv.temp_c));
    set('pw', lv.power_w, 0, null, isNum(lv.power_limit_w) ? lv.power_w / lv.power_limit_w * 100 : 0, thr.indexOf('sw_power_cap') >= 0 ? 'warn' : '');
    set('util', lv.util_pct, 0, obj(OC.st.gpu).pstate ? esc(t('oc_pstate', OC.st.gpu.pstate)) : '', lv.util_pct);
    const th = document.getElementById('oc-thr'); if (th) th.outerHTML = throttleHtml();
    ocChart();
  }
  // Left axis: core MHz. Right axis: °C only (30–100), so the 87 °C limit line sits on the temperature scale.
  // Power is not drawn here (it has its own gauge): a W line on the °C axis would read as a temperature.
  const CHART_MIN_SAMPLES = 8;
  function ocChartState() {
    const n = OC.hist.filter(x => isNum(x.core) || isNum(x.temp)).length;
    if (n < CHART_MIN_SAMPLES) return 'wait';
    const recent = OC.hist.slice(-10).map(x => x.util).filter(isNum);
    return recent.length && Math.max.apply(null, recent) < 15 ? 'idle' : 'load';
  }
  function ocChart() {
    const cv = document.getElementById('oc-chart'); if (!cv) return;
    const K = VD3.col(), state = ocChartState();
    const tag = document.getElementById('oc-ch-state');
    if (tag) { const txt = state === 'idle' ? t('oc_chart_idle') : ''; if (tag.textContent !== txt) tag.textContent = txt; tag.style.display = txt ? '' : 'none'; }
    if (state === 'wait') {
      const c = VD3.canvas(cv); if (!c) return;
      const ctx = c.ctx;
      ctx.fillStyle = K.sunken; ctx.fillRect(40, 10, c.w - 80, c.h - 30);
      ctx.strokeStyle = K.grid; ctx.lineWidth = 1;
      for (let i = 1; i < 12; i++) { const xx = Math.round(40 + (c.w - 80) * i / 12) + .5; ctx.beginPath(); ctx.moveTo(xx, 10); ctx.lineTo(xx, c.h - 20); ctx.stroke(); }
      ctx.fillStyle = K.t3; ctx.font = '12px ' + K.ui; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(t('oc_chart_wait'), c.w / 2, (c.h - 10) / 2);
      return;
    }
    const pad = Array(Math.max(0, HIST_N - OC.hist.length)).fill(null);
    const core = pad.concat(OC.hist.map(x => x.core)), temp = pad.concat(OC.hist.map(x => x.temp));
    VD3.lines(cv, [
      {vals: core, color: K.ch1, fill: true, width: 1.5, dot: true},
      {vals: temp, color: K.heatStops[3], axis: 'r', width: 1.5, dot: true}
    ], {min: 0, max: 2800, rmin: 30, rmax: 100, grid: 7, padL: 44, padR: 40, fmt: v => fmtN(v, 0), rfmt: v => fmtN(v, 0) + '°',
      xlabels: ['−2 min', '−1 min', t('d3_now')], marks: [{v: 87, axis: 'r', color: K.caution, label: t('oc_chart_limit')}]});
  }

  function offsetCtl(kind) {
    const L = lim(), st = OC.st, cur = obj(st.current), sup = obj(st.supported);
    const isC = kind === 'core', lo = isC ? L.cmin : L.mmin, hi = isC ? L.cmax : L.mmax, step = isC ? L.sc : L.sm;
    const locked = !isC && sup.mem && sup.mem_apply === false;
    const v = OC.tgt[kind], c = +cur[kind + '_mhz'] || 0, on = isC ? sup.core : (sup.mem && !locked);
    const zero = (0 - lo) / (hi - lo) * 100;
    return '<div class="oc-off' + (on ? '' : ' dis') + '"><div class="oc-off-h"><span class="lbl">' + esc(isC ? t('oc_core') : t('oc_mem')) + '</span><span class="small faint">' + esc(t('oc_now', sgnMhz(c))) + '</span></div>' +
      '<div class="oc-off-row"><button class="icbtn oc-step" data-act="ocStep" data-k="' + kind + '" data-d="-1" aria-label="−' + step + ' MHz"' + (on ? '' : ' disabled') + '>−</button>' +
      '<div class="oc-range" style="--z:' + zero.toFixed(2) + '%;--zf:' + (zero / 100).toFixed(4) + ';--cf:' + ((c - lo) / (hi - lo)).toFixed(4) + '">' + zoneBar(kind, lo, hi) + '<input type="range" id="oc-r-' + kind + '" data-v3in="ocRange" data-k="' + kind + '" min="' + lo + '" max="' + hi + '" step="' + step + '" value="' + v + '" aria-label="' + esc((isC ? t('oc_core') : t('oc_mem')) + ' ' + t('oc_offset')) + '"' + (on ? '' : ' disabled') + '><i class="oc-zero"></i>' + (c !== 0 ? '<i class="oc-curm" title="' + esc(t('oz_cur')) + '"></i>' : '') + '</div>' +
      '<button class="icbtn oc-step" data-act="ocStep" data-k="' + kind + '" data-d="1" aria-label="+' + step + ' MHz"' + (on ? '' : ' disabled') + '>+</button>' +
      '<label class="oc-num"><input type="number" id="oc-n-' + kind + '" data-v3chg="ocNum" data-k="' + kind + '" min="' + lo + '" max="' + hi + '" step="' + step + '" value="' + v + '"' + (on ? '' : ' disabled') + '><span>MHz</span></label></div>' +
      '<div class="oc-off-f small faint"><span' + (locked ? ' class="c-caution"' : '') + '>' + esc(locked ? t('oc_mem_locked') : t('oc_range', fmtN(lo, 0), '+' + fmtN(hi, 0), step)) + '</span><span class="oc-delta" id="oc-d-' + kind + '">' + (v !== c ? esc(sgnMhz(c)) + ' → <b>' + esc(sgnMhz(v)) + '</b>' : '') + '</span></div>' +
      '<div class="oc-zlw" id="oc-zl-' + kind + '" aria-live="polite">' + zoneLine(kind, v) + '</div></div>';
  }
  function ocSync(kind) {
    const v = OC.tgt[kind], c = +obj(OC.st.current)[kind + '_mhz'] || 0;
    const r = document.getElementById('oc-r-' + kind), n = document.getElementById('oc-n-' + kind), d = document.getElementById('oc-d-' + kind);
    if (r && +r.value !== v) r.value = v;
    if (n && document.activeElement !== n) n.value = v;
    if (d) d.innerHTML = v !== c ? esc(sgnMhz(c)) + ' → <b>' + esc(sgnMhz(v)) + '</b>' : '';
    const zl = document.getElementById('oc-zl-' + kind); if (zl) { const nh = zoneLine(kind, v); if (zl.innerHTML !== nh) zl.innerHTML = nh; }
    estSchedule();
    const ab = document.getElementById('oc-apply'); if (ab) ab.disabled = !ocDirty() || !!obj(OC.st.scan).running;
  }
  function ocDirty() { const c = obj(OC.st.current); return OC.tgt.core !== (+c.core_mhz || 0) || OC.tgt.mem !== (+c.mem_mhz || 0); }
  VD3.IN.ocRange = el => { const k = el.dataset.k, L = lim(); OC.tgt[k] = k === 'core' ? snap(el.value, L.cmin, L.cmax, L.sc) : snap(el.value, L.mmin, L.mmax, L.sm); ocSync(k); };
  VD3.CH.ocNum = el => { const k = el.dataset.k, L = lim(); OC.tgt[k] = k === 'core' ? snap(el.value, L.cmin, L.cmax, L.sc) : snap(el.value, L.mmin, L.mmax, L.sm); el.value = OC.tgt[k]; ocSync(k); };

  /* ---------- safety zones, risks, estimate, measured gain ---------- */
  addStr({
    oz_green: P('Segura', 'Safe'), oz_yellow: P('Atenção', 'Caution'), oz_red: P('Risco', 'Risk'),
    oz_title: P('Curva de segurança', 'Safety curve'),
    oz_basis_default: P('Zonas típicas da RTX 4060 Laptop · ainda sem busca neste PC', 'Typical RTX 4060 Laptop zones · no search on this PC yet'),
    oz_basis_scan: P('Zonas da SUA GPU · busca de {0}', 'YOUR GPU\'s zones · search of {0}'),
    oz_axis_default: P('típica', 'typical'), oz_axis_scan: P('medida na busca', 'from the search'),
    oz_y: P('°C no teste', '°C in test'), oz_target: P('alvo {0}', 'target {0}'), oz_cur: P('agora', 'now'),
    oz_pt_ok: P('degrau estável', 'stable rung'), oz_pt_fail: P('degrau que falhou', 'failed rung'),
    oz_noscan: P('Sem pontos ainda: a busca automática desenha aqui a temperatura de cada degrau.', 'No points yet: the auto search plots each rung\'s temperature here.'),
    oz_line_green: P('Zona segura', 'Safe zone'), oz_line_yellow: P('Zona de atenção', 'Caution zone'), oz_line_red: P('Zona de risco', 'Risk zone'),
    est_title: P('Estimativa', 'Estimate'), est_vs: P('em relação ao original', 'versus stock'),
    est_fps: P('FPS', 'FPS'), est_clock: P('Clock em jogo', 'In-game clock'), est_power: P('Consumo', 'Power'), est_temp: P('Temperatura', 'Temperature'),
    est_to: P('{0} a {1}', '{0} to {1}'), est_zero: P('≈ 0', '≈ 0'), est_label: P('estimado', 'estimated'),
    est_conf_low: P('confiança baixa', 'low confidence'), est_conf_medium: P('confiança média', 'medium confidence'),
    est_all: P('Todos os jogos', 'All games'),
    est_basis_s: P('Baseado nas suas sessões{0} ({1}, {2} min): limitada por energia {3}% do tempo, GPU no limite {4}% do tempo.', 'Based on your sessions{0} ({1}, {2} min): power-limited {3}% of the time, GPU-bound {4}% of the time.'),
    est_basis_g: P('Sem sessões gravadas: suposição típica de notebook (limitada por energia ~{0}% do tempo). Grave partidas para afinar.', 'No recorded sessions: typical laptop assumption (power-limited ~{0}% of the time). Record matches to refine it.'),
    est_of_game: P(' de {0}', ' of {0}'),
    est_why_cap: P('Com a GPU presa no limite de energia da HP, o offset rende pouco: os mesmos watts, um pouco mais de clock por volt.', 'With the GPU held at HP\'s power limit the offset gives little: the same watts, slightly more clock per volt.'),
    est_why_free: P('A GPU raramente bate no limite de energia aqui, então o clock sobe quase todo o offset, e o calor junto.', 'The GPU rarely hits its power limit here, so the clock rises by most of the offset, and the heat with it.'),
    est_why_cpu: P('Neste jogo a GPU não é o gargalo na maior parte do tempo: overclock nela muda pouco o FPS.', 'In this game the GPU is not the bottleneck most of the time: overclocking it changes FPS little.'),
    rk_title: P('Riscos', 'Risks'), rk_sum: P('O que pode dar errado, e o que não pode', 'What can go wrong, and what cannot'),
    rk_open: P('Ver riscos', 'Show risks'), rk_close: P('Recolher', 'Collapse'),
    rk_can: P('Pode acontecer', 'Can happen'), rk_cannot: P('Não acontece pelo VOLT', 'Does not happen through VOLT'), rk_if: P('Se travar', 'If it crashes'),
    rk1_t: P('Instabilidade', 'Instability'), rk1_d: P('Clock alto demais faz o driver reiniciar (tela preta por alguns segundos) ou o jogo fechar. Uma partida ou um arquivo não salvo podem se perder.', 'Too high a clock makes the driver reset (black screen for a few seconds) or the game close. An unsaved match or file can be lost.'),
    rk2_t: P('Artefatos', 'Artifacts'), rk2_d: P('Memória alta demais costuma aparecer como pontinhos piscando, texturas quebradas ou cores erradas. É o sinal para baixar o offset de memória.', 'Too high a memory offset usually shows as flickering sparkles, broken textures or wrong colours. That is the sign to lower the memory offset.'),
    rk3_t: P('Mais calor e ruído', 'More heat and noise'), rk3_d: P('Mais clock pode significar mais temperatura e ventoinhas mais altas, principalmente quando a GPU não está no limite de energia.', 'More clock can mean more temperature and louder fans, mainly when the GPU is not at its power limit.'),
    rk4_t: P('Ganho pequeno', 'Small gain'), rk4_d: P('Neste notebook a HP limita a energia da GPU (~115 a 140 W com Dynamic Boost). Quando ela já está no limite, o ganho fica em poucos %.', 'On this laptop HP caps the GPU\'s power (~115 to 140 W with Dynamic Boost). When it is already at the cap, the gain is a few %.'),
    rkn1: P('O VOLT não muda voltagem nem limite de energia: só desloca o clock.', 'VOLT does not change voltage or the power limit: it only shifts the clock.'),
    rkn2: P('Os offsets somem ao reiniciar o Windows (e ao fechar o VOLT, se "Manter até reiniciar" estiver desligado).', 'The offsets vanish when Windows restarts (and when VOLT closes, if "Keep until reboot" is off).'),
    rkn3: P('Nada é injetado em jogos: FACEIT, BattlEye e EAC não entram nessa história.', 'Nothing is injected into games: FACEIT, BattlEye and EAC are not involved.'),
    rkif: P('Se a tela piscar ou o jogo fechar: volte ao original aqui (ou reinicie o Windows) e use um valor uma zona abaixo.', 'If the screen flickers or the game closes: go back to stock here (or restart Windows) and use a value one zone lower.'),
    cf_zone: P('Zona do alvo', 'Target zone'), cf_risks: P('Para este alvo', 'For this target'),
    cf_r_core: P('Núcleo acima do original: risco de driver reiniciar ou jogo fechar. Salve antes de testar.', 'Core above stock: risk of a driver reset or a game crash. Save before testing.'),
    cf_r_mem: P('Memória acima do original: se aparecerem pontinhos ou texturas estranhas, baixe a memória.', 'Memory above stock: if sparkles or odd textures appear, lower the memory.'),
    cf_r_est: P('Ganho estimado: {0} de FPS (○ estimado).', 'Estimated gain: {0} FPS (○ estimated).'),
    cf_r_neg: P('Abaixo do original: menos FPS, um pouco menos de calor. Sem risco de instabilidade pelo clock.', 'Below stock: less FPS, slightly less heat. No clock instability risk.'),
    cf_red_check: P('Entendo que {0} está na zona de risco: travamentos e artefatos são prováveis e uma partida pode ser perdida.', 'I understand {0} is in the risk zone: crashes and artifacts are likely and a match can be lost.'),
    me_title: P('Medido no seu PC', 'Measured on your PC'),
    me_vs: P('{0} · OC {1} contra original', '{0} · OC {1} versus stock'),
    me_col_stock: P('Original', 'Stock'), me_col_oc: P('Com OC', 'With OC'), me_col_d: P('Diferença', 'Difference'),
    me_fps: P('FPS médio', 'Average FPS'), me_p1: P('1% low', '1% low'), me_tavg: P('GPU °C média', 'GPU °C avg'), me_tmax: P('GPU °C pico', 'GPU °C peak'), me_pw: P('GPU W média', 'GPU W avg'),
    me_n: P('{0} sessões · {1} min', '{0} sessions · {1} min'), me_n1: P('1 sessão · {1} min', '1 session · {1} min'),
    me_v_gain: P('Ganho medido: {0} de FPS médio.', 'Measured gain: {0} average FPS.'),
    me_v_loss: P('Medido: {0} de FPS médio (pior com OC).', 'Measured: {0} average FPS (worse with OC).'),
    me_v_noise: P('Diferença de {0}: dentro do ruído entre partidas (menos de {1}%).', 'A {0} difference: within match-to-match noise (under {1}%).'),
    me_noise_note: P('Partidas diferentes variam. Compare o mesmo mapa e modo para um número mais firme.', 'Different matches vary. Compare the same map and mode for a firmer number.'),
    me_open: P('Comparar as sessões', 'Compare the sessions'),
    me_none: P('Ainda não há sessão com OC e sem OC do mesmo jogo. Para medir de verdade:', 'There is no session with and without OC of the same game yet. To measure for real:'),
    me_s1: P('Com o overlay gravando (Overlay › Gravar sessão), jogue ~10 min com o GPU original.', 'With the overlay recording (Overlay › Record session), play ~10 min with the GPU at stock.'),
    me_s2: P('Aplique o ajuste aqui e jogue o mesmo mapa por ~10 min.', 'Apply the tuning here and play the same map for ~10 min.'),
    me_s3: P('Volte aqui: o VOLT compara FPS, 1% low, temperatura e consumo das duas.', 'Come back here: VOLT compares FPS, 1% low, temperature and power of both.'),
    me_pending_stock: P('{0}: falta uma sessão sem OC.', '{0}: a session without OC is missing.'),
    me_pending_oc: P('{0}: falta uma sessão com OC.', '{0}: a session with OC is missing.')
  });

  const ZLV = {green: 0, yellow: 1, red: 2};
  const ZDEF = {core: [[-200, 0, 'green'], [0, 75, 'green'], [75, 120, 'yellow'], [120, 150, 'red']], mem: [[-500, 0, 'green'], [0, 250, 'green'], [250, 400, 'yellow'], [400, 500, 'red']]};
  function zones(axis) {
    const z = obj(obj(OC.st).zones)[axis];
    if (Array.isArray(z) && z.length) return z;
    return ZDEF[axis].map(b => ({from: b[0], to: b[1], level: b[2], why: null}));
  }
  function zoneAt(axis, v) {
    let best = null;
    zones(axis).forEach(b => { if (b.from <= v && v <= b.to && (best == null || ZLV[b.level] < ZLV[best.level])) best = b; });
    return best || {level: v > 0 ? 'red' : 'green', why: null};
  }
  VD3.ocZoneAt = zoneAt;
  function zoneBar(axis, lo, hi) {
    const W = hi - lo; if (W <= 0) return '';
    return '<span class="oc-zbar" aria-hidden="true">' + zones(axis).map(b => {
      const a = clamp((b.from - lo) / W * 100, 0, 100), e = clamp((b.to - lo) / W * 100, 0, 100);
      return e > a ? '<i class="z-' + b.level + '" style="left:' + a.toFixed(2) + '%;width:' + (e - a).toFixed(2) + '%"></i>' : '';
    }).join('') + '</span>';
  }
  function zoneLine(axis, v) {
    const z = zoneAt(axis, v), c = +obj(obj(OC.st).current)[axis + '_mhz'] || 0;
    const why = z.why ? tx(z.why) : '';
    const show = v !== 0 || c !== 0;
    return '<span class="oc-zl z-' + z.level + '"' + (show ? '' : ' hidden') + '><b>' + esc(t('oz_line_' + z.level)) + '</b>' + (why ? '<span> · ' + esc(why) + '</span>' : '') + '</span>';
  }

  // ---- estimate: the same formula as oc_estimate() in 83_oc.py (the backend sends the inputs and coefficients)
  const CDEF = {free_lo: .85, free_hi: 1, lim_lo: .2, lim_hi: .55, neg_lo: .9, neg_hi: 1, fps_lo: .55, fps_hi: .9, mem_lo: .05, mem_hi: .3, pw_lo: .6, pw_hi: 1.2, cap_w_hi: 1, mem_w_lo: .5, mem_w_hi: 2.5, c_per_w_lo: .2, c_per_w_hi: .35};
  const MDEF = {power_limited: .7, thermal_limited: .05, gpu_bound: .75, base_clock: 2400, mem_clock: 8001, power_w: 85, temp_c: 74, basis: 'generic', confidence: 'low', n: 0, minutes: 0, games: []};
  function estModel() { const e = obj(obj(OC.st).estimate).model; return e && typeof e === 'object' ? e : MDEF; }
  const r1 = (v, d) => { const p = Math.pow(10, d == null ? 1 : d); return Math.round(v * p) / p; };
  const pair = (a, b, d) => a <= b ? [r1(a, d), r1(b, d)] : [r1(b, d), r1(a, d)];
  function ocEstimate(core, mem, model, game) {
    let m = model;
    if (game) arr(model.games).forEach(g => { if (g.game === game) m = g; });
    const C = Object.assign({}, CDEF, obj(model.coef));
    core = +core || 0; mem = +mem || 0;
    const pl = clamp(+m.power_limited || 0, 0, 1), th = clamp(+m.thermal_limited || 0, 0, 1 - pl), gb = clamp(+m.gpu_bound || 0, 0, 1);
    const free = 1 - pl - th, lim = pl + th;
    const base = +m.base_clock || 2400, mclk = +m.mem_clock || 8001, pw = +m.power_w || 85;
    const k = core >= 0 ? [free * C.free_lo + lim * C.lim_lo, free * C.free_hi + lim * C.lim_hi] : [C.neg_lo, C.neg_hi];
    const clk = pair(core * k[0], core * k[1], 0), cp = [100 * clk[0] / base, 100 * clk[1] / base], mp = 100 * mem / mclk;
    const fc = pair(cp[0] * gb * C.fps_lo, cp[1] * gb * C.fps_hi, 3), fm = pair(mp * gb * C.mem_lo, mp * gb * C.mem_hi, 3);
    const capw = core > 0 ? C.cap_w_hi * lim : 0;
    const w = pair(free * pw * cp[0] / 100 * C.pw_lo + mem / 500 * C.mem_w_lo, free * pw * cp[1] / 100 * C.pw_hi + capw + mem / 500 * C.mem_w_hi, 1);
    const tc = pair(w[0] * (w[0] >= 0 ? C.c_per_w_lo : C.c_per_w_hi), w[1] * (w[1] >= 0 ? C.c_per_w_hi : C.c_per_w_lo), 1);
    return {fps_pct: [r1(fc[0] + fm[0]), r1(fc[1] + fm[1])], clock_mhz: clk, power_w: w, temp_c: tc, m: m, pl: pl, gb: gb, game: m !== model ? game : null};
  }
  VD3.ocEstimate = ocEstimate;
  function rangeTxt(p, dec, unit) {
    const a = p[0], b = p[1];
    if (Math.abs(a) < 0.05 && Math.abs(b) < 0.05) return t('est_zero') + (unit ? ' ' + unit : '');
    const f = v => (v > 0 ? '+' : v < 0 ? '−' : '') + fmtN(Math.abs(v), dec);
    return (Math.abs(a - b) < 1e-9 ? f(a) : t('est_to', f(a), f(b))) + (unit ? ' ' + unit : '');
  }
  function estGame() {
    const games = arr(estModel().games);
    if (OC.estGame === undefined) OC.estGame = games.length ? games[0].game : '';
    if (OC.estGame && !games.some(g => g.game === OC.estGame)) OC.estGame = '';
    return OC.estGame;
  }
  const GAME_NAMES = {deadlock: 'Deadlock', cs2: 'CS2', rocketleague: 'Rocket League', valorant: 'Valorant', 'r5apex': 'Apex Legends', fortniteclient: 'Fortnite'};
  function gameName(g) { const k = String(g || '').replace(/\.exe$/i, ''); return GAME_NAMES[k.toLowerCase()] || k.replace(/^./, c => c.toUpperCase()); }
  function estInner(core, mem) {
    const model = estModel(), e = ocEstimate(core, mem, model, estGame()), m = e.m;
    const cell = (l, v) => '<div class="oc-est-c"><span class="lbl">' + esc(l) + '</span><b class="num">○ ' + esc(v) + '</b></div>';
    let why = '';
    if (core > 0 || mem > 0) why = e.gb < .5 ? t('est_why_cpu') : e.pl >= .5 ? t('est_why_cap') : t('est_why_free');
    const basis = model.basis === 'sessions' ? t('est_basis_s', e.game ? t('est_of_game', gameName(e.game)) : '', fmtN(m.n, 0), fmtN(m.minutes, 0), fmtN(100 * e.pl, 0), fmtN(100 * e.gb, 0)) : t('est_basis_g', fmtN(100 * e.pl, 0));
    return '<div class="oc-est-g">' + cell(t('est_fps'), rangeTxt(e.fps_pct, 1, '%')) + cell(t('est_clock'), rangeTxt(e.clock_mhz, 0, 'MHz')) + cell(t('est_power'), rangeTxt(e.power_w, 1, 'W')) + cell(t('est_temp'), rangeTxt(e.temp_c, 1, '°C')) + '</div>' +
      (why ? '<p class="small muted oc-est-why">' + esc(why) + '</p>' : '') + '<p class="small faint oc-est-b">' + esc(basis) + '</p>';
  }
  function estHtml() {
    const model = estModel(), games = arr(model.games).slice(0, 3), g = estGame(), conf = (g ? (games.filter(x => x.game === g)[0] || {}).confidence : model.confidence) || 'low';
    return '<div class="oc-est" id="oc-est-box"><div class="oc-est-h"><span class="silk">' + esc(t('est_title')) + '</span><span class="small faint">' + esc(t('est_vs')) + '</span>' +
      '<span class="tag line" id="oc-est-conf">○ ' + esc(t('est_label')) + ' · ' + esc(t('est_conf_' + (conf === 'medium' ? 'medium' : 'low'))) + '</span>' +
      (games.length ? '<div class="seg oc-est-seg">' + games.map(x => '<button class="' + (g === x.game ? 'on' : '') + '" data-act="ocEstGame" data-v="' + esc(x.game) + '">' + esc(gameName(x.game)) + '</button>').join('') + '<button class="' + (!g ? 'on' : '') + '" data-act="ocEstGame" data-v="">' + esc(t('est_all')) + '</button></div>' : '') +
      '</div><div id="oc-est">' + estInner(OC.tgt.core, OC.tgt.mem) + '</div></div>';
  }
  let estT = 0;
  function estSchedule() {
    if (estT) return;
    estT = setTimeout(() => { estT = 0; const el = document.getElementById('oc-est'); if (el) el.innerHTML = estInner(OC.tgt.core, OC.tgt.mem); curveDraw(); }, 50);
  }

  // ---- the safety curve chart: offset (x) over zone bands, scan rungs as points (y = °C under load)
  function curveHtml() {
    const z = obj(OC.st.zones), scan = z.basis === 'scan';
    const when = z.scan_when ? fmtDate(z.scan_when) : '';
    const ax = a => { const b = obj(z.basis_axis)[a] === 'scan'; return '<span class="tag ' + (b ? 'accent' : 'line') + '">' + esc(b ? t('oz_axis_scan') : t('oz_axis_default')) + '</span>'; };
    return '<section class="panel oc-curve"><div class="ptitle">' + esc(t('oz_title')) + '<span class="sp small faint">' + esc(scan ? t('oz_basis_scan', when) : t('oz_basis_default')) + '</span></div>' +
      '<div class="oc-zleg"><span><i class="z-green"></i>' + esc(t('oz_green')) + '</span><span><i class="z-yellow"></i>' + esc(t('oz_yellow')) + '</span><span><i class="z-red"></i>' + esc(t('oz_red')) + '</span><span><i class="pt ok"></i>' + esc(t('oz_pt_ok')) + '</span><span><i class="pt fail"></i>' + esc(t('oz_pt_fail')) + '</span><span><i class="tg"></i>' + esc(t('oz_target', '')) + '</span></div>' +
      '<div class="oc-curve-g"><div><div class="oc-curve-h"><span class="lbl">' + esc(t('oc_core')) + '</span>' + ax('core') + '</div><canvas id="oc-cv-core" class="v3-cv" height="170" aria-label="' + esc(t('oz_title') + ' · ' + t('oc_core')) + '" role="img"></canvas></div>' +
      '<div><div class="oc-curve-h"><span class="lbl">' + esc(t('oc_mem')) + '</span>' + ax('mem') + '</div><canvas id="oc-cv-mem" class="v3-cv" height="170" aria-label="' + esc(t('oz_title') + ' · ' + t('oc_mem')) + '" role="img"></canvas></div></div></section>';
  }
  let curveRaf = 0;
  function curveDraw() { if (curveRaf) return; curveRaf = requestAnimationFrame(() => { curveRaf = 0; curveOne('core'); curveOne('mem'); }); }
  function curveOne(axis) {
    const cv = document.getElementById('oc-cv-' + axis); if (!cv || !OC.st) return;
    const c = VD3.canvas(cv); if (!c) return;
    const K = VD3.col(), ctx = c.ctx, L = lim();
    const lo = axis === 'core' ? L.cmin : L.mmin, hi = axis === 'core' ? L.cmax : L.mmax;
    const padL = 34, padR = 10, padT = 18, padB = 22, W = c.w - padL - padR, H = c.h - padT - padB;
    const X = v => padL + (v - lo) / (hi - lo) * W, T0 = 40, T1 = 95, Y = v => padT + H - (clamp(v, T0, T1) - T0) / (T1 - T0) * H;
    const tint = {green: VD3.alpha(K.gain, .10), yellow: VD3.alpha(K.caution, .13), red: VD3.alpha(K.loss, .14)}, solid = {green: K.gain, yellow: K.caution, red: K.loss};
    ctx.fillStyle = K.sunken; ctx.fillRect(padL, padT, W, H);
    zones(axis).forEach(b => { const a = X(Math.max(lo, b.from)), e = X(Math.min(hi, b.to)); if (e <= a) return; ctx.fillStyle = tint[b.level]; ctx.fillRect(a, padT, e - a, H); ctx.fillStyle = solid[b.level]; ctx.fillRect(a, padT - 4, e - a, 3); });
    ctx.strokeStyle = K.grid; ctx.lineWidth = 1;
    for (let i = 1; i < 8; i++) { const xx = Math.round(padL + W * i / 8) + .5; ctx.beginPath(); ctx.moveTo(xx, padT); ctx.lineTo(xx, padT + H); ctx.stroke(); }
    ctx.font = '11px ' + K.mono; ctx.textBaseline = 'middle'; ctx.textAlign = 'right';
    [40, 60, 80].forEach(v => { const yy = Math.round(Y(v)) + .5; ctx.strokeStyle = K.line; ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + W, yy); ctx.stroke(); ctx.fillStyle = K.t3; ctx.fillText(v + '°', padL - 5, yy); });
    const y87 = Math.round(Y(87)) + .5; ctx.save(); ctx.strokeStyle = K.caution; ctx.setLineDash([4, 3]); ctx.globalAlpha = .8; ctx.beginPath(); ctx.moveTo(padL, y87); ctx.lineTo(padL + W, y87); ctx.stroke(); ctx.restore();
    ctx.fillStyle = K.caution; ctx.textAlign = 'left'; ctx.fillText('87°', padL + 4, y87 - 7);
    // x ticks at the zone boundaries
    const ticks = {}; ticks[lo] = 1; ticks[hi] = 1; ticks[0] = 1; zones(axis).forEach(b => { ticks[b.from] = 1; ticks[b.to] = 1; });
    ctx.textBaseline = 'alphabetic'; let lastR = -1e9;
    Object.keys(ticks).map(Number).sort((a, b) => a - b).forEach(v => {
      const x = X(v), lb = (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v), tw = ctx.measureText(lb).width;
      ctx.strokeStyle = K.lineS; ctx.beginPath(); ctx.moveTo(Math.round(x) + .5, padT + H); ctx.lineTo(Math.round(x) + .5, padT + H + 4); ctx.stroke();
      let lx = clamp(x - tw / 2, 0, c.w - tw); if (lx < lastR + 6) return; ctx.fillStyle = K.t3; ctx.textAlign = 'left'; ctx.fillText(lb, lx, c.h - 5); lastR = lx + tw;
    });
    const zx = Math.round(X(0)) + .5; ctx.strokeStyle = K.t3; ctx.beginPath(); ctx.moveTo(zx, padT); ctx.lineTo(zx, padT + H); ctx.stroke();
    // scan rungs
    const pts = arr(obj(obj(OC.st.zones).ladder)[axis]).filter(p => isNum(p.offset) && isNum(p.temp_c));
    if (pts.length) {
      ctx.strokeStyle = VD3.alpha(K.t2, .5); ctx.lineWidth = 1; ctx.beginPath(); pts.forEach((p, i) => { const x = X(p.offset), y = Y(p.temp_c); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); }); ctx.stroke();
      pts.forEach(p => {
        const x = X(p.offset), y = Y(p.temp_c);
        if (p.ok === false) { ctx.strokeStyle = K.loss; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(x - 4, y - 4); ctx.lineTo(x + 4, y + 4); ctx.moveTo(x + 4, y - 4); ctx.lineTo(x - 4, y + 4); ctx.stroke(); }
        else { ctx.fillStyle = K.gain; ctx.strokeStyle = K.sunken; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, 4, 0, 7); ctx.fill(); ctx.stroke(); }
      });
      const last = pts[pts.length - 1]; ctx.font = '11px ' + K.mono; ctx.fillStyle = K.t2; ctx.textBaseline = 'bottom'; ctx.textAlign = X(last.offset) > padL + W - 60 ? 'right' : 'left';
      ctx.fillText(fmtN(last.temp_c, 0) + ' °C', X(last.offset) + (ctx.textAlign === 'right' ? -7 : 7), Y(last.temp_c) - 3);
    } else {
      ctx.fillStyle = K.t3; ctx.font = '12px ' + K.ui; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(t('oz_noscan'), padL + W / 2, padT + H * .62, W - 16);
    }
    // current (applied) and target markers
    const cur = +obj(OC.st.current)[axis + '_mhz'] || 0, tg = OC.tgt[axis];
    if (cur !== tg) { const x = Math.round(X(cur)) + .5; ctx.save(); ctx.strokeStyle = K.t2; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + H); ctx.stroke(); ctx.restore(); ctx.fillStyle = K.t2; ctx.font = '11px ' + K.mono; ctx.textBaseline = 'top'; ctx.textAlign = x > padL + W - 50 ? 'right' : 'left'; ctx.fillText(t('oz_cur'), x + (ctx.textAlign === 'right' ? -4 : 4), padT + 3); }
    const tx2 = Math.round(X(tg)) + .5; ctx.strokeStyle = K.accent; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(tx2, padT - 6); ctx.lineTo(tx2, padT + H); ctx.stroke();
    ctx.fillStyle = K.accent; ctx.beginPath(); ctx.moveTo(tx2 - 5, padT - 10); ctx.lineTo(tx2 + 5, padT - 10); ctx.lineTo(tx2, padT - 4); ctx.closePath(); ctx.fill();
    const lb = t('oz_target', (tg > 0 ? '+' : tg < 0 ? '−' : '') + Math.abs(tg)); ctx.font = '600 11px ' + K.mono; ctx.textBaseline = 'top';
    ctx.textBaseline = 'bottom'; ctx.textAlign = tx2 > padL + W - 70 ? 'right' : 'left'; ctx.fillText(lb, tx2 + (ctx.textAlign === 'right' ? -5 : 5), padT + H - 3);
  }

  // ---- risks (collapsible)
  function risksHtml() {
    const open = !!OC.risksOpen;
    const it = (ti, d, cls) => '<li class="' + cls + '"><span class="led ' + cls + '"></span><div><b>' + esc(t(ti)) + '</b><span>' + esc(t(d)) + '</span></div></li>';
    let h = '<section class="panel oc-risk' + (open ? ' open' : '') + '"><button class="oc-risk-h" data-act="ocRisks" aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="oc-risk-b">' + ic('warn') + '<span class="ptitle" style="margin:0">' + esc(t('rk_title')) + '</span><span class="small faint">' + esc(t('rk_sum')) + '</span><span class="spacer"></span><span class="small">' + esc(open ? t('rk_close') : t('rk_open')) + '</span>' + ic(open ? 'up' : 'down') + '</button>';
    if (open) {
      h += '<div id="oc-risk-b" class="oc-risk-b"><div class="silk">' + esc(t('rk_can')) + '</div><ul class="oc-rl">' + it('rk1_t', 'rk1_d', 'bad') + it('rk2_t', 'rk2_d', 'warn') + it('rk3_t', 'rk3_d', 'warn') + it('rk4_t', 'rk4_d', 'unk') + '</ul>' +
        '<div class="silk">' + esc(t('rk_cannot')) + '</div><ul class="oc-rl no">' + ['rkn1', 'rkn2', 'rkn3'].map(k => '<li>' + ic('check') + '<span>' + esc(t(k)) + '</span></li>').join('') + '</ul>' +
        '<div class="silk">' + esc(t('rk_if')) + '</div><p class="small muted" style="margin:4px 0 0">' + esc(t('rkif')) + '</p></div>';
    }
    return h + '</section>';
  }

  // ---- measured gain from sessions (filled dot = measured)
  function measuredHtml() {
    const M = obj(OC.st.measured), b = M.best;
    let h = '<section class="panel oc-meas"><div class="ptitle">' + esc(t('me_title')) + '</div>';
    if (!b) {
      h += '<p class="small muted" style="margin:0 0 8px">' + esc(t('me_none')) + '</p><ol class="oc-steps">' + ['me_s1', 'me_s2', 'me_s3'].map(k => '<li>' + esc(t(k)) + '</li>').join('') + '</ol>';
      arr(M.pending).slice(0, 3).forEach(p => { h += '<p class="small faint" style="margin:6px 0 0">' + esc(t(p.has === 'stock' ? 'me_pending_oc' : 'me_pending_stock', gameName(p.game))) + '</p>'; });
      return h + '<div class="row" style="margin-top:12px">' + btn(t('nav_sessoes'), 'go', 'sm', 'data-to="#/sessoes"', 'wave') + '</div></section>';
    }
    const a = obj(b.stock), w = obj(b.with), d = obj(b.delta), oc = obj(b.oc);
    const ocs = (oc.core_mhz >= 0 ? '+' : '') + oc.core_mhz + '/' + (oc.mem_mhz >= 0 ? '+' : '') + oc.mem_mhz;
    const dcell = (v, unit, dec, goodUp) => { if (!isNum(v)) return '<td class="r faint">—</td>'; const cls = Math.abs(v) < 1e-9 ? 'faint' : goodUp == null ? '' : (v > 0) === goodUp ? 'c-gain' : 'c-caution'; return '<td class="r ' + cls + '">● ' + esc(sgn(v, dec) + (unit ? ' ' + unit : '')) + '</td>'; };
    const row = (l, k, unit, dec, goodUp, dk, du, dd) => '<tr><td>' + esc(l) + '</td><td class="r">' + N(a[k], dec, '', '—') + '</td><td class="r">' + N(w[k], dec, '', '—') + '</td>' + dcell(d[dk || k], du, dd == null ? 1 : dd, goodUp) + '</tr>';
    const fp = d.avg_fps_pct, vtxt = b.verdict === 'gain' ? t('me_v_gain', sgn(fp, 1) + '%') : b.verdict === 'loss' ? t('me_v_loss', sgn(fp, 1) + '%') : t('me_v_noise', (sgn(fp, 1) || '0') + '%', fmtN(b.noise_pct, 0));
    h += '<div class="oc-meas-h"><b>' + esc(t('me_vs', gameName(b.game), ocs)) + '</b><span class="small faint">' + esc(t('me_col_stock')) + ': ' + esc(t(a.n === 1 ? 'me_n1' : 'me_n', a.n, a.minutes)) + ' · ' + esc(t('me_col_oc')) + ': ' + esc(t(w.n === 1 ? 'me_n1' : 'me_n', w.n, w.minutes)) + '</span></div>' +
      '<p class="oc-meas-v ' + (b.verdict === 'gain' ? 'c-gain' : b.verdict === 'loss' ? 'c-caution' : 'muted') + '">● ' + esc(vtxt) + '</p>' +
      '<div class="tw"><table class="t oc-meas-t"><thead><tr><th></th><th class="r">' + esc(t('me_col_stock')) + '</th><th class="r">' + esc(t('me_col_oc')) + '</th><th class="r">' + esc(t('me_col_d')) + '</th></tr></thead><tbody>' +
      row(t('me_fps'), 'avg_fps', '', 0, true, 'avg_fps_pct', '%', 1) + row(t('me_p1'), 'p1_low', '', 0, true, 'p1_low_pct', '%', 1) +
      row(t('me_tavg'), 'gpu_temp_avg', '', 1, false, null, '°C') + row(t('me_tmax'), 'gpu_temp_max', '', 1, false, null, '°C') + row(t('me_pw'), 'gpu_power_avg', '', 1, null, null, 'W') + '</tbody></table></div>' +
      '<p class="small faint" style="margin:8px 0 10px">' + esc(t('me_noise_note')) + '</p><div class="row">' + btn(t('me_open'), 'ocMeasOpen', 'sm', 'data-a="' + esc(arr(b.pair)[0] || '') + '" data-b="' + esc(arr(b.pair)[1] || '') + '"', 'layers') + '</div>';
    return h + '</section>';
  }

  function stateLine() {
    const st = OC.st, ap = st.applied;
    const keep = !!first(st.keep_until_reboot, obj(S.settings).oc_keep_until_reboot);
    return '<div class="oc-state' + (ap ? ' is-on' : '') + '"><span class="oc-dot"></span><div><b>' + esc(ap ? t('oc_state_applied', fmtDate(ap.since)) : t('oc_state_stock')) + '</b>' +
      (ap ? '<div class="small muted">' + esc(sgnMhz(ap.core_mhz)) + ' · ' + esc(sgnMhz(ap.mem_mhz)) + '</div>' : '') + '</div><span class="spacer"></span>' +
      '<div class="oc-keep"><span class="small">' + esc(t('oc_keep')) + '</span>' + VD3.toggle(keep, 'ocKeep', '', t('oc_keep')) + '</div></div>' +
      '<p class="small ' + (keep ? 'c-caution' : 'faint') + '" style="margin:6px 0 0">' + esc(keep ? t('oc_keep_on') : t('oc_keep_off')) + '</p>';
  }
  function manualHtml() {
    const st = OC.st, sup = obj(st.supported);
    let h = '<section class="panel oc-manual"><div class="ptitle">' + esc(t('oc_manual')) + '<span class="sp">' + (sup.method && STR['oc_method_' + sup.method] ? esc(t('oc_method_' + sup.method)) : '') + '</span></div>';
    if (sup.core && !sup.mem) h += '<p class="note" style="margin-bottom:12px">' + esc(t('oc_core_only')) + '</p>';
    if (sup.mem && !sup.core) h += '<p class="note" style="margin-bottom:12px">' + esc(t('oc_mem_only')) + '</p>';
    h += offsetCtl('core') + offsetCtl('mem') + estHtml();
    h += '<div class="row oc-actions">' + btn(t('oc_reset'), 'ocReset', '', st.applied ? '' : 'disabled', 'undo') + '<span class="spacer"></span><button class="btn primary" id="oc-apply" data-act="ocApply"' + (ocDirty() ? '' : ' disabled') + '>' + ic('bolt') + esc(t('oc_apply')) + '</button></div>';
    h += '<div class="hr"></div>' + stateLine();
    return h + '</section>';
  }
  function scanHtml() {
    const st = OC.st, sc = obj(st.scan), L = lim(), sup = obj(st.supported);
    const running = !!sc.running, steps = arr(sc.steps);
    const target = running ? sc.target : OC.scanTarget;
    const step = target === 'mem' ? L.sm : L.sc, max = target === 'mem' ? L.mmax : L.cmax;
    let h = '<section class="panel oc-scan' + (running ? ' running' : '') + '"><div class="ptitle">' + esc(t('oc_scan')) + '<span class="sp">' + (running ? '<span class="tag accent"><span class="oc-pulse"></span>' + esc(t('oc_scan_running', steps.length + 1)) + '</span>' : '') + '</span></div>';
    if (!running) {
      h += '<p class="small muted" style="margin:-4px 0 12px;max-width:62ch">' + esc(t('oc_scan_body')) + '</p>';
      h += '<div class="row" style="gap:16px;margin-bottom:12px"><div><div class="lbl" style="margin-bottom:4px">' + esc(t('oc_scan_target')) + '</div><div class="seg"><button class="' + (OC.scanTarget === 'core' ? 'on' : '') + '" data-act="ocScanT" data-v="core"' + (sup.core ? '' : ' disabled') + '>' + esc(t('oc_core')) + '</button><button class="' + (OC.scanTarget === 'mem' ? 'on' : '') + '" data-act="ocScanT" data-v="mem"' + (sup.mem ? '' : ' disabled') + '>' + esc(t('oc_mem')) + '</button></div></div>' +
        '<div><div class="lbl" style="margin-bottom:4px">' + esc(t('oc_scan_step')) + '</div><div class="seg">' + [30, 45, 90].map(s => '<button class="' + (OC.scanSec === s ? 'on' : '') + '" data-act="ocScanS" data-v="' + s + '">' + s + ' s</button>').join('') + '</div></div>' +
        '<span class="spacer"></span>' + btn(t('oc_scan_go'), 'ocScanGo', 'primary', '', 'play') + '</div>';
      h += '<p class="small faint" style="margin-bottom:12px">' + esc(t('oc_scan_est', VD3.dur(Math.ceil(max / step) * OC.scanSec))) + '</p>';
    }
    // the ladder: one rung per planned step; done rungs carry their result
    const n = Math.ceil(max / step), done = {};
    steps.forEach(s => { done[s.offset] = s; });
    const failAt = steps.filter(s => !s.ok)[0];
    const res = sc.result;
    if (!steps.length && !res && !running) h += '<div class="oc-ladder oc-ladder-empty">' + ladderGhost(n, step) + '<p class="small faint">' + esc(t('oc_scan_empty')) + '</p></div>';
    else {
      h += '<div class="oc-ladder" role="list">';
      for (let i = 1; i <= n; i++) {
        const off = i * step, s = done[off];
        const isNext = running && !s && (i === 1 || done[off - step]);
        if (!s && !isNext && (failAt || !running)) { if (failAt && off > failAt.offset) continue; }
        const resRung = res && (target === 'mem' ? res.mem_mhz : res.core_mhz) === off;
        const cls = s ? (s.ok ? 'ok' : 'fail') : isNext ? 'run' : 'todo';
        const tw = s && isNum(s.temp_c) ? clamp((s.temp_c - 40) / 50 * 100, 4, 100) : 0;
        h += '<div class="rung ' + cls + (resRung ? ' pick' : '') + '" role="listitem" style="--i:' + i + '"><span class="r-off num">+' + off + '</span><span class="r-bar"><i style="width:' + (s ? 100 : 0) + '%"></i></span>' +
          '<span class="r-st">' + (s ? (s.ok ? ic('check') + esc(t('oc_step_ok')) : ic('x') + esc(t('oc_step_fail'))) : isNext ? '<span class="oc-pulse"></span>' + esc(t('oc_step_run')) : esc(t('oc_step_next'))) + '</span>' +
          '<span class="r-t num' + (s && s.temp_c >= 80 ? ' c-caution' : '') + '">' + (s && isNum(s.temp_c) ? fmtN(s.temp_c, 0) + ' °C' : '') + '<i class="r-tb" style="width:' + tw + '%"></i></span>' +
          '<span class="r-x small faint">' + (s && s.reason ? esc(typeof s.reason === 'string' && STR['ocr_' + s.reason] ? t('ocr_' + s.reason) : tx(s.reason)) : s && isNum(s.clock_mhz) ? fmtN(s.clock_mhz, 0) + ' MHz · ' + (fmtN(s.power_w, 0) || '·') + ' W' : '') + '</span></div>';
      }
      h += '</div>';
    }
    if (!running && !res && sc.outcome && sc.outcome !== 'complete') h += '<p class="note caution" style="margin-top:12px">' + esc(t('oc_scan_aborted', sc.reason && STR['ocr_' + sc.reason] ? t('ocr_' + sc.reason) : tx(sc.reason) || sc.outcome)) + '</p>';
    if (running) h += '<div class="row end" style="margin-top:12px">' + btn(t('oc_scan_cancel'), 'ocReset', 'danger', '', 'stop') + '</div>';
    if (res && !running) {
      const v = target === 'mem' ? res.mem_mhz : res.core_mhz;
      h += '<div class="oc-result"><div><div class="oc-res-n num">+' + fmtN(v, 0) + '<span class="unit"> MHz</span></div><div class="small muted">' + esc(t('oc_scan_margin', fmtN(res.margin, 0))) + '</div></div><span class="spacer"></span>' +
        btn(t('oc_scan_use'), 'ocUseScan', 'primary', 'data-k="' + (target === 'mem' ? 'mem' : 'core') + '" data-v="' + (+v || 0) + '"', 'bolt') + '</div>';
    }
    return h + '</section>';
  }
  function ladderGhost(n, step) { let h = '<div class="oc-ghost" aria-hidden="true">'; for (let i = 1; i <= Math.min(n, 10); i++) h += '<i style="--i:' + i + '"><span class="num">+' + i * step + '</span></i>'; return h + '</div>'; }
  function profileHtml() {
    const p = OC.st.profile;
    let h = '<section class="panel oc-prof"><div class="ptitle">' + esc(t('oc_profile')) + '</div>';
    if (!p) h += '<p class="small muted" style="margin-bottom:12px">' + esc(t('oc_prof_none')) + '</p><div class="row">' + btn(t('oc_prof_save'), 'ocProf', 'sm', 'data-v="save"' + (OC.st.applied ? '' : ' disabled')) + '</div>';
    else {
      h += '<div class="oc-prof-v"><div><span class="lbl">' + esc(t('oc_core')) + '</span><b class="num">' + esc(sgnMhz(p.core_mhz)) + '</b></div><div><span class="lbl">' + esc(t('oc_mem')) + '</span><b class="num">' + esc(sgnMhz(p.mem_mhz)) + '</b></div></div>' +
        '<p class="small faint" style="margin:8px 0 12px">' + esc(fmtDate(p.saved)) + (p.verified_at ? ' · ' + esc(t('oc_prof_verified', fmtDate(p.verified_at))) : '') + '</p>' +
        '<div class="row">' + btn(t('oc_prof_load'), 'ocProfLoad', 'sm') + btn(t('oc_prof_save'), 'ocProf', 'sm ghost', 'data-v="save"' + (OC.st.applied ? '' : ' disabled')) + '<span class="spacer"></span>' + btn(t('oc_prof_clear'), 'ocProf', 'sm ghost', 'data-v="clear"') + '</div>';
    }
    return h + '</section>';
  }
  function safetyHtml() {
    return '<section class="panel oc-safe"><div class="ptitle">' + ic('shield') + esc(t('oc_safety')) + '</div><ul>' +
      ['oc_safe1', 'oc_safe2', 'oc_safe3', 'oc_safe4', 'oc_safe5'].map(k => '<li>' + ic('check') + '<span>' + esc(t(k)) + '</span></li>').join('') + '</ul></section>';
  }
  function unsupportedHtml() {
    const sup = obj(OC.st.supported), g = obj(OC.st.gpu);
    const alt = (ti, d, to, icn) => '<button class="oc-alt" data-act="go" data-to="' + to + '">' + ic(icn) + '<b>' + esc(t(ti)) + '</b><span class="small muted">' + esc(t(d)) + '</span>' + ic('chev', 'oc-alt-c') + '</button>';
    return '<section class="panel oc-unsup"><div class="oc-unsup-art" aria-hidden="true"><i></i><i></i><i></i></div><div class="oc-unsup-b"><span class="lbl">' + esc(g.name || 'GPU') + '</span><h2>' + esc(t('oc_unsup_title')) + '</h2>' +
      '<p class="muted">' + esc(tx(sup.reason) || '') + '</p></div></section>' +
      '<div class="lbl" style="margin:18px 0 8px">' + esc(t('oc_unsup_alt')) + '</div><div class="grid g3">' +
      alt('oc_alt1_t', 'oc_alt1_d', '#/sessoes', 'wave') + alt('oc_alt2_t', 'oc_alt2_d', '#/overlay', 'layers') + alt('oc_alt3_t', 'oc_alt3_d', '#/otimizar', 'tune') + '</div>';
  }

  window.addEventListener('resize', () => { if (VD3.onPage('oc')) curveDraw(); });
  PAGES.oc = function () {
    if (!OC.st) { ocLoad(); return '<div class="page v3">' + pageHead(t('oc_title'), '') + '<section class="panel">' + skel(6) + '</section></div>'; }
    const st = OC.st, g = obj(st.gpu), sup = obj(st.supported);
    const meta = esc([g.name, g.driver ? 'driver ' + g.driver : '', g.vbios ? 'vBIOS ' + g.vbios : ''].filter(Boolean).join(' · ')) + ' ' + VD3.sampleTag('oc');
    let h = '<div class="page v3 v3-oc">' + pageHead(t('oc_title'), meta) + '<p class="v3-lede">' + esc(t('oc_sub')) + '</p>';
    arr(st.warnings).forEach(w => { h += '<p class="note caution" style="margin-bottom:12px">' + esc(tx(w)) + '</p>'; });
    h += '<section class="panel oc-live">' + gaugesHtml() + '<div class="oc-chartwrap"><div class="oc-ch-h"><span class="lbl">' + esc(t('oc_chart')) + '</span><span class="tag line" id="oc-ch-state" style="margin-left:10px;display:none"></span><span class="oc-leg"><i class="a"></i>' + esc(t('oc_chart_core')) + '<i class="h"></i>' + esc(t('oc_chart_temp')) + '</span></div><canvas id="oc-chart" class="v3-cv" height="180" aria-hidden="true"></canvas></div>' + throttleHtml() + '</section>';
    if (!sup.core && !sup.mem) h += unsupportedHtml();
    else h += curveHtml() + '<div class="grid oc-grid"><div class="oc-col">' + manualHtml() + measuredHtml() + profileHtml() + '</div><div class="oc-col">' + scanHtml() + risksHtml() + safetyHtml() + '</div></div>';
    VD3.mount(() => { ocChart(); curveDraw(); });
    return h + '</div>';
  };

  // ---------- confirmation sheet: states exactly what changes; button stays off until the box is ticked ----------
  function cfRow(label, from, to) { return '<tr><td>' + esc(label) + '</td><td class="num">' + esc(from) + '</td><td class="oc-arrow">→</td><td class="num to">' + esc(to) + '</td></tr>'; }
  function ocConfirm(title, tableHtml, extra, okLabel) {
    const keep = !!first(OC.st.keep_until_reboot, obj(S.settings).oc_keep_until_reboot);
    const body = tableHtml + (extra || '') + '<p class="note ' + (keep ? 'caution' : 'accent') + '" style="margin:14px 0 0">' + esc(keep ? t('oc_cf_life_on') : t('oc_cf_life_off')) + '</p>' +
      (OC._redTxt ? '<label class="oc-ack red"><input type="checkbox" id="oc-ack-red" class="oc-ack-i" data-v3chg="ocAck"><span>' + esc(OC._redTxt) + '</span></label>' : '') +
      '<label class="oc-ack"><input type="checkbox" id="oc-ack" class="oc-ack-i" data-v3chg="ocAck"><span>' + esc(t('oc_cf_check')) + '</span></label>';
    const foot = '<div class="row end"><button class="btn" data-act="modalClose">' + esc(t('d3_cancel')) + '</button><button class="btn primary" id="oc-ok" data-act="ocConfirmOk" disabled>' + ic('bolt') + esc(okLabel) + '</button></div>';
    return new Promise(res => { OC._cf = res; openModal(VD3.sheet(title, t('oc_cf_sub'), body, foot), v => { if (OC._cf) { const r = OC._cf; OC._cf = null; r(!!v); } }); setTimeout(() => { const a = $('#oc-ack'); if (a) a.focus(); }, 40); });
  }
  function ackAll() { const a = document.querySelectorAll('.oc-ack-i'); return a.length > 0 && Array.prototype.every.call(a, x => x.checked); }
  VD3.CH.ocAck = () => { const b = $('#oc-ok'); if (b) b.disabled = !ackAll(); };
  function cfZones(core, mem) {
    const ax = [['core', core, t('oc_core')], ['mem', mem, t('oc_mem')]];
    let h = '<div class="oc-cfz"><div class="silk">' + esc(t('cf_zone')) + '</div>' + ax.map(a => { const z = zoneAt(a[0], a[1]); return '<div class="oc-cfz-r z-' + z.level + '"><span class="oc-zchip z-' + z.level + '">' + esc(t('oz_' + z.level)) + '</span><b>' + esc(a[2]) + ' ' + esc(sgnMhz(a[1])) + '</b>' + (z.why ? '<span class="small muted">' + esc(tx(z.why)) + '</span>' : '') + '</div>'; }).join('');
    const rs = [];
    if (core > 0) rs.push(t('cf_r_core'));
    if (mem > 0) rs.push(t('cf_r_mem'));
    if (core < 0 || mem < 0) rs.push(t('cf_r_neg'));
    if (core > 0 || mem > 0) rs.push(t('cf_r_est', rangeTxt(ocEstimate(core, mem, estModel(), estGame()).fps_pct, 1, '%')));
    if (rs.length) h += '<div class="silk" style="margin-top:10px">' + esc(t('cf_risks')) + '</div><ul class="oc-cfl">' + rs.map(r => '<li>' + esc(r) + '</li>').join('') + '</ul>';
    return h + '</div>';
  }

  Object.assign(ACT, {
    ocStep: el => { const k = el.dataset.k, L = lim(), st = k === 'core' ? L.sc : L.sm; OC.tgt[k] = k === 'core' ? snap(OC.tgt[k] + st * +el.dataset.d, L.cmin, L.cmax, st) : snap(OC.tgt[k] + st * +el.dataset.d, L.mmin, L.mmax, st); ocSync(k); },
    ocConfirmOk: () => { if (ackAll()) closeModal(true); },
    ocRisks: () => { OC.risksOpen = !OC.risksOpen; renderPage(); },
    ocEstGame: el => { OC.estGame = el.dataset.v || ''; renderPage(); },
    ocMeasOpen: el => { if (el.dataset.a && el.dataset.b) go('sessoes', null, {a: el.dataset.a, b: el.dataset.b}); },
    ocApply: async () => {
      if (obj(OC.st.scan).running) return;
      const c = obj(OC.st.current), L = lim();
      const core = snap(OC.tgt.core, L.cmin, L.cmax, L.sc), mem = snap(OC.tgt.mem, L.mmin, L.mmax, L.sm);
      const tbl = '<table class="t oc-cf"><thead><tr><th></th><th>' + esc(t('oc_cf_from')) + '</th><th></th><th>' + esc(t('oc_cf_to')) + '</th></tr></thead><tbody>' +
        cfRow(t('oc_core'), sgnMhz(c.core_mhz), sgnMhz(core)) + cfRow(t('oc_mem'), sgnMhz(c.mem_mhz), sgnMhz(mem)) + '</tbody></table>';
      const red = [['core', core, t('oc_core')], ['mem', mem, t('oc_mem')]].filter(a => zoneAt(a[0], a[1]).level === 'red');
      OC._redTxt = red.length ? t('cf_red_check', red.map(a => a[2].toLowerCase() + ' ' + sgnMhz(a[1])).join(' + ')) : '';
      const ok = await ocConfirm(t('oc_cf_title'), tbl, cfZones(core, mem), t('oc_cf_btn'));
      OC._redTxt = '';
      if (!ok) return;
      const body = {core_mhz: core, mem_mhz: mem, confirm: 'APLICAR'}; if (red.length) body.ack_red = true;
      const r = await VD3.post('/api/oc/apply', body, 'oc', null, {hw: true});
      if (r && r.ok) { toast(t('oc_applied_ok', sgnMhz(core), sgnMhz(mem))); OC.tgt = {core: core, mem: mem}; }
      else if (r) toast(t('oc_apply_fail'), 'err', tx(obj(r.result).message) || '');
      await ocLoad();
    },
    ocReset: async () => {
      const r = await VD3.post('/api/oc/reset', {}, 'oc', null, {hw: true});
      if (r && r.ok) { toast(t('oc_reset_ok')); OC.tgt = {core: 0, mem: 0}; }
      else if (r) toast(t('oc_reset_fail'), 'err');
      await ocLoad(); renderPage();
    },
    ocKeep: async el => {
      const v = !(el.getAttribute('aria-checked') === 'true');
      const r = await VD3.post('/api/oc/keep', {on: v}, 'oc', fakePost.keep);
      if (r && r.ok) { S.settings = Object.assign({}, obj(S.settings), {oc_keep_until_reboot: v}); OC.st.keep_until_reboot = v; renderPage(); }
    },
    ocScanT: el => { OC.scanTarget = el.dataset.v; renderPage(); },
    ocScanS: el => { OC.scanSec = +el.dataset.v; renderPage(); },
    ocScanGo: async () => {
      const L = lim(), isC = OC.scanTarget === 'core', step = isC ? L.sc : L.sm, max = isC ? L.cmax : L.mmax;
      const what = isC ? t('oc_core').toLowerCase() : t('oc_mem').toLowerCase();
      const c = obj(OC.st.current);
      const tbl = '<table class="t oc-cf"><tbody>' + cfRow(isC ? t('oc_core') : t('oc_mem'), sgnMhz(isC ? c.core_mhz : c.mem_mhz), '+' + step + ' … +' + max + ' MHz') + '</tbody></table>';
      const extra = '<p class="small muted" style="margin-top:12px">' + esc(t('oc_cf_scan_what', what, step, '+' + max, OC.scanSec + ' s')) + '</p><p class="small muted" style="margin-top:6px">' + esc(t('oc_cf_scan_stop')) + '</p>';
      if (!(await ocConfirm(t('oc_cf_scan_title'), tbl, extra, t('oc_cf_scan_btn')))) return;
      const r = await VD3.post('/api/oc/scan', {target: OC.scanTarget, confirm: 'APLICAR', seconds_per_step: OC.scanSec}, 'oc', null, {hw: true});
      if (r && r.ok) { const j = r.job || (r.id && r.status ? r : null); if (j) onJob(j); toast(t('oc_scan_started')); await ocLoad(); }
    },
    ocUseScan: el => { OC.tgt[el.dataset.k] = +el.dataset.v; renderPage(); ACT.ocApply(); },
    ocProf: async el => {
      const r = await VD3.post('/api/oc/profile', {action: el.dataset.v}, 'oc', fakePost.profile);
      if (r && r.ok) { toast(el.dataset.v === 'clear' ? t('oc_prof_cleared') : t('oc_prof_saved')); await ocLoad(); }
    },
    ocProfLoad: () => { const p = OC.st.profile; if (!p) return; OC.tgt = {core: +p.core_mhz || 0, mem: +p.mem_mhz || 0}; renderPage(); }
  });
})();
