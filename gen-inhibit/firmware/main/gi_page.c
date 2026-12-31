/*
 * gi_page -- the status page, GET /gen_inhibit (spec 11): the shared part's page,
 * with an object for each module that has one (spec 3.4). The inhibit's fields
 * are the page's own, from before there were modules.
 *
 * The web server's task makes the text from a copy of the worker's state, which
 * the worker makes between two passes (page_copy_t). Its pieces are from
 * gen_inhibit.c (2026-12-31), as they were.
 */
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#include "esp_app_desc.h"    /* the image hash, spec 11 */
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"      /* esp_reset_reason(), spec 11 */
#include "esp_timer.h"
#include "bootloader_common.h" /* the bootloader's length and hash, spec 11 */

#include "gm_worker.h"
#include "state_copy.h"      /* the status page's copy, spec 11 */
#include "twai_port.h"

static const char *TAG = "gen_inhibit";

/* The status page's copier (spec 11): the worker serves it at the top of its
 * loop, and the page reads it (page_copy_t). NULL: it could not be made. */
static state_copy_t *s_page_copy;

static const char *worker_state_name(gi_worker_state_t s)
{
    switch (s)
    {
    case GI_WORKER_IDLE:     return "idle";
    case GI_WORKER_ARMED:    return "armed";
    case GI_WORKER_UPDATING: return "updating";
    }
    return "?";
}

/*
 * The driver's own loss and error counters, read once per status page.
 *
 * ctr_bad tells you a frame went missing; these tell you where. rx_missed is a
 * full SOFTWARE queue (the preempt case, which queue depth fixes); rx_overrun is
 * a HARDWARE FIFO overrun, meaning the ISR did not run (the cache-stall case,
 * which queue depth does not fix). Keeping them apart is the whole point of
 * load_margin.py's two columns, and until now nothing on the device could tell
 * them apart at all.
 *
 * Once per status request, not per frame: a per-dequeue read of this same
 * structure measurably perturbed TX completion observation in the measurement
 * build.
 */
/*
 * The controller's state as a word, not the raw enum. A log read months later
 * should not need the IDF header to say whether 2 meant bus-off.
 */
/* Non-static: declared in gen_inhibit.h so shim case 26 can ask it for its
 * longest value rather than keeping a second copy of this table. */
const char *drv_state_name(can_port_state_t s)
{
    switch (s)
    {
        case CAN_PORT_STATE_STOPPED:    return "stopped";
        case CAN_PORT_STATE_RUNNING:    return "running";
        case CAN_PORT_STATE_BUS_OFF:    return "bus_off";
        case CAN_PORT_STATE_RECOVERING: return "recovering";
        default:                        return "unknown";
    }
}

/*
 * `at` is s_at_install as the page copied it: the cumulative fields are this
 * install's, the port's counts minus their values at it (twai_port T7), as the
 * driver reported them before port step 1b.
 */
static int drv_json(const can_port_status_t *info, const can_port_status_t *at,
                    bool ok, char *buf, int buflen)
{
    if (!ok)
    {
        /* Not installed is a normal state when disarmed, and is not an error. */
        return snprintf(buf, buflen, ",\"drv\":null");
    }
    /*
     * `state`, `tec` and `rec` are INSTANTANEOUS, unlike every other field in
     * this object, which is cumulative since the driver was installed. Do not
     * difference them across a run (spec 11, 2026-10-06).
     *
     * They are here because nothing else on the page can stand in for them.
     * `bus_on` now reports the controller's state as well, but only as one
     * bool, so it cannot separate bus-off from stopped or recovering -- and
     * `bus_error` counts error EVENTS without saying whether any of them moved
     * the controller towards bus-off. Bus-off keys on TEC, which rises only on
     * transmit errors, so a device merely receiving a corrupted bus and a
     * device being driven to bus-off look identical in `bus_error`.
     *
     * The conclusive run is the 2026-10-06 TEC sweep
     * (artifacts/gen-inhibit/runs/tec_busoff_sweep.json), which reached bus-off
     * and read the state directly. The 2026-10-05 tx_failed probe before it
     * read 1,012,036 bus errors in 40 s and could not say which of the two it
     * had produced.
     */
    return snprintf(buf, buflen,
                    ",\"drv\":{\"state\":\"%s\",\"tec\":%lu,\"rec\":%lu,"
                    "\"rx_missed\":%lu,\"rx_overrun\":%lu,"
                    "\"arb_lost\":%lu,\"bus_error\":%lu,\"tx_failed\":%lu,"
                    "\"msgs_to_rx\":%lu,\"msgs_to_tx\":%lu}",
                    drv_state_name(info->state),
                    (unsigned long)info->tec,
                    (unsigned long)info->rec,
                    (unsigned long)(info->rx_lost_queue_full - at->rx_lost_queue_full),
                    (unsigned long)(info->rx_lost_overrun - at->rx_lost_overrun),
                    (unsigned long)(info->arb_lost - at->arb_lost),
                    (unsigned long)(info->bus_errors - at->bus_errors),
                    (unsigned long)(info->tx_failed - at->tx_failed),
                    (unsigned long)info->rx_waiting,
                    (unsigned long)info->tx_pending);
}

#if GI_INSTRUMENT_RXQ
/*
 * Section 11's one-snapshot rule reaches here too: these come from the worker's
 * copy, not from the live instrument counters, or a histogram could show more
 * samples than its own maximum was drawn from.
 */
static int rxq_json(uint32_t depth, uint32_t samples, uint32_t maxv,
                    const uint32_t *ge, char *buf, int buflen)
{
    int n = snprintf(buf, buflen,
                     ",\"rxq\":{\"depth\":%d,\"samples\":%lu,\"max\":%lu,\"ge\":[",
                     (int)depth,
                     (unsigned long)samples, (unsigned long)maxv);
    for (int i = 0; i < RXQ_NEDGES && n < buflen; i++)
    {
        n += snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                      (unsigned long)ge[i]);
    }
    if (n < buflen) n += snprintf(buf + n, buflen - n, "],\"ge_edges\":[");
    for (int i = 0; i < RXQ_NEDGES && n < buflen; i++)
    {
        n += snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                      (unsigned long)s_rxq_edges[i]);
    }
    if (n < buflen) n += snprintf(buf + n, buflen - n, "]}");
    return n;
}
#else
#define rxq_json(depth, samples, maxv, ge, buf, buflen)    (0)
#endif

/* ------------------------------------------------------------------ JSON -- */

/*
 * Keep an append offset inside its buffer.
 *
 * snprintf returns the length it WOULD have written, so a truncated append
 * leaves `n` past the end. Then `buflen - n` is negative, converts to an
 * enormous size_t at the next call, and that call writes past the buffer --
 * and a caller that sends `n` bytes reads past it as well. Clamping after
 * every append makes `buf + n` a valid pointer and `buflen - n` non-negative
 * throughout, so an overlong page truncates instead of corrupting memory.
 *
 * Found by review 2026-09-26, latent: the page was ~1220 bytes of 1400, so the
 * NEXT field added would have been the one to do damage.
 */
static int gi_clamp(int n, int buflen)
{
    if (n < 0)      { return 0; }
    if (n > buflen) { return buflen; }
    return n;
}

/*
 * SPEC 11, "THE PAGE NAMES THE BINARY IT RUNS" (user, 2026-10-14): the ELF
 * SHA-256 from the running image's app descriptor, all 32 bytes as 64 lowercase
 * hex characters. esptool writes it into the descriptor when it makes the image,
 * so the image file carries the same value and the two can be compared.
 *
 * NOT esp_app_get_elf_sha256(). It copies app_elf_sha256_str, which holds only
 * CONFIG_APP_RETRIEVE_LEN_ELF_SHA characters (16 in this sdkconfig): a prefix
 * kept for the panic handler, not the hash. The spec asks for the hash.
 *
 * Read through a volatile pointer, as ESP-IDF's own conversion does
 * (esp_app_format/esp_app_desc.c, esp_app_format_init_elf_sha256()): the
 * descriptor is a const object whose initializer is a placeholder that esptool
 * overwrites in the image, so a compiler that can see the initializer may fold
 * the read to the placeholder. This file cannot see it today; the guard costs
 * 32 loads.
 *
 * Outside the page's snapshot, and it need not be in it: it is a property of
 * the image, the same at every reading, not a reading.
 */
#define GI_ELF_SHA256_HEX_LEN 64

static void elf_sha256_hex(char out[GI_ELF_SHA256_HEX_LEN + 1])
{
    static const char hex[] = "0123456789abcdef";
    const volatile uint8_t *b = esp_app_get_description()->app_elf_sha256;

    for (int i = 0; i < GI_ELF_SHA256_HEX_LEN / 2; i++)
    {
        const uint8_t v = b[i];
        out[2 * i]     = hex[v >> 4];
        out[2 * i + 1] = hex[v & 0x0F];
    }
    out[GI_ELF_SHA256_HEX_LEN] = '\0';
}

/*
 * SPEC 11, "THE PAGE NAMES THE BOOTLOADER" (user, 2026-12-12, Q74): the
 * SHA-256 of the bootloader image stored at 0x0, over the length that the
 * image's header gives, as 64 lowercase hex characters. The bench compares it
 * with the board's bootloader.bin and with the bytes read at 0x0 over USB
 * (12.4, "the page names the bootloader"). On the truck it shows which
 * bootloader runs without a USB cable (9.1).
 *
 * THE LENGTH. esp_image_get_metadata() walks the header and its segments as
 * the bootloader's loader does and gives image_len: the header, the segments,
 * the padding and checksum byte, and the 32-byte SHA-256 that esptool appends.
 * That is the file's length, so the hash is the file's hash. The walk stays
 * inside the bootloader's region, 0x0 up to the partition table
 * (ESP_BOOTLOADER_SIZE).
 *
 * ONCE, AT THE FIRST PAGE REQUEST, NOT ON THE BOOT PATH (spec 11). It reads
 * the image from flash (19,088 bytes for wican_v3's) and hashes it, in the
 * httpd task, before the page's clock reading and snapshot, so neither waits
 * on it. The bytes at 0x0 do not change while the image runs: an OTA load
 * never writes them (shared/boards B10). The outcome latches, a failure
 * included: a header that does not parse, or a read that fails, gives null on
 * every page of this boot, never a hash of some other length.
 *
 * Layer C (spec 12.3): ESP-IDF's image and flash code, in the httpd task.
 * Nothing here is on the CAN path. These statics are safe for the reason the
 * snapshot's are (one httpd instance, one request at a time; see below).
 */
#define GI_BOOT_SHA256_HEX_LEN 64

static bool s_boot_sha_read;    /* the one attempt has been made */
static bool s_boot_sha_ok;      /* and it gave s_boot_sha */
static char s_boot_sha[GI_BOOT_SHA256_HEX_LEN + 1];

static void boot_sha256_once(void)
{
    static const char hex[] = "0123456789abcdef";

    if (s_boot_sha_read)
    {
        return;
    }
    s_boot_sha_read = true;

    const esp_partition_pos_t region = {
        .offset = ESP_BOOTLOADER_OFFSET,
        .size   = ESP_BOOTLOADER_SIZE,
    };
    esp_image_metadata_t md;
    uint8_t sha[GI_BOOT_SHA256_HEX_LEN / 2];

    if (esp_image_get_metadata(&region, &md) != ESP_OK
        || md.image_len == 0 || md.image_len > region.size)
    {
        return;
    }
    /* PART_TYPE_DATA: the plain SHA-256 of [offset, offset + len). With
     * PART_TYPE_APP it would return the appended digest instead, which is a
     * hash of the image less its last 32 bytes, not the file's hash. */
    if (bootloader_common_get_sha256_of_partition(region.offset, md.image_len,
                                                  PART_TYPE_DATA, sha) != ESP_OK)
    {
        return;
    }
    for (int i = 0; i < GI_BOOT_SHA256_HEX_LEN / 2; i++)
    {
        s_boot_sha[2 * i]     = hex[sha[i] >> 4];
        s_boot_sha[2 * i + 1] = hex[sha[i] & 0x0F];
    }
    s_boot_sha[GI_BOOT_SHA256_HEX_LEN] = '\0';
    s_boot_sha_ok = true;
}

static int hist_json(const gi_hist_t *h, const char *name, char *buf, int buflen)
{
    int n = snprintf(buf, buflen,
                     "\"%s\":{\"count\":%lu,\"min_us\":%lu,\"max_us\":%lu,\"mean_us\":%lu,\"buckets\":[",
                     name, (unsigned long)h->count,
                     (unsigned long)(h->count ? h->min_us : 0),
                     (unsigned long)h->max_us,
                     (unsigned long)(h->count ? (uint32_t)(h->sum_us / h->count) : 0));
    n = gi_clamp(n, buflen);
    for (int i = 0; i < GI_NBUCKETS; i++)
    {
        n = gi_clamp(n + snprintf(buf + n, buflen - n, "%s%lu",
                                  (i ? "," : ""),
                                  (unsigned long)h->buckets[i]), buflen);
    }
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "]}"), buflen);
    return n;
}

/*
 * SPEC SECTION 11: THE PAGE IS BUILT FROM A COPY THAT THE WORKER MAKES
 * (2026-09-29; the worker's own copy, user, 2026-12-29, Q165).
 *
 * The page is built in the web server's task. It asks for a copy through
 * shared/state_copy, which wakes the worker. The worker makes it at the top of
 * its loop, between two frames (state_copy_serve() in gen_inhibit_task()),
 * where its state is consistent, and never waits for the page. So nothing on
 * the page is read from the live state, on one core or on two. Until
 * 2026-12-29 the page copied the state itself, in a critical section, which
 * kept the worker out only on a chip with one core.
 *
 * EVERYTHING THE PAGE SAYS ABOUT THE WORKER OR THE BUS IS IN THE COPY, the
 * driver's status too: the worker reads it in page_fill(), so it is the same
 * instant as the rest, and no other task reads the driver.
 *
 * `core` IS THE LAST MEMBER, and the copy stops at trip 6's ring, gi_state_t's
 * own last member (gen_inhibit_core.h): 200 slots, 1600 bytes the page never
 * shows. The page's trip 6 fields are `err`, a view taken in the same copy.
 * The assert keeps the ring last: a member added after it would be left out
 * of the copy without a word.
 */
typedef struct
{
    int64_t           t_now;            /* the copy's time: every age is from it */
    uint32_t          refused_slcan;    /* spec 3.2's refusals */
    uint32_t          refused_can_send;
    gi_worker_state_t wstate;           /* spec 8.1 */
    uint32_t          violations;
    bool              we_enabled_bus;
    bool              drv_ok;           /* `drv` is of an installed driver */
    can_port_status_t drv;
    can_port_status_t drv_at;           /* the counters at this install */
    gi_err_view_t     err;
    gs_t              sched;
#if GI_INSTRUMENT_RXQ
    uint32_t          rxq_samples;
    uint32_t          rxq_max;
    uint32_t          rxq_ge[RXQ_NEDGES];
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    twai_port_abort_arb_t arb;          /* twai_port T23, the abortarb builds only */
#endif
    gi_state_t        core;             /* LAST; without its ring err_at[] */
} page_copy_t;

#define GI_PAGE_CORE_BYTES offsetof(gi_state_t, ic.err_at)
#define GI_PAGE_COPY_BYTES (offsetof(page_copy_t, core) + GI_PAGE_CORE_BYTES)
_Static_assert(offsetof(gi_state_t, ic.err_at) + sizeof(((gi_state_t *)0)->ic.err_at)
               == sizeof(gi_state_t),
               "err_at must be gi_state_t's last member: the page's copy stops there");

/* Spec 11: the page answers without the copy after this. */
#define GI_PAGE_WAIT_MS 1000

/*
 * The page's own copy, read from the worker's. File-scope and not a local: it
 * is over a kilobyte, and the httpd task's stack is not the place for it.
 *
 * SAFE AS A STATIC ONLY BECAUSE EXACTLY ONE httpd INSTANCE SERVES ONE REQUEST
 * AT A TIME (user, 2026-10-12). The callers are URI handlers, and one server
 * task runs its handlers in turn, so two pages are never built at once. That
 * is a property of how the server is started, not of this file. A second
 * server instance would let a second request overwrite this while the first
 * is still formatting from it, and its page would mix two readings. The fix
 * then is storage per request. The handlers' own `static char
 * out[GI_STATUS_PAGE_CAP]` buffers rest on the same assumption.
 */
static page_copy_t s_page;

/* The worker's part (state_copy S4): in its task, between two frames. Spec 11:
 * at most 50 us when nothing interrupts it. */
static void page_fill(void *ctx, void *dst, size_t size)
{
    page_copy_t *p = dst;
    (void)ctx;
    (void)size;

    p->t_now = esp_timer_get_time();
    memcpy(&p->core, &s_core, GI_PAGE_CORE_BYTES);
    gi_err_view(&s_core, p->t_now, &p->err);
    p->sched          = s_sched;
    p->wstate         = s_wstate;
    p->violations     = s_violations;
    p->we_enabled_bus = s_we_enabled_bus;
#if GI_INSTRUMENT_RXQ
    p->rxq_samples = s_rxq_samples;
    p->rxq_max     = s_rxq_max;
    memcpy(p->rxq_ge, s_rxq_ge, sizeof(p->rxq_ge));
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    twai_port_abort_arb_counts(&p->arb);
#endif
    /* The two that other tasks write, each a counter by itself. */
    taskENTER_CRITICAL(&s_abort_lock);
    p->refused_slcan    = s_refused_slcan;
    p->refused_can_send = s_refused_can_send;
    p->drv_at           = s_at_install;
    taskEXIT_CRITICAL(&s_abort_lock);
    p->drv_ok = (twai_port_status(&p->drv) == ESP_OK
                 && p->drv.state != CAN_PORT_STATE_DOWN);
}

/* state_copy S8: the worker can sleep, up to 50 ms while not armed. */
static void page_wake(void *ctx)
{
    (void)ctx;
    worker_wake();
}

/*
 * Spec 11: the reset that started this boot, read ONCE at boot rather than once
 * per page. esp_reset_reason() latches its value before app_main runs, so a
 * per-page call would return the same thing -- but reading it once is what the
 * spec says, and it makes the value trivially part of the page's one snapshot:
 * an immutable cannot be torn.
 *
 * ESP_RST_UNKNOWN AS THE INITIAL VALUE IS DELIBERATE, AND IT IS NOT A SENTINEL.
 * config_server_start() runs at main.c:427, six lines BEFORE
 * gen_inhibit_init(), so there is a window in which the HTTP handler exists and
 * this has not been latched yet. Nothing can reach it today --
 * wifi_network_init() is at main.c:516, so there is no network to ask -- but
 * that is an ordering in another file, and if it ever is reached the honest
 * answer is the enum's own "cannot be determined", which the spec already
 * covers. An invented marker like "UNREAD" would put a state on the page that
 * no reader could look up.
 */
static esp_reset_reason_t s_reset_reason = ESP_RST_UNKNOWN;

/*
 * Spec 11: the enum name without its ESP_RST_ prefix, or the NUMBER when this
 * firmware does not know the value.
 *
 * THERE IS DELIBERATELY NO `default:` THAT MAPS TO A NAME. A value this switch
 * does not list is a reason ESP-IDF added since this was written, and reporting
 * it as "UNKNOWN" would file a new cause under an existing one -- the page would
 * read "the chip could not determine the reset reason" at exactly the moment the
 * chip determined it precisely. The bare number is unlovely and unambiguous, and
 * it can be looked up in esp_system.h.
 */
static void reset_reason_name(esp_reset_reason_t r, char *out, int n)
{
    const char *name = NULL;

    switch (r)
    {
        case ESP_RST_UNKNOWN:    name = "UNKNOWN";    break;
        case ESP_RST_POWERON:    name = "POWERON";    break;
        case ESP_RST_EXT:        name = "EXT";        break;
        case ESP_RST_SW:         name = "SW";         break;
        case ESP_RST_PANIC:      name = "PANIC";      break;
        case ESP_RST_INT_WDT:    name = "INT_WDT";    break;
        case ESP_RST_TASK_WDT:   name = "TASK_WDT";   break;
        case ESP_RST_WDT:        name = "WDT";        break;
        case ESP_RST_DEEPSLEEP:  name = "DEEPSLEEP";  break;
        case ESP_RST_BROWNOUT:   name = "BROWNOUT";   break;
        case ESP_RST_SDIO:       name = "SDIO";       break;
        case ESP_RST_USB:        name = "USB";        break;
        case ESP_RST_JTAG:       name = "JTAG";       break;
        case ESP_RST_EFUSE:      name = "EFUSE";      break;
        case ESP_RST_PWR_GLITCH: name = "PWR_GLITCH"; break;
        case ESP_RST_CPU_LOCKUP: name = "CPU_LOCKUP"; break;
        default:                 break;
    }

    if (name != NULL)
    {
        snprintf(out, (size_t)n, "%s", name);
    }
    else
    {
        snprintf(out, (size_t)n, "%d", (int)r);
    }
}

/*
 * The fields that do not come from the worker's copy, for both pages: the
 * times of the copies (state_copy S10), the reset reason and the two hashes;
 * and uptime_ms, at `t_now`. No comma at either end.
 *
 * uptime_ms IS THE COPY'S (spec 11, "Uptime and reset reason are reported",
 * user, 2026-10-09): `t_now` is the same clock reading that every freshness
 * field on the page is computed against, so a reader who compares uptime_ms
 * with key_fresh compares two statements about one instant. On a page without
 * the copy it is the time at which the page is built (user, 2026-12-29, Q177),
 * so it keeps rising while the worker does not answer, and a restart shows.
 *
 * 64-BIT, NOT 32. A u32 millisecond counter wraps after 49.7 days, and a wrap
 * presents as uptime going DOWN, which is exactly and only what this field
 * exists to mean.
 */
static int page_own_json(int64_t t_now, char *buf, int buflen)
{
    uint32_t last_us = 0, longest_us = 0;
    char reason[GI_RESET_REASON_LEN];
    char elf_sha[GI_ELF_SHA256_HEX_LEN + 1];

    if (s_page_copy != NULL)
    {
        state_copy_times(s_page_copy, &last_us, &longest_us);
    }
    reset_reason_name(s_reset_reason, reason, (int)sizeof(reason));
    elf_sha256_hex(elf_sha);

    int n = gi_clamp(snprintf(buf, buflen,
                              "\"snapshot_us\":%lu,\"snapshot_us_max\":%lu,"
                              "\"uptime_ms\":%llu,",
                              (unsigned long)last_us,
                              (unsigned long)longest_us,
                              (unsigned long long)(t_now / 1000)), buflen);
    return gi_clamp(n + snprintf(buf + n, buflen - n,
                                 "\"reset_reason\":\"%s\","
                                 "\"elf_sha256\":\"%s\",\"boot_sha256\":%s%s%s",
                                 reason, elf_sha,
                                 s_boot_sha_ok ? "\"" : "",
                                 s_boot_sha_ok ? s_boot_sha : "null",
                                 s_boot_sha_ok ? "\"" : ""), buflen);
}

int gen_inhibit_get_stats_json(char *buf, int buflen)
{
    /* Spec 11: the bootloader's hash, at the first page request only, and
     * before the copy is asked for, so the page's times do not include it. */
    boot_sha256_once();

    /*
     * THE COPY, or none within 1 s (spec 11). None is "no answer", or "busy":
     * the worker has not finished a copy that an earlier page gave up on. The
     * page still answers, says so, and leaves out every value that would have
     * come from the copy.
     */
    const bool answered = s_page_copy != NULL
                          && state_copy_read(s_page_copy, &s_page,
                                             pdMS_TO_TICKS(GI_PAGE_WAIT_MS))
                                 == STATE_COPY_OK;
    if (!answered)
    {
        int m = gi_clamp(snprintf(buf, buflen, "{\"worker_answered\":false,"),
                         buflen);
        m = gi_clamp(m + page_own_json(esp_timer_get_time(), buf + m, buflen - m),
                     buflen);
        m = gi_clamp(m + snprintf(buf + m, buflen - m, "}\n"), buflen);
        return (buflen > 0 && m >= buflen) ? buflen - 1 : m;
    }

    const int64_t t_now = s_page.t_now;
    const gi_state_t *st = &s_page.core;
    /*
     * bus_on is the CONTROLLER's state, not the driver's installation (spec 11,
     * changed 2026-10-06): false when the controller is stopped, bus-off or
     * recovering, and false when the status read itself fails -- which is what
     * the driver not being installed looks like from here. "Driver installed"
     * stays readable as `drv` being non-null in the JSON, so nothing is lost.
     *
     * It was can_is_enabled() until then, which read `true` for the whole 42.1 s
     * the device sat bus-off and silent on 2026-10-06. Mode switching still
     * keys on the driver being installed; only the reported value changes.
     */
    const bool bus_on = s_page.drv_ok
                        && (s_page.drv.state == CAN_PORT_STATE_RUNNING);

    /*
     * arm_block reports the abort text once a run has ended, matching the
     * pre-split behaviour where gi_inh_abort() wrote the same string into
     * both fields. Cleared together on the next arm.
     */
    const char *block = (st->inh.abort_reason != GI_ABORT_NONE)
                        ? gi_abort_name(st->inh.abort_reason)
                        : gi_block_name(st->inh.arm_block);

    int n = snprintf(buf, buflen,
                     "{\"worker_answered\":true,"
                     "\"mode\":%d,\"offset_us\":%lu,\"probe_id\":\"0x%03X\","
                     "\"tx_ok\":%lu,\"tx_fail\":%lu,\"other_frames\":%lu,"
                     "\"ctr_ok\":%lu,\"ctr_bad\":%lu,"
                     "\"bus_on\":%s,\"bus_ours\":%s,\"rx_errors\":%lu,"
                     "\"disabled\":%s,\"disable_reason\":\"%s\",\"soc_x100\":%lu,"
                     "\"hold\":%d,"
                     "\"shutdown_suppressed\":%s,"
                     "\"inhibit_live\":%s,\"arm_block\":\"%s\","
                     "\"abort_reason\":\"%s\",\"abort_latched\":%s,"
                     "\"key_on\":%s,\"key_fresh\":%s,\"gene_rpm\":%ld,"
                     "\"vcm_torque\":%ld,\"vcm_fault\":%u,"
                     "\"tx_queued_behind\":%lu,\"would_tx\":%lu,"
                     "\"emit_refused\":%lu,\"self_off\":\"%s\","
                     "\"soc_valid\":%s,\"soc_since_valid\":%s,"
                     "\"mainc_stat\":%u,\"soc_fresh\":%s,"
                     "\"contactor_fresh\":%s,\"cmd_fresh\":%s,"
                     "\"fault_fresh\":%s,\"shift_fresh\":%s,"
                     "\"failcount_fresh\":%s,\"fail_count\":%d,"
                     "\"fb_fresh\":%s,\"rpm_fresh\":%s,"
                     "\"fb_ever\":%s,\"rpm_ever\":%s,",
                     (int)st->mode, (unsigned long)st->offset_us, GI_PROBE_ID,
                     (unsigned long)st->ic.tx_ok, (unsigned long)st->ic.tx_fail,
                     (unsigned long)st->other_frames,
                     (unsigned long)st->ic.ctr_steps_ok,
                     (unsigned long)st->ic.ctr_steps_bad,
                     bus_on ? "true" : "false",
                     s_page.we_enabled_bus ? "true" : "false",
                     (unsigned long)st->rx_errors,
                     st->inh.disabled ? "true" : "false",
                     gi_disable_name(st->inh.disable_code),
                     (unsigned long)st->inh.soc_raw,
                     st->inh.hold ? 1 : 0,      /* spec 6.7 and 11, 0 or 1 */
                     st->inh.shutdown_suppressed ? "true" : "false",
                     st->inh.inhibit_live ? "true" : "false", block,
                     gi_abort_name(st->inh.abort_reason),
                     st->inh.abort_latched ? "true" : "false",
                     /*
                      * Reported apart rather than as one gi_key_on(): "the
                      * key is off" and "we have not heard 0x592" gate
                      * transmission identically and mean entirely different
                      * things, and a reader who cannot tell them apart will
                      * chase the wrong one.
                      */
                     st->sig.key_on ? "true" : "false",
                     gi_fresh(st, st->sig.have_key, st->sig.seen_key, t_now)
                         ? "true" : "false",
                     (long)st->sig.gene_rpm,
                     (long)st->sig.vcm_torque, (unsigned)st->sig.vcm_fault,
                     /*
                      * Spec 5 (review A4): inhibit frames queued behind
                      * something of ours that had not finished. The number the
                      * full-replay bench run exists to put a value on.
                      */
                     (unsigned long)st->ic.tx_queued_behind,
                     /*
                      * Spec 3.1: what PASSIVE counted where INHIBIT would have
                      * transmitted. Its own field, never folded into tx_ok --
                      * a dry run and a drive must not be able to look alike.
                      */
                     (unsigned long)st->ic.would_tx,
                     /* Tripwire; any non-zero value is a bug in the core. */
                     (unsigned long)st->ic.emit_refused,
                     /*
                      * Spec 11: an OFF the device imposed on itself names
                      * itself. Empty means OFF because someone asked, or not
                      * off at all.
                      */
                     gi_self_off_name(st->self_off),
                     /*
                      * Spec 11, spec 6.2: the SoC-valid marker, and the two
                      * freshness facts it is made of. Reported apart for the
                      * same reason key_on and key_fresh are: "the contactors
                      * have not closed" and "the BMS went quiet" both read as
                      * an invalid marker and are different problems.
                      */
                     st->inh.soc_valid ? "true" : "false",
                     st->inh.soc_since_valid ? "true" : "false",
                     (unsigned)st->sig.mainc_stat,
                     gi_fresh(st, st->sig.have_soc, st->sig.seen_soc, t_now)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_cont, st->sig.seen_cont, t_now)
                         ? "true" : "false",
                     /*
                      * Spec 11 (review B3): the freshness of each interlock
                      * signal, because since trip 5 every one of them can end
                      * a drive on its own and "which one went away" is the
                      * first question anyone reading this will have.
                      *
                      * fb_ever and rpm_ever go with them. A GENE signal reads
                      * not-fresh both before the inverter wakes and after it
                      * dies, and those are opposite situations -- the *_ever
                      * flags are what separate them, and they are the reason
                      * neither trip fires in the first case.
                      */
                     gi_fresh(st, st->sig.have_cmd, st->sig.seen_cmd, t_now)
                         ? "true" : "false",
                     gi_fresh_w(st, st->sig.have_fault, st->sig.seen_fault, t_now,
                                (int64_t)st->cfg.fault_fresh_us)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_shift, st->sig.seen_shift, t_now)
                         ? "true" : "false",
                     /*
                      * Spec 6.6 and gate condition 11 (Q96): 0x5A0's
                      * freshness, and its latest B5, the VCM's failed-start
                      * count; -1 until a frame long enough to carry B5.
                      */
                     gi_fresh_w(st, st->sig.have_failcount, st->sig.seen_failcount,
                                t_now, st->cfg.failcount_fresh_us)
                         ? "true" : "false",
                     st->sig.have_fail_count_val ? (int)st->sig.last_fail_count : -1,
                     gi_fresh(st, st->sig.have_fb, st->sig.seen_fb, t_now)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_rpm, st->sig.seen_rpm, t_now)
                         ? "true" : "false",
                     st->inh.fb_ever ? "true" : "false",
                     st->inh.rpm_ever ? "true" : "false");

    /*
     * CLAMP BEFORE ANYTHING ELSE IS APPENDED. snprintf returns what it WOULD have
     * written, so on a short buffer `n` above is larger than `buflen` -- and the
     * next snprintf would then get `buf + n` past the end and a negative size
     * that converts to a huge size_t. That is a heap overflow, not a truncation,
     * and it is what case 20 of the shim suite caught when these two fields were
     * first appended here.
     */
    n = gi_clamp(n, buflen);

    /*
     * Spec 5.2 item 5 / section 10: the same skip counts the 0x7F9 page carries,
     * from the CORE. The scheduler's own `sched.skipped_withdrawn` and
     * `sched.skipped_late` are below, and the two are derived along different
     * paths -- the core's from one gi_on_inhibit_skip() per skip, the
     * scheduler's from its own counters. They must agree, and a bench check that
     * they do is worth more than either number alone.
     *
     * `snapshot_us` is the worker's time to make the copy, measured (spec 11).
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"skips_withdrawn\":%lu,\"skips_late\":%lu,",
                     (unsigned long)st->ic.skips_withdrawn,
                     (unsigned long)st->ic.skips_late), buflen);
    n = gi_clamp(n + page_own_json(t_now, buf + n, buflen - n), buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
#if GI_FORCE_INHIBIT
    /* Spec 11 and 6.5: the forceinh build reports its flag, from the snapshot. */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "\"force_inhibit\":%d,",
                              st->inh.force_inhibit ? 1 : 0), buflen);
#endif

    /*
     * SPEC 11, "TRIP 6's ERROR HISTORY IS REPORTED" (user, 2026-10-12). From
     * the snapshot copy, at the reading's time, through the trip's own test.
     *
     * The reason this exists: on 2026-10-10 a re-arm latched trip 6 with the
     * controller's bus_error reading 0, and nothing on the page showed the
     * history the trip had acted on, so every answer about it was inference.
     *
     * err_age_ms is null rather than 0 when nothing has been recorded since
     * key-on, because 0 would read as "an error frame just now", which is the
     * opposite.
     */
    {
        /* Taken with the copy, at t_now: page_fill(). */
        const gi_err_view_t ev6 = s_page.err;

        n = gi_clamp(n + snprintf(buf + n, buflen - n,
                         "\"err_n\":%lu,\"err_burst\":%s,\"err_age_ms\":",
                         (unsigned long)ev6.n,
                         ev6.burst ? "true" : "false"), buflen);
        if (ev6.have_newest)
        {
            n = gi_clamp(n + snprintf(buf + n, buflen - n, "%llu,",
                             (unsigned long long)((t_now - ev6.newest_us)
                                                  / 1000)), buflen);
        }
        else
        {
            n = gi_clamp(n + snprintf(buf + n, buflen - n, "null,"), buflen);
        }
    }

    /*
     * SPEC 3.2 + 11, "REFUSED TRANSMITS ARE COUNTED" (user, 2026-10-12). Since
     * boot, and from the snapshot like everything else. 3.2 used to say a
     * refusal was logged, which recorded nothing: every log is muted after
     * boot on a truck unit.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"refused_slcan\":%lu,\"refused_can_send\":%lu,",
                     (unsigned long)s_page.refused_slcan,
                     (unsigned long)s_page.refused_can_send), buflen);
    /*
     * SPEC 8.1: who holds the bus, and the teardowns by another caller since
     * boot (rows 9 and 13). Why the worker last switched itself off is
     * `self_off`, above.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"worker\":\"%s\",\"bus_violations\":%lu,",
                     worker_state_name(s_page.wstate),
                     (unsigned long)s_page.violations), buflen);
    for (int i = 0; i < GM_N; i++)      /* the modules' own objects (spec 3.4) */
    {
        if (GM_LIST[i].status_json != NULL)
        {
            n = gi_clamp(n + GM_LIST[i].status_json(st, t_now, buf + n,
                                                    (size_t)(buflen - n)), buflen);
            n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
        }
    }

    n = gi_clamp(n + hist_json(&st->ic.rx_gap, "rx_gap", buf + n, buflen - n),
                 buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + hist_json(&st->ic.response, "response", buf + n, buflen - n),
                 buflen);
    /* Spec 11's `decide` (user, 2026-12-12, Q68): the same fields and edges. */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + hist_json(&st->ic.decide, "decide", buf + n, buflen - n),
                 buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ",\"bucket_edges_us\":["),
                 buflen);
    for (int i = 0; i < GI_NBUCKETS - 1; i++)
    {
        n = gi_clamp(n + snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                                  (unsigned long)gi_bucket_us[i]), buflen);
    }
    /*
     * THAT CLOSING BRACE IS THE STATUS OBJECT'S, not the array's -- the "]"
     * closes bucket_edges and the "}" closes the whole page. The first
     * version of this appended the rxq object AFTER it, producing a valid
     * document followed by a stray fragment. json.loads called that "Extra
     * data", which reads like a transport problem rather than a missing
     * brace. Anything added here goes BEFORE the brace.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ",\"inf\"]"), buflen);
    n = gi_clamp(n + drv_json(&s_page.drv, &s_page.drv_at, s_page.drv_ok,
                              buf + n, buflen - n), buflen);
    /*
     * The transmit scheduler's counters (spec 5.2 item 6, section 11): per class
     * queued/sent/aborted/requeued/dropped/refused and the two waits, plus the
     * skips, the aborts and how hard they were, and the two on-time counts --
     * `ontime` and `ontime_unverified`, WHICH ARE NEVER SUMMED. Since
     * 2026-11-23 (spec 7 trip 7, section 11) `ontime_unverified` is "on time,
     * with frames waiting": frames were in the receive queue at the completion,
     * and none of them was the VCM's next 0x051. The name is kept.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + gs_json(&s_page.sched, buf + n, buflen - n), buflen);
#if GI_INSTRUMENT_RXQ
    n = gi_clamp(n + rxq_json(s_page.drv.rx_queue_len, s_page.rxq_samples,
                              s_page.rxq_max, s_page.rxq_ge, buf + n,
                              buflen - n), buflen);
#else
    n = gi_clamp(n + rxq_json(0, 0, 0, NULL, buf + n, buflen - n), buflen);
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    /*
     * SPEC 12.4's test build for an abort in the arbitration field (user,
     * 2026-12-30, Q199): twai_port T23's three figures, by T23's own names,
     * from the worker's copy. All are since the boot; free_max_us is a
     * maximum, so it cannot be differenced over a run. This page alone has
     * them, and only in the abortarb and pro_abortarb images.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     ",\"twai_port\":{\"aborts_in_arbitration\":%lu,"
                     "\"waits_ran_out\":%lu,\"free_max_us\":%lu}",
                     (unsigned long)s_page.arb.aborts_in_arbitration,
                     (unsigned long)s_page.arb.waits_ran_out,
                     (unsigned long)s_page.arb.free_max_us), buflen);
#endif
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "}\n"), buflen);

    /*
     * The CONTENT length, never the buffer length: a caller that hands `n` to
     * httpd_resp_send() must not be told to read the terminator or past it.
     */
    return (buflen > 0 && n >= buflen) ? buflen - 1 : n;
}

/* ------------------------------------------------------------------ init -- */

void page_init(void)
{
    /* Spec 11: read once at boot, not once per page. See reset_reason_name(). */
    s_reset_reason = esp_reset_reason();

    /*
     * Spec 11, boot_sha256: no attempt yet. Only the flags; the hash is made
     * at the first page request (boot_sha256_once()), not here. Reset for the
     * same reason as the four above.
     */
    s_boot_sha_read = false;
    s_boot_sha_ok   = false;

    /*
     * SPEC 11, the status page's copier, once: the host suite calls this
     * function once per case. A boot without the heap for it still runs the
     * inhibitor, and its pages say that the worker did not answer.
     */
    if (s_page_copy == NULL)
    {
        const state_copy_config_t pc = {
            .size = GI_PAGE_COPY_BYTES,
            .fill = page_fill,
            .wake = page_wake,
            .ctx  = NULL,
        };
        if (state_copy_create(&pc, &s_page_copy) != ESP_OK)
        {
            s_page_copy = NULL;
            ESP_LOGE(TAG, "no status page copy: the page will not show the worker");
        }
    }
}

void page_serve(void)
{
    if (s_page_copy != NULL)
    {
        (void)state_copy_serve(s_page_copy);
    }
}
