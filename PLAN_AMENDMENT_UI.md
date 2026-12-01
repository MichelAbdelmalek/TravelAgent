# PLAN amendment A4: travel UI redesign ("Route paper" visual language)

**Precedence:** this amendment overrides the UI and styling parts of `PLAN.md`, `PLAN_AMENDMENT_OSS.md` (A1), `PLAN_AMENDMENT_FLIGHTS.md` (A2), `PLAN_AMENDMENT_LANGGRAPH.md` and `PLAN_AMENDMENT_VISA.md` (both numbered A3) wherever they describe how the web pages look. It changes **no** behaviour, contract field, controller, security rule or data flow. Everything else stands. The hard constraints in `CLAUDE.md` and `SECURITY.md` are unchanged: HMAC web<->agent, SSRF guard, visa official-domain allowlist, URL provenance, output sanitization, no PII in logs, no passport numbers, only `web` publishes `127.0.0.1:8080`, `contracts/` as the single source of truth.

**Scope:** every page of the `web` service (`web/src/main/resources/templates/**`, `static/css/**`, `static/js/status.js`, small template-only edits to the plan tabs). Every feature, tab, form field, data attribute and the order of sections stay exactly as they are. Copy changes are limited to the places named in this document.

**Facts this amendment is built on** (read from the repository on 2026-12-01):
1. CSP is `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; ...` (`SecurityConfig.CSP`). No inline `<style>`, no `style=""` attribute, no inline script, no `on*=` handler. `SecurityHeadersTest.pagesDoNotUseInlineScriptsStylesOrHandlers` and `VisaTemplateTest.noInlineScriptOrStyleAnywhere` enforce this with regexes (`\sstyle\s*=`, `<style`, `<script(?![^>]*\bsrc=)`, `\son[a-z]+\s*=`). This applies to inline SVG too.
2. Setting a property through the CSSOM from a same-origin script (`el.style.width = ...`, `el.style.setProperty('--p', ...)`) is allowed by this CSP; `plan.js` already does it for `data-pct` bars.
3. When `app.auth.enabled=true`, only `/webjars/**`, `/css/**`, `/js/**`, `/actuator/health`, `/error`, `/login`, `/privacy`, `/disclaimer` are public. A new `/img/**` folder would be blocked on the login page and needs a `SecurityConfig` change. **Files placed under `static/css/img/` are already public** through `/css/**`.
4. `plan-print.html` includes the **same** `plan/*` fragments as `plan.html`. The browser print view loads Bootstrap + `print.css` only (not `app.css`). The PDF inlines `print.css` into an XHTML `<style>` and renders with openhtmltopdf 1.0.10 (`openhtmltopdf-pdfbox` only, **no SVG module**, fast mode, every external resource refused). `print.css` must not contain `<`, `>` or `&`, and openhtmltopdf has no CSS variables, flex or grid.
5. Bootstrap 5.3.3 and Bootstrap Icons 1.11.3 (WebJars). Bootstrap 5.3 components read CSS variables (`--bs-body-bg`, `--bs-link-color-rgb`, `--bs-btn-*`, `--bs-nav-*`, `--bs-table-*`), so most restyling is done by overriding variables in `app.css`, not by renaming classes.
6. Status data: `status.json` returns `progress_pct`, `done`, `failed` and `agents[]` with `name` (`PLANNER, VISA, FLIGHTS, HOTELS, ITINERARY, DINING, ESSENTIALS, BUDGET, SYNTHESIZER`), `label` (from `messages.properties`), `status` (`PENDING, RUNNING, SUCCEEDED, FAILED, SKIPPED, FALLBACK`) and `message`. The AI phase is bounded by `LLM_PHASE_CUTOFF_S=720` and `JOB_TIMEOUT_SECONDS=900`.
7. Tests assert exact markup in several places (listed in A4.9.1). The rule for this redesign: **add CSS and wrapper markup, never rename or reorder the classes, ids, data attributes and texts those tests read.**
8. The app spells "traveler" (US) everywhere and tests assert it ("Requirement per traveler"). Keep it.

Items that need user approval are marked **[APPROVAL]** and collected in A4.10.

---

## A4.1 Direction (five lines)

| | |
|---|---|
| **Product** | A self-hosted planner that turns who, where, when, budget and diet into one trip file: entry rules per passport, flights, stays, days, food, cost, with sources. |
| **Character** | Calm, exact and warm. A well-kept travel folder, not a booking site shouting deals. Honest about what is AI-written and what is verified. |
| **World** | The paper of travel: passport visa pages with guilloche lines, rubber entry stamps, boarding passes with a tear line, airline route maps with dotted great-circle arcs, baggage-tag airport codes, first light from a window seat. |
| **Moments** | (1) The landing hero: an engraved route map, Beirut to Paris, with the real visa checklist rising from the bottom. (2) The plan's two dense hearts: "Entry at a glance" as a visa page with stamps, and the three flight picks as boarding passes. Everything else is quiet paper and ink. |
| **Signature** | **The route line**: a filled origin dot, a dotted arc or line (1px dots every 8px), and a destination ring in the accent. It is the logo mark, the hero arc, the wizard stepper, the status tracker, every timeline (visa, checklist, itinerary) and the footer rule. |

**Name of the visual language: "Route paper".** Warm passport-paper neutrals, one terracotta stamp-ink accent, ink-black text, IATA codes in mono, dotted routes.

**Swap test:** with the name removed, the landing still shows a Beirut to Paris route, a Schengen checklist and a boarding pass. It could not be a CRM or a fintech page. The plan screens keep the stamp, the pass and the route line, so they also fail the swap, as intended.

**What we do not do:** no globe clip-art, no landmark icons (Eiffel tower, palm trees), no suitcase emoji, no gradient text, no glows or coloured shadows, no "AI sparkle" icons, no hype words ("seamless", "magic", "effortless"), no uppercase tracked labels, no fake social proof.

---

## A4.2 Design tokens

All tokens live at the top of `static/css/app.css` as custom properties with the `--ta-` prefix. `print.css` cannot use variables, so A4.7 repeats the few hex values it needs.

### A4.2.1 Colour: neutral ramp (warm, "passport paper")

| Token | Hex | Use |
|---|---|---|
| `--ta-paper` | `#F7F3EC` | Page background |
| `--ta-card` | `#FFFDF9` | Cards, inputs, tab panes, preview window |
| `--ta-raised` | `#EFE8DC` | Hover rows, segmented control track, table head, progress track, code chips |
| `--ta-sunk` | `#EAE2D3` | Footer band only |
| `--ta-line` | `rgba(31, 27, 22, .10)` | Hairlines between rows, card borders |
| `--ta-line-strong` | `#8C8173` | Input, checkbox and segmented-control borders (UI boundary, 3:1 rule) |
| `--ta-ink` | `#1F1B16` | Primary text, filled route dots, day badges |
| `--ta-ink-2` | `#5B5247` | Secondary text, icons next to labels, footer text |
| `--ta-ink-3` | `#6F6558` | Muted meta, captions, airport codes in the hero, pending route dots. **Never on `--ta-sunk`** (4.44:1) |

### A4.2.2 Colour: the one accent (terracotta stamp ink)

| Token | Hex | Use |
|---|---|---|
| `--ta-accent` | `#B0431D` | Primary buttons, active tab underline, active wizard stop, destination ring, focus ring, the one key figure per screen |
| `--ta-accent-hover` | `#923614` | Primary button hover and pressed |
| `--ta-accent-wash` | `#F8E6DC` | Selected chip and segmented option background |
| `--ta-accent-ink` | `#8A3213` | Text on the wash |
| `--ta-focus` | `rgba(176, 67, 29, .28)` | 3px input focus halo (paired with an accent border) |

The accent covers a few percent of any screen. It is never used for status. Visa-required red is a different hue (crimson `#8E2432`) and always carries its text label.

### A4.2.3 Colour: semantic (status washes with dark ink)

Every status is a light wash with a dark ink of the same hue, plus its text label (colour is never the only signal).

| Token pair (ink / wash) | Ink | Wash | Used for |
|---|---|---|---|
| `--ta-ok-ink` / `--ta-ok-wash` | `#1D5E3B` | `#E3F1E6` | Bootstrap `text-bg-success` badges, "Official", "Unchanged", "Within budget", "Quoted", entry `entry-free` |
| `--ta-info-ink` / `--ta-info-wash` | `#24508F` | `#E3EBF7` | `text-bg-info`, entry `entry-evisa`, doc status `doc-status-verify`, funds "Verify with the official source" |
| `--ta-sea-ink` / `--ta-sea-wash` | `#0E5A63` | `#DFF0F1` | entry `entry-voa` only |
| `--ta-warn-ink` / `--ta-warn-wash` | `#6B4A07` | `#FAEFCF` | `text-bg-warning`, "AI-written, verify", "Unverified", "Not an official site", "Changed since last review", "Blocked or unreachable", doc status `doc-status-likely`, `alert-warning` |
| `--ta-danger-ink` / `--ta-danger-wash` | `#8E2432` | `#F9E3E5` | `text-bg-danger`, entry `entry-visa`, "Overdue", "Over budget", `alert-danger`; `doc-status-required` is **outline only** (ink text + 1px ink border on transparent) |
| `--ta-noadm-bg` (text `#FFFFFF`) | `#FFFFFF` | `#6E1A26` | entry `entry-noadm` (the only filled dark status) |
| `--ta-neutral-ink` / `--ta-neutral-wash` | `#4F4940` | `#ECE7DF` | `text-bg-secondary`, `text-bg-light border`, entry `entry-unknown`, `origin-dataset` (dataset-derived is always grey, never green), doc status `doc-status-optional`, "Skipped: link only", "Not read live", `alert-secondary`, "Rule-based" |

Bar fills (non-text, need 3:1 on `--ta-raised`): `--ta-bar-ink #5B5247` (6.29), `--ta-bar-ok #2F7A4F` (4.29), `--ta-bar-warn #A66A10` (3.68), `--ta-bar-danger #A3303F` (5.65), `--ta-bar-neutral #8C8173` (3.13). Star icons in hotels: `#8A5A0B` (5.83 on card).

### A4.2.4 Contrast checks (WCAG 2.x, computed, all pass)

| Pair | Ratio | Need |
|---|---|---|
| ink on paper / card | 15.48 / 16.85 | 4.5 |
| ink-2 on paper / card / raised | 6.92 / 7.54 / 6.29 | 4.5 |
| ink-3 on paper / card / raised | 5.16 / 5.62 / 4.69 | 4.5 |
| ink-3 on sunk | **4.44 (fails, not allowed)** | 4.5 |
| ink-2 on hero horizon `#F1E2D2` | 6.03 | 4.5 |
| white on accent / accent-hover | 5.73 / 7.61 | 4.5 |
| accent on card / paper (links in accent, focus ring) | 5.64 / 5.18 | 4.5 |
| accent-ink on accent-wash | 6.81 | 4.5 |
| ok / info / sea / warn / danger / neutral ink on its wash | 6.62 / 6.68 / 6.72 / 7.02 / 7.00 / 7.23 | 4.5 |
| white on noadm `#6E1A26` | 11.42 | 4.5 |
| danger ink on card (required outline badge) | 8.44 | 4.5 |
| paper on ink (day badge) | 16.85 | 4.5 |
| line-strong on card / paper (input borders) | 3.76 / 3.45 | 3.0 |
| bar fills on raised | 3.13 to 6.29 | 3.0 |

U12 adds a test that recomputes these from `app.css` (A4.9.3).

### A4.2.5 Type

System stacks only (no font download, `font-src 'self'` stays unused):

```css
--ta-font-sans: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif;
--ta-font-serif: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif;
--ta-font-mono: ui-monospace, "SF Mono", "Cascadia Mono", "Segoe UI Mono", Menlo, Consolas, "Liberation Mono", monospace;
```

- **Serif** (travel-guide editorial feel, Iowan on Apple, Palatino on Windows): only for the landing `h1`, the plan title in the plan header, and the `h1` of status, wizard, privacy, disclaimer and error pages. Never for labels, buttons, badges or tables.
- **Mono**: airport codes (`BEY`, `CDG`), dates in timelines, times in the itinerary, percentages, the "Step 2 of 6" kicker, emergency numbers, the "Checked live at" stamp, `link-domain`.
- **Sans**: everything else.
- `font-variant-numeric: tabular-nums` on every figure: prices, budget, table cells (`.table`), timelines, progress percentages, fees.
- Weights: 400 and 500. 600 only for `<strong>` inside body text (map Bootstrap `.fw-semibold` and `.fw-bold` to 500 inside `main`; keep `<strong>` at 600). No 700+.
- Sentence case everywhere, no `text-transform: uppercase`, no letter spacing under 16px. Display: `-0.02em` at 40px+, `-0.03em` at 56px+ (Latin only; A4.2.9).

| Role | Token | Size / line height | Weight | Family |
|---|---|---|---|---|
| Meta, badges, captions | `--ta-fs-12` | 12 / 16 | 400 or 500 | sans or mono |
| Secondary, small | `--ta-fs-14` | 14 / 20 | 400 | sans |
| Body | `--ta-fs-16` | 16 / 24 (reading pages 16 / 26) | 400 | sans |
| Lead (overview summary, hero sub) | `--ta-fs-18` | 18 / 28, max 36rem in the hero, 68ch elsewhere | 400, ink-2 | sans |
| Section title (`h3.h5`, `h3.h6` with `.section-title`) | `--ta-fs-18` | 18 / 24 | 500 | sans |
| Card figure (price, budget figure) | `--ta-fs-28` | 28 / 32 | 500 tabular | sans |
| Page title (`h1` on inner pages, plan title) | `--ta-fs-32` | 32 / 38 (mobile 28 / 34) | 400 | serif |
| Hero headline | `--ta-fs-hero` | `clamp(2.25rem, 1.2rem + 4.2vw, 4rem)` / 1.06 | 400 | serif, -0.03em from 56px |

Map Bootstrap heading utility classes so templates keep their classes: `.h4` in wizard steps → 22/28 500; `.h5` → 18/24 500; `.h6` → 16/22 500; `.fs-4` → 28/32 500 tabular; `.fs-5` → 20/28 500; `.lead` → 18/28 ink-2; `.small, small` → 14/20 (Bootstrap's `.875em` is fine, keep it); `.display-*` unused after this change.

### A4.2.6 Spacing, radius, depth, layout

```css
/* 4px grid */
--ta-s-1: 4px;  --ta-s-2: 8px;  --ta-s-3: 12px; --ta-s-4: 16px; --ta-s-5: 20px; --ta-s-6: 24px;
--ta-s-8: 32px; --ta-s-10: 40px; --ta-s-12: 48px; --ta-s-16: 64px; --ta-s-20: 80px; --ta-s-24: 96px; --ta-s-32: 128px;

/* radius by size; nested radius = outer - padding, never below 4 */
--ta-r-xs: 4px;   /* code chips, checkbox */
--ta-r-sm: 6px;   /* badges, stamps, day badge */
--ta-r-md: 10px;  /* inputs, buttons, rows, inner cards inside a 16px-padded card */
--ta-r-lg: 16px;  /* cards, boarding passes, wizard step card */
--ta-r-xl: 20px;  /* hero preview window, plan header */

/* depth: neutral, from the darkest ramp colour, never coloured */
--ta-shadow-1: 0 1px 2px rgba(31, 27, 22, .06);
--ta-shadow-2: 0 8px 24px rgba(31, 27, 22, .08);
--ta-shadow-3: 0 24px 64px rgba(31, 27, 22, .12);  /* hero preview window only */
```

- Content width: Bootstrap `.container` (max 1320). Reading pages: column max `42rem`.
- Page gutters: 16px at 375 (`.container` padding stays 12px + add `padding-inline: var(--ta-s-4)` below 576px), 24px from 768.
- Rhythm: inside controls 8 to 12; between rows 8; between groups 16 to 24; between sections 32 to 48 in the app; 80 to 128 on the landing.
- Rows: 44px touch height for inputs, buttons, tabs and checklist rows; 40px for table rows.
- Header 64px; plan tab bar 48px.
- Cards: padding 20 (mobile 16), radius 16, `1px solid var(--ta-line)`, `--ta-shadow-1`. Inner cards (hotel options inside a city card): radius 10, raised background, no shadow.

### A4.2.7 Motion tokens

```css
--ta-ease: cubic-bezier(0.22, 1, 0.36, 1);   /* the only curve */
--ta-dur-1: 150ms;   /* hover, press, toggles */
--ta-dur-2: 200ms;   /* tab fade, chevrons, menus */
--ta-dur-3: 400ms;   /* entrances, step change, progress */
--ta-rise: 12px;     /* landing entrance; 8px for step change */
```

Only `opacity` and `transform` (plus `color`, `background-color`, `border-color` on hover) are transitioned. Every animation sits inside `@media (prefers-reduced-motion: no-preference)`. Details in A4.5.

### A4.2.8 Icons

- One set: **Bootstrap Icons** (already loaded). No second icon set. The only hand-drawn glyphs are the route mark and the plane silhouette (A4.4), which belong to the illustration set.
- Size 16px (`1rem`) next to labels, 20px in "what you get" rows and section empty states. Colour `--ta-ink-2` next to text, `--ta-ink-3` for decoration. The active tab icon is the only accent-coloured icon.
- Outline variants by default. Filled variants only for status glyphs that already exist (`bi-check-circle-fill`, `bi-x-circle-fill`) and the star rating.
- Gap 8px to the label: replace the `me-1` spacing look with `.bi { margin-inline-end: var(--ta-s-2) }` inside `.section-title` only; leave other `me-1` utilities alone.
- Remove the AI sparkle: `bi-stars` becomes `bi-pen` in `fragments/ai-label.html` (header badge only), is removed from the status `h1` and from the wizard submit button, and becomes `bi-signpost-2` in the overview "Highlights" title. `bi-airplane-engines-fill` in the navbar is replaced by the route mark (A4.4.2).
- Every decorative icon keeps `aria-hidden="true"` (already the case).

### A4.2.9 RTL readiness (no RTL build now)

- Write all new CSS with logical properties: `margin-inline-start`, `padding-inline-end`, `inset-inline-start`, `border-inline-start`, `text-align: start`. Never `left`/`right` in new rules.
- Route lines and the plane glyph that point "forward" get `[dir="rtl"] .ta-dir { transform: scaleX(-1); }` on the graphic only, never on a container with text.
- Progress fills use `transform-origin: inline-start` equivalent: `[dir="rtl"] .ta-flightpath-fill { transform-origin: right center; }`.
- Letter spacing tokens apply to `:lang(en)` only (`:root:lang(en) h1 { letter-spacing: -0.03em }`).
- A future RTL build also needs `bootstrap.rtl.min.css`; that is out of scope.

### A4.2.10 The token block for `app.css` (copy verbatim)

```css
:root {
  /* neutrals */
  --ta-paper: #F7F3EC; --ta-card: #FFFDF9; --ta-raised: #EFE8DC; --ta-sunk: #EAE2D3;
  --ta-line: rgba(31, 27, 22, .10); --ta-line-strong: #8C8173;
  --ta-ink: #1F1B16; --ta-ink-2: #5B5247; --ta-ink-3: #6F6558;
  /* accent */
  --ta-accent: #B0431D; --ta-accent-hover: #923614; --ta-accent-wash: #F8E6DC; --ta-accent-ink: #8A3213;
  --ta-focus: rgba(176, 67, 29, .28);
  /* semantic */
  --ta-ok-ink: #1D5E3B; --ta-ok-wash: #E3F1E6;
  --ta-info-ink: #24508F; --ta-info-wash: #E3EBF7;
  --ta-sea-ink: #0E5A63; --ta-sea-wash: #DFF0F1;
  --ta-warn-ink: #6B4A07; --ta-warn-wash: #FAEFCF;
  --ta-danger-ink: #8E2432; --ta-danger-wash: #F9E3E5;
  --ta-noadm-bg: #6E1A26;
  --ta-neutral-ink: #4F4940; --ta-neutral-wash: #ECE7DF;
  --ta-bar-ink: #5B5247; --ta-bar-ok: #2F7A4F; --ta-bar-warn: #A66A10; --ta-bar-danger: #A3303F; --ta-bar-neutral: #8C8173;
  --ta-star: #8A5A0B;
  /* type */
  --ta-font-sans: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif;
  --ta-font-serif: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif;
  --ta-font-mono: ui-monospace, "SF Mono", "Cascadia Mono", "Segoe UI Mono", Menlo, Consolas, "Liberation Mono", monospace;
  --ta-fs-12: .75rem; --ta-fs-14: .875rem; --ta-fs-16: 1rem; --ta-fs-18: 1.125rem; --ta-fs-20: 1.25rem;
  --ta-fs-22: 1.375rem; --ta-fs-28: 1.75rem; --ta-fs-32: 2rem; --ta-fs-hero: clamp(2.25rem, 1.2rem + 4.2vw, 4rem);
  /* space, radius, depth, motion: A4.2.6 and A4.2.7 */
  --ta-s-1: 4px; --ta-s-2: 8px; --ta-s-3: 12px; --ta-s-4: 16px; --ta-s-5: 20px; --ta-s-6: 24px;
  --ta-s-8: 32px; --ta-s-10: 40px; --ta-s-12: 48px; --ta-s-16: 64px; --ta-s-20: 80px; --ta-s-24: 96px; --ta-s-32: 128px;
  --ta-r-xs: 4px; --ta-r-sm: 6px; --ta-r-md: 10px; --ta-r-lg: 16px; --ta-r-xl: 20px;
  --ta-shadow-1: 0 1px 2px rgba(31, 27, 22, .06);
  --ta-shadow-2: 0 8px 24px rgba(31, 27, 22, .08);
  --ta-shadow-3: 0 24px 64px rgba(31, 27, 22, .12);
  --ta-ease: cubic-bezier(0.22, 1, 0.36, 1); --ta-dur-1: 150ms; --ta-dur-2: 200ms; --ta-dur-3: 400ms; --ta-rise: 12px;

  /* Bootstrap 5.3 mapping (app.css loads after bootstrap.min.css, so these win) */
  --bs-body-bg: var(--ta-paper);
  --bs-body-color: var(--ta-ink);
  --bs-body-font-family: var(--ta-font-sans);
  --bs-emphasis-color: var(--ta-ink);
  --bs-secondary-color: var(--ta-ink-2);
  --bs-tertiary-color: var(--ta-ink-3);
  --bs-secondary-bg: var(--ta-raised);
  --bs-tertiary-bg: var(--ta-raised);
  --bs-border-color: rgba(31, 27, 22, .12);
  --bs-border-color-translucent: rgba(31, 27, 22, .10);
  --bs-link-color: var(--ta-accent); --bs-link-color-rgb: 176, 67, 29;
  --bs-link-hover-color: var(--ta-accent-hover); --bs-link-hover-color-rgb: 146, 54, 20;
  --bs-focus-ring-color: var(--ta-focus);
  --bs-border-radius: var(--ta-r-md); --bs-border-radius-sm: var(--ta-r-sm); --bs-border-radius-lg: var(--ta-r-lg);
  --bs-box-shadow-sm: var(--ta-shadow-1);
}
```

`.text-body-secondary` then renders ink-2 and `.text-body-tertiary` ink-3 without template changes.

---

## A4.3 Page-by-page specs

Conventions for all pages:
- Background `--ta-paper`. Cards on paper. No full-bleed colour bands except the landing hero art and the footer.
- Buttons (A4.3.0) and form controls (A4.3.4) are styled globally in `app.css`.
- A page has at most one primary (accent) button visible at a time.

### A4.3.0 Global components (in `app.css`, U1)

**Buttons.** Override Bootstrap component variables, keep the classes:
- `.btn` : `min-height: 44px; padding: 10px 18px; border-radius: var(--ta-r-md); font-weight: 500;` `.btn-sm`: 36px, 6px 12px, radius 8px. `.btn-lg`: 48px, 12px 22px.
- `.btn-primary`: `--bs-btn-bg/border-color: var(--ta-accent)`, hover/active `var(--ta-accent-hover)`, color `#fff`, `--bs-btn-focus-shadow-rgb: 176,67,29`.
- `.btn-outline-primary`, `.btn-outline-secondary`, `.btn-light`, `.btn-outline-light`: all become the **quiet** button: background `--ta-card`, border `1px solid var(--ta-line-strong)`, color `--ta-ink`; hover background `--ta-raised`. (`btn-outline-light` was white-on-blue in the old header; the new header is light.)
- `.btn-outline-danger`, `.btn-danger`: quiet button with `--ta-danger-ink` text and border; hover `--ta-danger-wash`. Filled danger only in the delete modal confirm (`.modal .btn-danger`: background `--ta-danger-ink`, white text, 8.44:1).
- `.btn-success` is no longer used (wizard submit becomes `btn-primary`, U5). Keep a quiet fallback style anyway.
- Press: `transform: scale(.98)` on `:active`, `var(--ta-dur-1)`.
- `:focus-visible` on `.btn, .nav-link, a, .stepper-btn, summary`: `outline: 2px solid var(--ta-accent); outline-offset: 2px; box-shadow: none;`.

**Badges.** `.badge`: `font-size: var(--ta-fs-12); line-height: 16px; font-weight: 500; padding: 2px 8px; border-radius: var(--ta-r-sm); white-space: normal; text-align: start;`. Remap Bootstrap backgrounds (Bootstrap uses `!important`, so these must too):

```css
.text-bg-success   { color: var(--ta-ok-ink) !important;      background-color: var(--ta-ok-wash) !important; }
.text-bg-info      { color: var(--ta-info-ink) !important;    background-color: var(--ta-info-wash) !important; }
.text-bg-warning   { color: var(--ta-warn-ink) !important;    background-color: var(--ta-warn-wash) !important; }
.text-bg-danger    { color: var(--ta-danger-ink) !important;  background-color: var(--ta-danger-wash) !important; }
.text-bg-secondary,
.text-bg-light     { color: var(--ta-neutral-ink) !important; background-color: var(--ta-neutral-wash) !important; }
.text-bg-primary   { color: var(--ta-accent-ink) !important;  background-color: var(--ta-accent-wash) !important; } /* "Most favourable" */
.badge.border      { border-color: var(--ta-line) !important; }
```

**Alerts as notes.** `.alert` becomes a calm note: background `--ta-card`, `border: 1px solid var(--ta-line)`, `border-inline-start: 3px solid <ink>`, radius 10, padding 12px 16px, text `--ta-ink`, icon in `<ink>`. Variants set `<ink>` only: `alert-warning` warn-ink, `alert-danger` danger-ink, `alert-info` info-ink, `alert-success` ok-ink, `alert-secondary` neutral-ink. No yellow or red boxes. `.alert .btn` keeps quiet style.

**Cards.** `.card`, `.section-card`: background `--ta-card`, border `1px solid var(--ta-line)`, radius 16, `--ta-shadow-1`. `.card-header`: transparent background, hairline bottom, padding 16px 20px. `.list-group-item`: transparent background, hairline separators.

**Section title.** `.section-title`: `display: flex; align-items: center; gap: var(--ta-s-2); font-size: var(--ta-fs-18); font-weight: 500; margin-bottom: var(--ta-s-3);` icon `--ta-ink-2` 16px (was blue).

**Tables.** `.table`: `--bs-table-bg: transparent; --bs-table-border-color: var(--ta-line); font-variant-numeric: tabular-nums;` `thead th`: `font-size: var(--ta-fs-12); font-weight: 500; color: var(--ta-ink-3); background: var(--ta-raised);` sentence case (as today). Rows min height 40px, `td` padding 10px 12px. Row hover background `--ta-raised` on `.flight-table` and the restaurant table only.

**Links.** Accent colour, underline offset 3px, underline on hover only inside tables and link chips; always underlined inside body paragraphs. `.link-domain`: mono 12px `--ta-ink-3`. `.link-chip` keeps its structure; gap 6px.

**Code chip** (new utility, used for IATA codes): `.ta-code { font-family: var(--ta-font-mono); font-size: var(--ta-fs-12); font-weight: 500; color: var(--ta-ink); background: var(--ta-raised); border-radius: var(--ta-r-xs); padding: 2px 6px; }`. This replaces "destination glyphs": airport codes on baggage tags are real travel material and never clip-art.

**Kicker** (new utility): `.ta-kicker { font-family: var(--ta-font-mono); font-size: var(--ta-fs-12); color: var(--ta-ink-3); margin-bottom: var(--ta-s-1); }` Sentence case text, e.g. "Step 2 of 6".

**The route line (signature), CSS utilities:**

```css
/* horizontal dotted rule: 1px dots every 8px */
.ta-route-rule { height: 2px; background-image: radial-gradient(circle, var(--ta-ink-3) 1px, transparent 1.25px);
  background-size: 8px 2px; background-repeat: repeat-x; background-position: 0 50%; }
/* vertical dotted line used by every timeline: add this one line to the :root block of A4.2.10 */
:root { --ta-route-v: radial-gradient(circle, var(--ta-ink-3) 1px, transparent 1.25px) 0 0 / 2px 8px repeat-y; }
```

**Timelines (every `.timeline`: visa timeline, checklist "Before you go", itinerary day items).** Keep the markup. Restyle:
- `ul.timeline`: `position: relative; list-style: none; margin: 0; padding-inline-start: 28px; border: 0;`
- `ul.timeline::before`: the vertical dotted route, `content: ""; position: absolute; inset-block: 8px 8px; inset-inline-start: 7px; width: 2px; background: var(--ta-route-v);`
- `li::before` (the stop): `width: 14px; height: 14px; border-radius: 50%; inset-inline-start: -28px; top: 4px; background: var(--ta-card); border: 2px solid var(--ta-ink-3);`
- First stop filled `--ta-ink`; last stop is the destination ring: `border-color: var(--ta-accent)` with a 4px accent dot inside (`box-shadow: inset 0 0 0 3px var(--ta-card), inset 0 0 0 7px var(--ta-accent)`).
- `.is-overdue::before`: filled `--ta-danger-ink`, white 2px ring.
- `.time-label`: mono 13px, `--ta-ink`, weight 500 (was blue).
- `li` padding-bottom 20px; last 0.

**Progress bars** (comfort, value, budget, row bars): `.progress`: height 6px (budget main bar 12px), radius 999px is a pill: use radius `var(--ta-r-xs)`, track `--ta-raised`. `.progress-bar` fill `--ta-bar-ink`; `.bg-success` inside `.progress` → `--ta-bar-ok`, `.bg-warning` → `--ta-bar-warn`, `.bg-danger` → `--ta-bar-danger`, `.bg-secondary` → `--ta-bar-neutral` (all `!important` because Bootstrap utilities are). **Remove** `.progress-bar { transition: width .4s ease }` and every `progress-bar-striped progress-bar-animated` use.

**Modal (delete).** Card colours, radius 20, `--ta-shadow-3`, backdrop `rgba(31,27,22,.4)`. Body copy unchanged.

**Skip link.** Keep; style it as a primary button when focused, `inset-inline-start: 8px; top: 8px`.

### A4.3.1 Layout chrome: navbar and footer (`layout.html`, U3)

**Navbar** (64px, paper background, hairline bottom `--ta-line`, not sticky):
- Remove `navbar-dark` and the gradient. Class becomes `navbar navbar-expand-md ta-navbar` (keep `ta-navbar`).
- Brand: inline route mark (A4.4.2, 20px, ink with accent ring) + "TravelAgent" 17px / weight 500 / ink. Replace `<i class="bi bi-airplane-engines-fill ...">` with `<th:block th:replace="~{fragments/art :: mark}"></th:block>`. Remove `fw-semibold` from the brand.
- Links "Plan a trip", "Privacy", "Disclaimer": 14px, ink-2, hover ink. Style `.nav-link[aria-current="page"]` (ink + 2px accent underline 6px below the text) for later use, but do not add `aria-current` now: Thymeleaf 3.1 does not expose the request URI by default and this amendment adds no controller code.
- "Plan a trip" stays a nav link (the landing has its own primary button; one accent per screen).
- Sign out: `btn btn-sm` quiet style.
- Toggler: Bootstrap light toggler (dark lines), 44x44 touch area, focus ring per A4.3.0.

**Footer** (`ta-footer`): band `--ta-sunk`, text `--ta-ink-2` (not ink-3: contrast), 14/20.
- At the top of the footer a full-width `.ta-route-rule` (2px dotted route) inside the container, ending at the inline-end with an 8px accent ring (`::after` on the rule). This is the signature closing every page.
- Content unchanged: the "Informational only" paragraph (icon `bi-shield-exclamation` ink-2) and the Privacy · Disclaimer links. Padding 32px top, 40px bottom.

### A4.3.2 Landing hero (`index.html`, U4): the strongest moment

**One sentence:** an airline route map of the eastern Mediterranean engraved in one ink on passport paper, at first light, with a single dotted arc from Beirut to Paris; the real visa checklist rises from the bottom.

**Structure** (replace the current `section.hero` content; keep the `deleted` / `deleteFailed` alerts and their texts at the top of the hero container):

```html
<section class="ta-hero" aria-labelledby="hero-title">
  <div class="ta-hero-art" th:replace="~{fragments/art :: hero}"></div>   <!-- decorative, aria-hidden -->
  <div class="container ta-hero-inner">
    <!-- existing th:if deleted / deleteFailed alerts, unchanged text -->
    <div class="ta-hero-copy">
      <h1 id="hero-title" class="ta-hero-title">From visa papers to the last dinner, one plan for the whole trip</h1>
      <p class="ta-hero-sub">Tell TravelAgent who is travelling, where and when. It checks entry rules for every passport,
        compares flights and stays, sketches each day, finds food that fits your diet and adds up the cost,
        with links to the official sources.</p>
      <div class="ta-hero-actions">
        <a class="btn btn-primary btn-lg" th:href="@{/plan/new}">Plan a trip</a>
        <a class="btn btn-lg ta-btn-quiet" href="#what-you-get">See what you get</a>
      </div>
      <p class="ta-hero-note"><i class="bi bi-shield-lock" aria-hidden="true"></i>Self-hosted AI. Traveler names stay on this server.</p>
    </div>
  </div>
  <figure class="container ta-preview-wrap"> ... A4.3.2b ... </figure>
</section>
```

Copy notes: no "AI agents team" hype; the sub says what happens with the product's own nouns. The note line is true per `privacy.html` ("never sent to the planning service or to the AI model", self-hosted model). The old `bi-compass` CTA icon is dropped (a text-only primary button reads cleaner).

**Layout:**
- Desktop (>= 992): hero `min-height: 720px`, `position: relative; overflow: hidden; background: var(--ta-paper)`. The art is absolutely positioned `inset: 0`, `z-index: 0`. Copy column `max-width: 34rem`, `padding-top: 96px` from the navbar, left (inline-start) aligned. Headline 64px serif ink; sub 18/28 ink-2, `max-width: 36rem`, 16px below; actions 32px below (gap 12px); note 16px below, 14px ink-3 with icon ink-3.
- Tablet (768 to 991): same, headline about 48px, copy max 30rem, art stays behind but the graticule fade starts at 50% width.
- Mobile (375): copy first with `padding-top: 48px`, headline 36px / 1.08, then the art as a band `height: 240px` (the SVG uses `preserveAspectRatio="xMaxYMid slice"` so the arc and BEY/CDG stay visible), then the preview overlapping the band bottom by 64px. Buttons stack full width (primary first). No horizontal scroll.

**A4.3.2b The product preview (code-built, plausible Lebanon to France data).**

A window that looks like the real plan page, rising from the bottom of the hero and overlapping the next section:
- `figure.ta-preview-wrap`: `margin-top: -120px` relative to the hero bottom on desktop (`position: relative; z-index: 1`), `max-width: 1080px`.
- `.ta-preview`: card background, radius 20, `1px solid var(--ta-line)`, `--ta-shadow-3`, `overflow: hidden`.
- Top strip `.ta-preview-tabs` (instead of fake browser dots): the real plan tab labels in a row, 13px ink-2, "Visa" active (ink + 2px accent underline): Overview, Visa, Flights, Hotels, Itinerary, Food, Budget, Checklist. On mobile only the first four show (overflow hidden, fade mask at the inline end).
- Body grid (>= 992: `grid-template-columns: 1.4fr 1fr; gap: 24px; padding: 24px`; mobile: one column, padding 16, only the left column plus the boarding pass):
  - **Left: "Entry at a glance" visa page** (same classes and look as A4.3.10 so the preview is literally the product): heading "Entry at a glance" with `bi-passport`; row "Rania K." + stamp badge `entry-badge entry-visa` "Embassy visa" + "Schengen short stay (C)"; origin line: neutral badge "Curated from the official source", link-like text `france-visas.gouv.fr` (mono, **not** an `<a>`), "Checked 10 Nov 2026".
  - Below it "Documents checklist" (6 rows, non-interactive: a `span.ta-fakebox` square instead of `<input>` so nothing in the preview takes focus): 
    1. Passport valid 3 months after you leave the Schengen area, issued in the last 10 years, 2 blank pages · `doc-status-required` "Required" (box ticked)
    2. Schengen visa application form, signed · Required (ticked)
    3. Two recent photos, 35 x 45 mm · Required
    4. Travel medical insurance, at least EUR 30,000 cover · Required
    5. Bank statements for the last 3 months · `doc-status-likely` "Likely"
    6. Hotel reservation covering the whole stay · Likely
  - **Right: "Visa timeline"** as a 3-stop route (signature timeline styles): `12 Nov 2026` Earliest date you can apply; `28 Mar 2027` Book the biometrics appointment at TLScontact, Beirut (badge "Likely channel (not confirmed)" neutral); `27 Apr 2027` Latest date you can apply (destination ring). Then a fee line "Visa fee EUR 90 per adult" (tabular).
  - **Right, below: a mini boarding pass** (same component as A4.3.11, small): `BEY` → plane → `CDG` in mono 20/500, "Middle East Airlines · non-stop · est. 4h 50m", "from USD 540 per person" 20/500 tabular, badge "Unverified" (warn). Tear line with notches; stub text "12 May 2027 · 1 adult · Economy".
- Caption (`figcaption.ta-preview-caption`, visible, 14px ink-3, above the window on mobile and at the window's bottom-start on desktop): "Example plan: Beirut to Paris, 12 to 22 May 2027. Figures are illustrative; your plan links to the official sources."
- Accessibility: the window content is `aria-hidden="true"`; the `figcaption` gives the meaning. No links, inputs or buttons inside the preview. All text is real HTML (sharp, translatable).
- Honesty: dates, fee (EUR 90, Schengen adult fee), insurance minimum (EUR 30,000), 15-day latest and 6-month earliest application windows, photo size and passport rules match the Visa Code facts used in `PLAN_AMENDMENT_VISA.md`. TLScontact Beirut is shown as "Likely channel (not confirmed)", which is how the app itself labels an unconfirmed channel.

### A4.3.3 "What you get" (`index.html`, U4)

Replace the four equal feature cards (a slop sign) with a two-column editorial list:
- Section `id="what-you-get"`, `padding-block: 160px 96px` on desktop (the first 120px is under the overlapping preview), `48px 64px` on mobile after the preview.
- Left column (>= 992, 4/12): `h2` "What you get" 32px serif; under it 16/24 ink-2: "One trip file you can print, export or delete. Every claim has a source or a label that says it needs checking."
- Right column (8/12): a list `ul.ta-gets` of four rows, hairline between rows, each row `grid-template-columns: 20px 1fr; gap: 16px; padding-block: 20px`:
  1. `bi-passport` · **Visa guidance** · keep current text ("Per traveler, based on every nationality and your residence, with official sources and a step-by-step application guide.")
  2. `bi-airplane` · **Flights and hotels** · keep current text.
  3. `bi-map` · **Itinerary and food** · keep current text.
  4. `bi-piggy-bank` → `bi-wallet2` · **Budget and checklist** · keep current text.
  Title 16/22 500 ink; text 14/20 ink-2. Icons 20px ink-2. No hover lift.
- **"Please read" note** below the list (same column, 32px below): keep `role="note"`, both paragraphs and the Privacy link exactly; restyle per A4.3.0 notes (warn ink rule). Change the wrapper class from `alert alert-warning mt-5` to `alert alert-warning ta-note mt-4` (append only).

### A4.3.4 Wizard (`wizard.html`, `fragments/traveler-row.html`, `fragments/prior-visa-row.html`; CSS in `wizard.css`; U5)

**Page header.** `h1` "Plan your trip" (text unchanged, test asserts it) 32px serif. The capability badge ("Live prices" / "Estimates and links") becomes a neutral badge (no green): change `text-bg-success` to `text-bg-light border` on the "Live prices" span; icons stay. Page `max-width: 52rem` centred (`.container` + inner wrapper `div.ta-narrow`).

**Stepper as a dotted route** (markup unchanged: `ol.stepper > li.stepper-item > button.stepper-btn > span.stepper-num + span.stepper-label`; `wizard.js` already toggles `is-active`, `is-done`, `aria-current="step"`):
- `ol.stepper`: `display: flex; gap: 0; margin: 0 0 24px;` (shown only with `html.js`, as today).
- Each `li.stepper-item`: `flex: 1 1 0; position: relative;`. The connector is `li.stepper-item + li.stepper-item::before`: `content: ""; position: absolute; top: 13px; inset-inline-start: -50%; width: 100%; height: 2px;` dotted route background (`.ta-route-rule` values) in `--ta-ink-3`; when the previous step is done (`li:has(> .is-done) + li::before`) the dots are `--ta-ink`. `:has()` is supported by current evergreen browsers; without it the line just stays grey (acceptable).
- `.stepper-num`: 28px circle, mono 12px 500. Upcoming: `--ta-card` fill, `1px solid var(--ta-line-strong)`, ink-3 text. Active: `--ta-card` fill, `2px solid var(--ta-accent)`, accent text (the destination ring of the current leg). Done: `--ta-ink` fill, paper text; the number stays (no icon swap, no JS change). `position: relative; z-index: 1` so it sits over the line.
- `.stepper-label`: 12/16, ink-3; active ink 500; done ink-2. Below 576px hide labels of non-active steps only: `.stepper-btn:not(.is-active) .stepper-label { display: none }`; the active label shows with `overflow: visible; max-width: none; white-space: nowrap`, and on the first and last item it aligns to start / end (`li:first-child .stepper-label { align-self: flex-start }` etc.).
- `#wizard-progress` (`.stepper-progress`): keep the element and its ARIA for screen readers but hide it visually with the `.visually-hidden` declarations in CSS (do not remove; `wizard.js` updates it).

**Step card** (`section.wizard-step`): card background, radius 16, hairline, `--ta-shadow-1`, padding 24 (mobile 16 + 4 = 20). Above each `h2` add a static kicker `<p class="ta-kicker">Step 1 of 6</p>` ... `Step 6 of 6` (plain HTML, no JS; `buildReview()` reads `h2` only, so it is unaffected). `h2.h4` 22/28 500. The intro paragraph under `h2` 14/20 ink-2, `max-width: 60ch`.

**Form controls** (global in `app.css` so login uses them too):
- `.form-label`: 14/20 500 ink, margin-bottom 6px. Required `*` (`span.text-danger`) colour `--ta-danger-ink`.
- `.form-control, .form-select`: `min-height: 44px; border: 1px solid var(--ta-line-strong); border-radius: var(--ta-r-md); background-color: var(--ta-card); color: var(--ta-ink); padding: 10px 12px;` placeholder `--ta-ink-3`. `.form-control-sm, .form-select-sm`: 36px, radius 8px.
- Focus: `border-color: var(--ta-accent); box-shadow: 0 0 0 3px var(--ta-focus); outline: 0;`
- Invalid (`.is-invalid`): border `--ta-danger-ink`, no background icon (set `background-image: none` and normal padding), `box-shadow` on focus `0 0 0 3px rgba(142,36,50,.2)`. `.invalid-feedback` and `div.text-danger.small` (used for some field errors): 14px `--ta-danger-ink` with a leading `bi-exclamation-circle` drawn through `::before` using the Bootstrap Icons font (`font-family: bootstrap-icons; content: "<codepoint>"`; take the codepoint for `exclamation-circle` from `bootstrap-icons.css` in the WebJar, do not guess).
- `.form-text`: 13/18 ink-3.
- `.form-check-input`: 20px, radius `--ta-r-xs` (checkbox) / 50% (radio), border `--ta-line-strong`; checked: background and border `--ta-accent` (Bootstrap's white check SVG is a `data:` URI and stays, allowed by `img-src data:`); focus ring per inputs.
- Date inputs keep the native picker.

**Choice chips.** The checkbox groups (Budget covers, Dietary needs, Travel styles, Accommodation types, Must have) become toggle chips. Markup: append the class `ta-chips` to each wrapper `div.d-flex.flex-wrap.gap-3` that contains `.form-check` items (5 places). CSS only:
- `.ta-chips { gap: 8px !important; }` `.ta-chips .form-check { padding: 0; margin: 0; position: relative; }`
- `.ta-chips .form-check-input { position: absolute; opacity: 0; width: 1px; height: 1px; }` (still focusable and keyboard-operable).
- `.ta-chips .form-check-label { display: inline-flex; align-items: center; min-height: 36px; padding: 6px 12px; border: 1px solid var(--ta-line-strong); border-radius: 8px; background: var(--ta-card); color: var(--ta-ink); font-size: var(--ta-fs-14); cursor: pointer; }`
- Checked: `.form-check-input:checked + .form-check-label { background: var(--ta-accent-wash); border-color: var(--ta-accent); color: var(--ta-accent-ink); }` plus a leading check glyph via `::before` (Bootstrap Icons `check2`, codepoint from the CSS file).
- Focus: `.form-check-input:focus-visible + .form-check-label { outline: 2px solid var(--ta-accent); outline-offset: 2px; }`
- Single checkboxes (Avoid overnight flights, wheelchair, consent) stay normal checkboxes.

**Segmented controls** (`.btn-group` with `.btn-check`: date mode, budget scope): track `--ta-raised`, radius 10, padding 2px; each label `btn` quiet without border, 40px; checked label (`.btn-check:checked + .btn`): background `--ta-card`, border `1px solid var(--ta-line-strong)`, ink text, `--ta-shadow-1`. Focus per A4.3.0. Icons in the date mode labels stay.

**Traveler row** (`.traveler-row`): remove the 4px blue inline-start border. New look: a **luggage tag**: card background, radius 16, hairline, padding 20; the header row `h3.traveler-title` 16/22 500 with `bi-person-circle` ink-2; to its inline-start a small tag hole: `.traveler-title::before { content: ""; width: 10px; height: 10px; border-radius: 50%; border: 2px solid var(--ta-line-strong); margin-inline-end: 10px; }` (decorative). "Remove" is a quiet danger `btn-sm`. Keep `shadow-sm` class but it resolves to `--ta-shadow-1`.

**Prior visa row** (`.prior-visa-row`): keep the dashed border (it reads as a stamp outline): `border: 1px dashed var(--ta-line-strong) !important; border-radius: var(--ta-r-md); background: var(--ta-raised) !important;` padding 12. Heading "Prior visas and refusals" with `bi-stamp`.

**Preference sub-cards** (Diet, Trip style, Accommodation, Flights, Accessibility): inner cards inside the step card: background `--ta-raised`, no border, no shadow, radius 10 (nested radius), padding 16. Heading 16/22 500 with icon ink-2.

**Review step.** `#review-summary` cards built by `wizard.js` (`.card.mb-3 > .card-body > h3.h6 + dl.row.small`): style them as the **boarding pass summary**: card background with hairline, `dt` 12px ink-3 500, `dd` 14px ink, rows separated by `.ta-route-rule`-style dotted lines (`#review-summary dl > dd { border-bottom: ... }` using the dotted background image at the bottom, `padding-bottom: 8px`). The consent card (`card border-warning`): note style with warn-ink inline-start rule; checkboxes 20px; labels 14/20.

**Wizard nav** (`.wizard-nav`): buttons Back (quiet), Next (primary), Create my plan (primary). In `wizard.html` change the submit button classes from `btn btn-success btn-lg` to `btn btn-primary btn-lg` and drop the `bi-stars` icon (text: "Create my plan", unchanged). Below 768px the nav is sticky: `position: sticky; bottom: 0; background: var(--ta-paper); border-top: 1px solid var(--ta-line); padding-block: 12px; z-index: 5;` (remove the `border-top`/`mt-4` look duplication by CSS only).

**Validation states summary:** error summary `#form-errors` (`alert alert-danger`) uses the danger note style, focusable (`tabindex="-1"` kept), heading "Please check the form" (text asserted by tests). Field errors as above. No success colouring of valid fields.

### A4.3.5 Status / progress page (`status.html`, `status.js`; CSS in `status.css`; U6)

Goal: a flight-progress tracker that is honest about long AI writing.

**Structure** (keep `#status-root` and its three `data-*` attributes exactly; keep ids `overall-progress`, `overall-bar`, `overall-pct`, `overall-label`, `agent-list`, `status-failed`, `status-expired`, `status-slow`, `status-intro`; all existing texts unchanged unless listed):
- Column `max-width: 40rem`, centred, `padding-block: 48px`.
- `.ta-kicker` "Plan in progress"; `h1` "Building your plan" (remove the `bi-stars` icon) 32px serif; intro paragraph (text unchanged) 16/24 ink-2.
- **Flight path** (replaces the striped Bootstrap bar). Markup in `status.html`:

```html
<div class="ta-flightpath" id="overall-progress" role="progressbar" aria-label="Overall progress"
     aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
  <span class="ta-code">Start</span>
  <div class="ta-flightpath-track">
    <div class="ta-flightpath-fill" id="overall-bar"></div>
    <div class="ta-flightpath-plane-rail"><span class="ta-flightpath-plane ta-dir" th:replace="~{fragments/art :: plane}"></span></div>
  </div>
  <span class="ta-code">Plan</span>
</div>
<div class="ta-flightpath-meta"><span id="overall-label">Overall progress</span><span id="overall-pct">0%</span></div>
```

  Use the code chips "Start" and "Plan" (not fake airport codes). Track: 2px dotted route (`--ta-ink-3`), full width between the chips. Fill: 2px solid `--ta-accent` line, `transform-origin: left center` (RTL: right), `transform: scaleX(calc(var(--p, 0) / 100))`. Plane: 16px plane glyph in ink on a rail spanning the track; `transform: translateX(calc(var(--p, 0) * 1%))` on the rail child (the rail has the track width, so percent = track percent), centred on the line. `#overall-pct` mono 13px tabular ink.
- **Route tracker** (`ul#agent-list`, keep id and `aria-live="polite"` and `aria-label`): `status.js` renders legs and stops (A4.3.5b). Initial server markup: one `li` "Waiting for the first update" (keep text) styled ink-3.
- **AI writing note** (new element, hidden by default, placed right after `#agent-list`):

```html
<div class="alert alert-info ta-note mt-4" id="status-ai-writing" role="status" hidden="hidden">
  <h2 class="h6">Some sections are ready. The AI is still writing the rest.</h2>
  <p class="mb-1">The AI model runs on this machine, so writing can take several minutes, longer on a laptop CPU.
    You can leave this page open: it moves on by itself when the plan is ready.</p>
  <p class="mb-0 small">Still writing: <span id="status-ai-list"></span></p>
</div>
```

- Failed, expired, slow and noscript boxes: unchanged texts, note styles (danger, warning, info). "Try again" and "Start a new plan" buttons become `btn btn-sm btn-primary` (one accent visible since the tracker has none when failed).

**A4.3.5b `status.js` rendering rules** (vanilla, `textContent` only, no `innerHTML`, no inline styles except CSSOM `setProperty`):
- `setPct(p)`: clamp 0..100; `barWrap.setAttribute('aria-valuenow', p)`; `barWrap.style.setProperty('--p', String(p))`; `pctLabel.textContent = p + '%'`. Remove `bar.style.width` and the `progress-bar-animated` handling.
- Legs (by `a.name`): Leg 1 "Trip brief": `PLANNER`. Leg 2 "Research, running in parallel": `VISA, FLIGHTS, HOTELS, ITINERARY, DINING, ESSENTIALS` and any unknown name. Leg 3 "Budget and final plan": `BUDGET, SYNTHESIZER`. Render each non-empty leg as `li.ta-leg` containing `p.ta-leg-title` (12px mono ink-3, e.g. "Leg 2 · Research, running in parallel") and `ul.ta-stops`. Order inside a leg follows the server order.
- Stop `li.ta-stop.ta-stop--{status lower-case}`: dot (`span.ta-stop-dot`, `aria-hidden`), `div.ta-stop-body` with label (`a.label || a.name`, 15/22 500) and message (14/20 ink-2, may be empty), and a status text `span.ta-stop-state` (12px, not a coloured pill): Waiting / Working / Done / Problem / Skipped / Links only (keep the existing words from `STATUS_BADGE`). The state text is real text, so screen readers announce it; no extra hidden label is needed.
- Stop dot styles: PENDING ring 2px ink-3 on card; RUNNING accent ring with an outer dashed ring that rotates (A4.5 M5); SUCCEEDED filled ink with a white check (Bootstrap Icons `check` glyph via `::before` font codepoint); FAILED filled danger ink with "!" glyph; SKIPPED dashed ring ink-3; FALLBACK warn-ink ring with the `link-45deg` glyph. State text colours: Working accent-ink, Problem danger-ink, Links only warn-ink, others ink-3.
- The vertical dotted route runs through all stops of all legs (one `::before` on `#agent-list`), like the timelines.
- **AI writing note logic:** after each render, show `#status-ai-writing` when (a) more than 60 s have passed since page load, (b) at least one agent is in a terminal state (`SUCCEEDED, FAILED, SKIPPED, FALLBACK`), and (c) at least one of `ITINERARY, DINING, SYNTHESIZER, HOTELS, FLIGHTS` is `RUNNING`. Fill `#status-ai-list` with the labels of those running agents joined by ", " (`textContent`). Hide it otherwise and when `done`. This derives only from fields the contract already returns; no contract change.
- Keep polling, back-off, the 20-minute stop, the 5-minute "slow" box, the 403/404 "expired" box, redirect on success, focus on the failed box. Keep `'use strict'` and the IIFE.

### A4.3.6 Plan header (`plan.html`, CSS in `plan-shell.css`, U7)

The header is a **ticket**, not a blue gradient:
- `header.plan-header` (keep the class): card background, radius 20, hairline, `--ta-shadow-1`, padding 24 (mobile 20), margin-bottom 16. Text ink (remove the white-on-blue).
- Inside, before the `h1`, add `<p class="ta-kicker">Trip plan</p>`.
- `h1` (same `th:text`) 32px serif, ink (mobile 28px). Keep `class="h3 mb-1"` and override `.plan-header h1` in CSS (no markup risk).
- **Route row** (new, only when flight search params exist):

```html
<p class="ta-route-row" th:if="${plan.flights() != null and plan.flights().searchParams() != null}"
   th:with="sp=${plan.flights().searchParams()}">
  <span class="ta-code" th:text="${sp.originIata()}">BEY</span>
  <span class="ta-route-rule ta-route-row-line ta-dir" aria-hidden="true"></span>
  <span class="ta-code" th:text="${sp.destinationIata()}">CDG</span>
</p>
```

  The line is a flexible dotted route (`flex: 1; max-width: 160px`) with an accent ring at its end (`::after`, 8px). Screen readers hear "BEY CDG"; acceptable, as the dates follow. If both IATA values are null, the row does not render (`th:if` on `sp.originIata() != null` too).
- Dates row and travelers row: 14/20 ink-2 with icons ink-3 (existing markup).
- Actions (`.no-print` group): all `btn btn-sm` quiet (Print view, PDF, Markdown, JSON); "Delete my data" quiet danger. Change `btn-light` and `btn-outline-light` classes to `btn-outline-secondary` and `btn-outline-danger` respectively (no test reads them). On mobile the group wraps under the title with 12px gap; buttons 36px.
- PARTIAL alert below the header: warn note (text unchanged).

### A4.3.7 Plan tabs navigation (`plan.html`, `plan-shell.css`, U7)

- `ul#plan-tabs.nav.nav-tabs.plan-tabs` (unchanged markup, ids, `aria-*`, order): `position: sticky; top: 0; z-index: 1010; background: var(--ta-paper); border-bottom: 1px solid var(--ta-line); margin-bottom: 24px; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none;` Below 768px add an inline-end fade: `mask-image: linear-gradient(to right, #000 85%, transparent)` (RTL: reversed) to signal scroll.
- `.nav-link`: height 48px, padding 0 14px, 14px weight 500, ink-2, no border except `border-bottom: 2px solid transparent`, background transparent, icon 16px ink-3. Hover: ink. Active: ink text, `border-bottom-color: var(--ta-accent)`, icon accent. Focus-visible ring inset (`outline-offset: -2px`).
- Panes (`.plan-pane`): remove the white box, radius and shadow; panes are transparent and their sections are cards. Bootstrap `.fade` uses `var(--ta-dur-2) var(--ta-ease)`.
- After tab switch, the active button scrolls into view: not needed (no JS change); the sticky bar keeps tabs reachable.
- Disclaimer paragraph under the tabs: 13/18 ink-3, `max-width: 72ch`.

### A4.3.8 Overview tab (`plan/overview.html`, `plan/essentials.html`, U7)

Order unchanged: warnings, summary, entry glance (compact), dates + where you stay, highlights, essentials.
- Warnings: note styles from `fmt.severityClass` (`alert-danger`, `alert-warning`, `alert-info`, `alert-secondary`).
- Summary (`div.mb-4` with markdown): add class `ta-lead` (append): 18/28 ink, `max-width: 68ch`; `strong` 600.
- Entry glance compact: A4.3.10 card, compact copy.
- Dates card: figure line (`p.fs-5`) 20/28 500 tabular; the nights badge neutral. Rationale 14/20 ink-2. Alternatives list 14px.
- "Where you stay" table: global table style; the City cell gets nothing extra. Nights column right-aligned via CSS (`td:last-child, th:last-child { text-align: end }` scoped to this table with `.ta-cityplan` appended to `table` class).
- Highlights: icon `bi-signpost-2`; list bullets as 6px rings (`list-style: none; li::before` ring in ink-3, inline-start), 16/24.
- Essentials grid: cards per A4.3.0 (`h4.h6` titles with ink-2 icons); emergency numbers `strong` in mono 16px 500 tabular; insurance "Required for the visa" badge stays warn; "Not required for entry" neutral. Sources line 13px.
- Empty state "No overview is available for this plan.": append `ta-empty` (A4.4.5).

### A4.3.9 Common blocks on every tab

- Section-status banner (`fragments/section-status.html`): warn note, text unchanged.
- AI label header (`fragments/ai-label.html :: header`): `.ai-header` becomes a slim row: warn badge with `bi-pen` + "AI-written, verify" (text unchanged), the notice paragraph 13/18 ink-2 under it. "Rule-based" neutral badge. **Do not touch the `item` fragment markup** (a test asserts `<span class="badge text-bg-warning ai-item-badge">` byte for byte).
- Link chips: Official = ok badge with `bi-patch-check`; "Not an official site" warn; "Unverified" neutral; domain mono ink-3.
- Empty states (`alert alert-secondary` "No ... is available for this plan."): append `ta-empty` to these divs in every tab (overview, visa, flights, hotels, itinerary, food, budget, checklist). A4.4.5.

### A4.3.10 Visa tab (`plan/visa.html`, `fragments/entry-glance.html`, `fragments/visa-fact.html`; CSS in `plan-visa.css`; U8)

Section order is asserted by tests and stays: banner, entry glance, notices, confidence + summary, requirement per traveler, where and how to apply, step by step, visa timeline, documents checklist, processing + fees, funds check, file tips, also listed, official notices, live check, sources, attribution, KB version, disclaimer.

1. **Legal banner** (`.visa-banner`): danger note (3px danger rule, card background), icon `bi-exclamation-octagon` 20px danger ink (drop `fs-3` look via CSS `.visa-banner .bi { font-size: 1.25rem }`), text ink. Text unchanged.
2. **Entry at a glance: the visa page** (`.entry-glance`, both compact and full):
   - Card background `--ta-card`, radius 16, hairline, padding 20. Background art: `background-image: url("img/guilloche.svg"); background-repeat: no-repeat; background-position: right -40px top -40px; background-size: 240px 240px;` (path relative to the CSS file → `/css/img/guilloche.svg`). RTL: `left -40px`. It is a security-print rosette at 7% ink; text never sits on its dense centre because it is offset into the corner.
   - Heading "Entry at a glance" (unchanged) with `bi-passport`.
   - Each `li.entry-row` (unchanged markup and **unchanged indentation of its closing `</li>`**, which a test uses to slice rows): hairline top, padding 12px 0. The first line: traveler name 16/22 500; the **stamp** badge; limit text 14px ink-2; stale badge warn.
   - **Stamp** (`.entry-glance .entry-badge`): `display: inline-flex; align-items: center; padding: 6px 10px; font-size: var(--ta-fs-14); font-weight: 500; border-radius: var(--ta-r-sm); border: 2px solid currentColor; box-shadow: inset 0 0 0 2px <wash>, inset 0 0 0 3px currentColor;` (double rule, like a rubber entry stamp; inset shadows are lines, not glows). Colours per entry class: `entry-free` ok ink/wash, `entry-voa` sea, `entry-evisa` info, `entry-visa` danger, `entry-noadm` white on `--ta-noadm-bg` (border `--ta-noadm-bg`, inner rule white at 60%: `inset 0 0 0 2px var(--ta-noadm-bg), inset 0 0 0 3px rgba(255,255,255,.6)`), `entry-unknown` neutral. At >= 768 the main stamp in each row (`.entry-row > div:first-child > .entry-badge`) is rotated `-2deg` (static, not animated); the nationality chips are never rotated.
   - Origin line (`.entry-origin`) 13px: dataset origin stays grey (`origin-dataset`), official origin neutral badge + link chip + "Checked ..." mono.
   - Nationality chips (`.nat-chip`): raised background, radius 6, padding 2px 8px; `.nat-best`: accent-wash background and `1px solid var(--ta-accent)` instead of the blue outline; "Most favourable" badge `text-bg-primary` → accent wash per A4.3.0. Entry badges inside chips are plain badges (no stamp double rule): `.nat-chip .entry-badge { border: 0; box-shadow: none; }`.
   - Checker line and notes 13px; note icon warn ink.
3. Notices (`.visa-notices`): note styles, compact padding 8px 12px.
4. Confidence row: label 13px ink-2 + badge. Summary: `ta-lead` styling (append class).
5. **Requirement per traveler** table: global table; Requirement badge from `fmt.badge` (danger/ok washes); passport OK icon `bi-check-circle-fill` ok ink, `bi-x-circle-fill` danger ink (override `.text-success`/`.text-danger` inside `main` to the semantic inks).
6. **Where and how to apply**: `dl.row` rows separated by hairlines (`dt` 13px ink-2 500, `dd` 14px ink); unconfirmed-channel note warn; candidates list 13px.
7. **Step by step**: append `ta-steps` to `ol.list-group.list-group-numbered`. CSS: remove list-group borders; each `li` becomes a stop on a vertical dotted route with a 24px numbered ring (Bootstrap's counter `::before` restyled: mono 12px 500, ring `1px solid var(--ta-line-strong)`, card fill, positioned on the route line). Kind badge neutral.
8. **Visa timeline**: signature timeline (A4.3.0). Overdue stop danger; kind badge neutral; "Overdue" danger badge.
9. **Documents checklist**:
   - Intro 13px ink-2, "Clear my ticks" quiet `btn-sm`.
   - Traveler sub-tabs (`.visa-cl-tabs`): same style as plan tabs but 40px tall, count badge neutral mono.
   - Group cards (`.section-card` per group): title 16/22 500.
   - `li.doc-item`: min-height 44px, padding 10px 0, hairline separators. The checkbox `.visa-doc` 20px accent when checked. Ticked row: `background: var(--ta-raised)` (existing `:has` rule, keep), name struck through in ink-3 (existing rule, keep).
   - Status badges: `doc-status-required` outline (danger ink text, `1px solid var(--ta-danger-ink)`, transparent background); `doc-status-likely` warn wash; `doc-status-optional` neutral wash; `doc-status-verify` info wash with the `bi-info-circle` icon (markup unchanged).
   - Detail 14px ink; Tip and Prepare 13px ink-2; fact line per `visa-fact` (origin badge, link chip, date mono, stale/unverified warn).
10. **Processing time**: the range (`p.fs-5`) as the card figure 28/32 500 tabular; sub lines 14px. **Fees** table: amount column `text-nowrap`, tabular, 500.
11. **Funds check**: `dl.row.small` with hairlines; status badge (`funds-status`) per its class; note 13px.
12. File tips, extra items, official notices: list-group rows with hairlines, titles 15/22 500.
13. **Live source check** (`.visa-live`): each `li[data-live-status]` row: link chip, the "Checked live at ..." badge rendered as a mono neutral outline stamp (`.visa-live .badge.text-bg-light { font-family: var(--ta-font-mono); background: transparent !important; border: 1px solid var(--ta-line-strong) !important; }`), status badge (Unchanged ok, Changed warn, Blocked or unreachable warn, Skipped and Not read neutral), detail 13px ink-2.
14. Sources, attribution, KB line, disclaimer: 13px ink-3; the final disclaimer loses `fst-italic` styling via CSS (`.plan-pane .fst-italic { font-style: normal; }` scoped to visa and itinerary text). Copy unchanged (tests assert it).

### A4.3.11 Flights tab (`plan/flights.html`; CSS in `plan-travel.css`; U9)

- Header line: data badge (from `dataBadgeClass`), then the params in 14px ink-2 with IATA codes wrapped as `.ta-code` (append `class="ta-code"` to the two existing `<span th:text="...Iata()">` elements; the texts stay). Research line and disclaimer 13px ink-2.
- **Three picks as boarding passes.** Keep `div.row.g-3.mb-3.flight-picks`, `div.col-12.col-md-4` (test asserts `col-12 col-md-4`) and **`div.card.section-card.h-100.flight-pick` byte for byte** (a test counts `flight-pick"`; do not append classes to it). Additions are inner elements only:
  - Title row (`h3.h6.section-title`): 13px 500 ink-2 with the existing pick icon; it reads like the pass's fare-class line.
  - New route row right after the `h3`, only when params exist (one element per line, so whitespace separates the codes in print):

```html
<div class="pass-route" th:if="${f.searchParams() != null}">
  <span th:text="${f.searchParams().originIata()}">BEY</span>
  <span class="pass-route-line ta-dir" aria-hidden="true"></span>
  <span th:text="${f.searchParams().destinationIata()}">CDG</span>
</div>
```

    Styled mono 24/28 500 ink; the line is a 48px dotted route (no plane glyph, no SVG) ending in an 8px accent ring (`::after`). In the PDF this row prints as "BEY CDG" plain text.
  - Carriers line 14px 500; price (`div.fs-4`) 28/32 500 tabular; range 13px ink-2; basis badges; source line 13px.
  - Comfort/value bars: 6px, fill `--ta-bar-ink`, labels 13px.
  - Facts list 13px with icons ink-3; reasons list 13px ink-2.
  - **Tear line**: append the class `pass-stub` to the actions `div.d-flex.flex-wrap.gap-2` (append only). CSS: `.pass-stub { position: relative; margin-top: 16px; padding-top: 16px; background: radial-gradient(circle, var(--ta-line-strong) 1px, transparent 1.25px) 0 0 / 8px 2px repeat-x; }` and two notches `.pass-stub::before, .pass-stub::after { content: ""; position: absolute; top: -8px; width: 16px; height: 16px; border-radius: 50%; background: var(--ta-paper); border: 1px solid var(--ta-line); }` with `inset-inline-start: calc(-1 * var(--bs-card-spacer-x) - 8px)` and `inset-inline-end: calc(-1 * var(--bs-card-spacer-x) - 8px)` for the second. The card needs `overflow: visible` (default). Buttons in the stub: quiet `btn-sm`.
  - "None" text when no row: 14px ink-3; the card still shows the route row and an empty stub area is not rendered (the stub only exists inside the row branch).
- Summary block: "Summary" 13px 500 + neutral tag; text 16/24.
- **Comparison table** (`.flight-table`, unchanged columns and `class="flight-row"`): global table + sticky first column on scroll: `.flight-table th:first-child, .flight-table td:first-child { position: sticky; inset-inline-start: 0; background: var(--ta-card); z-index: 1; }` (header cell `--ta-raised`). Price cell 500 tabular. "unknown" values ink-3 via `td:empty`? (texts are rendered, so leave as is).
- Legacy segment cards: `.flight-segment` uses a vertical dotted route instead of the blue border: `border: 0; padding-inline-start: 16px; background: var(--ta-route-v) left/2px 8px repeat-y;` (RTL right). `DXB to CDG` line mono 14px 500.
- Price sources (`details.flight-sources`): summary 14px 500 with a chevron (A4.5 M4); observations 13px; outliers struck ink-3; context text normal style (drop italics via CSS).
- Engines and airlines: link chips in a grid (existing), 14px.
- Tips list; route facts footer 13px ink-3.

### A4.3.12 Hotels tab (`plan/hotels.html`, `plan-travel.css`, U9)

- AI header and data-source badge (Live Amadeus test data ok wash; Estimates neutral).
- City stays (`details.card.section-card`, open by default): `summary.card-header`: 48px tall, flex, city 18/24 500 ink with `bi-geo-alt` ink-3, dates 14px mono ink-2 (the text already includes nights), and a chevron at inline-end (`summary::after` with Bootstrap Icons `chevron-down` codepoint; rotates on `[open]`). Remove the default marker (`summary { list-style: none } summary::-webkit-details-marker { display: none }`).
- Recommendation cards (inner `.card.h-100` inside `.col-md-6`): nested radius 10, background `--ta-raised`, no border, no shadow, padding 16. Name 16/22 500; stars `--ta-star` (override `.text-warning` inside `.plan-pane` hotels only: `#tab-hotels .bi-star-fill { color: var(--ta-star) !important; }`); meta 13px ink-2; price 20/28 500 tabular ("/ night" 14px ink-2 via the same span; leave text); badges; why 14px; amenities neutral chips; links stacked.
- "Search more in this city": 13px 500 + link chips.

### A4.3.13 Itinerary tab (`plan/itinerary.html`; CSS in `plan-days.css`; U10)

Day cards with the route line:
- Info note (opening hours) as info note, compact.
- `.day-card`: card; `card-header` row: `.day-badge` becomes a ticket stub: `background: var(--ta-ink); color: var(--ta-card); font-family: var(--ta-font-mono); font-size: var(--ta-fs-12); font-weight: 500; border-radius: var(--ta-r-sm); padding: 4px 8px;` (ink, not accent: ten day badges must not flood the screen with accent). Date 16/22 500; city 14px ink-2; theme 14px ink-2 at inline-end. In the markup change the theme span's `fst-italic` to `text-body-secondary` (no test reads it).
- Items: the signature timeline. `time-label` mono 13px ink 500; time-of-day neutral badge; title 16/22 500; description 14/20; place line 13px ink-2 with map link chip; duration and cost 13px with icons ink-3, cost tabular; opening hours hint 13px with "(verify before you go)" ink-3 not italic (`em` → CSS `font-style: normal`); accessibility note info ink.
- **Transport to next** (`div` with `bi-arrow-down`): rendered as a leg label sitting on the route between stops: 13px ink-2, `padding: 4px 8px; background: var(--ta-paper); border-radius: var(--ta-r-sm); display: inline-flex; margin-block: 8px 0; margin-inline-start: -8px` so it visually interrupts the dotted line like a leg annotation. Text unchanged.
- "Where to eat" block: hairline top, title 13px 500 with `bi-cup-hot` ink-3, list 13px.
- Empty state "No day-by-day plan could be built...": `ta-empty`.
- Getting around and attribution: 14px and 13px.

### A4.3.14 Food tab (`plan/food.html`, `plan-days.css`, U10)

- AI header; allergy alert → warn note (text unchanged, `strong` kept).
- Diet summary `ta-lead` (append class); food cost 14px tabular.
- City filter: label 13px 500, `form-select-sm` 36px, `w-auto` kept.
- Restaurant table: global table + row hover; name 15px 500; cuisine 13px ink-2; notes 13px normal style (drop italics via CSS); diet tags neutral chips; diet confidence badge from `fmt.badge`; links stacked.
- Phrases card: phrase 15px 500 ink, translation 14px ink-2, rows separated by hairlines (`li` padding 8px 0, remove bullets).
- Tips card; attribution 13px ink-3.

### A4.3.15 Budget tab (`plan/budget.html`, `plan-days.css`, U10): one main block with hierarchy

Replace the three equal stat cards with **one summary card** that holds the hierarchy and the main progress. Keep every text, condition and class the tests read (`budget-incomplete`, `status-badge` immediately followed by the `fmt.badge` class, `progress-bar` + `bg-*` classappend exactly as today, "Share of budget used" texts, "Left over"/"Over budget by"/"Difference so far (not a saving)").

```html
<div class="card section-card mb-4 ta-budget">           <!-- replaces div.row.g-3.mb-4 with three cards -->
  <div class="card-body">
    <div class="ta-budget-grid">
      <div class="ta-budget-main">
        <div class="small text-body-secondary">Estimated (in your budget scope)</div>
        <div class="ta-figure-xl" th:text="${fmt.money(b.totalInScope())}">USD 7,480</div>
        <div class="small text-body-secondary" th:text="'All items: ' + ${fmt.money(b.totalEstimated())}">All items</div>
      </div>
      <dl class="ta-budget-side">
        <div><dt class="small text-body-secondary">Your budget</dt>
             <dd class="ta-figure" th:text="${fmt.money(b.budgetTotal())}">USD 9,000</dd>
             <dd class="small text-body-secondary" th:if="..." th:text="...">Total · 2 travelers</dd></div>
        <div><dt class="small text-body-secondary" th:text="${b.status() == 'OVER'} ? 'Over budget by' : (${ai.isIncomplete(b)} ? 'Difference so far (not a saving)' : 'Left over')">Left over</dt>
             <dd class="ta-figure" th:text="${fmt.money(b.difference())}">USD 1,520</dd>
             <dd><span class="badge status-badge" th:if="${b.status() != null}" th:classappend="${fmt.badge(b.status())}" th:text="${fmt.label(b.status())}">Under</span></dd></div>
      </dl>
    </div>
    <!-- the existing "Share of budget used" block moves here unchanged (label row + div.progress.pct-bar + div.progress-bar) -->
  </div>
</div>
```

(The `th:if`/`th:text` expressions marked `...` are copied unchanged from today's cards.)
- `.ta-figure-xl`: 40px / 44 500 tabular ink (mobile 32px). This is the one key figure; it stays ink, not accent.
- `.ta-figure`: 22/28 500 tabular.
- Grid: >= 768 `grid-template-columns: 1.4fr 1fr; gap: 24px;` the side list has a hairline inline-start border and 24px padding; mobile stacks with a hairline between.
- Main progress inside the card: 12px tall, track raised, fill by status class (A4.3.0 mapping: OVER danger, WITHIN warn, UNDER ok, other neutral), label row 13px with the percentage mono tabular. No extra 100% marker (the full bar is the budget). Keep `aria-*`.
- Incomplete alert (`.budget-incomplete`) stays above the card as a warn note.
- **Breakdown table**: global table; amount column right-aligned tabular 500; out-of-scope rows ink-3 (existing `text-body-secondary`). Add a **share bar** under each description: `<div class="progress ta-rowbar" aria-hidden="true"><div class="progress-bar" th:attr="data-pct=${fmt.percent(l.amount(), b.totalEstimated())}"></div></div>` rendered only when both amounts are non-null (`th:if`). `plan.js` already sets widths from `data-pct`. 4px tall, fill `--ta-bar-ink` (one series, no rainbow). It must not carry any `bg-*` class (a test greps `class="progress-bar [^"]*bg-success`). U10 must confirm `Fmt.percent` accepts two `Money` values as it does for the main bar; if it does not, drop the row bars rather than adding Java code.
- FX rates and savings cards; note line 13px ink-3.

### A4.3.16 Checklist tab (`plan/checklist.html`, `plan-days.css`, U10)

- "Before you go": signature timeline (dates mono), overdue danger stop, category neutral badge, "For:" 13px ink-2.
- Packing list: cards in the grid; each item a 44px row with a 20px checkbox (accent when checked) and the struck-through ticked style (existing `.doc-check:has(input:checked) .doc-name`). Title 16/22 500 with no icon.
- Documents to carry: list with ring bullets (as highlights).
- Empty "No dated tasks were generated." 14px ink-3.

### A4.3.17 Essentials

Essentials render inside the overview tab (A4.3.8); there is no separate essentials tab. Same card grid rules.

### A4.3.18 Disclaimer, privacy, login, error (U3)

- **Disclaimer / privacy** (reading pages): content column `max-width: 42rem` (keep `.row > .col-lg-8`, add `ta-reading` to the column div), `h1` 32px serif with a `.ta-kicker` above ("Legal" / "Your data"), `h2.h5` 18/24 500 with 32px top margin, body 16/26, `strong` 600, `em` normal style + 500. Disclaimer warning alert → warn note. No illustration.
- **Login**: centred card (`col-md-6 col-lg-4` kept), route mark 32px above the `h1` "Sign in" (24px sans 500, not serif: it is a form), inputs per A4.3.4, full-width primary button. Error / logout alerts as notes.
- **Error page**: replace the `display-1` cloud icon with the empty-route illustration as `<img th:src="@{/css/img/empty-route.svg}" width="160" height="64" alt="" class="ta-empty-art">` (decorative, empty alt). "Error 404" as mono 13px ink-3 kicker; title 28px serif; message 16/24 ink-2 (texts and `th:` expressions unchanged); reference `code` mono 12px raised chip; button "Back to start" primary (icon `bi-house` kept).

### A4.3.19 Footer

See A4.3.1. Same on every page using `layout.html`. The print view has no footer (own template).

---

## A4.4 Illustration set

All art is hand-authored vector. **Rules for every SVG** (inline or file):
- No `style` attribute and no `<style>` element (the CSP tests reject both); use presentation attributes (`fill`, `stroke`, `stroke-width`, `stroke-dasharray`, `stroke-linecap`, `opacity`) or `class` names styled in `app.css` (inline SVG only).
- No `<script>`, no event attributes, no `<foreignObject>`, no external `href`/`xlink:href`, no raster `<image>`.
- Decorative art: `aria-hidden="true" focusable="false"` on inline SVG, `alt=""` on `<img>`.
- Ids are prefixed `ta-` and unique per page.
- Inline art lives in a new fragment file `templates/fragments/art.html` (fragments `hero`, `mark`, `plane`). File art lives in `static/css/img/` (public via `/css/**` even with auth on; no SecurityConfig change). **[APPROVAL]** A4.10-1.
- **Never inside `plan/*` fragments or `entry-glance.html`**, which also feed the PDF (openhtmltopdf here has no SVG support). Art on the plan page comes only from `app.css` backgrounds and pseudo-elements, which the print view and PDF never load.

### A4.4.1 Hero scene (`fragments/art.html :: hero`, inline)

Palette: paper `#F7F3EC`, horizon `#F1E2D2`, ink `#1F1B16` at low opacity, ink-3 `#6F6558` for codes, accent `#B0431D` for the one route and Paris ring.

```
<svg class="ta-hero-svg" viewBox="0 0 1440 720" preserveAspectRatio="xMaxYMid slice" aria-hidden="true" focusable="false">
```

Layers, back to front (coordinates in the 1440x720 viewBox):
1. **Sky.** `<rect width="1440" height="720" fill="url(#ta-hero-sky)"/>` with a vertical `linearGradient id="ta-hero-sky"` (x1=0 y1=0 x2=0 y2=1): stop 0 `#F7F3EC`, stop .62 `#F7F3EC`, stop 1 `#F1E2D2`. Window-seat first light near the horizon; the headline area stays plain paper.
2. **Fade mask** `mask id="ta-hero-fade"`: a rect filled with a horizontal `linearGradient id="ta-hero-fade-g"` (x1=0 x2=1): stop 0 black, stop .30 black, stop .55 white, stop 1 white. Layers 3 to 5 sit in `<g mask="url(#ta-hero-fade)">`, so the map fades out under the headline.
3. **Graticule (conic projection, like an airline route map).** Group `fill="none" stroke="#1F1B16" stroke-opacity=".08" stroke-width="1" vector-effect="non-scaling-stroke"`.
   - Parallels: five circles centred at (980, 1900), radii 1300, 1420, 1540, 1660, 1780 (their tops fall at y = 600, 480, 360, 240, 120, so they read as gently curved latitude lines).
   - Meridians: lines from (980, 1900) to (253, 145), (488, 65), (732, 16), (980, 0), (1228, 16), (1472, 65), (1707, 145) (angles -22.5 to +22.5 degrees in 7.5 degree steps).
4. **Guilloche rosette** (passport security print), centred at (1250, 150), group `fill="none" stroke="#1F1B16" stroke-opacity=".07" stroke-width=".6"`: two epitrochoid paths. Path A: x = (R + r) cos t - d cos(((R + r) / r) t), y = (R + r) sin t - d sin(((R + r) / r) t) with R = 80, r = 8, d = 26, t from 0 to 2 pi in 720 steps. Path B: same with d = 20, rotated 4.5 degrees. Generate the `d` strings once with a throwaway script **outside the repository** (round to 1 decimal, `M` then `L` commands, close with `Z`) and paste the result. Each path under 6 KB.
5. **Network routes** (context, neutral): `fill="none" stroke="#1F1B16" stroke-opacity=".18" stroke-width="1.25" stroke-linecap="round" stroke-dasharray="0.1 6"` (round caps on near-zero dashes draw dots):
   - DXB (off canvas) to CDG: `M 1500 700 Q 1150 300 742 250`
   - IST to CDG: `M 1193 410 Q 980 280 742 250`
   - BEY to ATH: `M 1303 552 Q 1200 500 1103 472`
6. **Cities** (outside the mask so they stay crisp): positions follow a simple lon/lat mapping (x = 700 + 17 lon, y = 250 + 20 (49 - lat)): CDG Paris (742, 250), FCO Rome (912, 392), ATH Athens (1103, 472), IST Istanbul (1193, 410), BEY Beirut (1303, 552).
   - Secondary dots FCO, ATH, IST: `circle r="3.5" fill="#1F1B16" fill-opacity=".45"`.
   - BEY origin: `circle r="5" fill="#1F1B16"`.
   - CDG destination: `circle r="8" fill="#F7F3EC" stroke="#B0431D" stroke-width="2"` plus `circle r="3" fill="#B0431D"`.
   - Codes: `<text class="ta-hero-code">` at dot + (12, 4): "CDG", "FCO", "ATH", "IST", "BEY" (CSS: mono 13px, fill `#6F6558`; secondary codes `fill-opacity .7`). These are the only letters in the art; they are airport codes, real map material.
7. **The route** (the signature, the only accent stroke): `<path d="M 1303 552 Q 1060 260 742 250" fill="none" stroke="#B0431D" stroke-width="2" stroke-linecap="round" stroke-dasharray="0.1 8"/>` (a dotted great-circle arc bulging north).
8. **Plane** on the arc at t = 0.45: `<g class="ta-hero-plane" transform="translate(1069 346) rotate(210.8)">` containing the plane glyph (A4.4.3) scaled 1.0 (about 24px long), fill `#1F1B16`. The rotation is the arc tangent at that point, so the nose points along the route toward Paris.
9. Nothing else: no clouds, no sun, no landmarks, no land masses (a hand-guessed coastline would look amateur; the graticule, codes and arcs read as a route map on their own).

Size budget: under 16 KB inline. Mobile: the same SVG in a 240px band; `xMaxYMid slice` keeps BEY, the arc and CDG in view at 375px.

### A4.4.2 Route mark (logo, `fragments/art.html :: mark`, inline, 20x20)

```
<svg class="ta-mark" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false">
  <path d="M3 16 Q 8 3 17 5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-dasharray="0.1 3.2"/>
  <circle cx="3" cy="16" r="2" fill="currentColor"/>
  <circle cx="17" cy="5" r="2.6" fill="none" stroke="#B0431D" stroke-width="1.6"/>
</svg>
```

Origin dot, dotted arc, destination ring. `currentColor` = ink. Used in the navbar (20px), login (32px via `width`/`height` attributes on a second include or CSS `.ta-mark-lg { width: 32px; height: 32px; }`).

### A4.4.3 Plane glyph (`fragments/art.html :: plane`, inline)

Top view airliner pointing along +x, about 24 x 18 units, centred on the origin:

```
<svg class="ta-plane" viewBox="-12 -10 24 20" width="16" height="16" aria-hidden="true" focusable="false">
  <path fill="currentColor" d="M12 0 L4 -1.6 L-1 -9 L-3.4 -9 L0 -1.6 L-6 -1.4 L-8.4 -4.4 L-10 -4.4 L-8.6 0 L-10 4.4 L-8.4 4.4 L-6 1.4 L0 1.6 L-3.4 9 L-1 9 L4 1.6 Z"/>
</svg>
```

In the hero the same `path` is used directly inside the `<g class="ta-hero-plane">` (no nested `<svg>`). On the status page it is the flight-path plane (16px, ink). It carries the `ta-dir` class for future RTL mirroring.

### A4.4.4 Guilloche corner (`static/css/img/guilloche.svg`, 240x240)

`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240" width="240" height="240">` with the two epitrochoid paths from A4.4.1 layer 4, centred at (120, 120), R = 70, r = 7, d = 22 and d = 17 (rotated 5 degrees), `fill="none" stroke="#1F1B16" stroke-opacity=".07" stroke-width=".6"`. Used only by `.entry-glance` (A4.3.10). In an `<img>`/CSS context the SVG cannot read CSS variables, so the colour is hard-coded.

### A4.4.5 Empty route (`static/css/img/empty-route.svg`, 160x64)

A route that has not been flown: origin dot at (12, 48) `r=4 fill="#6F6558"`; dotted arc `M 12 48 Q 50 10 86 22` `stroke="#6F6558" stroke-width="1.5" stroke-linecap="round" stroke-dasharray="0.1 6" fill="none"`; a gap; then a fainter dotted continuation `M 100 26 Q 128 34 146 42` with `stroke-opacity=".4"`; destination ring at (148, 42) `r=6 fill="none" stroke="#6F6558" stroke-width="1.5" stroke-dasharray="2 3"` (dashed ring = not reached). No accent: an empty state is not a moment.

Uses:
- `.ta-empty` (the "No ... is available for this plan." notes): `padding-inline-start: 104px; min-height: 64px; background: var(--ta-card) url("img/empty-route.svg") no-repeat 16px 50% / 80px 32px;` neutral rule. RTL: position `right 16px`.
- Error page `<img>` at 160x64 (A4.3.18).

### A4.4.6 Stamps, passes, tags (CSS only)

- Entry stamp: A4.3.10 (double rule via border + inset shadows, -2deg static tilt at >= 768).
- Boarding pass tear line and notches: A4.3.11.
- Luggage-tag hole on traveler rows: A4.3.4.
- Ticket stub day badge: A4.3.13.
- Airport code chips instead of destination glyphs: `.ta-code` (A4.3.0). **Decision:** no per-destination pictograms; they would be clip-art and cannot cover 199 countries honestly.

### A4.4.7 Accessibility of art

- All of the above is decorative: `aria-hidden="true"` / `alt=""`; no information lives only in art. The hero preview has a visible `figcaption`. The plan header route row exposes the two IATA codes as text.
- Contrast: art lines are decoration (no requirement); the codes in the hero (`#6F6558` on paper, 5.16) pass anyway.
- Windows High Contrast / `forced-colors: active`: add `@media (forced-colors: active) { .ta-hero-art, .entry-glance { background-image: none; } .ta-stop-dot, .timeline > li::before { forced-color-adjust: auto; border-color: CanvasText; } }`.

---

## A4.5 Motion spec

One curve (`--ta-ease`), transform and opacity only, everything inside `@media (prefers-reduced-motion: no-preference) { ... }`. With reduced motion the end state shows immediately.

| Id | Where | What | Duration | Reduced motion |
|---|---|---|---|---|
| M1 | Landing (the one entrance) | `.ta-preview` rises `translateY(12px) → 0` and fades `0 → 1`, delay 120ms; `.ta-hero-plane` fades `0 → 1`, delay 300ms. Only under `html.js` (so no-JS users see it static). Plays once on load. | 480ms / 300ms | Static, fully visible |
| M2 | Plan tabs | Bootstrap `.fade` opacity on pane change | 200ms | None (Bootstrap honours reduced motion too) |
| M3 | Wizard step change | `.wizard-step.is-active` keyframe `opacity 0 → 1; translateY(8px) → 0` | 300ms | None |
| M4 | `details` chevrons (hotels, price sources) | chevron `rotate(0 → 180deg)` on `[open]` | 200ms | Instant |
| M5 | Status, running agent | the dashed outer ring of a RUNNING stop rotates `0 → 360deg`, linear, infinite (a live process, so motion means "working") | 1.6s per turn | Static dashed ring; the "Working" text carries the state |
| M6 | Status flight path | `.ta-flightpath-fill` scaleX and the plane rail translateX transition when `--p` changes | 400ms | Instant |
| M7 | Buttons, chips, rows | background/border/colour on hover; `scale(.98)` on press | 150ms | Colour only, no scale |

Removed: the feature-card hover lift, `.progress-bar` width transition, striped animated bar, the `.spin` class on `bi-arrow-repeat` (replaced by M5; delete the `.spin` rules and keyframes once `status.js` no longer uses them). No parallax, no scroll-triggered motion, no looping decoration.

---

## A4.6 Dark theme decision

**Decision: light theme only in this amendment.** Reasons: the moments (paper, stamps, guilloche, passes) are designed around paper; a good dark version needs its own pass on stamps and washes; and every semantic pair would need a second contrast table. The cost is not "cheap".

Prepared for later at no cost: all colours go through `--ta-*` tokens, Bootstrap colours through `--bs-*` mapping, and no component hard-codes a hex value (except SVG files and `print.css`). A later amendment can add `[data-bs-theme="dark"]` with the warm dark ramp (page `#161513`, card `#1C1A18`, raised `#262421`, ink `#EFE9DE`, ink-2 `#AAA398`, ink-3 `#8A847A`; ink on page 15.1:1). The page stays light when the OS is dark (no `prefers-color-scheme` rule), which is correct for a light-only design. **[APPROVAL]** A4.10-3 only if the user wants dark now.

---

## A4.7 Print and PDF rules (`static/css/print.css`, `templates/plan-print.html`, U11)

1. `print.css` stays plain CSS 2.1-level: no custom properties, no flex, no grid, no `:has()`, no `clamp()`, no transforms, no `<`, `>` or `&` characters anywhere (so no child combinators `a > b`; use descendant selectors).
2. `plan-print.html` keeps its structure: the `<h2>Overview</h2>` ... `<h2>Checklist</h2>` headings stay **without** attributes (a test asserts `<h2>Heading</h2>` exactly). No inline SVG, no `<img>`.
3. Palette update (hex only): `h1, h2` colour `#1F1B16` (was navy); `h2` bottom rule `2px solid #B0431D` (the accent as a single ink line); `th` background `#EFE8DC`; links `#8A3213`; muted `#5B5247`; `.card, .alert, .print-block` border `#D9D1C4`. Body font stays Helvetica (built into openhtmltopdf).
4. Badges in print mirror the semantic washes with hex: ok `#E3F1E6`/`#1D5E3B`, info `#E3EBF7`/`#24508F`, warn `#FAEFCF`/`#6B4A07`, danger `#F9E3E5`/`#8E2432`, neutral `#ECE7DF`/`#4F4940`; `entry-noadm` background `#6E1A26` with `#FFFFFF` text; `doc-status-required` transparent with `#8E2432` border and text. Keep the existing selectors and add the colours.
5. New classes that appear inside shared fragments must print sensibly:
   - `.ta-code`: `font-family: Courier, monospace; font-size: 9pt;`
   - `.pass-route`: `font-family: Courier, monospace; font-size: 11pt; font-weight: bold;` `.pass-route-line { display: none; }` (prints "BEY CDG"; add a space between spans in the markup so the codes do not join).
   - `.pass-stub`: `border-top: 1px dashed #999; margin-top: 4pt; padding-top: 4pt;` (buttons inside are already hidden by `.btn { display: none }`).
   - `.ta-budget-grid`, `.ta-budget-main`, `.ta-budget-side`: block layout; `.ta-figure-xl { font-size: 16pt; font-weight: bold; }` `.ta-figure { font-size: 12pt; font-weight: bold; }` `.ta-budget-side dt, .ta-budget-side dd { margin: 0; }`.
   - `.ta-rowbar, .progress { display: none; }` (no widths without JS).
   - `.ta-empty`: no background image (print.css never declares one); it prints as a bordered note.
   - `.ta-steps`, `.ta-lead`, `.ta-cityplan`: no special rules needed (plain lists/paragraphs/tables).
   - `.ta-kicker`: `font-size: 8.5pt; color: #5B5247;` (only appears on pages outside the PDF, kept for safety).
6. The timeline in print: keep `list-style: none; padding-left: 0`; add `.timeline li { border-left: 2px solid #D9D1C4; padding-left: 8pt; margin-bottom: 4pt; }` and `.timeline li.is-overdue { border-left-color: #8E2432; }` (a plain rule, no dots).
7. The browser print view (non-PDF) also loads Bootstrap; nothing from `app.css` or the plan CSS files reaches it. Do not add the new CSS files to `plan-print.html`.
8. Acceptance: `ExportControllerTest` (PDF content type), `PdfExporterSsrfTest` and `PlanViewControllerTest.printViewExpandsEverySection` pass; a PDF exported from `plan-result.json` and `plan-result-v12.json` opens and shows every section with no missing text (check by `pdftotext` or by opening the file).

---

## A4.8 Implementation plan for Sonnet

General rules for every task:
- Do not rename or remove any existing class, id, `name`, `data-*` attribute, `th:*` expression or visible text unless this amendment says so. Append classes at the **end** of a class list.
- Never add `style=""`, `<style>`, inline scripts or `on*` attributes, also not in SVG.
- Do not change controllers, `PlanViewSupport`, view records (`VisaView`, `FlightView`, `Fmt`), contracts, `SecurityConfig` or `pom.xml`.
- Logical CSS properties only in new rules. 4px grid only.
- After each task: `cd web && ./mvnw -B test` must be green (or show only the pre-existing failures recorded in U0).
- CSS files are split so tasks do not edit the same file:

| File (under `static/css/`) | Owner task | Content |
|---|---|---|
| `app.css` | U1 | Tokens, Bootstrap mapping, base type, buttons, forms, chips, segmented controls, badges, notes, cards, tables, links, code chips, kicker, route utilities, timelines, progress, modal, motion utilities, focus, forced-colors |
| `landing.css` | U4 | Hero, preview, what-you-get |
| `wizard.css` | U5 | Stepper, step cards, traveler/prior-visa rows, review, sticky nav |
| `status.css` | U6 | Flight path, legs, stops, AI note |
| `plan-shell.css` | U7 | Plan header, route row, sticky tabs, panes, overview, essentials, empty states, AI header |
| `plan-visa.css` | U8 | Visa page, stamps, steps, checklist, live check |
| `plan-travel.css` | U9 | Boarding passes, flight table, segments, hotels |
| `plan-days.css` | U10 | Itinerary, food, budget summary, row bars, checklist tab |
| `print.css` | U11 | Print/PDF |

### U0. Baseline (sequential, first)
- Files: none.
- Do: run `cd web && ./mvnw -B test` once on the untouched tree. The Java module has never been compiled (CLAUDE.md), so record any failure that is unrelated to UI in the task log and **stop and report** if the build does not compile; do not fix Java in this amendment.
- Acceptance: a recorded baseline (green, or a list of pre-existing failures).

### U1. Tokens and global components (wave 1)
- Files: `static/css/app.css` (rewrite, keeping every existing selector that templates or JS rely on: `.skip-link`, `html.js .wizard-step`, `.wizard-step.is-active`, `.stepper`, `.stepper-progress`, `html:not(.js) .wizard-nav button[data-action]`, `.print-box { display: none }`, `.doc-check`, `.doc-item:has(...)`, `@media print { .no-print ... }`, the `entry-*`, `doc-status-*`, `nat-*`, `origin-dataset`, `ai-badge`, `rough-badge`, `verify-links` selectors (now restyled)). Create the empty owner files `landing.css`, `wizard.css`, `status.css`, `plan-shell.css`, `plan-visa.css`, `plan-travel.css`, `plan-days.css`, each with a one-line header comment.
- Acceptance: A4.2.10 token block verbatim; A4.3.0 components; no hex colour outside `:root` except in `@media (forced-colors)`; no `transition: all`; no `!important` except the Bootstrap utility overrides listed; reduced-motion block present; file under 40 KB.
- Parallel with U2.

### U2. Illustrations (wave 1)
- Files (new): `templates/fragments/art.html` (fragments `hero`, `mark`, `plane`), `static/css/img/guilloche.svg`, `static/css/img/empty-route.svg`.
- Acceptance: A4.4 shapes and coordinates; every SVG passes the A4.4 rules (no `style`, no `<style>`, no scripts, no external refs, decorative ARIA); hero under 16 KB; files open in a browser and render; the guilloche generator script is **not** committed.
- Parallel with U1.

### U3. Layout chrome and simple pages (wave 2, after U1 and U2)
- Files: `templates/layout.html`, `templates/login.html`, `templates/error.html`, `templates/privacy.html`, `templates/disclaimer.html`.
- Do: navbar and footer per A4.3.1; add the stylesheet links after `app.css` in this order: `landing.css, wizard.css, status.css, plan-shell.css, plan-visa.css, plan-travel.css, plan-days.css` (same-origin `th:href="@{/css/...}"`); pages per A4.3.18.
- Acceptance: no visible text change except the removed brand icon; all routes still return 200 in tests; `SecurityHeadersTest` green.
- Parallel with U4, U5, U6, U7 (different files).

### U4. Landing (wave 2)
- Files: `templates/index.html`, `static/css/landing.css`.
- Do: A4.3.2 hero (copy as written), A4.3.2b preview, A4.3.3 what you get; M1 motion.
- Acceptance: one primary button; preview non-interactive and `aria-hidden` with a visible caption; no horizontal scroll at 375; `deleted`/`deleteFailed` alerts still render with their texts (check with `?deleted` flows in existing tests, if any).

### U5. Wizard (wave 2)
- Files: `templates/wizard.html`, `templates/fragments/traveler-row.html`, `templates/fragments/prior-visa-row.html`, `static/css/wizard.css`.
- Do: A4.3.4 (kickers, `ta-chips` on five wrappers, submit button class, capability badge class, `ta-narrow` wrapper).
- Acceptance: `PlanWizardControllerTest` and `TripFormValidationTest` green; keyboard: Tab reaches every chip, Space toggles it, focus ring visible; no-JS: all six steps render stacked and submit works (open with JS disabled).
- Do not touch `wizard.js` unless a selector breaks (it should not).

### U6. Status page (wave 2)
- Files: `templates/status.html`, `static/js/status.js`, `static/css/status.css`.
- Do: A4.3.5 and A4.3.5b; uses `fragments/art :: plane` from U2.
- Acceptance: `PlanStatusControllerTest` green (data attributes unchanged); with a stubbed `fetch` (A4.9.4) the page shows legs, all six stop states, the flight path at 0, 45 and 100, the AI note under the A4.3.5b conditions, and the failed/expired/slow boxes; no `innerHTML` in `status.js`.

### U7. Plan shell and overview (wave 2)
- Files: `templates/plan.html`, `templates/plan/overview.html`, `templates/plan/essentials.html`, `templates/fragments/ai-label.html` (header icon only), `templates/fragments/section-status.html` (no change expected), `static/css/plan-shell.css`.
- Do: A4.3.6 to A4.3.9; `ta-empty` on the overview empty state.
- Acceptance: tab ids, order and `aria-*` unchanged; `ItineraryDiningHotelsTemplateTest` (AI header text and `data-origin`) green; the `item` fragment untouched (diff shows no change in it).

### U8. Visa tab (wave 3, after U7 because both touch common empty-state conventions; files do not overlap)
- Files: `templates/plan/visa.html`, `templates/fragments/entry-glance.html` (CSS hooks only; ideally no change at all), `templates/fragments/visa-fact.html` (no change expected), `static/css/plan-visa.css`.
- Do: A4.3.10 (append `ta-steps`, `ta-lead`, `ta-empty`).
- Acceptance: `VisaTemplateTest` fully green, including section order, `entryRow` slicing (indentation of `</li>` unchanged), no "guarantee" anywhere, ticks script still binds (`input.visa-doc[data-doc-key]`).
- Parallel with U9 and U10.

### U9. Flights and hotels (wave 3)
- Files: `templates/plan/flights.html`, `templates/plan/hotels.html`, `static/css/plan-travel.css`.
- Do: A4.3.11, A4.3.12 (`ta-code` on IATA spans, `pass-route` row, `pass-stub` class, `ta-empty`).
- Acceptance: `FlightsTemplateTest` green (`flight-pick"` count 3, `col-12 col-md-4`, `class="flight-row"` count, "No price found" count 6 in picks: the new route row must not contain that text); `ItineraryDiningHotelsTemplateTest` hotel assertions green.

### U10. Itinerary, food, budget, checklist (wave 3)
- Files: `templates/plan/itinerary.html`, `templates/plan/food.html`, `templates/plan/budget.html`, `templates/plan/checklist.html`, `static/css/plan-days.css`. `static/js/plan.js` only if the row bars need nothing new (they should not).
- Do: A4.3.13 to A4.3.16.
- Acceptance: `BudgetTemplateTest` green (all regexes, `rough-badge` counts, `progress-bar bg-secondary`, `status-badge text-bg-...>Label<`), `ItineraryDiningHotelsTemplateTest` green, `PlanJsTest` green.

### U11. Print and PDF (wave 4, after U8 to U10)
- Files: `static/css/print.css` (and `templates/plan-print.html` only if a print-only tweak is unavoidable; headings untouched).
- Do: A4.7.
- Acceptance: A4.7 point 8; `grep -E '[<>&]' print.css` returns nothing; no `var(`, `display: flex`, `display: grid` in `print.css`.

### U12. Tests and visual verification (wave 4, can start writing tests during wave 2)
- Files (new, test scope only): `web/src/test/java/com/travelagent/web/view/MarkupSafetyTest.java`, `web/src/test/java/com/travelagent/web/view/TokenContrastTest.java`, `web/src/test/java/com/travelagent/web/view/UiSnapshotTest.java` (tagged, excluded from the default run), plus fixes to existing tests only where A4.9.1 allows.
- Acceptance: A4.9.2 to A4.9.4.

**Parallelism summary:** wave 1 = U1 + U2; wave 2 = U3 + U4 + U5 + U6 + U7; wave 3 = U8 + U9 + U10; wave 4 = U11 + U12 (U12's new test classes can be written from wave 2 on, since they only read pages). No two tasks in a wave edit the same file. `layout.html` (U3) is the only file that links the CSS files; U1 creates them empty so pages never 404 between waves.

---

## A4.9 Test strategy

### A4.9.1 Existing tests and the markup they read (do not break)

| Test | What it reads | Rule for this redesign |
|---|---|---|
| `SecurityHeadersTest.pagesDoNotUseInlineScriptsStylesOrHandlers` | `/`, `/plan/new`, `/privacy`, `/disclaimer`: no inline script, `<style`, `style="`, `on*="` | Inline SVG on `/` must use presentation attributes only |
| `VisaTemplateTest` | Section order texts; `id="tab-visa"`..`id="tab-flights"` slicing; `id="tab-overview"`..`id="tab-visa"`; `data-entry-ref` rows ending at `"\n        </li>"`; `doc-status-*`; `print-box`; `data-clear-ticks`; `data-live-status`; `data-warning-code`; "Entry at a glance"; no "guarantee"; no inline style anywhere in the plan page | Keep tab pane order; do not re-indent `entry-glance.html`; append classes only |
| `FlightsTemplateTest` | `flight-pick"` count; `col-12 col-md-4`; `flight-picks`..`flight-summary` slice; `class="flight-row"` count; "No price found" count 6; `<details`; badge texts | Never append to the `flight-pick` div's class; the new `pass-route` row contains only IATA codes |
| `BudgetTemplateTest` | `id="tab-budget"`..`id="tab-checklist"`; `budget-incomplete`; `progress-bar bg-secondary`; regex `class="progress-bar [^"]*bg-success`; `status-badge text-bg-warning[^>]*>Incomplete<`; `rough-badge` counts; texts | Keep `status-badge` directly before the classappend; row bars carry no `bg-*`; do not add any class containing `rough-badge` |
| `ItineraryDiningHotelsTemplateTest` | `<span class="badge text-bg-warning ai-item-badge">AI-suggested, may not exist, verify</span>` exact; `ai-item-badge"` counts; `data-origin`; texts | Do not edit `ai-label.html :: item`; the header fragment may change its icon only |
| `PlanViewControllerTest` | `<h2>Overview</h2>`... in print; hardened external anchors; escaped payloads | Print headings untouched; new anchors (none expected) need `rel="noopener noreferrer nofollow"` |
| `PlanWizardControllerTest` | "Plan your trip", `id="traveler-template"`, field `name`s, "Please check the form" | Texts and names unchanged |
| `PlanStatusControllerTest` | `data-poll-url`, `data-result-url` | Unchanged |
| `PlanJsTest` | strings inside `plan.js` (localStorage handling) | Do not change `plan.js` (or keep those strings) |
| `ExportControllerTest`, `PdfExporterSsrfTest`, `MarkdownExporterTest` | PDF renders; Markdown unaffected | Covered by A4.7 |

If a test still fails because of an unavoidable markup change, change the **template** first; edit a test only when the asserted string is purely presentational (never a safety, text or order assertion), and say so in the task log.

### A4.9.2 New `MarkupSafetyTest` (CSP and art safety)

Renders, through MockMvc with the existing fixtures and helpers (`AbstractWebTest`): `/`, `/plan/new`, `/privacy`, `/disclaimer`, `/login` (with auth on, if the test profile allows; otherwise skip with a reason), an error page (`/plans/<unknown>`), `/plans/{id}/status`, `/plans/{id}` for `plan-result.json`, `plan-result-v12.json`, `plan-result-flights.json` and the malicious fixtures, and `/plans/{id}/print`. For every page assert:
1. No `<script` without `src=` (case-insensitive).
2. No `\sstyle\s*=` and no `<style` (the PDF path with `pdf=true` is not rendered by this test).
3. No `\son[a-z]+\s*=\s*["']`.
4. No `<iframe`, `<object`, `<embed`, `<foreignObject`.
5. Every `<script src>` and `<link href>` and `<img src>` is same-origin (starts with `/`).
6. Every `<svg` element has `aria-hidden="true"` or a `role="img"` with an `aria-label`.
7. The print page contains no `<svg` and no `<img`.

Plus a file scan (plain Java `Files.walk`) over `src/main/resources/templates` and `src/main/resources/static`: no `style=` or `<style` in `.html` and `.svg` files, no `<script` in `.svg` files, no `href="http` or `xlink:href` in `.svg` files, no `@import` or `url(http` in `.css` files.

### A4.9.3 New `TokenContrastTest`

- Read `static/css/app.css` from the classpath, parse the first `:root { ... }` block, collect `--ta-*: #RRGGBB` values.
- Assert the pairs of A4.2.4 (by token name) meet their thresholds: 4.5 for text pairs, 3.0 for `--ta-line-strong` on `--ta-card` and the bar fills on `--ta-raised`; assert ink-3 on sunk is **below** 4.5 and that no rule in the plan CSS files sets `color: var(--ta-ink-3)` inside `.ta-footer` (simple string check).
- WCAG relative luminance formula with the 0.03928 threshold (same as the values in A4.2.4).

### A4.9.4 Visual verification in the browser pane (screenshots at 375, 768, 1280)

The agent stack is not required:
1. Start only the web app: `cd web && ./mvnw spring-boot:run -Dspring-boot.run.profiles=dev` (no Docker). The landing, wizard, privacy, disclaimer, login (if enabled) and error pages render directly at `http://localhost:8080`.
2. Plan and status pages need data. `UiSnapshotTest` (JUnit tag `ui-snapshot`, excluded from the default Surefire run; run with `./mvnw -B test -Dgroups=ui-snapshot`) renders `/plans/{id}` for each fixture, `/plans/{id}/print` and `/plans/{id}/status` with MockMvc and writes the HTML to `web/target/ui-snapshots/*.html`, injecting `<base href="http://localhost:8080/">` after `<head>` so CSS, WebJars and JS load from the running dev server. For the status page it also writes variants with a small stub script injected **only into the snapshot file** (never into a template or the app), placed before `status.js`, that replaces `window.fetch` with a function returning canned `status.json` bodies (running at 45%, AI writing at 80%, failed, done). Snapshot files are opened from `file://`, are not served by the app and are not committed (`target/`).
3. Open each URL and snapshot with the browser pane (`preview_start` with the URL, then `resize_window` to 375x812, 768x1024 and 1280x800, screenshot each). Pages: landing (top and preview), wizard steps 1, 4, 5 and 6 with one validation error, status (running, AI writing, failed), plan overview, visa, flights, hotels, itinerary, food, budget (incomplete and under), checklist, print view, privacy, error.
4. Check per screenshot: no horizontal scroll at 375 (`document.documentElement.scrollWidth <= innerWidth`, via `javascript_tool`); focus ring visible when tabbing through the first five focusable elements; sticky plan tabs; stamps and passes intact; text contrast spot-check; reduced motion: emulate `prefers-reduced-motion: reduce` (DevTools) or check that the CSS has the media query.
5. Keyboard pass: wizard from step 1 to 6 with keyboard only; plan tabs with arrow/Tab keys (Bootstrap behaviour); checklist ticks with Space.
6. Screen reader sanity (VoiceOver quick check, optional): hero reads headline, sub, buttons, caption; status reads stop label + state; preview is skipped.
7. Reset the viewport to desktop at the end.

---

## A4.10 Risks and decisions needing user approval

### Risks

| Risk | Mitigation |
|---|---|
| The Java module has never been compiled; template edits could hide behind unrelated failures | U0 baseline first; stop and report if it does not compile |
| Tests slice HTML by exact strings (indentation of `</li>`, class order) | A4.9.1 table; append-only class rule; U8 keeps `entry-glance.html` untouched where possible |
| openhtmltopdf has no SVG support and limited CSS | No SVG or `<img>` in shared fragments or print; A4.7 rules; PDF exported and checked in U11 |
| `:has()` (stepper done segments, ticked rows) unsupported in old browsers | Degrades to grey dots / no row tint; no function lost |
| `mask-image` and `clamp()` support | Evergreen browsers support both; without them the tabs simply do not fade and the hero uses the min size |
| Rotated stamp text (-2deg) readability | Only at >= 768, only the main stamp, 14px 500 |
| Serif system fonts differ by OS (Iowan, Palatino, Georgia) | All three are book faces with similar width; the stack is ordered by quality; headline sizes leave slack |
| The AI note might show when the AI is not involved (deterministic run with a slow step) | Copy says "still writing the rest" and lists the running step labels from the server, so it stays true either way |
| Accent terracotta near warning amber and danger crimson | Distinct hues (accent is never used for status), every status has a text label, and status inks are dark washes, while the accent is a solid fill |
| CSS split into 8 files adds requests | Same-origin, cacheable, total under about 80 KB; no bundler needed |

### Decisions needing user approval

1. **[APPROVAL] Static art location.** Recommended: put the two SVG files under `static/css/img/` (public through the existing `/css/**` rule, **no `SecurityConfig` change**) and keep the hero, logo and plane as inline SVG in a Thymeleaf fragment. Alternative: a new `static/img/` folder, which requires adding `"/img/**"` to the `permitAll` list in `SecurityConfig` (auth-enabled branch). This plan assumes the first option.
2. **No bundled font.** System stacks only; no font files, no licence to track, `font-src 'self'` unchanged. Bundling a webfont (for example a serif for headlines) would add a binary asset and a licence file; not proposed. Confirm system fonts are acceptable.
3. **[APPROVAL] Dark theme deferred.** Light only now (A4.6). Approve if dark should be part of this work instead (it would add a second token set and a second contrast table, about one extra task).
4. **New CSS files and one `status.js` rewrite.** Eight same-origin stylesheets linked from `layout.html`, and `status.js` rendering legs and an "AI still writing" note from the existing `status.json` fields. No contract, controller or security change; listed for awareness, approval not strictly needed.
5. **Copy changes.** New landing headline, sub, note line and "What you get" intro; status kicker and AI note; wizard step kickers; plan header kicker; removal of sparkle icons. All other copy is unchanged. Approve the landing headline wording: "From visa papers to the last dinner, one plan for the whole trip".
