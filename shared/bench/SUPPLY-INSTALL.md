# Installing the bench supply's protection service

**Owner:** tester (gen-inhibit), 2026-11-21; changed 2026-11-28 and
2026-11-29 for the user's rulings on DEVICES-SPEC section 2
(shared/bench/VALIDATION.md).
Written for the gen-inhibit reviewer to put to the user.

Blocks 1-4 are the install, step 3 of
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/korad-supply-bringup.md`. The
install does not start the service, and nothing in it writes to the
supply (user, 2026-11-28). The first start and its checks are step 4's
(section "Step 4"), with the supply's output connected to nothing.

What it installs: `vtrux_bench/supply/service.py` (DEVICES-SPEC K1-K9),
from a pinned `shared/main` tag, running as a system service under its own
user, `vtrux-supply`. That user alone owns the KA3005P's port. Every other
caller reaches the supply through the service's socket with
`vtrux_bench/supply/client.py`.

## How to run the blocks

- Paste each block whole into a shell of the sessions' user on the bench
  host (madhouse-debian), with the supply plugged in. Root's steps use
  `sudo`, so `$REVERSE_IT_DIR` and `$HOME` are the sessions' user's.
- In each block, replace `<tag>` with the `shared/main` tag the reviewer
  names at merge, and `<anchor clone>` with the path of this repo's anchor
  clone.
- Block 3 is a check. Do not run block 4 until block 3 shows what it says
  to look for.
- No block needs the supply's USB IDs typed in. The helper
  `vtrux_bench.supply.install` reads them on the host when it runs, so
  they never go into git (DEVICES-SPEC S3). It reads sysfs only and does
  not open the port.

## Block 1: export the code (the sessions' user)

The code is an export of the tag's `shared/bench`, with no git link (K1).
Root's git refuses the anchor clone, which the sessions' user owns, so the
sessions' user makes the export:

```
TAG=<tag>
git -C <anchor clone> fetch origin
git -C <anchor clone> archive --format=tar -o /tmp/vtrux-supply-$TAG.tar $TAG shared/bench
```

## Block 2: install as root

This block extracts the code read-only and makes the service's user. It
lets that user pass through the sessions' user's home folder, with no
listing, to read the bench log (K8a). It writes the udev rule for the
supply's port, reloads udev, and applies the rule to the supply's port
alone.

```
TAG=<tag>
B=/opt/vtrux-supply/shared-$TAG/shared/bench
sudo mkdir -p /opt/vtrux-supply/shared-$TAG
sudo tar -xf /tmp/vtrux-supply-$TAG.tar -C /opt/vtrux-supply/shared-$TAG
sudo chown -R root:root /opt/vtrux-supply
sudo chmod -R a-w /opt/vtrux-supply/shared-$TAG/shared
sudo useradd --system --no-create-home --shell /usr/sbin/nologin vtrux-supply
sudo setfacl -m u:vtrux-supply:x "$HOME"
sudo env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$B python3.13 -B -m vtrux_bench.supply.install udev-rule --out /etc/udev/rules.d/90-vtrux-supply.rules
sudo udevadm control --reload
LINK=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$B python3.13 -B -m vtrux_bench.supply.install link) && sudo udevadm trigger --action=change --name-match="$LINK" && sudo udevadm settle
```

- The rule makes the port `0600`, owned by `vtrux-supply`, group `root`.
  `ENV{ID_MM_DEVICE_IGNORE}="1"` keeps ModemManager off the port.
- The helper refuses to replace a rule that exists already. To write it
  again, delete `/etc/udev/rules.d/90-vtrux-supply.rules` first.
- The trigger names the supply's port alone. `--subsystem-match=tty` would
  send a change event to every tty, the boards' ports included.
- Optional: check that the export is the tag. As the sessions' user, each
  file's git blob hash must equal the tag's, and the two counts must be
  equal. No `DIFFERENT` line may print:

  ```
  TAG=<tag>
  cd /opt/vtrux-supply/shared-$TAG
  git -C <anchor clone> ls-tree -r $TAG shared/bench |
    while IFS=$'\t' read -r meta path; do
      [ "$(git hash-object "$path")" = "${meta##* }" ] || echo "DIFFERENT: $path"
    done
  echo "in the tag: $(git -C <anchor clone> ls-tree -r $TAG shared/bench | wc -l)"
  echo "extracted:  $(find shared -type f | wc -l)"
  cd -
  ```

## Block 3: check (run it, then look)

```
TAG=<tag>
B=/opt/vtrux-supply/shared-$TAG/shared/bench
ls -lL "$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$B python3.13 -B -m vtrux_bench.supply.install link)"
sudo -u vtrux-supply head -c 0 "$REVERSE_IT_DIR/firmware/bench-log.jsonl" && echo "V2: vtrux-supply can read the bench log"
```

Look for both of these before block 4:
- **V1:** the `ls` line starts `crw------- 1 vtrux-supply root`.
- **V2:** the line `V2: vtrux-supply can read the bench log`, with no
  "Permission denied" before it.

## Block 4: the configuration and the unit, as root

This block writes the configuration with the supply's IDs and the bench
log's path, writes the unit, and loads it. It does not start the service.

```
TAG=<tag>
B=/opt/vtrux-supply/shared-$TAG/shared/bench
sudo env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$B python3.13 -B -m vtrux_bench.supply.install config --bench-log "$REVERSE_IT_DIR/firmware/bench-log.jsonl" --out /etc/vtrux-supply/config.json
sudo tee /etc/systemd/system/vtrux-supply.service > /dev/null <<EOF
[Unit]
Description=Vtrux bench supply protection service (DEVICES-SPEC K2)

[Service]
User=vtrux-supply
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONPATH=$B
ExecStart=/usr/bin/python3.13 -B -m vtrux_bench.supply.service --config /etc/vtrux-supply/config.json
RuntimeDirectory=vtrux-supply
RuntimeDirectoryMode=0755
LogsDirectory=vtrux-supply
LogsDirectoryMode=0755
Restart=no
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
```

- **Do not run `systemctl enable` or `systemctl start` in the install.**
  Enable also starts the service at the next boot, and a start writes to
  the supply.
- **`Restart=no` is required.** A restart clears a latched fault (K6), so a
  service that restarted itself would clear faults without the user.
- The socket is `0666` and its folder `0755`: every local user may
  connect (K2). K7 limits who may write. No group is needed.
- `LogsDirectory` is `/var/log/vtrux-supply/`. The service writes its log
  there, and one file per holder beside it (K9), readable by every user.
  It writes nowhere else.

The configuration, `/etc/vtrux-supply/config.json`, is owned by root,
mode `0644`. The service refuses any other owner, and a file writable by
group or others. The helper writes:
- `device`: the supply's USB IDs, read on the host.
- `idn_prefix`: `KORAD KA3005P`.
- `absolute`: 14.5 V and 0.2 A, the user's limits (K3; user,
  2026-11-11). A suite may ask for any value within them.
- `socket`, `log`, `bench_log`, `lock_poll_s` (1.0 s, how often the bench
  log is read for K7 and K8a).
- `settle_tolerance_v`: 0.3 V, **provisional**. K8's settle check uses it.
  Bring-up measures it, and the user then sets it. The settle timeout is
  fixed at 3 s and is not in this file.

The supply's own over-voltage and over-current protection (OVP, OCP) is
not in this file (K8b). Set it by hand on the supply's front panel. The
service never sets it and does not read it back. The keys `poll_s`,
`settle_timeout_s`, `protection`, `protection_bits`, `suites` and
`over_tolerance_v` are gone; the service refuses a configuration that
still has one of them. The helper refuses to replace a configuration that
exists already: delete it first.

## Step 4: the first start

Do this at the start of step 4, with the supply's output connected to
nothing:

```
sudo systemctl enable --now vtrux-supply
systemctl status vtrux-supply
```

- `enable` also starts the service at each boot. `--now` starts it at once.
- The service refuses to start only if the configuration is not root's or
  is malformed, or its socket cannot be made. The reason is in
  `journalctl -u vtrux-supply`.
- With no supply found (unplugged, off, another device, or more than one
  matching the IDs), the service runs: no fault, no exit (K6a). Reads say
  there is no supply, and writes are refused. It looks for the supply every
  few seconds, and logs the absence once.
- When it finds the supply, it sends `*IDN?`, then `STATUS?`, `VSET1?` and
  `ISET1?`. If the output is on, it also sends `OUT0` and reads `STATUS?`
  back. It sends no other command until a holder writes.
- If the supply's port fails while it runs (USB unplugged or reset, the
  supply's mains off), it closes the port, logs it once, and looks again.
  A fault latches only if a holder had turned the output on (K6a).
- When it stops, it sends `OUT0` and reads it back, a latched fault
  included, and logs the result (K6).

Then check from a session's shell that the service answers. `supply` in
the reply is `true` once the supply is found:

```
PYTHONPATH=/opt/vtrux-supply/shared-<tag>/shared/bench python3.13 -B -c "from vtrux_bench.supply.client import Supply; import os; print(Supply('tester (gen-inhibit)', os.getpid()).hello())"
```

K10's bring-up items then run on the real supply, under the bench lock,
each recorded (DEVICES-SPEC K10).

## Clearing a fault (K6)

```
sudo systemctl restart vtrux-supply
```

Only the user does this. The fault is in
`/var/log/vtrux-supply/service.jsonl`, and in the file of the holder that
held the bench, beside it. If the output did not read back off when the
fault latched, the fault says so (`off_read_back` false); the service does
not retry the off (K6). The restart's stop sends `OUT0` once more and logs
the result (`stop-off`).

To move to a newer tag, run blocks 1 and 2's extract lines for the new
tag, point the unit's `PYTHONPATH` at it, run `sudo systemctl
daemon-reload`, and restart the service. A client of another protocol
version is refused (K1).

## Things K10 must look at on this unit

Each of these is about this unit, and none has been checked on it yet:
- The service starts with the supply unplugged, and finds it when it is
  plugged in (K6a).
- A power cycle of the supply with the output off is a lost supply and
  then a found one, with no fault (K6a).
- How the supply's own OVP and OCP behave, so the user can set them on the
  front panel (K8b).
- Whether the supply's own protection stays on after the supply is power
  cycled (user, 2026-11-28).
- The settle tolerance, `settle_tolerance_v` (K8).
- Whether ISET1? answers with exactly three decimals. The driver refuses
  any other answer as garbled, and that trips (K4).
- Whether the protocol's gaps (`ka3005p.GAP_S`, `READ_GAP_S`, `TIMEOUT_S`)
  suit this unit.
