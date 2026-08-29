# Donor Atlas — OpenHands source verification, and arc close

**Upstream anchor:** `OpenHands/software-agent-sdk` @
`9d143aac35c2dcec9cbb046ff9f35ac5eb072f6a` (v1.44.1, 2026-08-28). **MIT.**
Shallow clone at `/var/tmp/maez-donor-openhands`. **Source inspection only** —
nothing installed, built, synced or executed.

---

## 1. The narrowest boundary — the P1 hypothesis is FALSIFIED

P1 guessed that `openhands-workspace` being its own package meant a clean
amputation below the agent. Its own manifest says otherwise:

```toml
# openhands-workspace/pyproject.toml
dependencies = ["openhands-sdk", "openhands-agent-server", "pydantic>=2.11.7"]
```

It depends on **both** the SDK *and* the agent server. And the reason is
structural, not packaging hygiene: `DockerWorkspace(RemoteWorkspace)`
(`openhands/workspace/docker/workspace.py:53`) does not provide a local sandbox
API — it **starts a container running the agent server** and drives it over HTTP
(`--host 0.0.0.0 --port 8000`, published to `127.0.0.1:{host_port}`,
`_wait_for_health`).

**So option A — "workspace + tools underneath our own cognition" — is not
available.** There is no workspace-without-agent.

What that buys instead is arguably better: **the agent runs inside the
disposable container, not on the host.** The second agent is born and dies with
the sandbox.

## 2. Filesystem authority — CODE-CONFIRMED

`_start_container` (`docker/workspace.py:171`) issues:

```
docker run -d --platform <p> --rm --ulimit nofile=65536:65536
           --name agent-server-<uuid> <flags> <image> --host 0.0.0.0 --port 8000
```

| property | code-confirmed default | wrapper can enforce? |
|---|---|---|
| mounts | **explicit only** — `volumes=['/host/dir:/workspace']`; `mount_dir` was *removed* (`_reject_removed_mount_dir`) | **yes** — mount only a throwaway worktree |
| env / secrets | **opt-in** — only keys in `forward_env` present in `os.environ` are passed | **yes** — pass none |
| Docker socket | **not mounted** | yes — never add it |
| host repo visibility | nothing visible unless volume-mounted | **yes** |
| network | Docker default (**on**); `network` param → `--network <name>` | **yes** — `network="none"` |
| container user | **no `--user`** → image default (often root) | wrapper gap |
| resource limits | **no `--memory`, no `--cpus`** (only `nofile` ulimit) | wrapper gap |
| hardening | **no `--read-only`, `--cap-drop`, `--security-opt`**; not `--privileged` | wrapper gap |
| destruction | `--rm` + `cleanup()` (`docker stop`), optional `cleanup_image` | good |
| host requirement | host process must reach the Docker daemon (`docker version` probed) | real privilege cost |

The mount model is the important line: **volumes are explicit and additive**, so
"mount exactly one disposable worktree and nothing else" is structurally
expressible, not merely prompt-requested.

## 3. Candidate-only operation — achievable, with named wrapper work

The invariant (real repo untouched; edits confined to a throwaway worktree;
sandbox destroyed) is **structurally supported** by explicit volumes + `--rm`.

Not verified in this pass: whether the observation stream exposes exit codes,
per-command stdout/stderr and changed-file hashes in recoverable form. Diff can
always be recovered host-side from the worktree after the run, so that piece is
wrapper-trivial; the command transcript fidelity is **UNVERIFIED**.

## 4. State ownership — the real hazard

| surface | classification |
|---|---|
| container filesystem | **DISPOSABLE DERIVED** — dies with `--rm` |
| `~/.openhands/cache/jinja` | DISPOSABLE DERIVED |
| `~/.openhands/plugins/installed/` | REQUIRED-BUT-REBUILDABLE |
| `~/.openhands/skills/`, `~/.openhands/microagents/` | REQUIRED-BUT-REBUILDABLE |
| **`~/.openhands/memory/MEMORY.md`** and `<workspace>/.openhands/memory/` | **WOULD BECOME PARALLEL MEMORY — REJECT** |

`openhands/sdk/context/memory.py` reads an agent-maintained `MEMORY.md` index in
two tiers (user + project). That is a second autobiographical organ with its own
notion of what matters. It is **opt-in** (`agent_context.py:96` — "Whether to
automatically load user skills…"), so it can be structurally disabled — but it
must be *explicitly* disabled, and a wrapper that forgets is a wrapper that grows
a rival memory.

## 5. Avoiding its agent — answer is B, not A

- **A (workspace under our cognition):** unavailable — §1.
- **B (SDK agent as disposable sub-agent):** available and reasonable. The agent
  is confined to a container that is destroyed on exit; its whole trajectory can
  return to Maez as evidence rather than as identity.
- **C (wants to own planning/state):** partly true — hence the `MEMORY.md`
  hazard — but it is configuration, not architecture.

## 6. Authority escape — structurally excludable

Nothing in `DockerWorkspace` mounts SSH keys, cloud credentials or the Docker
socket; env is opt-in. Git push, credential access and host-service reach are all
*absent by default* and become possible only if a volume or env var is added. The
one irreducible host privilege is **Docker daemon access for the launching
process** — Maez's daemon would need it, and that is a genuine escalation to rule
on separately.

## 7. Dependency burden

Declared direct dependencies: **sdk 18, tools 10, agent-server 11**. Modest, and
the heavy runtime lives *in the image*, not on the host. But there is no
"useful 20% without the other 80%": taking the workspace takes the SDK and the
agent server by construction.

## 8. Against our missing work

`workshop.py`'s NOT-YET list maps almost exactly onto what this provides:
sandboxed execution, a tool-use loop, structured file edits, test execution, and
an observation stream. Transplanting removes the need to invent container
lifecycle, health-gated readiness, tool schemas, and edit primitives. What it does
**not** remove is the part only we can do: deciding what to build, judging the
candidate, and holding authority.

---

## RULING — **HIGH-VALUE TRANSPLANT — disposable SDK agent**

Changed from P0's provisional "runtime/workspace subset": the workspace subset
**does not exist as a separable thing**. What exists is a disposable, container-
confined agent — which still satisfies the amputation test, because its state,
cognition and authority all die with the container, provided the wrapper:

1. mounts exactly one throwaway worktree, nothing else;
2. sets `forward_env=[]`;
3. sets `network="none"` unless a task provably needs egress;
4. adds `--user`, `--memory`, `--cpus`, `--cap-drop` (absent upstream);
5. **explicitly disables `~/.openhands/memory/` loading**;
6. treats the returned trajectory as *evidence*, never as memory;
7. keeps S7/owner authority strictly host-side — the sandbox proposes, never applies.

Remaining unknown, honestly: observation-stream fidelity (§3).

### PERMANENT ARCHITECTURAL BOUNDARIES (owner ruling, 2026-08-29)

**1. maez.service must NOT receive direct Docker-daemon authority as the
implementation shortcut.** §6 named daemon Docker access as the irreducible host
privilege; the ruling is that it is not to be granted as a convenience. If the
coding limb is ever prototyped, container creation sits behind a **separately
governed execution boundary** — a rootless/container broker where practical —
and Maez receives only the narrow ability to *request an isolated job and
recover its evidence*. S7 remains host-side. Docker-daemon access is
equivalent to root; handing it to the daemon would dissolve every other boundary
in this document.

**2. Donor cognition may have disposable task state; it may NOT grow a parallel
autobiographical memory.** The `~/.openhands/memory/MEMORY.md` finding is not a
configuration footnote — it is a permanent transplant constraint that applies to
every future donor, not only this one. A donor may remember *within a task*. It
may never accumulate a second account of who Maez is.

---

## Donor decision table — arc closed

| Donor | Verdict | Why |
|---|---|---|
| **MicroDuck updater** | **DESIGN LESSON** (highest value) | Mechanism, not agent. Reimplement the ordered pipeline in Python; adopting a Rust daemon is not worth it. |
| **Graphiti temporal mechanics** | **PROTOTYPE LATER** | Bi-temporal schema + close-don't-delete supersession are genuinely more mature than ours. Shadow against isolated history first. |
| **pyudev** | **USE NOW** | Unprivileged, tiny, immediately useful; imports no ontology. |
| **OpenHands** | **PROTOTYPE LATER** | High value, but needs the 7-point wrapper and a Docker-access ruling. |
| **TUF** | **DESIGN LESSON** | Freeze/anti-rollback we would not have invented; adopt concepts, not Uptane. |
| **OSTree** | **PARK** | Only if we outgrow symlink-swap; wants to own filesystem layout. |
| **Nix** | **PARK** | Build layer; `ca-derivations` still experimental (67%, Apr 2026). Not our bottleneck. |
| **OpenClaw packaging** | **DESIGN LESSON** | Borrow `SKILL.md` shape only; never the assistant or the marketplace. |

**Nothing here is authorized for implementation.**

`pyudev`'s USE NOW means *sufficiently understood to use when we deliberately
open that body slice* — it does **not** outrank the live D1/action-lane work and
is not a queue-jumping authorization. MicroDuck and Graphiti remain design
knowledge; neither opens a new implementation arc.

---

## Preserved principle — validity vs evidential freshness

Graphiti provides `valid_at`, `invalid_at`, `created_at`, `expired_at` — but
**nothing equivalent to `last_supported_at`**. Validity freshness and evidential
freshness are *different axes*: a fact can remain true while its support decays.

Therefore its schema is **not** transplanted wholesale. Its bi-temporal structure
is a donor; **Maez's evidential-support axis remains additional and ours.**

Likewise `episodes[]` is useful machinery, but Graphiti does not normalize
descendant evidence during retrieval — so **Maez still needs its own ancestry
discipline**, or derivatives of one root will masquerade as independent
corroboration.

**No memory migration.**
