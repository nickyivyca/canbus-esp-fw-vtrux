"""Virtual-bus slots for a run's own wall-clock checks (the charge-interposer
reviewer's job B, 2026-11-16; desk study B, AGENTS.md "One simulator bench
per set of ports").

A wall-clock check that names the virtual-bus segments it opens (Check.bus,
segment names of its suite's choosing) may run beside others of the same
run, up to the host's wallclock_slots, each on a bus of its own. This module
gives the engine four things, none of them project-specific:

  allocation(settings, slot, segments)
        {segment: (group, port)} for one slot, from settings.bus_alloc:
        group "239.0.<group_third + slot>.<i + 1>" and port
        port_base + slot * port_stride + i for the i-th segment. Handed to
        the check as the context key {bus_alloc} and the environment
        variable VTRUX_BUS_ALLOC, both "seg=group:port,seg=group:port"
        (format_alloc; parse_alloc reads it back).
  bound(ports)
        the UDP sockets bound to any of the ports now (ss -H -uanpe): the
        check is refused if there is one, before anything of it starts.
  Monitor(alloc, token)
        joins each allocated segment as the check's own sockets do (bound to
        the port on every address, SO_REUSEADDR and SO_REUSEPORT, joined to
        the group), first listens (listen(): any datagram before the check
        starts refuses it), then records every datagram's sender port while
        the check runs. A sender port is the check's own when every process
        holding a socket on it, other than this runner, carries the check's
        token in its environment (VTRUX_CHECK_TOKEN, set by the engine and
        inherited by what the check starts), and at least one does; it is
        foreign otherwise, and so is a port no process could be found for.
        A socket on an allocated port held by a process without the token is
        foreign too. report() gives the counts per segment, each segment's
        rate, and the foreign senders and holders; any foreign datagram or
        holder makes the check VOID (the engine).

        "This runner" is the runner's own PIDs and its fork copies: a
        process whose parent is a runner PID and whose command line is that
        runner's, byte for byte, so it has not exec'd (fork_copy). Between
        fork and exec a child of the runner holds every socket the runner
        holds, all slots' monitor sockets among them, with the runner's
        environment and no token. Before 2026-12-05 such a child was
        counted as foreign: the charge-interposer's run
        emulated_sc_03fb825b had 11 checks VOID on 291 such PIDs, 92 of
        them on the ports of more than one slot, and no foreign datagram
        (item V, the charge-interposer reviewer, 2026-12-04; fix design
        accepted 2026-12-05). The fork-copy test is made again at every
        scan, never cached, so a copy that then execs a program without
        the token and keeps a port is judged by the token from that scan.

        The re-check (item V, the charge-interposer reviewer's Q2 ruling
        (b), 2026-12-08). Each foreign holder is recorded when it is found:
        its parent (PPid), its command line, its start time (field 22 of
        /proc/<pid>/stat) and any other check's token in its environment.
        About recheck_s (0.05 s) later the monitor reads /proc/<pid>/fd
        again for the socket inodes that ss -e gave for it on the allocated
        port. Such a holder is recorded and does NOT make the check VOID
        only when all are true: (1) it holds none of those inodes now (or
        it is gone), (2) its parent is a runner PID or a process that
        carries the check's token, and (3) its environment was read and
        carries no other check's token (another check's process is a runner
        child too: the tester's addition, accepted by the reviewer
        2026-12-08). Every other foreign holder makes the check VOID, as
        before. The re-check fails closed: if ss gave no inode for the
        holder, there is nothing to look for, so it records "no inode" and
        is VOID (the gen-inhibit reviewer's objection to 20d18d9b, upheld
        2026-12-08). If the PID's start time at the re-check differs from
        the one recorded, another process has the PID: it records "pid
        reused" and is VOID. Why: in the charge-interposer's runs
        emulated_sc_1cb44702 and _r1, 12 checks were VOID on foreign
        holders only, with no foreign datagram, each on its slot's first
        port, and one PID on the ports of two slots at once. A runner child
        seen by ss before its exec and read from /proc after it fits that,
        but was not reproduced. Exec closes the runner's sockets (Python
        opens them close-on-exec), so such a child no longer holds the
        inode.

        One record per holder (the charge-interposer reviewer's batch of
        2026-12-10, user approved). A process found on more than one
        allocated port in one scan gets one record: "port" is the first of
        them, "ports" all of them, "inodes" those of every one, and the
        VOID text names the record's ports. Before, each port was a record
        of its own: the VOID index kept the first port and the holder
        record the last, so in the charge-interposer's run
        emulated_sc_ab733c20 the VOID text said "pid 2272868 on 31351" and
        the record 31352. Each record also carries "seen": what was read of
        the holder right after the ss scan that found it, before anything
        else: its process name as ss gave it, its command line and its
        parent. Why: in that run the holder was gone when the record was
        made, so its command line and parent were null. "seen" is recorded
        only; the re-check judges by the fields read when it is described,
        as before.

The rate is recorded for the comparison with a serial run (a symptom of
crossed buses is a rate many times the serial one: 5,780 fps against 351 on
2026-09-19); the judging of it is the comparison's, not this module's.

TTL 0 (hop_limit=0; vbus_open.open_virtual opens a bus so and checks it)
and the LAN counters stay the suite's and the operator's
(AGENTS.md "A virtual CAN bus is not automatically local").

RULES: each is switched off by a mutant in tests/test_vbus.py, which must
then fail.
"""

import os
import re
import select
import socket
import struct
import subprocess
import threading
import time

RULES = {k: True for k in (
    "distinct_slots", "bound_check", "listen_first", "foreign_sender", "foreign_holder",
    "unattributed_foreign", "token_owner", "runner_excluded",
    "fork_copy", "fork_copy_parent", "fork_copy_cmdline", "fork_copy_rescan",
    # the re-check (2026-12-08)
    "holder_recheck", "recheck_inode", "recheck_parent", "recheck_parent_check",
    "recheck_other_token", "holder_fields",
    # the send-back of 20d18d9b (2026-12-08)
    "recheck_no_inode", "recheck_pid_reused",
    # one record per holder, and what was seen of it at the scan (2026-12-10)
    "holder_one_record", "holder_seen")}

TOKEN_ENV = "VTRUX_CHECK_TOKEN"
ALLOC_ENV = "VTRUX_BUS_ALLOC"
DEFAULTS = {"group_third": 3, "port_base": 43300, "port_stride": 10}
PID = re.compile(r"pid=(\d+)")
USER = re.compile(r'\("((?:[^"\\]|\\.)*)",pid=(\d+)')
INO = re.compile(r"\bino:(\d+)")
SOCKET_LINK = re.compile(r"^socket:\[(\d+)\]$")
RECHECK_S = 0.05


class BusError(Exception):
    pass


def alloc_config(settings):
    """settings.bus_alloc with its defaults, or None when the settings have
    none (no slot is allocated and wallclock_slots must be 1)."""
    cfg = settings.get("bus_alloc")
    if cfg is None:
        return None
    out = dict(DEFAULTS)
    out.update(cfg)
    for k in DEFAULTS:
        if not isinstance(out[k], int) or out[k] < 0:
            raise BusError("settings.bus_alloc.%s must be a whole number >= 0, not %r"
                           % (k, out[k]))
    return out


def allocation(settings, slot, segments):
    """{segment: (group, port)} for slot (0, 1, ...) and the check's segments
    in their order (see the module's docstring)."""
    cfg = alloc_config(settings)
    if cfg is None:
        raise BusError("no settings.bus_alloc")
    if len(set(segments)) != len(segments) or not segments:
        raise BusError("a check's bus names its segments once each: %r" % (segments,))
    if len(segments) > max(cfg["port_stride"], 1) and RULES["distinct_slots"]:
        raise BusError("%d segments do not fit bus_alloc.port_stride %d"
                       % (len(segments), cfg["port_stride"]))
    third = cfg["group_third"] + (slot if RULES["distinct_slots"] else 0)
    if third > 255 or len(segments) > 254:
        raise BusError("slot %d is past the groups bus_alloc gives" % slot)
    stride = cfg["port_stride"] if RULES["distinct_slots"] else 0
    out = {}
    for i, seg in enumerate(segments):
        port = cfg["port_base"] + slot * stride + i
        if port > 65535:
            raise BusError("slot %d is past the ports bus_alloc gives" % slot)
        out[seg] = ("239.0.%d.%d" % (third, i + 1), port)
    return out


def format_alloc(alloc):
    return ",".join("%s=%s:%d" % (s, g, p) for s, (g, p) in alloc.items())


def parse_alloc(text):
    """format_alloc's string back to {segment: (group, port)}."""
    out = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        try:
            seg, rest = part.split("=", 1)
            group, port = rest.rsplit(":", 1)
            out[seg.strip()] = (group.strip(), int(port))
        except ValueError:
            raise BusError("not a bus allocation: %r" % text)
    return out


def ss_lines(ss=("ss",)):
    """ss -H -uanpe: every UDP socket, with its holders (-p) and its inode
    (-e, "ino:<n>")."""
    r = subprocess.run(list(ss) + ["-H", "-uanpe"], capture_output=True, text=True,
                       timeout=30)
    if r.returncode:
        raise BusError("ss -H -uanpe: rc %s %s" % (r.returncode, r.stderr.strip()[:200]))
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def local_port(line):
    f = line.split()
    try:
        return int(f[3].rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


def holders(port, lines):
    """The pids holding a socket bound to port, from ss lines."""
    out = set()
    for ln in lines:
        if local_port(ln) == port:
            out |= {int(p) for p in PID.findall(ln)}
    return out


def holder_inodes(port, lines):
    """{pid: set of socket inodes} for the sockets bound to port, from ss -e
    lines (a line with no "ino:" gives its pids an empty set)."""
    out = {}
    for ln in lines:
        if local_port(ln) == port:
            inos = {int(i) for i in INO.findall(ln)}
            for p in PID.findall(ln):
                out.setdefault(int(p), set()).update(inos)
    return out


def holder_names(port, lines):
    """{pid: process name as ss -p gives it} for the sockets bound to port."""
    out = {}
    for ln in lines:
        if local_port(ln) == port:
            for name, p in USER.findall(ln):
                out.setdefault(int(p), name)
    return out


def cmd_text(cmd):
    """A command line read from /proc (bytes or None) as recorded text."""
    return None if cmd is None else \
        cmd.replace(b"\0", b" ").decode("ascii", "replace").strip()[:200]


def fd_inodes(pid, proc="/proc"):
    """The socket inodes process pid holds now, from /proc/<pid>/fd: a set
    (empty when the process is gone), or None when its fds cannot be read
    (not this user's)."""
    d = os.path.join(proc, str(pid), "fd")
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return set()
    except OSError:
        return None
    out = set()
    for n in names:
        try:
            m = SOCKET_LINK.match(os.readlink(os.path.join(d, n)))
        except OSError:
            continue                      # closed meanwhile
        if m:
            out.add(int(m.group(1)))
    return out


def start_time(pid, proc="/proc"):
    """Process pid's start time, field 22 of /proc/<pid>/stat (clock ticks
    after boot), or None. The comm field is split off after its last ')'."""
    try:
        with open(os.path.join(proc, str(pid), "stat"), encoding="ascii",
                  errors="replace") as f:
            rest = f.read().rsplit(")", 1)[1].split()
        return int(rest[19])
    except (OSError, IndexError, ValueError):
        return None


def tokens(pid, proc="/proc"):
    """The VTRUX_CHECK_TOKEN values in process pid's environment (a list),
    or None if it cannot be read."""
    try:
        with open(os.path.join(proc, str(pid), "environ"), "rb") as f:
            env = f.read().split(b"\0")
    except OSError:
        return None
    pre = ("%s=" % TOKEN_ENV).encode()
    return [e[len(pre):].decode("ascii", "replace") for e in env if e.startswith(pre)]


def bound(ports, lines=None):
    """The ss lines of UDP sockets bound to any of ports."""
    if not RULES["bound_check"]:
        return []
    lines = ss_lines() if lines is None else lines
    ports = set(ports)
    return [ln for ln in lines if local_port(ln) in ports]


def has_token(pid, token, proc="/proc"):
    """Whether process pid carries token in its environment (None if it
    cannot be read: gone, or not this user's)."""
    try:
        with open(os.path.join(proc, str(pid), "environ"), "rb") as f:
            env = f.read().split(b"\0")
    except OSError:
        return None
    return ("%s=%s" % (TOKEN_ENV, token)).encode() in env


def cmdline(pid, proc="/proc"):
    """Process pid's command line as /proc gives it (bytes), or None if it
    cannot be read."""
    try:
        with open(os.path.join(proc, str(pid), "cmdline"), "rb") as f:
            return f.read()
    except OSError:
        return None


def parent(pid, proc="/proc"):
    """Process pid's parent PID from /proc/<pid>/status, or None if it
    cannot be read."""
    try:
        with open(os.path.join(proc, str(pid), "status"), encoding="ascii",
                  errors="replace") as f:
            for ln in f:
                if ln.startswith("PPid:"):
                    return int(ln.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def fork_copy(pid, runner_cmdlines, proc="/proc"):
    """Whether process pid is a fork copy of a runner PID that has not
    exec'd: its parent is in runner_cmdlines ({runner pid: its command
    line}) and its command line is that parent's, byte for byte. None if
    either cannot be read."""
    ppid = parent(pid, proc)
    cmd = cmdline(pid, proc)
    if ppid is None or cmd is None:
        return None
    if not RULES["fork_copy_cmdline"]:
        return ppid in runner_cmdlines
    if RULES["fork_copy_parent"]:
        if ppid not in runner_cmdlines:
            return False
        want = {runner_cmdlines[ppid]}
    else:
        want = set(runner_cmdlines.values())
    return bool(cmd) and cmd in want


def open_segment(group, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    s.bind(("", port))
    req = struct.pack("4s4s", socket.inet_aton(group), socket.inet_aton("0.0.0.0"))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, req)
    s.setblocking(False)
    return s


class Monitor:
    """One check's isolation monitor (see the module's docstring)."""

    def __init__(self, alloc, token, poll_s=0.5, ss=("ss",), runner_pids=None,
                 proc="/proc", recheck_s=RECHECK_S, sleep=time.sleep):
        self.alloc = dict(alloc)
        self.token = token
        self.poll_s = poll_s
        self.ss = ss
        self.proc = proc
        self.runner = set(runner_pids or {os.getpid()})
        # each runner PID's command line, read once: a fork copy's must equal it
        self.runner_cmdlines = {p: c for p, c in
                                ((p, cmdline(p, proc)) for p in self.runner) if c}
        self.fork_copies = set()     # pids seen as a runner's fork copy (recorded)
        self._fork_cached = set()    # used only with the rule fork_copy_rescan off
        self.socks = {}
        self.counts = {s: 0 for s in self.alloc}
        self.senders = {}            # port -> count
        self.sender_seg = {}         # port -> set of segments
        self.owner = {}              # port -> True / False (attributed)
        self.pid_own = {}            # pid -> True / False / None
        self.foreign_holders = {}    # pid -> port (each makes the check VOID)
        self.holder_details = {}     # pid -> what was recorded of it (re-check)
        self.recheck_s = recheck_s
        self._sleep = sleep
        self.before = 0
        self.errors = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._threads = []
        self.t0 = self.t1 = None

    def open(self):
        for seg, (g, p) in self.alloc.items():
            self.socks[seg] = open_segment(g, p)
        return self

    def _read(self, timeout):
        socks = list(self.socks.values())
        r, _, _ = select.select(socks, [], [], timeout)
        got = []
        for s in r:
            seg = next(k for k, v in self.socks.items() if v is s)
            while True:
                try:
                    _data, addr = s.recvfrom(65535)
                except (BlockingIOError, InterruptedError):
                    break
                got.append((seg, addr[1]))
        return got

    def listen(self, seconds):
        """Datagrams heard on the segments over `seconds`, before the check
        starts (each one refuses it)."""
        end = time.monotonic() + seconds
        n = 0
        while time.monotonic() < end:
            n += len(self._read(max(0.0, min(0.2, end - time.monotonic()))))
        self.before = n if RULES["listen_first"] else 0
        return self.before

    def start(self):
        self.t0 = time.monotonic()
        for fn in (self._recv_loop, self._attr_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def _recv_loop(self):
        while not self._stop.is_set():
            try:
                got = self._read(0.2)
            except (OSError, ValueError) as e:
                self.errors.append(repr(e))
                return
            with self._lock:
                for seg, port in got:
                    self.counts[seg] += 1
                    self.senders[port] = self.senders.get(port, 0) + 1
                    self.sender_seg.setdefault(port, set()).add(seg)

    def _own(self, pid):
        if pid not in self.pid_own or self.pid_own[pid] is None:
            self.pid_own[pid] = has_token(pid, self.token, self.proc) \
                if RULES["token_owner"] else True
        return self.pid_own[pid]

    def _is_runner(self, pid):
        """Whether pid counts as this runner: one of its PIDs, or a fork
        copy of one that has not exec'd, tested again at every call (never
        cached: a copy that execs is then judged by the token)."""
        if pid in self.runner:
            return True
        if not RULES["fork_copy"]:
            return False
        if not RULES["fork_copy_rescan"] and pid in self._fork_cached:
            return True
        if fork_copy(pid, self.runner_cmdlines, self.proc) is True:
            self.fork_copies.add(pid)
            self._fork_cached.add(pid)
            return True
        return False

    def attribute(self):
        """One pass: attribute new sender ports and look for foreign holders
        of the allocated ports."""
        try:
            lines = ss_lines(self.ss)
        except (BusError, OSError, subprocess.SubprocessError) as e:
            self.errors.append(str(e))
            return
        # what is seen of each possible holder right after the scan, before
        # anything else is read (recorded only, rule holder_seen)
        seen = {}
        if RULES["holder_seen"]:
            for _seg, (_g, port) in self.alloc.items():
                for pid, name in holder_names(port, lines).items():
                    if pid in seen or pid in self.runner or self.pid_own.get(pid) is True:
                        continue
                    seen[pid] = {"ss_name": name,
                                 "cmdline": cmd_text(cmdline(pid, self.proc)),
                                 "ppid": parent(pid, self.proc)}
        with self._lock:
            pending = [p for p in self.senders if p not in self.owner]
        for port in pending:
            pids = holders(port, lines)
            if RULES["runner_excluded"]:
                pids = {p for p in pids if not self._is_runner(p)}
            if not pids:
                continue                  # not seen yet; tried again, then at the end
            own = [self._own(p) for p in pids]
            if all(o is not None for o in own):
                self.owner[port] = all(own)
        found = []                        # [pid, [ports], inodes, record]
        by_pid = {}
        for seg, (_g, port) in self.alloc.items():
            for pid, inos in sorted(holder_inodes(port, lines).items()):
                if self._is_runner(pid) or pid in self.foreign_holders:
                    continue
                if self._own(pid) is False:
                    if pid in by_pid and RULES["holder_one_record"]:
                        # the same holder on another allocated port: one record
                        by_pid[pid][1].append(port)
                        by_pid[pid][2] |= inos
                        continue
                    by_pid[pid] = [pid, [port], set(inos), self._describe(pid)]
                    found.append(by_pid[pid])
        if not found:
            return
        if RULES["holder_recheck"]:
            self._sleep(self.recheck_s)
        for pid, ports, inos, d in found:
            port = ports[0]
            d.update(port=port, ports=ports, inodes=sorted(inos))
            if pid in seen:
                d["seen"] = seen[pid]
            excused = False
            d["recheck"] = None
            if RULES["holder_recheck"]:
                now = fd_inodes(pid, self.proc)
                st = start_time(pid, self.proc)
                if not inos and RULES["recheck_no_inode"]:
                    # ss gave no inode: nothing to look for, so the re-check
                    # cannot show that it let go (fail closed)
                    d["recheck"] = "no inode"
                elif (RULES["recheck_pid_reused"] and st is not None
                      and d["start_time"] is not None
                      and st != d["start_time"]):
                    # another process now has the PID: what was recorded
                    # (parent, token) is not of the process found now
                    d["recheck"] = "pid reused"
                else:
                    d["recheck"] = ("not read" if now is None else
                                    "held" if inos & now else "gone")
                gone = d["recheck"] == "gone" or not RULES["recheck_inode"]
                parent_ok = (d["parent_is"] in ("runner", "check")
                             or not RULES["recheck_parent"])
                # another check's process is a runner child too: one that
                # carries another check's token (or whose environment could
                # not be read) is never excused
                not_other = ((d["other_token"] is None and d["env_read"])
                             or not RULES["recheck_other_token"])
                excused = gone and parent_ok and not_other
            d["void"] = not excused
            if not RULES["holder_fields"]:
                d = {"port": port, "ports": ports, "void": d["void"]}
            self.holder_details[pid] = d
            if not excused:
                self.foreign_holders.setdefault(pid, port)

    def _describe(self, pid):
        """What is recorded of a foreign holder when it is found (re-check)."""
        ppid = parent(pid, self.proc)
        if ppid is None:
            is_ = None
        elif ppid in self.runner:
            is_ = "runner"
        elif RULES["recheck_parent_check"] and \
                has_token(ppid, self.token, self.proc) is True:
            is_ = "check"
        else:
            is_ = "other"
        cmd = cmdline(pid, self.proc)
        toks = tokens(pid, self.proc)
        return {"ppid": ppid, "parent_is": is_, "env_read": toks is not None,
                "cmdline": cmd_text(cmd),
                "start_time": start_time(pid, self.proc),
                "other_token": None if toks is None else
                ([t for t in toks if t != self.token] or None)}

    def _attr_loop(self):
        while not self._stop.wait(self.poll_s):
            self.attribute()

    def stop(self):
        self.attribute()
        self._stop.set()
        for t in self._threads:
            t.join(5)
        self.t1 = time.monotonic()
        for s in self.socks.values():
            try:
                s.close()
            except OSError:
                pass
        return self.report()

    def close(self):
        self._stop.set()
        for s in self.socks.values():
            try:
                s.close()
            except OSError:
                pass

    def report(self):
        """{counts, fps, senders, foreign {port: count}, unattributed {port:
        count}, foreign_holders {pid: port} (those that make it VOID),
        holders {pid: what was recorded: port, ports, inodes, ppid,
        parent_is, cmdline, start_time, other_token, recheck, void, and
        seen {ss_name, cmdline, ppid} when it was read} (every foreign
        holder found, VOID or not), excused_holders (how many did not make
        it VOID), foreign_datagrams, fork_copies (how many PIDs were seen
        as a runner's fork copy), void (why or None), errors}."""
        dur = max((self.t1 or time.monotonic()) - (self.t0 or time.monotonic()), 1e-9)
        foreign = {p: n for p, n in self.senders.items()
                   if self.owner.get(p) is False and RULES["foreign_sender"]}
        unattr = {p: n for p, n in self.senders.items() if p not in self.owner}
        bad = dict(foreign)
        if RULES["unattributed_foreign"]:
            bad.update(unattr)
        holders_ = self.foreign_holders if RULES["foreign_holder"] else {}
        whys = []
        if bad:
            whys.append("%d datagram(s) from %d sender port(s) not this check's (%s)" % (
                sum(bad.values()), len(bad), ", ".join(
                    "port %d x%d%s" % (p, n, "" if p in foreign else " unattributed")
                    for p, n in sorted(bad.items())[:5])))
        if holders_:
            # each holder's ports as its record gives them (rule holder_one_record)
            def on(pid, port):
                ports = self.holder_details.get(pid, {}).get("ports") \
                    if RULES["holder_one_record"] else None
                return "+".join(str(p) for p in (ports or [port]))
            whys.append("%d process(es) not this check's held an allocated port (%s)" % (
                len(holders_), ", ".join("pid %d on %s" % (pid, on(pid, port))
                                         for pid, port in sorted(holders_.items())[:5])))
        return {"counts": dict(self.counts),
                "fps": {s: round(n / dur, 1) for s, n in self.counts.items()},
                "duration_s": round(dur, 1),
                "senders": {str(p): n for p, n in sorted(self.senders.items())},
                "foreign": {str(p): n for p, n in sorted(foreign.items())},
                "unattributed": {str(p): n for p, n in sorted(unattr.items())},
                "foreign_holders": {str(k): v for k, v in sorted(holders_.items())},
                "holders": {str(k): v for k, v in sorted(self.holder_details.items())},
                "excused_holders": sum(1 for d in self.holder_details.values()
                                       if not d.get("void")),
                "foreign_datagrams": sum(bad.values()),
                "fork_copies": len(self.fork_copies),
                "void": "; ".join(whys) or None,
                "errors": self.errors[:5]}
