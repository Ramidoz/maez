# Jetson physiology and authenticated continuity

This is an independent sensor and witness under Decisions 24, 27, 29 and
32 (ADRs 0029, 0032, 0034 and 0037). Aurora retains sole continuity authority.
The optional v1 report carries structured limb observations only. The
default configuration has no publisher and the host shadow flag is off.
Local v0 signed status remains available.

## Activate Phase 2 after merge on an existing Phase 1 installation

Keep the existing authenticated SSH forward running. Verify the Jetson SSH
host key independently before provisioning. The forward must bind only the
Jetson loopback address and reach Aurora's local daemon. No LAN listener
is required. The directions below assume both services run as the same
named user on their respective hosts and use their existing user units.

### 1. Stage the merged package and provision a new dedicated key

Run this once in Bash on Aurora from the merged checkout. The commands
refuse to overwrite existing keys. If already provisioned, keep the same
matching files on both machines and run only the deployment command.
Keep the binary key out of the checkout, unit environment and command line.

```sh
set -e
umask 077
export MAEZ_JETSON_SSH=rohit@192.168.1.113
devices/jetson_physiology/deploy.sh
key="$HOME/.config/maez-jetson-physiology/witness.key"
mkdir -p "$(dirname "$key")"
python3 -c 'import secrets, sys
with open(sys.argv[1], "xb") as f:
    f.write(secrets.token_bytes(32))' "$key"
chmod 0600 "$key"
ssh -T -o StrictHostKeyChecking=yes "$MAEZ_JETSON_SSH" '
  set -eC
  umask 077
  mkdir -p "$HOME/.config/maez-jetson-physiology"
  key="$HOME/.config/maez-jetson-physiology/witness.key"
  cat > "$key"
  chmod 0600 "$key"
  test "$(wc -c < "$key")" -eq 32
' < "$key"
```

### 2. Enable Aurora intake

Run on Aurora after merge. Only the file path is configured. Missing,
symlinked, non-regular, short or group/world-accessible files fail closed.

```sh
dir="$HOME/.config/systemd/user/maez.service.d"
mkdir -p "$dir"
cat > "$dir/jetson-physiology.conf" <<'UNIT'
[Service]
Environment=MAEZ_JETSON_PHYSIOLOGY_SHADOW=1
Environment=MAEZ_JETSON_PHYSIOLOGY_KEY_FILE=%h/.config/maez-jetson-physiology/witness.key
UNIT
systemctl --user daemon-reload
systemctl --user restart maez.service
```

### 3. Enable Jetson publication

Run on the Jetson. This drop-in replaces the complete `WITNESS_ARGS`
value. Preserve any site-specific arguments and check for later overrides
with `systemctl --user cat maez-jetson-physiology.service`.

```sh
unit=maez-jetson-physiology.service
dir="$HOME/.config/systemd/user/$unit.d"
mkdir -p "$dir"
cat > "$dir/zz-publish.conf" <<'UNIT'
[Service]
Environment="WITNESS_ARGS=--health-url http://127.0.0.1:21435/health --publish-url http://127.0.0.1:21435/body/jetson_physiology --key-file %h/.config/maez-jetson-physiology/witness.key"
UNIT
systemctl --user daemon-reload
systemctl --user restart "$unit"
systemctl --user status --no-pager "$unit"
```

### 4. Check delivery on Aurora

```sh
curl -fsS http://127.0.0.1:11435/health |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["jetson_physiology"])'
```

During normal operation, look for `fresh` and advancing `last_seq` across
probe cycles. Before the first verified delivery the state is `unavailable`.
Standby keeps its minimal health response. Report age uses Aurora receipt
time. Probe age is separate. A stale delivery suppresses current vitals in
runtime presence. The latest completed recovery in the rolling 24 hours
can remain visible with explicit limb provenance. These facts do not alter
the runtime lifecycle journal or autobiographical memory.

The Jetson reserves a publication sequence in the checkpoint before POST.
A failed attempt leaves a sequence gap. The learned probe timeout also
bounds the POST, and each completed probe triggers publication without
waiting for the network before scheduling the next probe. Before its first sensor
tick a new process reports probe facts with null sensor values. The wire horizon uses the learned summary
with a physical limit of 300 seconds. Each report repeats the latest eight
transitions. Longer delivery gaps can leave earlier transitions only in
the Jetson append-only log. Aurora retains the latest 256 received events
per key in `<memory_dir>/jetson_physiology_witness.db`. Retain this database
and the Jetson checkpoint across restarts. If either counter is lost or
rolled back, provision a new dedicated key on both machines before resuming.

To disable, remove only the two Phase 2 drop-ins above, reload both user
managers and restart the corresponding units. Keep the Phase 1 forward,
witness configuration, keys and databases intact.

## Phase 3 innovation shadow

`deploy.sh` stages `jetson_physiology/innovation_filter.py` verbatim as a
regular `0644` file. The staged sources target Python 3.10. Tests check
their syntax against the 3.10 grammar.

The shadow is off by default. Delivery uses the Phase 1 SSH tunnel and
the Phase 2 publisher, witness key and Aurora intake. On Jetson, add
`--innovation-shadow` to the daemon arguments or set
`MAEZ_JETSON_INNOVATION_SHADOW=1`. On Aurora, set
`MAEZ_JETSON_INNOVATION_SHADOW=1` alongside `MAEZ_JETSON_PHYSIOLOGY_SHADOW=1`.

The filter checkpoints to `innovation.json` under `--state-dir` by default.
Quiet ticks emit no cue. Both ends derive a domain-separated signing key
for `jetson_innovation.v0` using HMAC-SHA256 with the Phase 2 witness key
and the label `maez:jetson_innovation.v0`. Aurora stores verified cues
separately from the heartbeat with `live_influence=0`.

## First install and Phase 1 tunnel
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
