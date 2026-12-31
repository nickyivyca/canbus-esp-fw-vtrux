#!/usr/bin/env python3
"""Tests build_switches.py (spec 12.3 item 3) on synthetic source trees.

    python3 test_build_switches.py

Each case writes a throwaway tree under the worktree's
scratch/build-checks/test_build_switches/ (removed afterwards) and checks what the scan finds and how the table judges it. The
cases are the ways a switch could hide from a textual scan: a default value
shaped like a header guard, a guard that is not the file's first directive,
defined() inside an expression, #elif, a continuation line, a commented-out
#if, a CMake condition with keywords, variables and comments. Plus the scope
(the C files are those the build compiled, by its deps log, minus the build
directory and managed_components/: reading changed 2026-10-24, reviewer), the
build's record of its CMake files (spec, changed 2026-10-13, user) with its
guards, the build-option definition read narrowly (reviewer, 2026-10-13), and
the table's own rules (unlisted, stale, malformed entries and refusal rules).

No ninja or cmake is run: the record is given as text, and read_record()'s
process calls are substituted.
"""

import os
import shutil
import sys
import time

def _bench_dir():
    """gen-inhibit/tools/bench in this file's worktree, found by walking up to its .git (a
    copy in scratch/ finds the same one); in a copy with no git, two folders up."""
    d = here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return os.path.normpath(os.path.join(here, "..", "..", "tools", "bench"))
        d = os.path.dirname(d)
    return os.path.join(d, "gen-inhibit", "tools", "bench")


sys.path.append(_bench_dir())
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_switches as B                                         # noqa: E402
from build_output import WORKTREE                                  # noqa: E402

# In the worktree's gitignored scratch/, not beside this file (port step 0d finding 6, 2026-10-26)
TMP = os.path.join(WORKTREE, "scratch", "build-checks", "test_build_switches")
REPO = os.path.join(TMP, "repo")       # the tree; TMP/idf beside it stands for the IDF install

FILES = {
    "main/guard.h": "/* a header */\n#ifndef GUARD_H\n#define GUARD_H\n#ifdef INSIDE_GUARD\n#endif\n#endif\n",
    "main/guard2.h": "#ifndef G2_H\n#define G2_H\n#endif\n#ifdef G2_H\n#endif\n",
    "main/default.h":"#ifndef DEFAULT_LIKE_GUARD\n#define DEFAULT_LIKE_GUARD 60000\n#endif\n",
    "main/late.c": "#include <x.h>\nint a;\n#ifndef LATE_GUARD\n#define LATE_GUARD\n#endif\n",
    "main/expr.c": ("#if defined(EXPR_A) && EXPR_B > 2\n#elif !defined(EXPR_C) || EXPR_D == EXPR_E\n"
                    "#endif\n#if CONFIG_SOMETHING\n#endif\n#  if   SPACED\n#endif\n"),
    "main/cont.c": "#if CONT_A && \\\n    CONT_B\n#endif\n",
    "main/comments.c": ("/*\n#if IN_BLOCK_COMMENT\n#endif\n*/\n// #ifdef IN_LINE_COMMENT\n"
                        "#if REAL_ONE /* #if NOT_THIS */ // NOR_THIS\n#endif\n"
                        "#if STR_TEST == 1 // \"#if NOT_IN_STRING\"\n#endif\n"
                        "#if __has_include(\"INSIDE_STRING.h\") && AFTER_STRING\n#endif\n"),
    "main/sub/deep.h": "#ifdef DEEP_SWITCH\n#endif\n",
    "main/notc.txt": "#ifdef NOT_C_SOURCE\n#endif\n",
    "main/uncompiled.c": "#ifdef UNCOMPILED_ONLY\n#endif\n",
    "main/inc.inc": "#if INCLUDED_INC\n#endif\n",
    "components/comp/x.c": "#ifndef COMP_DEFAULT\n#define COMP_DEFAULT 3\n#endif\n#if COMP_DEFAULT\n#endif\n",
    "managed_components/m/y.c": "#ifdef MANAGED_ONLY\n#endif\n",
    "test/t.c": "#ifdef TEST_DIR_ONLY\n#endif\n",
    "main/CMakeLists.txt": ("# if(CM_COMMENTED)\nif(CM_A)\nendif()\nif(CM_B AND NOT CM_C)\nendif()\n"
                            "elseif (${CM_D} EQUAL 2)\nif(DEFINED CM_E AND \"literal\" STREQUAL CM_F)\n"
                            "endif()\nif(CONFIG_CM_SKIPPED)\nendif()\nIF(CM_UPPER_IF)\nendif()\n"
                            "set(NOT_TESTED_HERE 1)\n"),
    "CMakeLists.txt": "project(wican)\nif(TOP_LEVEL_ONLY)\nendif()\ninclude(cmake/extra.cmake)\n",
    "components/comp/CMakeLists.txt": "if(COMP_CM)\nendif()\n",
    # In the record: a .cmake file no CMakeLists.txt walk would find. One case
    # per line, so the expected line numbers can be read off the list.
    "cmake/extra.cmake": "\n".join([
        "set(OWN_A 1)",                                    # 1  set first: not an option
        "if(OWN_A)",                                       # 2
        "endif()",                                         # 3
        "if(LATE_SET)",                                    # 4  tested before it is set
        "endif()",                                         # 5
        "set(LATE_SET 1)",                                 # 6
        "if(SOMETHING_ELSE)",                              # 7
        "  set(COND_SET 1)",                               # 8  set only under a condition
        "endif()",                                         # 9
        "if(COND_SET)",                                    # 10
        "endif()",                                         # 11
        "set(CACHED 1 CACHE BOOL \"doc\")",                # 12 a cache default, -D wins
        "if(CACHED)",                                      # 13
        "endif()",                                         # 14
        "set(PS 1 PARENT_SCOPE)",                          # 15
        "if(PS)",                                          # 16
        "endif()",                                         # 17
        "set(EMPTYSET)",                                   # 18 no value: unsets, cache shows through
        "if(EMPTYSET)",                                    # 19
        "endif()",                                         # 20
        "set(OWN_B 1)",                                    # 21
        "unset(OWN_B)",                                    # 22
        "if(OWN_B)",                                       # 23
        "endif()",                                         # 24
        "set(TAINT ${EXT_SRC})",                           # 25 an outside value through a set
        "if(TAINT)",                                       # 26
        "endif()",                                         # 27
        "set(CLEAN_REF ${CMAKE_CURRENT_LIST_DIR}/x)",      # 28 a built-in's value
        "if(CLEAN_REF)",                                   # 29
        "endif()",                                         # 30
        "set(CHAIN \"${OWN_A}-x\")",                       # 31 the file's own value
        "if(CHAIN)",                                       # 32
        "endif()",                                         # 33
        "set(ENVSET $ENV{SOME_ENV})",                      # 34
        "if(ENVSET)",                                      # 35
        "endif()",                                         # 36
        "set(ENV_OPT2 1)",                                 # 37 a CMake variable, not the env one
        "if($ENV{ENV_OPT} OR $ENV{ENV_OPT2})",             # 38
        "endif()",                                         # 39
        "if(\"${QUOTED_REF}\" STREQUAL \"on\")",           # 40
        "endif()",                                         # 41
        "if(CMAKE_BUILD_TYPE OR WIN32 OR CMAKE_C_FLAGS)",  # 42 built-ins
        "endif()",                                         # 43
        "if(wican_SOURCE_DIR OR other_SOURCE_DIR)",        # 44 <PROJECT-NAME>: only the declared one
        "endif()",                                         # 45
        "if(FOO_ROOT)",                                    # 46 <PackageName>_ROOT: not used
        "endif()",                                         # 47
        "function(f)",                                     # 48
        "  set(FN_SET 1)",                                 # 49 inside a function
        "endfunction()",                                   # 50
        "if(FN_SET)",                                      # 51
        "endif()",                                         # 52
        "string(LENGTH \"abc\" STRLEN_OUT)",               # 53 not set(): stays an option
        "if(STRLEN_OUT)",                                  # 54
        "endif()",                                         # 55
        "set(HASH_STR \"a#b)c\")",                         # 56 '#' and ')' inside quotes
        "if(HASH_STR AND AFTER_QUOTE)",                    # 57
        "endif()",                                         # 58
        "#[[ a bracket comment",                           # 59
        "if(IN_BRACKET_COMMENT) ]]",                       # 60 its second line
        "notanif(NOT_A_CONDITION)",                        # 61
        "while(WHILE_OPT)",                                # 62
        "endwhile()",                                      # 63
        "set(LATE_SET 2)",                                 # 64
        "if(LATE_SET)",                                    # 65 set by now: not counted here
        "endif()",                                         # 66
        "set(PAREN_STR \"x(\")",                         # 67 '(' inside quotes
        "if(AFTER_PAREN)",                                 # 68
        "endif()",                                         # 69
    ]) + "\n",
    "managed_components/m/CMakeLists.txt": "if(MANAGED_CM)\nendif()\n",
    "test/CMakeLists.txt": "if(TEST_DIR_CM)\nendif()\n",
    "build/CMakeLists.txt": "if(BUILD_DIR_CM)\nendif()\n",
    "main/NotInRecord/CMakeLists.txt": "if(NOT_IN_RECORD)\nendif()\n",
    "sdkconfig": "CONFIG_X=y\n",
    # the record's other files, present so a scan that wrongly takes them finds
    # their names instead of crashing on a missing file
    "build/CMakeFiles/3.30.2/CMakeSystem.cmake": "if(BUILD_RECORD_CM)\nendif()\n",
    "build/CMakeFiles/git-data/grabRef.cmake": "if(BUILD_RECORD_CM2)\nendif()\n",
    "outputs_are_not_inputs.cmake": "if(OUTPUT_FILE_CM)\nendif()\n",
    "main/idf_component.yml": "dependencies: {}\n",
}
OUTSIDE = {"../idf/tools/cmake/project.cmake": "if(IDF_OUTSIDE)\nendif()\n"}

EXPECT = {
    "INSIDE_GUARD", "DEFAULT_LIKE_GUARD", "LATE_GUARD", "G2_H",
    "EXPR_A", "EXPR_B", "EXPR_C", "EXPR_D", "EXPR_E", "SPACED",
    "CONT_A", "CONT_B", "REAL_ONE", "STR_TEST", "AFTER_STRING", "DEEP_SWITCH", "COMP_DEFAULT",
    "CM_A", "CM_B", "CM_C", "CM_D", "CM_E", "CM_F", "CM_UPPER_IF",
    "TOP_LEVEL_ONLY", "COMP_CM",
    "LATE_SET", "SOMETHING_ELSE", "COND_SET", "CACHED", "PS", "EMPTYSET", "OWN_B", "TAINT",
    "ENVSET", "ENV_OPT", "ENV_OPT2", "QUOTED_REF", "other_SOURCE_DIR", "FOO_ROOT", "FN_SET",
    "STRLEN_OUT", "AFTER_QUOTE", "WHILE_OPT", "AFTER_PAREN", "INCLUDED_INC",
}

# A slice of `cmake --help-variable-list` (3.30), placeholders included.
CMAKE_VARS = """CMAKE_BUILD_TYPE
CMAKE_CURRENT_LIST_DIR
CMAKE_<LANG>_FLAGS
<PROJECT-NAME>_SOURCE_DIR
<PackageName>_ROOT
WIN32
"""

# What the deps log says the compiles read (the build's record of its C files):
# compiled product files, a non-.c file a compile included, and files the scan
# must leave out (the build directory, managed_components/, outside the repo).
COMPILED = ["components/comp/x.c", "main/comments.c", "main/cont.c", "main/default.h", "main/expr.c",
            "main/guard.h", "main/guard2.h", "main/inc.inc", "main/late.c", "main/sub/deep.h"]

SCANNED = ["CMakeLists.txt", "cmake/extra.cmake", "components/comp/CMakeLists.txt", "main/CMakeLists.txt"]
EXCLUDED = {"build/CMakeFiles/git-data/grabRef.cmake", "build/CMakeFiles/3.30.2/CMakeSystem.cmake",
            "managed_components/m/CMakeLists.txt"}


def build_tree():
    gi_paths.remove_tree(TMP)
    for rel, text in list(FILES.items()) + list(OUTSIDE.items()):
        p = os.path.normpath(os.path.join(REPO, rel))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def query_text(repo, build):
    """What `ninja -t query build.ninja` prints, in its shape: absolute repo
    paths, a path relative to the build directory, implicit and order-only."""
    j = lambda *p: os.path.join(*p).replace(os.sep, "/")
    return "\n".join([
        "build.ninja:",
        "  input: RERUN_CMAKE",
        "    | " + j(repo, "CMakeLists.txt"),
        "    | " + j(repo, "cmake", "extra.cmake"),
        "    | " + j(repo, "components", "comp", "CMakeLists.txt"),
        "    | " + j(repo, "main", "CMakeLists.txt"),
        "    | " + j(repo, "main", "idf_component.yml"),
        "    | " + j(repo, "managed_components", "m", "CMakeLists.txt"),
        "    | " + j(repo, "sdkconfig"),
        "    | " + j(os.path.dirname(repo), "idf", "tools", "cmake", "project.cmake"),
        "    | CMakeFiles/3.30.2/CMakeSystem.cmake",
        "    || " + j(build, "CMakeFiles", "git-data", "grabRef.cmake"),
        "  outputs:",
        "    " + j(repo, "outputs_are_not_inputs.cmake"),
        "",
    ])


def deps_text(repo, valid=True):
    """What `ninja -t deps` prints, in its shape: a VALID record with absolute and
    build-relative paths, and a STALE record whose files must not count."""
    j = lambda *p: os.path.join(*p).replace(os.sep, "/")
    lines = ["esp-idf/main/CMakeFiles/__idf_main.dir/expr.c.obj: #deps 9, deps mtime 1 (%s)"
             % ("VALID" if valid else "STALE")]
    lines += ["    " + j(repo, r) for r in COMPILED if r not in ("main/default.h", "main/inc.inc")]
    lines += ["    ../main/default.h", "    ../main/inc.inc", "    config/sdkconfig.h",
              "    " + j(repo, "managed_components", "m", "y.c"), "    " + j(os.path.dirname(repo), "idf", "x.h"), "",
              "esp-idf/main/CMakeFiles/__idf_main.dir/old.c.obj: #deps 1, deps mtime 1 (STALE)",
              "    " + j(repo, "main", "uncompiled.c"), ""]
    return "\n".join(lines)


class Done:
    def __init__(self, rc, out, err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def fake_run(query, varlist, q_rc=0, deps=None, d_rc=0, seen=None):
    def run(cmd, **kw):
        if "query" in cmd:
            return Done(q_rc, query, "ninja: error" if q_rc else "")
        if "deps" in cmd:
            if seen is not None:
                seen.append(kw.get("cwd"))
            return Done(d_rc, deps_text(REPO) if deps is None else deps, "ninja: error" if d_rc else "")
        return Done(0, varlist)
    return run


def refused(fn):
    """The RecordError's text, or None if fn() did not refuse."""
    try:
        fn()
    except B.RecordError as e:
        return str(e)
    return None


STOCK_SWITCHES = ("WICAN_SLCAN_COMMANDS", "WICAN_FEATURE_MQTT", "WICAN_FEATURE_ELM327",
                  "WICAN_FEATURE_AUTOPID", "WICAN_FEATURE_REALDASH")


def wican_table():
    """(vtrux/wican's switches at the version gen-inhibit pins, or None; why), from its
    checkout: the "shared/wican" pin, checked by gi_core_pin (batch 2026-12-03, group (b)
    item 6; WICANDIR overrides)."""
    folder = os.environ.get("WICANDIR")
    if not folder:
        import board_ref
        CP = board_ref.core_pin()
        try:
            folder = CP.check(HERE, "shared/wican")["folder"]
        except CP.Refused as e:
            return None, "the pinned shared/wican cannot be used: %s" % e
    try:
        return B.load_table(os.path.join(folder, "vtrux_checks.json"))[0], ""
    except (OSError, ValueError) as e:
        return None, "no vtrux/wican table: %s" % e


def main():
    build_tree()
    build = os.path.join(REPO, "build")
    try:
        # the record, read the way the scan reads it
        paths = B.parse_query(query_text(REPO, build))
        scanned, excluded, outside = B.record_files(paths, REPO, build)
        is_builtin = B.builtin_matcher(CMAKE_VARS.splitlines(), B.project_names(REPO, scanned))
        c_files = B.c_record_files(B.parse_deps(deps_text(REPO)), REPO, build, build)
        found = B.scan(REPO, B.Record(build, scanned, excluded, outside, is_builtin, "cmake", c_files))
        got = set(found)
        stale_only = B.c_record_files(B.parse_deps(deps_text(REPO, valid=False)), REPO, build, build)

        # read_record end to end, ninja and cmake substituted
        with open(os.path.join(build, "CMakeCache.txt"), "w") as fh:
            fh.write("CMAKE_COMMAND:INTERNAL=/x/cmake\nCMAKE_MAKE_PROGRAM:FILEPATH=/x/ninja\n")
        bn = os.path.join(build, "build.ninja")
        open(bn, "w").close()
        future = time.time() + 100
        os.utime(bn, (future, future))
        boot = os.path.join(build, "bootloader")
        os.makedirs(boot, exist_ok=True)
        for n in ("CMakeCache.txt", "build.ninja"):
            open(os.path.join(boot, n), "w").close()
        good, seen = None, []
        try:
            good = B.read_record(REPO, build, fake_run(query_text(REPO, build), CMAKE_VARS, seen=seen))
        except B.RecordError as e:
            good_refused = str(e)
        deps_failed = refused(lambda: B.read_record(REPO, build, fake_run(query_text(REPO, build), CMAKE_VARS,
                                                                             d_rc=1)))
        not_built = refused(lambda: B.read_record(REPO, build, fake_run(query_text(REPO, build), CMAKE_VARS,
                                                                           deps="")))
        no_ninja_file = refused(lambda: B.read_record(REPO, os.path.join(REPO, "no_such_build")))
        query_failed = refused(lambda: B.read_record(      # the text is good: only the exit status refuses
            REPO, build, fake_run(query_text(REPO, build), CMAKE_VARS, q_rc=1)))
        no_vars = refused(lambda: B.read_record(REPO, build, fake_run(query_text(REPO, build), "")))
        not_this_tree = refused(lambda: B.read_record(
            REPO, build, fake_run(query_text(os.path.join(TMP, "other"), build), CMAKE_VARS)))
        empty = refused(lambda: B.check_record([], REPO, bn))
        no_top = refused(lambda: B.check_record(["main/CMakeLists.txt"], REPO, bn))
        os.utime(bn, (future - 1000, future - 1000))
        stale = refused(lambda: B.check_record(SCANNED, REPO, bn))
        os.utime(bn, (future, future))
        fresh = refused(lambda: B.check_record(SCANNED, REPO, bn))
        os.remove(os.path.join(build, "CMakeCache.txt"))
        no_cache = refused(lambda: B.read_record(REPO, build, fake_run(query_text(REPO, build), CMAKE_VARS)))
    finally:
        gi_paths.remove_tree(TMP)

    ok_entry = (B.NOT, "default value", "a reason", None)
    ROW = [{"project_row": "some row"}]
    t_ok = {"A": ok_entry, "B": (B.TEST, None, "why", ROW), "C": (B.SHIP, None, "why", None)}
    PRB = {"probes": (("GET", "/x"),)}
    TRG = {"B": PRB}
    at = found.get
    wican, wican_why = wican_table()
    checks = [
        ("the scan finds exactly the expected symbols", got == EXPECT,
         "missing %s, extra %s" % (sorted(EXPECT - got), sorted(got - EXPECT))),
        ("a header guard (first directive, #define with no value) is not a symbol",
         "GUARD_H" not in got, ""),
        ("a default value shaped like a guard (#define X 60000) IS a symbol",
         "DEFAULT_LIKE_GUARD" in got, ""),
        ("a guard-shaped #ifndef that is not the file's first directive IS a symbol",
         "LATE_GUARD" in got, ""),
        ("a guard symbol tested again later in its file is counted there, and only there",
         at("G2_H") == ["main/guard2.h:4"], "%r" % at("G2_H")),
        ("defined() is not a symbol, its argument is", "defined" not in got and "EXPR_A" in got, ""),
        ("#elif is scanned", {"EXPR_C", "EXPR_D", "EXPR_E"} <= got, ""),
        ("a continuation line's second half is scanned", "CONT_B" in got, ""),
        ("a string literal inside an #if is not scanned; what follows it is",
         "INSIDE_STRING" not in got and "__has_include" not in got and "AFTER_STRING" in got, ""),
        ("commented-out directives are not scanned",
         not ({"IN_BLOCK_COMMENT", "IN_LINE_COMMENT", "NOT_THIS", "NOR_THIS", "NOT_IN_STRING"} & got), ""),
        ("CONFIG_* is excluded, from C and CMake", not any(s.startswith("CONFIG_") for s in got), ""),
        ("managed_components/ and test/ are not product C source",
         not ({"MANAGED_ONLY", "TEST_DIR_ONLY"} & got), ""),
        ("only files the build compiled are scanned (reading changed 2026-10-24)",
         not ({"NOT_C_SOURCE", "UNCOMPILED_ONLY", "IN_BUILD_FOLDER"} & got), ""),
        ("a file a compile included is scanned whatever its extension", "INCLUDED_INC" in got, ""),
        ("deps: the compiled files, build-relative paths resolved; build/, managed, outside left out",
         c_files == COMPILED, "%r" % c_files),
        ("deps: a STALE record's files do not count", stale_only == [], "%r" % stale_only),
        ("CMake: keywords and a commented if() are not symbols",
         not ({"AND", "NOT", "DEFINED", "EQUAL", "STREQUAL", "CM_COMMENTED",
               "NOT_TESTED_HERE", "literal"} & got), ""),
        ("CMake: ${VAR}, elseif and an upper-case IF are scanned",
         {"CM_D", "CM_UPPER_IF"} <= got, ""),
        ("each symbol carries where it is tested",
         at("CONT_A") == ["main/cont.c:1"] and at("CM_B") == ["main/CMakeLists.txt:4"]
         and at("TOP_LEVEL_ONLY") == ["CMakeLists.txt:2"],
         "%r %r %r" % (at("CONT_A"), at("CM_B"), at("TOP_LEVEL_ONLY"))),

        # ---- the record
        ("record: every input line is read, | and || included; outputs are not",
         len(paths) == 10 and not any("outputs_are_not_inputs" in p for p in paths), "%r" % paths),
        ("record: the repo's CMake files are scanned, a .cmake one included",
         scanned == SCANNED, "%r" % scanned),
        ("record: managed_components/ and the build directory are excluded, each with a reason",
         {r for r, _ in excluded} == EXCLUDED and all(why for _, why in excluded), "%r" % excluded),
        ("record: a CMake file outside the repo (the IDF install) is counted, not scanned",
         outside == 1 and "IDF_OUTSIDE" not in got, "outside=%d" % outside),
        ("record: non-CMake inputs (sdkconfig, idf_component.yml) are not scanned",
         not any(r.endswith(("sdkconfig", ".yml")) for r in scanned), ""),
        ("record: a .cmake file in the record is scanned with its own location",
         at("LATE_SET") == ["cmake/extra.cmake:4"], "%r" % at("LATE_SET")),
        ("record: a CMake file the record does not name is not scanned (nor test/, build/, managed)",
         not ({"NOT_IN_RECORD", "TEST_DIR_CM", "BUILD_DIR_CM", "MANAGED_CM"} & got), ""),
        ("read_record: end to end, it reads the same files", good is not None and good.scanned == SCANNED
         and good.cmake == "/x/cmake", "%r" % ((good.scanned,) if good else good_refused)),
        ("read_record: it lists the compiled files", good is not None and good.c_files == COMPILED,
         "%r" % (good.c_files if good else good_refused)),
        ("read_record: it asks the deps log of every CMake build folder (the bootloader's too)",
         [os.path.normcase(os.path.abspath(x)) for x in seen]
         == [os.path.normcase(os.path.abspath(x)) for x in (build, boot)], "%r" % seen),
        ("read_record: a failed ninja -t deps refuses", deps_failed is not None, ""),
        ("read_record: a configured, unbuilt tree (no compiled file) refuses",
         not_built is not None and "build first" in not_built, "%r" % not_built),
        ("read_record: no build.ninja refuses", no_ninja_file is not None, ""),
        ("read_record: a failed ninja query refuses", query_failed is not None, ""),
        ("read_record: no built-in variable list refuses", no_vars is not None, ""),
        ("read_record: no CMakeCache.txt (no cmake to ask) refuses", no_cache is not None, ""),
        ("read_record: another tree's record refuses (nothing of this repo in it)",
         not_this_tree is not None, "%r" % not_this_tree),
        ("check_record: an empty list refuses, saying so", empty is not None and "no CMake file" in empty,
         "%r" % empty),
        ("check_record: a list without the top-level CMakeLists.txt refuses", no_top is not None, ""),
        ("check_record: a file newer than build.ninja refuses (reconfigure first)",
         stale is not None and "newer" in stale, "%r" % stale),
        ("check_record: a fresh, complete list is accepted", fresh is None, "%r" % fresh),

        # ---- build options, narrowly
        ("option: a variable set unconditionally before its test is not one",
         not ({"OWN_A", "CHAIN", "CLEAN_REF", "HASH_STR"} & got), ""),
        ("option: tested before it is set, it is one; tested after, it is not",
         at("LATE_SET") == ["cmake/extra.cmake:4"], "%r" % at("LATE_SET")),
        ("option: set only under a condition, it is one", "COND_SET" in got, ""),
        ("option: a CACHE set, a PARENT_SCOPE set, a set with no value, an unset: still one",
         {"CACHED", "PS", "EMPTYSET", "OWN_B"} <= got, ""),
        ("option: a set from an outside variable keeps it one", "TAINT" in got and "EXT_SRC" not in got, ""),
        ("option: a set from the environment keeps it one", "ENVSET" in got, ""),
        ("option: $ENV{X} is always one, even beside a CMake variable of the name",
         {"ENV_OPT", "ENV_OPT2"} <= got and at("ENV_OPT2") == ["cmake/extra.cmake:38"], "%r" % at("ENV_OPT2")),
        ("option: a reference inside a quoted condition is tested", "QUOTED_REF" in got and "on" not in got, ""),
        ("option: CMake built-ins are not, exact or by placeholder",
         not ({"CMAKE_BUILD_TYPE", "WIN32", "CMAKE_C_FLAGS"} & got), ""),
        ("option: <PROJECT-NAME> expands to the declared project only",
         "wican_SOURCE_DIR" not in got and "other_SOURCE_DIR" in got, ""),
        ("option: a pattern opening with a placeholder (<PackageName>_ROOT) is not used",
         "FOO_ROOT" in got, ""),
        ("option: a set inside a function, or by string(), leaves it one",
         {"FN_SET", "STRLEN_OUT"} <= got, ""),
        ("option: '#' and ')' inside quotes do not end the command",
         at("AFTER_QUOTE") == ["cmake/extra.cmake:57"], "%r" % at("AFTER_QUOTE")),
        ("option: '(' inside quotes does not open a parenthesis", at("AFTER_PAREN") == ["cmake/extra.cmake:68"],
         "%r" % at("AFTER_PAREN")),
        ("option: a bracket comment is not scanned (to its close), nor a command ending in 'if'",
         not ({"IN_BRACKET_COMMENT", "NOT_A_CONDITION"} & got), ""),
        ("option: while() is a test", "WHILE_OPT" in got, ""),
        ("builtin_matcher: the rules on their own",
         [B.builtin_matcher(CMAKE_VARS.splitlines(), ["p"])(s) for s in
          ("WIN32", "CMAKE_CXX_FLAGS", "CMAKE_FLAGS", "p_SOURCE_DIR", "q_SOURCE_DIR", "X_ROOT", "WIN32X",
           "CMAKE_C_FLAGS_EXTRA")]
         == [True, True, False, True, False, False, False, False], ""),

        # ---- the table
        ("classify: a clean table passes", B.classify({"A": [], "B": [], "C": []}, t_ok, TRG) == ([], [], []), ""),
        ("classify: an unlisted symbol is reported",
         B.classify({"A": [], "B": [], "C": [], "D": []}, t_ok, TRG)[0] == ["D"], ""),
        ("classify: a stale entry (no longer tested) is reported",
         B.classify({"A": [], "B": []}, t_ok, TRG)[1] == ["C"], ""),
        ("classify: 'not a switch' needs a kind",
         len(B.classify({"A": []}, {"A": (B.NOT, " ", "why", None)}, {})[2]) == 1
         and len(B.classify({"A": []}, {"A": (B.NOT, None, "why", None)}, {})[2]) == 1, ""),
        ("classify: a kind beyond the spec's three examples is accepted (reviewer, 2026-10-13)",
         B.classify({"A": []}, {"A": (B.NOT, "computed value", "why", None)}, {})[2] == [], ""),
        ("classify: a test-only switch needs a refusal row",
         len(B.classify({"A": []}, {"A": (B.TEST, None, "why", None)}, {"A": PRB})[2]) == 1, ""),
        ("classify: an entry needs a reason",
         len(B.classify({"A": []}, {"A": (B.SHIP, None, "  ", None)}, {})[2]) == 1, ""),
        ("classify: a test-only switch with no trigger is malformed (12.4 inert check)",
         len(B.classify({"B": []}, {"B": (B.TEST, None, "why", ROW)}, {})[2]) == 1, ""),
        ("classify: a trigger with no probes counts as no trigger",
         len(B.classify({"B": []}, {"B": (B.TEST, None, "why", ROW)}, {"B": {"probes": ()}})[2]) == 1, ""),
        ("classify: refusal rules on a shipping entry are malformed",
         len(B.classify({"C": []}, {"C": (B.SHIP, None, "why", ROW)}, {})[2]) == 1, ""),
        ("classify: a malformed refusal rule is reported, one line each",
         [len(B.classify({"S": []}, {"S": (B.STOCK, None, "why", r)}, {})[2]) for r in
          ("some row", [{"project_row": ""}], [{"elf_symbols_absent": []}], [{"elf_symbols_absent": "x"}],
           [{"flag_off": "S"}], [{"bin_strings_absent": ["a"], "project_row": "b"}], ["project_row"])]
         == [1] * 7, ""),
        ("classify: every rule kind is accepted",
         B.classify({"S": []}, {"S": (B.STOCK, None, "why", [
             {"bin_strings_absent": ["a"]}, {"elf_symbols_absent": ["b"]}, {"elf_symbol_prefixes_absent": ["c_"]},
             {"project_name_token_absent": "_x"}, {"project_row": "r"}])}, {}) == ([], [], []), ""),
        ("classify: a trigger for a switch that is not test-only is malformed",
         len(B.classify({"C": []}, {"C": (B.SHIP, None, "why", None)}, {"C": PRB})[2]) == 1, ""),
        ("classify: a trigger for an unlisted name is malformed",
         len(B.classify({}, {}, {"Z": PRB})[2]) == 1, ""),
        ("the real tables agree: every test-only switch has a trigger, every trigger a test-only switch",
         sorted(k for k, e in B.SWITCHES.items() if e[0] == B.TEST) == sorted(B.TRIGGERS), ""),
        # spec 6.5 (2026-12-13, user Q87-Q91): GI_FORCE_INHIBIT is test-only and a prod image
        # with it on is refused (12.3 item 3); the refusal looks for the two names the spec
        # gives the feature, the URI (3.3) and the page field (11), and the inert row's
        # trigger is the request a test run sends
        ("GI_FORCE_INHIBIT: test-only, refused by the spec's URI and page field in the image",
         (B.SWITCHES.get("GI_FORCE_INHIBIT") or (None,))[0] == B.TEST
         and any(set(r.get("bin_strings_absent", ())) >= {"/gen_inhibit_force", "force_inhibit"}
                 for r in (B.SWITCHES["GI_FORCE_INHIBIT"][3] or ())), B.SWITCHES.get("GI_FORCE_INHIBIT")),
        ("GI_FORCE_INHIBIT: its inert trigger is POST /gen_inhibit_force?on=1",
         ("POST", "/gen_inhibit_force?on=1") in (B.TRIGGERS.get("GI_FORCE_INHIBIT") or {}).get("probes", ()),
         B.TRIGGERS.get("GI_FORCE_INHIBIT")),
        # spec 12.4's abort in the arbitration field (2026-12-30, user Q199; twai_port T23): the
        # figures abort_arb_bench.py reads on the page are what refuses a prod image, and the
        # image's name; the page is also where test_only_inert.py looks
        ("TWAI_PORT_ABORT_IN_ARBITRATION: test-only, refused by the page's figure and by the name's _arb",
         (B.SWITCHES.get("TWAI_PORT_ABORT_IN_ARBITRATION") or (None,))[0] == B.TEST
         and {"bin_strings_absent": ['"aborts_in_arbitration":']} in B.SWITCHES["TWAI_PORT_ABORT_IN_ARBITRATION"][3]
         and {"project_name_token_absent": "_arb"} in B.SWITCHES["TWAI_PORT_ABORT_IN_ARBITRATION"][3],
         B.SWITCHES.get("TWAI_PORT_ABORT_IN_ARBITRATION")),
        ("TWAI_PORT_ABORT_IN_ARBITRATION: its inert trigger is the page, by its twai_port object",
         ("GET", "/gen_inhibit") in (B.TRIGGERS.get("TWAI_PORT_ABORT_IN_ARBITRATION") or {}).get("probes", ())
         and "page_key:twai_port" in (B.TRIGGERS.get("TWAI_PORT_ABORT_IN_ARBITRATION") or {}).get("observe", ()),
         B.TRIGGERS.get("TWAI_PORT_ABORT_IN_ARBITRATION")),
        ("classify: a stock feature off in this product is a class (2026-10-16)",
         B.classify({"S": []}, {"S": (B.STOCK, None, "why", ROW)}, {}) == ([], [], []), ""),
        ("classify: a stock feature needs a refusal row",
         len(B.classify({"S": []}, {"S": (B.STOCK, None, "why", None)}, {})[2]) == 1, ""),
        ("classify: a stock feature with a trigger is malformed (it has no test trigger)",
         len(B.classify({"S": []}, {"S": (B.STOCK, None, "why", ROW)}, {"S": PRB})[2]) == 1, ""),
        ("the real table loads from vtrux_checks.json and is well-formed",
         len(B.SWITCHES) >= 10 and B.classify({k: [] for k in B.SWITCHES})[1:] == ([], []), ""),
        # Since port step 1a the stock code, and the switches it tests, are vtrux/wican's
        # (shared/tools R20: a component's switches are in its own table; gen-inhibit
        # reviewer, 2026-10-29), so they are in that table at the version gen-inhibit
        # pins and not in the project's.
        ("the real table: the spec 3.2 stock switches are not the project's",
         not [s for s in STOCK_SWITCHES if s in B.SWITCHES], ""),
        ("vtrux/wican's table at the pinned version: the spec 3.2 stock switches are stock features with rows",
         wican is not None and all((wican.get(s) or (None,))[0] == B.STOCK and wican[s][3] for s in STOCK_SWITCHES),
         wican_why),
        ("classify: an unknown class is malformed",
         len(B.classify({"A": []}, {"A": ("maybe", None, "why", None)}, {})[2]) == 1, ""),
    ]
    fails = 0
    for name, ok, detail in checks:
        print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok or not detail else "  -- " + detail))
        fails += 0 if ok else 1
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
