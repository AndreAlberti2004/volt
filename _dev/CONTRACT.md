# VOLT 4: build contract (read this first)

VOLT 4 = VOLT 3.0.0 + four new features + a new visual identity. The v3 folder on André's PC is never touched.

## Repo layout
- `src/NN_name.py`  Python modules, concatenated in `src/ORDER.txt` order into one `volt.py` (stdlib only, Python 3.8+).
- `ui/app.css`, `ui/app.js`  base UI (v3). `ui/css/*.css` and `ui/js/*.js` are appended in sorted order after them.
- `python3 build.py --check` builds `volt.py`. `python3 volt.py --demo --no-browser --no-elevate --port 8766` runs the
  full app on Linux with fake data; it prints an `/auth?k=` URL. Screenshot helper: `python3 /tmp/tools/shot.py URL out.png [width]`
  (playwright + /usr/bin/google-chrome; set `NO_PROXY=127.0.0.1`). Each agent uses its OWN port to avoid clashes.
- Git repo at /tmp/v4. Commit only your own files. Never `git add -A`, never reset/checkout others' files.

## Hard rules (from André and the design-integral skill)
- Python standard library only. No pip, no npm, no build step for the user, no CDN, works offline.
- Every backend feature MUST work in `--demo` (DEMO global True; IS_WIN False on Linux) with believable fake data, so
  the UI can be rendered and screenshotted here. Real Windows code paths are behind `IS_WIN and not DEMO`.
- Every UI string exists in PT-BR and EN: JS `addStr({key: P('pt', 'en')})`; Python `L('en', 'pt')`.
- Never inject into games. No kernel drivers. No voltage changes. No CPU overclock (HP locks it; FACEIT conflicts).
- Hardware changes need explicit confirmation from André in the UI AND a confirm field in the POST body; every change is
  reversible and reverts on reboot/close where possible; hard ceilings enforced in the backend, not only the UI.
- His machine: HP OMEN 16-wd0xxx, i7-13620H, RTX 4060 Laptop 8 GB (driver 592.82), Intel UHD iGPU, 40 GB RAM,
  displays 1920x1080 @200 Hz (USB-C), 165 Hz internal, Windows 11 25H2. FACEIT, BattlEye, EAC installed. HWiNFO64 8.40
  installed. LibreHardwareMonitor must NOT be needed while gaming (its PawnIO driver is blocked by FACEIT).
- Existing helpers: `L, Lf, log, log_exc, read_json, write_json, append_jsonl, settings_get/set, emit(kind,data)` (SSE),
  `@route(method, pattern)`, `job_submit/job_progress/job_cancelled`, `sensors_sample()`, `PATHS`, `DATA_DIR`, `ApiError`,
  journal (`25_journal.py`, write-ahead, temporary entries undone at shutdown).
  UI: `api(path,{body})`, `t()`, `tx()`, `addStr`, `P`, `N()`, `fmtN`, `esc`, `ic(icon)`, `btn()`, `ACT` (click actions by
  `data-act`), `CHG`, `PAGES` + `PAGES_ORDER`, `S` (state), `renderPage()`, `toast()`, SSE `handleEvent(e)`.

## New pages (UI) and their API

### 1. Overclock  (`#/oc`)  backend: src/83_oc.py
- GET  `/api/oc/status` -> `{supported:{core:bool, mem:bool, reason:{en,pt}|null, method:"nvml_clock_offsets"|"nvml_vf_offset"|null},
   gpu:{name, driver, vbios, pstate}, current:{core_mhz:int, mem_mhz:int}, stock:{core_mhz:0, mem_mhz:0},
   limits:{core_min:-200, core_max:150, mem_min:-500, mem_max:500, step_core:15, step_mem:50},
   applied:{core_mhz, mem_mhz, since, journal_id}|null, profile:{core_mhz, mem_mhz, saved, verified_at}|null,
   scan:{running:bool, job_id, target, steps:[{offset, ok, seconds, temp_c, clock_mhz, power_w, reason}], result:{core_mhz, mem_mhz, margin}|null},
   live:{core_clock_mhz, mem_clock_mhz, temp_c, hotspot_c|null, power_w, power_limit_w, util_pct, fan_pct|null, throttle:[...]},
   warnings:[{en,pt}]}`
- POST `/api/oc/apply`  `{core_mhz, mem_mhz, confirm:"APLICAR"}` -> applies (clamped to limits; refuses outside) ; temporary journal entry.
- POST `/api/oc/reset`  `{}` -> back to stock (always allowed).
- POST `/api/oc/scan`   `{target:"core"|"mem", confirm:"APLICAR", seconds_per_step:45}` -> job id; stepwise search with load + checks,
  final = last stable minus 2 steps; any failure -> stock immediately.
- POST `/api/oc/profile` `{action:"save"|"clear"}`.
- SSE `emit("oc", status-subset)` about every second while the page or a scan is active.

### 2. Overlay  (`#/overlay`)  backend: src/81_overlay.py
- Config (persisted in `volt_data/overlay.json`):
  `{enabled, position:"tl"|"tr"|"bl"|"br"|"custom", x, y, scale:0.75..2.0, opacity:0.2..1.0, bg_opacity:0..1, theme:"volt"|"mono"|"minimal",
    accent:"#hex", font:"mono"|"sans", layout:"vertical"|"horizontal"|"compact",
    items:[{id, on:bool, label:bool}] ordered,  graph:{on, metric:"frametime"|"fps", seconds:5..30, height}, hotkey:"Ctrl+Shift+F10",
    update_ms:250..2000, record_session:true}`
  item ids: fps, fps_1low, frametime, gpu_util, gpu_temp, gpu_clock, gpu_mem_clock, gpu_power, vram, cpu_util, cpu_temp,
  cpu_clock, ram, latency (PresentMon PC latency when present), time, battery.
- GET `/api/overlay/config`, POST `/api/overlay/config` (validates, clamps), GET `/api/overlay/status` ->
  `{running, pid, since, rss_mb, cpu_pct, fps_source:"presentmon"|"none", target_process, sensors:{gpu:"nvml"|..., cpu_temp:"hwinfo"|"none"}, notes:[{en,pt}]}`,
  POST `/api/overlay/start`, POST `/api/overlay/stop`, GET `/api/overlay/sample` -> one live sample with the item ids above
  (drives the in-page preview; demo = synthetic but realistic, e.g. Deadlock ~250-310 fps).
- The real overlay is a SEPARATE tiny process (Win32 layered, topmost, click-through window drawn with GDI via ctypes,
  no injection) launched as `python -I volt_data/runtime/volt_overlay.py <config>`; its source is embedded in volt.py and
  written out at start. Budget: < 30 MB RSS, < 1% CPU. It also records the session (see 3). It must outlive the VOLT window.
- The page preview must use the SAME layout rules as the GDI renderer (a shared spec: row height, padding, font px at
  scale 1, colors by theme) so the preview is faithful.

### 3. Sessions & stats  (`#/sessoes`)  backend: src/82_sessions.py
- Recorder writes `volt_data/sessions/<id>.jsonl` (1 sample/s: ts, fps, fps_1low_window, frametime p99, gpu util/temp/clock/power/vram,
  cpu util/temp/clock, ram, process) + `<id>.meta.json`.
- GET `/api/sessions` -> `[{id, start, end, seconds, game, label, avg_fps, p1_low, cpu_temp_max, gpu_temp_max, throttle_pct}]`
- GET `/api/sessions/<id>` -> `{meta, stats:{fps:{avg,p1,p01,min,max,stdev,hist:[[bin,count]]}, frametime:{p50,p95,p99,p999,max,stutters},
   cpu:{util_avg,util_max,temp_avg,temp_max,temp_p95,clock_avg}, gpu:{util_avg,util_max,temp_avg,temp_max,power_avg,power_max,clock_avg,vram_max},
   ram:{used_max_gb}, throttle:{gpu_pct, cpu_pct, reasons}, time_above:{cpu_90c_s, gpu_85c_s}}, series:{t:[...], <metric>:[...]} (downsampled <= 600 pts),
   findings:[{sev:"ok"|"warn"|"bad", en, pt}]}`
- POST `/api/sessions/start {label}`, POST `/api/sessions/stop`, POST `/api/sessions/delete {id}`, GET `/api/sessions/compare?a=&b=`.

### 4. Health scan  (`#/saude`)  backend: src/84_healthscan.py
- POST `/api/healthscan/run {deep:bool}` -> job; GET `/api/healthscan/last` ->
  `{when, seconds, score:0..100, components:[{id:"cpu"|"gpu"|"ram"|"disk"|"battery"|"drivers"|"system"|"display"|"thermal",
   name:{en,pt}, status:"ok"|"warn"|"bad"|"unknown", summary:{en,pt}, checks:[{id, name:{en,pt}, status, value, expected, evidence, fix:{en,pt}|null, source}]}]}`
- Sources (read-only): WHEA-Logger events (CPU/PCIe/memory machine checks), nvlddmkm 153/14 + Display 4101 (driver resets),
  Kernel-Power 41, BugCheck 1001, app crashes (1000/1002) per game, disk SMART/reliability (MSFT_StorageReliabilityCounter via
  PowerShell Get-StorageReliabilityCounter), NTFS/disk errors (7, 51, 55, 98, 153), MemoryDiagnostics-Results, battery wear
  (powercfg /batteryreport xml), thermal throttle evidence (Kernel-Processor-Power 37), driver ages, SFC/DISM state (read only),
  reuse what `40_health.py` already reads instead of duplicating it.

## OC lifetime (promised to André)
Applied offsets are temporary: they are reverted when VOLT closes (SRV_SHUTDOWN_HOOKS) and are gone after a reboot.
A setting "keep until reboot" (default OFF) lets them survive closing VOLT so he can play with the window closed; the
overlay page/OC page must say clearly which mode is on. Crash recovery: on next start, a leftover offset journal entry is
reverted (journal_recover path).

## File ownership (agents create ONLY these; ask the lead for any shared-file change)
- E1 overlay+sessions: src/81_overlay.py, src/82_sessions.py, tests/test_overlay_sessions.py
- E2 overclock:        src/83_oc.py, tests/test_oc.py
- E3 health scan:      src/84_healthscan.py, tests/test_healthscan.py
- D1 direction/system: DESIGN.md, ui/app.css (restyle), ui/css/00_tokens.css, design/shots/d1_*
- D2 intro & motion:   ui/js/05_intro.js, ui/css/05_motion.css, design/shots/d2_*
- D3 new pages UI:     ui/js/20_oc.js, ui/js/30_overlay.js, ui/js/40_sessions.js, ui/js/50_health.js, ui/css/20_pages.css, design/shots/d3_*
- Lead (me):           build.py, src/ORDER.txt, shared edits in ui/app.js / src/80_server.py / src/90_cli.py, VOLT.bat, MANUAL
Modules 81-84 load AFTER 80_server.py, so they may append to SRV_ADMIN_PREFIXES and SRV_SHUTDOWN_HOOKS directly.
