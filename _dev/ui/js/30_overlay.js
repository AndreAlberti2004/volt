/* ======================================================================================
   VOLT 4 · D3 pages, part 2: Overlay (#/overlay).
   The preview draws the overlay with the SAME layout rules as the GDI renderer (spec from
   /api/overlay/config, DESIGN.md section 6 as fallback) on a 1920x1080 virtual screen.
   ====================================================================================== */
(function () {
  'use strict';
  const VD3 = window.VD3;

  addStr({
    ov_title: P('Overlay no jogo', 'In-game overlay'),
    ov_sub: P('FPS e sensores por cima do jogo, numa janela própria que o anticheat não vê. Nada é injetado.', 'FPS and sensors on top of the game, in a window of its own that anticheat does not see. Nothing is injected.'),
    ov_preview: P('Prévia fiel', 'Faithful preview'), ov_preview_note: P('Mesmo desenho do overlay real, numa tela 1920 × 1080. Arraste o painel.', 'Same drawing as the real overlay, on a 1920 × 1080 screen. Drag the panel.'),
    ov_view_full: P('Tela inteira', 'Full screen'), ov_view_zoom: P('Ampliar', 'Zoom'),
    ov_running: P('Rodando', 'Running'), ov_stopped: P('Parado', 'Stopped'), ov_start: P('Ligar overlay', 'Start overlay'), ov_stop: P('Desligar', 'Stop'),
    ov_cost: P('Custo do overlay', 'Overlay cost'), ov_ram: P('RAM', 'RAM'), ov_cpu: P('CPU', 'CPU'), ov_budget: P('meta: menos de 30 MB e 1% de CPU', 'budget: under 30 MB and 1% CPU'),
    ov_goal: P('meta < 30 MB · < 1% CPU', 'budget < 30 MB · < 1% CPU'), ov_goal_note: P('O consumo real aparece aqui quando o overlay liga.', 'Real usage shows here once the overlay is on.'),
    ov_since: P('desde {0}', 'since {0}'), ov_src_fps: P('Fonte do FPS', 'FPS source'), ov_src_cpu: P('Temp. da CPU', 'CPU temp'), ov_src_gpu: P('Sensores da GPU', 'GPU sensors'),
    ov_src_none: P('nenhuma', 'none'), ov_target: P('Jogo detectado', 'Detected game'), ov_target_none: P('nenhum jogo aberto', 'no game open'),
    ov_items: P('Itens', 'Items'), ov_items_hint: P('Arraste ou use Alt + ↑/↓ para reordenar.', 'Drag or use Alt + ↑/↓ to reorder.'),
    ov_label: P('Rótulo', 'Label'), ov_up: P('Subir', 'Move up'), ov_down: P('Descer', 'Move down'),
    ov_pos: P('Posição', 'Position'), ov_pos_tl: P('Superior esquerdo', 'Top left'), ov_pos_tr: P('Superior direito', 'Top right'), ov_pos_bl: P('Inferior esquerdo', 'Bottom left'), ov_pos_br: P('Inferior direito', 'Bottom right'),
    ov_pos_custom: P('Livre: {0}, {1}', 'Custom: {0}, {1}'),
    ov_look: P('Aparência', 'Look'), ov_scale: P('Tamanho', 'Size'), ov_opacity: P('Opacidade', 'Opacity'), ov_bg: P('Fundo', 'Background'),
    ov_theme: P('Tema', 'Theme'), ov_th_volt: P('VOLT', 'VOLT'), ov_th_mono: P('Mono', 'Mono'), ov_th_minimal: P('Mínimo', 'Minimal'),
    ov_accent: P('Cor de destaque', 'Accent colour'), ov_font: P('Fonte', 'Font'), ov_font_mono: P('Mono', 'Mono'), ov_font_sans: P('Bahnschrift', 'Bahnschrift'),
    ov_layout: P('Disposição', 'Layout'), ov_lay_vertical: P('Vertical', 'Vertical'), ov_lay_horizontal: P('Linha', 'Row'), ov_lay_compact: P('Compacto', 'Compact'),
    ov_graph: P('Gráfico', 'Graph'), ov_graph_on: P('Mostrar gráfico', 'Show graph'), ov_graph_ft: P('Frametime', 'Frametime'), ov_graph_fps: P('FPS', 'FPS'),
    ov_graph_sec: P('Janela', 'Window'), ov_graph_h: P('Altura', 'Height'),
    ov_behave: P('Comportamento', 'Behaviour'), ov_hotkey: P('Atalho para mostrar/esconder', 'Show/hide hotkey'), ov_hotkey_ph: P('Pressione a combinação', 'Press the combination'),
    ov_rate: P('Atualizar a cada', 'Update every'), ov_record: P('Gravar sessão enquanto o overlay roda', 'Record a session while the overlay runs'),
    ov_record_hint: P('Vira um relatório em Sessões: temperaturas, picos e FPS do jogo inteiro.', 'Becomes a report in Sessions: temperatures, peaks and FPS for the whole game.'),
    ov_bg_minimal: P('O tema Mínimo não tem fundo.', 'The Minimal theme has no background.'),
    ov_notes: P('Bom saber', 'Good to know'),
    ov_n1: P('Aparece em janela sem borda e em janela. Em tela cheia exclusiva o Windows esconde qualquer janela por cima: use "Sem borda" no jogo.', 'Shows in borderless and windowed modes. In exclusive fullscreen Windows hides any window on top: use "Borderless" in the game.'),
    ov_n2: P('A temperatura da CPU vem da memória compartilhada do HWiNFO64. Deixe o HWiNFO aberto com "Shared Memory Support" ligado.', 'CPU temperature comes from HWiNFO64 shared memory. Keep HWiNFO open with "Shared Memory Support" on.'),
    ov_n3: P('O FPS vem do PresentMon (eventos do Windows), sem tocar no jogo.', 'FPS comes from PresentMon (Windows events), without touching the game.'),
    ov_started: P('Overlay ligado. Atalho: {0}', 'Overlay on. Hotkey: {0}'), ov_stopped_t: P('Overlay desligado.', 'Overlay off.'),
    ov_reset: P('Restaurar padrão', 'Restore defaults'),
    ovi_fps: P('FPS', 'FPS'), ovi_fps_1low: P('1% low', '1% low'), ovi_frametime: P('Frametime', 'Frametime'), ovi_gpu_util: P('Uso da GPU', 'GPU load'),
    ovi_gpu_temp: P('Temperatura da GPU', 'GPU temperature'), ovi_gpu_clock: P('Clock da GPU', 'GPU clock'), ovi_gpu_mem_clock: P('Clock da VRAM', 'VRAM clock'),
    ovi_gpu_power: P('Consumo da GPU', 'GPU power'), ovi_vram: P('VRAM usada', 'VRAM used'), ovi_cpu_util: P('Uso da CPU', 'CPU load'), ovi_cpu_temp: P('Temperatura da CPU', 'CPU temperature'),
    ovi_cpu_clock: P('Clock da CPU', 'CPU clock'), ovi_ram: P('RAM usada', 'RAM used'), ovi_latency: P('Latência do PC', 'PC latency'), ovi_time: P('Hora', 'Clock'), ovi_battery: P('Bateria', 'Battery')
  });

  // ---------- spec: the backend's OVERLAY_LAYOUT_SPEC (same object the GDI runtime draws with). This copy is only the
  // fallback for when /api/overlay/config does not answer; the live spec always replaces it. ----------
  const DEF_SPEC = {version: 1,
    font: {mono: {css: "Consolas, 'Cascadia Mono', 'DejaVu Sans Mono', monospace"}, sans: {css: "'Segoe UI', 'Segoe UI Variable', Arial, sans-serif"}},
    char_em: {mono: .55, sans: .56},
    text: {value: {px: 15, weight: 700}, label: {px: 10, weight: 600, tracking: 1}, unit: {px: 10, weight: 400}, hero: {px: 30, weight: 700},
      hero_unit: {px: 10, weight: 600, tracking: 2}, mini_label: {px: 9, weight: 600, tracking: 1}, mini_value: {px: 13, weight: 700}},
    pad: 10, row_h: 20, gap: 4, col_gap: 14, radius: 8, margin: 16,
    layouts: {vertical: {label_w: 58, value_w: 52, unit_w: 30},
      compact: {label_w: 44, value_w: 42, unit_w: 26, hero_value_w: 92, hero_value_h: 34, hero_h: 48, hero_gap: 6, side_top: 4, side_label_w: 44, side_unit_w: 22, side_row_h: 20},
      horizontal: {cell_gap: 14, label_gap: 5, unit_gap: 2, graph_w: 120}},
    graph: {gap_top: 6, fill_alpha: .22, grid_alpha: .10, line_px: 1},
    themes: {volt: {bg: '#0A0B0D', border: '#FFFFFF', border_alpha: .10, label: '#86847C', value: '#ECEAE3', unit: '#6B6963', warn: '#FF8F3A', bad: '#FF5466', grid: '#FFFFFF', shadow: '#000000', accent: '#FFD91A', accent_on: true, panel: true, shadow_on: false},
      mono: {bg: '#000000', border: '#FFFFFF', border_alpha: .14, label: '#9A9A9A', value: '#FFFFFF', unit: '#7A7A7A', warn: '#FFD166', bad: '#FF6B6B', grid: '#FFFFFF', shadow: '#000000', graph: '#FFFFFF', accent: '#FFFFFF', accent_on: false, panel: true, shadow_on: false},
      minimal: {bg: '#000000', border: '#000000', border_alpha: 0, label: '#D5DAE3', value: '#FFFFFF', unit: '#D5DAE3', warn: '#FF8F3A', bad: '#FF5466', grid: '#FFFFFF', shadow: '#000000', accent: '#FFD91A', accent_on: true, panel: false, shadow_on: true}},
    items: {fps: {label: {en: 'FPS', pt: 'FPS'}, unit: 'FPS', fmt: 'int', role: 'accent', chars: 3}, fps_1low: {label: {en: '1% LOW', pt: '1% LOW'}, unit: '', fmt: 'int', chars: 3},
      frametime: {label: {en: 'FRAME', pt: 'FRAME'}, unit: 'ms', fmt: '1f', chars: 4}, gpu_util: {label: {en: 'GPU', pt: 'GPU'}, unit: '%', fmt: 'int', chars: 3},
      gpu_temp: {label: {en: 'GPU', pt: 'GPU'}, unit: '°C', fmt: 'int', warn: 83, bad: 87, chars: 3}, gpu_clock: {label: {en: 'GPU CLK', pt: 'GPU CLK'}, unit: 'MHz', fmt: 'int', chars: 4},
      gpu_mem_clock: {label: {en: 'MEM CLK', pt: 'MEM CLK'}, unit: 'MHz', fmt: 'int', chars: 4}, gpu_power: {label: {en: 'GPU PWR', pt: 'GPU PWR'}, unit: 'W', fmt: 'int', chars: 3},
      vram: {label: {en: 'VRAM', pt: 'VRAM'}, unit: 'GB', fmt: '1f', warn: 7.4, bad: 7.8, chars: 4}, cpu_util: {label: {en: 'CPU', pt: 'CPU'}, unit: '%', fmt: 'int', chars: 3},
      cpu_temp: {label: {en: 'CPU', pt: 'CPU'}, unit: '°C', fmt: 'int', warn: 90, bad: 95, chars: 3}, cpu_clock: {label: {en: 'CPU CLK', pt: 'CPU CLK'}, unit: 'MHz', fmt: 'int', chars: 4},
      ram: {label: {en: 'RAM', pt: 'RAM'}, unit: 'GB', fmt: '1f', warn: 34, bad: 37.5, chars: 4}, latency: {label: {en: 'LATENCY', pt: 'LATÊNCIA'}, unit: 'ms', fmt: '1f', warn: 25, bad: 40, chars: 4},
      time: {label: {en: 'TIME', pt: 'HORA'}, unit: '', fmt: 'text', chars: 5}, battery: {label: {en: 'BAT', pt: 'BAT'}, unit: '%', fmt: 'int', dir: 'down', warn: 25, bad: 12, chars: 3}}};
  const DEF_ORDER = ['fps', 'fps_1low', 'frametime', 'gpu_temp', 'gpu_util', 'cpu_temp', 'cpu_util', 'vram', 'ram', 'gpu_clock', 'gpu_power', 'cpu_clock', 'gpu_mem_clock', 'latency', 'time', 'battery'];
  const DEF_ON = {fps: 1, fps_1low: 1, frametime: 1, gpu_temp: 1, gpu_util: 1, cpu_temp: 1, cpu_util: 1, vram: 1};
  const SCREEN = {w: 1920, h: 1080};
  let DEFAULTS = null;
  function defCfg() {
    if (DEFAULTS) return JSON.parse(JSON.stringify(DEFAULTS));
    return {enabled: false, position: 'tl', x: 24, y: 24, scale: 1, opacity: 1, bg_opacity: .62, theme: 'volt', accent: '#FFD91A', font: 'mono', layout: 'compact',
      items: DEF_ORDER.map(id => ({id: id, on: !!DEF_ON[id], label: true})), graph: {on: true, metric: 'frametime', seconds: 10, height: 34}, hotkey: 'Ctrl+Shift+F10', update_ms: 500, record_session: true};
  }
  const itemSpec = id => obj(obj(OV.spec.items)[id]);
  const shortLabel = id => { const l = itemSpec(id).label; return l ? (l[S.lang] || l.en || '') : ''; };

  const OV = VD3.ov = {hist: [], zoom: false, cfg: null, spec: DEF_SPEC, st: null, sample: null, ft: [], fpsH: [], saveT: null, saving: false, savedAt: 0, drag: null, box: null, dragItem: null};

  // ---------- sample data (used only while /api/overlay/* is missing) ----------
  const FK = {cfg: null, running: false, since: null, t0: Date.now()};
  function fakeSample() {
    const tt = (Date.now() - FK.t0) / 1000;
    const fps = 280 + 22 * Math.sin(tt / 2.3) + 9 * Math.sin(tt * 1.7) + (Math.random() - .5) * 10;
    const spike = Math.random() < .04;
    return {ts: Date.now() / 1000, fps: Math.round(fps), fps_1low: Math.round(fps * .72), frametime: +(spike ? 9.8 + Math.random() * 4 : 1000 / fps).toFixed(2),
      gpu_util: Math.round(91 + 6 * Math.sin(tt / 4)), gpu_temp: +(72 + 3 * Math.sin(tt / 11)).toFixed(0), gpu_clock: Math.round(2475 + 40 * Math.sin(tt / 3)), gpu_mem_clock: 8001,
      gpu_power: +(94 + 6 * Math.sin(tt / 2)).toFixed(0), vram: +(5.6 + .2 * Math.sin(tt / 20)).toFixed(1), cpu_util: Math.round(46 + 9 * Math.sin(tt / 5)), cpu_temp: +(83 + 4 * Math.sin(tt / 7)).toFixed(0),
      cpu_clock: +(4.32 + .2 * Math.sin(tt / 3)).toFixed(2), ram: +(14.2 + .1 * Math.sin(tt / 30)).toFixed(1), latency: +(9.4 + 1.6 * Math.sin(tt / 2)).toFixed(1), battery: null, game: 'deadlock.exe'};
  }
  function fakeStatus() {
    return {running: FK.running, pid: FK.running ? 18244 : null, since: FK.since, rss_mb: FK.running ? +(17.8 + Math.random() * .6).toFixed(1) : null, cpu_pct: FK.running ? +(.32 + Math.random() * .2).toFixed(2) : null,
      fps_source: 'presentmon', target_process: 'deadlock.exe', sensors: {gpu: 'nvml', cpu_temp: 'hwinfo'}, notes: []};
  }

  async function ovLoad() {
    const d = await VD3.get('/api/overlay/config', 'overlay', () => ({config: FK.cfg || defCfg(), spec: DEF_SPEC}));
    if (!d) return;
    if (d.spec && d.spec.layouts && d.spec.items) OV.spec = d.spec;
    if (d.defaults && d.defaults.items) DEFAULTS = d.defaults;
    const cfg = d.config || (d.items && d.position ? d : null);
    OV.cfg = normCfg(cfg || defCfg());
    await ovStatus();
    VD3.rerender('overlay');
  }
  function normCfg(c) {
    const d = defCfg(), o = Object.assign({}, d, c);
    o.graph = Object.assign({}, d.graph, obj(c.graph));
    const seen = {}, known = OV.spec.items;
    o.items = arr(c.items).filter(i => i && known[i.id] && !seen[i.id] && (seen[i.id] = 1)).map(i => ({id: i.id, on: !!i.on, label: i.label !== false}));
    Object.keys(known).forEach(id => { if (!seen[id]) o.items.push({id: id, on: false, label: true}); });
    return o;
  }
  async function ovStatus() { const s = await VD3.get('/api/overlay/status', 'overlay', fakeStatus); if (s) { OV.st = s; patchStatus(); } }
  async function ovSample() {
    const s = await VD3.get('/api/overlay/sample', 'overlay', fakeSample);
    if (!s) return;
    OV.sample = s;
    if (!Array.isArray(s.graph)) {
      OV.hist.push(+(OV.cfg && OV.cfg.graph.metric === 'fps' ? s.fps : s.frametime) || null);
      if (OV.hist.length > 60) OV.hist.splice(0, OV.hist.length - 60);
    }
    draw();
  }
  VD3.loop('overlay', 'sample', 500, ovSample);
  VD3.loop('overlay', 'status', 2000, ovStatus);

  function save() {
    if (OV.saveT) clearTimeout(OV.saveT);
    setSaveTag(t('d3_saving'));
    OV.saveT = setTimeout(async () => {
      OV.saveT = null;
      const body = JSON.parse(JSON.stringify(OV.cfg));
      const r = await VD3.post('/api/overlay/config', body, 'overlay', b => { FK.cfg = b; return {config: b}; });
      if (r) {
        const c = r.config || (r.items && r.position ? r : null);
        // only re-render the controls when the backend clamped something, so a slider being dragged keeps focus
        if (c && !OV.drag && !OV.saveT) { const n = normCfg(c); if (JSON.stringify(n) !== JSON.stringify(OV.cfg)) { OV.cfg = n; syncControls(); } }
        setSaveTag(t('d3_saved'));
      } else setSaveTag('');
    }, 350);
  }
  function setSaveTag(txt) { const el = document.getElementById('ov-save'); if (el) el.textContent = txt; }

  // ---------- JS port of the runtime's layout() / fmt_value() / value_role() / colors() / render().
  // Same integer box math, same fonts, same colors, so the preview is the overlay you will see in game. ----------
  function fmtValue(it, v) {
    if (v == null) return '--';
    if (it.fmt === 'text') return String(v);
    if (!isNum(v)) return '--';
    return it.fmt === '1f' ? (+v).toFixed(1) : String(Math.round(+v));
  }
  function valueRole(it, v) {
    const base = it.role || 'value';
    if (v == null || typeof v === 'string') return base;
    const w = it.warn, b = it.bad;
    if (it.dir === 'down') { if (b != null && v <= b) return 'bad'; if (w != null && v <= w) return 'warn'; }
    else { if (b != null && v >= b) return 'bad'; if (w != null && v >= w) return 'warn'; }
    return base;
  }
  function colorsOf(cfg, spec) {
    const th = spec.themes[cfg.theme] || spec.themes.volt, out = {};
    Object.keys(th).forEach(k => { if (typeof th[k] === 'string') out[k] = th[k]; });
    const acc = cfg.accent || th.accent, accOn = th.accent_on !== false;
    out.accent = accOn ? acc : th.value;
    out.graph = accOn ? out.accent : (th.graph || th.value);
    out.panel = th.panel !== false; out.shadow_on = !!th.shadow_on;
    out.bg_alpha = out.panel ? +cfg.bg_opacity : 0;
    out.border_alpha = out.panel ? +(th.border_alpha || 0) : 0;
    out.opacity = +cfg.opacity;
    return out;
  }
  const pyRound = v => { const f = Math.floor(v), d = v - f; return d > .5 ? f + 1 : d < .5 ? f : (f % 2 === 0 ? f : f + 1); };
  function textPx(spec, style, sc) { return Math.max(6, pyRound(spec.text[style].px * sc)); }
  function estW(spec, cfg, style, n, sc) { const em = spec.char_em[cfg.font || 'mono'] || .6, tr = spec.text[style].tracking || 0; return Math.ceil(n * (textPx(spec, style, sc) * em + tr * sc)); }
  function layoutOf(cfg, spec, lang) {
    const sc = +cfg.scale || 1, Sx = v => pyRound(v * sc), items = spec.items;
    const on = arr(cfg.items).filter(it => it.on && items[it.id]);
    const kind = spec.layouts[cfg.layout] ? cfg.layout : 'compact', L = spec.layouts[kind];
    const pad = Sx(spec.pad), row = Sx(spec.row_h), gap = Sx(spec.gap), boxes = [];
    const labelOf = id => { const l = items[id].label; return l[lang] || l.en; };
    const add = (item, role, style, x, y, w, h, align, text) => { const b = {item: item, role: role, style: style, x: x, y: y, w: w, h: h, align: align}; if (text != null) b.text = text; boxes.push(b); };
    const anyLabel = on.some(it => it.label);
    const g = cfg.graph || {}, gh = g.on ? Sx(g.height || 36) : 0;
    let graph = null, w, y;
    if (kind === 'vertical') {
      const lw = anyLabel ? Sx(L.label_w) : 0, vw = Sx(L.value_w), uw = Sx(L.unit_w), inner = lw + vw + gap + uw;
      y = pad;
      on.forEach(it => { const id = it.id; if (it.label) add(id, 'label', 'label', pad, y, lw, row, 'left', labelOf(id)); add(id, 'value', 'value', pad + lw, y, vw, row, 'right'); if (items[id].unit) add(id, 'unit', 'unit', pad + lw + vw + gap, y, uw, row, 'left', items[id].unit); y += row; });
      w = pad * 2 + inner;
    } else if (kind === 'horizontal') {
      let x = pad; y = pad; const cg = Sx(L.cell_gap);
      on.forEach(it => {
        const id = it.id, sp = items[id];
        if (it.label) { const lt = labelOf(id), lw = estW(spec, cfg, 'label', lt.length, sc); add(id, 'label', 'label', x, y, lw, row, 'left', lt); x += lw + Sx(L.label_gap); }
        const vw = estW(spec, cfg, 'value', sp.chars || 3, sc); add(id, 'value', 'value', x, y, vw, row, 'right'); x += vw;
        if (sp.unit) { const uw = estW(spec, cfg, 'unit', sp.unit.length, sc); add(id, 'unit', 'unit', x + Sx(L.unit_gap), y, uw, row, 'left', sp.unit); x += Sx(L.unit_gap) + uw; }
        x += cg;
      });
      if (gh) { const gw = Sx(L.graph_w); graph = {x: x, y: y + Sx(2), w: gw, h: row - Sx(4)}; x += gw + cg; }
      w = Math.max(x - cg + pad, pad * 2 + Sx(20));
      return {w: w, h: pad * 2 + row, scale: sc, layout: kind, radius: Sx(spec.radius), boxes: boxes, graph: graph};
    } else {
      const lw = anyLabel ? Sx(L.label_w) : 0, vw = Sx(L.value_w), uw = Sx(L.unit_w), cw = lw + vw + gap + uw, cg = Sx(spec.col_gap), inner = cw * 2 + cg;
      y = pad;
      const ids = on.map(it => it.id);
      let rest = on;
      if (ids.indexOf('fps') >= 0) {
        const hvw = Sx(L.hero_value_w), hvh = Sx(L.hero_value_h), heroH = Sx(L.hero_h);
        add('fps', 'value', 'hero', pad, y, hvw, hvh, 'left');
        add('fps', 'unit', 'hero_unit', pad, y + hvh, hvw, heroH - hvh, 'left', items.fps.unit || 'FPS');
        const sx = pad + hvw + gap, sw = pad + inner - sx, slw = Sx(L.side_label_w), suw = Sx(L.side_unit_w), srh = Sx(L.side_row_h);
        let sy = y + Sx(L.side_top);
        ['fps_1low', 'frametime', 'latency'].forEach(sid => {
          if (ids.indexOf(sid) < 0 || sy + srh > y + heroH + 1) return;
          add(sid, 'label', 'mini_label', sx, sy, slw, srh, 'left', labelOf(sid));
          add(sid, 'value', 'mini_value', sx + slw, sy, sw - slw - suw - gap, srh, 'right');
          if (items[sid].unit) add(sid, 'unit', 'unit', sx + sw - suw, sy, suw, srh, 'left', items[sid].unit);
          sy += srh;
        });
        const used = {}; boxes.forEach(b => { used[b.item] = 1; });
        rest = on.filter(it => !used[it.id]);
        y += heroH + Sx(L.hero_gap);
      }
      rest.forEach((it, i) => {
        const id = it.id, cx = pad + (i % 2) * (cw + cg), cy = y + Math.floor(i / 2) * row;
        if (it.label) add(id, 'label', 'label', cx, cy, lw, row, 'left', labelOf(id));
        add(id, 'value', 'value', cx + lw, cy, vw, row, 'right');
        if (items[id].unit) add(id, 'unit', 'unit', cx + lw + vw + gap, cy, uw, row, 'left', items[id].unit);
      });
      y += Math.floor((rest.length + 1) / 2) * row;
      w = pad * 2 + inner;
    }
    if (gh) { const gy = y + Sx(spec.graph.gap_top); graph = {x: pad, y: gy, w: w - 2 * pad, h: gh}; y = gy + gh; }
    return {w: w, h: Math.max(y + pad, pad * 2 + Sx(10)), scale: sc, layout: kind, radius: Sx(spec.radius), boxes: boxes, graph: graph};
  }
  function placeOf(cfg, spec, lay) {
    const m = +spec.margin || 16, p = cfg.position || 'tl';
    if (p === 'custom') return {x: Math.min(Math.max(0, +cfg.x || 0), Math.max(0, SCREEN.w - lay.w)), y: Math.min(Math.max(0, +cfg.y || 0), Math.max(0, SCREEN.h - lay.h))};
    return {x: p === 'tr' || p === 'br' ? SCREEN.w - lay.w - m : m, y: p === 'bl' || p === 'br' ? SCREEN.h - lay.h - m : m};
  }
  // texts(): one entry per box, value text and color role from the sample (backend sends text/role already decorated)
  function textsOf(lay, col, s) {
    const items = OV.spec.items, txt = obj(s.text), role = obj(s.role);
    return lay.boxes.map(b => {
      const it = items[b.item];
      if (b.role === 'label') return [b, b.text, col.label];
      if (b.role === 'unit') return [b, b.text, b.style === 'hero_unit' ? col.label : col.unit || col.label];
      const v = s[b.item], tv = txt[b.item] != null ? txt[b.item] : fmtValue(it, b.item === 'time' && v == null ? p2(new Date().getHours()) + ':' + p2(new Date().getMinutes()) : v);
      const r = role[b.item] || valueRole(it, isNum(v) ? +v : v);
      return [b, tv, r === 'accent' ? col.accent : r === 'warn' ? col.warn : r === 'bad' ? col.bad : col.value];
    });
  }
  // render(): screen px -> canvas px through k; panel, graph, texts in the runtime's order.
  function paintOverlay(ctx, cfg, spec, s, k, ox, oy) {
    const lay = layoutOf(cfg, spec, S.lang), col = colorsOf(cfg, spec), pos = placeOf(cfg, spec, lay);
    const face = obj(spec.font[cfg.font] || spec.font.mono).css || 'monospace';
    ctx.save();
    ctx.translate((pos.x - ox) * k, (pos.y - oy) * k); ctx.scale(k, k);
    ctx.globalAlpha = clamp(col.opacity || 1, .2, 1);
    if (col.panel && (col.bg_alpha > 0 || col.border_alpha > 0)) {
      rr(ctx, .5, .5, lay.w - 1, lay.h - 1, lay.radius);
      ctx.fillStyle = VD3.alpha(col.bg, col.bg_alpha); ctx.fill();
      if (col.border_alpha > 0) { ctx.strokeStyle = VD3.alpha(col.border, col.border_alpha); ctx.lineWidth = 1; ctx.stroke(); }
    }
    const g = lay.graph, pts = Array.isArray(s.graph) ? s.graph : OV.hist;
    if (g) {
      ctx.strokeStyle = VD3.alpha(col.grid || '#FFFFFF', (spec.graph && spec.graph.grid_alpha) || .1); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(g.x, g.y + Math.floor(g.h / 2) + .5); ctx.lineTo(g.x + g.w, g.y + Math.floor(g.h / 2) + .5); ctx.stroke();
      const vals = pts.filter(v => v != null && isNum(v));
      if (vals.length >= 2) {
        const vmax = Math.max.apply(null, vals) * 1.15, n = pts.length, line = [];
        pts.forEach((v, i) => { if (v == null || !isNum(v)) return; line.push([g.x + Math.round(i * (g.w - 1) / Math.max(1, n - 1)), g.y + g.h - 1 - Math.round(Math.min(1, v / vmax) * (g.h - 2))]); });
        ctx.beginPath(); line.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
        ctx.lineTo(line[line.length - 1][0], g.y + g.h); ctx.lineTo(line[0][0], g.y + g.h); ctx.closePath();
        ctx.fillStyle = VD3.alpha(col.graph, (spec.graph && spec.graph.fill_alpha) || .22); ctx.fill();
        ctx.beginPath(); line.forEach((p, i) => (i ? ctx.lineTo(p[0] + .5, p[1] + .5) : ctx.moveTo(p[0] + .5, p[1] + .5)));
        ctx.strokeStyle = col.graph; ctx.lineWidth = Math.max(1, Math.round(lay.scale)); ctx.lineJoin = 'round'; ctx.stroke();
      }
    }
    ctx.textBaseline = 'middle';
    textsOf(lay, col, s).forEach(e => {
      const b = e[0], st = spec.text[b.style];
      ctx.font = (st.weight || 400) + ' ' + textPx(spec, b.style, lay.scale) + 'px ' + face;
      if ('letterSpacing' in ctx) ctx.letterSpacing = Math.round((st.tracking || 0) * lay.scale) + 'px';
      ctx.textAlign = b.align === 'right' ? 'right' : b.align === 'center' ? 'center' : 'left';
      const tx0 = b.align === 'right' ? b.x + b.w : b.align === 'center' ? b.x + b.w / 2 : b.x, ty = b.y + b.h / 2 + .5;
      ctx.save(); ctx.beginPath(); ctx.rect(b.x - 1, b.y - 1, b.w + 3, b.h + 3); ctx.clip();
      if (col.shadow_on) { ctx.fillStyle = col.shadow || '#000'; ctx.fillText(e[1], tx0 + 1, ty + 1); }
      ctx.fillStyle = e[2]; ctx.fillText(e[1], tx0, ty);
      ctx.restore();
    });
    if ('letterSpacing' in ctx) ctx.letterSpacing = '0px';
    ctx.restore();
    return {x: (pos.x - ox) * k, y: (pos.y - oy) * k, w: lay.w * k, h: lay.h * k, sx: pos.x, sy: pos.y, sw: lay.w, sh: lay.h};
  }
  function rr(ctx, x, y, w, h, r) { ctx.beginPath(); if (ctx.roundRect) ctx.roundRect(x, y, w, h, Math.min(r, h / 2, w / 2)); else ctx.rect(x, y, w, h); }

  // ---------- procedural game frame (drawn once into an offscreen 1920x1080 canvas, then only blitted) ----------
  // A believable third/first-person shooter frame at dusk: sky, sun, layered ridges with atmospheric haze, a skyline,
  // a road to the vanishing point, two opponents, cover in the foreground, a view-model and a sparse HUD. No images.
  let SCENE = null;
  function rnd(seed) { let s = seed >>> 0; return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
  function scene() {
    const w = SCREEN.w, h = SCREEN.h, hz = h * .6;
    if (SCENE) return SCENE.c;
    const c = document.createElement('canvas'); c.width = w; c.height = h;
    const x = c.getContext('2d'), R = rnd(7);
    const lin = (y0, y1, stops) => { const g = x.createLinearGradient(0, y0, 0, y1); stops.forEach(s => g.addColorStop(s[0], s[1])); return g; };
    const poly = (pts, fill) => { x.beginPath(); pts.forEach((p, i) => (i ? x.lineTo(p[0], p[1]) : x.moveTo(p[0], p[1]))); x.closePath(); x.fillStyle = fill; x.fill(); };
    // sky
    x.fillStyle = lin(0, hz, [[0, '#0a1220'], [.45, '#1f2a44'], [.78, '#6b3f45'], [1, '#d98450']]); x.fillRect(0, 0, w, h);
    // high clouds, lit from below
    const rc = rnd(5);
    for (let i = 0; i < 16; i++) {
      const cx = rc() * w, cy = h * (.12 + rc() * .3), cw = w * (.08 + rc() * .18), ch = h * (.008 + rc() * .014);
      x.fillStyle = 'rgba(255,170,120,' + (.05 + rc() * .09).toFixed(3) + ')'; x.beginPath(); x.ellipse(cx, cy, cw, ch, 0, 0, 7); x.fill();
    }
    x.fillStyle = 'rgba(255,255,255,.6)'; for (let i = 0; i < 120; i++) { x.globalAlpha = .15 + R() * .45; x.fillRect(R() * w, R() * h * .3, 1.4, 1.4); } x.globalAlpha = 1;
    // sun + halo
    const sx = w * .62, sy = hz - h * .045;
    let g = x.createRadialGradient(sx, sy, 0, sx, sy, h * .55); g.addColorStop(0, 'rgba(255,214,150,.8)'); g.addColorStop(.1, 'rgba(255,170,90,.38)'); g.addColorStop(1, 'rgba(255,140,70,0)');
    x.fillStyle = g; x.fillRect(0, 0, w, h);
    x.fillStyle = '#ffe6b8'; x.beginPath(); x.arc(sx, sy, h * .03, 0, 7); x.fill();
    // ridges far -> near, each followed by a haze veil so depth reads (atmospheric perspective)
    const ridge = (top, amp, col, seed, steps) => {
      const r = rnd(seed), pts = [[0, h]]; let y = top;
      for (let i = 0; i <= steps; i++) { y = top - amp * (.35 + .65 * Math.abs(Math.sin(i * .55 + r() * 2.2))) * (.55 + r() * .45); pts.push([w * i / steps, y]); }
      pts.push([w, h]); poly(pts, col);
    };
    const haze = (y0, y1, a) => { x.fillStyle = lin(y0, y1, [[0, 'rgba(217,132,80,0)'], [.6, 'rgba(217,132,80,' + a + ')'], [1, 'rgba(217,132,80,' + a * .6 + ')']]); x.fillRect(0, y0, w, y1 - y0); };
    ridge(hz - 10, h * .15, '#4a3346', 3, 48); haze(hz - h * .2, hz + 20, .32);
    ridge(hz + 6, h * .1, '#33243a', 11, 36); haze(hz - h * .12, hz + 30, .22);
    // skyline at the horizon with a few lit windows and aviation lights
    const r2 = rnd(42); let bx = w * .02;
    while (bx < w * .98) {
      const bw = w * (.012 + r2() * .03), bh = h * (.03 + r2() * .13) * (Math.abs(bx - w * .45) < w * .2 ? 1.25 : .8), by = hz + 18 - bh;
      x.fillStyle = '#1d1726'; x.fillRect(bx, by, bw, bh + 4);
      x.fillStyle = 'rgba(255,196,120,.5)';
      for (let wy = by + 4; wy < hz + 12; wy += 5) for (let wx = bx + 2; wx < bx + bw - 2; wx += 4) if (r2() < .12) x.fillRect(wx, wy, 1.6, 1.6);
      if (bh > h * .12) { x.fillStyle = 'rgba(255,70,60,.9)'; x.fillRect(bx + bw / 2 - 1.5, by - 3, 3, 3); }
      bx += bw + w * (.002 + r2() * .01);
    }
    haze(hz - h * .05, hz + h * .06, .35);
    // ground: dusty plain, a road to the vanishing point, ruts and scattered debris
    const vx = w * .5;
    x.fillStyle = lin(hz + 14, h, [[0, '#3a2a2c'], [.25, '#241b1e'], [1, '#0b090b']]); x.fillRect(0, hz + 14, w, h - hz);
    poly([[vx - 8, hz + 14], [vx + 8, hz + 14], [w * .86, h], [w * .14, h]], lin(hz + 14, h, [[0, 'rgba(80,66,64,.9)'], [1, 'rgba(36,30,32,.95)']]));
    x.strokeStyle = 'rgba(255,214,150,.22)'; x.lineWidth = 2; x.setLineDash([26, 30]);
    x.beginPath(); x.moveTo(vx, hz + 16); x.lineTo(vx, h); x.stroke(); x.setLineDash([]);
    const r3 = rnd(77);
    for (let i = 0; i < 160; i++) { const yy = hz + 20 + Math.pow(r3(), 1.6) * (h - hz - 20), sc = (yy - hz) / (h - hz); x.fillStyle = 'rgba(0,0,0,' + (.18 + r3() * .25).toFixed(2) + ')'; x.beginPath(); x.ellipse(r3() * w, yy, 6 + sc * 40 * r3(), 2 + sc * 9 * r3(), 0, 0, 7); x.fill(); }
    // opponents: two silhouettes on the road, rim-lit by the sun, at different depths
    const fig = (fx, fy, s, rim) => {
      x.fillStyle = '#0d0a0d';
      x.beginPath(); x.arc(fx, fy - s * .86, s * .09, 0, 7); x.fill();
      poly([[fx - s * .14, fy - s * .74], [fx + s * .14, fy - s * .74], [fx + s * .12, fy - s * .38], [fx - s * .12, fy - s * .38]], '#0d0a0d');
      poly([[fx - s * .12, fy - s * .4], [fx - s * .02, fy - s * .4], [fx - s * .05, fy], [fx - s * .13, fy]], '#0d0a0d');
      poly([[fx + s * .02, fy - s * .4], [fx + s * .12, fy - s * .4], [fx + s * .14, fy], [fx + s * .06, fy]], '#0d0a0d');
      poly([[fx + s * .1, fy - s * .66], [fx + s * .36, fy - s * .6], [fx + s * .36, fy - s * .56], [fx + s * .1, fy - s * .58]], '#0d0a0d');
      x.strokeStyle = rim; x.lineWidth = Math.max(1, s * .012); x.beginPath(); x.moveTo(fx + s * .14, fy - s * .74); x.lineTo(fx + s * .12, fy - s * .38); x.stroke();
    };
    fig(w * .555, hz + h * .07, h * .085, 'rgba(255,190,120,.7)');
    fig(w * .41, hz + h * .14, h * .15, 'rgba(255,190,120,.55)');
    // foreground cover: concrete barrier left, broken pillar right
    poly([[0, h * .7], [w * .2, h * .74], [w * .26, h * .8], [w * .27, h], [0, h]], lin(h * .7, h, [[0, '#1c1719'], [1, '#070607']]));
    x.strokeStyle = 'rgba(255,190,130,.18)'; x.lineWidth = 2; x.beginPath(); x.moveTo(0, h * .7); x.lineTo(w * .2, h * .74); x.lineTo(w * .26, h * .8); x.stroke();
    poly([[w * .8, h * .32], [w * .84, h * .3], [w * .86, h * .36], [w * .88, h], [w * .78, h]], lin(h * .3, h, [[0, '#18131a'], [1, '#060506']]));
    // view-model: weapon from the bottom right, edge-lit
    poly([[w * .64, h], [w * .7, h * .8], [w * .76, h * .76], [w * .83, h * .78], [w * .8, h * .86], [w * .74, h]], '#0a0809');
    poly([[w * .7, h * .8], [w * .73, h * .74], [w * .745, h * .745], [w * .72, h * .8]], '#141014');
    x.strokeStyle = 'rgba(255,200,140,.35)'; x.lineWidth = 2; x.beginPath(); x.moveTo(w * .7, h * .8); x.lineTo(w * .76, h * .76); x.lineTo(w * .83, h * .78); x.stroke();
    // HUD: crosshair, kill feed, health, abilities, ammo
    const cx = w / 2, cy = h / 2, cl = 9;
    x.strokeStyle = 'rgba(255,255,255,.9)'; x.lineWidth = 2;
    [[-1, 0], [1, 0], [0, -1], [0, 1]].forEach(d => { x.beginPath(); x.moveTo(cx + d[0] * cl * .7, cy + d[1] * cl * .7); x.lineTo(cx + d[0] * cl * 1.9, cy + d[1] * cl * 1.9); x.stroke(); });
    x.fillStyle = 'rgba(255,255,255,.95)'; x.fillRect(cx - 1, cy - 1, 2, 2);
    for (let i = 0; i < 3; i++) { const ky = h * .04 + i * 30, kw = w * (.13 - i * .015); x.fillStyle = 'rgba(8,8,12,.5)'; x.fillRect(w - kw - w * .02, ky, kw, 22); x.fillStyle = i ? 'rgba(255,255,255,.45)' : 'rgba(255,120,110,.8)'; x.fillRect(w - kw - w * .02 + 8, ky + 9, kw * .34, 4); x.fillStyle = 'rgba(255,255,255,.4)'; x.fillRect(w - w * .02 - kw * .42, ky + 9, kw * .34, 4); }
    x.fillStyle = 'rgba(8,8,12,.55)'; x.fillRect(w * .03, h * .915, w * .17, 26);
    x.fillStyle = 'rgba(110,225,150,.9)'; x.fillRect(w * .03 + 3, h * .915 + 3, w * .12, 20);
    const ab = 54; for (let i = 0; i < 4; i++) { const ax = w / 2 - ab * 2.3 + i * ab * 1.15, ay = h * .9; x.fillStyle = 'rgba(8,8,12,.6)'; x.fillRect(ax, ay, ab, ab); x.strokeStyle = i === 1 ? 'rgba(255,214,120,.7)' : 'rgba(255,255,255,.25)'; x.lineWidth = 1.5; x.strokeRect(ax + .75, ay + .75, ab - 1.5, ab - 1.5); }
    x.fillStyle = 'rgba(8,8,12,.55)'; x.fillRect(w * .85, h * .905, w * .12, 54);
    x.fillStyle = 'rgba(255,255,255,.9)'; x.font = '600 38px ' + (VD3.col().display || 'sans-serif'); x.textBaseline = 'middle'; x.textAlign = 'right'; x.fillText('24', w * .915, h * .905 + 28);
    x.fillStyle = 'rgba(255,255,255,.5)'; x.font = '600 22px ' + (VD3.col().display || 'sans-serif'); x.textAlign = 'left'; x.fillText('/ 90', w * .92, h * .905 + 30);
    // vignette
    g = x.createRadialGradient(w / 2, h * .55, h * .35, w / 2, h / 2, h); g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(1, 'rgba(0,0,0,.5)');
    x.fillStyle = g; x.fillRect(0, 0, w, h);
    SCENE = {w: w, h: h, c: c};
    return c;
  }

  function draw() {
    const cv = document.getElementById('ov-cv'); if (!cv || !OV.cfg) return;
    const c = VD3.canvas(cv); if (!c) return;
    const sp = OV.spec, smp = OV.sample || fakeSampleStatic();
    let k = c.w / SCREEN.w, ox = 0, oy = 0;
    if (OV.zoom) {
      // 1:1 — one overlay pixel per screen pixel; the view follows the panel (frozen while dragging)
      const lay = layoutOf(OV.cfg, sp, S.lang), p = placeOf(OV.cfg, sp, lay);
      k = OV.drag && OV.drag.k ? OV.drag.k : Math.max(c.w / SCREEN.w, Math.min(2, c.w / 760, (c.w - 48) / lay.w, (c.h - 48) / lay.h));
      const vw = c.w / k, vh = c.h / k;
      if (OV.drag && OV.drag.o) { ox = OV.drag.o[0]; oy = OV.drag.o[1]; }
      else { ox = clamp(p.x + lay.w / 2 - vw / 2, 0, SCREEN.w - vw); oy = clamp(p.y + lay.h / 2 - vh / 2, 0, SCREEN.h - vh); }
    }
    c.ctx.imageSmoothingQuality = 'high';
    c.ctx.drawImage(scene(), ox, oy, c.w / k, c.h / k, 0, 0, c.w, c.h);
    OV.box = paintOverlay(c.ctx, OV.cfg, sp, smp, k, ox, oy);
    OV.k = k; OV.o = [ox, oy];
    if (OV.drag || OV.hover) { c.ctx.save(); c.ctx.strokeStyle = VD3.col().accent; c.ctx.setLineDash([4, 3]); c.ctx.lineWidth = 1; c.ctx.strokeRect(Math.round(OV.box.x) - 3.5, Math.round(OV.box.y) - 3.5, Math.round(OV.box.w) + 7, Math.round(OV.box.h) + 7); c.ctx.restore(); }
  }
  let STATIC = null;
  function fakeSampleStatic() { return STATIC || (STATIC = fakeSample()); }

  // ---------- preview pointer drag: moves the panel to a custom position (screen px) ----------
  function inBox(e, cv) { const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, b = OV.box; return b && x >= b.x - 4 && x <= b.x + b.w + 4 && y >= b.y - 4 && y <= b.y + b.h + 4 ? {x: x, y: y} : null; }
  document.addEventListener('pointerdown', e => {
    const cv = e.target && e.target.id === 'ov-cv' ? e.target : null; if (!cv) return;
    const p = inBox(e, cv); if (!p) return;
    OV.drag = {dx: p.x - OV.box.x, dy: p.y - OV.box.y, id: e.pointerId, o: OV.o, k: OV.k};
    try { cv.setPointerCapture(e.pointerId); } catch (err) { /* capture unsupported */ }
    cv.classList.add('dragging'); e.preventDefault();
  });
  document.addEventListener('pointermove', e => {
    const cv = document.getElementById('ov-cv'); if (!cv) return;
    if (!OV.drag) { if (e.target === cv) { const h = !!inBox(e, cv); if (h !== !!OV.hover) { OV.hover = h; cv.classList.toggle('grab', h); draw(); } } return; }
    const r = cv.getBoundingClientRect(), k = OV.k || 1, o = OV.drag.o || [0, 0];
    const x = (e.clientX - r.left - OV.drag.dx) / k + o[0], y = (e.clientY - r.top - OV.drag.dy) / k + o[1];
    OV.cfg.position = 'custom';
    OV.cfg.x = Math.round(clamp(x, 0, SCREEN.w - OV.box.sw)); OV.cfg.y = Math.round(clamp(y, 0, SCREEN.h - OV.box.sh));
    draw(); syncPos();
  });
  const endDrag = () => { if (!OV.drag) return; OV.drag = null; const cv = document.getElementById('ov-cv'); if (cv) cv.classList.remove('dragging'); draw(); save(); };
  document.addEventListener('pointerup', endDrag);
  document.addEventListener('pointercancel', endDrag);
  window.addEventListener('resize', () => { if (VD3.onPage('overlay')) draw(); });

  // ---------- controls ----------
  function seg(key, cur, opts, fk) {
    return '<div class="seg v3-seg" role="radiogroup">' + opts.map(o => '<button role="radio" aria-checked="' + (cur === o[0]) + '" class="' + (cur === o[0] ? 'on' : '') + '" data-act="ovSet" data-k="' + key + '" data-v="' + esc(o[0]) + '" data-fk="' + fk + ':' + esc(o[0]) + '">' + o[1] + '</button>').join('') + '</div>';
  }
  function slider(key, val, min, max, step, fmt, dis) {
    return '<div class="ov-sl' + (dis ? ' dis' : '') + '"><input type="range" id="ov-' + key.replace('.', '-') + '" data-v3in="ovRange" data-k="' + key + '" min="' + min + '" max="' + max + '" step="' + step + '" value="' + val + '"' + (dis ? ' disabled' : '') + '><output class="num" data-out="' + key + '">' + esc(fmt(val)) + '</output></div>';
  }
  const PCT = v => Math.round(v * 100) + '%';
  const FMT = {scale: v => fmtN(v, 2) + '×', opacity: PCT, bg_opacity: PCT, 'graph.seconds': v => v + ' s', 'graph.height': v => v + ' px'};
  function itemRows() {
    const c = OV.cfg;
    return c.items.map((it, i) => '<li class="ov-item' + (it.on ? ' on' : '') + '" draggable="true" tabindex="0" data-ovi="' + i + '" data-fk="item:' + it.id + '" aria-label="' + esc(t('ovi_' + it.id)) + '">' +
      '<span class="ov-grip" aria-hidden="true">' + ic('grip') + '</span>' + VD3.toggle(it.on, 'ovItem', 'data-i="' + i + '" data-fk="on:' + it.id + '"', t('ovi_' + it.id)) +
      '<span class="ov-iname">' + esc(t('ovi_' + it.id)) + '<span class="ov-short num">' + esc(shortLabel(it.id)) + '</span></span>' +
      '<button class="ov-lbl' + (it.label ? ' on' : '') + '" data-act="ovLabel" data-i="' + i + '" data-fk="lbl:' + it.id + '" aria-pressed="' + it.label + '" title="' + esc(t('ov_label')) + '">' + esc(t('ov_label')) + '</button>' +
      '<span class="ov-mv"><button class="icbtn" data-act="ovMove" data-i="' + i + '" data-d="-1" data-fk="up:' + it.id + '" aria-label="' + esc(t('ov_up')) + '"' + (i ? '' : ' disabled') + '>' + ic('up') + '</button><button class="icbtn" data-act="ovMove" data-i="' + i + '" data-d="1" data-fk="dn:' + it.id + '" aria-label="' + esc(t('ov_down')) + '"' + (i < c.items.length - 1 ? '' : ' disabled') + '>' + ic('down') + '</button></span></li>').join('');
  }
  function ctlHtml() {
    const c = OV.cfg, minimal = c.theme === 'minimal';
    const POS = [['tl', '↖'], ['tr', '↗'], ['bl', '↙'], ['br', '↘']];
    const ACC = ['#FFD91A', '#38CFE0', '#4FD688', '#F062C8', '#FFFFFF'];
    let h = '<section class="ov-sec"><div class="ov-sh"><span class="silk">' + esc(t('ov_items')) + '</span><span class="small faint">' + esc(t('ov_items_hint')) + '</span></div><ul class="ov-items" id="ov-items">' + itemRows() + '</ul></section>';
    h += '<section class="ov-sec"><div class="ov-sh"><span class="silk">' + esc(t('ov_pos')) + '</span><span class="small faint" id="ov-posl">' + esc(c.position === 'custom' ? t('ov_pos_custom', c.x, c.y) : t('ov_pos_' + c.position)) + '</span></div>' +
      '<div class="ov-pos">' + POS.map(p => '<button class="ov-corner ' + p[0] + (c.position === p[0] ? ' on' : '') + '" data-act="ovSet" data-k="position" data-v="' + p[0] + '" data-fk="pos:' + p[0] + '" aria-label="' + esc(t('ov_pos_' + p[0])) + '" aria-pressed="' + (c.position === p[0]) + '"><i></i></button>').join('') + '<span class="ov-pos-c' + (c.position === 'custom' ? ' on' : '') + '" aria-hidden="true"></span></div></section>';
    h += '<section class="ov-sec"><div class="ov-sh"><span class="silk">' + esc(t('ov_look')) + '</span></div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_theme')) + '</span><div class="ov-themes">' + ['volt', 'mono', 'minimal'].map(th => '<button class="ov-th ' + th + (c.theme === th ? ' on' : '') + '" data-act="ovSet" data-k="theme" data-v="' + th + '" data-fk="th:' + th + '" aria-pressed="' + (c.theme === th) + '"><span class="ov-th-sw"><b>287</b><i>FPS</i></span>' + esc(t('ov_th_' + th)) + '</button>').join('') + '</div></div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_accent')) + '</span><div class="ov-acc">' + ACC.map(a => '<button class="ov-sw' + (String(c.accent).toUpperCase() === a ? ' on' : '') + '" style="--c:' + a + '" data-act="ovSet" data-k="accent" data-v="' + a + '" data-fk="acc:' + a + '" aria-label="' + a + '"' + (c.theme === 'mono' ? ' disabled' : '') + '></button>').join('') +
      '<label class="ov-sw ov-pick" title="#"><input type="color" data-v3in="ovColor" value="' + esc(/^#[0-9a-f]{6}$/i.test(c.accent) ? c.accent : '#FFD91A') + '" aria-label="' + esc(t('ov_accent')) + '"' + (c.theme === 'mono' ? ' disabled' : '') + '><span>+</span></label></div></div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_scale')) + '</span>' + slider('scale', c.scale, .75, 2, .05, FMT.scale) + '</div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_opacity')) + '</span>' + slider('opacity', c.opacity, .2, 1, .05, PCT) + '</div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_bg')) + '</span>' + slider('bg_opacity', minimal ? 0 : c.bg_opacity, 0, 1, .05, PCT, minimal) + '</div>' +
      (minimal ? '<p class="small faint ov-hint">' + esc(t('ov_bg_minimal')) + '</p>' : '') +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_font')) + '</span>' + seg('font', c.font, [['mono', esc(t('ov_font_mono'))], ['sans', esc(t('ov_font_sans'))]], 'font') + '</div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_layout')) + '</span>' + seg('layout', c.layout, [['vertical', esc(t('ov_lay_vertical'))], ['horizontal', esc(t('ov_lay_horizontal'))], ['compact', esc(t('ov_lay_compact'))]], 'lay') + '</div></section>';
    h += '<section class="ov-sec"><div class="ov-sh"><span class="silk">' + esc(t('ov_graph')) + '</span>' + VD3.toggle(c.graph.on, 'ovGraph', 'data-fk="graph"', t('ov_graph_on')) + '</div>' +
      (c.graph.on ? '<div class="ov-f"><span class="lbl">' + esc(t('ov_graph')) + '</span>' + seg('graph.metric', c.graph.metric, [['frametime', esc(t('ov_graph_ft'))], ['fps', esc(t('ov_graph_fps'))]], 'gm') + '</div>' +
        '<div class="ov-f"><span class="lbl">' + esc(t('ov_graph_sec')) + '</span>' + slider('graph.seconds', c.graph.seconds, 5, 30, 1, FMT['graph.seconds']) + '</div>' +
        '<div class="ov-f"><span class="lbl">' + esc(t('ov_graph_h')) + '</span>' + slider('graph.height', c.graph.height, 20, 80, 2, FMT['graph.height']) + '</div>' : '') + '</section>';
    h += '<section class="ov-sec"><div class="ov-sh"><span class="silk">' + esc(t('ov_behave')) + '</span></div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_hotkey')) + '</span><input type="text" class="ov-hk mono" id="ov-hk" readonly value="' + esc(c.hotkey) + '" placeholder="' + esc(t('ov_hotkey_ph')) + '" aria-label="' + esc(t('ov_hotkey')) + '"></div>' +
      '<div class="ov-f"><span class="lbl">' + esc(t('ov_rate')) + '</span>' + seg('update_ms', String(c.update_ms), [['250', '250 ms'], ['500', '500 ms'], ['1000', '1 s'], ['2000', '2 s']], 'rate') + '</div>' +
      '<div class="ov-f ov-rec"><div><span>' + esc(t('ov_record')) + '</span><p class="small faint">' + esc(t('ov_record_hint')) + '</p></div>' + VD3.toggle(c.record_session, 'ovRec', 'data-fk="rec"', t('ov_record')) + '</div>' +
      '<div class="row" style="margin-top:6px">' + btn(t('ov_reset'), 'ovReset', 'sm ghost', '', 'undo') + '</div></section>';
    return h;
  }
  function statusHtml() {
    const s = obj(OV.st), on = !!s.running, sen = obj(s.sensors);
    const rssPct = isNum(s.rss_mb) ? clamp(s.rss_mb / 30, 0, 1) : 0, cpuPct = isNum(s.cpu_pct) ? clamp(s.cpu_pct / 1, 0, 1) : 0;
    return '<div class="ov-status' + (on ? ' is-live' : '') + '" id="ov-status"><div class="ov-run"><span class="led ' + (on ? 'live' : '') + '"></span><div><b>' + esc(on ? t('ov_running') : t('ov_stopped')) + '</b><div class="small faint">' +
      esc(on && s.since ? t('ov_since', fmtDate(s.since)) : s.target_process ? t('ov_target') + ': ' + s.target_process : t('ov_target_none')) + '</div></div>' +
      (on ? btn(t('ov_stop'), 'ovStop', '', '', 'stop') : btn(t('ov_start'), 'ovStart', 'primary', '', 'play')) + '</div>' +
      '<div class="ov-cost"><span class="silk">' + esc(t('ov_cost')) + '</span>' + (on ?
        '<div class="ov-meter"><span class="lbl">' + esc(t('ov_ram')) + '</span><b class="num">' + (isNum(s.rss_mb) ? fmtN(s.rss_mb, 1) : '—') + '</b><span class="unit">MB</span><span class="track"><i style="width:' + (rssPct * 100).toFixed(0) + '%"></i></span></div>' +
        '<div class="ov-meter"><span class="lbl">' + esc(t('ov_cpu')) + '</span><b class="num">' + (isNum(s.cpu_pct) ? fmtN(s.cpu_pct, 2) : '—') + '</b><span class="unit">%</span><span class="track"><i style="width:' + (cpuPct * 100).toFixed(0) + '%"></i></span></div><span class="small faint">' + esc(t('ov_budget')) + '</span>'
        : '<span class="ov-goal num">' + esc(t('ov_goal')) + '</span><span class="small faint">' + esc(t('ov_goal_note')) + '</span>') + '</div>' +
      '<div class="ov-srcs small"><span><span class="faint">' + esc(t('ov_src_fps')) + '</span> <b>' + esc(s.fps_source && s.fps_source !== 'none' ? 'PresentMon' : t('ov_src_none')) + '</b></span><span><span class="faint">' + esc(t('ov_src_gpu')) + '</span> <b>' + esc((sen.gpu || '—').toUpperCase()) + '</b></span><span><span class="faint">' + esc(t('ov_src_cpu')) + '</span> <b class="' + (sen.cpu_temp === 'hwinfo' ? '' : 'c-caution') + '">' + esc(sen.cpu_temp === 'hwinfo' ? 'HWiNFO64' : t('ov_src_none')) + '</b></span></div></div>';
  }
  function patchStatus() { const el = document.getElementById('ov-status'); if (el) el.outerHTML = statusHtml(); }
  function notesHtml() {
    const extra = arr(obj(OV.st).notes);
    return '<section class="panel ov-notes"><div class="ptitle">' + ic('info') + esc(t('ov_notes')) + '</div><ul>' + ['ov_n1', 'ov_n2', 'ov_n3'].map(k => '<li>' + esc(t(k)) + '</li>').join('') + extra.map(n => '<li>' + esc(tx(n)) + '</li>').join('') + '</ul></section>';
  }
  function syncControls() {
    const box = document.getElementById('ov-ctl'); if (!box) return;
    const ae = document.activeElement, fk = ae && ae.dataset ? ae.dataset.fk : null, st = box.scrollTop;
    box.innerHTML = ctlHtml(); box.scrollTop = st;
    if (fk) { const n = box.querySelector('[data-fk="' + cssq(fk) + '"]'); if (n) n.focus({preventScroll: true}); }
    draw();
  }
  function syncPos() { const el = document.getElementById('ov-posl'); if (el) el.textContent = OV.cfg.position === 'custom' ? t('ov_pos_custom', OV.cfg.x, OV.cfg.y) : t('ov_pos_' + OV.cfg.position); $$('.ov-corner').forEach(b => { b.classList.toggle('on', b.dataset.v === OV.cfg.position); b.setAttribute('aria-pressed', b.dataset.v === OV.cfg.position); }); const c = $('.ov-pos-c'); if (c) c.classList.toggle('on', OV.cfg.position === 'custom'); }

  PAGES.overlay = function () {
    if (!OV.cfg) { ovLoad(); return '<div class="page v3">' + pageHead(t('ov_title'), '') + '<section class="panel">' + skel(6) + '</section></div>'; }
    let h = '<div class="page v3 v3-ov">' + pageHead(t('ov_title'), VD3.sampleTag('overlay') + ' <span class="small faint" id="ov-save" aria-live="polite"></span>') + '<p class="v3-lede">' + esc(t('ov_sub')) + '</p>';
    h += '<div class="ov-grid"><div class="ov-left"><section class="panel instr ov-stage"><div class="ov-sh"><span class="silk">' + esc(t('ov_preview')) + '</span><span class="small faint">' + esc(t('ov_preview_note')) + '</span>' +
      '<div class="seg" role="radiogroup" aria-label="' + esc(t('ov_preview')) + '"><button role="radio" aria-checked="' + !OV.zoom + '" class="' + (OV.zoom ? '' : 'on') + '" data-act="ovZoom" data-v="0">' + esc(t('ov_view_full')) + '</button><button role="radio" aria-checked="' + OV.zoom + '" class="' + (OV.zoom ? 'on' : '') + '" data-act="ovZoom" data-v="1">' + esc(t('ov_view_zoom')) + '</button></div></div>' +
      '<div class="ov-frame"><canvas id="ov-cv" class="ov-cv" role="img" aria-label="' + esc(t('ov_preview')) + '"></canvas></div>' + statusHtml() + '</section>' + notesHtml() + '</div>' +
      '<aside class="panel ov-ctl" id="ov-ctl">' + ctlHtml() + '</aside></div>';
    VD3.mount(draw);
    return h + '</div>';
  };

  function setPath(key, v) { if (key.indexOf('graph.') === 0) OV.cfg.graph[key.slice(6)] = v; else OV.cfg[key] = v; }
  VD3.IN.ovRange = el => { const k = el.dataset.k, v = +el.value; setPath(k, v); const o = document.querySelector('[data-out="' + k + '"]'); if (o) o.textContent = FMT[k](v); draw(); save(); };
  VD3.IN.ovColor = el => { OV.cfg.accent = el.value.toUpperCase(); $$('.ov-sw').forEach(b => b.classList.toggle('on', b.dataset.v === OV.cfg.accent)); draw(); save(); };
  function moveItem(i, d) { const L = OV.cfg.items, j = i + d; if (j < 0 || j >= L.length) return false; const x = L.splice(i, 1)[0]; L.splice(j, 0, x); return true; }

  Object.assign(ACT, {
    ovSet: el => { const k = el.dataset.k; let v = el.dataset.v; if (k === 'update_ms') v = +v; setPath(k, v); syncControls(); save(); },
    ovItem: el => { const it = OV.cfg.items[+el.dataset.i]; it.on = !it.on; syncControls(); save(); },
    ovLabel: el => { const it = OV.cfg.items[+el.dataset.i]; it.label = !it.label; syncControls(); save(); },
    ovMove: el => { if (moveItem(+el.dataset.i, +el.dataset.d)) { const id = OV.cfg.items[+el.dataset.i + +el.dataset.d].id; syncControls(); const n = $('[data-fk="' + (+el.dataset.d < 0 ? 'up:' : 'dn:') + id + '"]'); if (n && !n.disabled) n.focus(); else { const r = $('[data-fk="item:' + id + '"]'); if (r) r.focus(); } save(); } },
    ovGraph: () => { OV.cfg.graph.on = !OV.cfg.graph.on; syncControls(); save(); },
    ovRec: () => { OV.cfg.record_session = !OV.cfg.record_session; syncControls(); save(); },
    ovZoom: el => { OV.zoom = el.dataset.v === '1'; $$('[data-act=ovZoom]').forEach(b => { const on = b.dataset.v === el.dataset.v; b.classList.toggle('on', on); b.setAttribute('aria-checked', on); }); draw(); },
    ovReset: () => { const en = OV.cfg.enabled; OV.cfg = defCfg(); OV.cfg.enabled = en; syncControls(); save(); },
    ovStart: async () => {
      const r = await VD3.post('/api/overlay/start', {}, 'overlay', () => { FK.running = true; FK.since = new Date().toISOString(); return {ok: true}; });
      if (r) { toast(t('ov_started', OV.cfg.hotkey)); await ovStatus(); const s = $('#ov-status'); if (s && window.VoltMotion && VoltMotion.pulse) VoltMotion.pulse(s); }
    },
    ovStop: async () => { const r = await VD3.post('/api/overlay/stop', {}, 'overlay', () => { FK.running = false; FK.since = null; return {ok: true}; }); if (r) { toast(t('ov_stopped_t')); await ovStatus(); } }
  });

  // keyboard: Alt+↑/↓ reorders the focused item row; the hotkey field records a combination
  document.addEventListener('keydown', e => {
    const row = e.target && e.target.closest ? e.target.closest('.ov-item') : null;
    if (row && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown') && e.target === row) {
      e.preventDefault(); e.stopPropagation();
      const i = +row.dataset.ovi, d = e.key === 'ArrowUp' ? -1 : 1, id = OV.cfg.items[i].id;
      if (moveItem(i, d)) { syncControls(); const n = $('[data-fk="item:' + id + '"]'); if (n) n.focus(); save(); }
      return;
    }
    if (e.target && e.target.id === 'ov-hk') {
      if (e.key === 'Tab' || e.key === 'Escape') return;
      e.preventDefault();
      if (/^(Control|Shift|Alt|Meta)$/.test(e.key)) return;
      const parts = []; if (e.ctrlKey) parts.push('Ctrl'); if (e.altKey) parts.push('Alt'); if (e.shiftKey) parts.push('Shift');
      let k = e.key.length === 1 ? e.key.toUpperCase() : e.key; if (/^F\d+$/.test(e.key)) k = e.key; if (k === ' ') k = 'Space';
      if (!parts.length && !/^F\d+$/.test(k)) return; // a bare letter would fire while typing in game
      parts.push(k); OV.cfg.hotkey = parts.join('+'); e.target.value = OV.cfg.hotkey; save();
    }
  }, true);
  // HTML5 drag to reorder
  document.addEventListener('dragstart', e => { const r = e.target && e.target.closest ? e.target.closest('.ov-item') : null; if (!r) return; OV.dragItem = +r.dataset.ovi; r.classList.add('lift'); try { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', r.dataset.ovi); } catch (err) { /* old engines */ } });
  document.addEventListener('dragover', e => { if (OV.dragItem == null) return; const r = e.target.closest ? e.target.closest('.ov-item') : null; if (!r) return; e.preventDefault(); $$('.ov-item.over').forEach(x => { if (x !== r) x.classList.remove('over'); }); r.classList.add('over'); });
  document.addEventListener('drop', e => {
    if (OV.dragItem == null) return; const r = e.target.closest ? e.target.closest('.ov-item') : null; if (!r) return; e.preventDefault();
    const from = OV.dragItem, to = +r.dataset.ovi; OV.dragItem = null;
    if (from !== to) { const L = OV.cfg.items, x = L.splice(from, 1)[0]; L.splice(to, 0, x); syncControls(); save(); }
  });
  document.addEventListener('dragend', () => { OV.dragItem = null; $$('.ov-item.lift,.ov-item.over').forEach(x => x.classList.remove('lift', 'over')); });
})();
