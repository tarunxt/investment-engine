# Console theme audit and regression contract

Scope: the application-wide theme, including the India and US portfolio
workspaces, dashboard/market review, strategy workflows and history, screeners
and scorecards, executions, portfolio allocations and sources, account/profile,
admin and provider consoles, and the other console route families. This is a
presentation-only release. No calculations, run states, trading controls,
API contracts, account settings, or order behavior are modified.

## Root causes

* The dashboard used literal pale backgrounds on its wrapper and tab controls;
  daily review, allocation and broker portfolio CSS modules also used fixed
  light-mode colors.
* The old compatibility sheet matched only a limited set of unprefixed
  utilities, so CSV striping and interaction state utilities could remain
  light. Unlayered important overrides could also mask expressly authored dark
  variants, hover and selected states.
* Both markets' order preview uses the same component class. Its background
  was applied through CSS rather than a DOM utility, so the old compatibility
  selector never matched it. Sticky header colors also bypassed that selector.
* Some SVG axes and grid lines used literal light-mode strokes; the sidebar's
  active navigation/link color had low contrast on dark surfaces.

## Acceptance contract

New components should use semantic theme utilities (card, popover, muted,
foreground, muted-foreground, border, input, ring, destructive) or explicit
dark variants for custom colors. Theme compatibility is layered below explicit
dark variants, and state-matched selectors affect only their actual state.
Avoid blanket inversions or importance to force colors. Preserve intentionally
vivid controls, status semantics, white chart content on dark hero surfaces,
and disabled, focus, selected, loading, and error affordances.

The compatibility inventory was checked against 88 page entry points and 417
TSX files in the available source checkout. The pale background utilities in
that inventory are covered (including opacity and state variants) except
intentional low-opacity white overlays used on already dark surfaces. This is
source-level coverage, not a claim that every data-dependent route and state
was exercised on a signed-in production account.

## Reproduction and verification

Live pre-fix inspection reproduced the pale dashboard wrapper and pure-white
India and INDmoney order-review panels; the user supplied an additional CSV
stripe example. The browser investigation did not submit any orders or start
any workflows. The original appearance preference was restored.

Run from frontend:

* `node --test tests/dark-mode-contrast.test.mjs`
* `node scripts/dark-theme-offline-playwright.mjs` (set CHROMIUM_PATH to an
  installed Chromium if necessary)
* `node scripts/disclosure-states-offline-playwright.mjs`
* `node scripts/report-refresh-offline-playwright.mjs`
* `npm run test:indmoney-basket-offline`

The new offline Playwright check compiles actual Tailwind application CSS and
uses actual class strings and module styles. It checks light and dark at both
1440px and 390px, text contrast against composited backgrounds (4.5:1),
stripes, selected tabs, keyboard focus, hover, disabled controls, neutral
SVG grid lines, dashboard, module drawers, and shared order preview surfaces.
It sweeps the compatibility inventory and forbids external requests. No live
market, API or order data are required. A signed-in post-release spot check
is still necessary; independent route data availability and permissions
determine what can be exercised live.


## Account theme synchronization in contained recovery

Acceptance (theme-only scope, shared by India/US):
- **TH01** Authenticated `PUT /auth/profile/theme` accepts only a required literal `light`, `dark`, or `system`. Unknown fields fail validation; owner is derived from the existing authenticated session. Only the existing user's theme and ordinary ORM update timestamp may change; identical saves are idempotent. No new schema or migration.
- **TH02** Recovery allows exactly that method/path. General profile PUT, nearby methods/paths, account/access changes, queue/provider/financial-worker and broker-order containment are unchanged. Confirm unauthorized requests are rejected and cross-account data is not changed.
- **TH03** Both market screens and Profile Preferences use the same theme controller and dedicated save; no bulk profile write is sent for theme, and unrelated profile controls stay read-only during recovery. System follows each browser OS setting without rewriting the stored preference.
- **TH04** An acknowledged theme persists on reload/sign-in and a second independent authenticated browser learns it on reload/focus even with conflicting browser-local storage; other accounts retain their own values. No periodic polling.
- **TH05** Delayed profile reads cannot overwrite newer explicit selections. A failed write is reported as local-only, can be retried, and is not represented as account-synced. Older backend without theme capability stays local-only; no generic write fallback.
- **TH06** Run backend real-session tests `test_theme_preferences.py`, exact containment method/path regression, and `node scripts/theme-preference-recovery-offline.mjs` in Audit8 (independent browser contexts, no external calls). Preserve existing theme and portfolio navigation regression suites. Verify exact served build and actual account/theme in both live markets, restore original preference, and distinguish separate-device proof from same-browser reload.
