/*
 * core_diff_twin.c -- runs the old core beside the new one and compares after each call.
 *
 * The program under it (host_runner.c, or core_diff_fuzz.c) is linked with the new core
 * and with --wrap for each function that takes the state, so its calls arrive here. Each
 * call goes to the new core on the program's own state, and to the old core, loaded from
 * the shared object $CORE_DIFF_OLD, on a state of its own. Then these are compared:
 *
 *   - what the call gave: its return value, every emitted frame with all its fields,
 *     every event, the overflow counts;
 *   - the whole state, field by field (core_diff.h, CD_FIELDS): live, arm_block, the
 *     latches and their reasons, the counters and histograms, the freshness stamps.
 *
 * The first difference is printed as "!! CORE DIFF" lines on stdout and ends the program
 * with exit 4. At a normal end one "CORE DIFF SUMMARY" line on stderr says how many
 * calls were compared and which states the input reached; a run that reached nothing
 * proves nothing, and core_diff.py judges that. See core_diff.py.
 * Gen-inhibit tester, 2026-12-28.
 */
#include "core_diff.h"
#include "core_diff_twin.h"

#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define EXIT_DIFF   4
#define EXIT_SETUP  5

static const cd_api_t *g_old, *g_new;
static gi_state_t     *g_old_st;
static const gi_state_t *g_new_st;      /* the one state gi_init() was given */
static int             g_depth;         /* >0: inside the new core, which calls itself */

static unsigned long g_calls, g_live, g_frames, g_events, g_clears, g_inits;
static uint32_t g_modes, g_blocks, g_aborts, g_disables, g_kinds, g_ev_kinds, g_self_offs;
static int g_was_live, g_was_latched;

static const char *field_name(int idx)
{
    static char buf[64];
    int n = 0;
#define ONE(f)  if (idx == n++) return #f;
#define HIST(f) if (idx < n + 4 + GI_NBUCKETS) { snprintf(buf, sizeof buf, "%s[%d]", #f, idx - n); return buf; } \
                n += 4 + GI_NBUCKETS;
#define ARR(f)  if (idx < n + GI_ERR_RING) { snprintf(buf, sizeof buf, "%s[%d]", #f, idx - n); return buf; } \
                n += GI_ERR_RING;
    CD_FIELDS(ONE, ONE, ONE, ONE, ONE, HIST, ARR)
    return "?";
}

static void summary(void)
{
    fprintf(stderr, "CORE DIFF SUMMARY calls=%lu inits=%lu live=%lu clears=%lu frames=%lu events=%lu "
            "modes=%x blocks=%x aborts=%x disables=%x kinds=%x evkinds=%x selfoffs=%x\n",
            g_calls, g_inits, g_live, g_clears, g_frames, g_events, (unsigned)g_modes, (unsigned)g_blocks,
            (unsigned)g_aborts, (unsigned)g_disables, (unsigned)g_kinds, (unsigned)g_ev_kinds,
            (unsigned)g_self_offs);
}

const cd_api_t *cd_old(void)
{
    if (g_old) return g_old;
    const char *path = getenv("CORE_DIFF_OLD");
    void *h = path ? dlopen(path, RTLD_NOW | RTLD_LOCAL) : NULL;
    if (!h)
    {
        printf("!! CORE DIFF SETUP: CORE_DIFF_OLD: %s\n", path ? dlerror() : "not set");
        exit(EXIT_SETUP);
    }
    const cd_api_t *(*side)(void);
    *(void **)&side = dlsym(h, "cd_side");
    if (!side)
    {
        printf("!! CORE DIFF SETUP: no cd_side in %s\n", path);
        exit(EXIT_SETUP);
    }
    g_old = side();
    g_new = cd_side();
    /* gi_le16c: a function --wrap does not redirect, so this is each core's own */
    if (g_old == g_new || g_old->gi_le16c == g_new->gi_le16c)
    {
        printf("!! CORE DIFF SETUP: both sides are the same core in memory\n");
        exit(EXIT_SETUP);
    }
    int64_t a[256], b[256];
    const int na = g_new->layout(a), nb = g_old->layout(b);
    if (na != nb || memcmp(a, b, (size_t)na * sizeof a[0]))
    {
        printf("!! CORE DIFF SETUP: a constant of the header, or the layout of a type that crosses "
               "between the cores, is not the same\n");
        exit(EXIT_SETUP);
    }
    g_old_st = calloc(1, g_old->state_size);
    if (!g_old_st) exit(EXIT_SETUP);
    atexit(summary);
    return g_old;
}

static int g_ndiff;

void cd_same(const char *call, int64_t now, const char *what, int64_t vnew, int64_t vold)
{
    if (vnew == vold) return;
    if (g_ndiff++ < 12)
    {
        printf("!! CORE DIFF call %lu %s now=%lld: %s new=%lld old=%lld\n", g_calls, call,
               (long long)now, what, (long long)vnew, (long long)vold);
    }
}

void cd_end(void)
{
    if (!g_ndiff) return;
    fflush(stdout);
    _exit(EXIT_DIFF);
}

static void emits(const char *call, int64_t now, const gi_emit_t *a, const gi_emit_t *b)
{
    char w[48];
    cd_same(call, now, "emit.n", a->n, b->n);
    cd_same(call, now, "emit.dropped", a->dropped, b->dropped);
    for (int i = 0; i < a->n && i < b->n; i++)
    {
        const gi_frame_t *x = &a->f[i], *y = &b->f[i];
#define EM(f) snprintf(w, sizeof w, "emit[%d]." #f, i); cd_same(call, now, w, (int64_t)x->f, (int64_t)y->f);
        EM(id) EM(dlc) EM(kind) EM(have_due) EM(due_us) EM(have_t_rx) EM(t_rx)
        for (int k = 0; k < 8; k++)
        {
            snprintf(w, sizeof w, "emit[%d].data[%d]", i, k);
            cd_same(call, now, w, x->data[k], y->data[k]);
        }
        g_kinds |= 1u << x->kind;
        g_frames++;
    }
}

static void events(const char *call, int64_t now, const gi_events_t *a, const gi_events_t *b)
{
    char w[48];
    cd_same(call, now, "events.n", a->n, b->n);
    cd_same(call, now, "events.dropped", a->dropped, b->dropped);
    for (int i = 0; i < a->n && i < b->n; i++)
    {
        const gi_event_t *x = &a->e[i], *y = &b->e[i];
#define EV(f) snprintf(w, sizeof w, "event[%d]." #f, i); cd_same(call, now, w, (int64_t)x->f, (int64_t)y->f);
        EV(t_us) EV(kind) EV(a) EV(b) EV(c)
        g_ev_kinds |= 1u << x->kind;
        g_events++;
    }
}

/* The state after a call, and what the input has reached. */
static void state(const char *call, int64_t now, const gi_state_t *st)
{
    static int64_t a[CD_SNAP_MAX], b[CD_SNAP_MAX];
    const int na = g_new->snap(st, a), nb = g_old->snap(g_old_st, b);
    cd_same(call, now, "number of state fields", na, nb);
    for (int i = 0; i < na && i < nb; i++)
    {
        if (a[i] != b[i]) cd_same(call, now, field_name(i), a[i], b[i]);
    }
    cd_end();
    g_calls++;
    const int live = INH(st).inhibit_live, latched = INH(st).abort_latched || INH(st).disabled;
    if (live && !g_was_live) g_live++;
    if (!latched && g_was_latched) g_clears++;
    g_was_live = live;
    g_was_latched = latched;
    g_modes |= 1u << st->mode;
    g_blocks |= 1u << INH(st).arm_block;
    g_aborts |= 1u << INH(st).abort_reason;
    g_disables |= 1u << INH(st).disable_code;
    g_self_offs |= 1u << st->self_off;
}

/* The program's own call, on the state gi_init() was given: compare. Anything else (the
 * new core calling itself across its files) goes straight through. */
static int ours(const gi_state_t *st)
{
    if (g_depth) return 0;
    cd_old();
    if (st != g_new_st)
    {
        printf("!! CORE DIFF SETUP: a call on a state gi_init() was not given\n");
        exit(EXIT_SETUP);
    }
    return 1;
}

void cd_shim_write(gi_state_t *st, int which, int value)
{
    if (!ours(st)) return;
    g_new->shim_write(st, which, value);
    g_old->shim_write(g_old_st, which, value);
    state("(a write by the shim)", 0, st);
}

/* What the caller had in *p before the call, or an empty one. */
#define COPY(T, name, p) T name; memset(&name, 0, sizeof name); if (p) name = *(p)
#define PAIR(name, p) ((p) ? &name : NULL)

void __real_gi_init(gi_state_t *st, const gi_config_t *cfg);
void __wrap_gi_init(gi_state_t *st, const gi_config_t *cfg);
void __wrap_gi_init(gi_state_t *st, const gi_config_t *cfg)
{
    if (g_depth) { __real_gi_init(st, cfg); return; }
    cd_old();
    g_new_st = st;
    g_was_live = g_was_latched = 0;
    /* neither side may lean on what the memory held */
    memset(st, 0xA5, sizeof *st);
    memset((void *)g_old_st, 0x5A, g_old->state_size);
    g_depth++; __real_gi_init(st, cfg); g_depth--;
    g_old->gi_init(g_old_st, cfg);
    g_inits++;
    state("gi_init", 0, st);
}

/* A function of the state alone. */
#define W_STATE(f)                                                       \
    void __real_##f(gi_state_t *st);                                     \
    void __wrap_##f(gi_state_t *st);                                     \
    void __wrap_##f(gi_state_t *st)                                      \
    {                                                                    \
        if (!ours(st)) { __real_##f(st); return; }                       \
        g_depth++; __real_##f(st); g_depth--;                            \
        g_old->f(g_old_st);                                              \
        state(#f, 0, st);                                                \
    }
W_STATE(gi_reset_stats)
W_STATE(gi_notify_off)
W_STATE(gi_on_rx_ok)
W_STATE(gi_on_inhibit_standdown)

/* int f(state, on) */
#define W_SWITCH(f)                                                      \
    int __real_##f(gi_state_t *st, bool on);                             \
    int __wrap_##f(gi_state_t *st, bool on);                             \
    int __wrap_##f(gi_state_t *st, bool on)                              \
    {                                                                    \
        if (!ours(st)) return __real_##f(st, on);                        \
        g_depth++; const int r = __real_##f(st, on); g_depth--;          \
        cd_same(#f, 0, "return", r, g_old->f(g_old_st, on));             \
        state(#f, 0, st);                                                \
        return r;                                                        \
    }
W_SWITCH(gi_set_hold)
#if GI_FORCE_INHIBIT
W_SWITCH(gi_set_force_inhibit)
#endif

/* A call that gives events: ARGS after the state, NOW its time. */
#define W_EVENTS(f, PARAMS, ARGS, NOW)                                   \
    void __real_##f PARAMS;                                              \
    void __wrap_##f PARAMS;                                              \
    void __wrap_##f PARAMS                                               \
    {                                                                    \
        gi_state_t *mine = st;                                           \
        if (!ours(st)) { __real_##f ARGS; return; }                      \
        COPY(gi_events_t, e2, ev);                                       \
        g_depth++; __real_##f ARGS; g_depth--;                           \
        gi_events_t *const got = ev;                                     \
        st = g_old_st; ev = PAIR(e2, ev);                                \
        g_old->f ARGS;                                                   \
        if (got) events(#f, NOW, got, &e2);                              \
        state(#f, NOW, mine);                                            \
    }
W_EVENTS(gi_set_mode, (gi_state_t *st, gi_mode_t mode, uint32_t offset_us, int64_t now, gi_events_t *ev),
         (st, mode, offset_us, now, ev), now)
W_EVENTS(gi_on_tx_result, (gi_state_t *st, const gi_frame_t *f, bool queued, bool behind, int64_t t_tx,
                           gi_events_t *ev), (st, f, queued, behind, t_tx, ev), t_tx)
W_EVENTS(gi_on_tx_done, (gi_state_t *st, bool ok, int64_t t_done, gi_events_t *ev), (st, ok, t_done, ev), t_done)
W_EVENTS(gi_on_inhibit_skip, (gi_state_t *st, gi_skip_kind_t kind, bool trip, int64_t now, gi_events_t *ev),
         (st, kind, trip, now, ev), now)

bool __real_gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev);
bool __wrap_gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev);
bool __wrap_gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev)
{
    if (!ours(st)) return __real_gi_on_rx_error(st, now, ev);
    COPY(gi_events_t, e2, ev);
    g_depth++; const bool r = __real_gi_on_rx_error(st, now, ev); g_depth--;
    cd_same("gi_on_rx_error", now, "return", r, g_old->gi_on_rx_error(g_old_st, now, PAIR(e2, ev)));
    if (ev) events("gi_on_rx_error", now, ev, &e2);
    state("gi_on_rx_error", now, st);
    return r;
}

void __real_gi_on_decided(gi_state_t *st, uint32_t id, gi_mode_t mode, int64_t t_rx, int64_t t_end);
void __wrap_gi_on_decided(gi_state_t *st, uint32_t id, gi_mode_t mode, int64_t t_rx, int64_t t_end);
void __wrap_gi_on_decided(gi_state_t *st, uint32_t id, gi_mode_t mode, int64_t t_rx, int64_t t_end)
{
    if (!ours(st)) { __real_gi_on_decided(st, id, mode, t_rx, t_end); return; }
    g_depth++; __real_gi_on_decided(st, id, mode, t_rx, t_end); g_depth--;
    g_old->gi_on_decided(g_old_st, id, mode, t_rx, t_end);
    state("gi_on_decided", t_end, st);
}

/* A call that gives frames and events. */
#define W_EMITS(f, PARAMS, ARGS)                                         \
    void __real_##f PARAMS;                                              \
    void __wrap_##f PARAMS;                                              \
    void __wrap_##f PARAMS                                               \
    {                                                                    \
        gi_state_t *mine = st;                                           \
        if (!ours(st)) { __real_##f ARGS; return; }                      \
        COPY(gi_emit_t, o2, out);                                        \
        COPY(gi_events_t, e2, ev);                                       \
        g_depth++; __real_##f ARGS; g_depth--;                           \
        gi_emit_t *const gout = out; gi_events_t *const gev = ev;        \
        st = g_old_st; out = PAIR(o2, out); ev = PAIR(e2, ev);           \
        g_old->f ARGS;                                                   \
        if (gout) emits(#f, now, gout, &o2);                             \
        if (gev) events(#f, now, gev, &e2);                              \
        state(#f, now, mine);                                            \
    }
W_EMITS(gi_tick, (gi_state_t *st, int64_t now, const gi_bus_t *bus, gi_emit_t *out, gi_events_t *ev),
        (st, now, bus, out, ev))
W_EMITS(gi_on_frame, (gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data, int64_t now,
                      gi_emit_t *out, gi_events_t *ev), (st, id, dlc, data, now, out, ev))

/* Reads of the state. */
void __real_gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out);
void __wrap_gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out);
void __wrap_gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out)
{
    if (!ours(st)) { __real_gi_err_view(st, now, out); return; }
    gi_err_view_t o2;
    memset(out, 0, sizeof *out);
    memset(&o2, 0, sizeof o2);
    g_depth++; __real_gi_err_view(st, now, out); g_depth--;
    g_old->gi_err_view(g_old_st, now, &o2);
    cd_same("gi_err_view", now, "n", out->n, o2.n);
    cd_same("gi_err_view", now, "have_newest", out->have_newest, o2.have_newest);
    cd_same("gi_err_view", now, "newest_us", out->newest_us, o2.newest_us);
    cd_same("gi_err_view", now, "burst", out->burst, o2.burst);
    state("gi_err_view", now, st);
}

#define W_BOOL(f, PARAMS, ARGS, OLDARGS)                                 \
    bool __real_##f PARAMS;                                              \
    bool __wrap_##f PARAMS;                                              \
    bool __wrap_##f PARAMS                                               \
    {                                                                    \
        if (!ours(st)) return __real_##f ARGS;                           \
        g_depth++; const bool r = __real_##f ARGS; g_depth--;            \
        cd_same(#f, now, "return", r, g_old->f OLDARGS);                 \
        state(#f, now, st);                                              \
        return r;                                                        \
    }
W_BOOL(gi_key_on, (const gi_state_t *st, int64_t now), (st, now), (g_old_st, now))
W_BOOL(gi_fresh, (const gi_state_t *st, bool have, int64_t stamp, int64_t now), (st, have, stamp, now),
       (g_old_st, have, stamp, now))
W_BOOL(gi_fresh_w, (const gi_state_t *st, bool have, int64_t stamp, int64_t now, int64_t window_us),
       (st, have, stamp, now, window_us), (g_old_st, have, stamp, now, window_us))
