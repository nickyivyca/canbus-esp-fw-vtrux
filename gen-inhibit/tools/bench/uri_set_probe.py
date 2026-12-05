#!/usr/bin/env python3
"""shared/web_ota SPEC N13, first bullet: the image built on the move must have the same set
of URIs and methods as before the move. This tool records that set on the device, compares
two records, and makes the two desk checks the reading of the set rests on.

    python3.13 -B uri_set_probe.py probe --elf A.elf [--elf B.elf]... --label L --out F.json
    python3.13 -B uri_set_probe.py compare --out F.json BEFORE.json AFTER.json
    python3.13 -B uri_set_probe.py desk --src DIR [--src DIR]... [--elf E.elf]... \\
        --nm <riscv32-esp-elf-nm> --objdump <riscv32-esp-elf-objdump> --out F.json

Gen-inhibit tester, 2026-12-05, the gen-inhibit reviewer's N13 queue and its answers to the
tester's design questions the same day:

probe (on the device, through the WiCAN's hotspot; no supply, no USB):
  - The candidate URIs are the URI-like strings in the ELFs given (candidates(): printable
    runs of 3 or more characters that match URI_RE, minus source paths, /dev/ and /spiffs/
    paths), plus EXTRA ("/" and the two URIs shared/wican W7 keeps unregistered), plus
    CONTROL, a made-up URI. Give every ELF the comparison covers, so both records probe the
    same list.
  - Each candidate gets a DELETE. ESP-IDF's httpd answers 404 when no handler has the URI
    and 405 when a handler has it for another method; no handler here is a DELETE handler,
    so the request reaches no handler. 404 is class "none".
  - Each URI that answered 405 gets a GET, except NO_GET (/check_status, which answers with
    the device's config: never used, reviewer 2026-10-20). 405 is class "not-GET"; any other
    answer is class "GET". Only the status line and headers are read; the body is never read
    (a handler's body can hold the config), and the connection is closed.
  - No POST is ever sent (reviewer, 2026-12-05: in mode 0 the flash gate lets the store
    handlers write, and a bad config.json makes stock restore its defaults). The OTA
    flasher and the reboot step cover the two POSTs N13 names.
  - Any other answer, or no answer after a rejoin, is a class of its own ("DELETE 200",
    "GET error: timeout", ...), which no comparison passes.
  - Passes repeat, PASS_GAP_S apart, until two in a row give the same classes, at most
    --passes. The record is ok only when two passes agree and CONTROL is "none" (a server
    that answers an unregistered URI with anything but 404 cannot be read this way).
  - The record names the image and the boot from /gen_inhibit before and after the passes
    (elf_sha256, uptime_ms, reset_reason, mode; nothing else from the page). A new boot
    during the passes (uptime lower after) makes the record not ok.

compare: PASS when both records are ok, name an image each, and the registered URIs (every
class but "none") are the same with the same class. A URI registered in one record that the
other did not probe FAILs, naming it: give both probes the same ELFs.

desk (from the source trees and the ELFs; no device):
  - One method per URI: every httpd_uri_t initialiser in the trees' .c files (".uri = "...",
    ... .method = HTTP_X"), wherever it is (compiled in or not). FAIL if one URI has two
    methods: the three classes read "not-GET" as POST only while each URI has one method
    (reviewer, 2026-12-05).
  - N5's server restart: the calls to RESTART_FUNCS in the trees' .c files, outside unit/
    and test/ folders, comments and the functions' own definitions; each call is named with
    the function it is in. A call from inside another restart function counts only if that
    one is called. In each ELF, each restart function's symbol (nm) and every direct
    reference to it in the disassembly (objdump) outside its own body. "unreachable" only
    when no call is in the trees and, in every ELF, the symbol is absent or has no
    reference; else "reachable", which goes to the reviewer before any host check.
  - Unit tests and test apps (unit/, test/, tests/, test_app/) are left out: they are not
    in the image. Give --src only the component folders the image builds from.

Exit: 0 PASS (probe: record ok), 1 FAIL, 2 refused (nothing sent / nothing judged).
GI_WICAN_HOST overrides the device's address (the harness test's fake, host:port);
GI_OTA_SETTINGS (the suite's settings.ota block) lets a failed request rejoin the hotspot
through gi_wifi once before it is retried.
"""
import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HOST = os.environ.get("GI_WICAN_HOST") or "192.168.80.1"
URI_RE = re.compile(r"^/[a-z][a-z0-9_.-]*(/[a-z0-9_.-]+)*$")
SKIP_SUFFIX = (".c", ".h", ".cpp", ".S", ".s")
SKIP_PREFIX = ("/dev/", "/spiffs/")
EXTRA = ("/", "/store_car_data", "/upload/car_data.json")
CONTROL = "/vtrux_uri_probe_none"
NO_GET = ("/check_status",)
PAGE_FIELDS = ("elf_sha256", "uptime_ms", "reset_reason", "mode")
PASS_GAP_S = 2.0
TIMEOUT_S = 5.0
RESTART_FUNCS = ("config_server_restart", "web_ota_server_restart")
SKIP_DIRS = ("unit", "test", "tests", "test_app", "build", ".git")


# ---------------------------------------------------------------------------------------
# candidates

def strings(data, n=3):
    """Printable ASCII runs of n or more bytes, as `strings -n` finds them."""
    return [m.group().decode("ascii") for m in re.finditer(rb"[\x20-\x7e]{%d,}" % n, data)]


def candidates(elfs):
    out = set(EXTRA)
    for p in elfs:
        with open(p, "rb") as fh:
            data = fh.read()
        for s in strings(data):
            if (URI_RE.match(s) and not s.endswith(SKIP_SUFFIX)
                    and not s.startswith(SKIP_PREFIX)):
                out.add(s)
    out.add(CONTROL)
    return sorted(out)


# ---------------------------------------------------------------------------------------
# the device

class Link:
    """Requests to the device; a failed one rejoins the hotspot once (GI_OTA_SETTINGS) and
    is retried."""

    def __init__(self, host=None):
        self.host = host or HOST
        self.rejoins = []
        self._cfg = None
        if os.environ.get("GI_OTA_SETTINGS"):
            import gi_wifi as GW
            self._gw = GW
            self._cfg = GW.from_env()

    def rejoin(self):
        if self._cfg is None:
            return False
        ok, why = self._gw.join(self._cfg)
        self.rejoins.append({"t": time.time(), "ok": ok, "why": why})
        return ok

    def head(self, method, uri):
        """(status, content_length) or (None, error text). The body is never read."""
        err = None
        for attempt in range(2):
            if attempt and not self.rejoin():
                break
            conn = http.client.HTTPConnection(self.host, timeout=TIMEOUT_S)
            try:
                conn.request(method, uri, headers={"Connection": "close"})
                r = conn.getresponse()
                return r.status, r.getheader("Content-Length")
            except (OSError, http.client.HTTPException) as e:
                err = "%s: %s" % (type(e).__name__, str(e)[:80])
            finally:
                conn.close()
        return None, err

    def page(self):
        """The PAGE_FIELDS of /gen_inhibit, or None."""
        for attempt in range(2):
            if attempt and not self.rejoin():
                break
            conn = http.client.HTTPConnection(self.host, timeout=8.0)
            try:
                conn.request("GET", "/gen_inhibit", headers={"Connection": "close"})
                r = conn.getresponse()
                body = r.read().decode("utf-8", "replace")
                p, _ = json.JSONDecoder().raw_decode(body.lstrip())
                if isinstance(p, dict):
                    return {f: p.get(f) for f in PAGE_FIELDS}
            except (OSError, http.client.HTTPException, ValueError):
                pass
            finally:
                conn.close()
        return None


def classify(link, uri):
    """(class, detail) for one URI."""
    st, extra = link.head("DELETE", uri)
    detail = {"DELETE": st if st is not None else extra}
    if st == 404:
        return "none", detail
    if st != 405:
        return ("DELETE %s" % st) if st is not None else ("DELETE error: %s" % extra), detail
    if uri in NO_GET:
        return "registered, GET not sent", detail
    st, extra = link.head("GET", uri)
    detail["GET"] = st if st is not None else extra
    if st is None:
        return "GET error: %s" % extra, detail
    if st == 405:
        return "not-GET", detail
    detail["GET_length"] = extra
    return "GET", detail


def probe(link, uris, passes, gap=None):
    runs = []
    for i in range(passes):
        if i:
            time.sleep(PASS_GAP_S if gap is None else gap)
        t0 = time.time()
        run = {}
        details = {}
        for u in uris:
            run[u], details[u] = classify(link, u)
        runs.append({"t0": t0, "t1": time.time(), "classes": run, "details": details})
        if len(runs) >= 2 and runs[-1]["classes"] == runs[-2]["classes"]:
            return runs, True
    return runs, False


def cmd_probe(a):
    try:
        link = Link()
    except Exception as e:  # noqa: BLE001  gi_wifi's Refused, or no core
        print("REFUSED: %s (nothing sent)" % e)
        return 2
    try:
        uris = candidates(a.elf)
    except OSError as e:
        print("REFUSED: %s (nothing sent)" % e)
        return 2
    before = link.page()
    if before is None:
        print("REFUSED: /gen_inhibit cannot be read (nothing else sent)")
        return 2
    runs, stable = probe(link, uris, a.passes)
    after = link.page()
    last = runs[-1]["classes"]
    why = []
    if not stable:
        why.append("no two passes in a row agreed in %d" % a.passes)
    if last.get(CONTROL) != "none":
        why.append("the control %s answered %r, not 404: an unregistered URI cannot be told "
                   "from a registered one" % (CONTROL, last.get(CONTROL)))
    if after is None:
        why.append("/gen_inhibit cannot be read after the passes")
    elif (isinstance(after.get("uptime_ms"), int) and isinstance(before.get("uptime_ms"), int)
          and after["uptime_ms"] < before["uptime_ms"]):
        why.append("a new boot during the passes (uptime_ms %s -> %s)"
                   % (before["uptime_ms"], after["uptime_ms"]))
    if not before.get("elf_sha256"):
        why.append("the page names no elf_sha256")
    rec = {"tool": "uri_set_probe", "label": a.label, "host": link.host, "elfs": [
        os.path.basename(p) for p in a.elf], "candidates": uris, "page_before": before,
        "page_after": after, "passes": runs, "stable": stable, "rejoins": link.rejoins,
        "set": {u: c for u, c in sorted(last.items()) if c != "none"},
        "ok": not why, "why": why}
    with open(a.out, "w") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
    print("%s: image %s, uptime_ms %s -> %s, %d candidates, %d passes"
          % (a.label, before.get("elf_sha256"), before.get("uptime_ms"),
             (after or {}).get("uptime_ms"), len(uris), len(runs)))
    for u, c in rec["set"].items():
        print("  %-28s %s" % (u, c))
    print("%s%s" % ("OK" if rec["ok"] else "NOT OK: ", "; ".join(why)))
    return 0 if rec["ok"] else 1


# ---------------------------------------------------------------------------------------
# compare

def compare(a, b):
    """(ok, lines) for two probe records."""
    lines = []
    for name, r in (("before", a), ("after", b)):
        if not r.get("ok"):
            lines.append("FAIL the %s record is not ok: %s" % (name, "; ".join(r.get("why") or ["?"])))
        if not (r.get("page_before") or {}).get("elf_sha256"):
            lines.append("FAIL the %s record names no image" % name)
    sa, sb = a.get("set") or {}, b.get("set") or {}
    ca, cb = set(a.get("candidates") or ()), set(b.get("candidates") or ())
    for u in sorted(set(sa) | set(sb)):
        if u in sa and u not in cb:
            lines.append("FAIL %s is %s before and was not probed after" % (u, sa[u]))
        elif u in sb and u not in ca:
            lines.append("FAIL %s is %s after and was not probed before" % (u, sb[u]))
        elif sa.get(u, "none") != sb.get(u, "none"):
            lines.append("FAIL %s: %s before, %s after" % (u, sa.get(u, "none"), sb.get(u, "none")))
    ok = not lines
    if ok:
        lines.append("PASS the same %d URIs with the same classes: %s"
                     % (len(sa), ", ".join("%s %s" % kv for kv in sorted(sa.items()))))
    return ok, lines


def cmd_compare(a):
    try:
        ra, rb = (json.load(open(p)) for p in a.records)
    except (OSError, ValueError) as e:
        print("REFUSED: %s" % e)
        return 2
    ok, lines = compare(ra, rb)
    rec = {"tool": "uri_set_probe compare", "records": [os.path.basename(p) for p in a.records],
           "images": [(r.get("page_before") or {}).get("elf_sha256") for r in (ra, rb)],
           "ok": ok, "lines": lines}
    with open(a.out, "w") as fh:
        json.dump(rec, fh, indent=1)
    print("\n".join(lines))
    return 0 if ok else 1


# ---------------------------------------------------------------------------------------
# desk

INIT_RE = re.compile(r"\{[^{}]*?\.uri\s*=\s*\"([^\"]*)\"[^{}]*?\.method\s*=\s*(HTTP_[A-Z_]+)[^{}]*\}",
                     re.S)
INIT_RE2 = re.compile(r"\{[^{}]*?\.method\s*=\s*(HTTP_[A-Z_]+)[^{}]*?\.uri\s*=\s*\"([^\"]*)\"[^{}]*\}",
                      re.S)
FUNC_DEF_RE = re.compile(r"^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\([^;]*$")


def c_files(dirs):
    for d in dirs:
        for root, sub, files in os.walk(d):
            sub[:] = sorted(s for s in sub if s not in SKIP_DIRS)
            for f in sorted(files):
                if f.endswith(".c"):
                    yield os.path.join(root, f)


def strip_comments(text, blank_strings=False):
    """The text with comments blanked (newlines kept); with blank_strings, the insides of
    string and character literals too (a brace in a JSON format string is not a block)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            body = text[i + 1:j]
            out.append(c + (re.sub(r"[^\n]", " ", body) if blank_strings else body)
                       + text[j:j + 1])
            i = j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(ch if ch == "\n" else " " for ch in text[i:j]))
            i = j
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def uri_methods(dirs):
    """{uri: {method: [file:line, ...]}} from every httpd_uri_t initialiser."""
    found = {}
    for p in c_files(dirs):
        text = strip_comments(open(p, encoding="utf-8", errors="replace").read())
        seen = set()
        for rx, ui, mi in ((INIT_RE, 1, 2), (INIT_RE2, 2, 1)):
            for m in rx.finditer(text):
                if m.start() in seen:
                    continue
                seen.add(m.start())
                line = text.count("\n", 0, m.start()) + 1
                found.setdefault(m.group(ui), {}).setdefault(m.group(mi), []).append(
                    "%s:%d" % (p, line))
    return found


def restart_calls(dirs, funcs=RESTART_FUNCS):
    """[(func, enclosing function, file:line)] for every call of one of funcs."""
    calls = []
    rx = re.compile(r"\b(%s)\s*\(" % "|".join(map(re.escape, funcs)))
    for p in c_files(dirs):
        text = strip_comments(open(p, encoding="utf-8", errors="replace").read(), True)
        current, depth = None, 0
        for ln, line in enumerate(text.split("\n"), 1):
            if depth == 0:
                m = FUNC_DEF_RE.match(line)
                if m:
                    current = m.group(1)
            for m in rx.finditer(line):
                if depth == 0:
                    continue    # a declaration or the definition's own line
                calls.append((m.group(1), current, "%s:%d" % (p, ln)))
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                depth = 0
    return calls


def reachable_from_source(calls, funcs=RESTART_FUNCS):
    """The restart functions some call reaches: a call from outside every restart function,
    or from inside one that is itself reached."""
    reached = set()
    changed = True
    while changed:
        changed = False
        for f, enc, _ in calls:
            if f not in reached and (enc not in funcs or enc in reached):
                reached.add(f)
                changed = True
    return reached


def elf_refs(elf, nm, objdump, funcs=RESTART_FUNCS):
    """{func: {"present": bool, "refs": [disassembly lines]}} for one ELF."""
    syms = subprocess.run([nm, elf], capture_output=True, text=True, check=True).stdout
    present = {f: bool(re.search(r"\s%s$" % re.escape(f), syms, re.M)) for f in funcs}
    out = {f: {"present": present[f], "refs": []} for f in funcs}
    if not any(present.values()):
        return out
    dis = subprocess.run([objdump, "-d", elf], capture_output=True, text=True, check=True).stdout
    current = None
    for line in dis.split("\n"):
        m = re.match(r"^[0-9a-f]+ <([^>]+)>:$", line)
        if m:
            current = m.group(1)
            continue
        for f in funcs:
            if present[f] and ("<%s>" % f in line or "<%s+" % f in line) and current != f:
                out[f]["refs"].append("%s: %s" % (current, line.strip()))
    return out


def desk(dirs, elfs, nm, objdump):
    rec = {"src": dirs, "elfs": [os.path.basename(e) for e in elfs]}
    lines = []
    um = uri_methods(dirs)
    rec["uri_methods"] = um
    two = {u: m for u, m in um.items() if len(m) > 1}
    if not um:
        lines.append("FAIL no httpd_uri_t initialiser found in %s" % ", ".join(dirs))
    for u, m in sorted(two.items()):
        lines.append("FAIL %s has %d methods: %s" % (u, len(m), "; ".join(
            "%s at %s" % (k, ", ".join(v)) for k, v in sorted(m.items()))))
    if um and not two:
        lines.append("PASS one method per URI, %d URIs in the trees" % len(um))
    calls = restart_calls(dirs)
    reached = reachable_from_source(calls)
    rec["restart_calls"] = calls
    rec["restart_reached_in_source"] = sorted(reached)
    refs = {}
    for e in elfs:
        refs[os.path.basename(e)] = elf_refs(e, nm, objdump)
    rec["restart_elf"] = refs
    elf_reached = sorted("%s in %s" % (f, e) for e, d in refs.items() for f, v in d.items()
                         if v["present"] and v["refs"])
    for f, enc, where in calls:
        lines.append("INFO %s called in %s at %s" % (f, enc, where))
    for e, d in sorted(refs.items()):
        for f, v in sorted(d.items()):
            lines.append("INFO %s: %s %s" % (e, f, "absent" if not v["present"] else
                                            "present, %d direct references" % len(v["refs"])))
    rec["restart"] = "reachable" if (reached or elf_reached) else "unreachable"
    if rec["restart"] == "unreachable":
        lines.append("PASS N5's server restart is unreachable: no call in the trees outside "
                     "the restart functions, and no reference in %s" % (
                         ", ".join(rec["elfs"]) or "no ELF"))
    else:
        lines.append("FAIL N5's server restart is reachable (%s): tell the reviewer before "
                     "a host check" % ", ".join(sorted(reached) + elf_reached))
    rec["lines"] = lines
    rec["ok"] = not any(l.startswith("FAIL") for l in lines)
    return rec


def cmd_desk(a):
    for d in a.src:
        if not os.path.isdir(d):
            print("REFUSED: %s is not a folder" % d)
            return 2
    try:
        rec = desk(a.src, a.elf, a.nm, a.objdump)
    except (OSError, subprocess.CalledProcessError) as e:
        print("REFUSED: %s" % e)
        return 2
    with open(a.out, "w") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
    print("\n".join(rec["lines"]))
    return 0 if rec["ok"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("probe")
    p.add_argument("--elf", action="append", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--passes", type=int, default=5)
    c = sp.add_parser("compare")
    c.add_argument("--out", required=True)
    c.add_argument("records", nargs=2)
    d = sp.add_parser("desk")
    d.add_argument("--src", action="append", required=True)
    d.add_argument("--elf", action="append", default=[])
    d.add_argument("--nm", required=True)
    d.add_argument("--objdump", required=True)
    d.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {"probe": cmd_probe, "compare": cmd_compare, "desk": cmd_desk}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
