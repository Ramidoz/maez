# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`artifact.decoded@1` — MECHANICAL, versioned, never rewriting the bytes.

Every result names the input artifact, the decoder id and version, its
parameters, the output identity where one exists, and a status of ok /
refused / failed with a mechanical reason. A decoder reads the retained bytes
(re-verified) and emits structure. It assigns nothing about worth.
"""
from __future__ import annotations

import codecs
import hashlib
import json
from html.parser import HTMLParser

from research.artifact_ingestion_v0 import artifact as ar

SCHEMA = "artifact.decoded@1"
JSON_STRUCTURE_COMPARISON = "json.canonical_structure_sha256@1(sort_keys,separators=(',',':'),ensure_ascii=False)"
HTML_NOTE = ("a mechanical parse of the acquired bytes; not rendered browser state and not "
             "the live DOM")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --- text.utf8@1 ------------------------------------------------------------
def _text_utf8(data: bytes, params: dict) -> dict:
    bom = data.startswith(codecs.BOM_UTF8)
    body = data[len(codecs.BOM_UTF8):] if bom else data
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return {"status": "refused",
                "refusal": {"reason": "invalid_utf8", "error_byte_offset": exc.start
                            + (len(codecs.BOM_UTF8) if bom else 0), "detail": exc.reason},
                "output": None, "output_sha256": None,
                "coverage": {"bytes_decoded_before_error": exc.start}}
    return {"status": "ok", "refusal": None,
            "output": {"text": text, "bom_present": bom, "encoding": "utf-8",
                       "char_count": len(text), "line_count": text.count("\n")},
            "output_sha256": _sha(text.encode("utf-8")),
            "coverage": {"bytes_decoded": len(body), "of": len(data), "complete": True}}


# --- json.std@1 -------------------------------------------------------------
def _json_std(data: bytes, params: dict) -> dict:
    t = _text_utf8(data, params)
    if t["status"] != "ok":
        return dict(t, output=None)
    try:
        value = json.loads(t["output"]["text"])
    except json.JSONDecodeError as exc:
        return {"status": "refused", "refusal": {"reason": "json_parse_error", "msg": exc.msg,
                                                 "pos": exc.pos, "lineno": exc.lineno,
                                                 "colno": exc.colno},
                "output": None, "output_sha256": None, "coverage": {"complete": False}}
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"status": "ok", "refusal": None,
            "output": {"value": value, "structure_sha256": _sha(canonical.encode("utf-8")),
                       "structure_comparison": JSON_STRUCTURE_COMPARISON,
                       "reserialization_note": "the canonical form is a comparison key, not the bytes"},
            "output_sha256": _sha(canonical.encode("utf-8")),
            "coverage": {"complete": True}}


# --- html.parser.std@1 -----------------------------------------------------
class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.nodes = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        self.nodes.append({"kind": "start", "tag": tag, "attrs": sorted(attrs), "depth": self.depth})
        self.depth += 1

    def handle_endtag(self, tag):
        self.depth = max(0, self.depth - 1)
        self.nodes.append({"kind": "end", "tag": tag, "depth": self.depth})

    def handle_startendtag(self, tag, attrs):
        self.nodes.append({"kind": "startend", "tag": tag, "attrs": sorted(attrs), "depth": self.depth})

    def handle_data(self, data):
        if data:
            self.nodes.append({"kind": "data", "text": data, "depth": self.depth})


def _html_std(data: bytes, params: dict) -> dict:
    t = _text_utf8(data, params)
    if t["status"] != "ok":
        return dict(t, output=None)
    p = _Collector()
    p.feed(t["output"]["text"])
    p.close()
    canonical = json.dumps(p.nodes, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"status": "ok", "refusal": None,
            "output": {"nodes": p.nodes, "node_count": len(p.nodes), "note": HTML_NOTE,
                       "parser": "python.html.parser"},
            "output_sha256": _sha(canonical.encode("utf-8")),
            "coverage": {"complete": True, "note": "tolerant parser; malformed markup is not refused"}}


# --- image.pillow@1 ---------------------------------------------------------
def _image_pillow(data: bytes, params: dict) -> dict:
    import io
    try:
        from PIL import Image, UnidentifiedImageError
    except Exception as exc:
        return {"status": "failed", "refusal": {"reason": f"library_unavailable:{type(exc).__name__}"},
                "output": None, "output_sha256": None, "coverage": {"complete": False}}
    from research.digital_body_v0.screen_nerve import CANON_PACK_ID, canonical_pack
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        fmt = im.format
        mode_in = im.mode
        rgb = im.convert("RGB")
    except UnidentifiedImageError:
        return {"status": "refused", "refusal": {"reason": "not_a_supported_image"},
                "output": None, "output_sha256": None, "coverage": {"complete": False}}
    except Exception as exc:
        return {"status": "failed", "refusal": {"reason": f"{type(exc).__name__}: {str(exc)[:200]}"},
                "output": None, "output_sha256": None, "coverage": {"complete": False}}
    w, h = rgb.size
    packed, reason = canonical_pack(rgb.tobytes(), width=w, height=h, stride=w * 3, pixel_format="RGB")
    if packed is None:
        return {"status": "failed", "refusal": {"reason": reason}, "output": None,
                "output_sha256": None, "coverage": {"complete": False}}
    return {"status": "ok", "refusal": None,
            "output": {"container_format": fmt, "source_mode": mode_in, "width": w, "height": h,
                       "canon_pack_id": CANON_PACK_ID, "canonical_bytes": len(packed),
                       "canonical_pixel_sha256": _sha(packed),
                       "conversion_note": ("mode->RGB conversion is Pillow's; alpha and palette "
                                           "handling are the library's, recorded by version")},
            "output_sha256": _sha(packed),
            "coverage": {"complete": True}}


def _pillow_version():
    try:
        import PIL
        return PIL.__version__
    except Exception:
        return None


REGISTRY = {
    "text.utf8@1": {"version": "1", "library": "python.codecs", "fn": _text_utf8},
    "json.std@1": {"version": "1", "library": "python.json", "fn": _json_std},
    "html.parser.std@1": {"version": "1", "library": "python.html.parser", "fn": _html_std},
    "image.pillow@1": {"version": "1", "library": "Pillow", "fn": _image_pillow},
}


def decode(record: dict, decoder_id: str, params: dict | None = None) -> dict:
    entry = REGISTRY[decoder_id]                       # KeyError for an unknown decoder
    data = ar.load_retained(record)                    # re-verified bytes, never the locator
    params = dict(params or {})
    result = entry["fn"](data, params)
    lib_version = _pillow_version() if entry["library"] == "Pillow" else None
    return {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "standing": "MECHANICAL",
        "derived_from": {"artifact_id": record["artifact_id"], "standing": "SENSED",
                         "acquisition_id": record["acquisition_id"]},
        "input_artifact_id": record["artifact_id"],
        "input_byte_length": record["byte_length"],
        "decoder_id": decoder_id,
        "decoder_version": entry["version"],
        "library": entry["library"],
        "library_version": lib_version,
        "parameters": params,
        "status": result["status"],
        "refusal": result.get("refusal"),
        "output": result.get("output"),
        "output_sha256": result.get("output_sha256"),
        "coverage": result.get("coverage"),
    }
