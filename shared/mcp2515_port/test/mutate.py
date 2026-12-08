#!/usr/bin/env python3
"""Break the MCP2515 fake one behaviour at a time; test_mcp2515_fake must fail on each.

A check that cannot fail is not a check (AGENTS.md; the tester skill). Each
mutant below undoes one behaviour README.md says the fake has, in a copy of
mcp2515_fake.c under the worktree's scratch/, and builds test_mcp2515_fake.c
against the copy. The run passes only if the unmutated build passes and
every mutant build fails.

A test run that does not end in RUN_TIMEOUT_S counts as a fail ("killed
(timed out)"): its process is killed. The unmutated run takes about 0.5 s
on madhouse, so 60 s is far above any run that ends. Without it, mutant
"a mode request waits for nothing" spun for 23.5 h in a run of 2026-12-04.
A timed-out unmutated run fails the whole run.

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
RUN_TIMEOUT_S = 60.0        # one test binary's run; a build has none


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
    ("errata request above a pending buffer not counted", "{ g.requests_above_pending++; break; }",
     "{ break; }"),
    ("errata: a frame being abandoned on the wire not counted",
     "if (tx_req(m) || g.tx[m].sending) { g.requests_above_pending++",
     "if (tx_req(m)) { g.requests_above_pending++"),
    ("errata: counted above, not below", "for (m = 0; m < n; m++) {\n    if (g.rts_together",
     "for (m = n + 1; m < 3; m++) {\n    if (g.rts_together"),
    ("errata: one RTS for several counted", "    if (g.rts_together & (1 << m)) continue;\n", ""),
    ("errata: a buffer pending before the RTS taken as requested with it",
     "if ((out & (1 << n)) && !tx_req(n)) together", "if (out & (1 << n)) together"),
    ("a frame being abandoned holds no identifier",
     "if (g.tx[m].sending) o = g.tx[m].on_wire;\n    else if (tx_req(m)) o = decode_tx(m);\n"
     "    else continue;",
     "if (!tx_req(m)) continue;\n    o = decode_tx(m);"),
    ("RTS requests TXB0 only", "for (n = 0; n < 3; n++)\n        if (together & (1 << n)) request(n);",
     "for (n = 0; n < 1; n++)\n        if (together & (1 << n)) request(n);"),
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
    ("no-ACK attempt never error-passive (a listen-only node hears no retry)",
     "if (w) w->error_passive = was_passive;", "if (w) w->error_passive = false && was_passive;"),
    ("no-ACK attempt error-passive one failure early (TEC taken after the count)",
     "if (w) w->error_passive = was_passive;", "if (w) w->error_passive = g.tec >= 128;"),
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
    ("no RXWAR", "if (rec >= 96) e |= MCP_EFLG_RXWAR;", "(void)0;"),
    ("RXWAR from TEC", "if (rec >= 96) e |= MCP_EFLG_RXWAR;", "if (tec >= 96) e |= MCP_EFLG_RXWAR;"),
    ("RXEP late", "if (rec >= 128) e |= MCP_EFLG_RXEP;", "if (rec >= 136) e |= MCP_EFLG_RXEP;"),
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
    ("mode delay ignored", "if (g.mode_delay_ns == 0 && !blocked) {", "if (!blocked) {"),
    ("refused mode taken", "if (g.refuse_modes & (1u << (m >> 5))) return;", "(void)0;"),
    # M4, C17 on the X2: a mode request waits for the attempt on the wire only
    ("a mode request waits for nothing", "if (g.mode_wait == MCP_FAKE_MODE_WAIT_NONE) return false;",
     "if (1) return false;"),
    ("the attempt on the wire holds no mode",
     "if (g.tx[n].sending || (g.mode_wait == MCP_FAKE_MODE_WAIT_ALL_SENT && tx_req(n))) return true;",
     "if (g.mode_wait == MCP_FAKE_MODE_WAIT_ALL_SENT && tx_req(n)) return true;"),
    ("every TXREQ holds the mode (s10.0's literal reading) by default",
     "if (g.tx[n].sending || (g.mode_wait == MCP_FAKE_MODE_WAIT_ALL_SENT && tx_req(n))) return true;",
     "if (g.tx[n].sending || tx_req(n)) return true;"),
    ("ALL_SENT by default", "g.mode_wait = MCP_FAKE_MODE_WAIT_ATTEMPT;", "g.mode_wait = MCP_FAKE_MODE_WAIT_ALL_SENT;"),
    ("an unacknowledged frame's retry holds the mode",
     "if (g.mode_pending && !mode_blocked() && g.mode_at_ns <= g.t_ns) apply_mode(g.mode_req);", "(void)0;"),
    ("a waiting mode request not counted", "if (blocked) g.mode_waits++;", "(void)blocked;"),
    # Normal or loopback from a mode that does not transmit with TXREQ set: not modelled
    ("the unmodelled state guessed", "        unmodelled(\"normal", "        (void)(\"normal"),
    ("the unmodelled state exits 0", "  fflush(stdout);\n  exit(1);", "  fflush(stdout);\n  exit(0);"),
    ("loopback not taken as transmitting",
     "return m == MCP_MODE_NORMAL || m == MCP_MODE_LOOPBACK; }", "return m == MCP_MODE_NORMAL; }"),
    ("the ABAT time not recorded", "    g.abat_ns = g.t_ns;\n", ""),
    ("the mode change time not recorded", "  g.mode_done_ns = g.t_ns;\n", ""),
    ("the mode request time not recorded",
     "    if ((v & MCP_MODE_MASK) != (was & MCP_MODE_MASK)) g.mode_req_ns = g.t_ns;\n", ""),
    ("a write that keeps REQOP moves the request time",
     "    if ((v & MCP_MODE_MASK) != (was & MCP_MODE_MASK)) g.mode_req_ns = g.t_ns;\n",
     "    g.mode_req_ns = g.t_ns;\n"),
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

# (name, text in mcp_fake_idf.c, its replacement): the ESP-IDF side, each
# caught by test_mcp_fake_idf.c.
IDF_MUTANTS = [
    ("CS edges never reach the chip",
     "if (s.level[cs] == 0 && ncs == 1) { s.level[cs] = 1; mcp_fake_cs_high(); }",
     "if (s.level[cs] == 0 && ncs == 1) { s.level[cs] = 1; }"),
    ("a pad with its output off driven low",
     "((s.en >> pin) & 1) ? (int)((s.out >> pin) & 1) : s.level[pin];", "((s.en >> pin) & 1) ? (int)((s.out >> pin) & 1) : 0;"),
    ("floating not counted", "s.floating++;", "(void)0;"),
    ("an IO MUX pad moved by connect_out_signal alone", "if (s.matrix[pin]) {",
     "if (s.matrix[pin] || s.out_sig[pin] == SIG_GPIO_OUT_IDX) {"),
    ("pad select ignored", "s.matrix[n] = true;\n  apply_pads();", "apply_pads();"),
    ("MCU_SEL by REG_WRITE ignored", "s.matrix[n] = ((v >> MCU_SEL_S) & MCU_SEL) == PIN_FUNC_GPIO;", "(void)n;"),
    ("W1TC sets", "else if (a == GPIO_OUT_W1TC_REG) s.out &= ~lo;", "else if (a == GPIO_OUT_W1TC_REG) s.out |= lo;"),
    ("OUT1 lands in the first set", "else if (a == GPIO_OUT1_W1TS_REG) s.out |= hi;",
     "else if (a == GPIO_OUT1_W1TS_REG) s.out |= lo;"),
    ("output enable ignored", "else if (a == GPIO_ENABLE_W1TS_REG) s.en |= lo;",
     "else if (a == GPIO_ENABLE_W1TS_REG) (void)lo;"),
    ("GPIO_IN reads MISO without FUN_IE", "if (!(s.iomux[i] & FUN_IE)) {", "if (0) {"),
    ("the bus leaves MISO's input off", "if (cfg->miso_io_num >= 0) s.iomux[cfg->miso_io_num] |= FUN_IE;",
     "(void)0;"),
    ("unknown register reads not counted", "  s.reg_unknown++;\n  return 0;\n}", "  return 0;\n}"),
    ("stall field C0 wrong", "(s.stalled[1] ? 2u << RTC_CNTL_SW_STALL_APPCPU_C0_S : 0u);",
     "(s.stalled[1] ? 1u << RTC_CNTL_SW_STALL_APPCPU_C0_S : 0u);"),
    ("the calling core may be stalled", "if (!s.two || c == s.core || c < 0 || c > 1) { s.stall_misuse++; return; }",
     "if (!s.two || c < 0 || c > 1) { s.stall_misuse++; return; }"),
    ("restall not counted", "if (s.stalled[c]) s.restalls++;\n  else s.stalls++;", "s.stalls++;"),
    ("a stalled core keeps running", "return s.two && !s.stalled[1 - s.core];", "return s.two;"),
    ("the peripheral stops when its core stalls", "if (s.async.active && s.async.next_ns < next)",
     "if (s.async.active && other_running() && s.async.next_ns < next)"),
    ("writes before the stall not recorded", "s.writes_at_stall = s.reg_writes + s.rom_calls;",
     "s.writes_at_stall = 0;"),
    ("esp_rom_delay_us moves no time", "idf_advance_to(mcp_fake_now_ns() + (uint64_t)us * 1000ull);\n}",
     "(void)us;\n}"),
    ("vTaskDelay at 100 Hz", "const uint64_t ms = (uint64_t)ticks * 1000ull / configTICK_RATE_HZ;",
     "const uint64_t ms = (uint64_t)ticks * 10ull;"),
    ("cycle count at 160 MHz", "#define CPU_MHZ 240u", "#define CPU_MHZ 160u"),
    ("allocations not counted", "  s.allocs++;\n", ""),
    ("logs not counted", "  s.logs++;\n", ""),
    ("transactions clocked LSB first", "return (tx[i / 8] >> (7 - i % 8)) & 1;", "return (tx[i / 8] >> (i % 8)) & 1;"),
    ("a part-byte length taken", "t->length == 0 || t->length % 8 ||", "t->length == 0 ||"),
    ("transaction flags not counted", "if (t->flags) s.spi.trans_flags++;", "(void)0;"),
    ("unrouted transactions not counted", "if (!routed()) s.spi.trans_unrouted++;", "(void)0;"),
    ("a second bus init taken", "if (s.bus_up[host]) { s.spi.bus_init_refused++; return ESP_ERR_INVALID_STATE; }",
     "(void)0;"),
    ("a device with no bus taken", "if (!s.bus_up[host]) return ESP_ERR_INVALID_STATE;", "(void)0;"),
    ("INT not the chip's", "return mcp_fake_int_level();\n  }", "return 1;\n  }"),
    ("unconfigured reads not counted",
     "if (s.cfg_mode[pin] < 0 || !(s.cfg_mode[pin] & GPIO_MODE_INPUT)) s.unconfigured_reads++;", "(void)0;"),
    ("the other core's loop at half the period", "s.act_next_ns += (uint64_t)s.act_period_us * 1000ull;",
     "s.act_next_ns += (uint64_t)s.act_period_us * 500ull;"),
    ("misused signals not counted", "if (out_inv || oen_inv || sig != SIG_GPIO_OUT_IDX) s.sig_misuse++;", "(void)0;"),
    ("a TWAI port answered as no port",
     "if (board_can_kind(port) != BOARD_CAN_SPI) return ESP_ERR_NOT_SUPPORTED;",
     "if (board_can_kind(port) != BOARD_CAN_SPI) return ESP_ERR_INVALID_ARG;"),
    ("a failed allocation counted",
     "if (s.fail_from && s.alloc_calls >= s.fail_from) return NULL;\n  s.allocs++;",
     "s.allocs++;\n  if (s.fail_from && s.alloc_calls >= s.fail_from) return NULL;"),
    ("add_device never fails", "if (s.fail_add) return ESP_ERR_NO_MEM;", "(void)0;"),
    ("fail-from counted from the program's start", "s.fail_from = n ? s.alloc_calls + n : 0;",
     "s.fail_from = n;"),
    ("a bus freed with its device on it", "if (!s.bus_up[host] || (s.dev_up && s.spi.host == (int)host)) {",
     "if (!s.bus_up[host]) {"),
    ("a freed bus stays up", "  s.bus_up[host] = false;\n  s.spi.bus_frees++;", "  s.spi.bus_frees++;"),
]


def run(cmd, timeout=None):
    """cmd's exit code, or None when it did not end in timeout s (subprocess.run
    kills it then)."""
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return None


def build_and_run(cc, src, out, name, idf=None):
    """test_mcp2515_fake.c on the chip src, or, with idf, test_mcp_fake_idf.c on
    the chip src and the ESP-IDF side idf: "did not build", "fail", "timed out"
    (no end in RUN_TIMEOUT_S, killed) or "pass"."""
    exe = os.path.join(out, name)
    if idf is None:
        cmd = [cc, "-std=c11", "-O1", "-w", "-I" + HERE, "-o", exe,
               os.path.join(HERE, "test_mcp2515_fake.c"), src]
    else:
        cmd = [cc, "-std=c11", "-O1", "-w", "-I" + os.path.join(HERE, "host"), "-I" + HERE, "-o", exe,
               os.path.join(HERE, "test_mcp_fake_idf.c"), idf, src]
    if run(cmd) != 0:
        return "did not build"
    rc = run([exe], timeout=RUN_TIMEOUT_S)
    if rc is None:
        return "timed out"
    return "pass" if rc == 0 else "fail"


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
    chip = os.path.join(HERE, "mcp2515_fake.c")
    idf = os.path.join(HERE, "mcp_fake_idf.c")
    with open(chip, encoding="utf-8") as f:
        chip_base = f.read()
    with open(idf, encoding="utf-8") as f:
        idf_base = f.read()
    clean = build_and_run(a.cc, chip, a.out, "clean")
    clean_idf = build_and_run(a.cc, chip, a.out, "clean_idf", idf=idf)
    print("unmutated: %s; ESP-IDF side unmutated: %s" % (clean, clean_idf))
    ok = clean == "pass" and clean_idf == "pass"
    sets = [("M", MUTANTS, chip_base, False), ("I", IDF_MUTANTS, idf_base, True)]
    for tag, mutants, base, is_idf in sets:
        for i, (name, old, new) in enumerate(mutants):
            label = "%s%02d" % (tag, i)
            n = base.count(old)
            if n != 1:
                print("%s %-48s BAD MUTANT: its text occurs %d times" % (label, name, n))
                ok = False
                continue
            src = os.path.join(a.out, "%s.c" % label)
            with open(src, "w", encoding="utf-8", newline="\n") as f:
                f.write(base.replace(old, new))
            if is_idf:
                verdict = build_and_run(a.cc, chip, a.out, label, idf=src)
            else:
                verdict = build_and_run(a.cc, src, a.out, label)
            killed = verdict in ("fail", "timed out")
            print("%s %-48s %s" % (label, name, ("killed (timed out)" if verdict == "timed out"
                                                 else "killed") if killed
                                   else "SURVIVED (" + verdict + ")"), flush=True)
            ok = ok and killed
    total = len(MUTANTS) + len(IDF_MUTANTS)
    print("mutants: %d (%d of the chip, %d of the ESP-IDF side), %s" % (
        total, len(MUTANTS), len(IDF_MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
