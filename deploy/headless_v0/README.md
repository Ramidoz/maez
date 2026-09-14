# Headless Deployment Closure V0 — INERT patch set

**Nothing in this directory is installed, enabled, referenced, or applied.**
No file here is read by any running process. `deploy/` is not on any load path,
no unit here is in `~/.config/systemd/user/`, and a contract test
(`tests/test_headless_deployment_closure.py`) fails if any canonical module,
script, or installed unit references it.

Prepared 2026-09-13 from the measurements in
`docs/superpowers/specs/2026-09-13-headless-deployment-closure-v0.md`.
Applying any of it is an owner action and is listed in `APPLY.md`.

## What is here

| path | what it would do | applied? |
|---|---|---|
| `patches/0001-remove-gui-coupling-from-maez-template.patch` | removes `Environment=DISPLAY=:1` and `Environment=XAUTHORITY=…` from `scripts/maez.template.service` | **no** |
| `dropins/maez.service.d/10-no-gui-coupling.conf` | `UnsetEnvironment=DISPLAY XAUTHORITY` for the *installed* unit, which is hand-written and not generated from the template | **no** |
| `units/maez-body.target` | groups the headless body organs | **no** |
| `units/maez-organ@.service` | one supervised kernel-bound organ, templated by channel | **no** |
| `units/maez-browser-body.service` | the Browser Body, separately supervised (1 GB ceiling) | **no** |
| `units/maez-gui.target` | groups compositor-bound organs; pulled in by `graphical-session.target` only | **no** |
| `units/maez-gui-organ@.service` | one compositor-bound organ, with discovery in `ExecStartPre` | **no** |
| `bin/maez-discover-session-env` | mechanical session discovery → an `EnvironmentFile` for one start | **no** |

## Why the installed unit needs a drop-in rather than the patch

`~/.config/systemd/user/maez.service` is hand-written ("user scoped recovery"),
not rendered from `scripts/maez.template.service`. Patching the template alone
would leave the running unit unchanged. `UnsetEnvironment=` (systemd ≥ 228)
clears an assignment the unit makes without editing the unit file, so the drop-in
is additive and removable by deleting one file.

## What is deliberately NOT here

- No `loginctl enable-linger`. That is an owner command, not a file.
- No corrected `DISPLAY=:0` and no Mutter auth path. Both are session-specific;
  `bin/maez-discover-session-env` reads them at start instead.
- No changes to any organ's semantics, record schema, standing, coverage,
  `body_node_id`, or the Afferent Bus.
