# Owner actions — none of these has been run

Every command below is for the owner. Nothing in `deploy/headless_v0/` has been
applied, installed, enabled, or referenced by a running process. Each step is
independently reversible and listed with its rollback.

Run them in this order; each is safe to stop after.

---

## Step 1 — remove the GUI coupling from the installed daemon

The installed `~/.config/systemd/user/maez.service` is hand-written, so a
drop-in is the minimal change.

```bash
mkdir -p ~/.config/systemd/user/maez.service.d
cp ~/maez/deploy/headless_v0/dropins/maez.service.d/10-no-gui-coupling.conf \
   ~/.config/systemd/user/maez.service.d/
systemctl --user daemon-reload
# takes effect at the unit's next natural restart — do NOT restart for this
```

**Verify** (after the next natural restart):

```bash
tr '\0' '\n' < /proc/$(systemctl --user show maez.service -p MainPID --value)/environ \
  | grep -E '^(DISPLAY|XAUTHORITY)=' || echo "GUI coupling gone"
```

**Rollback:** `rm ~/.config/systemd/user/maez.service.d/10-no-gui-coupling.conf`
then `systemctl --user daemon-reload`.

**Expected effect:** none on behaviour. `xdotool` is not installed, so every X11
path in the daemon already fails at the missing-binary check before `DISPLAY` is
read; the auth path the unit set does not exist either.

## Step 1b — the repo template, for future installs

```bash
cd ~/maez
git apply deploy/headless_v0/patches/0001-remove-gui-coupling-from-maez-template.patch
```

**Rollback:** `git apply -R` the same patch.

---

## Step 2 — persistent user manager (linger)

This is the step that lets Maez keep existing after logout.

```bash
loginctl enable-linger "$USER"
```

**Verify:**

```bash
loginctl show-user "$USER" -p Linger      # expect Linger=yes
ls /var/lib/systemd/linger/               # expect a file named for the user
```

**Rollback:** `loginctl disable-linger "$USER"` (removes the marker file; the
manager returns to session-scoped).

**State plainly before running it:** while linger is on, the user manager and
every *enabled* user unit keep running after logout and start unattended at
boot. That is the point, and it is also a change in what runs on this machine
unattended. It starts no compositor, so compositor-bound organs stay
unavailable — correctly.

---

## Step 3 — body runtime supervision (only once the organ entry points exist)

The units reference `python3 -m maez_body.organ`, `maez_body.browser` and
`maez_body.gui_organ`. **Those modules do not exist yet.** Installing these
units before they do would produce units that fail to start. This step is
listed for completeness and is blocked on a separate, later authorization to
promote the research organs into a canonical package.

```bash
cp ~/maez/deploy/headless_v0/units/*.target ~/.config/systemd/user/
cp ~/maez/deploy/headless_v0/units/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now maez-body.target
systemctl --user enable maez-organ@process.service   # etc. per channel
```

**Rollback:** `systemctl --user disable --now` each unit, delete the files,
`systemctl --user daemon-reload`.

---

## Step 4 — GUI helpers (optional, only where a compositor exists)

```bash
cp ~/maez/deploy/headless_v0/units/maez-gui.target ~/.config/systemd/user/
cp ~/maez/deploy/headless_v0/units/maez-gui-organ@.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable maez-gui.target
```

`maez-gui.target` is `WantedBy=graphical-session.target`, so it starts only when
a graphical session does and stops with it. On a headless node it never starts.

**Rollback:** disable and delete, as Step 3.

---

## Never run as part of this closure

- Restarting the canonical daemon to pick up Step 1 — it takes effect naturally.
- Stopping `llama-server.service` or any model unit.
- `terminate-user` or anything that ends the owner's session.
- Any capability grant, `input`-group membership, or `/dev/input` access.
