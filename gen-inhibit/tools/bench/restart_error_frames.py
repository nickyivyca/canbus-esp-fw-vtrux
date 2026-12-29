"""The error frames at every WiCAN restart: only when its controller is active, or always?

Gen-inhibit tester, 2026-10-12. Reviewer's request after the user's ruling that the
burst be characterised before the truck. Seen first on dace947: every auto-arm restart
put 131-138 error frames on the segment, the first ~0.24 s before the computed boot
instant. Without changing the image (dace947 _man), compare /system_reboot restarts:
  off   the device in mode 0, CAN driver not installed (drv null);
  live  the device live in INHIBIT (mode 3 POSTed --arm-at s into the replay).
Both under the same full-bus replay, so the only difference is the controller's state.

Per cycle: the PCAN replays --seconds of --capture (auto_reset on, every send and every
failed send recorded); the Kvaser witnesses (error frames by hardware timestamp); the
page is polled at 5 Hz; /system_reboot is POSTed --post-at s into the replay. The
manual image boots OFF, so after the restart the device is silent in both conditions.

Recorded and summarised per cycle (nothing judged; the question is the reviewer's):
  - the error frames: count, first and last relative to the reboot POST and to the
    computed boot instant (median of read time - uptime over the reads after the
    restart), and their shape: clumps split at gaps over CLUMP_GAP_S, with the largest
    gap inside the burst;
  - replayed frames lost: a MULTISET comparison of what the PCAN sent against what the
    witness saw, per (id, payload), excluding 0x051 (the device answers on 0x051 when
    live, and its frames equal the VCM's) -- an in-order walk misaligns once a frame is
    lost (2026-10-12, autoarm_20261012T180826). 0x051 is reported as a lower bound.
    Also the count lost inside the restart window, by the sent frames' times;
  - the PCAN's send failures and its status at the end;
  - the page before the POST and the first and last reads after the restart.
The two clocks (host epoch; the Kvaser's timestamps) are tied by the replay: the
minimum of (wire time - send time) over replayed frames (as autoarm_boot_to_live).

    GI_WICAN_SSID=... py -3.14 restart_error_frames.py --condition off|live --cycles 3 --power "..."
Writes runs/restart_error_frames_<condition>_<stamp>.json (one per cycle) and the
witness log beside it.

2026-10-13, the restart-hook trial (reviewer's plan): --hook on|off sets the trial switch
in mode 0 before each cycle (--hook-set, --hook-values, --hook-field name the endpoint and
the page field, from the build message) and refuses the cycle unless the page reads it
back as requested. The field is polled with the rest, and the cycle records the last
readback before the restart POST plus every distinct reading after it (the switch may
not survive a restart). --restart crash POSTs --crash-path instead of /system_reboot.
Each cycle also records the build and the reset reasons read after the restart. Files
are then named restart_error_frames_<condition>[_hookon|_hookoff][_crash]_<stamp>.

2026-12-29, the crash's core (restart_guard SPEC G5; user, Q178): --core 0|1 adds &core= to the
crash path. On a board with two cores a crash on each is a case of its own, since the restart stop
first stalls the other core. The device answers before it crashes, and the answer names the crash
and the core. Each crash cycle records the answer (crash_answer) and prints one line,
"CRASH ANSWER: asked <kind> core <n>, HTTP <s>, answered <kind> core <n>: as asked"; with --core, an
answer that is not as asked ends the run with exit 1. The name then has _core<n> after _crash.
--want-refused N sends one crash for core N and wants HTTP 400 and no restart, for a core that the
image does not have. It opens no adapter and prints "REFUSED CORE: ...". Exit 0 as specified, 1
not, 2 when the page was not read or no answer came.
"""
import argparse
import gzip
import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import proc_witness as PW  # noqa: E402  the witness out of the replay's process (2026-11-19)
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
CLUMP_GAP_S = 0.001          # error frames closer than this are one clump
CMD_ID = 0x051
WINDOW_BEFORE_S = 1.0        # the restart window: POST - 1 s ...
WINDOW_AFTER_BOOT_S = 3.0    # ... to boot + 3 s


def witness_take(kv, m, got, errs, not_bus, bus_error):
    """One message from the witness kv: a bus error's stamp to errs; any other error frame's
    (kvaser_usb controller state or RESTARTED, gen-inhibit reviewer 2026-11-18) to not_bus,
    out of the count; a data frame to got. bus_error is kvaser_bus.bus_error."""
    if m.is_error_frame:
        (errs if bus_error(kv, m) else not_bus).append(m.timestamp)
    else:
        got.append((m.timestamp, m.arbitration_id, bytes(m.data)))


def kvaser_witness(kv, got, errs, not_bus, stop, bus_error):
    """The Kvaser witness: every message kv delivers, through witness_take into got, errs and
    not_bus, until stop (a proc_witness.event()) is set. Its loop runs in a forked child
    (proc_witness.ProcThread, gen-inhibit reviewer 2026-11-19): the replay in this process paces
    every frame with a busy-wait (`while perf() < due: pass`, at the e4 window's ~2350 frames/s),
    which starved a thread witness of its reads (run cb08). The three lists are shipped back
    into the same objects; read them after join().
    The loop is canbench's (proc_witness.read_guarded, 2026-12-03), with on_missed="mark": the
    RESTARTED frame this tool measures is a missed-frames frame to canbench, and stays a row, as
    every other frame does (gen-inhibit reviewer, 2026-12-03); no drain, as before."""
    def wit():
        PW.read_guarded(kv, stop, lambda m: witness_take(kv, m, got, errs, not_bus, bus_error),
                        read_s=0.1, drain=False, name="kvaser witness")
    PW.reader_guard()           # loaded here, before the fork, not in the child
    return PW.ProcThread(target=wit, lists={"got": got, "errs": errs, "not_bus": not_bus}, name="kvaser witness")


def clumps(times, gap=CLUMP_GAP_S):
    """Sorted error times -> [(start, end, n)], a new clump wherever the gap exceeds gap."""
    out = []
    for t in sorted(times):
        if out and t - out[-1][1] <= gap:
            s, _e, n = out[-1]
            out[-1] = (s, t, n + 1)
        else:
            out.append((t, t, 1))
    return out


def burst_summary(times, post_wire, boot_wire, gap=CLUMP_GAP_S):
    """Error frames inside the restart window, relative to the POST and to the boot."""
    lo = post_wire - WINDOW_BEFORE_S
    hi = (boot_wire if boot_wire is not None else post_wire) + WINDOW_AFTER_BOOT_S
    e = sorted(t for t in times if lo <= t <= hi)
    out = {"in_window": len(e), "outside_window": len(times) - len(e)}
    if not e:
        return out
    cl = clumps(e, gap)
    gaps = [b - a for a, b in zip(e, e[1:])]
    out.update({
        "first_rel_post_s": round(e[0] - post_wire, 4), "last_rel_post_s": round(e[-1] - post_wire, 4),
        "first_rel_boot_s": None if boot_wire is None else round(e[0] - boot_wire, 4),
        "last_rel_boot_s": None if boot_wire is None else round(e[-1] - boot_wire, 4),
        "span_ms": round((e[-1] - e[0]) * 1000, 2),
        "clumps": len(cl),
        "clump_sizes": [n for _s, _e, n in cl],
        "clump_starts_rel_boot_s": (None if boot_wire is None
                                    else [round(s - boot_wire, 4) for s, _e, _n in cl]),
        "largest_gap_ms": round(max(gaps) * 1000, 3) if gaps else 0.0,
        "median_gap_us": round(statistics.median(gaps) * 1e6, 1) if gaps else None})
    return out


def multiset_loss(sent, seen, exclude=(CMD_ID,)):
    """sent, seen: [(t, id, data bytes)]. Per (id, payload), how many sent frames the
    witness never saw. Ids in exclude are left out (reported separately)."""
    s = Counter((i, bytes(d)) for _t, i, d in sent if i not in exclude)
    w = Counter((i, bytes(d)) for _t, i, d in seen if i not in exclude)
    lost = {k: n - w.get(k, 0) for k, n in s.items() if n > w.get(k, 0)}
    return {"sent": sum(s.values()), "lost": sum(lost.values()),
            "lost_keys": ["%03X#%s x%d" % (i, d.hex(), n) for (i, d), n in sorted(lost.items())][:20]}


def cmd_loss_lower_bound(sent, seen):
    """0x051 only: per payload, sent minus seen where positive. A lower bound -- a device
    answer equal to a lost VCM frame hides it."""
    s = Counter(bytes(d) for _t, i, d in sent if i == CMD_ID)
    w = Counter(bytes(d) for _t, i, d in seen if i == CMD_ID)
    return {"sent": sum(s.values()), "seen": sum(w.values()),
            "lost_lower_bound": sum(n - w.get(k, 0) for k, n in s.items() if n > w.get(k, 0))}


def hook_state(v):
    """A page reading of the trial hook switch -> True / False, or None when it is absent
    or unreadable. Accepts a bool, 0/1, or on/off/true/false text."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("1", "on", "true", "0", "off", "false"):
        return v.strip().lower() in ("1", "on", "true")
    return None


def hook_judged(reads, reboot_epoch, want):
    """reads: [(t, ..., hook reading last)]. The cycle is judged by the LAST readback taken
    before the restart POST (the switch may not survive a restart). Returns the readback,
    whether it equals want, and every distinct reading after the POST."""
    before = [r for r in reads if reboot_epoch is not None and r[0] < reboot_epoch]
    after = [r for r in reads if reboot_epoch is not None and r[0] >= reboot_epoch]
    last = hook_state(before[-1][-1]) if before else None
    seen_after = []
    for r in after:
        s = hook_state(r[-1])
        if s not in seen_after:
            seen_after.append(s)
    return {"readback_before_restart": last, "as_requested": last is not None and last == want,
            "readings_after_restart": seen_after}


def trigger_post(name, repo=None):
    """The POST path of a test-only switch's trigger, from the firmware repo's table
    (vtrux_checks.json, "inert_triggers"). One table, so the test runs and the 12.4
    inert check send the same request."""
    repo = repo or os.environ.get("GI_FW_REPO") or gi_paths.firmware_root()   # the folder holding vtrux_checks.json
    with open(os.path.join(repo, "vtrux_checks.json"), encoding="utf-8") as fh:
        probes = json.load(fh)["inert_triggers"][name]["probes"]
    posts = [p for m, p in probes if m == "POST"]
    if len(posts) != 1:
        raise SystemExit("trigger %s has %d POST probes, expected 1" % (name, len(posts)))
    return posts[0]


def record_get(lf, path):
    """The JSON a GET path returns, or why it could not be read. Recorded as read."""
    if not path:
        return None
    try:
        d, _ = json.JSONDecoder().raw_decode(lf.dev_get(path).lstrip())
        return d
    except Exception as e:
        return "unread: %s" % repr(e)[:80]


def post_answer(host, path, timeout=5.0):
    """One POST with an empty body: {"status", "answer"}, the answer a JSON object, or the body's first
    200 characters. A 4xx is a status. No answer: status None, and "error"."""
    req = urllib.request.Request("http://%s%s" % (host, path), data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, body = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, body = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:      # noqa: BLE001  the device may restart before it answers
        return {"status": None, "answer": None, "error": repr(e)[:80]}
    try:
        got = json.loads(body)
    except ValueError:
        got = None
    return {"status": st, "answer": got if isinstance(got, dict) else body[:200]}


def crash_kind(path):
    """The crash the path asks for (illegal or abort), or None."""
    return (urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).get("crash") or [None])[0]


def crash_judged(path, core, ans):
    """(as asked, the CRASH ANSWER line) for the answer to one crash POST. core None: none was asked
    for, so an answer that names any core, or none (an image from before 2026-12-29), is as asked."""
    a = ans.get("answer") if isinstance(ans.get("answer"), dict) else {}
    kind, got = crash_kind(path), a.get("core")
    is_core = isinstance(got, int) and not isinstance(got, bool)
    ok = (ans.get("status") == 200 and kind is not None and a.get("crash") == kind
          and ((is_core and got == core) if core is not None else (is_core or "core" not in a)))
    return ok, "CRASH ANSWER: asked %s core %s, HTTP %s, answered %s core %s: %s" % (
        kind, "any" if core is None else core, ans.get("status"), a.get("crash", "nothing"), a.get("core", "not named"),
        "as asked" if ok else "NOT as asked")


REFUSED_WAIT_S = 3.0        # after the refused POST; a crash comes 0.3 s after its answer (G5)


def refused_core(LF, path, core, post=post_answer, sleep=time.sleep):
    """(exit code, line): a crash asked for on a core the image does not have is refused with 400 (G5),
    and the device does not restart: the same image, and an uptime that went on over the wait."""
    before = LF.page()
    if before is None:
        return 2, "REFUSED CORE: the page was not read before the POST: nothing sent"
    ans = post(LF.HOST, "%s&core=%d" % (path, core))
    sleep(REFUSED_WAIT_S)
    after = LF.page()
    if after is None and ans.get("status") is not None:
        sleep(REFUSED_WAIT_S)
        after = LF.page()
    ub, ua = before.get("uptime_ms"), (after or {}).get("uptime_ms")
    line = "REFUSED CORE: asked %s core %d, HTTP %s, uptime %s -> %s ms: " % (
        crash_kind(path), core, ans.get("status"), ub, ua)
    if ans.get("status") is None or not isinstance(ub, int) or not isinstance(ua, int):
        return 2, line + "not judged (%s)" % (ans.get("error") or "the page was not read")
    on = ua - ub >= 0.9 * REFUSED_WAIT_S * 1000 and before.get("elf_sha256") == after.get("elf_sha256")
    ok = ans["status"] == 400 and on
    return 0 if ok else 1, line + ("as specified" if ok else "NOT as specified (want 400 and no restart)")


def window_loss(sent_epoch,seen, offset, lo_wire, hi_wire, exclude=(CMD_ID,)):
    """Multiset loss restricted to sent frames whose send time (on the wire clock) falls in
    [lo_wire, hi_wire], against the witness frames in that window widened by 0.1 s."""
    s = [(t + offset, i, d) for t, i, d in sent_epoch if lo_wire <= t + offset <= hi_wire]
    w = [(t, i, d) for t, i, d in seen if lo_wire - 0.1 <= t <= hi_wire + 0.1]
    return multiset_loss(s, w, exclude)


def poll_once(LF, reads, ev, rejoin, hook_field):
    """One read of the poll thread: the page's fields appended to reads, or, when the page cannot be
    read after the restart POST (ev's reboot_epoch), the hotspot's rejoin (wican_reboot.Rejoin;
    gen-inhibit reviewer, 2026-11-19: run cb08's B12 read no page after any restart)."""
    p = LF.page()
    t = time.time()
    if p is not None:
        drv = p.get("drv") or {}
        reads.append((t, p.get("uptime_ms"), p.get("mode"), p.get("inhibit_live"),
                      p.get("reset_reason"), drv.get("state"), drv.get("bus_error"),
                      drv.get("tec"), p.get(hook_field) if hook_field else None))
    elif ev.get("reboot_epoch"):
        rejoin.unreadable(ev["reboot_epoch"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition", required=True, choices=("off", "live"))
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--capture", default="runs/scottsvalley_armable_300s.log")
    ap.add_argument("--seconds", type=float, default=40.0)
    ap.add_argument("--arm-at", type=float, default=5.0)
    ap.add_argument("--post-at", type=float, default=20.0)
    ap.add_argument("--power", required=True)
    # the 2026-10-13 restart-hook trial: endpoints come from the build message
    ap.add_argument("--hook", choices=("on", "off"), default=None,
                    help="set the trial hook switch before each cycle (needs --hook-set, --hook-field)")
    ap.add_argument("--hook-set", default=None, help="POST path with {v} for the value, e.g. /x?on={v}")
    ap.add_argument("--hook-values", default="1,0", help="the on,off values put in {v}")
    ap.add_argument("--hook-field", default=None, help="the /gen_inhibit page field reporting the switch")
    ap.add_argument("--restart", choices=("reboot", "crash"), default="reboot")
    ap.add_argument("--crash-path", default=None, help="POST path of the test-only crash trigger")
    ap.add_argument("--core", type=int, choices=(0, 1), default=None,
                    help="the core the crash runs on (&core= on the crash path); the answer must name it")
    ap.add_argument("--want-refused", type=int, default=None, metavar="CORE",
                    help="only send one crash for this core, which the image does not have, and want 400 and no restart")
    ap.add_argument("--trigger", default=None,
                    help="take the crash path from the firmware repo's trigger table (vtrux_checks.json inert_triggers), "
                         "e.g. RESTART_GUARD_TEST; the folder holding it is $GI_FW_REPO or this repo's gen-inhibit/firmware/")
    ap.add_argument("--page-keys", default="", help="extra /gen_inhibit fields recorded before and after")
    ap.add_argument("--record-get", default=None, help="a GET path whose JSON is recorded after the restart")
    a = ap.parse_args()
    if a.hook and not (a.hook_set and a.hook_field):
        ap.error("--hook needs --hook-set and --hook-field")
    if a.trigger:
        if a.crash_path:
            ap.error("--trigger and --crash-path are alternatives")
        a.crash_path = trigger_post(a.trigger)
    if a.restart == "crash" and not a.crash_path:
        ap.error("--restart crash needs --crash-path")
    if (a.core is not None or a.want_refused is not None) and a.restart != "crash":
        ap.error("--core and --want-refused need --restart crash")
    if a.want_refused is not None:
        import lowid_flood_skip_bench as LF
        rc, line = refused_core(LF, a.crash_path, a.want_refused)
        print(line)
        return rc
    want = None if a.hook is None else (a.hook == "on")
    extra_keys = tuple(k for k in a.page_keys.split(",") if k)
    restart_path = "/system_reboot" if a.restart == "reboot" else a.crash_path
    if a.core is not None:
        restart_path += "&core=%d" % a.core
    import can
    import lowid_flood_skip_bench as LF
    import e4_device_calibration as E
    import autoarm_boot_to_live as AB
    E.CAPTURE = gi_paths.verify(a.capture if os.path.isabs(a.capture) else gi_paths.data_dir(a.capture))
    E.WINDOW_START = 0.0
    frames = E.load_window(a.seconds)
    msgs = [can.Message(arbitration_id=i, data=d, is_extended_id=x) for _t, i, d, x in frames]
    offs = [t for t, _i, _d, _x in frames]
    rc = 0
    # The hotspot's rejoin after each restart, wican_reboot's (the board step's; gen-inhibit reviewer,
    # 2026-11-19): run cb08's B12 cycles read no page after any restart, as nothing asked the phone back.
    import wican_reboot as WR  # noqa: E402  beside this file
    try:
        select, rejoin_how = WR.hotspot_select()
    except Exception as e:      # gi_wifi.Refused for a set but unusable block, or a core that will not load
        print("FAIL: the hotspot's rejoin: GI_OTA_SETTINGS: %s: nothing sent" % e)
        return 1
    for cyc in range(a.cycles):
        rejoins = []
        rejoin = WR.Rejoin(select, rejoins)
        p0 = LF.page() or {}
        if p0.get("mode") != 0:
            print("FAIL: the device must start each cycle in mode 0 (read %r)" % p0.get("mode"))
            return 1
        if want is not None:
            v = a.hook_values.split(",")[0 if want else 1]
            try:
                LF.dev_post(a.hook_set.replace("{v}", v))
            except Exception as e:
                print("FAIL: setting the hook: %s" % repr(e)[:80])
                return 1
            time.sleep(0.5)
            got_hook = hook_state((LF.page() or {}).get(a.hook_field))
            if got_hook != want:
                print("FAIL: the hook reads %r on the page, %r was requested" % (got_hook, want))
                return 1
        stamp = time.strftime("%Y%m%dT%H%M%S")
        tag = a.condition + ("" if want is None else "_hook" + a.hook) + ("" if a.restart == "reboot" else "_crash") + (
            "" if a.core is None else "_core%d" % a.core)
        rec = {"when": stamp, "condition": a.condition, "hook_requested": a.hook, "core_asked": a.core,
               "hook_field": a.hook_field, "restart": a.restart, "restart_path": restart_path, "trigger": a.trigger, "cycle": cyc, "power": a.power,
               "capture": os.path.basename(E.CAPTURE), "seconds": a.seconds, "arm_at": a.arm_at,
               "post_at": a.post_at, "build_before": LF.build_id(),
               "page_before": {k: p0.get(k) for k in ("mode", "drv", "uptime_ms", "reset_reason") + extra_keys}}
        from kvaser_bus import pcan_bus  # noqa: E402  the PCAN by its canctl role (2026-11-18)
        tx = pcan_bus(bitrate=500000, auto_reset=True)
        from kvaser_bus import kvaser_bus, bus_error  # noqa: E402  the pinned can-tools' Linux fixes (2026-11-11)
        kv = kvaser_bus(channel=0, bitrate=500000)
        got, errs, fails, sent_epoch, reads = [], [], [], [], []
        not_bus = []        # error frames that are not bus errors (kvaser_usb CRTL/RESTARTED): kept out of errs
        stop = PW.event()
        ev = {}

        def poll():
            while not stop.is_set():
                poll_once(LF, reads, ev, rejoin, a.hook_field)
                stop.wait(0.2)

        def at(due, what):
            while perf() < due:
                time.sleep(0.0005)
            ev[what + "_epoch"] = time.time()
            try:
                if what == "arm":
                    LF.dev_post("/gen_inhibit_set?mode=3")
                elif a.restart == "crash":      # it answers, and crashes 0.3 s later
                    ev["crash_answer"] = post_answer(LF.HOST, restart_path)
                    if ev["crash_answer"]["status"] != 200:
                        raise OSError("HTTP %s" % (ev["crash_answer"]["status"] or ev["crash_answer"].get("error")))
                else:
                    LF.dev_post(restart_path, timeout=5.0)
                ev[what + "_http"] = "ok"
            except Exception as e:                # the device may reset before answering
                ev[what + "_http"] = repr(e)[:80]
        perf = time.perf_counter
        wt = kvaser_witness(kv, got, errs, not_bus, stop, bus_error)
        pt = threading.Thread(target=poll, daemon=True)
        wt.start()
        pt.start()
        time.sleep(0.5)
        base = perf() + 0.5
        epoch_base = time.time() + (base - perf())
        th = [threading.Thread(target=at, args=(base + a.post_at, "reboot"), daemon=True)]
        if a.condition == "live":
            th.append(threading.Thread(target=at, args=(base + a.arm_at, "arm"), daemon=True))
        for x in th:
            x.start()
        try:
            for k in range(len(msgs)):
                due = base + offs[k]
                while perf() < due:
                    pass
                try:
                    tx.send(msgs[k], timeout=0.5)
                    sent_epoch.append((epoch_base + (perf() - base), frames[k][1], frames[k][2]))
                except can.CanError:
                    fails.append(offs[k])
            for x in th:
                x.join(30)
            time.sleep(1.0)
        finally:
            stop.set()
            wt.join(3)
            pt.join(3)
            rec["witness_proc"] = wt.proc_info
            # a witness child that failed or stopped before the cycle's end read a short witness:
            # its error-frame count is not "no error frames" (the suite's B12 judge reads the line)
            proc_void, rec["witness_void_line"] = PW.void_line(wt)
            if proc_void:
                rec["witness_proc_void"] = proc_void
            try:
                rec["pcan_status_end"] = tx.status_string()
            except Exception as e:
                rec["pcan_status_end"] = "unread: %s" % type(e).__name__
            tx.shutdown()
            kv.shutdown()
        got.sort(key=lambda f: f[0])
        # the clock tie: replayed non-0x051 frames matched to their first wire copy by
        # (id, payload) occurrence order; the min of (wire - send) is the offset
        occ, pairs = {}, []
        for t, i, d in got:
            occ.setdefault((i, d), []).append(t)
        used = Counter()
        for t, i, d in sent_epoch:
            if i == CMD_ID:
                continue
            k = (i, bytes(d))
            lst = occ.get(k, [])
            j = used[k]
            if j < len(lst):
                pairs.append((t, lst[j]))
                used[k] += 1
        off = min((w - h for h, w in pairs), default=None)
        post_wire = (ev["reboot_epoch"] + off) if (off is not None and "reboot_epoch" in ev) else None
        post_reads = AB.after_last_reboot([(t, u) + tuple(r) for t, u, *r in reads])
        boot = AB.boot_instant([(x[0], x[1]) for x in post_reads])
        boot_wire = (boot + off) if (boot is not None and off is not None) else None
        before = [r for r in reads if "reboot_epoch" in ev and r[0] < ev["reboot_epoch"]]
        rec.update({
            "rejoin": rejoin_how, "rejoins": rejoins,
            "events": ev, "clock_offset_s": off, "clock_pairs": len(pairs),
            "boot_epoch": boot, "boot_rel_post_s": (round(boot - ev["reboot_epoch"], 4)
                                                    if boot is not None and "reboot_epoch" in ev else None),
            "last_read_before_post": before[-1] if before else None,
            "first_read_after_boot": post_reads[0] if post_reads else None,
            "last_read_after_boot": post_reads[-1] if post_reads else None,
            "reads_after_boot": len(post_reads),
            "witness_error_frames_total": len(errs),
            "witness_not_bus_error_frames": len(not_bus),
            "burst": (burst_summary(errs, post_wire, boot_wire) if post_wire is not None
                      else "no POST time on the wire clock"),
            "replay_sends": {"sent": len(sent_epoch), "failed": len(fails),
                             "first_failure_s": round(min(fails), 4) if fails else None,
                             "failures_rel_post_s": [round(x - a.post_at, 4) for x in fails][:20]},
            "loss_excluding_0x051": multiset_loss(sent_epoch, got),
            "loss_0x051": cmd_loss_lower_bound(sent_epoch, got),
            "loss_in_restart_window_excluding_0x051": (
                window_loss(sent_epoch, got, off, post_wire - WINDOW_BEFORE_S,
                            (boot_wire or post_wire) + WINDOW_AFTER_BOOT_S)
                if (off is not None and post_wire is not None) else None),
            "build_after": LF.build_id(),
            "page_after": {k: (LF.page() or {}).get(k) for k in ("mode", "uptime_ms", "reset_reason") + extra_keys},
            "record_get_after": record_get(LF, a.record_get),
            "reset_reasons_after": sorted({str(r[4]) for r in post_reads}),
            "hook": (hook_judged(reads, ev.get("reboot_epoch"), want) if want is not None else None)})
        if a.condition == "live":
            lb = rec["last_read_before_post"]
            rec["live_at_post"] = bool(lb and lb[3])
        wl = os.path.join(RUNS, "restart_error_frames_%s_%s_witness.log.gz" % (tag, stamp))
        with gzip.open(wl, "wt") as fh:
            for t, i, d in got:
                fh.write("(%.6f) can0 %03X#%s\n" % (t, i, d.hex().upper()))
            for t in sorted(errs):
                fh.write("(%.6f) can0 ERROR\n" % t)
        rec["witness_raw"] = os.path.basename(wl)
        path = os.path.join(RUNS, "restart_error_frames_%s_%s.json" % (tag, stamp))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=1)
        b = rec["burst"]
        print("cycle %d %s: hook %s, reset %s, build %s, live_at_post %s, boot %.3f s after POST, errors %s, burst %s, sends failed %d, "
              "lost (non-0x051) %d, in window %s, wrote %s" % (
                  cyc, tag, (rec["hook"] or {}).get("readback_before_restart"), rec["reset_reasons_after"],
                  (rec["build_after"] or {}).get("elf_sha256"), rec.get("live_at_post"), rec["boot_rel_post_s"] or -1,
                  len(errs), {k: b.get(k) for k in ("in_window", "first_rel_boot_s", "last_rel_boot_s",
                                                    "first_rel_post_s", "clumps", "largest_gap_ms")}
                  if isinstance(b, dict) else b,
                  len(fails), rec["loss_excluding_0x051"]["lost"],
                  (rec["loss_in_restart_window_excluding_0x051"] or {}).get("lost"),
                  os.path.basename(path)))
        if a.restart == "crash":
            as_asked, line = crash_judged(restart_path, a.core, ev.get("crash_answer") or {})
            print(line)
            if a.core is not None and not as_asked:
                rc = 1
        if rec.get("witness_void_line"):
            print(rec["witness_void_line"])
        for k in extra_keys:
            print("    %s: before %r, after %r" % (k, rec["page_before"].get(k), rec["page_after"].get(k)))
        # wait for the device to answer in mode 0 again before the next cycle
        t_end = time.time() + 30
        while time.time() < t_end:
            p = LF.page()
            if p is not None and p.get("mode") == 0:
                break
            if p is None:
                rejoin.unreadable(ev.get("reboot_epoch") or time.time())
            time.sleep(1.0)
        time.sleep(3.0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
