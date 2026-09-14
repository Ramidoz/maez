# Headless Deployment Closure V0 — prepared, qualified, **not applied**

Owner-directed 2026-09-13, after the runtime qualification at `61ce797` was
accepted. The three-category distinction is authoritative here and is not
collapsed anywhere in this document or in the prepared units.

**Nothing was applied.** Linger is still `no`. No canonical unit file was
edited. No service was started, stopped, restarted or reloaded. No model server
was touched. The owner was not logged out. No privilege, capability, group
membership or device permission was requested. The canonical daemon is running
on the same PID it had before this work began.

**Evidence:** `local/digital_body_v0/runtime/closure_*.jsonl` (four stages, all
green). **Code:** `research/body_runtime_v0/{session_discovery,capacity,run_closure}.py`.
**Inert patch set:** `deploy/headless_v0/`. **Tests:** 63 across
`tests/test_body_runtime_v0.py` and `tests/test_headless_deployment_closure.py`.

---

## 1. Exact linger effect, and the owner command

### 1.1 What was measured

| fact | measured |
|---|---|
| `loginctl show-user rohit -p Linger` | **`no`** |
| `/var/lib/systemd/linger/` | exists, **empty** — the marker file is what `enable-linger` creates |
| logind `KillUserProcesses` | **`false`** |
| `user@1000.service` | `active (running)`, `StopWhenUnneeded=no`, `After=user-runtime-dir@1000.service` |
| `user-runtime-dir@1000.service` | `active (exited)` — it owns `/run/user/1000` |
| sessions | 2 — session 1 `Type=wayland Class=user Active=yes`, session 2 `Class=manager` |

### 1.2 The structural proof, obtained without logging out

A transient research unit was created, inspected and stopped
(`maez-research-closure-<random>.service`). Its control group:

```
/user.slice/user-1000.slice/user@1000.service/app.slice/maez-research-closure-1a272203.service
```

The canonical units sit in the same subtree, and a system unit does not:

```
maez.service         /user.slice/user-1000.slice/user@1000.service/app.slice/maez.service
maez-web.service     /user.slice/user-1000.slice/user@1000.service/app.slice/maez-web.service
systemd-logind       /system.slice/systemd-logind.service
```

**This is the mechanism, observable now.** Every user unit lives *inside*
`user@1000.service`'s cgroup. When logind releases the user and that unit stops,
the whole subtree goes with it. `KillUserProcesses=false` does not save them —
that setting governs leftover *session* processes, not the manager's own units.
`/run/user/1000` goes at the same release, taking the session bus socket.

### 1.3 What survives logout

| | linger **off** (today) | linger **on** |
|---|---|---|
| kernel-bound organs | no — no manager exists to run them | **yes** |
| **session-bound unit sense** | no | **yes** — the manager and its bus persist |
| compositor-bound organs | no | **no — linger starts no compositor** |
| `maez.service`, `maez-web.service` | no — both are inside the manager's cgroup | yes |
| `$XDG_RUNTIME_DIR` + session bus socket | removed at user release | persists |
| behaviour at boot | nothing starts until a login | `user@<uid>.service` starts unattended |

The linger-on column is derived from `loginctl(1)` plus the cgroup nesting
measured above. It was **not** demonstrated; demonstrating it requires enabling
linger and logging out.

### 1.4 The owner command

```bash
loginctl enable-linger "$USER"
```

Verify: `loginctl show-user "$USER" -p Linger` → `Linger=yes`; a file named for
the user appears in `/var/lib/systemd/linger/`; `systemctl --user is-system-running`
answers with no session present.

**State plainly before running it:** while linger is on, the user manager and
every *enabled* user unit keep running after logout and start unattended at
boot. That is the point, and it is also a change in what runs on this machine
unattended.

### 1.5 Rollback

```bash
loginctl disable-linger "$USER"
```

Removes the marker file; the manager returns to session-scoped and stops when
the last session ends. Fully reversible, one command, no file edits.

---

## 2. Proposed canonical unit changes (inert)

### 2.1 The GUI coupling, and why a corrected constant is the wrong fix

Re-measured for this closure:

| fact | value |
|---|---|
| live `maez.service` process env | `DISPLAY=:1`, `XAUTHORITY=/run/user/1000/gdm/Xauthority` |
| does `/run/user/1000/gdm/` exist? | **no** |
| `:1` | Xwayland's `GNOME_SETUP_DISPLAY`, not the session display |
| the session display | `:0` (Xwayland pid 3743, `Xwayland :0 -rootless …`) |
| the session's real `XAUTHORITY` | `/run/user/1000/.mutter-Xwaylandauth.90PMV3` |
| `xdotool` installed? | **no** — every X11 path already fails at the missing-binary check |

The real auth filename carries a **per-session random suffix**. Any constant is
wrong after the next login, so the fix is removal plus discovery, never `:0`.

### 2.2 What is prepared

| file | effect | applied |
|---|---|---|
| `patches/0001-remove-gui-coupling-from-maez-template.patch` | drops both `Environment=` lines from `scripts/maez.template.service` | **no** — a test asserts the template still contains `DISPLAY=:1`, and that the patch still applies cleanly |
| `dropins/maez.service.d/10-no-gui-coupling.conf` | `UnsetEnvironment=DISPLAY XAUTHORITY` | **no** |

The installed `~/.config/systemd/user/maez.service` is hand-written, not
rendered from the template, so patching the template alone would leave the
running unit unchanged. `UnsetEnvironment=` (systemd ≥ 228) clears the unit's
own assignments without editing it; removing one file is the whole rollback.

`WAYLAND_DISPLAY` is deliberately **not** unset in the drop-in: the unit does
not set it, it arrives by inheritance, and removing it is a separate decision
with its own blast radius. The prepared `maez-organ@.service` *does* unset it,
because a new headless unit should start clean.

**Expected effect of applying: none on behaviour.** `xdotool` is absent and the
auth path does not exist, so nothing reads either variable successfully today.

---

## 3. GUI session discovery mechanism

`research/body_runtime_v0/session_discovery.py`, driven by
`deploy/headless_v0/bin/maez-discover-session-env` in `ExecStartPre`.

**Four sources, in order of authority:**

1. `systemctl --user show-environment` — where the session's own `DISPLAY`,
   `WAYLAND_DISPLAY` and random `XAUTHORITY` already are;
2. logind session objects — which session is graphical, active, and of what type;
3. the filesystem — which Wayland and X11 sockets exist **and connect**;
4. the session bus — which of portal / a11y / shell names are actually owned.

**Measured against the live session (X-D1):**

```
active graphical session : id 1, Type=wayland, Class=user, Active=yes, Seat=seat0
wayland sockets          : wayland-0 (connectable)
x11 sockets              : :0, :1   — session display is :0, from the manager env
xauthority               : /run/user/1000/.mutter-Xwaylandauth.90PMV3 (readable)
bus names owned          : portal.Desktop ✓  org.a11y.Bus ✓  org.gnome.Shell ✓
exported                 : DBUS_SESSION_BUS_ADDRESS DISPLAY WAYLAND_DISPLAY
                           XAUTHORITY XDG_CURRENT_DESKTOP XDG_RUNTIME_DIR
                           XDG_SESSION_TYPE
```

Every exported value was read from the manager environment; none was
constructed. Three refusals are built in rather than documented:

- an `XAUTHORITY` that is not readable is **withheld**, so the helper fails here
  instead of the organ failing later with a confusing connect error;
- a `DISPLAY` whose socket does not connect is **withheld** for the same reason;
- an ambient `DISPLAY=:99` in the caller's environment is **not echoed** — a
  test passes exactly that and asserts it does not reach the output.

**With no graphical session (bwrap, no session bus):**

```
exit 3   NO_GRAPHICAL_SESSION missing=['compositor_socket', 'manager_environment']
         the environment file is removed; nothing is exported; the organ never starts
```

A note on the scope of that test: bwrap removes *this process's* access to the
compositor resources, not the host's session record, so `loginctl` inside the
sandbox still reports a graphical session. The refusal fires on the two
preconditions that actually matter, which is the honest result.

**No session constants anywhere.** A test parses the discovery module's AST with
docstrings excluded and fails if `:0`, `:1`, `/run/user/1000` or
`gdm/Xauthority` appears in executable code; a second test scans every prepared
unit and drop-in directive for a display number or auth filename.

---

## 4. Organ supervision topology

Five supervised things, and the reason each is separate is measured, not
architectural taste:

| unit | why separate | restart | budget | ceiling |
|---|---|---|---|---|
| `maez.service` (unchanged) | already exists; cognition, not body | unchanged | unchanged | unchanged |
| `maez-organ@%i.service` | one kernel-bound organ per process — X-H3 showed the process boundary is the failure boundary | `on-failure` | 5 / 5 min | `MemoryMax=256M`, `TasksMax=64`, `CPUQuota=25%` |
| `maez-browser-body.service` | **measured**: 610.7 MB across 7 processes, against 24 MB for an organ. One ceiling cannot fit both | `on-failure` | 3 / 5 min | `MemoryMax=1G`, `TasksMax=256`, `CPUQuota=100%`, `KillMode=control-group` |
| `maez-gui-organ@%i.service` | lifetime is the session's, not the body's | `on-failure` | 3 / 5 min | `MemoryMax=512M` |
| `maez-gui.target` | the attachment point; `WantedBy=graphical-session.target` only | — | — | — |

Deliberately **not** split further: the four kernel-bound channels share one
unit template rather than getting bespoke units, and artifact ingestion is a
channel of that template. Nothing was separated for neatness.

**Load-bearing details, each from a measurement:**

- `SuccessExitStatus=3` on every service unit. Exit 3 is the organ refusing
  because a precondition was absent — a truthful outcome, not a fault to
  restart into. Without this, a GUI organ on a headless node would flap.
- `KillMode=control-group` on the browser. X-H2 found 7 descendants; a
  process-only stop leaks them.
- `StartLimit*` in `[Unit]`, not `[Service]`. `systemd-analyze --user verify`
  reported them as unknown keys in `[Service]` — caught by running the verifier
  rather than by reading. All five units now verify clean.
- `CapabilityBoundingSet=` empty on every unit; no `DeviceAllow`, no
  `SupplementaryGroups`, no `AmbientCapabilities`. A test asserts the absence.

**Liveness comes from the OS.** Two libraries were measured and they disagree:

| library | after the thing it wrapped died | |
|---|---|---|
| Playwright | `is_connected()` → **`True`** | did **not** track it (X-H2) |
| dbus_fast | `bus.connected` → **`False`** | tracked it (X-U1) |

A supervisor cannot assume either way. systemd's own process supervision — the
OS signal — behaved identically for both and is what the units rely on.

---

## 5. Session-bound unit sense — raw lifecycle facts for Core

Three cases were produced mechanically. **No coverage verdict is offered.**

| case | what the runtime observed |
|---|---|
| **(a) manager present** | segment `seg_20d07d3cdf2c` opened, `connection_identity {bus: session, unique_name: ":1.401"}`, 577 units listed, closed with `close_reason=sensor_stopped` |
| **(b) manager absent at start** | **no segment was ever minted.** The only record is a precondition refusal naming `session_bus` and `user_manager`; exit 3 |
| **(c) manager lost mid-segment** | segment `seg_edc60d936465` opened with a connection identity, then the transport was cut at a recorded wall time. Next call raised `OSError: [Errno 9] Bad file descriptor`; `bus.connected` → `False`; segment closed with `close_reason=transport_lost` and a `closed_mono` |

Case (c) was produced by a **relay socket** this process owns: unit sense
connected through it and the relay was closed underneath. The real session bus,
the user manager and every canonical unit were untouched.

**The distinction Core needs:** (b) and (c) differ by whether a `segment_id` and
a connection identity were ever minted. In (b) there is no interval to have
covered; in (c) there is an interval with a start, an end, and a named reason.

The runtime also returns the inputs Core's own `gap_record()` builder would
take — `closed_segment_id`, `closed_mono`, and the fact that a new segment would
supply `opened_mono` — **without building one**, because whether that interval
is a gap is Core's ruling. The four candidate rulings (`unavailable`,
`unstarted`, `segment_ended`, `gapped`) are listed in the evidence as *not ruled
here*.

---

## 6. Storage / cadence — a quantified requirement for Core

**Measured (X-H6, 25.03 s, four channels, 32-core host):** 8.57 MB written,
5.23 % of one core, 94.1 MB RSS. Per-record sizes:

| channel | bytes/record |
|---|---|
| process | 187,468 |
| device | 159,806 |
| socket | 33,042 |
| resource | 1,720 |

**Candidate cadences, straight-line from those numbers** (GB/day, all four
channels, against 467.8 GB free on `/home`):

| regime | process | device | socket | resource | **total** | **horizon** |
|---|---|---|---|---|---|---|
| 1 Hz | 16.20 | 13.81 | 2.85 | 0.15 | **33.01** | **14 days** |
| 0.2 Hz (5 s) | 3.24 | 2.76 | 0.57 | 0.03 | **6.60** | **71 days** |
| 1/min | 0.27 | 0.23 | 0.05 | 0.00 | **0.55** | **850 days** |
| 1/5 min | 0.054 | 0.046 | 0.010 | 0.000 | **0.11** | **4,252 days** |
| digest-only @1 Hz | 0.052 | 0.052 | 0.052 | 0.052 | **0.21** | **2,256 days** |

*(The 29.58 GB/day figure in the runtime qualification was the measured mix —
device at 0.2 Hz. 33.01 is all four at 1 Hz.)*

**CPU is not a constraint at any of these:** 5.24 % of one core, 0.164 % of the
host, at the most expensive regime measured.

**Which payloads dominate:** process and device together are **91 %** of the
bytes at 1 Hz, and both are large because the full table is retained per record.
Socket is 9 %; resource is negligible. Any cadence decision that leaves process
and device at full payload dominates the total regardless of the others.

**The decision handed to Core:** what may be dropped, digested, or sampled less
without damaging a coverage claim. The runtime does not decide it and has not
pre-empted it with a default.

**The mechanism, built and tested** (`capacity.py`, X-C1):

- `Budget(bytes_per_hour, records_per_hour, max_total_bytes, min_free_disk_bytes)`
  — Core sets the numbers.
- `admit(bytes)` returns `admitted` or a named refusal
  (`refused_byte_budget` / `refused_record_budget` / `refused_disk_floor`), and
  **every refusal writes a record** with counts, reasons and the refused span.
  Measured: 10 admitted, 2 refused, 2 refusal records, span recorded.
- `note_cadence_change()` is the **only** sanctioned way to sample less, and it
  writes both intervals and the reason. There is no silent mode — a test asserts
  the mode set is exactly `{refuse, cadence_change}`.
- On a disk floor the governor **refuses and says so**; it does not quietly
  lengthen the interval. A test asserts `cadence_changes == []` after a floor
  refusal.
- The closing record carries `refused_records`, `refused_bytes`,
  `refusal_reasons` and the span, and names Core as the owner of the coverage
  question. A test asserts no verdict word appears in it.

---

## 7. Virtual rendered surfaces — final donor decision

**A virtual surface is created only when rendered pixels themselves are the
evidence.** Native digital sensing must not depend on one, and none of the seven
kernel-bound organs does. Nothing was installed.

| candidate | installed | solves | exposes real buffers | decision |
|---|---|---|---|---|
| **Chromium's own headless renderer** | ✅ present | web pages rendered without any display server | **yes** — CDP `Page.captureScreenshot` / `screencastFrame`, in-process | **use for web pixels. Install nothing** |
| **Weston headless backend** | ❌ (`14.0.2-5` available) | a real Wayland compositor with no output hardware | yes — and it drives `xdg-desktop-portal` + PipeWire, the path the Native Visual Sensor is **already qualified against** | **the donor for desktop pixels on a headless node, when one is needed** |
| **Xvfb** | ❌ (`2:21.1.22-1ubuntu1`) | X11-only applications with no X server | yes, but an in-memory X framebuffer needing an X-specific capture path that exists nowhere in this repo | **only if X11-only software is ever required** |
| **Cage** | ❌ (`0.2.1-1`) | single-application wlroots kiosk | yes, with a wlroots headless backend | **no concrete need; do not install** |
| **Xephyr** | ❌ | nested X inside an existing display | yes — but needs a display, so it does not solve the headless case | **not applicable** |

The Weston-over-Xvfb choice is not a preference: Weston reuses the already
qualified portal/PipeWire acquisition backend, so the rendered-surface nerve
would need no second acquisition path. Xvfb would require one.

---

## 8. Multi-node runtime portability

| runtime piece | generic Linux | systemd | GNOME | Wayland | NVIDIA | this host | Jetson (L4T) | generic headless server |
|---|---|---|---|---|---|---|---|---|
| `/proc` + psutil | ✅ | | | | | ✅ | ✅ | ✅ |
| sysfs device census | ✅ | | | | | ✅ | ✅ | ✅ |
| inotify (ctypes) | ✅ | | | | | ✅ | ✅ | ✅ |
| `/proc/net` sockets | ✅ | | | | | ✅ | ✅ | ✅ |
| udev events | ✅ | ✅ | | | | ✅ | ✅ | ✅ |
| **user manager / unit sense** | | ✅ | | | | ✅ | ✅ (L4T is systemd) | ✅ **needs linger from day one** |
| session bus | | ✅ (or dbus-launch) | | | | ✅ | ✅ | ✅ with linger |
| Chromium headless | ✅ | | | | | ✅ x86_64 | ⚠ **arm64 bundle not downloaded** | ✅ per-arch bundle |
| portal ScreenCast | | | | ✅ | | ✅ | ❌ headless has none | ❌ unless a compositor is added |
| active-window sense | | | ✅ | | | ✅ | ❌ | ❌ |
| AT-SPI | | | | | | ✅ | ❌ | ❌ |
| GPU in resource sense | | | | | ✅ | ✅ `nvidia-smi` | ❌ **`tegrastats` instead** | varies |

**Runtime consequences for a second node, in the order they bite:**

1. **Linger is per node**, and a headless node needs it (or a system-scope unit)
   from the start — there is no session there to hold the manager up.
2. The **backend** is replaced, the contract is not. `session_discovery.py` and
   the organ contracts contain no hostname, display number, GPU name or device
   path.
3. **Arch-specific bundles** (Chromium arm64) are a per-node provisioning step.
4. **GPU naming differs**; its absence is a fact, not a deficiency.
5. Compositor-bound organs simply never start on a headless node. That is the
   designed outcome of `maez-gui.target` being `WantedBy=graphical-session.target`.

`body_node_id` semantics are Core's and were not touched.

---

## 9. The inert patch set

`deploy/headless_v0/` — eight files, none installed, none referenced.

```
README.md                                          what it is, why the drop-in exists
APPLY.md                                           the owner commands, each with rollback
patches/0001-remove-gui-coupling-from-maez-template.patch
dropins/maez.service.d/10-no-gui-coupling.conf     UnsetEnvironment=DISPLAY XAUTHORITY
units/maez-body.target                             headless body group
units/maez-organ@.service                          one kernel-bound organ
units/maez-browser-body.service                    the browser, 1G ceiling, cgroup kill
units/maez-gui.target                              WantedBy=graphical-session.target
units/maez-gui-organ@.service                      ExecStartPre discovery, exit 3 = no session
bin/maez-discover-session-env                      the discovery helper (smoke-tested both ways)
```

**Inertness is tested, not asserted:**

- no canonical path references `headless_v0` (grep over `core daemon skills memory scripts`);
- no prepared unit is present in `~/.config/systemd/user/`;
- the canonical template still contains `Environment=DISPLAY=:1`;
- `git apply --check` on the prepared patch passes — it still applies, and has not been applied.

All five unit files pass `systemd-analyze --user verify` clean. The verifier
also reports, correctly, that `%h/maez/deploy/headless_v0/bin/…` does not exist
in the main checkout — the helper lives only on this branch, so the GUI unit is
not installable until the branch is merged. That is a property, not a defect.

**Commit:** the patch set is committed to the branch, unapplied.

---

## 10. Tests

63 tests, green in the canonical venv.

| file | count | pins |
|---|---|---|
| `tests/test_body_runtime_v0.py` | 33 | no health word is a runtime state; process-group isolation; restart policy, budget, backoff; reverse-rank shutdown; probe_failed ≠ absent; scenarios built by removal only; **mutating verbs never target a literal unit name** |
| `tests/test_headless_deployment_closure.py` | 30 | inertness (four ways); no session constant in any unit, drop-in or in discovery code; headless units declare no graphical dependency and unset the GUI environment; `SuccessExitStatus=3`; resource ceilings; no capability requested; `KillMode=control-group`; `StartLimit*` in `[Unit]`; capacity refusals always recorded; no silent mode; governor rules on nothing; linger not enabled on this host |

Two test bugs were found and fixed by running them rather than trusting them: a
naive `[Service]` substring split that cut sections at a comment mentioning
`[Service]`, and an over-broad mutation check that would have forbidden the
research fixture the brief asks for.

---

## 11. Exact changes that still require owner authorization

In dependency order. **None has been performed.**

| # | action | reversibility | blocked on |
|---|---|---|---|
| 1 | install `10-no-gui-coupling.conf`, `daemon-reload`, let the daemon restart naturally | delete one file + reload | nothing — expected behavioural effect is none |
| 1b | `git apply` the template patch | `git apply -R` | nothing |
| 2 | `loginctl enable-linger "$USER"` | `loginctl disable-linger` | owner judgement on unattended operation |
| 3 | install `maez-body.target`, `maez-organ@.service`, `maez-browser-body.service` | disable + delete + reload | **the entry points `maez_body.organ` / `maez_body.browser` do not exist.** Promoting the research organs into a canonical package is a separate authorization |
| 4 | install `maez-gui.target`, `maez-gui-organ@.service` | disable + delete + reload | same, plus `maez_body.gui_organ` |
| 5 | a retention/cadence contract for the proprioception sinks | — | **Core's ruling** (§6) |
| 6 | a coverage ruling on session-bound unit sense | — | **Core's ruling** (§5) |

Step 3 is the honest blocker: the prepared units reference modules that do not
exist yet. They were written now so the deployment shape is settled and
reviewable, not so they could be installed today.

---

## 12. What this stage did not change

No canonical unit file edited. No service started, stopped, restarted or
reloaded. Linger not enabled — no executed argv in this package contains
`enable-linger`, asserted by AST. No package installed. No privilege,
capability, group membership or device permission requested. The owner's session
untouched; the only unit created was a transient research-named one, stopped and
proven gone. No canonical module imports the research package. No change to the
Afferent Bus, `afferent.ref@1`, coverage semantics, organ registry semantics,
topology or state folds, `body_node_id`, the Action Spine, evidence standing,
Formation, Recognition, Delivery, Dream, memory, E1, learning, attention,
personality, or the creation manifest. Native Visual Sensor V0 keeps its
standing: research-qualified, optional, not activated.
