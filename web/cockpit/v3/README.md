# Cockpit V3 — observer shell (flag-gated, off by default)

Served at `/cockpit/v3/` only when `MAEZ_COCKPIT_V3` is strictly on. `/cockpit`
keeps serving V2 regardless of this flag.

- **Observer.** No mutation endpoint is called from this bundle, none of the V2
  store's write methods are invoked, and only read-only V2 components are
  embedded (`tests/test_cockpit_v3_frontend.py` pins this). Actions & Approvals
  render read-only until the C2–C5 authority audit completes.
- **Reuse by URL, not by fork.** `/cockpit/v3/vendor/*` serves the V2 vendor
  bundles; `/cockpit/v3/lib/{sim,terminal-ui}.jsx` serve the V2 store and
  component bundle. `index.html` is the only V3 asset.
- **Read models:** `/api/v3/cockpit/life`, `/api/v3/cockpit/turns`,
  `/api/v3/cockpit/turn/<trace_id>` (owner-private, flag-gated), plus the
  existing `/api/v1/daemon/state`, `/api/v2/cockpit/state`, `/api/v1/services`,
  `/api/v1/rail/timeline`, `/api/v2/cockpit/approvals` (GET).
- **Vocabulary:** every statement carries a standing mark (● witnessed · ◐
  derived · ◌ unknown); birth phase comes only from the authoritative
  `birth_phase` condition; model identity is shown as requested /
  server-reported / verified weights.
- Design: `docs/superpowers/specs/2026-09-05-cockpit-legibility-body-v1-AUDIT.md`.
