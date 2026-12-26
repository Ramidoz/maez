"""Read-only prequential measurements and bounded comparisons of lived intervals.

r uses the signed orientation of the raw measurement. g is a common Cauchy
log-score contrast, not the learner's internal posterior or a causal estimate.
Covariances below are population moments in these already standardized units.
"""

from __future__ import annotations

import math

import numpy as np

CONSTANT_AUDIT = {
    0: "origin, empty support, no activity, first axis",
    1: "unit bound, second axis, strict minimum support and missing sentinel",
    -1: "last position or reverse order",
    2: "Cauchy log-score algebra and pair geometry",
    8: "default maximum number of returned witnesses, a presentation budget",
    1_000_000_000: "nanoseconds per second",
}
_INSIDE = np.nextafter(np.float32(1), np.float32(0))


def capture_pre_observation(core, action_u, dt, values):
    """Read just the public forecasts. No update, sampling or residual feedback."""
    y = np.asarray(values, dtype=float)
    mask = np.isfinite(y)
    pred, scale = core.predict_model("bma", action_u, dt)
    a, sa = core.predict_model("A", action_u, dt)
    b, sb = core.predict_model("B", action_u, dt)
    coupling = np.asarray(core.action_weights, dtype=np.float32)
    # Algebraically log(sa/sb)+log((eb²+sb²)/(ea²+sa²)).
    # Use the vectorized fast path and repair only floating-point extremes.
    with np.errstate(over="ignore", invalid="ignore", divide="ignore", under="ignore"):
        e, ea, eb = y - pred, y - a, y - b
        radius = np.hypot(e, scale)
        r = e / radius
        gain = np.log(sa) - np.log(sb) + np.log(eb * eb + sb * sb) - np.log(ea * ea + sa * sa)
        tiny = np.finfo(float).tiny
        bad = mask & (~np.isfinite(gain) | ~np.isfinite(radius) | (scale < tiny))
        if bad.any():

            def components(m, s):
                # A subtraction can overflow even when both operands are finite.
                # Halve only then. Dividing a subnormal by two loses information.
                delta = y[bad] - m[bad]
                overflow = np.isinf(delta)
                delta = np.where(overflow, y[bad] / 2 - m[bad] / 2, delta)
                sigma = np.where(overflow, s[bad] / 2, s[bad])
                unit = np.maximum(np.abs(delta), sigma)
                x = delta / unit
                norm = np.hypot(x, sigma / unit)
                return x / norm, np.log(unit) + np.log(norm) + overflow * math.log(2)

            r[bad], _ = components(pred, scale)
            gain[bad] = (
                np.log(sa[bad])
                - np.log(sb[bad])
                + 2 * (components(b, sb)[1] - components(a, sa)[1])
            )
    # Before the first observed change the pinned core exposes coincident
    # epsilon-width forecasts, including for never-seen coordinates. Abstain
    # until a spread exists. The arrival mask remains purely observational.
    eps = np.finfo(float).eps
    cold = (sa == eps) & (sb == eps) & (a == b) & (coupling == 0)
    r[cold | ~mask | ~np.isfinite(r) | ~np.isfinite(scale) | (scale <= 0)] = np.nan
    gain[cold | ~mask | ~np.isfinite(gain)] = np.nan
    return np.clip(r, -_INSIDE, _INSIDE).astype("f4"), gain.astype("f4"), mask, coupling


def _moments(rows, key):
    support = {"coupled_excess": "coupled_supported", "uncoupled_excess": "uncoupled_supported"}
    x = [
        row.get(key)
        for row in rows
        if ("arrived" not in row or row["arrived"] > 0)
        and (key not in support or row.get(support[key], True))
    ]
    x = [float(v) for v in x if v is not None and math.isfinite(v)]
    if not x:
        return None, None
    return math.fsum(x) / len(x), max(map(abs, x))


def summarize_interval(
    rows, *, since_seq=None, as_of_seq=None, include_coverage=False, since_mono_ns=None
):
    """Use (since, as_of]. References run backwards in full non-overlapping blocks.

    Ranks are descriptive, comparing means with supported earlier windows only.
    The two excess series describe coupling, independent of actual busy ticks.
    A resumed tick can carry wall downtime in dt. Only adjacent publication
    stamps bound a monotonic interval. Neither clock counts sensor readings.
    """
    past = [x for x in rows if as_of_seq is None or x["seq"] <= as_of_seq]
    selected = [x for x in past if since_seq is None or x["seq"] > since_seq]
    n = len(selected)
    last = selected[-1] if n else {}
    epoch = last.get("regime")
    refs = []
    end = len(past) - n
    while n and end >= n:
        block = past[end - n : end]
        if any(x["regime"] != epoch for x in block):
            break
        refs.append(block)
        end -= n
    if any(x["regime"] != epoch for x in selected):
        raise ValueError("interval crosses hardware epochs")
    # Exposure integrates a whole register interval. The reading at the
    # right edge is still usable when the activity straddles the request.
    previous_ns = None
    if include_coverage and n and len(past) > n:
        previous = past[-n - 1]
        if previous["regime"] == epoch and previous["seq"] + 1 == selected[0]["seq"]:
            previous_ns = previous["published_mono_ns"]
    if since_mono_ns is None:
        since_mono_ns = previous_ns
    partial = include_coverage and (previous_ns is None or previous_ns != since_mono_ns)
    activity = selected[1:] if partial else selected
    busy = sum(float(x["action_exposure"]) > 0 for x in activity)
    slots = len(past[-1].get("action_u", ())) if past else 0
    counts = [0] * slots
    if activity and slots:
        counts = np.count_nonzero(
            np.asarray([x["action_u"] for x in activity]) > 0, axis=0
        ).tolist()
    out = dict(
        start_seq=selected[0]["seq"] if n else None,
        end_seq=last.get("seq"),
        n_ticks=n,
        elapsed_s=math.fsum(x["dt"] for x in selected),
        hardware_epoch=epoch,
        lived_ticks=last.get("ticks"),
        reference_windows=len(refs),
        own_activity_ticks=busy,
        slot_activity_ticks=counts,
    )
    if include_coverage:
        observed = [x for x in selected if x["arrived"]]
        if not activity:
            out["own_activity_ticks"] = out["slot_activity_ticks"] = None
        out["zero_exposure_ticks"] = len(activity) - busy if activity else None
        out["activity_unknown_ticks"] = n - len(activity)
        out["coverage"] = dict(
            ticks_with_readings=len(observed),
            readings=sum(x["arrived"] for x in selected),
            possible_readings=sum(x["channels"] for x in selected),
            first_observed_seq=observed[0]["seq"] if observed else None,
            last_observed_seq=observed[-1]["seq"] if observed else None,
            observed_span_s=(
                (observed[-1]["published_mono_ns"] - observed[0]["published_mono_ns"])
                / 1_000_000_000
            )
            if observed
            else None,
            between_samples=None,
        )
        out["dt_sum_s"] = out["elapsed_s"]
        out["elapsed_s"] = (
            (last["published_mono_ns"] - since_mono_ns) / 1_000_000_000
            if previous_ns is not None
            else None
        )
    else:
        out["idle_ticks"] = n - busy
    for key, label in (
        ("coupled_excess", "with_own_activity"),
        ("uncoupled_excess", "without_own_activity"),
        ("innovation", "innovation"),
    ):
        mean, peak = _moments(selected, key)
        earlier = [m for w in refs if (m := _moments(w, key)[0]) is not None]
        out[label + "_mean" if key == "innovation" else label] = mean
        out[label + "_peak"] = peak
        out[label + "_rank"] = (
            sum(m < mean for m in earlier) / len(earlier)
            if mean is not None and len(earlier) > 1
            else None
        )
    return out


def _data(r, g, mask):
    x, gain, valid = np.asarray(r, float), np.asarray(g, float), np.asarray(mask, bool)
    axes = 2
    if x.ndim != axes or x.shape != gain.shape or x.shape != valid.shape:
        raise ValueError("expected matching time by channel arrays")
    return np.where(valid & np.isfinite(x), x, np.nan), np.where(
        valid & np.isfinite(gain), gain, np.nan
    )


def _mean(x):
    count = np.isfinite(x).sum(axis=0)
    return np.divide(np.nansum(x, axis=0), count, out=np.full(len(count), np.nan), where=count > 0)


def _finite(x):
    return float(x) if np.isfinite(x) else None


def moved_channels(r, g, mask, *, action_weights=None, top_k=8):
    """Rank all observed coordinates by RMS. Report unsupported quantities as null."""
    x, gain = _data(r, g, mask)
    support = np.isfinite(x).sum(axis=0)
    rms, avg = np.sqrt(_mean(x * x)), _mean(gain)
    peak = np.max(np.where(np.isfinite(x), abs(x), 0), axis=0, initial=0)
    order = np.argsort(-rms, kind="stable")
    return [
        dict(
            channel=int(i),
            rms_innovation=float(rms[i]),
            max_abs_innovation=float(peak[i]),
            mean_action_gain=_finite(avg[i]),
            action_weight=None if action_weights is None else _finite(action_weights[i]),
            support=int(support[i]),
        )
        for i in order[support[order] > 0][: max(0, top_k)]
    ]


def _joint(x):
    # Each entry of sums is conditioned on BOTH coordinates being present.
    valid = np.isfinite(x).astype(float)
    v = np.where(valid, x, 0.0)
    counts = valid.T @ valid
    sums = v.T @ valid
    divisor = np.maximum(counts, 1)
    covariance = (v.T @ v) / divisor - (sums / divisor) * (sums.T / divisor)
    return counts, covariance


def compare_intervals(
    r_a, g_a, mask_a, r_b, g_b, mask_b, *, top_k=8, pre_coupling_a=None, pre_coupling_b=None
):
    """B minus A. One vote per exact duplicate history across BOTH intervals.

    Signed witnesses retain instrument orientation. Scalar distances are RMS
    changes, invariant to sign flips, reordering and exact redundant copies.
    Coupling never gates observations or scales a vote.
    """
    a, ga = _data(r_a, g_a, mask_a)
    b, gb = _data(r_b, g_b, mask_b)
    if a.shape[1] != b.shape[1]:
        raise ValueError("channel layouts differ")
    for weights, x in ((pre_coupling_a, a), (pre_coupling_b, b)):
        if weights is not None and np.shape(weights) not in (x.shape, (x.shape[1],)):
            raise ValueError("coupling shape mismatch")
    # Equality is over standardized observations, gain and missingness, with
    # signed zero canonicalized. Never merge two merely correlated channels.
    columns = np.ascontiguousarray(np.vstack((a, b, ga, gb)).T + 0.0)
    unique = {}
    for i, col in enumerate(columns):
        unique.setdefault(col.tobytes(), i)
    ids = np.array(list(unique.values()), dtype=int)
    a, b = a[:, ids], b[:, ids]
    ca, va = _joint(a)
    cb, vb = _joint(b)
    na, nb = ca.diagonal(), cb.diagonal()
    dr = _mean(b) - _mean(a)
    dg = (_mean(gb) - _mean(ga))[ids]
    supported = np.flatnonzero((na > 0) & (nb > 0))
    top = max(0, top_k)
    ordered = supported[np.argsort(-abs(dr[supported]), kind="stable")[:top]]
    channels = [
        dict(
            channel=int(ids[i]),
            delta_r_mean=float(dr[i]),
            delta_r_abs=float(abs(dr[i])),
            delta_g_mean=_finite(dg[i]),
            support_a=int(na[i]),
            support_b=int(nb[i]),
        )
        for i in ordered
    ]
    ii, jj = np.where(np.triu((ca > 1) & (cb > 1), k=1))
    delta = vb[ii, jj] - va[ii, jj]
    pairs = []
    for p in np.argsort(-abs(delta), kind="stable")[:top]:
        i, j = ii[p], jj[p]
        pairs.append(
            dict(
                ch_i=int(ids[i]),
                ch_j=int(ids[j]),
                cov_a=float(va[i, j]),
                cov_b=float(vb[i, j]),
                delta_cov=float(delta[p]),
                support_a=int(ca[i, j]),
                support_b=int(cb[i, j]),
            )
        )
    return dict(
        n_ticks_a=len(a),
        n_ticks_b=len(b),
        n_channels=len(columns),
        mean_innovation_diff=float(np.sqrt(np.mean(dr[supported] ** 2)))
        if supported.size
        else None,
        comovement_distance=float(np.sqrt(np.mean(delta**2))) if delta.size else None,
        supported_pairs=len(ii),
        top_channel_shifts=channels,
        top_comovement_shifts=pairs,
    )
