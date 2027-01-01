#!/usr/bin/env python3
"""Mutants of x2_jam_cases.py's WiCAN reset (reset_to_off and its use in case
threshold) and of the witness controller state (kvaser_flags,
witness_state_summary; added 2026-10-16, item 4), and of the trip 6 judge (max_in_window's
edge, the latch bound; added 2026-10-20; the per-pulse delta's poll stamp, added
2026-11-05); test_x2_jam_cases.py must fail on each.

    py -3.14 gen-inhibit/tools/bench/test_x2_jam_cases_reset_mutants.py

The test imports canre, which comes from the pin (gi_paths.use_canre,
canre_pin.py; the canre-pin step, 2026-10-26), so it no longer has to run from the
reverse-it root. Each mutant copies the two files into a fresh folder under the
worktree's scratch/, applies one edit, and runs the test from the current folder
with this folder on PYTHONPATH for everything else. An edit that
does not apply is an error, not a kill. Added 2026-10-16 with the fix: with
the WiCAN's USB unplugged, --reset-wican reset nothing and said nothing.

A kill is a FAIL line with no traceback: a crash is not a kill. The unmutated copy runs
first, as the control (2026-10-30): if it fails, no mutant is judged and the run exits 1.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders (harness-defects row, 2026-10-24)

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "x2_jam_cases.py"
TEST = "test_x2_jam_cases.py"

MUTANTS = [
    ("threshold arms whatever the reset said (the old behaviour)",
     'if pre_reset is not None and not pre_reset["ok"]:',
     'if False:'),
    ("a reset counts without a lower uptime",
     '                and p["uptime_ms"] < out["uptime_before_ms"]):',
     '                ):'),
    ("a reset counts while still latched",
     '    elif after.get("abort_latched"):',
     '    elif False:'),
    ("no uptime before still counts as shown",
     '                and out["uptime_before_ms"] is not None\n',
     ''),
    ("always POSTs, even with the WiCAN console open",
     'if cc is not None and getattr(cc, "ser", None) is not None:',
     'if False:'),
    ("any mode after the reset is accepted",
     'if (p is not None and p.get("mode") == 0 and p.get("uptime_ms") is not None',
     'if (p is not None and p.get("uptime_ms") is not None'),
    # Witness controller state (2026-10-16, reviewer's item 4).
    ("bus_off read from the wrong bit",
     'KV_FLAGS = {0x1: "error_passive", 0x2: "bus_off",',
     'KV_FLAGS = {0x1: "error_passive", 0x20000: "bus_off",'),
    ("an unsampled span reads as healthy",
     '    if not s:\n        return None\n    names',
     '    if not s:\n        return {"bus_off": False}\n    names'),
    ("bus_off_from is the last bus_off sample",
     '"bus_off_from": off[0] if off else None,',
     '"bus_off_from": off[-1] if off else None,'),
    ("error_passive never reported",
     '"error_passive": bool(passive),',
     '"error_passive": False,'),
    # The trip 6 judge (2026-10-20, reviewer: the helper's edge and the latch bound).
    ("max_in_window's edge strict (<= to <)",
     "        while ts[i] - ts[j] > window_s + 1e-9:",
     "        while ts[i] - ts[j] >= window_s - 1e-9:"),
    ("no latch bound",
     "        if late:\n            return dict(out, verdict=\"FAIL\",\n                        why=\"trip 6 not latched",
     "        if False:\n            return dict(out, verdict=\"FAIL\",\n                        why=\"trip 6 not latched"),
    ("the bound is 1 s",
     "TRIP6_RECORD_S = 0.2\n",
     "TRIP6_RECORD_S = 1.0\n"),
    # spec 7 trip 6 at 200 (user, 2026-12-13, Q95; here 2026-12-16)
    ("trip 6 at 199", "TRIP6_N = 200\n", "TRIP6_N = 199\n"),
    ("trip 6 at the old 10", "TRIP6_N = 200\n", "TRIP6_N = 10\n"),
    ("the Nth is the frame before it", "        if n >= TRIP6_N and tn is None:",
     "        if n >= TRIP6_N - 1 and tn is None:"),
    ("the latch judged against the first frame, not the 200th",
     "        if lat[0] < tn - clock_slack_s:", "        if lat[0] < pe[0] - clock_slack_s:"),
    ("the bound reads the answer time, not the request",
     '        late = [t for t, s in before if (s.get("req_start") or t) >= due]',
     '        late = [t for t, s in before if t >= due]'),
    # The per-pulse delta's poll stamp (2026-11-05, gen-inhibit reviewer: step 1d's
    # a61f n9_lead5 arm 0, a stalled poll read as a pulse not counted).
    ("the per-pulse delta without req_start (the old return-time stamp)",
     '    be = [(t, (s or {}).get("drv_bus_error"), (s or {}).get("req_start")) for t, s in samples\n',
     '    be = [(t, (s or {}).get("drv_bus_error")) for t, s in samples\n'),
    # The record's jammer, as the caller names it (2026-11-16, before B5-B8 on the
    # jammer's ESP-IDF port: the record named a89ece8c whatever the X2 ran).
    ("--jammer optional",
     'ap.add_argument("--jammer", required=True,',
     'ap.add_argument("--jammer", default="x2_jammer bb20e4a37b64 / md5 a89ece8c...",'),
    ("the record names the old jammer whatever was given",
     '"jammer": "X2 CAN1, %s" % a.jammer,',
     '"jammer": "X2 CAN1, x2_jammer bb20e4a37b64 / md5 a89ece8c...",'),
    ("the record drops the caller's power",
     '"build": build, "power": a.power, "decoder": decoder,',
     '"build": build, "power": "12 V", "decoder": decoder,'),
    # the hotspot's rejoin after a reset (2026-11-16, B5-B8 on row ea762c62044cb5c6)
    ("rejoin: select() never called",
     '                ok, why = select()',
     '                ok, why = True, "joined"'),
    ("rejoin: no 5 s spacing",
     '                                                 or now() - last_select >= SELECT_EVERY_S):',
     '                                                 or True):'),
    ("rejoin: called while the page reads",
     '        if p is None and select is not None and (last_select is None',
     '        if select is not None and (last_select is None'),
    ("rejoin: a select() that raises crashes the reset",
     '            except Exception as e:      # noqa: BLE001 -- recorded; the page read decides',
     '            except ZeroDivisionError as e:'),
    ("rejoin: reset_wican_to_off hands no select",
     'time.time, time.sleep, select=HOTSPOT)',
     'time.time, time.sleep)'),
    ("hotspot: main skips the refusal",
     '    why = hotspot_refusal(a)\n    if why:',
     '    why = None\n    if why:'),
    ("hotspot: --reset-wican needs no GI_OTA_SETTINGS",
     '    if not a.reset_wican:\n        return None\n    import gi_wifi as GW',
     '    if True:\n        return None\n    import gi_wifi as GW'),
    ("hotspot: a stale HOTSPOT kept",
     '    HOTSPOT = None\n    if not a.reset_wican:',
     '    if not a.reset_wican:'),
    # the replay's PCAN reset after its own bus-off (2026-11-16, B7 on madhouse-debian)
    ("pcan: recover never resets",
     '        if (self.recover and code == PCAN_BUSOFF',
     '        if (False and code == PCAN_BUSOFF'),
    ("pcan: resets without recover",
     '        if (self.recover and code == PCAN_BUSOFF',
     '        if (code == PCAN_BUSOFF'),
    ("pcan: resets an OK channel too",
     '        if (self.recover and code == PCAN_BUSOFF',
     '        if (self.recover and code in (PCAN_BUSOFF, 0)'),
    ("pcan: no 1 s spacing",
     '                and (last_reset is None or self.now() - last_reset >= self.RESET_EVERY_S)):',
     '                and True):'),
    ("pcan: a reset that raises crashes the status thread",
     '            except Exception as e:      # noqa: BLE001 -- kept; the witness shows the replay',
     '            except ZeroDivisionError as e:'),
    # the re-open (the gen-inhibit reviewer's option (a), 2026-11-16)
    ("pcan_reopen: no Uninitialize", '    r_un = api.Uninitialize(h)\n', '    r_un = 0\n'),
    ("pcan_reopen: another bitrate", '    rate = PP.PCAN_BITRATES.get(BITRATE if bitrate is None else bitrate, PP.PCAN_BAUD_500K)\n',
     '    rate = PP.PCAN_BITRATES.get(250000, PP.PCAN_BAUD_500K)\n'),
    ("pcan_reopen: error frames not set",
     '    r_ef = api.SetValue(h, PP.PCAN_ALLOW_ERROR_FRAMES, PP.PCAN_PARAMETER_ON) if r_in == PP.PCAN_ERROR_OK else None\n',
     '    r_ef = PP.PCAN_ERROR_OK\n'),
    ("pcan_reopen: ok whatever error frames answer",
     '    ok = r_in == PP.PCAN_ERROR_OK and r_ef == PP.PCAN_ERROR_OK\n', '    ok = r_in == PP.PCAN_ERROR_OK\n'),
    # Not "ok whatever Initialize answers" (ok = r_ef == OK): r_ef is set only after an OK
    # Initialize, so that edit is equivalent (it survived, 2026-11-16).
    ("PcanStatus: re-opens by bus.reset again", '        self.reopen = reopen or pcan_reopen\n',
     '        self.reopen = reopen or (lambda b: (bool(b.reset()), "reset"))\n'),
    ("pcan: replay_start does not hand auto_reset on as recover",
     '    st = PcanStatus(pc, recover=auto_reset)',
     '    st = PcanStatus(pc)'),
    # the witness's state on SocketCAN from its link counters (the gen-inhibit reviewer, 2026-11-20, 4(i))
    ("link: TEC read as 0 on SocketCAN", '"tec_max": NA_SOCKETCAN, "rec_max": NA_SOCKETCAN,',
     '"tec_max": 0, "rec_max": NA_SOCKETCAN,'),
    ("link: bus_off only from the state, not the counter",
     'if st == "bus-off" or c["bus_off"] > first["bus_off"]]', 'if st == "bus-off"]'),
    ("link: bus_off only from the counter, not the state",
     'if st == "bus-off" or c["bus_off"] > first["bus_off"]]', 'if c["bus_off"] > first["bus_off"]]'),
    ("link: a counter already high counts as this span's",
     'if st == "bus-off" or c["bus_off"] > first["bus_off"]]', 'if st == "bus-off" or c["bus_off"] > 0]'),
    ("link: error_passive only from the state",
     '             if st == "error-passive" or c["error_passive"] > first["error_passive"]]',
     '             if st == "error-passive"]'),
    ("link: deltas from zero, not the span's first sample", '"counter_deltas": {k: last[k] - first[k] for k in LINK_DELTAS},',
     '"counter_deltas": {k: last[k] for k in LINK_DELTAS},'),
    ("link: an unsampled span reads healthy", "    if not s:\n        return None\n    first, last = s[0][1], s[-1][1]\n",
     "    if not s:\n        return {\"bus_off\": False, \"error_passive\": False}\n    first, last = s[0][1], s[-1][1]\n"),
    ("link: the CANlib summary on SocketCAN",
     '    f, src = (witness_link_summary, link) if socketcan else (witness_state_summary, status)\n',
     '    f, src = (witness_state_summary, status)\n'),
    ("link: no sampling thread on SocketCAN", "            threading.Thread(target=self._link_loop, daemon=True).start()\n",
     "            pass\n"),
    ("link: a failed sample silently skipped",
     '            if self.status_error is None:\n                self.status_error = "%s: %s" % (type(e).__name__, e)\n'
     '\n    def _link_loop',
     '            pass\n\n    def _link_loop'),
    ("link: the last failure kept, not the first",
     '            if self.status_error is None:\n                self.status_error = "%s: %s" % (type(e).__name__, e)\n'
     '\n    def _link_loop',
     '            self.status_error = "%s: %s" % (type(e).__name__, e)\n\n    def _link_loop'),
    # B8's baseline gate (the gen-inhibit reviewer, 2026-11-20, 4(iii))
    ("baseline: a fixed 5 s again", "    ok, waited, st = wait_baseline(getattr(wit, \"bus\", None), time.time())\n",
     "    time.sleep(5.0)\n    ok, waited, st = True, 5.0, None\n"),
    ("baseline: the gate ignores a pending check",
     '    return st.get("state") != "pending" and (st.get("data_frames_judged") or 0) >= STAMP_FRAMES\n',
     '    return (st.get("data_frames_judged") or 0) >= STAMP_FRAMES\n'),
    ("baseline: the gate ignores the frame count",
     '    return st.get("state") != "pending" and (st.get("data_frames_judged") or 0) >= STAMP_FRAMES\n',
     '    return st.get("state") != "pending"\n'),
    ("baseline: no minimum", "        if el >= BASELINE_MIN_S and stamp_gate_open(st):\n",
     "        if stamp_gate_open(st):\n"),
    ("baseline: the bound passed silently, as ok", "            return False, round(el, 3), st\n",
     "            return True, round(el, 3), st\n"),
    ("baseline: 30 s bound", "BASELINE_MAX_S = 15.0\n", "BASELINE_MAX_S = 30.0\n"),
    ("baseline: past the bound the train still goes",
     "        raise WC.ReceiptClock(baseline_void_note(st, waited))\n", "        pass\n"),
    ("link: CANlib still sampled on SocketCAN", "        if getattr(self, \"socketcan\", False):\n            return          # sampled by",
     "        if False:\n            return          # sampled by"),
    # 2026-12-17: B6 on two witnesses and err_n (judge_two; gen-inhibit reviewer, after bench run 1fe2)
    ("two: the events not grouped (every error frame an event)", "        if not out or round(t - out[-1], 9) > w_s:\n",
     "        if True:\n"),
    ("two: W 2 ms, not 200 us", "EVENT_W_S = 200e-6 ", "EVENT_W_S = 2e-3 "),
    ("two: the PCAN's status reports counted", " for d in pcan.get(\"error_detail\") or [] if d[1] != 0)",
     " for d in pcan.get(\"error_detail\") or [])"),
    ("two: the PCAN's fit not judged", "    if fit[\"void\"]:\n        return dict(out, verdict=\"INCONCLUSIVE\", why=\"%s: %s, not judged\"",
     "    if False:\n        return dict(out, verdict=\"INCONCLUSIVE\", why=\"%s: %s, not judged\""),
    ("two: no PCAN record judged on the Kvaser alone",
     "    if pcan is None:\n        return {\"verdict\": \"INCONCLUSIVE\", \"why\": \"%s: the second witness was not read\" % PCAN_NONE}\n",
     "    if pcan is None:\n        pcan = {}\n"),
    ("two: the PCAN's dead loop not read", "    if thread_void:\n        return", "    if False:\n        return"),
    ("two: the pulses judged on the Kvaser alone",
     "    j = judge_threshold([t for t in errs if t < lo] + tw[\"times\"], samples, ph, n_cmd, interval_s, window_s)",
     "    j = judge_threshold(errs, samples, ph, n_cmd, interval_s, window_s)"),
    ("two: the pulses judged on the PCAN alone",
     "    tagged = sorted([(t, \"k\") for t in ek] + [(t, \"p\") for t in ep])",
     "    tagged = sorted([(t, \"p\") for t in ep])"),
    ("two: a pulse's split at the whole interval", "        if groups and t - groups[-1][-1][0] <= interval_s / 2.0:",
     "        if groups and t - groups[-1][-1][0] <= interval_s * 1.5:"),
    ("two: two events at a witness in a pulse passed", "    if not tw[\"at_most_one_each\"]:\n", "    if False:\n"),
    ("two: both short with err_n 200 not a FAIL",
     "    if n_either < TRIP6_N and isinstance(e, int) and e >= TRIP6_N:",
     "    if False:"),
    ("two: both short FAILs whatever err_n read",
     "    if n_either < TRIP6_N and isinstance(e, int) and e >= TRIP6_N:",
     "    if n_either < TRIP6_N:"),
    ("two: a short latch of another trip read as trip 6", "    if TRIP6_TEXT not in reason:\n        return dict(j, verdict=\"FINDING\"",
     "    if False:\n        return dict(j, verdict=\"FINDING\""),
    ("two: a short latch re-sent (the short why kept)",
     "    return dict(j, short_why=SHORT_WHY,\n                why=\"trip 6 latched on a short delivery on both witnesses",
     "    return dict(j, short_why=SHORT_WHY, verdict_note=\"trip 6 latched on a short delivery on both witnesses"),
    ("two: the err_n at the latch not recorded", "        out[\"err_n_at_latch\"] = lat[1].get(\"err_n\")\n", ""),
    ("two: --judge-first's cut not applied to the PCAN",
     " and (cut is None or t < cut)])", "])"),
    ("two: err_n not sampled", "                \"err_n\", \"err_age_ms\", \"err_burst\")", "                )"),
    # 2026-12-31: a pulse that is an error for one frame's sender only (count_bounds, judge_bounds; gen-inhibit
    # reviewer, after bench run dc15)
    ("sender: every pulse the Kvaser missed taken as sender-only",
     "              if any(abs(times[k - 1] - e) <= EVENT_W_S for e in ends)]", "              if True]"),
    ("sender: a pulse the Kvaser saw taken as sender-only", "for k in tw[\"kvaser_missed\"]\n", "for k in range(1, len(times) + 1)\n"),
    ("sender: the error's type not read", "if d[1] == PCAN_FORM and len(b) >= 2", "if len(b) >= 2"),
    ("sender: the frame's direction not read", " and b[0] == PCAN_SENT and", " and"),
    ("sender: the error's place not read", " and b[1] == SEG_END_OF_FRAME:", ":"),
    ("sender: the repeat not recorded", "    sender = [[k, twice(times[k - 1])] for", "    sender = [[k, None] for"),
    ("sender: the least count not lowered", "    return {\"low\": tw[\"pulses\"] - len(sender),", "    return {\"low\": tw[\"pulses\"],"),
    ("device: the most not raised", "\"high\": tw[\"pulses\"] + len(device),", "\"high\": tw[\"pulses\"],"),
    ("device: the repeat on the Kvaser not required", "            if pair and twice(t) is not None:", "            if pair:"),
    ("device: the repeat on the PCAN not required", "            pair = end is not None and any(0 < x - end <= REPEAT_S for x in rx)\n",
     "            pair = end is not None\n"),
    ("device: a frame's end 0.15 ms off taken", "DEVICE_END_S = 40e-6 ", "DEVICE_END_S = 150e-6 "),
    ("device: a repeat 0.4 ms later taken", "REPEAT_S = 300e-6 ", "REPEAT_S = 500e-6 "),
    ("device: a repeat 30 ms from the pulse taken", "REPEAT_SLACK_S = 0.015 ", "REPEAT_SLACK_S = 0.045 "),
    ("device: a repeat by its id only", "        if (i, h) in last and t - last[(i, h)] <= REPEAT_S:",
     "        h = \"\"\n        if (i, h) in last and t - last[(i, h)] <= REPEAT_S:"),
    ("device: a repeat by its data only", "        if (i, h) in last and t - last[(i, h)] <= REPEAT_S:",
     "        i = 0\n        if (i, h) in last and t - last[(i, h)] <= REPEAT_S:"),
    ("device: an end pulse of the train placed", "    if slots and slots[-1] == n_cmd - 1 and len(ep) > 1:",
     "    if slots and len(ep) > 1:"),
    ("bounds: never used", "    if b[\"low\"] < TRIP6_N <= b[\"high\"]:\n", "    if False:\n"),
    ("bounds: used whatever the most is", "    if b[\"low\"] < TRIP6_N <= b[\"high\"]:\n", "    if b[\"low\"] < TRIP6_N:\n"),
    ("bounds: the checks before the pulses dropped", "    if j[\"verdict\"] == \"INCONCLUSIVE\" and j[\"why\"] != SHORT_WHY:\n",
     "    if False:\n"),
    ("bounds: err_n under the least count passed", "    if peak < bounds[\"low\"]:\n", "    if False:\n"),
    ("bounds: a latch under err_n 200 passed", "    if lat is not None and lat[1][\"err_n\"] < TRIP6_N:\n", "    if False:\n"),
    ("bounds: no latch at err_n 200 passed", "        if lat is None or any(", "        if lat is not None and any("),
    ("bounds: a late latch passed", "        if lat is None or any((s.get(\"req_start\") or t) >= due for t, s in pages if t < lat[0]):",
     "        if lat is None:"),
    ("bounds: the answer time read, not the request's", "        if lat is None or any((s.get(\"req_start\") or t) >= due",
     "        if lat is None or any(t >= due"),
    ("bounds: another trip read as trip 6", "        if TRIP6_TEXT not in (lat[1].get(\"abort_reason\") or \"\"):\n"
     "            return dict(j, verdict=\"FINDING\", why=\"another trip latched: %r\" % lat[1].get(\"abort_reason\"))\n    if not pages",
     "        pass\n    if not pages"),
    ("bounds: pages with no err_n skipped", "    if not pages or any(not isinstance(s.get(\"err_n\"), int) for _t, s in pages):\n",
     "    pages = [(t, dict(s, err_n=s.get(\"err_n\") or 200)) for t, s in pages]\n    if not pages:\n"),
    ("must trip: every arm", "    out[\"must_trip\"] = b[\"low\"] >= TRIP6_N\n", "    out[\"must_trip\"] = True\n"),
    ("must trip: an arm that was not judged counts", "any(j.get(\"must_trip\") and j.get(\"verdict\") == \"PASS\" for j in js)",
     "any(j.get(\"must_trip\") for j in js)"),
    ("must trip: a failed call still asks for arms", " \\\n        and not any(j.get(\"verdict\") in (\"FAIL\", \"FINDING\") for j in js)", ""),
]


def main():
    root = os.getcwd()
    base = gi_paths.scratch("mutants-x2_jam_reset_mutants")   # the worktree's scratch/ (AGENTS.md)
    killed = errors = 0
    for i, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        d = os.path.join(base, "m%d" % i)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read()
        nl = "\r\n" if "\r\n" in src else "\n"
        if old is not None:
            o, n = old.replace("\n", nl), new.replace("\n", nl)
            if src.count(o) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (i, name, src.count(o)))
                errors += 1
                continue
        open(os.path.join(d, SRC), "w", encoding="utf-8", newline="").write(src if old is None else src.replace(o, n))
        shutil.copy(os.path.join(HERE, TEST), d)
        env = dict(os.environ, PYTHONPATH=HERE)
        r = subprocess.run([sys.executable, os.path.join(d, TEST)], cwd=root, env=env,
                           capture_output=True, text=True)
        fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]
        crashed = "Traceback" in r.stderr
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                     len(fails), ", CRASHED" if crashed else ""))
            if not ok:
                gi_paths.remove_tree(base)
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            continue
        dead = bool(fails) and not crashed      # a crash is not a kill (2026-10-16)
        killed += dead
        print("%s m%d %s  (exit %d%s%s)" % ("KILLED  " if dead else "SURVIVED", i, name, r.returncode,
                                           ", CRASHED" if crashed else "", ("; " + fails[0][:90]) if fails else ""))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
