#!/usr/bin/env python3
"""state_copy's tests must fail on a broken state copy (README.md, "The can-fail").

Builds the cases and the stress run on the tester's own state copy, copy_standin.c. As
written it must pass all of them. Then each form in BROKEN breaks one rule of SPEC.md, and
the run passes only if each is caught: by a case, with exit 1 and a FAIL line, or, for the
forms in STRESS, by the stress run, with a FAIL line or a ThreadSanitizer report.

    python3 shared/state_copy/test/standins.py [--cc gcc] [--out DIR]

DIR is made, and removed when the run ends. It must not exist.
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))

# the form, and one case that must catch it (others may too)
BROKEN = [
    ("one byte too many", "sizes"),
    ("busy writes the buffer", "busy"),
    ("busy waits its turn", "busy"),
    ("a late copy does not make it busy", "late"),
    ("a late copy taken", "late"),
    ("a copy taken half written", "half_written"),
    ("done before the copy", "half_written"),
    ("no withdrawal", "never_answers"),
    ("the request left posted", "withdrawn"),
    ("no answer writes the buffer", "timeout"),
    ("busy at the timeout", "timeout"),
    ("the wake before the request", "wake"),
    ("no wake", "wake"),
    ("a wake at each look", "wake"),
    ("does not sleep", "timeout"),
    ("looks every ten ticks", "timeout"),
    ("the tick count's wrap", "timeout"),
    ("half the time", "timeout"),
    ("a copy with no request", "no_request"),
    ("the same request served again", "no_request"),
    ("two copies for one request", "no_request"),
    ("the clock read with no request", "no_request"),
    ("the owner's call waits", "no_request"),
    ("serve says no copy", "copy"),
    ("the longest is the last", "times"),
    ("the last is the longest", "times"),
    ("one instance", "two_instances"),
    ("create checks nothing", "create_args"),
]
# the form, and the sanitizer build of the stress run that must catch it
STRESS = [
    ("a late copy taken", "asan"),
    ("a copy taken half written", "asan"),
    ("done not ordered", "tsan"),
]
FLAGS = {"asan": "-fsanitize=address,undefined", "tsan": "-fsanitize=thread"}


def remove_tree(path):
    """Remove path. A read-only entry is made writable and tried again; what will not go is
    printed with the reason."""
    def again(func, p, exc):
        try:
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError as e:
            print("cannot remove %s: %s" % (p, e))
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:
        shutil.rmtree(path, onerror=lambda f, p, ei: again(f, p, ei[1]))


def build(cc, out, src, san):
    exe = os.path.join(out, "%s_%s" % (os.path.splitext(src)[0], san))
    subprocess.run([cc, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-pthread",
                    "-D_POSIX_C_SOURCE=200809L", FLAGS[san], "-I" + os.path.join(HERE, "host"),
                    "-I" + os.path.join(HERE, "..", "include"), "-o", exe,
                    os.path.join(HERE, src), os.path.join(HERE, "copy_standin.c")], check=True)
    return exe


def run(cmd, broken=""):
    env = dict(os.environ, COPY_BROKEN=broken, ASAN_OPTIONS="detect_leaks=0:exitcode=99",
               UBSAN_OPTIONS="halt_on_error=1:exitcode=98", TSAN_OPTIONS="exitcode=66:halt_on_error=1")
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       errors="replace", env=env)
    return p.returncode, p.stdout


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cc", default="gcc")
    ap.add_argument("--out", default=os.path.join(ROOT, "scratch", "state_copy-standins_%d" % os.getpid()))
    ap.add_argument("--reads", default="60000")
    a = ap.parse_args()
    if os.path.lexists(a.out):
        print("%s already exists: remove it or give another --out" % a.out)
        return 2
    os.makedirs(a.out)
    try:
        return judge(a)
    finally:
        remove_tree(a.out)


def judge(a):
    ok = True
    cases = {s: build(a.cc, a.out, "test_state_copy.c", s) for s in FLAGS}
    stress = {s: build(a.cc, a.out, "stress_state_copy.c", s) for s in FLAGS}
    names = run([cases["asan"]])[1].split()
    if not names:
        print("FAIL no cases")
        ok = False
    for s in FLAGS:
        for c in names:
            rc, out = run([cases[s], c])
            if rc != 0:
                print("FAIL the stand-in as written fails %s (%s, exit %d)\n%s" % (c, s, rc, out))
                ok = False
        rc, out = run([stress[s], a.reads])
        print("as written, stress %s: exit %d: %s" % (s, rc, out.strip().split("\n")[0]))
        ok = ok and rc == 0
    for name, case in BROKEN:
        rc, out = run([cases["asan"], case], name)
        fails = [ln for ln in out.split("\n") if ln.startswith("FAIL ")]
        # One byte past the reader's buffer or the component's own may be the sanitizer's to
        # catch; every other form must be caught by a check.
        caught = (rc == 1 and fails) or (name == "one byte too many" and rc == 99)
        print("%s %s: %s" % ("CAUGHT" if caught else "MISSED (exit %d)" % rc, name, case))
        ok = ok and bool(caught)
    for name, s in STRESS:
        rc, out = run([stress[s], a.reads], name)
        caught = (rc == 1 and "FAIL " in out) or (s == "tsan" and rc == 66 and "data race" in out)
        print("%s %s: stress %s" % ("CAUGHT" if caught else "MISSED (exit %d)" % rc, name, s))
        ok = ok and caught
    print("standins: %s" % ("as written it passed everything; every broken form caught" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
