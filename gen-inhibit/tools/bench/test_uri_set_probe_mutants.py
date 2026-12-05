#!/usr/bin/env python3
"""Mutants of uri_set_probe.py; test_uri_set_probe.py must fail on each BY A CHECK.
A crash is not a kill, and an edit that does not apply is an error.

    python3.13 -B gen-inhibit/tools/bench/test_uri_set_probe_mutants.py

Each mutant is a copy of the tool in the worktree's scratch/, one edit applied, run by the
test through URI_SCRIPT. The unmutated copy runs first, as the control: if it fails, no
mutant is judged and the run exits 1. Only the test's own "FAIL test: " lines count; a
FAIL line for a crash it caught ("ran without raising") kills nothing, nor does any FAIL
line beside a traceback. Gen-inhibit tester, 2026-12-05.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  scratch/ folders

SRC = "uri_set_probe.py"
TEST = "test_uri_set_probe.py"
MUTANTS = [
    ("the first request a GET, not a DELETE",
     '    st, extra = link.head("DELETE", uri)\n', '    st, extra = link.head("GET", uri)\n'),
    ("/check_status gets a GET",
     '    if uri in NO_GET:\n        return "registered, GET not sent", detail\n', ''),
    ("the body read",
     '                return r.status, r.getheader("Content-Length")\n',
     '                return r.status, len(r.read())\n'),
    ("a GET answered 405 not read as not-GET",
     '    if st == 405:\n        return "not-GET", detail\n',
     '    if st == 404:\n        return "not-GET", detail\n'),
    ("any DELETE answer but 405 read as none",
     '    if st == 404:\n        return "none", detail\n',
     '    if st != 405:\n        return "none", detail\n'),
    ("the control not judged",
     '    if last.get(CONTROL) != "none":\n', '    if False:\n'),
    ("the control not probed",
     '    out.add(CONTROL)\n', ''),
    ("one pass enough",
     '        if len(runs) >= 2 and runs[-1]["classes"] == runs[-2]["classes"]:\n',
     '        if runs:\n'),
    ("a new boot during the passes not judged",
     '          and after["uptime_ms"] < before["uptime_ms"]):\n', '          and False):\n'),
    ("source paths kept as candidates",
     '            if (URI_RE.match(s) and not s.endswith(SKIP_SUFFIX)\n',
     '            if (URI_RE.match(s)\n'),
    ("the whole page kept",
     '                    return {f: p.get(f) for f in PAGE_FIELDS}\n',
     '                    return p\n'),
    ("compare: a URI the other did not probe not named",
     '        if u in sa and u not in cb:\n', '        if False:\n'),
    ("compare: a record not ok passes",
     '        if not r.get("ok"):\n', '        if False:\n'),
    ("compare: a record with no image passes",
     '        if not (r.get("page_before") or {}).get("elf_sha256"):\n', '        if False:\n'),
    ("desk: two methods allowed",
     '    two = {u: m for u, m in um.items() if len(m) > 1}\n',
     '    two = {u: m for u, m in um.items() if len(m) > 2}\n'),
    ("desk: comments read for the URI table",
     '        text = strip_comments(open(p, encoding="utf-8", errors="replace").read())\n        seen',
     '        text = open(p, encoding="utf-8", errors="replace").read()\n        seen'),
    ("desk: method-first initialisers missed",
     '        for rx, ui, mi in ((INIT_RE, 1, 2), (INIT_RE2, 2, 1)):\n',
     '        for rx, ui, mi in ((INIT_RE, 1, 2),):\n'),
    ("desk: braces in strings counted as blocks",
     '.read(), True)\n        current, depth = None, 0\n',
     '.read())\n        current, depth = None, 0\n'),
    ("desk: a call inside the other restart function counts",
     '            if f not in reached and (enc not in funcs or enc in reached):\n',
     '            if f not in reached:\n'),
    ("desk: unit tests and test apps read",
     'SKIP_DIRS = ("unit", "test", "tests", "test_app", "build", ".git")\n',
     'SKIP_DIRS = ("build", ".git")\n'),
    ("desk: a function's jumps to itself count as references",
     ' in line) and current != f:\n', ' in line):\n'),
    ("desk: the ELF half not judged",
     '    rec["restart"] = "reachable" if (reached or elf_reached) else "unreachable"\n',
     '    rec["restart"] = "reachable" if reached else "unreachable"\n'),
    ("desk: declarations and definitions counted as calls",
     '                if depth == 0:\n                    continue    # a declaration or the definition\'s own line\n',
     ''),
]


def main():
    base = gi_paths.scratch("mutants-uri_set_probe")
    src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read().replace("\r\n", "\n")
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        path = os.path.join(d, SRC)
        open(path, "w", encoding="utf-8", newline="").write(src if old is None else src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, TEST)], capture_output=True, text=True,
                           env=dict(os.environ, URI_SCRIPT=path))
        fails = [l.strip() for l in r.stdout.splitlines() if l.startswith("FAIL test: ")]
        crashed = "Traceback" in r.stderr or "ran without raising" in r.stdout
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                       len(fails), ", CRASHED" if crashed else "",
                                                       ("; " + fails[0][:100]) if fails else ""))
            if not ok:
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            continue
        dead = (bool(fails) and not all("ran without raising" in f for f in fails)
                and "Traceback" not in r.stderr)
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
            ", CRASHED" if crashed else "", ("; " + fails[0][:100]) if fails else ""))
    print("\n%d of %d killed, %d errors" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
