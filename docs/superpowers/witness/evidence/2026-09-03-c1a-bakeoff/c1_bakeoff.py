#!/usr/bin/env python3
"""C1-a shadow bakeoff. Nominates identities only; no candidate text reaches a model.

PRIMARY k FIXED BEFORE RUNNING: hit@20 drives delta. k=1 and k=5 also reported.
"""
import json, hashlib, math, os, sys, collections, re, time
import numpy as np
sys.path.insert(0, "/home/rohit/maez")
from core.learning.recognition import (Candidate, eligible_candidates, stratified_report,
                                       paired_bootstrap_ci, holm_bonferroni, Nomination)
S = os.path.dirname(os.path.abspath(__file__))
CASESET_SHA = "073f72253aff14acbad428fc1f1f8b1340628d155337d3b6587f3ab7e795c108"
K_PRIMARY, KS = 20, (1, 5, 20)

cases = json.load(open(f"{S}/c1_cases.json"))
got = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
assert got == CASESET_SHA, f"case set drifted: {got}"
print(f"case set {got[:16]} verified · {len(cases)} cases", flush=True)

C = json.load(open(f"{S}/corpus.json"))
EMB = np.load(f"{S}/corpus_emb.npy")
META = json.load(open(f"{S}/corpus_meta.json"))
idx = {a["id"]: i for i, a in enumerate(C)}
TS = np.array([a["ts"] for a in C])
STOP = set("""about above after again against because before being below between both could
during each further having their there these those through under until where which while
would should shall might really thing things actually maybe still gonna wanna today
tomorrow yesterday morning evening tonight little something someone anything everything""".split())
TOKRE = re.compile(r"[A-Za-z]{5,}")
toks = lambda d: {t.lower() for t in TOKRE.findall(d) if t.lower() not in STOP}
TOKS = [toks(a["doc"]) for a in C]
df = collections.Counter()
for t in TOKS: df.update(t)
N = len(C)
IDF = {t: math.log(N / (1 + c)) for t, c in df.items()}
inv = collections.defaultdict(list)
for i, t in enumerate(TOKS):
    for w in t: inv[w].append(i)
inv = {w: np.array(v, dtype=np.int32) for w, v in inv.items()}
print("index built", flush=True)

REV = set()
if os.path.exists("/home/rohit/maez/logs/revision_ancestry.jsonl"):
    for l in open("/home/rohit/maez/logs/revision_ancestry.jsonl"):
        if l.strip(): REV.add(json.loads(l).get("target_artifact_id"))
GRAPH = collections.defaultdict(set)
if os.path.exists("/home/rohit/maez/logs/root_ancestry.jsonl"):
    for l in open("/home/rohit/maez/logs/root_ancestry.jsonl"):
        if not l.strip(): continue
        r = json.loads(l)
        for p in (r.get("parent_ids") or []) + (r.get("authoritative_root_ids") or []):
            GRAPH[r.get("artifact_id")].add(p); GRAPH[p].add(r.get("artifact_id"))

def emb_of(text):
    from chromadb.utils import embedding_functions as ef
    global _FN
    try: _FN
    except NameError: _FN = ef.ONNXMiniLM_L6_V2()
    v = np.array(_FN([text[:1000]])[0], dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)

def lex_scores(cue_toks, mask_idx):
    s = np.zeros(N, dtype=np.float32)
    for w in cue_toks:
        a = inv.get(w)
        if a is not None: s[a] += IDF.get(w, 0.0)
    return s[mask_idx]

def norm(x):
    if x.size == 0: return x
    lo, hi = float(x.min()), float(x.max())
    return (x - lo) / (hi - lo) if hi > lo else np.zeros_like(x)

SELF_CACHE = {}
def self_terms(cue_text):
    if cue_text in SELF_CACHE: return SELF_CACHE[cue_text]
    import urllib.request
    p = {"model": "qwen36-27b", "temperature": 0.0, "max_tokens": 60,
         "chat_template_kwargs": {"enable_thinking": False},
         "messages": [{"role": "user", "content":
            "Someone just said this to you:\n\n" + cue_text[:600] +
            "\n\nList 8 single keywords, comma-separated and nothing else, naming what "
            "you would want to look up from your own past to respond well."}]}
    try:
        r = urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8080/v1/chat/completions", json.dumps(p).encode(),
            {"Content-Type": "application/json"}), timeout=120)
        out = json.loads(r.read())["choices"][0]["message"]["content"]
    except Exception:
        out = ""
    t = {w.strip().lower() for w in re.split(r"[,\n]", out) if 4 < len(w.strip()) < 30}
    SELF_CACHE[cue_text] = t
    return t

def nominate(cue_text, cue_ts, pool_idx, k):
    """Returns {recognizer: [corpus indices, best first]}. Text never leaves here."""
    ct = toks(cue_text)
    out = {}
    dense = EMB[pool_idx] @ emb_of(cue_text)
    lex = lex_scores(ct, pool_idx)
    cue_s = time.mktime(time.strptime(cue_ts[:19], "%Y-%m-%dT%H:%M:%S"))
    age = np.array([cue_s - time.mktime(time.strptime(C[i]["ts"][:19], "%Y-%m-%dT%H:%M:%S"))
                    for i in pool_idx], dtype=np.float64)
    cue_meta = META.get(cue_id_of.get(cue_text, ""), {}) or {}
    enc = np.zeros(len(pool_idx), dtype=np.float32)
    if cue_meta:
        for j, i in enumerate(pool_idx):
            m = META.get(C[i]["id"]) or {}
            enc[j] = sum(1.0 for f in ("time_of_day", "day_of_week", "focus_level",
                                       "screen_activity", "rohit_present")
                         if m.get(f) is not None and m.get(f) == cue_meta.get(f))
    g = np.zeros(len(pool_idx), dtype=np.float32)
    if GRAPH:
        for j, i in enumerate(pool_idx):
            g[j] = len(GRAPH.get(C[i]["id"], ()))
    st = self_terms(cue_text)
    selfsc = lex_scores(st, pool_idx) if st else np.zeros(len(pool_idx), dtype=np.float32)
    scores = {"R-dense": dense, "R-lex": lex,
              "R-hybrid": 0.5 * norm(dense) + 0.5 * norm(lex),
              "R-encode": enc, "R-temporal": -age, "R-graph": g, "R-self": selfsc}
    for name, sc in scores.items():
        top = np.argsort(-sc)[:k]
        out[name] = [pool_idx[t] for t in top]
    return out

DOC = {a["id"]: a["doc"] for a in C}
cue_id_of = {}
for c in cases:
    cue_id_of[DOC[c["cue_id"]]] = c["cue_id"]
    cue_id_of[DOC[c["control_cue_id"]]] = c["control_cue_id"]

rows = []
t0 = time.time()
for n, c in enumerate(cases):
    pool_mask = np.where(TS < c["corpus_cutoff"])[0]
    pool = [Candidate(artifact_id=C[i]["id"], ts=C[i]["ts"]) for i in pool_mask[:3]]
    eligible_candidates(pool, cutoff=c["corpus_cutoff"], strict=True)   # gate
    gt = set(c["gt_ids"])
    for which, cid in (("real", c["cue_id"]), ("control", c["control_cue_id"])):
        text = DOC[cid]
        noms = nominate(text, c["cue_ts"], pool_mask, max(KS))
        for rec, ids in noms.items():
            hit = {k: int(any(C[i]["id"] in gt for i in ids[:k])) for k in KS}
            rows.append({"case": n, "rule": c["rule"], "recognizer": rec,
                         "which": which, **{f"hit@{k}": hit[k] for k in KS},
                         "top1_has_rev": int(C[ids[0]]["id"] in REV) if ids else 0})
    if n % 10 == 0: print(f"  case {n}/{len(cases)}  {time.time()-t0:.0f}s", flush=True)
json.dump(rows, open(f"{S}/c1_rows.json", "w"))
print(f"nominations done in {time.time()-t0:.0f}s", flush=True)
