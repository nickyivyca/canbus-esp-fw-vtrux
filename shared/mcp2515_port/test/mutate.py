#!/usr/bin/env python3
"""Break the MCP2515 fake one behaviour at a time; test_mcp2515_fake must fail on each.

A check that cannot fail is not a check (AGENTS.md; the tester skill). Each
mutant below undoes one behaviour README.md says the fake has, in a copy of
mcp2515_fake.c under the worktree's scratch/, and builds test_mcp2515_fake.c
against the copy. The run passes only if the unmutated build passes and
every mutant build fails.

    python3 -B shared/mcp2515_port/test/mutate.py [--out DIR] [--cc gcc]

DIR must not exist: the run makes it and removes it when it ends, pass or fail
(AGENTS.md, "Removing scratch"). A folder it cannot remove is printed with the
reason. By default DIR is this run's own folder,
scratch/mcp2515_fake-mutants/<time>_<pid>/ at the worktree's root, so a folder
left by a killed run (which no finally covers) does not stop the next run.
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
RUNS = os.path.join(ROOT, "scratch", "mcp2515_fake-mutants")


def long_path(p):
    """p made absolute, and on Windows in the \\\\?\\ form, which has no 260-character limit."""
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        p = "\\\\?\\" + p
    return p


def remove_tree(path):
    """Remove path and everything in it. A file or folder that will not go is made
    writable and tried again. True if path is gone; otherwise the path and the
    reason are printed and False is returned."""
    failed = []

    def again(func, p, exc):
        try:
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if os.path.isdir(p) else 0))
            func(p)
        except OSError as e:
            failed.append((p, e))

    lp = long_path(path)
    if not os.path.lexists(lp):
        return True
    if sys.version_info >= (3, 12):
        shutil.rmtree(lp, onexc=again)
    else:
        shutil.rmtree(lp, onerror=lambda func, p, ei: again(func, p, ei[1]))
    if os.path.lexists(lp):
        why = failed[0] if failed else (path, "still there after removal")
        print("could not remove %s: %s (%s)" % (path, why[1], why[0]), file=sys.stderr)
        return False
    return True


# (name, text in mcp2515_fake.c, its replacement). Each text occurs once.
MUTANTS = [
    # M7: the transmit order
    ("equal TXP: lowest buffer first", "default: better = true; break;",
     "default: better = false; break;"),
    ("tie-break oldest is newest", "better = g.tx[n].req_order < g.tx[best].req_order;",
     "better = g.tx[n].req_order > g.tx[best].req_order;"),
    ("tie-break newest is oldest", "better = g.tx[n].req_order > g.tx[best].req_order;",
     "better = g.tx[n].req_order < g.tx[best].req_order;"),
    ("TXP: lower wins", "better = p > best_p;", "better = p < best_p;"),
    ("unequal TXP not counted", "if (unequal) g.txp_unequal++;", "(void)unequal;"),
    ("same identifier not counted", "{ g.same_id_coresident++; break; }", "{ break; }"),
    ("a frame being abandoned holds no identifier",
     "if (g.tx[m].sending) o = g.tx[m].on_wire;\n    else if (tx_req(m)) o = decode_tx(m);\n"
     "    else continue;",
     "if (!tx_req(m)) continue;\n    o = decode_tx(m);"),
    ("RTS requests TXB0 only", "for (n = 0; n < 3; n++)\n        if ((out & (1 << n)) && !tx_req(n)) request(n);",
     "for (n = 0; n < 1; n++)\n        if ((out & (1 << n)) && !tx_req(n)) request(n);"),
    ("a failed attempt keeps the wire (no reselection)",
     "  if (m == MCP_MODE_NORMAL && g.t_ns < g.foreign_busy_ns) return;",
     "  if (m == MCP_MODE_NORMAL && g.t_ns < g.foreign_busy_ns) return;\n"
     "  for (n = 0; n < 3; n++)\n    if (tx_req(n) && g.tx[n].start_ns && n != 2) { best = n; break; }\n"
     "  if (best >= 0) { g.tx[best].sending = true; g.tx[best].on_wire = decode_tx(best);\n"
     "    g.tx[best].start_ns = g.t_ns; g.tx[best].done_ns = g.t_ns + mcp_fake_frame_time_ns(&g.tx[best].on_wire); return; }"),
    # M8: aborts and outcomes
    ("an abort cuts the frame on the wire", "if (g.tx[n].sending) abort_sending(n);",
     "if (0) abort_sending(n);"),
    ("an aborted waiting frame sets no ABTF",
     "g.regs[c] = (uint8_t)((g.regs[c] & ~MCP_TXB_TXREQ) | MCP_TXB_ABTF);",
     "g.regs[c] = (uint8_t)(g.regs[c] & ~MCP_TXB_TXREQ);"),
    ("success sets no TXnIF", "g.regs[MCP_R_CANINTF] |= (uint8_t)(MCP_INTF_TX0IF << n);", "(void)0;"),
    ("worst-case abort knob ignored",
     "if (g.abort_worst_case && b->done_ns < latest) b->done_ns = latest;", "(void)latest;"),
    ("unexplained knob ignored", "if (b->unexplained_next) {", "if (0) {"),
    ("reload counted per byte", "if (g.tx[n].sending && !g.reload_counted) {", "if (g.tx[n].sending) {"),
    ("reload never corrupts",
     "if (g.tx[n].sending && g.reload_mode == MCP_FAKE_RELOAD_CORRUPTS) g.tx[n].on_wire = decode_tx(n);",
     "(void)n;"),
    ("writes while pending not counted", "if (tx_req(n)) g.tx_writes_while_pending++;", "(void)n;"),
    ("LOAD TX from D0 starts at SIDH", "((abc & 1) ? 5 : 0)", "0"),
    # errors and bus-off (M10)
    ("no-ACK TEC not held at 128", "if (g.tec >= 128) tec_set(128);", "(void)0;"),
    ("no-ACK sets no MERRF",
     "  g.regs[MCP_R_CANINTF] |= MCP_INTF_MERRF;\n  tec_set((uint16_t)(g.tec + 8));\n  if (g.tec >= 128)",
     "  tec_set((uint16_t)(g.tec + 8));\n  if (g.tec >= 128)"),
    ("no TEC decrement on success", "if (!loop && g.tec > 0) tec_set((uint16_t)(g.tec - 1));", "(void)0;"),
    ("bus-off at TEC 512", "if (g.tec > 255) {", "if (g.tec > 511) {"),
    ("bus-off recovery in half the time",
     "g.bus_off_recover_ns = g.t_ns + mcp_fake_bus_off_recovery_ns();",
     "g.bus_off_recover_ns = g.t_ns + mcp_fake_bus_off_recovery_ns() / 2;"),
    ("recovery leaves TEC", "  tec_set(0);\n  g.regs[MCP_R_REC] = 0;", "  g.regs[MCP_R_REC] = 0;"),
    ("bus-off receives", "  const uint8_t m = mode_now();\n  if (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) return;",
     "  const uint8_t m = mode_now();"),
    ("bus-off sends",
     "g.foreign_next_ns <= g.t_ns) return;\n  if (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) return;",
     "g.foreign_next_ns <= g.t_ns) return;"),
    ("no TXWAR", "if (tec >= 96) e |= MCP_EFLG_TXWAR;", "(void)0;"),
    ("TXEP late", "if (tec >= 128) e |= MCP_EFLG_TXEP;", "if (tec >= 136) e |= MCP_EFLG_TXEP;"),
    ("no ERRIF on an EFLG change",
     "if (e != g.regs[MCP_R_EFLG]) g.regs[MCP_R_CANINTF] |= MCP_INTF_ERRIF;", "(void)0;"),
    # register file and SPI
    ("BIT MODIFY mask kept on any register",
     "if (!mcp_fake_is_bit_modifiable(g.addr)) mask = 0xFF;", "(void)0;"),
    ("CANSTAT writable", "if ((a & 0x0F) == 0x0E) return;  /* CANSTAT */", "(void)0;"),
    ("TEC writable", "if (a == MCP_R_TEC || a == MCP_R_REC) return;", "(void)0;"),
    ("CNF writable outside configuration", "mode_now() != MCP_MODE_CONFIG)\n    return;  /* RECALLED */",
     "0)\n    return;"),
    ("EFLG fully writable", "g.regs[a] = (uint8_t)((g.regs[a] & 0x3F) | (v & 0xC0));", "g.regs[a] = v;"),
    ("CANCTRL at reset 97h", "g.regs[a] = MCP_MODE_CONFIG | 0x07;", "g.regs[a] = MCP_MODE_CONFIG | 0x17;"),
    ("a partial byte completes", "if (bits > 7) bits = 7;", "bits = 8;"),
    ("cut instructions not counted", "    g.cut_instructions++;", "    (void)0;"),
    ("no oscillator wait after RESET", "if (g.t_ns < g.busy_until_ns) {", "if (0) {"),
    ("SPI bytes take half the time",
     "run_to(g.t_ns + (1000000000ull / g.spi_hz - half));", "run_to(g.t_ns);"),
    ("MISO LSB first", "return (g.resp >> (7 - g.out_idx)) & 1;", "return (g.resp >> g.out_idx) & 1;"),
    ("READ STATUS: TXREQ in TXnIF's bit", "if (tx_req(0)) s |= MCP_ST_TX0REQ;", "if (tx_req(0)) s |= MCP_ST_TX0IF;"),
    ("RX STATUS without the type", "s |= (uint8_t)((ext ? 0x10 : 0) | (rtr ? 0x08 : 0));", "(void)rtr;"),
    ("no bit stuffing", "return n + stuffed + 13;", "return n + 13;"),
    # modes, bit rate (M2, M3, M4)
    ("BTLMODE 0: PS2 always 2", "ps2 = ps1 > 2u ? ps1 : 2u;", "ps2 = 2u;"),
    ("wrong rate still receives", "if (!rate_ok()) { g.rate_mismatches++; return; }", "(void)0;"),
    ("wrong rate still sends", "if (!loop && (g.bus_errors_on || !rate_ok())) {", "if (!loop && g.bus_errors_on) {"),
    ("listen-only sends", "if (m != MCP_MODE_NORMAL && m != MCP_MODE_LOOPBACK) return;",
     "if (m == MCP_MODE_CONFIG) return;"),
    ("loopback needs an ACK", "if (loop || g.acked) {", "if (g.acked) {"),
    ("loopback receives nothing", "if (loop) rx_frame(&b->on_wire, ++g.store_counter);", "(void)0;"),
    ("loopback receives the segment", "if (m != MCP_MODE_NORMAL && m != MCP_MODE_LISTEN) return;",
     "if (m == MCP_MODE_CONFIG) return;"),
    ("acknowledging in listen-only", "return mode_now() == MCP_MODE_NORMAL &&",
     "return mode_now() != MCP_MODE_CONFIG &&"),
    ("mode delay ignored", "if (g.mode_delay_ns == 0) {", "if (1) {"),
    ("refused mode taken", "if (g.refuse_modes & (1u << (m >> 5))) return;", "(void)0;"),
    ("foreign frames do not hold the wire",
     "  if (m == MCP_MODE_NORMAL && g.t_ns < g.foreign_busy_ns) return;\n", ""),
    # receive (M9, M11)
    ("BUKT ignored", "if (!(g.regs[MCP_R_RXB0CTRL] & MCP_RXB0_BUKT)) {", "if (0) {"),
    ("keep newest keeps the oldest",
     "if (g.mab_held) g.rx_lost++;\n      g.mab = *f;",
     "if (g.mab_held) { g.rx_lost++; break; }\n      g.mab = *f;"),
    ("held frame never stored", "g.rx_held_stored++;\n    store_rx(n, &g.mab, g.mab_seq);",
     "g.rx_held_stored++;"),
    ("held frame gets a new sequence", "store_rx(n, &g.mab, g.mab_seq);",
     "store_rx(n, &g.mab, ++g.store_counter);"),
    ("overflow sets RX1OVR (keep newest)",
     "    default:\n      g.regs[MCP_R_EFLG] |= MCP_EFLG_RX0OVR;",
     "    default:\n      g.regs[MCP_R_EFLG] |= MCP_EFLG_RX1OVR;"),
    ("READ RX does not free the buffer",
     "g.regs[MCP_R_CANINTF] &= (uint8_t)~(which ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);", "(void)which;"),
    ("READ RX m ignored", "+ ((out & 0x02) ? 5 : 0));", ");"),
    ("taken log without sequence", "g.taken[g.taken_n] = g.rx_seq[n], g.taken_n++;", "g.taken_n++;"),
    ("when-freed hook never delivers", "segment_frame(&g.pend[n]);", "(void)0;"),
    ("midread fires on the other buffer", "g.rx_which == g.mid_buf &&", "1 &&"),
    ("after-read delivered at once", "g.after0_at_ns = g.t_ns + g.after0_ns;", "g.after0_at_ns = g.t_ns;"),
    ("INT ignores CANINTE", "return (g.regs[MCP_R_CANINTF] & g.regs[MCP_R_CANINTE]) != 0;",
     "return g.regs[MCP_R_CANINTF] != 0;"),
    # M12: ABAT
    ("ABAT does nothing", "if (!(was & MCP_CANCTRL_ABAT) && (v & MCP_CANCTRL_ABAT)) {", "if (0) {"),
    ("ABAT cuts the frame on the wire",
     "g.regs[MCP_R_TXB0CTRL + n * 0x10] &= (uint8_t)~MCP_TXB_TXREQ;\n        abort_sending(n);",
     "g.tx[n].sending = false;\n        abort_waiting(n, true);"),
    ("a request while ABAT is set goes", "if (g.regs[MCP_R_CANCTRL] & MCP_CANCTRL_ABAT) {", "if (0) {"),
]


def run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True).returncode


def build_and_run(cc, src, out, name):
    """test_mcp2515_fake.c on src: "did not build", "fail" or "pass"."""
    exe = os.path.join(out, name)
    rc = run([cc, "-std=c11", "-O1", "-w", "-I" + HERE, "-o", exe,
              os.path.join(HERE, "test_mcp2515_fake.c"), src])
    if rc != 0:
        return "did not build"
    return "pass" if run([exe]) == 0 else "fail"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", help="the run's folder, which must not exist (default: a new "
                    "<time>_<pid> folder under scratch/mcp2515_fake-mutants/)")
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    a = ap.parse_args(argv)
    if a.out is None:
        a.out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    if os.path.lexists(a.out):
        print("%s already exists: remove it or give another --out (this run removes the folder "
              "it makes, so it does not run in one it did not make)" % a.out, file=sys.stderr)
        return 2
    os.makedirs(a.out)
    try:
        return run_mutants(a)
    finally:
        remove_tree(a.out)


def run_mutants(a):
    with open(os.path.join(HERE, "mcp2515_fake.c"), encoding="utf-8") as f:
        base = f.read()
    clean = build_and_run(a.cc, os.path.join(HERE, "mcp2515_fake.c"), a.out, "clean")
    print("unmutated: %s" % clean)
    ok = clean == "pass"
    for i, (name, old, new) in enumerate(MUTANTS):
        n = base.count(old)
        if n != 1:
            print("M%02d %-48s BAD MUTANT: its text occurs %d times" % (i, name, n))
            ok = False
            continue
        src = os.path.join(a.out, "m%02d.c" % i)
        with open(src, "w", encoding="utf-8", newline="\n") as f:
            f.write(base.replace(old, new))
        verdict = build_and_run(a.cc, src, a.out, "m%02d" % i)
        killed = verdict == "fail"
        print("M%02d %-48s %s" % (i, name, "killed" if killed else "SURVIVED (" + verdict + ")"))
        ok = ok and killed
    print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
