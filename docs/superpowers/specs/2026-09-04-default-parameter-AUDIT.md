# Default-parameter audit — every protocol-semantic argument, decided once

Four defects this session shared one shape: **a parameter the real API offers, never
passed, defaulting to something silently wrong** — `max_batch_size` (16, OOM),
`sampler` (non-greedy), `encode_special_tokens` (broke token parity), `stop_conditions`
(generated past the turn). Discovering them one at a time is not a method.

> **A protocol-semantic default is an experimental variable unless explicitly accepted.**

## The audit

| API | parameter | disposition |
|---|---|---|
| `Tokenizer.encode` | `add_bos` | **explicit** `False` — measured against production |
| | `encode_special_tokens` | **explicit** `True` — measured; required by 1.4.6 |
| | `add_eos=False` | accepted — a prompt carries no EOS |
| | `embeddings=None` | accepted — no multimodal input in this protocol |
| `Cache` | `max_num_tokens` | **explicit** per cell |
| | `layer_type` | **explicit** per lane (default is fp16) |
| | `max_batch_size` | **explicit** `1` (default 16 — measured OOM) |
| | `max_history` | **explicit**, from the drafter's own caps |
| `Model.load` | `use_per_device` | **explicit** (`None` = autosplit, stated not omitted) |
| | `max_batch_size` | **explicit** `1` |
| `Job` | `input_ids`, `max_new_tokens`, `seed`, `sampler`, `stop_conditions` | **explicit — exactly the five the reference passes** |
| | `min_new_tokens`, `max_skips`, `decode_special_tokens`, `token_healing`, `banned_strings`, `stop_on_loop`, `filters`, … | accepted **because the reference accepts them**; asserted by an AST test that our kwarg set equals the reference's |
| `Generator` | `model`, `cache`, `tokenizer`, `draft_model`, `draft_cache` | **explicit — exactly what the reference passes** |
| | `num_draft_tokens` | **deliberately not passed.** The reference derives it from the drafter's `default_draft_size`, and its own comment warns it *must match* the `max_history` sizing that reads the same caps. Passing it separately would let the two drift. Asserted equal in test. |
| | `max_batch_size=256`, `max_chunk_size`, `dynamic_draft_tokens=False`, … | accepted as reference behaviour |

## Enforcement

Three AST tests now hold the line: the `Job` kwarg set must equal the reference's five, the
`Generator` must receive exactly the reference's arguments and **not** `num_draft_tokens`,
and `max_history` must come from the drafter's caps. A future contributor cannot quietly add
or drop one.

## Stop conditions

`FROZEN_STOP_TOKEN_IDS = (248046, 248044)` — `<|im_end|>`, `<|endoftext|>` — taken from the
**artifact's own** `generation_config.json` (`eos_token_id: [248046, 248044]`), corroborated
by the production server's `/props` (`eos_token: <|im_end|>`) and `tokenizer_config.json`,
and asserted against the artifact rather than inferred from token names. A model directory
declaring no usable `eos_token_id` **refuses** rather than guessing.

Termination is now recorded structurally — `eos_reason`, `stop_token_id`, `hit_token_cap` —
so a run that ends at the cap is visible as such instead of being read out of the text.
