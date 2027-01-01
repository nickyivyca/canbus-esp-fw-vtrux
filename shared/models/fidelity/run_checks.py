"""Run every check of the models from one commit, and keep the outputs.

    python3.13 -B shared/models/fidelity/run_checks.py --out FOLDER
        [--jobs N] [--only NAME ...]

It refuses a worktree with changes, so every result belongs to the commit it
prints. FOLDER must not exist. It gets one <name>.txt per check, with the
command, its output and its exit code, and summary.txt. A model's doc cites
the commit and this folder.

It needs a Python with numpy, cantools and pyarrow, and what captures.py names
to reach the CAN log archive. On madhouse-debian run it in build.slice
(AGENTS.md, "Parallel work on the shared machine"). Exit 0 when every check
exits 0, 1 when one does not, 2 refused.
"""

import argparse
import concurrent.futures
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))

F = "shared/models/fidelity/"
CHECKS = {
    "interface": ["shared/models/python/test_interface.py"],
    "interface-can-fail": ["shared/models/python/test_interface.py", "--can-fail"],
    "gene": [F + "gene_check.py", "--can-fail"],
    "gene-tests-can-fail": [F + "test_gene.py", "--can-fail"],
    "engine": [F + "engine_check.py", "--can-fail"],
    "engine-tests-can-fail": [F + "test_engine.py", "--can-fail"],
    "genset": [F + "genset_check.py", "--can-fail"],
    "captures-can-fail": [F + "test_captures.py", "--can-fail"],
    "fits-tests-can-fail": [F + "test_fits.py", "--can-fail"],
    "fidelity-tests-can-fail": [F + "test_fidelity.py", "--can-fail"],
    "events-tests-can-fail": [F + "test_events.py", "--can-fail"],
    "fid-startup-transient": [F + "check.py", "B1"],
    "fid-stale-soc": [F + "check.py", "B2a"],
    "fid-bms-reset": [F + "check.py", "B2b"],
    "fid-hold-dither": [F + "check.py", "B3"],
    "fid-above-ceiling-start": [F + "check.py", "AC"],
    "fid-full-charge-holds": [F + "check.py", "FH"],
    "fid-charge-permission": [F + "check.py", "CP"],
    "fid-hvil-timing": [F + "check.py", "HV"],
    "fid-wake-line": [F + "check.py", "WK"],
    "fid-vcm-pages": [F + "check.py", "PG"],
    "fid-charge-done": [F + "check.py", "CD"],
    "fid-vcm-reaction": [F + "check.py", "ER"],
    "fid-evap-ceiling": [F + "check.py", "EC"],
    "fid-charger-dips": [F + "check.py", "DP"],
    "fid-charger-endings": [F + "check.py", "CE"],
    "fid-bms-periods": [F + "check.py", "BP"],
    "fid-bms-closing": [F + "check.py", "BC"],
    "fid-weakest-cell": [F + "check.py", "PK"],
    "fid-records": [F + "records.py", "--check"],
    "fid-mutations": [F + "mutations.py"],
    "fid-fit-captures": [F + "fits.py", "--check"],
    "fid-reference": [F + "reference.py", "--check"],
}


def git(*args):
    return subprocess.run(["git", "-C", ROOT] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()


def run_one(name, out):
    cmd = [sys.executable, "-B"] + CHECKS[name]
    t0 = time.monotonic()
    with open(os.path.join(out, name + ".txt"), "w", encoding="utf-8") as f:
        f.write("command: python -B %s\n\n" % " ".join(CHECKS[name]))
        f.flush()
        rc = subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL).returncode
        f.write("\nexit %d\n" % rc)
    with open(os.path.join(out, name + ".txt"), encoding="utf-8") as f:
        said = [x.strip() for x in f if x.strip()][1:-1]
    last = next((x for x in reversed(said) if x.startswith("RESULT")),
                said[-1] if said else "no output")
    return name, rc, time.monotonic() - t0, last


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", action="append", choices=sorted(CHECKS))
    a = ap.parse_args()
    dirty = git("status", "--porcelain")
    if dirty:
        print("REFUSED: the worktree has changes:\n" + dirty)
        return 2
    if os.path.exists(a.out):
        print("REFUSED: %s exists" % a.out)
        return 2
    r = subprocess.run([sys.executable, "-B", F + "captures.py", "--install"],
                       cwd=ROOT, stdin=subprocess.DEVNULL)
    if r.returncode:
        return 2
    os.makedirs(a.out)
    names = a.only or list(CHECKS)
    lines = ["commit %s" % git("rev-parse", "HEAD"),
             "start %s" % time.strftime("%Y-%m-%d %H:%M:%S %z")]
    print("\n".join(lines), flush=True)
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        for r in concurrent.futures.as_completed(
                [pool.submit(run_one, n, a.out) for n in names]):
            name, rc, s, last = r.result()
            bad += rc != 0
            lines.append("%s  %s: exit %d, %.0f s: %s"
                         % ("ok  " if rc == 0 else "FAIL", name, rc, s, last))
            print(lines[-1], flush=True)
    # what ran is what the commit holds
    if git("status", "--porcelain") or git("rev-parse", "HEAD") not in lines[0]:
        bad += 1
        lines.append("FAIL  the worktree changed during the run")
        print(lines[-1])
    lines.append("RESULT: %d of %d checks exit 0" % (len(names) - bad, len(names)))
    print(lines[-1])
    with open(os.path.join(a.out, "summary.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
