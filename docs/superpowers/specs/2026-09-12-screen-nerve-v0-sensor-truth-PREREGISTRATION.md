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
