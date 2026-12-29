from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import torch


class TestPrivateDreams(unittest.TestCase):
    def test_dream_cycle_stays_private_by_default_without_telegram_tickets(self):
        from core.evolution.dream_state import DreamState

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "dreams.db"
            soul_path = Path(tmp) / "soul.md"
            soul_path.write_text("# Soul\n", encoding="utf-8")

            sent_messages: list[str] = []

            class _FakeTelegram:
                def send(self, text: str) -> None:
                    sent_messages.append(text)

            class _FakeMemory:
                def recent_raw(self, n: int = 40):
                    return {
                        "ids": [f"r{i}" for i in range(12)],
                        "documents": [
                            f"Observation #{i}: checked timezone offset, workshop state, and quiet cycles."
                            for i in range(12)
                        ],
                        "metadatas": [{"type": "thought", "timestamp": "2026-12-15T01:00:00Z"}] * 12,
                    }

            dream = DreamState(
                memory=_FakeMemory(),
                telegram=_FakeTelegram(),
                action_engine=None,
                db_path=str(db_path),
            )
            dream._send_telegram_notice = lambda msg, **kw: sent_messages.append(msg)  # type: ignore[method-assign]

            fake_resp = mock.Mock()
            fake_resp.message = mock.Mock(
                content=(
                    "A concrete pattern in `daemon/maez_daemon.py` emerged across 5 quiet cycles: "
                    "wakes default to passive exits when no open thread is surfaced. "
                    "Testing whether surfacing unfinished work changes follow-through is worth checking."
                )
            )
            fake_resp.pass_id = ""
            fake_resp.model_served = "test-model"
            fake_resp.finish_reason = "stop"

            env_patch = {
                "MAEZ_DREAM_SYNTHESIS_ENABLED": "1",
                "MAEZ_DREAM_TELEGRAM_TICKETS": "",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with mock.patch("core.evolution.dream_state.SOUL_PATH", soul_path):
                    with mock.patch("core.llm_client.chat", return_value=fake_resp):
                        insight = dream.run_dream_cycle()

            self.assertIsNotNone(insight)
            self.assertEqual(sent_messages, [], "Dreams must stay private by default, not spam Telegram tickets")
            pending = dream.list_pending()
            self.assertEqual(len(pending), 1)

    def test_dream_cycle_sends_telegram_ticket_only_when_explicitly_opted_in(self):
        from core.evolution.dream_state import DreamState

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "dreams.db"
            soul_path = Path(tmp) / "soul.md"
            soul_path.write_text("# Soul\n", encoding="utf-8")

            sent_messages: list[str] = []

            class _FakeTelegram:
                pass

            class _FakeMemory:
                def recent_raw(self, n: int = 40):
                    return {
                        "ids": [f"r{i}" for i in range(12)],
                        "documents": [f"Memory row {i} with concrete detail {i * 7}." for i in range(12)],
                        "metadatas": [{"type": "thought", "timestamp": "2026-12-15T01:00:00Z"}] * 12,
                    }

            dream = DreamState(
                memory=_FakeMemory(),
                telegram=_FakeTelegram(),
                action_engine=None,
                db_path=str(db_path),
            )
            dream._send_telegram_notice = lambda msg, **kw: sent_messages.append(msg)  # type: ignore[method-assign]

            fake_resp = mock.Mock()
            fake_resp.message = mock.Mock(
                content=(
                    "Across 5 memory rows in `core/plastic/`, prediction surprise stayed elevated after idle periods. "
                    "Running a targeted comparison in the workshop would test whether background drift explains it."
                )
            )
            fake_resp.pass_id = ""
            fake_resp.model_served = "test-model"
            fake_resp.finish_reason = "stop"

            env_patch = {
                "MAEZ_DREAM_SYNTHESIS_ENABLED": "1",
                "MAEZ_DREAM_TELEGRAM_TICKETS": "1",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with mock.patch("core.evolution.dream_state.SOUL_PATH", soul_path):
                    with mock.patch("core.llm_client.chat", return_value=fake_resp):
                        insight = dream.run_dream_cycle()

            self.assertIsNotNone(insight)
            self.assertEqual(len(sent_messages), 1)
            self.assertIn("/apply_dream", sent_messages[0])


class TestOpenThreadsAndAttentionController(unittest.TestCase):
    def test_large_workshop_and_dream_queue_share_a_bounded_desk(self):
        from core.plastic.attention_controller import collect_open_threads, format_open_threads_block
        from core.self_dev import workshop_runtime as wr

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop = root / "workshop"
            workshop.mkdir()
            (workshop / "visible.py").write_text("pass")
            dreams = root / "dreams.db"
            with sqlite3.connect(dreams) as con:
                con.execute(
                    "CREATE TABLE dream_proposals (id INTEGER PRIMARY KEY, created_at REAL, "
                    "insight TEXT, status TEXT, proposal_type TEXT)"
                )
                con.executemany(
                    "INSERT INTO dream_proposals VALUES (?, ?, ?, 'pending', 'append')",
                    [(i, i, "x" * 240) for i in range(1, 20)],
                )
            with mock.patch.object(wr, "iter_workspace_entries", wraps=wr.iter_workspace_entries) as scan:
                snap = collect_open_threads(
                    workshop_dir=workshop, dream_db_path=dreams,
                    wonderings_db_path=root / "none1", wakes_db_path=root / "none2",
                )
            self.assertEqual(snap.dream_threads, 19)
            block = format_open_threads_block(snap, max_chars=900)
            self.assertIn("visible.py", block)
            self.assertIn("dream#", block)
            self.assertGreater(scan.call_args.kwargs.get("limit", 0), 0)

    def test_unrecognized_outcomes_never_price_the_next_wake(self):
        from core.plastic.attention_controller import AttentionController, AttentionState

        with tempfile.TemporaryDirectory() as tmp:
            ctrl = AttentionController(db_path=Path(tmp) / "a.db", checkpoint_path=Path(tmp) / "a.pt")
            state = AttentionState(gpu_temp_c=45)
            before = ctrl.predict_values(state)
            for kind in ("owner_reply", "owner_praise", "unrecognized"):
                decision = ctrl.decide(state, force_action="wake")
                credit = ctrl.record_outcome(
                    episode_id=decision.episode_id, outcome_kind=kind,
                    learning_progress=0.4, resource_cost=0.2,
                )
                self.assertIsNone(credit["reward"])
            self.assertEqual(ctrl.predict_values(state), before)
            self.assertEqual(ctrl.total_updates, 0)

    def test_collect_open_threads_aggregates_own_dreams_wonderings_workshop_and_wakes(self):
        from core.plastic.attention_controller import collect_open_threads, format_open_threads_block
        from core.self_dev.workshop_runtime import WakeScheduleStore

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1. Dream DB
            dream_db = tmp_path / "dream_proposals.db"
            con = sqlite3.connect(dream_db)
            con.execute(
                "CREATE TABLE dream_proposals ("
                "id INTEGER PRIMARY KEY, created_at REAL, insight TEXT, status TEXT, proposal_type TEXT)"
            )
            con.execute(
                "INSERT INTO dream_proposals (id, created_at, insight, status, proposal_type) "
                "VALUES (1, ?, ?, 'pending', 'append')",
                (time.time() - 600.0, "Noticed strictly reactive cycles overnight."),
            )
            con.commit()
            con.close()

            # 2. Wonderings DB (one normal open, one quarantined digestion)
            w_db = tmp_path / "wonderings.db"
            con = sqlite3.connect(w_db)
            con.execute(
                "CREATE TABLE wonderings ("
                "id INTEGER PRIMARY KEY, question TEXT, status TEXT, source TEXT, opened_at REAL, last_advanced REAL)"
            )
            con.execute(
                "INSERT INTO wonderings (id, question, status, source, opened_at, last_advanced) "
                "VALUES (1, 'Why did GPU latency shift under batch size 8?', 'open', 'daemon', ?, NULL)",
                (time.time() - 1200.0,),
            )
            con.execute(
                "INSERT INTO wonderings (id, question, status, source, opened_at, last_advanced) "
                "VALUES (2, 'Quarantined digestion item must not surface', 'open', 'digestion', ?, NULL)",
                (time.time() - 1200.0,),
            )
            con.commit()
            con.close()

            # 3. Workshop file
            ws_dir = tmp_path / "workshop"
            ws_dir.mkdir()
            (ws_dir / "tz_probe.py").write_text("print('hi')\n", encoding="utf-8")

            # 4. Pending wake
            wakes_db = tmp_path / "wakes.db"
            wstore = WakeScheduleStore(db_path=wakes_db)
            wstore.schedule(delay_seconds=300, note="Re-check timezone script", deliver_to_owner=False)

            snapshot = collect_open_threads(
                dream_db_path=dream_db,
                wonderings_db_path=w_db,
                workshop_dir=ws_dir,
                wakes_db_path=wakes_db,
                recent_failures=["schedule_wake: delay must be >= 5s"],
                now=time.time(),
            )
            kinds = {t.kind for t in snapshot.threads}
            self.assertIn("dream", kinds)
            self.assertIn("wondering", kinds)
            self.assertIn("workshop", kinds)
            self.assertIn("wake", kinds)
            self.assertIn("failure", kinds)
            # Digestion quarantine must hold
            texts = "\n".join(t.summary for t in snapshot.threads)
            self.assertNotIn("Quarantined digestion", texts)

            block = format_open_threads_block(snapshot)
            self.assertIn("OPEN THREADS", block)
            self.assertIn("tz_probe.py", block)
            self.assertIn("GPU latency shift", block)
            self.assertIn("strictly reactive cycles", block)

    def test_attention_controller_learns_from_consequences_and_rebuilds_exactly(self):
        from core.plastic.attention_controller import (
            AttentionController,
            AttentionState,
        )

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "attention.db"
            ckpt_path = Path(tmp) / "attention.pt"
            ctrl = AttentionController(db_path=db_path, checkpoint_path=ckpt_path, seed=42)

            rich_state = AttentionState(
                open_thread_count=4,
                oldest_thread_age_s=1800.0,
                dream_threads=1,
                wondering_threads=2,
                workshop_files=1,
                plastic_surprise=0.8,
                plastic_curiosity=0.6,
                plastic_strain=0.15,
                consolidation_pressure=0.2,
                seconds_since_last_wake=600.0,
                recent_heartbeat_ok_rate=0.1,
                recent_productive_rate=0.7,
                gpu_temp_c=45.0,
                foreground_busy=False,
            )
            empty_state = AttentionState(
                open_thread_count=0,
                oldest_thread_age_s=0.0,
                dream_threads=0,
                wondering_threads=0,
                workshop_files=0,
                plastic_surprise=0.05,
                plastic_curiosity=0.1,
                plastic_strain=0.2,
                consolidation_pressure=0.2,
                seconds_since_last_wake=90.0,
                recent_heartbeat_ok_rate=0.95,
                recent_productive_rate=0.0,
                gpu_temp_c=45.0,
                foreground_busy=False,
            )

            # Survival guard: foreground busy or hot GPU must always refuse wake
            busy_state = AttentionState(**{**rich_state.__dict__, "foreground_busy": True})
            dec_busy = ctrl.decide(busy_state, now_ts=1000.0, explore=False)
            self.assertFalse(dec_busy.wake)
            self.assertEqual(dec_busy.reason, "foreground_busy")

            hot_state = AttentionState(**{**rich_state.__dict__, "gpu_temp_c": 85.0})
            dec_hot = ctrl.decide(hot_state, now_ts=1000.0, explore=False)
            self.assertFalse(dec_hot.wake)
            self.assertEqual(dec_hot.reason, "thermal_guard")

            # Train on real consequences: waking with rich threads pays off;
            # waking with empty desk returns HEARTBEAT_OK (small cost).
            t = 2000.0
            for _ in range(30):
                t += 120.0
                d1 = ctrl.decide(rich_state, now_ts=t, force_action="wake")
                ctrl.record_outcome(
                    episode_id=d1.episode_id,
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    uncertainty_delta=0.35,
                    now_ts=t + 5.0,
                )
                t += 120.0
                d2 = ctrl.decide(empty_state, now_ts=t, force_action="wake")
                ctrl.record_outcome(
                    episode_id=d2.episode_id,
                    outcome_kind="heartbeat_ok",
                    tool_succeeded=False,
                    uncertainty_delta=0.0,
                    now_ts=t + 2.0,
                )

            pred_rich = ctrl.predict_values(rich_state)
            pred_empty = ctrl.predict_values(empty_state)
            # Value should clear the measured cost on productive threads only.
            self.assertGreater(pred_rich["wake_value"], pred_rich["rest_value"])
            self.assertLess(pred_empty["wake_value"], pred_empty["rest_value"])

            # Exact rebuild from ledger must match live weights & update count
            live_params = [p.detach().clone() for p in ctrl.net.parameters()]
            live_updates = ctrl.total_updates
            rebuilt = AttentionController(db_path=db_path, checkpoint_path=Path(tmp) / "rebuilt.pt", seed=42)
            rebuilt.rebuild_from_ledger()
            self.assertEqual(rebuilt.total_updates, live_updates)
            for p_live, p_reb in zip(live_params, rebuilt.net.parameters(), strict=True):
                self.assertTrue(torch.allclose(p_live, p_reb, atol=1e-6))

    def test_doorman_opens_on_attention_wake(self):
        from core.cognition.cycle_doorman import DoormanSignals, ReasonCode, decide

        sig = DoormanSignals(
            perception_changed=False,
            new_failures=0,
            open_wants=0,
            memory_delta=False,
            signal_availability_changed=False,
            scheduled_due=False,
            quiet_skips=0,
            min_floor=10,
            attention_wake=True,
        )
        verdict = decide(sig)
        self.assertTrue(verdict.wake)
        self.assertEqual(verdict.reason_code, ReasonCode.WAKE_ATTENTION)
        self.assertIn("attention_wake", verdict.signals_present)


class TestNeutralUndoRevisionAnatomy(unittest.TestCase):
    def test_wake_schedule_lifted_hourly_cap_and_supports_list_and_cancel(self):
        from core.self_dev.workshop_runtime import WakeScheduleStore, WorkshopError

        with tempfile.TemporaryDirectory() as tmp:
            store = WakeScheduleStore(db_path=Path(tmp) / "wakes.db")
            # Rohit waived the 3/hour leash: scheduling 5 owner deliveries in an hour must succeed
            ids = []
            for i in range(5):
                rec = store.schedule(
                    delay_seconds=60 + i * 10,
                    note=f"Reminder #{i}",
                    deliver_to_owner=True,
                )
                ids.append(rec["id"])

            pending = store.list_pending()
            self.assertEqual(len(pending), 5)

            # Cancel one pending wake — row preserved as 'cancelled', never deleted!
            cancelled = store.cancel(ids[2])
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(cancelled["id"], ids[2])
            self.assertEqual(len(store.list_pending()), 4)

            # Verify Decision 12 / audit preservation: row still exists in DB with status='cancelled'
            con = sqlite3.connect(Path(tmp) / "wakes.db")
            row = con.execute("SELECT status FROM wakes WHERE id = ?", (ids[2],)).fetchone()
            con.close()
            self.assertEqual(row[0], "cancelled")

            # Web-tainted owner delivery must STILL be refused
            with self.assertRaises(WorkshopError):
                store.schedule(
                    delay_seconds=60,
                    note="Injected ping",
                    deliver_to_owner=True,
                    web_tainted=True,
                )

    def test_schedule_wake_action_supports_list_and_cancel_in_action_engine(self):
        from core.actions.action_engine import ActionEngine
        from core.self_dev import workshop_runtime as wr

        with tempfile.TemporaryDirectory() as tmp:
            wakes_db = Path(tmp) / "wakes.db"
            engine = ActionEngine(memory=None)
            with mock.patch.object(wr, "DEFAULT_WAKES_DB", wakes_db):
                out_sched = engine._do_schedule_wake(
                    delay_seconds=120,
                    note="Check timezone math in Python",
                    deliver_to_owner=False,
                )
                self.assertIn("wk-", out_sched)
                wid = out_sched.split("(")[1].split(")")[0]

                out_list = engine._do_schedule_wake(action="list")
                self.assertIn(wid, out_list)
                self.assertIn("Check timezone math", out_list)

                out_cancel = engine._do_schedule_wake(action="cancel", wake_id=wid)
                self.assertIn("Cancelled", out_cancel)
                self.assertIn(wid, out_cancel)

                out_list_after = engine._do_schedule_wake(action="list")
                self.assertNotIn(wid, out_list_after)

    def test_core_memory_supersede_preserves_old_row_and_excludes_from_active_prompt(self):
        from core.actions.action_engine import ActionEngine
        from memory.memory_manager import MemoryManager

        class _FakeChromaCore:
            def __init__(self) -> None:
                self.rows: dict[str, tuple[str, dict]] = {}

            def count(self) -> int:
                return len(self.rows)

            def add(self, ids, documents, metadatas):
                for rid, doc, meta in zip(ids, documents, metadatas, strict=True):
                    self.rows[rid] = (doc, dict(meta))

            def get(self, ids=None, include=None):
                keys = list(self.rows.keys()) if ids is None else [k for k in ids if k in self.rows]
                return {
                    "ids": keys,
                    "documents": [self.rows[k][0] for k in keys],
                    "metadatas": [dict(self.rows[k][1]) for k in keys],
                }

            def update(self, ids, metadatas=None, documents=None):
                for idx, rid in enumerate(ids):
                    doc, meta = self.rows[rid]
                    if documents is not None:
                        doc = documents[idx]
                    if metadatas is not None:
                        meta = dict(metadatas[idx])
                    self.rows[rid] = (doc, meta)

        mm = MemoryManager.__new__(MemoryManager)
        mm.core = _FakeChromaCore()
        mm._assert_embedding_writes_allowed = lambda: None
        engine = ActionEngine(memory=mm)

        out1 = engine._do_remember_fact(
            fact="Rohit is in LA, 3 hours behind CST.",
            category="owner_fact",
        )
        old_id = out1.split("(")[1].split(")")[0]

        # List action lets Maez inspect its own self-note IDs
        listed = engine._do_remember_fact(action="list")
        self.assertIn(old_id, listed)
        self.assertIn("3 hours behind", listed)

        # Supersede the wrong fact without deleting history (Decision 12)
        out2 = engine._do_remember_fact(
            fact="Rohit is in LA, 2 hours behind CST (PT = CST - 2h).",
            category="owner_fact",
            supersedes_id=old_id,
        )
        new_id = out2.split("(")[1].split(",")[0].strip()
        self.assertNotEqual(old_id, new_id)

        # Old row is preserved in full archive with superseded_by metadata
        all_rows = {r["id"]: r for r in mm.get_all_core()}
        self.assertIn(old_id, all_rows)
        self.assertIn(new_id, all_rows)
        self.assertEqual(all_rows[old_id]["metadata"].get("superseded_by"), new_id)
        self.assertEqual(all_rows[new_id]["metadata"].get("supersedes"), old_id)

        # Active prompt selection excludes the superseded row (even on small stores!)
        selected_ids = [r["id"] for r in mm._select_core_for_prompt("LA timezone")]
        self.assertNotIn(old_id, selected_ids)
        self.assertIn(new_id, selected_ids)

    def test_opus_audit_regressions_empty_desk_taint_pending_dreams_and_semantic_filter(self):
        from core.actions.action_engine import ActionEngine, remember_turn_context
        from core.plastic.attention_controller import (
            AttentionController,
            AttentionState,
            collect_open_threads,
        )
        from core.self_dev import workshop_runtime as wr
        from memory.memory_manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctrl = AttentionController(
                db_path=tmp_path / "att.db",
                checkpoint_path=tmp_path / "att.pt",
                seed=99,
            )
            empty_state = AttentionState(
                open_thread_count=0,
                plastic_surprise=0.05,
                plastic_curiosity=0.05,
                plastic_strain=0.1,
                gpu_temp_c=45.0,
                telemetry_fresh=True,
            )
            # 1. Missing/stale telemetry fails closed
            stale_state = AttentionState(**{**empty_state.__dict__, "telemetry_fresh": False})
            dec_stale = ctrl.decide(stale_state, now_ts=1000.0, explore=False)
            self.assertFalse(dec_stale.wake)
            self.assertEqual(dec_stale.reason, "telemetry_unavailable")

            # 2. Prose alone should not trigger empty-desk wake spam at this load.
            t = 2000.0
            for _ in range(15):
                t += 100.0
                d = ctrl.decide(empty_state, now_ts=t, force_action="wake")
                ctrl.record_outcome(episode_id=d.episode_id, outcome_kind="grounded_reflection", now_ts=t + 2.0)
            wakes_on_empty = 0
            for i in range(100):
                d = ctrl.decide(empty_state, now_ts=5000.0 + i * 100.0, explore=False)
                if d.wake:
                    wakes_on_empty += 1
            self.assertLessEqual(wakes_on_empty, 10, f"empty desk woke {wakes_on_empty}/100 times!")

            # 3. Unresolved dreams stay visible across successive reads.
            dream_db = tmp_path / "dreams.db"
            con = sqlite3.connect(dream_db)
            con.execute(
                "CREATE TABLE dream_proposals ("
                "id INTEGER PRIMARY KEY, created_at REAL, insight TEXT, status TEXT, proposal_type TEXT)"
            )
            con.execute(
                "INSERT INTO dream_proposals (id, created_at, insight, status, proposal_type) "
                "VALUES (7, ?, 'Recurring pattern in cycles.', 'pending', 'append')",
                (time.time() - 60.0,),
            )
            con.commit()
            con.close()
            now_ts = time.time()
            snap1 = collect_open_threads(
                dream_db_path=dream_db,
                wonderings_db_path=tmp_path / "none1.db",
                workshop_dir=tmp_path / "none_ws",
                wakes_db_path=tmp_path / "none2.db",
                now=now_ts,
            )
            self.assertEqual(snap1.dream_ids, (7,))
            snap2 = collect_open_threads(
                dream_db_path=dream_db,
                wonderings_db_path=tmp_path / "none1.db",
                workshop_dir=tmp_path / "none_ws",
                wakes_db_path=tmp_path / "none2.db",
                now=now_ts + 60.0,
            )
            self.assertEqual(snap2.dream_ids, (7,))

            # 4. Web-tainted turn cannot supersede core notes, cannot supersede owner_chat_fact,
            #    cannot cancel wakes, and list hides owner deliveries on tainted turns.
            wakes_db = tmp_path / "wakes.db"
            wstore = wr.WakeScheduleStore(db_path=wakes_db)
            w_owner = wstore.schedule(delay_seconds=300, note="Secret owner reminder", deliver_to_owner=True)
            w_tainted = wstore.schedule(delay_seconds=300, note="Web note", deliver_to_owner=False, web_tainted=True)
            # Open threads excludes web-tainted wakes
            snap_w = collect_open_threads(
                dream_db_path=tmp_path / "no_d.db",
                wonderings_db_path=tmp_path / "no_w.db",
                workshop_dir=tmp_path / "no_ws",
                wakes_db_path=wakes_db,
                now=time.time(),
            )
            w_refs = [th.ref_id for th in snap_w.threads]
            self.assertNotIn(w_tainted["id"], w_refs)
            self.assertIn(w_owner["id"], w_refs)

            # Cancel does NOT stamp fired_at
            wstore.cancel(w_tainted["id"])
            con = sqlite3.connect(wakes_db)
            fired_at = con.execute("SELECT fired_at FROM wakes WHERE id = ?", (w_tainted["id"],)).fetchone()[0]
            con.close()
            self.assertIsNone(fired_at)

            class _FakeCoreWithQuery:
                def __init__(self) -> None:
                    self.rows: dict[str, tuple[str, dict]] = {}

                def count(self) -> int:
                    return len(self.rows)

                def add(self, ids, documents, metadatas):
                    for rid, doc, meta in zip(ids, documents, metadatas, strict=True):
                        self.rows[rid] = (doc, dict(meta))

                def get(self, ids=None, include=None):
                    keys = list(self.rows.keys()) if ids is None else [k for k in ids if k in self.rows]
                    return {
                        "ids": keys,
                        "documents": [self.rows[k][0] for k in keys],
                        "metadatas": [dict(self.rows[k][1]) for k in keys],
                    }

                def update(self, ids, metadatas=None, documents=None):
                    for idx, rid in enumerate(ids):
                        doc, meta = self.rows[rid]
                        if metadatas is not None:
                            meta = dict(metadatas[idx])
                        self.rows[rid] = (doc, meta)

                def query(self, query_texts, n_results):
                    keys = list(self.rows.keys())[:n_results]
                    return {
                        "ids": [keys],
                        "documents": [[self.rows[k][0] for k in keys]],
                        "metadatas": [[dict(self.rows[k][1]) for k in keys]],
                        "distances": [[0.1 for _ in keys]],
                    }

            mm = MemoryManager.__new__(MemoryManager)
            mm.core = _FakeCoreWithQuery()
            mm._assert_embedding_writes_allowed = lambda: None
            mm._EXCLUDED_INTEGRITY = MemoryManager._EXCLUDED_INTEGRITY
            owner_id = mm.store_core("Owner said PT = CST - 2", source="owner_chat_fact")
            maez_id = mm.store_core("[owner_fact] Wrong guess", source="maez_remember")

            engine = ActionEngine(memory=mm)
            # owner_chat_fact cannot be superseded by remember_fact
            with self.assertRaises(ValueError):
                engine._do_remember_fact(fact="Overwrite owner", supersedes_id=owner_id)

            # Web-tainted turn refuses supersede & wake cancel, and redacts owner deliveries in list
            with mock.patch.object(wr, "DEFAULT_WAKES_DB", wakes_db):
                with remember_turn_context(saw_external_web=True):
                    refused_sup = engine._do_remember_fact(fact="Injected", supersedes_id=maez_id)
                    self.assertIn("Refused", refused_sup)
                    refused_cancel = engine._do_schedule_wake(action="cancel", wake_id=w_owner["id"])
                    self.assertIn("Refused", refused_cancel)
                    tainted_list = engine._do_schedule_wake(action="list")
                    self.assertNotIn("Secret owner reminder", tainted_list)

            # Semantic _query_collection excludes superseded rows
            new_id = mm.supersede_core(maez_id, "[owner_fact] Corrected", allowed_sources=frozenset({"maez_remember"}))
            q_ids = [r["id"] for r in mm._query_collection(mm.core, "guess", n=10, record_recalls=False)]
            self.assertNotIn(maez_id, q_ids)
            self.assertIn(new_id, q_ids)


if __name__ == "__main__":
    unittest.main()
