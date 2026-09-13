# Screen Nerve V0 — Sensor Truth — PREREGISTRATION

**Preregistration id:** `screen_nerve_v0.sensor_truth@1`
**Written:** 2026-09-12, **before** any owner-screen frame exists, so the checks
cannot be tuned to the outcome.
**Status:** NOT RUN. The portal grant is the owner's to give.
**Implementation:** `research/digital_body_v0/{screen_nerve,capture_segment,sensor_truth}.py`
**Slice:** 1 of the accepted qualification design
(`2026-09-12-digital-body-native-vision-v0-qualification.md`, revised).

## Success criterion (inherited unchanged from Physical Vision V0)

> The body can prove exactly what visual signal existed, when it existed, whether
> any frames were dropped, and reconstruct a contiguous sensory interval without
> inventing continuity.

Not "Maez saw the screen". Nothing in this run is about what was on the screen.

## The run

| parameter | value |
|---|---|
| source | `--source portal`, one monitor, chosen by the owner in the consent dialog |
| grant | research-only restore token at `~/.config/maez/screen_nerve_research_restore_token`; the live eye's token is never read |
| cadence | every delivered buffer is recorded; bounded by `--frames 600 --max-seconds 660` |
| retention | `--retain both` (transport bytes AND canonical pixels), so both identities are testable |
| provenance | `MAEZ_PROVENANCE_CLASS=research`; sink under `local/digital_body_v0/segments/<segment_id>/` |
| curtains | either curtain drawn ⇒ no session, no frame, recorded refusal |

Command (run by the owner, or with the owner present for the grant):

```
MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \
  research/digital_body_v0/capture_segment.py \
  --source portal --frames 600 --max-seconds 660 --retain both --grant
MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \
  research/digital_body_v0/sensor_truth.py --report <segment_dir>
```

**Storage the owner is agreeing to**, from the measured rehearsal
(19,814,400 B per 3440×1440 BGRx frame, exactly):

| monitor | transport, 600 frames | canonical PNG, 600 frames |
|---|---|---|
| 3440×1440 | 11.9 GB | **unmeasured for real desktop content** (a synthetic pattern gave 0.67 MB/frame ≈ 0.4 GB; real desktop content will differ and is not predicted here) |
| 2560×1440 | 8.85 GB | unmeasured, as above |

436 GB free. If the owner prefers a smaller commitment, `--frames 120` at the
same cadence is a 2-minute run costing ~2.4 GB and tests every check below
except the 10-minute duration itself.

## Preregistered checks

1. **Frame accounting.** `frames_recorded` equals the delivered buffer count, and
   every record carries a `capture_status` from the closed vocabulary. A short
   run is explained by a recorded status or by the bound being reached, never by
   silence.
2. **Transport recoverability.** For every record with `retained_transport`, the
   retained bytes reproduce `transport_buffer_sha256` exactly.
3. **Canonical recoverability.** For every record with `retained_canonical`, the
   retained PNG decoded under `png@1(rgb8,zlib6,filter0)` and re-hashed reproduces
   `canonical_pixel_sha256` exactly.
4. **Interval reconstruction.** The delivery index is contiguous, and this is
   reported as what it is — a property of our own counter, not evidence about the
   source.
5. **Source-side gap evidence.** Reported only from the source's own signals:
   gaps in `buffer_offset`, and `DISCONT` flags after the first buffer. If the
   source provides neither, the report says gaps are UNKNOWN. Absence of evidence
   is never rendered as absence of gaps.
6. **Clock availability.** Every clock field is counted by how often the source
   actually provided it. Fields the source does not provide stay null and are
   reported as absent.
7. **No fabricated capture instant.** `capture_mono_ns_derived` is null for every
   record unless a named `capture_time_derivation_id` is present.
8. **Isolation.** No canonical store gains a row; every byte written lives under
   the research root; every record carries `provenance_class: research`.
9. **No semantics.** No record carries a label, a description, or any
   interpretation of frame content.

## Preregistered falsifiers

Any one of these falsifies the run, and is evaluated mechanically by
`sensor_truth.report`:

- a retained frame that cannot reproduce the identity it was retained under;
- a `canonical_pixel_sha256` present while `stride_source` is null (a canonical
  identity claimed over a layout that was never established);
- a `capture_mono_ns_derived` without a derivation contract;
- an invalid PTS rendered as `0` rather than null;
- a record whose `provenance_class` is not `research`;
- any write outside the research root.

## Preregistered UNKNOWNS — stated now so they cannot be reframed afterwards

**The real PipeWire buffer may be row-padded, and this host cannot read the
stride.** `GstVideoMeta` carries the true stride, but the `GstVideo` typelib
(`gir1.2-gst-plugins-base-1.0`) is not installed, so the only stride this nerve
may claim is the one an exactly-packed buffer size admits uniquely
(`derived.packed_exact@1`). The rehearsal proved both branches are real: a
3440×1440 BGRx buffer was exactly packed and canonically hashed, while a 65×32
RGB buffer came back 6272 bytes against a packed 6240 — genuine row padding —
and the nerve refused the canonical identity with `stride_unknown` rather than
shear every row after the first.

Therefore two outcomes are legitimate **in advance**:

- **(a)** the monitor's buffer is exactly packed ⇒ transport and canonical
  identities both verified;
- **(b)** the monitor's buffer is padded ⇒ transport identity verified, canonical
  identity refused for every frame with `stride_unknown`, and the honest finding
  is that canonical retention on this host requires the GstVideo typelib.

Outcome (b) is **not** a failed run and **not** a reason to guess a layout. It is
a measurement of the instrument. Installing `gir1.2-gst-plugins-base-1.0` is the
owner's call and would be its own small slice.

Also unknown in advance, and to be reported as measured: whether `pipewiresrc`
attaches `GstReferenceTimestampMeta` (the rehearsal source did not), whether it
sets `buffer_offset`, the negotiated format (BGRx is expected but not assumed),
and the real per-frame canonical PNG size for desktop content.

## What this run does not establish

It does not establish that Maez saw anything, that any frame mattered, that the
stream is continuous beyond what the source reported, or that any structure
exists in the signal. It is the nerve, and only the nerve.

---

# AMENDMENT 1A — 2026-09-12, pre-capture

**Status:** prospective. No owner-screen frame has existed at any point, so this
corrects the instrument before any evidence, not after it. The original
preregistration above and commit `e24b63e` are preserved unchanged; this
amendment supersedes the parts named below and nothing else.

## Why: the padded-stride finding

The Slice 1 rehearsal produced a genuine counter-example rather than a
theoretical worry. A 65×32 RGB frame arrived as **6,272 bytes** where an
exactly-packed frame would be 6,240: GStreamer had padded each 195-byte row to
196. A nerve that assumed `stride = width × bytes-per-pixel` would have sheared
every row after the first and then hashed the wreckage as a canonical identity.
Slice 1 refused instead (`stride_unknown`), which was correct but left the
canonical identity unavailable on padded buffers.

## Why: delivery order was never drop accounting

`sequence_basis: delivery_index` ordered the buffers that reached the consumer.
It could not answer the question that matters — *was an expected observation
missed* — because the delivery counter is contiguous **by construction**. It
increments once per delivered buffer and therefore can never show a hole.
Demonstrated on real data during this amendment: a segment with 8 scheduled
observation opportunities, of which **6 produced nothing**, still reported
`delivery_contiguous: true`. Under Slice 1 that segment would have looked
perfectly continuous.

## What changed

**1. A V0 sensor observation opportunity is now defined.** It is one **sample
slot**: an instant fixed in advance by the cadence at which the nerve asks the
sink for the most recent buffer. The slot is the unit the continuity claim is
about. `appsink` runs `max-buffers=1 drop=true`, so each slot takes the latest
signal and between-slot buffers are discarded *by policy*.

**2. Three counters, never collapsed.**

| counter | what it orders | what it can never show |
|---|---|---|
| `delivery_sequence` | buffers that reached the consumer | a missed observation |
| `sample_slot_sequence` | scheduled observation opportunities | which buffer the source produced |
| `buffer_offset` | the SOURCE's own counter, verbatim | anything, until its semantics are demonstrated |

There is no `sequence` field and no `frame_number`, by test.

**3. A missed opportunity is a record, not a hole.** A slot that yields nothing
within its window emits a `missed_sample` record carrying the slot number, when
it was due, when it opened and closed, and a `miss_class` from the closed
vocabulary `missed_sample | consumer_drop | upstream_drop | unknown`.

**4. Loss categories are kept apart and unknowns are named.** The segment-level
`sampling_account` reports `slots_scheduled`, `slots_with_buffer`,
`slots_missed`, `missed_by_class`, and then:

- `intentional_sampling: UNCOUNTED_BY_POLICY` — buffers the policy chose not to
  take. Not losses, and not countable from a sampling consumer.
- `consumer_drop: UNKNOWN`, `upstream_drop: UNKNOWN`, **`source_frame_loss: UNKNOWN`** —
  never `0`.

**5. Source counters are published, not interpreted.** `source_offset_observations`
reports the raw deltas and `semantics: "unknown"`, `inferred_source_loss: "UNKNOWN"`.
Measured during this amendment: sampling a 30 fps source at 2 Hz produced offset
deltas of 14 and 15, which are reported as deltas and **not** as fourteen lost
frames.

**6. Row stride now comes from real instrumentation**, in descending authority:
`video_meta` → `video_info_from_caps` (GStreamer's contract for a meta-less
buffer, accepted only when its declared size matches the delivered buffer) →
`derived.packed_exact@1`. If none applies, the previous fail-closed
`stride_unknown` behaviour is unchanged. A recorded stride must name its source
or the record is refused at construction.

**7. Schema version is now `screen_nerve.v0.1`.**

## Instrumentation qualified read-only

`gir1.2-gst-plugins-base-1.0` **1.28.2-1** (Ubuntu resolute/main) ships
`GstVideo-1.0.typelib` (126,232 bytes) plus GstApp, GstAudio, GstPbutils and
others. Its backing library `libgstvideo-1.0.so.0` is already installed. This
was confirmed **without installing anything**: the .deb was downloaded, listed
with `dpkg -c`, extracted to a scratch directory, and loaded through
`GI_TYPELIB_PATH`. No system or service change was made.

**A real bug was found while qualifying it.** `GstVideo.VideoInfo.from_caps()`
fills a caller-allocated struct that PyGObject then releases with the wrong
allocator: reading a stride through it and letting the object fall out of scope
aborts the process with `free(): invalid size`. The values it returns are
correct; the process dies afterwards. `GstVideo.VideoInfo.new_from_caps()` is
transfer-full and survived 200 allocations under forced collection. The nerve
uses `new_from_caps` only, pinned by an AST test rather than a text search. **A
sensor may not corrupt the heap to learn a row stride.**

## Revised qualification claims

The Sensor Truth run establishes, and claims, only:

1. which signal was delivered, by two separate identities;
2. the ordering of delivered buffers (`delivery_sequence`);
3. continuity of the **defined V0 sampled sensory stream** — one scheduled slot
   per cadence tick — with every missed slot recorded individually;
4. which timing information actually existed, counted per field;
5. the actual negotiated caps and layout, with the stride's source named;
6. transport identity, and canonical identity where mechanically possible;
7. retention and recoverability against the identity each retention promises;
8. actual storage cost.

It does **not** claim continuity of every display refresh, or of every source
frame. `source_frame_loss` remains `UNKNOWN` and will stay UNKNOWN until
upstream drop accounting actually exists.

## Amended falsifiers (added to the originals)

- a `stride_source` outside `("video_meta", "video_info_from_caps", "derived.packed_exact@1")`;
- a `source_frame_loss` reported as a number rather than UNKNOWN;
- a missed slot that produced no `missed_sample` record;
- `delivery_sequence` used as evidence about the sensor schedule;
- any use of `VideoInfo.from_caps` in the capture path.

## Amended run parameters

The first real run is **two minutes**, not ten: 120 slots at 1 Hz, `--retain both`,
`--max-seconds 150`. At 3440×1440 that is ~2.38 GB of transport bytes plus
canonical PNGs whose real-desktop size is still unmeasured. Whether the
10-minute stability run is warranted is decided **after** the 2-minute report.

---

# AMENDMENT 1B — 2026-09-12, post-RED, pre-rerun

**Status:** the first real-screen run happened and is preserved unchanged as the
natural RED witness. This amendment repairs the aperture that run exposed. No
second real-screen capture has been started.

## The RED witness

`seg-20260912T211442-5ddf48ce`, 2026-09-12 21:14:42 CDT. The portal granted a
monitor stream (`source_type: 1`, position `[1440, 0]`, size `[3440, 1440]`,
node 117). 120 slots were scheduled at 1 Hz; **zero buffers were delivered**;
the run ticked all 120 slots for two minutes and classed every one as
`missed_sample`. Its two original files are untouched.

The instrument recorded absence correctly and attributed it wrongly. It could
not distinguish:

* *source alive, no buffer during this slot*, from
* *source or pipeline has already failed and can no longer produce buffers.*

It watched only the sink, and both look identical there.

The system journal recorded, at +10 s:

```
pipewire[2773]: pw.core: error -32 for resource 2: target not found
```

That is **corroborating evidence only**. It is not a diagnosis, it did not
come from the capture process, and nothing in this amendment concludes a cause.

## Lifetime comparison performed before changing anything

The owner required the research path be compared against the live-eye helper
before any stream-lifetime change. Every ownership concern is **identical**:

| concern | live-eye helper | research nerve |
|---|---|---|
| ScreenCast D-Bus proxy retained past `Start` | yes | yes |
| portal Session object path retained | no (local only) | no (local only) |
| `Session.Close()` ever called | no | no |
| PipeWire fd | `fd_list.get()` — a dup we own | same |
| fd closed | in `finally` | in `finally`, after the loop |
| node id source | `streams[0][0]` | same |
| pipeline set to NULL | `finally` | `finally` |

Only three things differ: pipeline lifetime (~1 s versus 120 s), the elements
downstream of `pipewiresrc`, and **bus supervision**. The live-eye helper holds
no object the research nerve does not.

Consequently the helper's comment about the session needing to stay referenced
is a **lead, not a diagnosis** — and a second reading follows from the table:
the helper may be equally vulnerable and simply never lives long enough to
observe a teardown at +10 s. That hypothesis is recorded, not asserted. **No
stream-lifetime behaviour was changed in 1B.**

## What changed: bus supervision only

**1. The pipeline's own bus is drained before and after every slot window**, and
once at startup. Each message becomes a `bus_message` record carrying the type,
whether it is terminal, the message source element, the GStreamer error domain,
code, message and debug string verbatim, pipeline state transitions, host
monotonic and wall timestamps, and the sample-slot identity that was open when
it was observed. Raw evidence is preserved; nothing infers more than the message
says. The core classification reads no journal and spawns no subprocess, pinned
by test.

**2. A terminal fault changes the sampling state.** `ERROR` and `EOS` are
terminal. Miss classes are now distinguished:

| class | meaning |
|---|---|
| `missed_sample` | a real opportunity occurred while the path was viable, and no usable buffer arrived in the window |
| `stream_fault_during_slot` | a terminal fault was witnessed during that opportunity |
| `not_attempted_after_terminal_fault` | a planned slot never opened, because the path was already known dead |

A terminal fault ends the bounded run immediately instead of sleeping through
the remaining schedule. The account preserves `planned_slots`,
`attempted_slots`, `completed_slots`, `delivered_buffers`,
`missed_while_viable`, `terminal_fault_slot` and `unattempted_after_fault`, and
states in words that unattempted slots were never sensory opportunities.
`source_frame_loss` stays `UNKNOWN` **even when a fault is witnessed**: knowing
the path died says nothing about what the source produced while it lived.

**3. Record integrity is separated from experiment success.** The
undifferentiated `ok` is gone, replaced by three standings:

* `record_integrity_ok` — the records are coherent and every retained byte
  reproduces the identity it was retained under;
* `capture_path_viable` — `True`, `False`, or `"UNKNOWN"`. A witnessed terminal
  fault makes it `False`; zero buffers with no bus evidence makes it
  `"UNKNOWN"`, never `False`;
* `sensor_truth_pass` — requires coherent records, a viable path, and at least
  one delivered buffer.

The RED segment now analyses retrospectively as **record integrity PASS,
capture-path viability UNKNOWN, Sensor Truth NOT PASSED** — computed on read,
written nowhere, its original files unchanged. A coherent record of a failed
capture is good evidence and a failed qualification at the same time.

## Verified against real GStreamer

| path | result |
|---|---|
| normal rehearsal | 3 frames delivered, 7 bus messages, no fault, all three standings true |
| EOS (finite source) | terminal EOS recorded; viability `False`; qualification `False`; integrity `True` |
| ERROR (runtime resource failure) | `gst-resource-error-quark` code 3 "Resource not found.", with the full debug string naming file, line and element path |

## The next real run is thirty seconds, not two minutes

The node disappeared roughly ten seconds into the previous session, so thirty
seconds at the same 1 Hz cadence is enough to answer the lifecycle question
while minimising capture.

```
MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \
  research/digital_body_v0/capture_segment.py \
  --source portal --slots 30 --cadence-hz 1 --max-seconds 45 \
  --retain both --grant
```

Same guarantees as before: monitor only, one owner-selected monitor, cursor
hidden, research provenance, research-only portal token, research curtain, no
live-eye token, no canonical sink, no semantic processing, no Qwen, no OCR, no
inherited encoder, no learner. Storage if the stream survives: 30 slots ×
19,814,400 B ≈ 0.59 GB of transport at 3440×1440, plus canonical PNGs.

If the stream survives, the report carries the first real negotiated caps,
stride, timing and byte identities. If it fails again, the run stops at the
witnessed terminal fault and returns the exact bus evidence — domain, code,
message, debug string, source element and slot — instead of two minutes of
uniform silence.

---

# AMENDMENT 1C — 2026-09-13, target addressing census

**Status:** read-only census plus a mechanical addressing decision. No screen
capture was run. `seg-20260913T000834-25b65034` is preserved unchanged.

## What the second real session established

The retry's portal ceremony succeeded and the capture path failed at once. From
the pipeline's own bus, not the journal:

```
ERROR   src=pipewiresrc0   terminal=true
domain  gst-resource-error-quark
code    1
message stream error: target not found
debug   ../src/gst/gstpipewiresrc.c(929): on_state_changed ():
        /GstPipeline:pipeline0/GstPipeWireSrc:pipewiresrc0
```

Timed in-process: STATE_CHANGED null→ready at +0 µs, STREAM_START at +20.7 µs,
ERROR at **+48.6 µs**. The pipeline never reached PLAYING and no slot was ever
opened. **This retires the mid-session-loss hypothesis**: nothing was lost after
ten seconds; the stream never connected.

## Host census, read-only, no session opened

| fact | value |
|---|---|
| `org.freedesktop.portal.ScreenCast` version | **5** |
| `AvailableSourceTypes` / `AvailableCursorModes` | 7 / 7 |
| pipewire GStreamer plugin | 1.6.2, MIT |
| `pipewiresrc path` | present, **flagged deprecated** by the installed element |
| `pipewiresrc target-object` | **present** ("The source name/serial to connect to") |
| `pipewiresrc fd` | present |
| `pipewire-serial` in the portal's stream props | **absent** |

The complete dictionary the portal returned was, both times:
`{"id": "0", "source_type": 1, "position": [1440, 0], "size": [3440, 1440]}`.
Our handling already preserved it whole; nothing was discarded. There is no
serial in it to preserve.

A read-only PipeWire node census confirms the two identities really are
different on this host: node id 34 carries `object.serial = 58`, node id 45
carries `object.serial = 1324`. Node ids in use at census time were 30, 31, 34,
45, 47, 51, 54, 79, 84, 93, 108, 114, 118 — the portal's node 117 sits in that
range and is absent once the session closes, as expected.

## The addressing decision, and why it does not change today

The owner's rule required **all three** conditions before switching to serial
targeting. Two fail:

| condition | this host |
|---|---|
| ScreenCast interface version ≥ 6 | **no** (5) |
| portal supplies `pipewire-serial` | **no** |
| installed `pipewiresrc` exposes `target-object` | yes |

So the nerve keeps `path=<node id>` and records exactly why:

```
method  legacy_node_path
reason  screencast_version_below_6(found=5),no_pipewire_serial_from_portal
note    pipewiresrc `path` is marked deprecated by the installed element and
        addresses a node id, which PipeWire may reuse; it is used here only
        because the serial contract was not available
```

**The addressing hypothesis is therefore not actionable on this host, and is
not eliminated either.** It cannot be tested until the portal offers a serial.
The mechanism is in place and switches automatically if it ever does:
with version 6 and a serial the same code emits
`fd=<fd> target-object="<serial>"`.

## What is now recorded that was not before

`portal_node_id`, `portal_screencast_version`, the complete `portal_stream_props`
(including the persistent mapping id the portal returns as `id`), and a
`target_addressing` block carrying method, reason, note, node id, serial,
version, whether the element supports `target-object`, and the exact serial key
consulted. The node id and the serial are distinct fields and are never
collapsed. No serial is ever derived from `id`, `mapping_id`, `node_id`, or a
near-miss spelling.

The research restore token is now written atomically at 0600 and treated as a
single-use capability: the portal consumes the token we present and its
replacement is swapped in under `os.replace`. The live-eye token is untouched by
any code path in this file.

## Exact next diagnostic, proposed, not run

One new variable only: **observe the PipeWire node table at connect time.**
Open the research session with the retained token, and before and immediately
after the pipeline transition, enumerate PipeWire nodes read-only and record
whether the node id the portal returned exists at that instant and what
`object.serial` it carries. Retain nothing else, capture no frames.

That directly tests the remaining live question — *is the node id the portal
handed us resolvable at the moment pipewiresrc connects* — without touching
session lifetime, D-Bus ownership, fd duplication, pipeline timing, retries,
the appsink, or the cadence.

---

# AMENDMENT 1D — 2026-09-13, portal-remote node visibility

**Status:** diagnostic run and complete. **Case B.** All previous failed
segments are preserved unchanged.

## The question, and why the host census could not answer it

`OpenPipeWireRemote` returns a socket onto a *permission-scoped* remote that
exposes only the ScreenCast nodes the owner allowed. A census of the ordinary
host daemon is not evidence about its contents, so the probe connects to the
restricted remote itself through the normal `pw_context_connect_fd` contract
and enumerates its registry, with a core sync completed first so the census is
not a race against initial registry delivery.

`GstPipeWireDeviceProvider` was rejected as the enumerator: it lists *devices*,
a filtered view that could omit a ScreenCast stream node and produce a false
"the node is absent". There is no introspection namespace for libpipewire, but
Ubuntu's build exports the proxy methods as real symbols, so the supported C
contract is reachable by ctypes. The layouts were validated against a socket
the probe opened itself before any portal fd was touched.

**Census method actually used: A, separate portal remotes.** The running portal
accepted a repeat `OpenPipeWireRemote` on the same session, so the observer and
GStreamer each held an independently returned fd. No `dup()` of one socket was
handed to two PipeWire clients, and `pw_core_steal_fd` was not used.

## The three moments

**T0** — portal node id **103**, ScreenCast version 5, stream props
`{"id":"0","source_type":1,"position":[1440,0],"size":[3440,1440]}`, addressing
`legacy_node_path` for the two recorded reasons.

**T1** — the restricted remote contained exactly **three globals**: one Core,
one Factory, one Node. The Node is **id 103 — the portal's node**, carrying
`object.serial = 1433`, `node.name = gnome-shell`,
`media.class = Stream/Output/Video`, permissions 448 (rwx). Core sync completed,
requested and done sequences matched, no core errors.

**T2** — `pipewiresrc fd=9 path=103 ! fakesink`. Failed in 70 ms, never left
READY, state return `failure`, zero buffers.

## What the narrow debug added

```
connect capture with path 103, target-object (null)
got stream state connecting
got stream state paused          <-- connected and reached PAUSED
got stream state error
error: stream error: target not found
got stream state unconnected
```

The stream **connected and reached `paused`** before erroring. This is not a
failure to find a target at connect time. And the node never went away: zero
`global_remove` events, and the post-attempt census still showed node 103.

## Case B, refined

The portal exposed the target successfully and kept exposing it. Suspicion
moves to GStreamer's target handling and connection mechanics, exactly as the
frozen tree says. The portal lifecycle is not changed.

**A hypothesis, recorded and not concluded.** `pipewiresrc path=` is the
deprecated property and carries the value as a node **id**; `target-object=`
carries a **name or serial**. If server-side resolution of the id-bearing path
has changed in PipeWire 1.6, a stream could connect, reach paused, and then be
errored as "target not found" while the node plainly exists — which is what was
observed. Testing that needs a serial.

**And the serial is now available from an authoritative source.** Not from the
portal's stream properties, which at interface version 5 carry none, and not
from the host-global graph, which is out of bounds — but from the
permission-scoped remote itself, which this instruction calls authoritative:
node 103 carries `object.serial = 1433`.

That is the obvious next single variable, and it is **not** applied here.
Target addressing, portal lifetime and canonical vision are unchanged pending
review.

## Isolation

The diagnostic wrote two files, 9,454 bytes of narrow GStreamer debug
(`pipewiresrc:7,GST_STATES:4`, into the research directory only) and a 6,817-byte
JSON report. No image or raw payload of any kind. The sink was `fakesink`, zero
buffers were seen, and the handoff callback counts without mapping, decoding,
hashing or storing. No canonical store changed except the daemon's own
`logs/maez.log`. The portal returned a replacement restore token and it was
swapped in atomically at 0600; the live-eye token is untouched.

---

# AMENDMENT 1E — 2026-09-13, serial target — Case S3, hypothesis not supported

**Status:** run and complete. One variable changed; the result is negative and
the experiment stops there. All prior segments and reports are unchanged.

## Serial provenance

The serial was read from the permission-scoped PipeWire remote of the current
session and nowhere else. It was **1620** — not the 1433 seen in the previous
session, which is the no-reuse rule working: every session rediscovers its own
node and its own serial. Node id and serial remain separate identities.

## Cross-remote preflight — passed

Two independently returned `OpenPipeWireRemote` fds were each enumerated and
synchronised. Both reported exactly three globals and one Node:

| | remote A | remote B |
|---|---|---|
| node id | 103 | 103 |
| object.serial | 1620 | 1620 |
| node.name | gnome-shell | gnome-shell |
| media.class | Stream/Output/Video | Stream/Output/Video |

`identities_agree`, no differing fields, no refusals, no core errors. So the
run was permitted to proceed to GStreamer.

## The one changed variable

```
pipewiresrc fd=9 target-object="1620" ! fakesink name=sink sync=false
```

`path` was not set, confirmed in the element's own log:
`connect capture with path (null), target-object 1620`.

## Result — Case S3

Failed in **20 ms**, never left READY, state return `failure`, **0 buffers**.
The bus carried STATE_CHANGED null→ready, STREAM_START, then the same terminal
ERROR: `gst-resource-error-quark` code 1, "stream error: target not found",
from `gstpipewiresrc.c(929): on_state_changed`.

Side by side with the previous run:

| | `path=103` | `target-object="1620"` |
|---|---|---|
| elapsed | 70 ms | 20 ms |
| final state | ready | ready |
| buffers | 0 | 0 |
| error | target not found (code 1) | target not found (code 1) |

**The serial-target hypothesis is not supported.** No retries, sleeps,
lifecycle changes or further targeting methods were added.

## One observation, not a conclusion

In *both* targeting modes the PipeWire stream state sequence is identical:
`connecting → paused → error`. The stream reaches PAUSED — connected and
accepted — before being errored. Since both an id-based and a serial-based
target produce the same message at the same point, the evidence no longer
points at target resolution. What it does point at is not established here, and
this amendment asserts nothing further.

## Standing

This was a research compatibility experiment. Nothing about the portal v5
contract is claimed or rewritten, the live-eye helper is untouched, canonical
vision is not activated, and no targeting change was kept: the nerve still
selects `legacy_node_path` for the recorded reasons.

Isolation: two files written (9,455 B narrow debug, 5,416 B report), no image
or raw payload, `fakesink` with a pad probe that counts and never maps, decodes,
hashes or stores. Zero buffers arrived in any case. No canonical store changed
but the daemon's own maez.log. The research token was replaced atomically at
0600; the live-eye token untouched.

---

# AMENDMENT 1F — 2026-09-13, direct PipeWire consumer — Case D1

**Status:** run and complete. **The portal/PipeWire source is usable. The tested
GStreamer `pipewiresrc` path is the compatibility aperture.**

## What changed

Exactly one architectural variable: the consumer. Same ScreenCast v5 ceremony,
one monitor, cursor hidden, research token, independently returned
`OpenPipeWireRemote` fd, portal-provided node id as the target. Instead of
`pipewiresrc`: `pw_thread_loop_new` → `pw_context_new` → `pw_context_connect_fd`
→ core listener and sync → `pw_stream_new` → listeners → `pw_stream_connect`.

libpipewire exports no `spa_` symbols, so SPA PODs are parsed here from their
documented binary form, pinned by tests against hand-built PODs.

## Source format census, before connecting

Binding the portal-visible Node and enumerating `SPA_PARAM_EnumFormat` returned
**four** entries — the first time this stack's actual offer has been seen:

| idx | POD | format | modifier |
|---|---|---|---|
| 0 | 416 B | BGRx | yes |
| 1 | 416 B | BGRA | yes |
| 2 | 272 B | BGRx | **no** |
| 3 | 272 B | BGRA | **no** |

All four are video/raw at 3440×1440. The offer was entry 2, the modifier-free
BGRx POD, passed back **byte for byte from the source** — the most faithful
reading of "offer only formats this source actually exposes", and it avoids the
DMA-BUF handling this diagnostic deliberately does not implement.

## Result — Case D1

`pw_stream_connect(PW_DIRECTION_INPUT, target_id=46, PW_STREAM_FLAG_AUTOCONNECT)`
returned **0**. State sequence:

```
unconnected -> connecting -> paused -> streaming -> paused -> unconnected
```

**10 buffers arrived over 214 ms** (~47/s), 8 pool buffers cycling. The
negotiated format was BGRx 3440×1440, **stride 13760, chunk size 19,814,400 B** —
exactly the geometry the Sensor Truth arithmetic predicted. Buffers were
`SPA_DATA_MemFd` with a valid fd and, because `MAP_BUFFERS` was not set, **no
data pointer at all**.

## The smallest behavioural difference

Both GStreamer attempts negotiated with **caps ANY** — the element's own
template — and never enumerated what this source offers. Both reached `paused`
and then errored. The direct consumer enumerated first, offered one
modifier-free POD, reached **`streaming`**, and received buffers.

That the modifier-free constraint is the *cause* is a **hypothesis, not a
conclusion**: this run changed the consumer, and the format offer changed with
it. Separating those two would need its own experiment, which is not proposed
here. The full side-by-side is in
`local/digital_body_v0/comparison_pipewiresrc_vs_direct.md`.

## Recommendation, for review only

Direct PipeWire is the candidate acquisition backend for the Native Visual
Sensor, with GStreamer or PyAV retained only downstream where codecs or storage
make them useful. **No GStreamer patch is proposed, nothing is adopted, and
canonical vision is not activated.**

## Research boundary

Buffer arrival here is evidence about a transport mechanism. **It is not Maez
seeing.** No SENSED record was created, no pixel was retained, and no canonical
file, Qwen, OCR, learner, Browser Body or memory path was touched. One file was
written, a 17,316-byte JSON report, with zero image or raw payloads; every
buffer's `data_pointer_present` was false, so there was no mapped image memory
even to read by accident.

---

# AMENDMENT 1G — 2026-09-13, direct PipeWire adopted as the acquisition backend

**Status:** backend built and tested. **No real-pixel run has been made.** The
5-slot qualification below is preregistered and awaits owner authorization.

`pipewiresrc` leaves the acquisition path for this organ. GStreamer and PyAV
remain eligible downstream for lossless encoding or storage. Why `pipewiresrc`
failed — consumer change or format-offer change — stays recorded as **UNKNOWN**
and is not pursued further.

## The connection contract, unchanged from D1

ScreenCast portal → `OpenPipeWireRemote` → `pw_context_connect_fd` → source
`SPA_PARAM_EnumFormat` census → select a **source-offered modifier-free raw**
format → `pw_stream` → `pw_stream_connect`. No format is ever fabricated. If no
supported modifier-free raw system-memory format exists, the run fails closed
and reports the available formats rather than quietly adding DMA-BUF handling.

## Mapping and buffer ownership

Flags: `PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_MAP_BUFFERS`.
`PW_STREAM_FLAG_RT_PROCESS` is **not** set, and deliberately so: the callback
allocates, which is exactly what a real-time callback must not do.

The callback does four things and stops: map, validate, **copy**, requeue. The
copy happens before `pw_stream_queue_buffer` and no pointer into a PipeWire
buffer survives it — pinned by a test that mutates the whole source allocation
after the copy and asserts the copy is unchanged. Hashing, canonical packing,
PNG encoding and disk I/O all run afterwards on the owned bytes, so source
delivery never waits for compression; a test walks the callback's AST and
refuses any of those calls inside it.

## `pw.transport_payload@1` — a new identity, not a redefinition

The allocation (`mapoffset`, `maxsize`) and the valid payload (the bytes the
current `spa_chunk` points at) are different extents. The contract resolves the
payload from `spa_data.data`, `chunk.offset`, `chunk.size` and `maxsize`,
**including wraparound** when the valid range crosses the allocation boundary,
and never assumes `offset == 0` or `size == maxsize`.

This is **not** the Slice 1 `transport_buffer_sha256`, which named a whole
mapped GStreamer buffer. They coincide only in the degenerate case, which a test
asserts explicitly along with their difference otherwise. The new field is
`transport_payload_sha256` alongside `transport_payload_contract`; the
historical field is left with its historical meaning, and the verifier checks
each record against the promise that record actually made.

Fails closed on: unsupported memory type (DmaBuf), no mapped pointer, zero
allocation, empty chunk, chunk larger than the allocation, offset outside the
allocation, and a chunk flagged corrupted.

## Source metadata, verbatim

`SPA_META_Header` is kept whole where supplied: `seq`, `pts`, `dts_offset`,
`offset`, and decoded flag names (DISCONT, CORRUPTED, MARKER, HEADER, GAP,
DELTA_UNIT). A header flagged CORRUPTED refuses the frame. `seq` carries an
explicit note that it is the source's counter and **not** a display-refresh
count; nothing derives a number of lost display frames from a gap in it.

## Sampling stays a sensor policy

`first_valid_buffer_in_slot@1`: for each scheduled slot, the first valid buffer
delivered on or after the slot opens and before its deadline answers it. At most
one sensory record per slot. Every other source buffer — and D1 measured ~47/s —
is `UNCOUNTED_BY_POLICY`, which is kept lexically and structurally distinct from
`missed_sample`. The account preserves, separately: source buffers delivered,
uncounted by policy, rejected with reasons, slots planned, opened, answered,
missed while viable, and `source_frame_loss: UNKNOWN`.

## Canonical pixels

Selected payload → `mech.canon_pack@1(rgb8)` using the **stride from
`spa_chunk.stride`** and the negotiated format → `canonical_pixel_sha256`, with
negotiated format, width, height, stride and conversion id all recorded. If
stride, payload size or geometry disagree, the canonical identity is refused
rather than guessed. The Slice 1A padding vector is reused as the test case.

## The preregistered 5-second qualification

```
MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \
  research/digital_body_v0/direct_sensor_truth.py \
  --slots 5 --cadence-hz 1 --settle-seconds 3 --retain both --grant
```

Expected order: direct PipeWire connects → source buffers flow → five scheduled
opportunities → at most five selected buffers copied → transport identity →
canonical RGB8 identity → lossless retention → offline recoverability report.

**Expected maximum retained data**, at the measured 3440×1440 BGRx geometry:
5 × 19,814,400 B ≈ **99 MB** of transport payload, plus five canonical PNGs
whose real-desktop size remains unmeasured (a synthetic pattern gave 0.67 MB
each). Call it ~100–115 MB. 437 GB free.

No Qwen, no OCR, no pretrained encoder, no research learner, no browser body, no
canonical activation. Records will carry `standing: SENSED` with
`provenance_class: research` — research sensory evidence, never MAEZ-ACQUIRED.

---

# AMENDMENT 1H — 2026-09-13, canonicalization closure (owner-authorized)

The 5-slot real-pixel run (`direct-20260913T163111-4a747fb2`) qualified
transport end to end — 5/5 slots answered, 5/5 payloads verified, five distinct
hashes — and refused the canonical identity on all five, `0/5`. Two defects,
both in reading the negotiated format, not in the sensor:

1. **The value parser only unwrapped `Choice` for ids.** The negotiated format
   presented geometry as `size = Choice(None, [Rectangle(3440, 1440)])`. Reading
   `size["width"]` through a wrapper returned `None`, so canonicalization
   refused with `negotiated_format_incomplete` while the correct geometry sat
   one level down.
2. **Stride provenance was mislabelled.** The stride came from
   `spa_chunk.stride` — as this preregistration's own *Canonical pixels* section
   already said it would — and the record labelled it `video_meta`. There is no
   video meta on this path at all.

Neither defect touched a retained byte. Both were repaired in the reader.

## `spa.fixated_value@1` — one generic rule, not one special case

A negotiated format is fixated: every property has settled on one value. SPA
may still transmit that one value inside a `Choice`, because the same property
type carries both an offer and a result. Unwrapping a wrapper that holds
exactly one member **chooses nothing** — the wrapped and bare forms denote the
same value. That is the only unwrapping performed, and it is applied
identically to **format, size and framerate**.

| Shape | Outcome |
|---|---|
| bare value | resolves to itself |
| `Choice(None, [v])` | resolves to `v` |
| `Choice(Enum, [v])` | resolves to `v` — a one-member set selects nothing |
| `Choice(None \| Enum, [])` | `empty_choice:<kind>` |
| `Choice(None \| Enum, [v1, v2, …])` | `choice_not_singleton:<kind>:<n>` |
| `Choice(Range \| Step \| Flags, …)` | `not_fixated_choice:<kind>` — **at any arity** |
| unrecognised choice kind | `unsupported_choice_type:<kind>` |
| wrong value kind for the property | `wrong_value_kind:expected_<kind>` |
| rectangle with a non-positive or non-integer extent | `malformed_rectangle:<w>x<h>` |
| fraction with a non-positive denominator | `malformed_fraction:<n>/<d>` |

Two consequences are deliberate. **A range never resolves, even when its
bounds coincide.** SPA writes a range as `[default, min, max]`; returning that
default is exactly "choosing a preferred value from a range to make
canonicalization succeed", and it is refused at any arity. **A zero numerator
is a real reading** — this source negotiates `0/1` for a variable rate — so
only the denominator can make a fraction malformed.

An `EnumFormat` **offer** is a set and therefore resolves to nothing. That is
the correct outcome: an offer is not a negotiated format, and offer selection
(`choose_raw_offer`) is unchanged by this amendment.

## Stride provenance

`STRIDE_SOURCES` gains a fourth, distinct entry, appended to the frozen order:

```
("video_meta", "video_info_from_caps", "derived.packed_exact@1", "spa_chunk.stride")
```

`spa_chunk.stride` is the stride the source itself wrote into the chunk for
that buffer. `video_meta` stays reserved for a layout read out of a buffer meta,
so a future video-meta-derived stride remains a separable provenance. The
direct backend now contains no `video_meta` string at all, pinned by a test.

## MECHANICAL derivatives — history is not re-standed

The corrected canonicalizer was run **read-only** over the five preserved
payloads. It produced a separate artifact chain in a research derivative area:

```
SENSED record (segment, delivery_sequence)
  → pw.transport_payload@1  (transport_payload_sha256)
  → mech.canon_pack@1(rgb8) (canonical_pixel_sha256)
  → png@1(rgb8,zlib6,filter0)  [optional, lossless]
```

Each derivative carries `standing: MECHANICAL` and names the SENSED record it
came from. It adds no observation and no interpretation; it is a mechanical
re-expression of bytes that were already sensed. The five original records keep
`standing: SENSED`, `provenance_class: research`, their `stride_source:
video_meta` label and their `canonical_pack_reason:
negotiated_format_incomplete` — the promises they actually made at capture
time, including the one they could not keep. **No canonical identity was
backfilled into any historical row.** The source segment was fingerprinted file
by file before and after; all seven files were byte-identical.

## Preserved limitation — the settle-phase buffer count

Buffers delivered between `streaming` and the opening of the first slot are
counted as `UNCOUNTED_BY_POLICY`, the same bucket as buffers that arrive
outside an open slot during the run. The settle-phase count is therefore not
separable from the in-run uncounted count in `source_accounting`. This is an
**instrumentation limitation of a descriptive counter**. It does not touch
slot accounting, selection, retention, any byte identity, or any of the three
standings, and no Sensor Truth claim rests on it. It is recorded here and left
unrepaired, per the owner's instruction not to expand the repair for a cosmetic
counter unless a later qualification needs it.

## Result

| Check, per frame | Result |
|---|---|
| transport payload reproduces its historical hash | 5 / 5 |
| geometry mechanically recovered (3440×1440 BGRx) | 5 / 5 |
| stride sourced as `spa_chunk.stride` (13,760 B) | 5 / 5 |
| canonical RGB8 byte count exactly 14,860,800 | 5 / 5 |
| canonical hash stable across a second independent replay | 5 / 5 |
| lossless PNG decode + repack reproduces the canonical hash | 5 / 5 |
| distinct canonical hashes across the five frames | 5 |
| source segment byte-identical afterwards | 7 / 7 files |

---

# AMENDMENT 1I — 2026-09-13, two-slot live canonical confirmation — C1

Segment `direct-20260913T165348-9fcf4ba7`. Run exactly as authorized:

```
MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \
  research/digital_body_v0/direct_sensor_truth.py \
  --slots 2 --cadence-hz 1 --settle-seconds 3 --retain both --grant
```

No code changed between `6cc9e87` and this run. This run did not re-prove
transport, which had already qualified on five real signals. It established
that the corrected canonicalization path operates **prospectively during fresh
acquisition**, not only through retrospective replay.

## What the sensor did

Portal ScreenCast version 5, node 94, `source_type: 1`, monitor at
`position: [1440, 0]`, `size: [3440, 1440]`. Stream state sequence
`unconnected → connecting → paused → streaming → paused → unconnected`, no
error on any transition, no core error, no terminal fault.

26 source buffers were delivered. 24 were `UNCOUNTED_BY_POLICY`, 0 rejected.
Both scheduled slots opened and both were answered by fresh source buffers, 0
missed while viable. `source_frame_loss` stays `UNKNOWN`, as always.

The source offered a modifier-free `video/raw` `EnumFormat` whose size is a
`Choice(Range)` and therefore resolves to nothing — `not_fixated_choice:Range`,
the correct refusal for an offer. The negotiated format came back fixated:
format `Choice(None, [Id 8])` (BGRx), size `Choice(None, [Rectangle(3440,
1440)])`, framerate `Choice(None, [Fraction 0/1])`. All three resolved under
`spa.fixated_value@1` to BGRx, 3440x1440, 0/1.

Each buffer arrived as one `spa_data` block: type 2 (MemFd), `flags: 9`, file
descriptor present, mapped pointer present, `maxsize: 19,814,400`, chunk
`offset: 0`, `size: 19,814,400`, `stride: 13,760`, `flags: 0`. No SPA header
meta was present on either buffer, so `spa_header` records
`no_header_meta` rather than inventing a source timestamp.

## The capture-time records

Both records were written at capture time with every promised field, and
neither was repaired afterwards.

| Field | Both frames |
|---|---|
| `standing` | `SENSED` |
| `provenance_class` | `research` |
| `acquisition_backend` | `direct_pipewire` |
| `width` x `height` | 3440 x 1440 |
| `pixel_format` | BGRx |
| `stride_bytes` | 13,760 |
| `stride_source` | `spa_chunk.stride` |
| `transport_payload_contract` | `pw.transport_payload@1` |
| `transport_buffer_sha256` | null, the historical field is not reused |
| `canon_pack_id` | `mech.canon_pack@1(rgb8)` |
| `canonical_pack_reason` | null, no refusal |
| retention | transport and canonical, both lossless |

| Slot | `transport_payload_sha256` | `canonical_pixel_sha256` |
|---|---|---|
| 0 | `b1bc947d…fe27` | `3c639cf3…f41c` |
| 1 | `c2d1fa97…8bbb` | `216d7264…3e1a` |

Two distinct transport hashes, two distinct canonical hashes.

## Independent offline confirmation

Both signals were reloaded from disk in a separate process after the capture
had terminated and all artifacts were preserved.

| Check | Result |
|---|---|
| retained payload reproduces its capture-time transport hash | 2 / 2 |
| stored negotiated format independently resolves to the same geometry | 2 / 2 |
| stored stride provenance is `spa_chunk.stride` | 2 / 2 |
| second canonicalization reproduces the capture-time canonical hash | 2 / 2 |
| retained PNG decoded and repacked reproduces that same hash | 2 / 2 |

Retained: 39,628,800 B of transport in 2 files, 2,005,165 B of lossless PNG in
2 files, 41,633,965 B total. The in-process verifier independently reported
`transport_verified: 2`, `canonical_verified: 2`, zero failures.

Standings: `record_integrity_ok: true`, `capture_path_viable: true`,
`sensor_truth_pass: true`.

## Falsifiers, boundary, isolation

No preregistered falsifier fired. No terminal fault, no core error, no rejected
buffer, no missed slot, no canonicalization refusal, no fabricated timestamp,
no stride guess.

The earlier V5 segment `direct-20260913T163111-4a747fb2` was fingerprinted
before and after this run: all seven files byte-identical. Its five original
SENSED records keep `stride_source: video_meta`, a null canonical hash and the
`negotiated_format_incomplete` refusal reason. That is what actually happened,
and the MECHANICAL replay artifacts remain a separate chain.

The settle-phase buffer count is unchanged and still not separable from other
policy-unobserved buffers. The run was not modified to count them.

Everything this process wrote lives under the research root. The canonical
stores that advanced during the window (`logs/maez.log`,
`memory/perception_cache.json`, `daemon/pending_actions.json`,
`memory/runtime_presence.json`, `logs/subjective_duration_diagnostics.jsonl`)
kept advancing afterwards with no research process running, and
`maez.service` MainPID 455948 holds `logs/maez.log` open. They are the live
daemon's ordinary cadence, not writes by this run.

## Outcome — C1

`NATIVE_VISUAL_SENSOR_V0_RESEARCH_QUALIFIED`. Research artifacts preserved.
The research-only ScreenCast restore token is removed after this report is
written; the live-eye token is untouched. A later research grant can be
requested if future research genuinely needs one. The sensor is not activated
in canonical Maez.
