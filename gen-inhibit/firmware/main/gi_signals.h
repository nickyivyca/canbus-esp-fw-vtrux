/*
 * gi_signals -- layer 3 of the core: the truck's signals.
 *
 * It takes every received frame, keeps each signal's value and when it last
 * came, and answers whether a signal is fresh. Any module reads it. No rule
 * about what a value means for the inhibit is here.
 */
#ifndef GI_SIGNALS_H
#define GI_SIGNALS_H

#include "gi_types.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------ IDs -- */

/* The VCM's generator command. Observed, and in INHIBIT also transmitted. */
#define GI_VCM_ID           0x051
#define GI_MMODE_ID         0x639   /* shift lever; pos 4 = manual generator */
#define GI_SOC_ID           0x411   /* BMS_SoC_HiRes */
#define GI_FB_ID            0x471   /* GENE inverter feedback; liveness only */
#define GI_RPM_ID           0x054   /* GENE_RotSpd */
#define GI_FAULT_ID         0x617   /* VCM fault flag in B7 */
/*
 * BMS contactor state (spec 6.2, 7 condition 2; review A1). bcm_mainc_stat is
 * a 4-bit enum at bit 2 of B0 -- confirmed against epri-pt-bus.dbc
 * (EPRI_BCM_Data2_0440) with cantools over 15,188 real frames, and the two
 * closed states are named there.
 */
#define GI_CONTACTOR_ID     0x440
#define GI_MAINC_CLOSED_DRIVE   11  /* MAIN_PN_CLOSED_DRIVE */
#define GI_MAINC_CLOSED_CHARGE  12  /* MAIN_P_CLOSED_CHARGE */
#define GI_MAINC_NEVER_SEEN   0xFF
/*
 * Spec 7.1: key state. EPRI_HCU_Sensor_0592, IgnitionKeyState, which the DBC
 * declares as `SG_ IgnitionKeyState : 4|1@1+` -- Intel start bit 4, one bit,
 * i.e. B0 bit 4. The VCM and the HCU are the same module under two names, so
 * this arrives from the SAME transmitter as 0x051: key state can never be
 * less available than the anchor the whole design already depends on.
 *
 * THE NAME IS INFERRED, NOT CONFIRMED. The DBC comment says "not in plist
 * sampling" -- it came from the decompile. What is measured is the behaviour
 * (spec 7.1's table). If the bit turns out to mean "powertrain awake" rather
 * than "key", the gate still works and the numbers still hold.
 */
#define GI_KEY_ID           0x592
#define GI_KEY_ON_MASK      0x10
/*
 * Spec 6.6 (user, 2026-12-15, Q96): the VCM's failed generator start count,
 * 0x5A0 B5, the raw byte (no DBC entry), DLC 8, about 10 Hz. At 101 the VCM
 * stops asking for the engine until the truck sleeps, so the inhibit releases
 * at cfg.fail_count_release (90). Gate condition 11 and trip 5 need it fresh.
 */
#define GI_FAILCOUNT_ID     0x5A0
#define GI_FAILCOUNT_BYTE   5

#define GI_MMODE_VALUE      4
#define GI_FAULT_ACTIVE     0xCA
#define GI_B0_ENGINE_OFF    0x08
#define GI_B0_SHUTDOWN      0x10

/*
 * GENE_RotSpd is the odd one out and the DBC says so explicitly:
 *   SG_ GENE_RotSpd : 0|16@1+ (1,-32767)
 *   CM_ "Zero at raw=32767 (0x7FFF). Note: GENE uses 32767, not 32768 like
 *        trac_rpm."
 * The truck-validated Python reference decodes it with its generic le16c(),
 * which subtracts 32768, so it reads this one signal 1 rpm low. Immaterial
 * against a 300 rpm threshold, but the DBC is the source of truth for
 * encoding, so this follows the DBC. gi_rpm_zero()/gi_cmd_zero() are exposed
 * so a host test can assert this distinction still holds.
 */
#define GI_RPM_ZERO         32767
#define GI_CMD_ZERO         32768

/* ----------------------------------------------------------------- state -- */

/*
 * LAYER 3, THE TRUCK'S SIGNALS: the decoded values and when each frame last
 * came. Any module reads them. No rule about what a value means is here.
 */
typedef struct
{
    /* --- key state (section 7.1) --- */
    bool    have_key;   int64_t seen_key;
    bool    key_on;                 /* last reading of 0x592 B0 bit 4 */
    /*
     * The edge detector, and it deliberately runs on READINGS, not on
     * freshness. Staleness is not a key-off: if the bus drops while the key
     * is on and returns with it still on, no transition happened and the
     * section 7 latch must survive -- which is the whole point of the
     * bus-loss trip latching in the first place. Only an actual 0 followed
     * by an actual 1 clears anything.
     */
    bool    key_seen_off;

    /*
     * Freshness. Each stamp carries its own have_* flag; see the sentinel
     * note in gen_inhibit_core.h for why the timestamp alone will not do.
     */
    bool    have_cmd;   int64_t seen_cmd;
    bool    have_fb;    int64_t seen_fb;
    bool    have_rpm;   int64_t seen_rpm;
    bool    have_soc;   int64_t seen_soc;
    bool    have_cont;  int64_t seen_cont;
    /*
     * 0x617 and 0x639 were read as last-known values until 2026-09-24, which
     * is what review B2/B3 objected to: a silent bus otherwise answers every
     * question you ask it, and a never-seen 0x617 read as "no fault".
     * 0x617 is the tightest of all of them against the 0.5 s window -- 4 Hz,
     * worst measured gap 308 ms.
     */
    bool    have_fault; int64_t seen_fault;
    bool    have_shift; int64_t seen_shift;
    /*
     * 0x5A0, the VCM's failed-start count (spec 6.6; gate condition 11,
     * trip 5; user, 2026-12-15, Q96). Stamped on arrival, as 0x617 is: a
     * frame too short to carry B5 still shows the VCM is talking.
     * last_fail_count is the latest B5, for the status page; meaningful only
     * once have_fail_count_val is set.
     */
    bool    have_failcount; int64_t seen_failcount;
    bool    have_fail_count_val;
    uint8_t last_fail_count;

    int32_t vcm_torque;             /* 0x051 B1-B2, centred */
    int32_t vcm_rpm_ref;            /* 0x051 B3-B4, centred; -1 = engine off */
    int32_t gene_rpm;               /* 0x054 B0-B1, centred per the DBC */
    uint8_t vcm_fault;              /* 0x617 B7; 0xC8 = no fault */
    uint8_t mainc_stat;             /* 0x440 bcm_mainc_stat; 0xFF = never seen */
} gi_signals_t;

/*
 * What gi_sig_take() hands back: it runs before every rule, so these are the
 * two facts about this frame that its own stamps overwrite.
 */
typedef struct
{
    bool    key_came_on;        /* a key-off -> key-on (spec 7.1 rule 2) */
    bool    had_soc;            /* 0x411's stamp as it was before this frame, */
    int64_t soc_before;         /* for spec 6.2's BMS wake */
} gi_sig_news_t;

/* ------------------------------------------------------------- functions -- */

/* At boot. The caller has zeroed the struct. */
void gi_sig_init(gi_signals_t *sig);

/* Every received frame, before any rule reads a signal. */
gi_sig_news_t gi_sig_take(gi_signals_t *sig, uint32_t id, uint8_t dlc,
                          const uint8_t *data, int64_t now,
                          gi_events_t *ev);

/* Heard, and within `window_us` of now. */
bool gi_sig_fresh(bool have, int64_t stamp, int64_t now, int64_t window_us);

/* The key reads ON right now: value and freshness (spec 7.1 rule 1). */
bool gi_sig_key_on(const gi_signals_t *sig, int64_t now, int64_t window_us);

/* Spec 7's evidence rule for trips 3 and 5: see the definition. */
bool gi_sig_alive_since(const gi_signals_t *sig, bool have_x,
                        int64_t seen_x, int64_t window_us);

/* ------------------------------------------------------- pure extractors -- */

/*
 * Hand-rolled bit extraction, matching the DBC layouts.
 *
 * AGENTS.md's standing rule is to decode with cantools and never hand-roll.
 * The exemption applies only because these are exposed here for a host test
 * to cross-check against cantools over randomised frames -- the interposer
 * tree's test_signals.py does exactly that for its extractors. Purity makes
 * them testable; it does NOT make them right, and a transcription error here
 * would be invisible to every other test in the suite. We already have one
 * live instance of that failure mode in this project (the reference Python
 * decodes GENE_RotSpd against 32768 where the DBC says 32767), which is the
 * reason the cross-check is not optional.
 */
int32_t gi_le16c(const uint8_t *d, int32_t zero);   /* LE 16-bit, centred */
uint32_t gi_soc_raw(const uint8_t *d);              /* 0x411, 14-bit BE @ bit7 */
uint8_t  gi_mainc_stat(const uint8_t *d);           /* 0x440 B0 bits 5:2 */
uint8_t  gi_shift_pos(const uint8_t *d);            /* 0x639 B6 bits 6:4 */
uint8_t  gi_ctr(const uint8_t *d);                  /* 0x051 B5 low nibble */
bool     gi_key_bit(const uint8_t *d);              /* 0x592 B0 bit 4 */

#ifdef __cplusplus
}
#endif

#endif /* GI_SIGNALS_H */
