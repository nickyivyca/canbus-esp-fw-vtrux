/*
 * Spec 11 "The page names the bootloader", the host half of its null rule (user,
 * 2026-12-13, Q85; gen-inhibit/main 7ea77353; the gen-inhibit reviewer's answer of
 * 2026-12-13, Q2), on the mock-HAL shim. Built by build.sh with NN_TEST=boot_sha_test.c,
 * no switch. One case per process (`boot_sha_test <case>`; no argument lists the cases).
 *
 * What correct looks like comes from the spec, not the product:
 *   11: "/gen_inhibit carries boot_sha256: the SHA-256, in hex, of the bootloader image
 *   stored at 0x0, over the length that the image's header gives. The device computes it
 *   once, at the first page request, not on the boot path."
 *   11: "If the bootloader's header does not parse, or the read fails, boot_sha256 is
 *   null until the next boot."
 *
 * The stimulus is the shim's bootloader at 0x0 (shim_harness.h, ft_set_boot_image): the
 * header's answer (meta_err, and the length it gives) and the read's answer (sha_err).
 * The staged image's hash, BOOT_HEX below, is what the hash call answers only for 0x0,
 * the header's length, as plain data (shim_harness.c); any other range or type answers
 * another hash. ft_reset() stages ESP_OK, 19088 bytes, ESP_OK.
 *
 * The cases:
 *   bs_ok      the control: nothing is asked before the first page request (not on the
 *              boot path); two page reads both carry BOOT_HEX, and the header and the
 *              read were each asked once (computed once, at the first page request).
 *   bs_header  the header does not parse (esp_image_get_metadata answers ESP_FAIL): the
 *              first page reads null; then the header is made to parse and the read to
 *              work, and a second page still reads null (until the next boot).
 *   bs_read    the read fails (the hash call answers ESP_FAIL): the same two reads.
 * Each failure case is VOID if the device never asked the call that was made to fail, so
 * a page that reads null without looking can't pass.
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "can.h"
#include "spec_layer.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#define BOOT_LEN 19088
static const char BOOT_HEX[] = "00b0071da2a167d288183a2d9c81b1dcea3d3ff09719fed4225df126e0fd450c";

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s\n", cs, req, v, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

/* boot_sha256 on a fresh page read: "null", the hex string, "absent" or "other". */
static const char *boot_sha(void)
{
    static char buf[8192];
    static char out[80];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    const char *q = strstr(buf, "\"boot_sha256\":");
    if (!q) return "absent";
    q += strlen("\"boot_sha256\":");
    while (*q == ' ') q++;
    if (!strncmp(q, "null", 4) && (q[4] == ',' || q[4] == '}' || q[4] == ' ')) return "null";
    if (*q != '"') return "other";
    q++;
    int i = 0;
    while (q[i] && q[i] != '"' && i < (int)sizeof out - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
    if (q[i] != '"') return "other";
    return out;
}

/* Boot with the bootloader staged as given: the staging comes after ft_reset(), which
 * restages the good image, and before init. */
static void setup(esp_err_t meta_err, esp_err_t sha_err)
{
    ft_reset();
    ft_set_boot_image(meta_err, BOOT_LEN, sha_err);
    sl_reset(NULL);
    gen_inhibit_port_register();
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
}

static void teardown(void)
{
    ft_set_boot_image(ESP_OK, BOOT_LEN, ESP_OK);
    for (int i = 0; i < 10; i++) ft_run(1000);
    ft_stop_worker();
}

static void bs_ok(const char *cs)
{
    char d[300], first[80];
    setup(ESP_OK, ESP_OK);
    ft_run(100000);
    const ft_boot_calls_t c0 = ft_boot_calls();
    snprintf(d, sizeof d, "booted, 100 ms, no page request: header asked %d, read asked %d (want 0, 0: not on the "
             "boot path)", c0.meta_calls, c0.sha_calls);
    judge(cs, "not_at_boot", c0.meta_calls == 0 && c0.sha_calls == 0, d);
    snprintf(first, sizeof first, "%s", boot_sha());
    ft_run(100000);
    const char *second = boot_sha();
    snprintf(d, sizeof d, "first read %s, second %s (want %s both)", first, second, BOOT_HEX);
    judge(cs, "value", !strcasecmp(first, BOOT_HEX) && !strcasecmp(second, BOOT_HEX), d);   /* "in hex": either case */
    const ft_boot_calls_t c = ft_boot_calls();
    snprintf(d, sizeof d, "after two page reads: header asked %d, read asked %d (want 1, 1: once, at the first page "
             "request)", c.meta_calls, c.sha_calls);
    judge(cs, "once", c.meta_calls == 1 && c.sha_calls == 1, d);
    teardown();
}

static void bs_fail_case(const char *cs, bool header)
{
    char d[300], first[80];
    setup(header ? ESP_FAIL : ESP_OK, header ? ESP_OK : ESP_FAIL);
    snprintf(first, sizeof first, "%s", boot_sha());
    const ft_boot_calls_t c = ft_boot_calls();
    if ((header ? c.meta_calls : c.sha_calls) == 0)
    {
        snprintf(d, sizeof d, "the device never asked the %s (header asked %d, read asked %d); page read %s",
                 header ? "header" : "read", c.meta_calls, c.sha_calls, first);
        result(cs, "stimulus", "VOID", d);
        teardown();
        return;
    }
    snprintf(d, sizeof d, "%s: first page read %s (want null)", header ? "the header does not parse" : "the read fails",
             first);
    judge(cs, "null", !strcmp(first, "null"), d);
    ft_set_boot_image(ESP_OK, BOOT_LEN, ESP_OK);     /* the bootloader now reads well */
    ft_run(100000);
    const char *second = boot_sha();
    snprintf(d, sizeof d, "then the header parses and the read works, same boot: second page read %s (want null "
             "until the next boot)", second);
    judge(cs, "until_next_boot", !strcmp(second, "null"), d);
    teardown();
}

static void bs_header(const char *cs) { bs_fail_case(cs, true); }
static void bs_read(const char *cs) { bs_fail_case(cs, false); }

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
    { "bs_ok", bs_ok },
    { "bs_header", bs_header },
    { "bs_read", bs_read },
};
#define N_CASES ((int)(sizeof CASES / sizeof CASES[0]))

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (int i = 0; i < N_CASES; i++) printf("%s\n", CASES[i].name);
        return 0;
    }
    for (int i = 0; i < N_CASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name)) continue;
        CASES[i].fn(CASES[i].name);
        if (g_pass + g_bad + g_void == 0) result(argv[1], "ran", "VOID", "no verdict");
        printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", argv[1], g_pass, g_bad, g_void);
        return (g_bad || g_void) ? 1 : 0;
    }
    fprintf(stderr, "no case %s\n", argv[1]);
    return 2;
}
