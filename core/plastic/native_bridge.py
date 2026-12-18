"""CPU-only, single-owner b9596 probe. No server, driver discovery or model writes.

Release 18ef86ecec723361362a332a79b4d913fd724d40. The ABI layout test uses
the matching release headers, including ggml. Private C++ exports below are
deliberately bound to these binaries. No bit casts into llama_context/model.
"""

from __future__ import annotations

import ctypes as c
import hashlib
import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from time import perf_counter

import numpy as np

if __package__:
    from .bridge_proto1 import BridgeEcho
else:
    from bridge_proto1 import BridgeEcho


LIB = Path("/home/rohit/llama.cpp-release/llama-b9596-cuda13.2-sm89")
MODELS = Path(__file__).resolve().parents[2] / "models/llamacpp"
FILES = {"4b": "Qwen3.5-4B-Q4_K_M.gguf", "27b": "qwen38/Qwen3.8-27B-UD-Q4_K_XL.gguf"}
CPU = "libggml-cpu-alderlake.so"
HASHES = {
    CPU: "883d43fd9169f1e49271db774701688b6850839afa4e471d0e485005580e7482",
    "libggml-base.so": "4d79938af6bf3b1c2fd129ab19601ac4d27ee38e5a5261104f69ac0ba98717e1",
    "libggml.so": "46749d58b9a6e4fa8df7df148d96ca5e00fb253d2e0dda2b2861fda88cb0d705",
    "libllama.so": "87ea6ec507dc5e975b6cc63e5321d409eb52abf51de4bbe2c7b1d067d6dcef06",
}
P, I, U, F, B, Z = c.c_void_p, c.c_int32, c.c_uint32, c.c_float, c.c_bool, c.c_size_t
PF = c.POINTER(F)


def fields(typ, names):
    return [(k, typ) for k in names.split()]


class ModelParams(c.Structure):
    _fields_ = (
        fields(P, "devices tensor_buft_overrides")
        + fields(I, "n_gpu_layers split_mode main_gpu")
        + fields(P, "tensor_split progress_callback progress_callback_user_data kv_overrides")
        + fields(
            B,
            "vocab_only use_mmap use_direct_io use_mlock check_tensors use_extra_bufts no_host no_alloc",
        )
    )


class ContextParams(c.Structure):
    _fields_ = (
        fields(U, "n_ctx n_batch n_ubatch n_seq_max n_rs_seq n_outputs_max")
        + fields(
            I,
            "n_threads n_threads_batch ctx_type rope_scaling_type pooling_type attention_type flash_attn_type",
        )
        + fields(
            F,
            "rope_freq_base rope_freq_scale yarn_ext_factor yarn_attn_factor yarn_beta_fast yarn_beta_slow",
        )
        + [("yarn_orig_ctx", U), ("defrag_thold", F)]
        + fields(P, "cb_eval cb_eval_user_data")
        + fields(I, "type_k type_v")
        + fields(P, "abort_callback abort_callback_data")
        + fields(B, "embeddings offload_kqv no_perf op_offload swa_full kv_unified")
        + [("samplers", P), ("n_samplers", Z), ("ctx_other", P)]
    )


class Batch(c.Structure):
    _fields_ = [("n_tokens", I)] + fields(P, "token embd pos n_seq_id seq_id logits")


class TensorPrefix(c.Structure):
    _fields_ = [("type", I), ("buffer", P), ("ne", c.c_int64 * 4), ("nb", Z * 4)]


class Traits(c.Structure):
    _fields_ = (
        [("type_name", c.c_char_p)]
        + fields(c.c_int64, "blck_size blck_size_interleave")
        + [
            ("type_size", Z),
            ("is_quantized", B),
            ("to_float", c.CFUNCTYPE(None, P, P, c.c_int64)),
            ("from_float_ref", P),
        ]
    )


@cache
def _api():
    for name, digest in HASHES.items():
        if hashlib.sha256((LIB / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"unverified b9596 binary: {name}")
    if tuple(map(c.sizeof, (ModelParams, ContextParams, Batch, Traits))) != (72, 160, 56, 56):
        raise RuntimeError("incompatible b9596 ABI")
    lib = c.CDLL(str(LIB / "libllama.so"))

    def bind(name, result, *args, symbol=None):
        func = getattr(lib, symbol or "llama_" + name)
        func.argtypes = args
        func.restype = result
        setattr(lib, name, func)

    bind("load", P, c.c_char_p, symbol="ggml_backend_load")
    bind("devices", Z, symbol="ggml_backend_dev_count")
    bind("device", P, Z, symbol="ggml_backend_dev_get")
    bind("device_name", c.c_char_p, P, symbol="ggml_backend_dev_name")
    bind("backend_init", None)
    bind("model_default_params", ModelParams)
    bind("context_default_params", ContextParams)
    bind("model_load_from_file", P, c.c_char_p, ModelParams)
    bind("init_from_model", P, P, ContextParams)
    bind("model_meta_val_str", I, P, c.c_char_p, P, Z)
    for name in (
        "model_n_embd",
        "model_n_embd_inp",
        "model_n_embd_out",
        "model_n_layer",
        "model_rope_type",
        "vocab_n_tokens",
    ):
        bind(name, I, P)
    bind("model_get_vocab", P, P)
    bind("vocab_is_eog", B, P, I)
    bind("tokenize", I, P, c.c_char_p, I, P, I, B, B)
    bind("set_nextn", None, P, B, B, symbol="_Z26llama_set_embeddings_nextnP13llama_contextbb")
    bind("nextn", PF, P, I, symbol="_Z30llama_get_embeddings_nextn_ithP13llama_contexti")
    bind(
        "tensor", c.POINTER(TensorPrefix), P, c.c_char_p, symbol="_ZNK11llama_model10get_tensorEPKc"
    )
    bind("fetch", None, P, P, Z, Z, symbol="ggml_backend_tensor_get")
    bind("name_of", c.c_char_p, P, symbol="ggml_get_name")
    bind("contiguous", B, P, symbol="ggml_is_contiguous")
    bind("traits", c.POINTER(Traits), I, symbol="ggml_get_type_traits")
    bind("row_size", Z, I, c.c_int64, symbol="ggml_row_size")
    bind("get_memory", P, P)
    bind("memory_clear", None, P, B)
    bind("state_seq_get_size", Z, P, I)
    bind("state_seq_get_data", Z, P, P, Z, I)
    bind("state_seq_set_data", Z, P, P, Z, I)
    bind("decode", I, P, Batch)
    bind("get_logits_ith", PF, P, I)
    bind("set_adapter_cvec", I, P, P, Z, I, I, I)
    bind("free", None, P)
    bind("model_free", None, P)
    # llama_backend_init() scans every backend if the registry is empty.
    if lib.devices() or not lib.load(os.fsencode(LIB / CPU)):
        raise RuntimeError("requires a fresh CPU-only process")
    if lib.devices() != 1 or lib.device_name(lib.device(0)) != b"CPU":
        raise RuntimeError("expected only the CPU backend")
    lib.backend_init()
    return lib


def positions(start, count):
    """llama-graph.cpp::llm_graph_input_pos: reproduce the four text planes for embd."""
    p = np.arange(start, start + count, dtype=np.int32)
    return np.stack((p, p, p, np.zeros_like(p)))


@dataclass(frozen=True)
class Generation:
    before: BridgeEcho
    tokens: np.ndarray
    hidden: np.ndarray
    intervals_s: np.ndarray  # first includes prompt evaluation, then token-to-token
    after: BridgeEcho


class NativeBridge:
    """Single sequence. Each probe starts with cleared KV and recurrent memory."""

    def __init__(self, model="4b", *, capacity=512):
        if model not in FILES or not (0 < capacity <= np.iinfo(I).max):
            raise ValueError("unknown model or invalid context")
        cpus = os.sched_getaffinity(0)
        if not cpus.issubset(range(16, 32)):
            raise RuntimeError("run with taskset -c 16-31")
        lib = self.lib = _api()
        params = lib.model_default_params()
        params.n_gpu_layers = 0
        params.use_extra_bufts = False
        self.backend = lib.device_name(lib.device(0)).decode()
        self.capacity = capacity
        self.ctx = None
        self.model = lib.model_load_from_file(os.fsencode(MODELS / FILES[model]), params)
        if not self.model:
            raise RuntimeError("model load failed")
        try:
            arch = b"general.architecture"
            size = lib.model_meta_val_str(self.model, arch, None, 0)
            if size <= 0:
                raise ValueError("missing model architecture")
            buf = c.create_string_buffer(size + 1)
            lib.model_meta_val_str(self.model, arch, buf, len(buf))
            self.arch = buf.value.decode()
            self.width = lib.model_n_embd(self.model)
            self.layers = lib.model_n_layer(self.model)
            if (
                self.arch != "qwen35"
                or lib.model_rope_type(self.model) != 40
                or lib.model_n_embd_inp(self.model) != self.width
                or lib.model_n_embd_out(self.model) != self.width
            ):
                raise ValueError("expected qwen35 IMRoPE with equal input and output widths")
            self.vocab = lib.model_get_vocab(self.model)
            self.vocab_size = lib.vocab_n_tokens(self.vocab)
            cp = lib.context_default_params()
            cp.n_threads = cp.n_threads_batch = len(cpus)
            cp.n_ctx = cp.n_batch = cp.n_ubatch = capacity
            cp.n_outputs_max = cp.n_seq_max = 1
            cp.pooling_type = 0  # LLAMA_POOLING_TYPE_NONE
            cp.embeddings = cp.offload_kqv = cp.op_offload = False
            self._params = cp
            self.ctx = lib.init_from_model(self.model, cp)
            if not self.ctx or not lib.get_memory(self.ctx):
                raise RuntimeError("context initialization failed")
            lib.set_nextn(self.ctx, True, True)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.ctx:
            self.lib.free(self.ctx)
            self.ctx = None
        if self.model:
            self.lib.model_free(self.model)
            self.model = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _check(self):
        if not self.ctx:
            raise RuntimeError("closed bridge")

    def tokenize(self, text):
        self._check()
        raw = text.encode()
        fn = self.lib.tokenize
        count = -fn(self.vocab, raw, len(raw), None, 0, False, False)
        if count <= 0 or count > self.capacity:
            raise ValueError("empty or oversized prompt")
        ids = np.empty(count, np.int32)
        if fn(self.vocab, raw, len(raw), ids.ctypes.data, count, False, False) != count:
            raise RuntimeError("tokenization failed")
        return ids

    def _ids(self, ids):
        self._check()
        x = np.asarray(ids)
        if (
            x.ndim != 1
            or not x.size
            or x.dtype.kind not in "iu"
            or x.min() < 0
            or x.max() >= self.vocab_size
        ):
            raise ValueError("invalid token IDs")
        return np.ascontiguousarray(x, dtype=np.int32)

    def _rows(self, ids, name):
        ids = self._ids(ids)
        ptr = self.lib.tensor(self.model, name)
        if not ptr and name == b"output.weight":  # tied head
            ptr = self.lib.tensor(self.model, b"token_embd.weight")
        if not ptr or tuple(ptr.contents.ne) != (self.width, self.vocab_size, 1, 1):
            raise RuntimeError("unexpected weight geometry")
        t = ptr.contents
        stride = self.lib.row_size(t.type, self.width)
        if t.nb[1] != stride:
            raise RuntimeError("cannot read repacked weights")
        convert = self.lib.traits(t.type).contents.to_float
        packed = c.create_string_buffer(stride)
        result = np.empty((len(ids), self.width), np.float32)
        for row, idx in zip(result, ids, strict=True):
            if t.type == 0:  # GGML_TYPE_F32
                self.lib.fetch(ptr, row.ctypes.data, int(idx) * stride, stride)
            elif convert:
                self.lib.fetch(ptr, packed, int(idx) * stride, stride)
                convert(packed, row.ctypes.data, self.width)
            else:
                raise RuntimeError("no row decoder")
        return result

    def token_rows(self, ids):
        return self._rows(ids, b"token_embd.weight")

    def output_rows(self, ids):
        return self._rows(ids, b"output.weight")

    def _decode(self, start, *, ids=None, embd=None, ctx=None):
        n = len(ids if ids is not None else embd)
        if start + n > self.capacity:
            raise ValueError("context exhausted")
        pos = positions(start, n)
        mask = np.zeros(n, np.int8)
        mask[-1] = 1
        batch = Batch(
            n,
            None if ids is None else ids.ctypes.data,
            None if embd is None else embd.ctypes.data,
            pos.ctypes.data,
            None,
            None,
            mask.ctypes.data,
        )
        rc = self.lib.decode(self.ctx if ctx is None else ctx, batch)
        if rc:
            raise RuntimeError(f"llama_decode failed: {rc}")
        return start + n

    def _echo(self):
        h = self.lib.nextn(self.ctx, -1)
        y = self.lib.get_logits_ith(self.ctx, -1)
        if not h or not y:
            raise RuntimeError("missing NextN or logits")
        return BridgeEcho(
            np.ctypeslib.as_array(h, (self.width,)).copy(),
            np.ctypeslib.as_array(y, (self.vocab_size,)).copy(),
        )

    def _control(self, data):
        mid = self.layers // 2
        if self.lib.set_adapter_cvec(
            self.ctx,
            data.ctypes.data if data is not None else None,
            data.size if data is not None else 0,
            self.width,
            mid,
            mid,
        ):
            raise RuntimeError("control vector rejected")

    def _carrier(self):
        ids = self.tokenize(" ")
        if len(ids) != 1:
            raise RuntimeError("expected one neutral carrier token")
        return ids

    def carrier_residual(self, count):
        """Observe unsteered l_out at the injection site in a temporary CPU context.

        b9596 src/models/qwen35.cpp:197-200 renames post_ffn to l_out when cvec
        is disabled. Copy during the callback, before ggml recycles the tensor.
        """
        self._check()
        if not 0 < count <= self.capacity:
            raise ValueError("invalid carrier length")
        name = f"l_out-{self.layers // 2}".encode()
        rows = np.empty((count, self.width), np.float32)
        observed, errors = [], []

        @c.CFUNCTYPE(B, c.POINTER(TensorPrefix), B, P)
        def capture(ptr, ask, user):
            try:
                if ask:
                    return self.lib.name_of(ptr) == name
                tensor = ptr.contents
                if (
                    tensor.type != 0
                    or tuple(tensor.ne) != (self.width, count, 1, 1)
                    or not self.lib.contiguous(ptr)
                ):
                    raise RuntimeError("unexpected residual tensor")
                self.lib.fetch(ptr, rows.ctypes.data, 0, rows.nbytes)
                observed.append(self.lib.name_of(ptr))
            except BaseException as exc:
                errors.append(exc)  # never unwind through C
            return not ask

        cp = ContextParams.from_buffer_copy(self._params)
        cp.cb_eval = c.cast(capture, P)
        ctx = self.lib.init_from_model(self.model, cp)
        if not ctx:
            raise RuntimeError("calibration context unavailable")
        try:
            self._decode(0, ids=np.repeat(self._carrier(), count), ctx=ctx)
            if not self.lib.get_logits_ith(ctx, -1):
                raise RuntimeError("incomplete calibration")
            if errors:
                raise errors[0]
            if observed != [name] or not np.isfinite(rows).all():
                raise RuntimeError("missing or invalid middle residual")
            return rows
        finally:
            self.lib.free(ctx)

    def _append(self, start, route, rows):
        x = np.ascontiguousarray(rows, dtype=np.float32)
        if (
            x.ndim != 2
            or not len(x)
            or x.shape[1] != self.width
            or not np.isfinite(x).all()
            or start + len(x) > self.capacity
        ):
            raise ValueError("bad continuous prefix")
        if route == "embd":
            return self._decode(start, embd=x)
        if route != "cvec":
            raise ValueError("unknown route")
        carrier = self._carrier()
        controls = np.zeros((self.layers - 1, self.width), np.float32)
        try:
            for row in x:
                controls[self.layers // 2 - 1] = row
                self._control(controls)
                start = self._decode(start, ids=carrier)
                if not self.lib.nextn(self.ctx, -1):  # synchronize before adapter change
                    raise RuntimeError("carrier decode failed")
        finally:
            self._control(None)
        return start

    def interleaved(self, route, demos, queries, suffix):
        """Interleave numerical rows and actual symbol tokens. Never feed back a query.

        Save the demonstrations once in RAM. Hybrid Qwen requires both recurrent
        and attention state, so shortening an attention cache alone is invalid.
        """
        suffix = self._ids(suffix)
        lib, ctx = self.lib, self.ctx
        memory = lib.get_memory(ctx)
        lib.memory_clear(memory, True)
        start = 0
        for recipe, tokens in demos:
            start = self._append(start, route, recipe)
            start = self._decode(start, ids=self._ids(tokens))
        saved = None
        if start and len(queries) > 1:
            size = lib.state_seq_get_size(ctx, 0)
            saved = c.create_string_buffer(size)
            if not size or lib.state_seq_get_data(ctx, saved, size, 0) != size:
                raise RuntimeError("incomplete demonstration state")
        for i, query in enumerate(queries):
            self._check()
            if i:
                lib.memory_clear(memory, True)
                if saved is not None and lib.state_seq_set_data(ctx, saved, size, 0) != size:
                    raise RuntimeError("incomplete demonstration restore")
            pos = self._append(start, route, query)
            self._decode(pos, ids=suffix)
            yield self._echo()

    def probe(self, prompt, *, prefix=None, embd=None, cvec=None):
        """Read before generation. Steering applies only to carrier tokens, never the query."""
        ids = self.tokenize(prompt) if isinstance(prompt, str) else self._ids(prompt)
        if sum(v is not None for v in (prefix, embd, cvec)) > 1:
            raise ValueError("choose one prefix route")
        self.lib.memory_clear(self.lib.get_memory(self.ctx), True)
        start = 0
        if prefix is not None:
            start = self._decode(start, ids=self._ids(prefix))
        if embd is not None or cvec is not None:
            start = (
                self._append(start, "embd", embd)
                if embd is not None
                else self._append(start, "cvec", cvec)
            )
        self._decode(start, ids=ids)
        return self._echo()

    def generate(self, prompt, steps, rng=None):
        """Unsteered greedy or native-distribution sampling. One hidden row per consumed token."""
        ids = self.tokenize(prompt) if isinstance(prompt, str) else self._ids(prompt)
        if steps < 1 or len(ids) + steps > self.capacity:
            raise ValueError("invalid generation budget")
        tokens, rows, times = [], [], []
        start = len(ids)
        previous = perf_counter()
        before = echo = self.probe(ids)
        for _ in range(steps):
            if rng is None:
                token = int(echo.logits.argmax())
            else:
                p = np.exp(echo.logits.astype(np.float64) - echo.logits.max())
                token = int(rng.choice(self.vocab_size, p=p / p.sum()))
            if self.lib.vocab_is_eog(self.vocab, token):
                break
            now = perf_counter()
            times.append(now - previous)
            previous = now
            tokens.append(token)
            start = self._decode(start, ids=np.array([token], dtype=np.int32))
            echo = self._echo()
            rows.append(echo.hidden)
        return Generation(
            before,
            np.asarray(tokens, dtype=np.int32),
            np.asarray(rows, dtype=np.float32).reshape(-1, self.width),
            np.asarray(times),
            echo,
        )
