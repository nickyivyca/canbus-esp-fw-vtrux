"""Tests of decoding by signal name (vtrux_bench.decode: SchemaSet, Decoder,
decode_pages, check_committed, run_identity). No hardware.

    python -B shared/bench/tests/test_decode_names.py            every test
    python -B shared/bench/tests/test_decode_names.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_decode_names.py NAME...     some tests

Taken from gen-inhibit's test_gi_diag.py, on made-up DBCs (dbc() below) with
a made-up table: 0x101 and 0x103 carry the schema byte (bytes 0 and 6),
0x102 has none, 0x100 "Probe" is outside the schema, 0x104 is in schema 2
only. Schema 1 calls 0x102's signal "tally", schema 2 "count" (RenamedFrom
tally, scale 2), schema 3 "total" (RenamedFrom count).

  test_from_git       one DBC per version from git, the latest commit of
                      each version kept, head_version the version at HEAD,
                      read from git and not from a changed working tree
  test_git_refusals   refused: a history that is not clean, a schema
                      signal not where the table says, a frame outside the
                      schema whose layout differs between versions, a
                      repo that is not one; each with the subclass's Error
  test_decoder        a page without a schema byte before the first schema
                      page is Undecodable (and counted), an unversioned
                      frame decodes at any point and never moves the
                      schema, each schema page switches the schema (by
                      name, with each schema's layout), a frame not in the
                      current schema and a schema page too short for its
                      byte are Undecodable, an unknown schema byte is
                      refused (the subclass's Unknown), a frame of no DBC
                      is None
  test_choices        choices not decoded by default; a subclass's
                      decode_choices True decodes them; a keyword wins
  test_identity       run_identity names the HEAD DBC and commit; a DBC
                      with changes not committed is refused
                      (check_committed too); a Decoder given an identity
                      refuses a schema page of another DBC (the subclass's
                      Mismatch)
  test_export         export, then from_export, gives the same set, with
                      the caller's extra keys in the manifest; an extra key
                      that is the manifest's own, a DBC edited in the
                      export, an identity naming another hash and a table
                      the DBCs do not meet are each refused
  test_renames        RenamedFrom followed to the current name
  test_decode_pages   frames in time order, other ids left out, hex or
                      bytes

Needs cantools and git. Scratch repos go to this run's own folder
(tests/_scratch.py run_dir), removed when the process exits.

A mutant is a text edit of decode.py's source, executed into the module; an
edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import decode as D                 # noqa: E402
import _scratch                                     # noqa: E402

SRC = D.__file__
SCRATCH = _scratch.run_dir("decode_names")
PATH = "diag/x.dbc"
TABLE = {0x101: ("schema_ver", 0), 0x103: ("schema_ver_b", 6)}
UNV = {0x100: "Probe"}


def dbc(version, sig="tally", renamed=None, scale="1", page_d=False, schema_at=0,
        probe_len=2, comment="made-up"):
    """A made-up diag DBC stating `version` and its own layout hash."""
    d = ('BO_ 260 PageD: 2 TX\n SG_ extra : 0|8@1+ (1,0) [0|255] "" RX\n\n'
         if page_d else "")
    ren = ('BA_ "RenamedFrom" SG_ 258 %s "%s";\n' % (sig, renamed)) if renamed else ""
    text = ('VERSION ""\n\n\nNS_ :\n\nBS_:\n\nBU_: TX RX\n\n'
            'BO_ 256 Probe: %d TX\n SG_ probe_n : 0|8@1+ (1,0) [0|255] "" RX\n\n'
            'BO_ 257 PageA: 8 TX\n SG_ schema_ver : %d|8@1+ (1,0) [0|255] "" RX\n'
            ' SG_ mode : 16|8@1+ (1,0) [0|255] "" RX\n\n'
            'BO_ 258 PageB: 4 TX\n SG_ %s : 0|16@1+ (%s,0) [0|65535] "" RX\n\n'
            'BO_ 259 PageC: 8 TX\n SG_ build : 0|8@1+ (1,0) [0|255] "" RX\n'
            ' SG_ schema_ver_b : 48|8@1+ (1,0) [0|255] "" RX\n\n'
            '%s'
            'CM_ "%s";\n'
            'BA_DEF_ "DiagSchemaVersion" INT 0 255;\nBA_DEF_ "DiagSchemaHash" STRING ;\n'
            'BA_DEF_ SG_ "RenamedFrom" STRING ;\nBA_DEF_DEF_ "DiagSchemaVersion" 0;\n'
            'BA_DEF_DEF_ "DiagSchemaHash" "";\nBA_DEF_DEF_ "RenamedFrom" "";\n'
            'BA_ "DiagSchemaVersion" %d;\nBA_ "DiagSchemaHash" "@HASH@";\n%s\n'
            'VAL_ 257 mode 0 "OFF" 1 "ON" ;\n'
            % (probe_len, schema_at * 8, sig, scale, d, comment, version, ren))
    return text.replace("@HASH@", D.layout_hash(D.load(text=text)))


V1 = dbc(1)
V2 = dbc(2, sig="count", renamed="tally", scale="2", page_d=True)
V3 = dbc(3, sig="total", renamed="count", scale="2", page_d=True)


def git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args), check=True,
                          capture_output=True).stdout.decode().strip()


def repo(name, texts):
    """A git repo at SCRATCH/name with one commit of PATH per text. -> (path, commits)."""
    p = os.path.join(SCRATCH, name)
    if os.path.exists(p):
        shutil.rmtree(p)
    os.makedirs(os.path.join(p, "diag"))
    subprocess.run(["git", "init", "-q", p], check=True)
    commits = []
    for i, t in enumerate(texts):
        with open(os.path.join(p, PATH), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(t)
        git(p, "add", "-A")
        git(p, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c%d" % i)
        commits.append(git(p, "rev-parse", "HEAD"))
    return p, commits


_REPOS = {}


def good_repo():
    """V1, V1 with a comment changed, V2, V3."""
    if "good" not in _REPOS:
        _REPOS["good"] = repo("good", [V1, dbc(1, comment="reworded"), V2, V3])
    return _REPOS["good"]


def check(ok, what):
    if not ok:
        raise AssertionError(what)


class MyError(Exception):
    pass


class MyUnknown(MyError):
    pass


class MyMismatch(MyError):
    pass


class MyUndecodable(D.Undecodable):
    pass


def MySet():
    """A project's subclass with its own exceptions, made from the module as it
    is now (a mutant is executed into the module, so a class made at import
    would keep the unmutated code)."""
    return type("MySet", (D.SchemaSet,), {"Error": MyError, "Unknown": MyUnknown})


def MyDecoder():
    return type("MyDecoder", (D.Decoder,), {"Mismatch": MyMismatch,
                                            "Undecodable": MyUndecodable})


def raises(fn, cls, *words):
    try:
        fn()
    except cls as e:
        for w in words:
            check(w in str(e), "the refusal does not say %r: %s" % (w, e))
        return e
    except Exception as e:
        raise AssertionError("raised %s, not %s: %s" % (type(e).__name__, cls.__name__, e))
    raise AssertionError("not refused (%s expected)" % cls.__name__)


def gset():
    return D.SchemaSet.from_git(good_repo()[0], PATH, TABLE, UNV)


# ---- tests --------------------------------------------------------------

def test_from_git():
    p, c = good_repo()
    s = D.SchemaSet.from_git(p, PATH, TABLE, UNV)
    check(sorted(s.entries) == [1, 2, 3], "versions %r" % sorted(s.entries))
    check(s.entries[1].commit == c[1], "schema 1's commit is not its latest")
    check(s.entries[2].commit == c[2] and s.entries[3].commit == c[3], "commits wrong")
    check(s.head_version == 3 and s.head().version == 3, "head_version %r" % s.head_version)
    check(s.path == PATH and s.source.startswith("git "), "path/source %r %r" % (s.path, s.source))
    with open(os.path.join(p, PATH), "w", encoding="utf-8") as fh:
        fh.write(dbc(4))
    try:
        s2 = D.SchemaSet.from_git(p, PATH, TABLE, UNV)
    finally:
        git(p, "checkout", "-q", "--", PATH)
    check(sorted(s2.entries) == [1, 2, 3], "the working tree's DBC was read: %r"
          % sorted(s2.entries))


def test_git_refusals():
    stale = V2.replace("(2,0)", "(3,0)")          # layout changed, hash not restated
    p, _ = repo("stale", [V1, stale])
    raises(lambda: MySet().from_git(p, PATH, TABLE, UNV), MyError, "not clean")
    p, _ = repo("table", [dbc(1, schema_at=1)])
    raises(lambda: MySet().from_git(p, PATH, TABLE, UNV), MyError, "schema_ver", "byte 0")
    p, _ = repo("probe", [V1, dbc(2, sig="count", renamed="tally", probe_len=3)])
    raises(lambda: MySet().from_git(p, PATH, TABLE, UNV), MyError, "0x100 Probe", "outside")
    raises(lambda: MySet().from_git(SCRATCH + "/no-repo-here", PATH, TABLE, UNV), MyError)
    raises(lambda: MySet().from_git(good_repo()[0], PATH, TABLE, {0x100: "NotProbe"}),
           MyError, "NotProbe")


def test_decoder():
    s = MySet().from_git(good_repo()[0], PATH, TABLE, UNV)
    d = MyDecoder()(s)
    u = d.feed(0x102, b"\x05\x00\x00\x00", t=1)
    check(isinstance(u, MyUndecodable) and not u and "before the first schema page" in u.reason,
          "a page before the first schema page: %r" % (u,))
    p = d.feed(0x100, b"\x07\x00", t=2)
    check(p == {"probe_n": 7}, "unversioned before any schema page: %r" % (p,))
    check(d.version is None and d.switches == [], "the probe moved the schema")
    d.feed(0x101, b"\x01\x00\x01\x00\x00\x00\x00\x00", t=3)
    check(d.version == 1, "schema page 1 did not switch: %r" % d.version)
    p = d.feed(0x102, b"\x05\x00\x00\x00", t=4)
    check(p == {"tally": 5}, "schema 1's name and scale not used: %r" % (p,))
    u = d.feed(0x104, b"\x01\x00", t=5)
    check(isinstance(u, MyUndecodable) and "not in schema 1" in u.reason, "0x104 in 1: %r" % (u,))
    d.feed(0x103, b"\x00\x00\x00\x00\x00\x00\x02\x00", t=6)
    check(d.version == 2 and d.switches == [(3, 1), (6, 2)], "switches %r" % d.switches)
    p = d.feed(0x102, b"\x05\x00\x00\x00", t=7)
    check(p == {"count": 10}, "schema 2's name and scale not used: %r" % (p,))
    p = d.feed(0x100, b"\x08\x00", t=8)
    check(p == {"probe_n": 8} and d.version == 2, "unversioned after a switch: %r" % (p,))
    u = d.feed(0x103, b"\x00\x00\x00", t=9)
    check(isinstance(u, MyUndecodable) and "too short" in u.reason, "short page: %r" % (u,))
    raises(lambda: d.feed(0x101, b"\x09" + bytes(7), t=10), MyUnknown, "schema byte 9")
    check(d.feed(0x555, b"\x00", t=11) is None, "a frame of no DBC is not None")
    check(len(d.undecodable) == 3, "undecodable counted %d, not 3" % len(d.undecodable))
    summ = d.summary()
    check(summ["schemas"] == [1, 2] and summ["undecodable"] == 3, "summary %r" % summ)


def test_choices():
    s = gset()
    page = b"\x01\x00\x01\x00\x00\x00\x00\x00"
    p = D.Decoder(s).feed(0x101, page)
    check(p["mode"] == 1 and type(p["mode"]) is int, "choices decoded by default: %r" % p)

    class Named(D.Decoder):
        decode_choices = True
    p = Named(s).feed(0x101, page)
    check(str(p["mode"]) == "ON", "decode_choices True not used: %r" % p)
    p = Named(s).feed(0x101, page, decode_choices=False)
    check(type(p["mode"]) is int, "the keyword did not win: %r" % p)


def test_identity():
    p, c = good_repo()
    s = gset()
    ident = D.run_identity(p, PATH, s)
    check(ident == {"harness_commit": c[3], "dbc_path": PATH, "dbc_commit": c[3],
                    "dbc_version": 3, "dbc_hash": s.entries[3].hash}, "identity %r" % ident)
    with open(os.path.join(p, PATH), "a", encoding="utf-8") as fh:
        fh.write("\n")
    try:
        ms = MySet().from_git(p, PATH, TABLE, UNV)
        raises(lambda: D.run_identity(p, PATH, ms), MyError, "uncommitted", PATH)
        raises(lambda: D.check_committed(p, PATH), D.DecodeError, "uncommitted")
    finally:
        git(p, "checkout", "-q", "--", PATH)
    d = MyDecoder()(s, identity=ident)
    d.feed(0x101, b"\x03" + bytes(7))
    raises(lambda: d.feed(0x101, b"\x02" + bytes(7)), MyMismatch, "run record")
    q, qc = repo("ident", [V1])
    with open(os.path.join(q, "other.txt"), "w", encoding="utf-8") as fh:
        fh.write("not the DBC\n")
    git(q, "add", "-A")
    git(q, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "other")
    head = git(q, "rev-parse", "HEAD")
    ident = D.run_identity(q, PATH, D.SchemaSet.from_git(q, PATH, TABLE, UNV))
    check(ident["harness_commit"] == head and ident["dbc_commit"] == qc[0],
          "harness and DBC commits: %r" % ident)


def test_export():
    s = gset()
    out = os.path.join(SCRATCH, "export")
    if os.path.exists(out):
        shutil.rmtree(out)
    ident = D.run_identity(good_repo()[0], PATH, s)
    s.export(out, identity=ident, extra={"core": {"blob": "b" * 40}})
    with open(os.path.join(out, "manifest.json"), encoding="utf-8") as fh:
        man = json.load(fh)
    check(man["core"] == {"blob": "b" * 40} and man["path"] == PATH, "manifest %r" % man)
    check(sorted(r["file"] for r in man["schemas"]) ==
          ["x_schema1.dbc", "x_schema2.dbc", "x_schema3.dbc"], "files %r" % man["schemas"])
    e = D.SchemaSet.from_export(out, TABLE, UNV)
    check({v: (x.commit, x.hash, x.text) for v, x in e.entries.items()} ==
          {v: (x.commit, x.hash, x.text) for v, x in s.entries.items()}, "entries differ")
    check(e.head_version == 3 and e.identity == ident and e.path == PATH, "head/identity")
    raises(lambda: s.export(out, extra={"schemas": []}), D.DecodeError, "schemas")
    raises(lambda: MySet().from_export(out, {0x101: ("schema_ver", 1)}, UNV), MyError,
           "byte 1")
    f2 = os.path.join(out, "x_schema2.dbc")
    with open(f2, encoding="utf-8") as fh:
        t2 = fh.read()
    with open(f2, "w", encoding="utf-8", newline="") as fh:
        fh.write(t2.replace("(2,0)", "(4,0)"))
    raises(lambda: MySet().from_export(out, TABLE, UNV), MyError, "schema 2")
    with open(f2, "w", encoding="utf-8", newline="") as fh:
        fh.write(t2)
    man["identity"] = dict(ident, dbc_hash="0" * 16)
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(man, fh)
    raises(lambda: MySet().from_export(out, TABLE, UNV), MyError, "identity names")


def test_renames():
    r = gset().renames()
    check(r == {"tally": "total", "count": "total"}, "renames %r" % r)


def test_decode_pages():
    s = gset()
    frames = [(5, 0x102, "05000000"), (1, 0x101, b"\x01" + bytes(7)), (3, 0x7FF, "00"),
              (2, 0x100, "0900")]
    out, dec = D.decode_pages(frames, s)
    check([(t, i) for t, i, _p in out] == [(1, 0x101), (2, 0x100), (5, 0x102)],
          "order or ids %r" % [(t, i) for t, i, _p in out])
    check(out[2][2] == {"tally": 5} and out[1][2] == {"probe_n": 9}, "pages %r" % out)
    cls = MyDecoder()
    out, dec = D.decode_pages(frames, s, decoder=cls)
    check(isinstance(dec, cls), "the decoder class not used")


TESTS = [test_from_git, test_git_refusals, test_decoder, test_choices, test_identity,
         test_export, test_renames, test_decode_pages]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), D.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_from_git": [
        ("the oldest commit of a version kept",
         _edit("                rows[v] = (c, h, text)",
               "                rows.setdefault(v, (c, h, text))")),
        ("no head version", _edit("        head_v = next((v for v, (c, _h, _t) in rows.items() "
                                  "if c == head), None)", "        head_v = None")),
        ("read from the working tree",
         _edit('                text = _git(repo, "show", "%s:%s" % (c, path)).decode("utf-8")',
               '                text = open(os.path.join(repo, path), encoding="utf-8").read()\n'
               '                v = schema_identity(load(text=text))[0]')),
    ],
    "test_git_refusals": [
        ("history not checked", _edit("            if probs:\n                raise cls.Error(\"%s's "
                                      "history", "            if False:\n                raise "
                                      "cls.Error(\"%s's history")),
        ("table not checked", _edit("            probs = check_identity(db) + check_table(db, v, "
                                    "schema_pages)", "            probs = check_identity(db)")),
        ("unversioned not checked", _edit("        probs = check_unversioned(entries, unversioned)",
                                          "        probs = []")),
        ("git errors not the set's", _edit("            raise cls._error(e) from e",
                                           "            raise")),
        ("unversioned name not checked", _edit("                or any(l[1] != name for l in "
                                               "lay.values() if l)):", "                ):")),
    ],
    "test_decoder": [
        ("pages before the first schema page decoded",
         _edit('            return self._bad(frame_id, t, "before the first schema page")',
               '            return self.schemas.head().db.get_message_by_frame_id(frame_id)'
               '.decode(data, **decode_kw)')),
        ("unversioned moves through the schema path",
         _edit("        if frame_id in self.schemas.unversioned_table:", "        if False:")),
        ("schema byte ignored", _edit("            e = self.schemas.get(data[byte])",
                                      "            e = self.schemas.head()")),
        ("switches not recorded", _edit("                self.switches.append((t, e.version))\n",
                                        "")),
        ("unknown schema falls back", _edit("        if e is None:\n            raise self.Unknown(",
                                            "        if e is None:\n            return self.head()\n"
                                            "            raise self.Unknown(")),
        ("short page not caught", _edit("            if len(data) <= byte:", "            if False:")),
        ("the project's Undecodable not used", _edit("        u = self.Undecodable(fid, t, why)",
                                                     "        u = Undecodable(fid, t, why)")),
        ("undecodable not counted", _edit("        self.undecodable.append(u)\n", "")),
    ],
    "test_choices": [
        ("choices decoded by default", _edit("    decode_choices = False\n",
                                             "    decode_choices = True\n")),
        ("the class attribute ignored",
         _edit('        decode_kw.setdefault("decode_choices", self.decode_choices)',
               '        decode_kw.setdefault("decode_choices", False)')),
    ],
    "test_identity": [
        ("dirty DBC passes", _edit("    if dirty:\n        raise error(", "    if False:\n"
                                   "        raise error(")),
        ("identity not checked", _edit("            if self.identity is not None and e.hash != "
                                       "self.identity[\"dbc_hash\"]:", "            if False:")),
        ("the set's Error not used", _edit("        raise (e if isinstance(e, err) else err(str(e))) "
                                           "from e", "        raise")),
        ("harness commit is the DBC's", _edit("    return {\"harness_commit\": head,",
                                              "    return {\"harness_commit\": e.commit,")),
    ],
    "test_export": [
        ("extra keys dropped", _edit("        man.update(extra)\n", "")),
        ("extra may replace the manifest's keys", _edit("        if clash:\n            raise",
                                                        "        if False:\n            raise")),
        ("identity not checked on read",
         _edit("            if e.hash != s.identity[\"dbc_hash\"]:", "            if False:")),
        ("export DBCs not checked", _edit("            if probs:\n                raise cls.Error("
                                          "\"schema %s (%s, %s): %s\"",
                                          "            if False:\n                raise cls.Error("
                                          "\"schema %s (%s, %s): %s\"")),
    ],
    "test_renames": [
        ("renames not followed", _edit("                while n in step and n not in seen:",
                                       "                while False:")),
    ],
    "test_decode_pages": [
        ("not sorted by time", _edit("    for t, i, d in sorted(frames, key=lambda f: f[0]):",
                                     "    for t, i, d in frames:")),
        ("the decoder class ignored", _edit("    dec = (decoder or Decoder)(schemas, identity)",
                                            "    dec = Decoder(schemas, identity)")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""))
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-18s %-44s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-44s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
