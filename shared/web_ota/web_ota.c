/*
 * This file is part of the WiCAN project.
 *
 * Copyright (C) 2022  Meatpi Electronics.
 * Written by Ali Slim <ali@meatpi.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

/*
 * vtrux/web_ota's HTTP server, OTA upload and reboot endpoint (shared/web_ota
 * SPEC.md N5 to N8). Moved from vtrux/wican's config_server.c (N2): the
 * server's start and configuration from config_server_init() and
 * config_server_restart(), the upload handler (upload_post_handler(),
 * upload_post_body(), multipart_start_read()), the reboot handler and the
 * 2 s restart timer. The changes are N5's (the hooks and the worked-out
 * handler table, the HTTP health bit after every handler), N6's (the gate is
 * the project's, and this file calls no CAN function) and N9's (the core).
 * N15's restart gate, for the interposer, is asked before N7's and N8's
 * restarts; without it they are unchanged.
 */

#include <string.h>
#include <sys/param.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/timers.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_vfs.h"
#include "esp_ota_ops.h"
#include "esp_http_server.h"
#include "web_ota.h"
#include "ota_health.h"

#define TAG __func__

/* Max length a file path can have: stock's ESP_VFS_PATH_MAX plus
 * CONFIG_SPIFFS_OBJ_NAME_LEN, 32 in every stock build. Only the upload's
 * own URI is ever put in it. */
#define FILE_PATH_MAX (ESP_VFS_PATH_MAX + 32)
/* Scratch buffer size */
#define SCRATCH_BUFSIZE  4096
/*
 * Bounded retry so a vanished client cannot pin the httpd worker: the upload
 * is dropped on the 4th receive timeout in a row, of the server's 5 s each,
 * so about 20 s with no byte received (shared/wican SPEC W13, N7).
 */
#define OTA_RECV_MAX_TIMEOUTS  4

/* The largest body the upload takes: 2,000 KiB, stated as applied in this
 * comment and in the 400 reply (SPEC N11 item 3; both said "200KB"). */
#define MAX_FILE_SIZE   (2000*1024)
#define MAX_FILE_SIZE_STR "2000 KiB"

struct file_server_data {
    /* Base path of file storage */
    char base_path[ESP_VFS_PATH_MAX + 1];

    /* Scratch buffer for temporary storage during file transfer */
    char scratch[SCRATCH_BUFSIZE];
};

static httpd_handle_t server = NULL;
static TimerHandle_t xrestartTimer;
static httpd_config_t config = HTTPD_DEFAULT_CONFIG();

/* The core for the component's tasks (N9); no affinity by default. */
static BaseType_t s_core = tskNO_AFFINITY;

/* The project's hooks (N5), in the order registered, and its gate (N6). */
static struct
{
    web_ota_uri_hook_t hook;
    size_t count;
} s_hooks[WEB_OTA_MAX_HOOKS];
static size_t s_hook_n;
static bool s_started;
static web_ota_gate_t s_gate;

/*
 * The restart gate (N15), and what the timer restarts for. With the gate,
 * the higher cause pending is the one asked at the moment: a new image over
 * a reboot request over a project's own restart. The new image's partition
 * waits here for "go ahead" at that moment.
 */
static web_ota_restart_gate_t s_rgate;
typedef enum
{
    PENDING_NONE,
    PENDING_PROJECT,        /* web_ota_restart_later(): not gated */
    PENDING_REBOOT,         /* N8 */
    PENDING_IMAGE,          /* N7 */
} restart_pending_t;
static restart_pending_t s_pending;
static const esp_partition_t *s_pending_image;

/* The task that asks the gate at the moment and restarts (N15). The boot
 * partition is set on it, which verifies the image: more stack than the
 * timer task has in a gen-inhibit build (2048). */
#define RESTART_TASK_STACK  4096
#define RESTART_TASK_PRIO   5

void web_ota_set_core(BaseType_t core)
{
    s_core = core;
}

BaseType_t web_ota_core(void)
{
    return s_core;
}

esp_err_t web_ota_register_uris(web_ota_uri_hook_t hook, size_t count)
{
    if (hook == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_started)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (s_hook_n >= WEB_OTA_MAX_HOOKS)
    {
        return ESP_ERR_NO_MEM;
    }
    s_hooks[s_hook_n].hook = hook;
    s_hooks[s_hook_n].count = count;
    s_hook_n++;
    return ESP_OK;
}

esp_err_t web_ota_register_gate(const web_ota_gate_t *gate)
{
    if (s_started)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (gate != NULL)
    {
        s_gate = *gate;
    }
    else
    {
        memset(&s_gate, 0, sizeof(s_gate));
    }
    return ESP_OK;
}

esp_err_t web_ota_register_restart_gate(const web_ota_restart_gate_t *gate)
{
    if (s_started)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (gate != NULL)
    {
        s_rgate = *gate;
    }
    else
    {
        memset(&s_rgate, 0, sizeof(s_rgate));
    }
    return ESP_OK;
}

static const char *restart_refused_body(void)
{
    return (s_rgate.refused_body != NULL)
        ? s_rgate.refused_body
        : "restart refused; nothing restarts";
}

static web_ota_answer_t gate_begin(void)
{
    return (s_gate.ota_begin != NULL) ? s_gate.ota_begin() : WEB_OTA_GO;
}

static void gate_failed(void)
{
    if (s_gate.ota_failed != NULL)
    {
        s_gate.ota_failed();
    }
}

static const char *gate_refused_body(void)
{
    return (s_gate.refused_body != NULL) ? s_gate.refused_body : "OTA refused";
}

static const char *gate_no_answer_body(void)
{
    return (s_gate.no_answer_body != NULL)
        ? s_gate.no_answer_body
        : "the OTA gate did not answer; nothing touched";
}

/*
 * THE RESTART (N7, N8). One timer, 2 s, for every restart this component
 * schedules. Without a restart gate it restarts as it always did. With one
 * (N15), the moment's answer is asked here, in this one place, for N7's and
 * N8's restarts.
 */

/* Refused at the moment, or could not be carried out: nothing restarts. A
 * new image's update is told through the upload gate's ota_failed(). Only
 * the cause that was asked is cleared. */
static void restart_refused(restart_pending_t asked)
{
    if (s_pending != asked)
    {
        return;
    }
    if (asked == PENDING_IMAGE)
    {
        gate_failed();
    }
    s_pending = PENDING_NONE;
    s_pending_image = NULL;
}

static void restart_now_task(void *arg)
{
    (void)arg;
    const restart_pending_t asked = s_pending;
    const web_ota_restart_cause_t cause =
        (asked == PENDING_IMAGE) ? WEB_OTA_RESTART_IMAGE : WEB_OTA_RESTART_REBOOT;
    if (s_rgate.restart(cause, WEB_OTA_RESTART_NOW) != WEB_OTA_GO)
    {
        ESP_LOGW(TAG, "restart refused at the moment (cause %d); nothing restarts", (int)cause);
        restart_refused(asked);
    }
    else
    {
        esp_err_t err = ESP_OK;
        if (asked == PENDING_IMAGE)
        {
            /* N15: the boot partition only after "go ahead" at the moment. */
            err = esp_ota_set_boot_partition(s_pending_image);
        }
        if (err != ESP_OK)
        {
            ESP_LOGE(TAG, "esp_ota_set_boot_partition failed (%s); nothing restarts",
                     esp_err_to_name(err));
            restart_refused(asked);
        }
        else
        {
            esp_restart();
        }
    }
    vTaskDelete(NULL);
}

static void vrestartTimerCallback( TimerHandle_t xTimer )
{
    if (s_rgate.restart == NULL || s_pending == PENDING_PROJECT)
    {
//	    vTaskDelay(1000 / portTICK_PERIOD_MS);
        esp_restart();
        return;
    }
    /* The timer reloads itself; with the gate it fires once per request. */
    xTimerStop(xrestartTimer, 0);
    if (s_pending == PENDING_NONE)
    {
        return;
    }
    if (xTaskCreatePinnedToCore(restart_now_task, "web_ota_rst", RESTART_TASK_STACK, NULL,
                                RESTART_TASK_PRIO, NULL, s_core) != pdPASS)
    {
        ESP_LOGE(TAG, "restart task not started; nothing restarts");
        restart_refused(s_pending);
    }
}

static void restart_schedule(restart_pending_t cause)
{
    if (cause > s_pending)
    {
        s_pending = cause;
    }
	xTimerStart( xrestartTimer, 0 );
}

void web_ota_restart_later(void)
{
    restart_schedule(PENDING_PROJECT);
}

/* Copies the full path into destination buffer and returns
 * pointer to path (skipping the preceding base path) */
static const char* get_path_from_uri(char *dest, const char *base_path, const char *uri, size_t destsize)
{
    const size_t base_pathlen = strlen(base_path);
    size_t pathlen = strlen(uri);

    const char *quest = strchr(uri, '?');
    if (quest) {
        pathlen = MIN(pathlen, quest - uri);
    }
    const char *hash = strchr(uri, '#');
    if (hash) {
        pathlen = MIN(pathlen, hash - uri);
    }

    if (base_pathlen + pathlen + 1 > destsize) {
        /* Full path string won't fit into destination buffer */
        return NULL;
    }

    /* Construct full path (base + path) */
    strcpy(dest, base_path);
    strlcpy(dest + base_pathlen, uri, pathlen + 1);

    /* Return pointer to path, skipping the base */
    return dest + base_pathlen;
}

static esp_err_t system_reboot_handler(httpd_req_t *req)
{
	/*
	 * THIS ENDPOINT SAVES NOTHING. It shared its reply with the config-saving
	 * endpoints, which is where "Configuration saved!" came from; the device's
	 * configuration was captured before and after a call and was unchanged.
	 *
	 * The reply also does NOT mean the device rebooted. It is sent here, and
	 * only then does web_ota_restart_later() below schedule esp_restart() onto
	 * a software timer that fires 2 s later. So a reboot that never happens
	 * looks exactly like one that does, from the client's side -- which is how
	 * a reboot fault was once recorded against a cause it did not have. The
	 * wording now says what was actually promised: the reboot was scheduled,
	 * not performed.
	 */
	/* N15: a project's restart gate is asked first; refused, nothing restarts. */
	if (s_rgate.restart != NULL
	    && s_rgate.restart(WEB_OTA_RESTART_REBOOT, WEB_OTA_RESTART_REQUESTED) != WEB_OTA_GO)
	{
		ESP_LOGW(TAG, "reboot refused by the restart gate");
		httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, restart_refused_body());
		return ESP_OK;
	}

	const char *resp_str = "Reboot scheduled (2 s); no configuration was saved.";
    httpd_resp_send(req, resp_str, HTTPD_RESP_USE_STRLEN);

	ESP_LOGI(TAG, "reboot");
	restart_schedule(PENDING_REBOOT);
    // esp_restart();
    return ESP_OK;
}

/* Handler to upload a file onto the server */
static esp_err_t upload_post_body(httpd_req_t *req, bool *succeeded);

static esp_err_t upload_post_handler(httpd_req_t *req)
{
    /*
     * THE PROJECT DECIDES WHETHER AN OTA MAY GO AHEAD (N6). Its gate is asked
     * before the upload touches anything, and a project that must take a bus
     * down first does it there: vtrux/wican's gate asks its bus owner and, on
     * "go ahead", calls can_disable(), in the order this handler did before
     * the move (shared/wican W5). Gen-inhibit's bus owner is its worker: from
     * IDLE it hands the bus over, armed it refuses (its spec 9.3, 8.1 rows 4,
     * 8 and 11).
     */
    const web_ota_answer_t ob = gate_begin();
    if(ob == WEB_OTA_REFUSED)
    {
        ESP_LOGE(TAG, "OTA refused by the gate");
        /* IDF's httpd_err_code_t has no 409, so 403 carries the refusal. */
        httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, gate_refused_body());
        /*
         * ESP_OK, so the server reads off the image body after the 403 instead
         * of closing on it, which lost the reply to a RST. Nothing has been
         * touched yet, so the device carries on exactly as it was. The cost is
         * the httpd task reading the rest of the image and discarding it.
         */
        return ESP_OK;
    }
    if(ob != WEB_OTA_GO)
    {
        /* The gate did not answer; nothing touched. */
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            gate_no_answer_body());
        return ESP_OK;
    }

    /*
     * Every exit but the one that ends in the restart tells the gate
     * (ota_failed(), N6). One wrapper rather than a call at each of the
     * body's error returns, so an exit added later cannot forget it.
     */
    bool succeeded = false;
    const esp_err_t r = upload_post_body(req, &succeeded);
    if(!succeeded)
    {
        gate_failed();
    }
    return r;
}

/*
 * SPEC W16: the multipart start of an upload, read within what was received.
 *
 * Both upload handlers found the start on their first chunk with
 * memchr(start, '\n', 200), used unchecked, then scanned for "Type:" byte by
 * byte with no bound, then memchr'd 200 bytes again: a malformed start read
 * past the bytes received. A first recv can also be short of the whole start,
 * since httpd_req_recv() returns what the socket holds.
 *
 * The layout is stock's: the boundary line ends at the first '\n'; the header
 * is the first "Type:" after it, and its line ends at the next '\n'; the
 * blank line is the "\r\n" that follows; the data starts after that. The
 * results are web_ota.h's.
 */
static const char *mp_find(const char *from, const char *end, const char *pat, size_t n)
{
    for (const char *p = from; end - p >= (ptrdiff_t)n; p++)
    {
        if (memcmp(p, pat, n) == 0)
        {
            return p;
        }
    }
    return NULL;
}

web_ota_mp_start_t web_ota_multipart_start_read(httpd_req_t *req, char *buf, size_t cap,
                                                int max_timeouts, int *timeouts,
                                                size_t *filled, size_t *data_off,
                                                size_t *trailer)
{
    const size_t body = req->content_len;
    size_t have = 0;

    for (;;)
    {
        /* Look for the start in the bytes received so far. */
        const char *end = buf + have;
        const char *nl1 = memchr(buf, '\n', have);
        const char *type = nl1 ? mp_find(nl1, end, "Type:", 5) : NULL;
        const char *nl2 = type ? memchr(type, '\n', end - type) : NULL;
        if (nl2 && end - nl2 >= 3)
        {
            if (nl2[1] != '\r' || nl2[2] != '\n')
            {
                return WEB_OTA_MP_START_MALFORMED;  /* no blank line after the header */
            }
            *filled = have;
            *data_off = (nl2 + 3) - buf;
            *trailer = (nl1 + 1 - buf) + 4;
            return WEB_OTA_MP_START_OK;
        }

        if (have >= cap || have >= body)
        {
            return WEB_OTA_MP_START_MALFORMED;      /* buffer full, or the body ended */
        }

        const size_t want = MIN(body - have, cap - have);
        const int got = httpd_req_recv(req, buf + have, want);
        if (got <= 0)
        {
            if (got == HTTPD_SOCK_ERR_TIMEOUT)
            {
                if (max_timeouts > 0 && ++*timeouts >= max_timeouts)
                {
                    return WEB_OTA_MP_START_STALLED;
                }
                continue;
            }
            return WEB_OTA_MP_START_RECV_FAILED;
        }
        *timeouts = 0;
        have += got;
    }
}

static esp_err_t upload_post_body(httpd_req_t *req, bool *succeeded)
{
    char filepath[FILE_PATH_MAX];
    uint32_t total_size = 0;

    /* Skip leading "/upload" from URI to get filename */
    /* Note sizeof() counts NULL termination hence the -1 */
    const char *filename = get_path_from_uri(filepath, ((struct file_server_data *)req->user_ctx)->base_path,
                                             req->uri + sizeof("/upload") - 1, sizeof(filepath));
    if (!filename) {
        /* Respond with 500 Internal Server Error */
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Filename too long");
        return ESP_FAIL;
    }

    /* Filename cannot have a trailing '/' */
    if (filename[strlen(filename) - 1] == '/') {
        ESP_LOGE(TAG, "Invalid filename : %s", filename);
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Invalid filename");
        return ESP_FAIL;
    }

    /* File cannot be larger than a limit */
    if (req->content_len > MAX_FILE_SIZE)
    {
        ESP_LOGE(TAG, "File too large : %d bytes", req->content_len);
        /* Respond with 400 Bad Request */
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            "File size must be less than "
                            MAX_FILE_SIZE_STR "!");
        /* Return failure to close underlying connection else the
         * incoming file content will keep the socket busy */
        return ESP_FAIL;
    }

    ESP_LOGI(TAG, "Receiving file : %s...", filename);

    /* Retrieve the pointer to scratch buffer for temporary storage */
    char *buf = ((struct file_server_data *)req->user_ctx)->scratch;
    int received = 0;

    /* Content length of the request gives
     * the size of the file being uploaded */
    int remaining = req->content_len;

    ///
    esp_err_t err;
    /* update handle : set by esp_ota_begin(), must be freed via esp_ota_end() */
    esp_ota_handle_t update_handle = 0 ;
    const esp_partition_t *update_partition = NULL;

    ESP_LOGI(TAG, "Starting OTA");

    const esp_partition_t *configured = esp_ota_get_boot_partition();
    const esp_partition_t *running = esp_ota_get_running_partition();

    if (configured != running) {
        ESP_LOGW(TAG, "Configured OTA boot partition at offset 0x%08lx, but running from offset 0x%08lx",
                 configured->address, running->address);
        ESP_LOGW(TAG, "(This can happen if either the OTA boot data or preferred boot image become corrupted somehow.)");
    }
    ESP_LOGI(TAG, "Running partition type %d subtype %d (offset 0x%08lx)",
             running->type, running->subtype, running->address);

    update_partition = esp_ota_get_next_update_partition(NULL);
    if (update_partition == NULL)
    {
        /*
         * SPEC N11 item 2: with no update partition the upload answers 500
         * and writes nothing. It was an assert(), which stopped the chip.
         * Nothing has been started, so this exit ends no session.
         */
        ESP_LOGE(TAG, "no OTA update partition");
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "no OTA update partition");
        return ESP_FAIL;
    }
    ESP_LOGI(TAG, "Writing to partition subtype %d at offset 0x%lx",
             update_partition->subtype, update_partition->address);
    /*
     * SPEC W14: sequential-write mode erases each block as the write reaches
     * it. OTA_SIZE_UNKNOWN erased the whole slot here, before the first byte
     * of the body was read.
     *
     * SPEC W12: from here on, every exit but the restart into the new image
     * ends the session, with esp_ota_abort() or esp_ota_end().
     */
    err = esp_ota_begin(update_partition, OTA_WITH_SEQUENTIAL_WRITES, &update_handle);
    if (err != ESP_OK)
    {
        ESP_LOGE(TAG, "esp_ota_begin failed (%s)", esp_err_to_name(err));
        /*
         * SPEC N11 item 1: esp_ota_begin() can fail after it has made its
         * update record and given its handle (ESP-IDF v5.4.2: a failed erase
         * of a sized start), so a refused start ends that record too and
         * leaks nothing. The handle is still 0 if none was given; ESP-IDF's
         * handles start at 1.
         */
        if (update_handle != 0)
        {
            esp_ota_abort(update_handle);
        }
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "esp_ota_begin failed");
        return ESP_FAIL;
    }

	uint8_t count = 0;
	char *scratch = buf;      /* fixed recv target; `buf` is the write offset */
	int timeouts = 0;

    /*
     * SPEC W16: the multipart start is read within what was received, before
     * the loop. A malformed one is refused with 400, nothing written, and is
     * a failed exit under W12; a stall here is W13's, as in the loop.
     */
    size_t filled = 0, data_off = 0, trailer = 0;
    switch (web_ota_multipart_start_read(req, scratch, SCRATCH_BUFSIZE, OTA_RECV_MAX_TIMEOUTS,
                                         &timeouts, &filled, &data_off, &trailer))
    {
    case WEB_OTA_MP_START_OK:
        break;
    case WEB_OTA_MP_START_MALFORMED:
        ESP_LOGE(TAG, "OTA refused: malformed multipart start");
        esp_ota_abort(update_handle);
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "malformed multipart start");
        return ESP_FAIL;
    case WEB_OTA_MP_START_STALLED:
        ESP_LOGE(TAG, "OTA aborted: %d consecutive recv timeouts", timeouts);
        esp_ota_abort(update_handle);
        httpd_resp_send_err(req, HTTPD_408_REQ_TIMEOUT, "upload stalled");
        return ESP_FAIL;
    default:
        ESP_LOGE(TAG, "File reception failed!");
        esp_ota_abort(update_handle);
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Failed to receive file");
        return ESP_FAIL;
    }
    remaining -= (int)(trailer + data_off); /* stock's arithmetic: ignore boundary at end of file */
    ESP_LOGI(TAG, "Real Remaining size : %d", remaining);
    received = (int)(filled - data_off);    /* the data that came with the start */
    total_size += received;
    if (received && (ESP_OK != esp_ota_write(update_handle, (const void *)(scratch + data_off), received)))
    {
        ESP_LOGE(TAG, "File write failed!");
        esp_ota_abort(update_handle);
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Failed to write file to storage");
        return ESP_FAIL;
    }
    remaining -= received;

    while (remaining > 0)
    {
//        ESP_LOGI(TAG, "Remaining size : %d", remaining);
        /* Receive the file part by part into a buffer */
        /*
         * BUGFIX: read into the START of scratch every time. The original code
         * advanced `buf` past the multipart preamble on the first chunk and
         * never restored it, so every later recv wrote up to SCRATCH_BUFSIZE
         * bytes at scratch+~160 -- i.e. ~160 bytes past the end of a 4096-byte
         * buffer that is the last member of a file-scope static. Whether that
         * mattered depended on .bss layout, which is why stock survived it and
         * a build with extra statics did not.
         */
        if ((received = httpd_req_recv(req, scratch, MIN(remaining, SCRATCH_BUFSIZE))) <= 0)
        {
            if (received == HTTPD_SOCK_ERR_TIMEOUT)
            {
                /*
                 * BUGFIX: the original retried forever, so a client that
                 * vanished mid-upload pinned the single httpd worker
                 * permanently -- the web UI, and therefore the only recovery
                 * channel on a WiCAN OBD, stayed dead until a power cycle.
                 * SPEC W13: dropped on the OTA_RECV_MAX_TIMEOUTS-th in a row,
                 * a failed exit under W12.
                 */
                if (++timeouts >= OTA_RECV_MAX_TIMEOUTS)
                {
                    ESP_LOGE(TAG, "OTA aborted: %d consecutive recv timeouts", timeouts);
                    esp_ota_abort(update_handle);
                    httpd_resp_send_err(req, HTTPD_408_REQ_TIMEOUT, "upload stalled");
                    return ESP_FAIL;
                }
                continue;
            }


            ESP_LOGE(TAG, "File reception failed!");
            /*
             * SPEC W12: a reset or close mid-body ends the session too. It
             * returned without this, so each such upload leaked it.
             */
            esp_ota_abort(update_handle);
            /* Respond with 500 Internal Server Error */
            httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Failed to receive file");
            return ESP_FAIL;
        }

        timeouts = 0;

        /*
         * BUGFIX (second half): reset the WRITE pointer too, every iteration.
         *
         * Pinning the recv target to `scratch` stopped the overflow, but left
         * `buf` parked at scratch+preamble from the first chunk. Every later
         * chunk then wrote starting at scratch+preamble while claiming
         * `received` bytes -- dropping the first ~160 bytes of each chunk and
         * reading the same distance past the valid data. The upload ran to
         * completion and esp_ota_end() rejected the result, which is the good
         * outcome: a corrupt image refused rather than booted.
         *
         * Only the first chunk carries a preamble. Since SPEC W16 the start
         * is read before this loop, which writes from `scratch` itself; the
         * reset stays as the guard.
         */
        buf = scratch;

        total_size += received;
        /* Write buffer content to file on storage */
        if (received && (ESP_OK != esp_ota_write( update_handle, (const void *)buf, received)))
        {
            ESP_LOGE(TAG, "File write failed!");
            esp_ota_abort(update_handle);
            /* Respond with 500 Internal Server Error */
            httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Failed to write file to storage");
            return ESP_FAIL;
        }

        if(count < 3)
        {
        	count++;
        }
        /* Keep track of remaining size of
         * the file left to be uploaded */
        remaining -= received;
        vTaskDelay(5 / portTICK_PERIOD_MS);
    }

    /* Close file upon upload completion */
    ESP_LOGI(TAG, "File reception complete: %lu", total_size);

    /*
     * Drains the trailing multipart boundary. Read into `scratch`, not `buf`:
     * `buf` may still sit preamble-bytes into the buffer, and asking for a
     * full SCRATCH_BUFSIZE there is the original overflow all over again.
     */
    if ((received = httpd_req_recv(req, scratch, SCRATCH_BUFSIZE)) <= 0)
    {
        ESP_LOGE(TAG, "File reception failed!");
        esp_ota_abort(update_handle);
        /* Respond with 500 Internal Server Error */
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Failed to receive file");
        return ESP_FAIL;
     }

    err = esp_ota_end(update_handle);
    if (err != ESP_OK)
    {
        if (err == ESP_ERR_OTA_VALIDATE_FAILED)
        {
            ESP_LOGE(TAG, "Image validation failed, image is corrupted");
        }
        ESP_LOGE(TAG, "esp_ota_end failed (%s)!", esp_err_to_name(err));
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "esp_ota_end failed");
        return ESP_FAIL;
    }

    if (s_rgate.restart == NULL)
    {
        err = esp_ota_set_boot_partition(update_partition);
        if (err != ESP_OK)
        {
            ESP_LOGE(TAG, "esp_ota_set_boot_partition failed (%s)!", esp_err_to_name(err));
            httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "esp_ota_set_boot_partition failed");
            return ESP_FAIL;
        }
    }
    else
    {
        /*
         * N15: the project's restart gate is asked now, with the update
         * ended. Refused: 403, the boot partition is not set, the wrapper
         * calls ota_failed(), and nothing restarts. Go ahead: the boot
         * partition waits for "go ahead" at the moment of the restart.
         */
        if (s_rgate.restart(WEB_OTA_RESTART_IMAGE, WEB_OTA_RESTART_REQUESTED) != WEB_OTA_GO)
        {
            ESP_LOGW(TAG, "restart into the new image refused; boot partition not set");
            httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, restart_refused_body());
            return ESP_OK;  /* the body is all read */
        }
        s_pending_image = update_partition;
    }

    restart_schedule(PENDING_IMAGE);
    *succeeded = true;      /* the restart takes over (with a restart gate, ota_failed() comes from the moment if refused there) */

    /* Redirect onto root to see the updated file list */
    httpd_resp_set_status(req, "303 See Other");
    httpd_resp_set_hdr(req, "Location", "/");
#ifdef CONFIG_EXAMPLE_HTTPD_CONN_CLOSE_HEADER
    httpd_resp_set_hdr(req, "Connection", "close");
#endif
    httpd_resp_sendstr(req, "File uploaded successfully");
    return ESP_OK;
}

/* The upload's own scratch: the multipart buffer it reads into. It held the
 * stock file server's base path, which only shortened the name it logs. */
static struct file_server_data server_data = {.base_path = ""};

/* URI handler for uploading files to server */
static const httpd_uri_t file_upload = {
    .uri       = "/upload/ota.bin",   // Match all URIs of type /upload/path/to/file
    .method    = HTTP_POST,
    .handler   = upload_post_handler,
    .user_ctx  = &server_data    // Pass server data as context
};
static const httpd_uri_t system_reboot = {
    .uri       = "/system_reboot",   // Match all URIs of type /upload/path/to/file
    .method    = HTTP_POST,
    .handler   = system_reboot_handler,
    .user_ctx  = NULL    // Pass server data as context
};

/*
 * THE HANDLERS (N5): the component's own, then each hook in the order it was
 * registered. The OTA endpoint is live, the channel a device is recovered
 * through, and once every hook has returned the HTTP health bit is reported
 * (N10). Before the move the bit came after the project's hook and before
 * the reboot endpoint and the CAN-filter pages, the one change N13 allows.
 */
static void register_handlers(bool restart)
{
    httpd_register_uri_handler(server, &file_upload);
    httpd_register_uri_handler(server, &system_reboot);
    for (size_t i = 0; i < s_hook_n; i++)
    {
        s_hooks[i].hook(server, restart);
    }
    ota_health_report(OTA_HEALTH_HTTPD);
}

/* The table: the component's own handlers plus every registered count. */
static size_t handler_table_size(void)
{
    size_t n = WEB_OTA_OWN_HANDLERS;
    for (size_t i = 0; i < s_hook_n; i++)
    {
        n += s_hooks[i].count;
    }
    return n;
}

httpd_handle_t web_ota_server_start(void)
{
    if (server != NULL)
    {
        return server;
    }
    s_started = true;
    config.lru_purge_enable = true;

    xrestartTimer= xTimerCreate
                       ( /* Just a text name, not used by the RTOS
                         kernel. */
                         "Timer",
                         /* The timer period in ticks, must be
                         greater than 0. */
						 (2000 / portTICK_PERIOD_MS),
                         /* The timers will auto-reload themselves
                         when they expire. */
                         pdTRUE,
                         /* The ID is used to store a count of the
                         number of times the timer has expired, which
                         is initialised to 0. */
                         ( void * ) 0,
                         /* Each timer calls the same callback when
                         it expires. */
                         vrestartTimerCallback
                       );

    // Start the httpd server
	config.max_uri_handlers = handler_table_size();
	config.stack_size = 5120;
	config.core_id = s_core;
    ESP_LOGI(TAG, "Starting server on port: '%d', %u handlers",
             config.server_port, (unsigned)config.max_uri_handlers);
    if (httpd_start(&server, &config) == ESP_OK)
    {
        // Set URI handlers
        ESP_LOGI(TAG, "Registering URI handlers");
        register_handlers(false);
        return server;
    }

    ESP_LOGI(TAG, "Error starting server!");
    return NULL;
}

esp_err_t web_ota_server_restart(void)
{
    // Start the httpd server
    ESP_LOGI(TAG, "Starting server on port: '%d'", config.server_port);
    if (httpd_start(&server, &config) == ESP_OK)
    {
        // Set URI handlers
        ESP_LOGI(TAG, "Registering URI handlers");
        register_handlers(true);
        return ESP_OK;
    }

    ESP_LOGI(TAG, "Error starting server!");
    return ESP_FAIL;
}

void web_ota_server_stop(void)
{
    if (server)
    {
        ESP_LOGI(TAG, "Stopping webserver");
        httpd_stop(server);
        server = NULL;
    }
}

httpd_handle_t web_ota_server(void)
{
    return server;
}
