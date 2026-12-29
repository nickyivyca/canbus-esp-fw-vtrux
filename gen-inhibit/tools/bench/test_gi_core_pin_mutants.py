#!/usr/bin/env python3
"""Mutants of gi_core_pin.py; test_gi_core_pin.py must fail on each BY A CHECK. A crash
is not a kill, and an edit that does not apply is an error.

    python3.13 -B gen-inhibit/tools/bench/test_gi_core_pin_mutants.py

Each mutant is a copy of gi_core_pin.py in the worktree's scratch/ with one edit, which
the test loads through GI_CORE_PIN_UNDER_TEST. The unmutated copy runs first, as the
control: if it fails a check, no kill counts. Gen-inhibit tester, 2026-11-25 (port step 4
item 1).
"""
import os
import shutil
import subprocess
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

SRC = "gi_core_pin.py"
TEST = "test_gi_core_pin.py"
MUTANTS = [
    ("the digest is not compared", 'if digest != pin["digest"]:', "if False:"),
    ("changed tracked files pass", "        if changed:\n", "        if False:\n"),
    # 2026-12-04 (group (b) item 6): every pin but shared/tools through the pinned shared/tools.
    # The two mutants "the digest of shared/tools" and "tracked files of shared/tools" went:
    # that code now runs only for shared/tools, so they no longer change anything.
    ("check_component is not called",
     "        got = P.check_component(os.path.dirname(path), component)\n",
     "        got = dict(pin, folder=os.path.join(tools_checkout, *component.split(\"/\")))\n"),
    ("shared/tools is not checked first",
     "    tools = check(start, TOOLS)\n",
     "    tools = dict(read_pin(path, TOOLS), folder=os.path.join(\n"
     "        checkout_of(read_pin(path, TOOLS)[\"tag\"], start, TOOLS)[0], \"shared\", \"tools\"))\n"),
    ("the manifest is not compared", '        if version != pin["tag"]:', "        if False:"),
    ("every PAIRED component compared with vtrux/twai_port",
     "    dep = PAIRED.get(component)\n", "    dep = \"vtrux/twai_port\" if component in PAIRED else None\n"),
    ("shared/bench compared with the manifest too",
     "    dep = PAIRED.get(component)\n", "    dep = PAIRED.get(component, \"vtrux/diag\")\n"),
    ("the manifest's inline form is not read", "        if m.group(2):\n            return m.group(2)",
     "        if False:\n            return m.group(2)"),
    ("the new components are not checked by this file",
     "COMPONENTS = (COMPONENT, \"shared/twai_port\", TOOLS, \"shared/can_port\", \"shared/boards/wican_v3\",\n"
     "              \"shared/boards/wican_pro\", \"shared/wican\", \"shared/diag\", \"shared/web_ota\",\n"
     "              \"shared/state_copy\", MODELS)",
     "COMPONENTS = (COMPONENT, \"shared/twai_port\", TOOLS, MODELS)"),
    # 2026-12-29 (the port to the WiCAN Pro): that board and shared/state_copy
    ("shared/boards/wican_pro is not checked by this file",
     "              \"shared/boards/wican_pro\", \"shared/wican\",", "              \"shared/wican\","),
    ("shared/boards/wican_pro is not paired with the manifest",
     " \"shared/boards/wican_pro\": \"vtrux/wican_pro\",\n", "\n"),
    ("shared/state_copy is not checked by this file",
     "              \"shared/state_copy\", MODELS)", "              MODELS)"),
    ("shared/state_copy is paired with another dependency",
     "\"shared/state_copy\": \"vtrux/state_copy\"}", "\"shared/state_copy\": \"vtrux/diag\"}"),
    # 2026-12-04: shared/web_ota (the web_ota move). The second is killed only where the
    # pinned tag has shared/web_ota (test_gi_core_pin's made-up project case).
    ("shared/web_ota is not checked by this file",
     "\"shared/diag\", \"shared/web_ota\",\n", "\"shared/diag\",\n"),
    ("shared/web_ota is not paired with the manifest",
     "\"shared/web_ota\": \"vtrux/web_ota\", ", ""),
    # 2026-12-04: shared/can_port (its pin entry on gen-inhibit/main 06fb3c7c)
    ("shared/can_port is not checked by this file",
     "TOOLS, \"shared/can_port\", \"shared/boards/wican_v3\",", "TOOLS, \"shared/boards/wican_v3\","),
    ("shared/can_port is not paired with the manifest",
     "\"shared/can_port\": \"vtrux/can_port\",\n", "\n"),
    # 2026-12-02 (batch items 1 and 4): shared/twai_port
    ("the digest of shared/bench for every component",
     'P.git_digest(checkout, pin["commit"], component)', 'P.git_digest(checkout, pin["commit"], COMPONENT)'),
    ("tracked files of shared/bench for every component",
     'P.tracked_differences(checkout, pin["commit"], component)',
     'P.tracked_differences(checkout, pin["commit"], COMPONENT)'),
    ("stray files of shared/bench for every component",
     'P.untracked_files(checkout, pin["commit"], component)', 'P.untracked_files(checkout, pin["commit"], COMPONENT)'),
    ("the shared/bench entry read for every component", "    pin = data.get(component) if isinstance(data, dict) else None",
     "    pin = data.get(COMPONENT) if isinstance(data, dict) else None"),
    ("any component name taken", "    if component not in COMPONENTS:\n        raise Refused(\"%r is not a component this file checks (%s)\" % (component, \", \".join(COMPONENTS)))\n    try:",
     "    try:"),
    ("entry's digest of shared/bench", "        digest = P.git_digest(checkout, head, component)",
     "        digest = P.git_digest(checkout, head, COMPONENT)"),
    ("a foreign analysis module is kept",
     "        if got is None or not _same(got, folder):\n            raise Refused(\"%s is already imported from %s,"
     " not from the pinned %s\"\n                          % (name,",
     "        if False:\n            raise Refused(\"%s is already imported from %s,"
     " not from the pinned %s\"\n                          % (name,"),
    ("probe_analysis goes last on sys.path",
     "        sys.path.insert(0, folder)\n    return folder\n\n\ndef use_tools(",
     "        sys.path.append(folder)\n    return folder\n\n\ndef use_tools("),
    # 2026-12-03 (group (b) item 4): shared/tools for the harness
    ("shared/tools goes last on sys.path",
     "        sys.path.insert(0, folder)\n    return folder\n\n\ndef use_models(",
     "        sys.path.append(folder)\n    return folder\n\n\ndef use_models("),
    # 2026-12-28 (item 2a): shared/models for the harness
    ("shared/models/python goes last on sys.path",
     "        sys.path.insert(0, folder)\n    return folder\n\n\ndef entry(",
     "        sys.path.append(folder)\n    return folder\n\n\ndef entry("),
    ("a foreign vtrux_models is kept",
     "        if got is None or not _same(got, folder):\n            raise Refused(\"%s is already imported from %s,"
     " not from the pinned %s\"\n                          % (MODELS_PACKAGE,",
     "        if False:\n            raise Refused(\"%s is already imported from %s,"
     " not from the pinned %s\"\n                          % (MODELS_PACKAGE,"),
    ("use_models checks shared/bench", '    folder = os.path.join(check(start, MODELS)["folder"], MODELS_DIR)',
     '    folder = os.path.join(check(start)["folder"], MODELS_DIR)'),
    ("use_models puts shared/models itself on sys.path, not its python/",
     '    folder = os.path.join(check(start, MODELS)["folder"], MODELS_DIR)',
     '    folder = check(start, MODELS)["folder"]'),
    ("a pinned shared/models without the package passes",
     "    if not os.path.isfile(os.path.join(folder, MODELS_PACKAGE, \"__init__.py\")):\n",
     "    if False:\n"),
    ("shared/models is not a component this file checks",
     '              "shared/state_copy", MODELS)', '              "shared/state_copy")'),
    ("a foreign shared/tools package is kept",
     "        if got is None or not _same(got, folder):\n            raise Refused(\"shared/tools' package",
     "        if False:\n            raise Refused(\"shared/tools' package"),
    ("use_tools checks shared/bench", '    folder = check(start, TOOLS)["folder"]', '    folder = check(start)["folder"]'),
    ("use_tools looks for its packages one folder too high",
     "        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None\n"
     "        if got is None or not _same(got, folder):\n            raise Refused(\"shared/tools' package",
     "        got = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(f)))) if f else None\n"
     "        if got is None or not _same(got, folder):\n            raise Refused(\"shared/tools' package"),
    ("stray and staged files pass", "        if extra:\n", "        if False:\n"),
    ("HEAD is not compared", '    if head != pin["commit"]:\n', "    if False:\n"),
    ("a missing tag passes", "    if tagged is None:\n", "    if False:\n"),
    ("the checker is read from the disk",
     '        rc, src, err = _git(checkout, "show", "%s:%s" % (commit, path))',
     '        rc, src, err = 0, open(os.path.join(checkout, *path.split("/")), "rb").read(), ""'),
    ("the pinned folder goes last on sys.path", "        sys.path.insert(0, folder)\n    return folder\n\n\ndef use_probe_analysis(",
     "        sys.path.append(folder)\n    return folder\n\n\ndef use_probe_analysis("),
    ("a foreign vtrux_bench is kept", "        if got is None or not _same(got, folder):\n            raise Refused(\"vtrux_bench is already",
     "        if False:\n            raise Refused(\"vtrux_bench is already"),
    ("a commit id passes as the tag", "    if _LOOKS_LIKE_COMMIT.match(tag):", "    if False:"),
    ("the digest's case is not checked", "_DIGEST = re.compile(r\"^[0-9a-f]{64}$\")",
     "_DIGEST = re.compile(r\"^[0-9a-fA-F]{64}$\")"),
    ("the create commands leave the checkout writable",
     "            '    chmod -R a-w \"%s\"' % (top, tag, tag, os.path.join(checkout, \"shared\")))",
     "            '' % (top, tag, tag))"),
    ("module runs any module", '    if name != "vtrux_bench" and not name.startswith("vtrux_bench."):', "    if False:"),
]


def main():
    base = gi_paths.scratch("mutants-gi_core_pin")
    src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read()
    killed = errors = 0
    control_ok = False
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, SRC), "w", encoding="utf-8", newline="") as f:
            f.write(src if old is None else src.replace(old, new))
        env = dict(os.environ, GI_CORE_PIN_UNDER_TEST=os.path.join(d, SRC))
        env.pop("PYTHONPATH", None)
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, TEST)], env=env, capture_output=True,
                           text=True, timeout=600)
        fl = [l for l in r.stdout.splitlines() if l.startswith("FAIL ")]
        crash = "Traceback" in r.stderr
        if old is None:
            control_ok = r.returncode == 0 and not fl and not crash
            print("%s m0 %s  (exit %d, %d FAIL%s)" % ("PASS    " if control_ok else "FAILED  ", name,
                                                     r.returncode, len(fl), ", CRASHED" if crash else ""))
            if not control_ok:
                print(r.stdout[-1500:] + r.stderr[-1500:])
                break
            continue
        dead = bool(fl)
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % ("KILLED  " if dead else "SURVIVED", n, name, r.returncode,
                                                   len(fl), ", CRASHED" if crash and not dead else "",
                                                   ("; " + fl[0][:110]) if fl else ""))
        sys.stdout.flush()
        shutil.rmtree(d)
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if control_ok and killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
