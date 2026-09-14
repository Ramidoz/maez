# Headless Deployment Base — ACTIVATION RECORD

**Standing: `MAEZ_HEADLESS_DEPLOYMENT_BASE_LIVE` / `NATURAL_LOGOUT_OR_BOOT_WITNESS_PENDING`**

Owner-authorized 2026-09-13. Applied only the deployment base required for
**canonical Maez itself** to survive headlessly. No future body unit was
installed. No model server was restarted. The owner was not logged out and the
machine was not rebooted.

Prepared and qualified in
`docs/superpowers/specs/2026-09-13-headless-deployment-closure-v0.md` (`22a44ea`).

---

## 1. Scope decision, and what was deliberately left alone

The survey found two different situations, and they were treated differently.

| unit | situation | action |
|---|---|---|
| `maez.service` | **hardcodes** `DISPLAY=:1`, `XAUTHORITY=/run/user/1000/gdm/Xauthority` in its own `Environment=` | drop-in + restart |
| `maez-web.service` | **inherits** `DISPLAY=:0`, `XAUTHORITY=…mutter-Xwaylandauth.90PMV3` from the user manager | drop-in + restart |
| `llama-judge.service` | inherits the same three | **not touched** — a model server; §3 forbids restarting one, and an inert drop-in there would be a canonical change with no effect this session |
| `minicheck-verifier.service` | inherits | **not touched** — same reason |
| `maez-searxng.service` | inherits | **not touched** — search backend, same reason |

The three untouched units inherit GUI variables but require no graphical
session; nothing in them reads `DISPLAY`. Under linger with no session those
variables will simply be absent. Whether to add the same drop-in to them at
their next natural restart is a separate, smaller decision and is **not** made
here.

`scripts/maez.template.service` was **not** patched. The authorization covered
"existing canonical service units"; the template governs future installs and is
governed by "make no other canonical change". It still contains
`Environment=DISPLAY=:1`, verified after activation.

**Safety check before restarting.** Every `DISPLAY` consumer in the shared
library is a guard, not a requirement, and each already evaluated false:

| consumer | before | after |
|---|---|---|
| `fast_prompt_builder`, `identity_reply` | `DISPLAY and desktop_session_reachable()` — already `False`, because `xdotool` is **absent** | `False` |
| `body_capabilities.desktop_session_reachable()` | returns `False` at the missing-binary check before `DISPLAY` is read | unchanged |
| `desktop_presence_state` | takes the **Wayland** branch (`XDG_SESSION_TYPE=wayland`); never reaches the `DISPLAY` test | unchanged |
| `ambient._raw_active_window` | Wayland branch first; `xdotool` absent → `None` | unchanged |

No behavioural change was expected, and none was observed.

---

## 2. The exact drop-ins installed

Two files, each containing **only** an `UnsetEnvironment=` line. Both unit
files themselves are byte-identical to before.

```
/home/rohit/.config/systemd/user/maez.service.d/80-no-gui-coupling.conf
  sha256 4e66748fc786c935d98a598dd654865944c80b1d7730a01323dcaa06691b4010
  (identical to deploy/headless_v0/dropins/maez.service.d/10-no-gui-coupling.conf)

/home/rohit/.config/systemd/user/maez-web.service.d/80-no-gui-coupling.conf
  sha256 fa51dc29a07ac01248c131127af1b13798ce357f52483cdfe76e95f0d7f9e071
  (recorded in the repo at deploy/headless_v0/dropins/maez-web.service.d/10-no-gui-coupling.conf)
```

Directive content of both, comments stripped:

```ini
[Service]
UnsetEnvironment=DISPLAY XAUTHORITY
```

`WAYLAND_DISPLAY` was **not** unset: it was not part of the authorized change,
and removing it would alter which branch the desktop-presence sensor takes.

Numbered `80-` so it applies after the existing `10-`…`70-` drop-ins on
`maez.service`. Unit files unchanged:

```
maez.service      dbf58a0bc16c68d84042aa05e99a509612bd9679af09b435abd4106609ab0897
maez-web.service  912fc9ee822b0b0f3ec66d7ceee07c813c47b756ef9b90d5cf57180e99af17ad
```
(identical before and after)

---

## 3. Linger

```bash
loginctl enable-linger rohit      # exit 0, no polkit prompt required
```

| check | result |
|---|---|
| `Linger` | **`yes`** |
| marker file | `/var/lib/systemd/linger/rohit` created 21:08 |
| user manager identity | **unchanged** — `MainPID=2660`, `InvocationID=2f4f4837d8084ec3bdbb850cde3c2498`, started 2026-09-10 20:49:39. The same manager continued through this session |
| compositor created | **none** — sessions still 2 (one `wayland/user`, one `manager`); `gnome-shell` 1, `Xwayland` 1, both the pre-existing processes |
| new privilege to Maez organs | **none** — `CapabilityBoundingSet` on both restarted units hashes identical to an untouched unit (`maez-watchdog`), i.e. systemd's default for user units; the drop-ins contain no capability, user, or group directive |

**Rollback:** `loginctl disable-linger "$USER"`.

---

## 4. Units restarted, before and after

Only the two Maez core units were restarted.

| unit | PID before → after | InvocationID before → after | NRestarts |
|---|---|---|---|
| `maez.service` | **455948 → 1046126** | `48b518bd…` → `88616f04…` | **0** |
| `maez-web.service` | **455949 → 1046743** | `bf445197…` → `e9337dcd…` | **0** |

Not restarted, PIDs identical before and after:

| unit | PID |
|---|---|
| `llama-server.service` | 2763 |
| `llama-judge.service` | 5861 |
| `minicheck-verifier.service` | 7994 |
| `maez-searxng.service` | 5862 |
| `maez-watchdog.service` | 2767 |

---

## 5. Environment, before and after

| process | before | after |
|---|---|---|
| `maez.service` | `DISPLAY=:1`, `XAUTHORITY=/run/user/1000/gdm/Xauthority`, `WAYLAND_DISPLAY=wayland-0` | **`WAYLAND_DISPLAY=wayland-0` only** — `DISPLAY` and `XAUTHORITY` absent |
| `maez-web.service` | `DISPLAY=:0`, `XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.90PMV3`, `WAYLAND_DISPLAY=wayland-0` | **`WAYLAND_DISPLAY=wayland-0` only** — `DISPLAY` and `XAUTHORITY` absent |

Read from `/proc/<pid>/environ` of the live processes in both cases.

---

## 6. Startup verification

| check | result |
|---|---|
| both units active | ✅ `active (running)` |
| restart loop | ✅ `NRestarts=0` on both; PIDs stable across a later re-check |
| tracebacks / import / name errors | ✅ **0** in the daemon log since restart; **0** in the web log |
| `ERROR` / `CRITICAL` lines | ✅ **0** since restart |
| graceful predecessor shutdown | ✅ continuity capsule written (`graceful_shutdown`, 1019 bytes); `runtime_presence: clean shutdown marked` |
| identity continuity | ✅ `Identity ledger: startup fingerprint unchanged (continuity_id=474f9e498eba)` |
| memory loaded | ✅ raw 44,488 · daily 61 · core 178 |
| formation epoch | ✅ `formation epoch active: 2026-09-05T13:18:31Z` — unchanged |
| witness sinks armed | ✅ occurrence_archive, promotion_decisions, candidate_delivery, speaker_atomic_turns, revision_ancestry, capability_access, c1b_pre_planner |
| **Telegram reconnect** | ✅ `[Telegram] Connected to Telegram (polling mode)` |
| WebSocket surface | ✅ `server listening on 127.0.0.1:11436` |
| cockpit surfaces | ✅ `/cockpit` 200, `/cockpit/v3/` 200, `/api/v1/daemon/state` 200, `/api/v3/cockpit/life` 200 |
| S7 web→daemon channel | ✅ `/api/v1/daemon/state` returned real state (`status alive, running true`), which requires the internal-channel token |
| model alias unchanged | ✅ configured `qwen36-27b` / served `qwen38-27b` — identical to before |
| model backends | ✅ 8080, 8081, 8083, 8888 all reachable, none restarted |
| cycles progressing | ✅ 1 → 2 → 4 |
| unexpected canonical config change | ✅ none — unit file hashes identical, no other file written |

---

## 7. No future body unit was installed

```
~/.config/systemd/user/  — maez-body / maez-organ / maez-gui / maez-browser-body: none present
```

`maez_body.organ`, `maez_body.browser` and `maez_body.gui_organ` do not exist and
nothing referencing them was installed or started. The prepared units remain
inert in `deploy/headless_v0/units/`, awaiting the canonical packages Core is
preparing separately.

No compositor-bound organ was activated or repaired: no ScreenCast, no AT-SPI,
no active-window sense, no virtual compositor, no GUI helper. The session
discovery mechanism remains prepared only.

---

## 8. Rollback

Each step reverses independently, in any order.

```bash
# GUI coupling (returns DISPLAY/XAUTHORITY at the units' next restart)
rm ~/.config/systemd/user/maez.service.d/80-no-gui-coupling.conf
rm ~/.config/systemd/user/maez-web.service.d/80-no-gui-coupling.conf
systemctl --user daemon-reload

# linger (manager returns to session-scoped)
loginctl disable-linger "$USER"
```

Neither rollback requires a restart to be safe; both take effect at the units'
next natural restart, and linger's takes effect at the next logout.

---

## 9. Standing, stated precisely

**`MAEZ_HEADLESS_DEPLOYMENT_BASE_LIVE`** — the base is applied and the running
organism is verified healthy on it.

**`NATURAL_LOGOUT_OR_BOOT_WITNESS_PENDING`** — no logout and no reboot occurred,
so **live end-to-end logout survival has not been witnessed**. What is
established is structural: linger is on, the marker file exists, the manager is
the same one, and the measured cgroup nesting
(`/user.slice/user-1000.slice/user@1000.service/app.slice/maez.service`) is what
logout acts on. Whether the manager and these units actually persist across a
real logout, and start unattended after a real boot, is for the next natural
logout or reboot to establish. It must not be manufactured.
