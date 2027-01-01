#!/usr/bin/env python3
"""Spec 12.4 "The bus settings are fixed" (added 2026-12-08, user, Q39; spec 3.2, 3.3, 8), the
bench half: with a stored can_datarate and can_mode other than 500K and normal, the device
installs at 500 kbit/s in normal mode (listen-only in OBSERVE); with a stored wifi_mode other
than AP, the hotspot still comes up. Gen-inhibit tester, 2026-12-09 (the gen-inhibit reviewer's
go of 2026-12-09, user Q44; the round trip below as the user ruled Q45, 2026-12-09).

THE CONFIG ROUND TRIP (Q45, user, 2026-12-09). The only way to store those three fields is
/store_config, which takes the whole config, credentials included. So, in mode 0:
  1. GET /load_config; the text is held in memory only, never written to disk;
  2. POST /store_config with only can_datarate 250K, can_mode silent and wifi_mode APStation
     changed (the device saves and reboots);
  3. the checks below;
  4. POST /store_config with the original text, byte for byte (the device reboots), and
     read back the three fields.
Nothing but can_datarate, can_mode and wifi_mode is printed or recorded. Before anything is
printed or written, guard() checks the text in memory against the value of every other field
of the loaded config and refuses (exit 2, naming no value) if one is in it. The values it
compares are the strings and numbers of those fields, nested ones included, of MIN_SECRET
characters or more, and not equal to a value of the three fields (which are printed anyway):
a shorter value cannot hold a credential (the WiFi passwords are 8 or more), and would match
ordinary text. The restore (4) runs whatever happened in 2 and 3.

THE CHECKS (between 2 and 4; the replay is the interlock slice, the witness the Kvaser, which
ACKs, both at 500 kbit/s):
  stored    /load_config after the reboot reads the three changed values (else VOID: the
            stimulus did not land);
  hotspot   the page answers over the hotspot after that reboot, on a new boot (uptime
            below the one before), with wifi_mode APStation stored (spec 8);
  inhibit   INHIBIT armed goes live, the device answers the replayed VCM on the witness
            (device 0x051 in the 3 s from live), 0 bus-error frames on the witness from the
            arm to the disarm (a node at 250 kbit/s on a 500 kbit/s bus makes error frames),
            and the page reads bus_on (spec 3.2, 3.3: 500 kbit/s, normal mode);
  observe   OBSERVE armed: no device frame on the witness (no 0x051 answer, no diag) over
            3 s, and 0 bus-error frames (spec 3: listen-only);
  restored  after the restore, /load_config reads the three original values and the page
            answers.
Exit 0 every check PASS, 1 a check FAILs, 2 refused or VOID.

    GI_WICAN_SSID=... python3.13 -B bus_settings_bench.py --out <folder>
GI_RUNS_DIR is the default --out. Writes bus_settings_<stamp>.json (the three fields, the page
fields, the counts and the verdicts) and its witness file. Tested by test_bus_settings_bench.py.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FIELDS = ("can_datarate", "can_mode", "wifi_mode")
CHANGED = {"can_datarate": "250K", "can_mode": "silent", "wifi_mode": "APStation"}
MIN_SECRET = 4
LIVE_TIMEOUT_S = 15.0
RECOVER_TIMEOUT_S = 120.0
WATCH_S = 3.0
DIAG_IDS = (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB)    # the last two: an image with the engine monitor (M8.3)


class Refused(Exception):
    pass


# ------------------------------------------------------------------ the guard (no bench)

def _values(x):
    """Every string and number in x (a JSON value), nested ones included, as strings."""
    if isinstance(x, dict):
        for v in x.values():
            yield from _values(v)
    elif isinstance(x, list):
        for v in x:
            yield from _values(v)
    elif isinstance(x, bool) or x is None:
        return
    elif isinstance(x, (str, int, float)):
        yield str(x)


def secrets(cfg):
    """The values guard() looks for: every other field's strings and numbers of MIN_SECRET
    characters or more, less the values of the three fields and of CHANGED."""
    printed = {str(cfg.get(k)) for k in FIELDS} | set(CHANGED.values())
    out = set()
    for k, v in cfg.items():
        if k in FIELDS:
            continue
        for s in _values(v):
            if len(s) >= MIN_SECRET and s not in printed:
                out.add(s)
    return out


def guard(text, sec):
    """Raise Refused if text holds any of sec (the message names no value)."""
    n = sum(1 for s in sec if s in text)
    if n:
        raise Refused("the text to print or write holds the value of %d other config field(s): nothing "
                      "printed or written" % n)
    return text


def changed(cfg):
    """The config with only the three fields changed (CHANGED). Raises Refused without them."""
    missing = [k for k in FIELDS if k not in cfg]
    if missing:
        raise Refused("the loaded config has no %s" % ", ".join(missing))
    out = dict(cfg)
    out.update(CHANGED)
    return out


def three(cfg):
    return {k: cfg.get(k) for k in FIELDS} if isinstance(cfg, dict) else None


def judge(rec):
    """{check: (verdict, detail)} and the overall verdict, from the record's counts."""
    v = {}
    st = rec.get("stored") or {}
    v["stored"] = ("PASS", "%s" % st) if st == CHANGED else ("VOID", "read back %s, not %s" % (st, CHANGED))
    hs = rec.get("hotspot") or {}
    v["hotspot"] = (("PASS", "page answered %s s after the store, uptime %s ms < %s ms before" % (
        hs.get("after_s"), hs.get("uptime_after_ms"), hs.get("uptime_before_ms")))
        if hs.get("ok") and hs.get("new_boot") else ("FAIL", "the page over the hotspot: %s" % hs))
    inh = rec.get("inhibit") or {}
    bad = []
    if inh.get("live_after_s") is None:
        bad.append("never live")
    if not inh.get("answers"):
        bad.append("no device 0x051 answer on the witness")
    if inh.get("errors") != 0:
        bad.append("%s bus-error frames on the witness" % inh.get("errors"))
    if inh.get("bus_on") is not True:
        bad.append("page bus_on %s" % inh.get("bus_on"))
    v["inhibit"] = ("FAIL", "; ".join(bad)) if bad else (
        "PASS", "live after %s s, %d answers in 3 s, 0 error frames, bus_on" % (inh["live_after_s"], inh["answers"]))
    ob = rec.get("observe") or {}
    bad = []
    if ob.get("mode") != 1:
        bad.append("page mode %s" % ob.get("mode"))
    if ob.get("device_frames") != 0:
        bad.append("%s device frames on the witness" % ob.get("device_frames"))
    if ob.get("errors") != 0:
        bad.append("%s bus-error frames" % ob.get("errors"))
    v["observe"] = ("FAIL", "; ".join(bad)) if bad else ("PASS", "mode 1, 0 device frames, 0 error frames in 3 s")
    wc = rec.get("witness_clock")
    if isinstance(wc, str) and wc.startswith("VOID"):
        # the witness cannot be judged (dead, or on receipt time): its counts are not FAILs (run
        # f205, 2026-12-09: "None bus-error frames" was a FAIL); a page part that fails still does
        for key, page_bad in (("inhibit", [x for x in (
                "never live" if inh.get("live_after_s") is None else None,
                "page bus_on %s" % inh.get("bus_on") if inh.get("bus_on") is not True else None) if x]),
                ("observe", ["page mode %s" % ob.get("mode")] if ob.get("mode") != 1 else [])):
            v[key] = ("FAIL", "; ".join(page_bad)) if page_bad else ("VOID", "the witness: %s" % wc)
    rs = rec.get("restored") or {}
    v["restored"] = ("PASS", "%s" % rs.get("fields")) if rs.get("fields") == rec.get("original") and rs.get("page") \
        else ("FAIL", "read back %s (want %s), page %s" % (rs.get("fields"), rec.get("original"), rs.get("page")))
    order = [x[0] for x in v.values()]
    overall = "VOID" if v["stored"][0] == "VOID" else (
        "FAIL" if "FAIL" in order else ("VOID" if "VOID" in order else "PASS"))
    return v, overall


# ------------------------------------------------------------------ bench parts

def post_body(path, body, timeout=10.0):
    import urllib.request
    import lowid_flood_skip_bench as LF
    req = urllib.request.Request("http://%s%s" % (LF.HOST, path), data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


def run(a):
    import brownout_sag as BO
    import gi_wifi as GW
    import lowid_flood_skip_bench as LF
    import q29_wrong_timing as Q
    import x2_jam_cases as XJ
    GW.core_pin().use_bench()
    try:
        cfg = GW.from_env()
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    select = lambda: GW.select(cfg)    # noqa: E731
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "bus_settings_%s.json" % stamp)
    rec = {"when": stamp, "tool": "bus_settings_bench.py", "changed_to": CHANGED}
    pol = BO.Poller()
    pol.start()
    sec = None

    def say(line):
        print(guard(line, sec if sec is not None else set()), flush=True)

    try:
        first = BO.recover(pol, time.time() - 1.0, select)
        p = pol.latest()
        if not first.get("ok") or (p or {}).get("mode") != 0:
            print("REFUSED: the WiCAN must answer in mode 0; read mode %s" % (p or {}).get("mode"))
            return 2
        original_text = LF.dev_get("/load_config", timeout=10.0)     # in memory only
        cfg0 = json.loads(original_text)
        sec = secrets(cfg0)
        rec["original"] = three(cfg0)
        rec["secret_values_compared"] = len(sec)
        say("loaded config: %s (%d other values guarded)" % (rec["original"], len(sec)))
        rec["elf_sha256"] = (p.get("elf_sha256") or "").lower()
        up0 = p.get("uptime_ms")
        t_store = time.time()
        rec["store_status"] = post_body("/store_config", json.dumps(changed(cfg0)).encode("utf-8"))
        time.sleep(5.0)
        r = BO.recover(pol, t_store + 3.0, select, uptime_before_ms=up0, timeout=RECOVER_TIMEOUT_S)
        p = pol.latest(t_store + 3.0) or {}
        rec["hotspot"] = {"ok": r.get("ok"), "after_s": r.get("after_s"), "rejoins": len(r.get("rejoins") or []),
                          "uptime_before_ms": up0, "uptime_after_ms": p.get("uptime_ms"),
                          "new_boot": bool(r.get("uptime_dropped"))}
        try:
            rec["stored"] = three(json.loads(LF.dev_get("/load_config", timeout=10.0)))
        except Exception as e:      # noqa: BLE001
            rec["stored"] = None
            rec["stored_error"] = type(e).__name__
        say("stored now: %s; hotspot: %s" % (rec["stored"], rec["hotspot"]))
        if rec["stored"] == CHANGED and r.get("ok"):
            stim = LF.build_stimulus()
            wit = BO.all_witness()
            wit.start()
            time.sleep(1.0)
            snd = Q.Sender(160, stim)
            snd.start()
            time.sleep(2.0)
            try:
                inh = {}
                t_arm = time.time()
                LF.dev_post("/gen_inhibit_set?mode=3", timeout=3.0)
                tl = BO.wait_live(pol, t_arm, LIVE_TIMEOUT_S)
                inh["live_after_s"] = None if tl is None else round(tl - t_arm, 2)
                if tl is not None:
                    time.sleep(WATCH_S)
                s = pol.latest(t_arm) or {}
                inh["bus_on"] = s.get("bus_on")
                t_off = time.time()
                LF.dev_post("/gen_inhibit_set?mode=0", timeout=3.0)
                time.sleep(1.0)
                ob = {}
                t_obs = time.time()
                LF.dev_post("/gen_inhibit_set?mode=1", timeout=3.0)
                time.sleep(1.0)
                t_obs_w = time.time()
                time.sleep(WATCH_S)
                ob["mode"] = (pol.latest(t_obs) or {}).get("mode")
                t_obs_end = time.time()
                LF.dev_post("/gen_inhibit_set?mode=0", timeout=3.0)
                time.sleep(1.0)
            finally:
                rec["sender"] = snd.close()
                wit.close()
            try:
                frames, errs, clock = wit.closed_clocked()     # closed above: clocked() would read it as dead
            except Exception as e:      # noqa: BLE001  VOID, never judged on a receipt clock
                frames, errs, clock = [], None, "VOID: %s: %s" % (type(e).__name__, e)
            rec["witness_clock"] = clock
            XJ.save_witness(os.path.join(a.out, "bus_settings_%s_witness.json.gz" % stamp), frames, errs or [], clock)
            if errs is not None:
                _v, dev = XJ.split_0x051(frames, tl or t_arm, (tl or t_arm) + WATCH_S)
                inh["answers"] = len(dev)
                inh["errors"] = sum(1 for t in errs if t_arm <= t <= t_off + 0.5)
                _v, dev_o = XJ.split_0x051(frames, t_obs_w, t_obs_end)
                ob["device_frames"] = len(dev_o) + sum(1 for t, i, _h in frames if i in DIAG_IDS and t_obs_w <= t < t_obs_end)
                ob["errors"] = sum(1 for t in errs if t_obs <= t <= t_obs_end)
            rec["inhibit"], rec["observe"] = inh, ob
            say("inhibit: %s; observe: %s" % (inh, ob))
    except Refused as e:
        rec["refused"] = str(e)
        print("REFUSED: %s" % e)
    finally:
        rs = {}
        if "original" in rec and sec is not None:
            try:
                t_r = time.time()
                rs["status"] = post_body("/store_config", original_text.encode("utf-8"))
                time.sleep(5.0)
                r = BO.recover(pol, t_r + 3.0, select, timeout=RECOVER_TIMEOUT_S)
                rs["page"] = bool(r.get("ok"))
                rs["fields"] = three(json.loads(LF.dev_get("/load_config", timeout=10.0)))
            except Exception as e:      # noqa: BLE001  recorded: a restore that failed is a FAIL
                rs["error"] = type(e).__name__
        rec["restored"] = rs
        pol.stop_flag.set()
        pol.join(timeout=5.0)
        original_text = cfg0 = None             # noqa: F841  dropped from memory before the record
    if "refused" in rec:
        return 2
    v, overall = judge(rec)
    rec["verdicts"] = {k: list(x) for k, x in v.items()}
    rec["verdict"] = overall
    text = json.dumps(rec, indent=1)
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        fh.write(guard(text, sec or set()))
    for k, (vv, d) in v.items():
        say("%-9s %-5s %s" % (k, vv, d))
    say("VERDICT %s" % overall)
    print("wrote", path)
    return {"PASS": 0, "FAIL": 1}.get(overall, 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    a = ap.parse_args(argv)
    if not a.out:
        print("REFUSED: give --out or GI_RUNS_DIR")
        return 2
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
