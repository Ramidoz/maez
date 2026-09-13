# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Four claims about an artifact's type, kept apart.

A `.jpg` name does not make bytes JPEG; a server's `application/json` does not
make them parse. Each claim carries its own provenance; the decoder actually
used is a fifth fact recorded only after a decode.
"""
from __future__ import annotations

SIGNATURE_TABLE_ID = "magic_bytes:signature_table@1"
# (prefix, offset, claim)
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", 0, "image/png"),
    (b"\xff\xd8\xff", 0, "image/jpeg"),
    (b"GIF87a", 0, "image/gif"),
    (b"GIF89a", 0, "image/gif"),
    (b"RIFF", 0, "riff-container"),
    (b"%PDF-", 0, "application/pdf"),
    (b"PK\x03\x04", 0, "zip-container"),
    (b"\x1f\x8b", 0, "application/gzip"),
    (b"\xef\xbb\xbf", 0, "utf-8-bom-text"),
    (b"<!DOCTYPE html", 0, "text/html"),
    (b"<!doctype html", 0, "text/html"),
    (b"<html", 0, "text/html"),
)


def signature(data) -> str | None:
    if not data:
        return None
    for prefix, off, claim in _SIGNATURES:
        if data[off:off + len(prefix)] == prefix:
            return claim
    return None


def _ext(name: str) -> str | None:
    if not name or "." not in name.strip("."):
        return None
    return name.rsplit(".", 1)[-1].lower() or None


_EXT_TO_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                 "gif": "image/gif", "pdf": "application/pdf", "zip": "zip-container",
                 "gz": "application/gzip", "html": "text/html", "htm": "text/html",
                 "json": "application/json", "txt": "text/plain"}


def claims(*, locator_name, content_type, data) -> dict:
    ext = _ext(locator_name or "")
    sig = signature(data)
    out = {
        "extension": None if ext is None else {"claim": ext, "provenance": "filename"},
        "content_type": None if content_type is None else {"claim": content_type,
                                                            "provenance": "http_header"},
        "signature": {"claim": sig, "provenance": SIGNATURE_TABLE_ID},
        "decoder_used": None,
    }
    media = set()
    if ext is not None and ext in _EXT_TO_MEDIA:
        media.add(_EXT_TO_MEDIA[ext])
    if content_type:
        media.add(content_type.split(";")[0].strip().lower())
    if sig:
        media.add(sig)
    present = sum(1 for k in ("extension", "content_type") if out[k] is not None) + (1 if sig else 0)
    out["agreement"] = ("insufficient" if present < 2 else
                        "agree" if len(media) == 1 else "disagree")
    out["agreement_note"] = "claims are recorded independently; agreement is a count, not a verdict"
    return out
