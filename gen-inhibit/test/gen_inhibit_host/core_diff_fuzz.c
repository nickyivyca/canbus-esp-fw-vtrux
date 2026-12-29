/*
 * core_diff_fuzz.c -- random calls, in random order and at random times, for the
 * old-against-new differential (core_diff_twin.c compares after each call).
 *
 *     core_diff_fuzz <seed> <sequences> <steps>
 *
 * host_runner calls the core in the worker's order only. This program does not: any
 * function of the public header can follow any other. Nothing here says what is right;
 * the old core is the reference.
 *
 * A sequence has one of three characters, by its number:
 *   calm    a truck that mostly lets the device go live: each id at its own rate, key
 *           cycles, engine starts, faults, a lost id, error bursts, each now and then;
 *   busy    the same truck with those much more often;
 *   chaos   random ids, lengths, bytes, times and arguments.
 * The same seed gives the same calls. Gen-inhibit tester, 2026-12-28.
 */
#include "core_diff_twin.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint64_t g_rng;

static uint32_t rnd(void)               /* xorshift64* */
{
    g_rng ^= g_rng >> 12;
    g_rng ^= g_rng << 25;
    g_rng ^= g_rng >> 27;
    return (uint32_t)((g_rng * 2685821657736338717ULL) >> 32);
}
static uint32_t below(uint32_t n) { return rnd() % n; }
static int one_in(uint32_t n) { return below(n) == 0; }
static int64_t rnd64(void) { return (int64_t)(((uint64_t)rnd() << 32) | rnd()); }

/* The ids the core reads, with their periods on the truck in us. */
enum { T_CMD, T_KEY, T_CONT, T_SOC, T_FAULT, T_SHIFT, T_RPM, T_FB, T_COUNT, T_OTHER, T_N };
static const uint32_t ID[T_N] = { 0x051, 0x592, 0x440, 0x411, 0x617, 0x639, 0x054, 0x471, 0x5A0, 0x123 };
static const int64_t PERIOD[T_N] = { 20000, 100000, 50000, 100000, 250000, 50000, 10000, 10000, 100000, 7000 };

typedef struct
{
    int64_t next[T_N];
    int     on[T_N];
    int     key, cont, shift, fault, b0, count, rpm, torque, rpm_ref, ctr;
    uint32_t soc;
    int     phase;
    int64_t until;
    int     switches;       /* bit 0 the hold, bit 1 force-inhibit: on, once healthy again */
    int64_t switch_at;
    int     storm;          /* an error storm: so many rises to come, the next at storm_at */
    int64_t storm_at;
} truck_t;

static void bytes(truck_t *k, int which, uint8_t *d)
{
    memset(d, 0, 8);
    switch (which)
    {
    case T_CMD:
    {
        const int tq = k->torque + 32768;
        d[0] = (uint8_t)k->b0;
        d[1] = (uint8_t)(tq & 0xFF);
        d[2] = (uint8_t)((tq >> 8) & 0xFF);
        d[3] = (uint8_t)(k->rpm_ref & 0xFF);
        d[4] = (uint8_t)((k->rpm_ref >> 8) & 0xFF);
        d[5] = (uint8_t)(k->ctr & 0x0F);
        k->ctr = one_in(400) ? (int)below(16) : (k->ctr + 1) & 0x0F;
        break;
    }
    case T_KEY:   d[0] = k->key ? 0x10 : 0; break;
    case T_CONT:  d[0] = (uint8_t)((k->cont & 0x0F) << 2); break;
    case T_SOC:   d[0] = (uint8_t)(k->soc >> 6); d[1] = (uint8_t)((k->soc & 0x3F) << 2); break;
    case T_FAULT: d[7] = (uint8_t)k->fault; break;
    case T_SHIFT: d[6] = (uint8_t)((k->shift & 7) << 4); break;
    case T_RPM:
    {
        const int v = k->rpm + 32767;
        d[0] = (uint8_t)(v & 0xFF);
        d[1] = (uint8_t)((v >> 8) & 0xFF);
        break;
    }
    case T_COUNT: d[3] = 3; d[5] = (uint8_t)k->count; break;
    default: for (int i = 0; i < 8; i++) d[i] = (uint8_t)rnd(); break;
    }
}

static void truck_init(truck_t *k)
{
    memset(k, 0, sizeof *k);
    for (int i = 0; i < T_N; i++)
    {
        k->on[i] = 1;
        k->next[i] = below((uint32_t)PERIOD[i]);
    }
    k->key = 1;
    k->cont = 11;
    k->fault = 0xC8;
    k->b0 = 0x08;
    k->rpm_ref = 0x7FFF;
    k->soc = 5000;
    k->shift = 2;
}

/* Everything as the gate wants it, but for the key. */
static void truck_heal(truck_t *k)
{
    for (int i = 0; i < T_N; i++) k->on[i] = 1;
    k->cont = one_in(4) ? 12 : 11;
    k->soc = one_in(4) ? 2100 : 2100 + below(7000);
    k->shift = (int)below(4);
    k->fault = 0xC8;
    k->b0 = 0x08;
    k->torque = 0;
    k->rpm_ref = 0x7FFF;
    k->rpm = one_in(3) ? (int)below(40) : 0;
    k->count = one_in(3) ? (int)below(89) : 0;
}

/* One trouble. */
static void truck_trouble(truck_t *k)
{
    switch (below(20))              /* half of them a lost id: a trip for each, by its age */
    {
    case 0:  k->key = 0; break;
    case 1:  k->cont = one_in(2) ? 0 : (int)below(16); break;
    case 2:  k->soc = one_in(2) ? 2099 : below(2100); break;
    case 3:  k->shift = one_in(2) ? 4 : (int)below(8); break;
    case 4:  k->fault = one_in(2) ? 0xCA : (int)below(256); break;
    case 5:  k->b0 = one_in(2) ? 0x10 : (int)below(256); break;
    case 6:  k->torque = one_in(2) ? -(int)below(3000) : (int)below(300); break;
    case 7:  k->rpm_ref = one_in(2) ? 0x8000 : 0x7FFF + (int)below(3000); break;
    case 8:  k->rpm = one_in(2) ? (int)below(3000) : (int)below(200); break;
    case 9:  k->count = one_in(3) ? (int)below(256) : 89 + (int)below(3); break;
    default: k->on[below(T_N)] = 0; break;
    }
}

/*
 * Healthy for a while, one trouble or two, healthy again, and mostly a key-off and a
 * key-on after it, so that what latched is cleared and the next trouble finds the device
 * live. k->phase: 0 healthy, 1 in trouble, 2 the key off.
 */
static void truck_step(truck_t *k, int64_t now, int busy)
{
    if (now < k->until) return;
    switch (k->phase)
    {
    case 0:
        truck_trouble(k);
        if (one_in(4)) truck_trouble(k);
        k->until = now + (one_in(4) ? below(100000) : below(3000000));
        k->phase = 1;
        break;
    case 1:
        truck_heal(k);
        k->key = one_in(5);
        k->until = now + 50000 + below(900000);
        k->phase = 2;
        break;
    default:
        k->key = 1;
        k->switches = one_in(2) ? 1 + (int)below(3) : 0;    /* a key-on turned them off (spec 6.5, 6.7) */
        k->switch_at = now + 300000 + below(700000);
        if (one_in(8)) k->storm = 10 + (int)below(60);
        k->until = now + (busy ? 1000000 + below(2000000) : 1800000 + below(6000000));
        k->phase = 0;
        break;
    }
}

static gi_state_t g_st;
static gi_bus_t   g_bus;

/* A transmit whose completion comes later. */
static struct { int on; int64_t at; } g_tx;

/* An answer not yet given to the driver. If a trip latches first, the driver refuses it, so
 * a failed transmit is reported after another trip (spec 7, "the first trip's reason"). */
static struct { int on; int64_t until; gi_frame_t f; } g_wait;

static int latched(void) { return INH(&g_st).abort_latched; }

static void outcome(const gi_emit_t *em, int64_t now, uint32_t odds)
{
    for (int i = 0; i < em->n; i++)
    {
        const gi_frame_t *f = &em->f[i];
        gi_events_t ev = { 0 };
        const int queued = !one_in(odds * 40);
        if (f->kind == GI_TX_DIAG && !one_in(20)) continue;
        if (f->kind == GI_TX_INHIBIT && !g_wait.on && one_in(10))
        {
            g_wait.on = 1;
            g_wait.until = now + 1000 + below(4000);
            g_wait.f = *f;
            continue;
        }
        gi_on_tx_result(&g_st, f, queued, one_in(odds * 10), now + below(300), &ev);
        if (f->kind == GI_TX_INHIBIT && queued)
        {
            g_tx.on = !one_in(odds * 40);           /* else it never answers: trip 7 */
            g_tx.at = now + 200 + below(1500);
        }
    }
}

static void complete(int64_t now, uint32_t odds)
{
    if (g_wait.on && (latched() || g_wait.until <= now))
    {
        gi_events_t wev = { 0 };
        const int queued = !latched();
        g_wait.on = 0;
        gi_on_tx_result(&g_st, &g_wait.f, queued, false, now, &wev);
        if (queued) { g_tx.on = 1; g_tx.at = now + 200 + below(1500); }
    }
    if (!g_tx.on || g_tx.at > now) return;
    gi_events_t ev = { 0 };
    g_tx.on = 0;
    /* after a trip the answer still waited for fails every other time */
    gi_on_tx_done(&g_st, !one_in(latched() ? 2 : odds * 40), g_tx.at, &ev);
}

static void tick(int64_t now, uint32_t odds)
{
    gi_emit_t em = { 0 };
    gi_events_t ev = { 0 };
    gi_tick(&g_st, now, &g_bus, &em, &ev);
    outcome(&em, now, odds);
}

/* A call the worker, a page or a button makes now and then. */
static void side_call(int64_t now, int wild)
{
    gi_events_t ev = { 0 };
    gi_err_view_t view;
    if (one_in(12))
    {
        /* what gen_inhibit.c writes itself: often the boot's writes, seldom an off */
        const int which = one_in(20) ? CD_MODE_OFF : one_in(3) ? CD_SELF_OFF : CD_BOOT_WRITES;
        cd_shim_write(&g_st, which, (int)below(which == CD_SELF_OFF ? 3 : 2));
        return;
    }
    switch (below(wild ? 15 : 13))
    {
    case 0:  gi_set_hold(&g_st, one_in(2)); break;
#if GI_FORCE_INHIBIT
    case 1:  gi_set_force_inhibit(&g_st, one_in(2)); break;
#endif
    case 2:  gi_on_inhibit_skip(&g_st, (gi_skip_kind_t)below(3), one_in(8), now, &ev); break;
    case 3:  gi_on_inhibit_standdown(&g_st); break;
    case 4:  gi_err_view(&g_st, now, &view); break;
    case 5:  gi_key_on(&g_st, now); break;
    case 6:  gi_fresh(&g_st, one_in(2), now - below(1000000), now); break;
    case 7:  gi_fresh_w(&g_st, !one_in(4), now - below(2000000), now, below(2000000)); break;
    case 8:  if (one_in(4)) gi_reset_stats(&g_st); break;
    case 9:  gi_on_decided(&g_st, ID[below(3)], (gi_mode_t)below(5), now, now + below(100000)); break;
    case 10: if (one_in(3)) for (uint32_t i = below(14); i > 0; i--) gi_on_rx_error(&g_st, now, &ev); break;
    case 11: gi_set_mode(&g_st, one_in(4) ? (gi_mode_t)below(5) : one_in(3) ? GI_PASSIVE : GI_INHIBIT,
                         below(3000), now, &ev); break;
    case 12: if (g_st.mode == GI_OFF) gi_notify_off(&g_st); break;
    case 13: gi_on_tx_done(&g_st, one_in(2), now - below(5000), &ev); break;
    default: gi_notify_off(&g_st); break;
    }
}

/* The switches somebody turns on for the next stretch, and an error storm: rises of up to 40
 * errors, 50 ms to 1 s apart, so that 200 within 10 s come and go while more follow. */
static void truck_extras(truck_t *k, int64_t now)
{
    if (k->switches && now >= k->switch_at)
    {
        if (k->switches & 1) gi_set_hold(&g_st, true);
#if GI_FORCE_INHIBIT
        if (k->switches & 2) gi_set_force_inhibit(&g_st, true);
#endif
        k->switches = 0;
    }
    if (k->storm && now >= k->storm_at)
    {
        gi_err_view_t view;
        k->storm--;
        k->storm_at = now + 50000 + below(950000);
        g_bus.bus_error_count += 1 + below(40);
        gi_err_view(&g_st, now, &view);
    }
}

static void bus_errors(uint32_t odds)
{
    if (one_in(odds * 60)) g_bus.bus_error_count += one_in(3) ? 1 + below(260) : 1 + below(12);
    if (one_in(odds * 900)) g_bus.bus_error_count = below(5);        /* a reinstalled driver */
    g_bus.err_valid = !one_in(50);
    g_bus.rx_waiting = one_in(20) ? 1 + below(5) : 0;
    if (one_in(odds * 400)) g_bus.can_enabled = false; else if (one_in(30)) g_bus.can_enabled = true;
    if (one_in(odds * 400)) g_bus.bus_ours = false; else if (one_in(30)) g_bus.bus_ours = true;
}

static void config(gi_config_t *c)
{
    gi_config_defaults(c);
    c->build_id = rnd();
    c->autoarm_configured = one_in(2);
    if (!one_in(4)) return;
    if (one_in(3)) c->soc_min_raw = below(6000);
    if (one_in(3)) c->soc_debounce = below(9);
    if (one_in(3)) c->fail_count_release = below(256);
    if (one_in(3)) c->start_abort_rpm = (int32_t)below(500);
    if (one_in(3)) c->rpm_debounce_us = below(600000);
    if (one_in(3)) c->fresh_us = 20000 + below(900000);
    if (one_in(3)) c->err_window_us = 1000 + below(12000000);
    if (one_in(3)) c->err_min_trip = below(260);
    if (one_in(3)) c->diag_period_ms = 1 + below(400);
    if (one_in(3)) c->max_rx_errors = below(20);
}

static void sequence(int kind, long steps)
{
    gi_config_t cfg;
    truck_t k;
    const uint32_t odds = kind == 0 ? 30 : 4;          /* one trouble in so many */
    int64_t now = one_in(2) ? 0 : (int64_t)below(2000000000);
    gi_events_t ev = { 0 };

    config(&cfg);
    gi_init(&g_st, &cfg);
    memset(&g_bus, 0, sizeof g_bus);
    memset(&g_tx, 0, sizeof g_tx);
    memset(&g_wait, 0, sizeof g_wait);
    g_bus.can_enabled = g_bus.bus_ours = g_bus.err_valid = true;
    truck_init(&k);
    for (int i = 0; i < T_N; i++) k.next[i] += now;
    k.until = now + 2000000 + below(4000000);
    gi_set_mode(&g_st, one_in(4) ? (gi_mode_t)below(5) : GI_INHIBIT, below(3000), now, &ev);

    for (long n = 0; n < steps; n++)
    {
        uint8_t d[8];
        uint32_t id;
        uint8_t dlc = 8;
        if (kind == 2)
        {
            now += one_in(3) ? 0 : one_in(40) ? below(3000000) : below(30000);
            id = one_in(4) ? below(0x800) : ID[below(T_N)];
            dlc = one_in(3) ? (uint8_t)below(9) : 8;
            for (int i = 0; i < 8; i++) d[i] = (uint8_t)rnd();
            if (one_in(2)) bytes(&k, (int)below(T_N), d);
            truck_step(&k, now, 1);
        }
        else
        {
            int w = 0;
            for (int i = 1; i < T_N; i++) if (k.next[i] < k.next[w]) w = i;
            const int64_t at = k.next[w];
            k.next[w] += PERIOD[w] - PERIOD[w] / 16 + (int64_t)below((uint32_t)(PERIOD[w] / 8));
            truck_step(&k, now, kind);
            if (one_in(odds * 600))                    /* a silent bus */
            {
                const int64_t gap = below(1500000);
                for (int i = 0; i < T_N; i++) k.next[i] += gap;
            }
            if (at > now) now = at;
            if (!k.on[w]) { complete(now, odds); tick(now, odds); continue; }
            id = ID[w];
            bytes(&k, w, d);
            if (w == T_CMD) dlc = one_in(odds * 300) ? (uint8_t)below(9) : 6;
            else if (one_in(odds * 100)) dlc = (uint8_t)below(9);
        }
        complete(now, odds);
        truck_extras(&k, now);
        bus_errors(odds);
        if (!one_in(10)) tick(now, odds);
        if (g_st.mode == GI_OFF && kind != 2)
        {
            gi_notify_off(&g_st);
            if (one_in(20)) gi_set_mode(&g_st, one_in(4) ? GI_PASSIVE : GI_INHIBIT, below(3000), now, &ev);
            continue;
        }
        gi_emit_t em = { 0 };
        gi_events_t fev = { 0 };
        if (!one_in(50)) gi_on_rx_ok(&g_st);
        const gi_mode_t mode = g_st.mode;
        gi_on_frame(&g_st, id, dlc, d, now, &em, &fev);
        gi_on_decided(&g_st, id, mode, now, now + below(400));
        outcome(&em, now, odds);
        if (one_in(kind == 0 ? 2000 : kind == 1 ? 200 : 4)) side_call(now, kind == 2);
    }
}

/* ---------------------------------------------- the functions with no state -- */

#define SAME(call, what, a, b) cd_same(call, 0, what, (int64_t)(a), (int64_t)(b))

static void same_text(const char *call, int i, const char *a, const char *b)
{
    if (strcmp(a, b)) printf("!! CORE DIFF TEXT %s(%d): new=\"%s\" old=\"%s\"\n", call, i, a, b);
    SAME(call, "text", 0, strcmp(a, b) != 0);
}

static void same_hist(const char *call, const gi_hist_t *a, const gi_hist_t *b)
{
    SAME(call, "count", a->count, b->count);
    SAME(call, "min_us", a->min_us, b->min_us);
    SAME(call, "max_us", a->max_us, b->max_us);
    SAME(call, "sum_us", a->sum_us, b->sum_us);
    for (int i = 0; i < GI_NBUCKETS; i++) SAME(call, "bucket", a->buckets[i], b->buckets[i]);
}

static void same_errev(const char *call, const gi_errev_t *a, const gi_errev_t *b)
{
    SAME(call, "gate_open", a->gate_open, b->gate_open);
    SAME(call, "in_event", a->in_event, b->in_event);
    SAME(call, "ev_start_us", a->ev_start_us, b->ev_start_us);
    SAME(call, "events", a->events, b->events);
    SAME(call, "dropped", a->dropped, b->dropped);
}

static void stateless(long rounds)
{
    const cd_api_t *old = cd_old();
    for (int i = -1; i < 40; i++)
    {
        same_text("gi_block_name", i, gi_block_name((gi_block_t)i), old->gi_block_name((gi_block_t)i));
        same_text("gi_abort_name", i, gi_abort_name((gi_abort_t)i), old->gi_abort_name((gi_abort_t)i));
        same_text("gi_disable_name", i, gi_disable_name((gi_disable_t)i), old->gi_disable_name((gi_disable_t)i));
        same_text("gi_event_name", i, gi_event_name((gi_event_kind_t)i), old->gi_event_name((gi_event_kind_t)i));
        same_text("gi_self_off_name", i, gi_self_off_name((gi_self_off_t)i),
                  old->gi_self_off_name((gi_self_off_t)i));
        same_text("gi_skip_name", i, gi_skip_name((gi_skip_kind_t)i), old->gi_skip_name((gi_skip_kind_t)i));
    }
    for (int i = 0; i < GI_NBUCKETS; i++) SAME("gi_bucket_us", "edge", gi_bucket_us[i], old->bucket_us[i]);

    gi_config_t c, o;
    memset(&c, 0xA5, sizeof c);
    memset(&o, 0xA5, sizeof o);
    gi_config_defaults(&c);
    old->gi_config_defaults(&o);
#define CFG(f)  SAME("gi_config_defaults", #f, c.f, o.f);
#define NO(f)
    CD_FIELDS(CFG, NO, NO, NO, NO, NO, NO)

    gi_hist_t h, oh;
    gi_errev_t e, oe;
    memset(&h, 0xA5, sizeof h);
    memset(&oh, 0x5A, sizeof oh);
    memset(&e, 0xA5, sizeof e);
    memset(&oe, 0x5A, sizeof oe);
    gi_hist_reset(&h);
    old->gi_hist_reset(&oh);
    gi_errev_init(&e);
    old->gi_errev_init(&oe);
    same_hist("gi_hist_reset", &h, &oh);
    same_errev("gi_errev_init", &e, &oe);
    cd_end();
    int64_t t = 0;
    for (long n = 0; n < rounds; n++)
    {
        uint8_t d[8];
        for (int i = 0; i < 8; i++) d[i] = (uint8_t)rnd();
        const int32_t zero = (int32_t)below(65536);
        SAME("gi_le16c", "value", gi_le16c(d, zero), old->gi_le16c(d, zero));
        SAME("gi_soc_raw", "value", gi_soc_raw(d), old->gi_soc_raw(d));
        SAME("gi_mainc_stat", "value", gi_mainc_stat(d), old->gi_mainc_stat(d));
        SAME("gi_shift_pos", "value", gi_shift_pos(d), old->gi_shift_pos(d));
        SAME("gi_ctr", "value", gi_ctr(d), old->gi_ctr(d));
        SAME("gi_key_bit", "value", gi_key_bit(d), old->gi_key_bit(d));

        const uint32_t us = one_in(2) ? gi_bucket_us[below(GI_NBUCKETS)] + below(3) - 1
                                      : one_in(20) ? (uint32_t)rnd64() : below(200000);
        gi_hist_add(&h, us);
        old->gi_hist_add(&oh, us);
        same_hist("gi_hist_add", &h, &oh);
        if (one_in(500)) { gi_hist_reset(&h); old->gi_hist_reset(&oh); same_hist("gi_hist_reset", &h, &oh); }

        t += one_in(3) ? 199 + below(3) : below(600);
        const bool rx = one_in(4), err = one_in(2);
        gi_errev_irq(&e, rx, err, t, GI_ERR_EVENT_W_US);
        old->gi_errev_irq(&oe, rx, err, t, GI_ERR_EVENT_W_US);
        same_errev("gi_errev_irq", &e, &oe);
        if (one_in(200)) { gi_errev_start(&e); old->gi_errev_start(&oe); same_errev("gi_errev_start", &e, &oe); }
        cd_end();
    }
}

int main(int argc, char **argv)
{
    if (argc != 4)
    {
        fprintf(stderr, "core_diff_fuzz <seed> <sequences> <steps>\n");
        return 2;
    }
    const uint64_t seed = strtoull(argv[1], NULL, 10);
    const long nseq = atol(argv[2]), steps = atol(argv[3]);
    g_rng = seed * 0x9E3779B97F4A7C15ULL + 1;
    stateless(20000);
    for (long i = 0; i < nseq; i++)
    {
        g_rng = (seed * 1000003ULL + (uint64_t)i) * 0x9E3779B97F4A7C15ULL + 1;
        printf("# sequence %ld (seed %llu)\n", i, (unsigned long long)seed);
        sequence((int)(i % 3), steps);
    }
    return 0;
}
