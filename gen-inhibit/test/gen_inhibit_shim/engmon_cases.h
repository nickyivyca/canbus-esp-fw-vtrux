/*
 * THE ENGINE MONITOR MODULE ON THE SHIM: its hook into the 0x051 intercept, the
 * bus it owns, and its requests (engine-monitor/SPEC.md M3, M7's last row, M8;
 * SPEC.md 1 goal 2, 8.1). What the module decides by itself is in
 * ../engine_monitor/.
 *
 * Included by shim_test.c in the build shim_test_engmon only, for its helpers.
 * That build has GI_ENGINE_MONITOR=1 and the WiCAN Pro's two cores.
 */
#include "gi_engmon_dev.h"      /* gen_inhibit_set_engmon() and its results */
#include "gi_sched.h"           /* case 21 */

/* ----------------------------------------------------- the truck's frames -- */

#define EC_FOLLOWS 99999

/* The powertrain bus as the module hears it: one frame of each ID in 10 ms. */
static struct
{
    int     rpm, road;
    uint8_t b0, key, b5, b7, ctr;
    uint8_t cmd_dlc;
    bool    quiet_cmd;
} ec;

static void ec_truck(void)
{
    ec.rpm = 1800;
    ec.road = 4500;
    ec.b0 = 0x0B;
    ec.key = 0x10;
    ec.b5 = ec.b7 = 0;
    ec.ctr = 0;
    ec.cmd_dlc = 6;
    ec.quiet_cmd = false;
}

static void ec_le16(uint8_t *d, int v)
{
    d[0] = (uint8_t)((unsigned)v & 0xFF);
    d[1] = (uint8_t)(((unsigned)v >> 8) & 0xFF);
}

/* The last 0x051 of the device that is on the wire, or NULL. */
static const ft_frame_t *ec_last_answer(void)
{
    for (int i = ft_wire_count() - 1; i >= 0; i--)
    {
        if (ft_wire(i)->id == 0x051)
        {
            return ft_wire(i);
        }
    }
    return NULL;
}

static int ec_idle_counts(void)
{
    return em_idle_line_mnm(ec.rpm) / 125 + 32768;
}

/* One 10 ms round. The generator makes what the last 0x051 on the bus asks. */
static void ec_round(void)
{
    uint8_t d[8];
    const bool run = json_has("\"run\":true");
    const ft_frame_t *a = run ? ec_last_answer() : NULL;
    const bool mine = a != NULL;
    /* Copied now: each feed() can grow the log, and move it. */
    const uint8_t lo = mine ? a->data[1] : 0, hi = mine ? a->data[2] : 0;

    memset(d, 0, 8); d[0] = ec.key;                              feed(0x592, d, 8, 1000);
    memset(d, 0, 8); d[7] = 0xC8;                                feed(0x617, d, 8, 1000);
    memset(d, 0, 8); ec_le16(&d[2], ec.road + 32767);            feed(0x5A2, d, 8, 1000);
    memset(d, 0, 8);                                             feed(0x63A, d, 8, 1000);
    memset(d, 0, 8); d[5] = ec.b5; d[7] = ec.b7;                 feed(0x63C, d, 8, 1000);
    memset(d, 0, 8); ec_le16(d, ec.rpm + 32767);                 feed(0x054, d, 8, 1000);
    memset(d, 0, 8);
    if (mine) { d[0] = lo; d[1] = hi; }
    else      { ec_le16(d, ec_idle_counts()); }
    feed(0x471, d, 8, 1000);
    if (!ec.quiet_cmd)
    {
        memset(d, 0, 8);
        d[0] = ec.b0;
        ec_le16(&d[1], ec_idle_counts());
        ec_le16(&d[3], 1000 + 32767);
        d[5] = (uint8_t)(ec.ctr++ & 0x0F);
        feed(0x051, d, ec.cmd_dlc, 3000);
    }
    else
    {
        ft_run(3000);
    }
}

static void ec_rounds(int n)
{
    while (n-- > 0)
    {
        ec_round();
    }
}

/*
 * The worker takes a request at the top of its loop, and on a quiet bus it is
 * in its receive for up to 200 ms: the engine speed is then old, and a run ends
 * (M4.2). A live bus has a frame for it in that time. This is that frame: it
 * waits in the queue while the request is posted.
 */
static void ec_live_bus(void)
{
    static const uint8_t none[8] = { 0 };
    ft_deliver(0x7FF, none, 8);
}

static esp_err_t ec_arm(int mode)
{
    ec_live_bus();
    return gen_inhibit_set_engmon(mode);
}

static esp_err_t ec_mode(gen_inhibit_mode_t mode, uint32_t offset_us)
{
    ec_live_bus();
    return gen_inhibit_set_mode(mode, offset_us);
}

static int ec_wire(void)
{
    return ft_wire_count_id(0x051);
}

/* The image's seven diag pages, in the order they go out (M8.3). */
static const uint32_t EC_PAGES[] = { 0x7FA, 0x7FB, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
#define EC_NPAGES ((int)(sizeof EC_PAGES / sizeof EC_PAGES[0]))

/* A frame's place among the pages, or -1. */
static int ec_page_of(uint32_t id)
{
    for (int i = 0; i < EC_NPAGES; i++)
    {
        if (EC_PAGES[i] == id)
        {
            return i;
        }
    }
    return -1;
}

/* Frames on the wire that are no answer and no diag page. */
static int ec_others(void)
{
    int n = ft_wire_count() - ec_wire();
    for (int i = 0; i < EC_NPAGES; i++)
    {
        n -= ft_wire_count_id(EC_PAGES[i]);
    }
    return n;
}

/* Armed with the inhibit OFF, and a run on. */
static void ec_running(int mode)
{
    ec_truck();
    CHECK(ec_arm(mode) == ESP_OK, "PRECONDITION: the arm was refused");
    ec_rounds(110);
    CHECK(json_has("\"run\":true"), "PRECONDITION: no run after 1.1 s: %s", stats());
}

static void ec_teardown(void)
{
    (void)ec_arm(EM_OFF);
    teardown();
}

/* ------------------------------------------------------------- the cases -- */

/* M3, M8.1, M8.4: with the inhibit OFF, from an arm to the disarm. */
static void case_em_alone(void)
{
    case_begin("engmon 1: armed with the inhibit off: the bus up, a run, its answers, the "
               "bus released (M3, M8.4)");
    setup();
    const int installs = ft_install_count();
    CHECK(!can_is_enabled() && !gen_inhibit_owns_bus(), "PRECONDITION: the bus is up");
    ec_truck();
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_OK, "the arm was refused");
    CHECK(ft_install_count() == installs + 1 && ft_installed_mode() == TWAI_MODE_NORMAL,
          "not one install in normal mode: %d installs, mode %d",
          ft_install_count() - installs, ft_installed_mode());
    CHECK(ft_installs_off_worker() == 0, "an install from outside the worker (spec 3)");
    CHECK(gen_inhibit_owns_bus(), "an armed module does not own the bus (8.1)");
    CHECK(json_has("\"worker\":\"armed\"") && json_has("\"mode\":0,")
          && json_has("\"mode\":\"until_passed\"") && json_has("\"bus_on\":true"),
          "the page after the arm: %s", stats());

    ec_rounds(95);
    CHECK(ec_wire() == 0 && ec_others() == 0, "%d answers and %d other frames went out before "
          "the run", ec_wire(), ec_others());
    CHECK(json_has("\"wait\":\"hold\""), "not waiting for the 1 s: %s", stats());
    ec_rounds(15);
    CHECK(json_has("\"run\":true"), "no run after 1.1 s: %s", stats());

    /* Every VCM frame gets one answer (spec 1 goal 1), and it is M3.2's. */
    const int before = ec_wire();
    ec_rounds(20);
    CHECK(ec_wire() - before == 20, "%d answers to 20 commands", ec_wire() - before);
    const ft_frame_t *a = ec_last_answer();
    CHECK(a != NULL && a->data[0] == 0x0B && a->data[3] == 0xE7 && a->data[4] == 0x83
          && a->data[5] == (ec.ctr & 0x0F),
          "the answer is %02X .. %02X %02X %02X, not the VCM's B0 and reference with its "
          "next counter", a ? a->data[0] : 0, a ? a->data[3] : 0, a ? a->data[4] : 0,
          a ? a->data[5] : 0);
    CHECK(a != NULL && (a->data[1] | (a->data[2] << 8)) == 32768,
          "at 1800 rpm the torque settles at zero, not %d counts",
          a ? (a->data[1] | (a->data[2] << 8)) - 32768 : 0);
    /* The last completion is seen on the worker's next pass. */
    CHECK((uint32_t)ec_wire() - json_need("\"tx_ok\":") <= 1, "tx_ok %u, %d on the wire",
          json_u32("\"tx_ok\":"), ec_wire());
    CHECK(ec_others() == 0, "%d frames that are no answer and no diag page", ec_others());

    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    CHECK(json_has("\"mode\":\"off\",\"off_reason\":\"request\"") && json_has("\"run\":false"),
          "the page after the disarm: %s", stats());
    const int after = ec_wire();
    ec_rounds(3);
    CHECK(!can_is_enabled() && !gen_inhibit_owns_bus() && json_has("\"worker\":\"idle\""),
          "the bus was not released: %s", stats());
    CHECK(ec_wire() == after, "an answer went out after the disarm");
    teardown();
    case_end();
}

/* M2, M2.7: a dry run. */
static void case_em_dry_run(void)
{
    case_begin("engmon 2: a dry run sends nothing, and the page shows its torque (M2)");
    setup();
    ec_running(EM_DRY_RUN);
    ec.rpm = 1500;
    ec_rounds(60);
    CHECK(json_has("\"run\":true") && !json_has("\"torque_nm\":0.000"),
          "no torque on the page: %s", stats());
    CHECK(ec_wire() == 0 && ec_others() == 0, "a dry run sent %d answers and %d other frames",
          ec_wire(), ec_others());
    CHECK(ft_wire_count_id(0x7FA) > 0, "a dry run sent no 0x7FA (M8.3)");
    CHECK(json_need("\"running_ms\":") == 0, "a dry run's time counts (M2.2)");
    ec_teardown();
    case_end();
}

/* A trip of the intercept: the module stops, latched; the inhibit is untouched. */
static void ec_tripped(const char *what, const char *reason)
{
    char want[160];

    snprintf(want, sizeof want, "\"trip\":\"intercept\",\"trip_intercept\":\"%s\"", reason);
    CHECK(json_has(want) && json_has("\"run\":false"), "%s: the page has no %s: %s", what,
          want, stats());
    CHECK(json_has("\"abort_latched\":false") && json_has("\"abort_reason\":\"\""),
          "%s: the inhibit latched the module's trip: %s", what, stats());
    const int sent = ec_wire();
    ec_rounds(130);
    CHECK(ec_wire() == sent, "%s: %d answers after the trip", what, ec_wire() - sent);
    CHECK(can_is_enabled() && json_has("\"mode\":\"until_passed\""),
          "%s: a trip is not a disarm (M7): %s", what, stats());
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_OK, "%s: the next arm", what);
    ec_rounds(110);
    CHECK(json_has("\"run\":true") && json_has("\"trip\":\"\""),
          "%s: a new arm did not run again: %s", what, stats());
}

/* M7's last row. */
static void case_em_intercept_trips(void)
{
    case_begin("engmon 3: the intercept's trips end the module's run (M7)");
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_refuse_id(0x051, 1);
    ec_round();
    ec_tripped("refused", "inhibit frame could not be queued");
    ec_teardown();

    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_fail_id(0x051, 1);
    ec_rounds(2);
    ec_tripped("failed", "transmit failed");
    ec_teardown();

    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_stall_id(0x051, 3);
    ec_rounds(2);
    CHECK(json_has("\"run\":true"), "two skips ended the run: %s", stats());
    ec_rounds(3);
    ec_tripped("skips", "3 inhibit frames skipped within 1 s");
    ec_teardown();

    setup();
    ec_running(EM_UNTIL_PASSED);
    ec.cmd_dlc = 5;
    const int sent = ec_wire();
    ec_round();
    CHECK(ec_wire() == sent, "a short frame was answered");
    ec.cmd_dlc = 6;
    ec_tripped("short", "0x051 arrived with DLC < 6 -- cannot build a reply");
    ec_teardown();
    case_end();
}

/* Trip 6, with the inhibit OFF: recorded while armed, judged in a run. */
static void case_em_error_rate(void)
{
    case_begin("engmon 4: the error-frame rate: in a run, and before its first answer (M7)");
    ft_set_bus_errors(0);
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_set_bus_errors(199);
    ec_rounds(3);
    CHECK(json_has("\"run\":true"), "199 error frames ended the run: %s", stats());
    ft_set_bus_errors(200);
    ec_rounds(3);
    CHECK(json_has("\"trip_intercept\":\"error-frame rate exceeded\""),
          "200 error frames did not: %s", stats());
    ec_teardown();
    ft_set_bus_errors(0);

    /* The burst falls while the module is armed with no run on. */
    setup();
    ec_truck();
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_OK, "the arm was refused");
    ec_rounds(20);
    ft_set_bus_errors(200);
    ec_rounds(20);
    CHECK(json_has("\"trip\":\"\""), "a trip with no run on: %s", stats());
    ec_rounds(80);
    CHECK(json_has("\"trip_intercept\":\"error-frame rate exceeded\""),
          "a run started into the burst: %s", stats());
    CHECK(ec_wire() == 0, "%d answers went out into the burst", ec_wire());
    ec_teardown();
    ft_set_bus_errors(0);

    /* RESPOND records no history of its own; an armed module still does. */
    setup();
    ec_running(EM_UNTIL_PASSED);
    CHECK(ec_mode(GEN_INHIBIT_RESPOND, 500) == ESP_OK, "RESPOND was refused");
    ec_rounds(3);
    ft_set_bus_errors(200);
    ec_rounds(3);
    CHECK(json_has("\"trip_intercept\":\"error-frame rate exceeded\""),
          "200 error frames in RESPOND did not end the run: %s", stats());
    ec_teardown();
    ft_set_bus_errors(0);

    /* The count starts again with each install, and that is no burst. */
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_set_bus_errors(5);
    ec_rounds(3);
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    ec_rounds(2);
    CHECK(!can_is_enabled(), "PRECONDITION: the bus is still up");
    ft_set_bus_errors(0);
    ec_running(EM_UNTIL_PASSED);
    CHECK(json_has("\"trip\":\"\"") && json_need("\"tx_ok\":") < 20,
          "the last arm's counts carried over: %s", stats());
    ec_teardown();
    case_end();
}

/* Spec 1 goal 2's backstop, in the intercept itself: the first answer to a
 * 0x051 is the only one, whichever user it is. */
static void case_em_one_answer(void)
{
    case_begin("engmon 17: the intercept refuses a second answer to one 0x051 (spec 1)");
    static const uint8_t mine[6] = { 0x0B, 0x10, 0x80, 0xE7, 0x83, 0x01 };
    gi_config_t cfg;
    gi_intercept_t ic;
    gi_emit_t out;

    gi_config_defaults(&cfg);
    memset(&ic, 0, sizeof ic);
    memset(&out, 0, sizeof out);
    /* The list of this image (gm_list.h): the module is 0, the inhibit 1. */
    CHECK(GM_N == 2 && GM_LIST[0].decide == gm_em_decide && GM_LIST[1].decide == gm_inh_decide,
          "the list's order");
    gi_ic_take(&ic, &cfg, 6, VCM, 1000);
    gi_ic_set_asking(&ic, 0);
    CHECK(gi_ic_answer_bytes(&ic, mine, 1000, &out) && out.n == 1, "the module's was refused");
    CHECK(!gi_ic_answer_bytes(&ic, mine, 1000, &out) && out.n == 1, "the module answered twice");
    gi_ic_set_asking(&ic, 1);
    CHECK(gi_ic_answer(&ic, GI_INHIBIT, GI_ANSWER_ZERO_TORQUE, 6, VCM, 1000, &out) == GI_ABORT_NONE
          && out.n == 1, "the inhibit answered after the module");
    CHECK(ic.emit_refused == 2 && gi_ic_owner(&ic) == 0 && out.f[0].owner == 0,
          "refused %u, owner %d", (unsigned)ic.emit_refused, gi_ic_owner(&ic));

    memset(&out, 0, sizeof out);
    gi_ic_take(&ic, &cfg, 6, VCM, 11000);
    (void)gi_ic_answer(&ic, GI_INHIBIT, GI_ANSWER_ZERO_TORQUE, 6, VCM, 11000, &out);
    CHECK(out.n == 1 && out.f[0].data[0] == 0x08, "the inhibit's was refused");
    gi_ic_set_asking(&ic, 0);
    CHECK(!gi_ic_answer_bytes(&ic, mine, 11000, &out) && out.n == 1,
          "the module answered after the inhibit");
    CHECK(gi_ic_owner(&ic) == 1 && out.f[0].owner == 1,
          "the inhibit's answer was taken for the module's");
    case_end();
}

/* A trip goes to the user whose answer it is about, also after the other. */
static void case_em_trips_apart(void)
{
    case_begin("engmon 18: after a run of the module the inhibit's trips are the inhibit's");
    setup();
    ec_running(EM_UNTIL_PASSED);
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    ec_rounds(2);
    go_live();
    CHECK(json_has("\"inhibit_live\":true"), "PRECONDITION: not live: %s", stats());
    uint8_t ctr = 0;
    ft_refuse_id(0x051, 1);
    keep_alive(60000, &ctr);
    CHECK(json_has("\"abort_latched\":true")
          && json_has("\"abort_reason\":\"inhibit frame could not be queued\""),
          "a refused inhibit frame did not latch the inhibit: %s", stats());
    CHECK(json_has("\"trip\":\"\""), "it went to the module: %s", stats());
    teardown();
    case_end();
}

/* Spec 5.2 item 5: the pending answer of a run that ends does not go out. */
static void case_em_pending_answer(void)
{
    case_begin("engmon 19: an answer still in the controller is withdrawn at a trip (5.2)");
    uint8_t d[8] = { 0 };
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_stall_id(0x051, 1);
    ec_round();
    CHECK(json_need("\"standdown\":") == 0, "PRECONDITION: a stand-down already: %s", stats());
    ec_le16(d, 3100 + 32767);
    feed(0x054, d, 8, 500);
    feed(0x054, d, 8, 500);
    CHECK(json_has("\"trip\":\"overspeed\""), "PRECONDITION: no trip: %s", stats());
    CHECK(json_need("\"standdown\":") == 1, "the answer was left in the controller: %s", stats());
    ec_teardown();
    case_end();
}

/* M8.6, spec 1 goal 2: one user at a time. */
static void case_em_busy(void)
{
    case_begin("engmon 5: while the inhibit is live the module waits (M8.6)");
    uint8_t ctr = 0;
    setup();
    go_live();
    CHECK(json_has("\"inhibit_live\":true"), "PRECONDITION: not live: %s", stats());
    const int installs = ft_install_count();
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_OK, "the arm was refused");
    CHECK(ft_install_count() == installs, "the arm touched a running driver");
    const int sent = ec_wire();
    keep_alive(200000, &ctr);
    CHECK(json_has("\"inhibit_live\":true") && ec_wire() > sent,
          "the inhibit stopped answering: %s", stats());
    CHECK(json_has("\"wait\":\"intercept_busy\"") && json_has("\"run\":false")
          && json_has("\"trip\":\"\""), "the module does not wait for it: %s", stats());
    CHECK(ec_last_answer()->data[0] == 0x08, "an answer that is not the inhibit's");

    /* The disarm of the module leaves the inhibit as it is, bus and all. */
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true") && ft_install_count() == installs,
          "the module's disarm touched the inhibit: %s", stats());
    teardown();
    case_end();
}

/* M8.4: OBSERVE and the module exclude each other. */
static void case_em_observe(void)
{
    case_begin("engmon 6: OBSERVE and the module refuse each other (M8.4)");
    setup();
    CHECK(ec_mode(GEN_INHIBIT_OBSERVE, 500) == ESP_OK, "OBSERVE was refused");
    CHECK(ec_arm(EM_DRY_RUN) == GEN_INHIBIT_ERR_EM_OBSERVE,
          "the module armed in OBSERVE");
    CHECK(json_has("\"mode\":1,") && json_has("\"mode\":\"off\",\"off_reason\":\"boot\"")
          && ft_installed_mode() == TWAI_MODE_LISTEN_ONLY, "the refusal changed something: %s",
          stats());
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    ec_truck();
    ec_rounds(1);
    ec_running(EM_UNTIL_PASSED);
    const int installs = ft_install_count();
    CHECK(ec_mode(GEN_INHIBIT_OBSERVE, 500) == ESP_ERR_NOT_SUPPORTED,
          "OBSERVE was taken with the module armed");
    CHECK(json_has("\"mode\":0,") && json_has("\"run\":true")
          && ft_install_count() == installs, "the refusal changed something: %s", stats());
    ec_teardown();
    case_end();
}

/* M8.5, spec 9.3 and 8.1 rows 4, 8 and 12. */
static void case_em_update(void)
{
    case_begin("engmon 7: a firmware update is refused while the module is armed (M8.5)");
    setup();
    ec_running(EM_DRY_RUN);
    const int installs = ft_install_count();
    ec_live_bus();
    CHECK(gen_inhibit_ota_begin() == ESP_ERR_INVALID_STATE, "the update was not refused");
    ec_rounds(3);
    CHECK(json_has("\"run\":true") && can_is_enabled() && ft_install_count() == installs,
          "the refusal touched the bus: %s", stats());
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    ec_rounds(2);
    CHECK(gen_inhibit_ota_begin() == ESP_OK, "the update after the disarm was refused");
    CHECK(ec_arm(EM_DRY_RUN) == ESP_ERR_NOT_ALLOWED
          && ec_arm(EM_OFF) == ESP_ERR_NOT_ALLOWED,
          "a request was taken during an update (row 12)");
    CHECK(json_has("\"worker\":\"updating\"") && !can_is_enabled(), "the update lost the bus: %s",
          stats());
    gen_inhibit_ota_failed();
    ft_run(60000);
    teardown();
    case_end();
}

/* M8.4: the bus stays while either needs it. */
static void case_em_two_owners(void)
{
    case_begin("engmon 8: the bus is released when both are off, and only then (M8.4)");
    setup();
    ec_running(EM_UNTIL_PASSED);
    const int installs = ft_install_count();

    /* The inhibit arms and disarms in a run. The run goes on. */
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    /* The first page is due at the arm. 4 ms more, and each later one is due in
     * the middle of a round, long after the answer: it must wait for the next. */
    for (int i = 0; i < 4; i++)
    {
        static const uint8_t none[8] = { 0 };
        feed(0x7FF, none, 8, 1000);
    }
    ec_rounds(2);
    const int from = ft_wire_count();
    ec_rounds(130);
    CHECK(json_has("\"run\":true") && json_has("\"mode\":4,") && json_has("\"inhibit_live\":false"),
          "the run did not go on under PASSIVE: %s", stats());
    CHECK(ft_wire_count_id(0x7F1) > 0, "no diag page went out in PASSIVE beside the run");
    /* Spec 5.1 item 4: a page goes just after an answer of ours is done, which
     * is on the worker's next pass. Here that is the next round's first frame,
     * 3 ms after the command. */
    for (int i = from; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id != 0x051)
        {
            CHECK(ft_wire(i - 1)->id == 0x051
                  && ft_wire(i)->t_queued - ft_wire(i - 1)->t_done <= 3000,
                  "0x%03X was queued %lld us after the last answer was done",
                  (unsigned)ft_wire(i)->id,
                  (long long)(ft_wire(i)->t_queued - ft_wire(i - 1)->t_done));
        }
    }
    int sent = ec_wire();
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    ec_rounds(10);
    CHECK(json_has("\"run\":true") && ec_wire() - sent >= 9 && ft_install_count() == installs,
          "the inhibit's OFF took the bus: %d answers in 10: %s", ec_wire() - sent, stats());
    /* A second OFF asks for nothing and changes nothing. */
    const uint32_t handed = json_need("\"cls\":{\"inhibit\":{\"queued\":");
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    ec_rounds(2);
    CHECK(json_need("\"cls\":{\"inhibit\":{\"queued\":") == handed + 2,
          "a second OFF started the scheduler again: %s", stats());

    /* The module goes; the inhibit stays. */
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    sent = ec_wire();
    ec_rounds(10);
    CHECK(can_is_enabled() && json_has("\"worker\":\"armed\"") && ft_install_count() == installs,
          "the module's disarm took the inhibit's bus: %s", stats());
    CHECK(ec_wire() == sent, "an answer after the disarm");
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    ec_rounds(2);
    CHECK(!can_is_enabled(), "both are off, and the bus is still up: %s", stats());
    teardown();
    case_end();
}

/* The inhibit's own live state must not outlive its OFF when the bus stays. */
static void case_em_inhibit_off_is_off(void)
{
    case_begin("engmon 9: the inhibit's OFF ends its answers with the module armed (3)");
    uint8_t ctr = 0;
    setup();
    go_live();
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_OK, "the arm was refused");
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    CHECK(json_has("\"inhibit_live\":false"), "live in OFF: %s", stats());
    const int sent = ec_wire();
    keep_alive(200000, &ctr);
    CHECK(ec_wire() == sent, "%d answers from the inhibit in OFF", ec_wire() - sent);
    CHECK(json_has("\"wait\":\"") && !json_has("\"wait\":\"intercept_busy\""),
          "the module still waits for it: %s", stats());
    ec_teardown();
    case_end();
}

/* M2.1, M2.2: the module goes to Off by itself, and gives the bus back. */
static void case_em_ends_itself(void)
{
    case_begin("engmon 10: a key-off, and both monitors complete: Off, and the bus released");
    setup();
    ec_running(EM_UNTIL_PASSED);
    ec.key = 0;
    ec_rounds(3);
    CHECK(json_has("\"mode\":\"off\",\"off_reason\":\"key_off\""), "after a key-off: %s", stats());
    CHECK(!can_is_enabled() && !gen_inhibit_owns_bus() && json_has("\"worker\":\"idle\""),
          "the bus was not released: %s", stats());
    teardown();

    setup();
    ec_running(EM_UNTIL_PASSED);
    ec.b5 = 0x40;
    ec.b7 = 0x08;
    ec_rounds(3);
    CHECK(json_has("\"off_reason\":\"passed\"") && json_has("\"monitors_done\":2")
          && !can_is_enabled(), "with both complete: %s", stats());

    /* A fresh reading of both refuses the next arm (M2.3); it needs a bus. */
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    ec_rounds(2);
    CHECK(ec_arm(EM_UNTIL_PASSED) == GEN_INHIBIT_ERR_EM_PASSED,
          "armed with both complete");
    CHECK(ec_arm(EM_DRY_RUN) == ESP_OK, "a dry run does not need them");
    ec_teardown();
    case_end();
}

/* Spec 8.1 rows 7 and 9, and a reinstall that fails. */
static void case_em_bus_lost(void)
{
    case_begin("engmon 11: the device loses the bus: the module goes to Off (8.1)");
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_rx_error_next(20);
    ft_run(3000000);
    ft_run(3000000);
    for (int i = 0; i < 40 && json_has("\"worker\":\"armed\""); i++)
    {
        ft_run(100000);
    }
    CHECK(json_has("\"off_reason\":\"bus_lost\"") && json_has("\"worker\":\"idle\"")
          && !json_has("\"self_off\":\"\""), "after 20 receive errors: %s", stats());
    CHECK(ec_arm(EM_DRY_RUN) == ESP_OK && json_has("\"self_off\":\"\""),
          "the next arm still shows it: %s", stats());
    ec_teardown();

    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_as_task(3);
    can_disable();
    ft_as_task(0);
    ft_run(60000);
    CHECK(json_has("\"off_reason\":\"bus_lost\"") && json_has("\"worker\":\"idle\"")
          && json_has("\"bus_violations\":1") && !json_has("\"self_off\":\"\""),
          "after a forced quiesce: %s", stats());
    CHECK(!gen_inhibit_owns_bus(), "it still owns the bus");
    teardown();

    /* An arm of the inhibit finds the controller off the bus, and cannot
     * bring it back. */
    setup();
    ec_running(EM_UNTIL_PASSED);
    ft_bus_off();
    ft_fail_install_next();
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) != ESP_OK, "PRECONDITION: it came back");
    CHECK(json_has("\"off_reason\":\"bus_lost\"") && json_has("\"worker\":\"idle\""),
          "after a failed reinstall: %s", stats());
    teardown();
    case_end();
}

/* M8.1: arms that the bus refuses; and a bus-off that a new arm ends. */
static void case_em_bring_up(void)
{
    case_begin("engmon 12: an arm that cannot have the bus is refused (M8.1)");
    setup();
    ft_fail_install_next();
    CHECK(ec_arm(EM_DRY_RUN) == GEN_INHIBIT_ERR_EM_BUS, "armed with no driver");
    CHECK(json_has("\"mode\":\"off\",\"off_reason\":\"boot\"") && json_has("\"worker\":\"idle\"")
          && !gen_inhibit_owns_bus(), "the refusal left something: %s", stats());

    /* Its own bus-off: the next arm installs again. */
    ec_running(EM_UNTIL_PASSED);
    const int installs = ft_install_count();
    ft_bus_off();
    ec_rounds(60);
    CHECK(json_has("\"run\":false"), "a run with the controller off the bus: %s", stats());
    ec_running(EM_UNTIL_PASSED);
    CHECK(ft_install_count() == installs + 1, "the arm did not install the driver again");

    /* With the inhibit armed, that is the inhibit's to end. */
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    ec_rounds(2);
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    ft_bus_off();
    CHECK(ec_arm(EM_DRY_RUN) == GEN_INHIBIT_ERR_EM_CONTROLLER,
          "armed with the controller off the bus");
    CHECK(json_has("\"mode\":4,"), "the refusal changed the inhibit: %s", stats());
    teardown();
    case_end();
}

/* RESPOND's probe waits for its time, and the module's answer does not. */
static void case_em_beside_the_probe(void)
{
    case_begin("engmon 13: beside RESPOND's probe the module's answer goes first");
    setup();
    ec_running(EM_UNTIL_PASSED);
    CHECK(ec_mode(GEN_INHIBIT_RESPOND, 2000) == ESP_OK, "RESPOND was refused");
    ec_rounds(3);
    const int a0 = ec_wire(), p0 = ft_wire_count_id(0x7F0);
    ec_rounds(20);
    CHECK(ec_wire() - a0 == 20 && ft_wire_count_id(0x7F0) - p0 == 20,
          "%d answers and %d probes to 20 commands", ec_wire() - a0,
          ft_wire_count_id(0x7F0) - p0);
    int last = -1;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id == 0x7F0 && i > 0)
        {
            last = i;
        }
    }
    /* The answer at once, and its probe 2 ms after the command: not the probe
     * first, and the answer behind it. */
    CHECK(last > 0 && ft_wire(last - 1)->id == 0x051
          && ft_wire(last)->t_queued - ft_wire(last - 1)->t_queued >= 1900
          && ft_wire(last)->t_queued - ft_wire(last - 1)->t_queued <= 2500,
          "the last answer was queued %lld us before the last probe, not 2000",
          last > 0 ? (long long)(ft_wire(last)->t_queued - ft_wire(last - 1)->t_queued) : -1LL);
    ec_teardown();
    case_end();
}

/* M8.1, spec 3: a request that the worker does not take is withdrawn. */
static void case_em_withdrawn(void)
{
    case_begin("engmon 14: a request not taken within 1 s is never applied (M8.1)");
    setup();
    ft_hold_worker(true);
    CHECK(ec_arm(EM_UNTIL_PASSED) == ESP_ERR_TIMEOUT, "not withdrawn");
    ft_hold_worker(false);
    ft_run(200000);
    CHECK(json_has("\"mode\":\"off\",\"off_reason\":\"boot\"") && !can_is_enabled(),
          "applied late: %s", stats());
    CHECK(ec_arm(3) == ESP_ERR_INVALID_ARG
          && ec_arm(-1) == ESP_ERR_INVALID_ARG, "a mode that is none");
    teardown();
    case_end();
}

/* Spec 7 trip 2: a 0x051 that stops is the module's own reason. */
static void case_em_link(void)
{
    case_begin("engmon 15: the VCM's 0x051 stops: lost_051, and no answer after it");
    setup();
    ec_running(EM_UNTIL_PASSED);
    ec.quiet_cmd = true;
    ec_rounds(45);
    CHECK(json_has("\"run\":true"), "it tripped under 0.5 s: %s", stats());
    ec_rounds(15);
    CHECK(json_has("\"trip\":\"lost_051\",\"trip_intercept\":\"\""), "after 0.6 s: %s", stats());
    ec_teardown();
    case_end();
}

/* Spec 5.1 item 3: the two writes of the boot, the image's mark and the radio's
 * calibration, are done before the module can transmit. */
static void ec_boot_writes_refuse(const char *what)
{
    CHECK(ec_arm(EM_DRY_RUN) == GEN_INHIBIT_ERR_EM_BOOT_WRITES
          && ec_arm(EM_UNTIL_PASSED) == GEN_INHIBIT_ERR_EM_BOOT_WRITES, "%s: armed", what);
    CHECK(json_has("\"mode\":\"off\",\"off_reason\":\"boot\"") && json_has("\"worker\":\"idle\"")
          && !can_is_enabled() && !gen_inhibit_owns_bus(),
          "%s: the refusal left something: %s", what, stats());
    CHECK(ec_arm(EM_OFF) == ESP_OK, "%s: a disarm was refused", what);
}

static void case_em_boot_writes(void)
{
    case_begin("engmon 20: no arm before the boot's flash writes are done (5.1 item 3)");
    ft_set_image_state(ESP_OTA_IMG_PENDING_VERIFY);
    setup();
    ft_run(200000);
    ec_boot_writes_refuse("the image is pending verify");

    /* The bus is up already for the inhibit: that changes nothing. */
    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    CHECK(ec_arm(EM_UNTIL_PASSED) == GEN_INHIBIT_ERR_EM_BOOT_WRITES, "armed beside PASSIVE");
    CHECK(json_has("\"mode\":4,") && json_has("\"mode\":\"off\",\"off_reason\":\"boot\""),
          "the refusal changed something: %s", stats());
    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");

    ft_set_image_state(ESP_OTA_IMG_VALID);
    ft_run(300000);
    ec_running(EM_UNTIL_PASSED);
    ec_teardown();

    setup_before_radio();
    ft_run(200000);
    ec_boot_writes_refuse("the radio has not started");
    gen_inhibit_radio_started();
    ec_running(EM_UNTIL_PASSED);
    ec_teardown();
    case_end();
}

/* The page's object at its widest, against what GI_STATUS_PAGE_CAP adds. */
static void case_em_page_fits(void)
{
    case_begin("engmon 16: the object fits the room that the page's buffer has for it (M8.2)");
    em_t m;
    char buf[1024];
    const char *longest = "";

    for (int a = 0; a < 64; a++)
    {
        const char *n = gi_abort_name((gi_abort_t)a);
        longest = strlen(n) > strlen(longest) ? n : longest;
    }
    em_init(&m);
    m.mode = EM_UNTIL_PASSED;
    m.trip = EM_TRIP_INTERCEPT;
    m.run.last_end = EM_END_ROAD_SPEED;
    m.sig.engine_rpm = -32767;
    m.torque_mnm = -40000;
    m.running_us = 7200000000LL;
    const int n = em_json(&m, longest, 0, buf, sizeof buf);
    /* `not_following` and `off_reason` are shorter than what is here; the
     * longest `wait` cannot stand beside a trip, so it is added. */
    const int worst = n + (int)strlen("intercept_busy") + 1;
    CHECK(worst <= GI_STATUS_PAGE_CAP - 4096, "%d bytes, and %d are there for it", worst,
          GI_STATUS_PAGE_CAP - 4096);
    case_end();
}

/* M8.3: when the pages go out. */
static void ec_rotation(const char *what, int from, int to)
{
    int last = -1, n = 0;
    int64_t at[EC_NPAGES] = { 0 };

    for (int i = from; i < to; i++)
    {
        const int p = ec_page_of(ft_wire(i)->id);
        if (p < 0)
        {
            continue;
        }
        CHECK(last < 0 || p == (last + 1) % EC_NPAGES, "%s: 0x%03X after 0x%03X", what,
              (unsigned)EC_PAGES[p], (unsigned)EC_PAGES[last < 0 ? 0 : last]);
        const int64_t gap = ft_wire(i)->t_queued - at[p];
        CHECK(at[p] == 0 || (gap >= 1150000 && gap <= 1350000),
              "%s: 0x%03X again after %lld us, not about 1.2 s", what, (unsigned)EC_PAGES[p],
              (long long)gap);
        at[p] = ft_wire(i)->t_queued;
        last = p;
        n++;
    }
    CHECK(n >= 3 * EC_NPAGES, "%s: only %d pages", what, n);
}

static const ft_frame_t *ec_last(uint32_t id)
{
    for (int i = ft_wire_count() - 1; i >= 0; i--)
    {
        if (ft_wire(i)->id == id)
        {
            return ft_wire(i);
        }
    }
    return NULL;
}

static void case_em_diag_rotation(void)
{
    case_begin("engmon 22: the seven pages go round in 1.2 s while either is armed (M8.3)");
    setup();
    ec_running(EM_UNTIL_PASSED);
    int from = ft_wire_count();
    ec_rounds(450);
    CHECK(json_has("\"run\":true"), "PRECONDITION: the run ended: %s", stats());
    ec_rotation("the module alone", from, ft_wire_count());
    const ft_frame_t *a = ec_last(0x7FA), *s = ec_last(0x7F1);
    CHECK(a != NULL && a->data[1] == 2 && (a->data[2] & 1) == 1, "0x7FA does not show the run");
    CHECK(s != NULL && s->data[2] == 0, "0x7F1's mode is not OFF with the inhibit off");

    CHECK(ec_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK, "PASSIVE was refused");
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the disarm was refused");
    ec_rounds(30);
    from = ft_wire_count();
    ec_rounds(450);
    ec_rotation("the inhibit alone", from, ft_wire_count());
    a = ec_last(0x7FA);
    CHECK(a != NULL && a->data[1] == 0 && a->data[4] == 1,
          "0x7FA does not show the module's Off and its reason");

    CHECK(ec_mode(GEN_INHIBIT_OFF, 500) == ESP_OK, "OFF was refused");
    ec_rounds(2);
    from = ft_wire_count();
    ec_rounds(150);
    CHECK(ft_wire_count() == from, "%d frames with both off", ft_wire_count() - from);

    /* Armed again: B4 still says why it last went to Off. */
    CHECK(ec_arm(EM_DRY_RUN) == ESP_OK, "the second arm was refused");
    ec_rounds(150);
    a = ec_last(0x7FA);
    CHECK(a != NULL && a->data[1] == 1 && a->data[4] == 1,
          "0x7FA does not keep the last Off's reason after an arm");
    CHECK(ec_arm(EM_OFF) == ESP_OK, "the second disarm was refused");
    teardown();
    case_end();
}

/* M8.3, diag/engmon_diag_schema.md: the bytes, written out here by hand. */
static gi_state_t ec_st;

static void ec_bytes(const char *what, int page, int64_t now, uint32_t id,
                     const uint8_t want[8])
{
    gi_frame_t f;
    memset(&f, 0, sizeof f);
    gm_em_diag_page(&ec_st, NULL, now, (uint8_t)page, &f);
    CHECK(f.id == id && f.dlc == 8 && memcmp(f.data, want, 8) == 0,
          "%s: 0x%03X, %d bytes, %02X %02X %02X %02X %02X %02X %02X %02X", what,
          (unsigned)f.id, f.dlc, f.data[0], f.data[1], f.data[2], f.data[3], f.data[4],
          f.data[5], f.data[6], f.data[7]);
}
#define EC_B(...) ((const uint8_t[8]){ __VA_ARGS__ })

static void case_em_diag_bytes(void)
{
    const int64_t now = 50000000;
    em_t *m = &ec_st.em;

    case_begin("engmon 23: 0x7FA and 0x7FB byte by byte (M8.3)");
    memset(&ec_st, 0, sizeof ec_st);
    em_init(m);
    ec_bytes("at boot", 0, now, 0x7FA, EC_B(1, 0, 0x0C, 0, 0, 0, 0, 0));
    ec_bytes("at boot", 1, now, 0x7FB, EC_B(0, 0, 0x40, 0x1F, 180, 210, 0, 0));

    /* A run. What a start waits for is not shown in one. */
    m->mode = EM_UNTIL_PASSED;
    m->off_why = EM_OFF_KEY;
    m->run.on = true;
    m->run.wait = EM_WAIT_HOLD;
    m->run.last_end = EM_END_VCM;
    m->sig.engine_rpm = 2050;
    m->torque_mnm = -125;
    m->running_us = 7199999999LL;
    m->sig.monitors_seen.have = true;
    m->sig.monitors_seen.at = now - 500000;
    m->sig.bit_b7 = true;
    ec_bytes("a run", 0, now, 0x7FA, EC_B(1, 2, 0x07, 0, 2, 2, 0, 0));
    ec_bytes("a run", 1, now, 0x7FB, EC_B(0x02, 0x08, 0x3F, 0x1F, 0x60, 210, 0x1F, 0x1C));

    /* Waiting, in a dry run; the monitors' status is 1 us too old, then frozen. */
    m->mode = EM_DRY_RUN;
    m->run.on = false;
    m->sig.bit_b5 = true;
    ec_bytes("waiting", 0, now + 1, 0x7FA, EC_B(1, 1, 0x08, 5, 2, 2, 0, 0));
    m->sig.status_frozen = true;
    ec_bytes("frozen", 0, now, 0x7FA, EC_B(1, 1, 0x08, 5, 2, 2, 0, 0));

    /* A trip: the intercept's own number only with trip 10. */
    m->trip = EM_TRIP_INTERCEPT;
    m->ic_reason = 14;
    ec_bytes("intercept", 0, now, 0x7FA, EC_B(1, 1, 0x08, 0, 2, 2, 10, 14));
    m->trip = EM_TRIP_LOST_FAULT;
    ec_bytes("another trip", 0, now, 0x7FA, EC_B(1, 1, 0x08, 0, 2, 2, 9, 0));

    /* The ends of the values. The cap is rounded down below 0 too. */
    m->sig.engine_rpm = -5;
    m->torque_mnm = 50000;
    m->running_us = 70000LL * 1000000;
    ec_bytes("high", 1, now, 0x7FB, EC_B(0, 0, 0xD0, 0x20, 180, 210, 0xFF, 0xFF));
    m->sig.engine_rpm = 3000;
    m->torque_mnm = -40000;
    m->running_us = 256LL * 1000000;
    ec_bytes("low", 1, now, 0x7FB, EC_B(0xB8, 0x0B, 0x00, 0x1E, 40, 210, 0x00, 0x01));
    m->sig.engine_rpm = 2101;
    m->torque_mnm = 0;
    ec_bytes("the cap at 2101 rpm", 1, now, 0x7FB, EC_B(0x35, 0x08, 0x40, 0x1F, 79, 210, 0x00, 0x01));
    case_end();
}

/* A controller that holds what it is given, for the scheduler alone. */
static struct
{
    int     aborts;
    bool    full;
    uint8_t first;      /* data[0] of what it holds */
} ec_buf;

static bool ec_submit(void *ctx, const gi_frame_t *f)
{
    ec_buf.full = true;
    ec_buf.first = f->data[0];
    return true;
}

static gs_buf_t ec_abort(void *ctx)
{
    if (!ec_buf.full)
    {
        return GS_BUF_EMPTY;
    }
    ec_buf.full = false;
    ec_buf.aborts++;
    return GS_BUF_AWAITING;
}

static gs_buf_t ec_state(void *ctx) { return ec_buf.full ? GS_BUF_AWAITING : GS_BUF_EMPTY; }
static bool     ec_out(void *ctx)   { return ec_buf.full; }
static uint32_t ec_rx(void *ctx)    { return 0; }
static int64_t  ec_now(void *ctx)   { return 0; }
static void     ec_spin(void *ctx, uint32_t us) { }

static bool ec_queue(gs_t *s, uint8_t owner, uint8_t mark)
{
    gi_frame_t f = { .id = GI_VCM_ID, .dlc = 6, .kind = GI_TX_INHIBIT, .owner = owner };
    f.data[0] = mark;
    return gs_queue_frame(s, GS_CLASS_INHIBIT, &f, 0);
}

/* SPEC 3.4: a module's end takes back its own answers and no other's. */
static void case_em_withdrawn_by_module(void)
{
    static const gs_hal_t hal = {
        .submit = ec_submit, .abort_if_awaiting = ec_abort, .buf_state = ec_state,
        .outstanding = ec_out, .rx_waiting = ec_rx, .now_us = ec_now, .spin_us = ec_spin,
    };
    static gs_t s;
    case_begin("engmon 21: a withdrawal takes one module's answers only (SPEC 3.4)");

    /* Two queued, one of each module; the first is withdrawn. */
    memset(&ec_buf, 0, sizeof ec_buf);
    gs_init(&s, &hal);
    CHECK(ec_queue(&s, GM_ENGMON, 0xE0) && ec_queue(&s, GM_INHIBIT, 0x08), "not queued");
    gs_withdraw_owner(&s, GM_ENGMON, 0);
    CHECK(gs_stats(&s)->standdown == 1 && s.q[GS_CLASS_INHIBIT].n == 1, "withdrawn %u, left %u",
          (unsigned)gs_stats(&s)->standdown, s.q[GS_CLASS_INHIBIT].n);
    gs_tick(&s, 1);
    CHECK(ec_buf.full && ec_buf.first == 0x08, "the inhibit's did not go: %02X", ec_buf.first);

    /* That one is in the controller: the monitor's end leaves it there. */
    gs_withdraw_owner(&s, GM_ENGMON, 2);
    CHECK(ec_buf.aborts == 0 && ec_buf.full, "the monitor's end aborted the inhibit's answer");
    gs_withdraw_owner(&s, GM_INHIBIT, 3);
    CHECK(ec_buf.aborts == 1 && !ec_buf.full, "the inhibit's end left its answer");

    /* The second of two is withdrawn: the first keeps its place. */
    memset(&ec_buf, 0, sizeof ec_buf);
    gs_init(&s, &hal);
    CHECK(ec_queue(&s, GM_ENGMON, 0xE1) && ec_queue(&s, GM_INHIBIT, 0x08), "not queued");
    gs_withdraw_owner(&s, GM_INHIBIT, 0);
    gs_tick(&s, 1);
    CHECK(ec_buf.full && ec_buf.first == 0xE1, "the monitor's did not go: %02X", ec_buf.first);

    /* gs_withdraw_inhibits() is for every module: a mode change, a teardown. */
    memset(&ec_buf, 0, sizeof ec_buf);
    gs_init(&s, &hal);
    CHECK(ec_queue(&s, GM_ENGMON, 0xE2) && ec_queue(&s, GM_INHIBIT, 0x08), "not queued");
    gs_withdraw_inhibits(&s, 0);
    CHECK(s.q[GS_CLASS_INHIBIT].n == 0 && gs_stats(&s)->standdown == 2, "%u left",
          s.q[GS_CLASS_INHIBIT].n);
    case_end();
}

int main(void)
{
    port_once();
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("E1 -- shim tests, with the engine monitor module (engine-monitor/SPEC.md)\n\n");
    case_em_alone();
    case_em_dry_run();
    case_em_intercept_trips();
    case_em_error_rate();
    case_em_busy();
    case_em_observe();
    case_em_update();
    case_em_two_owners();
    case_em_inhibit_off_is_off();
    case_em_ends_itself();
    case_em_bus_lost();
    case_em_bring_up();
    case_em_beside_the_probe();
    case_em_withdrawn();
    case_em_link();
    case_em_page_fits();
    case_em_one_answer();
    case_em_trips_apart();
    case_em_pending_answer();
    case_em_boot_writes();
    case_em_withdrawn_by_module();
    case_em_diag_rotation();
    case_em_diag_bytes();
    printf("\n%s\n", g_fail ? "FAILURES" : "all engine monitor cases pass");
    return g_fail ? 1 : 0;
}
