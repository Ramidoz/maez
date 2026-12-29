"""Decision 23 / ADR 0024. Learn whether a default workshop read completes.

A host receipt is evidence about the operation alone. The file's contents,
usefulness and continued availability are unknown. No tools or authority here.
"""

from __future__ import annotations

from dataclasses import replace
import json
import re

from core.actions.action_identity import execution_fingerprint
from core.actions.execution_identity import provenance_class
from core.learning import consequence_memory
from core.learning.technical_experience import project_execution
from core.plastic.belief_ledger import BeliefLedger, ReadChoice, digest
from core.self_dev import workshop_runtime as workshop


class ReadExperience:
    def __init__(self, ledger: BeliefLedger, *, provenance: str):
        if provenance not in ("ordinary_life", "test"):
            raise ValueError("unsupported read provenance")
        self.ledger = ledger
        self.provenance = provenance

    def active(self):
        return self.provenance == provenance_class()

    def topic(self, path):
        if type(path) is not str or len(path) > 512 or not path.isprintable():
            raise ValueError("invalid workshop name")
        parts = workshop._validate_rel_parts(path)
        return digest(
            json.dumps(
                ["workshop_read.v1", self.provenance, str(workshop.DEFAULT_WORKSHOP_DIR), parts]
            )
        )

    def nominate(self, paths):
        """A planner explicitly delegates one choice. Never infer substitutes."""
        if not self.active() or type(paths) is not list or not 2 <= len(paths) <= 4:
            raise ValueError("invalid workshop alternatives")
        topics = tuple(self.topic(p) for p in paths)
        if len(set(topics)) != len(paths):
            raise ValueError("repeated workshop alternative")
        return self.ledger.read_choice(topics)

    def with_interaction(self, choice, params, text):
        """Bind exact references only after choosing, outside the scoring rule."""
        from core.learning.ordinary_experience import source_id

        if choice is None:
            choice = self.ledger.read_choice((self.topic(params.get("path")),))
        mentioned = set()
        for _, _, name, _ in self._references(text, ()):
            try:
                mentioned.add(self.topic(name))
            except ValueError:
                continue
        ref = source_id("interaction", text)
        return replace(choice, mentions=tuple((t, ref) for t in choice.topics if t in mentioned))

    def prepare(self, root, params, choice: ReadChoice | None):
        # A continuation can be a different operation. Keep exact windows
        # outside this rule, even if they address the same file.
        if (
            not self.active()
            or not re.fullmatch("[0-9a-f]{32}", root)
            or type(params.get("offset", 0)) is not int
            or params.get("offset", 0) != 0
            or params.get("limit") is not None
        ):
            return None
        topic = self.topic(params.get("path"))
        if choice is None:
            choice = self.ledger.read_choice((topic,))
        if choice.topics[choice.selected] != topic:
            return None
        fingerprint = execution_fingerprint("workshop_read", params)
        return self.ledger._seal_read(root, fingerprint, choice, self.provenance)

    def observe(self, ticket, row, *, persisted, result) -> int | None:
        """Return the committed consequence-memory row ID, if the mirror succeeded."""
        if (
            not self.active()
            or persisted is not True
            or type(row.get("tier")) is not int
            or row["tier"] != 0
            or type(ticket) is not int
        ):
            return
        report = project_execution(row, provenance=self.provenance, actions=("workshop_read",))
        if (
            report["execution_completed"]
            and type(result) is workshop.WorkshopReadOutput
            and row.get("output_sha256") == digest(result)
            and row.get("output_chars") == len(result)
            and row.get("failure_phase") == ""
            and row.get("failure_reason") == ""
        ):
            outcome = "completed"
        elif (
            not report["execution_completed"]
            and isinstance(result, workshop.WorkshopMissing)
            and row.get("failure_phase") == "runtime"
            and row.get("output_sha256") is None
            and row.get("failure_reason")
            and str(result).startswith(row["failure_reason"])
        ):
            outcome = "missing"
        else:
            return
        event = self.ledger._settle_read(ticket, row, outcome)
        if event is not None:
            # This is a searchable mirror. No generic event or model-provided
            # metadata can flow back into the predictor.
            return consequence_memory._mirror_read(event)

    @staticmethod
    def _references(owner_text, transcript):
        for index in reversed(range(len(transcript))):
            if len(transcript[index]) != 5:
                continue
            action, params, _, _, state = transcript[index]
            if action == "workshop_read" and "path" in params and isinstance(state, dict):
                yield (
                    "tool_index",
                    index,
                    params["path"],
                    (state.get("execution_root_id"), state.get("execution_fingerprint")),
                )
        for index, token in enumerate(owner_text.split(maxsplit=128)[:128]):
            # Exact file-like references or quoted names. Leading dots are
            # significant. Common words cannot probe extensionless files.
            word = token.rstrip(".,!?")
            if len(word) > 2 and word[0] == word[-1] and word[0] in "`'\"":
                word = word[1:-1]
            elif "." not in word and "/" not in word:
                continue
            yield "owner_word_index", index, word, None

    def packet(self, owner_text, transcript):
        """No paths, arbitrary predicates, evidence IDs or file bytes in context."""
        if not self.active():
            return ""
        seen, entries = set(), []
        for location, index, name, receipt in self._references(owner_text, transcript):
            try:
                topic = self.topic(name)
            except ValueError:
                continue
            if topic in seen:
                continue
            seen.add(topic)
            evidence = self.ledger.evidence_for(topic, read_only=True, read_receipt=receipt)
            if not evidence["experienced_consequence"]:
                continue
            if location == "owner_word_index":
                # Point to the current words already in this frame. Earlier
                # mentions remain in the ledger and never count as votes.
                evidence["owner_testimony"] = [
                    {"source": "current_interaction", "standing": "attributed"}
                ]
            entries.append(
                {
                    location: index,
                    **{
                        kind: [
                            {
                                k: v
                                for k, v in item.items()
                                if k not in ("claim_id", "superseded_by")
                            }
                            for item in items[-2:]
                        ]
                        for kind, items in evidence.items()
                    },
                }
            )
            if len(entries) == 3:
                break
        return (
            json.dumps({"workshop_read_history": entries}, separators=(",", ":")) if entries else ""
        )
