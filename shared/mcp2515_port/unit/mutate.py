#!/usr/bin/env python3
"""Break mcp2515_port one behaviour at a time; its unit tests must fail on each.

The implementor's (README.md), beside the unit tests it scores. Each mutant
below undoes one behaviour in a copy of mcp2515_port.c or
mcp2515_port_restart.c, and builds and runs the four unit binaries against
the copy; a mutant is caught when any of them fails. The run passes only if
the unmutated build passes and every mutant builds and fails. A mutant that
does not build is not a catch, and one whose text does not occur exactly
once ran nothing; either fails the run. Self-checks, not verification:
acceptance is the testers', on the host fake in test/.

    python3 shared/mcp2515_port/unit/mutate.py [--only N,N...] [--cc gcc]

From the repo root, where make and the C compiler are (Linux, or WSL). The
copies and binaries go in this run's own folder in the worktree's scratch/,
scratch/mcp2515_port-unit-mutants/<time>_<pid>/, removed when the run ends,
pass or fail (AGENTS.md "Removing scratch").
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
# The unit build reads can_port's header and twai_port's stand-ins.
COMPONENTS = ("shared/mcp2515_port", "shared/can_port", "shared/twai_port")
UNIT = "shared/mcp2515_port/unit"
MP = "shared/mcp2515_port/mcp2515_port.c"
MR = "shared/mcp2515_port/mcp2515_port_restart.c"
BINS = ("test_mcp2515_port_s3", "test_mcp2515_port_c3", "test_mcp2515_port_other",
        "test_mcp2515_port_diag")

# (name, file, text, its replacement). Each text occurs once in its file.
MUTANTS = [
    # M2: setup.
    ("setup takes a fast clock", MP,
     "\n        || cfg->spi_hz > MCP2515_PORT_SPI_HZ_MAX", ""),
    ("setup takes a zero receive ring", MP,
     "if (cfg->rx_ring_len == 0 || cfg->tx_ring_len == 0", "if (cfg->tx_ring_len == 0"),
    ("setup takes any crystal", MP, " || sc.crystal_hz != CRYSTAL_HZ)", ")"),
    ("setup takes any controller", MP, "sc.controller != BOARD_SPI_CAN_MCP2515 || ", ""),
    ("setup twice", MP, "    if (s_set_up || s_up)\n", "    if (s_up)\n"),
    ("setup's unwind keeps the rings", MP,
     "        heap_caps_free(rx);\n        heap_caps_free(tx);\n        return err;",
     "        return err;"),
    ("setup's unwind keeps the bus", MP, "(void)spi_bus_free(sc.host);", "(void)0;"),
    ("SPI with DMA", MP, "SPI_DMA_DISABLED", "SPI_DMA_CH_AUTO"),
    ("SPI mode 3", MP, "dev.mode = 0;", "dev.mode = 3;"),
    ("INT without its pull-up", MP, "GPIO_PULLUP_ENABLE", "GPIO_PULLUP_DISABLE"),
    ("restart stop not armed", MP,
     "    mcp2515_port_restart_arm(cfg->board_port, sc.cs, sc.sck, sc.miso, sc.mosi);\n", ""),
    ("restart stop armed with CS and SCK swapped", MP,
     "sc.cs, sc.sck, sc.miso, sc.mosi", "sc.sck, sc.cs, sc.miso, sc.mosi"),
    ("resolve time without its margin", MP, "\n                   + RESOLVE_MARGIN_US;", ";"),
    ("500 kbit/s timing wrong", MP,
     "{ cnf[0] = 0x86; cnf[1] = 0xF0; cnf[2] = 0x00; }",
     "{ cnf[0] = 0x85; cnf[1] = 0xF0; cnf[2] = 0x00; }"),
    # M3: bring-up.
    ("no SPI reset", MP, "    (void)xfer(&reset, NULL, 1);\n", "    (void)reset;\n"),
    ("no oscillator wait", MP, "    vTaskDelay(pdMS_TO_TICKS(OSC_WAIT_MS));\n", ""),
    ("configuration mode not read back", MP,
     "    if (!wait_mode(MODE_CONFIG))\n    {\n        s_step = MCP2515_PORT_STEP_RESET;",
     "    if (0)\n    {\n        s_step = MCP2515_PORT_STEP_RESET;"),
    ("no rollover", MP, "#define RXB0CTRL_VALUE  0x64", "#define RXB0CTRL_VALUE  0x60"),
    ("buffer 1 filtered", MP, "#define RXB1CTRL_VALUE  0x60", "#define RXB1CTRL_VALUE  0x00"),
    ("receive buffer 1's interrupt off", MP,
     "    write_reg(REG_CANINTE, INTE_RX0IE | INTE_RX1IE);",
     "    write_reg(REG_CANINTE, INTE_RX0IE);"),
    ("timing not read back", MP, "memcmp(back, s_cnf, 3) != 0 || ", ""),
    ("mode not read back", MP,
     "    if (!chip_mode(reqop(s_mode)))", "    if ((chip_mode(reqop(s_mode)), 0))"),
    ("listen-only as normal", MP,
     "MCP2515_PORT_MODE_LISTEN_ONLY ? MODE_LISTEN", "MCP2515_PORT_MODE_LISTEN_ONLY ? MODE_NORMAL"),
    ("loopback as normal", MP,
     "MCP2515_PORT_MODE_LOOPBACK    ? MODE_LOOPBACK", "MCP2515_PORT_MODE_LOOPBACK    ? MODE_NORMAL"),
    ("bring-ups not counted", MP, "    s_cnt.bring_ups++;\n", ""),
    ("old error flags kept at a bring-up", MP,
     "    s_eflg = 0;\n    s_last_eflg = 0;\n    s_bus_off = false;\n    s_up = true;",
     "    s_up = true;"),
    # M4: teardown and modes.
    ("teardown leaves the chip on the bus", MP,
     "    const bool config = chip_mode(MODE_CONFIG);", "    const bool config = true;"),
    ("teardown's receive ring not counted", MP,
     "    s_cnt.rx_discarded_teardown += ring_clear(&s_rx);", "    (void)ring_clear(&s_rx);"),
    ("teardown's transmit ring not counted", MP,
     "    s_cnt.tx_discarded_teardown += ring_clear(&s_tx) + ",
     "    (void)ring_clear(&s_tx);\n    s_cnt.tx_discarded_teardown += "),
    ("teardown without the abort", MP,
     "    modify_reg(REG_CANCTRL, CANCTRL_ABAT, CANCTRL_ABAT);\n", ""),
    ("teardown's abort after the mode request", MP,
     "    modify_reg(REG_CANCTRL, CANCTRL_ABAT, CANCTRL_ABAT);\n"
     "    const bool config = chip_mode(MODE_CONFIG);",
     "    const bool config = chip_mode(MODE_CONFIG);\n"
     "    modify_reg(REG_CANCTRL, CANCTRL_ABAT, CANCTRL_ABAT);"),
    ("teardown's abort writes the mode bits too", MP,
     "    modify_reg(REG_CANCTRL, CANCTRL_ABAT, CANCTRL_ABAT);",
     "    modify_reg(REG_CANCTRL, CANCTRL_ABAT | MODE_MASK, CANCTRL_ABAT | MODE_CONFIG);"),
    ("teardown's buffers not counted", MP,
     "ring_clear(&s_tx) + buffers_discarded();", "ring_clear(&s_tx) + 0 * buffers_discarded();"),
    ("teardown counts completed buffers too", MP,
     "        if (!(st & txif[n]))\n        {\n            discarded++;",
     "        if (!(st & txif[n]) || 1)\n        {\n            discarded++;"),
    ("teardown counts idle buffers", MP,
     "        if (!b->busy)\n        {\n            continue;\n        }\n        if (!(st & txif[n]))",
     "        if (!(st & txif[n]))"),
    ("teardown's completed abandoned frame not counted late", MP,
     "        else if (b->aborting)\n        {\n            s_cnt.tx_late++;",
     "        else if (b->aborting)\n        {\n            (void)0;"),
    ("teardown reads the buffers with none loaded", MP,
     "    if (!s_buf[0].busy && !s_buf[1].busy && !s_buf[2].busy)\n    {\n        return 0;\n    }\n",
     ""),
    ("teardown keeps the buffers", MP,
     "    buffers_forget();\n    s_bus_off = false;\n    s_up = false;",
     "    s_bus_off = false;\n    s_up = false;"),
    ("the same mode brought up again", MP,
     "    if (mode == s_mode)\n    {\n        return ESP_OK;\n    }\n    if (!s_up)",
     "    if (!s_up)"),
    ("mode change without its teardown", MP,
     "    (void)mcp2515_port_down();\n    s_mode = mode;", "    s_mode = mode;"),
    # M5: send.
    ("send queued while down", MP,
     "    if (!s_up)\n    {\n        s_cnt.tx_refused++;\n        return ESP_ERR_INVALID_STATE;",
     "    if (0)\n    {\n        s_cnt.tx_refused++;\n        return ESP_ERR_INVALID_STATE;"),
    ("ring full counted as refused", MP,
     "        s_cnt.tx_dropped++;\n        return ESP_ERR_TIMEOUT;",
     "        s_cnt.tx_refused++;\n        return ESP_ERR_TIMEOUT;"),
    ("send stamped 0", MP, "ring_push(&s_tx, m, s_now_ms)", "ring_push(&s_tx, m, 0)"),
    ("standard identifier up to 29 bits", MP,
     "m->identifier > (m->extd ? 0x1FFFFFFFu : 0x7FFu)", "m->identifier > 0x1FFFFFFFu"),
    ("length above 8 taken", MP, "m->data_length_code > 8", "m->data_length_code > 15"),
    ("send's queued not counted", MP, "    s_cnt.tx_queued++;\n", ""),
    # M6, M11: receive.
    ("standard remote not seen", MP, "        rtr = (h[1] & 0x10) != 0;", "        rtr = false;"),
    ("extended remote not seen", MP,
     "        rtr = (h[4] & 0x40) != 0;           /* DLC.RTR */", "        rtr = false;"),
    ("remote frames never dropped", MP, "    if (rtr && s_cfg.drop_rtr)", "    if (0)"),
    ("extended identifier's top bits lost", MP, "((uint32_t)(h[1] & 0x03) << 16)", "0"),
    ("receive ring full not counted", MP, "        s_cnt.rx_ring_full++;\n", ""),
    ("no status read after buffer 0", MP,
     "            read_rx(0);\n            st = read_status();", "            read_rx(0);"),
    ("nine receive rounds", MP, "round < RX_ROUNDS_MAX && ", "round < RX_ROUNDS_MAX + 1 && "),
    ("INT not read", MP, " && gpio_get_level(s_irq) == 0", ""),
    ("no receive flag does not end the loop", MP,
     "        if (!(st & (ST_RX0IF | ST_RX1IF)))\n        {\n            break;",
     "        if (0)\n        {\n            break;"),
    ("frames taken not counted", MP, "    s_cnt.rx_taken++;\n", ""),
    ("receive high water not kept", MP, "        high_water(&s_rx, &s_cnt.rx_high_water);\n", ""),
    ("flush not counted", MP, "    s_cnt.rx_flushed += ring_clear(&s_rx);", "    (void)ring_clear(&s_rx);"),
    # M6, M7: load.
    ("TXnIF not cleared before a load", MP,
     "    modify_reg(REG_CANINTF, (uint8_t)(INTF_TX0IF << n), 0x00);\n\n    uint8_t tx[14];",
     "    uint8_t tx[14];"),
    ("no request to send", MP, "    (void)xfer(&rts, NULL, 1);\n", "    (void)rts;\n"),
    ("remote not loaded as remote", MP, "(m->rtr ? 0x40 : 0x00)", "0x00"),
    ("extended loaded as standard", MP, " | 0x08 | ((id >> 16) & 0x03)", " | ((id >> 16) & 0x03)"),
    ("loads not counted", MP, "    s_cnt.tx_loaded++;\n", ""),
    # The replacements keep every variable and function in use: -Werror
    # would refuse an unused one, and a mutant that does not build counts
    # for nothing.
    # M7, the load rule (errata DS80000179H item 1).
    ("loads from buffer 0 up", MP,
     "    for (int n = low - 1; n >= 0; n--)", "    for (int n = 0; n < low; n++)"),
    ("requests a buffer above a waiting one", MP,
     "    while (low < 3 && !s_buf[low].busy)\n    {\n        low++;\n    }\n"
     "    for (int n = low - 1; n >= 0; n--)\n    {\n",
     "    low = 3;\n"
     "    for (int n = low - 1; n >= 0; n--)\n    {\n"
     "        if (s_buf[n].busy)\n        {\n            continue;\n        }\n"),
    ("abandoned buffer free before its outcome", MP,
     "    while (low < 3 && !s_buf[low].busy)",
     "    while (low < 3 && (!s_buf[low].busy || s_buf[low].aborting))"),
    ("one load per pass", MP,
     "    for (int n = low - 1; n >= 0; n--)", "    for (int n = low - 1; n >= 0 && n == low - 1; n--)"),
    # M8: the age bound.
    ("bound from the load", MP, "        b->queued_at = f.t_ms;", "        b->queued_at = s_now_ms;"),
    ("head aged at the bound", MP,
     "(uint32_t)(s_now_ms - head->t_ms) <= s_cfg.tx_max_age_ms)",
     "(uint32_t)(s_now_ms - head->t_ms) < s_cfg.tx_max_age_ms)"),
    ("buffer abandoned at the bound", MP,
     "(uint32_t)(s_now_ms - b->queued_at) > s_cfg.tx_max_age_ms)",
     "(uint32_t)(s_now_ms - b->queued_at) >= s_cfg.tx_max_age_ms)"),
    ("aged not counted", MP, "        s_cnt.tx_aged++;\n", ""),
    ("head aged only with a buffer free", MP,
     "        const uint16_t aged = age_head();",
     "        const uint16_t aged = ((s_buf[0].busy || s_buf[0].aborting)\n"
     "                               && (s_buf[1].busy || s_buf[1].aborting)\n"
     "                               && (s_buf[2].busy || s_buf[2].aborting)) ? 0 : age_head();"),
    ("aged frames not traced", MP, "        pass.aged = aged;", "        pass.aged = (uint16_t)(aged && 0);"),
    ("abandoned without clearing TXREQ", MP,
     "                modify_reg((uint8_t)(REG_TXB0CTRL + n * 0x10), TXB_TXREQ, 0x00);\n", ""),
    ("outcome decided at once", MP,
     "            if ((uint32_t)(now_us() - b->abort_us) < s_resolve_us)", "            if (0)"),
    ("outcome from the pass's first status", MP,
     "            if (read_status() & txif[n])", "            if (st & txif[n])"),
    ("late counted as failed", MP, "                s_cnt.tx_late++;", "                s_cnt.tx_failed++;"),
    ("TXnIF left after the outcome", MP,
     "            modify_reg(REG_CANINTF, (uint8_t)(INTF_TX0IF << n), 0x00);\n            b->aborting = false;",
     "            b->aborting = false;"),
    ("unexplained not failed", MP,
     "                s_cnt.tx_unexplained++;\n                s_cnt.tx_failed++;",
     "                s_cnt.tx_unexplained++;"),
    ("unexplained not counted", MP,
     "                s_cnt.tx_unexplained++;\n                s_cnt.tx_failed++;",
     "                s_cnt.tx_failed++;"),
    # M9, M10: the error flags.
    ("one overrun per pass", MP,
     "        if (eflg & EFLG_RX1OVR)\n        {\n            s_cnt.rx_overruns++;\n        }\n", ""),
    ("overrun flags left set", MP,
     "        modify_reg(REG_EFLG, EFLG_RX0OVR | EFLG_RX1OVR, 0x00);\n", ""),
    ("overruns as bus errors", MP,
     "    const uint8_t stable = (uint8_t)(eflg & ~(EFLG_RX0OVR | EFLG_RX1OVR));",
     "    const uint8_t stable = eflg;"),
    ("bus errors at every pass with a flag", MP, "    if (stable != s_last_eflg)", "    if (stable)"),
    ("bus-off counted every pass", MP, "    if (off && !s_bus_off)", "    if (off)"),
    ("bus-off kept after recovery", MP, "    s_bus_off = off;", "    s_bus_off = s_bus_off || off;"),
    ("TEC and REC not read", MP, "        read_regs(REG_TEC, c, 2);", "        c[0] = c[1] = 0;"),
    ("status reads the chip while down", MP,
     "    if (s_up)\n    {\n        uint8_t c[2];", "    {\n        uint8_t c[2];"),
    # The can_port backend.
    ("service through can_port without its clock", MP,
     "    mcp2515_port_service(s_clock_ms);", "    mcp2515_port_service(0);"),
    ("no-ACK self-test taken as loopback", MP,
     "    return ESP_ERR_NOT_SUPPORTED;\n}\n\nstatic esp_err_t op_configure",
     "    return mcp2515_port_set_mode(MCP2515_PORT_MODE_LOOPBACK);\n}\n\nstatic esp_err_t op_configure"),
    ("receive loss not a bound", MP, "    out->rx_lost_is_bound = true;\n", ""),
    ("pending without the buffers", MP,
     "s->tx_ring_used + s->tx_buffers_busy", "s->tx_ring_used"),
    ("overruns outside the receive loss", MP,
     "    out->rx_lost = s->rx_ring_full + s->rx_overruns;", "    out->rx_lost = s->rx_ring_full;"),
    ("can_port view reads the chip", MP,
     "    out->tec = s->tec;\n",
     "    uint8_t c_[2];\n    read_regs(REG_TEC, c_, 2);\n    out->tec = s->tec;\n"),
    ("can_port view's TEC from the chip", MP,
     "    out->tec = s->tec;\n",
     "    uint8_t c_[2];\n    read_regs(REG_TEC, c_, 2);\n    out->tec = c_[0];\n"),
    ("can_port view fields not cleared", MP,
     "        return ESP_ERR_INVALID_ARG;\n    }\n    memset(out, 0, sizeof *out);\n    out->state",
     "        return ESP_ERR_INVALID_ARG;\n    }\n    out->state"),
    # The witness's cross-pass figures (bench diagnostic, M14).
    ("cross-pass against the pass's own completions", MP,
     "    if (seq + 1u > *pass_hi)\n    {\n        *pass_hi = seq + 1u;\n    }\n",
     "    if (seq + 1u > *pass_hi)\n    {\n        *pass_hi = seq + 1u;\n    }\n"
     "    if (*pass_hi > *hi)\n    {\n        *hi = *pass_hi;\n    }\n"),
    ("cross-pass never folds a pass", MP,
     "        if (*pass_hi > *hi)\n        {\n            *hi = *pass_hi;\n        }\n", ""),
    ("cross-pass displacement off by one", MP,
     "*hi - 1u - seq : 0;", "*hi - seq : 0;"),
    ("cross-pass per identifier not counted", MP, "                s_wit_id_xp_inv++;\n", ""),
    ("cross-pass per identifier from the whole-run high", MP,
     "            if (witness_cross(seq, &s_wit_id_xp_hi[i], &s_wit_id_xp_pass_hi[i],\n"
     "                              &s_wit_id_xp_pass[i]) > 0)",
     "            if (xd > 0)"),
    ("cross-pass figures not reset", MP, "    s_wit_xp_inv = 0;\n", ""),
    # M12: the restart stop.
    ("no stall", MR, "            esp_cpu_stall(other);\n", ""),
    ("stalls a stalled core", MR,
     "        if (!core_stalled(other))", "        if (!core_stalled(other) || 1)"),
    ("stall code C0 only", MR,
     "\n           && ((REG_READ(RTC_CNTL_SW_CPU_STALL_REG) >> c1_s) & 0x3Fu) == 0x21u;",
     "\n           && (((REG_READ(RTC_CNTL_SW_CPU_STALL_REG) >> c1_s) & 0x3Fu) == 0x21u || 1);"),
    ("stalls its own core", MR,
     "        const int other = (core == 0) ? 1 : 0;", "        const int other = core;"),
    ("acts when not set up", MR,
     "    if (!s_pins.armed || s_pins.board_port != board_port)",
     "    if (s_pins.board_port != board_port)"),
    ("acts for any port", MR, " || s_pins.board_port != board_port",
     " || (s_pins.board_port != board_port && 0)"),
    ("CS taken low", MR, "    pin_take(s_pins.cs, true);", "    pin_take(s_pins.cs, false);"),
    ("CS taken last", MR,
     "    pin_take(s_pins.cs, true);\n    esp_rom_delay_us(HALF_BIT_US);\n"
     "    pin_take(s_pins.sck, false);\n    pin_take(s_pins.mosi, false);\n",
     "    pin_take(s_pins.sck, false);\n    pin_take(s_pins.mosi, false);\n"
     "    pin_take(s_pins.cs, true);\n    esp_rom_delay_us(HALF_BIT_US);\n"),
    ("level set after the pad", MR,
     "    pin_level(pin, high);\n#if SOC_GPIO_PIN_COUNT > 32\n    if (pin >= 32)\n    {\n        REG_WRITE(GPIO_ENABLE1_W1TS_REG",
     "    pin_level(pin, !high);\n#if SOC_GPIO_PIN_COUNT > 32\n    if (pin >= 32)\n    {\n        REG_WRITE(GPIO_ENABLE1_W1TS_REG"),
    ("output not enabled", MR, "        REG_WRITE(GPIO_ENABLE_W1TS_REG, 1u << pin);", "        (void)0;"),
    ("not through the GPIO matrix", MR,
     "    esp_rom_gpio_connect_out_signal(pin, SIG_GPIO_OUT_IDX, false, false);\n", ""),
    ("pad not switched", MR, "    esp_rom_gpio_pad_select_gpio(pin);\n}", "}"),
    ("MISO input not enabled", MR, " | FUN_IE);", ");"),
    ("second bank for low pins", MR,
     "    if (pin >= 32)\n    {\n        REG_WRITE(high ? GPIO_OUT1_W1TS_REG",
     "    if (pin >= 3)\n    {\n        REG_WRITE(high ? GPIO_OUT1_W1TS_REG"),
    ("high pins read from the first bank", MR,
     "        return ((REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1u) != 0;",
     "        return ((REG_READ(GPIO_IN_REG) >> (pin - 32)) & 1u) != 0;"),
    ("MISO sampled after the edge", MR,
     "        in = (uint8_t)((in << 1) | (pin_read(s_pins.miso) ? 1u : 0u));\n        pin_level(s_pins.sck, true);",
     "        pin_level(s_pins.sck, true);\n        in = (uint8_t)((in << 1) | (pin_read(s_pins.miso) ? 1u : 0u));"),
    ("least significant bit first", MR,
     "    for (int bit = 7; bit >= 0; bit--)", "    for (int bit = 0; bit <= 7; bit++)"),
    ("WRITE instead of BIT MODIFY", MR,
     "    (void)bb_byte(INS_BIT_MODIFY);", "    (void)bb_byte(0x02);"),
    ("mode bits in the mask", MR,
     "    (void)bb_byte(CANCTRL_ABAT);\n    (void)bb_byte(CANCTRL_ABAT);",
     "    (void)bb_byte(0xF0);\n    (void)bb_byte(CANCTRL_ABAT);"),
    ("abort not read back", MR,
     "    out->abort_set = (canctrl & CANCTRL_ABAT) != 0;",
     "    out->abort_set = (canctrl & CANCTRL_ABAT) != 0 || 1;"),
    ("TXREQ of buffer 1 from TX1IF", MR, "(((st >> 4) & 1u) << 1)", "(((st >> 5) & 1u) << 1)"),
    ("time not measured", MR,
     "    out->elapsed_us = per_us ? ((uint32_t)esp_cpu_get_cycle_count() - t0) / per_us : 0;",
     "    out->elapsed_us = per_us ? 0 * (((uint32_t)esp_cpu_get_cycle_count() - t0) / per_us) : 0;"),
    ("set up not reported", MR, "    out->set_up = true;\n", ""),
    ("report not cleared", MR, "    out->aborts          = 0;\n", ""),
    ("CS never raised", MR, "    pin_level(s_pins.cs, !on);", "    pin_level(s_pins.cs, !on && 0);"),
    ("acts on an unknown two-core chip", MR,
     "#define STOP_SUPPORTED 0    /* two cores", "#define STOP_SUPPORTED 1    /* two cores"),
]


def long_path(p):
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        return "\\\\?\\" + p
    return p


def remove_tree(p):
    """Remove `p`, clearing read-only flags and retrying, and say so when it
    can't (AGENTS.md "Removing scratch": never ignore_errors=True)."""
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        if sys.version_info >= (3, 12):
            shutil.rmtree(long_path(p), onexc=retry)
        else:
            shutil.rmtree(long_path(p), onerror=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)
        return False
    return True


def run(cmd, cwd, timeout=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return p.returncode, p.stdout


def score(cc, copy, out):
    """'pass', 'fail' or 'did not build', for the copy at `copy`. A binary
    that runs past 60 s counts as failing."""
    rc, _ = run(["make", "-s", "-C", UNIT, "CC=" + cc, "OUT=" + out, "all"], copy)
    if rc != 0:
        return "did not build"
    for b in BINS:
        rc, _ = run([os.path.join(out, b)], copy, timeout=60)
        if rc != 0:
            return "fail"
    return "pass"


def fresh_copy(run_dir):
    copy = os.path.join(run_dir, "copy")
    if not remove_tree(copy):
        sys.exit("the last mutant's copy is still there (above)")
    for d in COMPONENTS:
        shutil.copytree(os.path.join(ROOT, d), os.path.join(copy, d))
    return copy


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated mutant numbers")
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    a = ap.parse_args()
    only = None if not a.only else {int(n) for n in a.only.split(",")}

    run_dir = os.path.join(ROOT, "scratch", "mcp2515_port-unit-mutants",
                           "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(run_dir)
    try:
        copy = fresh_copy(run_dir)
        clean = score(a.cc, copy, os.path.join(run_dir, "bin"))
        print("unmutated: %s" % clean)
        if clean != "pass":
            print("the unmutated build must pass before any mutant means anything")
            return 2
        ok = True
        for i, (name, f, old, new) in enumerate(MUTANTS):
            if only is not None and i not in only:
                continue
            copy = fresh_copy(run_dir)
            p = os.path.join(copy, f)
            with open(p, encoding="utf-8", newline="") as fh:
                s = fh.read()
            n = s.count(old)
            if n != 1:
                print("M%02d %-44s BAD MUTANT: its text occurs %d times" % (i, name, n))
                ok = False
                continue
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(s.replace(old, new))
            verdict = score(a.cc, copy, os.path.join(run_dir, "bin"))
            killed = verdict == "fail"
            print("M%02d %-44s %s" % (i, name, "killed" if killed
                                      else "SURVIVED (" + verdict + ")"), flush=True)
            ok = ok and killed
        print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
        return 0 if ok else 1
    finally:
        remove_tree(run_dir)


if __name__ == "__main__":
    sys.exit(main())
