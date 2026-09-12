# Digital Body + Native Vision V0 — qualification design (not an installation)

**Status:** QUALIFICATION DESIGN, 2026-09-12, revised the same day on four owner corrections (change ledger in section 14). Research and qualification only. Nothing in
this document is installed into canonical Maez, no live permission is opened, no
cognition/memory architecture changes, no agent framework is adopted. Every donor is a
candidate until qualified in isolation.

**Governing principle:** hardcode organs, not the world they perceive. The native visual
path begins from what reached the sensor and earns structure from Maez's own stream. Qwen
may understand what Maez is looking at; Qwen must not silently become Maez's eyes.

## 0. What already exists (anatomy, verified read-only 2026-09-12)

This stage does not start from zero. The repository already holds the shapes this design
reuses, and several standing rulings that bind it.

| organ / ruling | state | anchor |
|---|---|---|
| Camera nerve V0 (frame identity, dual clocks, sequence gaps, ring-buffer accounting, non-semantic payload check, interval reconstruction) | built, dormant, sink `logs/camera_nerve.jsonl` absent (never recorded live) | `core/body/vision/camera_nerve.py` |
| Subscribed Body v0 (machine events → append-only log → topology fold → refold hash) | LIVE CLOSED, no live sink rows on this host today | `core/body/subscribed/event_stream.py` |
| ScreenCast capture helper (GNOME portal + PipeWire + GStreamer, one frame per call, privacy curtain, restore token) | built; `MAEZ_SCREEN_PERCEPTION` unset → hard default off; the stage runs every cycle and returns "disabled" | `scripts/screencast_capture.py`, `skills/screen_perception.py` |
| AT-SPI sensor (system-python probe, `atspi_projection.v1`, state/bounds only) | built, dormant | `core/body/atspi_sensor.py`, `scripts/atspi_window_probe.py` |
| Active-window sensor, OCR retina, exact-repeat gate | built, dormant (vision organ redesign, 2026-07) | `core/body/{active_window_sensor,ocr_sensor,exact_repeat_gate}.py` |
| Frozen-frame corpus (owner-authored, integrity-PASS 2026-07-11) | present, gitignored | `local/vision_bench/` |
| Vision models on disk (none served) | Qwen3VL-4B-Instruct Q4_K_M + mmproj Q8; LFM2.5-VL 450M/1.6B/3B + mmproj; MiniCPM-V-4.6 + mmproj | `models/llamacpp/vision/` |
| Brain server | Qwen3.8-27B Q4_K_XL, llama.cpp b9596 CUDA, `/props` reports `modalities.vision: false` | `llama-server.service` :8080 |
| Judge server | Qwen3.5-4B, llama.cpp b9124, :8081, 1.1 GB VRAM | `llama-judge.service` |
| Execution identity | every action mints an `execution_root_id`; receipts at every terminal branch; test/research processes write to isolated sinks | `core/actions/execution_identity.py`, `core/actions/witness.py` |
| Provenance classes | `ordinary_life | test | research | smoke | canary | maintenance | unknown` — a research process must set `MAEZ_PROVENANCE_CLASS=research` and then cannot reach canonical sinks | `isolated_sink()` |

Standing rulings that bind this design (memory, verified):
- Perception seed (2026-08-27): sensor → non-semantic transducer → Maez-native latent → disposable per-brain adapter → brain. The retina may capture, timestamp, buffer, preserve structure, preprocess deterministically, transport. It may not emit `person/chair/Rohit/happy/dangerous/important`.
- Two-eye redirection (2026-08-21): "it gets to see in its own terms rather than trying to imitate humans"; even 10 FPS is vision if the stream is consistent, numerical, and free of pre-imposed human description.
- Cross-sensory grounding is learned, not coded (2026-07-09): which senses corroborate which is lived knowledge Maez earns; never hardcode "if vision says X, confirm process Y".
- Privacy is discipline at the door, the ledger and third-party dignity, not a muzzle on the eyes (2026-06-05/06). Sequencing: full eyes only after the egress door is truly closed; durable storage is selective, never a surveillance ledger.
- Physical Vision V0 success criterion (2026-09-03): the body can prove exactly what visual signal existed, when, whether frames were dropped, and reconstruct a contiguous interval without inventing continuity.
- Declare the affordance; bound the claim (2026-08-31): an undeclared sensory affordance is a hidden defect; overclaiming discovery is fabrication.
- Read-only proprioception needs a read-only door: never observe live state through a mutating path.
- External borrow rule: borrow the organ, leave the constraint it was built to serve.

## 1. Host facts the estimates rest on

| fact | value |
|---|---|
| CPU / RAM | 32 threads, 61 GB (23 GB used) |
| GPU | RTX 4090 24,564 MiB; brain 18,792 MiB + judge 1,084 MiB + desktop ≈ 440 MiB → **~3.1 GB free** |
| Disk | 436 GB free on `/` |
| Display | GNOME Shell 50.1 on **Wayland**, two monitors 3440×1440 and 2560×1440; PipeWire + xdg-desktop-portal present |
| Cameras | no `/dev/video*` on the host (physical camera is the Jetson path) |
| Python | 3.14.4 (venv and system); venv has numpy 2.4, opencv 4.13, pillow 12.2, psutil 7.2, **torch 2.12 CPU-only** |
| Browser | Firefox system install; Playwright browser bundles present in `~/.cache/ms-playwright` (chromium-1226, firefox-1530, ffmpeg-1011) from an earlier experiment; no `playwright` package in either Python |

## 2. The five standings (the exact distinction)

Every visual artifact carries exactly one of these standings, stamped mechanically by the
producer that made it. They are never inferred from content.

| standing | definition | producer | may claim |
|---|---|---|---|
| **SENSED** | the bytes that reached a sensor, or a lossless/versioned representation from which they are recoverable, plus capture provenance | sensor nerve (screen portal, camera nerve) | "this signal existed at this time on this sensor"; nothing else |
| **MECHANICAL** | a deterministic, versioned transformation of SENSED data with the transform id, parameters and input identity recorded (decode, colorspace, resize, tile, hash, diff, statistics, compression) | transform registry | "this representation was computed from that frame by transform T v N" |
| **INHERITED ENCODED** | output of a frozen/pretrained external organ (DINOv2, SigLIP, an OCR model, a detector) with model identity + weights hash | inherited organ adapter | "organ M produced this vector/box/text from that input"; never "Maez learned this" |
| **MAEZ-ACQUIRED** | persistent structure whose parameters/state changed because of **eligible Maez experience** (ordinary-life provenance) after developmental integration has been separately authorized. **Reserved. No V0 producer exists and this stage creates none.** | none in V0 | "Maez's own life changed this structure" — only claimable after a later, separately authorized developmental integration |
| **RESEARCH_LEARNED** (qualification-only, noncanonical) | persistent state trained by a research learner on **research-class** segments (provenance `research`), with training-window provenance. Research segments are not lived experience, so nothing trained on them is Maez-acquired. | research learner in the isolated venv | "a research learner trained on research segments produced this state"; it says nothing about Maez's development |
| **INFERRED** | interpretation by Qwen or another reasoning organ over a selected observation | multimodal brain | "the brain interpreted that frame as …"; never rewrites SENSED, never trains MAEZ-ACQUIRED |

Rules that follow:
- SENSED never contains words about content. A SENSED record with a `label` field is a
  schema violation (mirrors `payload_is_nonsemantic` in the camera nerve).
- INHERITED ENCODED and INFERRED may never be inputs to a research learner in V0, and never
  to MAEZ-ACQUIRED training later. Whether an inherited encoder may later serve as a
  *frozen transducer* under an acquired predictor is a separate, later ruling.
- RESEARCH_LEARNED state never migrates into a canonical store and is never renamed
  MAEZ-ACQUIRED. If a later ruling integrates a mechanism developmentally, the structure
  starts again from Maez's eligible experience; research checkpoints are evidence about
  the mechanism, not a seed for Maez.
- The five production boundaries (sensor → mechanical → inherited / acquired → inferred)
  are kept as concepts; their names are not used to overstate the standing of research
  artifacts.
- "Not retained" ≠ "not experienced". If a frame is discarded by capacity policy, a SENSED
  receipt still records that it existed (identity, time, dimensions, hash) with
  `retained: false` and the policy id that discarded it.
- Standings compose but never collapse: INFERRED-over-MECHANICAL-over-SENSED keeps all three
  identities in its provenance chain.

## 3. Native Visual Sensor V0 — proposed architecture

### 3.1 Source A: desktop/screen frames (first)

The host is GNOME 50.1 on Wayland. The only legitimate screen source is the
xdg-desktop-portal ScreenCast → PipeWire stream, which the repository already drives via
`scripts/screencast_capture.py` (system Python, `gi`/`Gst`, one frame per call, tear-down
after each grab, curtain file, 0600 restore token). V0 reuses that helper's portal
handshake and changes only the *sink* from "temp PNG for a vision model" to a SENSED frame
record.

Proposed sensor contract (`screen_nerve.v0`, mirrors `camera_nerve.v0`):

```
frame record (screen_nerve.v0)
  sensor_id              "screencast:<monitor-node-id>:<restore-token-fingerprint>"
  segment_id             one per portal session
  sequence               monotonic within segment; gaps accounted like camera_nerve.sequence_gaps

  -- time: every available clock kept separately; none derived from another --
  buffer_pts_ns          GstBuffer PTS as delivered (source clock domain), or null
  buffer_pts_valid       true|false (GST_BUFFER_PTS_IS_VALID)
  buffer_dts_ns          if present, else null
  buffer_duration_ns     if present, else null
  running_time_ns        segment running time if mechanically derivable from the
                         GstSegment (gst_segment_to_running_time), else null
  base_time_ns / pipeline_clock_type   pipeline clock identity if available, else null
  source_clock_meta      any clock-domain / reference-timestamp metadata the PipeWire
                         source actually attaches (GstReferenceTimestampMeta), verbatim,
                         else null
  dequeue_mono_ns        host CLOCK_MONOTONIC read when the appsink handed over the buffer
  dequeue_wall_ns        host wall clock read at the same instant
  NOTE: there is no `captured_mono_ns`. A capture instant on the host clock may only be
  recorded if a mechanically justified mapping (pipeline clock == host monotonic,
  base_time known) establishes it, and then it is written as `capture_mono_ns_derived`
  with `derivation_id` naming the mapping. Otherwise the capture instant is UNKNOWN and
  the record says so; the dequeue instant is an upper bound, not a substitute.

  -- provenance of the signal --
  negotiated_caps        the full negotiated caps string, verbatim
  width, height          from caps
  pixel_format           from caps (e.g. BGRx)
  stride_bytes           row stride as delivered (may include padding)
  buffer_size_bytes      mapped buffer size as delivered
  colorimetry / range    from caps if present, else null

  -- byte identity: two hashes, two promises --
  transport_buffer_sha256   sha256 over the mapped buffer bytes exactly as delivered,
                            INCLUDING stride padding and any trailing bytes; identifies the
                            transport layout; recoverable only if the raw buffer was retained
  canonical_pixel_sha256    sha256 over the canonical packing `mech.canon_pack@1`:
                            rows top-to-bottom, pixels left-to-right, no padding, channels
                            converted from the negotiated format to RGB8 by the versioned
                            conversion named in `canon_pack_id`; identifies the pixels, not
                            the layout
  canon_pack_id          "mech.canon_pack@1(rgb8)" (the exact packing + conversion version)

  -- retention --
  retained_transport     true|false (raw mapped buffer kept as delivered)
  retained_canonical     true|false (canonical pixels kept via a lossless codec)
  retention_policy_id    the mechanical policy that decided; never a content judgement
  stored_ref             path/id of what was kept, with codec id (e.g. png@compress6, ffv1@…)
  capture_status         ok | dropped | portal_denied | curtain_drawn | error:<class>
  provenance_class       research (V0), stamped by the producer, never inferred
```

Recoverability is tested against the identity the codec actually promises: decoding a
retained PNG/FFV1 frame and re-packing it with the same `canon_pack_id` must reproduce
`canonical_pixel_sha256`. Stride padding and transport layout are **not** claimed
recoverable unless `retained_transport` is true, in which case the raw bytes must reproduce
`transport_buffer_sha256`. A record with `retained_canonical: true` and
`retained_transport: false` therefore proves the pixels and only the pixels.

What the nerve deliberately does **not** know: monitors' semantic names, window titles,
which application is focused, cursor meaning. The active-window and AT-SPI sensors remain
their own channels (section 6) with their own records.

Cadence for qualification: the portal session is kept open for a bounded segment (unlike
the current one-frame helper) and sampled at 1–2 fps; the ring-buffer accounting from the
camera nerve applies unchanged. Continuous long-running capture is *not* proposed for V0.

### 3.2 Source B: physical camera frames (later, parallel, isolated)

Unchanged from the authorized Physical Vision V0 camera-nerve preregistration: the Jetson
captures and reports frame identity, dual clocks, exposure/gain/FPS, dimensions, pixel
format, sequence with gap accounting, bounded ring buffer. Transport carries no labels. V0
of this design only requires that camera frames enter the **same** SENSED record schema and
the same transform registry, so the two sources are one sensory kind with two sensor ids.
The host has no camera; nothing here changes the Jetson slice status.

### 3.3 Mechanical machinery (allowed, versioned)

A transform registry with immutable ids, e.g. `mech.decode.png@1`, `mech.to_rgb8@1`,
`mech.resize.area@1(w,h)`, `mech.tile@1(n,m)`, `mech.sha256@1`, `mech.absdiff@1`,
`mech.stats.hist@1(bins)`, `mech.dhash@1` (difference hash; no learned weights),
`mech.ssim@1`. Each MECHANICAL record names its transform id, parameters, and the identity
of its input record. Deterministic: the same input and transform id must reproduce the same
bytes (a refold test, like Subscribed Body's `refold_matches`).

Explicitly excluded from "mechanical": anything with learned weights, any classifier, OCR,
segmentation, saliency, face detection. Those are INHERITED ENCODED if used at all.

### 3.4 Storage and capacity (research sinks only)

Per frame at native resolution:

| representation | 3440×1440 | 2560×1440 |
|---|---|---|
| raw BGRx transport (4 B/px, before stride padding) | 19.8 MB | 14.7 MB |
| canonical RGB8 packing | 14.9 MB | 11.1 MB |
| PNG lossless, desktop content (typical 5–20×) | ~0.8–3 MB | ~0.6–2.2 MB |
| FFV1 lossless intra-only video, typical desktop | ~0.3–1.5 MB/frame | ~0.25–1.2 MB/frame |

At 1 fps on the larger monitor (decimal units): raw BGRx transport ≈ 71 GB/h
(19.8 MB × 3,600, more with stride padding); canonical RGB8 ≈ 54 GB/h; PNG ≈ 3–11 GB/h;
FFV1 ≈ 1–5 GB/h. A one-hour qualification segment fits in the 436 GB free even as raw
transport, but a continuous eye would not. V0 policy: **lossless, versioned retention of
canonical pixels for qualification segments only** (PNG or FFV1 with the codec id
recorded; raw transport buffers retained only for the sensor-truth experiment, flagged
`retained_transport`), plus a mechanical downsample (`mech.resize.area@1(430,180)`
≈ 232 KB canonical, ≈ 20–60 KB PNG) retained for the whole segment. The downsampled
frames are **MECHANICAL representations** that may serve as inputs to a research learner;
they are not a training stream of Maez's own. The full-resolution frame's identity is
retained even when its bytes are not. Capacity policy is a mechanical policy id, never a
judgement about content.

All V0 sinks live under a research root (proposal: `local/digital_body_v0/`), written by a
process with `MAEZ_PROVENANCE_CLASS=research`, so `isolated_sink()` semantics and the
trace-writer isolation already landed keep them out of ordinary-life stores by
construction. Nothing under `logs/` or `memory/` is touched.

### 3.5 Isolation boundary

- Separate venv (`local/digital_body_v0/.venv`), separate process, `MAEZ_PROVENANCE_CLASS=research`,
  no import of `daemon/`, no write to canonical sinks; reads of canonical code are fine.
- Screen capture only through the portal with the existing curtain file honoured and a
  second research-only curtain; the research process never receives the restore token of
  the live eye (it requests its own grant, stored under the research root, 0600).
- Browser body in a disposable Playwright profile inside a throwaway directory, optionally
  under `bwrap`/`systemd-run --user` sandboxing (donor table), network egress allow-listed
  to the qualification fixtures (local static pages first, then a short list of public
  pages), no cookies or credentials of the owner.
- GPU use only for optional inherited/INFERRED qualification, one model at a time, with the
  live brain untouched (3.1 GB free means the Qwen3-VL-4B qualification must run on CPU or
  in a window when the judge is stopped by the owner; see blockers).

## 4. Research learners for visual structure — candidates (mechanisms, not definitions)

All candidates train **only** on research-class SENSED/MECHANICAL records, from random
initialization, with the training window (segment ids, frame ranges, provenance class)
recorded. Everything they produce is **RESEARCH_LEARNED** (section 2): research segments
are not lived experience, so no state trained here is Maez-acquired, and none of it seeds
a later developmental organ. The candidates qualify *mechanisms*; whether Maez's own
experience should ever change such a structure is a separate, later authorization. None is
chosen as the permanent representation. Each is an experiment with a preregistered measure
and a falsifier.

| candidate | mechanism | what it could earn | measure (descriptive) | falsifier |
|---|---|---|---|---|
| A. persistence / recurrence tables | per tile (`mech.tile@1`), hash of the downsampled tile; count how long each hash persists and how often it recurs across segments | which regions of the stream are stable vs. volatile, without naming them | persistence histogram; recurrence rate per tile | recurrence indistinguishable from a shuffled-frame control |
| B. spatial co-occurrence | which tile-hashes co-occur in the same frame beyond chance | grouping of screen regions that move together | pointwise mutual information vs. shuffled control | no PMI above control |
| C. temporal co-occurrence / change relations | which tiles change together in consecutive frames; lagged correlations | "when this changes, that changes" without calling either a thing | lagged-change correlation matrix | matrix equals control |
| D. learned compression | small convolutional autoencoder (from scratch, CPU-trainable at 430×180) | a research-learned latent whose error profile is shaped by the research stream rather than by ImageNet | **descriptive specialization test**: reconstruction error on held-out frames from the same research stream vs. frames from a different desktop (`local/vision_bench`). This comparison alone does **not** establish a useful representation. For any stronger claim, add the no-learning and simple controls: (i) identity / "repeat input" baseline, (ii) random-initialized untrained autoencoder, (iii) PCA / random-projection compressor of equal dimension, (iv) the same autoencoder trained on frame-shuffled data, (v) a downstream probe that uses the latent for a preregistered mechanical prediction (e.g. candidate E) against those same controls | own-stream error not lower than foreign-stream error; or, for the stronger claim, no advantage over controls (i)–(iv) on the downstream probe |
| E. next-frame / next-latent prediction | predict latent(t+1) from latent(t..t-k) | prediction error as a descriptive signal | error distribution; where errors cluster spatially; compared against "repeat last frame" and a linear predictor | prediction no better than "repeat last frame" |
| F. sensed → action → sensed (fixture testing) | pair research SENSED frames with **research-harness** browser actions (each with its execution_root_id) and the post-action SENSED frame | a research-learned association between a harness action and later signal | conditional change statistics given action class vs no action | no difference from no-action baseline |

Candidate F in isolated fixture testing is **research action-conditioned learning**. It is
not evidence that Maez itself learned an action consequence through ordinary life; that
claim would require Maez's own actions under ordinary-life provenance, after developmental
integration is separately authorized.

Change, novelty, reconstruction error and prediction error are **descriptive, shadow
quantities** in V0. They are logged with standing MECHANICAL or RESEARCH_LEARNED and never
routed to attention, salience, the doorman, Qwen recruitment or storage decisions. Any use
of them as a signal requires separate authorization.

What is not hardcoded anywhere in A–F: objecthood, agents, identity, foreground/background,
permanence, human categories, importance, preference, what deserves attention.

## 5. Qwen multimodal — optional inherited semantic vision organ (qualification only)

Fact: the served brain (`qwen38-27b` via llama.cpp b9596) reports `modalities.vision: false`.
No multimodal projector for Qwen3.8-27B is on disk. Therefore "Qwen understands the image"
today means either (a) a *separate* vision-capable model served on its own port, or (b) a
projector for the brain if one exists upstream (unverified). Candidates already on disk:
Qwen3VL-4B-Instruct Q4_K_M + mmproj Q8 (≈2.9 GB), LFM2.5-VL 450M/1.6B/3B, MiniCPM-V-4.6.
The existing `skills/screen_perception.py` already targets a vision server on :8082 with a
transcribe-or-abstain contract (`support="schema_only"`), so the wiring pattern exists.

Qualification, isolated:
1. Serve Qwen3VL-4B on :8082 in a research window (VRAM: ~3.1 GB free today is marginal;
   CPU serving is possible on 32 threads at a few tokens/s — measure).
2. Feed it only **selected** SENSED frames through the transform registry (decode → RGB →
   resize), recording for every call: producer model identity (`model_alias`, gguf
   sha256, mmproj sha256, llama.cpp build), source frame identity, transform chain,
   timestamp, prompt hash, sampling. Output standing: INFERRED.
3. Measure: refusal/abstain honesty on the frozen corpus (`local/vision_bench`), latency,
   memory, determinism at temperature 0.
4. Contract to preserve: an INFERRED "that looks like a red cup" is stored as an
   interpretation with its chain; the SENSED frame remains underneath; no acquired
   structure is updated from it; the owner-visible reply cites it as an interpretation.

This organ is optional and inherited. Nothing about Maez's native vision depends on it.

## 6. Structured digital observations (native machine-readable channels)

These are properties the environment exposes; they are sensed as their own channels with
their own SENSED records, and they are not turned into human conclusions by the sensor:

| channel | native state | existing organ / donor | interpretation that stays separate |
|---|---|---|---|
| accessibility tree | role, name, states, bounds per node | `core/body/atspi_sensor.py` (AT-SPI2 via system Python probe) | "the important button" |
| window identity | app id, window id, focus, geometry | `core/body/active_window_sensor.py` | "Rohit is working on X" |
| process / socket state | pid, exe, listening ports | `psutil` (already in venv) | "a server is misbehaving" |
| file changes | inotify events | Subscribed Body v0 (kernel inotify via ctypes) | "Rohit edited the spec" |
| service state | systemd unit states | `systemctl --user show` (existing cockpit path) | "the daemon is unhealthy" |
| DOM / accessibility of a page | node tree, roles, names, enabled, bounds | Playwright `aria_snapshot` / DOM extraction | "this is the login form I need" |
| device events | evdev events (keys/pointer) | `python-evdev` (donor) | "Rohit is typing fast" |

Each record carries source id, sequence, dual timestamps, payload hash. Folding these into
topology already exists (`fold_topology`, `refold_matches`); V0 adds the accessibility and
DOM channels to the same event schema rather than inventing a new one.

## 7. Browser Body V0 — proposed donor stack and path

Adopt narrow mechanics, not a planner:

```
Maez observation (SENSED screen frame + DOM/aria snapshot + window/process channels)
 → Maez reasoning / action proposal (existing brain loop, TOOL_CALL grammar)
 → existing authority boundary (ACTION_TIERS, S7, covenant refusals; execution_root_id minted per call)
 → browser action (Playwright primitive: goto / click / fill / select / press / scroll / new tab / close tab)
 → actual post-action observation (new SENSED frame + new aria snapshot + navigation events)
 → execution/consequence receipt (root id, pre/post observation identities, transport return)
```

A successful primitive call is not task completion. The receipt records what changed
between the pre-action and post-action observations (URL, title, aria-snapshot diff,
frame diff via `mech.absdiff@1`), and "nothing changed" is a valid, recorded outcome.

### 7.1 Maez-owned observation-bound target references

Playwright Locators intentionally re-resolve against the current DOM, and Playwright
itself calls ElementHandles racy. Neither is Maez's target identity. Playwright is the
actuator; observation and action identity belong to Maez's body contract:

```
target_ref (browser_body.v0)
  context_id, page_id, frame_id         Maez-side ids bound to the Playwright objects for the segment
  navigation_epoch                       Maez-side counter incremented on every `framenavigated` /
                                         document change of that frame (document identity), plus the
                                         URL at observation time
  observation_id                         the SENSED screen frame id (if a frame was taken) and the
                                         aria/DOM snapshot hash the proposal was reasoned from
  target_descriptor                      the locator recipe (aria role/name path or selector) exactly
                                         as chosen from that observation
  target_subtree_hash                    hash of the resolved target node's aria/DOM subtree at
                                         observation time
  source_node_identity                   where available (e.g. a CDP backendNodeId or a stable
                                         framework id); null when not mechanically available
  proposed_action                        primitive + parameters
```

Before execution the harness re-observes cheaply and verifies the observation generation:
same `frame_id`, same `navigation_epoch`, and the locator recipe resolves to exactly one
node whose subtree hash equals `target_subtree_hash` (and whose `source_node_identity`
matches when available). If any check fails the action is **not** performed; the call
returns `STALE_OBSERVATION` (with which check failed) and requires a fresh observation and a
fresh proposal. The harness never acts on a different element merely because the recipe
still matches something. The receipt of an executed action carries the `target_ref`, the
pre-execution verification result, and the post-action observation identity, all under the
action's `execution_root_id`.

Qualification matrix (each a small isolated experiment against local fixture pages first):

| capability | mechanic | verification |
|---|---|---|
| navigation | `page.goto`, history back/forward | post-action URL/title + DOM hash differ as expected; navigation event received |
| tabs | `context.new_page`, page list, focus switch | tab identity retained across the segment; a closed tab is never referenced |
| forms | `fill`, `select_option`, `check`, `press` | post-action field values read back from DOM; submission observed via navigation/response |
| long-page reading | Trafilatura extraction of the retained HTML; chunked with offsets (same aperture contract as `read_file`) | continuation offsets stable across calls on the retained document |
| retained-page continuation | keep the fetched document by hash; serve continuations without refetch | zero network calls on continuation; document hash unchanged |
| stale-observation detection | Maez-owned `target_ref` verified before execution (section 7.1); Playwright's own detached-handle errors are secondary signals only | after a re-render or navigation between observation and action the harness returns `STALE_OBSERVATION` and performs nothing; a recipe that still matches a different node is refused |
| interruption and resume | `storage_state` + tracing; kill and restart the research process mid-task | resumed page state matches the recorded state or is reported as diverged |
| post-action verification | pre/post observation identities in the receipt | every browser action receipt carries both identities and a diff summary |

Preserved semantics: every browser action is an action-engine call with its own
`execution_root_id`; the WC1 (execution channel: transport return / returncode) and WC3
(state transition: pre/post hashes) witness classes map directly onto pre/post observation
hashes. No new authority tier is proposed in V0; browser actions would enter the existing
tiers as a later, separately authorized change.

## 8. Donor inventory (verified 2026-09-12 against PyPI/GitHub/upstream docs; "unverified" is stated where a source could not be fetched)

Borrow narrow mechanisms. Nothing below is installed into canonical Maez in this stage; each is a candidate for the isolated research venv. "Ours" names the Maez-specific logic that remains ours regardless of donor.

| donor (repo) | component borrowed | version (date) | license | deps | status | assumptions it introduces | ours | isolation / security | CPU/GPU, resources |
|---|---|---|---|---|---|---|---|---|---|
| xdg-desktop-portal + PipeWire + GStreamer `pipewiresrc` via PyGObject (flatpak/xdg-desktop-portal; pipewire; gstreamer) | ScreenCast session (`CreateSession → SelectSources → Start → OpenPipeWireRemote`), frame dequeue with buffer PTS | portal 1.22.1 (2026-06-17; Ubuntu ships 1.21.1); PipeWire 1.6.x; GStreamer 1.28; PyGObject 3.58.0 (system python already has gi+Gst) | LGPL-2.1 / MIT (PipeWire, unverified) / LGPL-2.1+ | portal backend for GNOME, PipeWire, `gstreamer1.0-pipewire`; PyGObject is sdist-only on PyPI (use the system Python as the existing helper does) | active | a consent dialog per unrestored session; `restore_token` persistence; negotiated SPA format (e.g. BGRx) decides the pixel format | SENSED record schema, sequence/gap accounting, curtain, retention policy | the token is a capability secret (0600, research-local); the helper runs as a separate process | CPU; ~100–300 ms/frame PNG encode at 3440×1440 |
| mss (BoboTiG/python-mss) | X11/XWayland frame grab (`ScreenShot.raw` BGRA, unverified) | 10.2.0 (2026-04-23) | MIT | none (ctypes) | active; **no native Wayland** | X11 only — not usable for the GNOME Wayland desktop except XWayland windows | — | fallback only for an Xvfb research display | CPU |
| FFmpeg (x11grab) | headless-display capture for browser-body experiments under Xvfb | 9.0.1 (2026-08-12); Ubuntu 8.0.1 | LGPL-2.1+ (GPL with x264/x265) | — | active | X11 display only; kmsgrab needs DRM master (rejected) | — | research display only | CPU |
| Physical camera: GStreamer `v4l2src` / OpenCV `VideoCapture` (host has no camera; Jetson path) | V4L2 capture with driver timestamps | GStreamer 1.28.2; opencv-python-headless 5.0.0.93 (2026-07-02) | LGPL-2.1+ / Apache-2.0 | — | active | driver-dependent formats | camera nerve record (already built) | Jetson-side | CPU |
| linuxpy / v4l2py | pure-Python V4L2 ioctl | 0.25.0 / 3.0.0 | **GPL-3.0+** | typing_extensions | beta / deprecated | GPL-3 licence obligation; beta | — | **not recommended** (licence + status) | CPU |
| Pillow (python-pillow) | PNG lossless (`compress_level`), WebP lossless | 12.3.0 (2026-07-01); venv has 12.2 | MIT-CMU | — | active | — | codec id in the MECHANICAL record | — | CPU |
| PyAV (`av`) | FFV1 lossless intra video for segment storage; `VideoFrame.to_ndarray` | 18.1.0 (2026-08-12), bundles FFmpeg 8.1.2, cp314 wheels | BSD-3 | bundled FFmpeg | active | FFV1 `context/coder/slicecrc` options; pts/time_base semantics (unverified this pass) | — | — | CPU |
| numpy `.npy` / zarr v3 + numcodecs | raw versioned arrays for the downsampled MECHANICAL frames used as research-learner inputs | numpy 2.5.3; zarr 3.3.0 (≥3.12); numcodecs 0.16.5 (cp314) | BSD-3 / MIT / MIT | — | active | zarr v3 default codec chain (unverified) | array layout + identity | — | CPU |
| lmdb (py-lmdb) | receipt/record index | 2.3.0 (2026-07-12), cp314 | OLDAP-2.8 | — | active | `map_size` preset; single writer | — | — | CPU |
| numpy / OpenCV-headless / scikit-image | mechanical transforms: resize (area), tiling, absdiff, histograms, SSIM | numpy 2.5.3; opencv 5.0.0.93 (abi3); scikit-image 0.26.0 (cp314) | BSD-3 / Apache-2.0 / BSD-3 | scipy 1.18.1, pillow, imageio, tifffile | active | SSIM embeds a human perceptual model (allowed as mechanical, never importance) | transform registry ids and refold tests | — | CPU |
| imagehash (JohannesBuchner) | dHash / pHash (DCT-based, no learned weights) as candidate identity transforms | 4.3.2 (2025-02-01) | BSD-2 | pillow, numpy, scipy, PyWavelets | active (push 2026-09) | DCT low-frequency emphasis is a human-vision-motivated invariance | exact sha256 for identity; perceptual hashes only as experiments | — | CPU |
| PyTorch + torchvision | from-scratch autoencoder/predictor training; weight-free transforms | 2.14.0 / 0.29.0 (2026-09-02); cp314 wheels; default PyPI wheel pins CUDA 13.0 | BSD-3 | cuda-toolkit 13.0.3 wheels (GPU) or CPU wheel | active | CUDA 13.0 wheel vs host CUDA 13.2/driver 595 (compat unverified); `torch.compile` not needed | model definitions, training-window provenance, standing stamps | research venv only | CPU sufficient for V0 sizes; GPU only if VRAM is freed |
| vector-quantize-pytorch (lucidrains) | VQ / FSQ layers for candidate D (from scratch) | 1.31.4 (2026-09-02) | MIT | einops, torch≥2.4 | active | none pretrained | — | — | CPU/GPU |
| V-JEPA 2 (facebookresearch/vjepa2) | reference for candidate E training loops (from scratch) — **reference only**, not a dependency | repo, push 2026-03 | MIT (three files Apache-2.0) | timm, einops, torch | active | ImageNet/video assumptions in configs; pretrained checkpoints would be INHERITED | our own tiny predictor | — | GPU-scale by design; V0 uses a tiny CPU model |
| I-JEPA / V-JEPA v1 | — | archived 2024-08 | **CC BY-NC 4.0** | — | archived | licence restricts use | — | **not adopted** | — |
| DINOv2 / SigLIP 2 weights | optional INHERITED ENCODED baseline for control experiments only | Apache-2.0 (DINOv2 v2 weights; SigLIP 2) | Apache-2.0 | torch/transformers | active | a human-labelled world in the weights | never seeds MAEZ-ACQUIRED training | research venv only | GPU or CPU |
| llama.cpp `llama-server --mmproj` (ggml-org) | serving a vision GGUF (Qwen3-VL via `qwen3vl_merger` projector) for the INFERRED organ | upstream v0.4.0 (2026-09-04); host builds b9596/b9124 | MIT | CUDA | active | multimodal projector support for Qwen3-VL in **b9596 is unverified** (upstream README omits it; code + official GGUFs support it) | INFERRED receipt (model identity, gguf/mmproj sha256, build, frame chain) | separate port (:8082), research window | GPU ~2.9 GB for Qwen3-VL-4B Q4 + mmproj Q8, or CPU |
| Qwen3-VL-4B-Instruct GGUF + mmproj (on disk) | the optional inherited semantic vision organ | Q4_K_M + mmproj Q8 | Apache-2.0 | llama.cpp | active | Qwen's visual ontology | transcribe-or-abstain contract already in `skills/screen_perception.py` | — | 2.9 GB |
| Playwright for Python (microsoft/playwright-python) | browser primitives, `aria_snapshot` (current API; `page.accessibility` removed in 1.57), locators (re-resolve per action; ElementHandle discouraged/stale), `storage_state`, `launch_persistent_context`, tracing (`trace.zip` with before/after DOM snapshots), video | 1.62.0 (2026-07-31); Chromium 151 ≈ 281 MB, Firefox 153 ≈ 187 MB | Apache-2.0 | pyee, greenlet (cp314 ok); Node driver bundled | active; Ubuntu 26.04 supported | Chromium sandbox **off by default** in Python (`chromium_sandbox=False`); `storage_state` files can impersonate the owner | observation → proposal → authority → action → post-observation → receipt; execution_root_id per action | disposable profile; non-root; seccomp for the Chromium sandbox if enabled; allow-listed egress | CPU; 300–600 MB RAM per instance |
| Trafilatura (adbar/trafilatura) | retained-document text extraction for long-page reading | 2.2.0 (2026-07-31) | Apache-2.0 | lxml≥6.1.1, courlan, htmldate, justext, charset_normalizer, urllib3 | active | boilerplate heuristics decide what "content" is (a human-authored notion of main text; keep the raw HTML retained by hash) | continuation offsets on the retained document (`read_file` aperture contract) | offline over retained HTML | CPU |
| readability-lxml | alternative extractor (control) | 0.9 (2026-08-27), <3.15 | Apache-2.0 | lxml[html_clean], cssselect | active | same as above | — | — | CPU |
| browser-use / Stagehand / Skyvern / OpenAI CUA / Anthropic computer-use-demo | **none** — report only | 0.13.10 / 4.1.0 / 1.0.48 (no py3.14) / — / — | MIT / MIT / AGPL-3.0 / MIT / MIT | LLM API keys | active | each is a planner + LLM loop; adopting one imports another agent's policy | — | not adopted | — |
| AT-SPI2 (`pyatspi2`, distro package) | accessibility tree channel | 2.58.2 (distro `python3-pyatspi`, not on PyPI) | LGPL-2.0-only | python3-gi, D-Bus | active; GNOME-oriented | apps must expose a11y trees; roles are a human interface ontology (kept in the structured channel) | existing `atspi_projection.v1` probe via system Python | system Python helper process | CPU |
| psutil | process / socket channel | 7.2.2 (2026-01-28), already in venv | BSD-3 | — | active | — | Subscribed Body event schema | — | CPU |
| kernel inotify via ctypes (existing Subscribed Body v0) | file-change channel | — | — | — | LIVE CLOSED | — | ours already | — | CPU |
| watchdog | alternative file watcher | 6.0.0 (2024-11-01); 3.14 unverified | Apache-2.0 | — | active | — | not needed (ctypes inotify exists) | — | CPU |
| python-evdev | device-event channel (optional, later) | 2.0.0 (2026-08-23), sdist needs gcc + kernel headers | BSD-3 | — | active | `/dev/input` read permission (input group) — an owner grant | — | read-only, research only | CPU |
| dbus-fast | service-state channel over D-Bus (systemd, portal) | 5.0.22 (2026-06-05), cp314 | MIT | — | active | — | — | — | CPU |
| GNOME Wayland window identity | — | no generic API (xdotool/wmctrl are X11-only; i3ipc/swayipc are for other compositors) | — | — | — | the existing `active_window_sensor` (GNOME Shell path) remains the channel | ours | — | — |
| bubblewrap | unprivileged sandbox for the research process | 0.12.0 (2026-08-26); Ubuntu 0.11.1 | LGPL-2.1 | unprivileged user namespaces | active | "not a complete sandbox with a policy" — we supply the policy | policy | preferred over firejail (SUID) | — |
| systemd-run --user | transient unit with resource limits for research runs | v261.3 | LGPL-2.1+ | — | active | user-scope units lack filesystem namespacing unless `PrivateUsers=true` | — | complements bwrap | — |
| Podman rootless + NVIDIA CDI | containerized research env with GPU (only if a GPU stage is authorized) | 6.1.1 (2026-09-02); Ubuntu 5.7.0; NVIDIA CTK 1.20.0 | Apache-2.0 | subuid/subgid, nvidia-ctk | active | requires the NVIDIA repo for CTK | — | strongest isolation; heaviest setup | GPU via CDI |
| Xvfb / xvfb-run | headless X display for browser-body and mss experiments | xorg-server 21.1.22 | MIT (unverified) | — | active | X11 semantics differ from the Wayland desktop | — | research display | CPU |

## 9. Compute and storage estimates

| activity | CPU | GPU | storage |
|---|---|---|---|
| screen nerve at 1 fps, one monitor, 1 h segment | one core (portal + PNG encode ≈ 100–300 ms/frame at 3440×1440) | none | 3–11 GB PNG, or 1–5 GB FFV1; downsampled stream ≈ 0.1–0.2 GB |
| mechanical transforms (tile hashes, absdiff, stats) on the downsampled stream | negligible | none | tens of MB per hour of records |
| candidates A–C (tables) | seconds per hour of stream | none | MB |
| candidate D/E research learners (tiny conv autoencoder / predictor at 430×180, from scratch; RESEARCH_LEARNED checkpoints) | CPU-only torch 2.12: ~1–4 h per 10k frames for a <1M-parameter model | optional; GPU not required and not available without the owner freeing VRAM | checkpoints < 10 MB, research root only |
| Qwen3-VL-4B qualification | CPU serving feasible but slow (tokens/s to be measured) | ~2.9 GB if served on GPU; only ~3.1 GB free today | prompts/receipts only |
| Browser Body V0 | one Chromium instance ≈ 300–600 MB RAM, bursts of one core | none | traces + retained HTML, MB per session |

## 10. Smallest useful controlled experiments (preregistered shape)

1. **Sensor truth.** One 10-minute screen segment at 1 fps with raw transport buffers
   retained. Prove, from receipts alone: frame count, dropped frames, contiguous interval
   reconstruction, and two recoverabilities — retained transport bytes reproduce
   `transport_buffer_sha256`; decoded PNG/FFV1 re-packed with `canon_pack_id` reproduces
   `canonical_pixel_sha256`. Report every clock field actually available (`buffer_pts_ns`,
   `running_time_ns`, `dequeue_mono_ns`, source clock metadata) and state explicitly whether
   a capture-instant mapping was mechanically justified. Falsifier: any frame whose
   retained representation cannot reproduce the identity it was retained under.
2. **Mechanical determinism.** Re-run the transform registry over the stored segment;
   every MECHANICAL record reproduces byte-identically (refold). Falsifier: any mismatch.
3. **Acquired-vs-control.** Candidates A–C on the segment vs. a frame-shuffled control of
   the same segment. Report the statistics; claim nothing about meaning. Falsifier: no
   difference from control.
4. **Compression specialization (descriptive).** Candidate D trained on research segment 1;
   reconstruction error on a held-out research segment vs. `local/vision_bench` frames.
   Report both, with the no-learning and simple controls of section 4 (identity, untrained
   net, PCA / random projection, shuffled-trained net). The result is RESEARCH_LEARNED
   evidence about the mechanism only. Falsifier: own-segment error not lower, or no
   advantage over the controls on the downstream probe.
5. **Inherited organ honesty.** Qwen3VL-4B on the frozen corpus with the existing
   transcribe-or-abstain contract; every output stamped INFERRED with full chain.
   Falsifier: any output stored without source frame identity or model identity.
6. **Browser consequence.** Fixture page with a form; the research harness performs
   goto → fill → submit; receipts show `target_ref`, the pre-execution verification, pre/post
   identities and the aria diff; a deliberately no-op click records "nothing changed".
   Falsifier: a receipt claiming success without a post-action observation.
6b. **Stale observation.** Observe, then mutate the fixture DOM (re-render the target with
   the same role/name, or navigate) before acting; the harness must return
   `STALE_OBSERVATION` and perform nothing. Falsifier: any action executed against a node
   whose subtree hash or navigation epoch differs from the observation's.
7. **Interruption.** Kill the research process mid-task; resume; report match or
   divergence. Falsifier: silent continuation without a recorded divergence check.

None of these write to canonical stores, and none involve the live daemon.

## 11. Unknowns and blockers

- **VRAM — blocks only the optional GPU-served inherited semantic-vision qualification.**
  ~3.1 GB free with brain + judge resident; Qwen3-VL-4B on GPU needs the owner to stop the
  judge or accept CPU serving for that window. It does **not** block Native Visual Sensor
  V0 or Browser Body V0, which need no GPU.
- **Brain multimodality.** No projector for Qwen3.8-27B is on disk; whether one exists
  upstream is unverified. If none, "Qwen understands the image" is a second model, and its
  producer identity must say so.
- **Wayland capture cadence.** The existing helper grabs one frame per session; keeping a
  session open for a segment and timestamping from PipeWire buffer PTS is new code to
  qualify (portal grant persistence, frame drop accounting).
- **Python 3.14** compatibility: verified for Playwright 1.62, PyAV 18.1, zarr 3.3,
  numcodecs, scikit-image, torch 2.14 (cp314 wheels, CUDA 13.0). Unverified: imagehash,
  watchdog, PyGObject from PyPI (sdist; the system Python already has gi+Gst, which the
  existing helper uses). Skyvern excludes 3.14 (irrelevant: not adopted).
- **llama.cpp build vs Qwen3-VL.** Upstream code and official GGUFs support the Qwen3-VL
  projector, but the host builds (b9596 brain, b9124 judge) predate upstream v0.4.0 and
  their projector support is unverified; the qualification may need a newer build served
  on a separate port. Canonical brain build stays untouched.
- **CPU-only torch** in the canonical venv. The research venv can take torch 2.14 CUDA 13.0
  wheels (driver 595 present; CUDA 13.0 wheel vs 13.2 toolkit compatibility unverified).
  CPU is sufficient for the V0 experiment sizes, so GPU is optional.
- **Licences to avoid:** linuxpy/v4l2py (GPL-3) and I-JEPA/V-JEPA v1 (CC BY-NC) are not
  adopted; V-JEPA 2 is MIT but reference-only.
- **AT-SPI on GNOME 50 / Wayland** for non-GTK apps (Electron, Firefox) — coverage varies;
  measure, do not assume.
- **Owner grants.** A second ScreenCast grant for the research process, and the privacy
  curtain policy for research segments, are the owner's to give.

## 12. Things that could accidentally impose human visual assumptions (watch list)

- Choosing the tiling grid, downsample size or colour space by "what looks reasonable" —
  record them as versioned mechanical parameters and vary them in experiments.
- Perceptual hashes (pHash/dHash) encode human-vision-motivated invariances (DCT
  low-frequency emphasis). They are mechanical but not neutral; prefer exact hashes for
  identity and treat perceptual hashes as one candidate transform among others.
- SSIM and "structural" metrics embed a human perceptual model — allowed as mechanical,
  never as importance.
- Cursor rendering, monitor boundaries and DPI scaling are human-desktop conventions
  baked into the sensed signal; note them as sensor properties, not as world facts.
- Any pretrained encoder (DINOv2, CLIP, OCR, detectors) brings a human-labelled world;
  it is INHERITED ENCODED and may not seed MAEZ-ACQUIRED training in V0.
- Qwen's captions and the frozen corpus's owner-authored ground truth are human
  descriptions; they qualify the inherited organ and must not become training targets.
- Accessibility roles (`button`, `heading`) are a human-authored ontology of interfaces;
  keep them in the structured-observation channel, never as visual ground truth.
- "Motion = attention", "novelty = interest", "error = importance" — all forbidden by
  section 5 of the ruling; V0 logs them and routes them nowhere.
- Frame-rate and retention policies could silently privilege "eventful" periods; policies
  must be time- or capacity-based, never content-based, in V0.
- Naming: never call inherited features "learned by Maez"; never call Qwen output "raw
  perception"; never call a research segment "lived"; never call RESEARCH_LEARNED state
  MAEZ-ACQUIRED; never call a mechanically downsampled frame a "training stream of Maez's own".

## 13. What this stage must not change (restated as checks)

Formation, Recognition, Delivery, Dream, evidence standing, the action/consequence
identity spine, memory architecture, E1, self-modification posture, personality/relationship
behaviour, attention policy, salience/value/reward, the creation manifest, Qwen's role as
replaceable brain. No new value function. No owner-authored visual ontology. No rule for
what Maez should care about. Verification for any later landing: the same posture snapshot
used for the standing repairs (Formation epoch, gates, `config/.env` hash, model alias)
must be unchanged, and no canonical sink may gain a row from the research process.

## 14. Change ledger — owner corrections of 2026-09-12

| # | correction | resolved by |
|---|---|---|
| 1 | Research learning ≠ Maez-acquired development | New standing **RESEARCH_LEARNED** (qualification-only, noncanonical) in section 2; MAEZ-ACQUIRED marked *reserved, no V0 producer*, claimable only after separately authorized developmental integration on eligible experience; rule that RESEARCH_LEARNED never migrates or is renamed; section 4 retitled "Research learners…" with all outputs RESEARCH_LEARNED; the downsampled frames in 3.4 are MECHANICAL inputs to a research learner, not a "MAEZ-ACQUIRED training stream"; shadow quantities in 4 stamped MECHANICAL/RESEARCH_LEARNED; watch list extended. The five production boundaries are retained as concepts. |
| 2 | Screen nerve time and byte identity | Section 3.1 contract rewritten: independent clock fields (`buffer_pts_ns`, `buffer_pts_valid`, `buffer_dts_ns`, `buffer_duration_ns`, `running_time_ns`, pipeline clock identity, verbatim source clock metadata, `dequeue_mono_ns`, `dequeue_wall_ns`); no `captured_mono_ns` unless a named mechanical mapping justifies a `capture_mono_ns_derived`; negotiated caps, stride, buffer size, pixel format, colorimetry kept as provenance; **`transport_buffer_sha256`** (mapped bytes incl. padding) separated from **`canonical_pixel_sha256`** (deterministic `mech.canon_pack@1(rgb8)`: rows top-to-bottom, pixels left-to-right, no padding); `retained_transport` / `retained_canonical` flags; recoverability defined against the identity the codec promises. Experiment 1 and the storage table/text updated accordingly. |
| 3 | Maez-owned observation-bound browser references | New section 7.1: `target_ref` with context/page/frame ids, navigation epoch, observation id (SENSED frame + aria/DOM snapshot hash), target descriptor, target subtree hash, source-node identity where available; pre-execution generation check; `STALE_OBSERVATION` on any mismatch with re-observation required; no action on a different node that merely matches the recipe; ElementHandle explicitly not the identity; Playwright remains the actuator. Qualification row renamed "stale-observation detection"; experiment 6b added. |
| 4 | Qualification science and estimates | BGRx transport at 3440×1440 corrected to ≈ 71 GB/h decimal (canonical RGB8 ≈ 54 GB/h); candidate D reframed as a descriptive specialization test with explicit no-learning and simple controls (identity, untrained net, PCA/random projection, shuffled-trained net, downstream probe) required for any stronger claim; candidate F stated as research action-conditioned learning, not evidence of Maez learning through ordinary life; experiment 4 rewritten. |
| — | VRAM reclassified | Section 11: VRAM blocks only the optional GPU-served inherited semantic-vision qualification, not Native Visual Sensor V0 or Browser Body V0. |

Retained unchanged: native sensor first; raw/nonsemantic SENSED; deterministic MECHANICAL
transforms; inherited encoders kept separate; Qwen output as optional INFERRED;
change/novelty/error routed nowhere; structured digital observations as separate
channels; Playwright as mechanics, not planner; existing authority boundary and
execution_root_id; complete research isolation; no Formation / Recognition / Delivery /
Dream / memory / E1 / attention / value / personality change.
