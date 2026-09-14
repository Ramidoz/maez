# Maez Native Digital Body V0 — qualification design (not an installation)

Owner-directed 2026-09-13, after Native Visual Sensor V0 reached
`NATIVE_VISUAL_SENSOR_V0_RESEARCH_QUALIFIED` (AMENDMENT 1I of the Screen Nerve
preregistration, `8d11069`). This document is a design and a set of smallest
qualification experiments. Nothing here is installed, activated, or wired into
canonical Maez. Every fact about the host below was measured on 2026-09-13 unless
marked unverified.

---

## 0. Governing frame

**A powered monitor is not a prerequisite for perception.** Maez's environment
exposes many kinds of native state, and each is its own sensory channel:

```
browser / document structure   files and structured artifacts   processes
services / units               sockets and network state        filesystem events
devices                        application / window state        APIs
remote machines (later)        rendered surfaces (when available)
```

None is "more real" than another. **Each channel is authoritative only for what it
mechanically exposes**, and a channel never speaks for another one. A process table
is not an inference. A filesystem event is not an inference. A DOM node the browser
exposes is not a caption. "This process is suspicious", "this is the login button",
"Rohit is working" are interpretations and live in a different layer.

**Standings** (unchanged from the vision design, reused verbatim):

| standing | meaning in this body | example |
|---|---|---|
| SENSED | state the environment itself provided | a `process_started` event; an inotify record; a DOM snapshot; retained HTTP bytes |
| MECHANICAL | a deterministic, versioned transform of SENSED state | a parsed JSON tree from bytes; a topology fold; `mech.canon_pack@1(rgb8)` |
| INHERITED ENCODED | a frozen pretrained organ's output | a Qwen caption of a decoded image |
| MAEZ-ACQUIRED | reserved; no producer exists in V0 | — |
| INFERRED | reasoning interpretation | "this looks like a build failure" |

Records carry exactly one standing and name the standing of what they derived from.
No producer in this document mints MAEZ-ACQUIRED.

**Headless-first requirement.** Every channel except the rendered-surface nerve must
work with no monitor attached, monitors powered off, no graphical session, and after
the body is moved to another Linux node. A component that needs a compositor
declares `requires_gui: true` in its manifest and is refused, not degraded silently,
when none exists. Section 14 is the exact map.

---

## 1. Inventory of existing usable organs (read-only census, 2026-09-13)

| organ | where | what it already proves | reuse in V0 | GUI? |
|---|---|---|---|---|
| Subscribed Body v0 — LIVE CLOSED | `core/body/subscribed/event_stream.py`, `scripts/subscribed_body_capture.py`, 11 tests | typed native events (`process_*`, `file_changed`, `socket_*`, `service_*`, `device_*`, `window_changed`) with `event_id`, `sequence`, dual clocks, `payload_sha256`; append-only log; explicit gaps; new segment per interruption; deterministic `fold_topology` / `refold_matches`; live witness `sb_40bb2ea98c9b` (journal · udev · inotify, kernel inotify via ctypes) | **the event schema and fold for every proprioception channel**; extend the kind vocabulary, do not replace it | no |
| Body v1 contract | `core/body/contract.py`, `core/body/adapters/{linux_host,simulator,staged}.py`, 17 tests | manifest = identity / connection / capabilities / sensors / proprioception / actions / availability / quarantine / attestation; `FORBIDDEN_FIELDS` refuse meaning words; `wired_locally` never implies `remote_reachable`; Body Bus event envelope (`ENVELOPE_FIELDS`, `EVENT_STATES`) | the manifest every V0 channel registers under; the `requires_gui` declaration is a new mechanical field proposed here | no |
| Action–Consequence Identity Spine V0 — LIVE | `core/actions/execution_identity.py`, `core/actions/witness.py`, 23 tests | `new_root_id`, turn binding, mechanical `provenance_class` from env, `isolated_sink`, `build_execution_receipt(... state_transition, corroboration)`, WC1/WC2/WC3 witness classes | **every body action carries an execution root and a receipt**; `state_transition` holds the pre/post observation identities | no |
| Pending cards | `core/decision/pending_cards.py` | append-mostly card store; `compute_state_hash` fingerprints the world at proposal time so stale cards invalidate themselves; closed status machine | the precedent for observation-bound proposals; the episode mechanism reuses the fingerprint idea, not the store | no |
| Authority boundary | `core/actions/action_engine.py` `ACTION_TIERS`, S7, covenant refusals | lanes 0/2/3 per action; `fetch_url` and `read_file` are lane 0 | browser and artifact actions enter existing lanes as later, separately authorized entries; no new tier | no |
| Intake Bus v0 | `core/intake_bus/{contract,admit,connector_lane,world_observation_lane}.py` | the one admission doorway into body memory: tier derived from `ProvenanceSource`, egress taint validated, content-blind, refuse vs raise never conflated | the **only** door through which any artifact-derived fact could ever reach memory; V0 stages, never admits | no |
| Page-Read Sense v0 / Search-as-a-Sense | `core/search/{page_extract,searxng_client,sense_flag}.py` | stdlib HTML digestion, bounded, honest EMPTY; behind `MAEZ_PAGE_READ_ENABLED` | the current text-only web reading; Browser Body V0 is a separate research organ and does not alter it | no |
| `read_file` aperture contract | `core/cognition/body_evidence.py` (`bounded`, offsets) | marked truncation with counts; continuation offsets whose meaning changed once and was disclosed (epistemic proprioception) | the same aperture contract for retained-document continuation | no |
| Runtime presence | `core/body/runtime_presence.py` (`inspect_state` read-only door) | own-instance boundaries; "was I present during that interval?" | the body's own lifecycle is one proprioception channel; read-only door already exists | no |
| Proprioception store | `core/body/proprioception.py` (`memory/proprioception.db`) | sampled vitals as aggregates | resource-state channel today; V0 adds event-shaped records beside it, not instead | no |
| Runtime services / body capabilities | `core/infra/{runtime_services,body_capabilities}.py` | polled unit/port/binary/env/session probes with tight timeouts; `desktop_session_reachable` | reuse the probes as the **polled** baseline that event channels are compared against | mixed |
| Linux host adapter | `core/body/adapters/linux_host.py` | composes the above into one Body v1 manifest, injectable reads, never creates stores | the manifest producer V0 channels register into | no |
| Active-window sensor (dormant) | `core/body/active_window_sensor.py` | GNOME `FocusedWindow.Get` + Mutter `DisplayConfig` via system-Python Gio helper; typed refusals; no X11 fallback | the application/window channel **where a compositor exists** | **yes** |
| AT-SPI sensor (dormant) | `core/body/atspi_sensor.py` (`atspi_projection.v1`) | accessibility facts as untrusted quoted evidence; system-Python helper | the accessibility channel for desktop apps **where an a11y bus exists** | **yes** (a11y bus) |
| Native Visual Sensor V0 — RESEARCH_QUALIFIED | `research/digital_body_v0/*`, 183 tests, segments `direct-20260913T163111-4a747fb2` (V5 + MECHANICAL replay) and `direct-20260913T165348-9fcf4ba7` (C1) | direct-libpipewire acquisition; `pw.transport_payload@1`; `spa.fixated_value@1`; `mech.canon_pack@1(rgb8)`; owned PNG codec; verifier; standings | **referenced, not redesigned.** Optional organ. No native channel may depend on it. Not activated. | **yes** (portal) |
| Camera nerve | `core/body/vision/camera_nerve.py` | V4L2 frames with driver timestamps | not used here; physical-vision track | no (device) |
| Surface registry | `core/body/surface_registry.py` | stable limb identifiers for speech surfaces | a browser page is not a speech surface; no change | no |
| Screen perception / OCR (dormant) | `skills/screen_perception.py`, `core/body/ocr_sensor.py` | Qwen-VL transcribe-or-abstain; OCR lane | INFERRED / INHERITED layers only; never on the SENSED path | yes |
| iPhone ingest limb | `skills/iphone_ingest.py` | authenticated structured signals to `logs/signals/*.jsonl` | precedent for "artifact arrives, bytes retained, folded later"; not reused directly | no |

Two existing GUI couplings surfaced by the census and recorded as findings, not
repaired here: `maez.service` sets `Environment=DISPLAY=:1` while the live session is
Wayland with `DISPLAY=:0`; and `loginctl show-user rohit -p Linger` is **no**, so the
user manager that runs `maez.service` exists only while a login session exists.
Both are headless blockers for the *canonical* daemon, listed in section 13.

---

## 2. Proposed headless-first sensory architecture

One shape for every channel, borrowed from Subscribed Body v0 and the Screen Nerve:

```
native source ──subscribe──▶ SENSED records (append-only, per-segment, sequenced, dual clocks,
                             payload hash, source-native identity, gap/absence explicit)
                      ──fold──▶ MECHANICAL: parsed structure / topology fold (versioned transform id,
                             deterministic, refold hash)
                      ──later──▶ INHERITED ENCODED / INFERRED (never on the sensing path;
                             never required for a record to exist)
```

**Channel manifest (V0 candidates).** `requires_gui` is mechanical: it names what the
channel opens (a compositor, a portal, an a11y bus), never a judgement.

| channel | native source (Linux backend) | Maez-level contract | requires_gui | event-driven? |
|---|---|---|---|---|
| filesystem events | kernel inotify via ctypes (exists) | `fs.event@1`: wd→path binding, mask names, cookie, queue-overflow as explicit gap | no | yes |
| process lifecycle | own children: `waitpid`/`pidfd`; others: `/proc` scan via psutil at a declared cadence | `proc.lifecycle@1`: pid + `starttime` ticks as identity (a pid alone is reusable), exe path, cmdline hash, ppid, uid, cgroup; **coverage: polled, gap = interval** | no | own children yes; others polled (see §13) |
| services / units | systemd D-Bus signals (`UnitNew`, `UnitRemoved`, `PropertiesChanged`) on the user manager and, if permitted, the system manager; `journalctl -f` already used | `unit.state@1`: unit id, `ActiveState`/`SubState`, `MainPID`, `InvocationID` | no | yes |
| sockets / listeners / connections | `/proc/net/*` via psutil `net_connections` (unprivileged: own processes carry pids, 79 of 111 rows today) at a declared cadence | `net.socket@1`: family, type, laddr, raddr, status, inode, pid-if-owned | no | polled (see §13) |
| resource state | existing proprioception sampler | `resource.sample@1` | no | polled |
| devices | udev netlink via `udevadm monitor` (exists) or pyudev | `dev.event@1`: action, subsystem, devpath, devnode, properties hash | no | yes |
| own runtime lifecycle | `runtime_presence.inspect_state` | existing | no | yes |
| browser structure | Playwright over Chromium headless shell / Firefox (present in `~/.cache/ms-playwright`) | `browser.observation@1` (section 3) | **no** | yes (page events) |
| artifacts | files, HTTP responses, API bodies, uploads | `artifact.bytes@1` → `artifact.decoded@1` (section 4) | no | on arrival |
| application / window identity | GNOME Shell D-Bus (`active_window_sensor`) | existing reading | **yes** | polled/D-Bus |
| desktop accessibility tree | AT-SPI2 (`atspi_sensor`) | existing projection | **yes** (a11y bus; headless Chromium does not register on it) | yes |
| rendered surface | Native Visual Sensor V0 | existing SENSED frame record | **yes** (portal) or a **virtual** compositor later | yes |

**Linux-specific vs Maez-level.** Every row splits into a Maez-owned contract
(`*.@1` schemas, standings, fold ids, refusal vocabularies — the part tests pin) and a
Linux backend (`core/body/backends/linux/*`, proposed) that produces those records.
Another OS or a remote node replaces the backend and keeps the contract. The Screen
Nerve already has this split (`screen_nerve.py` vs `direct_acquisition.py`).

**Time.** Every record keeps each clock the source actually provides in its own field
(kernel event has none; journal has `__REALTIME_TIMESTAMP` and `__MONOTONIC_TIMESTAMP`;
systemd units have `*Timestamp` properties; Playwright events have none beyond arrival).
Arrival time on the body is always separately recorded as `received_mono_ns`.
Nothing derives one clock from another.

---

## 3. Browser Body V0 (highest priority; headless by construction)

**Donor:** Playwright for Python 1.62.0 (Apache-2.0) as *actuator and event source*
only. No planner, no agent loop, no "computer use" wrapper (browser-use, Stagehand,
Skyvern, CUA: report only, not adopted). Chromium headless shell 1226 and Firefox 1530
bundles are already on disk; whether they match 1.62 is unverified until
`playwright install` runs in a research venv.

**Native observations** (each a SENSED record, hashed, sequenced per page):

| observation | source | record |
|---|---|---|
| context / page / frame identity | Maez-side ids bound to Playwright objects for the segment | `browser.identity@1` |
| URL, title, navigation epoch | `framenavigated`, `domcontentloaded`, `load` events; epoch increments per document change | `browser.navigation@1` |
| DOM state | `page.content()` retained by sha256; optional `aria_snapshot` (YAML) hashed | `browser.document@1`, `browser.aria@1` |
| request / response metadata | `request`, `response`, `requestfailed` events: method, URL, status, headers hash, body size; bodies retained only under an explicit policy | `browser.http@1` |
| downloads / uploads | `download` event: suggested name, retained bytes hash | `artifact.bytes@1` (section 4) |
| console / page errors | `console`, `pageerror` | `browser.console@1` (quoted, untrusted) |
| cookies / storage state | **only where explicitly authorized**; never the owner's profile | `browser.storage@1`, research-local, 0600 |
| rendered pixels | `page.screenshot` (optional) or the Native Visual Sensor on a virtual display (later) | optional; never required for any browser operation |

**Preserved target semantics** (from the accepted vision design §7.1, unchanged):

```
observation → proposal → pre-action identity verification → authority → action
            → post-action observation → consequence receipt
```

`target_ref (browser_body.v0)` = context/page/frame ids + navigation epoch + observation
id + locator recipe as chosen + target subtree hash + source-node identity (CDP
`backendNodeId` when available, else null). Playwright locators actuate; **they are
not Maez's causal target identity.** Before acting, the harness re-observes cheaply;
any mismatch returns `STALE_OBSERVATION` naming the failed check and performs
nothing. A recipe that still matches a *different* node is refused.

**Qualification matrix** (all against local fixture pages first; each is an isolated
experiment under section 11):

| capability | mechanic | pass condition |
|---|---|---|
| headless operation | `chromium.launch(headless=True)` with no `DISPLAY`/`WAYLAND_DISPLAY` in the environment | every row below passes with both variables unset |
| navigation | `goto`, back/forward | navigation epoch increments; URL/title/document hash change as expected |
| tabs | `context.new_page`, close | tab identity stable across the segment; a closed page is never referenced again |
| forms | `fill`, `select_option`, `check`, `press`, submit | post-action values read back from DOM; submission observed via navigation/response event |
| long-page reading | Trafilatura 2.2.0 (or the stdlib `page_extract` control) over the **retained** HTML, chunked with `read_file`-style offsets | continuation offsets stable across calls on the same document hash |
| retained-document continuation | serve continuations from the retained bytes | zero network requests on continuation (asserted from `browser.http@1`); document hash unchanged |
| stale-observation refusal | mutate the DOM or navigate between observation and action | `STALE_OBSERVATION`, nothing performed, receipt records which check failed |
| interruption / resume | kill the research process mid-form; restart; re-observe | resumed state matches recorded state → `resumed`; else `diverged` with the differing identities (section 7) |
| post-action verification | pre/post observation identities in every receipt | `state_transition` present on 100 % of executed actions; "nothing changed" recorded as such |

**Security posture** (research only): disposable profile in a throwaway directory
under the research root; Chromium sandbox on where the host permits (`bwrap
--unshare-all` succeeded today under the AppArmor `bwrap-userns-restrict` profile);
`--unshare-net` for fixture-only experiments; no `storage_state` from the owner's
browsers; egress to the real network only under a separately authorized experiment
and only through an allow-list enforced outside the browser (a local proxy is the
candidate mechanism; unverified).

---

## 4. Artifact Ingestion Nerve

A generic path for an artifact to arrive and be retained *as bytes first*:

```
artifact.bytes@1      original bytes, sha256, size, arrival record, source ref (file path + inode + mtime;
                      URL + response identity; API call root id; upload receipt), declared media type
                      (from magic bytes, MECHANICAL) and claimed media type (from the source, quoted)
   │
   ▼
artifact.decoded@1    one named deterministic decoder per type, versioned; output hashed; refusal on
                      any decode failure (no partial "best effort" tree presented as the artifact)
   │
   ▼ (optional, never required)
INHERITED ENCODED / INFERRED interpretation, carrying the decoded record's identity
```

| input | decoder (donor, license) | decoded form | standing of output |
|---|---|---|---|
| text | stdlib, declared encoding from BOM/`charset_normalizer`-free heuristics; undecidable → retained as bytes only | text + encoding + line index | MECHANICAL |
| source trees | stdlib walk with per-file `artifact.bytes@1`; `.gitignore` honoured only as a *declared* filter | file manifest + hashes | MECHANICAL |
| JSON / CSV | stdlib `json`, `csv` | tree / rows with column names quoted | MECHANICAL |
| HTML | stdlib `html.parser` (existing `page_extract`) or lxml 6.0.2 (BSD) | DOM tree; text extraction is a *second* transform (Trafilatura, Apache-2.0), separately identified | MECHANICAL |
| PDF | pypdf 6.18.1 (BSD-3) for text/structure; PyMuPDF 1.28.2 is **AGPL-3.0** (compatible with this repo's AGPL, but a heavier dependency) — pypdf first | page text, outline, embedded images as `artifact.bytes@1` | MECHANICAL |
| images | Pillow 12.2.0 (MIT-CMU) decode → pixels under `mech.canon_pack@1(rgb8)` — the **same** canonical identity the Screen Nerve uses | RGB8 + geometry | MECHANICAL |
| audio | PyAV 18.1 (BSD-3) decode → PCM with sample rate/channels; not qualified in V0 | PCM | MECHANICAL |
| binary / unknown | retained bytes only; magic bytes recorded (python-magic 0.4.27 MIT, needs libmagic; or a stdlib signature table) | none | SENSED only |
| API responses | the HTTP record from Browser Body or `fetch_url`; body as bytes | as above by type | — |

Rules: an artifact is never forced through a screenshot when its native representation
exists; the decoder id is part of the record; a decode that fails leaves the bytes and a
reason; nothing is admitted to memory in V0 (the Intake Bus stays the only door, and the
nerve produces at most a `STAGE_ONLY` package).

---

## 5. Machine Proprioception V0

Reuse first: Subscribed Body v0 owns the schema, the fold, and the inotify source. V0
adds sources and closes the honest limits it recorded ("only `file_changed` fired
live").

| channel | preferred mechanism (Linux) | privilege | event-driven | gap semantics |
|---|---|---|---|---|
| filesystem | kernel inotify (exists); `IN_Q_OVERFLOW` → explicit gap; watches bounded by `max_user_watches` = 65,536 | none | yes | overflow event = gap with span unknown |
| services / units | systemd D-Bus (user manager; system manager if `Subscribe` is permitted unprivileged — verify) via dbus-fast 5.0.22 (MIT) or the system Python `dbus` 1.4.0; `python3-systemd` journal binding present | none for user manager | yes | reconnect = new segment |
| process lifecycle | own children exact (`pidfd`/`waitpid`); all others `/proc` scan (psutil 7.2.2) at a declared cadence; identity = `(pid, starttime_ticks)` | none | **no** for others — Linux offers exec/exit events only with privilege (proc connector netlink needs `CAP_NET_ADMIN`; fanotify `FAN_*` and audit need `CAP_SYS_ADMIN`/`CAP_AUDIT_*`; eBPF needs `CAP_BPF`) | `coverage: polled` with interval; processes shorter than the interval are **unobservable and recorded as such** |
| sockets | psutil `net_connections` at cadence; own processes carry pid | none for own | no | as above |
| devices | udev netlink (`udevadm monitor`, exists; pyudev 0.24.4 LGPL-2.1+ as the library form) | none | yes | reconnect = new segment |
| resource state | existing sampler | none | no | interval |
| window / app identity | GNOME Shell D-Bus (exists) | none | D-Bus | **requires_gui** |

eBPF: **not adopted in V0.** No concrete need justifies the complexity or the
capability grant; the polled process channel states its own blindness honestly, and
if a later experiment needs exact exec/exit events the owner decides between
`CAP_NET_ADMIN` for the proc connector and `CAP_BPF`. That is a grant, not a design
default.

Every event keeps: `source`, source-native identity (inode, `InvocationID`, devpath,
`(pid, starttime)`), the timestamps the source actually gives, the source's own
sequence where one exists (udev `SEQNUM`; journal cursor), raw payload hash,
provenance class, and coverage/gap standing. **No cross-channel relationship is
inferred.** A file-change event and a browser navigation near each other are two
records with two identities; any join between them must later be established by an
execution root (WC2) or learned, never by clock adjacency.

---

## 6. Body topology (brain-independent)

Extend `fold_topology` rather than invent a store. Topology = nodes + typed edges
folded from SENSED records, with a deterministic refold hash and explicit coverage.

```
node kinds   process(pid,starttime)  executable(path,inode,sha256?)  unit(name,InvocationID)
             socket(inode)  file(path,inode)  fd(pid,fd)  device(devpath)  browser_context(id)
             page(id)  frame(id)  document(sha256)
edge kinds   process→executable   unit→process(MainPID)   process→socket   fd→file|socket
             process→process(ppid)   browser_context→page   page→frame   frame→document
             device→subsystem
```

Each edge names the record(s) it was folded from. The fold answers *what is connected
to what, according to the events seen*; it carries no purpose, importance, role or
health word (`FORBIDDEN_FIELDS` applies). A fold over a gapped segment reports
`coverage: gapped` and the gap spans, never a complete-looking graph. Refold from the
retained log must reproduce the hash (S6/S7 of Subscribed Body v0, unchanged).
Persisted as a MECHANICAL snapshot record naming the segment and the last sequence
folded, so a later reader can rebuild it from evidence rather than trust it.

---

## 7. Current-episode state (brain-independent, not memory)

A small append-only state machine per operation, `episode.v0`, kept under the
research root in V0:

```
episode_id                 minted with new_root_id semantics; binds the execution roots of its actions
status                     open | pending_action | verified | interrupted | resumed | diverged | completed | aborted
opened_at (mono, wall)     
last_verified_observation  the identity (observation id + hashes) of the most recent post-action observation
pending_action             the target_ref + requested operation, or null
interruption               {kind: process_exit|timeout|owner_stop|stream_fault, at, last_sequence}
resume_check               {re_observation_id, matched: true|false, differing: [fields]}
terminal                   {kind: completed|aborted, receipt_root_ids}
```

Transitions are mechanical: a `pending_action` can only be set from an observation
whose identity is recorded; `resumed` requires a fresh observation whose compared
fields equal `last_verified_observation`; anything else is `diverged` with the
differing fields named. The browser form example:

```
open → pending_action(fill field) → verified(post-fill observation) → interrupted(process_exit)
     → [restart] → re-observe → resumed | diverged
```

It reuses the pending-card idea of a world fingerprint (`compute_state_hash`) but is
its own store: cards are owner-facing authority artifacts; episodes are the body's own
"what am I in the middle of". No task importance, no motivation, no LLM.

---

## 8. Action / consequence integration

No new spine. Every native-body action is an action-engine call carrying an
`execution_root_id`, and its receipt is `build_execution_receipt` with:

| receipt field | native-body content |
|---|---|
| `execution_root_id` | minted at proposal, carried unchanged |
| `params` | includes the `target_ref` (hashes, ids; never page text) |
| `authority_decision` | the existing lane/S7/covenant result |
| `state_transition.pre` | pre-action observation identity (document hash, navigation epoch, aria hash; or file inode+mtime+hash; or unit `InvocationID`) |
| `state_transition.post` | post-action observation identity, taken by the body after the actuator returned |
| `result_status`, `returncode` | the actuator's return — **never** equated with task success |
| `corroboration` | a later SENSED record that independently carries the root (WC2), when one exists |

WC1 (channel returned the result) and WC3 (mechanically recorded pre/post) map
directly; WC2 arrives when a native channel (e.g. `browser.http@1`, `fs.event@1`)
carries the root because the body stamped it into the request or the file. "Nothing
changed" is a recorded outcome. Browser and artifact actions do not enter
`ACTION_TIERS` in this stage; when they do it is a separate authorization.

---

## 9. Donor inventory (verified against PyPI 2026-09-13; host state measured)

| donor | version (date) | license | on host today | borrowed | not borrowed | assumptions it brings | Maez-owned |
|---|---|---|---|---|---|---|---|
| Playwright for Python | 1.62.0 (2026-07-31) | Apache-2.0 | package absent in both Pythons; browser bundles chromium-1226, chromium_headless_shell-1226, firefox-1530, ffmpeg-1011 cached | launch/context/page primitives, events, `aria_snapshot`, `content()`, request/response hooks, tracing | any agent/planner layer | headless shell vs full Chromium semantics; sandbox off by default in Python | observation records, `target_ref`, stale refusal, episode, receipts |
| psutil | 7.2.2 (2026-01-28) | BSD-3 | venv 7.2.2, system 7.1.0 | `/proc` process and socket scans | — | polling; pid reuse (mitigated by `starttime`) | cadence, identity, coverage semantics |
| kernel inotify via ctypes | — | — | LIVE (Subscribed Body v0) | file events | — | watch limits | already ours |
| inotify-simple | 2.0.1 (2025-08-25) | BSD-2 | absent | optional thin wrapper | — | — | not needed |
| watchdog | 6.0.0 (2024-11-01) | Apache-2.0 | absent | — | — | — | not needed (ctypes inotify exists) |
| systemd D-Bus | systemd 259 on host | LGPL-2.1+ | `busctl --user` sees 227 names; `python3-systemd` journal binding importable in system Python | unit signals, journal follow | — | user manager needs a session or linger | unit record schema |
| dbus-fast | 5.0.22 (2026-06-05) | MIT | absent | async D-Bus client without GLib | — | — | — |
| python-dbus (system) | 1.4.0 | MIT | system Python | fallback client | — | GLib main loop | — |
| pyudev | 0.24.4 (2025-10-08) | LGPL-2.1+ | absent; `udevadm` present | udev netlink monitor as a library | — | libudev | device record schema |
| Trafilatura | 2.2.0 (2026-07-31) | Apache-2.0 | absent | main-text extraction over retained HTML | its notion of "content" as truth | boilerplate heuristics are a human notion of main text; keep raw HTML by hash | continuation aperture |
| lxml | 6.0.2 system | BSD-3 | system Python only | HTML/XML parse | — | — | — |
| readability-lxml | 0.9 (2026-08-27) | Apache-2.0 | absent | control extractor | — | `<3.15` pin | — |
| pypdf | 6.18.1 (2026-09-11) | BSD-3 | absent | PDF text/structure | — | pure Python, slower | decoder id |
| PyMuPDF | 1.28.2 (2026-08-06) | **AGPL-3.0 / commercial** | absent | optional faster PDF/raster | — | AGPL obligation (compatible with this repo) | — |
| Pillow | 12.2.0 venv | MIT-CMU | present | image decode | — | — | canonical pack id |
| PyAV | 18.1.0 | BSD-3 | absent | audio decode (later) | — | bundled FFmpeg | — |
| python-magic | 0.4.27 (2022-06-07) | MIT | absent; needs libmagic | media-type sniffing | — | old release; a stdlib signature table is the fallback | declared vs claimed type |
| evdev | 2.0.0 (2026-08-23) | BSD-3 | absent | input device events (later, owner grant: `input` group) | — | reads keystrokes — privacy boundary | — |
| AT-SPI2 | GNOME 50 stack; `gi.repository.Atspi` 2.0 importable in system Python | LGPL-2.0 | present | desktop a11y tree (GUI only) | — | needs the a11y bus; headless Chromium is not on it | existing projection |
| bubblewrap | 0.11.1 host | LGPL-2.1 | present; `--unshare-all` works under `bwrap-userns-restrict` | unprivileged sandbox for the browser process | policy | no network filtering of its own | the policy |
| systemd-run --user | 259 | LGPL-2.1+ | present | transient units with resource limits | — | user scope | — |
| eBPF (bpftool present) | — | GPL/BSD | tools present; not adopted | — | everything | `CAP_BPF` | — |
| Xvfb / cage / weston | — | MIT | **none installed** | later virtual display for the rendered-surface nerve | — | package install is an owner action | — |
| browser-use / Stagehand / Skyvern / CUA | — | MIT/MIT/AGPL/MIT | — | none | all | planner + policy | — |

---

## 10. Isolation and security boundary

- `MAEZ_PROVENANCE_CLASS=research` on every research process; every sink through
  `isolated_sink` / `assert_isolated` under `local/digital_body_v0/` (extended to
  `local/digital_body_v0/{browser,artifacts,proprio,episodes}/`); canonical stores refused.
- No canonical organ imports a research module; pinned by tests (existing pattern).
- Browser: disposable profile, research-local storage, no owner cookies or
  `storage_state`, `--unshare-net` for fixture experiments, sandbox where permitted,
  bwrap policy explicit; real-network experiments are separately authorized and
  allow-listed.
- Artifacts: bytes retained under the research root only; no memory admission
  (Intake Bus untouched; V0 produces `STAGE_ONLY` at most, and only in a later stage).
- Proprioception: read-only sources only; no `sudo`, no capability grants, no
  `/dev/input` in V0; sockets and processes of other users appear as pid-less rows and
  are recorded as such.
- No live permission is activated; the research ScreenCast token was removed
  2026-09-13 and is not needed by any channel here.
- Nothing written to ordinary life; nothing touches Formation, Recognition, Delivery,
  Dream, memory architecture, evidence standing, E1, attention, salience, personality,
  self-modification posture, the creation manifest, or the Native Visual Sensor's
  canonical status.

---

## 11. Smallest independent qualification experiments (each preregisterable, isolated, CPU-only)

| # | experiment | fixture | checks | falsifiers | GUI |
|---|---|---|---|---|---|
| E1 | **Headless browser observation** | local static page served from the research root | with `DISPLAY`/`WAYLAND_DISPLAY` unset: page loads; `browser.identity@1`, `navigation@1`, `document@1`, `aria@1`, `http@1` records written with stable hashes across two loads of the same bytes | any record missing; hash differs between identical loads; any request outside loopback | no |
| E2 | **Stale-observation refusal** | fixture with a button that re-renders on a timer | proposal from observation N; DOM mutated; harness returns `STALE_OBSERVATION` naming the check; no click occurred (fixture counter unchanged) | click occurred; wrong-node click accepted | no |
| E3 | **Form + post-action verification** | fixture form | fill/submit; receipt has pre/post identities; submitted values read back from the response document | receipt lacks `state_transition`; values differ | no |
| E4 | **Retained-document continuation** | long fixture page | three continuation reads; zero network requests after the first; offsets stable; document hash unchanged | any request; offset drift | no |
| E5 | **Interruption / resume** | fixture form, harness killed mid-fill | on restart: re-observe; `resumed` iff identities match, else `diverged` naming fields | resume claimed with mismatched identities | no |
| E6 | **Artifact ingestion round trip** | one file of each type: txt, json, csv, html, pdf, png, unknown-binary | `artifact.bytes@1` hash equals file hash; decoder id recorded; png decodes to `mech.canon_pack@1(rgb8)` and re-encodes to the same canonical hash; unknown binary yields bytes only | any decoded record without a decoder id; any "partial" tree on failure | no |
| E7 | **Unit-state subscription** | `systemd-run --user` a transient sleep unit; stop it | `unit.state@1` events for start and stop with `InvocationID`; reconnect opens a new segment | events missing or delivered without identity | no |
| E8 | **Process-lifecycle coverage honesty** | spawn a 50 ms child and a 5 s child; poll at 1 s | own children: both exact via `pidfd`; polled channel: 5 s child seen, 50 ms child **absent and the record says `coverage: polled, interval=1s`** | polled channel claims completeness | no |
| E9 | **Socket channel** | open/close a loopback listener in a child | `net.socket@1` rows with pid for own process; rows without pid for others marked `pid: unknown` | pid guessed | no |
| E10 | **Topology refold** | logs from E7–E9 | fold → hash; refold → same hash; remove one event → `coverage: gapped`, different hash | equal hash after removal | no |
| E11 | **Device channel** | udev monitor over a real plug event when one naturally occurs (never manufactured) | `dev.event@1` with `SEQNUM` and devpath | — (wait for a natural witness) | no |
| E12 | **Portability rehearsal** | run E1, E6, E7 inside `bwrap --unshare-all` with an empty `/tmp` and no session bus | all pass, or each refusal names the missing resource (`no_session_bus`, `no_user_manager`) | silent degradation | no |
| E13 | **GUI channels declare themselves** | active-window and AT-SPI sensors invoked with no compositor | typed refusal `requires_gui` | a fabricated reading | yes→refused |

None of these route anything to Qwen, OCR, a learner, Formation, Recognition,
Delivery, Dream, or ordinary memory.

---

## 12. Resource estimates (CPU-only; measured where possible, otherwise stated as estimate)

| component | CPU | RAM | storage |
|---|---|---|---|
| inotify + journal + udev + unit-signal subscriptions | negligible (event-driven) | < 50 MB (Python) | KB–MB per day of events |
| polled process/socket scan at 1 Hz (psutil) | ~1–3 % of one core (estimate; 32 cores present) | included above | MB per day |
| one Chromium headless-shell context | bursts of one core on navigation | ~150–400 MB (estimate) | retained HTML KB–MB per page; traces MB per session |
| artifact decode | proportional to artifact; PDF text seconds per 100 pages (pypdf, estimate) | transient | original bytes + decoded structure (≈1–3× original) |
| topology fold / refold | milliseconds per thousand events | small | one snapshot record per fold |
| episode store | negligible | negligible | KB |

Qwen is never required for any of the above to run. Host today: 32 cores, 61 GB RAM
(36 GB available), 436 GB free.

---

## 13. Unknowns and blockers

- **User manager without a session.** Linger is off; `systemctl --user` and the
  session D-Bus vanish when no login session exists. Headless deployment of the
  canonical daemon needs `loginctl enable-linger` (owner action) or a system-scope
  unit; the research channels can be qualified now under the existing session.
- **Stale GUI coupling in the canonical unit** (`DISPLAY=:1`, `XAUTHORITY`) — a
  finding for the owner; not altered here.
- **Unprivileged process events do not exist on Linux.** Polled coverage is honest but
  blind to short-lived processes; exact events need a capability grant (proc
  connector, fanotify, audit, or eBPF). Owner decision, not a default.
- **System-manager D-Bus `Subscribe` from an unprivileged user** — permitted on most
  distributions; unverified on this host.
- **Playwright bundle/version match** and Python 3.14 wheels for Playwright 1.62,
  dbus-fast, pyudev, trafilatura, pypdf — install into a research venv to verify.
- **AT-SPI in headless Chromium** — headless Chromium exposes no AT-SPI tree; the
  accessibility channel for pages is Playwright's `aria_snapshot`, and desktop AT-SPI
  stays GUI-only.
- **Virtual display** for the rendered-surface nerve when pixels matter without a
  monitor: Xvfb / cage / weston are not installed; this is a later, separate stage.
- **Egress allow-listing** for real-network browser experiments: mechanism unverified
  (local proxy candidate); fixture-only experiments need none.
- **Other users' sockets and processes** appear without pids; that is recorded, not
  worked around.

---

## 14. GUI versus headless map (exact)

| works fully headless | requires a compositor / portal / a11y bus |
|---|---|
| Browser Body V0 (Chromium headless shell or Firefox headless) | Native Visual Sensor V0 (xdg-desktop-portal ScreenCast, PipeWire) — optional organ |
| Artifact Ingestion Nerve (all types) | `active_window_sensor` (GNOME Shell / Mutter D-Bus) |
| filesystem, unit, journal, device, own-process, socket, resource channels | `atspi_sensor` (AT-SPI2 bus) |
| topology fold / refold | screen OCR / screen perception (INFERRED, over rendered frames) |
| episode state | a future virtual-display rendered surface (Xvfb / cage / weston — none installed) |
| execution receipts and witness classes | — |

A channel in the right column declares `requires_gui: true` in its Body v1 sensor entry
and returns a typed refusal without one. Nothing in the left column imports, waits
on, or degrades because of anything in the right column.

---

## 15. What this stage must not change (checks)

No edits to Formation, Recognition, Delivery, Dream, memory architecture, evidence
standing, E1, attention policy, value/reward/salience, personality,
self-modification posture, or the creation manifest. No new live permission. No
research event in ordinary-life sinks. Native Visual Sensor V0 keeps its status:
research-qualified, optional, not activated. This document adds no code.

---

# AMENDMENT A — 2026-09-13, four common invariants (owner-directed, prospective)

Frozen before any implementation. Every native-body channel, present or future, is
bound by these four. A record that cannot satisfy one says so in its own fields; it
never fills the gap.

## A1. Body-node identity

Every observation and event identifies the **body node** it was observed on.

`body_node_id` is a Maez-level identity: minted once per body node, persisted with the
body, and independent of hostname, PID, boot id, IP address and container id — all of
which are transient and may be recorded beside it but never substitute for it. Where
mechanically available a record also preserves:

| field | meaning | example source |
|---|---|---|
| `backend_identity` | OS / backend the channel ran on | `uname` sysname, release, machine; backend module id |
| `boot_id` | kernel boot identity | `/proc/sys/kernel/random/boot_id` |
| `namespace_identity` | pid/mnt/net namespace inodes when the process is namespaced | `/proc/self/ns/*` |
| source-native identity | the source's own id for the thing observed | inode, `InvocationID`, devpath, browser page guid |

**Clock domains.** A host monotonic timestamp is scoped to `(body_node_id, boot_id)`.
Every monotonic timestamp is written with its clock domain, and two monotonic
timestamps from different domains are never compared as a common clock. Wall-clock
timestamps carry their own domain (`wall:utc`). Ordering across nodes is established
only by an explicit exchange that carries identities, never by clocks.

## A2. Observation is not omniscience

`SENSED` means exactly: *the named source/channel reported this observation*. It does
not upgrade a snapshot into continuous historical truth.

A polling channel preserves, in every record: the `poll_interval`; the coverage
instants or windows actually observed; its known blindness (what it cannot see, e.g.
processes shorter than the interval); and a `missed_event_standing: UNKNOWN` wherever
source-native event completeness is unavailable. Absence from a poll is never
represented as proof that an entity did not exist between polls. An event channel
whose source provides its own sequence records that sequence and reports gaps from it;
one whose source does not reports `source_completeness: UNKNOWN`.

## A3. Topology edges require mechanical evidence

Every folded edge carries an `evidence_basis` naming the record(s) and the mechanism
that established it. Examples of admissible bases:

| edge | admissible basis |
|---|---|
| process → socket | a source that identifies both mechanically (`/proc/<pid>/fd` → socket inode; `net_connections` rows with pid) |
| service → process | cgroup membership, unit `MainPID`, or unit-scoped process listing |
| browser page → frame | browser-native frame identity delivered by the browser for that page |
| process → executable | `/proc/<pid>/exe` at observation |

**Temporal adjacency alone never creates an edge.** Two records that are near each
other in time and share no identity remain two records. Every derived edge is
rebuildable from its source evidence by refolding, and a fold that cannot re-derive an
edge from retained records drops it and reports the drop.

## A4. Artifact identity is byte identity

A path or URL is a **locator**, never an immutable artifact. Artifact ingestion binds
every decode to the exact bytes actually read: `artifact.bytes@1` records the sha256
and size of what was read, and decoders consume that retained identity, never a
locator that may later resolve to different bytes.

For local files the acquisition contract is **open-once / read / hash**: open one file
descriptor, record the file identity before the read (device, inode, size, mtime,
ctime), read to completion through that descriptor, hash the bytes, re-stat the same
descriptor after the read, and record both identities. A change in size, mtime, ctime
or inode across the read is recorded as `mutation_during_acquisition: true` and the
bytes are retained but marked; the decode does not proceed on a mutated read unless
the experiment explicitly declares that it accepts one. For fetched documents the
identity is the retained response bytes plus the response evidence that delivered
them.

---

# AMENDMENT B — 2026-09-13, Browser Body V0 Slice 1 — fixture results

Implemented under `research/browser_body_v0/` in an isolated research venv
(`local/digital_body_v0/venv`, Playwright for Python 1.62.0, Chromium headless shell
151.0.7922.34 revision 1234). Run `slice1-20260913T175511-8a8fb8f1`: **B1–B6 all pass**,
2.43 s wall, no `DISPLAY` or `WAYLAND_DISPLAY` in the environment, no GUI sensor
imported, Chromium sandbox on, one non-loopback request attempted by the probe and
refused by the route guard, zero reached the network.

**What Playwright did:** lifecycle, page/frame events, `page.content()`,
`aria_snapshot`, request/response events, and the CDP session. **What Maez owns:**
`browser.observation@1` (identity over page, frame, navigation epoch, URL, the
browser's own `loaderId` and document node id, document bytes hash, ARIA hash),
`target_ref` (descriptor + subtree hash + `backendNodeId`), verification before
execution, the research receipt, episode events. Actuation is delivered to the
verified `backendNodeId` through CDP (`Input.dispatchMouseEvent` at the node's box;
`Input.insertText` after focusing the resolved node), so a locator can never
re-resolve onto a different node between verification and action. Chromium only:
Firefox has no CDP.

| experiment | result | the mechanical fact |
|---|---|---|
| B1 navigation | pass | click on `#to-b`: URL, navigation epoch (+1), `loaderId`, document hash all changed; receipt `WC3-like` |
| B2 form | pass | `#name` value read back through the node's own identity = `Maez`; `#note` untouched; same `backendNodeId` before and after. **`page.content()` does not serialize `input.value`**, so the document hash did not change; the post-state is the node property, recorded as `dom_property:value` |
| B3 stale target | pass | identical re-render kept the subtree hash and changed `backendNodeId` → `STALE_OBSERVATION:source_node_identity`, click count stayed 0; a duplicate → `STALE_OBSERVATION:descriptor_ambiguous`, count 0; control click → count 1 |
| B4 tabs | pass | distinct page ids; a closed page's `target_ref` → `PAGE_CLOSED`, observe refused; surviving page identity stable |
| B5 retained document | pass | 68,787 response bytes retained once; four reads (3 × `partial:limit_reached`, 1 × `end_of_document`) reassemble to the same sha256; `/long.html` fetched exactly once before and after |
| B6 interruption / resume | pass | phase 1 SIGKILLed as a process group after `pending_action`; arm A re-observed, all four compare fields equal → `resumed`, action re-bound to the fresh generation, performed, `post_state_verified`, `completed`; arm B page served as v2 → `diverged` on `document_sha256`, `aria_sha256`, `aborted`, no receipt with transport |

Episode ancestry recorded, not labelled: `open → pending_action → interrupted →
resumed → pending_action → post_state_verified → completed` and `open →
pending_action → interrupted → diverged → aborted`. `interrupted` carried
`writer_alive: false` with basis `same_boot_pid_probe`; on a different boot or body
node the liveness would be `unknown` and the episode could not be marked interrupted.

Resources: children max RSS 160,468 KiB; 1.06 s user + 0.31 s sys CPU across driver
and browser; run directory 216 KB; research venv 153 MB; headless shell 262 MB.

Not done, by scope: no internet browsing, no canonical action tier, no owner
profile, no screenshots, no Qwen, no artifact types beyond the retained HTML, no
other channels, no canonical episode state, no memory ingestion. Linger remains a
separately recorded deployment blocker; this run proves the research body is
headless, not the canonical daemon.

---

# CLARIFICATION C — 2026-09-13, browser observation is multi-facet (prospective)

A browser observation is several kinds of evidence, and none of them is the whole
browser state:

| facet | what it is evidence of | what it is not |
|---|---|---|
| retained response bytes | the bytes the server delivered for that request | the page after scripts ran |
| DOM serialization (`page.content()`) | the element tree as serialized at that instant | live mutable properties — B2 showed `input.value` changing with no change in the serialization |
| runtime DOM properties (read through a node identity) | one property of one node at that instant | the tree around it |
| ARIA / accessibility snapshot | the interface state the browser exposes to assistive technology | ground truth of what is drawn |
| network evidence | which requests and responses occurred | what any of them meant |
| rendered pixels (when taken) | what was painted | which node produced which pixel |

Each is preserved as the evidence it actually is, with its own identity, and a record
never presents one facet as exhaustive. `page.content()` in particular must never be
treated as exhaustive evidence of live mutable DOM properties. No Browser Body code
change is required by this note.

---

# AMENDMENT D — 2026-09-13, Artifact Ingestion Nerve V0 Slice 1 — fixture results

Implemented under `research/artifact_ingestion_v0/`. Run
`slice1-20260913T182836-5e7446ed`: **A1–A9 all pass**, 0.98 s wall, no display in the
environment, scratch directory cleaned through the pid-marked guard.

## The path, as built

```
locator / source ──▶ exact acquired bytes ──▶ artifact.bytes@1 (artifact_id = sha256)
                                          ──▶ artifact.decoded@1 (decoder id + version + params)
```

`artifact_id` is the sha256 of the bytes acquired; the pathname, URL, filename and
MIME label are provenance. Retained bytes are content-addressed under the research
store, so the same artifact is stored once and every acquisition points at it.

**Local-file contract** (`acquire_file.acquire`): one `os.open`; `fstat(fd)` before the
read (dev, inode, size, mode, mtime_ns, ctime_ns, nlink, uid); read to EOF through the
descriptor in chunks; hash; `fstat(fd)` again; compare. An AST test pins that `acquire`
contains exactly one open and no path `stat`. Statuses: `stable`,
`mutated_during_read`, `read_failure`, `non_regular_object`,
`source_unlinked_during_read`, `permission_refused`, `source_absent`. Preregistered
mutation policy: retain the bytes read, identify them by their own hash, status
`mutated_during_read`, name the changed fields, never retry.

**Type claims** are four independent facts with provenance: filename extension,
HTTP Content-Type, magic-bytes signature (`signature_table@1`), and, only after a
decode, the decoder used. Agreement is a count, not a verdict.

**Decoder registry** (all MECHANICAL, derived from a SENSED artifact, never rewriting
it): `text.utf8@1` (strict; BOM recorded; refusal names the byte offset),
`json.std@1` (structure key `json.canonical_structure_sha256@1`; re-serialization not
assumed byte-identical), `html.parser.std@1` (a parse of the bytes; not rendered state,
not the live DOM), `image.pillow@1` (Pillow decode → `mech.canon_pack@1(rgb8)`, library
version recorded). Unknown decoder → `KeyError`; unsupported bytes → `refused`; an
undecodable artifact is still an artifact.

| experiment | the mechanical fact |
|---|---|
| A1 stable file | 109,500 B acquired once; descriptor identity recorded; source replaced then deleted; retained bytes still verify |
| A2 mutation | 8 MiB fixture overwritten at the head and grown by 4 B between chunks: `mutated_during_read`, changed `size, mtime_ns, ctime_ns`, `bytes_read` 8,388,612 vs pre 8,388,608 / post 8,388,612, the bytes read retained under their own hash; unlink-after-open arm: `source_unlinked_during_read`, all 2 MiB read, `nlink` 0 |
| A3 same bytes, two locators | `1d04bc23…` at `dir1/same.json` and `dir2/other-name.json`: one artifact id, two acquisition ids, two inodes, one retained file |
| A4 same locator, changed bytes | `1d04bc23…` (74 B) then `ba7a714f…` (80 B) at one path: two artifacts, both retained intact |
| A5 retained network artifact | `/redirect-to-long` → 302 → `/long.html`: redirect chain, final URL, status, headers as received, 68,787 body bytes = the fixture; five reads from retained storage, `/long.html` fetched exactly once; production relation carries the page and observation ids; `page.html` served with a title-mutating script: parsed title `Ingest`, live title `mutated by script` — the response artifact is not the live DOM |
| A6 text aperture | 11 reads at 9,973 B; three chunks backed off a split multibyte character (9,972 B consumed); reassembles byte-exact; only the last says `end_of_document` |
| A7 JSON | `a.json` and `b.json` differ as bytes and match under the named structural comparison; decoded records stand MECHANICAL from SENSED |
| A8 image | 16×8 PNG → canonical RGB8 `3b5cf086…`; reproduced by a second process with a different Pillow (12.2.0 vs 12.1.1) |
| A9 type disagreement | PNG bytes named `photo.jpg` served as `application/json`: all three claims kept, `disagree` recorded, image decoder ok, JSON decoder refuses (`invalid_utf8` at byte 0); `data.json` with agreeing claims still refused by the parser |

Resources: 0.98 s wall; 0.13 s self CPU, 49 MiB self RSS; browser children 0.36 s CPU,
147 MiB max RSS; store 10.66 MB (dominated by the 8 MiB A2 fixture); run dir 10.72 MB.

Not done, by scope: PDF (licence split noted in the design), archives and recursive
expansion, audio, any memory admission, any Qwen path. JPEG decode determinism across
libjpeg versions is unqualified; A8 used PNG deliberately.

---

# CLARIFICATION E — 2026-09-13, artifact consistency and HTTP byte-layer standing (prospective)

**Artifact consistency standing.** A local acquisition labelled `stable` means exactly:
the same opened file object was read to the acquisition boundary, and no mutation was
detected by the contract's pre-read / post-read descriptor evidence (dev, inode, size,
mode, mtime_ns, ctime_ns, nlink) together with the byte count read. It is **not** a
proof that no undetectable in-place mutation occurred during the read: a write that
preserves size and lands within the same timestamp granularity, or a write to a region
already read, is outside what fstat can witness. The evidence basis stays in the record
(`consistency.basis`, `pre`, `post`, `changed_fields`, `bytes_read`), so a reader can
see what was and was not checked.

**HTTP byte-layer standing.** Bytes returned by the Browser Body through Playwright's
response APIs are identified as *the bytes supplied at that API layer*: the response
body after the browser's own transport handling. They are not called raw network or
wire bytes; nothing in the current research body witnesses the wire. Content-encoding
and transfer-decoding semantics (gzip, chunked, brotli) are a later qualification with
a transport-level acquisition of its own. No implementation change is required by this
clarification.

---

# AMENDMENT F — 2026-09-13, Machine Proprioception V0 Slice 1 — results

Implemented under `research/machine_proprioception_v0/`. Run
`slice1-20260913T193753-9ad18696`: **P1–P10 all pass**, 4.52 s wall, no display in the
environment, no browser, no portal, no AT-SPI, no Qwen. 84 records written: 6
`proc.snapshot@1`, 3 `proc.delta@1`, 3 `unit.snapshot@1`, 38 `unit.signal@1`, 5
`net.socket_snapshot@1`, 1 `net.socket_delta@1`, 16 `fs.event@1`, 1 `fs.snapshot@1`, 2
`dev.snapshot@1`, 1 `dev.delta@1`, 2 `res.snapshot@1`, 5 segments, 1 `sensor.gap@1`.

## Evidence classification (frozen)

| channel | backend | evidence kind | standing |
|---|---|---|---|
| process | `/proc` (`stat` field 22, `exe`, `cmdline`, `cgroup`) | snapshot | SENSED; `proc.delta@1` MECHANICAL |
| unit | systemd user manager over D-Bus (dbus-fast 5.0.22): `ListUnits`, `Subscribe`, `UnitNew` / `UnitRemoved` / `PropertiesChanged` | snapshot + native_event | SENSED |
| socket | psutil 7.2.2 `net_connections(kind=inet)` | snapshot | SENSED; `net.socket_delta@1` MECHANICAL |
| filesystem | kernel inotify via the Subscribed Body v0 ctypes watch, subclassed | native_event | SENSED |
| device | sysfs `/sys/bus/*/devices` + `uevent` bytes | snapshot | SENSED; `dev.delta@1` MECHANICAL; live events **UNQUALIFIED** |
| resource | `/proc/{stat,meminfo,loadavg,uptime}`, `statvfs`, `nvidia-smi` | snapshot | SENSED |

The envelope reuses Subscribed Body identity (`event_identity`, `payload_hash`) and adds
`evidence_kind`, clock domains, `sequence_basis` (`body_delivery_index`) beside any
source-supplied sequence (D-Bus serial), and coverage. Deltas refuse two records from
different clock domains.

**Process-instance identity:** `proc.instance@1 | body_node_id | boot_id | pid |
starttime_ticks`. P3 proved a reused pid with different start ticks is a different
instance and the delta names `pid_reused`.

| experiment | the mechanical fact |
|---|---|
| P1 | child pid 1013729 appeared in snapshot 1 with instance `3451f926…` (start ticks 25,490,123) and vanished by snapshot 2; both are MECHANICAL deltas with an interval and `exact_exec_time` / `exact_exit_time` UNKNOWN |
| P2 | a child born and dead between two polls (pid 1013732) was never observed; the delta does not list it; `short_lived_process_detection: UNOBSERVED` — the sensor cannot say it did not exist |
| P4 | session bus `:1.359`; transient `maez-research-proprio-dd18ca90.service` seen with MainPID 1013734, its control group and InvocationID; 38 signals, 10 for that unit including `UnitNew`, `PropertiesChanged` on its object path and `UnitRemoved`; stopped, `LoadState=not-found`, zero research units left; `maez.service` and `maez-web.service` unchanged (active since 2026-09-11 22:24:47, `NRestarts=0`) |
| P5 | loopback listener on 55405 owned by this pid via `/proc/<pid>/fd`; the ESTABLISHED pair observed with the client side owned by the client pid; gone after close; the delta is observational, not a connect event |
| P6 | `IN_CREATE`, `IN_MODIFY`, `IN_CLOSE_WRITE`, `IN_MOVED_FROM` / `IN_MOVED_TO` sharing cookie 104806, `IN_DELETE`; overflow and watch-loss apertures qualified on deterministic bytes (a real overflow was not triggered) |
| P7 | 777 devices across 30 buses, census hash `fa2f1754…` stable across two censuses; uevent parse qualified on a fixture only; live hotplug delivery UNQUALIFIED |
| P8 | CPU ticks advanced by 122 under a research load; memory in bytes; GPU reported through nvidia-smi (21,548 / 24,564 MiB used, no new privilege); no health word anywhere |
| P9 | process→socket (`socket_owner_pid+instance_match`, two record ids) and process→executable (`readlink`) edges; the file node exists with no edge; refold in a clean process from the retained evidence reproduced `5884f4af…` exactly |
| P10 | sensor stopped, `during.txt` created and `before.txt` changed while absent, sensor restarted: new segment chained to the old, `sensor.gap@1` with `events_during_gap: UNKNOWN`, a fresh listing snapshot that shows `during.txt`, and no `fs.event@1` ever names it |

Resources: 4.52 s wall; 0.22 s user + 0.13 s sys self CPU; 35 MiB self RSS; 265 MiB max
child RSS (the P8 load allocates 256 MiB on purpose); run dir 2.4 MB.

**Permission limits and unqualified capabilities.** No exec/exit event source without
a capability grant; the process channel is polled and says so. Other users' sockets
appear without an owner. Live udev event delivery, a real inotify queue overflow,
system-manager D-Bus signals, and eBPF/audit/fanotify are all unqualified or not
adopted. Linger and `DISPLAY=:1` in the canonical unit stay recorded, untouched.

---

# STANDING — 2026-09-13, Machine Proprioception V0 Slice 1

`MAEZ_MACHINE_PROPRIOCEPTION_V0_SLICE1_RESEARCH_QUALIFIED` at `baccd0c` (owner ruling,
2026-09-13). Research standing only: the mechanisms are demonstrated under
`local/digital_body_v0/proprio/`; nothing is integrated into canonical Maez; no research
state becomes canonical state. The four research-qualified organs are now Native Visual
Sensor V0 (`8d11069`), Browser Body V0 Slice 1 (`97709ab`), Artifact Ingestion Nerve V0
Slice 1 (`833c270`) and Machine Proprioception V0 Slice 1 (`baccd0c`). The next stage is
a design, not an organ: the Afferent Bus V0 join,
`docs/superpowers/specs/2026-09-13-afferent-bus-v0-qualification.md`.
