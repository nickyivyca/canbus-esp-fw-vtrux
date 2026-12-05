#!/usr/bin/env python3
"""The OTA upload handler on the host: gen-inhibit spec 9.2 items 4-6 (shared/wican
W12, W13, W14). Gen-inhibit tester, 2026-11-23, stage (b) batch 1.

It takes the OTA handler, the one function of vtrux/web_ota's web_ota.c (until the
web_ota move, vtrux/wican's config_server.c: below) that calls
esp_ota_begin(), out of the component's file as it is, with the file-scope items it uses
(#defines, the struct, helper functions, enums and typedefs, followed through: closure()),
and compiles it on the host against fake_idf.c, a fake of the
ESP-IDF calls it makes, under ASan and UBSan. ota_cases.c drives it through a complete
upload and each kind of failed one, and this script judges each case's record against
the spec's words:

  W14  every esp_ota_begin() is given OTA_WITH_SEQUENTIAL_WRITES (0xfffffffe), never
       OTA_SIZE_UNKNOWN or a size: ESP-IDF then erases each block as it is written.
  W12  every exit after the update starts, but the restart into the new image, ends
       the session: none is open when the handler returns, unless it started the
       restart. A call on a session that is not open is recorded, not judged.
  W13  a stall is dropped on the 4th receive timeout in a row: the handler returns
       having taken exactly 4, in a row (the session's end is W12's row); 3 in a row, or 3 or 2
       at a time with chunks between them, do not drop it, and the upload completes.
       The 5 s of each timeout is the server's, measured on the bench.

The control: the complete upload must restart into the image, written byte for byte,
or nothing is judged (VOID): a fake that cannot carry a good upload proves nothing.

THE WEB_OTA MOVE (2026-12-04, the gen-inhibit reviewer's request). The OTA upload left
vtrux/wican's config_server.c for vtrux/web_ota's web_ota.c (shared/web_ota SPEC N7, which
carries W12, W13, W14 and W16). The function that calls esp_ota_begin() is still the
upload's body, upload_post_body(); the gate around it (N6, web_ota_register_gate()) is
not in it. Its multipart start reader's enum is in web_ota.h now. So in the moved layout
the text read is web_ota.h's file-scope items (its `#ifdef __cplusplus` blocks taken out)
followed by web_ota.c, and the handler and its closure are found in that (source_text()).

The component: by default the checkout of the tag firmware/main/idf_component.yml pins,
moved layout only. vtrux/wican's folder comes from ../gen_inhibit_shim/wican_ref.py, and
vtrux/web_ota's from gi_core_pin's check of the "shared/web_ota" pin, which must be beside
it in the same checkout; until shared_pins.json has that entry the default run is
refused. --web-ota DIR names a vtrux/web_ota folder. --wican DIR alone reads the web_ota
folder beside it if there is one, else that folder's own config_server.c, the layout
before the move. That pre-move form of shared/main tag 2026.11.04 (OTA_SIZE_UNKNOWN, 20
timeouts, no abort on a receive failure) is the can-fail: test_run_ota_host.py runs it
and requires W12, W13 and W14 to fail there.

    python3.13 -B run_ota_host.py [--wican DIR] [--web-ota DIR] [--json OUT] [--no-sanitize]
Exit 0 every row passes, 1 a row fails or the run is VOID, 2 refused (no component, no
handler, no compiler). Writes only under the worktree's scratch/wican-ota-host/<pid>/,
removed at the end.
"""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
WORKTREE = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SEQ = 0xFFFFFFFE
UNKNOWN = 0xFFFFFFFF
DROP_AT = 4                                     # W13: the 4th timeout in a row

W12_CASES = ("reset_mid", "close_mid", "invalid_mid", "reset_first", "close_after_preamble",
             "reset_at_trailer", "write_fails", "end_refuses", "setboot_fails",
             "stall_mid", "stall_first", "stall_at_trailer")
# ALL_CASES below takes every case once; the stall cases are listed in W12_CASES.
STALL_CASES = ("stall_mid", "stall_first")
# A stall at the trailing boundary (gen-inhibit reviewer's ruling, 2026-11-23, reading B):
# W13 and spec 9.2 item 5 bound how long a stalled upload holds the server; the trailing
# read giving up sooner keeps that bound, and W12 ends the session. So its W13 row is
# RECORDED, not judged: the timeouts taken (5 s each on the device) and the reply.
RECORDED_STALL = ("stall_at_trailer",)
SPACED_CASES = ("timeouts3_mid", "timeouts3_x4", "timeouts2_x2")
ALL_CASES = ("complete",) + W12_CASES + ("begin_fails",) + SPACED_CASES


class Refused(Exception):
    pass


# ----------------------------------------------------------------- extraction --

def strip_c(text):
    """The text with comments, string and char literals blanked to spaces (newlines
    kept), so braces and words inside them are not read. Same length as text."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                if out[k] != "\n":
                    out[k] = " "
            i = j + 1
        else:
            i += 1
    return "".join(out)


def blank_preprocessor(clean):
    """Preprocessor lines (with continuations) blanked, so `#define X {` is not a block."""
    lines = clean.split("\n")
    cont = False
    for idx, ln in enumerate(lines):
        if cont or ln.lstrip().startswith("#"):
            cont = ln.rstrip().endswith("\\")
            lines[idx] = " " * len(ln)
        else:
            cont = False
    return "\n".join(lines)


def top_blocks(clean):
    """[(head_start, open, close)] for each file-scope {...}: head_start is where the
    declaration before it starts (after the previous ';', '}' or file start)."""
    blocks = []
    depth = 0
    last_end = 0
    start = None
    for i, c in enumerate(clean):
        if c == "{":
            if depth == 0:
                start = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                raise Refused("unbalanced '}' at offset %d" % i)
            if depth == 0:
                blocks.append((last_end, start, i))
                last_end = i + 1
        elif c == ";" and depth == 0:
            last_end = i + 1
    if depth:
        raise Refused("unbalanced '{' at end of file")
    return blocks


_FUNC_HEAD = re.compile(r"(?:static\s+)?esp_err_t\s+(\w+)\s*\(([^()]*)\)\s*$")


def find_handler(text):
    """(name, params, definition text) of the one function whose body calls
    esp_ota_begin(). Refused when there is none or more than one."""
    clean = blank_preprocessor(strip_c(text))
    hits = []
    for head_start, op, cl in top_blocks(clean):
        if not re.search(r"\besp_ota_begin\s*\(", clean[op:cl]):
            continue
        head = clean[head_start:op].strip()
        m = _FUNC_HEAD.search(head)
        if not m:
            raise Refused("a block calling esp_ota_begin() is not an esp_err_t function: %r" % head[-80:])
        defn_start = head_start + clean[head_start:op].index(head)
        hits.append((m.group(1), m.group(2), text[defn_start:cl + 1]))
    if len(hits) != 1:
        raise Refused("%d functions call esp_ota_begin() in the source; the harness takes exactly one"
                      % len(hits))
    return hits[0]


_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)(?![\w(])(.*)$", re.M)
_STRUCT = "file_server_data"


def file_defines(text):
    """{name: line} for file-scope object-like #defines of one line."""
    out = {}
    for m in _DEFINE.finditer(text):
        if m.group(2).rstrip().endswith("\\"):
            continue
        out.setdefault(m.group(1), m.group(0).strip())
    return out


def find_struct(text):
    clean = blank_preprocessor(strip_c(text))
    for head_start, op, cl in top_blocks(clean):
        if re.search(r"\bstruct\s+%s\s*$" % _STRUCT, clean[head_start:op].strip()):
            end = clean.index(";", cl)
            start = head_start + clean[head_start:op].index(clean[head_start:op].strip())
            return text[start:end + 1]
    return None


_FN_HEAD = re.compile(r"(\w+)\s*\(([^()]*)\)\s*$")
_ENUM_CONST = re.compile(r"(?:^|,)\s*([A-Za-z_]\w*)\s*(?==|,|$)")


def faked_names(header_paths):
    """Function names the fake's headers declare (or define as macros): a file-scope
    definition of one of them in config_server.c is not taken; the fake's stands."""
    names = set()
    for p in header_paths:
        with open(p, encoding="utf-8") as f:
            t = strip_c(f.read())
        names |= set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", t))
        names |= {m.group(1) for m in re.finditer(r"#\s*define\s+([A-Za-z_]\w*)", t)}
        # objects the fake declares extern (xrestartTimer): the source's own static one is
        # not taken (2026-12-04, N15's file-scope state)
        names |= set(re.findall(r"\bextern\b[^;(]*?\b([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*;", t))
    return names


_OBJ_NAME = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)*$")


def file_objects(text):
    """[(start, "object", {name}, item text)] for file-scope `static` object definitions
    with no braces, `static T name;` or `static T name = value;`, one declarator each.
    Since shared/web_ota N15 (2026-12-04) the OTA upload reads file-scope state (the
    restart gate, the pending restart); each case runs in its own process, so a static
    starts at its initial value as on the device after boot. A prototype (a '(' before
    any '=') is not an object."""
    clean = blank_preprocessor(strip_c(text))
    out = []
    depth, start = 0, 0
    for i, c in enumerate(clean):
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                start = i + 1
        elif c == ";" and depth == 0:
            stmt = clean[start:i]
            s0 = start + (len(stmt) - len(stmt.lstrip()))
            start = i + 1
            st = stmt.strip()
            if not st.startswith("static ") or "{" in stmt or "}" in stmt:
                continue
            decl = st.split("=", 1)[0]
            if "(" in decl or "," in decl:
                continue
            m = _OBJ_NAME.search(decl.rstrip())
            if m:
                out.append((s0, "object", {m.group(1)}, text[s0:i + 1]))
    return out


def file_items(text):
    """[(start, kind, names, item text)] for the file-scope items a handler may need:
    object-like #defines of one line, struct/enum/union definitions and typedefs of
    them, and function definitions. names are what using the item takes: a define's or
    function's name, a struct's tag, a typedef's name and an enum's constants."""
    clean = blank_preprocessor(strip_c(text))
    items = []
    for m in _DEFINE.finditer(text):
        if not m.group(2).rstrip().endswith("\\") and not strip_c(text[m.start():m.end()]).strip() == "":
            items.append((m.start(), "define", {m.group(1)}, m.group(0).strip()))
    for head_start, op, cl in top_blocks(clean):
        head = clean[head_start:op].strip()
        if not head:
            continue
        start = head_start + clean[head_start:op].index(head)
        agg = re.search(r"\b(struct|enum|union)\b\s*(\w*)\s*$", head)
        if agg and "=" not in head and "(" not in head:
            semi = clean.index(";", cl)
            names = set()
            if agg.group(2):
                names.add(agg.group(2))
            if head.startswith("typedef"):
                names |= set(re.findall(r"\b[A-Za-z_]\w*\b", clean[cl + 1:semi]))
            if agg.group(1) == "enum":
                body = re.sub(r"=[^,]*", "", clean[op + 1:cl])
                names |= {n.strip() for n in body.split(",") if re.fullmatch(r"\s*[A-Za-z_]\w*\s*", n)}
            items.append((start, agg.group(1), names, text[start:semi + 1]))
            continue
        if "=" in head:
            continue                                # an initialised object, not taken
        fm = _FN_HEAD.search(head)
        if fm and fm.group(1) not in ("if", "while", "for", "switch"):
            items.append((start, "function", {fm.group(1)}, text[start:cl + 1]))
    return items


def closure(text, defn, skip=(), faked=()):
    """The file-scope items the definition defn needs, followed through what they need
    in turn: [(start, kind, names, item text)] in file order. Functions named in skip
    (the handler itself) or declared by the fake (faked) are not taken."""
    items = [it for it in file_items(text) + file_objects(text)
             if not (it[1] in ("function", "object") and (it[2] & set(skip) or it[2] & set(faked)))]
    by_name = {}
    for it in items:
        for n in it[2]:
            by_name.setdefault(n, it)
    taken = []
    seen = set()
    todo = [defn]
    while todo:
        for w in sorted(set(re.findall(r"\b[A-Za-z_]\w*\b", strip_c(todo.pop())))):
            it = by_name.get(w)
            if it is not None and id(it) not in seen:
                seen.add(id(it))
                taken.append(it)
                todo.append(it[3])
    return sorted(taken, key=lambda it: it[0])


def assemble(items):
    """C text for closure()'s items: defines, then the types, then a prototype of each
    function, then the functions, each in file order, so a helper defined after its
    caller in the file still builds. Every function is made static."""
    def static(t):
        return t if t.lstrip().startswith("static") else "static " + t
    out = [it[3] for it in items if it[1] == "define"] + [""]
    out += [it[3] + "\n" for it in items if it[1] in ("struct", "enum", "union")]
    out += [it[3] for it in items if it[1] == "object"] + [""]
    fns = [it for it in items if it[1] == "function"]
    for it in fns:
        clean = blank_preprocessor(strip_c(it[3]))
        out.append(static(it[3][:clean.index("{")].rstrip()) + ";")
    out.append("")
    out += [static(it[3]) + "\n" for it in fns]
    return "\n".join(out)


FAKE_HEADERS = [os.path.join(HERE, "fake_idf.h"), os.path.join(HERE, "fake_engine.h")]


def handler_source(text):
    """The C file the host build compiles: the fake's header, the file-scope items the
    handler needs (#defines, types, the struct, helper functions, followed through what
    they need), the handler, and an entry."""
    name, params, defn = find_handler(text)
    struct = find_struct(text)
    if "struct %s" % _STRUCT in defn and not struct:
        raise Refused("the handler uses struct %s, which the source does not define at file scope" % _STRUCT)
    items = closure(text, defn, skip=(name,), faked=faked_names(FAKE_HEADERS))
    nparams = len([p for p in params.split(",") if p.strip() and p.strip() != "void"])
    if nparams == 2:
        call = "bool ok = false;\n    return %s(r, &ok);" % name
    elif nparams == 1:
        call = "return %s(r);" % name
    else:
        raise Refused("the handler %s takes %d parameters; the harness knows 1 or 2" % (name, nparams))
    parts = ['#include "fake_idf.h"', "#include \"fake_engine.h\"", "", assemble(items), ""]
    if struct and not any(it[1] == "struct" and _STRUCT in it[2] for it in items):
        parts += [struct, ""]
    parts += ["static " + defn if not defn.lstrip().startswith("static") else defn, ""]
    parts += ["int ota_entry(httpd_req_t *r)", "{",
              "    static struct %s server_data;" % _STRUCT if struct else "    static char server_data[8192];",
              "    memset(&server_data, 0, sizeof server_data);",
              "    r->user_ctx = &server_data;",
              ("    fake_set_scratch(server_data.scratch, sizeof server_data.scratch);"
               if struct and re.search(r"\bscratch\s*\[", struct) else "    fake_set_scratch(NULL, 0);"),
              "    " + call, "}", ""]
    return name, "\n".join(parts)


# -------------------------------------------------------------------- judging --

def judge(records):
    """[(row, case, ok, detail)], and void (None or why)."""
    by = {r["case"]: r for r in records}
    missing = [c for c in ALL_CASES if c not in by]
    if missing:
        return [], "cases with no record: %s" % ", ".join(missing)
    rows = []
    c = by["complete"]
    if not (c["restart"] and c["written_ok"] and c["end_ok"] and not c["runaway"]):
        return [], ("the control, a complete upload, did not restart into the image written byte for byte "
                    "(restart %s, written_ok %s, end_ok %s, runaway %s)"
                    % (c["restart"], c["written_ok"], c["end_ok"], c["runaway"]))
    for r in records:
        if r["runaway"]:
            rows.append(("harness", r["case"], False, "the handler kept receiving past the cap"))
    # W14
    for cname in ALL_CASES:
        r = by[cname]
        for s in r["begin_sizes"]:
            rows.append(("W14", cname, s == SEQ,
                         "esp_ota_begin image_size 0x%08x (%s)"
                         % (s, "OTA_WITH_SEQUENTIAL_WRITES" if s == SEQ else
                            "OTA_SIZE_UNKNOWN" if s == UNKNOWN else "not sequential")))
    # W12
    for cname in W12_CASES:
        r = by[cname]
        if r["begun"] == 0:
            rows.append(("W12", cname, False, "no update session was begun; the case did not reach the body"))
            continue
        if r["restart"]:
            rows.append(("W12", cname, False, "a failed upload started the restart"))
            continue
        rows.append(("W12", cname, r["open_at_return"] == 0,
                     "%d of %d sessions open at return (abort %d, end %d); reply %s; misuse %d"
                     % (r["open_at_return"], r["begun"], r["ended_by_abort"], r["ended_by_end"],
                        r["replies"], r["misuse"])))
    b = by["begin_fails"]
    rows.append(("W12", "begin_fails", b["open_at_return"] == 0 and not b["restart"],
                 "begin refused: %d open, restart %s, reply %s" % (b["open_at_return"], b["restart"], b["replies"])))
    # W13
    for cname in STALL_CASES:
        r = by[cname]
        # The drop alone; that the drop ends the session is W12's row for the same case.
        ok = not r["restart"] and r["consec_at_return"] == DROP_AT and r["timeouts_total"] == DROP_AT
        rows.append(("W13", cname, ok,
                     "returned after %d timeouts in a row (%d in all), %d sessions open, reply %s"
                     % (r["consec_at_return"], r["timeouts_total"], r["open_at_return"], r["replies"])))
    for cname in RECORDED_STALL:
        r = by[cname]
        rows.append(("W13", cname, None,
                     "recorded, not judged (reviewer's ruling, 2026-11-23): dropped after %d timeouts in a "
                     "row (about %d s at the server's 5 s), reply %s, %d sessions open"
                     % (r["consec_at_return"], 5 * r["consec_at_return"], r["replies"], r["open_at_return"])))
    for cname in SPACED_CASES:
        r = by[cname]
        ok = r["restart"] and r["written_ok"] and r["consec_max"] < DROP_AT
        rows.append(("W13", cname, ok,
                     "most in a row %d, %d in all; completed %s, written_ok %s"
                     % (r["consec_max"], r["timeouts_total"], r["restart"], r["written_ok"])))
    return rows, None


# ---------------------------------------------------------------------- build --

def wican_dir(explicit):
    if explicit:
        return explicit
    ref = os.path.join(os.path.dirname(HERE), "gen_inhibit_shim", "wican_ref.py")
    p = subprocess.run([sys.executable, "-B", ref], capture_output=True, text=True)
    if p.returncode != 0:
        raise Refused("wican_ref.py: %s" % p.stderr.strip())
    return p.stdout.strip()


WEB_OTA = "shared/web_ota"
CORE_PIN = os.path.join(WORKTREE, "gen-inhibit", "tools", "bench", "gi_core_pin.py")
CORE_NAME = "_run_ota_host_gi_core_pin"     # its own name: no other gi_core_pin is taken


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


_LOAD_LOCK = threading.RLock()     # _core_pin(): one load at a time (test_load_race.py)


def _core_pin():
    """gen-inhibit/tools/bench/gi_core_pin.py, loaded by file as CORE_NAME. It goes into
    sys.modules only once it has run, under _LOAD_LOCK, so no thread gets it half loaded
    (../../tools/test_load_race.py)."""
    import importlib.util
    with _LOAD_LOCK:
        mod = sys.modules.get(CORE_NAME)
        if mod is not None:
            return mod
        spec = importlib.util.spec_from_file_location(CORE_NAME, CORE_PIN)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return sys.modules.setdefault(CORE_NAME, mod)


def pinned_web_ota(wican):
    """vtrux/web_ota's folder as gi_core_pin checks the "shared/web_ota" pin (loaded by
    _core_pin()), which must be the web_ota folder beside the checked wican."""
    gcp = _core_pin()
    try:
        folder = gcp.check(HERE, WEB_OTA)["folder"]
    except gcp.Refused as e:
        raise Refused("the %s pin is refused (gi_core_pin): %s" % (WEB_OTA, e))
    want = os.path.join(os.path.dirname(wican), "web_ota")
    if not _same(folder, want):
        raise Refused("the %s pin's folder is %s, not %s beside the pinned vtrux/wican: "
                      "both must come from one checkout" % (WEB_OTA, folder, want))
    return folder


def web_ota_dir(explicit_web_ota, explicit_wican, wican):
    """The vtrux/web_ota folder to read, or None for the layout before the move: the one
    named; with --wican alone the web_ota beside it if it has web_ota.c, else None;
    by default the checked pin (pinned_web_ota)."""
    if explicit_web_ota:
        return explicit_web_ota
    if explicit_wican:
        beside = os.path.join(os.path.dirname(os.path.abspath(wican)), "web_ota")
        return beside if os.path.isfile(os.path.join(beside, "web_ota.c")) else None
    return pinned_web_ota(wican)


_CPLUSPLUS = re.compile(r"^[ \t]*#[ \t]*ifdef[ \t]+__cplusplus\b.*?^[ \t]*#[ \t]*endif\b[^\n]*\n?",
                        re.S | re.M)


def header_items_text(text):
    """A component header's text with its `#ifdef __cplusplus ... #endif` blocks taken
    out, so their extern "C" { ... } does not hide its file-scope items."""
    return _CPLUSPLUS.sub("", text)


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as e:
        raise Refused("cannot read %s: %s" % (path, e))


def source_text(wican, web_ota=None):
    """The text the handler is taken from: web_ota.h's items, then web_ota.c (the moved
    layout); or, with no web_ota, wican's config_server.c (the layout before the move)."""
    if web_ota is None:
        return _read(os.path.join(wican, "config_server.c"))
    return (header_items_text(_read(os.path.join(web_ota, "web_ota.h"))) + "\n"
            + _read(os.path.join(web_ota, "web_ota.c")))


def remove_tree(path):
    def onerr(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            func(p)
        except OSError as e:
            print("could not remove %s: %s" % (p, e), file=sys.stderr)
    if os.path.isdir(path):
        shutil.rmtree(path, onerror=onerr)


def build_and_run(src_text, work, sanitize=True):
    """Compile handler.c from src_text with the fake, run every case, return records."""
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "handler.c"), "w", encoding="utf-8", newline="\n") as f:
        f.write(src_text)
    cc = shutil.which(os.environ.get("CC", "cc"))
    if not cc:
        raise Refused("no C compiler (cc, or $CC)")
    exe = os.path.join(work, "ota_host")
    flags = ["-std=gnu11", "-g", "-O0", "-Wall", "-Wno-unused-variable", "-Wno-unused-but-set-variable",
             "-Wno-unused-function", "-Wno-pointer-sign", "-Wno-format"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=undefined"]
    argv = [cc] + flags + ["-I", HERE, "-o", exe, os.path.join(work, "handler.c"),
                           os.path.join(HERE, "fake_idf.c"), os.path.join(HERE, "ota_cases.c")]
    p = subprocess.run(argv, capture_output=True, text=True)
    if p.returncode != 0:
        raise Refused("the host build failed:\n%s" % (p.stderr[-3000:]))
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    records = []
    for cname in ALL_CASES:                      # one process per case, so a crash names its case
        r = subprocess.run([exe, cname], capture_output=True, text=True, env=env, timeout=120)
        lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
        if r.returncode != 0 or len(lines) != 1:
            records.append({"case": cname, "crashed": True, "returncode": r.returncode,
                            "kind": crash_kind(r.stderr), "stderr": r.stderr[-2000:]})
            continue
        records.append(json.loads(lines[0]))
    return records


def run(wican, sanitize=True, work=None, src_override=None, web_ota=None):
    """(handler name, records, rows, void). web_ota: the moved layout (source_text)."""
    text = source_text(wican, web_ota) if src_override is None else src_override
    name, src = handler_source(text)
    work = work or os.path.join(WORKTREE, "scratch", "wican-ota-host", str(os.getpid()))
    try:
        records = build_and_run(src, work, sanitize)
    finally:
        remove_tree(work)
    crashed = [r for r in records if r.get("crashed")]
    good = [r for r in records if not r.get("crashed")]
    rows, void = judge(good) if not crashed else ([], None)
    if crashed:
        void = "cases crashed: %s" % "; ".join("%s (exit %s) %s" % (r["case"], r["returncode"], r["kind"])
                                                for r in crashed)
    return name, records, rows, void


def crash_kind(stderr):
    """A crash in one line. ASan's use-after-poison here is a read of the receive buffer
    past the bytes the last receive delivered (fake_set_scratch); its frames are named,
    no paths."""
    frames = " < ".join(re.findall(r"#\d+ 0x[0-9a-f]+ in (\w+)", stderr)[:4])
    if "use-after-poison" in stderr:
        return "read past the received bytes (ASan use-after-poison, in %s)" % frames
    m = re.search(r"ERROR: AddressSanitizer: ([\w-]+)", stderr) or re.search(r"runtime error: ([^\n]{0,120})", stderr)
    if m:
        return "%s (in %s)" % (m.group(1), frames)
    return str(stderr.strip().splitlines()[-1:])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--wican", help="vtrux/wican folder (default: the pinned checkout)")
    ap.add_argument("--web-ota", help="vtrux/web_ota folder (default: the pinned checkout's; "
                                      "with --wican alone, the one beside it if any)")
    ap.add_argument("--json", help="write the records and rows here")
    ap.add_argument("--no-sanitize", action="store_true")
    a = ap.parse_args(argv)
    try:
        wican = wican_dir(a.wican)
        web_ota = web_ota_dir(a.web_ota, a.wican, wican)
        name, records, rows, void = run(wican, sanitize=not a.no_sanitize, web_ota=web_ota)
    except Refused as e:
        print("REFUSED: %s" % e)
        return 2
    if web_ota:
        print("vtrux/web_ota: %s (web_ota.h, web_ota.c)" % web_ota)
    else:
        print("vtrux/wican: %s (config_server.c, the layout before the web_ota move)" % wican)
    print("handler: %s()" % name)
    for row, cname, ok, detail in rows:
        print("%-5s  %-7s  %-22s  %s" % ("REC" if ok is None else "PASS" if ok else "FAIL", row, cname, detail))
    if a.json:
        with open(a.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"wican": wican, "web_ota": web_ota, "handler": name, "records": records,
                       "rows": [list(r) for r in rows], "void": void}, f, indent=1)
    if void:
        print("VOID: %s" % void)
        return 1
    fails = [r for r in rows if r[2] is False]
    recorded = [r for r in rows if r[2] is None]
    summary = {k: ("FAIL" if any(r[2] is False for r in rows if r[0] == k) else "PASS")
               for k in ("W12", "W13", "W14")}
    print("summary: %s; %d rows, %d fail, %d recorded" % (", ".join("%s %s" % kv for kv in summary.items()),
                                                          len(rows), len(fails), len(recorded)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
