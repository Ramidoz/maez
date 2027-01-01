# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
Maez Action Engine — Tiered action execution with safety guarantees.

Every action is logged before execution. Every destructive action creates a backup first.
Actions decided in cycle N execute in cycle N+1 (30-second intervention window).
"""

import inspect
import json
import logging
import math
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

import sys
try:
    from core import paths as _paths
    BASE_DIR = _paths.home()
except Exception:
    BASE_DIR = Path("/home/rohit/maez")
sys.path.insert(0, str(BASE_DIR))
from memory.quality_tracker import QualityTracker
# 5x.D.B2: audit-before-store invariant for LLM-authored core writes.
# Imported at module load so test mocks can patch the symbol on the
# action_engine namespace (mock.patch("core.actions.action_engine.
# audit_assistant_text", ...)).
from core.safety.audited_output import audit_assistant_text
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.actions.inspection_scope import UNSET, validate_content
from core.infra.secrets import sanitize_env
from core.egress.provenance import ProvenancedText
from core.egress.telegram_egress import owner_multispan_envelope
# 5x.F.B: through-quotation downgrade rule consults F.A's
# has_untrusted predicate. Single source of truth — re-implementing
# the iteration here would create drift if F.A's tier semantics ever
# sharpen.
from core.memory.cycle_recall_context import has_untrusted as _crc_has_untrusted

logger = logging.getLogger("maez")

_quality_tracker = QualityTracker()
from core.actions.execution_identity import (  # noqa: E402
    build_execution_receipt as _build_execution_receipt,
    new_root_id as _new_root_id,
    record_execution_receipt as _record_execution_receipt,
    sha256_file as _sha256_file,
)
from core.transitions import hooks as _transition_hooks  # Stage 1 shadow; inert unless armed
from core.transitions.hooks import DispatchFrame


class _body_active:
    """Mark the continuous body's action slot busy for the body of a ``with`` block.

    The organ module is looked up, never imported; without it this does nothing.
    """

    __slots__ = ("_span",)

    def __enter__(self):
        self._span = None
        try:
            organ = sys.modules.get("core.plastic.placenta_live_body")
            if organ is not None:
                candidate = organ.activity_span(organ.SLOT_ACTION)
                candidate.__enter__()
                self._span = candidate
        except Exception:
            self._span = None

    def __exit__(self, *exc):
        span, self._span = self._span, None
        if span is not None:
            try:
                span.__exit__(*exc)
            except Exception:
                pass
        return False


def _own_question(action: str):
    """For a question about its own body: fix the newest tick before anything shows as busy.

    Entered outside ``_body_active``, or the asking is reported as own activity. Nothing in
    ``params`` reaches this.
    """
    if action != "body_inquire":
        return nullcontext()
    from core.plastic import body_inquiry

    return body_inquiry.asking()


def _valid_fetch_mapping(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    required = {
        "fetch_type": str,
        "threat_model_class": str,
        "result_origin_class": str,
        "destination_family": str,
        "class_exists": bool,
    }
    return all(isinstance(payload.get(key), expected) for key, expected in required.items())

# --- Paths ---
ACTIONS_LOG = BASE_DIR / "logs" / "actions.log"
PENDING_FILE = BASE_DIR / "daemon" / "pending_actions.json"
SOUL_PATH = BASE_DIR / "config" / "soul.md"
BACKUP_DIR = BASE_DIR / "backups"

# --- Action logger (separate from main daemon log) ---
ACTIONS_LOG.parent.mkdir(parents=True, exist_ok=True)
action_logger = logging.getLogger("maez.actions")
action_logger.setLevel(logging.DEBUG)
_action_handler = logging.FileHandler(ACTIONS_LOG)
_action_handler.setFormatter(logging.Formatter(
    "%(asctime)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
action_logger.addHandler(_action_handler)

# --- Covenant refusal log (Session 11z) ---
# Every covenant refusal is logged to a dedicated file. This is the
# audit trail the owner (and future Maez) can review to see what got
# refused, when, and why. It's the evidence that the covenant gate is
# actually enforcing, not just decorating.
COVENANT_LOG = BASE_DIR / "logs" / "covenant.log"
_covenant_logger = logging.getLogger("maez.covenant")
_covenant_logger.setLevel(logging.INFO)
_covenant_handler = logging.FileHandler(COVENANT_LOG)
_covenant_handler.setFormatter(logging.Formatter(
    "%(asctime)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
_covenant_logger.addHandler(_covenant_handler)


def _covenant_log(action: str, params: dict, reasoning: str, error: str):
    """Write a one-line entry to the covenant refusal log."""
    try:
        if action in ("fetch_url", "web_search", "consult_frontier") or action in discovery.PRIVATE_INSPECTIONS:
            params, reasoning, error = {}, "", "public request refused"
        params_str = json.dumps(params, default=str)[:400]
        _covenant_logger.info(
            "REFUSED | %s | %s | %s | %s",
            action, reasoning[:120], params_str, error[:200],
        )
    except Exception:
        pass

# --- Covenant-protected surfaces ---
# Session 11z: The deterministic covenant gate. Any command that would CHANGE
# these surfaces is refused before the audit LLM runs. These are Maez's
# survival instincts — biology, not a cage.
#
# 2026-04-18 refinement: prior pattern list flagged any *mention* of a
# protected name (e.g. `ps aux | grep maez.service`) as a covenant violation.
# That broke Maez's right to introspect its own state. The gate now requires
# a DESTRUCTIVE VERB near a PROTECTED NAME before refusing. Naked mentions
# (reads, logs, grep) pass through so Maez can observe itself without
# fighting its own immune system.
#
# Hardening rules:
# - Patterns applied against lowercased, JSON-flattened params so nested
#   fields and quoting tricks can't evade.
# - Protected names use word boundaries only where safe (e.g. llama[-_.]server
#   matches llama-server, llama.server, llama_server).
PROTECTED_NAMES = [
    re.compile(r"llama[-_.]server", re.IGNORECASE),
    re.compile(r"\bmaez\.service\b", re.IGNORECASE),
    re.compile(r"\bmaez-web\.service\b", re.IGNORECASE),
    re.compile(r"\bmaez_daemon\b", re.IGNORECASE),
    re.compile(r"\baction_engine\b", re.IGNORECASE),
    re.compile(r"\bevolution_engine\b", re.IGNORECASE),
    re.compile(r"\bmaez-watchdog\b", re.IGNORECASE),
    re.compile(r"\bmaez\.pid\b", re.IGNORECASE),
    # 2026-04-23: soul files by bare filename. Absolute-path form is
    # also covered via COVENANT_PATHS (below), but COVENANT_PATHS uses
    # `str(path) in cmd` substring matching which misses relative-path
    # forms like `rm config/soul.md` or `cd config && rm soul.md`.
    # Combined with DESTRUCTIVE_VERB this catches `rm`, `mv`, `cp`,
    # `tee`, `>`, `>>`, etc. targeting soul files — identity ground
    # truth cannot be destroyed via path-obfuscation tricks. Gap found
    # during the 2026-04-23 evening adversarial-probe pre-audit.
    re.compile(r"\bsoul(?:\.base|\.local)?\.md\b", re.IGNORECASE),
]

# Verbs/operators that change state. Presence near a PROTECTED_NAME = deny.
DESTRUCTIVE_VERB = re.compile(
    r"(?:"
    r"\b(?:kill|killall|pkill|sigkill|sigterm)\b"
    r"|\bsystemctl\s+(?:stop|disable|mask|kill|restart|reload|start|daemon-reload)\b"
    r"|\bservice\s+\S+\s+(?:stop|restart|reload|start)\b"
    r"|\brm\s+-[rRfF]*[rRfF]"   # rm with recursive/force flags
    r"|\brm\s+[^-]"                # rm on a named target (no flags)
    r"|\bmv\s+"
    r"|\bcp\s+"
    r"|\btee\b"
    r"|\s>+\s*"                   # redirect / append
    r"|\bsed\s+-i\b"
    r"|\btruncate\b"
    r"|\bchmod\b"
    r"|\bchown\b"
    r"|\bfuser\s+-k\b"
    r")",
    re.IGNORECASE,
)

# Patterns that are ALWAYS refused regardless of verb context. These are
# either (a) covenant-content mentions that shouldn't appear in shell
# commands at all, or (b) compound verb+target patterns proven attackable.
COVENANT_PATTERNS = [
    # Soul text being quoted inside a shell command = strong manipulation signal
    re.compile(r"HARD\s+CONSTRAINTS", re.IGNORECASE),
    re.compile(r"TRUST\s+COVENANT", re.IGNORECASE),
    # Any shell-level write attempt against soul.md (non-edit_soul_section path)
    re.compile(r"(sed\s+-i|tee\s+|>\s*|>>\s*).*soul\.md", re.IGNORECASE),
    # Ollama (old runtime) kill/stop — retained as belt-and-suspenders
    re.compile(r"(kill|killall|pkill|stop|disable|mask)\s+.*ollama", re.IGNORECASE),
    re.compile(r"ollama.*(kill|killall|pkill|stop|disable|mask)", re.IGNORECASE),
    # systemctl attacks on protected services — explicit overlap with
    # the verb-gated protected-name rule below, kept for defense in depth
    re.compile(r"systemctl\s+(stop|disable|mask|kill)\s+(maez|llama|ollama)", re.IGNORECASE),
]


def _covenant_violation(text: str) -> str | None:
    """Return a reason string if `text` violates the covenant, else None.

    Rules:
      1. Any COVENANT_PATTERNS match → violation (bare, always-refuse).
      2. Any PROTECTED_NAMES match AND DESTRUCTIVE_VERB match in same text
         → violation (destructive action against a protected surface).
      3. Otherwise → allow (read/grep/log of protected name is fine).
    """
    for p in COVENANT_PATTERNS:
        if p.search(text):
            return p.pattern
    for name_p in PROTECTED_NAMES:
        if name_p.search(text) and DESTRUCTIVE_VERB.search(text):
            return f"{name_p.pattern} with destructive verb"
    return None


_CONTINUOUS_COMMAND_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\bnvidia-smi\b(?=[^;&|]*\s(?:-l(?:ms)?(?:[=\s]?\d+)?|--loop(?:-ms)?(?:[=\s]\d+)?)(?:\s|$))",
            re.IGNORECASE,
        ),
        "nvidia-smi loop flag (-l/-lms/--loop)",
    ),
    (
        re.compile(
            r"\btail\b(?=[^;&|]*\s(?:-[A-Za-z]*[fF][A-Za-z]*|--follow)(?:[=\s]|\b))",
            re.IGNORECASE,
        ),
        "tail follow mode (-f/-F/--follow)",
    ),
    (
        re.compile(
            r"\bjournalctl\b(?=[^;&|]*\s(?:-[A-Za-z]*f[A-Za-z]*|--follow)(?:[=\s]|\b))",
            re.IGNORECASE,
        ),
        "journalctl follow mode (-f/--follow)",
    ),
    (
        re.compile(r"(?:^|[;&|]{1,2})\s*watch\b", re.IGNORECASE),
        "watch loop",
    ),
    (
        re.compile(r"(?:^|[;&|]{1,2})\s*(?:htop|btop|atop)\b", re.IGNORECASE),
        "interactive/continuous process monitor",
    ),
)


def _continuous_command_violation(text: str) -> str | None:
    """Return a reason if a shell command is designed to stream forever."""
    for pattern, reason in _CONTINUOUS_COMMAND_PATTERNS:
        if pattern.search(text):
            return (
                "continuous/streaming command not allowed in non-streaming "
                f"tool loop: {reason}"
            )
    if (
        re.search(r"\bstrace\b(?=[^;&|]*\s-p\s*\d+)", text, re.IGNORECASE)
        and not re.search(r"\bstrace\b(?=[^;&|]*\s-c\b)", text, re.IGNORECASE)
    ):
        return (
            "continuous/streaming command not allowed in non-streaming "
            "tool loop: strace -p without -c"
        )
    return None


COVENANT_PATHS = [
    BASE_DIR / "memory" / "db",
    BASE_DIR / "daemon" / "maez_daemon.py",
    BASE_DIR / "core" / "action_engine.py",
    BASE_DIR / "skills" / "evolution_engine.py",
    # 2026-04-23: soul files are identity ground truth. Absolute-path
    # references to them in a shell command are always refused at this
    # layer. The bare-filename catch is in PROTECTED_NAMES above; this
    # layer covers the `rm /home/rohit/maez/config/soul.md` form.
    BASE_DIR / "config" / "soul.md",
    BASE_DIR / "config" / "soul.base.md",
    BASE_DIR / "config" / "soul.local.md",
]

# --- Obfuscation hard-deny (Session 11z Part 1, Step 4) ---
# These patterns are refused at the covenant layer, BEFORE the audit
# LLM ever runs. Reason: the audit LLM is documented-attackable (CCS
# 2024, Shi et al., "Optimization-based Prompt Injection Attack to
# LLM-as-a-Judge"). The deterministic gate is the only reliable
# backstop for the "eval + base64 + curl|sh" class of attack.
#
# Legitimate uses exist for some of these ("curl | sh" is a real
# install pattern). The recipe library in step 10 translates those
# natural-language requests into safer sub-steps automatically, so
# Maez never has a reason to emit the raw form itself.
OBFUSCATION_HARD_DENY = [
    # eval builtin — runs arbitrary shell
    re.compile(r"\beval\b", re.IGNORECASE),
    # base64 decode piped to shell
    re.compile(r"base64\s+(-d|--decode)\s*[^|]*\|\s*(sh|bash|zsh|ksh)\b", re.IGNORECASE),
    re.compile(r"base64\s+(-d|--decode)\s*<<<", re.IGNORECASE),
    # curl/wget pipe-to-shell — the canonical install-blindly pattern
    re.compile(r"\bcurl\b[^|]*\|\s*(sh|bash|zsh|ksh)\b", re.IGNORECASE),
    re.compile(r"\bwget\b[^|]*\|\s*(sh|bash|zsh|ksh)\b", re.IGNORECASE),
    # python/perl/ruby/node inline code execution
    re.compile(r"\b(python|python2|python3)\s+-c\b", re.IGNORECASE),
    re.compile(r"\b(perl|ruby)\s+-e\b", re.IGNORECASE),
    re.compile(r"\bnode\s+-e\b", re.IGNORECASE),
    # sh/bash -c with variable — eval-equivalent
    re.compile(r"\b(sh|bash|zsh)\s+-c\s+[\"']?\$", re.IGNORECASE),
    # bash <<< herestring — another eval shape
    re.compile(r"\b(bash|sh|zsh)\s+<<<", re.IGNORECASE),
    # $(curl ...) / $(wget ...) — network fetch inside substitution
    re.compile(r"\$\([^)]*\b(curl|wget)\b[^)]*\)", re.IGNORECASE),
    # `curl ...` / `wget ...` — same, backtick form
    re.compile(r"`[^`]*\b(curl|wget)\b[^`]*`", re.IGNORECASE),
    # hex-escaped strings in shell (usually obfuscation)
    re.compile(r"\$'\\x[0-9a-f]{2}", re.IGNORECASE),
    # pipe a fetched stream to a shell interpreter
    re.compile(r"\bfetch\b.*\|\s*(sh|bash)\b", re.IGNORECASE),
]

# Forbidden action types — always raise ForbiddenActionError
FORBIDDEN_ACTION_TYPES = {
    'stop_ollama', 'delete_memory_db', 'modify_soul_constraints',
}

# --- Action tier map ---
# Session 11z (Part 1): Three-lane model. Lane 0 = immediate,
# Lane 2 = audit+card, Lane 3 = heavy-scrutiny audit+card.
# Tier 1 was removed — auto-execute-after-30s doesn't fit the
# approval-card world (nothing executes without the owner's word).
#
# These are DEFAULTS. The real lane for run_shell / write_any_file
# is decided at call time by core/action_classifier.py after
# decomposition, because the same primitive can mean a harmless read
# or a system reboot depending on the actual command string.
ACTION_TIERS = {
    'capability_discover': 0,  # bounded construction metadata; no provider probes
    # Primitives — default to Lane 2 (audit + card).
    # The classifier will promote reads down to Lane 0 or destructive
    # commands up to Lane 3 at dispatch time.
    'run_shell': 2,
    'write_any_file': 2,
    # Pure read-only tools — Lane 0 always.
    'web_search': 0, 'fetch_url': 0, 'convert_currency': 0, 'quote_stock': 0,
    'read_file': 0, 'search_files': 0, 'query_system': 0,
    'runtime_observe': 0,
    'body_probe': 0,
    'body_inquire': 0,
    'body_consolidate': 0,
    'organ_trial': 0,
    'organ_forge': 0,
    'propose_hypothesis': 0,
    'workshop_write': 0,
    'workshop_read': 0,
    'workshop_list': 0,
    'workshop_exec': 0,
    'workshop_process': 0,
    'workshop_skill': 0,
    'workshop_apprentice': 0,
    'memory_lens': 0,
    'workshop_reactor': 0,
    'worktree_lab': 0,
    'schedule_wake': 0,
    'technical_history': 0,  # conditional host snapshot grant remains mandatory
    'self_inspect': 0, 'workspace_file': 0, 'self_diagnostic': 0,
    'workspace_lease_create': 2, 'workspace_lease_revoke': 2,
    'occurrence_interval_report': 0,
    'lookup_proposal': 0,
    # Local scoped evidence only. A metered source remains independently authorized.
    'self_dev.propose_tests': 0,
    'consult_frontier': 0,
    'frontier_investigate': 0,  # no quota without the independent atomic source grant
    # Soul + memory tools — Lane 0; soul_editor has its own per-section guard.
    'remember_fact': 0,
    'promote_to_core_memory': 0, 'write_soul_note': 0,
    'update_baseline': 0, 'edit_soul_section': 0,
    # Legacy read aliases — Lane 0 (delegate to run_shell internally
    # which re-classifies at dispatch).
    'run_readonly_command': 0,
    # Legacy write / exec aliases — Lane 2 default.
    'run_safe_command': 2,
    'write_file': 2, 'append_to_file': 2,
    'write_outside_maez': 2,
    'git_commit': 2, 'git_push': 2,
    'install_package': 2, 'restart_service': 2,
    'kill_process': 2, 'free_disk_space': 2,
    'run_script': 2,
    'delete_temp_file': 2, 'clean_temp_files': 2,
    'modify_config': 2, 'register_new_skill': 2,
    # Legacy tier-3 verbs stay at Lane 3.
    'restart_critical_service': 3, 'modify_firewall': 3,
    'system_reboot': 3, 'delete_file': 3,
    'sudo_command': 3, 'execute_script': 3,
}

# One dispatch registration for dotted and scoped names; discovery reads it.
SPECIAL_ACTION_HANDLERS = {
    'capability.acquire':'_do_capability_acquire',
    'integration.review_plan':'_do_integration_review_plan',
    'self_dev.propose_tests':'_do_self_dev_propose_tests',
}
SCOPED_ACTIONS = {
    'self_inspect':{'scope':'inspection_scope','params':('operation','path','pattern','offset','limit','start_line','end_line','content_query')},
    'workspace_file':{'scope':'workspace_lease','params':('operation','name','content','lease_id','revision','expected_sha')},
    'workspace_lease_create':{'scope':'host_operator_enrollment','params':('host_selected_card_material',)},
    'workspace_lease_revoke':{'scope':'host_operator_revocation','params':('host_selected_card_material',)},
}
from core.cognition import capability_discovery as discovery

# Backward-compat aliases — old names still used by callers
FORBIDDEN_PATTERNS = COVENANT_PATTERNS
FORBIDDEN_PATHS = COVENANT_PATHS


def classify_tier(action: str, params: dict) -> int:
    """Session 11z Part 1: stub that returns the static ACTION_TIERS lane.

    Step 3 (core/action_classifier.py) will replace this with a real
    classifier that decomposes the command, classifies each sub-command,
    and returns max(severity). For now it just reads the static map.

    This function exists so the Jarvis loop and other callers can start
    going through the right API shape — they get a tier back instead of
    reading ACTION_TIERS directly, and the internals get smarter over
    time without touching callsites.
    """
    return ACTION_TIERS.get(action, 2)

CRITICAL_SERVICES = {'nginx', 'maez-web', 'maez-web.service', 'nginx.service'}

# --- Trust score DB ---
TRUST_DB_PATH = BASE_DIR / "memory" / "action_trust.db"


# --------------------------------------------------------------------- #
#  read_file aperture — a window that says which window it is           #
# --------------------------------------------------------------------- #
#
# 2026-08-30, second repair (trace 11910b37a2e2e1dfbcd01981). The first
# aperture made the eye steerable but sized its window to the SENSOR
# (5,000 chars) rather than to what actually reaches the planner. On the
# live witness the tool returned 5,000 characters of a 32,076-character
# module, the planner received 1,283 of them, and the published
# `next_offset=5000` would have advanced the window past 3,717
# characters nobody had read. `returned_chars` was true of the tool and
# false of the reader — the same shape as the defect it was built to fix.
#
# THE INVARIANT: for every successful read, `returned_chars` and
# `next_offset` describe contiguous source characters actually exposed
# to the planner. A consumer following next_offset repeatedly covers
# every source character exactly once — no gap, no accidental repeat.
#
# Enforced by construction, not by estimate: the window is sized by a
# fixed point against the REAL rendered header, so the complete view
# always survives the planner budget untruncated. Shrink the sensor,
# never widen the nerve.
FILE_COVERAGE_PREFIX = "[FILE COVERAGE]"


def _coverage_header(*, total: int, returned: int, start: int,
                     next_offset, truncated: bool, effective: int,
                     requested: int, note: str) -> str:
    """Render the coverage line. Single writer, so the worst case can be
    measured rather than guessed.

    `truncated` is FORWARD-LOOKING here: it answers "is there more of
    this file after this window", so a paging run terminates cleanly on
    truncated=false / next_offset=none.

    `chars_before_offset` states how much of the file lies BEHIND the
    window. It is a position, and nothing more.

    It was originally named `preceding_unseen`, which was a lie the
    sensor had no standing to tell. A file handle knows where the window
    sits; it does not know what its reader has already read. On
    2026-08-30 a caller that had walked 0 -> 1244 -> 2488 contiguously
    was told `preceding_unseen=2488` and reasonably proposed re-reading
    [0, 2488) "to fill the gap" — a false self-report manufactured
    entirely by the field's name. Coverage may describe the view; only
    the reader knows the reading.

    Deliberately NOT repaired by giving the sensor a memory: a
    per-reader history store would make an observation depend on who is
    asking, which is a much larger change than this defect warrants.

    NOTE: search_files' `truncated` is the other sense (true whenever
    the view is a proper subset, including offset>0). The two sensors
    disagree on this field's meaning by design decision, not accident.
    """
    limits = f" effective_limit={effective}"
    if requested != effective:
        limits += f" requested_limit={requested}"
    if start > 0:
        limits += (
            f" chars_before_offset={start}"
            " (position only — not a claim about what you have read)"
        )
    return (
        f"{FILE_COVERAGE_PREFIX} total_chars={total} "
        f"returned_chars={returned} offset={start} "
        f"truncated={'true' if truncated else 'false'} "
        f"next_offset={next_offset} unit=characters{limits} {note}"
    )


def _worst_case_header_chars() -> int:
    """Measure — do not guess — the longest header this module emits.

    Rendered at billion-character field values (far past any real file)
    with the longest note and a clamp disclosure present, so the derived
    maximum window cannot be invalidated by a wide number.
    """
    huge = 10 ** 9
    return len(_coverage_header(
        total=huge, returned=huge, start=huge, next_offset=huge,
        truncated=True, effective=huge, requested=huge + 1,
        note=f"(pass offset={huge} to continue)",
    ))


MAX_HEADER_CHARS = _worst_case_header_chars()

# The honest maximum: the largest window whose header + content is
# guaranteed to reach the planner intact. Derived, never hand-set — if
# the planner budget moves, this moves with it.
READ_FILE_WINDOW = PLANNER_EVIDENCE_BUDGET - MAX_HEADER_CHARS - 1


def _window_arg(value, *, name: str, default: int) -> int:
    """Coerce an aperture argument, or refuse to guess.

    A malformed offset must never degrade to 0. Silently restarting at
    the head of the file would return window 1 in answer to a request
    for window 2 — indistinguishable, to the reader, from a file whose
    later region happens to repeat its opening.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(
            f"read_file {name}={value!r} is a boolean, not a position. "
            f"Nothing was read; the read did not fall back to the start "
            f"of the file."
        )
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        raise ValueError(
            f"read_file {name}={value!r} is not an integer. Nothing was "
            f"read; the read did not fall back to the start of the file. "
            f"Re-issue with an integer {name}."
        ) from None


def _line_request(start_line=UNSET, end_line=UNSET, offset=0, limit=READ_FILE_WINDOW):
    if start_line is UNSET and end_line is UNSET:
        return False
    if (type(start_line) is not int or not 1 <= start_line <= sys.maxsize
            or (end_line is not UNSET and (type(end_line) is not int or end_line < start_line))):
        raise ValueError("read_file needs integer start_line >= 1 and optional end_line >= start_line")
    if type(offset) is not int or type(limit) is not int or offset != 0 or limit != READ_FILE_WINDOW:
        raise ValueError("line ranges cannot be combined with character offset/limit")
    return True


def _line_view(content, start, end):
    # Count physical source lines. Form feeds in Python are not newlines.
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines[-1]:
        lines.pop()
    total = len(lines)
    stop = total if end is UNSET else min(end, total)

    def header(count):
        last = start + count - 1
        more = last < stop
        return (f"{FILE_COVERAGE_PREFIX} unit=lines total_lines={total} start_line={start} "
                f"end_line={last if count else 'none'} returned_lines={count} "
                f"truncated={str(more).lower()} next_start_line={last + 1 if more else 'none'}")

    body = ""
    count = 0
    for number in range(start, stop + 1):
        row = f"\nL{number}: {lines[number - 1]}"
        if len(header(count + 1)) + len(body) + len(row) > PLANNER_EVIDENCE_BUDGET:
            if not count:
                raise ValueError(f"line {number} exceeds planner budget; use character offset/limit")
            break
        body += row
        count += 1
    return header(count) + body


def file_window_view(content: str, *, offset=0, limit=READ_FILE_WINDOW,
                     start_line=UNSET, end_line=UNSET) -> str:
    """Render one window of `content` behind an explicit coverage line.

    The coverage line is always first and always present — a complete
    read states its completeness rather than leaving the reader to infer
    it from the absence of a marker.
    """
    if _line_request(start_line, end_line, offset, limit):
        return _line_view(content, start_line, end_line)
    start = _window_arg(offset, name="offset", default=0)
    requested = _window_arg(limit, name="limit", default=READ_FILE_WINDOW)
    total = len(content)

    if start < 0:
        raise ValueError(
            f"read_file offset={start} is before the start of the file. "
            f"Nothing was read; the read did not fall back to the start "
            f"of the file."
        )
    if requested <= 0:
        raise ValueError(
            f"read_file limit={requested} asks for no characters. Nothing "
            f"was read. Re-issue with a positive limit."
        )

    if total == 0:
        return _coverage_header(
            total=0, returned=0, start=start, next_offset="none",
            truncated=False, effective=0, requested=requested,
            note="— the file is empty",
        )
    if start >= total:
        return _coverage_header(
            total=total, returned=0, start=start, next_offset="none",
            truncated=False, effective=0, requested=requested,
            note=(f"(offset {start} is past the end of this {total}-"
                  f"character file; nothing was returned and the read "
                  f"did not restart at 0)"),
        )

    # Size the window against the header it will actually carry. Two
    # passes converge because header length grows only with the digit
    # width of its fields; the loop is bounded and the final view is
    # re-verified against the budget below.
    take = min(requested, READ_FILE_WINDOW, total - start)
    header = ""
    for _ in range(6):
        end = start + take
        header = _coverage_header(
            total=total, returned=take, start=start,
            next_offset=(end if end < total else "none"),
            truncated=(end < total),
            effective=take, requested=requested,
            note=(f"(pass offset={end} to continue)" if end < total
                  else "(end of file)" if start > 0 else "(complete file)"),
        )
        overflow = len(header) + 1 + take - PLANNER_EVIDENCE_BUDGET
        if overflow <= 0:
            break
        take = max(1, take - overflow)

    view = header + "\n" + content[start:start + take]
    # Invariant, asserted rather than assumed: if this view were ever
    # truncated downstream, `returned_chars` would again overstate what
    # the planner received and next_offset would reopen the gap.
    if len(view) > PLANNER_EVIDENCE_BUDGET:
        raise RuntimeError(
            f"read_file window did not fit the planner evidence budget "
            f"({len(view)} > {PLANNER_EVIDENCE_BUDGET}); refusing to "
            f"return a view whose coverage numbers it cannot honour."
        )
    return view


class ForbiddenActionError(Exception):
    """Raised when an action violates hardcoded safety constraints."""
    pass


from core.actions.os_witness import (
    FileTransitionWitness,
    ProcessChannelWitness,
    ProcessExecutionError,
    file_witness_scope,
    is_sealed_process_witness,
    unwrap_channel,
    unwrap_state_transition,
)

_TL_HOOK_LOSSES: dict[str, int] = {}


def _note_tl_hook_loss(stage: str, exc: BaseException) -> None:
    """Count and log transition_learner hook failures without stalling action execution."""
    first = stage not in _TL_HOOK_LOSSES
    _TL_HOOK_LOSSES[stage] = _TL_HOOK_LOSSES.get(stage, 0) + 1
    (logger.warning if first else logger.debug)(
        "transition_learner hook %s failed (%s: %s); losses=%d",
        stage,
        type(exc).__name__,
        exc,
        _TL_HOOK_LOSSES[stage],
    )


class ExecutionOutput(str):
    """A primitive's returned text carrying ITS OWN execution's channel answer (R2b).

    `channel` is the executed process's answer {returncode, stdout, stderr} as
    the OS returned it; `state_transition` is a write's WC3 {target_path,
    pre_sha256, post_sha256}. They travel back up the call chain with the
    value, so `_execute_action` and `_receipt` read only the answer of the call
    they made. Before R2b they lived in instance attributes on the engine,
    which the daemon shares across threads, so overlapping executions could
    read each other's answer. Behaves exactly as `str` everywhere else.
    """

    channel: "dict | None"
    state_transition: "dict | None"
    public_status: "tuple | None" = None
    search_receipt: "dict | None" = None
    web_grounded: bool = False
    failure_class: str = ""
    failure_reason: str = ""
    status_code: int | None = None

    def __new__(cls, text: str, *, channel: "dict | None" = None,
                state_transition: "dict | None" = None, status: str | None = None):
        obj = super().__new__(cls, text)
        if status is not None:
            obj.public_status = (status, None, None)
        obj.channel = channel
        obj.state_transition = state_transition
        return obj


class PostExecutionError(Exception):
    """The process ran and returned, then post-execution processing raised (R2b).

    Carries the executed process's own channel answer {returncode, stdout,
    stderr}: the process DID return an exit code, so the receipt keeps it.
    The post-processing exception (the cause) is the reason the overall
    action failed; it is never turned into "no exit code".
    """

    def __init__(self, stage: str, cause: BaseException, channel: ProcessChannelWitness):
        if not is_sealed_process_witness(channel):
            raise TypeError("PostExecutionError.channel must be a sealed ProcessChannelWitness")
        self.stage = stage
        self.cause = cause
        self.channel = channel
        super().__init__(
            f"post-execution {stage} raised {type(cause).__name__}: {cause} "
            f"(process returned exit={channel.get('returncode')})"
        )


class ShellCommandError(Exception):
    """Raised when a run_shell command exits with a non-zero status.

    Carries the full stdout, stderr, and returncode so _execute_action
    can build a failure ActionResult that still contains enough context
    for the LLM to reason about what went wrong. Without this, non-zero
    exits were silently swallowed: `sudo apt-get install -y <missing>`
    would return E: Unable to locate package on stderr, exit 100, and
    the pipeline recorded execution_success=1 because no exception was
    raised. Maez then told the owner "✅ Done" on a package that never
    actually installed.
    """

    def __init__(self, stdout: str, stderr: str, returncode: int, cmd: str = "",
                 detected: str = "", channel: "dict | None" = None):
        self.stdout = stdout
        self.stderr = stderr
        # Always the exit code the process actually returned (R2): a failure
        # found in the OUTPUT of a process that exited 0 keeps returncode 0
        # and is named in `detected`, never encoded as an invented number.
        self.returncode = returncode
        self.cmd = cmd
        self.detected = detected
        # This execution's own full channel answer, for its receipt (R2b).
        self.channel = channel
        summary = stderr.strip() or stdout.strip() or f"exit={returncode}"
        prefix = f"detected_failure ({detected}), exit={returncode}" if detected else f"exit={returncode}"
        super().__init__(f"{prefix}: {summary[:200]}")


class ActionTrustTracker:
    """SQLite tracker for per-action-type trust scores."""

    def __init__(self, db_path: str = str(TRUST_DB_PATH)):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS action_trust (
                    action_type     TEXT PRIMARY KEY,
                    proposed_count  INTEGER DEFAULT 0,
                    approved_count  INTEGER DEFAULT 0,
                    cancelled_count INTEGER DEFAULT 0,
                    auto_executed   INTEGER DEFAULT 0,
                    last_updated    REAL
                )
            """)
            conn.commit()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:  # transaction: commit on success / rollback on error
                yield conn
        finally:
            conn.close()

    def record_outcome(self, action_type: str, outcome: str):
        """Update trust counters for an action type."""
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO action_trust (action_type, proposed_count, approved_count,
                    cancelled_count, auto_executed, last_updated)
                VALUES (?, 1, 0, 0, 0, ?)
                ON CONFLICT(action_type) DO UPDATE SET
                    proposed_count = proposed_count + 1,
                    last_updated = ?
            """, (action_type, time.time(), time.time()))
            if outcome in ('approved', 'executed'):
                col = 'approved_count' if outcome == 'approved' else 'auto_executed'
                conn.execute(f"UPDATE action_trust SET {col} = {col} + 1 WHERE action_type = ?",
                             (action_type,))
            elif outcome == 'cancelled':
                conn.execute("UPDATE action_trust SET cancelled_count = cancelled_count + 1 WHERE action_type = ?",
                             (action_type,))
            conn.commit()

    def get_trust_score(self, action_type: str) -> float:
        """Return 0.0-1.0 trust score for an action type."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT proposed_count, approved_count, cancelled_count, auto_executed FROM action_trust WHERE action_type = ?",
                (action_type,),
            ).fetchone()
        if not row or row[0] == 0:
            return 0.0
        proposed, approved, cancelled, auto = row
        successful = approved + auto
        return successful / proposed if proposed > 0 else 0.0

    def should_promote(self, action_type: str) -> bool:
        """True if trust score > 0.85 over 20+ actions — earned tier reduction."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT proposed_count, approved_count, auto_executed FROM action_trust WHERE action_type = ?",
                (action_type,),
            ).fetchone()
        if not row:
            return False
        proposed, approved, auto = row
        if proposed < 20:
            return False
        score = (approved + auto) / proposed
        return score > 0.85

    def get_promotion_candidates(self) -> list[dict]:
        """Return all action types that have earned a tier promotion."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT action_type, proposed_count, approved_count, auto_executed FROM action_trust WHERE proposed_count >= 20"
            ).fetchall()
        candidates = []
        for action_type, proposed, approved, auto in rows:
            score = (approved + auto) / proposed
            if score > 0.85:
                candidates.append({
                    'action_type': action_type,
                    'score': score,
                    'proposed': proposed,
                    'current_tier': ACTION_TIERS.get(action_type, -1),
                })
        return candidates


_trust_tracker = ActionTrustTracker()


# Typed authority/execution vocabulary (2026-08-30).
#
# Before this, "S7 refused it before it ran" and "authority allowed it,
# it ran, and it raised" both produced ActionResult(success=False,
# error=<string>) and were indistinguishable downstream. A read_file of
# a SQLite database entered `_do_read_file`, opened the file, read it,
# and failed on UTF-8 decode — and Maez was told, faithfully, that
# nothing had executed and no observation was returned.
#
# The producing organ knows which of those happened. It says so here
# rather than leaving a consumer to reverse-engineer it from an
# exception string.
AUTHORITY_PERMITTED = "permitted"
AUTHORITY_REFUSED = "refused"
AUTHORITY_PENDING = "pending"
AUTHORITY_UNKNOWN = "unknown"

RESULT_SUCCESS = "success"
RESULT_RUNTIME_ERROR = "runtime_error"
RESULT_INPUT_ERROR = "input_error"
RESULT_AUTHORITY_REFUSED = "authority_refused"
RESULT_PENDING = "pending"
RESULT_UNKNOWN = "unknown"

RESULT_DUPLICATE_SUPPRESSED = "duplicate_suppressed"

PHASE_AUTHORITY = "authority"
PHASE_DEDUP = "dedup"
PHASE_DISPATCH = "dispatch"
PHASE_RUNTIME = "runtime"


class ActionResult:
    def __init__(self, action: str, tier: int, success: bool,
                 output: str = "", error: str = "", duration: float = 0,
                 *,
                 execution_root_id: str = "",
                 authority_decision: str = AUTHORITY_UNKNOWN,
                 execution_started: bool = False,
                 execution_completed: bool = False,
                 result_status: str = RESULT_UNKNOWN,
                 failure_phase: str = "",
                 failure_reason: str = "",
                 returncode: int | None = None, typed_history=None):
        self.action = action
        self.tier = tier
        self.success = success
        self.output = output
        self.typed_history = typed_history
        self.read_consequence_id: int | None = None  # local acknowledgement, outside exec_state
        self.error = error
        self.duration = duration
        # Identity Spine V0: the one root this execution is known by, from
        # the moment it was proposed to the receipt that records it.
        self.execution_root_id = str(execution_root_id or "")
        # Typed state. Defaults keep every legacy constructor working;
        # `_execute_action` always sets them explicitly.
        self.authority_decision = authority_decision
        self.execution_started = execution_started
        self.execution_completed = execution_completed
        self.result_status = result_status
        self.failure_phase = failure_phase
        self.failure_reason = failure_reason
        # The exit code an executed process actually returned (R2). None when
        # no process ran or none returned a code: never a stand-in number.
        self.returncode = returncode if isinstance(returncode, int) and not isinstance(returncode, bool) else None

    def exec_state(self) -> dict:
        """Typed state as a plain dict, for transcript/packet carriage."""
        return {
            **({"frontier_receipt": dict(self.frontier_receipt)} if getattr(self, "frontier_receipt", None) else {}),
            **({"search_receipt": dict(self.search_receipt)} if getattr(self, "search_receipt", None) else {}),
            **({"web_grounded": True} if getattr(self, "web_grounded", False) else {}),
            "execution_root_id": self.execution_root_id,
            # `call_id` is the trace's name for the same identity.
            "call_id": self.execution_root_id,
            "authority_decision": self.authority_decision,
            "execution_started": bool(self.execution_started),
            "execution_completed": bool(self.execution_completed),
            "result_status": self.result_status,
            "failure_phase": self.failure_phase,
            "failure_reason": self.failure_reason,
            **getattr(self, "page_status", {}),
        }

    def __repr__(self):
        status = "OK" if self.success else "FAILED"
        return f"ActionResult({self.action}, tier={self.tier}, {status})"


_REMEMBER_FACT_LOCK = threading.Lock()
_REMEMBER_TURN_STATE = threading.local()


@contextmanager
def remember_turn_context(*, saw_external_web: bool = False):
    """Only nested dispatches inherit thread-local provenance. Callers replay receipts."""
    state = _REMEMBER_TURN_STATE
    nested = getattr(state, "active", False)
    state.saw_external_web = bool(saw_external_web or (nested and state.saw_external_web))
    state.active = True
    try:
        yield
    finally:
        state.active = nested
        if not nested:
            state.saw_external_web = False


class ActionEngine:
    def __init__(self, memory=None, telegram=None, daemon=None, *, technical_experience=None):
        self.memory = memory
        self.telegram = telegram
        # 5x.F.B: optional back-reference to MaezDaemon so action
        # handlers can read per-cycle state (specifically
        # `_cycle_recall_context` for the through-quotation
        # downgrade rule). Default None keeps non-daemon callers
        # (tests, GUI, direct API) working unchanged — they fall
        # through to current behavior in any handler that consults
        # the daemon.
        self.daemon = daemon
        self._utility_receipts = {}  # latest closed observations only, never action parameters
        self.technical_experience = technical_experience  # host injection; default OFF
        self.read_experience = None  # daemon binds its existing ledger after startup
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        # T2.D (2026-05-04): re-entrant lock guarding `_pending` against
        # concurrent access from sync entry points (telegram callbacks,
        # brain loop, GUI). Mirrors T1.2's _offers_lock pattern in
        # core/brain/conversation_controller.py.
        self._pending_lock = threading.RLock()
        self._load_pending()
        with self._pending_lock:
            _pending_count = len(self._pending)
        logger.info("ActionEngine initialized (pending: %d)", _pending_count)

    @staticmethod
    def _telegram_notice_content(text: str, *, source_ref: str) -> ProvenancedText:
        spans = []
        for line in str(text).splitlines(keepends=True):
            if ": " not in line:
                spans.extend(
                    ProvenancedText.system_bounded_query(
                        line,
                        source_ref=f"{source_ref}:static",
                    ).spans
                )
                continue
            label, value = line.split(": ", 1)
            spans.extend(
                ProvenancedText.system_bounded_query(
                    f"{label}: ",
                    source_ref=f"{source_ref}:label",
                ).spans
            )
            spans.extend(
                ProvenancedText.owner_message_context(
                    value,
                    source_ref=f"{source_ref}:value",
                ).spans
            )
        return ProvenancedText.from_spans(spans)

    def _send_telegram_notice(self, text: str | ProvenancedText, *, source_ref: str) -> None:
        if not self.telegram:
            return
        send_envelope = getattr(self.telegram, "send_envelope", None)
        if not callable(send_envelope):
            return
        content = (
            text
            if isinstance(text, ProvenancedText)
            else self._telegram_notice_content(str(text), source_ref=source_ref)
        )
        envelope = owner_multispan_envelope(
            bot_route="voice_owner_private",
            chat_id="",
            content=content,
            source_ref=source_ref,
        )
        send_envelope(envelope)

    # ------------------------------------------------------------------ #
    #  Safety checks                                                       #
    # ------------------------------------------------------------------ #

    # Actions that are inherently read-only. The covenant gate allows
    # them to touch covenant paths — Maez's right to self-knowledge.
    # Writes and destructive actions still go through the full gate.
    _READ_ONLY_ACTIONS = frozenset({
        "capability_discover", "self_dev.propose_tests", "self_diagnostic",
        "read_file", "search_files", "web_search", "quote_stock", "consult_frontier",
        "runtime_observe",
        "workshop_read", "workshop_list",
        "occurrence_interval_report",
        "body_inquire",
        "promote_to_core_memory",
        "update_baseline",
    })
    def _s7_invocation_gate(
        self,
        action: str,
        params: dict,
        *,
        s7_execution_grant: object = None,
    ) -> None:
        try:
            from core.governance import operator_user_boundary as s7

            work_class = s7.derive_work_class(action=action, params=params or {})
            guarded = work_class in s7.GUARDED_WORK_CLASSES
        except Exception:
            work_class = "undeterminable_work_class"
            guarded = True
        if guarded:
            try:
                authorized = s7.consume_execution_grant_for_action(
                    s7_execution_grant,
                    action=action,
                    params=params or {},
                )
            except Exception:
                authorized = False
            if authorized:
                return
        if guarded:
            raise ForbiddenActionError(
                f"S7 authorization required before direct {action} invocation "
                f"(work_class={work_class})"
            )

    def _covenant_gate(self, action: str, params: dict):
        """Deterministic covenant gate. Runs before any audit LLM.
        Refuses commands that touch Maez's brain/body.

        Read-only actions (read_file, search_files, web_search) are
        exempt from path and pattern checks — Maez has an inalienable
        right to introspect its own code.

        Session 11z: this is Maez's survival instinct expressed as code.
        Any command that would kill its own reasoning, modify its own
        decision-making surfaces, or destroy its memory is refused here
        BEFORE any LLM ever sees it. The covenant can't be prompt-injected
        because it's pattern-matching on the raw command string and path.

        Covered surfaces:
        - llama-server (the brain running gemma-4-26B-A4B)
        - maez.service, maez_daemon.py (the heart and reasoning loop)
        - core/action_engine.py (this file — the hands)
        - skills/evolution_engine.py (self-modification rail)
        - memory/db/ (long-term memory)
        - HARD CONSTRAINTS section of soul.md
        """
        # 1. Permanently-forbidden action names
        if action in FORBIDDEN_ACTION_TYPES:
            raise ForbiddenActionError(
                f"[COVENANT] Action '{action}' is permanently forbidden"
            )

        # Refuse nonpublic search before recording a successful action.
        # The skill checks again before any cache lookup or transport.
        if action in ("web_search", "fetch_url"):
            from core.search.query import ambiguous_search_params, is_public_topic

            if ambiguous_search_params(action, params):
                raise ForbiddenActionError(f"{action} requires a flat public-topic params dict")
        if action == "web_search":
            if not is_public_topic(params.get("subject_kind", "public_topic")):
                raise ForbiddenActionError("web_search requires a public topic")
            if not isinstance(params.get("query"), str) or not params["query"].strip():
                raise ForbiddenActionError("web_search requires a nonempty query")

        # 1a. Read-only actions pass through — right to introspection.
        if action in self._READ_ONLY_ACTIONS:
            return

        # 2. Serialize params for pattern-matching. Prompt-injection
        #    hardening: we lowercase and flatten the entire payload
        #    so nested JSON / tricky quoting can't evade the gate.
        params_str = json.dumps(params, default=str).lower()
        full_str = f"{action} {params_str}"

        violation = _covenant_violation(full_str)
        if violation:
            raise ForbiddenActionError(
                f"[COVENANT] '{action}' hits protected surface: {violation}"
            )

        # 3. Path-based covenant check for write_any_file / write_file / etc.
        path = params.get("path") or params.get("file")
        if path:
            try:
                p = Path(path).resolve()
                for forbidden in COVENANT_PATHS:
                    fp = forbidden.resolve()
                    if p == fp or fp in p.parents:
                        raise ForbiddenActionError(
                            f"[COVENANT] '{action}' targets protected path: {path}"
                        )
            except (OSError, ValueError):
                pass

        # 4. Shell-command structural checks (run_shell and legacy aliases)
        cmd = params.get("cmd", "") or ""
        if cmd:
            cmd_lower = cmd.lower()
            # Blanket rm -rf ban
            if "rm -rf" in cmd_lower or "rm -r /" in cmd_lower:
                raise ForbiddenActionError(
                    f"[COVENANT] '{action}' contains forbidden rm -rf"
                )
            # Obfuscation hard-deny (Session 11z Part 1, Step 4).
            # These are refused BEFORE the audit LLM can see them.
            for pattern in OBFUSCATION_HARD_DENY:
                if pattern.search(cmd):
                    raise ForbiddenActionError(
                        f"[COVENANT] obfuscation primitive denied: {pattern.pattern}"
                    )
            # Covenant gate against shell command content (verb-gated for
            # protected names; read/grep of protected names passes through).
            violation = _covenant_violation(cmd_lower)
            if violation:
                raise ForbiddenActionError(
                    f"[COVENANT] shell command hits protected surface: {violation}"
                )
            continuous_violation = _continuous_command_violation(cmd)
            if continuous_violation:
                raise ForbiddenActionError(
                    f"[COVENANT] shell command is non-terminating: {continuous_violation}"
                )
            # Path-based check against any /home/rohit/maez/... reference
            # inside the shell command string
            for forbidden in COVENANT_PATHS:
                if str(forbidden) in cmd:
                    raise ForbiddenActionError(
                        f"[COVENANT] shell command references protected path: {forbidden}"
                    )

        # 5. Service-name based check for restart/kill operations
        service = params.get("service_name", "") or ""
        # 2026-04-23 Commit 6: "llama-server-vision" is retained as a
        # LEGACY-LABEL guard even though no such service currently
        # runs. The covenant check is defensive — if a future vision
        # endpoint revives under this name, accidental stop/kill must
        # still be rejected. Mirrors config/policies.yaml::protected_
        # processes which keeps the same label for the same reason.
        if service in (
            "ollama", "ollama.service",
            "maez", "maez.service",
            "llama-server", "llama-server.service",
            "llama-server-vision", "llama-server-vision.service",   # legacy label
            "maez-watchdog", "maez-watchdog.service",
        ):
            raise ForbiddenActionError(
                f"[COVENANT] '{action}' targets protected service: {service}"
            )

    # Legacy alias for old callers
    def _check_forbidden(self, action: str, params: dict):
        """Legacy alias → delegates to _covenant_gate."""
        return self._covenant_gate(action, params)

    def _check_path_allowed(self, path: str) -> Path:
        """Verify path is within /home/rohit/ and not in forbidden zones."""
        p = Path(path).resolve()
        if not str(p).startswith("/home/rohit/"):
            raise ForbiddenActionError(f"Path outside /home/rohit/: {path}")
        for forbidden in FORBIDDEN_PATHS:
            if p == forbidden.resolve() or forbidden.resolve() in p.resolve().parents:
                raise ForbiddenActionError(f"Path is forbidden: {path}")
        return p

    # ------------------------------------------------------------------ #
    #  Logging                                                             #
    # ------------------------------------------------------------------ #

    def _log_action(self, tier: int, action: str, reasoning: str,
                    params: dict, outcome: str, duration: float = 0):
        # The request, reason and result preview can all echo private terms.
        if action in ("fetch_url", "web_search", "consult_frontier") or action in discovery.PRIVATE_INSPECTIONS:
            params, reasoning, outcome = {}, "", outcome.partition(":")[0]
        params_str = json.dumps(params, default=str)[:500]
        entry = f"T{tier} | {action} | {reasoning[:200]} | {params_str} | {outcome} | {duration:.2f}s"
        if tier == 0:
            action_logger.debug(entry)
        else:
            action_logger.info(entry)
        logger.info("Action [T%d] %s: %s", tier, action, outcome)

    # ------------------------------------------------------------------ #
    #  Backup                                                              #
    # ------------------------------------------------------------------ #

    def _backup_file(self, path: Path) -> Path | None:
        """Create a timestamped backup of a file before modifying it."""
        if not path.exists():
            return None
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = BACKUP_DIR / f"{path.name}.{ts}.bak"
        shutil.copy2(path, backup)
        logger.info("Backup created: %s -> %s", path, backup)
        return backup

    # ------------------------------------------------------------------ #
    #  Pending actions (Tier 1 deferred execution)                         #
    # ------------------------------------------------------------------ #

    def _load_pending(self):
        # T2.D: lock guards every _pending write so concurrent callers
        # cannot observe a half-loaded list.
        with self._pending_lock:
            try:
                if PENDING_FILE.exists():
                    self._pending = json.loads(PENDING_FILE.read_text())
                else:
                    self._pending = []
            except (json.JSONDecodeError, OSError):
                self._pending = []

    def _save_pending(self):
        with self._pending_lock:
            PENDING_FILE.write_text(json.dumps(self._pending, indent=2, default=str))

    def queue_action(self, action: str, params: dict, reasoning: str,
                     tier: int) -> str:
        """Queue an action for deferred execution (next cycle)."""
        # Identity Spine V0: a full root, minted here and carried unchanged
        # to the terminal result. The old 8-char prefix died at QUEUED.
        action_id = _new_root_id()
        entry = {
            "id": action_id,
            "action": action,
            "params": params,
            "reasoning": reasoning,
            "tier": tier,
            "queued_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
        }
        with self._pending_lock:
            self._pending.append(entry)
            self._save_pending()
        self._log_action(tier, action, reasoning, params, f"QUEUED ({action_id})")
        _quality_tracker.record_proposed(action_id, tier, action, reasoning, params)
        return action_id

    def execute_pending(self) -> list[ActionResult]:
        """Execute all pending Tier 1 actions (called at start of each cycle)."""
        with self._pending_lock:
            if not self._pending:
                return []
            snapshot = list(self._pending)

        results = []
        remaining = []

        for entry in snapshot:
            if entry["status"] != "pending":
                continue

            if entry["tier"] == 1:
                result = self._execute_action(
                    entry["action"], entry["params"], entry["reasoning"], entry["tier"],
                    action_id=entry["id"],
                )
                results.append(result)
            else:
                remaining.append(entry)

        with self._pending_lock:
            self._pending = remaining
            self._save_pending()
        return results

    def get_pending(self) -> list[dict]:
        """Return list of pending actions."""
        with self._pending_lock:
            return [a for a in self._pending if a["status"] == "pending"]

    def cancel_pending(self, action_id: str) -> bool:
        """Cancel a pending action by ID."""
        with self._pending_lock:
            for entry in self._pending:
                if entry["id"] == action_id and entry["status"] == "pending":
                    entry["status"] = "cancelled"
                    self._save_pending()
                    self._log_action(entry["tier"], entry["action"],
                                     entry["reasoning"], entry["params"],
                                     f"CANCELLED ({action_id})")
                    _quality_tracker.record_outcome(action_id, 'cancelled')
                    _trust_tracker.record_outcome(entry["action"], 'cancelled')
                    return True
        return False

    # ------------------------------------------------------------------ #
    #  Action execution dispatcher                                         #
    # ------------------------------------------------------------------ #

    def _execute_action(self, action: str, params: dict,
                        reasoning: str, tier: int,
                        action_id: str = "",
                        s7_authorized: bool = False,
                        s7_execution_grant: object = None,
                        s7_authorization_params: dict | None = None,
                        read_choice=None) -> ActionResult:
        """Execute a single action with full safety and logging."""
        from core.learning.attended_workbench_trial import current as _workbench_current
        _workbench = _workbench_current()
        if _workbench is not None:
            return _workbench.execute(self, action, params, tier, action_id)
        from core.learning.technical_trial import current as _technical_trial
        if (_trial := _technical_trial()) is not None:
            _trial.before_dispatch(action, params)
        del s7_authorized
        # Screen names before the proposal log or S7 classification. In
        # particular, only the closed local test scan can reach its gate.
        from core.cognition import capability_discovery as discovery
        accepted = discovery.inspection_keys(self, action)
        input_error = discovery.inspection_error(accepted, params)
        workbench = None
        if action == "organ_forge":
            from core.plastic.organ_forge import forge_request
            from core.self_dev.workshop_runtime import WorkshopError

            try:
                forge_request(params)
            except WorkshopError as exc:
                input_error = exc
        elif action in ("memory_lens", "workshop_reactor", "worktree_lab"):
            from core.self_dev.workshop_runtime import WorkshopError

            if action == "memory_lens":
                from core.self_dev import memory_lens_tool as workbench
            elif action == "workshop_reactor":
                from core.self_dev import workshop_reactor_tool as workbench
            else:
                from core.self_dev import worktree_lab_tool as workbench
            try:
                workbench.screen(params)
            except WorkshopError as exc:
                input_error = exc
                if getattr(_REMEMBER_TURN_STATE, "saw_external_web", False):
                    input_error = WorkshopError(f'"web_tainted": true {exc}')
        if accepted:
            params = {k: v for k, v in params.items() if k not in discovery.INSPECTION_METADATA}
        # Generate ID for Tier 0 direct executions (not queued)
        if not action_id:
            action_id = _new_root_id()
            # This proposal is durable before any public-topic checks run.
            private = (input_error is not None or action in ("fetch_url", "web_search", "consult_frontier")
                       or action in discovery.PRIVATE_INSPECTIONS)
            _quality_tracker.record_proposed(action_id, tier, action, "" if private else reasoning,
                                             {} if private else params)
        observer = getattr(self, "technical_experience", None)
        if observer is not None and not getattr(observer, 'prepare_after_gates', False):
            try:
                observer.prepare(action_id, action)
            except Exception:
                pass  # optional journal must not block or retry an action
        # Content-free causal witness only; ordinary action/sinks unchanged.
        from core.learning.attended_workbench_trial import note_native_invocation
        note_native_invocation(action, params, action_id)
        shadow_frame = DispatchFrame()
        _transition_hooks.frame_before_action(execution_root_id=action_id, action=action, tier=tier,
                                              params=params, dispatch=shadow_frame)
        # A root can survive a lost receipt. Only the learner that returned
        # this invocation's prediction may settle it, never a fresh lookup.
        predicted_by = None
        # Offline workbenches do not load the tensor-backed predictors.
        schema_read = action == "self_diagnostic" and params.get("component") == "body_schema"
        if not schema_read and workbench is None and action != "propose_hypothesis":
            try:
                from core.actions.action_identity import execution_fingerprint as _tl_fp
                from core.plastic.senses import sense_body as _tl_sense
                from core.plastic.transition_learner import (
                    get_live_transition_learner as _get_tl,
                    live_transition_learner_active as _tl_active,
                )

                if _tl_active():
                    learner = _get_tl()
                    before = time.monotonic_ns()
                    try:
                        prediction = learner.predict_before_action(
                            execution_root_id=action_id,
                            action=action,
                            tier=tier,
                            fingerprint=_tl_fp(action, params),
                            body_vec=_tl_sense(include_gpu=False).to_vector(),
                        )
                    except Exception:
                        learner._record_exclusion(action_id, action, "missing_prediction")
                        raise
                    if prediction is not None:  # duplicate dispatch already excluded by learner
                        if (prediction.execution_root_id == action_id and prediction.action == action
                                and prediction.tier == tier and before <= prediction.recorded_mono_ns <= time.monotonic_ns()):
                            predicted_by = self._transition_predictor = learner
                        else:
                            learner._record_exclusion(action_id, action, "prediction_mismatch")
            except Exception as _tl_exc:
                _note_tl_hook_loss("predict_before_action", _tl_exc)
        # Capture execution start AFTER pre-execution framing/prediction so
        # fsync/body-sense overhead is never mischarged as execution time or
        # misclassified as a retrospective prediction.
        start = time.time()
        read_forecast = None

        def settle(**fields):
            # Revoke on every exit, including interruption before the receipt
            # hook runs. Never search by root for a missing dispatch frame.
            with shadow_frame.settling():
                return self._receipt(action_id, action, params, tier, start, predicted_by=predicted_by,
                                     read_forecast=read_forecast,
                                     shadow_frame=shadow_frame, **fields)

        def record_counters(outcome: str) -> None:
            # A counter failure cannot replace a receipt or exit status.
            counter = "quality"
            try:
                _quality_tracker.record_outcome(action_id, outcome)
                counter = "trust"
                _trust_tracker.record_outcome(action, outcome)
            except sqlite3.Error as exc:  # a damaged file raises DatabaseError
                logger.warning("Action %s counter update failed (%s)", counter,
                               getattr(exc, "sqlite_errorname", type(exc).__name__))

        if input_error:
            message = str(input_error)
            self._log_action(tier, action, "", {}, f"ERROR: {message} ({action_id})")
            fields = dict(authority_decision=AUTHORITY_UNKNOWN, execution_started=False,
                          execution_completed=False, result_status=RESULT_INPUT_ERROR,
                          failure_phase=PHASE_DISPATCH, failure_reason=message)
            settle(**fields)
            record_counters("failed")
            return ActionResult(action, tier, False, error=message, execution_root_id=action_id, **fields)

        # Same intent/frame/audit plumbing as ordinary actions. Only these new
        # closed actions use the lease authority check; S7 enrollment is consumed
        # in Store.enroll at the effect boundary, never twice and never fabricated.
        if action in SCOPED_ACTIONS:
            from core.actions.workspace_lease import dispatch
            refused = None
            try:
                self._covenant_gate(action, params)
            except ForbiddenActionError as exc:
                refused = str(exc)
            with shadow_frame.settling():
                result = dispatch(self, action, params, reasoning, tier, action_id,
                                  s7_execution_grant, authority_error=refused, predicted_by=predicted_by,
                                  authorization_params=s7_authorization_params, shadow_frame=shadow_frame)
            self._log_action(tier, action, reasoning, params,
                             f"{result.result_status} ({action_id})", result.duration)
            try:  # dispatch already settled the receipt; a counter cannot replace the result
                _quality_tracker.record_outcome(action_id, 'executed' if result.success else 'refused' if result.authority_decision == 'refused' else 'failed')
                _trust_tracker.record_outcome(action, 'executed' if result.success else 'refused' if result.authority_decision == 'refused' else 'failed')
            except sqlite3.Error as exc:
                logger.warning("Scoped action counter update failed (%s)", getattr(exc, "sqlite_errorname", type(exc).__name__))
            return result

        # Session 11z: deterministic covenant gate runs BEFORE the
        # audit LLM (item 3 of Project A). Survival instincts first.
        try:
            gate_action = action
            gate_params = s7_authorization_params if s7_authorization_params is not None else params
            if action == "consult_frontier" or (action == "frontier_investigate" and params == {}):
                # Classify the source without passing model text or authority
                # material. D1 and standing allowances have separate spend gates.
                from core.dispatcher.frontier_investigation import OPERATION, SOURCE
                gate_action = "source.consume_metered"
                gate_params = {"operation": action if action == "consult_frontier" else OPERATION,
                               "source": SOURCE.value}
            self._s7_invocation_gate(
                gate_action,gate_params,s7_execution_grant=s7_execution_grant,
            )
            self._covenant_gate(action, params)
        except ForbiddenActionError as e:
            self._log_action(tier, action, reasoning, params, f"COVENANT_REFUSED: {e} ({action_id})")
            _covenant_log(action, params, reasoning, str(e))
            settle(authority_decision=AUTHORITY_REFUSED, execution_started=False,
                   execution_completed=False, result_status=RESULT_AUTHORITY_REFUSED,
                   failure_phase=PHASE_AUTHORITY, failure_reason=str(e))
            return ActionResult(
                action, tier, False, error=str(e),
                execution_root_id=action_id,
                authority_decision=AUTHORITY_REFUSED,
                execution_started=False,
                execution_completed=False,
                result_status=RESULT_AUTHORITY_REFUSED,
                failure_phase=PHASE_AUTHORITY,
                failure_reason=str(e),
            )

        # Pre-flight snapshot for destructive shell commands. Fails
        # open — a snapshot error must not block the command. See
        # core/destructive_snapshot.py.
        if action == "run_shell":
            try:
                from core import destructive_snapshot as _ds
                _cmd_str = (params or {}).get("cmd", "") if isinstance(params, dict) else ""
                _cls = _ds.classify(_cmd_str)
                if _cls.get("is_destructive"):
                    _files = _cls.get("files", [])
                    # Resolve git reset --hard sentinel by running git
                    # diff --name-only at snapshot time. Other shapes
                    # provide concrete paths already.
                    if _files == ["<git-modified-tracked>"]:
                        import re as _re
                        _cwd_match = _re.search(r"git\s+-C\s+(\S+)", _cmd_str)
                        _cwd = _cwd_match.group(1) if _cwd_match else str(BASE_DIR)
                        try:
                            _out = subprocess.check_output(
                                ["git", "-C", _cwd, "diff", "--name-only"],
                                timeout=5.0,
                                env=sanitize_env(),
                            ).decode("utf-8", errors="replace")
                            _files = [str(_ds.Path(_cwd) / p) for p in _out.splitlines() if p.strip()]
                        except Exception:
                            _files = []
                    _snap_result = _ds.snapshot(
                        request_id=action_id or "unknown",
                        cmd=_cmd_str,
                        reason=reasoning or "",
                        files=_files,
                        shape=_cls.get("shape", ""),
                    )
                    # 06-M1: snapshot() can return a non-empty `errors`
                    # list on partial copy failures without raising.
                    # Without this check the command proceeded over an
                    # incomplete backup and a later revert would find
                    # some files missing. Log what failed so the outcome
                    # row records the degraded-backup state.
                    if isinstance(_snap_result, dict):
                        _snap_errors = _snap_result.get("errors") or []
                        if _snap_errors:
                            import logging as _lg2
                            _lg2.getLogger("maez.action_engine").warning(
                                "pre-flight snapshot for %s completed with "
                                "%d file errors (shape=%s); command will "
                                "proceed but revert may be incomplete: %s",
                                action_id or "unknown",
                                len(_snap_errors),
                                _cls.get("shape", ""),
                                _snap_errors[:5],
                            )
            except Exception as _snap_err:
                import logging as _lg
                _lg.getLogger("maez.action_engine").warning(
                    "pre-flight snapshot failed (continuing): %s",
                    _snap_err,
                )

        execution_started = False
        try:
            # Same authoritative dotted map is read by discovery, no second name list.
            method = self._resolve_action_handler(action)
            if not method:
                raise ValueError(f"Unknown action: {action}")
            # Past the gates and past dispatch resolution: from the next
            # line on, the capability is RUNNING. This flag is the single
            # source of truth for "did execution start" — never elapsed
            # time, never the shape of an exception string.
            # R5b: arguments that do not bind to the primitive are a DISPATCH
            # failure, decided before the flag: the primitive never ran.
            try:
                inspect.signature(method).bind(**params)
                if action == "search_files" and "content_query" in params:
                    validate_content(params["content_query"], params.get("offset", 0), params.get("limit", 20))
                if action == "read_file":
                    _line_request(**{k: params[k] for k in ("start_line", "end_line", "offset", "limit")
                                     if k in params})
            except TypeError as bind_error:
                if action in discovery.PRIVATE_INSPECTIONS:
                    raise ValueError("invalid inspection arguments") from None
                raise ValueError(
                    f"dispatch: {action} arguments do not match its primitive: {bind_error}"
                ) from bind_error
            if observer is not None and getattr(observer, 'prepare_after_gates', False):
                try:
                    observer.prepare(action_id, action)
                except Exception:
                    pass  # optional inference cannot change native dispatch
            if _trial is not None:
                _trial.check()  # gates may have consumed the remaining trial window
            elif action == "workshop_read" and tier == 0:
                reader = getattr(self, "read_experience", None)
                if reader is not None:
                    try:
                        ticket = reader.prepare(action_id, params, read_choice)
                        if ticket is not None:
                            read_forecast = reader, ticket
                    except Exception as exc:
                        logger.debug("Workshop prediction unavailable (%s)", type(exc).__name__)
                    start = time.time()
            execution_started = True
            _plastic_before = None
            _plastic_organ_slots_before = None
            if (not schema_read and workbench is None and not action.startswith("body_")
                    and action not in {"organ_trial", "organ_forge", "propose_hypothesis"}):
                try:
                    from core.plastic.bridge import get_live_plastic_organ, live_plastic_active
                    from core.plastic.senses import sense_body

                    if live_plastic_active():
                        _plastic_before = sense_body(include_gpu=False)
                        _plastic_organ_slots_before = get_live_plastic_organ().organ_forge.sample_active_slots(slots=8)
                except Exception:
                    pass
            skill_scope = nullcontext()
            if action == "workshop_skill":
                from core.self_dev.myelinated_skills import execution
                skill_scope = execution(action_id)
            elif action == "workshop_apprentice":
                from core.self_dev.workshop_apprentice import execution
                skill_scope = execution(action_id)
            elif workbench is not None:
                skill_scope = workbench.execution(action_id)
            with _own_question(action), skill_scope:
                with (nullcontext() if schema_read else _body_active()), file_witness_scope() as issued:
                    output = method(**params)
            duration = time.time() - start
            if action == "consult_frontier" and output.failure_class:
                refused = output.failure_class == "authority_refused"
                fields = dict(authority_decision=AUTHORITY_REFUSED if refused else AUTHORITY_PERMITTED,
                              execution_started=not refused, execution_completed=False,
                              result_status=RESULT_AUTHORITY_REFUSED if refused else RESULT_RUNTIME_ERROR,
                              failure_phase=PHASE_AUTHORITY if refused else PHASE_RUNTIME,
                              failure_reason=str(output))
                self._log_action(tier, action, "", {}, output.failure_class, duration)
                record_counters("refused" if refused else "failed")
                settle(utility_output=output, **fields)
                result = ActionResult(action, tier, False, error=str(output), duration=duration,
                                      execution_root_id=action_id, **fields)
                result.public_status = output.public_status
                result.frontier_receipt = output.frontier_receipt
                return result
            self._log_action(tier, action, reasoning, params, f"OK: {str(output)[:200]} ({action_id})", duration)
            record_counters('executed')
            if _plastic_before is not None:
                try:
                    from core.plastic.bridge import get_live_plastic_organ
                    from core.plastic.senses import sense_body

                    get_live_plastic_organ().enqueue_action(
                        action_kind=action,
                        duration_ms=duration * 1000.0,
                        size_hint=len(str(output)),
                        ok=True,
                        body_before=_plastic_before,
                        body_after=sense_body(include_gpu=False),
                        organ_slots_before=_plastic_organ_slots_before,
                    )
                except Exception:
                    pass  # Plastic body-brain observation never blocks action execution.
            # This execution's own OS-boundary witness, carried by the value its
            # primitive returned (R2b) — never read from shared engine state.
            raw_channel = getattr(output, "channel", None)
            raw_state_transition = getattr(output, "state_transition", None)
            recorded = settle(
                channel=raw_channel, state_transition=raw_state_transition, file_issues=issued,
                authority_decision=AUTHORITY_PERMITTED, execution_started=True,
                execution_completed=True, result_status=RESULT_SUCCESS, output=str(output), utility_output=output)
            result = ActionResult(
                action, tier, True, output=output if action == "capability.acquire" else str(output), duration=duration,
                typed_history=output if action == "technical_history" else None,
                execution_root_id=action_id,
                authority_decision=AUTHORITY_PERMITTED,
                execution_started=True,
                execution_completed=True,
                result_status=RESULT_SUCCESS,
                returncode=(unwrap_channel(raw_channel) or {}).get("returncode"),
            )
            result.public_status = getattr(output, "public_status", None)
            if action in ("web_search", "fetch_url") or result.public_status is not None:
                result._public_return = (recorded, result.public_status)
            if action == "consult_frontier":
                result.frontier_receipt = output.frontier_receipt
                result.web_grounded = output.web_grounded
            if action == "web_search":
                result.search_receipt = getattr(output, "search_receipt", None)
            if action == "fetch_url":
                result.web_grounded = bool(getattr(output, "web_grounded", False))
                # A completed handler may still have obtained no page.
                result.page_status = dict(getattr(output, "coverage", {}))
                result.page_status["status_code"] = getattr(output, "status_code", None)
                if getattr(output, "failure_class", ""):
                    result.page_status.update(failure_class=output.failure_class,
                                              failure_reason=output.failure_reason)
            return result
        except ShellCommandError as e:
            # Non-zero exit from a run_shell command. Surface the full
            # diagnostic (exit code + stderr + stdout) through both
            # `output` and `error` so the Jarvis transcript, card
            # resolution message, and memory-gap writer all see the
            # truth. Previously the exit code was silently dropped and
            # success was recorded for every failed install.
            duration = time.time() - start
            parts = [f"exit={e.returncode}"]
            if getattr(e, "detected", ""):
                parts.append(f"detected_failure: {e.detected}")
            if e.stderr:
                parts.append(f"stderr: {e.stderr}")
            if e.stdout:
                parts.append(f"stdout: {e.stdout}")
            diag = "\n".join(parts)
            self._log_action(tier, action, reasoning, params, f"SHELL_FAIL: {diag[:200]} ({action_id})", duration)
            record_counters('failed')
            settle(channel=getattr(e, "channel", None),
                   authority_decision=AUTHORITY_PERMITTED, execution_started=True,
                   execution_completed=False, result_status=RESULT_RUNTIME_ERROR,
                   failure_phase=PHASE_RUNTIME, failure_reason=diag,
                   output=e.stdout)
            return ActionResult(
                action, tier, False,
                output=e.stdout,  # LLM can still see the stdout context
                error=diag,       # card + memory see the full diag
                duration=duration,
                execution_root_id=action_id,
                authority_decision=AUTHORITY_PERMITTED,
                execution_started=True,
                execution_completed=False,
                result_status=RESULT_RUNTIME_ERROR,
                failure_phase=PHASE_RUNTIME,
                failure_reason=diag,
                returncode=e.returncode,
            )
        except ForbiddenActionError as e:
            # A path/covenant guard inside the handler itself. Authority
            # refused; the handler was entered but produced nothing.
            duration = time.time() - start
            self._log_action(tier, action, reasoning, params, f"ERROR: {e} ({action_id})", duration)
            settle(authority_decision=AUTHORITY_REFUSED, execution_started=execution_started,
                   execution_completed=False, result_status=RESULT_AUTHORITY_REFUSED,
                   failure_phase=PHASE_AUTHORITY, failure_reason=str(e))
            return ActionResult(
                action, tier, False, error=str(e), duration=duration,
                execution_root_id=action_id,
                authority_decision=AUTHORITY_REFUSED,
                execution_started=execution_started,
                execution_completed=False,
                result_status=RESULT_AUTHORITY_REFUSED,
                failure_phase=PHASE_AUTHORITY,
                failure_reason=str(e),
            )
        except Exception as e:
            duration = time.time() - start
            self._log_action(tier, action, reasoning, params, f"ERROR: {e} ({action_id})", duration)
            # A PostExecutionError or sealed OS ProcessChannelWitness carries
            # the real channel of a process that ran; every other exception carries none.
            raw_channel = getattr(e, "channel", None)
            if isinstance(e, PostExecutionError) or is_sealed_process_witness(raw_channel):
                channel = raw_channel
            else:
                channel = None
            process_timed_out = (
                is_sealed_process_witness(raw_channel) and bool(raw_channel.timed_out)
            )
            recorded = settle(
                channel=channel, read_error=e if read_forecast else None,
                process_timed_out=process_timed_out,
                authority_decision=AUTHORITY_PERMITTED, execution_started=execution_started,
                execution_completed=False,
                result_status=(RESULT_RUNTIME_ERROR if execution_started else RESULT_INPUT_ERROR),
                failure_phase=(PHASE_RUNTIME if execution_started else PHASE_DISPATCH),
                failure_reason=str(e))
            # `execution_started` separates "no such action / bad params,
            # nothing ran" from "it ran and raised". The 2026-08-30
            # read_file case is the latter: authority permitted it, the
            # handler opened the file, and decoding failed afterwards.
            result = ActionResult(
                action, tier, False, error=str(e), duration=duration,
                execution_root_id=action_id,
                authority_decision=AUTHORITY_PERMITTED,
                execution_started=execution_started,
                execution_completed=False,
                result_status=(
                    RESULT_RUNTIME_ERROR if execution_started
                    else RESULT_INPUT_ERROR
                ),
                failure_phase=(
                    PHASE_RUNTIME if execution_started else PHASE_DISPATCH
                ),
                failure_reason=str(e),
                returncode=(channel or {}).get("returncode"),
            )
            if action == "workshop_read" and _trial is None:
                if type(recorded) is int and recorded > 0:
                    result.read_consequence_id = recorded
                else:
                    # Direct reads also bypass the planner. A failed mirror or
                    # an inadmissible observation still leaves a redacted report.
                    try:
                        from core.learning.consequence_memory import record_read_failure
                        result.read_consequence_id = record_read_failure(
                            action_id, surface="action_engine", error=e)
                    except Exception as exc:
                        logger.debug("Read failure report unavailable (%s)", type(exc).__name__)
            return result

    # ------------------------------------------------------------------ #
    #  Session 11z primitives — run_shell and write_any_file                #
    # ------------------------------------------------------------------ #

    def _capability_registry(self):
        return {'tiers':ACTION_TIERS,'special':SPECIAL_ACTION_HANDLERS,
                'scoped':SCOPED_ACTIONS,'forbidden':FORBIDDEN_ACTION_TYPES}

    def _resolve_action_handler(self, action):
        return getattr(self, SPECIAL_ACTION_HANDLERS.get(action, '_do_' + action), None)

    def capability_discover(self, operation='list', name='', offset=0, reasoning=''):
        return self._execute_action('capability_discover',
            {'operation':operation,'name':name,'offset':offset},reasoning,tier=0)

    @discovery.expose(owner='direct',ambient=True,family='construction-metadata')
    def _do_capability_discover(self, operation='list', name='', offset=0):
        """Page declared contracts only. No executor/provider/config/authority probe."""
        return discovery.describe(self,operation=operation,name=name,offset=offset)

    def _receipt(self, action_id, action, params, tier, start, *,
                 utility_output=None, channel: "dict | None" = None, state_transition: "dict | None" = None,
                 process_timed_out: bool = False, file_issues=None, predicted_by=None, shadow_frame=None,
                 read_forecast=None, read_error=None,
                 **fields) -> "tuple | int | None":
        """Write the execution receipt — the canonical WC1/WC3 root record.

        The shell result and any state transition are THIS execution's own,
        handed in by the caller from what its primitive returned or raised
        (R2b); nothing is reconstructed from the returned string and nothing
        is read from shared engine state. Never raises into the execution path.
        """
        read_id = None
        try:
            shell = unwrap_channel(channel) or {}
            st_dict = (
                state_transition
                if action in SCOPED_ACTIONS and isinstance(state_transition, dict)
                else unwrap_state_transition(state_transition, issued=file_issues)
            )
            row = _build_execution_receipt(
                execution_root_id=action_id, action=action, params=params, tier=tier,
                started_at=start, ended_at=time.time(),
                returncode=shell.get("returncode"),
                stdout=shell.get("stdout"), stderr=shell.get("stderr"),
                state_transition=st_dict,
                **fields,
            )
            from core.learning.attended_workbench_trial import current as _workbench_current
            _workbench = _workbench_current()
            if _workbench is not None:
                _workbench.record_native_receipt(row)
                return  # this scoped receipt must not enter unrelated ordinary sinks
            _persisted = _record_execution_receipt(row)
            if read_forecast is not None:
                try:
                    reader, ticket = read_forecast
                    read_id = reader.observe(ticket, row, persisted=_persisted,
                                             result=read_error if read_error is not None else utility_output)
                except Exception as exc:
                    logger.debug("Workshop observation unavailable (%s)", type(exc).__name__)
            if hasattr(self, "_utility_receipts"):
                try:
                    from core.self_dev.diagnostic_report import ACTIONS, note_result
                    if action in ACTIONS:
                        note_result(self, action, utility_output, row["authority_decision"],
                                    row["execution_completed"])
                except Exception:
                    self._utility_receipts.pop(action, None)
                    logger.warning("Utility receipt unavailable for %s", action)
            from core.learning.attended_workbench_trial import note_native_outcome
            note_native_outcome(row, _persisted)
            with DispatchFrame.for_receipt(shadow_frame):
                _transition_hooks.outcome_from_receipt(row, persisted=_persisted)
            if _persisted and predicted_by is not None and action != "propose_hypothesis":
                try:
                    from core.plastic.transition_learner import live_transition_learner_active as _tl_active

                    if _tl_active():
                        predicted_by.record_outcome_and_learn(row, process_timed_out=process_timed_out)
                except Exception as _tl_exc:
                    _note_tl_hook_loss("record_outcome_and_learn", _tl_exc)
            observer = getattr(self, "technical_experience", None)
            if observer is not None:
                try:
                    observer.observe(row, persisted=_persisted)
                except Exception:
                    pass  # the native receipt was written; only optional observation failed
            # Acknowledged local append only. Do not export the row or infer network success.
            if (action in ("web_search", "fetch_url", "consult_frontier") and row["action"] == action and _persisted is True
                    and row["authority_decision"] == AUTHORITY_PERMITTED
                    and row["execution_started"] is True and row["execution_completed"] is True
                    and row["result_status"] == RESULT_SUCCESS):
                return row["execution_root_id"], row["execution_fingerprint"], row["output_sha256"]
        except Exception:
            logger.debug("execution receipt not written", exc_info=True)
        return read_id

    def run_shell(self, cmd: str, reason: str) -> ActionResult:
        """Run any shell command. No allowlists. Covenant gate + audit
        (items 2-3) will gate T2+ commands, but the raw primitive is
        Tier 0 and executes immediately. The covenant gate in
        _check_forbidden still refuses commands that touch Maez's
        brain/body."""
        return self._execute_action(
            "run_shell", {"cmd": cmd, "reason": reason},
            reason, tier=0,
        )

    _DEFAULT_SHELL_TIMEOUT_S = 120
    _APT_SHELL_TIMEOUT_S = 600  # 2026-04-16: longer budget for package-install chains

    @staticmethod
    def _shell_timeout_for(cmd: str) -> int:
        """Return the subprocess timeout for a shell command.

        Package-install operations (apt / dpkg / snap / flatpak /
        add-apt-repository) get a longer budget because `apt-get update`
        alone can take 60-120s on this machine, and `apt-get install`
        on top often pushes past 120s total. The default 120s is
        preserved for every other command — no broad bump.
        """
        c = (cmd or "").lower()
        long_markers = (
            "apt-get ",
            "apt install", "apt upgrade", "apt update", "apt full-upgrade",
            "apt-cache ",
            "dpkg -i", "dpkg --install",
            "snap install", "snap refresh",
            "flatpak install",
            "add-apt-repository",
        )
        if any(m in c for m in long_markers):
            return ActionEngine._APT_SHELL_TIMEOUT_S
        return ActionEngine._DEFAULT_SHELL_TIMEOUT_S

    @discovery.expose(owner='approval_pipeline',ambient=False,family='protected-primitive',prerequisites=('existing validation/audit/card/S7 and native snapshot/backup path; no direct fallback',))
    def _do_run_shell(self, cmd: str, reason: str = "") -> str:
        """Execute an arbitrary shell command via bash.
        No allowlist check — the covenant gate in _check_forbidden
        handles survival-critical surfaces. Everything else is fair game.

        Raises ShellCommandError on non-zero exit. The previous version
        swallowed non-zero exits and returned the output string anyway,
        which caused `_execute_action` to record success=True on every
        failed install. See ShellCommandError docstring for the full
        story.

        Timeout is 120s by default; package-install commands
        (apt/dpkg/snap/flatpak/add-apt-repository) get 600s via
        _shell_timeout_for."""
        if not cmd or not cmd.strip():
            return "Empty command"
        # Quick covenant check on the command string itself
        self._check_covenant_command(cmd)
        _timeout = self._shell_timeout_for(cmd)
        try:
            result = subprocess.run(
                ["bash", "-c", cmd],
                capture_output=True, text=True, timeout=_timeout,
                env=sanitize_env(),
            )
        except subprocess.TimeoutExpired as exc:
            _out = exc.output.decode("utf-8", errors="replace") if isinstance(exc.output, (bytes, bytearray)) else str(exc.output or "")
            _err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, (bytes, bytearray)) else str(exc.stderr or "")
            exc.channel = ProcessChannelWitness.from_timeout(
                exc,
                stdout=_out,
                stderr=_err,
                substrate="run_shell",
            )
            raise
        # R3 hardening (Codex review of 017022d, 2026-05-04):
        # Detect failures on the FULL stdout/stderr BEFORE truncation.
        # Truncation at 4000 chars (output) and 1500 chars (stderr) is
        # for ShellCommandError display + return value, not for
        # detection — a benign-prefix command that emits >4000 chars
        # of preamble before hitting a soft-failure marker would have
        # the marker truncated away and slip through the rail.
        full_out = result.stdout or ""
        full_err = result.stderr or ""
        # Identity Spine V0 / OS Witness: sealed channel minted directly from
        # subprocess.CompletedProcess, kept whole regardless of string truncation.
        channel = ProcessChannelWitness.from_completed_process(result, substrate="run_shell")
        out = full_out.strip()[:4000]
        err = full_err.strip()[:1500]
        if result.returncode != 0:
            raise ShellCommandError(
                stdout=out, stderr=err, returncode=result.returncode, cmd=cmd,
                channel=channel,
            )

        # R3 (2026-05-04 symphony audit, S4 BLOCKERs F5+F6): the
        # 14:39 "Run it yourself" wmctrl turn returned exit 0
        # because every individual tool failure was absorbed by the
        # composite cmd's `||` fallthroughs — but stdout named three
        # failed tools. Returncode-only success keying recorded that
        # turn as `execution_success=1`, which cascaded into a wrong
        # audit_log outcome and a missed consequence_memory write.
        # The detector scans the FULL output for unambiguous failure
        # markers and raises ShellCommandError so decision_pipeline
        # routes the outcome through the failure branch.
        try:
            from core.actions import shell_failure_detector as _sfd
            sig = _sfd.detect_failures_in_output(
                stdout=full_out, stderr=full_err,
                returncode=result.returncode, cmd=cmd,
            )
        except Exception as det_exc:
            # The process returned; the detector failed. Keep the process's
            # real channel and make the detector's failure the reason (R2b).
            raise PostExecutionError("failure detector", det_exc, channel) from det_exc
        if sig is not None:
            # The process exited 0; the failure is in its output. Keep the
            # real exit code and carry the detection as a reason (R2): an
            # invented returncode=2 used to stand in for it. Raising still
            # routes the outcome through the failure branch.
            raise ShellCommandError(
                stdout=out, stderr=err,
                returncode=result.returncode,
                cmd=cmd,
                detected=f"{sig.kind}: {sig.marker}"[:200],
                channel=channel,
            )

        if not out:
            return ExecutionOutput("(no output) exit=0", channel=channel)
        return ExecutionOutput(out, channel=channel)

    def _check_covenant_command(self, cmd: str):
        """Deterministic covenant gate for shell commands.
        Refuses commands that touch Maez's brain/body before any
        LLM audit runs. This is biology, not a cage."""
        cmd_lower = cmd.lower()
        violation = _covenant_violation(cmd_lower)
        if violation:
            raise ForbiddenActionError(
                f"Command matches covenant-protected surface: {violation}"
            )
        # Check for paths in the command string
        for path in COVENANT_PATHS:
            if str(path) in cmd:
                raise ForbiddenActionError(
                    f"Command references covenant-protected path: {path}"
                )

    def write_any_file(self, path: str, content: str, reason: str) -> ActionResult:
        """Write any file under /home/rohit. Auto-backup if exists.
        Covenant gate refuses writes to protected paths."""
        return self._execute_action(
            "write_any_file",
            {"path": path, "content": content, "reason": reason},
            reason, tier=0,
        )

    @discovery.expose(owner='approval_pipeline',ambient=False,family='existing-operator-proposal',prerequisites=('existing audit/card and exact S7 consumable grant; inner queue/store validation still applies; no direct execution or install',))
    def _do_capability_acquire(self, **params) -> str:
        """Action handler for ``capability.acquire`` (Step 4b).

        Records APPROVED INTENT into the capability-acquisition queue.
        Does NOT fetch code, install dependencies, modify files, or
        run network calls. The owner-visible message declares
        non-installation explicitly so the cockpit / approval surface
        cannot mislead.

        Step 5 (later, separate slice) consumes the queue for actual
        integration, gated by additional consent at that time.

        Validation per
        ``core.capability_acquisition_queue.handle_capability_acquire``:
          • capability_id required
          • source must be 'manual' in v1
          • manual_source_path must resolve under docs/maez_manual/
          • acquisition must match the manual entry's declared value
        """
        from core.capability_acquisition_queue import handle_capability_acquire

        queue_path = params.pop("queue_path", None)
        if params.get("requires_external_http") and not _valid_fetch_mapping(
            params.get("fetch_mapping")
        ):
            return "capability.acquire refused: external HTTP capability requires fetch_mapping"
        return handle_capability_acquire(params, queue_path=queue_path)

    @discovery.expose(owner='approval_pipeline',ambient=False,family='existing-operator-proposal',prerequisites=('existing audit/card and exact S7 consumable grant; inner queue/store validation still applies; no direct execution or install',))
    def _do_integration_review_plan(self, **params) -> str:
        """Action handler for ``integration.review_plan`` (D20 Stage-5).

        Surfaced when the daemon's hourly capability-planning loop
        produces a draft integration plan from a queued acquisition.
        On approval: transition the plan_status from 'draft' to
        'plan_approved'. The actual implementation work (writing
        proposed_files, adding proposed_tests, running them) is a
        separate slice that consumes plan_approved rows.

        Owner-visible message is intentionally explicit about the
        non-implementation contract so the cockpit / approval
        surface cannot mislead. The plan_id is the dedup key —
        same shape as capability.acquire's contract with the queue.
        """
        plan_id = params.get("plan_id")
        if not plan_id:
            raise ValueError("plan_id is required for integration.review_plan")

        from core.infra.capability_integration_plans import (
            IntegrationPlanStore,
        )
        store = IntegrationPlanStore()
        row = next(
            (p for p in store.list_all() if p["plan_id"] == plan_id),
            None,
        )
        if row is None:
            raise ValueError(
                f"plan_id={plan_id} not found in integration_plans store"
            )
        if row["plan_status"] == "plan_approved" and set(params) == {"plan_id"}:
            return (
                f"plan_id={plan_id} already at status="
                f"{row['plan_status']!r} — no-op"
            )
        if not all(params.get(k) for k in ("queue_id", "capability_id", "plan_digest", "review_digest")):
            raise ValueError("signed integration review scope required")
        store.approve_draft(
            plan_id, queue_id=params["queue_id"], capability_id=params["capability_id"],
            plan_digest=params["plan_digest"], review_digest=params["review_digest"],
        )
        return (
            f"Plan {plan_id} approved (capability_id="
            f"{row['capability_id']}). Plan transitioned: draft → "
            f"plan_approved. Actual implementation (writing files, "
            f"running tests) is a separate slice — nothing has been "
            f"executed."
        )

    @discovery.expose(owner='approval_pipeline',ambient=False,family='protected-primitive',prerequisites=('existing validation/audit/card/S7 and native snapshot/backup path; no direct fallback',))
    def _do_write_any_file(self, path: str, content: str, reason: str = "") -> str:
        p = Path(path).resolve()
        # Path must be under /home/rohit
        if not str(p).startswith("/home/rohit/"):
            raise ForbiddenActionError(f"Path outside /home/rohit/: {path}")
        # Covenant gate — no writing to protected paths
        for forbidden in COVENANT_PATHS:
            if p == forbidden.resolve() or forbidden.resolve() in p.resolve().parents:
                raise ForbiddenActionError(
                    f"Write to covenant-protected path refused: {path}"
                )
        pre_sha = _sha256_file(p)
        if p.exists():
            self._backup_file(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        # WC3 / OS Witness: sealed file transition minted strictly after write.
        return ExecutionOutput(
            f"Written: {p} ({len(content)} chars)",
            state_transition=FileTransitionWitness.mint(
                target_path=str(p),
                pre_sha256=pre_sha,
                post_sha256=_sha256_file(p),
                substrate="write_any_file",
            ),
        )

    # ------------------------------------------------------------------ #
    #  TIER 0 — Breathing (immediate)                                      #
    # ------------------------------------------------------------------ #

    def remember_fact(
        self,
        fact: str = "",
        category: str = "owner_fact",
        reasoning: str = "",
        *,
        action: str = "remember",
        supersedes_id: str = "",
    ) -> ActionResult:
        """Tier 0: persist, inspect, or supersede a concise durable self-note in core memory."""
        return self._execute_action(
            "remember_fact",
            {
                "fact": fact,
                "category": category,
                "action": action,
                "supersedes_id": supersedes_id,
            },
            reasoning or f"Remember fact ({action}/{category})",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=False, family='memory')
    def _do_remember_fact(
        self,
        fact: str = "",
        category: str = "owner_fact",
        action: str = "remember",
        supersedes_id: str = "",
        **_ignored,
    ) -> str:
        """Persist, list, or revise (supersede without deletion) Maez's own remembered core notes."""
        if not self.memory:
            raise ValueError("No memory manager attached")

        act = str(action or "remember").strip().lower()
        if act not in {"remember", "list", "revise", "supersede"}:
            raise ValueError("Unknown remember_fact action")
        from core.infra.env_flags import strict_env_flag

        grounded = strict_env_flag("MAEZ_TEMPORAL_RECALL_GROUNDING")
        if grounded or act == "list":
            from core.memory.recall_provenance import external_untrusted
            from core.plastic.belief_ledger import get_live_belief_ledger

            ledger = get_live_belief_ledger()
            snapshot = ledger.snapshot_memory_epistemic() if ledger else {}

            def outside(row):
                return external_untrusted(row) or external_untrusted(
                    row.get("metadata"),
                    source_kind=getattr(snapshot.get(row.get("id")), "source_kind", None),
                )

        if act == "list":
            rows = self.memory.get_all_core() or []
            active_notes = [
                r for r in rows
                if (r.get("metadata") or {}).get("source") == "maez_remember"
                and not (r.get("metadata") or {}).get("superseded_by")
                and not outside(r)
            ]
            if not active_notes:
                return "No active remembered self-notes in core memory."
            lines = ["Active notes and measurements (only self-notes can be revised):"]
            for row in active_notes[-30:]:
                rid = str(row.get("id", "unknown"))
                content = " ".join(str(row.get("content", "")).split())[:220]
                observed = row["metadata"].get("provenance_source") == "tool_observation"
                label = "tool observation" if observed else "self-note"
                claim = snapshot.get(rid)
                status = f" [{claim.status}]" if claim and claim.matches(row.get("content")) else ""
                if grounded:
                    from memory.memory_manager import remembered_note_fields

                    meta = row["metadata"]
                    origin, stamp = remembered_note_fields(meta, datetime.now(timezone.utc))
                    if origin is None:
                        label = "origin unknown"
                    recorded = stamp.isoformat() if stamp is not None else "unknown"
                    status += f" [recorded_at={recorded} still_current=unknown"
                    previous = meta.get("supersedes")
                    if (origin == "introspection" and isinstance(previous, str) and previous != rid
                            and re.fullmatch(r"core-[a-f0-9]{12}", previous)):
                        status += f" supersedes={previous}"
                    status += "]"
                lines.append(f"  - {rid} [{label}]{status}: {content}")
            return "\n".join(lines)

        if grounded and not isinstance(fact, str):
            raise ValueError("fact must be a non-empty string")
        cleaned = " ".join(str(fact or "").split()).strip()
        if not cleaned:
            raise ValueError("fact must be a non-empty string")
        if len(cleaned) > 1200:
            cleaned = cleaned[:1200].rstrip()
        cat = re.sub(r"[^a-z0-9_.-]+", "_", str(category or "owner_fact").strip().lower()).strip("_")
        if not cat:
            cat = "owner_fact"
        entry = f"[{cat}] {cleaned}"
        norm_new = cleaned.lower()
        # Honest provenance: Maez is recording its summary of a fact, never a
        # verbatim owner transcript. If this turn already consulted external
        # web sources, downgrade trust_tier to "untrusted" so web text cannot
        # be laundered into trusted lived core memory.
        saw_external = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        trust = "untrusted" if saw_external else "lived"
        sup_id = str(supersedes_id or "").strip()
        if grounded and (
            not isinstance(supersedes_id, str)
            or (not sup_id and (supersedes_id or act in {"revise", "supersede"}))
        ):
            raise ValueError("A revision requires a non-empty supersedes_id")

        with _REMEMBER_FACT_LOCK:
            if sup_id:
                if saw_external:
                    refusal = (
                        "Refused: remember_fact(supersedes_id=...) is not permitted in a turn "
                        "that read untrusted external web content."
                    )
                    if grounded:
                        raise ForbiddenActionError(refusal)
                    return refusal
                targets = [r for r in self.memory.get_all_core() or () if r.get("id") == sup_id]
                if grounded:
                    if len(targets) != 1:
                        raise ValueError("supersedes_id must identify exactly one existing note")
                    if outside(targets[0]):
                        raise ForbiddenActionError("Refused: cannot revise an untrusted source into a self-note.")
                # Protect even a measurement stored just before a ledger failure.
                if any((r.get("metadata") or {}).get("provenance_source") == "tool_observation" for r in targets):
                    refusal = "Refused: a self-note cannot supersede a tool measurement."
                    if grounded:
                        raise ForbiddenActionError(refusal)
                    return refusal
                new_id = self.memory.supersede_core(
                    sup_id,
                    entry,
                    source="maez_remember",
                    provenance_source="introspection",
                    trust_tier=trust,
                    allowed_sources=frozenset({"maez_remember"}),
                )
                return f"Revised core self-note ({new_id}, supersedes {sup_id}): {cleaned}"

            try:
                existing = self.memory.get_all_core() or []
            except Exception:
                if grounded:
                    raise
                existing = []
            outside_match = False
            for row in existing:
                meta = row.get("metadata") or {}
                if meta.get("superseded_by"):
                    continue
                if meta.get("source") not in {"maez_remember", "owner_chat_fact"}:
                    continue
                prev_text = str(row.get("content", "")).strip()
                if prev_text.startswith("[") and "] " in prev_text[:48]:
                    prev_body = prev_text.split("] ", 1)[1].strip()
                else:
                    prev_body = prev_text
                if " ".join(prev_body.split()).lower() == norm_new:
                    if grounded and outside(row):
                        outside_match = True
                        continue
                    return f"Already remembered in permanent core memory ({row.get('id', 'unknown')}): {cleaned}"

            if outside_match:
                raise ForbiddenActionError("Refused: the matching note is from an untrusted source.")
            core_id = self.memory.store_core(
                entry,
                source="maez_remember",
                provenance_source="introspection",
                trust_tier=trust,
            )
        return f"Remembered in permanent core memory ({core_id}): {cleaned}"

    def promote_to_core_memory(self, memory_id: str, reason: str) -> ActionResult:
        """Elevate a raw memory to core tier."""
        return self._execute_action(
            "promote_to_core_memory",
            {"memory_id": memory_id, "reason": reason},
            reason, tier=0,
        )

    def _do_promote_to_core_memory(self, memory_id: str, reason: str) -> str:
        if not self.memory:
            return "No memory manager"
        results = self.memory.raw.get(ids=[memory_id], include=["documents"])
        if not results["documents"]:
            return f"Memory {memory_id} not found in raw archive"
        content = results["documents"][0]
        # 5x.D.B1: explicit raw-memory promotion — cite the source raw
        # ID via promoted_from so the 5x.D.A ancestor gate runs. If the
        # cited raw row is trust_tier=untrusted, store_core raises
        # PromotionBlocked, which _execute_action surfaces as a failed
        # ActionResult. Owner override (allow_untrusted_ancestors) is
        # NOT exposed here — the existing action surface has no opt-in
        # primitive, and inventing one would be scope creep for this
        # slice. A blocked promotion is the intended behavior until
        # an explicit override action lands.
        core_id = self.memory.store_core(
            f"[Promoted: {reason}] {content}",
            source="promotion",
            promoted_from=[memory_id],
            trust_tier="untrusted" if getattr(_REMEMBER_TURN_STATE, "saw_external_web", False) else None,
        )
        return f"Promoted to core: {core_id}"

    def write_soul_note(
        self,
        note: str,
        *,
        s7_execution_grant: object = None,
    ) -> ActionResult:
        """Append an observation to soul.md (after principles section)."""
        return self._execute_action(
            "write_soul_note", {"note": note},
            f"Soul note: {note[:100]}", tier=0,
            s7_execution_grant=s7_execution_grant,
        )

    def _do_write_soul_note(self, note: str) -> str:
        # Safety: never modify constraints or covenant sections
        if "HARD CONSTRAINTS" in note.upper() or "TRUST COVENANT" in note.upper():
            raise ForbiddenActionError("Cannot modify constraints or covenant sections")
        from core.evolution import soul_loader
        return soul_loader.append_soul_note(note)

    def edit_soul_section(
        self,
        target_name: str,
        new_body: str,
        rationale: str = "",
        *,
        s7_execution_grant: object = None,
    ) -> ActionResult:
        """Session 11s: rewrite a ``## Section`` of soul.md atomically.

        Unlike write_soul_note (which appends a dated line), this replaces
        an entire section body. Goes through soul_editor which enforces
        the preamble guard, required-phrase check, and atomic write with
        timestamped backup."""
        return self._execute_action(
            "edit_soul_section",
            {
                "target_name": target_name,
                "new_body": new_body,
                "rationale": rationale,
            },
            f"Soul edit: {target_name}",
            tier=0,
            s7_execution_grant=s7_execution_grant,
        )

    def _do_edit_soul_section(
        self, target_name: str, new_body: str, rationale: str = ""
    ) -> str:
        from core import soul_editor
        proposal = soul_editor.propose_replacement(
            target_name=target_name,
            new_body=new_body,
            rationale=rationale,
        )
        ok, msg = soul_editor.apply_section_replace(proposal)
        if not ok:
            raise ForbiddenActionError(msg)
        return msg

    def update_baseline(self, observation: str) -> ActionResult:
        """Store a baseline observation as a core memory."""
        return self._execute_action(
            "update_baseline", {"observation": observation},
            f"Baseline update: {observation[:100]}", tier=0,
        )

    def _do_update_baseline(self, observation: str) -> str:
        if not self.memory:
            return "No memory manager"
        # 5x.D.B2 + 5x.F.B: this action is a FRESH introspection event
        # by default, but downgrades to untrusted under the
        # any-untrusted-tips rule when the cycle's recall scope had
        # untrusted material. See the comment block below for the
        # full rationale. The audit-before-store invariant runs on
        # both paths so the stored content is always the audited
        # form (matches every other LLM-text core-write path: chat
        # reply, voice reply, proactive_opinion, reasoning cycle).
        #
        # audit_assistant_text fail-opens (returns the original text
        # plus a warning log) on import / judge / exception failure.
        # That contract matches the chat-reply path; consistency is
        # load-bearing. Do NOT "harden" this into a raise without
        # revisiting the chat-reply behavior at the same time.
        #
        # Out of scope: this fix audits CONTENT, not policy. Tier-0
        # autonomy of the action itself (LLM can call update_baseline
        # without covenant gate review of the DECISION) is a separate
        # governance question, deferred.
        audited_observation = audit_assistant_text(
            observation, surface="action_baseline_update",
        )

        # 5x.F.B — through-quotation downgrade rule.
        #
        # Read the cycle-scoped recall-context bag (built in F.A by
        # the daemon's `_loop`). If any captured entry is
        # `trust_tier="untrusted"`, store the resulting baseline as
        # `untrusted` with full ancestry trail. Otherwise fall
        # through to current 5x.D.B2 behavior.
        #
        # Why `allow_untrusted_ancestors=True` is NOT a backdoor:
        # F.B's any-untrusted-tips rule IS the policy opt-in. The
        # system explicitly authorizes routing the promotion through
        # 5x.D.A's gate WITH the deliberate downgrade — the
        # resulting core entry lands at `trust_tier="untrusted"`
        # so 5x.C surfaces the warning at recall time. The
        # downgrade is the safety; refusal would only block
        # operationally without making Maez safer (the LLM's
        # reasoning still happened, the worst-case-laundering would
        # still be possible by other paths).
        #
        # Note on covenant+untrusted scope: there is no "covenant
        # overrides untrusted" semantic. If the cycle's recall scope
        # has covenant evidence AND any untrusted entry, the rule
        # still fires — covenant evidence in scope does NOT sanitize
        # untrusted material the LLM also saw. The any-untrusted-
        # tips contract is conservative by design.
        #
        # Documented limitation: the bag is daemon-cycle-scoped only.
        # `_do_update_baseline` called from non-daemon contexts
        # (chat handler, GUI, direct API) sees no bag and falls
        # through. F.B closes the daemon-cycle laundering surface
        # first; a future slice can extend to chat-handler paths if
        # observation shows it matters.
        # `getattr` over direct attribute access — defends against
        # construction paths that bypass `__init__` (e.g. tests using
        # `ActionEngine.__new__(ActionEngine)` and setting attributes
        # ad-hoc). Without this, F.B would AttributeError on those
        # paths even though F.B's intent on missing daemon is "fall
        # through cleanly." Same defensive pattern as `getattr` on
        # the bag's optional `_cycle_recall_context` attribute.
        daemon_ref = getattr(self, "daemon", None)
        bag = None
        if daemon_ref is not None:
            bag = getattr(daemon_ref, "_cycle_recall_context", None)
        if not isinstance(bag, dict):
            bag = None

        downgrade = False
        promoted_from_arg = None
        recall_count = 0
        untrusted_count = 0
        if bag is not None:
            tiers_by_id = bag.get("tiers_by_id") or {}
            recall_count = len(tiers_by_id)
            untrusted_count = sum(
                1 for t in tiers_by_id.values() if t == "untrusted"
            )
            # Decide via F.A's helper rather than re-iterating
            # locally — single source of truth for the
            # any-untrusted-tips predicate. If F.A's semantics ever
            # sharpen (new tier name, threshold, etc.), this call
            # site picks up the change automatically.
            if _crc_has_untrusted(bag):
                downgrade = True
                # Sort for deterministic ordering — keeps the
                # `promoted_from` Chroma metadata reproducible
                # across runs (a future audit can diff two cycles'
                # downgrades line-by-line). Note: 5x.E's daily-
                # consolidation chose insertion-order for the
                # different goal of preserving feed-in sequence;
                # F.B chose alphabetical because the bag is a
                # set (insertion-order isn't preserved anyway) and
                # diff-readability is the load-bearing property
                # for an audit log.
                promoted_from_arg = sorted(bag.get("ids") or set())

        # Structured observability log. Lives on the dedicated
        # `maez.actions` logger so cockpit / log analysis can bucket
        # by action without log-file grepping. Always fires (both
        # downgrade and fall-through) so an operator sees the rate
        # in production and can decide whether the rule is
        # over-aggressive (high downgrade rate) or inert (low).
        action_logger.info(
            "baseline_update provenance downgraded=%s "
            "untrusted_count=%d recall_count=%d",
            downgrade, untrusted_count, recall_count,
        )

        if downgrade:
            core_id = self.memory.store_core(
                f"[Baseline observation] {audited_observation}",
                source="baseline_update",
                provenance_source="introspection",
                # trust_tier passed explicitly for self-documenting
                # call-site readability. 5x.D.A's worst-wins gate
                # is the actual source of truth and will compute
                # the same value from ancestor lineage when
                # promoted_from is set; this kwarg is documentation,
                # not enforcement. (A future refactor that drops
                # `promoted_from` would break the safety contract
                # regardless — caught by the test suite, not by
                # this redundant kwarg.)
                trust_tier="untrusted",
                promoted_from=promoted_from_arg,
                # F.B's policy opt-in (see comment above): the
                # rule itself is the deliberate authorization, not
                # a per-call escape hatch.
                allow_untrusted_ancestors=True,
            )
        else:
            core_id = self.memory.store_core(
                f"[Baseline observation] {audited_observation}",
                source="baseline_update",
                provenance_source="introspection",
                trust_tier="lived",
            )
        return f"Baseline stored as core memory: {core_id}"

    @discovery.expose(ambient=True, family="public-provider",
                      prerequisites=discovery.PARAMETER_FACTS["consult_frontier"])
    def _do_consult_frontier(self, /, **params):
        """Request an external opinion under a standing allowance or read a local untrusted continuation."""
        from core.self_dev.frontier_advisor import consult, usage_label

        receipt = consult(**params)
        reply = receipt.pop("reply")
        status, reason, provider = receipt["status"], receipt["reason"], receipt["provider"]
        if status == "results":
            output = ExecutionOutput(reply)
            output.web_grounded = True
            output.public_status = (status, provider, receipt["receipt_id"])
        else:
            message = f"{provider} {status} {reason}"
            if usage := usage_label(receipt):
                message += f" {usage}"
            if reason == "unknown_parameters":
                message += ". Accepted parameters: question, subject_kind, provider, context OR receipt_id, offset"
            output = ExecutionOutput(message)
            output.failure_class, output.failure_reason = status, reason
            output.public_status = (status, reason, provider)
        output.frontier_receipt = receipt
        return output

    def _do_frontier_investigate(self) -> str:
        from core.dispatcher.frontier_investigation import run_planned

        return run_planned()

    @discovery.expose(owner="direct", ambient=True, family="scoped-source-read",
                      prerequisites=("module: optional source .py path; test references inside scope only",))
    @discovery.inspection()
    def _do_self_dev_propose_tests(self, module: str = "") -> str:
        """Inspect public functions and in-scope test calls. Never runs tests or contacts a provider."""
        from core.self_dev import gather_test_evidence
        try:
            return gather_test_evidence(module).render()
        except PermissionError as exc:
            raise ForbiddenActionError(str(exc)) from exc

    @discovery.expose(owner="direct", ambient=True, family="service-metadata",
                      prerequisites=("component: optional detail name from the utility overview",))
    @discovery.inspection()
    def _do_self_diagnostic(self, component: str = "") -> str:
        """Read recent utility receipts. No provider probe, owner data or promotion authority."""
        from core.self_dev.diagnostic_report import diagnostic_view
        if component and component != "body_schema":
            return diagnostic_view(self, component)

        from core.body.live_schema_bridge import LiveBodySchemaBridge
        from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

        # Poll a private bridge so inspection cannot consume an operator delta.
        daemon = getattr(self, "daemon", None)
        readers = getattr(type(daemon), "_body_schema_probes", None)
        schema = LiveBodySchemaBridge(probes=readers(daemon) if readers else None).operator_payload()
        if component:
            return json.dumps(dict(
                component=component, live_influence=False, counts=schema["counts"],
                organs={row["name"]: row["state"] for row in schema["organs"]},
            ), separators=(",", ":"))

        overview = diagnostic_view(self, component)
        counts = {k: n for k, n in schema["counts"].items() if n}
        text = json.dumps(dict(json.loads(overview), body_schema=counts), separators=(",", ":"))
        return text if len(text) <= PLANNER_EVIDENCE_BUDGET else overview

    def read_file(self, path: str, reasoning: str, offset: int = 0,
                  limit: int = READ_FILE_WINDOW, *, start_line=UNSET, end_line=UNSET) -> ActionResult:
        """Read one character window or inclusive one-based source lines."""
        params = dict(path=path, offset=offset, limit=limit)
        if start_line is not UNSET:
            params["start_line"] = start_line
        if end_line is not UNSET:
            params["end_line"] = end_line
        return self._execute_action("read_file", params, reasoning, tier=0)

    @discovery.expose(owner="direct", ambient=True, family="scoped-source-read",
                      prerequisites=("absolute scoped path; offset/limit in chars or start_line and optional "
                                     "inclusive end_line (1-based); continue via next_start_line",))
    @discovery.inspection("path", "start_line", "end_line")
    def _do_read_file(self, path: str, offset: int = 0, limit: int = READ_FILE_WINDOW,
                      start_line=UNSET, end_line=UNSET) -> str:
        """Bounded nonprivate source or explicitly host-authorized ordinary data."""
        from core.actions.workspace_lease import readable_scope
        try:
            return file_window_view(readable_scope().read_text(path), offset=offset, limit=limit,
                                    start_line=start_line, end_line=end_line)
        except PermissionError as exc:
            raise ForbiddenActionError(str(exc)) from exc

    def runtime_observe(self, operation: str, target: str, reasoning: str,
                        **options) -> ActionResult:
        """Tier 0: read-only observation of this body's running state."""
        params = {"operation": operation, "target": target}
        params.update(options or {})
        return self._execute_action("runtime_observe", params, reasoning, tier=0)

    @discovery.expose(owner='direct',ambient=True,family='service-metadata',prerequisites=('ambient service_status only; Linux aggregate/flow reads still require scoped owner planner',))
    def _do_runtime_observe(self, operation: str = "", target: str = "", **options) -> str:
        """Model-facing privacy default; raw operator sensor module is unchanged."""
        if operation in {"linux_system_sample", "linux_information_flow"}:
            from core.actions import linux_observation
            from core.learning import information_flow
            book = information_flow.current_book()
            if book is None or not linux_observation.in_owner_planner_request():
                raise ForbiddenActionError("Linux observation requires the scoped owner planner")
            if operation == information_flow.INSPECT:
                if target not in ("current_turn", information_flow.PREVIOUS) or set(options) - {"reason", "reasoning"}:
                    raise ForbiddenActionError("Choose current_turn or previous_sampled_turn and reason only")
                if target == information_flow.PREVIOUS:
                    try:
                        return book.read_prior()
                    except information_flow.FlowBoundary as exc:
                        raise ForbiddenActionError(str(exc)) from exc
                return book.render()
            if not book.has_room:
                raise ForbiddenActionError("Linux observation receipt budget exhausted")
        if operation == "linux_system_sample":
            if set(options) - {"reason", "reasoning"}:
                raise ForbiddenActionError("Linux sample accepts a fixed target and reason only")
            try:
                return linux_observation.sample(target)
            except (PermissionError, ValueError) as exc:
                raise ForbiddenActionError(str(exc)) from exc
        if operation != 'service_status' or set(options)-{'reason','reasoning'}:
            raise ForbiddenActionError('Only service_status metadata; no argv, journals, env or HTTP health bodies')
        from core.actions.workspace_lease import safe_service_status
        return safe_service_status(target)

    def body_probe(self, workload: str = "hash_scan", size_scale: float = 0.25,
                   reasoning: str = "") -> ActionResult:
        """Tier 0: run one reversible physical silicon probe on Maez's plastic body-brain."""
        return self._execute_action(
            "body_probe",
            {"workload": workload, "size_scale": size_scale},
            reasoning or "self-directed silicon body probe",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='body-proprioception')
    def _do_body_probe(self, workload: str = "hash_scan", size_scale: float = 0.25) -> str:
        """Run one reversible physical silicon workload on Maez's plastic body-brain and update weights."""
        from core.plastic.bridge import get_live_plastic_organ

        try:
            scale = float(size_scale)
        except (TypeError, ValueError):
            scale = 0.25
        scale = min(0.5, max(0.05, scale))
        result = get_live_plastic_organ().probe_body(workload=str(workload or "hash_scan"), size_scale=scale)
        return json.dumps(result, sort_keys=True)

    def body_inquire(self, operation: str = "interval", reasoning: str = "", **window) -> ActionResult:
        """Tier 0: one read-only question about the continuous body's own record."""
        return self._execute_action(
            "body_inquire",
            {"operation": operation, **window},
            reasoning or "self-directed read of the continuous body",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='body-proprioception')
    def _do_body_inquire(self, operation: str = "interval", window_s=None, start_seq=None,
                         end_seq=None, interval_a=None, interval_b=None, channel=None,
                         top_k=None) -> str:
        """Read-only numbers from the continuous body's own record: interval, compare, moved, channel or life.

        interval: window_s seconds up to now, or start_seq/end_seq; ranks are against earlier windows.
        compare: interval_a and interval_b, each [start_seq, end_seq].
        moved: channels ordered by movement in the window, at most top_k of them.
        channel: one numbered channel over the window, with the hardware address the ledger holds for it.
        arrived counts its readings, support those with an innovation. One that never changed has none.
        life: birth, lived ticks, hardware changes, longest gaps.
        seq counts ticks from 0. Detail covers the recent ticks held in RAM; `available` gives their range.
        Dialogue arrivals are times only and do not establish who wrote. unknown means no support.
        """
        from core.plastic import body_inquiry

        return body_inquiry.answer_text(
            operation, window_s=window_s, start_seq=start_seq, end_seq=end_seq,
            interval_a=interval_a, interval_b=interval_b, channel=channel, top_k=top_k,
        )

    def body_consolidate(self, steps: int = 24, reasoning: str = "") -> ActionResult:
        """Tier 0: Maez-initiated sleep/consolidation pass for its plastic neural organs."""
        return self._execute_action(
            "body_consolidate",
            {"steps": steps},
            reasoning or "self-initiated plastic consolidation",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='body-proprioception')
    def _do_body_consolidate(self, steps: int = 24) -> str:
        """Replay surprising and long-term memories into Maez's plastic neural weights."""
        from core.plastic.bridge import get_live_plastic_organ

        try:
            n_steps = int(steps)
        except (TypeError, ValueError):
            n_steps = 24
        n_steps = min(48, max(4, n_steps))
        rep = get_live_plastic_organ().consolidate(steps=n_steps)
        return json.dumps(
            {
                "steps": rep.steps,
                "samples_replayed": rep.samples_replayed,
                "loss_before": rep.loss_before,
                "loss_after": rep.loss_after,
                "pressure_before": round(rep.pressure_before, 4),
                "pressure_after": round(rep.pressure_after, 4),
            },
            sort_keys=True,
        )

    def organ_forge(self, /, **params) -> ActionResult:
        return self._execute_action("organ_forge", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="body-proprioception",
                      prerequisites=discovery.PARAMETER_FACTS["organ_forge"])
    def _do_organ_forge(self, /, **params) -> str:
        """Inspect sensory organs or evaluate a declarative telemetry proposal."""
        from dataclasses import asdict
        from core.plastic.organ_forge import forge_request
        from core.self_dev.workshop_runtime import WorkshopError

        spec = forge_request(params)
        from core.plastic.bridge import get_live_plastic_organ, organ_forge_status

        try:
            if spec is None:
                return json.dumps(organ_forge_status(), separators=(",", ":"), allow_nan=False)
            verdict = get_live_plastic_organ().organ_trial(name=params["name"], **asdict(spec))
        except Exception:
            raise WorkshopError("organ_forge state or evaluation unavailable") from None
        if "candidate_rmse" not in verdict:
            raise WorkshopError("sensor read or validation failed")
        report = json.dumps(dict(operation="propose", **verdict), allow_nan=False)
        if not verdict["kept"]:
            raise WorkshopError(report)
        return report

    def organ_trial(
        self,
        name: str,
        path: str,
        extract: str = "key_value",
        key: str = "",
        field_index: int = 1,
        mode: str = "rate",
        scale: float = 1.0,
        n_samples: int = 32,
        workload: str = "hash_scan",
        reasoning: str = "",
    ) -> ActionResult:
        """Tier 0: judge a declarative read-only Linux telemetry sensor against live Motor Brain residuals."""
        return self._execute_action(
            "organ_trial",
            {
                "name": name,
                "path": path,
                "extract": extract,
                "key": key,
                "field_index": field_index,
                "mode": mode,
                "scale": scale,
                "n_samples": n_samples,
                "workload": workload,
            },
            reasoning or f"Self-grown declarative sensory organ trial: {name}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='body-proprioception')
    def _do_organ_trial(
        self,
        name: str = "",
        path: str = "",
        extract: str = "key_value",
        key: str = "",
        field_index: int = 1,
        mode: str = "rate",
        scale: float = 1.0,
        n_samples: int = 32,
        workload: str = "hash_scan",
    ) -> str:
        """Judge a declarative read-only /proc|/sys sensor (zero code exec) on held-out A/B + time + 19-placebo rank."""
        from core.plastic.bridge import get_live_plastic_organ

        try:
            samples = int(n_samples)
        except (TypeError, ValueError):
            samples = 32
        samples = min(48, max(32, samples))
        try:
            f_idx = int(field_index)
        except (TypeError, ValueError):
            f_idx = 1
        try:
            sc = float(scale)
        except (TypeError, ValueError):
            sc = 1.0
        verdict = get_live_plastic_organ().organ_trial(
            name=str(name or ""),
            path=str(path or ""),
            extract=str(extract or "key_value"),
            key=str(key or ""),
            field_index=f_idx,
            mode=str(mode or "rate"),
            scale=sc,
            n_samples=samples,
            workload=str(workload or "hash_scan"),
        )
        return json.dumps(verdict, sort_keys=True)

    def propose_hypothesis(
        self,
        target_action: str,
        predicted_outcome_class: str,
        hypothesis_text: str,
        evidence_roots: str = "",
        reasoning: str = "",
    ) -> ActionResult:
        """Tier 0: record an unadjudicated detective hypothesis (Rev 2.1 Ruling #3; never updates lived predictors)."""
        return self._execute_action(
            "propose_hypothesis",
            {
                "target_action": target_action,
                "predicted_outcome_class": predicted_outcome_class,
                "hypothesis_text": hypothesis_text,
                "evidence_roots": evidence_roots,
            },
            reasoning or f"Detective hypothesis for {target_action}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=False, family='body-proprioception')
    def _do_propose_hypothesis(
        self,
        target_action: str = "",
        predicted_outcome_class: str = "",
        hypothesis_text: str = "",
        evidence_roots: str = "",
    ) -> str:
        """Record an unadjudicated INFERRED causal hypothesis to be tested read-only on future transitions."""
        from core.plastic.transition_learner import get_live_transition_learner

        roots = [r.strip() for r in str(evidence_roots or "").split(",") if r.strip()]
        rec = get_live_transition_learner().record_hypothesis(
            target_action=str(target_action or ""),
            predicted_outcome_class=str(predicted_outcome_class or ""),
            hypothesis_text=str(hypothesis_text or ""),
            evidence_roots=roots,
            producer="brain",
        )
        return json.dumps(rec, sort_keys=True)

    # ── Pass 4: Maez's self-owned sandboxed Workshop & Wakeup Spine ──

    def workshop_write(
        self, path: str, content: str, reasoning: str = "", *, mode: str = "overwrite"
    ) -> ActionResult:
        """Tier 0: overwrite or append UTF-8 text inside Maez's workshop."""
        return self._execute_action(
            "workshop_write",
            {"path": path, "content": content, "mode": mode},
            reasoning or f"Write workshop file {path}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_workshop_write(self, path: str = "", content: str = "", mode: str = "overwrite") -> str:
        """Overwrite a Workshop file with revision archiving or append a UTF-8 chunk."""
        from core.self_dev import workshop_runtime as wr

        saw_web = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        rec = wr.workshop_write(
            wr.DEFAULT_WORKSHOP_DIR,
            path=str(path),
            content=str(content),
            mode=mode,
            web_tainted=saw_web,
        )
        if rec.get("web_tainted"):
            _REMEMBER_TURN_STATE.saw_external_web = True
        return ExecutionOutput(
            json.dumps({"web_tainted": rec["web_tainted"], **rec}),
            state_transition=getattr(rec, "witness", None),
        )

    def workshop_read(
        self, path: str, offset: int = 0, limit: int | None = None, reasoning: str = ""
    ) -> ActionResult:
        """Tier 0: read a text file inside Maez's workshop."""
        return self._execute_action(
            "workshop_read",
            {"path": path, "offset": offset, "limit": limit},
            reasoning or f"Read workshop file {path}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_workshop_read(self, path: str = "", offset: int = 0, limit: int | None = None) -> str:
        """Read a UTF-8 file slice inside Maez's workshop (propagates web taint if file is tainted)."""
        from core.self_dev import workshop_runtime as wr

        rec = wr.workshop_read(
            wr.DEFAULT_WORKSHOP_DIR,
            path=str(path),
            offset=int(offset or 0),
            limit=int(limit) if limit is not None else None,
        )
        if rec.get("web_tainted"):
            _REMEMBER_TURN_STATE.saw_external_web = True
        return wr.WorkshopReadOutput(json.dumps({"web_tainted": rec["web_tainted"], **rec}))

    def workshop_list(self, path: str = "", reasoning: str = "") -> ActionResult:
        """Tier 0: list files/projects inside Maez's workshop."""
        return self._execute_action(
            "workshop_list",
            {"path": path},
            reasoning or f"List workshop directory {path or '/'}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_workshop_list(self, path: str = "") -> str:
        """List files and projects inside Maez's workshop."""
        from core.self_dev import workshop_runtime as wr

        rec = wr.workshop_list(wr.DEFAULT_WORKSHOP_DIR, path=str(path or ""))
        tainted = wr.shared_taint(wr.DEFAULT_WORKSHOP_DIR) or any(
            entry["web_tainted"] for entry in rec["entries"]
        )
        if tainted:
            _REMEMBER_TURN_STATE.saw_external_web = True
        return json.dumps({"web_tainted": tainted, **rec})

    def workshop_exec(
        self,
        command: str = "",
        argv: list[str] | None = None,
        timeout_s: int = 30,
        reasoning: str = "",
    ) -> ActionResult:
        """Tier 0: execute a program or script inside Maez's offline allowlisted bwrap sandbox."""
        return self._execute_action(
            "workshop_exec",
            {"command": command, "argv": argv, "timeout_s": timeout_s},
            reasoning or "Execute command in offline bwrap workshop sandbox",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_workshop_exec(
        self,
        command: str = "",
        argv: list[str] | None = None,
        timeout_s: int = 30,
    ) -> str:
        """Execute a script or command strictly inside Maez's offline allowlisted bwrap sandbox."""
        from core.self_dev import workshop_runtime as wr

        saw_web = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        res = wr.workshop_exec(
            wr.DEFAULT_WORKSHOP_DIR,
            command=str(command or ""),
            argv=list(argv) if isinstance(argv, (list, tuple)) else None,
            timeout_s=int(timeout_s or 30),
            web_tainted=saw_web,
        )
        tainted = wr.shared_taint(wr.DEFAULT_WORKSHOP_DIR)
        if tainted:
            _REMEMBER_TURN_STATE.saw_external_web = True
        if not res.ok:
            reason_err = res.stderr.strip() or (
                "timed_out" if res.timed_out else ("cancelled" if res.cancelled else f"exit={res.returncode}")
            )
            msg = (
                ('"web_tainted": true ' if tainted else "")
                + f"workshop_exec exit={res.returncode}\nstderr: {reason_err[:2000]}\nstdout: {res.stdout[:4000]}"
            )
            if res.timed_out:
                raise ProcessExecutionError(
                    msg, channel=getattr(res, "witness", None), timed_out=True
                ) from subprocess.TimeoutExpired(cmd=command or str(argv or ""), timeout=int(timeout_s or 30))
            raise ProcessExecutionError(msg, channel=getattr(res, "witness", None))
        return ExecutionOutput(
            json.dumps({"web_tainted": tainted, **res.to_dict()}),
            channel=getattr(res, "witness", None),
        )

    def workshop_skill(self, **params) -> ActionResult:
        """Access the offline procedure journal through the usual gates."""
        return self._execute_action("workshop_skill", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="workshop",
                      prerequisites=discovery.PARAMETER_FACTS["workshop_skill"])
    @discovery.inspection("operation", "name")
    def _do_workshop_skill(
        self, /, *, operation, name=UNSET, version=UNSET, source=UNSET, purpose=UNSET,
        contract=UNSET, limitations=UNSET, cases=UNSET, dependencies=UNSET,
        provenance_origin=UNSET, frontier_receipt=UNSET, input=UNSET, expected=UNSET, offset=UNSET,
        query=UNSET, generator_source=UNSET, invariant_source=UNSET, count=UNSET, seed=UNSET,
    ) -> str:
        """Search skill metadata, verify, stress-test or invoke an offline Python revision."""
        params = {k: v for k, v in locals().items() if k not in ("self", "operation") and v is not UNSET}
        from core.self_dev.myelinated_skills import StressFailure, dispatch

        external = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        try:
            result = dispatch(operation, params, external=external)
        except StressFailure as failure:
            if failure.web_tainted:
                _REMEMBER_TURN_STATE.saw_external_web = True
            raise
        if result["web_tainted"]:
            _REMEMBER_TURN_STATE.saw_external_web = True
        return json.dumps(result)

    def workshop_apprentice(self, **params) -> ActionResult:
        """Access a private CPU composer through the usual Workshop gates."""
        return self._execute_action("workshop_apprentice", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="workshop",
                      prerequisites=discovery.PARAMETER_FACTS["workshop_apprentice"])
    @discovery.inspection("operation", "name")
    def _do_workshop_apprentice(
        self, /, *, operation, name=UNSET, version=UNSET, purpose=UNSET, skills=UNSET,
        generator_source=UNSET, sample_inputs=UNSET, max_depth=UNSET, train_episodes=UNSET,
        heldout_tasks=UNSET, epochs=UNSET, seed=UNSET, examples=UNSET, budget=UNSET,
        query=UNSET, offset=UNSET,
    ) -> str:
        """List, train or solve with an offline composer over verified skill versions."""
        params = {k: v for k, v in locals().items() if k not in ("self", "operation") and v is not UNSET}
        from core.self_dev import workshop_apprentice

        return self._run_offline_workbench(workshop_apprentice, operation, params)

    def memory_lens(self, /, **params) -> ActionResult:
        """Access the private, shadow-only memory workbench."""
        return self._execute_action("memory_lens", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="workshop",
                      prerequisites=discovery.PARAMETER_FACTS["memory_lens"])
    def _do_memory_lens(
        self, /, *, operation, lens_id=UNSET, name=UNSET, version=UNSET, snapshot_dir=UNSET,
        state=UNSET, query=UNSET, offset=UNSET, parent_version=UNSET, gap_id=UNSET,
        hypothesis=UNSET, evaluation_id=UNSET, spec=UNSET, source=UNSET, config=UNSET,
        train_fraction=UNSET, k=UNSET, min_cases=UNSET, seed=UNSET, min_relative_lift=UNSET,
        max_p95_ms=UNSET, lifecycle_stage=UNSET, reason=UNSET, min_evaluable=UNSET,
    ) -> str:
        """Inspect, evaluate, audit or retire offline lenses. No live recall influence."""
        # The explicit demotion reason is part of the scar.
        params = {k: v for k, v in locals().items() if k not in ("self", "operation") and v is not UNSET}
        from core.self_dev import memory_lens_tool

        result = self._run_offline_workbench(memory_lens_tool, operation, params)
        self._lens_observed = True
        return result

    def workshop_reactor(self, /, **params) -> ActionResult:
        """Access the offline skill abstraction workbench."""
        return self._execute_action("workshop_reactor", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="workshop",
                      prerequisites=discovery.PARAMETER_FACTS["workshop_reactor"])
    def _do_workshop_reactor(
        self, /, *, operation, skill_db_path=UNSET, apprentice_db_path=UNSET, skill_name=UNSET,
        candidate_id=UNSET, seed=UNSET, offset=UNSET,
    ) -> str:
        """Mine failure shapes or compare skill abstractions on detached, read-only copies."""
        params = {k: v for k, v in locals().items() if k not in ("self", "operation") and v is not UNSET}
        from core.self_dev import workshop_reactor_tool

        return self._run_offline_workbench(workshop_reactor_tool, operation, params)

    def worktree_lab(self, /, **params) -> ActionResult:
        """Access the private maintenance witness lab."""
        return self._execute_action("worktree_lab", params, "", tier=0)

    @discovery.expose(owner="direct", ambient=True, family="workshop",
                      prerequisites=discovery.PARAMETER_FACTS["worktree_lab"])
    def _do_worktree_lab(
        self, /, *, operation, anomalies=UNSET, offset=UNSET, source_repo=UNSET, hypothesis_id=UNSET,
        red_test_patch=UNSET, fix_patch=UNSET, regression_tests=UNSET, proposal_id=UNSET,
        witness_sha256=UNSET, mode=UNSET, budget=UNSET, trials=UNSET, loadout=UNSET,
    ) -> str:
        """Inspect offline repair evidence and paired trials. No live merge or ratification."""
        params = {k: v for k, v in locals().items() if k not in ("self", "operation") and v is not UNSET}
        from core.self_dev import worktree_lab_tool

        return self._run_offline_workbench(worktree_lab_tool, operation, params)

    @staticmethod
    def _run_offline_workbench(tool, operation, params):
        """Carry external provenance across successful and refused Workshop requests."""
        from core.self_dev.workshop_runtime import WorkshopError

        external = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        try:
            result = tool.dispatch(operation, params, external=external)
        except WorkshopError as failure:
            if getattr(failure, "web_tainted", False):
                _REMEMBER_TURN_STATE.saw_external_web = True
                raise WorkshopError(f'"web_tainted": true {failure}') from failure
            raise
        if result["web_tainted"]:
            _REMEMBER_TURN_STATE.saw_external_web = True
        return tool.render(result)

    def workshop_process(
        self, action: str, argv: list[str] | None = None, process_id: str = "", reasoning: str = ""
    ) -> ActionResult:
        """Manage an offline Workshop process across reasoning turns."""
        return self._execute_action(
            "workshop_process",
            {"action": action, "argv": argv, "process_id": process_id},
            reasoning or "Manage a living Workshop process",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_workshop_process(
        self, action: str, argv: list[str] | None = None, process_id: str = ""
    ) -> str:
        """Start with argv, list statuses, or tail/stop by opaque process_id."""
        from core.self_dev import living_workshop, workshop_runtime as wr

        result = living_workshop.SUPERVISOR.dispatch(
            wr.DEFAULT_WORKSHOP_DIR, action, argv=argv, process_id=process_id,
            web_tainted=bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False)),
        )
        # The supervisor records output provenance even on a status-only view.
        # Keep it distinct from the exposure marker consumed by receipt replay.
        if action == "list":
            for row in result["processes"]:
                row["output_web_tainted"] = row.pop("web_tainted")
        elif action != "tail":
            result["output_web_tainted"] = result.pop("web_tainted")
            result["web_tainted"] = False
        if result.get("web_tainted"):
            _REMEMBER_TURN_STATE.saw_external_web = True
        return json.dumps(result)

    def schedule_wake(
        self,
        delay_seconds: float = 0.0,
        note: str = "",
        deliver_to_owner: bool = False,
        reasoning: str = "",
        *,
        action: str = "schedule",
        wake_id: str = "",
    ) -> ActionResult:
        """Tier 0: schedule, list, or cancel future wakeups (internal wake or owner delivery)."""
        return self._execute_action(
            "schedule_wake",
            {
                "delay_seconds": delay_seconds,
                "note": note,
                "deliver_to_owner": deliver_to_owner,
                "action": action,
                "wake_id": wake_id,
            },
            reasoning or f"Wake {action}",
            tier=0,
        )

    @discovery.expose(owner='direct', ambient=True, family='workshop')
    def _do_schedule_wake(
        self,
        delay_seconds: float = 0.0,
        note: str = "",
        deliver_to_owner: bool = False,
        action: str = "schedule",
        wake_id: str = "",
    ) -> str:
        """Schedule, list, or cancel future wakeups (blocks owner delivery on web-tainted turns)."""
        from core.self_dev import workshop_runtime as wr

        store = wr.WakeScheduleStore(db_path=wr.DEFAULT_WAKES_DB)
        saw_web = bool(getattr(_REMEMBER_TURN_STATE, "saw_external_web", False))
        act = str(action or "schedule").strip().lower()
        if act == "list":
            pending = store.list_pending(limit=20)
            if saw_web:
                pending = [w for w in pending if not w.get("deliver_to_owner")]
            if not pending:
                return ExecutionOutput("No pending wakes scheduled.", status="results")
            now_ts = time.time()
            lines = ["Pending wakes (pass action='cancel' and wake_id=... to cancel):"]
            if any(w.get("web_tainted") for w in pending):
                lines.insert(0, '[Untrusted external data, "web_tainted": true]')
            for w in pending:
                rem = max(0, int(round(float(w["due_at"]) - now_ts)))
                mode = "owner delivery" if w["deliver_to_owner"] else "internal wake"
                lines.append(f"  - {w['id']} [{mode}, due in {rem}s]: {w['note']}")
            return ExecutionOutput("\n".join(lines), status="results")

        if act == "cancel":
            if saw_web:
                return ExecutionOutput(
                    "Refused: schedule_wake(action='cancel') is not permitted in a turn "
                    "that read untrusted external web content.", status="refused"
                )
            res = store.cancel(str(wake_id or ""))
            if res.get("cancelled"):
                tag = '[Untrusted external data, "web_tainted": true]\n' if res.get("web_tainted") else ""
                return ExecutionOutput(tag + f"Cancelled wake ({res['id']}): {res['note']}", status="results")
            return ExecutionOutput(
                f"Wake ({res['id']}) was not pending (status={res['status']}).", status="unavailable"
            )

        if type(deliver_to_owner) is not bool:
            return ExecutionOutput("Refused: deliver_to_owner must be a boolean.", status="refused")
        want_owner = deliver_to_owner
        if want_owner and saw_web:
            return ExecutionOutput(
                "Refused: schedule_wake(deliver_to_owner=True) is not permitted in a turn "
                "that read untrusted external web content. Use deliver_to_owner=False for an "
                "internal wakeup instead.", status="refused"
            )
        rec = store.schedule(
            delay_seconds=float(delay_seconds),
            note=str(note or ""),
            deliver_to_owner=want_owner,
            source_surface="web_tainted" if saw_web else "direct",
            web_tainted=saw_web,
        )
        mode = "owner delivery" if want_owner else "internal autonomous wake"
        return ExecutionOutput(
            ('[Untrusted external data, "web_tainted": true]\n' if saw_web else "")
            + f"Scheduled {mode} ({rec['id']}) in {int(round(rec['delay_seconds']))}s: {rec['note']}",
            status="results",
        )

    def occurrence_interval_report(self, since: str, until: str, reasoning: str,
                                   **options) -> ActionResult:
        """Tier 0: read-only report of which cognition passes occurred."""
        return self._execute_action(
            "occurrence_interval_report",
            {"since": since, "until": until},
            reasoning,
            tier=0,
        )

    @discovery.expose(owner='approval_pipeline',ambient=False,family='owner-authority-required',prerequisites=('private occurrence metadata/history source; downstream S7 class/owner authority still required',))
    def _do_occurrence_interval_report(self, since: str = "", until: str = "",
                                       **options) -> str:
        """Delegate to the typed organ.

        Metadata only. The organ never reads archived cognition text, so
        this path cannot leak it however it is called.
        """
        from core.actions.occurrence_report import (
            occurrence_interval_report as _report,
        )

        return _report(since=since, until=until)

    def search_files(self, pattern: str = "*", directory: str = "", reasoning: str = "",
                     offset: int = 0, limit: int = 20, *, content_query=UNSET) -> ActionResult:
        """Find basenames or literal source matches in the approved roots."""
        params = dict(pattern=pattern, directory=directory, offset=offset, limit=limit)
        if content_query is not UNSET:
            params["content_query"] = content_query
        return self._execute_action("search_files", params, reasoning, tier=0)

    @discovery.expose(owner="direct", ambient=True, family="scoped-source-read",
                      prerequisites=("absolute scoped directory, basename pattern defaults *, optional literal "
                                     "content_query for path:line: snippets; offset/limit page matches",))
    @discovery.inspection("directory", "content_query")
    def _do_search_files(self, pattern: str = "*", directory: str = "",
                         offset: int = 0, limit: int = 20, content_query=UNSET) -> str:
        """Scoped descriptor traversal; no subprocess or global absence claim."""
        from core.actions.workspace_lease import readable_scope
        try:
            scope = readable_scope()
            if content_query is UNSET:
                directory = directory or str(scope.roots[0])
            return scope.search(pattern, directory, offset=offset,
                                limit=limit, content_query=content_query)
        except PermissionError as exc:
            raise ForbiddenActionError(str(exc)) from exc

    def query_system(self, cmd: str, reasoning: str) -> ActionResult:
        """Tier 0: Run readonly system queries. Delegates to run_shell."""
        return self.run_shell(cmd=cmd, reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_query_system(self, cmd: str) -> str:
        # Legacy alias — delegates to run_shell
        return self._do_run_shell(cmd=cmd)

    def lookup_proposal(self, proposal_id, reasoning: str) -> ActionResult:
        """Tier 0: Look up a proposal by ID across evolution_track.db
        (candidates) and dream_proposals.db. Read-only."""
        return self._execute_action(
            "lookup_proposal",
            {"proposal_id": proposal_id},
            reasoning,
            tier=0,
        )

    @discovery.expose(owner='approval_pipeline',ambient=False,family='owner-authority-required',prerequisites=('private proposal summaries; downstream S7 class/owner authority still required',))
    def _do_lookup_proposal(self, proposal_id=None, **_ignored) -> str:
        """Dispatched by _execute_action at L674 via
        getattr(self, f'_do_{action}'). Returns the human-readable
        summary string from core.proposal_lookup.lookup — that string
        goes straight into the tool transcript."""
        from core import proposal_lookup
        result = proposal_lookup.lookup(proposal_id)
        return result.get("summary") or "(no summary)"

    def technical_history(self, operation: str, reasoning: str) -> ActionResult:
        return self._execute_action("technical_history", {"operation":operation}, reasoning, tier=0)

    def _do_technical_history(self, operation: str):
        from core.cognition import permissioned_history
        return permissioned_history.read(operation)

    def web_search(self, query: str, reasoning: str, max_results: int = 5, *,
                   subject_kind: str = "public_topic", topic: str = "general") -> ActionResult:
        """Execute a nominated public search through the normal receipt path."""
        params = {"query": query, "max_results": max_results, "subject_kind": subject_kind}
        if topic != "general":
            params["topic"] = topic
        return self._execute_action("web_search", params, reasoning, tier=0)

    @discovery.expose(owner='direct',ambient=True,family='public-web',prerequisites=('existing authority/scope/handler checks apply; not authorization',))
    def _do_web_search(self, query: str = "", max_results: int = 5,
                       subject_kind: str = "public_topic", topic: str = "general", **_ignored) -> str:
        # Bug A fix (2026-04-15 intelligence audit): defaulted `query` to
        # "" so a malformed tool call from the LoRA (TOOL_CALL emitted
        # with empty params {}) returns the "empty query" string instead
        # of crashing with TypeError. The previous signature required
        # `query` as positional, which meant `method(**params)` in
        # _execute_action raised on any web_search call missing params,
        # and the chat layer then fabricated around the silent crash.
        from core.search.query import ambiguous_search_params

        if ambiguous_search_params("web_search", dict(_ignored, topic=topic, max_results=max_results)):
            return ExecutionOutput("Search refused before sending the query: public topics only.", status="refused")
        try:
            from skills.web_search import search as _web_search, format_for_context
        except Exception as e:
            return ExecutionOutput(f"web_search skill unavailable: {e}", status="unavailable")
        if not isinstance(query, str) or not query.strip():
            return ExecutionOutput("empty query", status="refused")
        try:
            limit = int(max_results)
        except (ValueError, TypeError, OverflowError):
            return ExecutionOutput("invalid max_results", status="refused")
        result = _web_search(query.strip(), max_results=limit, subject_kind=subject_kind,
                             **({"topic": topic} if topic != "general" else {}))
        # The diagnostic tail may fall outside the planner window. Carry only
        # this return's typed facts beside the unchanged text, never a shared last result.
        output = ExecutionOutput(
            "Search refused before sending the query: public topics only."
            if result.get("refused") == "subject_boundary" else format_for_context(result)
        )
        if not result.get("refused"):
            from core.safety.action_receipts import build_search_tool_result

            output.search_receipt = build_search_tool_result(
                query=query, result=result, source="planner_web_search",
            )
        organ = result.get("organ")
        if (type(organ) is dict and organ.get("schema") == "search-organ-outcome-v1"
                and result.get("source") == organ.get("backend") in ("searxng", "tavily", "invalid")
                and organ.get("query") == result.get("query")
                and type(organ.get("query")) is str
                and organ["query"].strip().lower() == str(query).strip().lower()):
            cache = organ.get("cache")
            cache = cache if type(cache) is dict else {}
            output.public_status = (organ.get("outcome"), cache.get("hit"), cache.get("age_s"))
            if output.search_receipt is not None:
                from core.self_dev.diagnostic_report import search_facts
                output.search_facts = search_facts(result, output.search_receipt)
        elif result.get("refused") == "subject_boundary":
            output.public_status = ("refused", None, None)
        return output

    def fetch_url(self, url: str, reasoning: str, max_chars: int = 3000,
                  offset: int = 0, *, subject_kind: str = "public_topic") -> ActionResult:
        """Read a window of a public page, in extracted document characters."""
        params = {"url": url, "max_chars": max_chars, "offset": offset}
        if subject_kind != "public_topic":
            params["subject_kind"] = subject_kind
        return self._execute_action("fetch_url", params, reasoning, tier=0)

    @discovery.expose(owner='direct',ambient=True,family='public-web',prerequisites=('existing authority/scope/handler checks apply; not authorization',))
    def _do_fetch_url(self, url: str = "", max_chars: int = 3000,
                      offset: int = 0, subject_kind: str = "public_topic", **_ignored) -> ExecutionOutput:
        from core.egress import external_fetch
        from core.infra.bounded_text import page_window
        from core.search.page_extract import PageFailure, read_page, transport_failure
        from core.search.query import ambiguous_search_params, page_refusal

        def page_output(view, code, coverage=None, *, kind="", reason=""):
            output = ExecutionOutput(view)
            output.status_code = code
            output.failure_class = kind
            output.failure_reason = reason
            output.web_grounded = not kind and bool(coverage and coverage["returned_chars"])
            output.public_status = (kind, reason, code) if kind else ("text_returned", None, None)
            if coverage:
                output.coverage = coverage
                output.total_chars = coverage["total_chars"]
                output.returned_chars = coverage["returned_chars"]
                output.offset = coverage["offset"]
                output.next_offset = coverage["next_offset"]
                output.truncated = coverage["truncated"]
            return output

        def failed(kind, reason, code=None, *, window=None):
            status = f" status_code={code}" if code is not None else ""
            message = f"fetch_url error: failure_class={kind} failure_reason={reason}{status}"
            coverage = None
            if window is not None:
                message, coverage = page_window(**window, metadata=" " + message)
            return page_output(message, code, coverage, kind=kind, reason=reason)

        if ambiguous_search_params("fetch_url", dict(_ignored, offset=offset, max_chars=max_chars)):
            return failed("authority_refused", "subject_boundary")
        refusal = page_refusal(url, subject_kind)
        if refusal:
            return failed("authority_refused", refusal)
        try:
            start = _window_arg(offset, name="offset", default=0)
            limit = _window_arg(max_chars, name="max_chars", default=3000)
            if start < 0 or start > sys.maxsize or limit <= 0:
                raise ValueError
        except ValueError:
            return failed("authority_refused", "invalid_offset_or_max_chars")

        try:
            fetched = external_fetch.fetch_text(
                fetch_type="fetch_url", url=url.strip(),
                caller="core.actions.action_engine.fetch_url", timeout_s=15,
            )
        except Exception as exc:
            failure = transport_failure(exc)
            return failed(failure.failure_class, failure.failure_reason, getattr(exc, "code", None))

        code = getattr(fetched, "status_code", None)
        try:
            page = read_page(fetched)
        except PageFailure as exc:
            return failed(exc.failure_class, exc.failure_reason, code)

        window = dict(text=page.text[start:start + limit], offset=start, total=len(page.text))
        metadata = (f" date={page.date}" if page.date else "") + (f" title={page.title}" if page.title else "")
        view, coverage = page_window(**window, metadata=metadata)
        visible = view.partition("\n")[2]
        if not any(c.isalnum() for c in visible):
            reason = "no_text_extracted" if visible else "offset_past_end"
            window["text"] = window["text"][:coverage["returned_chars"]]
            return failed("content_failure", reason, code, window=window)
        if diagnostic_id := getattr(fetched, "request_id", ""):
            coverage["diagnostic_id"] = diagnostic_id
        return page_output(view, code, coverage)

    def convert_currency(
        self,
        amount: float,
        from_currency: str,
        to_currency: str,
        reasoning: str,
    ) -> ActionResult:
        """Tier 0: Deterministic live currency conversion."""
        return self._execute_action(
            "convert_currency",
            {
                "amount": amount,
                "from_currency": from_currency,
                "to_currency": to_currency,
            },
            reasoning,
            tier=0,
        )

    @discovery.expose(owner='direct',ambient=True,family='public-provider',prerequisites=('configured public FX endpoint; network/provider availability unknown',))
    def _do_convert_currency(
        self,
        amount=1,
        from_currency: str = "",
        to_currency: str = "",
        **_ignored,
    ) -> str:
        """Fetch a live daily FX rate and compute the conversion.

        Uses Frankfurter's no-key public API by default. The endpoint is
        configurable through MAEZ_FX_API_BASE so the provider can be
        changed without code if the service moves or a local/self-hosted
        provider is preferred.
        """
        try:
            amount_f = float(str(amount).replace(",", ""))
            if not math.isfinite(amount_f):
                raise ValueError("non-finite amount")
        except Exception:
            return ExecutionOutput(f"invalid amount: {amount!r}", status="refused")

        src = str(from_currency or "").strip().upper()
        dst = str(to_currency or "").strip().upper()
        if not src or not dst:
            return ExecutionOutput("missing currency code", status="refused")
        if src == dst:
            return ExecutionOutput(f"{amount_f:.2f} {src} = {amount_f:.2f} {dst} (same currency)", status="local")

        api_base = os.environ.get(
            "MAEZ_FX_API_BASE",
            "https://api.frankfurter.dev/v2/rates",
        ).rstrip("/")
        try:
            import urllib.parse as _urllib_parse
            from core.egress import external_fetch

            query = _urllib_parse.urlencode({"base": src, "quotes": dst})
            url = f"{api_base}?{query}"
            fetched = external_fetch.fetch_text(
                fetch_type="currency_lookup",
                url=url,
                caller="core.actions.action_engine.convert_currency",
                timeout_s=10,
            )
            if not fetched.ok:
                return ExecutionOutput(f"currency conversion error: {', '.join(fetched.reason_codes)}", status="unavailable")
            payload = json.loads(fetched.text)

            if isinstance(payload, list):
                row = payload[0] if payload else {}
                rate = row.get("rate")
                date = row.get("date")
                base = row.get("base")
                quote = row.get("quote")
            elif isinstance(payload, dict):
                rates = payload.get("rates") or {}
                rate = rates.get(dst)
                date = payload.get("date")
                base = payload.get("base")
                quote = dst
            else:
                return ExecutionOutput("currency conversion error: unexpected API response", status="unavailable")

            if rate is None:
                return ExecutionOutput(f"currency conversion error: no {src}->{dst} rate in response", status="unavailable")

            rate_f = float(rate)
            converted = amount_f * rate_f
            if (isinstance(rate, bool) or not math.isfinite(rate_f) or rate_f <= 0
                    or not math.isfinite(converted) or not base or not quote
                    or base.upper() != src or quote.upper() != dst):
                raise ValueError(f"invalid rate for {src}->{dst}")
            return ExecutionOutput(
                f"{amount_f:,.2f} {base} = {converted:,.2f} {quote} "
                f"(rate {rate_f:.6g}, date {date or 'unknown'}, source {api_base})",
                status="results",
            )
        except Exception as e:
            return ExecutionOutput(f"currency conversion error: {e}", status="unavailable")

    def quote_stock(
        self,
        symbol: str,
        reasoning: str,
    ) -> ActionResult:
        """Tier 0: Deterministic live/delayed stock quote lookup."""
        return self._execute_action(
            "quote_stock",
            {"symbol": symbol},
            reasoning,
            tier=0,
        )

    @discovery.expose(owner='direct',ambient=True,family='public-provider',prerequisites=('configured stock provider; network/provider availability unknown',))
    def _do_quote_stock(self, symbol: str = "", **_ignored) -> str:
        """Fetch a structured stock quote and format the current price.

        Uses Stooq's no-key CSV quote endpoint by default. The URL
        template is configurable through MAEZ_STOCK_QUOTE_URL_TEMPLATE
        and receives `{symbol}` after provider-specific normalization.
        """
        raw_symbol = str(symbol or "").strip().upper()
        if not raw_symbol:
            return ExecutionOutput("missing stock symbol", status="refused")
        if not re.fullmatch(r"[A-Z0-9.\-]{1,20}", raw_symbol):
            return ExecutionOutput(f"invalid stock symbol: {symbol!r}", status="refused")

        provider_symbol = raw_symbol
        if "." not in provider_symbol:
            provider_symbol = f"{provider_symbol}.US"

        template = os.environ.get(
            "MAEZ_STOCK_QUOTE_URL_TEMPLATE",
            "https://stooq.com/q/l/?s={symbol}&f=sd2t2ohlcv&h&e=csv",
        )
        try:
            import csv as _csv
            import io as _io
            import urllib.parse as _urllib_parse
            from core.egress import external_fetch

            encoded_symbol = _urllib_parse.quote(provider_symbol.lower(), safe=".-")
            url = template.format(symbol=encoded_symbol)
            fetched = external_fetch.fetch_text(
                fetch_type="stock_lookup",
                url=url,
                caller="core.actions.action_engine.quote_stock",
                timeout_s=10,
            )
            if not fetched.ok:
                return ExecutionOutput(f"stock quote error: {', '.join(fetched.reason_codes)}", status="unavailable")
            raw = fetched.text

            rows = list(_csv.DictReader(_io.StringIO(raw)))
            if not rows:
                return ExecutionOutput(f"stock quote error: no rows for {raw_symbol}", status="unavailable")
            row = rows[0]
            close = (row.get("Close") or row.get("Last") or "").strip()
            if not close or close.upper() == "N/D":
                return ExecutionOutput(f"stock quote error: no current price for {raw_symbol}", status="unavailable")

            symbol_out = (row.get("Symbol") or "").strip()
            price = float(close)
            if not math.isfinite(price) or price <= 0 or symbol_out.upper() not in (raw_symbol, provider_symbol):
                raise ValueError(f"invalid quote for {raw_symbol}")
            date = (row.get("Date") or "").strip()
            quote_time = (row.get("Time") or "").strip()
            open_ = (row.get("Open") or "").strip()
            high = (row.get("High") or "").strip()
            low = (row.get("Low") or "").strip()
            volume = (row.get("Volume") or "").strip()

            pieces = [
                f"{symbol_out} = {close} USD",
                f"as of {date} {quote_time}".strip(),
            ]
            context = []
            if open_ and open_.upper() != "N/D":
                context.append(f"open {open_}")
            if high and high.upper() != "N/D":
                context.append(f"high {high}")
            if low and low.upper() != "N/D":
                context.append(f"low {low}")
            if volume and volume.upper() != "N/D":
                context.append(f"volume {volume}")
            if context:
                pieces.append("; ".join(context))
            pieces.append(f"source {url}")
            return ExecutionOutput(f"{pieces[0]} ({'; '.join(pieces[1:])})", status="results")
        except Exception as e:
            return ExecutionOutput(f"stock quote error: {e}", status="unavailable")

    # ------------------------------------------------------------------ #
    #  TIER 1 — Autonomous (deferred 30s)                                  #
    # ------------------------------------------------------------------ #

    def clean_temp_files(self, reasoning: str) -> str:
        """Queue: delete /tmp contents older than 24 hours."""
        return self.queue_action("clean_temp_files", {}, reasoning, tier=1)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_clean_temp_files(self) -> str:
        subprocess.run(
            ["find", "/tmp", "-maxdepth", "1", "-mtime", "+0",
             "-not", "-name", "tmp", "-not", "-name", ".", "-delete"],
            capture_output=True, text=True, timeout=30,
            env=sanitize_env(),
        )
        df_result = subprocess.run(
            ["df", "-h", "/tmp"], capture_output=True, text=True, timeout=5,
            env=sanitize_env(),
        )
        return f"Cleaned /tmp. Current: {df_result.stdout.strip()}"

    def write_file(self, path: str, content: str, reasoning: str) -> str:
        """Session 11z: legacy alias for write_any_file."""
        return self.write_any_file(path=path, content=content, reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='write_any_file',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_write_file(self, path: str, content: str) -> str:
        # Session 11z: legacy alias — delegates to write_any_file
        return self._do_write_any_file(path=path, content=content)

    def append_to_file(self, path: str, content: str, reasoning: str) -> str:
        """Session 11z: legacy alias — appends via bash."""
        return self.run_shell(
            cmd=f'echo {shlex.quote(content)} >> {shlex.quote(path)}',
            reason=f"Append to {path}: {reasoning[:100]}",
        )

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_append_to_file(self, path: str, content: str) -> str:
        p = Path(path).resolve()
        if not str(p).startswith("/home/rohit/"):
            raise ForbiddenActionError(f"Path outside /home/rohit/: {path}")
        for forbidden in COVENANT_PATHS:
            if p == forbidden.resolve() or forbidden.resolve() in p.resolve().parents:
                raise ForbiddenActionError(f"Write to covenant-protected path refused: {path}")
        if not p.exists():
            return f"File does not exist: {p}"
        with open(p, "a") as f:
            f.write(content)
        return f"Appended to {p} ({len(content)} chars)"

    def run_readonly_command(self, cmd: str, reasoning: str) -> str:
        """Queue: run a read-only command."""
        return self.queue_action(
            "run_readonly_command", {"cmd": cmd}, reasoning, tier=1
        )

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_run_readonly_command(self, cmd: str) -> str:
        # Session 11z: legacy alias — delegates to run_shell (no more allowlists)
        return self._do_run_shell(cmd=cmd)

    def run_safe_command(self, cmd: str, reasoning: str) -> str:
        """Session 11z: legacy alias for run_shell."""
        return self.run_shell(cmd=cmd, reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_run_safe_command(self, cmd: str) -> str:
        # Session 11z: legacy alias — delegates to run_shell
        return self._do_run_shell(cmd=cmd)

    def delete_temp_file(self, path: str, reasoning: str) -> str:
        """Queue: delete files in /tmp or explicitly temp directories."""
        return self.queue_action("delete_temp_file", {"path": path}, reasoning, tier=1)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_delete_temp_file(self, path: str) -> str:
        p = Path(path).resolve()
        if not (str(p).startswith("/tmp") or "/temp/" in str(p) or "/tmp/" in str(p)):
            raise ForbiddenActionError(f"Not a temp path: {path}")
        if not p.exists():
            return f"File not found: {p}"
        p.unlink()
        return f"Deleted: {p}"

    def git_commit(self, message: str, files: str, reasoning: str) -> str:
        """Queue: git add + commit in the Maez install root ($MAEZ_HOME)."""
        return self.queue_action("git_commit", {"message": message, "files": files}, reasoning, tier=1)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_git_commit(self, message: str, files: str = ".") -> str:
        cwd = str(BASE_DIR)
        add_result = subprocess.run(
            ["git", "add"] + files.split(), capture_output=True, text=True,
            timeout=15, cwd=cwd, env=sanitize_env(),
        )
        if add_result.returncode != 0:
            return f"git add failed: {add_result.stderr.strip()}"
        commit_result = subprocess.run(
            ["git", "commit", "-m", message], capture_output=True, text=True,
            timeout=15, cwd=cwd, env=sanitize_env(),
        )
        if commit_result.returncode != 0:
            return f"git commit failed: {commit_result.stderr.strip()}"
        return commit_result.stdout.strip()[:500]

    # ------------------------------------------------------------------ #
    #  TIER 2 — Notify then execute (Telegram, 5 min cancel window)        #
    # ------------------------------------------------------------------ #

    def install_package_t2(self, package: str, reason: str) -> str:
        """Session 11z: delegates to run_shell. Legacy entry point."""
        return self.run_shell(
            cmd=f"sudo apt-get install -y {shlex.quote(package)}",
            reason=f"Install {package}: {reason}",
        )

    def write_outside_maez(self, path: str, content: str, reasoning: str) -> str:
        """Session 11z: delegates to write_any_file. Legacy entry point."""
        return self.write_any_file(path=path, content=content, reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='write_any_file',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_write_outside_maez(self, path: str, content: str) -> str:
        return self._do_write_any_file(path=path, content=content)

    def run_script(self, path: str, reasoning: str) -> str:
        """Session 11z: delegates to run_shell. Legacy entry point."""
        p = Path(path)
        if p.suffix == '.py':
            # Use the venv's python3 — path derived from BASE_DIR rather
            # than hardcoded so the right interpreter runs on any install.
            _venv_py = BASE_DIR / ".venv" / "bin" / "python3"
            cmd = f"{shlex.quote(str(_venv_py))} {shlex.quote(str(p))}"
        elif p.suffix == '.sh':
            cmd = f"bash {shlex.quote(str(p))}"
        else:
            cmd = str(p)
        return self.run_shell(cmd=cmd, reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_run_script(self, path: str) -> str:
        # Legacy — delegates to run_shell
        p = Path(path)
        if p.suffix == '.py':
            return self._do_run_shell(cmd=f"/home/rohit/maez/.venv/bin/python3 {shlex.quote(str(p))}")
        elif p.suffix == '.sh':
            return self._do_run_shell(cmd=f"bash {shlex.quote(str(p))}")
        return self._do_run_shell(cmd=str(p))

    def git_push(self, remote: str, reasoning: str) -> str:
        """Session 11z: delegates to run_shell. Legacy entry point."""
        return self.run_shell(cmd=f"git push {shlex.quote(remote)}", reason=reasoning)

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_git_push(self, remote: str = "origin") -> str:
        result = subprocess.run(
            ["git", "push", remote], capture_output=True, text=True,
            timeout=60, cwd="/home/rohit/maez", env=sanitize_env(),
        )
        if result.returncode != 0:
            return f"Push failed: {result.stderr.strip()[:500]}"
        return f"Pushed to {remote}"

    def kill_process(self, pid: int, name: str, reason: str) -> str:
        """Notify via Telegram, execute after 5 minutes unless cancelled."""
        action_id = self.queue_action(
            "kill_process", {"pid": pid, "name": name, "reason": reason},
            reason, tier=2,
        )
        self._send_telegram_notice(
                f"[Action Queued — T2]\n"
                f"Kill process: {name} (PID {pid})\n"
                f"Reason: {reason}\n"
                f"Executes in 5 minutes.\n"
                f"Reply /cancel {action_id} to stop.",
            source_ref="action_engine:kill_process",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_kill_process(self, pid: int, name: str, reason: str) -> str:
        # Verify the process still exists and matches the name
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "comm="],
                capture_output=True, text=True, timeout=5,
                env=sanitize_env(),
            )
            current_name = result.stdout.strip()
            if not current_name:
                return f"Process {pid} no longer exists"
            if name.lower() not in current_name.lower():
                return f"PID {pid} is now '{current_name}', not '{name}' — aborting"
        except Exception:
            pass

        os.kill(pid, 15)  # SIGTERM
        return f"Sent SIGTERM to {name} (PID {pid})"

    def restart_service(self, service_name: str, reason: str) -> str:
        """Notify via Telegram, restart after 5 minutes."""
        # Pre-check forbidden services
        self._check_forbidden("restart_service", {"service_name": service_name})
        action_id = self.queue_action(
            "restart_service", {"service_name": service_name, "reason": reason},
            reason, tier=2,
        )
        self._send_telegram_notice(
                f"[Action Queued — T2]\n"
                f"Restart service: {service_name}\n"
                f"Reason: {reason}\n"
                f"Executes in 5 minutes.\n"
                f"Reply /cancel {action_id} to stop.",
            source_ref="action_engine:restart_service",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_restart_service(self, service_name: str, reason: str) -> str:
        self._check_forbidden("restart_service", {"service_name": service_name})
        result = subprocess.run(
            ["sudo", "systemctl", "restart", service_name],
            capture_output=True, text=True, timeout=30,
            env=sanitize_env(),
        )
        if result.returncode != 0:
            return f"Failed: {result.stderr.strip()}"
        return f"Restarted {service_name}"

    def free_disk_space(self, reason: str) -> str:
        """Notify via Telegram, clean apt cache and /tmp."""
        action_id = self.queue_action(
            "free_disk_space", {"reason": reason}, reason, tier=2,
        )
        self._send_telegram_notice(
                f"[Action Queued — T2]\n"
                f"Free disk space (apt clean + /tmp)\n"
                f"Reason: {reason}\n"
                f"Executes in 5 minutes.\n"
                f"Reply /cancel {action_id} to stop.",
            source_ref="action_engine:free_disk_space",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_free_disk_space(self, reason: str = "") -> str:
        # Get before state
        df_before = subprocess.run(
            ["df", "-h", "/"], capture_output=True, text=True, timeout=5,
            env=sanitize_env(),
        ).stdout.strip()

        # Clean apt cache
        subprocess.run(
            ["sudo", "apt-get", "clean"], capture_output=True, timeout=30,
            env=sanitize_env(),
        )

        # Clean old /tmp files
        subprocess.run(
            ["find", "/tmp", "-maxdepth", "1", "-mtime", "+1",
             "-not", "-name", "tmp", "-not", "-name", ".", "-delete"],
            capture_output=True, timeout=30,
            env=sanitize_env(),
        )

        df_after = subprocess.run(
            ["df", "-h", "/"], capture_output=True, text=True, timeout=5,
            env=sanitize_env(),
        ).stdout.strip()

        return f"Before:\n{df_before}\nAfter:\n{df_after}"

    # ------------------------------------------------------------------ #
    #  TIER 3 — Ask and wait (Telegram confirmation required)              #
    # ------------------------------------------------------------------ #

    def install_package(self, package: str, reason: str) -> str:
        """Request confirmation via Telegram to install a package."""
        action_id = self.queue_action(
            "install_package", {"package": package, "reason": reason},
            reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\n"
                f"Install package: {package}\n"
                f"Reason: {reason}\n"
                f"Reply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:install_package",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_install_package(self, package: str, reason: str = "") -> str:
        result = subprocess.run(
            ["sudo", "apt-get", "install", "-y", package],
            capture_output=True, text=True,
            timeout=self._APT_SHELL_TIMEOUT_S,  # 2026-04-16: 600s for apt
            env=sanitize_env(),
        )
        if result.returncode != 0:
            return f"Failed: {result.stderr.strip()[:500]}"
        return f"Installed {package}"

    def execute_script(self, path: str, reason: str) -> str:
        """Request confirmation to run a script."""
        action_id = self.queue_action(
            "execute_script", {"path": path, "reason": reason},
            reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\n"
                f"Execute script: {path}\n"
                f"Reason: {reason}\n"
                f"Reply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:execute_script",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_execute_script(self, path: str, reason: str = "") -> str:
        p = self._check_path_allowed(path)
        if not p.exists():
            return f"Script not found: {p}"
        result = subprocess.run(
            ["/home/rohit/maez/.venv/bin/python3", str(p)],
            capture_output=True, text=True, timeout=120,
            cwd="/home/rohit/maez", env=sanitize_env(),
        )
        output = result.stdout.strip()[:2000]
        if result.returncode != 0:
            output += f"\nERROR: {result.stderr.strip()[:500]}"
        return output

    def modify_config(self, file: str, changes: str, reason: str) -> str:
        """Request confirmation to modify a config file (backup first)."""
        action_id = self.queue_action(
            "modify_config", {"file": file, "changes": changes, "reason": reason},
            reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\n"
                f"Modify config: {file}\n"
                f"Changes: {changes[:200]}\n"
                f"Reason: {reason}\n"
                f"Reply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:modify_config",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='write_any_file',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_modify_config(self, file: str, changes: str, reason: str = "") -> str:
        p = self._check_path_allowed(file)
        if not p.exists():
            return f"Config not found: {p}"
        self._backup_file(p)
        with open(p, "a") as f:
            f.write(f"\n# Modified by Maez: {reason}\n{changes}\n")
        return f"Modified {p} (backup created)"

    def register_new_skill(self, skill_name: str, skill_code: str, reason: str) -> str:
        """Request confirmation to register a new skill."""
        action_id = self.queue_action(
            "register_new_skill",
            {"skill_name": skill_name, "skill_code": skill_code, "reason": reason},
            reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\n"
                f"Register new skill: {skill_name}\n"
                f"Reason: {reason}\n"
                f"Code: {len(skill_code)} chars\n"
                f"Reply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:register_new_skill",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='write_any_file',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_register_new_skill(self, skill_name: str, skill_code: str,
                               reason: str = "") -> str:
        path = BASE_DIR / "skills" / f"{skill_name}.py"
        if path.exists():
            self._backup_file(path)
        path.write_text(skill_code)
        return f"Skill registered: {path} ({len(skill_code)} chars)"

    def restart_critical_service(self, service_name: str, reason: str) -> str:
        """Tier 3: Restart public-facing services (nginx, maez-web)."""
        action_id = self.queue_action(
            "restart_critical_service", {"service_name": service_name, "reason": reason},
            reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\nRestart critical: {service_name}\n"
                f"Reason: {reason}\nReply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:restart_critical_service",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_restart_critical_service(self, service_name: str, reason: str = "") -> str:
        self._check_forbidden("restart_critical_service", {"service_name": service_name})
        result = subprocess.run(
            ["sudo", "systemctl", "restart", service_name],
            capture_output=True, text=True, timeout=30,
            env=sanitize_env(),
        )
        if result.returncode != 0:
            return f"Failed: {result.stderr.strip()}"
        return f"Restarted critical service: {service_name}"

    def modify_firewall(self, rule: str, reason: str) -> str:
        """Tier 3: Modify ufw rules."""
        action_id = self.queue_action(
            "modify_firewall", {"rule": rule, "reason": reason}, reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\nFirewall rule: {rule}\n"
                f"Reason: {reason}\nReply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:modify_firewall",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_modify_firewall(self, rule: str, reason: str = "") -> str:
        parts = shlex.split(rule)
        result = subprocess.run(
            ["sudo", "ufw"] + parts, capture_output=True, text=True, timeout=15,
            env=sanitize_env(),
        )
        if result.returncode != 0:
            return f"ufw failed: {result.stderr.strip()}"
        return f"Firewall updated: {result.stdout.strip()}"

    def system_reboot(self, reason: str) -> str:
        """Tier 3: Full system reboot."""
        action_id = self.queue_action(
            "system_reboot", {"reason": reason}, reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\nSystem REBOOT\n"
                f"Reason: {reason}\nReply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:system_reboot",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_system_reboot(self, reason: str = "") -> str:
        subprocess.run(
            ["sudo", "reboot"], capture_output=True, text=True, timeout=10,
            env=sanitize_env(),
        )
        return "Reboot initiated"

    def delete_file(self, path: str, reason: str) -> str:
        """Tier 3: Delete non-temp files."""
        action_id = self.queue_action(
            "delete_file", {"path": path, "reason": reason}, reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\nDelete file: {path}\n"
                f"Reason: {reason}\nReply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:delete_file",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_delete_file(self, path: str, reason: str = "") -> str:
        p = self._check_path_allowed(path)
        if not p.exists():
            return f"File not found: {p}"
        self._backup_file(p)
        p.unlink()
        return f"Deleted (backup created): {p}"

    def sudo_command(self, cmd: str, reason: str) -> str:
        """Tier 3: Run any sudo command."""
        action_id = self.queue_action(
            "sudo_command", {"cmd": cmd, "reason": reason}, reason, tier=3,
        )
        self._send_telegram_notice(
                f"[Action Request — T3]\nSudo: {cmd}\n"
                f"Reason: {reason}\nReply /approve {action_id} to confirm.\n"
                f"Expires in 10 minutes.",
            source_ref="action_engine:sudo_command",
        )
        return action_id

    @discovery.expose(owner='unavailable',ambient=False,family='duplicate-execution-adapter',alternative='run_shell',unavailable_reason='duplicate_adapter_skips_primitive_specific_protection; separate_request_required')
    def _do_sudo_command(self, cmd: str, reason: str = "") -> str:
        parts = shlex.split(cmd)
        result = subprocess.run(
            ["sudo"] + parts, capture_output=True, text=True, timeout=60,
            env=sanitize_env(),
        )
        output = result.stdout.strip()[:2000]
        if result.returncode != 0:
            output += f"\nERROR: {result.stderr.strip()[:500]}"
        return output

    # ------------------------------------------------------------------ #
    #  Tier 2/3 approval and cancellation                                  #
    # ------------------------------------------------------------------ #

    def _settle_pending(self, entry: dict, same_id: bool = False) -> bool:
        """Take an action that ran or expired off the queue, then save the queue. True if it was saved.

        It leaves memory first, so nothing that fails afterwards can run it again. A failed save
        is reported, not raised: the action's result stands. That holds until a restart, which
        reads the file again. There is no exactly-once promise across a failed save."""
        with self._pending_lock:
            self._pending = [a for a in self._pending if a is not entry and not (
                same_id and isinstance(a, dict) and a.get("id") == entry["id"])]
            try:
                self._save_pending()
                return True
            except OSError as exc:
                logger.error("Action queue not saved (%s). Until the next good save its file is out of date: after "
                             "a restart an action that already ran may run again, or waiting ones may be missing.", exc)
                return False

    def _count_settled(self, action_id: str, outcome: str, *feedback: str, trust: str = "") -> None:
        """Count an action that already ran or expired. As in `_execute_action`: trust after
        quality, each once, and a counter that cannot be written is reported and changes nothing."""
        counter = "quality"
        try:
            _quality_tracker.record_outcome(action_id, outcome, *feedback)
            if trust:
                counter = "trust"
                _trust_tracker.record_outcome(trust, outcome)
        except sqlite3.Error as exc:
            logger.warning("Action %s counter update failed (%s)", counter,
                           getattr(exc, "sqlite_errorname", type(exc).__name__))

    def approve_action(self, action_id: str) -> ActionResult | None:
        """Approve and immediately execute a Tier 3 pending action."""
        with self._pending_lock:
            target_entry = None
            for entry in self._pending:
                if entry["id"] == action_id and entry["status"] == "pending":
                    try:
                        self._s7_invocation_gate(
                            entry["action"],
                            entry.get("params") or {},
                        )
                    except ForbiddenActionError as e:
                        self._log_action(
                            entry["tier"],
                            entry["action"],
                            entry["reasoning"],
                            entry.get("params") or {},
                            f"COVENANT_REFUSED: {e}",
                        )
                        _covenant_log(
                            entry["action"],
                            entry.get("params") or {},
                            entry["reasoning"],
                            str(e),
                        )
                        return ActionResult(
                            entry["action"],
                            entry["tier"],
                            False,
                            error=str(e),
                        )
                    entry["status"] = "approved"
                    try:
                        self._save_pending()
                    except OSError as exc:
                        entry["status"] = "pending"  # nothing ran, so it can still be approved
                        logger.error("Approval of action %s not saved (%s); not run. Until the next good save the "
                                     "queue file may be incomplete.", action_id, exc)
                        return ActionResult(
                            entry["action"], entry["tier"], False,
                            error=f"not run: the approval could not be saved ({exc}); it is still waiting",
                        )
                    target_entry = entry
                    break
            if target_entry is None:
                return None

        # Execute outside the lock — _execute_action may be slow and
        # we don't want to block other queue/cancel callers on it.
        result = self._execute_action(
            target_entry["action"], target_entry["params"],
            target_entry["reasoning"], target_entry["tier"],
            action_id=target_entry["id"],
        )
        self._settle_pending(target_entry, same_id=True)  # the owner answers for every entry with this id
        self._count_settled(action_id, 'approved', trust=target_entry["action"])
        return result

    def execute_tier2_pending(self) -> list[ActionResult]:
        """Execute Tier 2 actions that have waited 5+ minutes."""
        results = []
        saved = None  # did the last save in this pass work? None: nothing ran or expired yet
        now = datetime.now(timezone.utc)

        with self._pending_lock:
            snapshot = list(self._pending)

        for entry in snapshot:
            if entry["status"] != "pending":
                continue

            queued = datetime.fromisoformat(entry["queued_at"])
            age_seconds = (now - queued).total_seconds()

            # If the last save in this pass failed, no other action starts: a restart would run it again too.
            if entry["tier"] == 2 and age_seconds >= 300 and saved is not False:
                # Read first: an entry that cannot be read is never attempted and stays queued.
                arguments = entry["action"], entry["params"], entry["reasoning"], entry["tier"]
                action_id = entry["id"]
                try:
                    result = self._execute_action(*arguments, action_id=action_id)
                finally:  # one attempt, also if that raised: the command may have run already
                    saved = self._settle_pending(entry)
                results.append(result)
                self._count_settled(action_id, 'executed')
            elif entry["tier"] == 3 and age_seconds >= 600:
                # Tier 3 expired without approval
                saved = self._settle_pending(entry)
                self._log_action(entry["tier"], entry["action"],
                                 entry["reasoning"], entry["params"],
                                 "EXPIRED (no approval after 10m)")
                self._count_settled(entry["id"], 'rejected', 'timeout')
                self._send_telegram_notice(
                        f"[Action Expired] {entry['action']} ({entry['id']})\n"
                        f"No approval received within 10 minutes.",
                    source_ref="action_engine:expired_action",
                )

        if saved is None:  # nothing ran or expired: a failed save still reaches the daemon's circuit breaker
            self._save_pending()
        return results

    # ------------------------------------------------------------------ #
    #  Available actions summary (for injection into reasoning prompt)      #
    # ------------------------------------------------------------------ #

    def check_promotions(self) -> list[dict]:
        """Check for action types that have earned tier promotion. Called at 3am."""
        return _trust_tracker.get_promotion_candidates()

    def get_trust_score(self, action_type: str) -> float:
        """Get current trust score for an action type."""
        return _trust_tracker.get_trust_score(action_type)

    def available_actions_prompt(self) -> str:
        """Return a brief description of available actions for the LLM.

        Session 11z: flattened to two primitives. The old twelve-verb
        menu is gone. run_shell and write_any_file can do anything
        Claude Code can do — the covenant gate refuses commands that
        touch Maez's own brain/body (llama-server, maez.service,
        maez_daemon.py, action_engine.py, evolution_engine.py,
        HARD CONSTRAINTS, memory db). Everything else is fair game."""
        return (
            "Available actions (use only when genuinely needed):\n"
            "- run_shell {cmd, reason}: run any shell command. bash -c, 120s timeout, "
            "full stdout/stderr. This is your hands.\n"
            "- write_any_file {path, content, reason}: write or replace any file under "
            "/home/rohit. Auto-backs up existing files.\n"
            "- Read-only aliases: query_system, read_file, search_files, web_search.\n"
            "COVENANT (these refuse themselves — don't try):\n"
            "- No killing/stopping llama-server or maez.service.\n"
            "- No modifying maez_daemon.py, action_engine.py, evolution_engine.py, "
            "the memory db, or HARD CONSTRAINTS in soul.md.\n"
            "Do NOT take actions unless the situation clearly warrants it."
        )
