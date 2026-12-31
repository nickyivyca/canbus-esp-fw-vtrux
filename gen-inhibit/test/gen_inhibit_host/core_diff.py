#!/usr/bin/env python3
"""The old core against the core under test, side by side, compared after each call.

Gen-inhibit tester, 2026-12-28: the gen-inhibit reviewer's job of 2026-12-28 for the
intercept-layer split (user, 2026-12-28: no change of behaviour). The goldens pin what
host_runner prints; this pins everything the core gives, and its whole state.

    make && python3.13 -B core_diff.py [--ref COMMIT] [--core DIR] [--scn-dir DIR]
                                       [--seeds N] [--only scenarios|captures|fuzz]
    python3.13 -B core_diff.py --mutants [--only-mutant A,B] [--jobs N]
    python3.13 -B core_diff.py --selftest

HOW. The old core is the core's files at REF, taken from git and built into a shared object
that shows one symbol. REF is 1224d067 since 2026-12-31, the last commit before spec 3.4's
modules, which change no behaviour of the inhibit. Before it, REF was d4f205fd (the first
trip's reason stays; spec 7, Q148), and first 53a40d85, the last commit before the split. The core under test (firmware/main, or DIR) is linked into
host_runner and into core_diff_fuzz, and each call of its public functions goes through
core_diff_twin.c, which makes the same call on the old core and compares: the frames, the
events, the return value, and every field of the state (live, arm_block, latches and
reasons, counters, histograms, stamps). The first difference ends the run.

THE INPUTS
  scenarios  every scenario of the golden suite (scenarios/; make_scenarios.py and
             replay_stimulus_delta.py --regen make them)
  captures   the windows of truck night 1 that night1_spec_check.py replays (arms, trip 3,
             key cycles, an M-mode start; 920 s, each in both modes), with that night's bus
             errors, in INHIBIT and in PASSIVE. --scn-dir keeps the emitted windows
  fuzz       core_diff_fuzz.c: random calls in random order and at random times, SEEDS
             seeds, for the plain build and for the force-inhibit build (GI_FORCE_INHIBIT=1)

WHAT A PASS NEEDS. No difference; and the fuzz must have reached every mode, arm_block,
abort reason, disable code, kind of frame and event that WANT names, for each build. A run
that reached nothing shows nothing. The lists of functions and of state fields in
core_diff.h are compared with both cores' headers: a function or a field missing there is an
error, so a new one cannot go uncompared. One exception, since the core is one file per
layer (cc27655b): a function that a layer's header declares for the other layers may be
missing, as long as no file of firmware/main outside the core calls it.

THE OTHER MODULE (2026-12-31). Every build here is an image with the inhibit alone. What a
header has only for an image with the engine monitor (OFF names the switches) is not in these
builds and is not compared; core_diff_side.c refuses a build in which a switch is not 0. A
frame's port, ext and owner (spec 3.4), which the old core has not, must all be 0.

WHAT IT DOES NOT SHOW. That either core is right: a rule wrong in both is equal in both.
gen_inhibit.c, gi_sched.c and the hardware are not here; the shims and the bench have them.

--mutants is its can-fail: each one-edit mutant of the core that the implementor's
../gen_inhibit_shim/mutate.py and the tester's tables hold, applied to a copy of the core
under test. Each must be seen as a difference (or refused: a type of another size), but for
EQUAL below, which gives for each why the core's public functions cannot show it; one of
those that is seen is an error too. A mutant that is not seen and of which the compiler makes the
same code, in both builds, is a fault of another image (the engine monitor's): it is named NOT
HERE and counted, and the shim's own tests must catch it.

--rule first-reason, with a --ref from before spec 7's "the first trip's reason stays until
its latch is cleared" (user, 2026-12-28, Q148; d4f205fd): the reason is the one thing that
must then differ, and by exactly that rule. core_diff_twin.c says how it is held to it. The
fuzz of each build must have made the two codes differ (`ruled`), or the run shows nothing.
It works with --mutants too. `--ref 53a40d85 --rule first-reason` is how the move of REF from
53a40d85 to d4f205fd was shown to be right; without the rule that run must fail.

Exit 0: all of it held. 1: a difference, or a mutant not seen. 2: nothing judged (a build, a
missing input, a list that does not match its header).
"""
import argparse
import concurrent.futures
import importlib.util
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))
WORKTREE = os.path.dirname(PROJECT)
REF = "1224d067"
SCN = os.path.join(HERE, "scenarios")
GOLD = os.path.join(HERE, "golden")
REL_MAIN = "gen-inhibit/firmware/main"
EXIT_DIFF, EXIT_SETUP = 4, 5
FUZZ_SEEDS, FUZZ_SEQ, FUZZ_STEPS = 8, 60, 20000
FORCE = "-DGI_FORCE_INHIBIT=1"

# What the fuzz must reach, as bits (gen_inhibit_core.h's enums). Abort 14, GI_ABORT_TX_LATE,
# has a name but nothing in either core raises it: a late frame is a skip there.
WANT = {"modes": range(0, 5), "blocks": range(0, 20), "aborts": [a for a in range(0, 17) if a != 14],
        "disables": range(0, 4),
        "kinds": range(0, 3), "evkinds": range(1, 12), "selfoffs": range(0, 3)}

# Mutants of the core's files that no public function of the core can show, with why.
EQUAL = {
    "K21_soc_recovery_unlatches": "it clears the latch where a SoC reading recovers, but once a release has latched, "
                                  "the function returns before it reads one",
    "X09_respond_drops_the_history": "with the inhibit alone both conditions are gi_mode_decides(st->mode): it is the "
                                     "inhibit's own records_errors(), and false in OFF",
}


class Refused(Exception):
    pass


def load(name, *rel):
    p = os.path.join(PROJECT, *rel)
    sys.path.insert(0, os.path.dirname(p))
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DH = load("gi_diag_host", "test", "diag_host", "diag_host.py")
# The core's files, before and after the split's last step (whichever of them are there).
CORE_FILES = DH.CORE_C + DH.CORE_H + ("gi_diag_table.c", "gi_diag_table.h")


# ------------------------------------------------------------------ the two cores

def git(*a):
    r = subprocess.run(["git", "-C", WORKTREE] + list(a), capture_output=True, text=True)
    if r.returncode:
        raise Refused("git %s: %s" % (" ".join(a[:2]), r.stderr.strip()[:200]))
    return r.stdout


def old_core(ref, dst):
    """REF's core files in dst."""
    names = [os.path.basename(p) for p in git("ls-tree", "--name-only", ref, REL_MAIN + "/").split()]
    os.makedirs(dst)
    for n in CORE_FILES:
        if n in names:
            with open(os.path.join(dst, n), "w", encoding="utf-8", newline="") as f:
                f.write(git("show", "%s:%s/%s" % (ref, REL_MAIN, n)))
    return dst


def copy_core(src, dst):
    os.makedirs(dst)
    for n in CORE_FILES:
        if os.path.isfile(os.path.join(src, n)):
            shutil.copy2(os.path.join(src, n), dst)
    return dst


def cc(args, out):
    r = subprocess.run([os.environ.get("CC", "gcc"), "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-o", out] + args,
                       capture_output=True, text=True, cwd=HERE)
    if r.returncode:
        raise Refused("build of %s failed:\n%s" % (os.path.basename(out), r.stderr[-3000:]))
    return out


def twin_wraps():
    """The functions core_diff_twin.c stands in for."""
    with open(os.path.join(HERE, "core_diff_twin.c"), encoding="utf-8") as f:
        s = f.read()
    return sorted(set(re.findall(r"\b__wrap_(gi_\w+)\(", s)) | set(re.findall(r"^W_[A-Z]+\((gi_\w+)", s, re.M)))


def build_old(coredir, out, extra=()):
    return cc(["-shared", "-fPIC", "-fvisibility=hidden", "-Wl,-Bsymbolic", os.path.join(HERE, "core_diff_side.c")]
              + list(extra) + DH.core_args(coredir) + DH.args(table_c=os.path.join(coredir, "gi_diag_table.c")), out)


def new_args(coredir, prog, extra):
    """(every source but the core's, the core's, the other arguments) of a program on coredir."""
    every = ([os.path.join(HERE, prog), os.path.join(HERE, "core_diff_twin.c"), os.path.join(HERE, "core_diff_side.c")]
             + DH.args(wrap=prog == "host_runner.c", table_c=os.path.join(coredir, "gi_diag_table.c")))
    core = DH.core_args(coredir)
    return ([x for x in every if x.endswith(".c")], [x for x in core if x.endswith(".c")],
            list(extra) + [x for x in core + every if not x.endswith(".c")])


def build_new(coredir, out, prog, extra=(), objs=None):
    """The program on coredir's core. objs: build_objs() of a core with the same headers, so
    that only the core is compiled."""
    others, core, flags = new_args(coredir, prog, extra)
    return cc((objs or others) + core + flags + ["-Wl,--wrap=" + f for f in twin_wraps()] + ["-ldl"], out)


def build_objs(coredir, dst, prog, extra=()):
    """Every source of build_new() but the core's, compiled once."""
    others, _core, flags = new_args(coredir, prog, extra)
    os.makedirs(dst)
    return [cc(["-c", src] + [x for x in flags if not x.startswith("-Wl,")],
               os.path.join(dst, os.path.basename(src)[:-2] + ".o")) for src in others]


# --------------------------------------------------------------- are the lists whole

def strip_c(s):
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    return re.sub(r"//[^\n]*", " ", s)


# The switches that are 0 in every build of this file: the engine monitor module (spec 1 goal 2; its own
# tests have it), and from spec 3.4 on what an image with it needs. core_diff_side.c refuses a build in
# which one is not 0. So what a header has only for them is in no build here, and is not compared.
OFF = ("GI_ENGINE_MONITOR", "GM_SEVERAL", "GM_ANSWERS_BYTES")
# The files that only such an image compiles.
OFF_FILES = "gi_engmon"


def compiled(text):
    """A header's text without what `#if <one of OFF>` holds; its #else part stays."""
    out, stack = [], []                         # stack: None for another #if, else whether we are in the dead part
    for ln in text.splitlines():
        s = ln.strip()
        if re.match(r"#\s*if", s):
            m = re.match(r"#\s*if\s+(\w+)\s*(?:/\*.*)?$", s)
            stack.append(True if m and m.group(1) in OFF else None)
        elif re.match(r"#\s*else", s) and stack and stack[-1] is not None:
            stack[-1] = not stack[-1]
            continue
        elif re.match(r"#\s*elif", s) and stack and stack[-1] is not None:
            raise Refused("an #elif after #if <a switch that is 0 here>: %s" % s)
        elif re.match(r"#\s*endif", s) and stack:
            if stack.pop() is not None:
                continue
        if True not in stack:
            out.append(ln)
    return "\n".join(out)


def prototypes(header):
    """The functions a header declares (a static inline one has a body, and is not one, nor is
    a function that such a body calls)."""
    s, was = re.sub(r'extern\s+"C"\s*\{', "", re.sub(r"^\s*#.*$", "", strip_c(header), flags=re.M)), None
    while s != was:
        was, s = s, re.sub(r"\{[^{}]*\}", " @ ", s)         # innermost braces first; @ is in no declaration
    return set(re.findall(r"\b(gi_\w+)\s*\([^;{}@]*\)\s*;", s))


def struct_fields(header, name):
    s = re.sub(r"^\s*#.*$", "", strip_c(header), flags=re.M)
    m = re.search(r"typedef struct\s*(?:\w+\s*)?\{([^{}]*)\}\s*%s\s*;" % name, s)
    if not m:
        return None
    out = set()
    for decl in m.group(1).split(";"):
        decl = re.sub(r"\[[^\]]*\]", "", decl).strip()
        if decl:
            first, *rest = decl.split(",")
            out.add(first.split()[-1])
            out.update(r.strip() for r in rest)
    return out


def constants(header):
    """The names a header gives a value (not a macro with arguments, nor an include guard)."""
    return set(re.findall(r"^#define[ \t]+(GI_\w+)[ \t]+\S", strip_c(header), re.M)) - set(OFF)


def listed():
    """(functions, state fields, constants) core_diff.h names."""
    with open(os.path.join(HERE, "core_diff.h"), encoding="utf-8") as f:
        s = strip_c(f.read()).replace("\\\n", " ")
    fn = re.search(r"#define CD_FUNCS\(X\)(.*)", s).group(1)
    fl = re.search(r"#define CD_FIELDS\([^)]*\)(.*)", s).group(1)
    force = re.search(r"#define CD_FORCE\(H\) (H\(.*)", s).group(1)
    fn = fn.replace("CD_FORCE_FUNC(X)", re.search(r"#define CD_FORCE_FUNC\(X\) (X\(.*)", s).group(1))
    return (set(re.findall(r"X\((\w+)\)", fn)),
            set(re.findall(r"\b(?:CFG|TOP|S|C|H|HI|RING)\((\w+)\)", fl.replace("CD_FORCE(H)", force))),
            set(re.findall(r"X\((\w+)\)", re.search(r"#define CD_CONSTS\(X\)(.*)", s).group(1))))


LAYERS = ("gi_signals_t", "gi_inhibit_t", "gi_intercept_t")


def lists_whole(which, header, layers="", device=""):
    """The complaints about core_diff.h's lists against one core's headers. layers: the text of
    the headers but gen_inhibit_core.h; a function they declare may be unlisted if device,
    the code outside the core, does not call it."""
    funcs, fields, consts = listed()
    header, layers = compiled(header), compiled(layers)
    outside = strip_c(device)
    between = {f for f in prototypes(layers) - funcs if not re.search(r"\b%s\b" % f, outside)}
    bad = []
    if constants(header) != consts:
        bad.append("%s: constants only in the header %s, only in core_diff.h %s"
                   % (which, sorted(constants(header) - consts), sorted(consts - constants(header))))
    protos = prototypes(header) - between
    if protos != funcs:
        bad.append("%s: functions only in the header %s, only in core_diff.h %s"
                   % (which, sorted(protos - funcs), sorted(funcs - protos)))
    have = struct_fields(header, "gi_config_t") | struct_fields(header, "gi_state_t")
    for t in LAYERS:
        have |= struct_fields(header, t) or set()
    have -= {"cfg", "sig", "inh", "ic"}
    if have != fields:
        bad.append("%s: state fields only in the header %s, only in core_diff.h %s"
                   % (which, sorted(have - fields), sorted(fields - have)))
    return bad


def device_text(d):
    """The text of d's .c and .h files outside the core ("" for a folder with the core only)."""
    out = []
    for n in sorted(os.listdir(d)):
        if n.endswith((".c", ".h")) and n not in CORE_FILES and not n.startswith(OFF_FILES):
            with open(os.path.join(d, n), encoding="utf-8") as f:
                out.append(f.read())
    return "\n".join(out)


def check_lists(old, new):
    bad = []
    for which, d in (("old core", old), ("core under test", new)):
        bad += lists_whole(which, DH.core_text(d), DH.core_text(d, DH.CORE_H[1:]), device_text(d))
    return bad


# ------------------------------------------------------------------------- the runs

SUM_RE = re.compile(r"^CORE DIFF SUMMARY (.*)$", re.M)


def run(exe, old_so, stdin=None, args=()):
    """(verdict, detail, summary): SAME, DIFF, SETUP or ERROR."""
    r = subprocess.run([exe] + [str(a) for a in args], input=stdin, capture_output=True, text=True, timeout=1800,
                       env=dict(os.environ, CORE_DIFF_OLD=old_so))
    marks = [ln for ln in r.stdout.splitlines() if ln.startswith("!! CORE DIFF")]
    m = SUM_RE.search(r.stderr)
    got = dict(kv.split("=") for kv in m.group(1).split()) if m else {}
    if r.returncode == EXIT_DIFF and marks:
        return "DIFF", "; ".join(marks[:3]), got
    if r.returncode == EXIT_SETUP:
        return "SETUP", "; ".join(marks[:3]), got
    if r.returncode or marks or int(got.get("calls", 0)) == 0:
        return "ERROR", "exit %d, %s, %s" % (r.returncode, got.get("calls", "no") + " calls compared",
                                             (r.stderr or r.stdout)[-300:]), got
    return "SAME", "", got


def add(total, got):
    for k, v in got.items():
        if k in WANT:
            total[k] = total.get(k, 0) | int(v, 16)
        else:
            total[k] = total.get(k, 0) + int(v)
    return total


def show(total):
    return " ".join("%s=%s" % (k, ("%x" % v) if k in WANT else v) for k, v in total.items())


def missing(total, rule=""):
    out = ["a call where the rule %s makes the cores differ" % rule] if rule and not total.get("ruled") else []
    for k, want in WANT.items():
        gone = [b for b in want if not total.get(k, 0) >> b & 1]
        if gone:
            out.append("%s %s" % (k, gone))
    return out


def scenarios():
    names = sorted(n for n in os.listdir(SCN) if n.endswith(".scn")) if os.path.isdir(SCN) else []
    gold = sorted(n[:-6] for n in os.listdir(GOLD) if n.endswith(".trace"))
    gone = [g for g in gold if g + ".scn" not in names]
    if gone:
        raise Refused("%d of %d goldens have no scenario (make_scenarios.py, replay_stimulus_delta.py --regen): %s"
                      % (len(gone), len(gold), ", ".join(gone[:5])))
    out = []
    for n in names:
        with open(os.path.join(SCN, n), encoding="utf-8") as f:
            out.append((n[:-4], f.read()))
    return out


def captures(scn_dir):
    N1 = load("night1_spec_check", "test", "gen_inhibit_host", "night1_spec_check.py")
    os.makedirs(scn_dir, exist_ok=True)
    out = []
    for c in N1.CASES:
        try:
            path = N1.emit(c, scn_dir, None)
        except SystemExit as e:             # from_capture's way to say what is missing
            raise Refused("no window %s of the night-1 captures: %s" % (c["name"], e))
        with open(path, encoding="utf-8") as f:
            base = f.read()
        for mode, name in N1.MODES:
            out.append(("%s/%s" % (c["name"], name), N1.with_errors(base, c["errs"], mode)))
    return out


def pool(jobs, fn, items):
    with concurrent.futures.ThreadPoolExecutor(jobs) as ex:
        return list(ex.map(fn, items))


def differential(a, tmp):
    old, new = old_core(a.ref, os.path.join(tmp, "old")), a.core
    bad = check_lists(old, new)
    if bad:
        raise Refused("core_diff.h's lists are not whole:\n  " + "\n  ".join(bad))
    so = build_old(old, os.path.join(tmp, "old.so"))
    so_force = build_old(old, os.path.join(tmp, "old_force.so"), [FORCE])
    host = build_new(new, os.path.join(tmp, "host"), "host_runner.c")
    fuzz = build_new(new, os.path.join(tmp, "fuzz"), "core_diff_fuzz.c")
    fuzz_force = build_new(new, os.path.join(tmp, "fuzz_force"), "core_diff_fuzz.c", [FORCE])
    print("old core: %s; core under test: %s" % (git("rev-parse", "--short", a.ref).strip(),
                                                 os.path.relpath(new, WORKTREE)))
    worst = 0
    todo = []
    if a.only in (None, "scenarios"):
        todo.append(("scenarios", scenarios()))
    if a.only in (None, "captures"):
        todo.append(("captures", captures(a.scn_dir or os.path.join(tmp, "captures"))))
    for what, items in todo:
        total, n = {}, 0
        for (name, _s), (v, detail, got) in zip(items, pool(a.jobs, lambda it: run(host, so, it[1]), items)):
            add(total, got)
            n += v == "SAME"
            if v != "SAME":
                worst = 1
                print("[%s] %s: %s" % (v, name, detail))
        print("%s %s: %d of %d the same; %s" % ("ok  " if n == len(items) and n else "FAIL", what, n, len(items),
                                                show(total)))
        worst |= not items
    if a.only in (None, "fuzz"):
        for what, exe, lib in (("fuzz", fuzz, so), ("fuzz, force-inhibit build", fuzz_force, so_force)):
            total, n = {}, 0
            seeds = range(1, a.seeds + 1)
            for s, (v, detail, got) in zip(seeds, pool(a.jobs, lambda s: run(exe, lib, args=(s, FUZZ_SEQ, FUZZ_STEPS)),
                                                       seeds)):
                add(total, got)
                n += v == "SAME"
                if v != "SAME":
                    worst = 1
                    print("[%s] seed %d: %s" % (v, s, detail))
            gone = missing(total, a.rule)
            if gone:
                worst = 1
                print("[NOT REACHED] %s: %s" % (what, "; ".join(gone)))
            print("%s %s: %d of %d seeds the same; %s" % ("ok  " if n == a.seeds and not gone else "FAIL", what, n,
                                                          a.seeds, show(total)))
    print("SAME" if not worst else "NOT THE SAME")
    return worst


# ---------------------------------------------------------------------- the mutants

def core_mutants():
    """{name: (file, edits)}: every table's mutants of the core's files."""
    PM = load("product_mutants", "test", "gen_inhibit_spec_shim", "product_mutants.py")
    NS = load("night1_shim_check", "test", "gen_inhibit_spec_shim", "night1_shim_check.py")
    N1 = load("night1_spec_check", "test", "gen_inhibit_host", "night1_spec_check.py")
    FT = load("first_trip_check", "test", "gen_inhibit_host", "first_trip_check.py")
    impl, skipped = PM.t_mutants(prefix="")
    # an entry the reader cannot read is passed over only if its text names another file
    with open(PM.IMPL_MUTATE, encoding="utf-8") as f:
        text = f.read()
    where = {k: re.search(r'"%s"\s*:\s*\(\s*"([^"]+)"' % re.escape(k), text) for k in skipped}
    unread = [k for k, m in where.items() if not m or os.path.basename(m.group(1)) in CORE_FILES]
    if unread:
        raise Refused("mutants of the core in mutate.py this reader cannot read: %s" % ", ".join(unread))
    every = dict(impl)
    for table in (PM.TESTER_MUT, PM.TRIP6_TESTER_MUT, PM.DECIDE_TESTER_MUT, PM.FORCE_TESTER_MUT,
                  PM.FAILCOUNT_TESTER_MUT, PM.HOLD_TESTER_MUT, PM.BOOTSHA_TESTER_MUT, PM.FIRSTTRIP_TESTER_MUT,
                  NS.NIGHT1_TESTER_MUT, FT.TESTER_MUT):
        every.update(table)
    every.update(N1.CORE_MUTANTS)
    return {k: (os.path.basename(f), e) for k, (f, e) in sorted(every.items()) if os.path.basename(f) in CORE_FILES}


def code(coredir, dst, extra=()):
    """{object: its bytes} of everything build_new() compiles for both programs on coredir, with no debug
    information: what this build is made of. Two cores with the same objects are the same program."""
    out = {}
    for prog in ("core_diff_fuzz.c", "host_runner.c"):
        others, core, flags = new_args(coredir, prog, extra)
        for src in core + others:
            o = os.path.join(dst, "%s_%d.o" % (os.path.basename(src)[:-2], len(extra)))
            cc(["-g0", "-ffile-prefix-map=%s=." % coredir, "-c", src] + [x for x in flags if not x.startswith("-Wl,")], o)
            with open(o, "rb") as fh:
                out[os.path.basename(o)] = fh.read()
    return out


def mutants(a, tmp):
    muts = core_mutants()
    if a.only_mutant:
        names = a.only_mutant.split(",")
        gone = [n for n in names if n not in muts]
        if gone:
            raise Refused("no such mutant of the core: %s" % ", ".join(gone))
        muts = {k: muts[k] for k in names}
    old = old_core(a.ref, os.path.join(tmp, "old"))
    libs = {(): build_old(old, os.path.join(tmp, "old.so")),
            (FORCE,): build_old(old, os.path.join(tmp, "old_force.so"), [FORCE])}
    scns = scenarios()
    objs = {(p, x): build_objs(a.core, os.path.join(tmp, "o_%s%d" % (p[:-2], len(x))), p, x)
            for p, x in (("core_diff_fuzz.c", ()), ("core_diff_fuzz.c", (FORCE,)), ("host_runner.c", ()))}

    def one(item):
        """(name, verdict, how) of one mutant: the fuzz of both builds, then the scenarios."""
        name, (f, edits) = item
        d = copy_core(a.core, os.path.join(tmp, "m_" + name))
        header = False
        try:
            for o, n in edits:
                # in its file, or, when spec 3.4 moved the piece, in the one other file of the core that has it
                texts = {}
                for g in os.listdir(d):
                    if g in CORE_FILES:
                        with open(os.path.join(d, g), encoding="utf-8", newline="") as fh:
                            texts[g] = fh.read()
                g = f if o in texts[f] else next(iter([k for k, t in texts.items() if o in t]), f)
                if sum(t.count(o) for k, t in texts.items() if k == g or g != f) != 1:
                    return name, "ERROR", "an edit matches %d times" % sum(t.count(o) for t in texts.values())
                header = header or g.endswith(".h")
                with open(os.path.join(d, g), "w", encoding="utf-8", newline="") as fh:
                    fh.write(texts[g].replace(o, n))
            # a mutant of a header changes every object
            use = (lambda prog, extra: None if header else objs[(prog, extra)])
            for extra in ((), (FORCE,)):
                exe = build_new(d, os.path.join(d, "fuzz" + str(len(extra))), "core_diff_fuzz.c", extra,
                                use("core_diff_fuzz.c", extra))
                for s in range(1, a.seeds + 1):
                    v, detail, _g = run(exe, libs[extra], args=(s, FUZZ_SEQ, FUZZ_STEPS))
                    if v != "SAME":
                        return name, {"DIFF": "SEEN", "SETUP": "REFUSED"}.get(v, v), "fuzz%s seed %d: %s" % (
                            " (force)" if extra else "", s, detail)
            exe = build_new(d, os.path.join(d, "host"), "host_runner.c", (), use("host_runner.c", ()))
            for sname, text in scns:
                v, detail, _g = run(exe, libs[()], text)
                if v != "SAME":
                    return name, {"DIFF": "SEEN", "SETUP": "REFUSED"}.get(v, v), "%s: %s" % (sname, detail)
            # nothing seen: is there anything to see? The engine monitor's faults (2026-12-31) are in code that an image
            # with the inhibit alone does not compile, or compiles to nothing. The objects say so; the shim has them
            c = os.path.join(d, "code")
            os.makedirs(c)
            if all(code(d, c, x) == plain[x] for x in ((), (FORCE,))):
                return name, "NOT HERE", "the compiler makes the same code of it, in both builds: the fault is in another image"
            return name, "SAME", ""
        except Refused as e:
            return name, "ERROR", str(e)
        finally:
            _rm(d)

    d0 = copy_core(a.core, os.path.join(tmp, "control"))
    c0 = os.path.join(tmp, "code")
    os.makedirs(c0)
    plain = {x: code(d0, c0, x) for x in ((), (FORCE,))}
    v, detail, _g = run(build_new(d0, os.path.join(d0, "fuzz"), "core_diff_fuzz.c", (),
                                  objs[("core_diff_fuzz.c", ())]), libs[()],
                        args=(1, FUZZ_SEQ, FUZZ_STEPS))
    print("%s control: the core under test, unchanged: %s %s" % ("ok      " if v == "SAME" else "ERROR   ", v, detail))
    if v != "SAME":
        return 1
    good = other = 0
    for name, verdict, how in pool(a.jobs, one, list(muts.items())):
        want_same = name in EQUAL
        ok = verdict in ("SAME", "NOT HERE") if want_same else verdict in ("SEEN", "REFUSED", "NOT HERE")
        other += verdict == "NOT HERE"
        good += ok
        word = "EQUAL" if ok and want_same else verdict if ok else \
            "WRONG" if want_same and verdict != "ERROR" else "SURVIVED" if verdict == "SAME" else verdict
        print("%-8s %s  (%s)" % (word, name, (EQUAL[name] if ok and want_same else how)[:230]))
    print("\n%d of %d mutants as they must be (%d of them equal in the core, each with why; %d not in this build, by its code)"
          % (good, len(muts), sum(k in EQUAL for k in muts), other))
    return 0 if good == len(muts) else 1


# --------------------------------------------------------------------- the selftest

def selftest():
    """The lists' check and the coverage check on made-up input."""
    fails = 0

    def chk(name, ok, detail=""):
        nonlocal fails
        fails += not ok
        print("%s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else ": %s" % (detail,)))

    h, lay, dev = DH.core_text(DH.MAIN), DH.core_text(DH.MAIN, DH.CORE_H[1:]), device_text(DH.MAIN)

    def whole(text, layers=lay, device=dev):
        return lists_whole("t", text, layers, device)

    chk("the lists match the headers", whole(h) == [], whole(h))
    chk("the code outside the core is read", "gi_tick" in dev and "gi_inh_gate_ok" not in strip_c(dev))
    one = h.replace("void gi_notify_off(gi_state_t *st);", "void gi_notify_off(gi_state_t *st);\nint gi_new(int a);")
    chk("a new function of gen_inhibit_core.h is named", one != h and "gi_new" in str(whole(one)))
    new = "\nint gi_new(int a);\n"
    chk("a layer's new function that only the core calls is not named", whole(h + new, lay + new) == [])
    chk("a layer's new function that the device calls is named",
        "gi_new" in str(whole(h + new, lay + new, dev + "\nint x = gi_new(3);\n")))
    chk("a layer's function that the device names in a comment is not named",
        whole(h + new, lay + new, dev + "\n/* gi_new(3) */\n") == [])
    chk("a new constant is named", "GI_NEW_ONE" in str(whole(h + "\n#define GI_NEW_ONE 3\n")))
    chk("a function that an inline one calls is not a declared one",
        whole(h + "\nstatic inline int gi_a(int a)\n{\n    if (a) { return 1; }\n    return a + gi_other(a);\n}\n") == [])
    mod = "\n#if %s  /* why */\nbool gi_of_it(int a);\n#ifdef X\nint gi_of_it2(void);\n#endif\n#else\nint gi_else(int a);\n#endif\nint gi_past(int a);\n"
    for sw in OFF:
        got = compiled(mod % sw)
        chk("#if %s: what it holds is out, its #else and what follows stay" % sw,
            prototypes(got) == {"gi_else", "gi_past"}, prototypes(got))
    chk("any other #if stays whole", prototypes(compiled(mod % "GI_FORCE_INHIBIT")) == {"gi_of_it", "gi_of_it2", "gi_else", "gi_past"})
    chk("a field that only the module's images have is not named, and one beside it is",
        whole(h.replace("} gi_state_t;", "#if GI_ENGINE_MONITOR\n    int em;\n#endif\n} gi_state_t;")) == []
        and "gi_y" in str(whole(h.replace("} gi_state_t;", "#if GI_ENGINE_MONITOR\n    int em;\n#endif\n    int gi_y;\n} gi_state_t;"))))
    chk("a function in a comment is not one", whole(h + "\n/* int gi_new(int a); */\n") == [])
    for t in ("gi_state_t", "gi_signals_t", "gi_config_t"):
        two = re.sub(r"\}\s*%s;" % t, "    bool new_one, *new_two;\n} %s;" % t, h)
        chk("a new field of %s is named" % t, "new_one" in str(whole(two)), whole(two))
    three = h.replace("    uint32_t would_tx;", "")
    chk("a field that has gone is named", three != h and "would_tx" in str(whole(three)))
    full = {k: sum(1 << b for b in v) for k, v in WANT.items()}
    chk("everything reached", missing(full) == [], missing(full))
    chk("one abort reason not reached is named", missing(dict(full, aborts=full["aborts"] & ~(1 << 6))) == ["aborts [6]"])
    chk("nothing reached is named", len(missing({})) == len(WANT))
    chk("a rule that never bit is named", len(missing(dict(full, ruled=0), "r")) == 1
        and missing(dict(full, ruled=5), "r") == [] and missing(dict(full, ruled=0)) == [])
    chk("add() joins bits and adds counts",
        add({"calls": 2, "aborts": 1}, {"calls": "3", "aborts": "10"}) == {"calls": 5, "aborts": 17})
    print("%d failed" % fails)
    return 1 if fails else 0


def _rm(path):
    def onerr(func, p, _exc):
        os.chmod(p, 0o700)
        func(p)
    try:
        shutil.rmtree(path, onerror=onerr)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default=REF)
    ap.add_argument("--core", default=DH.MAIN, type=os.path.abspath)
    ap.add_argument("--scn-dir", type=os.path.abspath)
    ap.add_argument("--seeds", type=int, default=FUZZ_SEEDS)
    ap.add_argument("--only", choices=("scenarios", "captures", "fuzz"))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--only-mutant")
    ap.add_argument("--rule", choices=("first-reason",), default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    os.environ["CORE_DIFF_RULE"] = a.rule       # to every program run() starts
    if a.selftest:
        return selftest()
    tmp = os.path.join(WORKTREE, "scratch", "core-diff", str(os.getpid()))
    os.makedirs(tmp)
    try:
        return (mutants if a.mutants else differential)(a, tmp)
    except (Refused, DH.DiagHostError) as e:
        print("ERROR    nothing judged: %s" % e)
        return 2
    finally:
        _rm(tmp)


if __name__ == "__main__":
    sys.exit(main())
