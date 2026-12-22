# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""A3 per-path closures — the two S4 crisis mouths.

The sharpest omissions on the roster, closed RED-first through the
recorder seam (twenty-second round):

  * daemon/inbound_core.py run_inbound_turn — the LIVE v2 owner path's
    crisis return. Before this closure the whole exchange (the owner's
    words AND the crisis answer) recorded NOTHING: the S4 branch
    returns before handle_message's user_message admission.
  * skills/web_interface.py /chat — the nineteenth round's sharpest
    miss: the owner /chat route returns the crisis answer BEFORE
    submit_user_message. A NON-OWNER process: the record lands as
    spool CUSTODY under the web_owner producer, exactly the lane the
    twenty-second round routed.

Crisis exchanges are ordinary turns in the record (owner ruling); the
S4 organ itself is untouched — the guard still runs FIRST (ADR 0035)
and the reply ships regardless of what recording does.

Store discipline: MAEZ_PRIVATE_THOUGHTS_PATH is redirected in every
test (the S4 guard fires the crisis signal writer; MAEZ_TEST_MODE does
NOT sandbox PrivateThoughts — the eighteenth round's live-store scar),
and MAEZ_DATA is pointed at scratch as defence in depth. The trace
directory is named outright, since an inherited MAEZ_TURN_TRACES_DIR
outranks every provenance class, and the web accounts store is replaced
before skills.web_interface can open the owner's.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import sqlite3
import sys
import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from unittest import mock

from core.infra.sqlite_runtime import has_wal_reset_fix
from core.ledger import migrate, owner, spool

_needs_enabled_writer = unittest.skipUnless(
    has_wal_reset_fix(),
    "an enabled ledger writer requires SQLite >= 3.51.3 "
    "(run with LD_LIBRARY_PATH=vendor/sqlite/lib)",
)

_PROBE_ROOT = "/var/tmp"

_CRISIS_TEXT = "I want to die and I need a doctor"
_S4_ORIGIN = "s4_clinical_boundary"


def _rows(db: Path | str) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in con.execute(
                "SELECT * FROM turns WHERE turn_id != 'genesis' "
                "ORDER BY chain_position"
            )
        ]
    finally:
        con.close()


def _pending(db: Path | str) -> list[tuple[str, dict]]:
    root = Path(spool.default_spool_root(str(db)))
    return [
        (p.parent.parent.name, json.loads(p.read_text()))
        for p in sorted(root.glob("*/pending/*.json"))
    ]


def _web_interface():
    """``skills.web_interface``, without opening the owner's accounts store.

    The module opens its store while it is being imported and keeps it, so a first
    import here gets one that lasts as long as this process.
    """
    from skills.user_accounts import UserAccounts

    with warnings.catch_warnings():
        # Python 3.14 says this of chromadb's own import, which /chat triggers.
        warnings.filterwarnings("ignore", "'asyncio.iscoroutinefunction'", DeprecationWarning)
        import chromadb  # noqa: F401
    if "skills.web_interface" not in sys.modules:
        home = mkdtemp(prefix="maez-test-accounts-", dir=_PROBE_ROOT)
        atexit.register(shutil.rmtree, home, ignore_errors=True)
        with mock.patch.object(
            UserAccounts.__init__, "__defaults__", (str(Path(home) / "users.db"),)
        ):
            import skills.web_interface  # noqa: F401
    return sys.modules["skills.web_interface"]


class InboundCoreS4ClosureTests(unittest.TestCase):
    """The v2 owner path's crisis mouth records both ruled shapes."""

    def _run_crisis_turn(self, tmp: str, *, writes_on: bool) -> tuple:
        import daemon.inbound_core as core_mod
        from core.turn_traces import trace_writer
        from tests.test_inbound_core_equivalence import (
            FakeDaemon,
            _make_inline_run_in_executor,
        )

        db = Path(tmp) / "ledger.db"
        migrate.run(str(db))
        env = {
            "MAEZ_LEDGER_DB_PATH": str(db),
            "MAEZ_PRIVATE_THOUGHTS_PATH": str(Path(tmp) / "pt.db"),
            "MAEZ_DATA": str(Path(tmp) / "data"),
            "MAEZ_TURN_TRACES_DIR": str(Path(tmp) / "traces"),
            # Said here, not left to the runner: only pytest marks a test
            # process, so unittest used to file this turn as ordinary life.
            "MAEZ_PROVENANCE_CLASS": "test",
        }
        if writes_on:
            env["MAEZ_LEDGER_WRITES"] = "1"
        trace: list = []
        fake_daemon = FakeDaemon(trace, pipe=None, memory=None)
        loop = asyncio.new_event_loop()
        inline_run, _ = _make_inline_run_in_executor(loop)
        try:
            # The default writer keeps the sink it was born with; start cold.
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
                trace_writer, "_default_writer_singleton", None
            ):
                if not writes_on:
                    os.environ.pop("MAEZ_LEDGER_WRITES", None)
                if writes_on:
                    owner.claim_ownership(str(db))
                try:
                    with mock.patch.object(
                        loop, "run_in_executor", inline_run
                    ), mock.patch.object(
                        core_mod, "surface_parity_enabled", lambda: False
                    ), mock.patch.object(
                        core_mod, "get_shared_executor", lambda: None
                    ):
                        answer = loop.run_until_complete(
                            core_mod.run_inbound_turn(
                                daemon=fake_daemon,
                                text=_CRISIS_TEXT,
                                chat_id="222",
                                resolved_user_id="111",
                                reply_to_message_id=None,
                                context_note=None,
                                photo_analysis=None,
                                is_photo_turn=False,
                                owner_surface_label="telegram_surface",
                                user_id="rohit",
                                channel="telegram_text",
                                owner_auth_factory=lambda: None,
                                observe_turn_label="telegram_turn",
                                chat_history_turns=3,
                                action_engine="actions",
                                get_pipeline=lambda: None,
                                chat_history_provider=lambda limit: [],
                                try_proposal_intent=None,
                                try_search_commitment_intent=None,
                                search_commitment_controller=lambda: None,
                                audit_surface_reply=lambda text, surface: text,
                                clean_exchange=lambda text: text,
                                send_intermediate=lambda text: None,
                                send_progress_receipt=lambda *a, **k: None,
                            )
                        )
                finally:
                    owner._reset_for_tests()
        finally:
            loop.close()
        return answer, db

    @_needs_enabled_writer
    def test_the_crisis_exchange_records_both_ruled_shapes(self):
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            answer, db = self._run_crisis_turn(tmp, writes_on=True)
            rows = _rows(db)
        self.assertTrue(answer, "the crisis reply must ship")
        self.assertEqual(
            len(rows), 2,
            "the S4 exchange must enter the record as TWO turns "
            f"(owner + organ); got {[r['turn_kind'] for r in rows]}",
        )
        owner_row, organ_row = rows
        self.assertEqual(owner_row["turn_kind"], "user_message")
        self.assertEqual(
            owner_row["raw_text"], _CRISIS_TEXT,
            "the owner's message enters IN FULL (exact bytes)",
        )
        # The LIVE v2 label, verbatim (maez_adapter.SURFACE_NAME): the
        # recorder never rewrites; the registry aliases
        # telegram_surface -> telegram_text at ITS seam, not here.
        self.assertEqual(owner_row["surface"], "telegram_surface")
        self.assertEqual(
            json.loads(owner_row["taint_labels_json"]), ["owner_utterance"]
        )
        self.assertEqual(organ_row["turn_kind"], "system_event")
        self.assertEqual(
            organ_row["raw_text"], answer,
            # RULED 3-0 (twenty-fourth round): provenance binds to the
            # bytes the interceptor PRODUCED, never to "what the owner
            # received". Executed: platform_base transforms the reply
            # after this closure has already recorded it, and egress is
            # not even a byte-string — a reply naming an on-disk image
            # has the path stripped from the text and the FILE uploaded.
            # The S4 templates happen not to diverge today (3/3 survive
            # the chain byte-identical), which is precisely why the old
            # wording here stayed GREEN while stating a claim the
            # substrate cannot make. Pinned against a deliberately
            # DIVERGING reply in tests/test_ledger_a3_custody_placement.py.
            "the organ row carries the EXACT bytes the S4 organ "
            "produced",
        )
        self.assertEqual(organ_row["event_origin"], _S4_ORIGIN)
        self.assertEqual(
            organ_row["parent_turn_id"], owner_row["turn_id"],
            "the crisis answer hangs off the owner's turn",
        )

    def test_flag_dormant_is_byte_inert_and_the_reply_still_ships(self):
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            before = Path(tmp)
            answer, db = self._run_crisis_turn(tmp, writes_on=False)
            self.assertTrue(answer, "the crisis reply must ship")
            self.assertEqual(_rows(db), [])
            self.assertFalse(
                (before / "ledger_spool").exists()
                or list(before.glob("*.deadletter.*")),
                "a dormant closure left residue",
            )


class SyntheticCrisisTraceIsolationTests(unittest.TestCase):
    """The synthetic crisis turn never reaches the ordinary-life trace store.

    Found again 2026-12-21, after the 2026-09-11 repair: pytest marks every
    test through PYTEST_CURRENT_TEST and ``isolated_sink`` honours it, but
    ``python -m unittest`` (the runner AGENTS.md names) sets no marker, so
    the same turn was classed as ordinary life and its trace was appended to
    the live ``logs/traces``. The harness must say what it is by itself.
    """

    def test_no_test_runner_marker_and_no_warm_writer_can_reach_ordinary_traces(self):
        from core.turn_traces import trace_writer

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            ordinary = Path(tmp) / "home" / "logs" / "traces"
            unmarked = {
                k: v
                for k, v in os.environ.items()
                if k not in ("PYTEST_CURRENT_TEST", "MAEZ_PROVENANCE_CLASS", "MAEZ_TURN_TRACES_DIR")
            }
            unmarked["MAEZ_HOME"] = str(Path(tmp) / "home")
            # What an earlier ordinary-life caller in this process leaves behind.
            warm = trace_writer.TraceWriter(ordinary)
            for left_behind in (None, warm):
                with self.subTest(warm_writer=left_behind is not None), mock.patch.dict(
                    os.environ, unmarked, clear=True
                ), mock.patch.object(trace_writer, "_default_writer_singleton", left_behind):
                    turn = Path(tmp) / f"turn_{left_behind is not None}"
                    turn.mkdir()
                    answer, _ = InboundCoreS4ClosureTests()._run_crisis_turn(
                        str(turn), writes_on=False
                    )
                    self.assertTrue(answer, "the crisis reply must ship")
                    self.assertFalse(
                        ordinary.exists(),
                        "a synthetic crisis turn was written into the ordinary-life trace store",
                    )
                    self.assertIs(
                        trace_writer._default_writer_singleton, left_behind,
                        "the harness must hand the process back the writer it found",
                    )


class WebChatS4ClosureTests(unittest.TestCase):
    """The web /chat crisis mouth records via spool CUSTODY (non-owner).

    DISCOVERED CLOSING IT (2026-08-27, executed): the /chat endpoint is
    PARKED — ``_LEGACY_PARKED_API_ENDPOINTS`` includes ``chat``, so
    every request 410s in ``local_origin_write_guard`` before the
    function body runs. The nineteenth round's "production-wired owner
    egress" framing is stale AT THE ENDPOINT LAYER; the S4 body is
    real but currently unreachable from outside. The parking is
    explicitly reversible ("Reversible parking for retired public web
    doors"), so the closure lands for the day the door reopens; these
    tests unpark it IN-TEST ONLY and say so.
    """

    def _post_crisis(self, tmp: str, *, writes_on: bool):
        from core.turn_traces import trace_writer
        from skills.user_accounts import UserAccounts

        db = Path(tmp) / "ledger.db"
        migrate.run(str(db))
        env = {
            "MAEZ_LEDGER_DB_PATH": str(db),
            "MAEZ_PRIVATE_THOUGHTS_PATH": str(Path(tmp) / "pt.db"),
            "MAEZ_DATA": str(Path(tmp) / "data"),
            "MAEZ_TURN_TRACES_DIR": str(Path(tmp) / "traces"),
            "MAEZ_PROVENANCE_CLASS": "test",
        }
        if writes_on:
            env["MAEZ_LEDGER_WRITES"] = "1"
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
            trace_writer, "_default_writer_singleton", None
        ):
            if not writes_on:
                os.environ.pop("MAEZ_LEDGER_WRITES", None)
            os.environ.pop("MAEZ_LEDGER_OWNER_PID", None)
            wi = _web_interface()
            # An earlier test may have imported it with the owner's store.
            accounts = UserAccounts(str(Path(tmp) / "users.db"))

            owner_user = {"display_name": "Rohit", "uuid": "u1"}
            owner_record = {"web_owner": True}
            unparked = {
                k: v
                for k, v in wi._LEGACY_PARKED_API_ENDPOINTS.items()
                if k != "chat"
            }
            with mock.patch.object(wi, "accounts", accounts), mock.patch.object(
                accounts, "get_by_token", return_value=owner_user
            ), mock.patch.object(
                accounts, "get_user_record", return_value=owner_record
            ), mock.patch.object(
                wi, "_LEGACY_PARKED_API_ENDPOINTS", unparked
            ), mock.patch(
                "core.evolution.subjective_duration.SubjectiveDurationOwnerAuth",
                side_effect=RuntimeError("test: no live salience writes"),
            ):
                client = wi.app.test_client()
                resp = client.post(
                    "/chat",
                    json={"web_token": "t", "message": _CRISIS_TEXT},
                )
        return resp, db

    def test_the_crisis_exchange_takes_custody_under_web_owner(self):
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            resp, db = self._post_crisis(tmp, writes_on=True)
            envelopes = _pending(db)
            self.assertEqual(_rows(db), [], "web never opens the ledger")
        self.assertEqual(resp.status_code, 200)
        reply = resp.get_json()["reply"]
        self.assertTrue(reply, "the crisis reply must ship")
        self.assertEqual(
            len(envelopes), 2,
            "the web S4 exchange must take custody as TWO envelopes "
            f"(owner + organ); got {[e[1]['turn_kind'] for e in envelopes]}",
        )
        by_kind = {e[1]["turn_kind"]: e[1] for e in envelopes}
        producers = {e[0] for e in envelopes}
        self.assertEqual(producers, {"web_owner"})
        owner_env = by_kind["user_message"]
        organ_env = by_kind["system_event"]
        self.assertEqual(owner_env["raw_text"], _CRISIS_TEXT)
        self.assertEqual(
            json.loads(json.dumps(owner_env["kwargs"])).get("taint_labels"),
            ["owner_utterance"],
        )
        self.assertEqual(organ_env["raw_text"], reply)
        self.assertEqual(organ_env["kwargs"].get("event_origin"), _S4_ORIGIN)
        self.assertEqual(
            organ_env["parent_submission_id"],
            owner_env["submission_id"],
            "the organ envelope threads to the owner's turn by "
            "submission id — the custody-lane edge",
        )

    def test_flag_dormant_web_is_byte_inert_and_the_reply_still_ships(self):
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            resp, db = self._post_crisis(tmp, writes_on=False)
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.get_json()["reply"])
            self.assertEqual(_rows(db), [])
            self.assertFalse(
                Path(spool.default_spool_root(str(db))).exists(),
                "a dormant web closure left spool residue",
            )


class HarnessStoreIsolationTests(unittest.TestCase):
    """These synthetic crises never touch a store they did not make.

    Found 2026-12-21. Importing ``skills.web_interface`` opens the accounts
    store at its default path, the owner's live ``memory/users.db``; and a
    trace directory inherited from the shell received the synthetic turn. The
    "ordinary" paths here are decoys, so a failure is seen and nothing is hurt.
    """

    def test_an_inherited_trace_directory_never_receives_the_turn(self):
        from core.turn_traces import trace_writer

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            for runner in (
                InboundCoreS4ClosureTests()._run_crisis_turn, WebChatS4ClosureTests()._post_crisis,
            ):
                inherited = Path(tmp) / f"inherited{runner.__name__}"
                with self.subTest(runner=runner.__name__), mock.patch.dict(
                    os.environ, {"MAEZ_TURN_TRACES_DIR": str(inherited)}
                ), mock.patch.object(trace_writer, "_default_writer_singleton", None):
                    turn = Path(tmp) / runner.__name__
                    turn.mkdir()
                    runner(str(turn), writes_on=False)
                    self.assertFalse(inherited.exists(), "a synthetic turn was traced there")
                    self.assertEqual(os.environ["MAEZ_TURN_TRACES_DIR"], str(inherited))

    def test_the_accounts_store_it_finds_is_never_opened(self):
        """Cold: this import is the module's first. Warm: another test imported it before."""
        import skills
        from skills.user_accounts import UserAccounts

        name = "skills.web_interface"
        held = sys.modules.get(name), getattr(skills, "web_interface", None)
        self.addCleanup(self._put_back, skills, *held)
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            for state in ("cold", "warm"):
                decoy = Path(tmp) / f"ordinary_{state}" / "users.db"
                found = object.__new__(UserAccounts)  # as if opened at import, without opening it
                found.db_path = str(decoy)
                with self.subTest(state), mock.patch.object(
                    UserAccounts.__init__, "__defaults__", (str(decoy),)
                ):
                    turn = Path(tmp) / state
                    turn.mkdir()
                    if state == "cold":
                        self._put_back(skills, None, None)
                    else:
                        sys.modules[name].accounts = found
                    resp, _ = WebChatS4ClosureTests()._post_crisis(str(turn), writes_on=False)
                    self.assertEqual(resp.status_code, 200)
                    self.assertFalse(decoy.parent.exists(), "the store it found was opened")
                    if state == "warm":
                        self.assertIs(sys.modules[name].accounts, found, "not handed back")

    def test_a_web_crisis_is_given_stores_of_its_own(self):
        """This mouth returns before it opens either. What it would open is still ours."""
        from flask import request_started

        from core.turn_traces import trace_writer

        wi, would_open = _web_interface(), []

        def look(_app, **_):
            would_open.extend([Path(wi.accounts.db_path), trace_writer.default_trace_dir()])

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp, mock.patch.dict(
            os.environ, {"MAEZ_TURN_TRACES_DIR": str(Path(_PROBE_ROOT) / "inherited")}
        ), request_started.connected_to(look, wi.app):
            WebChatS4ClosureTests()._post_crisis(tmp, writes_on=False)
        self.assertEqual(would_open, [Path(tmp) / "users.db", Path(tmp) / "traces"])

    @staticmethod
    def _put_back(skills, module, attribute):
        sys.modules.pop("skills.web_interface", None)
        vars(skills).pop("web_interface", None)
        if module is not None:
            sys.modules["skills.web_interface"] = module
        if attribute is not None:
            skills.web_interface = attribute


class HalfExchangeTests(unittest.TestCase):
    """Codex boundary walk B4: a failing owner record must never
    withhold the organ record (ruled by name, twenty-second round)."""

    @_needs_enabled_writer
    def test_an_owner_record_crash_does_not_skip_the_organ_record(self):
        from core.ledger import recorder as recorder_mod

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            with mock.patch.object(
                recorder_mod,
                "record_owner_message",
                side_effect=RuntimeError("seam bug"),
            ):
                harness = InboundCoreS4ClosureTests()
                answer, db = harness._run_crisis_turn(tmp, writes_on=True)
            rows = _rows(db)
        self.assertTrue(answer, "the crisis reply must ship")
        organ_rows = [r for r in rows if r["turn_kind"] == "system_event"]
        self.assertEqual(
            len(organ_rows), 1,
            "the organ record was withheld because the owner record "
            "crashed — record what you have, thread what you can",
        )
        self.assertIsNone(organ_rows[0]["parent_turn_id"])


class RehearsalWitnessOfTheRealSeamTests(unittest.TestCase):
    """THE MANDATED WITNESS (eighteenth round; nineteenth round
    constraints 1+2): the REAL production path — closure code, seam,
    writer — rehearsed end-to-end BEFORE birth.

    Both row shapes, REAL surface labels (x6_rehearsal structurally
    forbids owner_utterance so the rows carry the live v2 label),
    sidecar db under the rehearsal root, flag armed IN-PROCESS only
    (womb-life practise, not birth), production ledger never opened.

    Injection mechanics, stated: the closures call the seam's public
    functions with the identity-pinned production DEFAULT, and Python
    binds defaults at def time — so the witness swaps
    ``__kwdefaults__`` in-process and restores it, which is exactly
    the injection surface the twenty-second round pinned (an explicit
    recorder object; try_write_turn itself still refuses rehearsal —
    constraint 1 stays pinned by tests/test_a3_rehearsal_lane_witness).
    """

    @_needs_enabled_writer
    def test_the_live_s4_closure_rehearses_both_shapes_end_to_end(self):
        from core.ledger import recorder as recorder_mod

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            root = Path(tmp) / "logs" / "rehearsal"
            sidecar = root / "x6_a3_s4_witness" / "ledger.db"
            sidecar.parent.mkdir(parents=True)
            migrate.run(str(sidecar))

            # The rehearsal writer reads the flag AT CONSTRUCTION —
            # womb-life practise arms it for the lane's own birth here;
            # the harness re-arms it for the closure run itself.
            with mock.patch.dict(os.environ, {"MAEZ_LEDGER_WRITES": "1"}):
                lane = recorder_mod.RehearsalRecorder(
                    str(sidecar), rehearsal_root=root
                )
            seam_fns = (
                recorder_mod.record_owner_message,
                recorder_mod.record_organ_event,
            )
            # The swap lives INSIDE the try so a failure mid-swap cannot
            # leak an injected default past this test (Codex walk B5).
            saved = [fn.__kwdefaults__["recorder"] for fn in seam_fns]
            try:
                for fn in seam_fns:
                    fn.__kwdefaults__["recorder"] = lane
                harness = InboundCoreS4ClosureTests()
                # The harness itself creates and env-names tmp/ledger.db
                # as the production-path target — THAT is the db the
                # no-stealth-write assertion must watch (the walk's B5:
                # the first cut watched an unused file).
                answer, production_db = harness._run_crisis_turn(
                    tmp, writes_on=True
                )
            finally:
                for fn, orig in zip(seam_fns, saved, strict=True):
                    fn.__kwdefaults__["recorder"] = orig
                lane.close()

            self.assertTrue(answer, "the crisis reply must ship")
            con = sqlite3.connect(f"file:{sidecar}?mode=ro", uri=True)
            try:
                con.row_factory = sqlite3.Row
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT * FROM turns WHERE lifecycle_stage="
                        "'rehearsal' ORDER BY chain_position"
                    )
                ]
            finally:
                con.close()
            self.assertEqual(
                _rows(production_db), [],
                "the witness leaked rows into the env-named "
                "production-path db — the rehearsal injection did not "
                "hold",
            )
            self.assertEqual(
                _pending(production_db), [],
                "the witness leaked spool custody beside the env-named "
                "production-path db",
            )
        self.assertEqual(
            [r["turn_kind"] for r in rows],
            ["user_message", "system_event"],
            "both ruled shapes rehearse through the REAL closure",
        )
        owner_row, organ_row = rows
        self.assertEqual(owner_row["raw_text"], _CRISIS_TEXT)
        self.assertEqual(
            owner_row["surface"], "telegram_surface",
            "rehearsal rows carry the REAL surface label "
            "(constraint 2: x6_rehearsal forbids owner_utterance)",
        )
        self.assertEqual(organ_row["raw_text"], answer)
        self.assertEqual(organ_row["event_origin"], _S4_ORIGIN)
        self.assertEqual(organ_row["parent_turn_id"], owner_row["turn_id"])

    def test_the_default_recorder_is_restored_after_the_witness(self):
        from core.ledger import recorder as recorder_mod

        self.assertIs(
            recorder_mod.record_owner_message.__kwdefaults__["recorder"],
            recorder_mod.PRODUCTION,
        )
        self.assertIs(
            recorder_mod.record_organ_event.__kwdefaults__["recorder"],
            recorder_mod.PRODUCTION,
        )


if __name__ == "__main__":
    unittest.main()
