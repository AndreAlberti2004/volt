/* ======================================================================================
   VOLT 4 · D3 pages, part 4: Health scan (#/saude) + late registration fix-up.
   ====================================================================================== */
(function () {
  'use strict';
  const VD3 = window.VD3;

  addStr({
    hs_title: P('Saúde do PC', 'PC health'),
    hs_sub: P('Procura erros de hardware nos registros do Windows, nos discos, na bateria e nos drivers. Só lê, não muda nada.', 'Looks for hardware errors in Windows logs, disks, battery and drivers. Read-only, changes nothing.'),
    hs_score: P('Nota de saúde', 'Health score'), hs_of: P('de 100', 'of 100'),
    hs_band_ok: P('Tudo em ordem', 'All good'), hs_band_warn: P('Vale dar uma olhada', 'Worth a look'), hs_band_bad: P('Tem problema para resolver', 'Something needs fixing'),
    hs_counts: P('{0} ok · {1} atenção · {2} problema', '{0} ok · {1} attention · {2} problem'),
    hs_when: P('Varredura {0} · levou {1}', 'Scanned {0} · took {1}'), hs_never: P('Nenhuma varredura ainda.', 'No scan yet.'),
    hs_quick: P('Varredura rápida', 'Quick scan'), hs_quick_d: P('cerca de 20 s · eventos do Windows, sensores, drivers', 'about 20 s · Windows events, sensors, drivers'),
    hs_deep: P('Varredura completa', 'Deep scan'), hs_deep_d: P('cerca de 1 min · inclui SMART dos discos e relatório da bateria', 'about 1 min · adds disk SMART and the battery report'),
    hs_running: P('Varrendo…', 'Scanning…'), hs_sent: P('Varredura iniciada.', 'Scan started.'), hs_done: P('Varredura pronta.', 'Scan finished.'),
    hs_empty: P('Rode a primeira varredura para ver a saúde de cada componente.', 'Run the first scan to see the health of each component.'),
    hs_checks: P('{0} verificações', '{0} checks'), hs_value: P('Encontrado', 'Found'), hs_expected: P('Esperado', 'Expected'),
    hs_evidence: P('Evidência', 'Evidence'), hs_fix: P('Como resolver', 'How to fix'), hs_source: P('Fonte', 'Source'),
    hs_st_ok: P('ok', 'ok'), hs_st_warn: P('atenção', 'attention'), hs_st_bad: P('problema', 'problem'), hs_st_unk: P('sem dado', 'no data'),
    hs_nodata: P('sem dados', 'no data'), hs_will: P('O que a varredura confere', 'What the scan checks'), hs_will_n: P('{0} componentes', '{0} components'), hs_pending: P('aguardando', 'pending'),
    hsw_cpu: P('Processador', 'Processor'), hsw_cpu_d: P('Erros de máquina (WHEA) e limitação térmica registrada.', 'Machine-check (WHEA) errors and logged thermal throttling.'),
    hsw_gpu: P('Placa de vídeo', 'Graphics card'), hsw_gpu_d: P('Reinícios do driver NVIDIA, erros PCIe e idade do driver.', 'NVIDIA driver resets, PCIe errors and driver age.'),
    hsw_ram: P('Memória RAM', 'Memory'), hsw_ram_d: P('Erros corrigidos e o último Diagnóstico de Memória.', 'Corrected errors and the last Memory Diagnostic.'),
    hsw_disk: P('Discos', 'Disks'), hsw_disk_d: P('SMART, desgaste do SSD e erros de disco/NTFS.', 'SMART, SSD wear and disk/NTFS errors.'),
    hsw_battery: P('Bateria', 'Battery'), hsw_battery_d: P('Capacidade atual contra a original e ciclos.', 'Current vs design capacity and cycles.'),
    hsw_drivers: P('Drivers', 'Drivers'), hsw_drivers_d: P('Drivers críticos desatualizados.', 'Outdated critical drivers.'),
    hsw_system: P('Windows', 'Windows'), hsw_system_d: P('Desligamentos inesperados, telas azuis e jogos que fecharam sozinhos.', 'Unexpected shutdowns, blue screens and games that crashed.'),
    hsw_display: P('Telas', 'Displays'), hsw_display_d: P('Resolução e taxa de atualização de cada tela.', 'Resolution and refresh rate of each display.'),
    hsw_thermal: P('Temperatura', 'Thermals'), hsw_thermal_d: P('Picos das sessões gravadas e temperatura em repouso.', 'Peaks from recorded sessions and idle temperature.'),
    hs_open: P('Ver verificações', 'See checks'), hs_close: P('Fechar', 'Close'), hs_cancel: P('Parar', 'Stop')
  });

  const HS = VD3.hs = {last: null, sel: null, open: {}, fakeJob: null, hadJob: false};
  const COMP_ICON = {cpu: 'chip', gpu: 'layers', ram: 'list', disk: 'folder', battery: 'bat', drivers: 'gear', system: 'shield', display: 'gauge', thermal: 'therm'};

  // ---------- sample data (only when /api/healthscan/last is missing) ----------
  const C = (id, status, pt, en, fix, value, expected, evidence, source) => ({id: id, name: {pt: pt, en: en}, status: status, value: value, expected: expected, evidence: evidence, fix: fix, source: source});
  function fakeLast() {
    return {when: new Date(Date.now() - 3 * 3600e3).toISOString(), seconds: 21.4, score: 86, components: [
      {id: 'cpu', name: {pt: 'Processador', en: 'Processor'}, status: 'ok', summary: {pt: 'i7-13620H sem erros de máquina (WHEA) em 30 dias.', en: 'i7-13620H with no machine-check (WHEA) errors in 30 days.'}, checks: [
        C('whea_cpu', 'ok', 'Erros de máquina (WHEA)', 'Machine checks (WHEA)', null, '0', '0', 'System log · WHEA-Logger 18/19 · 30 days · 0 events', 'eventlog'),
        C('thr_37', 'warn', 'Limitação térmica registrada', 'Logged thermal throttling', {pt: 'Normal em notebook gamer com carga longa. Se for frequente: base com ventilação e perfil "Desempenho" no OMEN Gaming Hub.', en: 'Normal on a gaming laptop under long load. If frequent: cooling pad and the "Performance" profile in OMEN Gaming Hub.'}, '14 vezes', '0', 'Kernel-Processor-Power 37 · last 2026-12-20 22:31 · "The speed of processor 4 in group 0 is being limited by system firmware"', 'eventlog')]},
      {id: 'gpu', name: {pt: 'Placa de vídeo', en: 'Graphics card'}, status: 'warn', summary: {pt: '2 reinícios do driver NVIDIA na última semana.', en: '2 NVIDIA driver resets in the last week.'}, checks: [
        C('tdr', 'warn', 'Reinício do driver (TDR)', 'Driver reset (TDR)', {pt: 'Coincide com overclock? Volte ao original em Overclock. Se continuar, reinstale o driver 592.82 com instalação limpa.', en: 'Does it match an overclock? Go back to stock in Overclock. If it persists, reinstall driver 592.82 with a clean install.'}, '2 em 7 dias', '0', 'System · nvlddmkm 153 · 2026-12-17 22:48, 2026-12-17 23:05\nDisplay 4101 · "Display driver nvlddmkm stopped responding and has successfully recovered."', 'eventlog'),
        C('gpu_pcie', 'ok', 'Erros PCIe', 'PCIe errors', null, '0', '0', 'WHEA-Logger 17 · 0 events', 'eventlog'),
        C('gpu_drv_age', 'ok', 'Idade do driver', 'Driver age', null, '592.82 · 12 dias', '< 90 dias', 'nvidia-smi · driver 592.82 · 2026-12-09', 'nvml')]},
      {id: 'ram', name: {pt: 'Memória RAM', en: 'Memory'}, status: 'ok', summary: {pt: '40 GB sem erros. Último teste de memória: aprovado.', en: '40 GB with no errors. Last memory test: passed.'}, checks: [
        C('memdiag', 'ok', 'Diagnóstico de Memória do Windows', 'Windows Memory Diagnostic', null, 'aprovado', 'sem erros', 'MemoryDiagnostics-Results 1201 · 2026-11-02 · "no errors were detected"', 'eventlog'),
        C('whea_mem', 'ok', 'Erros corrigidos de memória', 'Corrected memory errors', null, '0', '0', 'WHEA-Logger 47 · 0 events', 'eventlog')]},
      {id: 'disk', name: {pt: 'Discos', en: 'Disks'}, status: 'ok', summary: {pt: 'SSD NVMe saudável, 4% de desgaste.', en: 'Healthy NVMe SSD, 4% wear.'}, checks: [
        C('smart', 'ok', 'SMART / confiabilidade', 'SMART / reliability', null, 'desgaste 4% · 41 °C', 'desgaste < 80%', 'Get-StorageReliabilityCounter · Wear 4 · Temperature 41 · ReadErrorsUncorrected 0 · PowerOnHours 2214', 'powershell'),
        C('ntfs', 'ok', 'Erros de disco e NTFS', 'Disk and NTFS errors', null, '0', '0', 'System · disk 7/51/153, Ntfs 55/98 · 30 days · 0 events', 'eventlog')]},
      {id: 'battery', name: {pt: 'Bateria', en: 'Battery'}, status: 'warn', summary: {pt: 'Segura 81% da carga original.', en: 'Holds 81% of its original charge.'}, checks: [
        C('wear', 'warn', 'Desgaste', 'Wear', {pt: 'Esperado depois de 2 anos. Se joga sempre na tomada, ative o limite de carga em 80% no OMEN Gaming Hub para durar mais.', en: 'Expected after 2 years. If you always play plugged in, enable the 80% charge limit in OMEN Gaming Hub so it lasts longer.'}, '81% (67,0 de 83,0 Wh)', '> 80%', 'powercfg /batteryreport · DesignCapacity 83000 mWh · FullChargeCapacity 67020 mWh · CycleCount 214', 'powercfg')]},
      {id: 'drivers', name: {pt: 'Drivers', en: 'Drivers'}, status: 'ok', summary: {pt: 'Nenhum driver crítico com mais de 1 ano.', en: 'No critical driver older than a year.'}, checks: [
        C('drv_old', 'ok', 'Drivers antigos', 'Old drivers', null, '0 críticos', '0', 'Win32_PnPSignedDriver · Intel UHD 31.0.101.5592 (2025-03) · Realtek audio 6.0.9600 (2025-06)', 'wmi')]},
      {id: 'system', name: {pt: 'Windows', en: 'Windows'}, status: 'bad', summary: {pt: '1 desligamento inesperado e 3 travamentos do Deadlock.', en: '1 unexpected shutdown and 3 Deadlock crashes.'}, checks: [
        C('kp41', 'bad', 'Desligamento inesperado', 'Unexpected shutdown', {pt: 'Kernel-Power 41 sem BugCheck costuma ser falta de energia ou travamento total. Aconteceu durante overclock? Rode a varredura completa e grave uma sessão para ver temperaturas.', en: 'Kernel-Power 41 without a BugCheck is usually power loss or a hard hang. Did it happen during an overclock? Run the deep scan and record a session to see temperatures.'}, '1 em 30 dias', '0', 'System · Kernel-Power 41 · 2026-12-17 23:09 · BugcheckCode 0 · PowerButtonTimestamp 0', 'eventlog'),
        C('app_crash', 'warn', 'Jogos fechando sozinhos', 'Games crashing', {pt: 'Os 3 travamentos do Deadlock foram na mesma noite dos reinícios do driver: provavelmente o mesmo problema.', en: 'The 3 Deadlock crashes were the same night as the driver resets: probably the same issue.'}, 'deadlock.exe ×3', '0', 'Application · Error 1000 · deadlock.exe · module nvwgf2umx.dll · 2026-12-17', 'eventlog'),
        C('bugcheck', 'ok', 'Tela azul (BugCheck)', 'Blue screen (BugCheck)', null, '0', '0', 'System · BugCheck 1001 · 30 days · 0 events', 'eventlog'),
        C('sfc', 'unknown', 'Integridade do sistema (SFC/DISM)', 'System integrity (SFC/DISM)', null, 'só na varredura completa', 'sem corrupção', 'CBS.log not read in quick scan', 'cbs')]},
      {id: 'display', name: {pt: 'Telas', en: 'Displays'}, status: 'ok', summary: {pt: '1920×1080 a 200 Hz (USB-C) e 165 Hz interna, como esperado.', en: '1920×1080 at 200 Hz (USB-C) and 165 Hz internal, as expected.'}, checks: [
        C('refresh', 'ok', 'Taxa de atualização', 'Refresh rate', null, '200 Hz · 165 Hz', 'máxima do painel', 'EnumDisplaySettings · \\\\.\\DISPLAY1 1920x1080@200 · \\\\.\\DISPLAY2 1920x1080@165', 'win32')]},
      {id: 'thermal', name: {pt: 'Temperatura', en: 'Thermals'}, status: 'warn', summary: {pt: 'CPU passou de 95 °C em 2 sessões recentes.', en: 'CPU went past 95 °C in 2 recent sessions.'}, checks: [
        C('sess_cpu', 'warn', 'Picos da CPU em jogo', 'CPU peaks in game', {pt: 'Limpe as saídas de ar e use base com ventilação. Veja os picos em Sessões.', en: 'Clean the vents and use a cooling pad. See the peaks in Sessions.'}, '98 °C máx.', '< 95 °C', 'sessions · demo-deadlock-0 max 98.4 °C · demo-deadlock-1 max 94.5 °C', 'sessions'),
        C('idle_t', 'ok', 'Temperatura em repouso', 'Idle temperature', null, '48 °C', '< 60 °C', 'sensors_sample · cpu 48 °C · gpu 44 °C', 'sensors')]}
    ]};
  }

  async function hsLoad() {
    const d = await VD3.get('/api/healthscan/last', 'health', fakeLast);
    HS.last = d && (d.components || d.when) ? d : {};
    VD3.rerender('saude');
  }
  function hsJob() { return jobOfKind(/health/) || HS.fakeJob; }
  VD3.loop('saude', 'job', 700, () => {
    const fj = HS.fakeJob;
    if (fj) {
      fj.pct = Math.min(100, fj.pct + (fj.deep ? 3 : 9));
      fj.message = fj.pct < 30 ? {pt: 'Lendo eventos do Windows…', en: 'Reading Windows events…'} : fj.pct < 60 ? {pt: 'Conferindo discos e bateria…', en: 'Checking disks and battery…'} : {pt: 'Comparando com as sessões gravadas…', en: 'Comparing with recorded sessions…'};
      if (fj.pct >= 100) { HS.fakeJob = null; HS.last = fakeLast(); HS.last.when = new Date().toISOString(); HS.last.seconds = fj.deep ? 118 : 21; toast(t('hs_done')); renderPage(); return; }
      const el = $('[data-job="' + fj.id + '"]');
      if (el) { el.querySelector('[data-jpct]').textContent = fmtN(fj.pct, 0) + '%'; el.querySelector('[data-jbar]').style.width = fj.pct + '%'; el.querySelector('[data-jmsg]').textContent = tx(fj.message); }
      return;
    }
    const j = jobOfKind(/health/);
    if (HS.hadJob && !j) { HS.hadJob = false; return hsLoad(); }
    HS.hadJob = !!j;
  });

  // ---------- markup ----------
  // a dashed 270° arc for 'no reading yet' (a short dash pattern that stops at the arc's end)
  function dashes(L) { const n = Math.floor(L / 8), out = []; for (let i = 0; i < n; i++) out.push(i === n - 1 ? '3 999' : '3 5'); return out.join(' '); }
  function dial(score, cls) {
    const R = 58, L = 2 * Math.PI * R * .75, v = clamp(+score || 0, 0, 100);
    let ticks = '';
    for (let i = 0; i <= 20; i++) { const a = (135 + 270 * i / 20) * Math.PI / 180, r1 = i % 5 ? 66 : 64, r2 = 70; ticks += '<line x1="' + (80 + r1 * Math.cos(a)).toFixed(1) + '" y1="' + (80 + r1 * Math.sin(a)).toFixed(1) + '" x2="' + (80 + r2 * Math.cos(a)).toFixed(1) + '" y2="' + (80 + r2 * Math.sin(a)).toFixed(1) + '"/>'; }
    return '<svg class="hs-dial ' + cls + '" viewBox="0 0 160 160" aria-hidden="true"><g class="tk">' + ticks + '</g>' +
      '<circle class="bg" cx="80" cy="80" r="' + R + '" stroke-dasharray="' + (cls === 'unk' ? dashes(L) : L.toFixed(1) + ' 999') + '" transform="rotate(135 80 80)"/>' +
      '<circle class="fg" cx="80" cy="80" r="' + R + '" stroke-dasharray="' + (L * v / 100).toFixed(1) + ' 999" transform="rotate(135 80 80)" style="--len:' + (L * v / 100).toFixed(1) + '"/></svg>';
  }
  function band(score) { return score >= 85 ? 'ok' : score >= 65 ? 'warn' : 'bad'; }
  function heroHtml() {
    const L = obj(HS.last), comps = arr(L.components), j = hsJob();
    const cnt = {ok: 0, warn: 0, bad: 0};
    comps.forEach(c => arr(c.checks).forEach(k => { if (cnt[k.status] != null) cnt[k.status]++; }));
    const has = isNum(L.score), b = has ? band(+L.score) : 'unk';
    let h = '<section class="panel instr hs-hero' + (j ? ' is-live' : '') + '"><div class="hs-score">' + dial(has ? L.score : 0, b) + '<div class="hs-sv"><b class="num" ' + (has ? 'data-count="' + Math.round(L.score) + '" data-count-key="hs.score.' + esc(L.when || '') + '"' : '') + '>' + (has ? fmtN(L.score, 0) : '') + '</b><span class="faint small">' + esc(has ? t('hs_of') : t('hs_nodata')) + '</span></div></div>' +
      '<div class="hs-hb"><span class="silk">' + esc(t('hs_score')) + '</span><h2 class="' + (b === 'ok' ? '' : b === 'warn' ? 'c-caution' : b === 'bad' ? 'c-loss' : 'faint') + '">' + esc(has ? t('hs_band_' + b) : t('hs_never')) + '</h2>' +
      (has ? '<p class="small muted">' + esc(t('hs_counts', cnt.ok, cnt.warn, cnt.bad)) + '</p><p class="small faint">' + esc(t('hs_when', rel(L.when) || fmtDate(L.when), VD3.dur(L.seconds))) + '</p>' : '<p class="small muted">' + esc(t('hs_empty')) + '</p>') + '</div>';
    h += '<div class="hs-run">' + (j ? jobInline(j) : '<button class="hs-btn primary" data-act="hsRun" data-deep="0">' + ic('search') + '<span><b>' + esc(t('hs_quick')) + '</b><span class="small">' + esc(t('hs_quick_d')) + '</span></span></button>' +
      '<button class="hs-btn" data-act="hsRun" data-deep="1">' + ic('pulse') + '<span><b>' + esc(t('hs_deep')) + '</b><span class="small">' + esc(t('hs_deep_d')) + '</span></span></button>') + '</div></section>';
    return h;
  }
  function stTag(s) { const k = VD3.stat(s); return '<span class="hs-st ' + k + '"><span class="led ' + k + '"></span>' + esc(t('hs_st_' + k)) + '</span>'; }
  function compCard(c) {
    const k = VD3.stat(c.status), ch = arr(c.checks), sel = HS.sel === c.id;
    const seg = ['bad', 'warn', 'ok', 'unknown'].map(s => { const n = ch.filter(x => VD3.stat(x.status) === VD3.stat(s)).length; return n ? '<i class="' + VD3.stat(s) + '" style="flex:' + n + '"></i>' : ''; }).join('');
    return '<button class="hs-comp ' + k + (sel ? ' sel' : '') + '" data-act="hsSel" data-id="' + esc(c.id) + '" aria-expanded="' + sel + '" aria-controls="hs-detail"><span class="hs-ci">' + ic(COMP_ICON[c.id] || 'info') + '</span>' +
      '<span class="hs-cn"><b>' + esc(tx(c.name)) + '</b>' + stTag(c.status) + '</span><span class="hs-cs small muted">' + esc(tx(c.summary)) + '</span>' +
      '<span class="hs-cf"><span class="hs-seg">' + seg + '</span><span class="small faint">' + esc(t('hs_checks', ch.length)) + '</span></span></button>';
  }
  function detailHtml(c) {
    const order = {bad: 0, warn: 1, unk: 2, ok: 3};
    const ch = arr(c.checks).slice().sort((a, b) => order[VD3.stat(a.status)] - order[VD3.stat(b.status)]);
    let h = '<section class="panel hs-detail" id="hs-detail"><div class="ptitle">' + ic(COMP_ICON[c.id] || 'info') + esc(tx(c.name)) + ' ' + stTag(c.status) + '<span class="sp">' + btn(t('hs_close'), 'hsSel', 'sm ghost', 'data-id="' + esc(c.id) + '"', 'x') + '</span></div><ul class="hs-checks">';
    ch.forEach(k => {
      const key = c.id + ':' + k.id, open = HS.open[key] != null ? HS.open[key] : VD3.stat(k.status) !== 'ok';
      h += '<li class="hs-ck ' + VD3.stat(k.status) + (open ? ' open' : '') + '"><button class="hs-ckh" data-act="hsCk" data-k="' + esc(key) + '" aria-expanded="' + open + '"><span class="led ' + VD3.stat(k.status) + '"></span><b>' + esc(tx(k.name)) + '</b>' +
        '<span class="hs-ckv"><span class="num">' + esc(k.value == null ? '—' : tx(k.value)) + '</span>' + (k.expected != null ? '<span class="faint small"> / ' + esc(tx(k.expected)) + '</span>' : '') + '</span>' + ic('chevd', 'hs-chev') + '</button>';
      if (open) {
        h += '<div class="hs-ckb"><dl class="hs-kv"><dt>' + esc(t('hs_value')) + '</dt><dd class="num">' + esc(k.value == null ? '—' : tx(k.value)) + '</dd><dt>' + esc(t('hs_expected')) + '</dt><dd class="num">' + esc(k.expected == null ? '—' : tx(k.expected)) + '</dd>' + (k.source ? '<dt>' + esc(t('hs_source')) + '</dt><dd><span class="tag">' + esc(k.source) + '</span></dd>' : '') + '</dl>' +
          (k.evidence ? '<div class="lbl" style="margin:10px 0 4px">' + esc(t('hs_evidence')) + '</div><pre class="hs-ev mono">' + esc(tx(k.evidence)) + '</pre>' : '') +
          (k.fix ? '<div class="hs-fix"><span class="silk">' + esc(t('hs_fix')) + '</span><p>' + esc(tx(k.fix)) + '</p></div>' : '') + '</div>';
      }
      h += '</li>';
    });
    return h + '</ul></section>';
  }

  // before the first scan: what will be checked, so the page explains itself instead of sitting empty
  const WILL = ['cpu', 'gpu', 'ram', 'disk', 'battery', 'drivers', 'system', 'display', 'thermal'];
  function willHtml() {
    return '<div class="hs-wh"><span class="silk">' + esc(t('hs_will')) + '</span><span class="small faint">' + esc(t('hs_will_n', WILL.length)) + '</span></div><ul class="hs-grid hs-will">' +
      WILL.map(id => '<li class="hs-comp pend"><span class="hs-ci">' + ic(COMP_ICON[id] || 'info') + '</span><span class="hs-cn"><b>' + esc(t('hsw_' + id)) + '</b><span class="hs-st unk"><span class="led"></span>' + esc(t('hs_pending')) + '</span></span><span class="hs-cs small muted">' + esc(t('hsw_' + id + '_d')) + '</span></li>').join('') + '</ul>';
  }
  PAGES.saude = function () {
    if (HS.last == null) { hsLoad(); return '<div class="page v3">' + pageHead(t('hs_title'), '') + '<section class="panel">' + skel(6) + '</section></div>'; }
    const comps = arr(HS.last.components);
    const sel = comps.filter(c => c.id === HS.sel)[0];
    let h = '<div class="page v3 v3-hs">' + pageHead(t('hs_title'), VD3.sampleTag('health')) + '<p class="v3-lede">' + esc(t('hs_sub')) + '</p>' + heroHtml();
    if (!comps.length && !isNum(HS.last.score)) h += willHtml();
    if (comps.length) {
      // the detail opens right under the row of the selected card, so the eye stays in place
      const cols = 3;
      h += '<div class="hs-grid">';
      comps.forEach((c, i) => {
        h += compCard(c);
        const rowEnd = (i % cols === cols - 1) || i === comps.length - 1;
        if (rowEnd && sel) { const r0 = i - (i % cols); if (comps.slice(r0, i + 1).indexOf(sel) >= 0) h += detailHtml(sel); }
      });
      h += '</div>';
    }
    return h + '</div>';
  };

  Object.assign(ACT, {
    hsRun: async el => {
      const deep = el.dataset.deep === '1';
      const r = await VD3.post('/api/healthscan/run', {deep: deep}, 'health', () => { HS.fakeJob = {id: 'demo-health', kind: 'healthscan', status: 'running', pct: 0, deep: deep, title: {pt: deep ? 'Varredura completa' : 'Varredura rápida', en: deep ? 'Deep scan' : 'Quick scan'}, message: {pt: 'Começando…', en: 'Starting…'}}; return {ok: true}; });
      if (!r) return;
      const j = r.job || (r.id && r.status ? r : null);
      if (j) { onJob(j); HS.hadJob = true; }
      toast(t('hs_sent')); renderPage();
    },
    hsSel: el => { HS.sel = HS.sel === el.dataset.id ? null : el.dataset.id; renderPage(); if (HS.sel) { const d = $('#hs-detail'); if (d && d.getBoundingClientRect().bottom > window.innerHeight) d.scrollIntoView({block: 'nearest'}); } },
    hsCk: el => { const k = el.dataset.k, li = el.closest('.hs-ck'); HS.open[k] = !(li && li.classList.contains('open')); renderPage(); }
  });
  const prevCancel = ACT.cancelJob;
  ACT.cancelJob = el => { if (HS.fakeJob && el.dataset.id === HS.fakeJob.id) { HS.fakeJob = null; renderPage(); return; } return prevCancel(el); };

  // (boot() now runs from app_tail.html after every page file has registered, so no fix-up is needed.)
})();
