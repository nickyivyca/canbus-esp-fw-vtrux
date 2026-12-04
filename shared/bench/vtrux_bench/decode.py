"""Diag DBC schema identity (toolkit item 10, first part).

A diag DBC carries two database attributes:

    DiagSchemaVersion  INT     the schema byte its frames carry
    DiagSchemaHash     STRING  layout_hash() of the DBC itself

layout_hash() is the first 16 hex characters of SHA-256 over a canonical
text of the parsed database: everything that changes how a frame decodes
or what a decoded value is called, and nothing else. Names are in it (user
ruling, 2026-10-19): the judges read by name, so to a decoder a rename is
a layout change, and two DBCs on one schema byte that differ in a name
would decode one capture two ways. A rename therefore needs a schema bump;
the signal's RenamedFrom attribute lists its earlier names, oldest first.

The canonical text, UTF-8, one line each, "\\n" after every line:

    M|<frame id, decimal>|<name>|<dlc>|<extended 0/1>
    S|<name>|<start bit as written>|<length>|<le/be>|<u/s/f>|<scale>|<offset>|<mux>
    C|<value>=<name>

Messages sorted by frame id (then extended flag); each message's signals
follow it, sorted by start bit then name; each signal's choices follow it,
sorted by value. Scale and offset are repr(float(x)), so the hash does not
depend on whether cantools keeps an integral 1.0 as int. <mux> is "-",
"M" for a multiplexer, or "m<id>[,<id>...]@<multiplexer>". "f" is an IEEE
float signal. Left out: comments, units, ranges, nodes, senders and
receivers, and every attribute (cycle times included). A choice name
holding "|", "=" or a line break is refused rather than escaped, so the
lines stay readable.

Agreed between both testers and both reviewers, 2026-10-19. Changing any
of it changes every hash: the golden test in tests/test_decode.py pins it.

check_identity(db) checks one DBC; check_history(repo, path) checks the
DBC across its git history: every commit carries both attributes, its
DiagSchemaHash equals its layout_hash, and each DiagSchemaVersion has one
hash. It refuses a shallow clone, whose history is incomplete.

DECODING BY SIGNAL NAME (toolkit item 10, second part; the gen-inhibit
reviewer's batch of 2026-12-03, group (b) item 12, read by the
charge-interposer reviewer; gen-inhibit tester, 2026-12-04). Moved from
gen-inhibit's gi_diag.py. The project gives its table: schema_pages, frame
id -> (signal name, payload byte) of each page that carries the schema byte,
and unversioned, frame id -> message name of each frame outside the schema.

  SchemaSet.from_git(repo, path, schema_pages, unversioned=None)
        one DBC per DiagSchemaVersion, read with `git show` from the DBC's
        history (path repo-relative), never from a working tree. Refused
        unless check_history is clean, each DBC's schema signals sit where
        schema_pages says (8 bits, little-endian, unsigned, scale 1,
        offset 0), and each unversioned frame has the same layout in every
        DBC. The latest commit of each version is kept; head_version is the
        version at HEAD.
  SchemaSet.from_export(folder, schema_pages, unversioned=None) and
  set.export(folder, identity=None, extra=None)
        the set for a copy with no git: one DBC per version and
        manifest.json (source, path, head_version, schemas [version,
        commit, hash, file], identity, and the caller's extra keys).
        from_export checks each DBC again as from_git does, and the
        manifest's identity against its schema.
  set.get(version), head(), unversioned(frame_id), frame_ids(), renames()
        get refuses a schema byte no DBC states (UnknownSchema), never
        decoding with a fallback; renames follows each signal's
        RenamedFrom to its current name.
  Decoder(schemas, identity=None).feed(frame_id, data, t=None, **decode_kw)
        one capture's pages in order: a dict of signals by name, None for
        a frame no DBC has, or an Undecodable (counted in .undecodable,
        false in a test): a page without a schema byte before the first
        schema page, a schema page too short for its byte, or a frame not
        in the current schema. A schema page switches the schema
        (.switches); an unversioned frame decodes at any point and never
        moves it. With identity (run_identity's dict), a schema page whose
        DBC is not the one named is refused (SchemaMismatch). Choices are
        not decoded unless asked: decode_choices is False by default (the
        charge-interposer's must-keep, 2026-11-25); a subclass may change
        the class attribute decode_choices.
  decode_pages(frames, schemas, identity=None, decoder=None, **decode_kw)
        [(t, id, data)] -> ([(t, id, page)], decoder), in time order.
  check_committed(repo, path) and run_identity(repo, path, schemas)
        a DBC with changes not committed is refused; run_identity gives
        what a run records: harness_commit, dbc_path, dbc_commit,
        dbc_version, dbc_hash.

A project keeps its own exception classes by subclassing: SchemaSet.Error
(every refusal of the set, git's included) and SchemaSet.Unknown, and
Decoder.Mismatch and Decoder.Undecodable, are class attributes, by default
DecodeError, UnknownSchema, SchemaMismatch and Undecodable.

Needs cantools (imported when used); the rest of the toolkit is stdlib.
"""

import hashlib
import json
import os
import re
import subprocess

VERSION_ATTR = "DiagSchemaVersion"
HASH_ATTR = "DiagSchemaHash"
RENAMED_ATTR = "RenamedFrom"
HASH_CHARS = 16
# Characters a choice name (free DBC text) may not hold: they would let two
# different layouts give the same lines (gen-inhibit tester, 2026-10-19).
# Message and signal names are DBC identifiers and cannot hold them.
UNSAFE = ("|", "=", "\n", "\r")


class DecodeError(Exception):
    pass


def _num(x):
    return repr(float(x))


def _msg_line(m):
    return "M|%d|%s|%d|%d" % (m.frame_id, m.name, m.length,
                              1 if m.is_extended_frame else 0)


def _mux(s):
    if s.is_multiplexer:
        return "M"
    if s.multiplexer_ids:
        return "m%s@%s" % (",".join(str(i) for i in sorted(s.multiplexer_ids)),
                           s.multiplexer_signal)
    return "-"


def _sig_line(s):
    kind = "f" if s.is_float else ("s" if s.is_signed else "u")
    order = "be" if s.byte_order == "big_endian" else "le"
    return "S|%s|%d|%d|%s|%s|%s|%s|%s" % (
        s.name, s.start, s.length, order, kind, _num(s.scale),
        _num(s.offset), _mux(s))


def _choice_lines(s):
    out = []
    for v, n in sorted((s.choices or {}).items(), key=lambda kv: int(kv[0])):
        n = str(n)
        if any(ch in n for ch in UNSAFE):
            raise DecodeError("choice %d of %s is %r: a choice name holding "
                              "'|', '=' or a line break is refused, as it "
                              "would make two layouts give the same lines"
                              % (int(v), s.name, n))
        out.append("C|%d=%s" % (int(v), n))
    return out


def canonical_text(db):
    out = []
    for m in sorted(db.messages,
                    key=lambda m: (m.frame_id, m.is_extended_frame)):
        out.append(_msg_line(m))
        for s in sorted(m.signals, key=lambda s: (s.start, s.name)):
            out.append(_sig_line(s))
            out.extend(_choice_lines(s))
    return "".join(line + "\n" for line in out)


def layout_hash(db):
    return hashlib.sha256(
        canonical_text(db).encode("utf-8")).hexdigest()[:HASH_CHARS]


def load(path=None, text=None):
    import cantools
    if text is not None:
        return cantools.database.load_string(text, "dbc")
    return cantools.database.load_file(path)


def schema_identity(db):
    """-> (DiagSchemaVersion or None, DiagSchemaHash or None)."""
    attrs = db.dbc.attributes if db.dbc else {}
    v = attrs.get(VERSION_ATTR)
    h = attrs.get(HASH_ATTR)
    return (v.value if v is not None else None,
            h.value if h is not None else None)


def check_identity(db):
    """-> list of problems (empty: the DBC states its schema and its hash
    is its own)."""
    v, h = schema_identity(db)
    probs = []
    if not isinstance(v, int) or isinstance(v, bool):
        probs.append("no integer %s attribute (got %r)" % (VERSION_ATTR, v))
    actual = layout_hash(db)
    if h is None:
        probs.append("no %s attribute (layout_hash is %s)" % (HASH_ATTR,
                                                              actual))
    elif h != actual:
        probs.append("%s says %s, layout_hash is %s" % (HASH_ATTR, h, actual))
    return probs


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True)
    if r.returncode != 0:
        raise DecodeError("git %s: %s" % (" ".join(args),
                                          r.stderr.decode("utf-8", "replace")
                                          .strip()[-300:]))
    return r.stdout


def history(repo, path):
    """-> [(commit, version, stated hash, layout_hash, problems)], oldest
    first, for every commit that touched `path` (repo-relative)."""
    if _git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise DecodeError("%s is a shallow clone: the DBC's history is "
                          "incomplete (clones that run suites need full "
                          "history)" % repo)
    commits = _git(repo, "log", "--reverse", "--format=%H", "--",
                   path).decode().split()
    out = []
    for c in commits:
        try:
            text = _git(repo, "show", "%s:%s" % (c, path)).decode("utf-8")
        except DecodeError:
            continue        # the commit deleted it
        db = load(text=text)
        v, h = schema_identity(db)
        out.append((c, v, h, layout_hash(db), check_identity(db)))
    return out


def check_history(repo, path):
    """-> list of problems across the DBC's git history: any commit whose
    identity is wrong, and any DiagSchemaVersion with more than one
    layout."""
    rows = history(repo, path)
    if not rows:
        return ["%s has no history in %s" % (path, repo)]
    probs = ["%s: %s" % (c[:10], "; ".join(p)) for c, _v, _h, _a, p in rows
             if p]
    return probs + _layout_conflicts(rows)


def _layout_conflicts(rows):
    """Each DiagSchemaVersion has one layout across the history."""
    seen = {}
    for c, v, _h, actual, _p in rows:
        seen.setdefault(v, {}).setdefault(actual, c)
    return ["%s %s has %d layouts: %s" % (
                VERSION_ATTR, v, len(hashes),
                ", ".join("%s (first at %s)" % (h, c[:10])
                          for h, c in hashes.items()))
            for v, hashes in sorted(seen.items(), key=lambda kv: str(kv[0]))
            if len(hashes) > 1]


# ---------------------------------------------------------------- schema sets

class UnknownSchema(DecodeError):
    """A schema byte no DBC in the set states: refused, never decoded."""


class SchemaMismatch(DecodeError):
    """A schema page whose DBC is not the one the run record names."""


class Undecodable(object):
    """A page that could not be decoded, with why. False in a test: a judge
    that needs this page reads ERROR, never "absent"."""
    __slots__ = ("frame_id", "t", "reason")

    def __init__(self, frame_id, t, reason):
        self.frame_id, self.t, self.reason = frame_id, t, reason

    def __bool__(self):
        return False

    def __repr__(self):
        return "Undecodable(0x%03X, %r, %s)" % (self.frame_id, self.t, self.reason)


def toplevel(repo):
    """The root of the worktree holding repo: a DBC path is repo-relative, and
    git reads a pathspec against -C's folder."""
    return os.path.normpath(_git(repo, "rev-parse", "--show-toplevel").decode().strip())


def check_table(db, version, schema_pages):
    """Problems with where this DBC puts the schema byte, against schema_pages."""
    probs = []
    for fid, (name, byte) in sorted(schema_pages.items()):
        try:
            sig = db.get_message_by_frame_id(fid).get_signal_by_name(name)
        except KeyError:
            probs.append("schema %s: no signal %s on 0x%03X" % (version, name, fid))
            continue
        got = (sig.start, sig.length, sig.byte_order, sig.is_signed, float(sig.scale),
               float(sig.offset))
        want = (byte * 8, 8, "little_endian", False, 1.0, 0.0)
        if got != want:
            probs.append("schema %s: %s on 0x%03X is %r, the table says byte %d (%r)"
                         % (version, name, fid, got, byte, want))
    return probs


def message_layout(db, frame_id):
    """A message's layout, everything that decides its decode, or None if absent."""
    try:
        m = db.get_message_by_frame_id(frame_id)
    except KeyError:
        return None
    sigs = []
    for g in sorted(m.signals, key=lambda x: x.name):
        ch = sorted((int(k), str(v)) for k, v in (g.choices or {}).items())
        sigs.append((g.name, g.start, g.length, g.byte_order, g.is_signed, float(g.scale),
                     float(g.offset), g.minimum, g.maximum, g.unit, tuple(ch)))
    return (m.frame_id, m.name, m.length, tuple(sigs))


def check_unversioned(entries, unversioned):
    """Problems: a frame outside the schema whose layout is not the same in
    every DBC of entries ({version: Entry}), or absent, or misnamed."""
    probs = []
    for fid, name in sorted((unversioned or {}).items()):
        lay = {v: message_layout(e.db, fid) for v, e in entries.items()}
        if (len(set(lay.values())) > 1 or None in lay.values()
                or any(l[1] != name for l in lay.values() if l)):
            probs.append("0x%03X %s is outside the schema but its layout differs between "
                         "the DBCs (%s)"
                         % (fid, name, ", ".join(
                             "schema %s: %s" % (v, "absent" if lay[v] is None else
                                                "%s, %d signals" % (lay[v][1], len(lay[v][3])))
                             for v in sorted(lay))))
    return probs


class Entry(object):
    __slots__ = ("version", "commit", "hash", "text", "db")

    def __init__(self, version, commit, hash_, text, db):
        self.version, self.commit, self.hash, self.text, self.db = (version, commit, hash_,
                                                                    text, db)


class SchemaSet(object):
    """One DBC per DiagSchemaVersion: from_git() or from_export()."""

    Error = DecodeError
    Unknown = UnknownSchema
    MANIFEST = "manifest.json"
    KEYS = ("source", "path", "head_version", "schemas", "identity")

    def __init__(self, entries, source, schema_pages, unversioned=None, head_version=None,
                 identity=None, path=None):
        self.entries = dict(entries)
        self.source = source
        self.schema_pages = dict(schema_pages)
        self.unversioned_table = dict(unversioned or {})
        self.head_version = head_version
        self.identity = identity        # the exporting tree's run_identity, for an export
        self.path = path
        self._renames = None

    @classmethod
    def _error(cls, e):
        return e if isinstance(e, cls.Error) else cls.Error(str(e))

    @classmethod
    def from_git(cls, repo, path, schema_pages, unversioned=None):
        try:
            repo = toplevel(repo)
            probs = check_history(repo, path)
            if probs:
                raise cls.Error("%s's history in git is not clean: %s" % (path, "; ".join(probs)))
            rows = {}
            for c, v, h, _actual, _p in history(repo, path):
                text = _git(repo, "show", "%s:%s" % (c, path)).decode("utf-8")
                rows[v] = (c, h, text)      # oldest first: the latest commit of each version stays
            head = _git(repo, "log", "-1", "--format=%H", "HEAD", "--", path).decode().strip()
        except DecodeError as e:
            raise cls._error(e) from e
        head_v = next((v for v, (c, _h, _t) in rows.items() if c == head), None)
        return cls._build(rows, "git %s" % repo, head_v, schema_pages, unversioned, path=path)

    @classmethod
    def from_export(cls, folder, schema_pages, unversioned=None):
        with open(os.path.join(folder, cls.MANIFEST), encoding="utf-8") as fh:
            man = json.load(fh)
        rows = {}
        for row in man["schemas"]:
            with open(os.path.join(folder, row["file"]), encoding="utf-8", newline="") as fh:
                rows[row["version"]] = (row["commit"], row["hash"], fh.read())
        s = cls._build(rows, "export %s" % folder, man.get("head_version"), schema_pages,
                       unversioned, path=man.get("path"))
        s.identity = man.get("identity")
        if s.identity is not None:
            e = s.get(s.identity["dbc_version"])
            if e.hash != s.identity["dbc_hash"]:
                raise cls.Error("export %s: its identity names %s, its schema %s is %s"
                                % (folder, s.identity["dbc_hash"], e.version, e.hash))
        return s

    @classmethod
    def _build(cls, rows, source, head_version, schema_pages, unversioned, path=None):
        entries = {}
        for v, (c, h, text) in rows.items():
            db = load(text=text)
            sv, sh = schema_identity(db)
            probs = check_identity(db) + check_table(db, v, schema_pages)
            if sv != v:
                probs.append("states DiagSchemaVersion %r, filed as %r" % (sv, v))
            if sh != h:
                probs.append("states DiagSchemaHash %r, filed as %r" % (sh, h))
            if probs:
                raise cls.Error("schema %s (%s, %s): %s" % (v, c[:10], source, "; ".join(probs)))
            entries[v] = Entry(v, c, h, text, db)
        if not entries:
            raise cls.Error("no diag DBC in %s" % source)
        probs = check_unversioned(entries, unversioned)
        if probs:
            raise cls.Error("%s: %s" % (source, "; ".join(probs)))
        return cls(entries, source, schema_pages, unversioned, head_version, path=path)

    def get(self, version):
        e = self.entries.get(version)
        if e is None:
            raise self.Unknown("schema byte %r: no DBC in %s states it (known: %s)"
                               % (version, self.source,
                                  ", ".join(str(v) for v in sorted(self.entries))))
        return e

    def head(self):
        """The DBC at HEAD (from git) or at the export's HEAD."""
        if self.head_version is None:
            raise self.Error("%s has no HEAD schema" % self.source)
        return self.get(self.head_version)

    def unversioned(self, frame_id):
        """A frame outside the schema: its message, the same in every DBC (_build checks)."""
        v = self.head_version if self.head_version in self.entries else max(self.entries)
        return self.entries[v].db.get_message_by_frame_id(frame_id)

    def frame_ids(self):
        return frozenset(m.frame_id for e in self.entries.values() for m in e.db.messages)

    def renames(self):
        """{earlier name: current name}, from every DBC's RenamedFrom, followed to the end."""
        if self._renames is None:
            step = {}
            for v in sorted(self.entries):
                for m in self.entries[v].db.messages:
                    for s in m.signals:
                        a = (s.dbc.attributes if s.dbc else {}).get(RENAMED_ATTR)
                        for old in re.split(r"[,\s]+", str(a.value if a is not None else "")):
                            if old and old != s.name:
                                step[old] = s.name
            out = {}
            for old in step:
                n, seen = old, set()
                while n in step and n not in seen:
                    seen.add(n)
                    n = step[n]
                out[old] = n
            self._renames = out
        return self._renames

    def export(self, folder, identity=None, extra=None):
        """Write the set to folder: one DBC per version and the manifest, with the
        caller's extra keys (none of KEYS). -> folder."""
        extra = dict(extra or {})
        clash = sorted(set(extra) & set(self.KEYS))
        if clash:
            raise self.Error("export: extra keys %s are the manifest's own" % ", ".join(clash))
        os.makedirs(folder, exist_ok=True)
        stem = os.path.splitext(os.path.basename(self.path))[0] if self.path else "diag"
        rows = []
        for v in sorted(self.entries):
            e = self.entries[v]
            fn = "%s_schema%d.dbc" % (stem, v)
            with open(os.path.join(folder, fn), "w", encoding="utf-8", newline="") as fh:
                fh.write(e.text)
            rows.append({"version": v, "commit": e.commit, "hash": e.hash, "file": fn})
        man = {"source": self.source, "path": self.path, "head_version": self.head_version,
               "schemas": rows, "identity": identity}
        man.update(extra)
        with open(os.path.join(folder, self.MANIFEST), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(man, fh, indent=1)
            fh.write("\n")
        return folder


def check_committed(repo, path, error=DecodeError):
    """Refuse (error) a DBC whose working-tree file differs from HEAD's."""
    repo = toplevel(repo)
    dirty = _git(repo, "status", "--porcelain", "--", path).decode().strip()
    if dirty:
        raise error("%s has uncommitted changes (%s): a run decodes only a committed DBC"
                    % (path, dirty))
    return repo


def run_identity(repo, path, schemas):
    """What a live run's record keeps about its decoder. Refuses a DBC with
    changes not committed, with the set's own Error."""
    err = type(schemas).Error
    try:
        repo = check_committed(repo, path)
        head = _git(repo, "rev-parse", "HEAD").decode().strip()
    except DecodeError as e:
        raise (e if isinstance(e, err) else err(str(e))) from e
    e = schemas.head()
    return {"harness_commit": head, "dbc_path": path, "dbc_commit": e.commit,
            "dbc_version": e.version, "dbc_hash": e.hash}


class Decoder(object):
    """Decodes one capture's pages in order (see the module docstring)."""

    Mismatch = SchemaMismatch
    Undecodable = Undecodable
    decode_choices = False

    def __init__(self, schemas, identity=None):
        self.schemas = schemas
        self.identity = identity
        self.ids = schemas.frame_ids()
        self.version = None
        self.switches = []          # (t, version) at each change of schema
        self.undecodable = []       # Undecodable

    def _bad(self, fid, t, why):
        u = self.Undecodable(fid, t, why)
        self.undecodable.append(u)
        return u

    def feed(self, frame_id, data, t=None, **decode_kw):
        if frame_id not in self.ids:
            return None
        decode_kw.setdefault("decode_choices", self.decode_choices)
        data = bytes(data)
        if frame_id in self.schemas.unversioned_table:     # any time, never moves the schema
            return self.schemas.unversioned(frame_id).decode(data, **decode_kw)
        pages = self.schemas.schema_pages
        if frame_id in pages:
            byte = pages[frame_id][1]
            if len(data) <= byte:
                return self._bad(frame_id, t, "%d bytes, too short for its schema byte"
                                 % len(data))
            e = self.schemas.get(data[byte])
            if self.identity is not None and e.hash != self.identity["dbc_hash"]:
                raise self.Mismatch("schema byte %d picks %s (%s), the run record names %s (%s)"
                                    % (e.version, e.hash, e.commit[:10],
                                       self.identity["dbc_hash"],
                                       self.identity["dbc_commit"][:10]))
            if e.version != self.version:
                self.switches.append((t, e.version))
                self.version = e.version
        if self.version is None:
            return self._bad(frame_id, t, "before the first schema page")
        try:
            msg = self.schemas.get(self.version).db.get_message_by_frame_id(frame_id)
        except KeyError:
            return self._bad(frame_id, t, "not in schema %d" % self.version)
        return msg.decode(data, **decode_kw)

    def summary(self):
        by = {}
        for u in self.undecodable:
            by[u.reason] = by.get(u.reason, 0) + 1
        return {"schemas": [v for _t, v in self.switches], "undecodable": len(self.undecodable),
                "undecodable_by_reason": by}


def decode_pages(frames, schemas, identity=None, decoder=None, **decode_kw):
    """[(t, id, data)] (data bytes or hex) -> ([(t, id, page)], decoder): every
    page of a DBC id through one decoder (default Decoder), in time order; frames
    of other ids are left out."""
    dec = (decoder or Decoder)(schemas, identity)
    out = []
    for t, i, d in sorted(frames, key=lambda f: f[0]):
        if i not in dec.ids:
            continue
        out.append((t, i, dec.feed(i, bytes.fromhex(d) if isinstance(d, str) else bytes(d), t=t,
                                   **decode_kw)))
    return out, dec
