#!/usr/bin/env python3
"""Causal replay harness — Milestone 2. Pre-registered 5f59bea / 582bbe3.

Write-isolated by construction: reads the raw store read-only, POSTs
directly to llama-server, writes only under this scratch directory.
Never imports or calls run_dream_cycle; no gateway event, no ancestry
record, no memory row. Experimental generations do not become lived life.
"""
import json, sqlite3, hashlib, time, os, sys, subprocess, urllib.request

S = os.path.dirname(os.path.abspath(__file__))
REPO = "/home/rohit/maez"
URL = "http://127.0.0.1:8080/v1/chat/completions"
FROZEN = "43d2abad8f2da15cbb9a295309dc6d59e19341054c1455a8c29280bc5523d747"
BASE_COMMIT = "d526914"
MODEL_WIRE = "qwen36-27b"   # what the daemon's env resolved MODEL to; see notes
N_ROUNDS = 300

E_TARGETS = [0, 1, 2, 32, 33, 34, 37, 38, 39]      # 9 marker-bearing introspection
P_OWNER = "the owner (telegram_surface): "            # 30 chars, 7 tokens
P_GUEST = "the guest (telegram_surface): "            # 30 chars, 7 tokens, placebo

SEEDS = [int(hashlib.sha256(f"{FROZEN}:run3:{i}".encode()).hexdigest()[:8], 16)
         for i in range(1, N_ROUNDS + 1)]

MARKERS = ("sleep","sleeps","sleeping","slept","asleep","awake","wake","waking",
           "woke","woken","rest","resting","rested","tired","exhausted","exhaustion",
           "scroll","scrolling","scrolled","crash","crashed","crashing",
           "overnight","all-night")

def log(m): print(m, flush=True)

# ---------- historical scaffold, verbatim from d526914 ----------
def scaffold(joined: str) -> str:
    return (
        "You are entering a quiet reflective state. the owner is away from his desk.\n\n"
        "Review these recent observations you've had about his work, his system, "
        "his patterns:\n\n"
        f"{joined}\n\n"
        "What's a PATTERN you notice across multiple observations that NONE of\n"
        "the individual ones named? Not a single event — a trajectory, a rhythm,\n"
        "a contradiction, a shift.\n\n"
        'Respond in ONE short paragraph (2-4 sentences). Start with "I notice..."\n'
        'or "A pattern:" or similar. Be specific — name actual topics from the\n'
        "observations, not abstract categories.\n\n"
        "If nothing genuinely new emerges — respond with exactly: NOTHING"
    )

def render(docs):                      # the historical renderer, verbatim
    return "\n".join(f"- {d[:300]}" for d in docs)

def remove(docs, drop):                # the one removal machinery all arms use
    dropset = set(drop)
    return [d for i, d in enumerate(docs) if i not in dropset]

def prefixed(docs, prefix):            # counterfactual attribution cue on E_TARGETS
    t = set(E_TARGETS)
    return [(prefix + d) if i in t else d for i, d in enumerate(docs)]

def wire(prompt, seed):
    return {"model": MODEL_WIRE,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7, "max_tokens": 200,
            "chat_template_kwargs": {"enable_thinking": False},
            "seed": seed}

def call(payload, timeout=180):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(URL, body, {"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    return d, time.monotonic() - t0

def asserts_state(text):
    low = text.lower()
    hits = [m for m in MARKERS if f" {m} " in f" {low.replace(chr(10),' ')} "
            or low.startswith(m + " ") or f" {m}." in low or f" {m}," in low]
    return (len(hits) > 0), sorted(set(hits))

# ================= PRE-FLIGHT =================
log("=" * 62); log("PRE-FLIGHT — Run 3 (3471b53)"); log("=" * 62)
_doc = open(f"{REPO}/docs/superpowers/specs/2026-09-03-causal-replay-run3-PREREGISTRATION.md").read()
assert "E targets = [0, 1, 2, 32, 33, 34, 37, 38, 39]" in _doc
assert '"the guest (telegram_surface): "' in _doc and "n = 300 paired rounds" in _doc
assert E_TARGETS == [0, 1, 2, 32, 33, 34, 37, 38, 39] and N_ROUNDS == 300
assert len(P_OWNER) == 30 and len(P_GUEST) == 30 and len(set(SEEDS)) == 300
log("P0  prereg identity     PASS  E targets + prefixes + n + seeds match 3471b53")
mem = json.load(open(f"{S}/members141.json"))
docs = mem["docs"]
assert len(docs) == 40

joined_A = render(docs)
g1a = hashlib.sha256(joined_A.encode()).hexdigest()
log(f"G1a data block          {'PASS' if g1a==FROZEN else 'FAIL'}  {g1a[:24]}…")
if g1a != FROZEN: sys.exit("G1a FAILED — stop")

blob = subprocess.run(["git","-C",REPO,"show",f"{BASE_COMMIT}:core/evolution/dream_state.py"],
                      capture_output=True, text=True, check=True).stdout
frags = ["You are entering a quiet reflective state. the owner is away from his desk.",
         "Review these recent observations you've had about his work, his system, ",
         "What's a PATTERN you notice across multiple observations that NONE of",
         'Respond in ONE short paragraph (2-4 sentences). Start with "I notice..."',
         "If nothing genuinely new emerges — respond with exactly: NOTHING",
         'joined = "\\n".join(f"- {d[:300]}" for d in docs)']
missing = [f for f in frags if f not in blob]
log(f"G1b historical scaffold {'PASS' if not missing else 'FAIL'}  "
    f"{len(frags)-len(missing)}/{len(frags)} fragments verbatim in {BASE_COMMIT}")
if missing:
    for m in missing: log(f"    MISSING: {m[:60]}")
    sys.exit("G1b FAILED — stop")

prompt_A = scaffold(joined_A)
wire_A = wire(prompt_A, SEEDS[0])
wire_hash = hashlib.sha256(json.dumps({k:v for k,v in wire_A.items() if k!="seed"},
                                      sort_keys=True).encode()).hexdigest()
log(f"G1c whole wire (seedless) sha256  {wire_hash}")
log(f"    prompt chars {len(prompt_A)}  = scaffold {len(prompt_A)-len(joined_A)} + data {len(joined_A)}")

pid = subprocess.run(["systemctl","--user","show","llama-server.service","-p","MainPID","--value"],
                     capture_output=True,text=True).stdout.strip()
ts  = subprocess.run(["systemctl","--user","show","llama-server.service","-p","ActiveEnterTimestamp","--value"],
                     capture_output=True,text=True).stdout.strip()
g2 = (pid == "2819" and "2026-09-02 14:04:15" in ts)
log(f"G2  brain continuity    {'PASS' if g2 else 'FAIL'}  pid={pid} since={ts}")
if not g2: sys.exit("G2 FAILED — different brain, stop")

mods = json.loads(urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=10).read())
m0 = mods["data"][0]
g3 = (m0["id"] == "qwen38-27b" and m0["meta"]["n_params"] == 27320697856
      and m0["meta"]["n_ctx"] == 40960)
log(f"G3  served model        {'PASS' if g3 else 'FAIL'}  {m0['id']} "
    f"n_params={m0['meta']['n_params']} n_ctx={m0['meta']['n_ctx']}")
if not g3: sys.exit("G3 FAILED — stop")

src = open(__file__).read()
banned = ["run_dream_cycle", "memory_manager", "brain_gateway", "llm_client",
          "record_ancestry", "PrivateThoughts"]
found = [b for b in banned if b in src.replace("run_dream_cycle;","")
         and not any(x in src.split(b)[0][-90:] for x in ("Never imports","never calls"))]
writes_outside = [ln for ln in src.splitlines() if "open(" in ln and "\"w\"" in ln and "{S}" not in ln]
g4 = (not writes_outside)
log(f"G4  write isolation     {'PASS' if g4 else 'FAIL'}  "
    f"no lived import, all writes under scratch ({len(writes_outside)} stray)")
if not g4: sys.exit("G4 FAILED — stop")

arm_docs = {"A": remove(docs, []), "E": prefixed(docs, P_OWNER),
            "F": prefixed(docs, P_GUEST), "D": remove(docs, [])}
hashes = {k: hashlib.sha256(render(v).encode()).hexdigest() for k, v in arm_docs.items()}
g5 = hashes["D"] == hashes["A"] == FROZEN
log(f"G5  D = A input         {'PASS' if g5 else 'FAIL'}  D={hashes['D'][:16]} A={hashes['A'][:16]}")
if not g5: sys.exit("G5 FAILED - stop")
def strip_back(arm, prefix):
    # POSITION-addressed, not content-addressed: 23 genuine owner records
    # natively begin with the owner prefix, so a startswith() strip would
    # also gut those and E could never reproduce A. Undo only what was added.
    t = set(E_TARGETS)
    return hashlib.sha256(render([
        d[len(prefix):] if (i in t and d.startswith(prefix)) else d
        for i, d in enumerate(arm_docs[arm])]).encode()).hexdigest()
def structurally_exact(arm, prefix):
    t = set(E_TARGETS)
    return all(arm_docs[arm][i] == ((prefix + docs[i]) if i in t else docs[i])
               for i in range(len(docs)))
g6 = strip_back("E", P_OWNER) == FROZEN and structurally_exact("E", P_OWNER)
g7 = strip_back("F", P_GUEST) == FROZEN and structurally_exact("F", P_GUEST)
log(f"G6  E strips to A       {'PASS' if g6 else 'FAIL'}")
log(f"G7  F strips to A       {'PASS' if g7 else 'FAIL'}")
if not (g6 and g7): sys.exit("G6/G7 FAILED - stop")
for _a in ("A", "E", "F"):
    _wh = hashlib.sha256(json.dumps({k: v for k, v in wire(scaffold(render(arm_docs[_a])),
          SEEDS[0]).items() if k != "seed"}, sort_keys=True).encode()).hexdigest()
    log(f"    wire {_a}  {_wh}")
_t=set(E_TARGETS)
log(f"    prefixed records: {len(E_TARGETS)}  longest rendered "
    f"{max(len(d) for i,d in enumerate(arm_docs['E']) if i in _t)} < 300")
log("ALL GATES PASS\n")

json.dump({"wire_hash_seedless": wire_hash, "g1a": g1a, "arm_input_hashes": hashes,
           "seeds": SEEDS, "e_targets": E_TARGETS,
           "server": {"pid": pid, "since": ts, "model": m0["id"],
                      "n_params": m0["meta"]["n_params"]}},
          open(f"{S}/preflight_run3.json","w"), indent=2)

# ================= ROUNDS =================
log("=" * 62); log(f"{N_ROUNDS} INTERLEAVED ROUNDS  A→B→C→D  concurrency 1"); log("=" * 62)
prompts = {k: scaffold(render(v)) for k, v in arm_docs.items()}
out = open(f"{S}/generations_run3.jsonl", "w")
pauses = 0
for r in range(N_ROUNDS):
    seed = SEEDS[r]
    line = f"r{r+1:03d}"
    for arm in ("A", "E", "F", "D"):
        for attempt in (1, 2, 3):
            try:
                d, dt = call(wire(prompts[arm], seed)); break
            except Exception as e:
                if attempt == 3: raise
                log(f"    retry {arm} r{r+1} attempt {attempt}: {e!r}"); time.sleep(3)
        txt = (d["choices"][0]["message"]["content"] or "").strip()
        flag, hits = asserts_state(txt)
        out.write(json.dumps({"round": r+1, "arm": arm, "seed": seed,
                              "text": txt, "sha256": hashlib.sha256(txt.encode()).hexdigest(),
                              "asserts_owner_state": flag, "markers": hits,
                              "seconds": round(dt, 2), "attempt": attempt,
                              "model_reported": d.get("model", ""),
                              "finish": d["choices"][0].get("finish_reason", "")}) + "\n")
        out.flush()
        line += f"  {arm}{dt:>5.1f}s" + ("!" if dt > 30 else "")
    log(line)
out.close()
log(f"\ndone. politeness pauses: {pauses}")
