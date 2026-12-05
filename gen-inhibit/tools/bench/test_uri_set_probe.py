#!/usr/bin/env python3
"""Test of uri_set_probe.py (shared/web_ota SPEC N13's URI-set check), against a fake of
ESP-IDF's httpd on localhost and stand-in source trees and ELFs in the run's own scratch/
folder (removed when the run ends).

    python3.13 -B gen-inhibit/tools/bench/test_uri_set_probe.py

URI_SCRIPT names another copy of uri_set_probe.py to test (the mutant runner's). The fake
answers as httpd does: 404 when no handler has the URI, 405 when one has it for another
method, the handler's answer otherwise. It logs every request, so the test checks that no
POST is ever sent, that /check_status never gets a GET, and that no body is read (a GET
handler that holds its body back for seconds must not slow the probe). The test's own
failures print "FAIL test: "; the tool's lines in between are not the test's verdict.
Gen-inhibit tester, 2026-12-05.
"""
import importlib.util
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

FAILS = []
OKS = [0]


def check(cond, what):
    if cond:
        OKS[0] += 1
    else:
        FAILS.append(what)
        print("FAIL test: %s" % what)


# ---------------------------------------------------------------------------------------
# the fake httpd

BASE = {"/": "GET", "/gen_inhibit": "GET", "/gen_inhibit_set": "POST", "/check_status": "GET",
        "/store_config": "POST", "/ws": "GET", "/upload/ota.bin": "POST"}


class State:
    def __init__(self, table=None):
        self.table = dict(BASE if table is None else table)
        self.log = []
        self.lock = threading.Lock()
        self.page_reads = 0
        self.uptime = 100000
        self.reboot_after_page = None     # the page read after which uptime drops
        self.catch_all = False            # DELETE to anything answers 405
        self.delete_ok = set()            # URIs with a DELETE handler (answer 200)
        self.slow_get = set()             # URIs whose GET holds its body back
        self.per_pass = None              # callable(pass_no) -> table, a pass = a page-free run
        self.no_page = False
        self.elf = "e1f5" * 16

    def table_now(self):
        if self.per_pass is None:
            return self.table
        # a pass starts at each DELETE of the first candidate, "/"
        n = sum(1 for m, p in self.log if m == "DELETE" and p == "/")
        return self.per_pass(n)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", hold=0.0):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()
        if hold:
            time.sleep(hold)
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _any(self):
        st = self.server.st
        path = self.path.split("?")[0]
        with st.lock:
            st.log.append((self.command, path))
            table = st.table_now()
        if path == "/gen_inhibit" and self.command == "GET":
            if st.no_page:
                self._send(503)
                return
            with st.lock:
                st.page_reads += 1
                if st.reboot_after_page is not None and st.page_reads > st.reboot_after_page:
                    st.uptime = 500
                else:
                    st.uptime += 1000
                up = st.uptime
            self._send(200, json.dumps({"mode": 0, "uptime_ms": up, "reset_reason": "SW",
                                        "elf_sha256": st.elf, "ssid": "secret"}).encode())
            return
        if self.command == "DELETE" and path in st.delete_ok:
            self._send(200, b"deleted")
            return
        if self.command == "DELETE" and st.catch_all:
            self._send(405)
            return
        if path not in table:
            self._send(404, b"Nothing matches the given URI")
            return
        if table[path] != self.command:
            self._send(405, b"Request method for this URI is not handled by server")
            return
        self._send(200, b"x" * 10, hold=4.0 if path in st.slow_get else 0.0)

    do_GET = do_POST = do_DELETE = do_PUT = _any


def serve(st):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    srv.st = st
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------------------------------

def load(host):
    os.environ["GI_WICAN_HOST"] = host
    os.environ.pop("GI_OTA_SETTINGS", None)
    path = os.environ.get("URI_SCRIPT") or os.path.join(HERE, "uri_set_probe.py")
    spec = importlib.util.spec_from_file_location("uri_set_probe_t%d" % time.monotonic_ns(), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.PASS_GAP_S = 0.0
    return mod


def fake_elf(d, name, strs):
    p = os.path.join(d, name)
    with open(p, "wb") as fh:
        fh.write(b"\x7fELF\x01\x01" + b"\x00\x13".join(s.encode() for s in strs) + b"\x00")
    return p


ELF_STRS = ["/gen_inhibit", "/gen_inhibit_set", "/check_status", "/store_config", "/ws",
            "/upload/ota.bin", "/system_reboot", "/foo.c", "/dev/null", "/spiffs/config.json",
            "/ab", "/Upper", "/x/y_z", "/main/gi_wican.h", "/a", "ws/no_slash"]


def run_probe(st, d, name, elfs=None, passes=5):
    srv = serve(st)
    try:
        U = load("127.0.0.1:%d" % srv.server_address[1])
        elfs = elfs or [fake_elf(d, name + ".elf", ELF_STRS)]
        out = os.path.join(d, name + ".json")
        args = ["probe", "--label", name, "--out", out, "--passes", str(passes)]
        for e in elfs:
            args += ["--elf", e]
        t0 = time.monotonic()
        rc = U.main(args)
        took = time.monotonic() - t0
        rec = json.load(open(out)) if os.path.exists(out) else None
    finally:
        srv.shutdown()
        srv.server_close()
    return rc, rec, took, U


def t_candidates(d):
    U = load("127.0.0.1:9")
    c = U.candidates([fake_elf(d, "cand.elf", ELF_STRS)])
    want = {"/", "/store_car_data", "/upload/car_data.json", U.CONTROL, "/gen_inhibit",
            "/gen_inhibit_set", "/check_status", "/store_config", "/ws", "/upload/ota.bin",
            "/system_reboot", "/ab", "/x/y_z"}
    check(set(c) == want, "candidates: %s, want %s" % (sorted(c), sorted(want)))
    check(c == sorted(c), "candidates sorted")
    c2 = U.candidates([fake_elf(d, "c1.elf", ["/only_one"]), fake_elf(d, "c2.elf", ["/only_two"])])
    check("/only_one" in c2 and "/only_two" in c2, "candidates from every ELF given: %s" % c2)


def t_probe_classes(d):
    st = State()
    st.slow_get = {"/"}
    rc, rec, took, U = run_probe(st, d, "classes")
    check(rc == 0, "probe: a clean device exits 0 (got %s)" % rc)
    check(rec and rec["ok"], "probe: record ok (%s)" % (rec or {}).get("why"))
    want = {"/": "GET", "/gen_inhibit": "GET", "/gen_inhibit_set": "not-GET",
            "/check_status": "registered, GET not sent", "/store_config": "not-GET",
            "/ws": "GET", "/upload/ota.bin": "not-GET"}
    check(rec and rec["set"] == want, "probe: classes %s, want %s" % ((rec or {}).get("set"), want))
    check(rec and rec["passes"][-1]["classes"].get(U.CONTROL) == "none", "probe: control none")
    check(rec and rec["passes"][-1]["classes"].get("/system_reboot") == "none",
          "probe: a candidate no handler has is none")
    methods = {m for m, p in st.log}
    check("POST" not in methods and "PUT" not in methods, "probe: no POST or PUT sent (%s)" % methods)
    check(("GET", "/check_status") not in st.log, "probe: /check_status never gets a GET")
    check(("DELETE", "/check_status") in st.log, "probe: /check_status gets a DELETE")
    gets = {p for m, p in st.log if m == "GET"}
    check(gets == set(BASE) - {"/check_status"},
          "probe: GET only to URIs that answered 405 to DELETE (%s)" % sorted(gets))
    check(took < 6.0, "probe: no body read (a held-back GET body; took %.1f s)" % took)
    check(rec and len(rec["passes"]) == 2 and rec["stable"], "probe: two equal passes are enough")
    check(rec and rec["page_before"] == {"elf_sha256": st.elf, "uptime_ms": 101000,
                                         "reset_reason": "SW", "mode": 0},
          "probe: page_before keeps only its four fields (%s)" % (rec or {}).get("page_before"))
    check(rec and "secret" not in json.dumps(rec), "probe: no other page field in the record")


def t_probe_control(d):
    st = State()
    st.catch_all = True
    rc, rec, _, U = run_probe(st, d, "control")
    check(rc == 1, "control: catch-all DELETE exits 1 (got %s)" % rc)
    check(rec and not rec["ok"] and any("control" in w for w in rec["why"]),
          "control: why names the control (%s)" % (rec or {}).get("why"))


def t_probe_unstable(d):
    st = State()
    a, b = dict(BASE), dict(BASE)
    b["/extra_one"] = "GET"
    st.per_pass = lambda n: a if n % 2 else b
    rc, rec, _, _ = run_probe(st, d, "unstable", elfs=[fake_elf(d, "u.elf", ELF_STRS + ["/extra_one"])],
                              passes=4)
    check(rc == 1, "unstable: passes that never agree exit 1 (got %s)" % rc)
    check(rec and not rec["stable"] and len(rec["passes"]) == 4,
          "unstable: all 4 passes run, not stable")
    st = State()
    st.per_pass = lambda n: b if n <= 1 else a
    rc, rec, _, _ = run_probe(st, d, "settles", elfs=[fake_elf(d, "s.elf", ELF_STRS + ["/extra_one"])])
    check(rc == 0 and rec["stable"] and len(rec["passes"]) == 3,
          "settles: a set that changes after the first pass needs 3 passes (rc %s, %d passes)"
          % (rc, len((rec or {}).get("passes") or [])))
    check(rec and "/extra_one" not in rec["set"], "settles: the set is the last pass's")


def t_probe_reboot(d):
    st = State()
    st.reboot_after_page = 1
    rc, rec, _, _ = run_probe(st, d, "reboot")
    check(rc == 1 and rec and any("new boot" in w for w in rec["why"]),
          "reboot: a new boot during the passes fails (rc %s, %s)" % (rc, (rec or {}).get("why")))


def t_probe_delete_handler(d):
    st = State()
    st.delete_ok = {"/ws"}
    rc, rec, _, _ = run_probe(st, d, "delete")
    check(rec and rec["set"].get("/ws") == "DELETE 200",
          "delete: a DELETE answer other than 404/405 is its own class (%s)"
          % (rec or {}).get("set", {}).get("/ws"))


def t_probe_no_page(d):
    st = State()
    st.no_page = True
    rc, rec, _, _ = run_probe(st, d, "nopage")
    check(rc == 2, "no page: exit 2 (got %s)" % rc)
    check({p for m, p in st.log} == {"/gen_inhibit"}, "no page: nothing else sent (%s)" % st.log[:5])


def rec_of(setd, cands=None, ok=True, elf="aa"):
    cands = sorted(set(cands or []) | set(setd))
    return {"ok": ok, "why": [] if ok else ["bad"], "page_before": {"elf_sha256": elf},
            "set": dict(setd), "candidates": cands}


def t_compare(d):
    U = load("127.0.0.1:9")
    s = {"/": "GET", "/store_config": "not-GET", "/check_status": "registered, GET not sent"}
    ok, lines = U.compare(rec_of(s), rec_of(s, elf="bb"))
    check(ok and lines[-1].startswith("PASS"), "compare: equal sets PASS (%s)" % lines)
    s2 = dict(s)
    del s2["/store_config"]
    ok, lines = U.compare(rec_of(s, ["/store_config"]), rec_of(s2, ["/store_config"]))
    check(not ok and any("/store_config" in l and "not-GET before, none after" in l for l in lines),
          "compare: a URI gone FAILs naming it (%s)" % lines)
    s3 = dict(s, **{"/store_config": "GET"})
    ok, lines = U.compare(rec_of(s), rec_of(s3))
    check(not ok and any("not-GET before, GET after" in l for l in lines),
          "compare: a method change FAILs (%s)" % lines)
    s4 = dict(s, **{"/new_one": "GET"})
    ok, lines = U.compare(rec_of(s), rec_of(s4))
    check(not ok and any("/new_one" in l and "not probed before" in l for l in lines),
          "compare: a URI the other record did not probe FAILs (%s)" % lines)
    ok, lines = U.compare(rec_of(s4), rec_of(s))
    check(not ok and any("/new_one" in l and "not probed after" in l for l in lines),
          "compare: a URI registered before that the after record did not probe FAILs (%s)" % lines)
    ok, lines = U.compare(rec_of(s, ["/new_one"]), rec_of(s4))
    check(not ok and any("/new_one: none before, GET after" in l for l in lines),
          "compare: a URI added FAILs (%s)" % lines)
    ok, lines = U.compare(rec_of(s, ok=False), rec_of(s))
    check(not ok and any("before record is not ok" in l for l in lines),
          "compare: a record not ok FAILs (%s)" % lines)
    ok, lines = U.compare(rec_of(s), rec_of(s, elf=None))
    check(not ok and any("names no image" in l for l in lines), "compare: no image FAILs (%s)" % lines)
    out = os.path.join(d, "cmp.json")
    a, b = os.path.join(d, "a.json"), os.path.join(d, "b.json")
    json.dump(rec_of(s), open(a, "w"))
    json.dump(rec_of(s3), open(b, "w"))
    check(U.main(["compare", "--out", out, a, b]) == 1 and not json.load(open(out))["ok"],
          "compare: the command exits 1 on a difference")
    json.dump(rec_of(s), open(b, "w"))
    check(U.main(["compare", "--out", out, a, b]) == 0, "compare: the command exits 0 on equal")


# ---------------------------------------------------------------------------------------
# desk

CS_PRE = r'''
static const char *fmt = "{\"a\":%d}";   /* a brace in a string { */
static const httpd_uri_t index_uri = {
    .uri       = "/",
    .method    = HTTP_GET,
    .handler   = index_handler,
};
static const httpd_uri_t store_uri = {
    .uri = "/store_config", .method = HTTP_POST, .handler = store_handler,
};
// static const httpd_uri_t old = { .uri = "/store_config", .method = HTTP_GET };
/* config_server_restart(); in a comment */
static void build(void)
{
    printf("{ not a block");
    if (x) {
        y();
    }
}
void config_server_restart(void);
void config_server_restart(void)
{
    httpd_stop(server);
}
'''

GI = r'''
static httpd_uri_t gen_uri = { .method = HTTP_GET, .uri = "/gen_inhibit", .handler = h };
void app_main(void)
{
    start();
}
'''


def tree(d, name, files):
    root = os.path.join(d, name)
    for rel, text in files.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)
    return root


def fake_tool(d, name, text):
    p = os.path.join(d, name)
    data = os.path.join(d, name + ".txt")
    with open(data, "w") as fh:
        fh.write(text)
    with open(p, "w") as fh:
        fh.write("#!%s\nimport sys\nsys.stdout.write(open(%r).read())\n" % (sys.executable, data))
    os.chmod(p, 0o755)
    return p


NM_ABSENT = "42000000 T app_main\n42000100 T httpd_stop\n"
NM_PRESENT = NM_ABSENT + "42000200 T config_server_restart\n"
DIS_NOREF = ("\n42000000 <app_main>:\n42000000:\t1141\taddi\tsp,sp,-16\n"
             "\n42000200 <config_server_restart>:\n42000200:\tjal\tra,42000100 <httpd_stop>\n"
             "42000204:\tj\t42000200 <config_server_restart>\n")
DIS_REF = DIS_NOREF + "\n42000300 <wifi_task>:\n42000300:\tjal\tra,42000200 <config_server_restart>\n"


def t_desk(d):
    U = load("127.0.0.1:9")
    nm_a = fake_tool(d, "nm_absent", NM_ABSENT)
    nm_p = fake_tool(d, "nm_present", NM_PRESENT)
    od_n = fake_tool(d, "od_noref", DIS_NOREF)
    od_r = fake_tool(d, "od_ref", DIS_REF)
    elf = fake_elf(d, "desk.elf", ["/"])
    pre = tree(d, "pre", {"wican/config_server.c": CS_PRE, "main/gi_wican.c": GI,
                          "wican/unit/test_cs.c": "void t(void)\n{\n    config_server_restart();\n}\n"
                          'static httpd_uri_t u = { .uri = "/", .method = HTTP_POST };\n',
                          "x/test_app/app.c": 'static httpd_uri_t u = { .uri = "/", .method = HTTP_PUT };\n'})
    rec = U.desk([pre], [elf], nm_a, od_n)
    check(rec["ok"], "desk: clean trees ok (%s)" % rec["lines"])
    check(set(rec["uri_methods"]) == {"/", "/store_config", "/gen_inhibit"},
          "desk: initialisers found in both orders, comments left out (%s)" % sorted(rec["uri_methods"]))
    check(all(len(m) == 1 for m in rec["uri_methods"].values()),
          "desk: unit/ and test_app/ left out of the URI table")
    check(rec["restart"] == "unreachable" and rec["restart_calls"] == [],
          "desk: no call, symbol absent -> unreachable (%s, %s)" % (rec["restart"], rec["restart_calls"]))
    two = tree(d, "two", {"a.c": CS_PRE, "b.c": 'static httpd_uri_t s = {\n .uri = "/store_config",\n'
                          ' .method = HTTP_GET,\n};\n'})
    rec = U.desk([two], [], nm_a, od_n)
    check(not rec["ok"] and any("/store_config has 2 methods" in l for l in rec["lines"]),
          "desk: a URI with two methods FAILs (%s)" % rec["lines"])
    rec = U.desk([tree(d, "none", {"a.c": "int x;\n"})], [], nm_a, od_n)
    check(not rec["ok"] and any("no httpd_uri_t" in l for l in rec["lines"]),
          "desk: no initialiser found FAILs")
    # restart reachability in source
    inner = CS_PRE.replace("    httpd_stop(server);\n", "    if (web_ota_server_restart() == ESP_OK) {\n"
                           "        ok();\n    }\n")
    rec = U.desk([tree(d, "inner", {"a.c": inner})], [], nm_a, od_n)
    check(rec["restart"] == "unreachable" and [list(c[:2]) for c in rec["restart_calls"]]
          == [["web_ota_server_restart", "config_server_restart"]],
          "desk: a call only inside the other restart function -> unreachable (%s, %s)"
          % (rec["restart"], rec["restart_calls"]))
    called = inner + "void wifi_task(void *p)\n{\n    config_server_restart();\n}\n"
    rec = U.desk([tree(d, "called", {"a.c": called})], [], nm_a, od_n)
    check(rec["restart"] == "reachable" and not rec["ok"]
          and set(rec["restart_reached_in_source"]) == {"config_server_restart", "web_ota_server_restart"},
          "desk: the outer one called -> both reachable (%s)" % rec["restart_reached_in_source"])
    check(any(c[1] == "wifi_task" for c in rec["restart_calls"]),
          "desk: the call is named with its function past a brace in a string (%s)" % rec["restart_calls"])
    # ELF half
    rec = U.desk([pre], [elf], nm_p, od_n)
    check(rec["restart"] == "unreachable" and rec["restart_elf"]["desk.elf"]["config_server_restart"]
          == {"present": True, "refs": []},
          "desk: present with only its own jumps -> unreachable (%s)" % rec["restart_elf"])
    rec = U.desk([pre], [elf], nm_p, od_r)
    check(rec["restart"] == "reachable" and not rec["ok"]
          and len(rec["restart_elf"]["desk.elf"]["config_server_restart"]["refs"]) == 1,
          "desk: a direct reference in the ELF -> reachable (%s)" % rec["restart_elf"])
    out = os.path.join(d, "desk.json")
    check(U.main(["desk", "--src", pre, "--elf", elf, "--nm", nm_a, "--objdump", od_n,
                  "--out", out]) == 0, "desk: the command exits 0 when clean")
    check(U.main(["desk", "--src", os.path.join(d, "missing"), "--nm", nm_a, "--objdump", od_n,
                  "--out", out]) == 2, "desk: a missing folder is refused")


def main():
    d = gi_paths.scratch("uri-set-probe")
    for t in (t_candidates, t_probe_classes, t_probe_control, t_probe_unstable, t_probe_reboot,
              t_probe_delete_handler, t_probe_no_page, t_compare, t_desk):
        try:
            t(d)
        except Exception as e:  # noqa: BLE001  a crash is a FAIL, not a kill (mutants)
            import traceback
            traceback.print_exc()
            FAILS.append("%s ran without raising: %r" % (t.__name__, e))
            print("FAIL test: %s ran without raising: %r" % (t.__name__, e))
    print("%d ok, %d failed" % (OKS[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
