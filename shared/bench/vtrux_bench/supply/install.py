"""Install helper for the bench supply's service (SUPPLY-INSTALL.md). It
reads the supply's USB IDs on the bench host when it runs, so the IDs
never go into git (DEVICES-SPEC S3), and nobody types them by hand.

    python -B -m vtrux_bench.supply.install link
        print the supply's /dev/serial/by-id/ link
    python -B -m vtrux_bench.supply.install udev-rule --out PATH
        write the udev rule for the supply's port (K2)
    python -B -m vtrux_bench.supply.install config --bench-log PATH --out PATH
        write the service's configuration (K3, K6a, K8, K9)

The supply is the one USB serial device whose USB manufacturer string
starts with MANUFACTURER. None, or more than one, refuses (S2). Nothing
here opens the port, so nothing is sent to the supply. A file that exists
already is not replaced: delete it first.
"""

import argparse
import json
import os
import sys

from vtrux_bench import serial_dev as SD

MANUFACTURER = "Korad"
RULE = ('SUBSYSTEM=="tty", ATTRS{idVendor}=="%(vid)s", ATTRS{idProduct}=="%(pid)s", '
        'ATTRS{serial}=="%(serial)s", OWNER="vtrux-supply", GROUP="root", '
        'MODE="0600", ENV{ID_MM_DEVICE_IGNORE}="1"\n')
CONFIG = {
    "idn_prefix": "KORAD KA3005P",
    "absolute": {"volts": 14.5, "amps": 0.2},
    "socket": "/run/vtrux-supply/supply.sock",
    "log": "/var/log/vtrux-supply/service.jsonl",
    "lock_poll_s": 1.0,
    "settle_tolerance_v": 0.1,   # the user, 2026-11-30, from bring-up step 6
}


class Refused(Exception):
    pass


def manufacturer(e, root=None):
    """The USB manufacturer string of listing entry e, or None."""
    if e["usb"] is None:
        return None
    root = SD.SYS_ROOT if root is None else root
    for dirpath, dirnames, filenames in os.walk(os.path.join(root, "devices")):
        if os.path.basename(dirpath) == e["usb"] and "manufacturer" in filenames:
            with open(os.path.join(dirpath, "manufacturer"), encoding="ascii",
                      errors="replace") as f:
                return f.read().strip()
    return None


def find(root=None, by_id=None):
    """The supply's listing entry (serial_dev.listing)."""
    found = [e for e in SD.listing(root, by_id)
             if (manufacturer(e, root) or "").startswith(MANUFACTURER)]
    if len(found) != 1:
        raise Refused("%d USB serial devices from %s, not 1: plug in the supply, "
                      "and only the one" % (len(found), MANUFACTURER))
    e = found[0]
    if not (e["vid"] and e["pid"] and e["serial"]):
        raise Refused("the supply's port has no USB serial number: %s"
                      % SD.describe(e))
    return e


def _write_new(path, text):
    if os.path.exists(path):
        raise Refused("%s exists already: delete it first" % path)
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(text)
    os.chmod(path, 0o644)


def udev_rule(e):
    return RULE % e


def config(e, bench_log):
    cfg = {"device": {"vid": e["vid"], "pid": e["pid"], "serial": e["serial"],
                      "interface": e["interface"]}}
    cfg.update(CONFIG)
    cfg["bench_log"] = bench_log
    return json.dumps(cfg, indent=2) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vtrux_bench.supply.install")
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("link")
    r = sub.add_parser("udev-rule")
    r.add_argument("--out", required=True)
    c = sub.add_parser("config")
    c.add_argument("--bench-log", required=True)
    c.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        e = find()
        if a.what == "link":
            print(e["port"])
        elif a.what == "udev-rule":
            _write_new(a.out, udev_rule(e))
            print("wrote %s" % a.out)
        else:
            if not os.path.isabs(a.bench_log):
                raise Refused("--bench-log must be an absolute path")
            _write_new(a.out, config(e, a.bench_log))
            print("wrote %s" % a.out)
    except (Refused, SD.Refused, OSError) as err:
        print("refused: %s" % err, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
