# Headless Body Runtime V0 — qualification (runtime mechanics only, nothing applied)

Owner-directed 2026-09-13. **Design and measurement only.** No canonical unit
file is changed, no service is started, stopped or restarted, linger is not
enabled, no package is installed, no privilege is requested, and no body is
admitted to cognition. Everything below was measured on this host on 2026-09-13
unless a row says otherwise.

**Ownership line.** Core owns Afferent Bus semantics, evidence contracts,
coverage semantics, body topology and state, Action Spine joins, `body_node_id`,
and research→canonical admission. This document owns only the **runtime**: what
the substrate must supply for an organ process to start, how organ processes are
supervised, and what changes between a logged-in desktop and a headless node.
Section 13 lists the two places where runtime work touched a semantic edge and
hands them back to Core rather than deciding them.

**Code:** `research/body_runtime_v0/` (4 modules), `tests/test_body_runtime_v0.py`
(32 contract tests, green in both the canonical venv and the research venv).
**Evidence:** `local/digital_body_v0/runtime/qualification_1a758f656e.jsonl` —
one end-to-end run, all nine stages, in this worktree's research root.

---

## 0. A naming collision, resolved

The brief uses `H0–H4` for deployment scenarios and `H1–H7` for experiments.
They are different things and one of them would have been misread. Throughout:

- **`S-H0` … `S-H4`** — deployment scenarios (§1).
- **`X-H1` … `X-H7`** — the seven experiments (§4).

---

## 1. Headless runtime matrix

### 1.1 How each scenario was produced

| scenario | definition | how it was produced here | standing |
|---|---|---|---|
| **S-H0** | logged-in desktop session | the live session as it is | **measured** |
| **S-H1** | graphical session absent, user manager available | child process with `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY` removed | **measured** |
| **S-H2** | no graphical session, no monitor | `bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs $XDG_RUNTIME_DIR --tmpfs /tmp`, GUI variables and the bus address unset — the session bus, Wayland/X sockets, portal, a11y bus and user manager all genuinely unreachable | **measured** |
| **S-H3** | no interactive login session, user manager kept by linger | **not produced.** It needs `loginctl enable-linger` plus a logout; both are owner actions and neither was taken | **reasoned from mechanism + X-H5 census** |
| **S-H4** | future remote/headless Linux node | **not produced.** No second node is reachable | **reasoned from the X-H7 backend census** |

Two honest limits of the S-H2 construction, recorded so nothing is over-read:
the host's login session still exists (bwrap removes this *process's* access, not
the host's session), and `--dev` also hides `/dev/nvidia*`, so a GPU probe reads
absent for a sandbox reason rather than a headless one.

### 1.2 Precondition presence by scenario (measured)

| precondition | S-H0 | S-H1 | S-H2 |
|---|---|---|---|
| `proc_fs`, `sys_fs`, `inotify`, `loopback_net`, `xdg_runtime_dir`, `system_bus`, `browser_bundle` | present | present | **present** |
| `display_env`, `wayland_env`, `wayland_socket`, `x11_socket` | present | **absent** | absent |
| `session_bus`, `user_manager`, `portal_desktop`, `a11y_bus`, `gnome_shell` | present | **present** | **absent** |
| `nvidia_smi` | present | present | absent *(sandbox `--dev`, not headlessness)* |

**The single most useful line in this table:** removing `DISPLAY` and
`WAYLAND_DISPLAY` (S-H1) does **not** make a compositor unreachable. GNOME Shell,
the portal and the a11y bus are reached over the **session bus**, not through
`DISPLAY`. The variable that actually gates the GUI organs is
`DBUS_SESSION_BUS_ADDRESS` / `$XDG_RUNTIME_DIR/bus`. This is why the stale
`DISPLAY=:1` in `maez.service` (§7) is both wrong and largely beside the point.

### 1.3 Organ capability matrix (measured; `startable` = its own declared preconditions are openable)

| organ | backend it opens | S-H0 | S-H1 | S-H2 | missing under S-H2 | `requires_gui` |
|---|---|---|---|---|---|---|
| process sense | `/proc` + psutil | ✅ | ✅ | ✅ | — | no |
| socket sense | `psutil.net_connections` | ✅ | ✅ | ✅ | — | no |
| filesystem sense | kernel inotify (ctypes) | ✅ | ✅ | ✅ | — | no |
| device census | sysfs read-only | ✅ | ✅ | ✅ | — | no |
| resource sense | `/proc/{stat,meminfo,…}` + statvfs | ✅ | ✅ | ✅ | — | no |
| artifact ingestion | files + loopback HTTP | ✅ | ✅ | ✅ | — | no |
| headless Browser Body | Playwright Chromium headless shell | ✅ | ✅ | ✅ | — | no |
| **systemd user-unit sense** | systemd user manager over the **session bus** | ✅ | ✅ | ❌ | `session_bus`, `user_manager` | **no, but session-bound** |
| rendered-surface nerve | xdg-desktop-portal ScreenCast + PipeWire | ✅ | ✅ | ❌ | `session_bus`, `portal_desktop` | yes |
| active-window sensor | GNOME Shell / Mutter D-Bus | ✅ | ✅ | ❌ | `session_bus`, `gnome_shell` | yes |
| AT-SPI sensor | AT-SPI2 accessibility bus | ✅ | ✅ | ❌ | `session_bus`, `a11y_bus` | yes |

### 1.4 The third category the brief's binary did not have

The brief splits organs into headless-capable and GUI-requiring. The measurement
shows **three** categories, and the middle one is the deployment-critical one:

| category | organs | survives logout? | survives with linger? |
|---|---|---|---|
| **kernel-bound** — `/proc`, sysfs, inotify, sockets, loopback, browser bundle | process, socket, filesystem, device, resource, artifact, Browser Body | **yes** (nothing it opens is session-scoped) | yes |
| **session-bound, not GUI** — the user manager's own bus | **systemd user-unit sense** | **no** — the bus lives in `$XDG_RUNTIME_DIR`, which logind removes | **yes** — this is exactly what linger buys |
| **compositor-bound** | rendered surface, active window, AT-SPI | no | **still no** — linger creates no compositor |

Putting unit sense in the "headless" column because it needs no monitor would be
wrong: it dies at logout for the same reason the compositor organs do, and unlike
them it comes back under linger. Section 6 and §7 depend on this distinction.

### 1.5 S-H3 and S-H4, reasoned rather than claimed

**S-H3 (linger, no login session).** Kernel-bound organs are unaffected — nothing
they open is session-scoped. Unit sense returns, because linger keeps
`user@1000.service` and `$XDG_RUNTIME_DIR` alive. Compositor-bound organs stay
unavailable and must refuse; linger starts no compositor. This is derived from the
X-H5 census plus documented `systemd-logind` behaviour, **not** demonstrated.

**S-H4 (another Linux node).** From the X-H7 census: kernel-bound organs port to
any Linux; unit sense ports to any *systemd* Linux; GNOME- and portal-bound organs
do not port at all without an equivalent compositor stack; `nvidia-smi` is
NVIDIA-only (Jetson uses `tegrastats`); the Chromium bundle needs its own arm64
download. Not demonstrated — no second node was reachable.

---

## 2. Runtime architecture

```
                    ┌──────────── body runtime (headless, no GUI env) ───────────┐
                    │                                                            │
  systemd user      │   maez-body.target                                         │
  manager           │      ├── maez-organ@process.service    kernel-bound        │
  (or linger)       │      ├── maez-organ@socket.service     kernel-bound        │
                    │      ├── maez-organ@filesystem.service kernel-bound        │
                    │      ├── maez-organ@device.service     kernel-bound        │
                    │      ├── maez-organ@resource.service   kernel-bound        │
                    │      ├── maez-organ@artifact.service   kernel-bound        │
                    │      ├── maez-browser-body.service     kernel-bound        │
                    │      └── maez-organ@unit.service       session-bound       │
                    │                                                            │
                    └────────────────────────────────────────────────────────────┘
                                             ▲
                                             │ organ-local evidence (Core's contracts)
                    ┌────────────────────────┴───────────────────────────────────┐
                    │  maez-gui.target  — attaches to a graphical session, or     │
                    │  is simply not started; never a dependency of the above     │
                    │      ├── maez-gui-organ@active-window.service               │
                    │      ├── maez-gui-organ@atspi.service                       │
                    │      └── maez-gui-organ@rendered-surface.service            │
                    └────────────────────────────────────────────────────────────┘
```

Four rules, each a consequence of a measurement above:

1. **One organ, one process.** Failure isolation is the process boundary; X-H3
   demonstrates it. Nothing is shared between organ processes but the filesystem
   sinks Core's contracts define.
2. **Preconditions are opened, not assumed.** An organ probes what it needs and
   **refuses by naming what was missing** (exit 3 + a `PRECONDITION_ABSENT`
   record). It never starts and produces a reading it could not take.
3. **The headless body never inherits GUI variables.** GUI helpers acquire the
   session environment themselves, at start, from the running session (§8).
4. **The runtime records facts, not verdicts.** `process_state` is one of
   `not_started / running / exited / signalled / restart_pending /
   restart_suppressed / stopped`, with exit codes, signals and two clocks. The
   mapping from these to any availability or coverage claim is Core's; the
   supervisor has no health word and a test enforces that.

---

## 3. Organ supervision

### 3.1 Mechanics (implemented and measured in `supervisor.py`)

| mechanic | what it does | measured by |
|---|---|---|
| **process topology** | each organ gets `setsid()` — its own process group, so a signal to one can never reach another | contract test + X-H3 |
| **restart policy** | `never` / `on_failure` / `always`; `on_failure` excludes a clean `exit 0` | X-H3 |
| **restart budget** | N restarts inside a window; exceeding it emits `restart_suppressed` with reason `burst:3>=3 in 60.0s` and stops trying | X-H3 |
| **backoff** | delay × factor, capped at a ceiling | contract test |
| **resource limits** | per-organ `RLIMIT_AS / CPU / NOFILE / NPROC / CORE` applied in the child before exec | contract test |
| **shutdown ordering** | stop runs in the exact reverse of start rank; `SIGTERM`, then `SIGKILL` to the process group after a timeout, recorded as `escalated_to_sigkill` | contract test |
| **failure isolation** | one organ's spawn failure does not stop `start_all`; one organ's death touches no other's budget | X-H3 + contract tests |

### 3.2 What the supervisor deliberately does not do

It emits no `healthy`, `available`, `degraded` or `ok`. Those are Core's evidence
semantics. A test parses the module and fails if any such string becomes a state.
The supervisor's output is the input to whatever Core defines, not a shortcut past it.

### 3.3 Proposed per-organ policy (proposal; numbers from §5)

| organ | restart | budget | `MemoryMax` | `CPUQuota` | start rank | stop rank |
|---|---|---|---|---|---|---|
| resource | on_failure | 5 / 5 min | 128M | 10% | 10 | last |
| process | on_failure | 5 / 5 min | 256M | 25% | 11 | — |
| socket | on_failure | 5 / 5 min | 256M | 25% | 12 | — |
| filesystem | on_failure | 5 / 5 min | 256M | 25% | 13 | — |
| device | on_failure | 3 / 5 min | 256M | 10% | 14 | — |
| artifact | on_failure | 3 / 5 min | 512M | 50% | 20 | — |
| unit (session-bound) | on_failure | 3 / 5 min | 128M | 10% | 30 | — |
| browser body | on_failure | 3 / 5 min | **1G** | 100% | 40 | first |

Browser gets 1G because its measured peak was 611 MB across 7 processes (§5).

---

## 4. Experiment results (X-H1 … X-H7)

All nine stages green in one end-to-end run (`run_id 1a758f656e`).

### X-H1 — no GUI variables ✅

Four kernel-bound organs plus two GUI organs under one supervisor, all children
started with `DISPLAY` and `WAYLAND_DISPLAY` removed.

- Every kernel-bound organ produced real `sensor_record`s and exited 0.
- Both GUI organs exited without taking the runtime down.
- The supervisor kept serving the remaining organs throughout.

**A finding this experiment produced rather than confirmed:** under S-H1 the GUI
organs did **not** refuse — their preconditions were genuinely present, because
the session bus still reached GNOME Shell and the a11y bus. Removing `DISPLAY`
is not a headless test for a D-Bus organ. That is what motivated X-H1b.

### X-H1b — no compositor at all (S-H2) ✅

Same organs inside the bwrap sandbox with no session bus.

| channel | exit | sensor records | refusal |
|---|---|---|---|
| process, socket, device, resource | 0 | 2 each | — |
| `gui_active_window` | **3** | 0 | `PRECONDITION_ABSENT: session_bus, gnome_shell` |
| `gui_atspi` | **3** | 0 | `PRECONDITION_ABSENT: session_bus, a11y_bus` |

The GUI organs named exactly what was missing and fabricated nothing. No fake
`DISPLAY` was set anywhere to make them appear alive.

### X-H2 — browser crash ✅ (7/7 checks)

A headless Chromium session was launched against a loopback fixture, allowed to
observe a page, then the browser process was `SIGKILL`ed from outside.

| check | result |
|---|---|
| crash observed by the runtime | ✅ via `os_process_gone` |
| crash never passed silently | ✅ harness exit 5 |
| cleanup ran after the crash | ✅ |
| no browser process survived | ✅ all 7 pids gone |
| a fresh isolated browser started afterwards | ✅ exit 0, new pid |
| second session's pid differs | ✅ |
| no `/tmp` residue | ✅ 4 dirs before, 4 after, 0 leaked |

**The finding worth carrying forward.** Three liveness surfaces were polled
together at the first probe after the kill:

| surface | said |
|---|---|
| OS process state (`/proc/<pid>/stat`) | **gone** — correct, immediately |
| a real page operation | **raised** `TargetClosedError` — correct, immediately |
| `playwright.browser.is_connected()` | **still `True`** — wrong |

A supervisor that polls `is_connected()` to decide whether a browser is alive
will miss a killed browser. **Liveness must come from the OS** (the process is
gone), with an in-flight call's exception as the second surface. This is a
runtime-mechanics rule, not an evidence claim.

### X-H3 — organ process failure ✅ (6/6 checks)

Five organs under one supervisor: four normal, one that faults on its own after
two iterations. The socket organ was `SIGKILL`ed mid-run.

- Victim recorded as `signalled` with `term_signal_name: SIGKILL`, then restarted.
- Self-faulting organ exhausted its budget: three `exited exit_code=4`, then
  `restart_suppressed reason=burst:2>=2 in 60.0s` — it stopped flapping.
- **Every other organ kept producing** (records rose from 10/11/11/10 to
  26/29/29/28) and none was ever signalled.
- Shutdown ran in exact reverse rank.

### X-H4 — no model ✅

Canonical model services were **not** touched. The organs were run inside a fresh
network namespace (`bwrap --unshare-net`) instead.

- On the host: brain 8080, judge 8081, verifier 8083 all reachable.
- Inside the namespace: all three **unreachable**.
- All four kernel-bound organs produced records and exited 0 with no model.
- Artifact ingestion acquired a file and produced a full `artifact.bytes@1`-shaped
  record (`artifact_id`, `byte_length`, `consistency`, `retained_ref`, …) **with no
  network at all**.

The body runtime has no dependency on Qwen in any direction.

### X-H5 — login / user-manager census ✅ (read-only; linger **not** enabled)

| fact | value |
|---|---|
| `Linger` | **`no`** |
| sessions | 2 — session 1 `Type=wayland Class=user Active=yes TTY=tty2`; session 2 `Class=manager` (the user manager's own session) |
| `user@1000.service` | `ActiveState=active SubState=running StopWhenUnneeded=no` |
| `systemctl --user is-system-running` | `degraded` (exit 1) — a failed unit exists (`maez-replicate.service`); **the manager answered** |
| `$XDG_RUNTIME_DIR` | `/run/user/1000`, exists, bus socket present |
| `KillUserProcesses` | not set in `logind.conf`; compiled-in default applies |

An instrument note worth keeping: treating `is-system-running`'s **exit status**
as manager presence reports "absent" for a manager that is plainly running and
merely degraded. Presence is the state word on stdout, not the exit code.

**Exact linger implications** — §6.

### X-H6 — resource bounds ✅ (25.03 s window, 32-core host)

Four kernel-bound organs concurrently (process/socket/resource at 1 Hz, device at 0.2 Hz):

| organ | CPU (% of one core) | peak RSS | records | sink bytes | cadence |
|---|---|---|---|---|---|
| process | 2.08 % | 23.6 MB | 33 | 6.19 MB | 1 s |
| socket | 2.00 % | 23.9 MB | 32 | 1.06 MB | 1 s |
| device | 1.04 % | 24.0 MB | 8 | 1.28 MB | 5 s |
| resource | 0.12 % | 22.6 MB | 28 | 48 KB | 1 s |
| **total** | **5.23 % of one core (0.16 % of host)** | **94.1 MB** | 101 | **8.57 MB** | — |
| supervisor itself | 0.28 CPU-s | 37.5 MB | — | — | — |

Browser, measured separately: **99.1 MB** for the browser process, **610.7 MB
across the whole 7-process tree**, launched and closed cleanly.

**Storage is the binding constraint, by three orders of magnitude.** At these
cadences with full payload retention:

| channel | MB/hour | GB/day |
|---|---|---|
| process | 891 | 21.4 |
| device | 184 | 4.4 |
| socket | 138 | 3.3 |
| resource | 6.9 | 0.17 |
| **total** | **≈1 220 MB/hour** | **≈29 GB/day** |

436 GB free ÷ 29 GB/day ≈ **15 days** before the disk is the limit. CPU and RAM
are not close to a limit; retention is. §13 hands the retention decision to Core
because it is a coverage question, not a runtime one — the runtime's contribution
is the measurement and the mechanical options (cadence, payload-vs-digest,
rotation, compression).

### X-H7 — portability census ✅

| backend | family | present here | ports to another Linux? | ports to Jetson? |
|---|---|---|---|---|
| `/proc` + psutil | linux | ✅ | ✅ | ✅ |
| sysfs read-only | linux | ✅ | ✅ | ✅ |
| inotify (ctypes) | linux | ✅ | ✅ | ✅ |
| `psutil.net_connections` | linux (`/proc/net`) | ✅ | ✅ | ✅ |
| systemd user manager (D-Bus) | systemd | ✅ | ✅ *if systemd* | ✅ (L4T is systemd) |
| session bus | freedesktop | ✅ | needs a user bus | yes |
| udev / `udevadm` | linux+systemd | ✅ | ✅ | ✅ |
| Chromium headless shell | portable | ✅ (x86_64) | ✅ | ⚠ needs the **arm64** bundle; not downloaded |
| portal ScreenCast + PipeWire | wayland+portal | ✅ | compositor-specific | ❌ headless Jetson has none |
| GNOME Shell / Mutter D-Bus | **gnome** | ✅ | ❌ GNOME only | ❌ |
| AT-SPI2 | freedesktop+gui | ✅ | needs a running a11y bus | ❌ |
| `nvidia-smi` | nvidia | ✅ | NVIDIA only | ❌ — Jetson uses `tegrastats` |

Host: Linux 7.0.0-31-generic, x86_64, systemd 259, 32 cores, Wayland/GNOME.
Jetson row read from `devices/jetson_presence/` in the repo, **not** measured on
a device — no Jetson was reachable.

---

## 5. GUI-required organs degrade cleanly — qualified in isolation

Required by the brief and demonstrated by X-H1b: with no compositor,

- rendered-surface nerve, AT-SPI and active-window sense are **unavailable**, and
  each says which precondition was missing;
- process, filesystem, socket, resource sense, artifact ingestion and the headless
  Browser Body all **operate normally in the same run**;
- **no fake `DISPLAY` is set anywhere.** `preconditions.scenario_env` can only
  *remove* variables — a contract test asserts that its output is always a subset
  of its input — and refuses to construct S-H3/S-H4 at all rather than fake them.

---

## 6. Exact linger implications

Measured now: `Linger=no`, 2 sessions, `user@1000.service` active,
`$XDG_RUNTIME_DIR` present.

**What happens at logout today (reasoned from mechanism, not demonstrated):**

1. When the last non-manager session of the user ends, `systemd-logind` releases
   the user and stops `user@1000.service`.
2. Every unit in the user manager stops with it — `maez.service`,
   `maez-web.service`, `llama-server.service`, and any body-organ unit.
3. `/run/user/1000` is removed, taking the session bus socket, the Wayland socket,
   and any unix socket an organ placed there.
4. A precondition probe after that point reads `user_manager=absent` and
   `session_bus=absent`; the **unit sense** organ refuses to start (§1.4).
5. Kernel-bound organs would be unaffected **if a manager were still running them**
   — but with linger off, there is no manager to run them.

**What `loginctl enable-linger <user>` would change:**

- logind starts `user@1000.service` at boot and keeps it running with no session,
  so user units survive logout and start unattended after reboot.
- `$XDG_RUNTIME_DIR` persists for the same reason, so the user manager's own bus
  persists and **unit sense returns**.
- It creates **no** compositor: `DISPLAY`, `WAYLAND_DISPLAY`, the portal and the
  a11y bus stay absent. Compositor-bound organs remain unavailable, correctly.
- Trade-off to state plainly: it also keeps the user manager and every enabled
  unit running after logout, which is the point but is also a change in what runs
  unattended on the machine.

**Not enabled.** The command appears nowhere in an executed argv in this package;
a contract test parses the source and fails if it ever does.

---

## 7. The stale `DISPLAY` finding, measured precisely

The prior finding was "`maez.service` carries stale `DISPLAY=:1` while the actual
session is Wayland on `:0`". The measurement refines it, and the refinement
matters:

| fact | measured |
|---|---|
| live `maez.service` process env | `DISPLAY=:1`, `XAUTHORITY=/run/user/1000/gdm/Xauthority`, `WAYLAND_DISPLAY=wayland-0` |
| `WAYLAND_DISPLAY` in the unit file | **not there** — inherited from the user manager environment |
| does `/tmp/.X11-unix/X1` exist? | **yes** — but it is `Xwayland`'s `GNOME_SETUP_DISPLAY`, not the session display |
| the session display | **`:0`**, also `Xwayland` (pid 3743, `Xwayland :0 -rootless …`) |
| user manager environment | `DISPLAY=:0`, `XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.90PMV3` |
| does `/run/user/1000/gdm/` exist? | **no.** The unit's `XAUTHORITY` points at a directory that is not there |
| is `xdotool` installed? | **no** — so `desktop_session_reachable()` returns false at the missing-binary check, before `DISPLAY` is consulted |

So the unit hardcodes an X11 pair in which the display number is the wrong one of
two and the auth file does not exist, while the one GUI variable that *is* correct
(`WAYLAND_DISPLAY`) arrives by inheritance and is not managed by the unit at all.

**The structural point:** the correct `XAUTHORITY` is
`/run/user/1000/.mutter-Xwaylandauth.90PMV3` — a **per-session random filename**.
It cannot be hardcoded. Any unit that hardcodes it is wrong after the next login.
This is the argument for discovery-at-start (§8) rather than a corrected constant.

**Proposed future repair (not applied), in the order it should be done:**

1. **Remove** `Environment=DISPLAY=:1` and `Environment=XAUTHORITY=…` from
   `scripts/maez.template.service` and the installed `maez.service`. The daemon's
   own `desktop_session_reachable()` already fails closed without them, and no
   kernel-bound organ reads them.
2. **Do not replace them with corrected constants.** `:0` is right today and the
   mutter auth filename is random per session.
3. Let GUI-only work live in a session-attached helper (§8) that discovers the
   environment at start.
4. If the daemon must keep an X11 capability at all, have it read
   `systemctl --user show-environment` at probe time rather than trusting a unit
   constant — that is where the correct, current values already are.

---

## 8. GUI-helper / session-attachment design (proposal)

```
maez-body.target        ← headless; no GUI variable ever set or inherited
maez-gui.target         ← wanted by graphical-session.target, never by maez-body.target
   └── maez-gui-organ@<name>.service
         ExecStartPre = discover the session environment, or exit 3 naming what is missing
         ExecStart    = the organ, with only the variables discovery produced
```

Mechanics:

- **Attachment, not assumption.** The helper target is pulled in by
  `graphical-session.target` (which the session sets up) and is not a dependency
  of the body target in either direction. No graphical session ⇒ the helper target
  is simply never started; the body target neither waits nor fails.
- **Discovery at start, never hardcoding.** `systemctl --user show-environment`
  is where the live `DISPLAY`, `WAYLAND_DISPLAY` and the random `XAUTHORITY`
  already are (verified in §7). `ExecStartPre` reads them and writes an
  `EnvironmentFile` under the runtime dir for that start only.
- **Refusal is the failure mode.** If discovery finds nothing, the helper exits
  with the precondition-absent code and names the missing resource — the same
  contract the organ worker already implements and X-H1b demonstrated.
- **One direction of knowledge.** GUI helpers may read what the headless body
  publishes; the headless body never imports, waits on, or degrades because of a
  GUI helper. `PartOf=maez-gui.target` scopes their restart blast radius to the
  GUI group.

---

## 9. Virtual rendered surface — donor comparison (research only, nothing installed)

For the case where **pixels themselves** are the evidence on a node with no
monitor. The goal is not to pretend Maez has a display.

| candidate | installed? | what problem it solves | exposes real rendered buffers? | GPU | isolation | license / maintenance |
|---|---|---|---|---|---|---|
| **Chromium's own headless renderer** | ✅ bundle present | web pages rendered to a real raster without any display server | **yes** — via CDP `Page.captureScreenshot` / `screencastFrame`, straight from the compositor in-process | optional (SwiftShader CPU fallback) | process sandbox already on (verified: `chromium_sandbox: true`) | BSD-3; actively maintained | 
| **Xvfb** | ❌ (`2:21.1.22-1ubuntu1` available) | run **X11** applications with no X server | yes, but only in-memory X framebuffer; capture needs `xwd`/XShm | no | none of its own; a normal X server with all its trust model | MIT; mature, minimal change |
| **Weston headless backend** | ❌ (`14.0.2-5`) | a real **Wayland** compositor with no output hardware | yes — and it can drive `xdg-desktop-portal` + PipeWire, i.e. the *same* path the Native Visual Sensor already uses | optional | Wayland's per-client isolation | MIT; reference compositor, actively maintained |
| **Cage** | ❌ (`0.2.1-1`) | single-application wlroots kiosk | yes, with a wlroots headless backend | optional | wlroots | MIT; small, less active |
| **Xephyr** | ❌ | nested X server **inside** an existing display | yes — but requires a display, so it does not solve the headless case | no | none | MIT |

**Recommendation (proposal, no install):**

- For **web pixels**, nothing needs to be installed. Chromium's own renderer is
  already present and already headless; it is the narrowest option that exposes a
  real buffer.
- For **desktop-application pixels on a headless node**, **Weston's headless
  backend** is the right donor and Xvfb is the wrong one — Weston can present the
  portal ScreenCast/PipeWire path the Native Visual Sensor V0 is already qualified
  against, so the sensor would not need a second acquisition backend. Xvfb would
  require an X11-specific capture path that exists nowhere in this repo.
- Install nothing until an organ actually needs desktop pixels on a headless node.
  Neither is a dependency of anything qualified today.

---

## 10. Multi-node portability

Keep Maez-level contracts free of hostname, distro, display number, GPU and device
path. From X-H7:

| layer | portable across | pinned to |
|---|---|---|
| record schemas, standings, fold ids, refusal vocabularies | everything | — (Maez-owned) |
| `/proc`, sysfs, inotify, `/proc/net` backends | any Linux | Linux |
| systemd user-unit sense | any systemd Linux | systemd; needs a session **or linger** |
| udev device channel | any systemd/eudev Linux | Linux |
| Chromium headless | any Linux with the right bundle | **arch** — arm64 bundle not downloaded |
| resource sense GPU field | — | **NVIDIA** `nvidia-smi`; Jetson needs `tegrastats` |
| portal ScreenCast | compositors with a portal | Wayland + portal, GNOME here |
| active-window sense | — | **GNOME** only |
| AT-SPI | GUI sessions with an a11y bus | GUI |

Runtime consequences for a second node, in the order they bite:

1. The **backend** is replaced; the contract is not. This split already exists
   (`screen_nerve.py` vs `direct_acquisition.py`) and should be the pattern.
2. **Linger is per node.** A headless node needs it (or a system-scope unit) from
   the start; there is no session there to hold the manager up.
3. **Arch-specific bundles** (Chromium arm64) are a per-node provisioning step.
4. **GPU naming differs.** The resource channel's GPU field must be a per-node
   backend, and its absence is a fact, not a deficiency.
5. `body_node_id` stays Core's — nothing here derives identity from hostname,
   `machine-id`, IP or device path.

---

## 11. Runtime security boundary

Measured, and deliberately narrow. **No privilege was requested or added.**

| control | status here | verdict |
|---|---|---|
| systemd user-unit isolation | available (`systemd-run --user` present, systemd 259) | **use it** — `MemoryMax`, `CPUQuota`, `TasksMax`, `ProtectSystem=strict`, `PrivateTmp`, `NoNewPrivileges` per organ unit |
| bubblewrap | **present** 0.11.1, `--unshare-all` works under `bwrap-userns-restrict` | **justified for two organs only**: the browser (untrusted remote content) and any real-network artifact fetch. Used in this qualification for S-H2 and X-H4 |
| Chromium's own sandbox | **on** — `chromium_sandbox: true` at every launch, no fallback taken | keep; do not disable it to work around anything |
| filesystem write boundary | `iso.sink()` refuses any path outside the research root and inside a canonical store; cleanup removes only a directory this pid created and marked | **already mechanical**; the canonical form is `ReadWritePaths=` per organ unit |
| network namespace | `--unshare-net` demonstrated in X-H4 | **available**; an allow-list for real-network browsing still needs a mechanism (local proxy candidate), unverified |
| capability requirements | **none added.** No root, no `input` group, no eBPF, no `/dev/input`, no proc-connector, no fanotify, no audit | unchanged |

What is **needed** rather than convenient: per-organ `MemoryMax`/`TasksMax` (a
runaway browser is the realistic failure), `ReadWritePaths` scoped to that organ's
own sink, and the browser in bubblewrap. Everything else on this list is already
present or already refused.

---

## 12. Exact canonical changes that would eventually be required

None applied. In dependency order:

| # | change | file | why | risk if done wrong |
|---|---|---|---|---|
| 1 | remove `Environment=DISPLAY=:1` and `Environment=XAUTHORITY=…` | `scripts/maez.template.service`, installed `maez.service` | the auth path does not exist and the display number is wrong; §7 | none measured — no kernel-bound organ reads them, and `desktop_session_reachable()` already fails closed |
| 2 | owner runs `loginctl enable-linger <user>` | host action, not a file | otherwise every user unit dies at logout; §6 | keeps the user manager and enabled units running after logout — a real change in unattended behaviour |
| 3 | add `maez-body.target` + `maez-organ@.service` template | new files under `scripts/` | one organ, one process, per-organ limits and restart policy; §2–3 | an organ unit that inherits the daemon's environment would re-acquire the GUI coupling being removed |
| 4 | add `maez-gui.target` + `maez-gui-organ@.service` with `ExecStartPre` discovery | new files | GUI helpers attach to a session instead of the body assuming one; §8 | making the GUI target a dependency of the body target would undo the whole separation |
| 5 | per-organ `ReadWritePaths` / `MemoryMax` / `TasksMax` | the new unit templates | §11 | too tight a `MemoryMax` on the browser will OOM-kill it mid-session (measured peak 611 MB) |
| 6 | retention/cadence policy for the proprioception sinks | **Core's call** — §13 | 29 GB/day measured | — |

Nothing in 1–5 changes an organ's semantics, a record schema, a standing, a
coverage claim or `body_node_id`.

---

## 13. Blockers, unknowns, and two semantic edges handed to Core

**Handed to Core (runtime found them; runtime must not decide them):**

1. **Retention and cadence.** Measured: ≈29 GB/day at 1 Hz with full payloads;
   ≈15 days of free disk. The mechanical options are cadence, payload-vs-digest
   retention, rotation and compression — but *what may be dropped without
   damaging a coverage claim* is a coverage question. Core's call.
2. **Unit sense is session-bound, not GUI-bound.** §1.4. Whether its
   unavailability after logout is a coverage gap, a segment boundary, or simply
   an organ that was never started is Core's semantics; the runtime only reports
   that its preconditions were absent and it refused.

**Unknowns (stated, not worked around):**

- **S-H3 and S-H4 are reasoned, not demonstrated.** No logout was performed and no
  second node was reachable.
- **`is_connected()` is unreliable for a killed browser** (X-H2). Measured once, on
  one Playwright version (1.62.0) and one Chromium (151.0.7922.34). The OS-liveness
  rule stands regardless, because it is the ground truth either way.
- **Jetson row is read from the repository, not the device.**
- **Chromium arm64 bundle** not downloaded; arm64 headless is unverified.
- **Egress allow-listing** for real-network browsing: mechanism still unverified;
  every experiment here was loopback-only or `--unshare-net`.
- **System-manager D-Bus `Subscribe`** from an unprivileged user: still unverified
  on this host (not needed by anything qualified).
- **`maez-replicate.service` is in `failed` state**, which is why the user manager
  reports `degraded`. Noted as an observation; not this role's to repair.

**Not blockers, but worth recording:** `xdotool` and `wmctrl` are not installed,
so every X11-tool path in the canonical daemon fails at the missing-binary check.
Xvfb, Weston, Cage and Xephyr are all absent and all available in apt; none was
installed.

---

## 14. What this stage did not change (checks)

No canonical unit file edited. No service started, stopped, restarted or reloaded
— a contract test parses the package and fails on any mutating `systemctl` /
`loginctl` verb. Linger not enabled — a second test fails on any argv containing
`enable-linger`. No package installed. No privilege, capability, group membership
or device permission requested. No canonical module imports the research package
and the research package imports no canonical module (both tested). Every sink
resolves under `local/digital_body_v0/` through the existing research isolation.
No change to the Afferent Bus, `afferent.ref@1`, coverage semantics, organ
registry semantics, topology or state folds, `body_node_id`, the Action Spine,
evidence standing, Formation, Recognition, Delivery, Dream, memory, E1, learning,
attention, personality, or the creation manifest. Native Visual Sensor V0 keeps
its standing: research-qualified, optional, not activated.
