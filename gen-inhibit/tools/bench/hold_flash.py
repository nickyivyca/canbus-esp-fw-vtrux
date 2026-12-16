#!/usr/bin/env python3
"""Spec 6.7 "RAM only: turning it on or off writes no flash (5.1 item 3)", the 12.4 row "hold"'s
clause "no flash write on either request", on the bench. Gen-inhibit tester, 2026-12-16.

In mode 0, on the image the WiCAN runs (the suite's HOLDflash step: _man), with the WiCAN
powered by the bench supply and so on USB:
  R0    wican_boot's data op over USB: the partition table and every data partition's sha256
        (its bytes are never kept: NVS holds the WiFi credentials). The release then boots the
        WiCAN, and the page must come back on a new boot;
  idle  IDLE_S s, no request;
  R1    the same. This is the CONTROL: R0 and R1 bracket a boot and an idle with no request,
        as R1 and R2 do with the requests added. A difference there is the device writing
        flash by itself, so the check could not see the requests alone: VOID;
  hold  ROUNDS times: POST /gen_inhibit_hold?on=1 and the page reads hold 1, then
        POST /gen_inhibit_hold?on=0 and the page reads hold 0 (the requests landed; else VOID);
        then IDLE_S s;
  R2    the same.
PASS (exit 0): the table's and every data partition's sha256 the same in R1 and R2.
FAIL (exit 1): any differ; the record names which (label only).
VOID (exit 2): not in mode 0 or no page before a read, a read failed, the page did not come
back on a new boot, the control differed, or a hold request did not land.

THE DEVICE-LEVEL CAN-FAIL, --can-fail (the gen-inhibit reviewer, 2026-12-16, with Q45's
conditions unchanged; a separate run): R1; then B29's config round trip (bus_settings_bench:
GET /load_config held in memory only, POST /store_config in mode OFF with only can_datarate,
can_mode and wifi_mode changed, the device reboots, the three read back); R2, which must differ
from R1 in a data partition, or the can-fail FAILs (exit 1; PASS exit 0 names the partitions);
then the original config stored back byte for byte and its three fields read back (a restore
that does not land is a FAIL); R3, whose match with R1 is recorded, not judged. Only the three
fields, the table, the hashes and the lengths are printed or recorded, and every printed line and
the record go through bus_settings_bench.guard against every other loaded value first.

    python3.13 -B hold_flash.py --out <folder> [--rounds 3] [--idle 10]
    python3.13 -B hold_flash.py --out <folder> --can-fail
Writes <folder>/hold_flash_<stamp>.json (hold_flash_canfail_<stamp>.json). Needs what wican_boot.py needs (GI_ESPTOOL_ARGV,
GI_WICAN_DEVICE) and, for the hotspot's rejoin after each boot, GI_OTA_SETTINGS
(wican_reboot.hotspot_select). Tested by test_hold_flash.py, on stand-ins for the reads and
the device.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ROUNDS = 3
IDLE_S = 10.0
BOOT_WAIT_S = 60.0
HOLD_WAIT_S = 3.0
HOLD_URI = "/gen_inhibit_hold?on=%d"


class Void(Exception):
    pass


def snap(r):
    """{"ptable": sha256, <label>: sha256, ...} of a wican_boot data record, or None."""
    d = (r or {}).get("data")
    if not d or not d.get("partitions"):
        return None
    out = {"ptable": d["ptable_sha256"]}
    out.update({p["label"]: p["sha256"] for p in d["partitions"]})
    return out


def differ(a, b):
    """The keys (labels) whose sha256 differs between two snaps, one missing counting as a difference."""
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


class Device(object):
    """The real WiCAN: wican_boot's data op, the page through wican_reboot, the POSTs through
    lowid_flood_skip_bench. test_hold_flash.py gives its own."""

    def __init__(self, environ=None):
        import lowid_flood_skip_bench as LF
        import wican_boot as WB
        import wican_reboot as WRB
        self.LF, self.WB, self.WRB = LF, WB, WRB
        self.environ = os.environ if environ is None else environ
        self.select, self.rejoin_how = WRB.hotspot_select(self.environ)
        self.errors, self.rejoins = [], []

    def read(self, tmp):
        return self.WB.run("data", None, environ=self.environ, out_bin=tmp)

    def page_state(self):
        return self.WRB.read_tries(3, 1.0, 8.0, self.errors)

    def await_boot(self, before, t_sent):
        after, _why = self.WRB.await_new_boot(before, t_sent, BOOT_WAIT_S, 1.0, 8.0, self.select,
                                              self.errors, self.rejoins)
        return after

    def post(self, path):
        try:
            return bool(self.LF.dev_post(path))
        except Exception:       # noqa: BLE001  a POST that raises was not answered
            return False

    def load_config(self):
        """GET /load_config: the text, held in memory only (--can-fail)."""
        return self.LF.dev_get("/load_config", timeout=10.0)

    def store_config(self, body):
        """POST /store_config with body (bytes): the HTTP status (--can-fail)."""
        import bus_settings_bench as BS
        return BS.post_body("/store_config", body)

    def hold(self):
        return (self.LF.page() or {}).get("hold")

    def sleep(self, s):
        time.sleep(s)


def reader(dev, tmp, rec):
    """read(label): one read in mode 0 (else Void), recorded in rec["reads"], then the page back
    on a new boot (else Void); returns its snap. Shared by run and run_can_fail."""
    def read(label):
        before = dev.page_state()
        if before is None or before[0].get("mode") != 0:
            raise Void("before %s: %s" % (label, "no page" if before is None else "mode %r, not 0"
                                          % (before[0].get("mode"),)))
        t = time.time()
        code, r = dev.read(tmp)
        s = snap(r)
        rec["reads"].append({"label": label, "exit": code, "detail": (r or {}).get("detail"),
                             "data": (r or {}).get("data")})
        if code != 0 or s is None:
            raise Void("the %s read failed: %s" % (label, (r or {}).get("detail")))
        if dev.await_boot(before, t) is None:
            raise Void("the page did not come back on a new boot after %s" % label)
        return s
    return read


def run(dev, tmp, rounds=ROUNDS, idle=IDLE_S):
    """(exit, record)."""
    rec = {"tool": "hold_flash.py", "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "rounds": rounds,
           "idle_s": idle, "reads": [], "posts": []}
    read = reader(dev, tmp, rec)
    try:
        s0 = read("R0")
        dev.sleep(idle)
        s1 = read("R1")
        rec["control_differs"] = differ(s0, s1)
        if rec["control_differs"]:
            raise Void("the control: %s changed over a boot and an idle with no request"
                       % rec["control_differs"])
        for k in range(rounds):
            for on in (1, 0):
                ok = dev.post(HOLD_URI % on)
                seen, t_end = None, time.time() + HOLD_WAIT_S
                while ok:
                    seen = dev.hold()
                    if seen == on or time.time() >= t_end:
                        break
                    dev.sleep(0.2)
                rec["posts"].append({"round": k, "on": on, "answered": ok, "page_hold": seen})
                if not ok or seen != on:
                    raise Void("POST %s %s; the page's hold read %r" % (HOLD_URI % on, "answered" if ok
                                                                        else "NOT answered", seen))
        dev.sleep(idle)
        s2 = read("R2")
    except Void as e:
        rec.update(verdict="VOID", detail=str(e))
        return 2, rec
    rec["differs"] = differ(s1, s2)
    if rec["differs"]:
        rec.update(verdict="FAIL", detail="flash changed across %d hold on/off rounds: %s"
                   % (rounds, rec["differs"]))
        return 1, rec
    rec.update(verdict="PASS", detail="the partition table and %d data partitions the same before and after "
               "%d hold on/off rounds (%s); the control the same over a boot and an idle"
               % (len(s2) - 1, rounds, ", ".join(sorted(k for k in s2 if k != "ptable"))))
    return 0, rec


def run_can_fail(dev, tmp):
    """The device-level can-fail (the gen-inhibit reviewer, 2026-12-16; Q45's conditions unchanged):
    R1; a /store_config with only can_datarate, can_mode and wifi_mode changed, in mode OFF
    (bus_settings_bench's round trip: the loaded config in memory only, every output guarded
    against its other values); R2, which must differ from R1 in a data partition, or this
    can-fail FAILs; the original config restored, byte for byte; R3, whose match with R1 is
    recorded, not judged. Returns (exit, record, the guard's values): 0 R2 differs (the read sees
    a real flash write), 1 it does not, or the restore failed, 2 VOID (a read, the page, or the
    changed store did not land)."""
    import bus_settings_bench as BS
    rec = {"tool": "hold_flash.py --can-fail", "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "reads": [],
           "changed_to": BS.CHANGED}
    sec, original_text = None, None
    read = reader(dev, tmp, rec)

    def store(label, body):
        before = dev.page_state()
        if before is None or before[0].get("mode") != 0:
            raise Void("before the %s store: not in mode 0 (OFF)" % label)
        t = time.time()
        status = dev.store_config(body)
        back = dev.await_boot(before, t)
        fields = BS.three(json.loads(dev.load_config())) if back is not None else None
        return status, back is not None, fields
    code = 2
    try:
        s1 = read("R1")
        original_text = dev.load_config()          # in memory only
        cfg0 = json.loads(original_text)
        sec = BS.secrets(cfg0)
        rec["original"] = BS.three(cfg0)
        rec["secret_values_compared"] = len(sec)
        status, back, fields = store("changed", json.dumps(BS.changed(cfg0)).encode("utf-8"))
        rec["store"] = {"status": status, "new_boot": back, "fields": fields}
        if status != 200 or not back or fields != BS.CHANGED:
            raise Void("the changed store did not land: status %s, new boot %s, read back %s" % (status, back, fields))
        s2 = read("R2")
        rec["r2_differs"] = differ(s1, s2)
        code = 0 if rec["r2_differs"] else 1
        rec.update(verdict="PASS" if code == 0 else "FAIL",
                   detail=("the changed store changed %s: the read sees a real flash write" % rec["r2_differs"])
                   if code == 0 else "the changed store changed no data partition the read sees")
    except Void as e:
        rec.update(verdict="VOID", detail=str(e))
        code = 2
    except BS.Refused as e:
        rec.update(verdict="VOID", detail="refused: %s" % e)
        code = 2
    except Exception as e:      # noqa: BLE001  the type only: its text could hold a loaded value
        rec.update(verdict="VOID", detail="error: %s" % type(e).__name__)
        code = 2
    finally:
        if original_text is not None:
            rs = {}
            try:
                status, back, fields = store("restore", original_text.encode("utf-8"))
                rs = {"status": status, "new_boot": back, "fields": fields}
            except Exception as e:      # noqa: BLE001  recorded: a restore that failed is a FAIL
                rs["error"] = type(e).__name__
            rec["restored"] = rs
            original_text = cfg0 = None             # noqa: F841  dropped before the record
            if rs.get("status") != 200 or rs.get("fields") != rec.get("original"):
                rec.update(verdict="FAIL", detail="%s; the RESTORE did not land: %s" % (rec.get("detail"), rs))
                code = 1
            else:
                try:
                    s3 = read("R3")
                    rec["r3_matches_r1"] = not differ(s1, s3)
                    rec["r3_differs"] = differ(s1, s3)
                except Void as e:
                    rec["r3"] = "not read: %s" % e
    return code, rec, sec or set()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="the folder for hold_flash_<stamp>.json")
    ap.add_argument("--rounds", type=int, default=ROUNDS)
    ap.add_argument("--idle", type=float, default=IDLE_S)
    ap.add_argument("--can-fail", action="store_true",
                    help="the device-level can-fail instead: a config store between two reads (run_can_fail)")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    kind = "hold_flash_canfail" if a.can_fail else "hold_flash"
    path = os.path.join(a.out, "%s_%s.json" % (kind, stamp))
    dev = Device()
    tmp = os.path.join(a.out, "%s_%s_read.tmp" % (kind, stamp))
    if a.can_fail:
        code, rec, sec = run_can_fail(dev, tmp)
    else:
        (code, rec), sec = run(dev, tmp, a.rounds, a.idle), set()
    rec.update(rejoin=dev.rejoin_how, rejoins=dev.rejoins, page_errors=dev.errors[:20])
    import bus_settings_bench as BS
    text = json.dumps(rec, indent=1, sort_keys=True)
    lines = ["%s: exit %s, %s" % (r["label"], r["exit"], r["detail"]) for r in rec["reads"]]
    lines += ["round %d on=%d: answered %s, page hold %r" % (p["round"], p["on"], p["answered"], p["page_hold"])
              for p in rec.get("posts", [])]
    for k in ("original", "store", "restored", "r2_differs", "r3_matches_r1"):
        if k in rec:
            lines.append("%s: %s" % (k, rec[k]))
    lines.append("%s: %s" % (rec["verdict"], rec["detail"]))
    try:
        BS.guard(text, sec)
        for ln in lines:
            BS.guard(ln, sec)
    except BS.Refused as e:
        print("REFUSED: %s" % e)
        return 2
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("\n".join(lines))
    print("wrote %s" % path)
    return code


if __name__ == "__main__":
    sys.exit(main())
