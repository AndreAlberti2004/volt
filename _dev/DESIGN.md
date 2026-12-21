# VOLT 4 design system

Owner: D1 (direction and system). Decided 2026-12-21. This file is the single source of truth for VOLT 4's look.
Tokens live in `ui/css/00_tokens.css`. Use the tokens, never raw hex, in every CSS and JS file (`var(--x)` in CSS;
in JS read them with `getComputedStyle(document.documentElement).getPropertyValue('--x')`).
Change a decision only when André asks, and log the change at the bottom with a date.

## 1. Direction

**VOLT is a bench instrument, not a website: a carbon-black chassis with a faint oscilloscope graticule, hairline rules,
silkscreened uppercase labels, and readouts set like a multimeter display in Bahnschrift with tabular figures.
One live colour, high-voltage yellow, marks only what is energised (the selection, applied changes, the primary action,
the live trace), while temperature and load are painted on a thermal-camera ramp, so heat looks like heat.**

Brief: André (one power user) opens VOLT many times a day in a desktop Edge app window (~1440x900; also 1280 and 1920)
to tune, measure and check his gaming laptop, often with a game running. Job: read the machine's state at a glance and
act safely. Density: high, like an instrument panel, never cramped. Mood: precise, energised, trustworthy.
References from the product's world: bench oscilloscopes (Tek/Rigol channel colours, graticule), DMM readouts,
FLIR thermal palettes, motorsport telemetry screens, silkscreen on hardware.

What we refuse (the generated-UI tells): purple/blue gradients, gradient text, glass blur, everything centred, rows of
identical rounded cards with one shadow, emoji icons, decoration without information, Inter-only type with no scale.

## 2. Colour roles (dark is the product; no light theme in v4)

| Role | Token | Value | Use |
|---|---|---|---|
| Chassis | `--bg` | `#0A0B0D` | app background, wells behind charts |
| Panel | `--surface` | `#111316` | panels, header, rail, actbar |
| Raised | `--raised` | `#181B1F` | hover, inputs, nested rows |
| Sunken | `--sunken` | `#060708` | readout wells, chart plots, code |
| Hairline | `--line` | `#22252A` | dividers, panel borders |
| Strong line | `--line-strong` | `#33373D` | control borders, focusable edges |
| Graticule | `--grid` | `rgba(255,255,255,.028)` | background grid only |
| Text | `--text` | `#ECEAE3` | warm "paper white" (15.5:1 on panel) |
| Text 2 | `--text-2` | `#A3A199` | secondary copy (7.2:1) |
| Text 3 | `--text-3` | `#86847C` | labels, axes, hints (4.6:1, the floor) |
| **Volt** (signature) | `--accent` | `#FFD91A` | selected, applied, primary action, live trace. Nothing else. |
| Volt ink | `--accent-ink` | `#0A0B0D` | text on yellow (14:1) |
| Volt dim | `--accent-dim` | `#8A7608` | yellow rules, inactive trace |
| Volt tint | `--select` | `#1D1B10` | selected row/rail background |
| OK | `--ok` = `--gain` | `#4FD688` | measured gain, healthy check |
| Warn | `--warn` = `--caution` | `#FF8F3A` | caution, needs attention. Orange, never confused with volt yellow. |
| Bad | `--bad` = `--loss` | `#FF5466` | errors, failed checks, loss |
| Neutral | `--neutral` | `#A3A199` | unknown / not measured |
| Info | `--info` | `#38CFE0` | links inside prose, neutral info notes (scope CH2) |

Tints (backgrounds for tags/banners): `--ok-tint #10261A`, `--warn-tint #2A1A0D`, `--bad-tint #2B1015`, `--info-tint #0C2327`.
Legacy aliases kept for v3 markup: `--gain`, `--gain-tint`, `--loss`, `--loss-tint`, `--caution`, `--caution-tint`.

### Chart palette: oscilloscope channels
Series colours follow bench-scope channel convention, always in this order:
`--ch1 #FFD91A` (yellow, primary series / FPS), `--ch2 #38CFE0` (cyan / GPU), `--ch3 #F062C8` (magenta / CPU),
`--ch4 #8C8CFF` (violet / RAM, memory). Reference lines `--text-3` dashed `4 3`; limits `--warn` dashed.
Plot area on `--sunken` with the graticule (major every 4 minor divisions). Lines 1.5px, no fill except a 12%
alpha area under the primary trace. Axis text `--mono` 11px `--text-3`.

### Thermal ramp (temperatures and load only)
Iron palette, used for temperature bars, heat strips and per-value tints, never for UI chrome:
`--heat-0 #2A2F6B` (≤40 °C) · `--heat-1 #6A2A9E` (55) · `--heat-2 #C42E6E` (70) · `--heat-3 #F05A28` (80) ·
`--heat-4 #FFB21A` (88) · `--heat-5 #FFF3C4` (≥95). Interpolate between stops. Text on a heat fill uses `--accent-ink`
from heat-3 up, `--text` below. A temperature *number* stays `--text`; only its bar/swatch carries the heat colour,
plus `--warn`/`--bad` text when it crosses the component's limit.

## 3. Type (Windows 11 system fonts only; nothing downloaded)

| Token | Stack | For |
|---|---|---|
| `--display` | `"Bahnschrift", "DIN Alternate", "Segoe UI Variable Display", "Segoe UI", sans-serif` | readouts, page titles, silkscreen labels, buttons |
| `--ui` | `"Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif` | body copy, descriptions |
| `--mono` | `"Cascadia Mono", "Cascadia Code", Consolas, ui-monospace, monospace` | evidence, paths, registry values, logs, glyphs `[x]` |

All numbers: `font-variant-numeric: tabular-nums`. Units are smaller and `--text-3` (`.unit`).

Scale (px / line-height): `--fs-11 11/14` silkscreen labels (uppercase, `letter-spacing:.09em`, `--display`, 600) ·
`12/16` meta · `13/18` dense rows · `14/20` body (base) · `16/22` panel titles · `20/26` sub-readouts ·
`30/34` page titles (`--display`, 600, `letter-spacing:.01em`) · `44/44` readouts · `64/60` hero readout.
Weights: 400 body, 600 emphasis and display. Never 700+ in Segoe; Bahnschrift 600 max.

## 4. Space, shape, depth

- Spacing (4 px base): `--s1 4` `--s2 8` `--s3 12` `--s4 16` `--s5 20` `--s6 24` `--s8 32` `--s10 40` `--s14 56`.
- Radius, deliberately not uniform: `--r-hair 2px` (tags, kbd, bars) · `--r-ctl 3px` (buttons, inputs, chips) ·
  `--r-panel 4px` (panels, tiles, sheets) · `--r-round 999px` (toggles, status LEDs only).
- Borders carry depth in the chassis; no drop shadows on in-flow panels. Panels: 1px `--line` + a 1px top inner
  highlight `rgba(255,255,255,.03)`.
- Signature detail: **corner ticks** (registration marks) on hero/readout panels only (`.hero`, `.panel.instr`), 8px
  L-marks in `--line-strong`; they turn `--accent` when the panel is energised (`.is-live`).
- Elevation for floating layers only: `--shadow-pop 0 1px 0 rgba(255,255,255,.04) inset, 0 12px 32px -8px rgba(0,0,0,.6), 0 2px 6px rgba(0,0,0,.4)`.
- Scrim: `rgba(4,5,6,.72)`.

## 5. App-UI extras

**Window and grid.** Designed at 1440x900, checked at 1280 and 1920. Shell: header 48, rail 216 (184 under 1240),
actbar 32. Content max width 1360, padding 24/28. 12-col mental grid, gutters 16. Breakpoints 1240, 1020.

**Density.** Rows 40 (dense 32), controls 32 (small 26), panel padding 16 (hero 24). Body 14. Never below 11.

**Data display.** Readout = silkscreen label (11 upper) over value (`--display` tabular) over a meta line (12, `--text-3`).
Tables: header 11 silkscreen, `--text-3`, sticky on `--surface`; numbers right-aligned tabular; one-line truncation
with ellipsis and full text in `title`; row hover `--raised`, selected `--select` + 2px yellow left edge.
Never colour a whole row; colour the value.

**Status.** ok/warn/bad/neutral = `--ok`/`--warn`/`--bad`/`--neutral` text on matching tint, always with a word or
glyph too (never colour alone). LED dot: 6px round, glows (`box-shadow 0 0 6px currentColor`) only when live.

**States.**
- Hover: background one step up (`--raised`) or border to `--text-3`; 120 ms.
- Focus: 2px `--accent` outline, offset 2, on `:focus-visible` only.
- Active/pressed: `transform: scale(.98)` 80 ms.
- Selected / on / applied: yellow edge or yellow text on `--select`. That is the only place yellow appears on chrome.
- Disabled: 40% opacity, `cursor:not-allowed`, no hover.
- Loading: skeleton sweep on `--raised`→`--line`; in-place progress = 2px yellow bar.
- Empty: one plain sentence + the one action, left-aligned in the panel, `--text-2`.
- Error: `--bad-tint` box, 1px `--bad` at 40%, message + monospace detail.
- Success: toast with `--ok` edge; applied changes keep the yellow edge until reverted.

## 6. In-game overlay themes (GDI renderer and page preview share these)

At scale 1: font 13 px value / 11 px label, row height 18, padding 8 x 10, gap 4, corner 3, graph line 1.5.
`font:"mono"` = Cascadia Mono; `font:"sans"` = Bahnschrift (GDI falls back to Segoe UI if missing).

| Theme | Panel bg | Label | Value | FPS / accent | Graph | Warn / Bad |
|---|---|---|---|---|---|---|
| `volt` | `#0A0B0D` x `bg_opacity` + 1px `#33373D` border + 2px left bar in accent | `#86847C`, uppercase | `#ECEAE3` | `accent` (default `#FFD91A`) | accent line, 12% fill | `#FF8F3A` / `#FF5466` |
| `mono` | `#000000` x `bg_opacity`, no border | `#9A9A9A` | `#FFFFFF` | `#FFFFFF` | white line | `#FFFFFF` value, label turns `#FF5466` (bad only) |
| `minimal` | none (bg_opacity forced 0) | hidden unless `label:true` (`#C8C8C8`) | `#FFFFFF` with 1px `#000000` outline (draw 4 offset passes in GDI) | accent | accent line, no fill | `#FF8F3A` / `#FF5466` |

Default accent for the user's colour picker: `#FFD91A`. Offer presets `#FFD91A #38CFE0 #4FD688 #F062C8 #FFFFFF`.
Thresholds for warn/bad in the overlay: GPU temp 83/87 °C, CPU temp 90/95 °C, frametime spikes > 2x median.

## 7. Motion tokens (for D2; speed over delight)

| Token | Value | Use |
|---|---|---|
| `--dur-press` | 80ms | button press scale |
| `--dur-fast` (`--fast`) | 120ms | hover, colour, small fades |
| `--dur-base` (`--slow`) | 200ms | drawer, tabs underline, toasts in |
| `--dur-slow` | 320ms | page-level reveal, chart draw-in on first load |
| `--dur-intro` | 1400ms | the boot/intro sequence total budget (skippable, once per launch) |
| `--ease-out` | `cubic-bezier(.22,1,.36,1)` | default for anything entering |
| `--ease-in-out` | `cubic-bezier(.65,0,.35,1)` | moving between two on-screen positions |
| `--ease-in` | `cubic-bezier(.55,0,1,.45)` | leaving, only for exits ≤ 160 ms |
| `--ease-trace` | `linear` | scope sweep / live traces |

Rules: animate only `transform` and `opacity` (and SVG `stroke-dashoffset`); never animate repeated actions (tab
switches, row expand beyond a 120 ms fade, filter chips); stagger ≤ 30 ms per item, max 8 items; everything off under
`prefers-reduced-motion`. Intro motif suggestion: the yellow trace sweeps a graticule, settles into the bolt/wordmark.

## 8. Components (implemented in `ui/app.css`)

Shell (`#hdr`, `#rail`, `#main` with graticule, `#actbar`), page header `.ph`, tabs, panels/hero, buttons (primary =
yellow plate with uppercase `--display` label; default = outlined; ghost; danger = red outline), inputs/selects, chips,
tags, pills (header status LEDs), tables `.t`, menu list `.mrow`, readouts `.score-big`/`.kv`/`.tile`, bars `.track`,
charts `.sm`/`.chart`, drawer, modal `.sheet`, toasts, notes, empty/skeleton/error.
New pages (D3) should reuse these and add only page-specific layout in `ui/css/20_pages.css`.
Utility for D3: `.panel.instr` (corner ticks), `.is-live` (ticks + LED go yellow), `.readout` / `.readout .v` /
`.readout .l` (label-over-value), `.led.ok|warn|bad|live`, `.heat` bars via `style="--t:0..1"`, `.silk` (silkscreen label).

**Wordmark spec** (header `.wordmark`; the intro fly-in must land on it): Bahnschrift (`--display`) 600, 17px,
`letter-spacing:.32em`, bolt icon 18px filled `--accent` with a 6px yellow glow, gap 10px, left padding 20px,
sits in a 216px cell (rail width) with a 28px yellow underline tick at its bottom-left.

## Change log
- 2026-12-21 D1: initial system for VOLT 4 (replaces v3 cyan-on-graphite).
