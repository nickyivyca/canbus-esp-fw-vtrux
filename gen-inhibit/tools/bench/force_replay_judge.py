#!/usr/bin/env python3
"""Judges the force-inhibit bench replay (spec 12.4 "force-inhibit", the bench half; spec 6.5).

    python3.13 -B force_replay_judge.py <e4 run>.json [--arm idle] [--out <judge>.json]

Gen-inhibit tester, 2026-12-13. The run is e4_device_calibration.py --force-on-key on the
forceinh image, replaying the night-1 M-mode start (night1 slice, 0x7F0-0x7FF dropped). The row
(gen-inhibit/main 5943d7f6): "The witness shows the device's 0x051 continuing through
shift_lever_pos 4 with 0x7F1 reading disable_reason 0, then trip 4 latching: the first VCM 0x051
the device does not answer is the first or second VCM 0x051 after t300 + 0.3 s, where t300 is the
first 0x054 of the first run at 300 rpm or more that holds for 0.3 s (a reading below 300 rpm
restarts trip 4's 0.3 s); every VCM 0x051 before that is answered, and no device 0x051 comes after
it." The reviewer's order for the run (2026-12-13): arm INHIBIT before the replay, turn force on
only after the page reads key_on and before the slice's first shift_lever_pos 4, and record the
force request's time and reply.

WHICH 0x051 IS WHOSE: provenance_classifier (queue order), as every e4 judge: vcm_times are the
replayed commands on the witness, device_answers each device 0x051 with the command it answers.
Signals by cantools: shift_lever_pos (0x639) from vtrux-powertrain-experimental.dbc, GENE_RotSpd
(0x054) from epri-pt-bus.dbc, 0x7F1 and 0x7F8 from this repo's diag DBC, read from git at HEAD
by gi_diag.
Source frames are placed on the witness clock by the classifier's replayed_wire_times.

VERDICT
  VOID  the arm's own void reasons (provenance_classifier.rejudge's arm_void); the classification
        unresolved; the force request not sent, not answered 200, or its reply at or after the
        slice's first shift_lever_pos 4 (on the replay's clock: post_s against the source offset);
        no first shift 4 or no 0.3 s run at 300 rpm in the slice; the device not answering the
        last VCM 0x051 before shift 4 (never live, nothing to judge)
  FAIL  force answered 200 but the page after read force_inhibit not 1; a VCM 0x051 unanswered
        from the first shift 4 up to t300 + 0.3 s; no unanswered VCM 0x051 after it; the first
        unanswered one not the first or second after t300 + 0.3 s; a device 0x051 after it; a
        0x7F1 from the first shift 4 to the first unanswered with disable_reason not 0, or with
        shift_pos 4 and bit5 (inhibit_live) clear; no 0x7F1 with shift_pos 4 in that span; a
        0x7F8 after the first unanswered with diag_abort_reason not 5 (engine_turning)
  PASS  none of those
Exit 0 PASS, 1 FAIL, 2 VOID or refused.
"""
import argparse
import json
import os
import sys

import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CMD_ID = 0x051
SHIFT_ID = 0x639
RPM_ID = 0x054
STATUS_ID = 0x7F1
STATUS2_ID = 0x7F8
TRIP4_RPM = 300
TRIP4_HOLD_S = 0.3
MAX_PLACE = 2               # the first unanswered: the first or second VCM 0x051 after t300 + 0.3 s
ENGINE_TURNING = 5


def dbcs():
    import cantools
    pt = cantools.database.load_file(gi_paths.vehicle_dbc("vtrux-powertrain-experimental.dbc"),
                                     strict=False)
    epri = cantools.database.load_file(gi_paths.vehicle_dbc("epri-pt-bus.dbc"), strict=False)
    # The diag DBC from git, never a working tree (gi_diag; the decode rework, 2026-10-25):
    # HEAD's schema. Until 2026-12-15 this read the working tree's file, which
    # test_gi_diag.py check 7 flagged.
    import gi_diag
    diag = gi_diag.schemas_for().head().db
    return pt, epri, diag


def trip4_start(rpm):
    """rpm: [(wire t, GENE_RotSpd)] in order. The first reading of the first run at TRIP4_RPM or
    more that holds TRIP4_HOLD_S (a reading at or after start + TRIP4_HOLD_S still in the run),
    and every run before it, as [start, last, max]; (None, runs) if there is none."""
    runs, start, mx = [], None, None
    for k, (t, v) in enumerate(rpm):
        if v >= TRIP4_RPM:
            if start is None:
                start, mx = k, v
            mx = max(mx, v)
            if t - rpm[start][0] >= TRIP4_HOLD_S:
                return rpm[start][0], runs
        elif start is not None:
            runs.append([round(rpm[start][0], 6), round(rpm[k - 1][0], 6), mx])
            start = None
    return None, runs


def judge(src, wire, res, force, arm_void, decoders):
    """src: the replayed slice [(offset s, id, data)]; wire: the witness [(t, id, data)];
    res: provenance_classifier.classify(..., keep_frames=True); force: the arm's force_on
    record; arm_void: void reasons. Returns (verdict, facts, reasons)."""
    pt, epri, diag = decoders
    facts, fail, void = {}, [], list(arm_void or [])
    if res.get("unresolved"):
        void += ["provenance unresolved: %s" % r for r in res["unresolved"]]
    wt = res.get("replayed_wire_times") or []

    def on_wire(k):
        return wt[k] if k < len(wt) else None

    s4 = next((k for k, (_t, i, d) in enumerate(src) if i == SHIFT_ID
               and pt.decode_message(SHIFT_ID, d, decode_choices=False)["shift_lever_pos"] == 4), None)
    rpm = [(on_wire(k), epri.decode_message(RPM_ID, d, decode_choices=False)["GENE_RotSpd"])
           for k, (_t, i, d) in enumerate(src) if i == RPM_ID and on_wire(k) is not None]
    t300, early = trip4_start(rpm)
    facts["shift4_src_s"] = None if s4 is None else round(src[s4][0], 6)
    facts["shift4_wire"] = None if s4 is None else on_wire(s4)
    facts["t300_wire"] = t300
    facts["runs_before_t300"] = early
    if s4 is None or facts["shift4_wire"] is None:
        void.append("no shift_lever_pos 4 in the slice on the witness")
    if t300 is None:
        void.append("no run at %d rpm or more that holds %.1f s in the slice" % (TRIP4_RPM, TRIP4_HOLD_S))

    # the force request, on the replay's clock against the source's offset of the first shift 4
    f = force or {}
    facts["force"] = {k: f.get(k) for k in ("outcome", "key_read_s", "post_s", "post_http",
                                             "post_body", "after", "deadline_s")}
    if f.get("outcome") != "posted" or not f.get("post_s"):
        void.append("the force request was not sent: %s" % (f.get("outcome"),))
    elif f.get("post_http") != 200:
        void.append("the force request was answered HTTP %s, not 200" % (f.get("post_http"),))
    else:
        if s4 is not None and f["post_s"][1] >= src[s4][0]:
            void.append("the force reply came at %.3f s, not before the first shift 4 at %.3f s"
                        % (f["post_s"][1], src[s4][0]))
        after = f.get("after") or []
        if len(after) < 3 or after[1] != 200:
            void.append("no page read after the force request")
        elif after[2] != 1:
            fail.append("force answered 200, but the page after read force_inhibit %r" % (after[2],))
    if void:
        return "VOID", facts, void

    vcm = sorted(res.get("vcm_times") or [])
    answered = {a for _t, a, _d in (res.get("device_answers") or []) if a is not None}
    dev = sorted(res.get("device_times") or [])
    t4 = facts["shift4_wire"]
    before = [v for v in vcm if v < t4]
    facts["last_vcm_before_shift4_answered"] = bool(before) and before[-1] in answered
    if not facts["last_vcm_before_shift4_answered"]:
        return "VOID", facts, ["the device did not answer the last VCM 0x051 before shift 4: not live"]

    from_s4 = [v for v in vcm if v >= t4]
    first_un = next((v for v in from_s4 if v not in answered), None)
    edge = t300 + TRIP4_HOLD_S
    after_edge = [v for v in vcm if v >= edge]
    facts["edge_wire"] = round(edge, 6)
    facts["vcm_after_edge"] = after_edge[:4]
    facts["first_unanswered"] = first_un
    facts["answered_from_shift4"] = sum(1 for v in from_s4 if first_un is None or v < first_un)
    if first_un is None:
        fail.append("every VCM 0x051 from shift 4 to the end was answered: trip 4 never stood down")
    else:
        # its place among the VCM 0x051 at or after the edge: 1 is the first; 0 is before the edge
        place = sum(1 for v in after_edge if v <= first_un)
        facts["first_unanswered_place"] = place
        facts["first_unanswered_after_t300_s"] = round(first_un - t300, 6)
        if first_un < edge:
            fail.append("the first unanswered VCM 0x051 at %.6f is %.1f ms before t300 + 0.3 s"
                        % (first_un, (edge - first_un) * 1e3))
        elif place > MAX_PLACE:
            fail.append("the first unanswered VCM 0x051 is number %s after t300 + 0.3 s (want 1 or 2)"
                        % place)
        late = [t for t in dev if t > first_un]
        facts["device_0x051_after_first_unanswered"] = len(late)
        if late:
            fail.append("%d device 0x051 after the first unanswered VCM 0x051, the first at %.6f"
                        % (len(late), late[0]))

    # 0x7F1 through shift 4, up to the first unanswered (or the end)
    end = first_un if first_un is not None else float("inf")
    st = []
    for t, i, d in wire:
        if i == STATUS_ID and t4 <= t < end:
            m = diag.decode_message(STATUS_ID, d, decode_choices=False)
            st.append([round(t, 6), int(m["diag_flags"]), int(m["diag_disable_reason"]),
                       int(m["diag_shift_pos"])])
    facts["status_0x7F1_through_shift4"] = st
    s4_pages = [p for p in st if p[3] == 4]
    if not s4_pages:
        fail.append("no 0x7F1 with shift_pos 4 between the first shift 4 and the first unanswered")
    bad_dr = [p for p in st if p[2] != 0]
    if bad_dr:
        fail.append("0x7F1 with disable_reason %d at %.6f" % (bad_dr[0][2], bad_dr[0][0]))
    not_live = [p for p in s4_pages if not p[1] & 0x20]
    if not_live:
        fail.append("0x7F1 with shift_pos 4 and inhibit_live clear at %.6f (flags 0x%02X)"
                    % (not_live[0][0], not_live[0][1]))
    if first_un is not None:
        st2 = [(t, int(diag.decode_message(STATUS2_ID, d, decode_choices=False)["diag_abort_reason"]))
               for t, i, d in wire if i == STATUS2_ID and t > first_un]
        facts["first_0x7F8_after"] = [round(st2[0][0], 6), st2[0][1]] if st2 else None
        if st2 and st2[0][1] != ENGINE_TURNING:
            fail.append("the first 0x7F8 after the first unanswered reads diag_abort_reason %d (want %d)"
                        % (st2[0][1], ENGINE_TURNING))
    return ("FAIL" if fail else "PASS"), facts, fail


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--arm", default="idle")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    import provenance_classifier as P
    import e4_device_calibration as E
    d = json.load(open(args.run, encoding="utf-8"))
    if args.arm not in d.get("arms", {}):
        print("REFUSED: no arm %r in %s" % (args.arm, args.run))
        return 2
    a = d["arms"][args.arm]
    res = P.rejudge(args.run, args.arm, keep_frames=True)
    E.CAPTURE = P.gi_paths.runs(d["capture"]) if not os.path.isabs(d["capture"]) else d["capture"]
    if not os.path.exists(E.CAPTURE):
        E.CAPTURE = gi_paths.data_dir(d["capture"])
    E.WINDOW_START = d["window_start"]
    src = [(t, i, dat) for t, i, dat, _x in E.load_window(d["seconds"])]
    wit = a.get("witness_raw")
    wire = P.read_witness(os.path.join(os.path.dirname(os.path.abspath(args.run)), os.path.basename(wit))
                          if wit else args.run[:-5] + "_%s_witness.log.gz" % args.arm)
    verdict, facts, reasons = judge(src, wire, res, a.get("force_on"), res.get("arm_void"), dbcs())
    out = {"run": os.path.basename(args.run), "arm": args.arm, "verdict": verdict, "reasons": reasons,
           "facts": facts, "capture": d.get("capture"),
           "provenance": {k: res.get(k) for k in ("verdict", "replayed_frames", "replayed_found",
                                                  "device_frames", "unresolved")}}
    path = args.out or args.run[:-5] + "_%s_force_judge.json" % args.arm
    with open(path, "w") as fh:
        json.dump(out, fh, indent=1)
    print("force replay %s: %s" % (args.arm, verdict))
    for r in reasons:
        print("  - %s" % r)
    for k in ("shift4_src_s", "t300_wire", "edge_wire", "first_unanswered", "first_unanswered_place",
              "first_unanswered_after_t300_s", "device_0x051_after_first_unanswered", "first_0x7F8_after"):
        print("  %s: %s" % (k, facts.get(k)))
    print("wrote %s" % path)
    return {"PASS": 0, "FAIL": 1}.get(verdict, 2)


if __name__ == "__main__":
    sys.exit(main())
