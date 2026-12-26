# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Substrate-minted OS-boundary mechanical witnesses (Step 2 — zero tool allowlists).

Instead of hardcoding a static list of tool names ("only run_shell / write_any_file
count as witnessed"), mechanical witnessing lives at the physical OS boundary:
- ProcessChannelWitness: minted strictly from a real OS subprocess result or timeout.
- FileTransitionWitness: minted strictly after an atomic/verified filesystem write
  with validated 64-hex SHA-256 content hashes.

Any permitted action — existing (run_shell, write_any_file, workshop_exec,
workshop_write) or future capabilities Maez acquires — that crosses a real OS
process or filesystem boundary carries a sealed witness automatically. Plain string
returns, handler refusals, and non-process Python exceptions carry no sealed witness
and remain attempt_only.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
import re
import subprocess
from typing import Any

_SUBSTRATE_SEAL = object()
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
# Pin real stdlib types at import time so monkeypatching subprocess.Popen/run
# in test wrappers neither breaks isinstance() nor allows type spoofing.
_REAL_COMPLETED_PROCESS = subprocess.CompletedProcess
_REAL_POPEN = subprocess.Popen
_REAL_TIMEOUT_EXPIRED = subprocess.TimeoutExpired


def _validate_sha256(value: Any, *, allow_none: bool = False) -> str | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError("post_sha256 must be a 64-char lowercase hex SHA-256 digest")
    if not isinstance(value, str):
        raise ValueError("SHA-256 digest must be a lowercase hex string")
    digest = value.strip().lower()
    if not _SHA256_HEX_RE.match(digest):
        raise ValueError(f"Invalid SHA-256 digest (expected 64 lowercase hex chars): {value!r}")
    return digest


@dataclass(frozen=True)
class ProcessChannelWitness:
    """Sealed mechanical witness of a real OS subprocess execution or timeout."""

    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    substrate: str = "os_process"
    _seal: object = field(default=None, repr=False, compare=False)

    @classmethod
    def from_completed_process(
        cls,
        cp: subprocess.CompletedProcess,
        *,
        substrate: str = "subprocess.run",
    ) -> "ProcessChannelWitness":
        if not isinstance(cp, _REAL_COMPLETED_PROCESS):
            raise TypeError("from_completed_process requires a subprocess.CompletedProcess")
        stdout = cp.stdout.decode("utf-8", errors="replace") if isinstance(cp.stdout, (bytes, bytearray)) else str(cp.stdout or "")
        stderr = cp.stderr.decode("utf-8", errors="replace") if isinstance(cp.stderr, (bytes, bytearray)) else str(cp.stderr or "")
        return cls(
            returncode=int(cp.returncode),
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
            substrate=str(substrate or "subprocess.run"),
            _seal=_SUBSTRATE_SEAL,
        )

    @classmethod
    def from_popen(
        cls,
        proc: subprocess.Popen,
        *,
        stdout: str,
        stderr: str,
        timed_out: bool = False,
        substrate: str = "subprocess.popen",
    ) -> "ProcessChannelWitness":
        if not isinstance(proc, _REAL_POPEN):
            raise TypeError("from_popen requires a subprocess.Popen")
        if timed_out:
            return cls(
                returncode=None,
                stdout=str(stdout or ""),
                stderr=str(stderr or ""),
                timed_out=True,
                substrate=str(substrate or "subprocess.popen"),
                _seal=_SUBSTRATE_SEAL,
            )
        if proc.returncode is None:
            raise ValueError("Cannot mint ProcessChannelWitness before Popen has terminated")
        return cls(
            returncode=int(proc.returncode),
            stdout=str(stdout or ""),
            stderr=str(stderr or ""),
            timed_out=False,
            substrate=str(substrate or "subprocess.popen"),
            _seal=_SUBSTRATE_SEAL,
        )

    @classmethod
    def from_timeout(
        cls,
        exc: subprocess.TimeoutExpired,
        *,
        stdout: str = "",
        stderr: str = "",
        substrate: str = "subprocess.timeout",
    ) -> "ProcessChannelWitness":
        if not isinstance(exc, _REAL_TIMEOUT_EXPIRED):
            raise TypeError("from_timeout requires a subprocess.TimeoutExpired")
        return cls(
            returncode=None,
            stdout=str(stdout or ""),
            stderr=str(stderr or ""),
            timed_out=True,
            substrate=str(substrate or "subprocess.timeout"),
            _seal=_SUBSTRATE_SEAL,
        )

    def to_channel_dict(self) -> dict[str, Any] | None:
        """Convert to execution-receipt-v1 channel dict, or None on timeout (no exit code)."""
        if self.timed_out or self.returncode is None:
            return None
        return {
            "returncode": int(self.returncode),
            "stdout": self.stdout,
            "stderr": self.stderr,
        }

    def get(self, key: str, default: Any = None) -> Any:
        d = self.to_channel_dict()
        if d is None:
            return default
        return d.get(key, default)

    def __getitem__(self, key: str) -> Any:
        d = self.to_channel_dict()
        if d is None:
            raise KeyError(key)
        return d[key]


_FILE_ISSUES: ContextVar[dict[int, FileTransitionWitness] | None] = ContextVar(
    "file_witness_issues", default=None,
)


@contextmanager
def file_witness_scope():
    """Keep only this invocation's actual mint objects until receipt settlement.

    Object identity separates fresh identical writes from copied or cached
    results. Nested handlers get independent scopes, even with the same root.
    """
    issued = {}
    token = _FILE_ISSUES.set(issued)
    try:
        yield issued
    finally:
        _FILE_ISSUES.reset(token)


@dataclass(frozen=True)
class FileTransitionWitness:
    """Sealed mechanical witness of a completed OS file write with pre/post SHA-256."""

    target_path: str
    pre_sha256: str | None
    post_sha256: str
    substrate: str = "os_file_write"
    _seal: object = field(default=None, repr=False, compare=False)

    @classmethod
    def mint(
        cls,
        *,
        target_path: str | Path,
        pre_sha256: str | None,
        post_sha256: str,
        substrate: str = "os_file_write",
    ) -> "FileTransitionWitness":
        path_s = str(target_path or "").strip()
        if not path_s:
            raise ValueError("target_path must be non-empty")
        pre = _validate_sha256(pre_sha256, allow_none=True)
        post = _validate_sha256(post_sha256, allow_none=False)
        assert post is not None
        minted = cls(
            target_path=path_s,
            pre_sha256=pre,
            post_sha256=post,
            substrate=str(substrate or "os_file_write"),
            _seal=_SUBSTRATE_SEAL,
        )
        issued = _FILE_ISSUES.get()
        if issued is not None:
            issued[id(minted)] = minted
        return minted

    def to_receipt_dict(self) -> dict[str, Any]:
        return {
            "target_path": self.target_path,
            "pre_sha256": self.pre_sha256,
            "post_sha256": self.post_sha256,
        }

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_receipt_dict().get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.to_receipt_dict()[key]


def is_sealed_process_witness(obj: Any) -> bool:
    return isinstance(obj, ProcessChannelWitness) and obj._seal is _SUBSTRATE_SEAL


def is_sealed_file_witness(obj: Any) -> bool:
    return isinstance(obj, FileTransitionWitness) and obj._seal is _SUBSTRATE_SEAL


def unwrap_channel(obj: Any) -> dict[str, Any] | None:
    """Extract an execution-receipt-v1 channel dict strictly from a sealed OS process witness.

    Plain dicts are always rejected so handlers cannot spoof OS-boundary
    standing without crossing the process substrate.
    """
    if is_sealed_process_witness(obj):
        return obj.to_channel_dict()
    return None


def unwrap_state_transition(obj: Any, *, issued: dict[int, FileTransitionWitness] | None = None) -> dict[str, Any] | None:
    """Consume the exact sealed file result once, before the receipt append."""
    if is_sealed_file_witness(obj) and issued is not None and issued.pop(id(obj), None) is obj:
        return obj.to_receipt_dict()
    return None


class ProcessExecutionError(RuntimeError):
    """RuntimeError carrying a sealed OS ProcessChannelWitness on non-zero exit or timeout."""

    def __init__(
        self,
        message: str,
        *,
        channel: ProcessChannelWitness | None = None,
        timed_out: bool = False,
    ) -> None:
        if channel is not None and not is_sealed_process_witness(channel):
            raise TypeError("ProcessExecutionError.channel must be a sealed ProcessChannelWitness")
        self.channel = channel
        self.timed_out = bool(timed_out or (channel.timed_out if channel is not None else False))
        super().__init__(message)
