"""Shared wire contract for Maez's public-topic search action."""
from contextlib import closing
import ipaddress
import json
import re
import sqlite3
from types import SimpleNamespace
import unicodedata
from urllib.parse import unquote_plus, urlsplit

from core.policies.exceptions import SubjectBoundaryRefused
from core.policies.third_party_subject_gate import SubjectKind, enforce_subject_boundary


SEARCH_CONTRACT = (
    "web_search is optional. Choose minimal public search terms in params.query. "
    "Omit conversation, personal details and third-party identities. "
    "Set params.subject_kind=public_topic explicitly. Autonomous searches require it."
)

_CLOSING_TOOL_TAG_RE = re.compile(
    r"</tool_call>|<tool_call\|>|<\|/tool_call\|>|\[/tool_call\]|\[/TOOL_CALL\]",
    re.IGNORECASE,
)
_TRAILING_SUBJECT_KIND_RE = re.compile(
    r"s[\W_]*u[\W_]*b[\W_]*j[\W_]*e[\W_]*c[\W_]*t[\s_\-\u200b-\u200f\ufeff]*k[\W_]*i[\W_]*n[\W_]*d[\"'`\s]*[:=]",
    re.IGNORECASE,
)
_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def is_public_topic(subject_kind: object) -> bool:
    return subject_kind in (SubjectKind.PUBLIC_TOPIC, SubjectKind.PUBLIC_TOPIC.value)


def _fold_search_text(raw: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", raw) if unicodedata.category(c) != "Cf")


def _normalize_search_text(raw: str) -> str:
    from core.memory.entity_index import normalize_entity_name

    return normalize_entity_name(_fold_search_text(raw))


def _contains_known_person(query: str) -> bool:
    """Consult only typed names and aliases. Never create an index or read episodes."""
    from core.infra import paths
    from core.memory.entity_alias_seed import load_seed_file

    def spellings(raw: str) -> tuple[str, str]:
        normalized = _normalize_search_text(raw)
        terms = " ".join(normalized.replace("_", " ").split()) if "_" in normalized else normalized
        return f" {normalized} ", f" {terms} "

    text, separated = spellings(query)

    def matches(name: str) -> bool:
        exact, words = spellings(name)
        return exact in text or words in separated

    seed = paths.config_dir() / "entity_aliases.local.yaml"
    if seed.exists():
        for entity in load_seed_file(seed):
            if entity.kind.casefold() == "person" and any(
                matches(name) for name in (entity.canonical_name, *entity.aliases)
            ):
                return True
    path = paths.memory_dir() / "entity_index.db"
    if not path.exists():
        return False
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
        # NFC index keys may already have split a name at a format character.
        # Screen both stored spellings without changing the shared index.
        rows = db.execute("""
            SELECT canonical_name, normalized_name FROM entities WHERE lower(kind)='person'
            UNION ALL
            SELECT a.alias, a.normalized_alias FROM aliases a JOIN entities e ON e.id=a.entity_id
            WHERE lower(e.kind)='person'
        """)
        return any(matches(name) for row in rows for name in row)


def public_search_allowed(query: str, subject_kind: object, *, subject_ref: str | None = None) -> bool:
    """D2/D4/ADR 0042. A declaration cannot override personal evidence in the terms."""
    from core.safety.cloud_redactor import redact_for_cloud
    from core.search.page_extract import contains_sensitive_url

    if type(query) is not str or not query.strip():
        return False
    if subject_ref is not None and not public_search_allowed(subject_ref, subject_kind):
        return False
    try:
        enforce_subject_boundary(SimpleNamespace(
            bond_id="owner", subject_kind=subject_kind, subject_ref=None,
        ))
        if not is_public_topic(subject_kind):
            return False
        # Screen the complete original and normalized forms, never send a
        # redacted approximation or cache a private query.
        decoded = unquote_plus(query)
        if contains_sensitive_url(decoded):
            return False
        if redact_for_cloud(query).changed or redact_for_cloud(_fold_search_text(decoded)).changed:
            return False
        # Decision 37 protects people in the owner's relational field.
        return not _contains_known_person(decoded)
    except (SubjectBoundaryRefused, ValueError, OSError, sqlite3.Error):
        return False


def ambient_search_allowed(params: dict) -> bool:
    return (not ambiguous_search_params("web_search", params)
            and public_search_allowed(params.get("query"), params.get("subject_kind")))


def page_refusal(url: str, subject_kind: object) -> str:
    """Screen URL terms before egress, using the same identities and PII rules as search."""
    from core.search.page_extract import has_sensitive_query

    if not is_public_topic(subject_kind):
        return "subject_boundary"
    if not isinstance(url, str) or not url.strip():
        return "empty_url"
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return "invalid_url"
    if parts.scheme not in ("http", "https"):
        return "invalid_scheme"
    if not parts.hostname or parts.username is not None:
        return "invalid_url"
    if has_sensitive_query(url):
        return "sensitive_query"
    # Numeric addresses have their own policy at the egress seam. A DNS
    # label can carry a person's name just as readily as a path segment.
    try:
        ipaddress.ip_address(parts.hostname)
        host = ""
    except ValueError:
        host = parts.hostname
    terms = " ".join((host, parts.path or "/", parts.query, parts.fragment))
    return "" if public_search_allowed(unquote_plus(terms), subject_kind) else "subject_boundary"


def ambient_web_refusal(action: str, params: dict) -> str:
    # A local reference must be resolved against this wake's public desk
    # before routing. Never silently downgrade a stale link to a free search.
    if isinstance(params, dict) and "wondering_id" in params:
        return "unavailable_wondering"
    if isinstance(params, dict) and "subject_ref" in params and not public_search_allowed(
        params["subject_ref"], params.get("subject_kind")
    ):
        return "subject_boundary"
    if action == "web_search":
        return "" if ambient_search_allowed(params) else "subject_boundary"
    if ambiguous_search_params(action, params):
        return "subject_boundary"
    return page_refusal(params.get("url"), params.get("subject_kind"))


def web_receipt_params(action: str, params: dict, *, completed: bool, status=None) -> dict:
    """Retain only the screened request fields. URL suffixes are execution-only."""
    if not completed or (status or ())[:1] in (("authority_refused",), ("refused",)):
        return {}
    keep = {key: params[key] for key in ("offset", "max_chars", "max_results")
            if type(params.get(key)) is int}
    if is_public_topic(params.get("subject_kind")):
        keep["subject_kind"] = "public_topic"
    if action == "fetch_url":
        url = params.get("url")
        if isinstance(url, str):
            keep["url"] = url.partition("#")[0].partition("?")[0]
    elif action == "web_search" and isinstance(params.get("query"), str):
        keep["query"] = params["query"]
    return keep


def _is_subject_kind_alias(key: object) -> bool:
    norm = unicodedata.normalize("NFKC", str(key or "")).lower()
    return re.sub(r"[^a-z]", "", norm) == "subjectkind"


def _is_reference(key: object) -> bool:
    norm = unicodedata.normalize("NFKC", str(key or "")).lower()
    return re.sub(r"[^a-z]", "", norm) == "wonderingid"


def _scan_balanced_object_end(text: str, start: int) -> int:
    """Return index right after the matching '}' for text[start] == '{', or -1."""
    if start < 0 or start >= len(text) or text[start] != "{":
        return -1
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def trailing_search_declaration(rest: str, *, inside_tag: bool = False) -> bool:
    """Detect dropped trailing subject_kind declarations or extra payload inside a tool-call tag."""
    if not rest:
        return False
    if inside_tag:
        close_m = _CLOSING_TOOL_TAG_RE.search(rest)
        if close_m is not None:
            if rest[:close_m.start()].strip():
                return True
        else:
            stripped = rest.lstrip()
            if stripped.startswith("{") or stripped.startswith(","):
                return True
    norm = unicodedata.normalize("NFKC", rest)
    if "\\u" in norm:
        norm = unicodedata.normalize(
            "NFKC",
            _UNICODE_ESCAPE_RE.sub(lambda mm: chr(int(mm.group(1), 16)), norm),
        )
    if _TRAILING_SUBJECT_KIND_RE.search(norm):
        return True
    pos = 0
    while True:
        brace = rest.find("{", pos)
        if brace < 0:
            break
        end = _scan_balanced_object_end(rest, brace)
        if end < 0:
            if _TRAILING_SUBJECT_KIND_RE.search(unicodedata.normalize("NFKC", rest[brace:])):
                return True
            break
        snippet = rest[brace:end]
        try:
            parsed = json.loads(snippet)
        except Exception:
            if _TRAILING_SUBJECT_KIND_RE.search(unicodedata.normalize("NFKC", snippet)):
                return True
        else:
            if _contains_subject_kind_alias(parsed):
                return True
        pos = end
    return False


def has_enclosing_json_wrapper(text: str, start_idx: int) -> bool:
    """Return True if text[start_idx] sits inside an outer JSON object wrapper."""
    if start_idx <= 0:
        return False
    pos = 0
    while True:
        brace = text.find("{", pos, start_idx)
        if brace < 0:
            break
        end = _scan_balanced_object_end(text, brace)
        if end > start_idx:
            return True
        if end < 0:
            prefix = text[brace:start_idx]
            if ":" in prefix or trailing_search_declaration(prefix):
                return True
            break
        pos = end
    return False


def _contains_subject_kind_alias(obj: object, *, _depth: int = 0) -> bool:
    if _depth > 16:
        return True  # Fail closed on excessively deep nesting.
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _is_reference(k) or _is_subject_kind_alias(k) or _contains_subject_kind_alias(v, _depth=_depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        return any(_contains_subject_kind_alias(item, _depth=_depth + 1) for item in obj)
    return False


def _strict_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    saw_subject_kind = False
    for key, val in pairs:
        if key in out:
            raise ValueError(f"duplicate_json_key:{key}")
        if _is_subject_kind_alias(key):
            if saw_subject_kind:
                raise ValueError(f"duplicate_subject_kind_key:{key}")
            saw_subject_kind = True
        out[key] = val
    return out


def loads_strict_json(raw: str) -> object:
    """Parse JSON while failing closed on duplicate keys or duplicate subject_kind aliases."""
    return json.loads(raw, object_pairs_hook=_strict_object_pairs)


def ambiguous_search_params(action: object, params: object) -> bool:
    """Reject non-dict params, non-canonical subjectKind aliases, or nested subject_kind declarations."""
    if str(action or "").strip() not in ("web_search", "fetch_url"):
        return False
    if not isinstance(params, dict):
        return True
    for key, val in params.items():
        if _is_subject_kind_alias(key) and key != "subject_kind":
            return True
        if _is_reference(key) and key != "wondering_id":
            return True
        if _contains_subject_kind_alias(val):
            return True
    return False


def ambiguous_search_call(call: dict, *, allow_flat: bool = False) -> bool:
    """A parser must never drop a declaration when selecting an argument map."""
    if not isinstance(call, dict):
        return False
    action = str(call.get("action") or call.get("capability") or call.get("name") or "").strip()
    if action not in ("web_search", "fetch_url"):
        return False
    if "params" in call and "arguments" in call:
        return True
    selected_key = "params" if "params" in call else ("arguments" if "arguments" in call else None)
    if selected_key is not None:
        for key, val in call.items():
            if key == selected_key:
                continue
            if _is_reference(key) or _is_subject_kind_alias(key) or _contains_subject_kind_alias(val):
                return True
        chosen = call[selected_key]
        if chosen is not None and ambiguous_search_params("web_search", chosen):
            return True
        return False
    if allow_flat:
        flat_params = {k: v for k, v in call.items() if k not in ("action", "capability", "name")}
        return ambiguous_search_params("web_search", flat_params)
    # Non-flat callers ignore top-level keys outside params/arguments.
    return any(
        _is_reference(k) or _is_subject_kind_alias(k) or _contains_subject_kind_alias(v)
        for k, v in call.items()
    )
