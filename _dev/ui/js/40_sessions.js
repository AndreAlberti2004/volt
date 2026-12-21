/* ======================================================================================
   VOLT 4 · D3 pages, part 3: Sessions & stats (#/sessoes, #/sessoes?id=…, #/sessoes?a=…&b=…).
   ====================================================================================== */
(function () {
  'use strict';
  const VD3 = window.VD3;

  addStr({
    se_title: P('Sessões de jogo', 'Game sessions'),
    se_sub: P('Cada partida vira um relatório: FPS de verdade, quanto esquentou, os picos e o que limitou.', 'Every match becomes a report: real FPS, how hot it got, the peaks and what held it back.'),
    se_rec_label: P('Nome da sessão (opcional)', 'Session name (optional)'), se_rec_ph: P('ex.: Deadlock ranked', 'e.g. Deadlock ranked'),
    se_rec_start: P('Começar a gravar', 'Start recording'), se_rec_stop: P('Parar e gerar relatório', 'Stop and build report'),
    se_rec_on: P('Gravando · {0}', 'Recording · {0}'), se_rec_auto: P('O overlay também grava sozinho quando "Gravar sessão" está ligado.', 'The overlay also records on its own when "Record session" is on.'),
    se_list: P('Gravadas', 'Recorded'), se_none: P('Nenhuma sessão gravada ainda. Ligue o overlay ou clique em "Começar a gravar" e jogue uma partida.', 'No sessions recorded yet. Turn on the overlay or click "Start recording" and play a match.'),
    se_pick: P('Escolha uma sessão para ver o relatório.', 'Pick a session to see its report.'),
    se_fps_avg: P('FPS médio', 'Average FPS'), se_p1: P('1% low', '1% low'), se_p01: P('0,1% low', '0.1% low'),
    se_cpu_max: P('CPU chegou a', 'CPU peaked at'), se_gpu_max: P('GPU chegou a', 'GPU peaked at'),
    se_of: P('de {0}', 'of {0}'), se_avg: P('média {0}', 'avg {0}'), se_avg_p95: P('média {0} · p95 {1}', 'avg {0} · p95 {1}'), se_above: P('{0} acima de {1} °C', '{0} above {1} °C'), se_never_above: P('nunca passou de {0} °C', 'never above {0} °C'),
    se_peak_cpu: P('Pico de uso da CPU', 'CPU peak load'), se_peak_gpu: P('Pico de uso da GPU', 'GPU peak load'), se_vram: P('VRAM no pico', 'Peak VRAM'), se_ram: P('RAM no pico', 'Peak RAM'),
    se_thr: P('Tempo limitado', 'Time throttled'), se_thr_v: P('GPU {0}% · CPU {1}%', 'GPU {0}% · CPU {1}%'),
    se_c_fps: P('FPS ao longo da partida', 'FPS across the match'), se_c_temp: P('Temperaturas', 'Temperatures'), se_c_util: P('Uso', 'Load'), se_c_hist: P('Distribuição de FPS', 'FPS distribution'),
    se_c_ft: P('Frametime', 'Frametime'), se_stutters: P('{0} engasgos', '{0} stutters'), se_stutter_def: P('quadro acima de 2× a mediana', 'frame above 2× the median'),
    se_temps: P('Calor', 'Heat'), se_col_avg: P('Média', 'Average'), se_col_p95: P('p95', 'p95'), se_col_max: P('Máxima', 'Max'), se_col_above: P('Tempo acima do limite', 'Time above limit'),
    se_findings: P('O que o VOLT encontrou', 'What VOLT found'), se_no_findings: P('Nada fora do normal nesta sessão.', 'Nothing out of the ordinary in this session.'),
    se_delete: P('Apagar', 'Delete'), se_del_title: P('Apagar a sessão "{0}"?', 'Delete session "{0}"?'), se_del_body: P('O relatório e as amostras somem do disco. Não dá para desfazer.', 'The report and its samples are removed from disk. This cannot be undone.'),
    se_del_btn: P('Apagar sessão', 'Delete session'), se_deleted: P('Sessão apagada.', 'Session deleted.'),
    se_compare: P('Comparar com…', 'Compare with…'), se_compare_t: P('Comparação', 'Comparison'), se_back: P('Voltar à sessão', 'Back to session'),
    se_delta_better: P('melhor', 'better'), se_delta_worse: P('pior', 'worse'), se_cmp_fps: P('FPS das duas sessões', 'FPS of both sessions'),
    se_started: P('Gravando. Pode abrir o jogo.', 'Recording. You can open the game.'), se_stopped: P('Sessão salva. Relatório pronto.', 'Session saved. Report ready.'),
    se_cpu: P('CPU', 'CPU'), se_gpu: P('GPU', 'GPU'), se_dur: P('Duração', 'Duration'), se_low_legend: P('1% low (janela)', '1% low (window)'), se_eyebrow: P('Sessão', 'Session'), se_hist_axis: P('% do tempo por faixa de FPS', '% of time per FPS band')
  });

  addStr({
    se_oc_tag: P('OC {0}', 'OC {0}'), se_oc_stock: P('Original', 'Stock'), se_oc_mixed: P('OC mudou', 'OC changed'),
    se_oc_tip: P('Offsets da GPU durante a sessão (núcleo / memória, MHz).', 'GPU offsets during the session (core / memory, MHz).'),
    se_oc_mixed_tip: P('O offset mudou no meio da sessão: ela fica fora da comparação com e sem OC.', 'The offset changed mid-session: it is left out of the with/without OC comparison.'),
    se_cmp_stock: P('Comparar com sessão original', 'Compare with a stock session'), se_cmp_oc: P('Comparar com sessão com OC', 'Compare with an OC session')
  });
  const SE = VD3.se = {list: null, rec: null, det: {}, loading: {}};
  // GPU offset state of a session (same rules as session_oc_info in 82_sessions.py)
  function ocInfo(x) {
    if (x && x.oc && x.oc.state) return x.oc;
    const o = x && x.oc; if (!o || !o.start) return {state: 'unknown'};
    const a = o.start, b = o.end || a, c = +a.core_mhz || 0, m = +a.mem_mhz || 0;
    if (o.changed || c !== (+b.core_mhz || 0) || m !== (+b.mem_mhz || 0)) return {state: 'mixed', core_mhz: c, mem_mhz: m};
    return {state: c || m ? 'oc' : 'stock', core_mhz: c, mem_mhz: m};
  }
  const sg = v => (v >= 0 ? '+' : '−') + Math.abs(v);
  function ocTag(x, small) {
    const o = ocInfo(x);
    if (o.state === 'oc') return '<span class="tag accent se-oc" title="' + esc(t('se_oc_tip') + ' ' + sg(o.core_mhz) + '/' + sg(o.mem_mhz)) + '">' + esc(small ? 'OC' : t('se_oc_tag', sg(o.core_mhz) + '/' + sg(o.mem_mhz))) + '</span>';
    if (o.state === 'mixed') return '<span class="tag caution se-oc" title="' + esc(t('se_oc_mixed_tip')) + '">' + esc(t('se_oc_mixed')) + '</span>';
    if (o.state === 'stock' && !small) return '<span class="tag line se-oc" title="' + esc(t('se_oc_tip')) + '">' + esc(t('se_oc_stock')) + '</span>';
    return '';
  }
  // the newest session of the same game with the opposite offset state (stock <-> oc)
  function ocCounterpart(m) {
    const o = ocInfo(m); if (o.state !== 'oc' && o.state !== 'stock') return null;
    const want = o.state === 'oc' ? 'stock' : 'oc', g = String(m.game || '').toLowerCase();
    return arr(SE.list).filter(x => x.id !== m.id && String(x.game || '').toLowerCase() === g && ocInfo(x).state === want)[0] || null;
  }

  // ---------- sample data (only when /api/sessions is missing) ----------
  const FAKE_LIST = [
    {id: 'demo-deadlock-1', start: '2026-12-20T21:04:00', seconds: 2412, game: 'Deadlock', label: 'Ranked à noite', base: 286, cpuT: 94, gpuT: 79, thr: 6.2, seed: 3},
    {id: 'demo-cs2-1', start: '2026-12-19T19:30:00', seconds: 1888, game: 'Counter-Strike 2', label: 'FACEIT', base: 341, cpuT: 91, gpuT: 74, thr: 2.1, seed: 9},
    {id: 'demo-deadlock-0', start: '2026-12-17T22:10:00', seconds: 3105, game: 'Deadlock', label: 'Antes do VOLT', base: 248, cpuT: 98, gpuT: 83, thr: 17.8, seed: 5},
    {id: 'demo-cp-1', start: '2026-12-14T16:02:00', seconds: 1320, game: 'Cyberpunk 2077', label: '', base: 74, cpuT: 86, gpuT: 86, thr: 11.4, seed: 21}
  ];
  function rnd(seed) { let s = seed >>> 0; return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
  function pct(a, p) { const s = a.filter(isNum).slice().sort((x, y) => x - y); if (!s.length) return null; return s[Math.min(s.length - 1, Math.max(0, Math.floor(p / 100 * (s.length - 1))))]; }
  function avg(a) { const v = a.filter(isNum); return v.length ? v.reduce((x, y) => x + y, 0) / v.length : null; }
  function fakeDetail(id) {
    const m = FAKE_LIST.filter(x => x.id === id)[0]; if (!m) return null;
    const R = rnd(m.seed), n = 600, T = m.seconds;
    const s = {t: [], fps: [], fps_1low: [], cpu_temp: [], gpu_temp: [], cpu_util: [], gpu_util: [], gpu_clock: [], vram: [], ram: []};
    let ct = 62, gt = 55;
    for (let i = 0; i < n; i++) {
      const tt = i / n, warm = 1 - Math.exp(-tt * 9);
      const fight = Math.sin(tt * 37) > .55 ? 1 : 0;
      const f = m.base * (1 - .14 * fight - .06 * Math.sin(tt * 11)) + (R() - .5) * m.base * .08 - (R() < .02 ? m.base * .35 : 0);
      ct += ((60 + (m.cpuT - 62) * warm * (.86 + .14 * fight)) - ct) * .2 + (R() - .5) * 1.6;
      gt += ((54 + (m.gpuT - 56) * warm * (.9 + .1 * fight)) - gt) * .15 + (R() - .5) * .9;
      s.t.push(Math.round(T * i / n)); s.fps.push(Math.round(f)); s.fps_1low.push(Math.round(f * (.68 + R() * .06)));
      s.cpu_temp.push(+Math.min(m.cpuT + .5, ct).toFixed(1)); s.gpu_temp.push(+Math.min(m.gpuT + .4, gt).toFixed(1));
      s.cpu_util.push(Math.round(40 + 22 * fight + R() * 14)); s.gpu_util.push(Math.round(Math.min(99, 84 + 10 * fight + R() * 6)));
      s.gpu_clock.push(Math.round(2460 - (gt > 80 ? 120 : 0) + R() * 40)); s.vram.push(+(5.1 + tt * .8 + R() * .1).toFixed(2)); s.ram.push(+(13.6 + tt * 1.1 + R() * .2).toFixed(2));
    }
    const fps = s.fps, ftAll = fps.map(f => 1000 / Math.max(1, f));
    const lo = Math.floor(Math.min.apply(null, fps) / 10) * 10, hi = Math.ceil(Math.max.apply(null, fps) / 10) * 10, bw = Math.max(5, Math.round((hi - lo) / 24 / 5) * 5);
    const hist = []; for (let b = lo; b < hi; b += bw) hist.push([b, fps.filter(f => f >= b && f < b + bw).length]);
    const above = (a, th) => Math.round(a.filter(v => v >= th).length * T / n);
    const stats = {
      fps: {avg: avg(fps), p1: pct(fps, 1), p01: pct(fps, .1), min: Math.min.apply(null, fps), max: Math.max.apply(null, fps), stdev: 18.2, hist: hist},
      frametime: {p50: pct(ftAll, 50), p95: pct(ftAll, 95), p99: pct(ftAll, 99), p999: pct(ftAll, 99.9), max: Math.max.apply(null, ftAll), stutters: Math.round(m.thr * 3.4)},
      cpu: {util_avg: avg(s.cpu_util), util_max: Math.max.apply(null, s.cpu_util), temp_avg: avg(s.cpu_temp), temp_max: Math.max.apply(null, s.cpu_temp), temp_p95: pct(s.cpu_temp, 95), clock_avg: 4.3},
      gpu: {util_avg: avg(s.gpu_util), util_max: Math.max.apply(null, s.gpu_util), temp_avg: avg(s.gpu_temp), temp_max: Math.max.apply(null, s.gpu_temp), power_avg: 96, power_max: 105, clock_avg: avg(s.gpu_clock), vram_max: Math.max.apply(null, s.vram)},
      ram: {used_max_gb: Math.max.apply(null, s.ram)},
      throttle: {gpu_pct: m.thr, cpu_pct: +(m.thr * .6).toFixed(1), reasons: m.thr > 10 ? ['power', 'thermal'] : ['power']},
      time_above: {cpu_90c_s: above(s.cpu_temp, 90), gpu_85c_s: above(s.gpu_temp, 85)}
    };
    const findings = [];
    if (stats.cpu.temp_max >= 95) findings.push({sev: 'bad', pt: 'A CPU encostou em ' + Math.round(stats.cpu.temp_max) + ' °C e ficou ' + VD3.dur(stats.time_above.cpu_90c_s) + ' acima de 90 °C. Base com ventilação ou limpeza das saídas de ar ajudam.', en: 'The CPU touched ' + Math.round(stats.cpu.temp_max) + ' °C and spent ' + VD3.dur(stats.time_above.cpu_90c_s) + ' above 90 °C. A cooling pad or cleaning the vents helps.'});
    else if (stats.cpu.temp_max >= 90) findings.push({sev: 'warn', pt: 'A CPU passou de 90 °C por ' + VD3.dur(stats.time_above.cpu_90c_s) + '. Normal para o i7-13620H em carga, mas no limite.', en: 'The CPU went past 90 °C for ' + VD3.dur(stats.time_above.cpu_90c_s) + '. Normal for the i7-13620H under load, but at the edge.'});
    else findings.push({sev: 'ok', pt: 'CPU sob controle: máxima de ' + Math.round(stats.cpu.temp_max) + ' °C.', en: 'CPU under control: peak of ' + Math.round(stats.cpu.temp_max) + ' °C.'});
    if (stats.gpu.util_avg > 90) findings.push({sev: 'ok', pt: 'A GPU ficou em ' + Math.round(stats.gpu.util_avg) + '% na média: o limite é ela, como deve ser.', en: 'The GPU averaged ' + Math.round(stats.gpu.util_avg) + '%: it is the limit, as it should be.'});
    if (m.thr > 10) findings.push({sev: 'warn', pt: 'A GPU baixou o clock ' + fmtN(m.thr, 0) + '% do tempo por energia e temperatura.', en: 'The GPU lowered its clock ' + fmtN(m.thr, 0) + '% of the time for power and temperature.'});
    findings.push({sev: stats.frametime.stutters > 30 ? 'warn' : 'ok', pt: stats.frametime.stutters + ' engasgos em ' + VD3.dur(T) + '.', en: stats.frametime.stutters + ' stutters in ' + VD3.dur(T) + '.'});
    return {meta: {id: m.id, start: m.start, end: null, seconds: T, game: m.game, label: m.label, process: m.game.toLowerCase().replace(/[^a-z0-9]/g, '') + '.exe'}, stats: stats, series: s, findings: findings};
  }
  function fakeList() {
    return {sessions: FAKE_LIST.map(m => { const d = fakeDetail(m.id); return {id: m.id, start: m.start, end: null, seconds: m.seconds, game: m.game, label: m.label, avg_fps: d.stats.fps.avg, p1_low: d.stats.fps.p1, cpu_temp_max: d.stats.cpu.temp_max, gpu_temp_max: d.stats.gpu.temp_max, throttle_pct: m.thr}; }), recording: SE.fakeRec || null};
  }

  async function seLoadList() {
    const d = await VD3.get('/api/sessions', 'sessions', fakeList);
    SE.list = listOf(d, 'sessions').slice().sort((a, b) => String(b.start || '').localeCompare(String(a.start || '')));
    SE.rec = d && !Array.isArray(d) ? d.recording || null : null;
    VD3.rerender('sessoes');
  }
  async function seLoadDetail(id) {
    if (!id || SE.loading[id]) return;
    SE.loading[id] = 1;
    const sample = VD3.fake.sessions && FAKE_LIST.some(x => x.id === id);
    const d = sample ? fakeDetail(id) : await VD3.get('/api/sessions/' + encodeURIComponent(id), 'sessions', () => fakeDetail(id));
    SE.loading[id] = 0;
    SE.det[id] = d || {_err: true};
    VD3.rerender('sessoes');
  }
  VD3.loop('sessoes', 'rec', 5000, () => (SE.rec ? seLoadList() : null));

  // ---------- markup ----------
  function title(m) { return m.label ? m.label : m.game || m.process || m.id; }
  // eyebrow: game and process only where they add something the title does not already say
  function eyebrow(m) {
    const tt = String(title(m)).toLowerCase(), seen = {}, out = [];
    [m.game, m.process].forEach(v => { const k = String(v || '').toLowerCase(); if (k && k !== tt && !seen[k]) { seen[k] = 1; out.push(v); } });
    return out.length ? out.join(' · ') : t('se_eyebrow');
  }
  // "Compare with…": an instrument-style button + popover listbox (keyboard: ↑/↓, Home/End, Enter, Esc)
  function cmpPicker(others) {
    return '<div class="se-cmp" id="se-cmp"><button class="btn sm se-cmp-b" id="se-cmp-b" data-act="seCmpToggle" aria-haspopup="listbox" aria-expanded="false" aria-controls="se-cmp-l">' + ic('layers') + '<span>' + esc(t('se_compare')) + '</span>' + ic('chevd', 'se-cmp-chev') + '</button>' +
      '<ul class="se-cmp-l" id="se-cmp-l" role="listbox" tabindex="-1" aria-label="' + esc(t('se_compare')) + '" hidden>' + others.map((o, i) => '<li role="option" id="se-cmp-o' + i + '" class="se-cmp-o" data-id="' + esc(o.id) + '" aria-selected="false"><b class="ell">' + esc(title(o)) + '</b><span class="small faint num">' + esc(fmtDate(o.start, false)) + '</span><span class="small num se-cmp-f">' + (fmtN(o.avg_fps, 0) || '—') + '<span class="unit"> fps</span></span></li>').join('') + '</ul></div>';
  }
  function cmpEls() { return {box: document.getElementById('se-cmp'), b: document.getElementById('se-cmp-b'), l: document.getElementById('se-cmp-l')}; }
  function cmpOpts() { const e = cmpEls(); return e.l ? Array.prototype.slice.call(e.l.querySelectorAll('[role=option]')) : []; }
  function cmpActive(i) { const o = cmpOpts(), e = cmpEls(); if (!o.length) return; i = (i + o.length) % o.length; o.forEach((x, k) => { x.classList.toggle('act', k === i); x.setAttribute('aria-selected', k === i ? 'true' : 'false'); }); e.l.setAttribute('aria-activedescendant', o[i].id); o[i].scrollIntoView({block: 'nearest'}); SE.cmpI = i; }
  function cmpOpen(on, focusBtn) {
    const e = cmpEls(); if (!e.l) return;
    e.l.hidden = !on; e.b.setAttribute('aria-expanded', on ? 'true' : 'false'); e.box.classList.toggle('open', on);
    if (on) { e.l.focus({preventScroll: true}); cmpActive(0); } else if (focusBtn) e.b.focus();
  }
  function cmpPick(id) { const cur = (S.route.q || {}).id || (SE.list[0] && SE.list[0].id); cmpOpen(false); if (id) go('sessoes', null, {a: cur, b: id}); }
  document.addEventListener('keydown', e => {
    const el = cmpEls(); if (!el.box) return;
    if (e.target === el.b && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); cmpOpen(true); if (e.key === 'ArrowUp') cmpActive(-1); return; }
    if (e.target !== el.l) return;
    const n = cmpOpts().length, i = SE.cmpI || 0;
    if (e.key === 'ArrowDown') { e.preventDefault(); cmpActive(i + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); cmpActive(i - 1); }
    else if (e.key === 'Home') { e.preventDefault(); cmpActive(0); }
    else if (e.key === 'End') { e.preventDefault(); cmpActive(n - 1); }
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); const o = cmpOpts()[i]; if (o) cmpPick(o.dataset.id); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cmpOpen(false, true); }
    else if (e.key === 'Tab') cmpOpen(false);
  }, true);
  document.addEventListener('click', e => {
    const el = cmpEls(); if (!el.box || el.l.hidden) return;
    const o = e.target.closest ? e.target.closest('.se-cmp-o') : null;
    if (o && el.l.contains(o)) { cmpPick(o.dataset.id); return; }
    if (!el.box.contains(e.target)) cmpOpen(false);
  });
  document.addEventListener('mousemove', e => { const o = e.target && e.target.closest ? e.target.closest('.se-cmp-o') : null; if (o) { const i = cmpOpts().indexOf(o); if (i >= 0 && i !== SE.cmpI) cmpActive(i); } });
  function heroTemp(label, max, avgV, p95, aboveS, th) {
    const cls = max >= th + 5 ? 'bad' : max >= th ? 'warn' : '';
    const sub = isNum(aboveS) && aboveS > 0 ? t('se_above', VD3.dur(aboveS), th) : t('se_never_above', th);
    return '<div class="se-hero-t ' + cls + '"><span class="silk">' + esc(label) + '</span><div class="se-big"><b class="num" data-count="' + (+max || 0).toFixed(0) + '" data-count-key="se.' + esc(label) + '.' + (+max || 0) + '">' + (fmtN(max, 0) || '—') + '</b><span class="unit">°C</span></div>' +
      '<div class="se-heat" style="--t:' + VD3.heatPct(max).toFixed(3) + ';--hc:' + VD3.heat(max) + '"><i></i></div>' +
      '<div class="small ' + (cls ? 'c-' + (cls === 'bad' ? 'loss' : 'caution') : 'faint') + '">' + esc(sub) + '</div><div class="small faint">' + esc(isNum(p95) ? t('se_avg_p95', fmtN(avgV, 0) + ' °C', fmtN(p95, 0) + ' °C') : t('se_avg', fmtN(avgV, 0) + ' °C')) + '</div></div>';
  }
  function readout(label, v, unit, dec, sub, cls) {
    return '<div class="readout ' + (cls || '') + '"><span class="l silk">' + esc(label) + '</span><span class="v"><b class="num">' + (fmtN(v, dec || 0) || '—') + '</b>' + (unit ? '<span class="unit">' + esc(unit) + '</span>' : '') + '</span>' + (sub ? '<span class="small faint">' + esc(sub) + '</span>' : '') + '</div>';
  }
  function detailHtml(d) {
    const m = obj(d.meta), s = obj(d.stats), f = obj(s.fps), ft = obj(s.frametime), c = obj(s.cpu), g = obj(s.gpu), th = obj(s.throttle), ta = obj(s.time_above);
    const others = arr(SE.list).filter(x => x.id !== m.id);
    const cp = ocCounterpart(m), mo = ocInfo(m).state;
    let h = '<div class="se-dh"><div><span class="silk">' + esc(eyebrow(m)) + '</span><h2>' + esc(title(m)) + ocTag(m) + '</h2><span class="small faint">' + esc(fmtDate(m.start)) + ' · ' + esc(VD3.dur(m.seconds)) + '</span></div><span class="spacer"></span>' +
      (cp ? btn(t(mo === 'oc' ? 'se_cmp_stock' : 'se_cmp_oc'), 'seCmpOc', 'sm', 'data-a="' + esc(mo === 'oc' ? cp.id : m.id) + '" data-b="' + esc(mo === 'oc' ? m.id : cp.id) + '"', 'chip') : '') +
      (others.length ? cmpPicker(others) : '') +
      btn(t('se_delete'), 'seDelete', 'ghost sm', 'data-id="' + esc(m.id) + '" data-name="' + esc(title(m)) + '"', 'x') + '</div>';
    // hero: the numbers André asked for, big
    h += '<section class="panel instr se-hero"><div class="se-hero-f"><span class="silk">' + esc(t('se_fps_avg')) + '</span><div class="se-big xl"><b class="num" data-count="' + Math.round(+f.avg || 0) + '" data-count-key="se.fps.' + esc(m.id) + '">' + (fmtN(f.avg, 0) || '—') + '</b><span class="unit">FPS</span></div>' +
      '<div class="se-lows"><div><span class="lbl">' + esc(t('se_p1')) + '</span><b class="num">' + (fmtN(f.p1, 0) || '—') + '</b></div><div><span class="lbl">' + esc(t('se_p01')) + '</span><b class="num">' + (fmtN(f.p01, 0) || '—') + '</b></div><div><span class="lbl">min · max</span><b class="num">' + (fmtN(f.min, 0) || '—') + ' · ' + (fmtN(f.max, 0) || '—') + '</b></div></div></div>' +
      heroTemp(t('se_cpu_max'), c.temp_max, c.temp_avg, c.temp_p95, ta.cpu_90c_s, 90) + heroTemp(t('se_gpu_max'), g.temp_max, g.temp_avg, null, ta.gpu_85c_s, 85) + '</section>';
    h += '<div class="se-peaks">' + readout(t('se_peak_cpu'), c.util_max, '%', 0, t('se_avg', fmtN(c.util_avg, 0) + '%')) + readout(t('se_peak_gpu'), g.util_max, '%', 0, t('se_avg', fmtN(g.util_avg, 0) + '%')) +
      readout(t('se_vram'), g.vram_max, 'GB', 1, t('se_of', '8 GB')) + readout(t('se_ram'), obj(s.ram).used_max_gb, 'GB', 1, t('se_of', '40 GB')) +
      readout(t('se_thr'), th.gpu_pct, '%', 1, t('se_thr_v', fmtN(th.gpu_pct, 1), fmtN(th.cpu_pct, 1)), +th.gpu_pct > 10 ? 'warn' : '') + '</div>';
    h += '<div class="grid g2 se-charts"><section class="panel"><div class="ptitle">' + esc(t('se_c_fps')) + '<span class="sp"><span class="oc-leg"><i class="a"></i>FPS<i class="d"></i>' + esc(t('se_low_legend')) + '</span></span></div><canvas class="v3-cv" id="se-c-fps" height="190" aria-hidden="true"></canvas></section>' +
      '<section class="panel"><div class="ptitle">' + esc(t('se_c_temp')) + '<span class="sp"><span class="oc-leg"><i class="m"></i>' + esc(t('se_cpu')) + '<i class="c"></i>' + esc(t('se_gpu')) + '</span></span></div><canvas class="v3-cv" id="se-c-temp" height="164" aria-hidden="true"></canvas><canvas class="se-strip" id="se-c-strip" height="20" aria-hidden="true"></canvas></section>' +
      '<section class="panel"><div class="ptitle">' + esc(t('se_c_hist')) + '<span class="sp small faint se-axn">' + esc(t('se_hist_axis')) + '</span></div><canvas class="v3-cv" id="se-c-hist" height="170" aria-hidden="true"></canvas></section>' +
      '<section class="panel"><div class="ptitle">' + esc(t('se_c_ft')) + '<span class="sp"><span class="tag ' + (+ft.stutters > 30 ? 'caution' : '') + '" title="' + esc(t('se_stutter_def')) + '">' + esc(t('se_stutters', fmtN(ft.stutters, 0) || 0)) + '</span></span></div>' + ftBars(ft) + '</section></div>';
    h += '<div class="grid se-bottom"><section class="panel"><div class="ptitle">' + esc(t('se_temps')) + '</div><div class="tw"><table class="t"><thead><tr><th></th><th class="r">' + esc(t('se_col_avg')) + '</th><th class="r">' + esc(t('se_col_p95')) + '</th><th class="r">' + esc(t('se_col_max')) + '</th><th class="r">' + esc(t('se_col_above')) + '</th></tr></thead><tbody>' +
      tRow('CPU', c.temp_avg, c.temp_p95, c.temp_max, ta.cpu_90c_s, 90) + tRow('GPU', g.temp_avg, null, g.temp_max, ta.gpu_85c_s, 85) + '</tbody></table></div>' +
      '<div class="ptitle" style="margin-top:16px">' + esc(t('se_c_util')) + '<span class="sp"><span class="oc-leg"><i class="m"></i>CPU<i class="c"></i>GPU</span></span></div><canvas class="v3-cv" id="se-c-util" height="120" aria-hidden="true"></canvas></section>' +
      '<section class="panel se-find"><div class="ptitle">' + esc(t('se_findings')) + '</div>' + findingsHtml(d.findings) + '</section></div>';
    return h;
  }
  function tRow(n, a, p, mx, ab, th) {
    return '<tr><td><b style="font-weight:600">' + n + '</b></td><td class="r">' + N(a, 0, '°C', '—') + '</td><td class="r">' + N(p, 0, '°C', '—') + '</td><td class="r"><span class="se-tmax" style="--hc:' + VD3.heat(mx) + '"></span>' + N(mx, 0, '°C', '—') + '</td><td class="r ' + (ab > 0 ? 'c-caution' : 'faint') + '">' + (ab > 0 ? esc(VD3.dur(ab)) + ' <span class="faint">≥ ' + th + ' °C</span>' : '—') + '</td></tr>';
  }
  function ftBars(ft) {
    const rows = [['p50', ft.p50], ['p95', ft.p95], ['p99', ft.p99], ['p99.9', ft.p999], ['max', ft.max]];
    const mx = Math.max.apply(null, rows.map(r => +r[1] || 0).concat([1]));
    const med = +ft.p50 || 0;
    return '<div class="se-ft">' + rows.map(r => { const v = +r[1] || 0, bad = med && v > med * 2; return '<div class="se-ftr"><span class="lbl num">' + r[0] + '</span><span class="track ' + (bad ? 'warn' : 'acc') + '"><i style="width:' + clamp(v / mx * 100, 1, 100).toFixed(1) + '%"></i></span><b class="num">' + (fmtN(v, 1) || '—') + '<span class="unit"> ms</span></b><span class="small faint num">' + (v ? fmtN(1000 / v, 0) + ' fps' : '') + '</span></div>'; }).join('') + '</div>';
  }
  function findingsHtml(F) {
    F = arr(F);
    if (!F.length) return '<p class="muted">' + esc(t('se_no_findings')) + '</p>';
    const order = {bad: 0, warn: 1, ok: 2};
    return '<ul class="se-fl">' + F.slice().sort((a, b) => (order[a.sev] || 3) - (order[b.sev] || 3)).map(x => '<li class="' + VD3.stat(x.sev) + '"><span class="led ' + VD3.stat(x.sev) + '"></span><span>' + esc(tx(x)) + '</span></li>').join('') + '</ul>';
  }
  // round time ticks (30 s … 1 h steps) for a chart that VD3.lines drew with xlabels:[] (so it reserved the 20 px axis band)
  const TICK_STEPS = [30, 60, 120, 300, 600, 900, 1200, 1800, 3600, 7200];
  function tLabel(s) { return s >= 3600 ? Math.floor(s / 3600) + 'h' + (s % 3600 ? p2(Math.round(s % 3600 / 60)) : '') : s % 60 ? Math.floor(s / 60) + ':' + p2(s % 60) : Math.round(s / 60) + ' min'; }
  function timeAxis(cv, T, padL, padR) {
    if (!cv || !isNum(T) || T <= 0) return;
    const K = VD3.col(), ctx = cv.getContext('2d'), r = cv.getBoundingClientRect(), w = r.width, h = r.height, W = w - padL - padR;
    ctx.font = '11px ' + K.mono; ctx.textBaseline = 'alphabetic';
    const minGap = ctx.measureText('00 min').width + 18;
    const step = TICK_STEPS.filter(st => W * st / T >= minGap)[0] || TICK_STEPS[TICK_STEPS.length - 1];
    let lastR = -1e9;
    for (let s = 0; s <= T + 1e-6; s += step) {
      const x = padL + W * s / T, lb = tLabel(s), tw = ctx.measureText(lb).width;
      ctx.strokeStyle = K.lineS; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(Math.round(x) + .5, h - 20); ctx.lineTo(Math.round(x) + .5, h - 16); ctx.stroke();
      let lx = x - tw / 2; if (lx < padL - 4) lx = padL - 4; if (lx + tw > w) lx = w - tw;
      if (lx < lastR + 10) continue; // drop a label that would touch its neighbour
      ctx.fillStyle = K.t3; ctx.textAlign = 'left'; ctx.fillText(lb, lx, h - 4); lastR = lx + tw;
    }
  }
  // FPS histogram with a y scale (% of the match) and bin labels; bins below the 1% low are painted warn.
  function niceStep(raw) { const p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p; }
  function hist(cv, H, p1) {
    const c = VD3.canvas(cv); if (!c || !H.length) return;
    const K = VD3.col(), ctx = c.ctx, total = H.reduce((a, x) => a + (+x[1] || 0), 0) || 1;
    const padL = 40, padR = 10, padT = 10, padB = 20, W = c.w - padL - padR, Hh = c.h - padT - padB;
    const pc = H.map(x => (+x[1] || 0) / total * 100), mx = Math.max.apply(null, pc.concat([1]));
    const ys = niceStep(mx / 4), top = Math.ceil(mx / ys) * ys, Y = v => padT + Hh - v / top * Hh;
    ctx.fillStyle = K.sunken; ctx.fillRect(padL, padT, W, Hh);
    ctx.font = '11px ' + K.mono; ctx.textBaseline = 'middle';
    for (let v = 0; v <= top + 1e-9; v += ys) { const yy = Math.round(Y(v)) + .5; ctx.strokeStyle = K.line; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + W, yy); ctx.stroke(); ctx.fillStyle = K.t3; ctx.textAlign = 'right'; ctx.fillText(fmtN(v, ys < 1 ? 1 : 0) + '%', padL - 6, yy); }
    const n = H.length, bw = W / n;
    pc.forEach((v, i) => { const bh = Math.max(v > 0 ? 1 : 0, v / top * Hh); ctx.fillStyle = isNum(p1) && H[i][0] < p1 ? K.caution : K.ch1; ctx.fillRect(padL + i * bw + 1, padT + Hh - bh, Math.max(1, bw - 2), bh); });
    // bin labels: bin start values at a round stride, dropped when they would touch
    const b0 = +H[0][0], bwV = n > 1 ? +H[1][0] - b0 : 10, vStep = niceStep(Math.max(bwV, (+H[n - 1][0] + bwV - b0) / 6));
    ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left'; let lastR = -1e9;
    for (let v = Math.ceil(b0 / vStep) * vStep; v <= +H[n - 1][0] + bwV; v += vStep) {
      const x = padL + (v - b0) / bwV * bw, lb = fmtN(v, 0), tw = ctx.measureText(lb).width; let lx = x - tw / 2;
      if (lx < padL - 4) lx = padL - 4; if (lx + tw > c.w) lx = c.w - tw;
      ctx.strokeStyle = K.lineS; ctx.beginPath(); ctx.moveTo(Math.round(x) + .5, padT + Hh); ctx.lineTo(Math.round(x) + .5, padT + Hh + 4); ctx.stroke();
      if (lx < lastR + 10) continue; ctx.fillStyle = K.t3; ctx.fillText(lb, lx, c.h - 4); lastR = lx + tw;
    }
    if (isNum(p1) && p1 >= b0 && p1 <= +H[n - 1][0] + bwV) {
      const x = Math.round(padL + (p1 - b0) / bwV * bw) + .5; ctx.save(); ctx.strokeStyle = K.caution; ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + Hh); ctx.stroke(); ctx.restore();
      ctx.fillStyle = K.caution; ctx.textBaseline = 'top'; ctx.textAlign = x > padL + W - 80 ? 'right' : 'left'; ctx.fillText('1% low ' + fmtN(p1, 0), x + (ctx.textAlign === 'right' ? -5 : 5), padT + 4);
    }
  }
  function drawDetail(d, pre) {
    const K = VD3.col(), s = obj(d.series), st = obj(d.stats), T = obj(d.meta).seconds || (arr(s.t).slice(-1)[0] || 0);
    pre = pre || 'se-c-';
    const el = id => document.getElementById(pre + id);
    if (el('fps')) VD3.lines(el('fps'), [{vals: arr(s.fps), color: K.ch1, fill: true, width: 1.5}, {vals: arr(s.fps_1low), color: K.ch1, width: 1, dash: [2, 3]}], {min: 0, xlabels: [], marks: isNum(obj(st.fps).avg) ? [{v: st.fps.avg, color: K.t3, label: 'avg ' + fmtN(st.fps.avg, 0)}] : []});
    if (el('fps')) timeAxis(el('fps'), T, 40, 10);
    if (el('temp')) VD3.lines(el('temp'), [{vals: arr(s.cpu_temp), color: K.ch3, width: 1.5}, {vals: arr(s.gpu_temp), color: K.ch2, width: 1.5}], {min: 40, max: 100, padB: 4, marks: [{v: 90, color: K.caution, label: 'CPU 90 °C'}, {v: 85, color: K.caution}]});
    if (el('strip')) strip(el('strip'), arr(s.cpu_temp), arr(s.gpu_temp));
    if (el('util')) VD3.lines(el('util'), [{vals: arr(s.cpu_util), color: K.ch3, width: 1.2}, {vals: arr(s.gpu_util), color: K.ch2, width: 1.2}], {min: 0, max: 100, grid: 2});
    if (el('hist')) hist(el('hist'), arr(obj(st.fps).hist), obj(st.fps).p1);
  }
  // a thermal-camera strip: each column painted with the hotter of CPU/GPU on the iron ramp
  function strip(cv, a, b) {
    const c = VD3.canvas(cv); if (!c) return;
    const n = Math.max(a.length, b.length); if (!n) return;
    const padL = 40, padR = 10, W = c.w - padL - padR;
    for (let i = 0; i < n; i++) { c.ctx.fillStyle = VD3.heat(Math.max(+a[i] || 0, +b[i] || 0)); c.ctx.fillRect(padL + W * i / n, 6, W / n + .6, c.h - 8); }
    c.ctx.font = '11px ' + VD3.col().mono; c.ctx.fillStyle = VD3.col().t3; c.ctx.textBaseline = 'middle'; c.ctx.textAlign = 'right'; c.ctx.fillText('°C', padL - 6, c.h / 2 + 2);
  }

  // ---------- compare ----------
  function cmpRow(label, a, b, unit, dec, higherBetter) {
    const da = isNum(a) && isNum(b) ? b - a : null;
    const good = da == null || Math.abs(da) < 1e-9 ? '' : (da > 0) === higherBetter ? 'gain' : 'loss';
    return '<tr><td>' + esc(label) + '</td><td class="r">' + N(a, dec, unit, '—') + '</td><td class="r">' + N(b, dec, unit, '—') + '</td><td class="r ' + (good ? 'c-' + good : 'faint') + '">' + (da == null ? '—' : esc((da > 0 ? '+' : '') + fmtN(da, dec)) + (good ? ' <span class="small">' + esc(good === 'gain' ? t('se_delta_better') : t('se_delta_worse')) + '</span>' : '')) + '</td></tr>';
  }
  function compareHtml(A, B) {
    const sa = obj(A.stats), sb = obj(B.stats), ma = obj(A.meta), mb = obj(B.meta);
    const g = (s, a, b) => obj(s[a])[b];
    let h = '<div class="se-dh"><div><span class="silk">' + esc(t('se_compare_t')) + '</span><h2>' + esc(title(ma)) + ' <span class="faint">vs</span> ' + esc(title(mb)) + '</h2></div><span class="spacer"></span>' + btn(t('se_back'), 'seOpen', 'sm', 'data-id="' + esc(ma.id) + '"', 'undo') + '</div>';
    h += '<div class="grid g2 se-cmp-hero">' + [[A, 'a'], [B, 'b']].map(x => { const s = obj(x[0].stats), m = obj(x[0].meta); return '<section class="panel instr se-cmp-card ' + x[1] + '"><span class="silk">' + esc(m.game || '') + ' · ' + esc(fmtDate(m.start, false)) + '</span><h3>' + esc(title(m)) + ocTag(m) + '</h3><div class="se-cmp-nums">' +
      '<div><span class="lbl">' + esc(t('se_fps_avg')) + '</span><b class="num">' + (fmtN(g(s, 'fps', 'avg'), 0) || '—') + '</b></div><div><span class="lbl">' + esc(t('se_p1')) + '</span><b class="num">' + (fmtN(g(s, 'fps', 'p1'), 0) || '—') + '</b></div>' +
      '<div><span class="lbl">CPU max</span><b class="num">' + (fmtN(g(s, 'cpu', 'temp_max'), 0) || '—') + '<span class="unit">°C</span></b></div><div><span class="lbl">GPU max</span><b class="num">' + (fmtN(g(s, 'gpu', 'temp_max'), 0) || '—') + '<span class="unit">°C</span></b></div></div></section>'; }).join('') + '</div>';
    h += '<section class="panel"><div class="ptitle">' + esc(t('se_cmp_fps')) + '<span class="sp"><span class="oc-leg"><i class="a"></i>' + esc(title(ma)) + '<i class="c"></i>' + esc(title(mb)) + '</span></span></div><canvas class="v3-cv" id="se-cmp-fps" height="200" aria-hidden="true"></canvas></section>';
    h += '<section class="panel" style="margin-top:16px"><div class="tw"><table class="t se-cmp-t"><thead><tr><th></th><th class="r">' + esc(title(ma)) + '</th><th class="r">' + esc(title(mb)) + '</th><th class="r">Δ</th></tr></thead><tbody>' +
      cmpRow(t('se_fps_avg'), g(sa, 'fps', 'avg'), g(sb, 'fps', 'avg'), '', 0, true) + cmpRow(t('se_p1'), g(sa, 'fps', 'p1'), g(sb, 'fps', 'p1'), '', 0, true) + cmpRow(t('se_p01'), g(sa, 'fps', 'p01'), g(sb, 'fps', 'p01'), '', 0, true) +
      cmpRow('Frametime p99', g(sa, 'frametime', 'p99'), g(sb, 'frametime', 'p99'), 'ms', 1, false) + cmpRow(t('se_stutters', '').trim(), g(sa, 'frametime', 'stutters'), g(sb, 'frametime', 'stutters'), '', 0, false) +
      cmpRow('CPU ' + t('se_col_max').toLowerCase(), g(sa, 'cpu', 'temp_max'), g(sb, 'cpu', 'temp_max'), '°C', 0, false) + cmpRow('GPU ' + t('se_col_max').toLowerCase(), g(sa, 'gpu', 'temp_max'), g(sb, 'gpu', 'temp_max'), '°C', 0, false) +
      cmpRow(t('se_peak_cpu'), g(sa, 'cpu', 'util_max'), g(sb, 'cpu', 'util_max'), '%', 0, false) + cmpRow(t('se_vram'), g(sa, 'gpu', 'vram_max'), g(sb, 'gpu', 'vram_max'), 'GB', 1, false) +
      cmpRow(t('se_thr') + ' GPU', g(sa, 'throttle', 'gpu_pct'), g(sb, 'throttle', 'gpu_pct'), '%', 1, false) + '</tbody></table></div></section>';
    return h;
  }
  function drawCompare(A, B) {
    const K = VD3.col(), el = document.getElementById('se-cmp-fps'); if (!el) return;
    const a = arr(obj(A.series).fps), b = arr(obj(B.series).fps);
    VD3.lines(el, [{vals: a, color: K.ch1, width: 1.5}, {vals: b, color: K.ch2, width: 1.5}], {min: 0, xlabels: ['0%', '25%', '50%', '75%', '100%']});
  }

  function listHtml(sel) {
    const L = arr(SE.list);
    let h = '<section class="panel se-rec' + (SE.rec ? ' is-live' : '') + '">' + (SE.rec ? '<div class="row"><span class="led live"></span><b>' + esc(t('se_rec_on', VD3.dur(SE.rec.seconds || (Date.now() - (parseDate(SE.rec.start) || new Date()).getTime()) / 1000))) + '</b></div><div class="small faint" style="margin:4px 0 10px">' + esc(SE.rec.label || SE.rec.game || '') + '</div>' + btn(t('se_rec_stop'), 'seStop', 'primary', '', 'stop')
      : '<label class="lbl" for="se-label">' + esc(t('se_rec_label')) + '</label><div class="se-rec-f"><input type="text" id="se-label" placeholder="' + esc(t('se_rec_ph')) + '">' + btn(t('se_rec_start'), 'seStart', 'primary', '', 'rec') + '</div><p class="small faint" style="margin-top:8px">' + esc(t('se_rec_auto')) + '</p>') + '</section>';
    h += '<div class="se-lh silk">' + esc(t('se_list')) + '<span class="faint num">' + L.length + '</span></div>';
    if (!L.length) return h + '<p class="small muted se-empty">' + esc(t('se_none')) + '</p>';
    h += '<ul class="se-list">' + L.map(x => '<li><button class="se-it' + (x.id === sel ? ' sel' : '') + '" data-act="seOpen" data-id="' + esc(x.id) + '"' + (x.id === sel ? ' aria-current="true"' : '') + '><span class="se-it-t"><b class="ell">' + esc(title(x)) + '</b>' + ocTag(x, true) + '<span class="small faint">' + esc(x.label ? x.game || '' : '') + '</span></span>' +
      '<span class="small faint">' + esc(fmtDate(x.start)) + ' · ' + esc(VD3.dur(x.seconds)) + '</span><span class="se-it-n"><span><b class="num">' + (fmtN(x.avg_fps, 0) || '—') + '</b><span class="unit"> fps</span></span><span><b class="num">' + (fmtN(x.p1_low, 0) || '—') + '</b><span class="unit"> 1%</span></span>' +
      '<span class="se-it-temp"><i style="--hc:' + VD3.heat(x.cpu_temp_max) + '"></i><b class="num">' + (fmtN(x.cpu_temp_max, 0) || '—') + '</b><span class="unit">°C</span></span></span></button></li>').join('') + '</ul>';
    return h;
  }

  PAGES.sessoes = function () {
    if (SE.list == null) { seLoadList(); return '<div class="page v3">' + pageHead(t('se_title'), '') + '<section class="panel">' + skel(6) + '</section></div>'; }
    const q = S.route.q || {};
    const L = arr(SE.list);
    const a = q.a, b = q.b, id = q.id || a || (L[0] && L[0].id);
    let main = '';
    if (a && b) {
      const A = SE.det[a], B = SE.det[b];
      if (!A) seLoadDetail(a); if (!B) seLoadDetail(b);
      if (A && B && !A._err && !B._err) { main = compareHtml(A, B); VD3.mount(() => drawCompare(A, B)); } else main = '<section class="panel">' + skel(8) + '</section>';
    } else if (id) {
      const d = SE.det[id];
      if (!d) { seLoadDetail(id); main = '<section class="panel">' + skel(8) + '</section>'; }
      else if (d._err) main = '<section class="panel errbox"><p>' + esc(t('err_render')) + '</p></section>';
      else { main = detailHtml(d); VD3.mount(() => drawDetail(d)); }
    } else main = '<section class="panel">' + emptyState(t('se_pick')) + '</section>';
    return '<div class="page v3 v3-se">' + pageHead(t('se_title'), VD3.sampleTag('sessions')) + '<p class="v3-lede">' + esc(t('se_sub')) + '</p><div class="se-grid"><aside class="se-side">' + listHtml(id) + '</aside><div class="se-main">' + main + '</div></div></div>';
  };
  window.addEventListener('resize', () => { if (!VD3.onPage('sessoes')) return; const q = S.route.q || {}; if (q.a && q.b && SE.det[q.a] && SE.det[q.b]) drawCompare(SE.det[q.a], SE.det[q.b]); else { const id = q.id || (SE.list && SE.list[0] && SE.list[0].id); if (SE.det[id]) drawDetail(SE.det[id]); } });

  Object.assign(ACT, {
    seOpen: el => go('sessoes', null, {id: el.dataset.id}),
    seCmpOc: el => go('sessoes', null, {a: el.dataset.a, b: el.dataset.b}),
    seCmpToggle: () => { const e = cmpEls(); if (e.l) cmpOpen(e.l.hidden); },
    seStart: async () => {
      const lbl = $('#se-label'), label = lbl ? lbl.value.trim() : '';
      const r = await VD3.post('/api/sessions/start', {label: label}, 'sessions', b => { SE.fakeRec = {start: new Date().toISOString(), label: b.label, seconds: 0}; return {ok: true}; });
      if (r) { toast(t('se_started')); await seLoadList(); }
    },
    seStop: async () => {
      const r = await VD3.post('/api/sessions/stop', {}, 'sessions', () => { SE.fakeRec = null; return {ok: true}; });
      if (r) { toast(t('se_stopped')); await seLoadList(); const nid = r.id || (r.session && r.session.id); if (nid) go('sessoes', null, {id: nid}); }
    },
    seDelete: async el => {
      if (!(await confirmBox(t('se_del_title', el.dataset.name), esc(t('se_del_body')), t('se_del_btn'), true))) return;
      const id = el.dataset.id;
      const r = await VD3.post('/api/sessions/delete', {id: id}, 'sessions', () => { const i = FAKE_LIST.findIndex(x => x.id === id); if (i >= 0) FAKE_LIST.splice(i, 1); return {ok: true}; });
      if (r) { delete SE.det[id]; toast(t('se_deleted')); await seLoadList(); go('sessoes'); }
    }
  });
})();
