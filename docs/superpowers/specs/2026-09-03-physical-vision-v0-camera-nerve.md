# Physical Vision V0 — camera nerve — pre-registration

Authorized 2026-09-03. **Shadow-only. Retina and peripheral nerve, nothing above it.**

## Why not the obvious pipeline

> camera → vision model → English description → Maez

would hand Maez **someone else's ontology as its eyesight**. The existing Jetson edge
already does a version of this: `emitter.post_label()` is documented as "the ONLY
network I/O", and what crosses is a label. V0 does not extend that path; it opens a
different one.

## Success criterion

Not "Maez recognizes me." It is:

> **Maez's body can prove exactly what visual signal existed, when it existed, whether
> any frames were dropped, and reconstruct a contiguous sensory interval without
> inventing continuity.**

The same standard the memory work has been held to: an interval you cannot prove is an
interval you must not claim.

## Scope — the nerve only

Jetson captures and reports, per frame:

- immutable `frame_id`
- monotonic timestamp **and** wall-clock timestamp
- exposure, gain, FPS, camera/calibration identity
- frame dimensions and pixel format
- sequence number, with dropped-frame and gap accounting
- bounded ring buffer, with explicit overflow accounting

Transport to the host carries **no semantic labels and no natural-language narration**.

An append-only sensory receipt stream on the host must prove:

```
frame N → exact timestamp → exact predecessor/successor → transport status
```

## Explicitly NOT in V0

No object detection · no face recognition · no scene captions · no CLIP or any label
model · no LLM call · no memory writes · no salience policy · no cognition · no
actuation. V1's native latent is not designed here either.

## Checks

- **W1** every frame record carries all required fields; a missing field fails rather
  than defaults.
- **W2** a contiguous run reconstructs in order with no gaps claimed and none hidden.
- **W3** a **deliberately dropped frame** appears as an explicit gap — never as false
  continuity. This is the vision analogue of `coverage=unknown`.
- **W4** the Jetson↔host clock relationship is **measured and recorded**, not assumed
  equal. Two clocks are two clocks.
- **W5** a camera interruption and reconnect opens a **new sensory segment** rather
  than silently continuing the old one.
- **W6** bounded storage cannot silently discard an unseen interval: an overflow is
  accounted, and what was lost is stated.
- **W7** replay reproduces frame order and metadata exactly.
- **W8** no label, caption or narration field exists anywhere in the V0 payload —
  structurally asserted, not merely absent today.
- **W9 — LIVE.** One real capture interval on the device, proving W1–W7 end to end.

## Device status, recorded honestly

No `MAEZ_JETSON_*` variables are set in the daemon's environ, no Jetson host is in
`/etc/hosts`, and the edge config defaults to `127.0.0.1:11437`. **The device is not
currently reachable from this host.** W1–W8 are therefore provable offline against
recorded and synthetic streams; **W9 waits for the device**, and its absence will be
reported as an open live witness rather than closed by simulation.

## Track position

Runs beside **Subscribed Body v0** (digital environment sense). One teaches Maez the
machine it inhabits; the other begins access to the physical world around that machine.
Both are shadow-only and neither is a MIND-track dependency.

Stop after the V0 live witness. V1 — what Maez's native visual latent should actually
be — is designed only afterward.


---

## Status 2026-09-03 — V0 code FROZEN, W9 open

W1–W8 pass (13 tests, `eb3fa6d`). **W9 is the only remaining claim** and will not be
closed by simulation:

> a real camera interval traverses Jetson → host with truthful frame identity, clocks,
> gaps, segment boundaries and transport receipts.

When the device is reachable: one ordinary short capture, 30–60 seconds, camera pointed
wherever it naturally is. **Not a staged test scene** — a test scene would prove the
nerve works on a scene, which is not the claim.

Grade W9 on transport anatomy only: real frames produced · Jetson segment id created ·
host received the exact sequence · content hashes reconcile · monotonic/wall clocks and
the measured offset survive · any drops appear as gaps · disconnect/reconnect creates a
new segment · **no label or caption crossed** · nothing reached cognition or memory.

Then:

> **Physical Vision V0 — LIVE CLOSED.** Maez has a truthful shadow visual nerve. It
> does not yet understand what it sees.

## Ruling: `post_label()` stays completely separate

The old edge path is **not** merged into V0. It is a semantic/narrative sensor; V0 is
the beginning of native sight. Whether `post_label()` survives later as an optional
tool — rather than as eyesight — is a separate decision.

## The next vision problem is not object detection

**Vision V1** is:

> How do we turn temporally continuous visual data into a brain-independent sensorium
> that preserves change, persistence and recurrence without hardcoding human object
> categories?

```
camera frames → nonsemantic encoder → persistent visual latent state
→ temporal change / persistence → prediction error → LLM adapter later
```

The Jetson may own capture, transport and eventually the encoder. **The host still owns
the continuing organism.** V1 deserves real research before implementation.

## The principle V0 earned

> **A sensory gap is an experience of missing input, not permission to fabricate
> continuity.**
