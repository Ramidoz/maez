# Jetson physiology v0

This is an independent sensor and witness under Decisions 24, 27, 29 and
32 (ADRs 0029, 0032, 0034 and 0037). Local observations have no route to
autobiography, voice, identity, continuity authority or action selection.
The package never posts to Aurora. The host shadow flag defaults off.
Phase 1 includes no host receiver or Body Bus registration.

## After merge

From the merged checkout on Aurora, with the Jetson SSH host key verified,
run the following. The second command holds a reverse forward open. Keep it
running for the witness. Only use this on a trusted Jetson where exposing
Aurora's local daemon port to local processes is acceptable and SSH remote
forwards are restricted to loopback. The tunnel authenticates the transport.
A loopback address alone provides no authentication.

```sh
MAEZ_JETSON_SSH=rohit@192.168.1.113 devices/jetson_physiology/deploy.sh
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
  -R 127.0.0.1:21435:127.0.0.1:11435 rohit@192.168.1.113
```

In another terminal, run `ssh rohit@192.168.1.113`. For a first install,
run the following on the Jetson. Check the one-shot sample before enabling
the service. Missing measurements are null. CPU utilization needs two
readings in the same process. Omit the health argument and drop-in for
physiology alone.

```sh
cd ~/maez-jetson-physiology
python3 -c 'import sys,numpy,sqlite3; print(sys.version,numpy.__version__,sqlite3.sqlite_version)'
python3 -m jetson_physiology.experiment --simulate --seed 7 --steps 1440
python3 -m jetson_physiology.daemon --once --health-url http://127.0.0.1:21435/health

unit=maez-jetson-physiology.service
dir="$HOME/.config/systemd/user"
mkdir -p "$dir/$unit.d"
install -m 644 "$unit" "$dir/$unit"
printf '%s\n' '[Service]' 'Environment="WITNESS_ARGS=--health-url http://127.0.0.1:21435/health"' > "$dir/$unit.d/witness.conf"
systemctl --user daemon-reload
systemctl --user enable --now "$unit"
systemctl --user status --no-pager "$unit"
python3 -m jetson_physiology.daemon --status
```

To stop the sampler use `systemctl --user disable --now maez-jetson-physiology.service`.
The tunnel lasts only as long as the SSH session. Status is a local JSON
dump. For a signed envelope, add `--key-file PATH` to the status command
using a separately provisioned dedicated binary key of at least 32 bytes.
Only the nested `envelope` is signed. Use the same key on the host and
supply the durable per-key sequence high-water mark as `last_seq` to
`parse_envelope`. Atomically advance that mark before use. A second read of
the same tick is a replay. Never reset the mark for an existing key.

## Adaptive Aurora witness

Omit both timing flags for normal operation. The daemon waits for a probe to
finish before scheduling another. On a cold start the first request gets the
full socket budget. Status can stay `unknown` until the first result reaches
a sensor tick.

* The last 128 completed HTTP replies supply a rolling RTT distribution.
  Both alive and non-alive replies count. The window bounds memory and lets
  old extremes expire. The timeout uses the larger of the window maximum
  plus one median RTT and the Jacobson estimate `SRTT + 4 × RTTVAR`
  ([RFC 6298 §2](https://www.rfc-editor.org/rfc/rfc6298#section-2)).
  The empirical margin still works when a quiet run drives deviation to zero.
* The idle interval is four smoothed RTTs, targeting roughly one fifth of
  the cycle in flight under steady load. An uncertain result doubles both
  budgets without treating the wait as a completed RTT. The next HTTP reply
  clears backoff. Sudden slowdowns can still cause misses before recovery.
* Liveness bounds keep a black hole from blocking forever and fast loopback
  from spinning. The daemon permits 1–30 seconds for the socket and 2–60
  seconds for sleep. Explicit `--health-timeout` and `--health-interval` now
  set lower **ceilings** within those ranges. An old explicit 5-second cap
  will still censor slow replies. The independent sensor `--interval` also
  provides one tick of publication allowance in the freshness horizon.
* Local `--status` shows `timeout_s`, `interval_s`, their sum plus that
  allowance as `stale_after_s`, window occupancy (`samples` / `sample_count`),
  `p50_ms`, `p95_ms` and `phi` under `witness_model`. Following Hayashibara
  et al., *The φ Accrual Failure Detector* (2004), surprise is negative log
  base ten of tail probability. Here it scores the last elapsed probe time
  against **prior** RTTs using `(1 + count(RTT >= elapsed)) / (1 + samples)`,
  with null before history exists. It measures empirical delay surprise,
  so a fast refusal can have low surprise and still be uncertain.
* Checkpoint metadata stores the window, smoothed estimates, backoff and
  surprise as JSON. Each tick retains its own timing summary and any new
  probe measurements for replay. Repeated ticks never multiply one probe.
  A full window of probes between ticks triggers an early checkpoint.
  Clean shutdown checkpoints even between ticks. After an unclean stop a
  probe since the last tick may survive only as a transition. A legacy
  checkpoint loads without rewriting old rows. Learning starts empty and
  legacy readings have unknown freshness. The local summary stays outside
  the signed `jetson_physiology.v0` envelope.

## Reading evidence

* `aurora_alive` requires a complete valid alive reply. A reply with unavailable
  or non-alive health, including standby, maps to `host_reachable_daemon_down`.
  A missing tunnel, local refusal, timeout or malformed, truncated or
  oversized transfer maps to
  `unreachable_uncertain`. Neither class identifies a power failure.
* The transition log measures first failed probe to first recovered probe
  using Jetson boot time. Sampling bounds the endpoints. An interruption
  can hide intermediate changes. `crossed_session` flags a sampler restart.
  The duration is null across Jetson boots. A changed Aurora `boot_time`
  identifies a new daemon instance, which can occur without a host reboot.
* The SQLite journal under `~/.local/state/maez-jetson-physiology/` retains
  86,400 raw ticks by default (`--max-rows`). It checkpoints every 300 ticks
  or sooner for a smaller ring and on clean shutdown. Transition rows are
  append-only. New page allocation stops at 512 MiB for the main database.
  Leave space for SQLite's WAL. Keep status reads short.
* `paired_errors` compares pre-update predictions against repeating the
  preceding measurement, separately per channel. Positive MAE skill favors
  learning. A zero baseline denominator gives null. Passive command exposure
  is zero. External loads are unobserved inputs.

## Optional manual experiment

`python3 -m jetson_physiology.experiment --live --steps 1440 --ceiling 75`
deliberately changes CPU load. Run separately from passive observation.
The trial checks CPU and junction temperatures before and during pulses,
limits pulses to a 100 ms budget per 250 ms interval and aborts on a missing
required thermometer, threshold crossing or missed pulse. The default trial
takes about six minutes. A sampled guard cannot guarantee a peak between reads.

Both modes forecast before the action. Two independent copies of
`LifelongBodyCore` receive the same outcomes and elapsed intervals.
Only the aware copy gets the command. The last third is scored prequentially,
with updates after each forecast. Skill is one minus the ratio of aware MSE
to control MSE. Each channel must beat both controls on both metrics for
`beats_both`. Simulation verifies the comparison on a known coupled system.
Physical coupling requires a separate hardware result.
