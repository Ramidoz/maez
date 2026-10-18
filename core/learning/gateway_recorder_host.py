"""Separate owner opt-in; absent config imports/starts no recorder.

Generation qualification is intentionally UNKNOWN: the native stream factory
selects its backend later, and no pre-entry receiving-generation witness exists.
A manifest/model alias cannot replace that missing source. No env/history scan.
"""

import hashlib
import json
import math
import os
import re
from pathlib import Path
import stat
import time

AUTHORITY_PATH = Path("/home/rohit/maez-gateway-capability-001/OWNER_CONFIG.json")
POLICY = "BOUNDED_OWNED_SIGTERM_NO_SIGKILL_V1"


def trusted_generation():
    """UNKNOWN until a separately reviewed native receiving-source is installed.

    Never derive this from owner config, model output, endpoint secrets or a
    model alias. Tests mock this source explicitly; that is not live readiness.
    """
    return None


def _current_generation():
    try:
        value = trusted_generation()
        return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) else None
    except Exception:
        return None


def validate_scope(scope, root):
    keys = {
        "schema",
        "enabled",
        "journal_path",
        "issued_at",
        "not_after",
        "issued_mono",
        "deadline_mono",
        "ttl_seconds",
        "max_opportunities",
        "cleanup_policy",
        "unreaped_orphan_risk_accepted",
        "authority_sha256",
    }
    if (
        not isinstance(scope, dict)
        or set(scope) != keys
        or scope["schema"] != "gateway_capability_owner.v1"
        or scope["enabled"] is not True
        or scope["journal_path"] != str(root / "journal.jsonl")
        or scope["cleanup_policy"] != POLICY
        or scope["unreaped_orphan_risk_accepted"] is not True
        or type(scope["ttl_seconds"]) is not int
        or not 1 <= scope["ttl_seconds"] <= 900
        or type(scope["max_opportunities"]) is not int
        or not 1 <= scope["max_opportunities"] <= 32
        or any(
            type(scope[k]) not in (float, int) or not math.isfinite(scope[k])
            for k in ("issued_at", "not_after", "issued_mono", "deadline_mono")
        )
        or not scope["issued_at"] <= time.time() < scope["not_after"]
        or not scope["issued_mono"] <= time.monotonic() < scope["deadline_mono"]
        or not 0 < scope["not_after"] - scope["issued_at"] <= scope["ttl_seconds"]
        or not 0 < scope["deadline_mono"] - scope["issued_mono"] <= scope["ttl_seconds"]
    ):
        raise ValueError("new finite owner scope required")


def read_scope_from(path):
    if path.name != "OWNER_CONFIG.json" or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("authority path")
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise ValueError("owner directory")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        meta = os.fstat(fd)
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_uid != os.getuid()
            or meta.st_nlink != 1
            or stat.S_IMODE(meta.st_mode) != 0o600
            or not 0 < meta.st_size <= 4096
        ):
            raise ValueError("owner config")
        raw = os.read(fd, 4097)
        if len(raw) != meta.st_size:
            raise ValueError("changing config")
        scope = json.loads(raw)
        if "authority_sha256" in scope:
            raise ValueError("authority digest is source-derived")
        scope["authority_sha256"] = hashlib.sha256(raw).hexdigest()
        validate_scope(scope, path.parent)
        return scope
    finally:
        os.close(fd)


def read_scope():
    return read_scope_from(AUTHORITY_PATH)


class Host:
    """No decision/permission authority. Runtime generation loss stops admission."""

    def __init__(self, recorder, generation, gateway):
        self.recorder, self.generation, self.gateway = recorder, generation, gateway
        self.closed = False

    def submit(self, gateway, factory, *, purpose=None):
        if self.closed or _current_generation() != self.generation:
            self.recorder.fail("GENERATION_UNKNOWN_OR_CHANGED")
            from core.routing.brain_gateway import current_purpose

            return gateway.submit(
                purpose=purpose if purpose is not None else current_purpose(),
                run_streaming_fn=factory,
            )
        return self.recorder.submit(gateway, factory, purpose=purpose)

    def service(self):
        if self.closed:
            self.recorder.close(timeout=0)  # WNOHANG only after first cleanup; no new signal
            return
        if (
            _current_generation() != self.generation
            or not self.recorder.active()
            or self.recorder.failed
        ):
            self.close()
            return
        self.recorder.service()
        if self.recorder.initialized:
            for stage in ("first", "retry"):
                if not self.recorder.busy:
                    self.recorder.prepare(stage)

    def packet(self, stage):
        if self.closed or _current_generation() != self.generation:
            return ""
        return self.recorder.packet(stage)

    def close(self):
        self.closed = True
        if getattr(self.gateway, "technical_recorder", None) is self:
            self.gateway.technical_recorder = None
        return self.recorder.close(timeout=0.1)


def bind_if_authorized(daemon):
    if not os.path.lexists(AUTHORITY_PATH):
        return "OFF"
    recorder = None
    try:
        scope = read_scope()
        generation = _current_generation()
        if generation is None:
            return "BLOCKED_GENERATION"
        from core.routing.brain_gateway import GATEWAY

        if (
            getattr(daemon, "_gateway_recorder", None) is not None
            or getattr(GATEWAY, "technical_recorder", None) is not None
        ):
            return "REFUSED_EXISTING_OBSERVER"
        if os.path.lexists(Path(scope["journal_path"])):
            return "REFUSED_EXISTING_JOURNAL"  # no history discovery/renewal
        from core.learning.gateway_recorder import Recorder

        recorder = Recorder(scope, generation)
        host = Host(recorder, generation, GATEWAY)
        daemon._gateway_recorder = host
        GATEWAY.technical_recorder = host
        return "STARTING_UNVERIFIED"  # PID/startup is not a successful binding
    except Exception:
        if recorder is not None:
            recorder.close(timeout=0.1)
        return "REFUSED"
