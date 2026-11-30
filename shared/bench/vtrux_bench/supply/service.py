"""The bench supply's protection service (DEVICES-SPEC K1-K9). It alone
opens the KA3005P. Every other caller is a client over a local socket,
through client.py.

    python -B -m vtrux_bench.supply.service --config /etc/vtrux-supply/config.json

It runs as a system service under its own user, from a pinned shared/main
tag the user installs read-only (K1, K2). What the user installs, and how,
is in shared/bench/SUPPLY-INSTALL.md. Why each rule is as it is:
shared/bench/VALIDATION.md. The rules guard against a session's mistakes,
not against faults in the supply's hardware (user, 2026-11-29).

The rules, and where each is enforced here:

- The gate (`gate`): every command a write request sends to the supply,
  query or write, passes it just before it goes out. If a fault is
  latched (K6), the log or a journal cannot be written (K9), or there is
  no supply (K6a), nothing is sent and the request is refused. The
  service's own off commands (a fault, K8a, K9, a stop) do not pass it.
- K1: every request carries `v`, the request protocol (supply.PROTOCOL).
  Any other version is refused (`dispatch`).
- K2: the supply is found by its USB IDs (serial_dev, S1-S3), opened
  exclusively (ka3005p.open_port, TIOCEXCL), and confirmed by its `*IDN?`
  answer (`find`). The socket is open to every local user (SOCKET_MODE,
  0666, fixed in the code); K7 limits who may write.
- K3: one set of limits, `absolute`, in the root-owned configuration. A
  request above it, or below 0, is refused and logged before anything is
  sent (`_check_limits`). A set with both values checks both before either
  is sent. Turning the output on reads the setpoints back first
  and refuses if either is above it, so a setpoint left from the front
  panel never goes out. The configuration must be owned by root and
  writable by nobody else (`load_config`).
- K4: every setpoint, current-limit and output write is read back. A
  difference over the resolution (10 mV, 1 mA), or a garbled or missing
  answer, trips (`trip`): output off, read back, a latched fault. So does
  a write that cannot be sent (`write`): the output's state after it is
  unknown. After each write the output's state is read too: on, when no
  write by the holder turned it on, trips (`after_write`).
- K5: the measured output is not checked. The service does not watch the
  output, and does not compare the measured voltage with the setpoint or
  the limits. While the output is on, the supply's own protection (K8b)
  acts.
- K6: a latched fault refuses every write until the service restarts. It
  is held in memory only, so a restart clears it and nothing else does.
  The first fault is kept: a later one is logged ("fault-again") and does
  not replace it. Each fault goes to the log and the holder's journal. If
  the output does not read back off, the fault says so (`off_read_back`
  false); the off is not retried. At a stop the off command is sent once
  more and read back, a latched fault included, and the result logged
  (`close`).
- K6a: the service runs with no supply. Reads say there is none, and
  writes are refused (the gate). It looks for the supply every FIND_S
  (`find`, from the watch). When the supply appears, it is confirmed as
  K2 says, and its output is turned off if it is on. A garbled or missing
  answer to STATUS?, VSET1? or ISET1? while it confirms the supply is no
  supply found: the port is closed, the absence logged, and the service
  looks again, with no fault (an output read on gets its OUT0 first). Any
  other error while it looks is no supply found too, never an exit. Then
  it turns both protections on (K8b) and reads STATUS? back (K4): the
  output read on trips ("output-on"), and a garbled or missing answer is
  no supply found, as above, since this read still confirms the supply.
  If the port fails (ka3005p.PortError: an OS error on the
  port), or the watch sees the port's device node or its sysfs device gone
  (`port_gone`, no command sent), the service closes the port, logs it
  once and looks again (`lost`). A fault latches only if a holder had
  turned the output on. A garbled or missing answer on a live port, after
  the find, is K4's.
- K7: a write is accepted only when the bench lock shows the request's
  role and pid holding the bench, and the claimed pid is the connecting
  process or an ancestor of it, read from the socket's peer credentials
  (SO_PEERCRED). An outside claim is refused and logged. Reads are open to
  every client.
- K8a: the service reads the bench log every `lock_poll_s`, and at each
  write. When it shows anything but the holder that turned the output on,
  the output goes off and is read back. The exceptions are that holder's
  run pausing (`free_paused`) and resuming (its `take`), and every event
  the service does not need. The watch also turns the output off when the
  process in on_by has ended (bench_lock's pid_alive: EPERM counts as
  alive), during a pause too (`check_on_by_alive`). The service reads from
  the log only what it needs (`lock_events`): the holder, and the take,
  release, free_paused, clear and lost lines; it ignores events and fields
  it does not know. A log that cannot be read or does not replay counts as
  not showing the holder: off, read back, writes refused until it replays,
  and no latched fault. The cases are: the file is missing, reading it
  fails, a line is not a JSON object, or a needed line lacks what the
  service reads from it (`check_lock`). Any other error in that check
  while the output is on trips (`watch`).
- K8b: the user sets the trip points of the supply's own OVP and OCP by
  hand on its front panel, and the service never changes them. The supply
  turns both protections off at each power cycle, so the service turns
  both on (OVP1, OCP1) when it finds the supply (`find`) and before each
  output on (`set_output`). No command turns either off. Before each
  output on, it reads STATUS? (bit 7 OVP, bit 5 OCP): if either is off,
  the request is refused, naming which, with no latched fault.
- K9: every command, and every read-back after a write, goes to the
  service's log and to the holder's journal, stamped with the time it was
  read. Answers to read requests, and measurements, are logged only when a
  value changes (`_log_read`). A read by a client that does not hold the
  bench, the find's own reads, and the supply's finds and losses go to the
  service's log only. There is one journal per holder (role, pid, run) in
  the log's own folder, /var/log/vtrux-supply/ (`journals`, fixed in the
  code). The client copies a run's
  entries into its record. If the log or a journal cannot be written, the
  output goes off and is read back, every write is refused until a write
  succeeds again, and no fault latches (`record`, `_off_unwritable`).

Finding the supply with its output on, the service turns it off: no holder
is known to have turned it on. Stopping (SIGTERM, SIGINT) sends the off
command and reads it back too, always (K6).
"""

import argparse
import datetime
import json
import os
import re
import signal
import socket
import socketserver
import struct
import sys
import threading
import time

from vtrux_bench import bench_lock as BL
from vtrux_bench import serial_dev as SD
from vtrux_bench.supply import PROTOCOL
from vtrux_bench.supply import ka3005p as KA

V_RES = 0.010         # the supply's resolution: K4's read-back tolerance
A_RES = 0.001
EPS = 1e-6
FIND_S = 3.0          # K6a: how often the service looks for a missing supply
WRITES = ("set", "output")
READS = ("hello", "read")
REQUIRED = ("device", "idn_prefix", "absolute", "socket", "log", "bench_log",
            "lock_poll_s", "settle_tolerance_v")
SOCKET_MODE = 0o666   # K2: open to every local user; K7 limits who may write
LOCK_EVENTS = ("take", "release", "free_paused", "clear", "lost")
UNSET = object()      # K9: no value logged yet


class ConfigError(Exception):
    pass


class Refused(Exception):
    """A request the rules refuse. kind names the rule."""

    def __init__(self, kind, text):
        Exception.__init__(self, text)
        self.kind = kind


class Lost(Refused):
    """K6a: there is no supply, or its port has just failed."""

    def __init__(self, text):
        Refused.__init__(self, "no-supply", text)


def stamp():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def _number(cfg, key, lo, hi, where=""):
    v = cfg.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo < v <= hi:
        raise ConfigError("%s%s must be a number above %g and at most %g, not %r"
                          % (where, key, lo, hi, v))


def load_config(path, require_root=True):
    """The service's configuration (JSON). It must be owned by root and
    writable by nobody else, since it holds the limits (K3). Tests pass
    require_root=False. The service never does. Any other key is refused,
    journals and socket_mode included: both are fixed in the code."""
    try:
        st = os.stat(path)
    except OSError as e:
        raise ConfigError("the configuration %s cannot be read: %s" % (path, e))
    if require_root and (st.st_uid != 0 or st.st_mode & 0o022):
        raise ConfigError("the configuration %s must be owned by root and "
                          "writable by root alone (owner uid %d, mode %o)"
                          % (path, st.st_uid, st.st_mode & 0o777))
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ConfigError("the configuration is not a JSON object")
    missing = [k for k in REQUIRED if k not in cfg]
    extra = [k for k in cfg if k not in REQUIRED and not k.startswith("_")]
    if missing or extra:
        raise ConfigError("configuration keys missing: %s; unknown: %s"
                          % (", ".join(missing) or "none", ", ".join(extra) or "none"))
    a = cfg["absolute"]
    if not isinstance(a, dict) or set(a) != {"volts", "amps"}:
        raise ConfigError("absolute must be {\"volts\": ..., \"amps\": ...}")
    _number(a, "volts", 0, 30, "absolute.")
    _number(a, "amps", 0, 5, "absolute.")
    for k, hi in (("lock_poll_s", 10), ("settle_tolerance_v", 5)):
        _number(cfg, k, 0, hi)
    SD.config(cfg["device"], "supply")
    return cfg


class LockUnreadable(Exception):
    """K8a: a bench-log line the service cannot read what it needs from."""


def lock_events(lines):
    """K8a: the bench log as the service needs it, and no more: the holder,
    and each line's event. Only take, release, free_paused, clear and lost
    are read: {event, who, run, pid}. Any other event is {event} alone, and
    unknown fields are ignored. Raises LockUnreadable for a line that is
    not a JSON object, or a needed line without a role, with a run that is
    not text, or (a take) without a positive integer pid."""
    holder, evs = None, []
    for n, ln in enumerate(lines, 1):
        try:
            ev = json.loads(ln)
        except ValueError as e:
            raise LockUnreadable("line %d is not JSON: %s" % (n, e))
        if not isinstance(ev, dict):
            raise LockUnreadable("line %d is not a JSON object" % n)
        kind = ev.get("event")
        if kind not in LOCK_EVENTS:
            evs.append({"event": kind})
            continue
        who, run, pid = ev.get("who"), ev.get("run"), ev.get("pid")
        if not isinstance(who, str) or not who:
            raise LockUnreadable("line %d: %s without a role" % (n, kind))
        if run is not None and not isinstance(run, str):
            raise LockUnreadable("line %d: %s with a run that is not text"
                                 % (n, kind))
        if kind == "take":
            if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
                raise LockUnreadable("line %d: take without a positive integer "
                                     "pid" % n)
            holder = {"who": who, "pid": pid, "run": run, "ts": ev.get("ts")}
        elif kind in ("release", "free_paused", "clear"):
            holder = None
        evs.append({"event": kind, "who": who, "run": run,
                    "pid": pid if kind == "take" else None})
    return holder, evs


def read_log(path):
    """The bench log's lines, read under a shared lock on its open file
    description, so a writer's append is never read half done. Needs only
    read access: the service's user cannot write the log."""
    import fcntl
    impl = BL.env_impl(BL.this_env())
    with open(path, "rb") as f:
        if impl is BL.LinuxEnv:
            def once():
                try:
                    BL.LinuxEnv._ofd(f, fcntl.F_RDLCK)
                    return True
                except OSError:
                    return False
            BL.wait_lock(once, BL.LOCK_WAIT_S)
        try:
            data = f.read()
        finally:
            if impl is BL.LinuxEnv:
                BL.LinuxEnv._ofd(f, fcntl.F_UNLCK)
    return BL.split_lines(data)


def holder_key(h):
    return None if h is None else {"who": h["who"], "pid": h["pid"], "run": h.get("run")}


def journal_name(key):
    slug = re.sub(r"[^A-Za-z0-9]+", "-", key["who"]).strip("-")
    run = re.sub(r"[^A-Za-z0-9_.-]+", "-", key["run"]) if key["run"] else "hand"
    return "%s_pid%d_%s.jsonl" % (slug, key["pid"], run)


def peer_pid(sock):
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                           struct.calcsize("3i"))
    return struct.unpack("3i", data)[0]


class Service:
    """The service's state and rules. Every supply call is made under
    self.mu, from a request or from the watch."""

    def __init__(self, cfg, driver_kw=None, find_s=FIND_S):
        self.cfg = cfg
        self.driver_kw = driver_kw or {}
        self.find_s = find_s
        self.mu = threading.RLock()
        self.supply = None
        self.port = None
        self.idn = None
        self.missing = None        # K6a: why the supply was not found, logged once
        self.next_find = 0.0
        self.fault = None
        self.on_by = None          # the holder that turned the output on
        self.commanded = {"volts": None, "amps": None}
        self.holder = None         # the bench's holder at the last read
        self.lock_seen = 0         # the bench log's lines already looked at
        self.lock_ok = None        # whether the last read replayed
        self.unwritable = None     # K9: why the log or a journal cannot be written
        self.last = {}             # K9: (where, query) -> the value last logged there
        self.journals = os.path.dirname(os.path.abspath(cfg["log"]))
        self.stopping = threading.Event()
        self.watcher = None
        os.makedirs(self.journals, exist_ok=True)

    # ---- the log and the journals (K9) ----------------------------------

    def record(self, kind, holder=None, journal=True, log=True, **fields):
        """Append one entry to the log and, unless journal is false, the
        holder's journal (log false: the journal alone). Never raises: a
        failed write turns the output off (`_off_unwritable`)."""
        ev = {"ts": stamp(), "kind": kind}
        ev.update(fields)
        key = holder_key(holder) if holder is not None else holder_key(self.holder)
        if key:
            ev["holder"] = key
        line = json.dumps(ev, ensure_ascii=True, separators=(",", ":")) + "\n"
        try:
            if log:
                with open(self.cfg["log"], "a", encoding="ascii") as f:
                    f.write(line)
            if key and journal:
                path = os.path.join(self.journals, journal_name(key))
                new = not os.path.exists(path)
                with open(path, "a", encoding="ascii") as f:
                    f.write(line)
                if new:
                    os.chmod(path, 0o644)
        except OSError as e:
            self._off_unwritable("%s: %s" % (kind, e))
            return ev
        if self.unwritable is not None:
            why, self.unwritable = self.unwritable, None
            self.record("log-writable", was=why)
        return ev

    def _off_unwritable(self, why):
        """K9: the log or a journal cannot be written. Output off and read
        back, with the driver's own calls, since nothing can be recorded.
        No fault latches, unless the output does not read back off (K4)."""
        first = self.unwritable is None
        self.unwritable = why
        if not first or self.supply is None:
            return
        try:
            self._io("output", False)
            off = not self.supply.output_on(self._io("status"))
        except (KA.SupplyError, Lost):
            off = False
        if off:
            self.on_by = None
        elif self.fault is None and self.supply is not None:
            self.fault = {"ts": stamp(), "reason": "readback",
                          "detail": {"what": "OUT0", "cause": "the log cannot be "
                                     "written (%s)" % why},
                          "off_read_back": False}
            self.on_by = None

    def journal_of(self, h):
        key = holder_key(h)
        return os.path.join(self.journals, journal_name(key)) if key else None

    # ---- the gate and the port (K6, K6a, K9) -------------------------------

    def gate(self, what):
        """Refused unless a command of a write request may go to the supply:
        no latched fault (K6), the log writable (K9), a supply (K6a)."""
        if self.fault is not None:
            self.record("refused", rule="K6", what=what)
            raise Refused("fault", "a fault is latched (%s at %s): every "
                          "write is refused until the service is restarted"
                          % (self.fault["reason"], self.fault["ts"]))
        if self.unwritable is not None:
            raise Refused("log", "the service cannot write its log or the "
                          "holder's journal (%s): the output is off and every "
                          "write is refused until it can" % self.unwritable)
        if self.supply is None:
            raise Lost("there is no supply: the service is looking for it (K6a)")

    def _io(self, name, *args):
        """One driver call. A port failure is K6a's (`lost`), not K4's."""
        if self.supply is None:
            raise Lost("there is no supply: the service is looking for it (K6a)")
        try:
            return getattr(self.supply, name)(*args)
        except KA.PortError as e:
            self.lost(e)
            raise Lost("the supply's port failed (%s): the service is looking "
                       "for it again (K6a)" % e)

    def send(self, what, name, *args, gated=False):
        if gated:
            self.gate(what)
        self._io(name, *args)
        self.record("command", command=what)

    def write(self, what, name, *args, holder=None):
        """A write command from a request, through the gate. A failed send
        trips as a missing answer does (K4): the output's state after it is
        unknown. holder, for an OUT1, is the holder the fault names."""
        try:
            self.send(what, name, *args, gated=True)
        except KA.SupplyError as e:
            if holder is not None:
                self.on_by = holder
            self.trip("send", what=what, error=str(e))
            raise Refused("fault", "%s could not be sent: %s" % (what, e))

    def ask(self, what, name, kind="readback", gated=False, journal=True):
        """A query, logged (a read-back after a write, or the find's own
        reads with journal false: the service's log only)."""
        if gated:
            self.gate(what)
        try:
            v = self._io(name)
        except KA.SupplyError as e:
            self.record(kind + "-error", query=what, error=str(e), journal=journal)
            raise
        self.record(kind, query=what, value=v, journal=journal)
        self.last[("log", what)] = v
        if journal and self.holder is not None:
            self.last[(self._where(self.holder), what)] = v
        return v

    @staticmethod
    def _where(h):
        return json.dumps(holder_key(h), sort_keys=True)

    def _log_read(self, kind, query, value, h):
        """K9: an answer to a read request is logged only where it differs
        from the value last logged there: the service's log, and the
        holder's journal when the reader holds the bench (h)."""
        log = self.last.get(("log", query), UNSET) != value
        where = self._where(h) if h is not None else None
        jn = where is not None and self.last.get((where, query), UNSET) != value
        if log or jn:
            self.record(kind, holder=h, query=query, value=value, log=log,
                        journal=jn)
        if log:
            self.last[("log", query)] = value
        if jn:
            self.last[(where, query)] = value

    # ---- the supply (K2, K6a) ----------------------------------------------

    def _missing(self, why):
        if self.missing is None:
            self.record("supply-missing", why=why, journal=False)
        self.missing = why

    def find(self):
        """K6a: look for the supply once. Found, it is confirmed as K2 says
        and its output turned off if on, then both protections turned on
        (K8b) and STATUS? read back (K4). Not found, it is logged once. Any
        error while it looks is no supply found, never an exit (`_find`).
        A garbled or missing answer to any read while it is confirmed, the
        STATUS? after OVP1/OCP1 included, is no supply found, not a fault."""
        if self.supply is not None:
            return
        self.next_find = time.monotonic() + self.find_s
        sup = []
        try:
            self._find(sup)
        except Lost:
            pass                        # K6a: lost() has logged it
        except Exception as e:
            why = "an error while finding the supply: %s: %s" % (type(e).__name__, e)
            if self.supply is not None:
                self._unfind(why)
            else:
                for s in sup:
                    try:
                        s.close()
                    except Exception:
                        pass
                self._missing(why)

    def _unfind(self, why):
        """K6a: the supply was not confirmed after all. Close the port and
        look again, with no fault."""
        try:
            self.supply.close()
        except Exception:
            pass
        self.supply = self.port = self.idn = None
        self.commanded = {"volts": None, "amps": None}
        self.next_find = time.monotonic() + self.find_s
        self._missing(why)          # missing is None since the find: logged

    def _find(self, sup):
        try:
            found = SD.resolve(self.cfg["device"], "supply")
            fd = KA.open_port(found["port"])
        except (SD.Refused, KA.SupplyError) as e:
            self._missing(str(e))
            return
        sup.append(KA.KA3005P(fd, **self.driver_kw))
        try:
            idn = sup[0].idn()
        except KA.SupplyError as e:
            sup[0].close()
            self._missing("the device at %s gives no *IDN? answer: %s"
                          % (found["port"], e))
            return
        if not idn.startswith(self.cfg["idn_prefix"]):
            sup[0].close()
            self._missing("the device at %s answers *IDN? with %r, not %r...: "
                          "not the supply" % (found["port"], idn,
                                              self.cfg["idn_prefix"]))
            return
        self.supply, self.port, self.idn, self.missing = sup[0], found, idn, None
        self.last = {}
        self.record("supply-found", port=found, idn=idn, journal=False)
        self.check_lock()
        # K6a: a garbled or missing answer here is no supply found
        on = None
        try:
            st = self.ask("STATUS?", "status", journal=False)
            on = self.supply.output_on(st)
            self.commanded = {
                "volts": self.ask("VSET1?", "voltage_set", journal=False),
                "amps": self.ask("ISET1?", "current_set", journal=False)}
        except KA.SupplyError as e:
            if on:
                self._off_once({})
            if self.supply is not None:
                self._unfind("the supply's answer while it was confirmed could "
                             "not be read: %s" % e)
            return
        if on:
            self.turn_off("the output was on when the service found the supply")
        if self.supply is None:
            return
        self.protect()
        # K4: the output's state after these writes. No holder turned it on.
        # K6a: this read still confirms the supply, so a garbled or missing
        # answer is no supply found, with no fault.
        what = "OVP1 and OCP1 at the find"
        try:
            st = self.ask("STATUS?", "status")
        except KA.SupplyError as e:
            if self.supply is not None:
                self._unfind("the supply's STATUS? answer after %s could not "
                             "be read: %s" % (what, e))
            return
        if self.supply.output_on(st):
            self.trip("output-on", what=what, on_by=None)

    def protect(self, gated=False):
        """K8b: both protections on. No command turns either off."""
        if gated:
            self.write("OVP1", "ovp_on")
            self.write("OCP1", "ocp_on")
        else:
            self.send("OVP1", "ovp_on")
            self.send("OCP1", "ocp_on")

    def lost(self, e):
        """K6a: the port failed. Close it, log it once, and look again. A
        fault latches only if a holder had turned the output on."""
        if self.supply is None:
            return
        try:
            self.supply.close()
        except OSError:
            pass
        self.supply = self.port = self.idn = None
        self.commanded = {"volts": None, "amps": None}
        self.next_find = time.monotonic() + self.find_s
        holder, self.on_by = self.on_by, None
        self.record("supply-lost", holder=holder, error=str(e),
                    output_on_by=holder_key(holder), journal=False)
        if holder is not None and self.fault is None:
            self.fault = {"ts": stamp(), "reason": "lost",
                          "detail": {"error": str(e)}, "off_read_back": False}
            self.record("fault", holder=holder, fault=self.fault)

    def close(self):
        """K6: at a stop the off command is sent once more and read back, a
        latched fault included, and the result is logged ("stop-off")."""
        with self.mu:
            if self.supply is not None:
                detail = {}
                try:
                    off = self._off_once(detail)
                except Exception as e:      # the port must still be closed
                    off = False
                    detail["off_error"] = "%s: %s" % (type(e).__name__, e)
                self.record("stop-off", holder=self.on_by, off=off,
                            fault=self.fault is not None, **detail)
                if off:
                    self.on_by = None
                if self.supply is not None:
                    self.supply.close()
                    self.supply = None

    # ---- faults (K4, K6) -----------------------------------------------------

    def _off_once(self, detail):
        """OUT0 and its read-back: True if it reads back off."""
        try:
            self.send("OUT0", "output", False)
            return not self.supply.output_on(self.ask("STATUS?", "status"))
        except (KA.SupplyError, Lost) as e:
            detail["off_error"] = str(e)
            return False

    def trip(self, reason, **detail):
        """Output off, read back, and a latched fault (K6). The first fault
        is kept; a later one is logged as "fault-again". The off is not
        retried: a fault whose off did not read back says so."""
        f = {"ts": stamp(), "reason": reason, "detail": detail,
             "off_read_back": None}
        first = self.fault is None
        if first:
            self.fault = f
        holder = self.on_by
        f["off_read_back"] = self._off_once(detail)
        self.on_by = None
        self.record("fault" if first else "fault-again", holder=holder, fault=f)
        return self.fault

    def turn_off(self, cause):
        """Output off and read back, with no fault unless the read-back
        fails (K4)."""
        holder = self.on_by
        try:
            self.send("OUT0", "output", False)
            st = self.ask("STATUS?", "status")
        except KA.SupplyError as e:
            self.on_by = holder
            return self.trip("readback", what="OUT0", error=str(e), cause=cause)
        except Lost:
            return None
        if self.supply.output_on(st):
            self.on_by = holder
            return self.trip("readback", what="OUT0", got="on", cause=cause)
        self.on_by = None
        self.record("off", holder=holder, cause=cause)
        return None

    # ---- the bench lock (K7, K8a) ------------------------------------------

    def keeps(self, ev):
        """True if bench-log event ev leaves the output with the holder that
        turned it on (K8a). Events the service does not need keep it."""
        ob, kind = self.on_by, ev.get("event")
        if kind not in LOCK_EVENTS:
            return True
        if not ob["run"] or ev.get("who") != ob["who"] or ev.get("run") != ob["run"]:
            return False
        if kind == "free_paused":
            return True
        return kind == "take" and ev.get("pid") == ob["pid"]

    def check_lock(self):
        """Read the bench log, keep its holder, and turn the output off when
        a new line shows anything but the holder that turned it on, or when
        the log cannot be read. Returns the state ({"holder": ...}), or None
        if unreadable. The try holds K8a's cases: the file missing, a failed
        read, or a line the service cannot read what it needs from
        (`lock_events`). Each turns the output off with no latch. Any other
        error here goes to the caller: in the watch it latches (K8a)."""
        try:
            lines = read_log(self.cfg["bench_log"])
            holder, evs = lock_events(lines)
        except Exception as e:
            why = "%s: %s" % (type(e).__name__, e)
            self.holder = None
            if self.lock_ok is not False:
                self.record("lock-unreadable", cause=why)
            self.lock_ok = False
            if self.on_by is not None:
                self.turn_off("the bench log cannot be read or does not replay "
                              "(%s)" % why)
            return None
        if self.lock_ok is False:
            self.record("lock-readable")
        self.lock_ok = True
        new = evs[self.lock_seen:] if len(evs) >= self.lock_seen else None
        self.lock_seen = len(evs)
        state = {"holder": holder}
        self.holder = holder
        if self.on_by is not None:
            if new is None:
                self.turn_off("the bench log is shorter than before (replaced)")
            else:
                for ev in new:
                    if not self.keeps(ev):
                        self.turn_off("bench log: %s by %s%s" % (
                            ev.get("event"), ev.get("who"),
                            ", run %s" % ev["run"] if ev.get("run") else ""))
                        break
        return state

    def check_on_by_alive(self):
        """K8a: the output off, read back, when the process that turned it
        on (on_by's pid) has ended, during a pause too. No latch. Unsure,
        such as EPERM, counts as alive (bench_lock's pid_alive)."""
        ob = self.on_by
        if ob is not None and not BL.env_impl(BL.this_env()).pid_alive(ob["pid"]):
            self.turn_off("the holder's process %d has ended (%s%s)" % (
                ob["pid"], ob["who"], ", run %s" % ob["run"] if ob["run"] else ""))

    def port_gone(self):
        """The supply's port seen gone without a word to the supply: its
        device node, or its tty's device in sysfs. The reason, or None."""
        p = self.port
        if p is None:
            return None
        if not os.path.exists(p["port"]):
            return "the port's device node %s is gone" % p["port"]
        if p.get("tty") and not os.path.exists(
                os.path.join(SD.SYS_ROOT, "class", "tty", p["tty"], "device")):
            return "the port's sysfs device (%s) is gone" % p["tty"]
        return None

    def require_holder(self, req, peer):
        """K7: the holder, or Refused."""
        role, pid = req["role"], req["pid"]
        anc = BL.env_impl(BL.this_env()).ancestors(peer)
        if pid not in anc:
            self.record("refused", rule="K7-claim", role=role, pid=pid, peer=peer,
                        ancestors=anc)
            raise Refused("claim", "pid %d is not the connecting process %d or "
                          "one of its ancestors (%s)"
                          % (pid, peer, " <- ".join(map(str, anc))))
        state = self.check_lock()
        if state is None:
            self.record("refused", rule="K7", role=role, pid=pid,
                        why="the bench log cannot be read")
            raise Refused("holder", "the bench log cannot be read or does not "
                          "replay: no write is accepted")
        h = state["holder"]
        if h is None or h["who"] != role or h["pid"] != pid:
            self.record("refused", rule="K7", role=role, pid=pid,
                        why=BL.holder_text(state))
            raise Refused("holder", "%s, pid %d, does not hold the bench (%s)"
                          % (role, pid, BL.holder_text(state)))
        return h

    # ---- the limits (K3) -----------------------------------------------------

    def _check_limits(self, volts=None, amps=None, holder=None, what="request"):
        a = self.cfg["absolute"]
        bad = []
        for value, key, unit in ((volts, "volts", "V"), (amps, "amps", "A")):
            if value is not None and not 0 <= value <= a[key] + EPS:
                bad.append("%.3f %s against the limit %.3f %s"
                           % (value, unit, a[key], unit))
        if bad:
            self.record("refused", holder=holder, rule="K3", what=what,
                        volts=volts, amps=amps, why="; ".join(bad))
            raise Refused("limit", "%s refused (K3): %s" % (what, "; ".join(bad)))

    # ---- the writes (K4) -------------------------------------------------------

    def after_write(self, h, what, st=None):
        """After each write, the output's state (K4): on, when no write by
        the holder turned it on, trips."""
        try:
            if st is None:
                st = self.ask("STATUS?", "status", gated=True)
        except KA.SupplyError as e:
            self.trip("readback", what="STATUS? after %s" % what, error=str(e))
            raise Refused("fault", "STATUS? after %s could not be read: %s" % (what, e))
        if self.supply.output_on(st) and self.on_by != holder_key(h):
            self.trip("output-on", what=what, on_by=self.on_by)
            raise Refused("fault", "the output reads on after %s, and no write "
                          "by the holder turned it on" % what)

    def _read_back(self, query, name, want, res, unit):
        try:
            got = self.ask(query, name, gated=True)
        except KA.SupplyError as e:
            self.trip("readback", what=query, want=want, error=str(e))
            raise Refused("fault", "%s read-back failed: %s" % (query, e))
        if abs(got - want) > res + EPS:
            self.trip("readback", what=query, want=want, got=got)
            raise Refused("fault", "%s read back %s %s for %s %s"
                          % (query, got, unit, want, unit))
        return got

    def set_voltage(self, volts, h):
        self._check_limits(volts=volts, holder=h)
        self.write("VSET1:%05.2f" % volts, "set_voltage", volts)
        self.commanded["volts"] = self._read_back("VSET1?", "voltage_set", volts,
                                                  V_RES, "V")
        self.after_write(h, "VSET1")
        return self.commanded["volts"]

    def set_current(self, amps, h):
        self._check_limits(amps=amps, holder=h)
        self.write("ISET1:%.3f" % amps, "set_current", amps)
        self.commanded["amps"] = self._read_back("ISET1?", "current_set", amps,
                                                 A_RES, "A")
        self.after_write(h, "ISET1")
        return self.commanded["amps"]

    def check_protection(self, h):
        """K8b: before an output on, STATUS? must show both protections on.
        Either off is refused, naming which, with no latched fault. A
        garbled or missing answer trips, as any read before OUT1 does."""
        try:
            st = self.ask("STATUS?", "status", gated=True)
        except KA.SupplyError as e:
            self.trip("readback", what="STATUS? before OUT1", error=str(e))
            raise Refused("fault", "STATUS? could not be read before OUT1: %s" % e)
        prot = self.supply.protection(st)
        off = [n for n in ("ovp", "ocp") if not prot[n]]
        if off:
            names = {"ovp": "over-voltage protection (OVP)",
                     "ocp": "over-current protection (OCP)"}
            text = " and ".join(names[n] for n in off)
            self.record("refused", holder=h, rule="K8b", off=off, status=st)
            raise Refused("protection", "output on refused (K8b): the supply's %s "
                          "%s off after OVP1 and OCP1 were sent"
                          % (text, "is" if len(off) == 1 else "are"))

    def set_output(self, on, h):
        if on:
            try:
                volts = self.ask("VSET1?", "voltage_set", gated=True)
                amps = self.ask("ISET1?", "current_set", gated=True)
            except KA.SupplyError as e:
                self.trip("readback", what="the setpoints before OUT1", error=str(e))
                raise Refused("fault", "the setpoints could not be read before "
                              "OUT1: %s" % e)
            self._check_limits(volts, amps, holder=h,
                               what="output on at the setpoints read back")
            self.commanded = {"volts": volts, "amps": amps}
            self.protect(gated=True)
            self.check_protection(h)
            # on_by is set before OUT1 is sent, after the gate: if the port
            # fails during OUT1 or its read-back, `lost` latches (K6a).
            self.gate("OUT1")
            self.on_by = holder_key(h)
        self.write("OUT1" if on else "OUT0", "output", on,
                   holder=holder_key(h) if on else None)
        try:
            st = self.ask("STATUS?", "status", gated=True)
        except KA.SupplyError as e:
            self.trip("readback", what="STATUS?", want=on, error=str(e))
            raise Refused("fault", "STATUS? read-back failed: %s" % e)
        if self.supply.output_on(st) != on:
            self.trip("readback", what="STATUS? output bit", want=on,
                      got=self.supply.output_on(st))
            raise Refused("fault", "the output read back %s for %s"
                          % ("on" if not on else "off", "on" if on else "off"))
        self.on_by = holder_key(h) if on else None
        self.after_write(h, "OUT1" if on else "OUT0", st=st)
        return on

    # ---- the watch (K6a, K8a) ------------------------------------------------

    def watch(self):
        """Every lock_poll_s: the supply's port seen gone (K6a, no command
        sent), a look for a missing supply when due (K6a), the bench log
        (K8a) and the process that turned the output on (K8a). It never
        reads the supply's output."""
        while not self.stopping.wait(self.cfg["lock_poll_s"]):
            try:
                with self.mu:
                    gone = self.port_gone()
                    if gone is not None:
                        self.lost(gone)
                    if self.supply is None and time.monotonic() >= self.next_find:
                        self.find()
                    self.check_lock()
                    self.check_on_by_alive()
            except Lost:
                pass                    # K6a: lost() has logged it
            except Exception as e:      # the watch never dies quietly
                with self.mu:
                    self.record("watch-error", error="%s: %s" % (type(e).__name__, e))
                    if self.on_by is not None and self.fault is None:
                        self.trip("watch", error="%s: %s" % (type(e).__name__, e))

    def start_watch(self):
        self.watcher = threading.Thread(target=self.watch, name="supply-watch",
                                        daemon=True)
        self.watcher.start()

    # ---- requests (K1, K6, K7, K9) --------------------------------------------

    def dispatch(self, req, peer):
        """One request: its reply, a dict with ok."""
        try:
            return dict(self._dispatch(req, peer), ok=True)
        except Refused as e:
            return {"ok": False, "refused": e.kind, "error": str(e)}
        except Exception as e:      # never a dropped connection
            why = "%s: %s" % (type(e).__name__, e)
            with self.mu:
                self.record("error", op=req.get("op") if isinstance(req, dict)
                            else None, error=why)
            return {"ok": False, "refused": "error", "error": why}

    def _dispatch(self, req, peer):
        if not isinstance(req, dict):
            raise Refused("request", "a request is a JSON object")
        if req.get("v") != PROTOCOL:
            with self.mu:
                self.record("refused", rule="K1", got=req.get("v"), peer=peer)
            raise Refused("protocol", "request protocol %r, but this service "
                          "speaks %d (K1)" % (req.get("v"), PROTOCOL))
        op, role, pid = req.get("op"), req.get("role"), req.get("pid")
        if not isinstance(role, str) or not role or isinstance(pid, bool) \
                or not isinstance(pid, int) or pid <= 0:
            raise Refused("request", "every request carries its role and pid (K7)")
        if op not in WRITES + READS:
            raise Refused("request", "unknown op %r" % op)
        with self.mu:
            if op == "hello":
                return {"protocol": PROTOCOL, "absolute": self.cfg["absolute"],
                        "settle_tolerance_v": self.cfg["settle_tolerance_v"],
                        "supply": self.supply is not None, "idn": self.idn,
                        "journals": self.journals}
            if op == "read":
                return self.read(req)
            self.record("request", op=op, role=role, pid=pid, peer=peer,
                        args={k: v for k, v in req.items()
                              if k not in ("v", "op", "role", "pid")})
            self.gate(op)
            h = self.require_holder(req, peer)
            if op == "set":
                out = {}
                if req.get("volts") is None and req.get("amps") is None:
                    raise Refused("request", "set needs volts or amps")
                for k in ("volts", "amps"):
                    v = req.get(k)
                    if v is not None and (isinstance(v, bool)
                                          or not isinstance(v, (int, float))):
                        raise Refused("request", "%s must be a number" % k)
                # K3: both values checked before either is sent
                self._check_limits(req.get("volts"), req.get("amps"), holder=h)
                if req.get("volts") is not None:
                    out["volts"] = self.set_voltage(float(req["volts"]), h)
                if req.get("amps") is not None:
                    out["amps"] = self.set_current(float(req["amps"]), h)
                return {"read_back": out, "journal": self.journal_of(h)}
            if not isinstance(req.get("on"), bool):
                raise Refused("request", "output needs on: true or false")
            return {"read_back": {"on": self.set_output(req["on"], h)},
                    "journal": self.journal_of(h)}

    def read(self, req):
        out = {"supply": self.supply is not None, "fault": self.fault,
               "on_by": self.on_by, "commanded": dict(self.commanded),
               "holder": holder_key(self.holder),
               "journal": self.journal_of(self.holder),
               "unwritable": self.unwritable}
        if self.supply is None:
            out["missing"] = self.missing
            return out
        # K9: logged where a value changed; the holder's journal only when
        # the reader holds the bench
        h = self.holder
        mine = h is not None and h["who"] == req["role"] and h["pid"] == req["pid"]
        for field, query, name, kind in (
                ("status", "STATUS?", "status", "readback"),
                ("volts_set", "VSET1?", "voltage_set", "readback"),
                ("amps_set", "ISET1?", "current_set", "readback"),
                ("volts_out", "VOUT1?", "voltage_out", "measure"),
                ("amps_out", "IOUT1?", "current_out", "measure")):
            try:
                out[field] = self._io(name)
            except KA.SupplyError as e:
                self.record(kind + "-error", query=query, error=str(e), journal=mine)
                raise Refused("supply", "the supply's answer could not be read: %s" % e)
            self._log_read(kind, query, out[field], h if mine else None)
        out["on"] = self.supply.output_on(out["status"])
        return out


# ---- the socket ---------------------------------------------------------------

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        peer = peer_pid(self.request)
        for raw in self.rfile:
            try:
                req = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                reply = {"ok": False, "refused": "request", "error": "not JSON"}
            else:
                reply = self.server.service.dispatch(req, peer)
            self.wfile.write((json.dumps(reply, ensure_ascii=True) + "\n").encode("ascii"))
            self.wfile.flush()


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, service):
        path = service.cfg["socket"]
        if os.path.exists(path):
            os.unlink(path)
        socketserver.UnixStreamServer.__init__(self, path, Handler)
        os.chmod(path, SOCKET_MODE)
        self.service = service


def serve(service):
    """Look for the supply once (K6a: none found is no error), start the
    watch and serve until stopped. Returns the server, already serving on
    its own thread."""
    with service.mu:
        service.record("service-start", protocol=PROTOCOL,
                       absolute=service.cfg["absolute"])
        service.find()          # never raises: any error is no supply (K6a)
    service.start_watch()
    srv = Server(service)
    t = threading.Thread(target=srv.serve_forever, name="supply-socket", daemon=True)
    t.start()
    return srv


def stop(service, srv):
    service.stopping.set()
    srv.shutdown()
    srv.server_close()
    if service.watcher is not None:
        service.watcher.join(service.cfg["lock_poll_s"] + 5)
    service.close()
    try:
        os.unlink(service.cfg["socket"])
    except FileNotFoundError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vtrux_bench.supply.service")
    ap.add_argument("--config", required=True)
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        service = Service(cfg)
        srv = serve(service)
    except (ConfigError, OSError, BL.Refused) as e:
        print("refused: %s" % e, file=sys.stderr)
        return 2
    done = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: done.set())
    done.wait()
    stop(service, srv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
