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
_DECLARATIONS = {
    "subjectkind": "subject_kind", "subjectref": "subject_ref",
    "subjectreference": "subject_ref", "wonderingid": "wondering_id",
}
_TRAILING_DECLARATION_RE = re.compile(
    r"(?:" + "|".join(r"[\W_]*".join(name) for name in _DECLARATIONS) + r")[\"'\x60\s]*[:=]",
    re.IGNORECASE,
)
_CREDENTIAL_KEY = (
    r"(?:(?:api|private|access)[_ -]?key|password|passwd|passphrase|pwd|secret|(?:(?:access|auth|api)[_-]?)?token)"
)
_TOKEN_LITERAL = re.compile(
    r"(?<![a-z0-9])(?:sk-[a-z0-9_-]{16,}|(?:tvly-|glpat-|gh[pousr]_|AKIA)[\w.+/-]+|"
    r"eyJ[a-z0-9_-]{8,}\.eyJ[a-z0-9_-]{8,}\.[a-z0-9_-]{8,})", re.I,
)
# Excerpts can include low-entropy values and prefixed keys in either
# snake_case or camelCase. Start only at the beginning of an identifier.
_CREDENTIAL_ASSIGNMENT = re.compile(
    rf"""(?<![a-z0-9_])[a-z0-9_]*(?:{_CREDENTIAL_KEY}|authorization|cookie)(?P<quote>["'])?\s*[:=]""", re.I,
)
_TYPE_ONLY = re.compile(
    r"[ \t]*(?:str|bytes|(?:typing\.)?Optional\[(?:str|bytes)\])(?!\s*=)[ \t]*(?=[,)]|$)", re.M,
)
# A shell glossary can define pwd with spaced punctuation and plain words.
# Quoted, prefixed and compact assignments remain credentials.
_PWD_DESCRIPTION = re.compile(
    r"pwd(?:[ \t]+=|[ \t]*:)[ \t]+[a-z]+(?:[ \t]+[a-z]+)+[.!?]?[ \t]*$", re.I | re.M,
)
# In search, names ending in _token can be programming or protocol terms.
# Keep prefixed secret/key assignments and quoted config keys out of this path.
_SEARCH_LABEL = re.compile(
    r"""(?<!["'])(authorization|cookie|(?:api|private|access) key|password|passphrase|"""
    r"""(?:[a-z0-9]+_)*token|secret)["']?[ \t]*:[ \t]+""", re.I,
)
_TITLE_SLUG = re.compile(r"(?<=/)(?:[A-Z][a-z]+_)+Secret:_[A-Z][a-z]+_\w+")
_TITLE_WORD = r"(?:[A-Z]?[a-z]+|[A-Z]+)"
_TITLE_HEAD = re.compile(rf"{_TITLE_WORD}|[A-Z]\+\+")
_TITLE_TERM = re.compile(
    rf"{_TITLE_WORD}(?:-{_TITLE_WORD})*|v\d+(?:\.\d+)*|\d+(?:[.-]\d+)+[A-Z]?|\([^\w\s]+\)"
)
_COOKIE_ATTRIBUTE = re.compile(r"SameSite(?:=(?:Lax|Strict|None))?", re.I)
_AUTH_SCHEMES = {"basic", "bearer", "digest", "negotiate", "ntlm", "oauth", "token"}
_POSSIBLE_CREDENTIAL = re.compile(
    rf"""(?<![a-z0-9])(?:{_CREDENTIAL_KEY}["']?\s*:\s*|bearer\s+)["']?(?=([^\s"'&;,%]+))""",
    re.IGNORECASE,
)
# surrogateescape preserves individual non-UTF-8 bytes. Read just those
# bytes as Latin-1 for name matching, leaving adjacent UTF-8 intact.
_LEGACY_BYTES = {0xDC00 + byte: byte for byte in range(128, 256)}
_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _is_search_title(text: str, start: int) -> bool:
    """Allow technical prose after a colon without relaxing excerpt screening."""
    if _TITLE_SLUG.match(text, start):
        return True
    label = _SEARCH_LABEL.match(text, start)
    if not label:
        return False
    value = text[label.end():].rstrip(" \t")
    if value.endswith((".", "?", "!")):
        value = value[:-1]
    first, *rest = re.split(r"[ \t]+", value)
    key, word = label[1].casefold(), first.casefold()
    if not rest:
        return word == "explained" and bool(text[:start].strip())
    # A passphrase can itself be ordinary words. Require a question here.
    if key == "passphrase" and word not in {"how", "what", "why", "when", "where", "which"}:
        return False
    if word == "bearer" or (key == "authorization" and word in _AUTH_SCHEMES):
        return False
    # The first field is the likely credential. Allow technical punctuation,
    # versions and standard numbers later, after a word or a cookie attribute.
    if not _TITLE_HEAD.fullmatch(first) and not (key == "cookie" and _COOKIE_ATTRIBUTE.fullmatch(first)):
        return False
    return all(_TITLE_TERM.fullmatch(term) for term in rest)


def _contains_credential(text: str, *, excerpt=False) -> bool:
    if _TOKEN_LITERAL.search(text):
        return True
    for match in _CREDENTIAL_ASSIGNMENT.finditer(text):
        if _PWD_DESCRIPTION.match(text, match.start()):
            continue
        if match[0].endswith(":"):
            if not match["quote"] and _TYPE_ONLY.match(text, match.end()):
                continue
            if not excerpt and _is_search_title(text, match.start()):
                continue
        return True
    # Colons and bare "bearer" also occur in ordinary titles and questions.
    # Inspect only the following token, without consuming a later label.
    for match in _POSSIBLE_CREDENTIAL.finditer(text):
        value = match[1].rstrip(".!?)]}")
        if (any(c.isalpha() for c in value) and any(c.isdigit() for c in value)
                or re.fullmatch(r"[a-fA-F0-9]{8,}", value)
                or re.fullmatch(r"[a-zA-Z0-9+/_-]{6,}={1,2}", value)):
            return True
    return False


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


def public_search_allowed(query: str, subject_kind: object, *, subject_ref: str | None = None,
                          excerpt: bool = False) -> bool:
    """D2/D4/ADR 0042. A declaration cannot override personal evidence in the terms."""
    from core.safety.cloud_redactor import redact_for_cloud
    from core.search.page_extract import contains_sensitive_url

    if type(query) is not str or not query.strip():
        return False
    if subject_ref is not None and not public_search_allowed(subject_ref, subject_kind, excerpt=excerpt):
        return False
    try:
        enforce_subject_boundary(SimpleNamespace(
            bond_id="owner", subject_kind=subject_kind, subject_ref=None,
        ))
        if not is_public_topic(subject_kind):
            return False
        # Screen the complete original and normalized forms, never send a
        # redacted approximation or cache a private query.
        candidate = query
        for _ in range(5):  # original plus at most four nested URL encodings
            folded = _fold_search_text(candidate)
            if (contains_sensitive_url(folded) or _contains_credential(folded, excerpt=excerpt)
                    or redact_for_cloud(candidate).changed
                    or (folded != candidate and redact_for_cloud(folded).changed)
                    or _contains_known_person(folded)):
                return False
            decoded = unquote_plus(folded, errors="surrogateescape").translate(_LEGACY_BYTES)
            if decoded == folded:
                return True
            candidate = decoded
        return False  # Never release a still-encoded remainder.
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
    return "" if public_search_allowed(terms, subject_kind) else "subject_boundary"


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


def _declaration(key: object) -> str | None:
    norm = _fold_search_text(str(key)).casefold()
    return _DECLARATIONS.get(re.sub(r"[^a-z]", "", norm))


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
    """Detect dropped trailing subject or attribution fields or extra payload inside a tool-call tag."""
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
    if _TRAILING_DECLARATION_RE.search(norm):
        return True
    pos = 0
    while True:
        brace = rest.find("{", pos)
        if brace < 0:
            break
        end = _scan_balanced_object_end(rest, brace)
        if end < 0:
            if _TRAILING_DECLARATION_RE.search(unicodedata.normalize("NFKC", rest[brace:])):
                return True
            break
        snippet = rest[brace:end]
        try:
            parsed = json.loads(snippet)
        except Exception:
            if _TRAILING_DECLARATION_RE.search(unicodedata.normalize("NFKC", snippet)):
                return True
        else:
            if _unsafe_value(parsed):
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


def _unsafe_extra(key: object, value: object, depth: int = 0) -> bool:
    """Check fields a parser or handler could otherwise silently discard."""
    if _declaration(key) or (value and re.fullmatch(_CREDENTIAL_KEY, _fold_search_text(str(key)), re.I)):
        return True
    return _unsafe_value(value, depth)


def _unsafe_value(obj: object, depth: int = 0) -> bool:
    if depth > 16:
        return True  # Fail closed on excessively deep nesting.
    if isinstance(obj, dict):
        return any(_unsafe_extra(k, v, depth + 1) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(_unsafe_value(item, depth + 1) for item in obj)
    return isinstance(obj, str) and bool(obj.strip()) and not public_search_allowed(obj, "public_topic")


def _strict_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    saw_subject_kind = False
    for key, val in pairs:
        if key in out:
            raise ValueError(f"duplicate_json_key:{key}")
        if _declaration(key) == "subject_kind":
            if saw_subject_kind:
                raise ValueError(f"duplicate_subject_kind_key:{key}")
            saw_subject_kind = True
        out[key] = val
    return out


def loads_strict_json(raw: str) -> object:
    """Parse JSON while failing closed on duplicate keys or duplicate subject_kind aliases."""
    return json.loads(raw, object_pairs_hook=_strict_object_pairs)


def ambiguous_search_params(action: object, params: object) -> bool:
    """Reject ambiguous declarations and private auxiliary arguments."""
    if str(action or "").strip() not in ("web_search", "fetch_url"):
        return False
    if not isinstance(params, dict):
        return True
    # Primary fields go through the typed query/page checks at admission,
    # preserving refusal receipts and the fetch failure taxonomy.
    primary = "query" if action == "web_search" else "url"
    for key, val in params.items():
        declaration = _declaration(key)
        if declaration:
            if key != declaration:
                return True
            if key == "subject_ref" and (not isinstance(val, str) or not val.strip()):
                return True
            if key == "subject_kind" and is_public_topic(val):
                continue
            if _unsafe_value(val):
                return True
        elif key != primary or not isinstance(val, str):
            if _unsafe_extra(key, val):
                return True
    return False


def ambiguous_search_call(call: dict, *, allow_flat: bool = False) -> bool:
    """A parser must never drop a declaration when selecting an argument map."""
    if not isinstance(call, dict):
        return False
    selectors = [k for k in ("action", "capability", "name") if k in call]
    action = next((str(call[k]).strip() for k in selectors if call[k]), "")
    if action not in ("web_search", "fetch_url"):
        return False
    if len(selectors) != 1 or ("params" in call and "arguments" in call):
        return True
    selected_key = "params" if "params" in call else ("arguments" if "arguments" in call else None)
    if selected_key is not None:
        for key, val in call.items():
            if key in (selected_key, selectors[0]):
                continue
            if _unsafe_extra(key, val):
                return True
        chosen = call[selected_key]
        return chosen is not None and ambiguous_search_params(action, chosen)
    if allow_flat:
        flat_params = {k: v for k, v in call.items() if k not in ("action", "capability", "name")}
        return ambiguous_search_params(action, flat_params)
    # Non-flat callers ignore top-level keys outside params/arguments.
    return any(
        _unsafe_extra(k, v) for k, v in call.items() if k not in ("action", "capability", "name")
    )
