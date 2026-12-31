#!/usr/bin/env python3
"""The measurement build's own two addresses, read and judged: each task's core, the supply
voltage, and the stall of one flash sector erase. The WiCAN Pro's bench plan, A9 and two rows of
its part (b) (reverse-it, projects/vtrux/notes/plans/wican-pro-bench-plan.md).

Gen-inhibit tester, 2026-12-29. The measurement build is pro_meas (two cores) or pro_uni_meas (one
core), by the switch GI_INSTRUMENT_BENCH: never for the truck (the gen-inhibit reviewer, 2026-12-29).
Its addresses' fields were agreed with the implementor the same day.

GET /gi_bench
  elf_sha256, cores, uptime_ms
  supply   {pin_mv, mv, stock_mv}, all three null until the first samples. pin_mv: at the chip's pin,
           the mean of stock's last 8 calibrated samples (it takes 8 once a second). mv: pin_mv by the
           board's ratio. stock_mv: stock's reading, which it rounds to 0.1 V and then adds 0.2 V to.
  tasks    [{name, prio, core}], core 0, 1 or null (no affinity); tasks_total, FreeRTOS's own count
  twai_isr_core  the core that the TWAI interrupt last ran on; null until the first one after the
           latest install, so it needs traffic on the bus
  erase    null, or the last erase since boot: {seq, state, err, slot, offset, size, mode, erase_us,
           worker_gap_us}
POST /gi_bench_erase
  Erases the last sector of the OTA slot that is not running, in any mode. It writes zeros there
  first, and the worker makes a pass between the two, so the wire sees two stalls: the write's, then
  the erase's. erase_us and worker_gap_us are the erase's alone. 200 with the erase object after the
  worker's first pass after it; 500 with the object when it failed; 409 {error} when it cannot run now.

Steps (the first argument):
  tasks    shared/boards B12 and shared/twai_port T22 on the chip.
             cores    the image's cores: 2 for wican_pro, 1 with --one-core and for wican_v3
             whole    the list holds as many tasks as FreeRTOS counts
             network  the Wi-Fi, TCP/IP, HTTP server and timer tasks are there, each on core 0
             can      two cores: the CAN core runs one task besides the system's own (SYSTEM_1), and it
                      has the worker's priority, 18 (SPEC section 3). One core: a task of that priority
                      that is not lwIP's is there
             free     two cores: no task without a core, but those named with --free NAME=WHY
             isr      the TWAI interrupt's core is the CAN core. It is read until it is not null, up to
                      --wait s; still null is a FAIL that says so
           Every task is in the record and is printed.
  supply   The bench supply at each of --volts (VTRUX_SUPPLY's client: the runner's child, DEVICES-SPEC
           K7, K8), each step read back and settled, then --dwell s, then --reads readings of the page,
           with the supply's measured voltage beside each. At the end, passed or not, the run's own
           setpoint again.
             read     every reading at every step is whole (no null)
             own      mv is pin_mv by the board's ratio (gi_board.py)
             stock    stock_mv less mv is 200 mV, +/- STOCK_TOL_MV
             boot     one boot and one image over the whole step list
             restored the supply is back at the run's setpoint
             ratio    REC: the ratio measured at each voltage, and the straight line through all of them
           A supply refusal is reported to the runner, so the check is NOT-RUN, never FAIL.
  erase    --count erases, --gap s apart, in the mode the device is in. --mode says which mode that must
           be; this tool never arms. --bus says what is on the bus, for the record.
             reply    each POST gave 200 and a "done" erase object
             seq      each object's seq is one more than the one before
             sector   each is the last sector of an OTA slot, 4096 bytes, and all are one slot's
             mode     each was made in --mode, and the page shows that mode after the last one
             boot     one boot and one image over all of them
             figures  REC: erase_us and worker_gap_us: least, median, longest
           With --bus quiet, worker_gap_us can read up to 200 ms in an armed mode with no stall (the
           worker's own wait for a frame), so the figures line says that it is no measure of a stall.
           The record keeps each POST's send and answer times, for the witness's capture.
  absent   A normal build: both addresses answer 404. The POST is sent only after the GET gave 404, so
           a measurement build in the wrong place is not made to erase.

Refused (exit 2, nothing sent to the supply or erased): no board (GI_WICAN_BOARD); no page; for the
first three, no /gi_bench, one of another form, or another image than --image. Exit 0 when every row
passes, 1 when one fails. No limit is judged on the ratio, erase_us or worker_gap_us: the spec has none.
Reads /gen_inhibit and /gi_bench only, never /check_status or any config.
GI_WICAN_HOST ("host[:port]") overrides the device's address, for the test's fake.

    python3.13 -B gi_bench_probe.py tasks|supply|erase --image <running .bin> --out <record.json> [...]
    python3.13 -B gi_bench_probe.py absent --out <record.json>

Tested by test_gi_bench_probe.py on loopback, against a fake device and a fake supply.
"""
import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_board as GB            # noqa: E402
import gi_supply as GS           # noqa: E402
import image_elf_sha as IMG      # noqa: E402
import page_answer as PA         # noqa: E402
import page_state as PS          # noqa: E402

PAGE, ERASE = "/gi_bench", "/gi_bench_erase"
SECTOR = 4096
WORKER_PRIO = 21                                    # SPEC section 3 (18 until the user's ruling on Q208)
NET_CORE, CAN_CORE = 0, 1                           # shared/boards B12, a board with two cores
NETWORK = ("wifi", "tiT", "httpd", "Tmr Svc")       # ESP-IDF v5.4.2's names for the four tasks
SYSTEM_1 = ("IDLE1", "ipc1")                        # FreeRTOS's and ESP-IDF's own on core 1
TWO_CORES = ("wican_pro",)                          # the boards whose chip has two
STOCK_ADDS_MV, STOCK_TOL_MV = 200, 60               # rounded to 0.1 V, so +/- 50, and both are integers
VOLTS = (9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0)


class Refused(Exception):
    """Nothing to judge: the reason is the text."""


# ---------------------------------------------------------------- the device --

def request(path, method="GET", timeout=10.0):
    """(status, object or None, error). A 4xx or 5xx is a status; no answer is status None."""
    import gi_wifi as GW
    GW.core_pin().use_bench()
    from vtrux_bench.run import wican_http as WH
    st, text = WH.http(PS.HOST, path, method=method, body=b"" if method == "POST" else None, timeout=timeout)
    if st is None:
        return None, None, text
    try:
        obj = json.loads(text)
    except ValueError:
        return st, None, "not JSON"
    return st, obj if isinstance(obj, dict) else None, None if isinstance(obj, dict) else "not an object"


def is_int(v, least=0):
    return isinstance(v, int) and not isinstance(v, bool) and v >= least


def form_errors(d):
    """What of the agreed form is not in the /gi_bench object d."""
    bad = []
    if not isinstance(d.get("elf_sha256"), str) or len(d["elf_sha256"]) != 64:
        bad.append("elf_sha256")
    bad += [k for k in ("cores", "uptime_ms", "tasks_total") if not is_int(d.get(k))]
    s = d.get("supply")
    if not isinstance(s, dict) or not all(k in s and (s[k] is None or isinstance(s[k], (int, float)))
                                          for k in ("pin_mv", "mv", "stock_mv")):
        bad.append("supply")
    t = d.get("tasks")
    if not isinstance(t, list) or not t or not all(
            isinstance(x, dict) and isinstance(x.get("name"), str) and is_int(x.get("prio"))
            and "core" in x and x["core"] in (0, 1, None) for x in t):
        bad.append("tasks")
    if "twai_isr_core" not in d or d["twai_isr_core"] not in (0, 1, None):
        bad.append("twai_isr_core")
    if "erase" not in d or not (d["erase"] is None or isinstance(d["erase"], dict)):
        bad.append("erase")
    return bad


def bench_page(timeout=10.0):
    """The /gi_bench object, or raises Refused."""
    st, d, err = request(PAGE, timeout=timeout)
    if st != 200 or d is None:
        raise Refused("GET %s: %s" % (PAGE, err or "status %s%s" % (
            st, ", so this is not a measurement build" if st == 404 else "")))
    bad = form_errors(d)
    if bad:
        raise Refused("GET %s: not the agreed form: %s" % (PAGE, ", ".join(bad)))
    return d


def device_page():
    """page_state's fields of /gen_inhibit, or raises Refused; a page without the worker's values
    (page_answer.py) is read again, as one that did not come."""
    last = None
    for i in range(4):
        if i:
            time.sleep(1.0)
        try:
            return PS.state(PA.refuse(PS.read_page(8.0)))
        except Exception as e:      # noqa: BLE001  the last one is the reason
            last = "%s: %s" % (type(e).__name__, e)
    raise Refused("no /gen_inhibit page: %s" % last)


def one_boot(reads):
    """(ok, text): the (epoch, uptime_ms, elf) reads are one image's and one boot's."""
    elfs = {r[2] for r in reads}
    if len(elfs) != 1:
        return False, "the image changed: %s" % ", ".join(sorted(str(e)[:8] for e in elfs))
    for a, b in zip(reads, reads[1:]):
        if b[1] < a[1]:
            return False, "uptime went from %d to %d ms: a restart" % (a[1], b[1])
    return True, "one boot, uptime %d to %d ms, image %s..." % (reads[0][1], reads[-1][1], str(reads[0][2])[:8])


# ---------------------------------------------------------------- tasks --

def judge_tasks(d, two_cores, free):
    """The rows for one /gi_bench object. free: {name: why} of the tasks that may have no core."""
    tasks = d["tasks"]
    can = CAN_CORE if two_cores else 0
    want = 2 if two_cores else 1
    rows = [("cores", d["cores"] == want, "the image runs on %d, %d wanted" % (d["cores"], want)),
            ("whole", len(tasks) == d["tasks_total"], "%d listed, FreeRTOS counts %d" % (len(tasks), d["tasks_total"]))]
    by = {}
    for t in tasks:
        by.setdefault(t["name"], []).append(t["core"])
    missing = [n for n in NETWORK if n not in by]
    off = ["%s on %s" % (n, by[n]) for n in NETWORK if n in by and any(c != NET_CORE for c in by[n])]
    if not two_cores:
        off = []            # one core: B12's options do not apply, and no affinity is that core
    rows.append(("network", not missing and not off, "; ".join(
        (["not there: %s" % ", ".join(missing)] if missing else []) + off) or "%s on core 0" % ", ".join(NETWORK)))
    if two_cores:
        own = [t for t in tasks if t["core"] == can and t["name"] not in SYSTEM_1]
        ok = len(own) == 1 and own[0]["prio"] == WORKER_PRIO
    else:
        own = [t for t in tasks if t["prio"] == WORKER_PRIO and t["name"] != "tiT"]
        ok = len(own) == 1
    rows.append(("can", ok, "core %d: %s; the worker has priority %d" % (
        can, ", ".join("%s (priority %d)" % (t["name"], t["prio"]) for t in own) or "no such task", WORKER_PRIO)))
    loose = sorted({t["name"] for t in tasks if t["core"] is None})
    if two_cores:
        bad = [n for n in loose if n not in free]
        rows.append(("free", not bad, "without a core and not named: %s" % ", ".join(bad) if bad else
                     "without a core: %s" % (", ".join("%s (%s)" % (n, free[n]) for n in loose) or "none")))
    else:
        rows.append(("free", None, "one core; no affinity: %s" % (", ".join(loose) or "none")))
    isr = d["twai_isr_core"]
    rows.append(("isr", isr == can, "no TWAI interrupt since the last install: run it with traffic on the bus"
                 if isr is None else "the TWAI interrupt ran on core %d, %d wanted" % (isr, can)))
    return rows


def step_tasks(a, board, rec):
    free = {}
    for item in a.free:
        name, sep, why = item.partition("=")
        if not sep or not name or not why.strip():
            raise Refused("--free %r is not NAME=WHY" % item)
        free[name] = why.strip()
    end = time.monotonic() + a.wait
    d = bench_page()
    while d["twai_isr_core"] is None and time.monotonic() < end:
        time.sleep(0.5)
        d = bench_page()
    rec["bench"], rec["free"] = d, free
    for t in sorted(d["tasks"], key=lambda t: (t["core"] is None, t["core"] or 0, -t["prio"], t["name"])):
        print("      core %-4s priority %-3d %s" % ("none" if t["core"] is None else t["core"], t["prio"], t["name"]))
    return judge_tasks(d, board["board"] in TWO_CORES and not a.one_core, free)


# ---------------------------------------------------------------- supply --

def line_fit(points):
    """(slope, intercept) of the least-squares line through [(x, y)]; needs two different x."""
    mx, my = (statistics.fmean(p[k] for p in points) for k in (0, 1))
    sxx = sum((x - mx) ** 2 for x, _ in points)
    if not sxx:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / sxx
    return slope, my - slope * mx


def judge_supply(steps, ratio):
    """The rows for [{volts, reads: [{supply, volts_out, uptime_ms, elf_sha256, epoch} or {error}]}]."""
    num, den = ratio
    good, holes, own, stock = [], [], [], []
    for s in steps:
        for r in s["reads"]:
            v = r.get("supply") or {}
            if r.get("error") or any(v.get(k) is None for k in ("pin_mv", "mv", "stock_mv")) or not r.get("volts_out"):
                holes.append("%.2f V: %s" % (s["volts"], r.get("error") or "a null reading"))
                continue
            good.append((v["pin_mv"], r["volts_out"] * 1000.0, s["volts"]))
            # pin_mv is a whole number of mV and mv may be made before that: one count by the ratio
            if abs(v["mv"] - v["pin_mv"] * num / den) > num / den + 1.0:
                own.append("%.2f V: pin %s mV gives %s mV" % (s["volts"], v["pin_mv"], v["mv"]))
            if abs(v["stock_mv"] - v["mv"] - STOCK_ADDS_MV) > STOCK_TOL_MV:
                stock.append("%.2f V: %+d mV" % (s["volts"], v["stock_mv"] - v["mv"]))
        if not s["reads"]:
            holes.append("%.2f V: no reading" % s["volts"])
    n = sum(len(s["reads"]) for s in steps)
    rows = [("read", bool(steps) and not holes, "%d of %d readings whole%s" % (len(good), n, "; " + "; ".join(holes[:4]) if holes else "")),
            ("own", bool(good) and not own, "; ".join(own[:4]) or "mv is pin_mv x %d / %d in %d readings" % (num, den, len(good))),
            ("stock", bool(good) and not stock, "; ".join(stock[:4]) or "stock's reading is mv + %d mV, +/- %d, in %d readings"
             % (STOCK_ADDS_MV, STOCK_TOL_MV, len(good)))]
    reads = [(r["epoch"], r["uptime_ms"], r["elf_sha256"]) for s in steps for r in s["reads"] if not r.get("error")]
    rows.append(("boot",) + (one_boot(reads) if reads else (False, "no reading")))
    figures = {"board_ratio": num / den, "at": []}
    for s in steps:
        p = [(x, y) for x, y, v in good if v == s["volts"] and x]
        if p:
            q = statistics.fmean(y / x for x, y in p)
            err = statistics.fmean(x * num / den - y for x, y in p)
            figures["at"].append({"volts": s["volts"], "ratio": q, "mv_less_supply": err})
            rows.append(("ratio", None, "%.2f V: ratio %.4f; the device reads %+.0f mV against the supply, stock's %+.0f mV"
                         % (s["volts"], q, err, err + STOCK_ADDS_MV)))
    fit = line_fit([g[:2] for g in good]) if len(good) > 1 else None
    if fit:
        figures["line"] = {"ratio": fit[0], "offset_mv": fit[1]}
        rows.append(("ratio", None, "the line through all: supply = pin x %.4f %+.0f mV; the board's ratio is %.4f"
                     % (fit[0], fit[1], num / den)))
    return rows, figures


def step_supply(a, board, rec):
    try:
        client, info, SR = GS.client()
    except (KeyError, ValueError) as e:
        raise Refused("no supply: VTRUX_SUPPLY is the runner's (%s: %s)" % (type(e).__name__, e))
    plan = info["plan"]
    rec["plan"], rec["steps"] = plan, []
    refusal = None
    restored = (False, "not tried")
    try:
        for v in a.volts:
            s = {"volts": v, "reads": []}
            rec["steps"].append(s)
            client.step(v)
            s["settled"] = (client.settle(v) or {}).get("volts_out")
            time.sleep(a.dwell)
            for k in range(a.reads):
                if k:
                    time.sleep(a.every)
                r = {"epoch": time.time()}
                try:
                    d = bench_page()
                    r.update(supply=d["supply"], uptime_ms=d["uptime_ms"], elf_sha256=d["elf_sha256"])
                except Refused as e:        # no answer at this voltage is a result
                    r["error"] = str(e)
                now = client.live_read()
                r.update(volts_out=now.get("volts_out"), amps_out=now.get("amps_out"))
                s["reads"].append(r)
    except Exception as e:                  # noqa: BLE001  the supply's refusal, or a fault here
        refusal = e
    try:
        client.step(plan["volts"])
        restored = (True, "%.2f V, measured %s V" % (plan["volts"], (client.settle(plan["volts"]) or {}).get("volts_out")))
    except Exception as e:                  # noqa: BLE001
        restored = (False, "%s: %s" % (type(e).__name__, e))
        refusal = refusal or e
    if refusal is not None:
        rec["supply_error"] = "%s: %s" % (type(refusal).__name__, refusal)
        if GS.is_refusal(refusal, SR):
            SR.report_refusal(refusal)      # the runner makes the check NOT-RUN
    rows, rec["figures"] = judge_supply(rec["steps"], board["supply_ratio"])
    if refusal is not None:
        rows.insert(0, ("supply", False, rec["supply_error"]))
    return rows + [("restored",) + restored]


# ---------------------------------------------------------------- erase --

def erase_errors(e):
    """What of the agreed form is not in a finished erase object."""
    if not isinstance(e, dict):
        return ["no erase object"]
    bad = [k for k in ("seq", "offset", "size", "mode", "erase_us", "worker_gap_us") if not is_int(e.get(k))]
    if e.get("state") != "done":
        bad.append("state %r" % e.get("state"))
    if e.get("err") != 0:
        bad.append("err %r" % e.get("err"))
    if not isinstance(e.get("slot"), str):
        bad.append("slot")
    return bad


def judge_erase(posts, before_seq, mode, page_after, board, bus):
    """The rows for [{status, erase, error}], one for each POST."""
    bad = []
    for k, p in enumerate(posts, 1):
        why = ["status %s" % p["status"]] if p["status"] != 200 else []
        why += erase_errors(p["erase"])
        if why:
            bad.append("%d: %s%s" % (k, ", ".join(why), " (%s)" % p["error"] if p.get("error") else ""))
    rows = [("reply", bool(posts) and not bad, "; ".join(bad[:4]) or "%d erases, each done" % len(posts))]
    done = [p["erase"] for p in posts if p["status"] == 200 and not erase_errors(p["erase"])]
    if not done:
        return rows, {}
    seqs = [e["seq"] for e in done]
    want = list(range(before_seq + 1, before_seq + 1 + len(posts)))
    rows.append(("seq", seqs == want, "seq %s to %s, %s to %s wanted" % (seqs[0], seqs[-1], want[0], want[-1])))
    wrong = ["%s at 0x%X, %d bytes" % (e["slot"], e["offset"], e["size"]) for e in done
             if e["slot"] not in board["slots"] or e["size"] != SECTOR
             or e["offset"] != board["slots"][e["slot"]] + board["slot_size"] - SECTOR]
    slots = sorted({e["slot"] for e in done})
    rows.append(("sector", not wrong and len(slots) == 1, "; ".join(wrong[:4]) or (
        "the last sector of %s" % " and ".join(slots))))
    modes = sorted({e["mode"] for e in done})
    rows.append(("mode", modes == [mode] and page_after.get("mode") == mode,
                 "erased in mode %s, the page after says %s, %s wanted" % (modes, page_after.get("mode"), mode)))
    fig = {}
    for k in ("erase_us", "worker_gap_us"):
        v = [e[k] for e in done]
        fig[k] = {"n": len(v), "min": min(v), "median": statistics.median(v), "max": max(v)}
    rows.append(("figures", None, "%s%s" % ("; ".join("%s least %.1f, median %.1f, longest %.1f ms" % (
        k, fig[k]["min"] / 1e3, fig[k]["median"] / 1e3, fig[k]["max"] / 1e3) for k in fig),
        "" if bus == "replay" else
        "; the bus was quiet, so worker_gap_us holds the worker's own wait and is no measure of a stall")))
    return rows, fig


def step_erase(a, board, rec):
    before = device_page()
    if before.get("mode") != a.mode:
        raise Refused("the device is in mode %s, --mode is %s" % (before.get("mode"), a.mode))
    d = bench_page()
    last = d["erase"]
    if last is not None and (last.get("state") == "running" or not is_int(last.get("seq"), 1)):
        raise Refused("the erase before is %r" % (last,))
    rec.update(page_before=before, erase_before=last, bus=a.bus, posts=[])
    reads = [(time.time(), d["uptime_ms"], d["elf_sha256"])]
    for k in range(a.count):
        if k:
            time.sleep(a.gap)
        p = {"epoch_sent": time.time()}
        st, obj, err = request(ERASE, method="POST", timeout=15.0)
        p.update(epoch_answered=time.time(), status=st, erase=obj,
                 error=err or ((obj or {}).get("error") if st == 409 else None))
        rec["posts"].append(p)
    try:
        after, page_after = bench_page(), device_page()
    except Refused as e:
        return [("boot", False, "after the erases: %s" % e)]
    rec.update(erase_after=after["erase"], page_after=page_after)
    reads.append((time.time(), after["uptime_ms"], after["elf_sha256"]))
    rows, rec["figures"] = judge_erase(rec["posts"], (last or {}).get("seq", 0), a.mode, page_after, board, a.bus)
    same = after["erase"] == rec["posts"][-1]["erase"]
    rows.append(("kept", same, "GET %s shows the last erase%s" % (PAGE, "" if same else ": NOT the one the POST gave")))
    return rows + [("boot",) + one_boot(reads)]


# ---------------------------------------------------------------- absent --

def step_absent(a, board, rec):
    rec["page"] = device_page()             # the device answers, so a 404 is the image's
    st, _, err = request(PAGE)
    rec["get"] = {"status": st, "error": err}
    rows = [("get", st == 404, "GET %s: %s" % (PAGE, st or err))]
    if st != 404:
        return rows + [("post", False, "POST %s not sent: the GET did not give 404" % ERASE)]
    st, _, err = request(ERASE, method="POST")
    rec["post"] = {"status": st, "error": err}
    return rows + [("post", st == 404, "POST %s: %s" % (ERASE, st or err))]


# ---------------------------------------------------------------- the command line --

STEPS = {"tasks": step_tasks, "supply": step_supply, "erase": step_erase, "absent": step_absent}


def parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="step", required=True)
    for name in STEPS:
        p = sub.add_parser(name)
        p.add_argument("--out", required=True)
        if name != "absent":
            p.add_argument("--image", required=True, help="the measurement image that the device runs")
        if name == "tasks":
            p.add_argument("--one-core", action="store_true", help="a one-core image (pro_uni_meas)")
            p.add_argument("--free", action="append", default=[], metavar="NAME=WHY",
                           help="a task that ESP-IDF or a library makes with no core, and why")
            p.add_argument("--wait", type=float, default=10.0)
        if name == "supply":
            p.add_argument("--volts", type=lambda s: [float(x) for x in s.split(",")], default=list(VOLTS))
            p.add_argument("--dwell", type=float, default=3.0, help="stock samples once a second")
            p.add_argument("--reads", type=int, default=5)
            p.add_argument("--every", type=float, default=1.1)
        if name == "erase":
            p.add_argument("--mode", type=int, required=True, choices=range(5))
            p.add_argument("--bus", required=True, choices=("replay", "quiet"))
            p.add_argument("--count", type=int, default=20)
            p.add_argument("--gap", type=float, default=1.0)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    rec = {"step": a.step, "args": {k: v for k, v in vars(a).items() if k not in ("out", "image")},
           "epoch_start": time.time()}
    try:
        board = GB.wican()
        rec["board"] = board["board"]
        if a.step != "absent":
            try:
                with open(a.image, "rb") as f:
                    want = IMG.read_desc(f.read())["elf_sha256"]
            except (OSError, ValueError) as e:
                raise Refused("--image: %s" % e)
            rec["image"], rec["image_elf_sha256"] = os.path.basename(a.image), want
            got = bench_page()["elf_sha256"]
            if got != want:
                raise Refused("the device runs %s..., --image is %s..." % (got[:8], want[:8]))
        rows = STEPS[a.step](a, board, rec)
    except (Refused, GB.Refused) as e:
        print("REFUSED: %s" % e)
        return 2
    rec["rows"], rec["epoch_end"] = [list(r) for r in rows], time.time()
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=1)
    for row, ok, detail in rows:
        print("%-5s %-8s %s" % ("REC" if ok is None else "PASS" if ok else "FAIL", row, detail))
    return 0 if rows and all(ok is not False for _, ok, _ in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
