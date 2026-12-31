"""Gen-inhibit's diag decoder (port plan toolkit item 10), on shared/bench's
vtrux_bench.decode.

Gen-inhibit tester, 2026-10-24, from the reviewer's build message of that day and
its readings Q1 to Q6. Every bench tool, judge and host check that decodes the
WiCAN's diag pages decodes them through this module, and none reads the DBC itself.

WHERE THE DBC COMES FROM. Only git: gen-inhibit/diag/vtrux-wican-diag.dbc, read with
`git show <commit>:<path>`, never from a working tree, so an uncommitted edit is never
what decodes a capture. run_identity() refuses a working-tree DBC that differs from
HEAD, so a live run cannot start on one either.

PICKING A DBC (reading Q1). By the schema byte each schema page carries (SCHEMA_PAGES:
0x7F1 B0, 0x7F3 B6), from the DBC's git history: one DBC per DiagSchemaVersion, with
vtrux_bench.decode.check_history clean, and each DBC's own schema signals where the
table says. A schema byte no DBC in the history states is refused (UnknownSchema),
never decoded with a fallback.

PAGES WITHOUT A SCHEMA BYTE (0x7F2, 0x7F8, 0x7F9) take the schema of the latest
schema page before them in the same capture. Before the first one they are
UNDECODABLE (reading Q2): Decoder.feed() returns an Undecodable and counts it, the
capture is not failed on them, and a judge that needs one reads ERROR, never "absent".
A capture spanning two schemas switches at each schema page.

FRAMES OUTSIDE THE SCHEMA (UNVERSIONED: 0x7F0, the RESPOND probe WICAN_Probe). The schema
doc: 0x7F0 "is not a diag frame and carries no schema version", and its layout changes
only through that doc and the DBC first. So it is decoded at any point in a capture,
before the first schema page too, with its layout from the set's DBCs, and it never
moves the schema (reviewer, 2026-10-25, reading Q8 of the decode rework). The guard that
keeps this reading honest: every DBC the set can select must give WICAN_Probe the same
layout (id, length, and each signal's bits, sign, scale, offset, range, unit and
choices), or the set is refused, so a future probe change cannot be decoded silently
with another commit's layout.

RUN RECORDS (reading Q1). A live run records run_identity(): the harness commit, and
the DBC's commit, schema version and layout hash. A Decoder given that identity
refuses a schema page whose DBC is not that one (SchemaMismatch). A capture with no
such record (the e3d9437 baseline) is decoded by schema byte alone.

THE ENGINE MONITOR'S FRAMES, 0x7FA and 0x7FB (engine-monitor SPEC M8.3; user, 2026-12-31, Q204),
have a DBC, a schema version and a schema doc of their own, in gen-inhibit/engine-monitor/diag/.
engmon_schemas() gives their set, from git, on the same core and by the same rules: 0x7FA B0 is the
schema byte, and a 0x7FB before the first 0x7FA is UNDECODABLE. They are not in the inhibit's set: that
one leaves them out, as it leaves out every frame that is not its own. An image without the module
sends neither. The export for a copy with no git does not carry this set: no bench tool needs it yet.

OFF GIT. The host suite and B15host run on madhouse-debian from tar copies with no
history, so export() writes the set (one DBC per version, a manifest of commit, version
and hash, shared/bench's decode.py with its record, the interposer's DBC at its pin, and the run identity
of the tree it came from) and SchemaSet.from_export() reads it back, checking each DBC's
identity and hash, and the interposer DBC's sha256, against the manifest and the pins
again. schemas_for() and interposer_dbc() find the export when there is no git.

THE CORE. vtrux_bench.decode is shared/bench's, at the "shared/bench" pin of
firmware/shared_pins.json (the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 6).
In a git worktree core() takes vtrux_bench/decode.py from the checkout gi_core_pin checks
(R23, through the pinned shared/tools' check_component). In a copy with no git it takes the
export's vtrux_bench/decode.py, and only if its git blob id is the one the export's manifest
"core" records; export() writes that record {component, tag, commit, file, blob} from the
checked pin. Until item 6, pins.json "core" pinned decode.py on its own, at shared/main tag
2026.11.16.5 (d2b545c8), blob 1d3a89f9 (reviewer 2026-10-24); shared/bench's decode.py kept
that blob at the pin's tags 2026.11.30.2 and 2026.12.04.

DECODING IS THE CORE'S (batch 2026-12-03, group (b) item 12, from tag 2026.12.04.2, decode.py
blob b1dec455). The schema set and the decoder moved to vtrux_bench.decode's SchemaSet and
Decoder. This module keeps its table (SCHEMA_PAGES, UNVERSIONED), its exception classes, the
core and the interposer's DBC from their pins, the export's extra files, and the traces.
Its SchemaSet and Decoder subclass the core's, built per core module (_classes()): Error
DiagError, Unknown UnknownSchema, Mismatch SchemaMismatch, Undecodable this module's
Undecodable, and decode_choices True, as this module decoded before the move (the core's
default is False, the charge-interposer's must-keep). Calls keep their old forms:
SchemaSet.from_git(repo=None), SchemaSet.from_export(folder), SchemaSet._build(rows, source,
head_version), set.export(folder, pins=None, identity=None, repo=None), Decoder(schemas,
identity=None), decode_pages(frames, schemas=None, identity=None) and run_identity(repo=None,
schemas=None). The export's manifest has the core's "path" key too (test_gi_diag.py checks
the blob).

THE INTERPOSER'S DBC (reading Q5). interposer_dbc() reads
charge-interposer/diag/vtrux-interposer-diag.dbc with `git show` at the
charge-interposer/main commit pinned in pins.json "git": reading only, no merge and
no checkout. An unpinned path, or a file whose sha256 differs from its pin, is refused.

GOLDEN TRACES (reading Q3). normalise_trace() turns a host trace's TX lines of diag
ids into their decoded signals, by name (after RenamedFrom), raw values, without
diag_schema_ver and diag_schema_ver_build; every other line stays as it is. Two traces
are equal when their normalised lines are, so a signal on one side only is a
difference. An undecodable line keeps its raw text, marked.

    py -3.14 -B gi_diag.py identity                  this worktree's run_identity()
    py -3.14 -B gi_diag.py schemas                   the schema set from git
    py -3.14 -B gi_diag.py export DIR                write the set for a copy with no git
    py -3.14 -B gi_diag.py decode [--export DIR]     stdin "ID HEX" lines -> decoded
"""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
PINS_FILE = os.path.join(HERE, "pins.json")
DBC_PATH = "gen-inhibit/diag/vtrux-wican-diag.dbc"
DOC_PATH = "gen-inhibit/diag/wican_diag_schema.md"
CORE_FILE = "shared/bench/vtrux_bench/decode.py"
INTERPOSER_DBC_PATH = "charge-interposer/diag/vtrux-interposer-diag.dbc"
# The schema byte's place on each page that carries one (wican_diag_schema.md,
# "Versions"; reviewer, 2026-10-24): frame id -> (signal name, payload byte).
SCHEMA_PAGES = {0x7F1: ("diag_schema_ver", 0), 0x7F3: ("diag_schema_ver_build", 6)}
SCHEMA_SIGNALS = frozenset(n for n, _b in SCHEMA_PAGES.values())
# Frames outside the schema: frame id -> message name (wican_diag_schema.md, "0x7F0: the
# RESPOND timing probe"; reviewer, 2026-10-25, reading Q8).
UNVERSIONED = {0x7F0: "WICAN_Probe"}
# The engine monitor's own two frames (THE ENGINE MONITOR'S FRAMES, above)
ENGMON_DBC_PATH = "gen-inhibit/engine-monitor/diag/vtrux-engmon-diag.dbc"
ENGMON_DOC_PATH = "gen-inhibit/engine-monitor/diag/engmon_diag_schema.md"
ENGMON_SCHEMA_PAGES = {0x7FA: ("em_schema_ver", 0)}
ENGMON_IDS = (0x7FA, 0x7FB)
MANIFEST = "manifest.json"
INTERPOSER_FILE = "vtrux-interposer-diag.dbc"
EXPORT_DIR = "diag_schemas"


class DiagError(Exception):
    pass


class UnknownSchema(DiagError):
    """A schema byte no DBC in the history states: refused, never decoded."""


class SchemaMismatch(DiagError):
    """A schema page whose DBC is not the one the run record names."""


class Undecodable(object):
    """A diag page that could not be decoded, with why. Not a decode: a judge that
    needs this page reads ERROR."""
    __slots__ = ("frame_id", "t", "reason")

    def __init__(self, frame_id, t, reason):
        self.frame_id, self.t, self.reason = frame_id, t, reason

    def __bool__(self):
        return False

    def __repr__(self):
        return "Undecodable(0x%03X, %r, %s)" % (self.frame_id, self.t, self.reason)


# ---------------------------------------------------------------- git and pins

def project_root():
    """The project folder (gen-inhibit/ since port step 0d, 2026-10-26), two above this
    module (tools/bench/); a copy with no git has the same layout, with its export at
    this root."""
    return os.path.normpath(os.path.join(HERE, "..", ".."))


def repo_root():
    """This firmware repo's root, one above the project folder. DBC_PATH and the other
    git paths here are relative to it."""
    return os.path.dirname(project_root())


def toplevel(repo):
    """The root of the worktree holding repo. DBC_PATH is repo-relative, and git
    reads a pathspec against -C's folder, so `status -- DBC_PATH` given the project
    folder (gen-inhibit/ since port step 0d) would match nothing and pass."""
    return os.path.normpath(git(repo, "rev-parse", "--show-toplevel").decode().strip())


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True)
    if r.returncode != 0:
        raise DiagError("git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace").strip()[-300:]))
    return r.stdout


def load_pins(path=None):
    with open(path or PINS_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def blob_id(data):
    """git's blob id of these bytes, computed without git."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


_CORE = {}
CORE_COMPONENT = "shared/bench"
CORE_REL = "vtrux_bench/decode.py"      # in shared/bench


_LOAD_LOCK = threading.RLock()     # core_pin(): one load at a time (test_load_race.py)


def core_pin():
    """gi_core_pin: the one already imported, else loaded by file from beside this file.
    It goes into sys.modules only once it has run, under _LOAD_LOCK, so no thread gets it
    half loaded (test_load_race.py)."""
    with _LOAD_LOCK:
        mod = sys.modules.get("gi_core_pin")
        if mod is None:
            spec = importlib.util.spec_from_file_location("gi_core_pin", os.path.join(HERE, "gi_core_pin.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod = sys.modules.setdefault("gi_core_pin", mod)
    return mod


def _in_worktree():
    """True if this file is in a git worktree. Not in_git(): a copy of this file in the
    worktree's scratch/ (the mutant runner's) has no DBC two folders up, and still takes
    the core from the worktree's pin."""
    return subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"],
                          capture_output=True).returncode == 0


def _export_record(folder):
    """The "core" record of the export at folder: {component, tag, commit, file, blob}."""
    try:
        with open(os.path.join(folder, MANIFEST), encoding="utf-8") as fh:
            rec = json.load(fh)["core"]
        if not (isinstance(rec, dict) and isinstance(rec.get("blob"), str) and len(rec["blob"]) == 40):
            raise ValueError("no 40-hex blob in %r" % (rec,))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise DiagError("the export %s has no valid \"core\" record in its %s, so its decode.py is not "
                        "taken (%s: %s)" % (folder, MANIFEST, type(e).__name__, e))
    return rec


def _pinned_core():
    """(path, record) of decode.py in the checkout gi_core_pin checks for the shared/bench pin."""
    CP = core_pin()
    try:
        c = CP.check(HERE, CORE_COMPONENT)
    except CP.Refused as e:
        raise DiagError("vtrux_bench.decode cannot be taken from the pinned %s: %s" % (CORE_COMPONENT, e))
    return (os.path.join(c["folder"], *CORE_REL.split("/")),
            {"component": CORE_COMPONENT, "tag": c["tag"], "commit": c["commit"], "file": CORE_REL})


def core(search=()):
    """shared/bench's vtrux_bench.decode, as "THE CORE" above says. Found, in order:
    vtrux_bench/decode.py in a folder of `search` (an export), checked against that
    export's record; in a git worktree of this repo (in_git()), the decode.py of the
    checkout gi_core_pin checks; in a copy, the export find_export() gives, checked against
    its record, or, for a copy with no export under a worktree's scratch/ (the mutant
    runner's), the worktree's pin. The module carries its record as GI_CORE {component,
    tag, commit, file, blob}."""
    path = rec = None
    for d in search:
        p = os.path.join(d, "vtrux_bench", "decode.py")
        if os.path.isfile(p):
            path, rec = p, _export_record(d)
            break
    if path is None and in_git():
        path, rec = _pinned_core()
    elif path is None:
        try:
            d = find_export()
        except DiagError:
            if not _in_worktree():
                raise
            path, rec = _pinned_core()      # a copy under the worktree's scratch/ with no export
        else:
            path, rec = os.path.join(d, "vtrux_bench", "decode.py"), _export_record(d)
    with open(path, "rb") as fh:
        data = fh.read()
    got = blob_id(data)
    if "blob" in rec and got != rec["blob"]:
        raise DiagError("vtrux_bench.decode at %s has blob %s, and its export's record says %s"
                        % (path, got, rec["blob"]))
    key = (os.path.realpath(path), got)
    if key in _CORE:
        return _CORE[key]
    spec = importlib.util.spec_from_file_location("gi_diag_vtrux_bench_decode", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.GI_CORE = dict(rec, blob=got)
    _CORE[key] = mod
    return mod


def interposer_bytes(repo=None, pins=None, export=None):
    """The interposer's diag DBC, from git at its pinned commit (or from an export, in a
    copy with no git), checked against its pin."""
    pin = (pins or load_pins()).get("git", {}).get(INTERPOSER_DBC_PATH)
    if pin is None:
        raise DiagError("%s has no pin in pins.json \"git\": an unpinned read is refused" % INTERPOSER_DBC_PATH)
    if export is None and repo is None and not in_git():
        export = find_export()
    if export is not None:
        with open(os.path.join(export, INTERPOSER_FILE), "rb") as fh:
            data = fh.read()
    else:
        data = git(repo or repo_root(), "show", "%s:%s" % (pin["commit"], INTERPOSER_DBC_PATH))
    got = hashlib.sha256(data).hexdigest()
    if got != pin["sha256"]:
        raise DiagError("%s at %s has sha256 %s, its pin is %s"
                        % (INTERPOSER_DBC_PATH, pin["commit"][:10], got, pin["sha256"]))
    return data


def interposer_dbc(repo=None, pins=None, export=None):
    """The interposer's diag DBC as a cantools database (interposer_bytes)."""
    data = interposer_bytes(repo, pins, export)
    return core((export,) if export else ()).load(text=data.decode("utf-8"))


# ---------------------------------------------------------------- the schema set

_CLASSES = {}       # core module -> (its SchemaSet subclass, its Decoder subclass)


def _classes(D):
    """This module's SchemaSet and Decoder for the core module D: subclasses of D's, with
    this module's exception classes and decode_choices True (THE CORE, above)."""
    got = _CLASSES.get(D)
    if got is None:
        if not (hasattr(D, "SchemaSet") and hasattr(D, "Decoder")):
            raise DiagError("vtrux_bench.decode at %s (blob %s) has no SchemaSet and Decoder: decoding "
                            "by signal name needs shared/bench 2026.12.04.2 or later"
                            % (D.__file__, getattr(D, "GI_CORE", {}).get("blob")))
        got = (type("SchemaSet", (SchemaSet, D.SchemaSet), {"_core": D, "__module__": __name__}),
               type("Decoder", (D.Decoder,), {"_core": D, "__module__": __name__, "Mismatch": SchemaMismatch,
                                              "Undecodable": Undecodable, "decode_choices": True}))
        _CLASSES[D] = got
    return got


def _core_of(schemas):
    """The core module a set was built on (core() for a set of no core's)."""
    return getattr(type(schemas), "_core", None) or core()


class SchemaSet(object):
    """One DBC per DiagSchemaVersion: from_git() or from_export() give a set of the core's
    SchemaSet, through _classes(); this class holds what is this module's."""
    Error = DiagError
    Unknown = UnknownSchema
    _core = None

    @classmethod
    def from_git(cls, repo=None, path=DBC_PATH):
        real = _classes(core())[0]
        return super(SchemaSet, real).from_git(repo or repo_root(), path, SCHEMA_PAGES, UNVERSIONED)

    @classmethod
    def from_export(cls, folder):
        real = _classes(core((folder,)))[0]
        return super(SchemaSet, real).from_export(folder, SCHEMA_PAGES, UNVERSIONED)

    @classmethod
    def _build(cls, rows, source, head_version, schema_pages=None, unversioned=None, path=None, search=()):
        """rows {version: (commit, hash, text)} -> a set. The core's from_git and
        from_export call it with their table; a caller here gives rows, source and
        head_version alone."""
        real = cls if cls._core is not None else _classes(core(search))[0]
        return super(SchemaSet, real)._build(rows, source, head_version,
                                             SCHEMA_PAGES if schema_pages is None else schema_pages,
                                             UNVERSIONED if unversioned is None else unversioned,
                                             path=path or DBC_PATH)

    def export(self, folder, pins=None, identity=None, repo=None):
        """Write the set, shared/bench's decode.py (core()) with its record, the interposer's
        DBC at its pin and the tree's run identity, for a copy of the tree with no git."""
        os.makedirs(os.path.join(folder, "vtrux_bench"), exist_ok=True)
        D = core()
        with open(D.__file__, "rb") as fh:
            data = fh.read()
        if blob_id(data) != D.GI_CORE["blob"]:
            raise DiagError("%s changed after core() read it: blob %s, read as %s"
                            % (D.__file__, blob_id(data), D.GI_CORE["blob"]))
        with open(os.path.join(folder, "vtrux_bench", "decode.py"), "wb") as fh:
            fh.write(data)
        open(os.path.join(folder, "vtrux_bench", "__init__.py"), "w").close()
        with open(os.path.join(folder, INTERPOSER_FILE), "wb") as fh:
            fh.write(interposer_bytes(repo, pins))
        pins = pins or load_pins()
        return super(SchemaSet, self).export(folder, identity=identity, extra={
            "core": D.GI_CORE, "interposer": dict(pins["git"][INTERPOSER_DBC_PATH], file=INTERPOSER_FILE)})


def in_git():
    """True when this module sits in a git worktree of this repo (its DBC tracked)."""
    return os.path.exists(os.path.join(repo_root(), ".git")) and os.path.isfile(os.path.join(repo_root(), DBC_PATH))


def find_export():
    """The diag_schemas/ export of a copy with no git: beside this module (B15host's
    copy) or at the copy's root (the host suite's)."""
    for d in (os.path.join(HERE, EXPORT_DIR), os.path.join(project_root(), EXPORT_DIR)):
        if os.path.isfile(os.path.join(d, MANIFEST)):
            return d
    raise DiagError("no git here (%s) and no %s/%s beside %s or at %s"
                    % (repo_root(), EXPORT_DIR, MANIFEST, HERE, project_root()))


def schemas_for(root=None):
    """The schema set: from git when root (default: this repo) is a worktree with the
    DBC, else from the export a copy with no git carries."""
    if root is None:
        return SchemaSet.from_git(repo_root()) if in_git() else SchemaSet.from_export(find_export())
    if os.path.exists(os.path.join(root, ".git")):
        return SchemaSet.from_git(root)
    exp = os.path.join(root, EXPORT_DIR)
    if os.path.isfile(os.path.join(exp, MANIFEST)):
        return SchemaSet.from_export(exp)
    raise DiagError("%s is neither a git worktree nor a copy with %s/%s" % (root, EXPORT_DIR, MANIFEST))


def engmon_schemas(repo=None):
    """The engine monitor's schema set, from git: one DBC per version, each checked as the
    inhibit's are. Decoder(engmon_schemas()) and decode_pages(frames, engmon_schemas()) decode
    0x7FA and 0x7FB."""
    real = _classes(core())[0]
    return super(SchemaSet, real).from_git(repo or repo_root(), ENGMON_DBC_PATH, ENGMON_SCHEMA_PAGES, {})


def run_identity(repo=None, schemas=None):
    """What a live run's record keeps about its decoder (reading Q1). Refuses a
    working-tree DBC that is not HEAD's."""
    s = schemas or SchemaSet.from_git(repo)
    return _core_of(s).run_identity(repo or repo_root(), DBC_PATH, s)


# ---------------------------------------------------------------- decoding a capture

class Decoder(object):
    """Decodes one capture's diag pages in order: Decoder(schemas, identity=None) gives
    the core's Decoder for the set's core, through _classes(). feed() returns a dict of
    signals for a diag page, None for a frame that is not one, or an Undecodable (counted
    in .undecodable). Raises UnknownSchema, or SchemaMismatch against `identity`."""

    def __new__(cls, schemas, identity=None):
        return _classes(_core_of(schemas))[1](schemas, identity)


def decode_pages(frames, schemas=None, identity=None, **decode_kw):
    """[(t, id, data)] (data bytes or hex), in time order -> ([(t, id, page)], Decoder):
    every diag page through one Decoder, page a dict of signals or an Undecodable;
    frames of other ids are left out. Raises UnknownSchema or SchemaMismatch."""
    s = schemas or schemas_for()
    D = _core_of(s)
    return D.decode_pages(frames, s, identity, decoder=_classes(D)[1], **decode_kw)


# ---------------------------------------------------------------- host traces

TRACE_RE = re.compile(r"^(?P<t>\d+) TX (?P<kind>\S+) id=(?P<id>[0-9A-Fa-f]+) dlc=(?P<dlc>\d+) "
                      r"data=(?P<data>[0-9A-Fa-f]*)(?P<rest>.*)$")


def normalise_trace(text, schemas):
    """A host trace's lines, with each TX line of a diag id replaced by its decoded
    signals (raw, by current name, schema signals left out)."""
    dec = Decoder(schemas)
    ren = schemas.renames()
    ids = dec.ids
    out = []
    for ln in text.splitlines():
        m = TRACE_RE.match(ln)
        if not m or int(m.group("id"), 16) not in ids:
            out.append(ln)
            continue
        fid = int(m.group("id"), 16)
        page = dec.feed(fid, bytes.fromhex(m.group("data")), t=int(m.group("t")),
                        scaling=False, decode_choices=False)
        if isinstance(page, Undecodable):
            out.append("%s   [undecodable: %s]" % (ln, page.reason))
            continue
        sigs = sorted((ren.get(k, k), v) for k, v in page.items())
        body = " ".join("%s=%s" % (k, v) for k, v in sigs if k not in SCHEMA_SIGNALS)
        out.append("%s TX %s id=%03X dlc=%s {%s}%s" % (m.group("t"), m.group("kind"), fid, m.group("dlc"),
                                                     body, m.group("rest")))
    return out, dec


def compare_traces(want, got, schemas):
    """-> (equal, normalised want, normalised got)."""
    a, _da = normalise_trace(want, schemas)
    b, _db = normalise_trace(got, schemas)
    return a == b, a, b


# ---------------------------------------------------------------- command line

def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("identity")
    sub.add_parser("schemas")
    p = sub.add_parser("export")
    p.add_argument("folder")
    p = sub.add_parser("decode")
    p.add_argument("--export")
    a = ap.parse_args(argv)
    if a.cmd == "identity":
        print(json.dumps(run_identity(), indent=1))
    elif a.cmd == "schemas":
        s = schemas_for()
        for v in sorted(s.entries):
            e = s.entries[v]
            print("schema %d  %s  %s%s" % (v, e.hash, e.commit[:12], "  HEAD" if v == s.head_version else ""))
    elif a.cmd == "export":
        s = SchemaSet.from_git()
        print(s.export(a.folder, identity=run_identity(schemas=s)))
    else:
        s = SchemaSet.from_export(a.export) if a.export else schemas_for()
        dec = Decoder(s)
        for ln in sys.stdin:
            f = ln.split()
            if len(f) < 2:
                continue
            try:
                page = dec.feed(int(f[0], 16), bytes.fromhex(f[1]), scaling=False, decode_choices=False)
            except DiagError:
                raise
            except Exception as e:      # noqa: BLE001  a malformed frame, reported per line
                print("%s %s  DECODE FAILED: %s" % (f[0], f[1], e))
                continue
            if page is None:
                print("%s %s  not a diag id" % (f[0], f[1]))
            elif isinstance(page, Undecodable):
                print("%s %s  UNDECODABLE: %s" % (f[0], f[1], page.reason))
            else:
                print("%s %s  schema %d  %s" % (f[0], f[1], dec.version,
                                                " ".join("%s=%s" % kv for kv in sorted(page.items()))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
