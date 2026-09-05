# PREREGISTRATION — guest/public store origin channel

**Status:** preregistered 2026-09-05, NOT implemented. Written before the
evidence exists, so the checks cannot be tuned to the outcome.

## The structural gap

`UserProfileStore.add_conversation_memory(user_key, role, content)` has no
authorship parameter. Six callsites write through it:

| callsite | what produces the text | standing |
|---|---|---|
| `skills/telegram_public.py:564` | the guest's own message | user turn — not on the authorship axis |
| `skills/telegram_public.py:565` | model reply, then `audit_assistant_text` (fail-open) | **mixed**, unrepresentable |
| `skills/web_interface.py:7284` | the visitor's own message | user turn |
| `skills/web_interface.py:7285` | `identity_reply`, a deterministic short-circuit, then audited | **deterministic substrate**, unrepresentable |
| `skills/web_interface.py:7753` | the visitor's own message | user turn |
| `skills/web_interface.py:7754` | `reply` — the value is ALREADY typed as `_web_reply_origin` twelve lines above | **known and discarded** |

The last row is the sharpest: on the guest branch the origin has already
been computed correctly and is thrown away at the call boundary purely
because the signature cannot accept it.

Unlike `store_telegram`, this helper does not even write `unknown` — it
writes nothing. That is currently safe, because `stored_origin` answers
UNKNOWN for a missing key, but it is safe by accident rather than by
statement.

## Smallest prospective extension

**Writer.** One optional keyword-only parameter,
`delivered_text_origin: str | None = None`, persisted the way
`store_telegram` persists it: written always, defaulting to the UNKNOWN
constant rather than omitted. No positional signature change, so no
callsite is forced to change in the same commit.

**Callsites.** Typed individually from the real final generation
boundary, never from the function name or the text:

- `web_interface:7754` passes the `_web_reply_origin` it already holds;
- `web_interface:7285` passes the existing substrate origin, since
  `identity_reply` is deterministic;
- `telegram_public:565` derives its origin AFTER `audit_assistant_text`,
  via the `outcome` dict the helper already populates with `text_origin`,
  composed with what the generation branch recorded — the same shape used
  for owner-web and telegram-text;
- the three user turns pass nothing; a visitor's own words are not on the
  authorship axis, and stamping the reply's origin onto them would
  manufacture a second claim from one fact.

**Reader.** Guest/public rows reach cognition through semantic retrieval,
not through `history_to_messages`. The extension is therefore to carry the
row's metadata to whatever renders it and to route it through the existing
`stored_origin` / `render_history_reply` contract, rather than to add a
seventh rendering. Where a retrieval path today returns bare documents,
the change is to return the metadata alongside them — the same defect,
and the same fix, as the focused renderer that had the metadata in hand
and did not pass it.

## Pre-registered checks

1. A guest reply produced by the model and left unchanged by the audit
   stores `model_output`.
2. A guest reply the audit replaced outright stores the substrate guard
   origin, not `model_output`.
3. The deterministic identity short-circuit stores a substrate origin.
4. A path that types nothing stores `unknown` — never `model_output`.
5. Guest user turns carry no authorship field at all.
6. A historical public row, written before the channel exists, reads as
   authorship UNKNOWN through the production renderer, with its content
   preserved.
7. Row counts and the document corpus hash are unchanged by the
   implementing commit.

## Falsifiers

- Any guest write landing as `model_output` without a producing branch
  having said so.
- Origin present at the write and absent at the read.
- A historical public row acquiring an origin value (that would be
  backfill).
- Authorship inferred from a `Maez:` prefix, from role alone, or from
  text resemblance.

## Explicitly out of scope

- **No backfill.** Historical public rows stay exactly as written.
- **No park.** Public generation continues. Unknown provenance is not a
  reason to stop writing; it is a reason to write `unknown` honestly and
  not misattribute. Parking would trade a real capability for a labelling
  problem.
- No change to public content policy, the public prompt, or the audit.
- Training remains blocked separately — see
  `docs/standing_blockers/authorship_before_training_export.md`.
