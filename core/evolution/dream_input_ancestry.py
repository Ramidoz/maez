# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What exactly did Maez experience when it formed this interpretation?

Dream #124 could only be answered by forensic reconstruction, because the
proposal recorded its conclusion and nothing about its inputs. By the time
anyone asked what Maez had actually been looking at, the answer had to be
inferred from timestamps and guesswork.

    We should not knowingly create #132, #133, #134 with the same
    epistemic detachment.

So every future proposal carries its input ancestry: which memories were
in the window, what each one was, the exact bytes the dream saw, and the
hash of what came out.

INSTRUMENTATION ONLY

This module records. It does not filter, rank, reorder, re-weight or
relabel anything. The dream sees exactly what it saw before — same
window, same 300-character truncation, same prompt, same model. Two known
issues are deliberately left alone here: web material is not filtered out
of the window, and the owner/Maez halves of an exchange are truncated
asymmetrically. Both are real; neither is fixed by a receipt.

WHAT IT WRITES

A dedicated append-only research log. Not the dream database, not memory,
not the soul. A proposal's ancestry is evidence about how it was formed;
it is not part of the proposal's content and must never become part of it.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, asdict, field
from pathlib import Path

logger = logging.getLogger(__name__)

FLAG = "MAEZ_DREAM_INPUT_ANCESTRY_ENABLED"
_LOG_NAME = "dream_input_ancestry.jsonl"


def enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FLAG)


def sha256_hex(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InputMember:
    """One memory that was inside the dream's window.

    Identity and classification, plus a hash of the FULL source content —
    so a later reader can tell whether the dream saw a whole memory or the
    truncated head of one, without this record duplicating the memory.
    """

    source_id: str
    source_type: str
    provenance_source: str
    trust_tier: str
    content_sha256: str
    content_chars: int
    rendered_chars: int


@dataclass(frozen=True)
class DreamInputAncestry:
    proposal_id: str
    generation_time: str
    # The CONFIGURED label. Kept because it records what the config
    # believed; it is not evidence of which model answered.
    brain_identity: str
    input_member_count: int
    members: tuple = ()
    # sha256 of the exact rendered input block the dream was given.
    rendered_input_sha256: str = ""
    rendered_input_chars: int = 0
    # sha256 of the proposal text that came out.
    output_proposal_sha256: str = ""
    output_proposal_chars: int = 0
    # Declared coverage: how many of the window's memories are described
    # above. Equal counts mean the ancestry is complete for this dream.
    window_requested: int = 0
    # 2026-09-03. What the responding server said it was. Empty means
    # unknown — never backfilled from brain_identity. Dreams #136-#143
    # recorded brain_identity=qwen36-27b while a continuously resident
    # Qwen3.8 server actually answered; those records stay as written
    # and this field is why later ones cannot repeat the error.
    model_served: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["members"] = [asdict(m) if not isinstance(m, dict) else m for m in self.members]
        return d


def build(
    *,
    proposal_id,
    generation_time: str,
    brain_identity: str,
    documents,
    ids,
    metadatas,
    rendered_input: str,
    output_proposal: str,
    window_requested: int = 0,
    rendered_chars_per_doc: int = 300,
    model_served: str = "",
) -> DreamInputAncestry:
    docs = list(documents or [])
    id_list = list(ids or [])
    meta_list = list(metadatas or [])
    members = []
    for i, doc in enumerate(docs):
        meta = meta_list[i] if i < len(meta_list) else {}
        meta = meta if isinstance(meta, dict) else {}
        text = str(doc or "")
        members.append(InputMember(
            source_id=str(id_list[i]) if i < len(id_list) else "",
            source_type=str(meta.get("type") or ""),
            provenance_source=str(meta.get("provenance_source") or ""),
            trust_tier=str(meta.get("trust_tier") or ""),
            content_sha256=sha256_hex(text),
            content_chars=len(text),
            rendered_chars=min(len(text), rendered_chars_per_doc),
        ))
    return DreamInputAncestry(
        proposal_id=str(proposal_id),
        generation_time=str(generation_time or ""),
        brain_identity=str(brain_identity or ""),
        input_member_count=len(members),
        members=tuple(members),
        rendered_input_sha256=sha256_hex(rendered_input),
        rendered_input_chars=len(rendered_input or ""),
        output_proposal_sha256=sha256_hex(output_proposal),
        output_proposal_chars=len(output_proposal or ""),
        window_requested=int(window_requested or 0),
        model_served=str(model_served or ""),
    )


def _log_path() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir()) / _LOG_NAME


def record(ancestry: DreamInputAncestry) -> bool:
    """Append one ancestry record. Gated off by default. Never raises."""
    if not enabled():
        return False
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(ancestry.to_dict(), sort_keys=True) + "\n")
        logger.info(
            "dream_input_ancestry proposal_id=%s members=%d requested=%d "
            "rendered_input_sha256=%s rendered_chars=%d output_sha256=%s "
            "brain_configured=%s model_served=%s",
            ancestry.proposal_id, ancestry.input_member_count,
            ancestry.window_requested, ancestry.rendered_input_sha256[:16],
            ancestry.rendered_input_chars, ancestry.output_proposal_sha256[:16],
            ancestry.brain_identity, ancestry.model_served or "unknown",
        )
        return True
    except Exception:  # pragma: no cover - must never break a dream cycle
        logger.debug("dream input ancestry skipped", exc_info=True)
        return False
