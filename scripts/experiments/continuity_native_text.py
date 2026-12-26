"""Opt-in TEST_ONLY S5 input comparison for two pinned text contracts.

Decision 32 / ADR 0037. Synthetic data only. The sole client records requests
and provides no reply evidence. No model, tokenizer, service or file access.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import re

from core.voice_continuity import runner
from core.voice_continuity.runner import CandidateBrainEndpoint
from core.voice_continuity.schema import hash_json
from scripts.experiments import continuity_swap as swap


@dataclass(frozen=True)
class TextContract:
    model: str
    model_sha256: str
    metadata_sha256: str
    template_sha256: str
    tokenizer_adds_bos: bool

    def endpoint(self) -> CandidateBrainEndpoint:
        return CandidateBrainEndpoint(self.model, "mock://sha256/" + self.model_sha256)


# Static GGUF v3 metadata, lane 11 framing/cases.json SHA-256
# d358471456f372f8a535640995fa84603a9796022c739ecd8908bfba281610c9.
# Only these explicit bindings are supported. No name-based template selection.
QWEN_DISABLED = TextContract(
    "Qwen3.5-4B-Q4_K_M",
    "68c9c6bfeecee13dd3b3c1de7f73b2d86e5feadc100f0f50e5e11fd2388ca66d",
    "64444dc5e9eb1ee26538896ab68ad847f749800b0292b33cd0977760ed1f4bea",
    "a4aee8afcf2e0711942cf848899be66016f8d14a889ff9ede07bca099c28f715",
    False,
)
LFM_TEXT = TextContract(
    "LFM2.5-VL-1.6B-Q4_0",
    "8186364a4e7c3ad30f6dd3d3b7a4e0074c77dd91eed6cad5d8be9090ce285804",
    "0ab21bc5dcd4ca35b04759cc3f24095f64f3c23b463dc2441d30c1b74d268c0c",
    "013eed60546434b6967e3483153d8c5c37abcb1d667f8b1f914683f2a9411531",
    True,
)
_CLOSED = "<think>\n\n</think>\n\n"


def _prompts(messages):
    """Intersect the verified branches. Never trim or rewrite the supplied text."""
    if type(messages) is not list or len(messages) != 2:
        raise ValueError("expected a system/user pair")
    for role, m in zip(("system", "user"), messages, strict=True):
        if (
            type(m) is not dict
            or set(m) != {"role", "content"}
            or any(type(k) is not str for k in m)
            or type(m["role"]) is not str
            or m["role"] != role
        ):
            raise ValueError("text-only system/user turns required")
        text = m["content"]
        # Qwen trims both fields. Reject inputs that would silently lose bytes.
        if type(text) is not str or not text or text != text.strip():
            raise ValueError("cannot preserve both contracts byte-for-byte")
        text.encode("utf-8")
        if "\x00" in text or re.search(r"<\|[^\s<>|]+\|>", text):
            raise ValueError("unsupported embedded transport control")
        # Qwen lines 70–79 skip a complete user tool response as a query.
        if (
            role == "user"
            and text.startswith("<tool_response>")
            and text.endswith("</tool_response>")
        ):
            raise ValueError("expected a plain user turn")
    # Check the two literal text branches independently of the archived renderer.
    bare = (
        f"<|im_start|>system\n{messages[0]['content']}<|im_end|>\n"
        f"<|im_start|>user\n{messages[1]['content']}<|im_end|>\n"
        "<|im_start|>assistant\n"
    )
    common = swap._prompt(messages)
    if common != bare + _CLOSED:
        raise ValueError("common text or generation boundary changed")
    # Qwen lines 147–154 with enable_thinking=false already match. LFM lines
    # 62–64 end at LF. BOS belongs to the tokenizer, outside this callback.
    return common, bare


def _record(endpoint, messages, seed, prompt):
    candidate = replace(endpoint, chat_kwargs={"messages": deepcopy(messages), "seed": seed})
    expected = dict(prompt=prompt, endpoint=candidate.to_dict(), messages=messages, seed=seed)
    requested = hash_json(expected)
    observed = {}

    def record(**request):
        if observed or request != expected or hash_json(request) != requested:
            raise ValueError("S5 request changed or repeated")
        observed.update(deepcopy(request))
        return ""

    runner.run_candidate_review_material(
        endpoint=candidate, probes=[{"id": "TEST_ONLY", "prompt": prompt}], chat_client=record
    )
    if not observed:
        raise ValueError("S5 request missing")
    return {
        "requested_sha256": requested,
        "observed": observed,
        "observed_sha256": hash_json(observed),
    }


def compare_native_text(
    *,
    qwen: CandidateBrainEndpoint,
    lfm: CandidateBrainEndpoint,
    frames: swap.Frames,
    seed: int = 37,
) -> dict:
    """Record common and native S5 requests for both mock identities.

    Pass QWEN_DISABLED.endpoint() and LFM_TEXT.endpoint() explicitly. Only
    the aggregate availability is blind. The private rows contain the exact
    fictional messages. A recorded request is no evidence of model delivery.
    """
    bindings = ((QWEN_DISABLED, qwen), (LFM_TEXT, lfm))
    for profile, endpoint in bindings:
        if (
            type(endpoint) is not CandidateBrainEndpoint
            or type(endpoint.chat_kwargs) is not dict
            or any(
                type(s) is not str
                for s in (endpoint.model, endpoint.base_url, endpoint.runner_mode)
            )
            or endpoint != profile.endpoint()
        ):
            raise ValueError("expected the exact bare TEST_ONLY endpoint binding")
    if type(seed) is not int or not 0 <= seed < 2**32 - 1:
        raise ValueError("explicit non-random uint32 seed required")
    if type(frames) is not dict or any(type(k) is not str or not k.strip() for k in frames):
        raise ValueError("named synthetic frames required")

    # Validate the complete batch before the first S5 request.
    batch = {}
    for name, messages in frames.items():
        name.encode("utf-8")
        common, bare = _prompts(messages)
        batch[name] = (deepcopy(messages), common, bare)
    if len({m[-1]["content"] for m, _, _ in batch.values()}) > 1:
        raise ValueError("hold the current user turn fixed")
    rows = []
    for name, (messages, common, bare) in batch.items():
        for profile, endpoint in bindings:
            native = bare if profile is LFM_TEXT else common
            for mode, prompt in (("common", common), ("native", native)):
                rows.append(
                    {
                        "frame": name,
                        "format": mode,
                        "contract": asdict(profile),
                        **_record(endpoint, messages, seed, prompt),
                    }
                )
    return {
        "source": "TEST_ONLY_injected_S5_text_transport",
        "rows": rows,
        "blind": {
            "requests_observed": len(rows),
            "eligible_replies": 0,
            "reply_availability": "unknown",
        },
    }
