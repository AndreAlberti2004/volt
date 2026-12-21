/* ==========================================================================================================
   VOLT 4 · motion system + launch intro  (D2: ui/js/05_intro.js + ui/css/05_motion.css)

   Runs in the same <script> as app.js, after it. Never edits app.js: it wraps renderPage / toast /
   applySettings through their global bindings and adds its own listeners. No eval, no inline handlers.

   window.VoltMotion  (for page code, e.g. D3's 20_oc / 30_overlay / 40_sessions / 50_health)
   ----------------------------------------------------------------------------------------------------------
   reduced()                         true when the OS asks for reduced motion. Every helper below already
                                     honors it (it jumps to the end state), so callers never need to check.
   countUp(el, to, {key, dec=0, dur=650, from=0, fmt})
                                     Counts el's text from `from` to `to` ONCE per key per session. Later calls
                                     with the same key (every SSE re-render) write the final value at once; a
                                     re-render in the middle of a count continues it on the new element.
                                     fmt(v) -> string overrides the default (fmtN when present).
   live(el, value, {key, dec=0, fmt, min=0})
                                     Writes a live value; when it differs from the last value seen for `key`
                                     by more than `min`, plays a cheap 300 ms tick (color only, no layout).
                                     Use for SSE-fed numbers. Does nothing visual on the first value.
   enter(el, {delay=0, y=6})         One-shot enter (opacity + translateY, 180 ms ease-out).
   reveal(container, selector?, {step=18, max=6})
                                     Staggered enter of container's children (or matches of selector). The
                                     stagger stops after `max` items, so long lists don't crawl in.
   pulse(el, kind?)                  A one-shot "charge" ring around el; kind 'ok' | 'warn' | 'bad'
                                     (default accent). For confirmations such as an applied OC profile.
   skeleton(lines=3, {widths})       HTML string of shimmer lines for loading states (class vm-skel).
   intro.play() / intro.skip()       Replays / ends the launch intro (play ignores sessionStorage).
   intro.enabled()                   Whether the intro will play on launch (setting 'intro', default on).

   Declarative (no JS needed in page code; processed after every renderPage):
     <b data-count="84" data-count-key="home.score" data-dec="0">0</b>     -> countUp once
     <span data-live="oc.temp" data-v="71.5" data-dec="1"></span>            -> live() tick
     <section class="vm-enter">                                            -> CSS enter on insert
   CSS classes for page code (05_motion.css): vm-skel, vm-enter, vm-tick-up / vm-tick-dn, vm-pulse.

   Intro: oscilloscope power-on, --dur-intro (1.4 s), once per launch (sessionStorage), any key / click / wheel
   skips it, never plays under prefers-reduced-motion or when the window starts hidden. The app renders
   underneath the whole time; the intro only covers it and then hands the wordmark to the header.
   Authored timeline (ms, played back scaled to 1400): 0-460 noisy input trace sweeps in and charges up · 440-640 bolt outline is struck ·
   600 flash + bolt fills · 620-900 VOLT decodes · 600-880 regulated output line draws · 760 machine line ·
   1120-1560 lockup flies into the header wordmark while the cover fades out.
   ========================================================================================================== */
(function () {
  'use strict';
  const MQ = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const reduced = () => !!(MQ && MQ.matches);
  const raf = window.requestAnimationFrame.bind(window);
  const now = () => performance.now();
  const clamp01 = v => v < 0 ? 0 : v > 1 ? 1 : v;
  const easeOut = p => 1 - Math.pow(1 - p, 4);
  const easeOutExpo = p => p >= 1 ? 1 : 1 - Math.pow(2, -10 * p);
  const easeIn = p => p * p * p;
  const easeInOut = p => p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;
  const seg = (t, a, b) => clamp01((t - a) / (b - a));
  // DESIGN.md section 7 motion tokens (mirrored from 00_tokens.css: WAAPI can't take var())
  const EASE_OUT = 'cubic-bezier(.22,1,.36,1)';
  const EASE_IN_OUT = 'cubic-bezier(.65,0,.35,1)';
  const EASE_IN = 'cubic-bezier(.55,0,1,.45)';
  const ls = {
    get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }
  };
  const ss = {
    get: k => { try { return sessionStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { sessionStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }
  };
  const cssVar = (n, fb) => { const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); return v || fb; };
  const fmtDefault = (v, dec) => (typeof fmtN === 'function') ? fmtN(v, dec) : Number(v).toFixed(dec);

  addStr({
    vm_intro: P('Animação de abertura ao iniciar o VOLT', 'Opening animation when VOLT starts'),
    vm_intro_d: P('Uma vez por abertura, cerca de 1,5 s. Qualquer tecla ou clique pula. Desligada se o Windows pedir menos animação.',
      'Once per launch, about 1.5 s. Any key or click skips it. Off when Windows asks for reduced motion.'),
    vm_ready: P('pronto', 'ready')
  });

  // ---------------------------------------------------------------- count-up (once per key per session)
  const counted = new Map(); // key -> {from, to, dec, start, dur, fmt, done}
  function writeNum(el, v, st) { el.textContent = st.fmt ? st.fmt(v) : fmtDefault(v, st.dec); }
  function countUp(el, to, o) {
    o = o || {};
    to = +to;
    if (!el || !isFinite(to)) return;
    const key = o.key || null;
    let st = key ? counted.get(key) : null;
    if (st && st.done) { st.to = to; writeNum(el, to, st); return; }
    if (!st) {
      st = {from: +o.from || 0, to: to, dec: o.dec == null ? 0 : +o.dec, start: now(), dur: o.dur || 650, fmt: o.fmt || null, done: false};
      if (key) counted.set(key, st);
      if (reduced()) { st.done = true; writeNum(el, to, st); return; }
    } else { st.to = to; }
    st.el = el;
    if (st.running) return;
    st.running = true;
    const step = () => {
      const e = st.el;
      const p = clamp01((now() - st.start) / st.dur);
      if (e && e.isConnected) writeNum(e, st.from + (st.to - st.from) * easeOutExpo(p), st);
      if (p < 1 && e && e.isConnected) raf(step);
      else { st.running = false; if (p >= 1) { st.done = true; if (e && e.isConnected) writeNum(e, st.to, st); } }
    };
    step();
  }

  // ---------------------------------------------------------------- live tick (SSE values)
  const lastLive = new Map();
  function live(el, value, o) {
    o = o || {};
    if (!el) return;
    const v = +value, key = o.key || el.dataset.live || null;
    el.textContent = o.fmt ? o.fmt(v) : isFinite(v) ? fmtDefault(v, o.dec == null ? 0 : +o.dec) : String(value);
    if (!key || !isFinite(v)) return;
    const prev = lastLive.get(key);
    lastLive.set(key, v);
    if (prev == null || reduced() || Math.abs(v - prev) <= (+o.min || 0)) return;
    const cls = v > prev ? 'vm-tick-up' : 'vm-tick-dn';
    el.classList.remove('vm-tick-up', 'vm-tick-dn');
    void el.offsetWidth; // restart the CSS animation on a reused element
    el.classList.add(cls);
  }

  // ---------------------------------------------------------------- enter / reveal / pulse / skeleton
  function enter(el, o) {
    o = o || {};
    if (!el || reduced() || !el.animate) return;
    el.animate([{opacity: 0, transform: 'translateY(' + (o.y == null ? 6 : o.y) + 'px)'}, {opacity: 1, transform: 'none'}],
      {duration: o.dur || 180, delay: o.delay || 0, easing: EASE_OUT, fill: 'backwards'});
  }
  function reveal(box, sel, o) {
    o = o || {};
    if (!box) return;
    const list = sel ? box.querySelectorAll(sel) : box.children;
    const step = o.step == null ? 18 : o.step, max = o.max || 6;
    for (let i = 0; i < list.length; i++) enter(list[i], {delay: Math.min(i, max) * step, y: o.y});
  }
  function pulse(el, kind) {
    if (!el || reduced()) return;
    el.classList.remove('vm-pulse', 'vm-pulse-ok', 'vm-pulse-warn', 'vm-pulse-bad');
    void el.offsetWidth;
    el.classList.add('vm-pulse');
    if (kind) el.classList.add('vm-pulse-' + kind);
    setTimeout(() => el.classList.remove('vm-pulse', 'vm-pulse-' + kind), 700);
  }
  function skeleton(lines, o) {
    o = o || {};
    const n = lines || 3, w = o.widths || [92, 78, 64, 84, 56];
    let h = '<div class="vm-skel-wrap" aria-busy="true">';
    for (let i = 0; i < n; i++) h += '<div class="vm-skel" style="width:' + w[i % w.length] + '%"></div>';
    return h + '</div>';
  }

  // ---------------------------------------------------------------- hooks into app.js (no edits there)
  let lastRoute = null;
  function routeKey() { const r = (typeof S !== 'undefined' && S.route) || {}; return (r.page || '') + '/' + (r.tab || ''); }
  function afterRender() {
    const main = document.getElementById('main');
    if (!main) return;
    const rk = routeKey();
    if (rk !== lastRoute) {
      const first = lastRoute === null;
      lastRoute = rk;
      if (!first && !reduced()) {
        // animate #main itself: data loads re-render its children right after the route change
        if (main.animate) main.animate([{opacity: 0, transform: 'translateY(4px)'}, {opacity: 1, transform: 'none'}],
          {duration: 160, easing: EASE_OUT});
      }
    }
    main.querySelectorAll('[data-count]').forEach(el => countUp(el, el.dataset.count, {key: el.dataset.countKey || null, dec: el.dataset.dec}));
    main.querySelectorAll('[data-live]').forEach(el => { if (el.dataset.v != null) live(el, el.dataset.v, {dec: el.dataset.dec, min: el.dataset.min}); });
    if (typeof S !== 'undefined' && S.settings && 'intro' in S.settings) ls.set('volt_intro', S.settings.intro === false ? '0' : '1');
    injectIntroToggle(main);
  }
  function injectIntroToggle(main) {
    const r = (typeof S !== 'undefined' && S.route) || {};
    if (r.page !== 'config' || r.tab !== 'avancado' || main.querySelector('[data-k="intro"]')) return;
    const anchor = main.querySelector('[data-k="confirm_risky"]');
    const lab = anchor && anchor.closest('label');
    if (!lab) return;
    const on = !(S.settings && S.settings.intro === false);
    lab.insertAdjacentHTML('afterend', '<label class="chk" title="' + esc(t('vm_intro_d')) + '"><input type="checkbox" data-act="setBool" data-k="intro"' + (on ? ' checked' : '') + '>' + esc(t('vm_intro')) + '</label>');
  }

  // the setting is saved by app.js's setBool; mirror it locally at once so the next launch knows before /api/settings loads
  document.addEventListener('change', e => {
    const el = e.target;
    if (el && el.dataset && el.dataset.k === 'intro' && el.type === 'checkbox') ls.set('volt_intro', el.checked ? '1' : '0');
  });
  if (typeof renderPage === 'function') {
    const origRender = renderPage;
    renderPage = function () { const r = origRender.apply(this, arguments); try { afterRender(); } catch (e) { console.warn('VOLT motion', e); } return r; };
  }
  if (typeof applySettings === 'function') {
    const origApply = applySettings;
    applySettings = function (se) { const r = origApply.apply(this, arguments); if (se && 'intro' in se) ls.set('volt_intro', se.intro === false ? '0' : '1'); return r; };
  }
  if (typeof toast === 'function') {
    const origToast = toast;
    toast = function () {
      const r = origToast.apply(this, arguments);
      const box = document.getElementById('toasts');
      const el = box && box.lastElementChild;
      if (el && !el._vm) {
        el._vm = 1;
        el.remove = function () {
          if (this._vmOut) return;
          this._vmOut = 1;
          if (reduced() || !this.animate || !this.isConnected) { Element.prototype.remove.call(this); return; }
          const a = this.animate([{opacity: 1, transform: 'none'}, {opacity: 0, transform: 'translateX(12px)'}], {duration: 140, easing: EASE_IN, fill: 'forwards'});
          a.onfinish = () => Element.prototype.remove.call(this);
        };
      }
      return r;
    };
  }

  // ---------------------------------------------------------------- launch intro
  const BOLT = [[9.2, 1.2], [3.2, 9.1], [7.6, 9.1], [6.6, 14.8], [12.8, 6.6], [8.3, 6.6]]; // same path as ic('bolt')
  const BOLT_D = 'M9.2 1.2 3.2 9.1h4.4l-1 5.7 6.2-8.2H8.3z';
  const OUTLINE = [1, 2, 3, 4, 5, 0, 1]; // stroke order: starts at the left vertex where the input trace arrives
  const TL = 1560; // authored timeline length (ms); played back in --dur-intro (DESIGN.md: 1400 ms)

  function machineLine() {
    try {
      const hw = (typeof S !== 'undefined' && S.st && S.st.hw) || null;
      if (hw && (hw.cpu || hw.model)) {
        const cpu = String(hw.cpu || '').replace(/\(R\)|\(TM\)/g, '').replace(/^\s*\d+(st|nd|rd|th) Gen\s+/i, '').replace(/^Intel\s+Core\s+/i, '').replace(/^AMD\s+/i, '').trim();
        const g = (hw.gpus || []).filter(x => x && x.discrete)[0] || (hw.gpus || [])[0];
        const gpu = g ? String(g.name || '').replace(/^NVIDIA\s+GeForce\s+|^AMD\s+Radeon\s+/i, '').replace(/\s+GPU$/i, '') : '';
        const ram = hw.ram_gb ? Math.round(hw.ram_gb) + ' GB' : '';
        const s = [cpu, gpu, ram].filter(Boolean).join('  ·  ');
        if (s) ls.set('volt_machine', s);
        return s;
      }
    } catch (e) { /* state not loaded */ }
    return ls.get('volt_machine') || '';
  }

  let introRun = null;
  function introEnabled() { return ls.get('volt_intro') !== '0'; }
  function shouldPlay() {
    if (reduced() || document.hidden) return false;
    if (/[?&#]nointro\b/.test(location.href)) return false;
    if (ss.get('volt_intro_done') === '1') return false;
    return introEnabled();
  }

  function playIntro() {
    if (introRun) return;
    ss.set('volt_intro_done', '1');
    const root = document.documentElement;
    const ov = document.createElement('div');
    ov.id = 'vIntro';
    ov.setAttribute('aria-hidden', 'true');
    ov.innerHTML = '<canvas></canvas><div class="vi-stage"><div class="vi-lock"><svg class="vi-bolt" viewBox="0 0 16 16"><path d="' + BOLT_D + '"/></svg>' +
      '<span class="vi-word">' + 'VOLT'.split('').map(c => '<span class="vi-ch" data-c="' + c + '">' + c + '</span>').join('') + '</span></div>' +
      '<div class="vi-meta"><span class="vi-mach"></span><span class="vi-rdy"></span></div></div>';
    document.body.appendChild(ov);
    root.classList.add('vi-on');
    const cv = ov.querySelector('canvas'), ctx = cv.getContext('2d');
    const lock = ov.querySelector('.vi-lock'), boltEl = ov.querySelector('.vi-bolt'), word = ov.querySelector('.vi-word');
    const chars = Array.prototype.slice.call(ov.querySelectorAll('.vi-ch'));
    const meta = ov.querySelector('.vi-meta');
    const accent = cssVar('--accent', '#FFD91A');
    const gridInk = cssVar('--text', '#ECEAE3');
    const DUR = parseFloat(cssVar('--dur-intro', '1400')) || 1400;
    const K = TL / DUR; // timeline ms per real ms
    const R = ms => ms / K; // authored ms -> real ms, for WAAPI timings
    matchHeader();
    const t0 = now();
    let W = 0, H = 0, dpr = 1, geo = null, grid = null, ended = false, flown = false, metaShown = false;

    // copy the header wordmark's type so the lockup is the same mark, only bigger (survives any restyle of .wordmark)
    function matchHeader() {
      const hw = document.querySelector('#hdr .wordmark');
      if (!hw) return;
      const cs = getComputedStyle(hw), fs = parseFloat(cs.fontSize) || 15;
      lock.style.fontFamily = cs.fontFamily;
      lock.style.fontWeight = cs.fontWeight;
      const lsp = parseFloat(cs.letterSpacing); if (isFinite(lsp)) lock.style.letterSpacing = (lsp / fs) + 'em';
      const gap = parseFloat(cs.columnGap); if (isFinite(gap)) lock.style.gap = (gap / fs) + 'em';
      const hb = hw.querySelector('svg'); const r = hb && hb.getBoundingClientRect();
      if (r && r.width) { boltEl.style.width = boltEl.style.height = (r.width / fs) + 'em'; }
    }
    function layout() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      W = window.innerWidth; H = window.innerHeight;
      cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
      cv.style.width = W + 'px'; cv.style.height = H + 'px';
      const br = boltEl.getBoundingClientRect(), wr = word.getBoundingClientRect();
      const s = br.width / 16;
      const pts = BOLT.map(p => [br.left + p[0] * s, br.top + p[1] * s]);
      geo = {pts: pts, inY: pts[1][1], inX: pts[1][0], outX: pts[4][0], outY: pts[4][1], cx: br.left + br.width / 2, cy: br.top + br.height / 2,
        wl: wr.left - 14, wr: wr.right + 10};
      let len = 0; const segs = [];
      for (let i = 0; i < OUTLINE.length - 1; i++) { const a = pts[OUTLINE[i]], b = pts[OUTLINE[i + 1]]; const l = Math.hypot(b[0] - a[0], b[1] - a[1]); segs.push([a, b, l]); len += l; }
      geo.segs = segs; geo.len = len;
      grid = document.createElement('canvas');
      grid.width = cv.width; grid.height = cv.height;
      const g = grid.getContext('2d');
      g.scale(dpr, dpr);
      g.strokeStyle = gridInk; g.lineWidth = 1;
      const div = Math.max(56, Math.round(Math.min(W, H) / 9));
      const ox = (geo.cx % div), oy = (geo.inY % div);
      g.globalAlpha = 0.05; g.beginPath();
      for (let x = ox; x < W; x += div) { g.moveTo(Math.round(x) + 0.5, 0); g.lineTo(Math.round(x) + 0.5, H); }
      for (let y = oy; y < H; y += div) { g.moveTo(0, Math.round(y) + 0.5); g.lineTo(W, Math.round(y) + 0.5); }
      g.stroke();
      g.globalAlpha = 0.14; g.beginPath(); // minor ticks on the center axis, like a scope graticule
      for (let x = ox % (div / 5); x < geo.inX - 8; x += div / 5) { g.moveTo(Math.round(x) + 0.5, geo.inY - 3); g.lineTo(Math.round(x) + 0.5, geo.inY + 4); }
      g.stroke();
    }
    layout();
    const onResize = () => { if (!ended) layout(); };
    window.addEventListener('resize', onResize);

    function noise(x, t) { return Math.sin(x * 0.052 + t * 0.011) * 0.5 + Math.sin(x * 0.137 - t * 0.019) * 0.32 + Math.sin(x * 0.311 + t * 0.027) * 0.18; }
    function trace(fromX, toX, yFn) { ctx.beginPath(); ctx.moveTo(fromX, yFn(fromX)); for (let x = fromX + 3; x < toX; x += 3) ctx.lineTo(x, yFn(x)); ctx.lineTo(toX, yFn(toX)); }
    function glowStroke(alpha) {
      ctx.globalAlpha = alpha * 0.14; ctx.lineWidth = 7; ctx.stroke();
      ctx.globalAlpha = alpha * 0.30; ctx.lineWidth = 3.5; ctx.stroke();
      ctx.globalAlpha = alpha; ctx.lineWidth = 1.6; ctx.stroke();
    }
    function headDot(x, y, a) {
      const r = 22, gr = ctx.createRadialGradient(x, y, 0, x, y, r);
      gr.addColorStop(0, accent); gr.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.globalAlpha = a * 0.55; ctx.fillStyle = gr; ctx.fillRect(x - r, y - r, r * 2, r * 2);
      ctx.globalAlpha = a; ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(x, y, 1.8, 0, 6.2832); ctx.fill();
    }

    function frame() {
      if (ended) return;
      const t = (now() - t0) * K;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.strokeStyle = accent; ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      const fade = 1 - easeOut(seg(t, 1120, 1380)); // canvas leaves before the lockup lands
      const gflash = 1 + 1.6 * (1 - easeOut(seg(t, 600, 900))) * (t >= 600 ? 1 : 0); // graticule lights up on the strike
      ctx.globalAlpha = Math.min(1, seg(t, 0, 220) * fade * gflash); ctx.drawImage(grid, 0, 0, W, H);

      // 1. noisy input sweeps in and charges up toward the bolt (accelerates into the strike)
      const sp0 = seg(t, 0, 460), sweep = 0.35 * sp0 + 0.65 * easeIn(sp0); // visible at once, then accelerates into the strike
      const headX = geo.inX * sweep;
      const settle = easeOut(seg(t, 620, 980)); // after the strike the input is regulated flat
      const yIn = x => {
        const p = x / geo.inX;
        const amp = (2 + 30 * p * p * p) * (1 - settle);
        return geo.inY + noise(x * (1 + p * 1.6), t) * amp * Math.min(1, (geo.inX - x) / 18 + 0.15);
      };
      if (headX > 1) { trace(0, headX, yIn); glowStroke(fade); }
      if (t < 470) headDot(headX, yIn(headX), seg(t, 0, 80));

      // 2. the bolt outline is struck, starting at the vertex where the trace arrives
      const sp = easeOut(seg(t, 440, 640));
      if (sp > 0) {
        let left = geo.len * sp;
        ctx.beginPath(); ctx.moveTo(geo.segs[0][0][0], geo.segs[0][0][1]);
        let hx = 0, hy = 0;
        for (const s of geo.segs) {
          if (left <= 0) break;
          const k = Math.min(1, left / s[2]);
          hx = s[0][0] + (s[1][0] - s[0][0]) * k; hy = s[0][1] + (s[1][1] - s[0][1]) * k;
          ctx.lineTo(hx, hy); left -= s[2];
        }
        const outlineA = 1 - seg(t, 700, 900);
        glowStroke(outlineA * fade);
        if (sp < 1) headDot(hx, hy, 1);
      }

      // 3. strike flash
      const fl = seg(t, 600, 980);
      if (fl > 0 && fl < 1) {
        const r = Math.max(W, H) * 0.42, a = (1 - easeOut(fl)) * 0.26;
        const gr = ctx.createRadialGradient(geo.cx, geo.cy, 0, geo.cx, geo.cy, r);
        gr.addColorStop(0, accent); gr.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.globalAlpha = a; ctx.fillStyle = gr; ctx.fillRect(geo.cx - r, geo.cy - r, r * 2, r * 2);
      }

      // 4. regulated output: a clean, flat rail leaves the bolt, passing behind the wordmark like a wire label
      const op = easeOut(seg(t, 600, 880));
      if (op > 0) {
        const endX = geo.outX + (W - geo.outX) * op;
        ctx.beginPath(); ctx.moveTo(geo.outX, geo.outY);
        ctx.lineTo(Math.min(endX, geo.wl), geo.outY);
        if (endX > geo.wr) { ctx.moveTo(geo.wr, geo.outY); ctx.lineTo(endX, geo.outY); }
        glowStroke(fade);
        if (op < 1) headDot(endX, geo.outY, 1);
      }

      // DOM parts driven from the same clock
      if (!metaShown && t >= 760) {
        metaShown = true;
        const m = machineLine();
        meta.querySelector('.vi-mach').textContent = m;
        meta.querySelector('.vi-rdy').textContent = m ? window.t('vm_ready') : '';
        meta.classList.add('in');
      }
      decode(t);
      if (!flown && t >= 1120) fly();
      if (t < TL) raf(frame); else finish();
    }

    const GLYPHS = '01<>/\\|=+*#%VOLT';
    function decode(t) {
      for (let i = 0; i < chars.length; i++) {
        const c = chars[i], st = 620 + i * 55, end = st + 130;
        if (t < st) continue;
        if (!c._in) { c._in = 1; c.classList.add('in'); }
        if (t < end) c.textContent = GLYPHS[(Math.random() * GLYPHS.length) | 0];
        else if (!c._done) { c._done = 1; c.textContent = c.dataset.c; }
      }
    }

    // bolt fill comes in on the strike
    boltEl.animate([{opacity: 0, transform: 'scale(.94)'}, {opacity: 1, transform: 'none'}], {duration: R(260), delay: R(580), easing: EASE_OUT, fill: 'backwards'});

    function fly() {
      flown = true;
      chars.forEach(c => { c._done = 1; c.textContent = c.dataset.c; });
      const target = document.querySelector('#hdr .wordmark');
      const from = lock.getBoundingClientRect();
      meta.animate([{opacity: 1}, {opacity: 0}], {duration: R(200), easing: EASE_OUT, fill: 'forwards'});
      ov.animate([{backgroundColor: getComputedStyle(ov).backgroundColor}, {backgroundColor: 'rgba(0,0,0,0)'}],
        {duration: R(360), delay: R(80), easing: EASE_OUT, fill: 'forwards'});
      if (target) {
        // land the big bolt exactly on the header's bolt (scale from bolt widths, align left edges and centers)
        const tb = target.querySelector('svg') || target, mb = boltEl.getBoundingClientRect(), to = tb.getBoundingClientRect();
        const k = (to.width && mb.width) ? to.width / mb.width : 0.25;
        const dx = to.left - from.left - (mb.left - from.left) * k;
        const dy = (to.top + to.height / 2) - (from.top + from.height / 2);
        lock.style.transformOrigin = '0 50%';
        lock.animate([{transform: 'none'}, {transform: 'translate(' + dx + 'px,' + dy + 'px) scale(' + k + ')'}],
          {duration: R(420), easing: EASE_IN_OUT, fill: 'forwards'});
      } else {
        lock.animate([{opacity: 1}, {opacity: 0}], {duration: R(300), easing: EASE_OUT, fill: 'forwards'});
      }
    }

    function finish(fast) {
      if (ended) return;
      ended = true;
      window.removeEventListener('resize', onResize);
      ['keydown', 'pointerdown', 'wheel'].forEach(ev => window.removeEventListener(ev, onSkip, true));
      clearTimeout(safety);
      const done = () => { ov.remove(); root.classList.remove('vi-on'); introRun = null; };
      if (fast && ov.animate) {
        root.classList.remove('vi-on');
        ov.animate([{opacity: 1}, {opacity: 0}], {duration: 140, easing: EASE_IN, fill: 'forwards'}).onfinish = done;
      } else done();
    }
    function onSkip(e) {
      if (e.type === 'keydown') { e.preventDefault(); e.stopPropagation(); }
      finish(true);
    }
    ['keydown', 'pointerdown', 'wheel'].forEach(ev => window.addEventListener(ev, onSkip, true));
    const safety = setTimeout(() => finish(true), DUR + 1200); // rAF can stall in a background window
    introRun = {skip: () => finish(true)};
    raf(frame);
  }

  window.VoltMotion = {
    reduced: reduced, countUp: countUp, live: live, enter: enter, reveal: reveal, pulse: pulse, skeleton: skeleton,
    intro: {
      play: () => { if (!reduced()) playIntro(); },
      skip: () => { if (introRun) introRun.skip(); },
      enabled: introEnabled
    }
  };

  try { afterRender(); } catch (e) { /* first render already done by boot() */ }
  if (shouldPlay()) playIntro();
})();
