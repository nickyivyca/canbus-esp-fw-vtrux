# Installing the bench supply's protection service

**Owner:** tester (gen-inhibit), 2026-11-21; changed 2026-11-28 for the
user's rulings on DEVICES-SPEC section 2 (shared/bench/VALIDATION.md),
and again the same day for the user's ruling that the install does not
start the service.
Written for the gen-inhibit reviewer to put to the user. The user does
every step, as root, on the bench host (madhouse-debian), except the ones
sections 1 and 5 mark as the sessions' user's. Sessions cannot do the others, and
DEVICES-SPEC K1-K2 says they must not be able to.

Sections 1-7 are the install, step 3 of
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/korad-supply-bringup.md`. The
install does not start the service, and nothing in it writes to the
supply (user, 2026-11-28). Sections 8 and 9 are the service's first start
and its checks. They are in step 4, with the supply's output connected to
nothing. Section 10 is for later, when a fault latches.

**Do not unplug or replug the supply until section 3's rule is in.**
Section 3 says why.

What it installs: `vtrux_bench/supply/service.py` (DEVICES-SPEC K1-K9),
from a pinned `shared/main` tag, running as a system service under its own
user. That user alone owns the KA3005P's port. Every other caller reaches
the supply through the service's socket with `vtrux_bench/supply/client.py`.

`<tag>` below is the `shared/main` tag the reviewer names at merge.
`<vid>`, `<pid>` and `<serial>` are the supply's USB IDs. They are bench
identifiers: they go in the udev rule and the configuration on the bench
host, and never into git (DEVICES-SPEC S3).

## 1. The pinned code (K1)

The code is an export of the tag's `shared/bench`, with no git link. Do
not make a git worktree under `/opt`. Root's git refuses the anchor clone,
which the sessions' user owns ("dubious ownership"). Under sudo it would
write root-owned files into the anchor's `.git/worktrees/`, which the
sessions' user cannot remove, and the anchor would list a worktree under
`/opt`.

As the sessions' user, export the tag to a temporary file:

```
git -C <anchor clone> fetch origin
git -C <anchor clone> archive --format=tar -o <a temp file>.tar <tag> shared/bench
```

Then, as root, extract it and make it read-only:

```
mkdir -p /opt/vtrux-supply/shared-<tag>
tar -xf <a temp file>.tar -C /opt/vtrux-supply/shared-<tag>
chown -R root:root /opt/vtrux-supply
chmod -R a-w /opt/vtrux-supply/shared-<tag>/shared
```

This gives `/opt/vtrux-supply/shared-<tag>/shared/bench/`, the folder the
unit's `PYTHONPATH` names (section 6).

Then, as the sessions' user, check that the export is the tag. Each file's
git blob hash must equal the tag's, and the two file counts must be equal:

```
cd /opt/vtrux-supply/shared-<tag>
git -C <anchor clone> ls-tree -r <tag> shared/bench |
  while IFS=$'\t' read -r meta path; do
    [ "$(git hash-object "$path")" = "${meta##* }" ] || echo "DIFFERENT: $path"
  done
echo "in the tag: $(git -C <anchor clone> ls-tree -r <tag> shared/bench | wc -l)"
echo "extracted:  $(find shared -type f | wc -l)"
```

No `DIFFERENT` line may print. A changed file prints `DIFFERENT`, and an
extra file makes the counts differ. Then delete the temporary file.

The service runs with `-B` and `PYTHONDONTWRITEBYTECODE=1`, so nothing is
written into the export. To move to a newer tag, make a new export beside
this one the same way, point the unit's `PYTHONPATH` at it, and restart
the service. A client of another protocol version is refused (K1).

## 2. The service's user and the sessions' group (K2)

```
groupadd --system vtrux-bench
useradd --system --no-create-home --shell /usr/sbin/nologin \
        --gid vtrux-bench vtrux-supply
usermod -aG vtrux-bench <the sessions' user>
```

- `vtrux-supply` runs the service and owns the supply's port.
- `vtrux-bench` is the service's group. The socket is `0660` in that group,
  so the sessions' user can connect. The port itself stays `0600`
  `vtrux-supply`, so being in the group does not open the supply.

The sessions' user must not be put in `vtrux-supply`. The sessions need no
sudo rule for this service. The only sudo rule today is `canctl`, and it
must stay the only one.

## 3. The udev rule (K2, S1)

Put this rule in before any other step that uses the supply's port.
Sections 1 and 2 do not use the port. They make the code export that reads
the IDs and the user that the rule names. The reasons for the order:
- ModemManager is active on madhouse-debian. It probes a serial port
  that looks like a modem, and probing writes AT commands to it.
- The supply's port looks like a modem to it. Its udev properties have
  `ID_MM_CANDIDATE=1`, and its CDC interface reports the AT-command
  protocol (class 02, subclass 02, protocol 01).
- The ModemManager journal shows that it checked the supply's USB device
  on 2026-11-25 at 06:53 and at 14:07, when the supply was plugged in.
- Without the rule, the port is `root:dialout 0660`. The sessions' user is
  in `dialout`, so any session can open the port.

A plug-in or replug of the supply gives ModemManager a new chance to probe
the port. So do not unplug or replug the supply until the rule is in.

Read the supply's IDs with the supply plugged in. This reads sysfs only,
and does not open the port:

```
PYTHONPATH=/opt/vtrux-supply/shared-<tag>/shared/bench \
  python3.13 -B -m vtrux_bench.serial_dev
```

Then write `/etc/udev/rules.d/90-vtrux-supply.rules`, with the IDs filled in:

```
SUBSYSTEM=="tty", ATTRS{idVendor}=="<vid>", ATTRS{idProduct}=="<pid>", ATTRS{serial}=="<serial>", OWNER="vtrux-supply", GROUP="root", MODE="0600", ENV{ID_MM_DEVICE_IGNORE}="1"
```

Then apply it to the supply's port alone, and check the result:

```
udevadm control --reload
udevadm trigger --action=change --name-match=/dev/serial/by-id/<the supply's link>
udevadm settle
ls -lL /dev/serial/by-id/<the supply's link>   # crw------- 1 vtrux-supply root
```

The group is `root`, not `vtrux-supply`. Section 2 makes no
`vtrux-supply` group, and udev cannot set a group that does not exist.

Do not use `udevadm trigger --subsystem-match=tty`. It sends a change event
to every tty, the boards' ports included.

`ID_MM_DEVICE_IGNORE` keeps ModemManager from probing the port.

## 4. The configuration (K3, K5, K8, K9)

Write `/etc/vtrux-supply/config.json`, owned by `root:root`, mode `0644`.
The service refuses any other owner, and a file writable by group or
others:

```json
{
  "device": {"vid": "<vid>", "pid": "<pid>", "serial": "<serial>", "interface": 0},
  "idn_prefix": "KORAD KA3005P",
  "absolute": {"volts": 14.5, "amps": 0.2},
  "suites": {
    "<suite name>": {"volts": <its maximum>, "amps": <its maximum>}
  },
  "socket": "/run/vtrux-supply/supply.sock",
  "socket_mode": "0660",
  "log": "/var/log/vtrux-supply/service.jsonl",
  "journals": "<REVERSE_IT_DIR>/firmware/supply-log",
  "bench_log": "<REVERSE_IT_DIR>/firmware/bench-log.jsonl",
  "lock_poll_s": 1.0,
  "over_tolerance_v": 0.5,
  "settle_tolerance_v": 0.3
}
```

- `absolute` holds the user's limits (K3; user, 2026-11-11).
- `suites` holds each suite's own limits (K3; user, 2026-11-28), one entry
  per suite, each at or below `absolute`. The service refuses a
  configuration with a suite above it. A suite's committed code names its
  suite and never its limits. Every setpoint or current-limit write, and
  every output on, names a suite. If it names no suite, or one not in this
  list, the service refuses it. An output off needs no suite. A hand take
  names a suite too, so give hand work its own entry, such as one for
  bring-up.
- `interface` is the one `serial_dev` lists for the supply. If the supply has
  only one interface, the key may be left out.
- `journals` is the folder of the holders' records (K9): one file per
  holder, beside the bench log, which sessions can read. Step 5 makes it.
- **Provisional values, for bring-up only.** Bring-up measures
  `over_tolerance_v` and `settle_tolerance_v`, and the user then sets them:
  - `over_tolerance_v` is K5's margin above the commanded voltage, checked
    at each write. The service does not poll the output.
  - `settle_tolerance_v` is K8's settle check. The settle timeout is fixed
    at 3 s and is not in this file.
  - `lock_poll_s` is how often the bench log is read for K7 and K8a.
- The supply's own over-voltage and over-current protection (OVP, OCP) is
  not in this file (K8b; user, 2026-11-28). Set it by hand on the supply's
  front panel. The service never sets it and does not read it back: the
  supply has no query for it, and STATUS? has no bit for it.
- The keys `poll_s`, `settle_timeout_s`, `protection` and
  `protection_bits` are gone (user, 2026-11-28). The service refuses a
  configuration that still has one of them.

## 5. Reading the bench log, writing the supply log (K7, K8a, K9)

The service reads the bench log, and never writes it. It writes one
folder, the supply log, `$REVERSE_IT_DIR/firmware/supply-log/`, and no
other. On madhouse-debian every folder on the way to
`$REVERSE_IT_DIR/firmware/` is readable by others, except the home folder,
which is `0700`. Give the service's user passage through the home folder
only, with no listing, and write access to the supply log folder only:

```
setfacl -m u:vtrux-supply:x <the sessions' user's home folder>
sudo -u vtrux-supply head -c 0 <REVERSE_IT_DIR>/firmware/bench-log.jsonl && echo readable
```

Then, as the sessions' user (so that the sessions own the folder and can
read it), make the supply log folder:

```
mkdir <REVERSE_IT_DIR>/firmware/supply-log
```

Then, as root, give the service's user write access to that folder alone:

```
setfacl -m u:vtrux-supply:rwx <REVERSE_IT_DIR>/firmware/supply-log
sudo -u vtrux-supply touch <REVERSE_IT_DIR>/firmware/supply-log/.check && echo writable
rm <REVERSE_IT_DIR>/firmware/supply-log/.check
```

The service makes each holder's file readable by others (`0644`), so
sessions can read and copy it. If the service cannot write its log or a
holder's file, it turns the output off, reads that back, and refuses every
write until it can write again (K9).

## 6. The unit

Write `/etc/systemd/system/vtrux-supply.service`:

```
[Unit]
Description=Vtrux bench supply protection service (DEVICES-SPEC K2)

[Service]
User=vtrux-supply
Group=vtrux-bench
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONPATH=/opt/vtrux-supply/shared-<tag>/shared/bench
ExecStart=/usr/bin/python3.13 -B -m vtrux_bench.supply.service --config /etc/vtrux-supply/config.json
RuntimeDirectory=vtrux-supply
RuntimeDirectoryMode=0750
LogsDirectory=vtrux-supply
LogsDirectoryMode=0755
Restart=no
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=<REVERSE_IT_DIR>/firmware/supply-log
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
```

Then load it, and do not start it:

```
systemctl daemon-reload
```

Do not run `systemctl enable` or `systemctl start` in the install. Enable
also starts the service at the next boot, and a start writes to the
supply. The first start is section 8, in step 4.

- **`Restart=no` is required.** A restart clears a latched fault (K6), so a
  service that restarted itself would clear faults without the user.
- `ProtectHome=read-only` keeps the service from writing anywhere under
  `/home`. `ReadWritePaths` opens the supply log folder alone (K9).

## 7. Check after installing

Run this from a session's shell. It needs no running service. The sessions'
user must not be able to open the port:

```
head -c 0 /dev/serial/by-id/<the supply's link>   # Permission denied
```

## 8. The first start (plan step 4)

Do this at the start of step 4, with the supply's output connected to
nothing:

```
systemctl enable --now vtrux-supply
systemctl status vtrux-supply
```

- `enable` also starts the service at each boot. `--now` starts it at once.
- The service refuses to start if:
  - the configuration is not root's;
  - no device, or more than one, matches the IDs (S2);
  - the port cannot be opened exclusively;
  - the device's `*IDN?` answer does not start with `idn_prefix`.

  The reason is in `journalctl -u vtrux-supply`.
- At each start, the service sends `*IDN?`, `STATUS?`, `VSET1?` and
  `ISET1?`. If the output is on, it also sends `OUT0` and reads `STATUS?`
  back (K6). If one of the reads fails, it latches a fault, and the fault
  also sends `OUT0`. It sends no other command until a client asks.
- When it stops, it always sends `OUT0` once more and reads it back, a
  latched fault included, and logs the result (K6).

## 9. Checks after the first start

Run these from a session's shell:
- The service answers:

  ```
  PYTHONPATH=<a shared/bench at the tag> python3.13 -B -c "from vtrux_bench.supply.client import Supply; import os; print(Supply('tester (gen-inhibit)', os.getpid()).hello())"
  ```

- K10's bring-up items then run on the real supply, under the bench lock,
  each recorded (DEVICES-SPEC K10).

## 10. Clearing a fault (K6)

```
systemctl restart vtrux-supply
```

Only the user does this. The fault is in `/var/log/vtrux-supply/service.jsonl`,
and in the file of the holder that held the bench, under
`<REVERSE_IT_DIR>/firmware/supply-log/`. If the output did not read back
off when the fault latched, the service keeps sending the off command and
reading it back, and logs each attempt (`off-retry`), until it reads off
or the service stops (K6). The restart's stop sends the off command once
more and logs the result (`stop-off`).

## Things K10 must look at on this unit

Each of these is about this unit, and none has been checked on it yet:
- How the supply's own OVP and OCP behave, so the user can set them on
  the front panel (K8b).
- Whether the supply's own protection stays on after the supply is power
  cycled (user, 2026-11-28).
- How fast the output falls after a step down with no load (user,
  2026-11-28). K5's check uses the higher setpoint at a step down, so the
  fall sets how much `over_tolerance_v` must allow at the next write.
- The settle tolerance, `settle_tolerance_v` (K8).
- Whether ISET1? answers with exactly three decimals. The driver refuses
  any other answer as garbled, and that trips (K4).
- Whether the protocol's gaps (`ka3005p.GAP_S`, `READ_GAP_S`, `TIMEOUT_S`)
  suit this unit.
