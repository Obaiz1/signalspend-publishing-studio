# Design system

The studio reuses the visual language of the main SignalSpend app (dark-first "flight deck": navy surfaces, teal
accent, Manrope + IBM Plex Mono) as **its own copy** of the tokens, in `frontend/app/globals.css`. Nothing is
imported from the main app.

## Tokens

Dark is the default. Light is a separate palette, chosen by the theme toggle (stored in `localStorage`) or, with
no choice saved, by `prefers-color-scheme`. A small inline script sets `data-theme` before paint, so there is no flash.

| Token | Dark | Light | Use |
|---|---|---|---|
| `--canvas` | `#0b1220` | `#f3f1ec` | Page background |
| `--rail` | `#0e1728` | `#14213a` | Side navigation (dark in both themes) |
| `--surface` / `--card` / `--card-2` | `#121f33` / `#18273e` / `#1d2f4a` | `#fbfaf7` / `#ffffff` / `#f6f4ef` | Panels, cards, nested areas |
| `--line` / `--line-strong` | `#2a3a52` / `#3a4e6c` | `#dcd7cc` / `#c4bdae` | Borders, dividers, input outlines |
| `--text` / `--text-2` / `--text-3` | `#f6f8fc` / `#a7b7ce` / `#8798b2` | `#121a2b` / `#4a5568` / `#5f6b7d` | Body, secondary, faint text |
| `--teal` | `#39d7c8` | `#066a63` | Primary action, links, focus, "in progress" |
| `--peri` | `#8a87f6` | `#4f4bc4` | Information, scheduled |
| `--amber` | `#ffb860` | `#8a4f00` | Warnings, needs attention, SIMULATED banner |
| `--critical` | `#f37d83` | `#b3261e` | Errors, destructive actions |
| `--ok` | `#5fd39a` | `#17683f` | Success (only after YouTube confirms) |
| `--focus` | `#7fe9df` | `#066a63` | Focus ring |

The light values of teal, amber and ok were darkened during QA (from `#0b7f76`, `#9a5800`, `#1d7a4b`) because axe
found badge and eyebrow text below 4.5:1 on light cards.

Type: Manrope 400–800 for text, IBM Plex Mono for IDs, times, sizes and code. Both are self-hosted through
`@fontsource` (no third-party font requests, which keeps the CSP strict). Numbers that change use
`font-variant-numeric: tabular-nums`.

Shape: 8–14 px radii on cards and controls (pills fully rounded), one soft shadow token (`--shadow`).

## Components (`frontend/components/`)

| Component | File | Notes |
|---|---|---|
| `StudioShell`, `Brand`, `ThemeToggle`, `NAV` | `shell.tsx` | Rail navigation, top bar with breadcrumb, mobile off-canvas menu (`aria-expanded`, closes on navigation), skip link |
| `PageHead`, `Panel`, `Notice`, `Busy`, `Skeleton`, `LoadingPage`, `Empty`, `Kpi`, `Segmented`, `Dialog`, `ConfirmDialog`, `Field`, `Progress`, `Stat` | `ui.tsx` | Basic building blocks. `Empty page` renders an `h1` for whole-page empty and not-found states |
| `StatusBadge`, `SimBadge`, `WorkerPill` | `status.tsx` | The badge tone and text come from the API (`status_label`, `status_tone`); the UI never invents a status |
| `Uploader`, `AssetThumb`, `VideoPlayer`, `usePreviewUrl` | `media.tsx` | Direct-to-storage upload with progress; signed preview URLs that refresh before they expire |
| `ImageManager`, `VideoManager`, `ThumbnailManager`, `BriefPanel`, `VideoFacts` | `project-media.tsx` | Photos by angle with reordering, verified video facts, external video brief |
| `ScheduleEditor` | `schedule-edit.tsx` | Edit before upload or queue a remote update after upload |
| `ProjectForm` | `project-form.tsx` | Product details |

Status tones map to badge classes: `progress` → teal with a pulsing dot, `info` → peri, `warn` → amber,
`critical` → critical, `ok` → ok, `neutral` → plain.

## Accessibility rules (checked by `e2e/a11y.spec.ts` with axe, WCAG 2.1 A/AA)

- Contrast ≥ 4.5:1 for text in both themes; status is never shown by colour alone (each badge has text, with a dot as a marker).
- Every page has one `h1`. Empty and not-found pages use `Empty page`.
- Skip link "Skip to content" → `main#main` (which has `tabIndex=-1`, so focus really moves).
- Visible focus ring (`--focus`, 2 px outline + offset) on every interactive element.
- Forms: visible labels, `aria-describedby` for hints and errors, `aria-invalid`, and field errors announced with
  `role="alert"`. (Focus is not moved to the first error automatically; see LIMITATIONS.)
- Calendar: grid of `gridcell`s with `aria-current="date"` for today; the visible day number is `aria-hidden`,
  and the full date and the schedule count are given as screen-reader text, so the accessible name and visible
  label agree.
- Motion: under `prefers-reduced-motion` all animations and transitions are cut to 0.01 ms.
- Layout works from 320 px to 1440 px without horizontal scrolling (`e2e/responsive.spec.ts`). Long IDs and URLs
  wrap (`code { overflow-wrap: anywhere }`).

## Honest-status copy rules

- "Published" only after a public readback from YouTube. Otherwise "Uploaded privately", "Uploaded — unlisted" or
  "Release scheduled on YouTube".
- In demo mode every result carries the SIMULATED badge and a `SIM-` ID, with no youtube.com link.
- Times are shown in an explicit IANA zone with its abbreviation (`lib/format.ts`); the schedule detail page also
  shows the UTC instant.
