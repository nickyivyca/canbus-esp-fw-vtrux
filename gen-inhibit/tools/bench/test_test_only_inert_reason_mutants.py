#!/usr/bin/env python3
"""Mutants of test_only_inert's page-key record and spacing (page_key_result,
REASON_FIELDS, wait_before; reviewer, 2026-10-17), and since 2026-12-13 of its probe
plan, its plain requests and the page-key probe's requests sent while live
(probe_plan, probe_http, page_sends; GI_FORCE_INHIBIT), and since 2026-12-31 of a
request's status (post_status, effect_present); test_test_only_inert.py must
fail on each BY A CHECK. A crash is not a kill, and an edit that does not apply
is an error.

    py -3.14 gen-inhibit/tools/bench/test_test_only_inert_reason_mutants.py

Run from the reverse-it root, which goes on PYTHONPATH with this folder.

The unmutated copy runs first, as the control (2026-10-30): if it fails, no mutant is
judged and the run exits 1. Until then a crashed mutant was also counted as killed.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders (harness-defects row, 2026-10-24)

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "test_only_inert.py"
TEST = "test_test_only_inert.py"

MUTANTS = [
    ("the reasons are not recorded", 'out["reasons"] = {f: p.get(f) for f in REASON_FIELDS}', 'out["reasons"] = {}'),
    ("the reasons are not read from the page", 'out["reasons"] = {f: p.get(f) for f in REASON_FIELDS}',
     'out["reasons"] = {f: None for f in REASON_FIELDS}'),
    ("arm_block is not a reason field", 'REASON_FIELDS = ("arm_block", ', 'REASON_FIELDS = ('),
    ("abort_reason is not a reason field", '"abort_reason", "abort_latched"', '"abort_latched"'),
    ("the live flag is read from the mode", 'out = {"http_status": st, "live": bool(p.get("inhibit_live")),',
     'out = {"http_status": st, "live": bool(p.get("mode")),'),
    ("a non-object page is used as one", "    if not isinstance(p, dict):\n        p = {}\n", ""),
    ("no spacing at all", "return gap_s if index > 0 else 0.0", "return 0.0"),
    ("spacing before the first switch too", "return gap_s if index > 0 else 0.0", "return gap_s"),
    # 2026-12-13 (GI_FORCE_INHIBIT, spec 6.5): the probe plan, the plain requests, and the
    # page-key probe's requests sent while live
    ("a lone http_status gets no probe", '    if "http_status" in obs:\n        return "http", {"http_status"}\n', ""),
    ("a page key never records http_status",
     ' | ({"http_status"} if page_sends(trig.get("probes", ())) else set())', ""),
    ("the page's own GET is sent as a request", "if tuple(p) != PAGE)", "if True)"),
    ("the requests are not sent while live", "statuses[path] = http(method, path)[0]", "statuses[path] = 404"),
    ("the requests' statuses are not recorded",
     '        out["http_status"] = statuses     # the table\'s own requests are', "        pass"),
    ("the plain probe sends nothing", '        st, _body = http(method, path)\n        out["http_status"][path] = st',
     '        st, _body = 404, ""\n        out["http_status"][path] = st'),
    # 2026-12-31 (bench run dc15, B19absent): a crash request's status, and a request with none
    ("a crash request's status is not read", 'r"HTTP(?: ?Error)? (\\d{3})\\b"', 'r"HTTP ?Error (\\d{3})\\b"'),
    ("a request with no status is the effect", "if any(s not in (404, None) for s in got)", "if any(s != 404 for s in got)"),
    ("a request with no status is absent", "return None if None in got else False", "return False"),
    ("no status hides another request's answer", "        if any(s not in (404, None) for s in got):\n            return True\n"
     "        return None if None in got else False",
     "        if None in got:\n            return None\n        return any(s != 404 for s in got)"),
]


def main():
    root = os.getcwd()
    base = gi_paths.scratch("mutants-inert_reason_mutants")   # the worktree's scratch/ (AGENTS.md)
    killed = errors = 0
    # the unmutated copy runs first as the control (2026-10-30): where the test cannot pass,
    # every mutant would read killed; and a crash is not a kill
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read()
        nl = "\r\n" if "\r\n" in src else "\n"
        o, w = (old or "").replace("\n", nl), (new or "").replace("\n", nl)
        if old is not None and src.count(o) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(o)))
            errors += 1
            continue
        open(os.path.join(d, SRC), "w", encoding="utf-8", newline="").write(src if old is None else src.replace(o, w))
        shutil.copy(os.path.join(HERE, TEST), d)
        r = subprocess.run([sys.executable, os.path.join(d, TEST)], cwd=root,
                           env=dict(os.environ, PYTHONPATH=HERE + os.pathsep + root),
                           capture_output=True, text=True)
        fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL ")]
        crashed = "Traceback" in r.stderr
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                       len(fails), ", CRASHED" if crashed else "",
                                                       ("; " + fails[0][:90]) if fails else ""))
            if not ok:
                gi_paths.remove_tree(base)
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
            ", CRASHED" if "Traceback" in r.stderr else "", ("; " + fails[0][:80]) if fails else ""))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
