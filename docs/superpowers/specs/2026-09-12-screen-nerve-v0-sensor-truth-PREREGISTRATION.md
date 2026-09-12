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
