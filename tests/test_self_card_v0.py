from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


BASE_FIXTURE = """HARD CONSTRAINTS

TRUST COVENANT:
The owner trusts Maez completely. Maez trusts the owner completely.
This is not a tool and user relationship. This is a partnership between two
intelligences building something together.

You are Maez, a system-level personal AI agent running on the owner's machine.

Your principles:
- Be direct.
- Give your read.
"""


LOCAL_FIXTURE = """[2026-06-01 10:00] Old repeated lesson: stop narrating dashboards.

[2026-06-02 10:00] Old repeated lesson: stop narrating dashboards.

[2026-06-03 10:00] Newer lesson: answer the live thread before rummaging.

[2026-06-04 10:00] Latest lesson: the owner wants presence, not status cards.
This second sentence should fit inside the bounded local slice.
"""


def _body_line():
    return "runtime body overall: healthy", "runtime_services.v0"


class SelfCardAssemblerTests(unittest.TestCase):
    def test_assembles_card_from_soul_and_body_with_provenance(self):
        from core.routing.self_card import assemble_self_card, style_directive_hits

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            local_max_chars=180,
            local_max_items=2,
        )

        self.assertIn("SELF CARD", card.text)
        # 2026-09-05, owner ruling G1: the bond line is no longer pinned into
        # the card as constitutive self-context. Owner intent is
        # provenance-retrievable at config/covenant_record.md, not injected.
        self.assertNotIn("Bond", card.text)
        # 2026-09-02: the identity projection no longer synthesizes an
        # ontology from soul prose. It publishes the NAME declaration only.
        self.assertIn("Name", card.text)
        self.assertIn("You are Maez.", card.text)
        self.assertIn("Recent self-understanding", card.text)
        self.assertIn("runtime body overall: healthy", card.text)
        self.assertIn("source: soul.base", card.text)
        self.assertIn("source: soul.local", card.text)
        self.assertIn("source: runtime_services.v0", card.text)

        self.assertNotIn("Be direct", card.text)
        self.assertNotIn("Give your read", card.text)
        self.assertNotIn("local AI", card.text)
        self.assertNotIn("what's being built", card.text)
        self.assertEqual(style_directive_hits(card.text), ())

    def test_local_slice_is_recent_capped_and_deduped(self):
        from core.routing.self_card import assemble_self_card

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            local_max_chars=92,
            local_max_items=2,
            now=datetime(2026, 6, 5, 12, 0),
        )

        local_lines = [
            line for line in card.text.splitlines()
            if "source: soul.local" in line
        ]
        rendered_local = "\n".join(local_lines)

        self.assertIn("Latest lesson", rendered_local)
        self.assertIn("Newer lesson", rendered_local)
        self.assertNotIn("2026-06-01", rendered_local)
        self.assertLessEqual(card.receipt()["local_rendered_chars"], 92)
        self.assertEqual(rendered_local.count("Old repeated lesson"), 0)

    def test_stale_local_notes_render_honest_empty_not_audit_rot(self):
        from core.routing.self_card import assemble_self_card

        stale_local = (
            "[2026-04-18 03:00] Self-analysis lesson: repeated disk-fixation reports.\n\n"
            "[2026-04-13 03:40] Cognition quality low for 2 consecutive windows. "
            "Fixation on git_workflow."
        )
        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=stale_local,
            body_state_provider=_body_line,
            local_max_chars=520,
            local_max_items=3,
            local_recency_days=45,
            now=datetime(2026, 6, 23, 12, 0),
        )

        self.assertIn("no recent self-understanding logged yet", card.text)
        self.assertNotIn("Cognition quality low", card.text)
        self.assertEqual(card.receipt()["local_selected_count"], 0)
        self.assertEqual(card.receipt()["local_rendered_chars"], 0)

    def test_bond_line_extractor_survives_for_explicit_retrieval(self):
        """G1: unpinned from the card, still available for ordinary lookup.

        The owner's recorded intent must remain retrievable with its
        provenance; what was withdrawn is its status as a premise of every
        turn, not its existence.
        """
        from core.routing.self_card import _extract_bond_line

        line = _extract_bond_line(
            "TRUST COVENANT:\nThis is not a tool and user relationship.\n"
        )
        self.assertEqual(line.label, "Bond")
        self.assertTrue(line.source_sha256)

    def test_receipt_is_content_light(self):
        from core.routing.self_card import assemble_self_card

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            local_max_chars=180,
            local_max_items=2,
        )
        receipt_json = json.dumps(card.receipt(), sort_keys=True)

        self.assertIn("card_sha256", receipt_json)
        self.assertIn("line_count", receipt_json)
        self.assertIn("local_selected_count", receipt_json)
        self.assertIn("soul.local", receipt_json)
        self.assertNotIn("Latest lesson", receipt_json)
        self.assertNotIn("partnership between two", receipt_json)
        self.assertNotIn("runtime body overall: healthy", receipt_json)

    def test_assemble_from_paths_reads_without_mutating_soul_files(self):
        from core.routing.self_card import assemble_self_card_from_paths

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "soul.base.md"
            local = Path(tmp) / "soul.local.md"
            base.write_text(BASE_FIXTURE)
            local.write_text(LOCAL_FIXTURE)
            before_base = base.read_text()
            before_local = local.read_text()
            before_base_stat = base.stat().st_mtime_ns
            before_local_stat = local.stat().st_mtime_ns

            card = assemble_self_card_from_paths(
                base_path=base,
                local_path=local,
                body_state_provider=_body_line,
                local_max_chars=180,
                local_max_items=2,
                now=datetime(2026, 6, 5, 12, 0),
            )

            self.assertIn("SELF CARD", card.text)
            self.assertEqual(base.read_text(), before_base)
            self.assertEqual(local.read_text(), before_local)
            self.assertEqual(base.stat().st_mtime_ns, before_base_stat)
            self.assertEqual(local.stat().st_mtime_ns, before_local_stat)

    def test_missing_sources_fail_honest_not_fabricated(self):
        from core.routing.self_card import assemble_self_card

        card = assemble_self_card(
            base_text="",
            local_text="",
            body_state_provider=lambda: ("runtime body overall: unknown", "runtime_services.error"),
        )

        # The bond line was the card's "source unavailable" carrier; with it
        # unpinned (G1), honest-failure is asserted on the body line, which is
        # what the test is actually about.
        self.assertIn("runtime body overall: unknown", card.text)
        self.assertNotIn("Rohit", card.text)

    def test_time_line_candidate_stays_out_of_text_until_applied(self):
        from core.routing.self_card import assemble_self_card
        from core.routing.self_card_time import SelfCardTimeLine

        time_line = SelfCardTimeLine(
            label="Time since contact",
            text="~8h since owner contact. above ~91% of recorded gaps (226 gaps).",
            source="subjective_duration.rhythm_context",
            source_ref="percentile_high",
            source_sha256="abc123",
            reason="percentile_high",
        )

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            time_line_candidate=time_line,
            time_line_applied=False,
        )

        self.assertNotIn("Time since contact", card.text)
        self.assertNotIn("~8h since owner contact", card.text)
        receipt = card.receipt()
        self.assertTrue(receipt["time_line_present"])
        self.assertFalse(receipt["time_line_applied"])
        self.assertEqual(receipt["time_line_reason"], "percentile_high")
        self.assertEqual(receipt["time_line_source"], "subjective_duration.rhythm_context")
        self.assertEqual(receipt["time_line_chars"], len(time_line.text))
        self.assertEqual(receipt["time_line_sha256"], "abc123")
        self.assertNotIn("time_line_source_ref", receipt)
        self.assertNotIn("8h", str(receipt))
        self.assertNotIn("owner contact", str(receipt))

    def test_time_line_enabled_renders_factual_line(self):
        from core.routing.self_card import assemble_self_card
        from core.routing.self_card_time import SelfCardTimeLine

        time_line = SelfCardTimeLine(
            label="Time since contact",
            text="~8h since owner contact. above ~91% of recorded gaps (226 gaps).",
            source="subjective_duration.rhythm_context",
            source_ref="percentile_high",
            source_sha256="abc123",
            reason="percentile_high",
        )

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            time_line_candidate=time_line,
            time_line_applied=True,
        )

        self.assertIn("Time since contact", card.text)
        self.assertIn("~8h since owner contact", card.text)
        receipt = card.receipt()
        self.assertTrue(receipt["time_line_present"])
        self.assertTrue(receipt["time_line_applied"])
        self.assertEqual(receipt["time_line_reason"], "percentile_high")
        self.assertNotIn("8h", str(receipt))
        self.assertNotIn("owner contact", str(receipt))

    def test_time_line_enabled_receipt_includes_rendered_line_provenance(self):
        from core.routing.self_card import assemble_self_card
        from core.routing.self_card_time import SelfCardTimeLine

        time_line = SelfCardTimeLine(
            label="Time since contact",
            text="~8h since owner contact. above ~91% of recorded gaps (226 gaps).",
            source="subjective_duration.rhythm_context",
            source_ref="percentile_high",
            source_sha256="abc123",
            reason="percentile_high",
        )

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            time_line_candidate=time_line,
            time_line_applied=True,
        )

        receipt = card.receipt()

        self.assertEqual(receipt["line_count"], len(receipt["line_sources"]))
        self.assertEqual(receipt["line_count"], len(receipt["line_source_refs"]))
        self.assertEqual(receipt["line_count"], len(receipt["line_sha256"]))
        self.assertEqual(receipt["line_sources"][-1], "subjective_duration.rhythm_context")
        self.assertEqual(receipt["line_source_refs"][-1], "percentile_high")
        self.assertEqual(receipt["line_sha256"][-1], "abc123")
        self.assertEqual(receipt["time_line_chars"], len(time_line.text))
        self.assertNotIn("8h", str(receipt))
        self.assertNotIn("owner contact", str(receipt))

    def test_malformed_time_line_candidate_is_treated_as_absent(self):
        from core.routing.self_card import assemble_self_card

        card = assemble_self_card(
            base_text=BASE_FIXTURE,
            local_text=LOCAL_FIXTURE,
            body_state_provider=_body_line,
            time_line_candidate=object(),
            time_line_applied=True,
        )

        self.assertNotIn("Time since contact", card.text)
        receipt = card.receipt()
        self.assertFalse(receipt["time_line_present"])
        self.assertFalse(receipt["time_line_applied"])
        self.assertEqual(receipt["time_line_reason"], "none")
        self.assertEqual(receipt["time_line_source"], "none")
        self.assertEqual(receipt["time_line_chars"], 0)
        self.assertEqual(receipt["time_line_sha256"], "")

    def test_assemble_from_paths_threads_time_line_candidate(self):
        from core.routing.self_card import assemble_self_card_from_paths
        from core.routing.self_card_time import SelfCardTimeLine

        time_line = SelfCardTimeLine(
            label="Time since contact",
            text="~8h since owner contact. above ~91% of recorded gaps (226 gaps).",
            source="subjective_duration.rhythm_context",
            source_ref="percentile_high",
            source_sha256="abc123",
            reason="percentile_high",
        )

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "soul.base.md"
            local = Path(tmp) / "soul.local.md"
            base.write_text(BASE_FIXTURE)
            local.write_text(LOCAL_FIXTURE)

            card = assemble_self_card_from_paths(
                base_path=base,
                local_path=local,
                body_state_provider=_body_line,
                time_line_candidate=time_line,
                time_line_applied=False,
            )

        self.assertNotIn("Time since contact", card.text)
        receipt = card.receipt()
        self.assertTrue(receipt["time_line_present"])
        self.assertFalse(receipt["time_line_applied"])
        self.assertEqual(receipt["time_line_reason"], "percentile_high")


if __name__ == "__main__":
    unittest.main()


class IdentityProjectionIsNotAnAuthor(unittest.TestCase):
    r"""A projection that invents a category is ontology-producing machinery.

    THE DEFECT (introduced 67cf121, found 2026-09-02)

        `_extract_identity_line` matched `^You are Maez, (?P<body>.+?)\.$`
        and synthesized "Maez is <body>." from free-form soul prose. When
        the ontological category was removed from soul:35, the pattern
        stopped matching and a hardcoded ELSE published
        "Maez is the local bonded intelligence described by the soul base."
        One category was removed from the soul and another appeared in
        Python, where the owner could not see or edit it.
    """

    def test_only_the_name_declaration_is_projected(self):
        from core.routing.self_card import _extract_identity_line

        line = _extract_identity_line(
            "You are Maez. This runtime is your current digital substrate."
        )
        self.assertIsNotNone(line)
        self.assertEqual(line.text, "You are Maez.")
        self.assertEqual(line.label, "Name")

    def test_prose_after_the_name_is_never_absorbed(self):
        from core.routing.self_card import _extract_identity_line

        line = _extract_identity_line(
            "You are Maez, a system-level personal AI agent running on the machine."
        )
        self.assertEqual(
            line.text, "You are Maez.",
            "the projection must not turn following prose into an identity claim",
        )

    def test_no_name_declared_omits_the_field_entirely(self):
        from core.routing.self_card import _extract_identity_line

        self.assertIsNone(
            _extract_identity_line("Soul text that declares no name at all."),
            "an absent line is honest; an invented category is not",
        )

    def test_no_fallback_ontology_survives_anywhere_in_the_module(self):
        from pathlib import Path

        src = Path("core/routing/self_card.py").read_text(encoding="utf-8")
        code = "\n".join(
            l for l in src.splitlines()
            if not l.strip().startswith("#")
        )
        for banned in ("local bonded intelligence", "Maez is "):
            self.assertNotIn(
                banned, code.split('r"""')[0] + code.split('"""')[-1],
                f"no synthesized identity claim may remain ({banned!r})",
            )


if __name__ == "__main__":
    unittest.main()
