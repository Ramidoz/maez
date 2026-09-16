# Claim corrections and open research notes

Date: 2026-09-16

Recorded separately. Nothing in the historical evidence is rewritten by this note.

## A_REPLAY_DIVERGENCE_OVERCLAIM

Expected agreement was described incorrectly in conversation. For matching weights, initial
conditions, consumed token IDs, positions, decode segmentation and numerical settings,
uninterrupted continuation, correctly restored continuation and faithful full-history
recomputation should all agree under the frozen criteria. Checkpointing avoids recomputation; it
does not create information. Disagreement is a defect or an unresolved numerical issue until
explained, never evidence of a more genuine identity. Wrong-history sensitivity tests history
dependence, not newly acquired skill.

The frozen code already encodes this: a pass requires numerical agreement within
atol 1e-4, rtol 1e-5, total variation 1e-5, and exact greedy token equality.

## FRAMING_FIXTURE_LENGTH_VS_CONSUMED_PREFIX

A long fixture label does not establish long-history conditioning when only its short prefix is
decoded. The six framing executions contain three distinct consumed-prefix cases, at cuts 31, 32
and 33. The 512- and 2048-token variants share the consumed prefix and the decode plan, so they
are paired repetitions, not six independent framing regimes, and they carry no 2048-token
state-retention evidence. The observed byte equality is reported narrowly on that basis.

## CHECKPOINT_PERSISTENCE_VS_INFORMATION_RETENTION

Preserving bytes through process death does not establish retention during subsequent state
updates. Native restoration, continuation after restoration, and the full calibration remain
unproven.

## LATENT_PORTABILITY_VS_READER_COMPATIBILITY

Numerical memory may depend on the receiving model's learned coordinates. Matching tensor
dimensions or saving a vector is not evidence that a model can interpret it, and model-specific
compiled memory is not automatically portable to a new model or architecture.

## BODY_RUNTIME_VS_SENSOR_COVERAGE

One uninterrupted service interval can contain explicitly recorded sensor gaps. The body ran as a
single process throughout the framing episode, and that interval contains the adjudicated
25.460 ms unit-sense gap whose coverage remains UNKNOWN. Uninterrupted process lifetime must
never be restated as uninterrupted sensing.

## Research sources retained for design reasoning only

These are comparison and design references. They are not executable dependencies, not admission
bindings, and not a reason to edit any pinned qualification document.

- Kozyrev and Maiboroda, *Why Gated DeltaNet Survives 4-Bit Quantization*, 2026-09-03, arxiv.org/abs/2609.04098
- Tandon et al., *End-to-End Test-Time Training for Long Context*, 2025-12-29, arxiv.org/abs/2512.23675
- Google Research, *Introducing Nested Learning*, 2025-11-07
- Li, Zhou and Xu, *Latent Context Compilation*, 2026, arxiv.org/abs/2602.21221
- Wang et al., *M+: Extending MemoryLLM with Scalable Long-Term Memory*, ICML 2025, arxiv.org/abs/2502.00592
- Zhang et al., *Continual Learning Mechanisms Compose for Long-Horizon Memorization*, 2026-09-07, arxiv.org/abs/2609.06986
- Ye et al., *CHIME*, 2026-09-02, arxiv.org/abs/2609.02074
- Zheng et al., *Dream-RSI: Recursive Self-Improvement through Evolving Worlds*
- Wang et al., *Temporal Straightening for Latent Planning*, 2026-03-12, arxiv.org/abs/2603.12231

## Future research lane, proposal only

A consequence-grounded writer paired with a compatible reader: predict before acting, retain the
pre-action representation and execution root, join a later eligible sensed result, update declared
persistent memory, then test whether that memory helps on withheld situations after a
temporary-context reset. Controls: no-update, matched-alternative-history, and simple statistical
and retrieval baselines, with honest state and compute accounting. This is a proposal, not a
demonstrated Maez organ and not a novelty claim.

For a future reader bridge, keep four things distinct: native checkpoint restoration, compiled
latent context, a trained memory adapter, and ordinary text retrieval.

E1, E2, E3 and Experiment B stay in their own lane. B's CPU positive control remains instrument
qualification, not neural learning, and its frozen generator, controls, thresholds and
development and test split are unchanged by this review.
