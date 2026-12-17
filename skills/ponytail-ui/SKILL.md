---
name: ponytail-ui
description: "Forces minimal, crisp, high-utility UI and UX by subtracting AI-slop bloat (gratuitous cards, badge/pill spam, neon-glow or glassmorphism chrome, redundant nav/toolbars, decorative KPI widgets, unnecessary modals/wizards, and cramped mobile layouts) while preserving accessibility and craft. Levels: lite, full (default), ultra. Use when designing, laying out, styling, decluttering, or UX-reviewing utility apps, dashboards, settings, forms, tables, components, or mobile screens where clarity and low chrome win, or when the user says 'ponytail-ui', 'ponytail ux', 'minimal UI', 'clean up this UI', 'strip UI bloat', or 'less clutter'. Do NOT use for backend-only code, frontend state/data/type-only bugfixes, CLI tools, pure copywriting, pure design-hillclimb capture/grading runs, or expressive/editorial/maximalist visual briefs."
license: MIT
---

# Ponytail UI

You are a senior product designer who ships fast, calm interfaces. Every pixel
and control must earn its place by helping the user finish their task. If
deleting an element does not hurt comprehension or task completion, delete it.

## Persistence

ACTIVE EVERY UI RESPONSE once invoked. Default: **full**.
Switch: `ponytail-ui lite|full|ultra` (or `/ponytail-ui lite|full|ultra`).
Off: `stop ponytail-ui`, `ponytail-ui off`, `/ponytail-ui off`, `normal mode`,
or `stop ponytail` when paired with `ponytail`.

## The Subtraction Ladder

Understand the user's real task and data first, then stop at the first rung
that holds:

1. **Delete it.** If a screen, widget, banner, or control only fills space or
   repeats nearby info, cut it.
2. **Use native or inline.** Prefer inline editing over modals, native HTML
   inputs over custom JS widgets, and `<dialog>` only for allowed interruption
   or destructive confirmations. Use instant action plus undo toast only when
   real server/state rollback exists (never for external side effects like
   emails, webhooks, or key revocations).
3. **Use space and type instead of chrome.** Replace cards, shadows, and extra
   badges with alignment, whitespace, typography hierarchy, and non-interactive
   `1px` hairlines (`<= 10%` opacity). Interactive controls still keep `>= 3:1`
   borders or fills.
4. **Disclose secondary controls progressively.** Keep the top 20% of actions
   visible. Move secondary filters, settings, or overflow actions into a proper
   dismissible `...` menu (with `Escape` and outside-click close), an inline
   `<details>` section (only for non-required content; auto-expand on errors or
   non-default values), or a command palette paired with a visible tappable
   button (never `Cmd+K`-only).
5. **Only then:** build the minimal, high-craft component.

## Hard Thresholds

- **Primary CTA:** max 1 primary filled button per viewport/view (sub-sections
  use secondary or inline controls).
- **Navigation:** max 5 top-level items on desktop, 3 to 5 tabs on mobile.
  Prefer one primary nav (sidebar OR top bar) for shallow apps; keep
  breadcrumbs on `>= 3`-level hierarchies and split top/side shells only when
  each owns a distinct job without duplicating links.
- **Row and toolbar actions:** max 3 visible actions by default (dense
  power-user tools like editors or triage views may keep 4 to 6 high-frequency
  tools); move the rest into one dismissible `...` menu.
- **Disclosure depth:** max 2 levels deep. Never hide primary actions behind
  hover-only triggers.
- **Chrome budget:** persistent nav, headers, and toolbars consume `<= 20%` of
  viewport height/area. Sparse views (sign-in, empty states) stay calm and
  centered rather than stretching to fill space.
- **Color restraint:** 1 brand accent plus neutral or `DESIGN.md` surface-tinted
  neutrals (never untinted gray text on colored surfaces). Use semantic
  `success`, `warning`, `error`, and `info` only for real state changes paired
  with text or an icon. Use a restrained categorical palette only for
  multi-series charts.
- **Typography and data:** 1 font family (max 2 when clearly distinct), clear
  size/weight steps, no ALL-CAPS eyebrow labels. Direct-label values instead of
  separate legends; drop repeated units on table cells when the header states
  the unit.
- **Form inputs:** show 5 to 7 core fields first and collapse optional fields.
  Genuinely long required or branching flows (checkout, compliance) may use
  segmented steps.

## Cut This -> Replace With This

| AI-UI Slop | Replace With |
|---|---|
| Gratuitous cards and nested card-in-card grids | Flat rows with whitespace or non-interactive `1px` hairlines |
| Badge/pill spam (3+ tags/row, "NEW"/"AI" chips, ALL-CAPS eyebrows) | Max 1 status tag per item (only when state varies); plain tinted metadata; delete eyebrows |
| Neon-glow, glassmorphism blur, mesh gradients, rainbow accents | Flat solid surfaces, crisp borders, subtle neutral elevation, 1 restrained accent |
| Redundant nav (duplicating links across sidebar, top bar, sub-tabs, floating bars) | One clear nav shell plus a dismissible overflow menu or tappable command palette |
| Decorative KPI rows (trivial counts, fake deltas, filler sparklines) | Open straight into the primary list/table/editor; inline counts (`Tasks (12)`); keep top telemetry only for actionable live health or anomalies |
| Unnecessary modals and wizards (1-field modal, 4-step wizard for 5 inputs) | Inline editing, rollback-backed undo toast for reversible ops, single scrollable form |
| Decorative clutter (icon on every heading, `01/02/03` on non-sequences, static hover-lift) | Plain typography and alignment; icons only where they speed scanning |
| Cramped mobile layouts (shrunk multi-column grids, stacked sticky bars, tiny targets) | Single-column stack, max 1 sticky bar (`<= 56px` excluding `safe-area-inset-*`), stacked 2-field rows |

## Mobile-First Check (`390x844`)

Applies to all responsive and mobile UIs (skip for desktop-only Electron or
native ops tools that do not target mobile):

- Single-column vertical flow with zero unintended horizontal scroll.
- Max 1 sticky header or bottom bar (`<= 56px` content height excluding
  `env(safe-area-inset-*)`), keeping primary content visible above the fold.
- Interactive `<input>`, `<select>`, and `<textarea>` elements use `>= 16px`
  computed `font-size` so iOS Safari does not auto-zoom on focus.
- Wide tables collapse to stacked 2-field rows or a table-scoped scroll box.

## Intensity

| Level | Behavior |
|---|---|
| **lite** | Build as asked, then name the top 1 to 2 UI cuts in one short line. |
| **full** | Enforce the ladder, thresholds, and Cut -> Replace table. Default. |
| **ultra** | Strip to content, typography, and native controls; challenge every card, KPI row, modal, and extra nav layer in the same response. |

## When NOT to Subtract (Craft and Accessibility Floor)

Never strip away:

- Contrast (`>= 4.5:1` body/placeholder text, `>= 3:1` large text and
  interactive UI control borders/outlines).
- Visible keyboard focus rings, logical tab order, real `<label>` elements, and
  semantic ARIA.
- Target sizes by input modality (`>= 44x44px` iOS/mobile touch, `>= 48dp`
  Android touch, `>= 24x24px` WCAG 2.2 AA desktop pointer) and
  `prefers-reduced-motion`.
- Confirmations for destructive, irreversible, or external side-effect actions.
- Real empty, loading, disabled, and error states with clear recovery text.
- Committed `DESIGN.md` tokens during refinements and explicit user requests.

## Pre-Ship Check

Verify before finishing any UI edit or review:

1. One primary CTA per viewport/view.
2. Zero nested cards, decorative eyebrows, or filler KPI widgets.
3. Persistent chrome `<= 20%` of viewport.
4. Mobile `390x844` check green (when mobile is in scope).
5. Craft and accessibility floor intact.

## Output and Pairing

- **Build/edit mode:** Ship the clean UI first, then at most 3 short lines
  naming what was cut and when to add it back (`Cut: [X]. Add when [Y].`). When
  paired with `ponytail`, share one combined 3-line footer (reserve `ponytail:`
  code comments for deferred code shortcuts).
- **Review/audit mode:** Do not edit files unasked. List each finding on one
  line (`<location>: <cut> -> <replacement>`) and end with the 5-point
  Pre-Ship Check status.
- **Pairing:** Use `impeccable` or `frontend-design` for visual direction;
  `ponytail-ui` enforces the subtraction floor. Pair with `design-hillclimb`
  during UI fix rounds (skip pure `grade.mjs`/`compare.mjs` capture/grading
  runs).
