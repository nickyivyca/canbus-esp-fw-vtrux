#!/usr/bin/env python3
"""The auto-arm build's power cases on the bench supply (spec 12.4's auto-arm row as changed on
2026-11-30, user), each run as autoarm_boot_to_live.py cycles and judged here. Gen-inhibit
tester, 2026-11-30 (the auto-arm supply batch, accepted by the gen-inhibit reviewer the same
day). The device runs the auto-arm image (wican_autoarm, armed INHIBIT at every boot).

Cases (--case):
  A1  cold power-on to live: scottsvalley_armable_300s.log from 0 s, 40 s, the output on 20 s
      in; 5 cycles. Each cycle passes when the device was unpowered before the on (no page
      read answered), goes live, every replayed frame is found on the witness, and its first
      frames answer the VCM's newest command (golive_stale_check, condition 9). Recorded, not
      judged: OUT1 -> boot, OUT1 -> first device 0x051, boot -> first device 0x051, against
      the SW-boot figure 0.44-0.63 s (VERIFICATION.md, dace947, 2026-10-12).
  A1r the restart figure beside A1 (gen-inhibit reviewer, 2026-12-01, for the spec 13 line
      "Bench, waits on the switched 12 V supply"): A1's capture and timing, 5 cycles, with a
      /system_reboot whose reset lands 20 s in, in place of the power-on. The output stays on
      (suite supply "keep"). Each cycle passes when the page answered before the restart, a
      new boot is seen after the POST, the device goes live, every frame is found and
      condition 9 holds. Recorded: POST -> boot (the device's 2 s reboot timer inside it),
      boot -> first device 0x051, the reset reason.
  A2  power-on into the gate, the contactors open: keyon_evapdrive_lead2_40s.log (the corpus
      key-on with the longest key-on to contactor-close gap, 1.735 s; cut 2 s before its
      edge), 30 s, the output on 1 s in (1 s before the edge); 3 cycles. Each passes when
      unpowered before the on, live, and its first device 0x051 comes after condition 2
      first holds (the first 0x411 after the first 0x440 reading 11 or 12), and before the
      first engine request if there is one; every frame found; condition 9. Since
      2026-12-01 (gen-inhibit reviewer) condition 2 and the request are placed on the
      witness's wire times (contactors_open_wire_s, first_request_wire_s), not the
      capture's: this capture asks more of the 500 kbit/s bus than it carries from 3.3 s to
      4.1 s, so the replay runs late there.
  A3  power-on timed to a key-on: keyon_drivetrainoverheat_70s.log (the 7.7 s cluster),
      70 s, the output on at -3, -1, 0, +1, +3, +6, +7 and +9 s from the edge; 2 resolved
      runs each (provenance not UNRESOLVED, every frame found), at most 4 tries each. Each
      resolved run passes on autoarm_boot_to_live's restart_verdict (never live inside a
      gate-closed window, now with condition 2; the first request held when live before
      it; a run that never goes live has no gate-open span over 1.0 s after its boot),
      which takes in condition 9, and when unpowered before the on. Recorded: key-on -> live
      and the OUT1 offset reached, per offset. Since 2026-12-02 (gen-inhibit reviewer, batch
      item 3) restart_verdict places the gate windows, the first request and the replay's
      end on the witness's wire times (autoarm_boot_to_live.wire_restart).
  B   condition 5 with a power cut: truck_passive2.log 0-70 s (the generator requested from
      5.7 s), the output off at 27 s for 2 s; 2 runs. Each passes on --expect-no-live's
      verdict (armed, mode 3, after the boot; never inhibit_live; 0 device 0x051 after the
      boot by provenance) with every frame found and a new boot seen.
Every cycle also needs the supply's own steps to have gone through (no error).

A supply refusal in a cycle (its exit 3) stops the case: it is reported to the runner by the
cycle, so the check is NOT-RUN. Writes <out>/<case>_summary.json and prints one row per
cycle and a verdict line. Exit 0 every row passes, 1 a row fails, 3 refused, 2 bad arguments.

    python3.13 -B autoarm_supply_cases.py --case A1|A1r|A2|A3|B --power "<the power line>"
        [--out-dir D] [--gap-s 5]
GI_RUNS_DIR (the chain runner's check folder) is the default --out-dir. Tested by
test_autoarm_supply_cases.py, with a stand-in for autoarm_boot_to_live.py.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.environ.get("GI_AUTOARM_TOOL") or os.path.join(HERE, "autoarm_boot_to_live.py")

CASES = {
    "A1": {"capture": "runs/scottsvalley_armable_300s.log", "seconds": 40, "runs": [["--power-on-at", "20"]] * 5},
    "A1r": {"capture": "runs/scottsvalley_armable_300s.log", "seconds": 40, "runs": [["--reboot-at", "20"]] * 5},
    "A2": {"capture": "runs/keyon_evapdrive_lead2_40s.log", "seconds": 30, "runs": [["--power-on-at", "1"]] * 3},
    "A3": {"capture": "runs/keyon_drivetrainoverheat_70s.log", "seconds": 70,
           "offsets": [-3, -1, 0, 1, 3, 6, 7, 9], "resolved": 2, "tries": 4},
    "B": {"capture": "runs/truck_passive2.log", "seconds": 70,
          "runs": [["--power-cut-at", "27", "--off-s", "2", "--expect-no-live"]] * 2},
}
WROTE = re.compile(r"wrote (\S+\.json)\s*$", re.M)


def found_all(rec):
    p = rec.get("provenance") or {}
    return (p.get("verdict") != "UNRESOLVED" and isinstance(p.get("replayed_frames"), int)
            and p.get("replayed_frames", 0) > 0 and p.get("replayed_found") == p.get("replayed_frames"))


def supply_ok(rec, power_on):
    """[] or the reasons the supply's steps do not stand."""
    s = rec.get("supply") or {}
    bad = []
    if not s:
        bad.append("no supply record")
    if s.get("error"):
        bad.append("supply: %s" % s["error"])
    if power_on and s.get("reads_before_on") != 0:
        bad.append("not unpowered before the on: %s page read(s) answered" % s.get("reads_before_on"))
    if s.get("out1_epoch") is None:
        bad.append("no OUT1 in the holder's journal")
    if not power_on and s.get("out0_epoch") is None:
        bad.append("no OUT0 in the holder's journal")
    return bad


def judge(case, rec):
    """(ok, detail) for one cycle's record."""
    restart = case == "A1r"
    power_on = case not in ("B", "A1r")
    bad = [] if restart else supply_ok(rec, power_on)
    if not found_all(rec):
        p = rec.get("provenance") or {}
        bad.append("replayed frames found %s of %s (%s)" % (p.get("replayed_found"), p.get("replayed_frames"),
                                                           p.get("verdict")))
    if rec.get("boot_epoch") is None:
        bad.append("no boot seen")
    live = rec.get("live_from_first_frame_s")
    gl = rec.get("golive_verdict") or ""
    if case in ("A1", "A1r"):
        if live is None:
            bad.append("never live")
        if gl != "as specified":
            bad.append("condition 9: %s" % gl)
        rec_txt = "OUT1->boot %s s, OUT1->live %s s, boot->live %s s" % (
            rec.get("out1_to_boot_s"), rec.get("out1_to_live_s"), rec.get("boot_to_live_s"))
        if restart:
            post = (rec.get("ota") or {}).get("start")
            if rec.get("mode_before") is None:
                bad.append("the page did not answer before the restart")
            if post is None:
                bad.append("no /system_reboot sent")
            elif rec.get("boot_epoch") is not None and rec["boot_epoch"] <= post:
                bad.append("the boot (%s) is not after the /system_reboot (%s)" % (rec["boot_epoch"], post))
            rec_txt = "POST->boot %s s, boot->live %s s, reset reason %s" % (
                rec.get("post_to_boot_s"), rec.get("boot_to_live_s"), (rec.get("first_read") or [None] * 6)[5])
    elif case == "A2":
        # on the wire (gen-inhibit reviewer, 2026-12-01): condition 2 holds when the device can see
        # the frame on the bus; live_from_first_frame_s is on the wire too
        c2, req = rec.get("contactors_open_wire_s"), rec.get("first_request_wire_s")
        if live is None:
            bad.append("never live")
        elif c2 is None:
            bad.append("condition 2 not placed on the wire (on the capture's timing: %s s)"
                       % rec.get("contactors_open_s"))
        elif live <= c2:
            bad.append("live at %s s, not after condition 2 first held on the wire (%s s)" % (live, c2))
        elif rec.get("first_request_s") is not None and req is None:
            bad.append("the first engine request not placed on the wire")
        elif req is not None and live >= req:
            bad.append("live at %s s, not before the first engine request on the wire (%s s)" % (live, req))
        if gl != "as specified":
            bad.append("condition 9: %s" % gl)
        lag = rec.get("replay_lag") or {}
        rec_txt = ("on the wire: condition 2 at %s s, live at %s s (%s s after); on the capture's timing: "
                   "condition 2 at %s s; OUT1 at %s s, OUT1->live %s s; replay lag max %s s at %s s" % (
                       c2, live, rec.get("live_after_contactors_wire_s"), rec.get("contactors_open_s"),
                       (rec.get("supply") or {}).get("out1_from_first_frame_s"), rec.get("out1_to_live_s"),
                       lag.get("max_s"), lag.get("max_at_s")))
    elif case == "A3":
        rv = rec.get("restart_verdict") or ""
        if not rv.startswith("as specified"):
            bad.append("restart verdict: %s" % (rv or "none"))
        rec_txt = "OUT1 at %s s from the edge, key-on->live %s s, %s" % (
            (rec.get("supply") or {}).get("out1_from_first_frame_s"), live, rv)
    else:
        v = rec.get("verdict") or ""
        if not v.startswith("as specified"):
            bad.append("condition 5: %s" % (v or "no verdict"))
        rec_txt = "OUT0 at %s s, OUT1 at %s s, device 0x051 after the boot %s, %s" % (
            (rec.get("supply") or {}).get("out0_from_first_frame_s"),
            (rec.get("supply") or {}).get("out1_from_first_frame_s"), rec.get("device_0x051_after_boot"), v)
    return not bad, ("; ".join(bad) + " | " if bad else "") + rec_txt


def cycle(a, args):
    """One autoarm_boot_to_live.py run: (exit code, record or None, record path)."""
    c = CASES[a.case]
    argv = [sys.executable, "-B", TOOL, "--capture", c["capture"], "--seconds", str(c["seconds"]),
            "--power", a.power, "--out-dir", a.out_dir] + list(args)
    p = subprocess.run(argv, capture_output=True, text=True, timeout=a.cycle_timeout)
    m = WROTE.findall(p.stdout)
    path = m[-1] if m else None
    rec = None
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    tail = (p.stdout + p.stderr).strip().splitlines()[-3:]
    return p.returncode, rec, path, tail


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", required=True, choices=sorted(CASES))
    ap.add_argument("--power", required=True)
    ap.add_argument("--out-dir", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--gap-s", type=float, default=5.0)
    ap.add_argument("--cycle-timeout", type=float, default=300.0)
    a = ap.parse_args(argv)
    if not a.out_dir:
        print("REFUSED: no --out-dir and no GI_RUNS_DIR")
        return 2
    os.makedirs(a.out_dir, exist_ok=True)
    c = CASES[a.case]
    rows, refused = [], None
    if "offsets" in c:
        plan = [(str(o), ["--power-on-at", str(o)]) for o in c["offsets"]]
    else:
        plan = [(str(k + 1), args) for k, args in enumerate(c["runs"])]
    for n, (label, args) in enumerate(plan):
        tries = c.get("tries", 1)
        need = c.get("resolved", 1)
        got = 0
        for t in range(tries):
            if rows or t:
                time.sleep(a.gap_s)
            rc, rec, path, tail = cycle(a, args)
            name = "%s %s%s" % (a.case, ("offset %s s" % label) if "offsets" in c else ("cycle %s" % label),
                                (" try %d" % (t + 1)) if "offsets" in c else "")
            if rc == 3:
                refused = "%s: the supply refused (%s)" % (name, " / ".join(tail))
                break
            if rec is None:
                rows.append({"name": name, "ok": False, "detail": "no record (exit %s): %s" % (rc, " / ".join(tail))})
                if "offsets" not in c:
                    break
                continue
            if "offsets" in c and not found_all(rec):
                rows.append({"name": name, "ok": None, "record": os.path.basename(path),
                             "detail": "unresolved (not counted): provenance %s, found %s of %s" % (
                                 (rec.get("provenance") or {}).get("verdict"),
                                 (rec.get("provenance") or {}).get("replayed_found"),
                                 (rec.get("provenance") or {}).get("replayed_frames"))})
                continue
            ok, detail = judge(a.case, rec)
            rows.append({"name": name, "ok": ok, "record": os.path.basename(path), "detail": detail})
            got += 1
            if got >= need:
                break
        if refused:
            break
        if "offsets" in c and got < need:
            rows.append({"name": "%s offset %s s" % (a.case, label), "ok": False,
                         "detail": "%d resolved run(s) in %d tries, %d needed" % (got, tries, need)})
    for r in rows:
        print("%-5s %-26s %s" % ("REC" if r["ok"] is None else "PASS" if r["ok"] else "FAIL", r["name"], r["detail"]))
    verdict = ("REFUSED: " + refused) if refused else \
        ("PASS" if rows and all(r["ok"] is not False for r in rows) else "FAIL")
    print("%s %s" % (a.case, verdict))
    with open(os.path.join(a.out_dir, "%s_summary.json" % a.case), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"case": a.case, "plan": c, "rows": rows, "verdict": verdict}, f, indent=1)
    return 3 if refused else (0 if verdict == "PASS" else 1)


if __name__ == "__main__":
    sys.exit(main())
