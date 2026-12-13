/*
 * Truck night 1 (2026-12-10) replayed on the mock-HAL shim, with the bus errors put in
 * through the device's own interrupt path (gen-inhibit tester, 2026-12-13; the
 * gen-inhibit reviewer's job g57 and its answers of 2026-12-13: the error cases run
 * here, "it drives the device's own interrupt path, with no second copy of the
 * grouping"). Built by build.sh with NN_TEST=night1_test.c.
 *
 * This file is a PLAYER, not a judge: it plays one script and prints what the device's
 * status page and state show. The script and the spec's expectations come from
 * night1_shim_check.py, which judges the output against spec 7 and spec 11.
 *
 *   night1_test <script>
 *
 * Script lines, in time order (times in us of the shim's clock; 0 is the device's boot):
 *   arm <t> INHIBIT|PASSIVE    gen_inhibit_set_mode(mode) at t
 *   f <t> <id hex> <dlc> <hex> a frame from the capture, delivered at t (a receive
 *                              interrupt, through the shim harness)
 *   e <t>                      one bus-error interrupt at interrupt time t
 *                              (ft_err_irq_at, the device's interrupt path)
 *   r <t> <label>              read the status page at t
 *   end <t>                    run the clock to t and stop
 *
 * Output lines:
 *   PAGE <label> <t> live=<0|1> latched=<0|1> disabled=<0|1> err_n=<n> err_age_ms=<n|null>
 *        err_burst=<0|1> bus_error=<n> abort=<reason>
 *   ST <t> live=<0|1> latched=<0|1> disabled=<0|1> abort=<reason>
 *        whenever one of those changes; polled after each script line, at most once per
 *        POLL_US of the clock and after every page read
 *   ERR1 <t> last_rx=<t|-1> enabled=<0|1>
 *        at the first error after each arm: when the driver last handed a frame to the
 *        worker (ft_last_rx_time), so the judge can tell which side of the first frame
 *        the errors fell (spec 7, "No count before the controller has received a frame")
 *   DONE <t> frames=<n> errors=<n> dropped=<n>
 * Exit 0 when the script played to its end; 2 on a script error.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "can.h"
#include "spec_layer.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define POLL_US 1000

/* ------------------------------------------------------- the status page -- */

static char g_page[8192];

static const char *page(void)
{
    g_page[0] = 0;
    gen_inhibit_get_stats_json(g_page, sizeof(g_page));
    return g_page;
}

static bool has(const char *p, const char *s) { return strstr(p, s) != NULL; }

/* The text after "key": in p (from `from`'s object, or the page), up to , or }. */
static void raw_in(const char *p, const char *from, const char *key, char *out, int n)
{
    char k[64];
    out[0] = 0;
    if (from)
    {
        snprintf(k, sizeof(k), "\"%s\":{", from);
        p = strstr(p, k);
        if (!p) { snprintf(out, (size_t)n, "<none>"); return; }
    }
    snprintf(k, sizeof(k), "\"%s\":", key);
    const char *q = strstr(p, k);
    if (!q) { snprintf(out, (size_t)n, "<none>"); return; }
    q += strlen(k);
    int i = 0;
    while (q[i] && q[i] != ',' && q[i] != '}' && i < n - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
}

static void abort_reason(const char *p, char *out, int n)
{
    const char *q = strstr(p, "\"abort_reason\":\"");
    out[0] = 0;
    if (!q) { snprintf(out, (size_t)n, "<none>"); return; }
    q += strlen("\"abort_reason\":\"");
    int i = 0;
    while (q[i] && q[i] != '"' && i < n - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
}

typedef struct
{
    int live, latched, disabled;
    char abort[128];
} state_t;

static void state_of(const char *p, state_t *s)
{
    s->live = has(p, "\"inhibit_live\":true");
    s->latched = has(p, "\"abort_latched\":true");
    s->disabled = has(p, "\"disabled\":true");
    abort_reason(p, s->abort, sizeof s->abort);
}

static state_t g_last;
static bool g_have_last;
static int64_t g_polled = -1000000000LL;

static void poll(bool force)
{
    const int64_t now = ft_now();
    if (!force && now - g_polled < POLL_US) return;
    g_polled = now;
    state_t s;
    state_of(page(), &s);
    if (!g_have_last || s.live != g_last.live || s.latched != g_last.latched || s.disabled != g_last.disabled ||
        strcmp(s.abort, g_last.abort))
    {
        printf("ST %lld live=%d latched=%d disabled=%d abort=%s\n", (long long)now, s.live, s.latched, s.disabled,
               s.abort);
        g_last = s;
        g_have_last = true;
    }
}

static void read_page(const char *label)
{
    const char *p = page();
    state_t s;
    state_of(p, &s);
    char n[32], age[32], burst[32], be[32];
    raw_in(p, NULL, "err_n", n, sizeof n);
    raw_in(p, NULL, "err_age_ms", age, sizeof age);
    raw_in(p, NULL, "err_burst", burst, sizeof burst);
    raw_in(p, "drv", "bus_error", be, sizeof be);
    printf("PAGE %s %lld live=%d latched=%d disabled=%d err_n=%s err_age_ms=%s err_burst=%s bus_error=%s "
           "abort=%s\n", label, (long long)ft_now(), s.live, s.latched, s.disabled, n, age,
           !strcmp(burst, "true") ? "1" : !strcmp(burst, "false") ? "0" : burst, be, s.abort);
    poll(true);
}

/* -------------------------------------------------------------- the clock -- */

static void run_to(int64_t t)
{
    const int64_t now = ft_now();
    if (t > now) ft_run(t - now);
}

static void settle(void)
{
    /* As trip6ev_test.c's feed(): a frame delivered while the worker waits in
     * twai_receive() is taken on a zero-length turn. */
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void setup(void)
{
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
}

static void teardown(void)
{
    static const uint8_t PAD[8] = { 0 };
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    ft_stop_worker();
}

static int hexbytes(const char *s, uint8_t *out, int max)
{
    int n = 0;
    while (s[0] && s[1] && n < max)
    {
        unsigned v;
        if (sscanf(s, "%2x", &v) != 1) return -1;
        out[n++] = (uint8_t)v;
        s += 2;
    }
    return n;
}

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        fprintf(stderr, "usage: night1_test <script>\n");
        return 2;
    }
    FILE *fp = fopen(argv[1], "r");
    if (!fp)
    {
        fprintf(stderr, "night1_test: cannot open %s\n", argv[1]);
        return 2;
    }
    setup();
    char ln[512];
    long frames = 0, errors = 0, lineno = 0;
    bool err_since_arm = false;
    int64_t last_t = 0;
    while (fgets(ln, sizeof ln, fp))
    {
        lineno++;
        if (ln[0] == '#' || ln[0] == '\n') continue;
        char kind[8];
        long long t;
        if (sscanf(ln, "%7s %lld", kind, &t) != 2 || t < last_t)
        {
            fprintf(stderr, "night1_test: line %ld: bad or out of order: %s", lineno, ln);
            fclose(fp);
            return 2;
        }
        last_t = t;
        run_to(t);
        if (!strcmp(kind, "f"))
        {
            unsigned id, dlc;
            char hex[40] = "";
            uint8_t d[8] = { 0 };
            if (sscanf(ln, "%*s %*s %x %u %39s", &id, &dlc, hex) < 2 || dlc > 8 ||
                (dlc > 0 && hexbytes(hex, d, 8) != (int)dlc))
            {
                fprintf(stderr, "night1_test: line %ld: bad frame: %s", lineno, ln);
                fclose(fp);
                return 2;
            }
            ft_deliver(id, d, (uint8_t)dlc);
            settle();
            frames++;
        }
        else if (!strcmp(kind, "e"))
        {
            if (!err_since_arm)
            {
                printf("ERR1 %lld last_rx=%lld enabled=%d\n", t, (long long)ft_last_rx_time(), can_is_enabled() ? 1 : 0);
                err_since_arm = true;
            }
            ft_err_irq_at(t);
            errors++;
        }
        else if (!strcmp(kind, "arm"))
        {
            char m[16];
            if (sscanf(ln, "%*s %*s %15s", m) != 1 || (strcmp(m, "INHIBIT") && strcmp(m, "PASSIVE")))
            {
                fprintf(stderr, "night1_test: line %ld: bad arm: %s", lineno, ln);
                fclose(fp);
                return 2;
            }
            gen_inhibit_set_mode(!strcmp(m, "INHIBIT") ? GEN_INHIBIT_INHIBIT : GEN_INHIBIT_PASSIVE, 500);
            err_since_arm = false;
            /* the worker makes the change (spec 3); the next lines run the clock on */
            settle();
        }
        else if (!strcmp(kind, "r"))
        {
            char label[64];
            if (sscanf(ln, "%*s %*s %63s", label) != 1)
            {
                fprintf(stderr, "night1_test: line %ld: bad read: %s", lineno, ln);
                fclose(fp);
                return 2;
            }
            read_page(label);
        }
        else if (!strcmp(kind, "end"))
        {
            break;
        }
        else
        {
            fprintf(stderr, "night1_test: line %ld: unknown line: %s", lineno, ln);
            fclose(fp);
            return 2;
        }
        poll(false);
    }
    fclose(fp);
    poll(true);
    printf("DONE %lld frames=%ld errors=%ld dropped=%d\n", (long long)ft_now(), frames, errors, ft_rx_dropped_off());
    fflush(stdout);
    teardown();
    return 0;
}
