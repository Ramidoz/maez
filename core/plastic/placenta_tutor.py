"""Short-lived CPU-only proposal process. Only the child imports model libraries."""

import ctypes
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time

SHELL_REGISTRY = {
    "qwen3_4b": {
        "repo_id": "Qwen/Qwen3-4B-Instruct-2507",
        "revision": "cdbee75f17c01a7cc42f958dc650907174af0554",
    },
    "phi4_mini": {
        "repo_id": "microsoft/Phi-4-mini-instruct",
        "revision": "cfbefacb99257ffa30c83adab238a50856ac3083",
    },
}

# IPC liveness limits, independent of the experiment's sensory and action spaces.
_REPLY_TIMEOUT = 300
_EXIT_GRACE = 5


def _parse_prefixes(text):
    """Take only complete elements of an actual outer list, even at a token cutoff."""
    # Refuse nested/quoted examples or a second array (e.g. echoed history).
    start = re.match(r'[^][{}"]*\[\s*(?=\[)', text)
    if not start or re.search(r"\[\s*\[", text[start.end() :]):
        return []
    decoder = json.JSONDecoder()
    cursor = start.end()
    rows = []
    separator = re.compile(r"\s*,\s*")
    while True:
        try:
            value, end = decoder.raw_decode(text, cursor)
        except json.JSONDecodeError:
            break
        if isinstance(value, list):
            rows.append(value)
        comma = separator.match(text, end)
        if not comma:
            break
        cursor = comma.end()
    return rows


class SubprocessTutor:
    """Synchronous JSON lines. A timeout poisons the connection and reaps the process."""

    def __init__(self, shell_key: str, *, seed: int = 0, local_files_only: bool = True):
        self.shell_key = shell_key
        pin = SHELL_REGISTRY[shell_key]
        self.repo_id, self.revision = pin["repo_id"], pin["revision"]
        self._receipt = None
        env = dict(
            os.environ,
            CUDA_VISIBLE_DEVICES="",
            HF_HUB_DISABLE_TELEMETRY="1",
            TOKENIZERS_PARALLELISM="false",
        )
        if local_files_only:
            env["HF_HUB_OFFLINE"] = "1"
        self._proc = subprocess.Popen(
            self._command(seed, local_files_only),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
            env=env,
        )
        try:
            self._before = self._receive(time.monotonic() + _REPLY_TIMEOUT)["weight_digest"]
        except BaseException:
            self._reap()
            raise

    def _command(self, seed, local):
        return [
            sys.executable,
            "-I",
            "-B",
            "-u",
            str(Path(__file__).resolve()),
            "--worker",
            self.shell_key,
            str(seed),
            str(int(local)),
            str(os.getpid()),
        ]

    @property
    def pid(self):
        return self._proc.pid

    def weight_digest(self) -> str:
        """Return the startup measurement, also checked against a fresh hash on exit."""
        return self._before

    def _receive(self, deadline):
        pipe = self._proc.stdout
        data = bytearray()
        while not data.endswith(b"\n"):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([pipe], [], [], remaining)[0]:
                raise TimeoutError("tutor reply timed out")
            part = os.read(pipe.fileno(), 65536)
            if not part:
                raise RuntimeError("tutor exited before completing its reply")
            data.extend(part)
        return json.loads(data)

    def _send(self, request, deadline):
        pipe = self._proc.stdin
        data = memoryview(json.dumps(request, allow_nan=False).encode() + b"\n")
        os.set_blocking(pipe.fileno(), False)
        while data:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [pipe], [], remaining)[1]:
                raise TimeoutError("tutor request timed out")
            data = data[os.write(pipe.fileno(), data) :]

    def _request(self, op, **kwargs):
        if self._proc.returncode is not None:
            raise RuntimeError("tutor has stopped")
        deadline = time.monotonic() + _REPLY_TIMEOUT
        try:
            self._send(dict(op=op, **kwargs), deadline)
            return self._receive(deadline)
        except BaseException:
            self._reap()
            raise

    def propose_prefixes(
        self, n_actions, history_summary, *, max_len=3, count=12, forbid_prefixes=()
    ):
        if n_actions <= 0 or max_len < 0 or count <= 0:
            raise ValueError("invalid action alphabet or proposal budget")
        forbidden = [tuple(row) for row in forbid_prefixes]
        response = self._request(
            "PROPOSE",
            n_actions=n_actions,
            history_summary=history_summary,
            max_len=max_len,
            count=count,
            forbid_prefixes=forbidden,
        )
        raw = response["raw_text"]
        parsed = _parse_prefixes(raw)
        seen = set(forbidden)
        accepted = []
        for row in parsed:
            if len(row) > max_len or not all(type(x) is int and 0 <= x < n_actions for x in row):
                continue
            prefix = tuple(row)
            if prefix not in seen:
                accepted.append(prefix)
                seen.add(prefix)
                if len(accepted) == count:
                    break
        return dict(
            prefixes=accepted,
            raw_text=raw,
            generated_tokens=response["generated_tokens"],
            parsed_count=len(parsed),
            valid_from_llm=len(accepted),
        )

    def _reap(self, graceful=False):
        proc = self._proc
        try:
            if graceful:
                try:
                    return proc.wait(timeout=_EXIT_GRACE)
                except subprocess.TimeoutExpired:
                    pass
            proc.terminate()
            try:
                return proc.wait(timeout=_EXIT_GRACE)
            except subprocess.TimeoutExpired:
                proc.kill()
                return proc.wait()
        finally:
            proc.stdin.close()
            proc.stdout.close()

    def kill_and_verify(self) -> dict:
        if self._receipt is not None:
            return self._receipt.copy()
        shutdown = False
        try:
            after = self._request("DIGEST")["weight_digest"]
            self._send({"op": "SHUTDOWN"}, time.monotonic() + _EXIT_GRACE)
            shutdown = True
        finally:
            code = self._reap(shutdown)
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise RuntimeError("cannot verify tutor PID disappearance")
        if self._before != after:
            raise RuntimeError("tutor weights changed during inference")
        self._receipt = dict(
            pid=self.pid,
            exit_code=code,
            dead_verified=True,
            weight_digest_before=self._before,
            weight_digest_after=after,
        )
        return self._receipt.copy()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._proc.returncode is None:
            self.kill_and_verify()


def _prompt(r):
    return (
        f"Propose {r['count']} distinct exploratory sequences of opaque actions. "
        f"Each sequence has 0 to {r['max_len']} integer IDs, each from 0 to {r['n_actions'] - 1} "
        "inclusive. Explore diverse orders. Return ONLY a JSON array of arrays of integers.\n"
        f"Already excluded: {json.dumps(r['forbid_prefixes'])}\n"
        f"Observed history: {json.dumps(r['history_summary'])}"
    )


def _worker(key, seed, local, parent):
    # Linux PR_SET_PDEATHSIG. Check the fork-to-prctl race before allocating the shell.
    if sys.platform == "linux":
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
            raise RuntimeError("tutor parent lost or death signal unavailable")
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.random.default_generator.manual_seed(seed)
    pin = SHELL_REGISTRY[key]
    kwargs = dict(revision=pin["revision"], local_files_only=local, trust_remote_code=False)
    tok = AutoTokenizer.from_pretrained(pin["repo_id"], **kwargs)
    model = (
        AutoModelForCausalLM.from_pretrained(
            pin["repo_id"], **kwargs, dtype=torch.float32, use_safetensors=True
        )
        .eval()
        .requires_grad_(False)
    )

    def digest():
        sha = hashlib.sha256()
        for p in model.parameters():
            sha.update(p.detach().contiguous().reshape(-1).view(torch.uint8).numpy())
        return sha.hexdigest()

    def reply(**data):
        print(json.dumps(data), file=sys.__stdout__, flush=True)

    reply(weight_digest=digest())
    for line in sys.stdin:
        r = json.loads(line)
        if r["op"] == "SHUTDOWN":
            return
        if r["op"] == "DIGEST":
            reply(weight_digest=digest())
            continue
        if r["op"] != "PROPOSE":
            raise ValueError("unknown worker operation")
        text = tok.apply_chat_template(
            [{"role": "user", "content": _prompt(r)}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        encoded = tok(text, add_special_tokens=False, return_tensors="pt")
        with torch.inference_mode():
            output = model.generate(
                **encoded, max_new_tokens=160, do_sample=False, pad_token_id=tok.eos_token_id
            )
        ids = output[0, encoded["input_ids"].shape[1] :]
        reply(raw_text=tok.decode(ids, skip_special_tokens=True), generated_tokens=len(ids))


if __name__ == "__main__" and sys.argv[1:2] == ["--worker"]:
    with redirect_stdout(sys.stderr):
        _worker(sys.argv[2], int(sys.argv[3]), bool(int(sys.argv[4])), int(sys.argv[5]))
