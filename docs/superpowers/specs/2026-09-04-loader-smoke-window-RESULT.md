# Loader-smoke micro-window — ALL LANES FAILED. Restored clean.

Boundary #2: **13:16:33 → 13:21:01**, Maez down **~4 minutes**. No benchmark cells
attempted. Restoration `restore_verify.sh` **9/9**, organism gate **10/10**.

## Result

All five lanes failed identically at ctx 40960, each in 10–13 s — before reading weights:

```
B1  upstream 1.4.2   FAIL  RuntimeError: Insufficient VRAM in split for model and cache
B2  upstream 1.4.6   FAIL  (same)
C1  fork 1.4.2       FAIL  (same)
C2  fork + DFlash2   FAIL  (same)
C3  fork + NVFP4     FAIL  (same)
```

VRAM returned to baseline after every lane: post-exit deltas **17–22 MiB** against a
22,735 MiB baseline, far inside the ±256 MiB tolerance. **No allocator leak.** No Xid.

**B2 did not reproduce its earlier tensor-truthiness error** — it now fails the same way
as the others, which means that earlier error was downstream of the broken load path and
is still unattributed.

## The previous diagnosis was WRONG, and was recorded as fact

After the first aborted window I concluded the cause was **load ordering** — that
`Cache.__init__` attaches to the model and `load()` plans the split around what is
attached, so loading first was the bug. I rewrote the loader, wrote hostile mocks that
refuse the old order, and stated that mechanism as established in commit `6f10e67` and in
a memory entry. **It was never verified, and it is not the cause.**

Found afterwards by grepping the error string —
[`model/model_ls.py:204`](local/bakeoff/src/exllamav3-mia/exllamav3/model/model_ls.py):

```python
except Exception as e:
    if e.__class__.__name__ == "OutOfMemoryError" or "CUDA out of memory" in str(e):
        fail = True
    else:
        raise
if fail:
    module.unload()
    current_device_i += 1
    if current_device_i >= len(active_devices):
        raise RuntimeError("Insufficient VRAM in split for model and cache")
```

The autosplit loop catches a **CUDA OOM** on a module, unloads it, and advances to the
next device. **With a single GPU there is no next device**, so it raises that message. On
one card, *any* OOM during module loading produces it. The wording names a *split* and
reports a *resource*.

So the reordering may still be correct practice — it matches the reference — but it was
not the defect, and the hostile mocks now enforce a rule I inferred rather than observed.

## What is actually established

- Something in the load genuinely exhausts ~22.7 GB against 14.2 GB of weights.
- It is not a leak, not a fault, and not lane-specific.
- The source is unknown and **cannot be determined without measuring on the GPU**.

## The next step is a DIAGNOSTIC window, not another repair

Decomposition rather than another theory — load one component at a time and record VRAM
after each, with the library's own `verbose`/`progressbar` output captured:

```
target weights only            -> free?
+ target cache (quant 4/4)     -> free?
+ MTP draft component          -> free?      <- suspected: does component="mtp" load a
+ draft cache                  -> free?         second full copy rather than a head?
```

That identifies the consuming step by observation. No fix will be written before it does.

## Unchanged

Lane A remains the valid production baseline: **79.31 / 79.63 tok/s** at ctx 40960,
TTFT ~**0.17 s** end-to-end, deterministic per prompt, 20/20 both cells.


---

## Amendment, 2026-09-04 (after D6)

The **confirmed** cause of every OOM in this window is the cache-construction
interaction, not load order:

```
max_batch_size=16 + max_history=4  -> OOM   (peak reserved 21,116 MiB)
max_batch_size=1  + max_history=4  -> PASS  (peak reserved 14,288 MiB)
```

The loader-order change made after this window remains correct **only as
reference-conformance** — it matches `model_init.py` — and is not the fix for
anything observed here. That causal claim stays retracted.

**Arithmetic caveat, permanent:** the measured delta is **6,828 MiB**. The earlier
**10,800 MiB** estimate was wrong and must never be reused as a model of
recurrent-state allocation.
