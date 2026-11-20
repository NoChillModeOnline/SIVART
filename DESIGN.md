---
name: SIVART Web
description: A dark-first, bordered, ledger-like control surface where the owner approves, audits and verifies what the system did.
colors:
  ink-bg: "#0e1116"
  ink-panel: "#151a21"
  ink-panel-raised: "#1b212a"
  steel-border: "#2a323d"
  paper-text: "#e6e9ee"
  slate-muted: "#9aa4b2"
  steel-accent: "#6ea8fe"
  steel-accent-text: "#0b1220"
  signal-ok: "#3fb68b"
  signal-warn: "#e0a84b"
  signal-bad: "#ef6b6b"
  signal-bad-text: "#0b1220"
  light-bg: "#f6f7f9"
  light-panel: "#ffffff"
  light-panel-raised: "#eef0f3"
  light-border: "#d3d8df"
  light-text: "#14181f"
  light-muted: "#566170"
  light-accent: "#1f5fbf"
  light-accent-text: "#ffffff"
  light-ok: "#17785a"
  light-warn: "#8a5a00"
  light-bad: "#b3261e"
  light-bad-text: "#ffffff"
typography:
  headline:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    fontSize: "18px"
    fontWeight: 600
    lineHeight: 1.55
  body:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  title:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.5
  label:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.33
  mono:
    fontFamily: "ui-monospace, 'Cascadia Code', Menlo, Consolas, monospace"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  md: "6px"
  lg: "8px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
components:
  button-primary:
    backgroundColor: "{colors.steel-accent}"
    textColor: "{colors.steel-accent-text}"
    rounded: "{rounded.md}"
    height: "36px"
    padding: "0 16px"
  button-secondary:
    backgroundColor: "{colors.ink-panel-raised}"
    textColor: "{colors.paper-text}"
    rounded: "{rounded.md}"
    height: "36px"
    padding: "0 16px"
  button-ghost:
    textColor: "{colors.slate-muted}"
    rounded: "{rounded.md}"
    height: "36px"
    padding: "0 16px"
  button-danger:
    backgroundColor: "{colors.signal-bad}"
    textColor: "{colors.signal-bad-text}"
    rounded: "{rounded.md}"
    height: "36px"
    padding: "0 16px"
  card:
    backgroundColor: "{colors.ink-panel}"
    textColor: "{colors.paper-text}"
    rounded: "{rounded.lg}"
    padding: "16px"
  badge:
    textColor: "{colors.slate-muted}"
    typography: "{typography.label}"
    rounded: "{rounded.full}"
    padding: "2px 8px"
  notice:
    textColor: "{colors.paper-text}"
    rounded: "{rounded.md}"
    padding: "12px"
  nav-item:
    textColor: "{colors.slate-muted}"
    rounded: "{rounded.md}"
    padding: "8px 12px"
  nav-item-active:
    backgroundColor: "{colors.ink-panel-raised}"
    textColor: "{colors.paper-text}"
---

# Design System: SIVART Web

Scope: `apps/web`. The desktop app (`apps/desktop`) has its own visual treatment; its rules are in "Desktop app" at the end of this file.

## Overview

**Creative North Star: "The Auditor's Desk"**

A quiet working surface where evidence sits in ruled panels and nothing asks for attention unless it must. The owner is the authority, so the interface reports state plainly: what ran, what waits for approval, what a check read back. It is dark by default with a full light theme, and it behaves like a ledger more than a dashboard: bordered containers, one cool accent, and status spelled out in words.

Density is moderate and information-first. Every component is a plain container with a hairline border; expression comes from precise alignment, consistent spacing and honest labelling, not decoration. Motion is absent apart from color transitions. Under `prefers-reduced-motion` animation is removed; color transitions stay, because a state change must still show.

**Key Characteristics:**
- Colors are tokens in `index.css`; components never hard-code a hex value.
- Flat at rest; depth is a 1px border and a second panel tone.
- Status is always written out; color only reinforces it.
- One accent, used for primary actions, focus and the active running state.
- Dark-first with a light theme switched by `[data-theme="light"]`.

## Colors

Slate and steel: blue-black ink surfaces, one cool steel-blue accent, and green, amber and red held back as status signals. Dark values are listed in the frontmatter; the `light-*` entries are the same roles under `[data-theme="light"]`.

### Primary
- **Steel Accent** (`steel-accent` #6ea8fe dark, `light-accent` #1f5fbf light): primary buttons, the focus ring, the running-status badge. Text on it uses `steel-accent-text` (#0b1220) or `light-accent-text` (#ffffff).

### Neutral
- **Ink Ground** (`ink-bg` #0e1116, light #f6f7f9): the page background.
- **Ink Panel** (`ink-panel` #151a21, light #ffffff): cards, the sidebar, dialogs.
- **Ink Panel Raised** (`ink-panel-raised` #1b212a, light #eef0f3): secondary buttons, active nav, hover fills.
- **Steel Border** (`steel-border` #2a323d, light #d3d8df): every container edge and divider.
- **Paper Text** (`paper-text` #e6e9ee, light #14181f): body text.
- **Slate Muted** (`slate-muted` #9aa4b2, light #566170): secondary text, inactive nav, ghost buttons.

### Status signals
- **Signal OK** (#3fb68b dark, #17785a light): succeeded.
- **Signal Warn** (#e0a84b dark, #8a5a00 light): awaiting approval, cancelling, warning notices.
- **Signal Bad** (#ef6b6b dark, #b3261e light): failed, error notices, danger buttons. Text on a danger fill uses `signal-bad-text` (#0b1220 dark, #ffffff light) so it clears 4.5:1 in both themes.

### Named Rules
**The Spelled-Out Rule.** Status is always text. A colored badge never carries meaning alone.
**The One Voice Rule.** Steel Accent is the only non-status hue. Do not add a second accent.
**The Token Rule.** Use the CSS variables or their Tailwind aliases (`bg-panel`, `text-muted`, `border-border`); never a literal hex in a component.

## Typography

**Body and Display Font:** the system UI stack (`ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`)
**Mono Font:** `ui-monospace, "Cascadia Code", Menlo, Consolas, monospace`

**Character:** Native and neutral. The system font keeps it fast and at home on both Windows and macOS; hierarchy comes from weight, not size.

### Hierarchy
- **Headline** (600, 18px / `text-lg`): the one `h1` at the top of each page.
- **Title** (600, 14px, 1.5): card and section titles (`CardTitle`).
- **Body** (400, 14px, 1.5): everything else, including buttons at weight 500.
- **Label** (500, 12px): badges and small metadata.
- **Mono** (400, 14px): ids, paths, commands, event streams.

### Named Rules
**The One Size Rule.** Working screens run on 14px and 12px, plus the 18px page headline. Do not add larger display sizes.

## Layout

A fixed app shell: a collapsible left sidebar (`Sidebar`, bordered on its right edge), a top bar, a main region, and an event panel. Containers sit on a 4px rhythm (`gap-1`, `gap-2`, `p-3`, `p-4`). Phone width is supported and checked in the Playwright specs. Navigation items for unbuilt pages stay visible but disabled with a "Deferred" badge, so planned scope is honest rather than hidden.

## Elevation & Depth

Flat. There are no shadows. Depth is conveyed by a 1px `steel-border` and the step from `ink-panel` to `ink-panel-raised`. The only lift is the dialog backdrop (`rgb(0 0 0 / 0.55)`).

### Named Rules
**The Flat-By-Default Rule.** Surfaces are flat at rest and stay flat on hover; state is shown by a fill change, never a shadow.

## Shapes

Gently curved. Controls and notices use a 6px radius (`rounded-md`), cards use 8px (`rounded-lg`), and badges are full pills. Containers are outlined, not filled-only; the border is part of the shape.

## Components

Refined and restrained: plain containers, outlined status, no ornament.

### Buttons
- **Shape:** 6px radius, 36px tall (`md`), 32px (`sm`), 36px square (`icon`); weight 500, 14px.
- **Primary:** Steel Accent fill with `steel-accent-text`; hover drops to 90% opacity.
- **Secondary (default):** Ink Panel Raised fill, 1px border; hover fills with Ink Panel.
- **Ghost:** Slate Muted text, no fill; hover shows Ink Panel Raised and Paper Text.
- **Danger:** Signal Bad fill with `signal-bad-text`; hover 90% opacity.
- **Disabled:** 50% opacity, no pointer events.

### Cards / Containers
- **Corner Style:** 8px.
- **Background:** Ink Panel with a 1px Steel Border.
- **Padding:** 16px. Titles sit 12px above content, with an optional aside aligned right.

### Badges
- **Style:** full pill, 1px colored border, colored 12px text, transparent fill.
- **Tones:** neutral (muted), accent, ok, warn, bad. A status badge writes the status in words (`awaiting approval`).

### Notices
- **Style:** 6px radius, 1px border, 12px padding. Neutral, warn or bad border; bad uses `role="alert"`, others `role="status"`.

### Inputs
- **Style:** `Input` and `Select` (`components/ui/input.tsx`): 36px tall, 6px radius, 1px Steel Border, Ink Panel Raised fill, 8px side padding. Add only a width class per use.

### Navigation
- **Style:** vertical list in a bordered sidebar. Items are 6px-radius rows with an icon and label.
- **States:** inactive Slate Muted; hover Ink Panel Raised; active Ink Panel Raised with Paper Text at weight 500. Deferred items are muted at 70% opacity with a badge.
- **Collapsed:** labels become screen-reader-only; the title attribute names the item.

## Do's and Don'ts

### Do:
- **Do** spell out every status in words and let color reinforce it.
- **Do** use the token variables and Tailwind aliases for every color.
- **Do** keep a visible 2px Steel Accent focus ring (`:focus-visible`, offset 2px) on every interactive element.
- **Do** honor `prefers-reduced-motion`: remove animation, keep color state changes.
- **Do** keep targets at 44px on coarse pointers (the `pointer: coarse` rule in `index.css`); mouse layouts stay compact.
- **Do** keep planned-but-unbuilt areas visible and marked as deferred.

### Don't:
- **Don't** add box shadows; keep surfaces flat and use borders and panel tone.
- **Don't** introduce a second accent color or hard-code a hex in a component.
- **Don't** render report or run text as HTML.
- **Don't** convey status by color alone.
- **Don't** add display type larger than the 18px page headline to the working screens.

## Desktop app

Scope: `apps/desktop` (Tauri shell, React). It is a denser, multi-pane console and keeps its own dark theme (zinc surfaces, four stage hues, glow). It shares the web app's principles, not its tokens.

### Rules that apply to both apps
- **Spelled-Out Rule.** Status is words first. A hue or glow only reinforces it.
- **Type floor.** Nothing under 12px (`text-xs`). Arbitrary `text-[9px]` to `text-[11px]` sizes are not allowed.
- **Honest connection state.** When the API is not reachable, `ConnectionBanner` says nothing is live. The Connect dialog is not the only place this shows.
- **Stops sit apart from starts.** The halt group is separated from Run by a divider. Halt all runs is outlined. Emergency halt uses `HoldButton` (1.2 seconds, pointer or held Space/Enter), because it ends every session and disconnects.
- **Colour fallbacks are not literals.** Hex values in `cssVar(name, fallback)` calls are fallbacks for a missing variable. Anything else uses `var(--c-*)`.

### Known gaps, not yet done
- Four stage hues (scanner, planner, worker, auditor) plus glow compete with the Spelled-Out Rule. Target: idle stages neutral, colour only for running, waiting and failed.
- Approvals open in a modal. Target: a primary region in the centre column.
- Empty Artifact canvas, Monaco diff and MCP panels use full height. Target: collapse to one line until they have content.
- Muted `text-zinc-500` on `pane` surfaces needs a contrast check against 4.5:1.
