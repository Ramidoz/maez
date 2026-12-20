"""Run the real IPC/lifecycle over a Python stand-in. No model weights in unit tests."""

import hashlib
import os
from pathlib import Path
import signal
import sys
import unittest
from unittest.mock import patch

with patch.object(
    sys, "path", [str(Path(__file__).resolve().parents[1] / "core/plastic"), *sys.path]
):
    import placenta_tutor as pt


DIGEST = hashlib.sha256(b"fixed").hexdigest()
FAKE = r"""
import hashlib,json,os,signal,sys,time
assert os.environ["CUDA_VISIBLE_DEVICES"]=="" and os.environ["HF_HUB_OFFLINE"]=="1"
mode=sys.argv[-1]
def send(**kw):
    print(json.dumps(kw),flush=True)
digest=hashlib.sha256(b"fixed").hexdigest()
if mode=="stubborn":
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
if mode=="crash":
    sys.exit(3)
send(weight_digest=digest)
for line in sys.stdin:
    msg=json.loads(line)
    if msg["op"]=="DIGEST":
        send(weight_digest="0"*64 if mode=="mutate" else digest)
    elif msg["op"]=="SHUTDOWN":
        if mode=="stubborn":time.sleep(60)
        break
    else:
        if mode=="hang":time.sleep(60)
        assert msg["op"]=="PROPOSE"
        send(raw_text="Here:\n[[0,1],[1],[1],[],[9],[true],[1.5],[-1],[0,1,2],[2,0]]",generated_tokens=51)
"""


def tutor(mode="normal"):
    cmd = [sys.executable, "-I", "-B", "-u", "-c", FAKE, mode]
    with patch.object(pt.SubprocessTutor, "_command", return_value=cmd):
        return pt.SubprocessTutor("qwen3_4b", seed=11)


class TutorTests(unittest.TestCase):
    def assert_dead(self, pid):
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_pins(self):
        self.assertEqual(
            pt.SHELL_REGISTRY,
            {
                "qwen3_4b": dict(
                    repo_id="Qwen/Qwen3-4B-Instruct-2507",
                    revision="cdbee75f17c01a7cc42f958dc650907174af0554",
                ),
                "phi4_mini": dict(
                    repo_id="microsoft/Phi-4-mini-instruct",
                    revision="cfbefacb99257ffa30c83adab238a50856ac3083",
                ),
            },
        )
        with self.assertRaises((ValueError, KeyError)):
            pt.SubprocessTutor("not-a-shell")

    def test_real_pid_transport_counts_forbids_and_verified_shutdown(self):
        with (
            patch.dict(os.environ, CUDA_VISIBLE_DEVICES="disabled", HF_HUB_OFFLINE="0"),
            tutor() as t,
        ):
            pid = t.pid
            self.assertNotEqual(pid, os.getpid())
            os.kill(pid, 0)
            self.assertEqual(t.weight_digest(), DIGEST)
            self.assertEqual(t.repo_id, pt.SHELL_REGISTRY[t.shell_key]["repo_id"])
            self.assertEqual(t.revision, pt.SHELL_REGISTRY[t.shell_key]["revision"])
            r = t.propose_prefixes(3, {"seen": [[0, 1]]}, max_len=2, forbid_prefixes=((0, 1),))
            self.assertEqual(r["prefixes"], [(1,), (), (2, 0)])
            self.assertEqual(
                (r["parsed_count"], r["valid_from_llm"], r["generated_tokens"]), (10, 3, 51)
            )
            self.assertIn("[9]", r["raw_text"])
            self.assertEqual(t.propose_prefixes(3, "", count=1)["prefixes"], [(0, 1)])
            receipt = t.kill_and_verify()
            self.assertEqual(
                receipt,
                dict(
                    pid=pid,
                    dead_verified=True,
                    weight_digest_before=DIGEST,
                    weight_digest_after=DIGEST,
                    exit_code=0,
                ),
            )
            self.assertEqual(t.kill_and_verify(), receipt)
            with self.assertRaises(RuntimeError):
                t.propose_prefixes(3, "")
        self.assert_dead(pid)

    def test_json_truncation_does_not_invent_a_suffix_or_mine_prose(self):
        self.assertEqual(pt._parse_prefixes("Here: [0,1,2] no list, x=1"), [])
        self.assertEqual(pt._parse_prefixes(" ```json\n[[2, 1],[],[0, "), [[2, 1], []])
        self.assertEqual(pt._parse_prefixes("bad 01234"), [])
        self.assertEqual(pt._parse_prefixes(" [ ] "), [])

    def test_unattributable_or_quoted_lists_are_not_proposals(self):
        self.assertEqual(pt._parse_prefixes("History [[0,1]]. Proposals [[2]]"), [])
        self.assertEqual(pt._parse_prefixes('{"previous": [[1,2]]}'), [])
        self.assertEqual(pt._parse_prefixes("[[[2,1]]]"), [])
        self.assertEqual(pt._parse_prefixes("[[1], [3,0]]"), [[1], [3, 0]])

    def test_cleanup_on_exception_and_digest_mismatch(self):
        with self.assertRaisesRegex(ValueError, "caller"):
            with tutor() as t:
                raise ValueError("caller")
        self.assert_dead(t.pid)
        changed = tutor("mutate")
        with self.assertRaisesRegex(RuntimeError, "changed"):
            changed.kill_and_verify()
        self.assert_dead(changed.pid)

    def test_stuck_shutdown_escalates_to_kill(self):
        with patch.object(pt, "_EXIT_GRACE", 0.1):
            t = tutor("stubborn")
            r = t.kill_and_verify()
        self.assertEqual(r["exit_code"], -signal.SIGKILL)
        self.assertTrue(r["dead_verified"])
        self.assert_dead(t.pid)

    def test_startup_failure_reaped_and_hung_request_does_not_block_cleanup(self):
        with self.assertRaises(RuntimeError):
            tutor("crash")
        t = tutor("hang")
        with patch.object(pt, "_REPLY_TIMEOUT", 0.1), patch.object(pt, "_EXIT_GRACE", 0.1):
            with self.assertRaises(TimeoutError):
                with t:
                    t.propose_prefixes(3, "")
        self.assert_dead(t.pid)


if __name__ == "__main__":
    unittest.main()
