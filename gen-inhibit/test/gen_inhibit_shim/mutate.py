#!/usr/bin/env python3
"""The standing negative control for E1: break the firmware, expect red.

Written by the reviewing session on 2026-09-25 and adopted here, because E1's
failure mode is silent greenness and this is the only thing that measures it.
Four of the seven mutations survived the first version of E1, INCLUDING the
exact defect it was written to catch.

  M1  RETIRED at port step 1b (see RETIRED below)
  M2  the core's diag deferral removed
  M3  RETIRED at port step 1b (see RETIRED below)
  M4  the quiesce self_off reason removed
  M5  the receive-error self_off reason removed
  M6  PASSIVE allowed to reach build_inhibit()
  M7  the pre-queue drain of a held TX_FAILED removed (dispatch_emits(), the
      inhibit branch). Written when the drain read the driver's alerts; since
      port step 1b it polls twai_port's alerts and drops the transmit failure
      the port holds (twai_port T5). CAUGHT since 2026-11-01, by shim case 61.
      Before 1b it survived, and was accepted, because the frame-completion
      path consumed a pending TX_FAILED immediately before dispatch_emits() in
      both worker paths, leaving no window for a stale alert. On 1b there is a
      window in the model: the shared fake raises TX_FAILED for a frame it
      fails, and twai_port holds it until taken, which is only at an
      inhibit's completion, so without the drain a failed diag page is
      reported as the next inhibit's failure and trips the device. Case 61
      fails a status page and expects no trip (reviewer, 2026-11-01). On the
      device the bit is raised for single-shot transmission only, and these
      frames go out with ss = 0; the call stays because it would matter if a
      frame ever went out single-shot.
  N1  completion off-by-one: dev_outstanding(), the scheduler's "is a frame of
      ours still in the controller", reads tx_pending != 0 -> > 1
  N2  RETIRED at the gi_sched switchover (see RETIRED below)
  N3  a port 0 bring-up failure ignored at arm. Written for a
      twai_reconfigure_alerts() failure; since port step 1b the alerts are one
      step of can_port_stock_enable(), whose failure at any step (the pins,
      the install, the start or the alerts) refuses the arm (spec 3.3, user
      2026-10-31), so this ignores that refusal. It survived from 1b to
      2026-12-29 as an equivalent mutant: a failed bring-up leaves port 0
      uninstalled, and apply_mode()'s next two guards, !can_is_enabled() and
      !controller_running(), refuse the arm with the same
      ESP_ERR_INVALID_STATE. Since 2026-12-29 this path also clears
      s_we_enabled_bus, which is now set before the bring-up, and case 115
      CATCHES it: the worker releases a bus that never came up. A
      twai_reconfigure_alerts() failure that did not fail the install would be
      twai_port's defect, for its unit mutants
  N4  OBSERVE not forced listen-only
  N5  the spec 8 quiesce handshake does not wait -- the use-after-free guard
  N6  the probe offset limit relaxed from 4000 to 40000 us
  N7  the core ignores the scheduler's skip trip (gi_on_inhibit_skip()). It was
      the TX_LATE test, which spec 7 trip 7 as amended replaced with "a third
      skipped inhibit inside a second trips"; this is that trip's core side
  T1  the worker never holds the credit (gs_rx_dequeued() is given 0 waiting)
      when the VCM's next 0x051 was already waiting at its receive; T2 it never
      reads whether one was. Spec 7 trip 7: a completion seen only after that
      command was dequeued is a late skip (user, 2026-11-23; B4 l3s). Case 62
      kills both
  T3  the scheduler's count is read before the completion read, not after
      (spec 7 trip 7 as changed 2026-11-23). Case 66 kills it
  T4  the verdict waits for one frame more than counted, the dequeue limit.
      Case 64 kills it
  T5  the wait keys on the inhibit class, not the arm's timed class, so the
      probe leaves the inhibit's path (spec 11, user 2026-11-23). Case 67
  T6  the worker never reports a dequeue to the scheduler. Cases 62-64
  L1  a trip gi_tick() latches is withdrawn on the next pass, not its own
      (spec 5.2 item 5, reviewer ruling 2026-11-27). Case 69 kills it
  L2  the same for a gi_on_frame() latch. SURVIVES, as an equivalent mutant:
      the loop top's sched_advance() withdraws a few microseconds later
  E1-E7 spec 7 trip 6's error events and spec 11's ctr_bad after a stale
      0x051 (user, 2026-12-10, Q58, Q61, Q62 and Q64): see their entries.
      Cases 77-81 kill them. gi_err_isr.c, the wrap of the HAL's event read,
      is not in the shim (no HAL on the host); the harness calls
      gen_inhibit_err_irq() in its place
  E8  spec 11's decide histogram is recorded in every mode, not only INHIBIT
      and PASSIVE (user, 2026-12-12, Q68). Case 82 kills it
  E9-E13 spec 11's boot_sha256 (user, 2026-12-12, Q74): read on every page,
      the appended digest, the whole region, at init, retried after a
      failure. Case 83 kills them
  E14-E24 spec 6.5's force-inhibit (user, 2026-12-13, Q87 to Q91, and "a
      miss still stands down"): see their entries. Cases 85-92 kill them, in
      shim_test_forceinh, which score() runs after shim_test
  E25-E27 spec 7 trip 6, any 10 error frames wherever they fall (the
      tester's g57 norm-wide, 2026-12-13): see their entries. Cases 93, 94
      and 95 kill them
  E28-E30 spec 7 trip 6's 200 and spec 11's history depth of 200 (user,
      2026-12-13, Q95): see their entries. Cases 42 and 79 kill them
  E31-E39 spec 6.6's failed-start release, gate condition 11 and trip 5 for
      0x5A0 (user, 2026-12-15, Q96), and 0x5A0's 1.0 s window (Q98): see
      their entries. Cases 96-99, and 100 in shim_test_forceinh, kill them
  E40-E53 spec 6.7's hold and gate condition 11's B5 test (user,
      2026-12-16, Q99 to Q104; E52 and E53, no B5 seen since boot, reviewer,
      2026-12-16): see their entries. Cases 101-107 kill them
  E54-E55 spec 7's first trip's reason (user, 2026-12-28, Q148): see their
      entries. Case 108 kills them
  P01-P11 the worker's copy for the page, and two cores (user, 2026-12-29,
      Q165): see their entries. Cases 109 to 114 kill them, in shim_test or
      in shim_test_pro, the two-core build, which score() runs too
  P12-P13 the bus is ours from before the bring-up (gen-inhibit reviewer,
      2026-12-29): see their entries. Case 115 kills them
  X01-X28 the engine monitor module's hook, bus and requests (user, 2026-12-30,
      Q188): see their entries. Cases engmon 1 to 20 kill them, in
      shim_test_engmon
  X29-X38 the module's diag frames (engine monitor spec M8.3; user, 2026-12-31,
      Q204): see their entries. Cases engmon 22 and 23 kill them
  Y01-Y07 the shared part and the image's list of modules (user, 2026-12-31,
      spec 3.4): see their entries
  A01-A04 the page's object twai_port in the abort-in-arbitration build (user,
      2026-12-30, Q199): see their entries. Cases arb 1 and arb 2 kill them,
      in shim_test_abortarb, which score() runs too
  K06 an explicit re-arm no longer clears the section 7 abort latch
  K08 the key-on clear no longer resets rpm_ever -- the BUG 2 class
  K17 the SoC threshold becomes <=, moving the 21.00 % boundary by one count
  K21 SoC recovering above the threshold un-latches the release -- UNKILLABLE,
      and not for want of a test: disable_monitor() returns early once a release
      has latched, so the branch K21 edits cannot run. Spec 6.2's
      "unconditional on SoC recovering" is enforced one level above it. Kept in
      the set as a tripwire on that early return, which is the thing that would
      have to move for K21 to become killable -- and dangerous.

ROUND 3 MUTATED THE CORE, and its most useful finding was not a survivor: all
15 of the mutations it DID catch were caught by the GOLDENS alone -- never by
passive_diff's invariants and never by E1, and several by a single golden. The
goldens are load-bearing in a way a regression harness is not supposed to be,
which is the argument for E2 stating properties instead.

K08 is the one to reread if any of this is ever simplified: with rpm_ever
surviving a key-on clear, the device goes live on the way back in (correctly --
the gate does not require the GENE family) and then aborts STALE_RPM
immediately, before the inverter wakes (0.30-1.86 s after key-on, VALIDATION 7;
the "about 28 s" once written here ran from the bus wake), on a healthy truck,
every re-key. That is bug 2 of 2026-09-19 in a third place.

N1-N7 were added by the reviewing session in a SECOND round against bea8d51,
after M1-M6 were all being caught. Five of them survived: N2, N3, N4, N5 and
N6. That is the pattern worth noticing -- each round of "all mutations caught"
has been followed by a round that found more, so a green mutation run means
"nothing in THIS set survives", never "the suite is adequate".

K21, V08, V09, L2 and Q05 are EXPECTED to survive, each for the reason at its
entry. Every other mutation must come back rc=1, M7 included since case 61
(2026-11-01) and N3 since case 115 (2026-12-29), and a survivor that is not
one of those five is a finding.

RETIRED (gen-inhibit implementor, port step 1b, 2026-11-01; reviewer
2026-10-31: CAN-side mutants of can_port and twai_port belong in those
components' unit mutants). Each mutated a line that no longer exists, and
until 2026-10-31 each ran nothing without the run failing (see "A STALE
ANCHOR" below):
  M1  632af32's alert-based completion reinstated -- the shipped bug. The
      completion test it broke, poll_tx_completion(), went at the gi_sched
      switchover (spec 5.2): completion is now the scheduler's record of what
      it handed over, with `outstanding` read through dev_outstanding(). N1
      mutates that read here; gi_sched's own mutate.py mutates the scheduler's
      use of it.
  M3  the spec 3.2 refusal removed from the REAL main/can.c. can.c retired at
      port step 1b; the refusal is in vtrux/can_port's can_stock.c, which this
      shim compiles as shipped from the pinned checkout, outside the copy this
      file mutates. Mutating it is can_port's unit mutants' job.
  N2  `behind` forced false, so spec 5's tx_queued_behind never counts. Since
      the gi_sched switchover dispatch_emits() passes `behind` as a literal
      false (spec 5.2 item 3: the scheduler hands over one frame at a time), so
      the mutation is the identity. tx_queued_behind staying 0 is asserted by
      spec 5.2 item 10's full-replay case.

READ rc, NOT THE TEXT. The reviewer's original scraped lines containing "FAIL",
which also matches the harness's own "twai_receive failed: ESP_FAIL" log lines,
so a surviving mutation was reported as CAUGHT. rc is the only signal.

Usage, with BASE the project folder, gen-inhibit/, of a git worktree, which
holds firmware/main/ and test/:
    BASE=<worktree>/gen-inhibit python3.13 -B mutate.py
BASE has no default, and the run refuses without it. To mutate a commit other
than the one checked out, make a detached worktree of it beside this one, such
as ../gen-inhibit-implementor-mutants, and remove it when the run is done. It
cannot be under scratch/: the diag_schemas/ export looks for the pinned
shared-<tag>/ checkouts beside BASE's worktree. Until 2026-12-18 BASE
defaulted to ~/gi_review, in the home folder (AGENTS.md "Files and folders",
user, 2026-12-17).
WICANDIR is found from BASE with wican_ref.py unless given, and the pinned
shared/diag beside it goes into each copy, with gi_diag.py's diag_schemas/
export, written from BASE's git (so BASE must be a worktree). BASE's
test/gen_inhibit_host needs
its replay scenarios (that folder's README, "Running it"), or the baseline is
red.
    ... mutate.py E1 P
runs only the mutants named: E1, and every P. With no names it runs all. Each
run has its own scratch folder, so parts can run side by side.
"""

import subprocess, shutil, sys, os, re, stat
BASE = os.environ.get("BASE", "")
if not BASE:
    sys.exit("refused: BASE is not set; give the gen-inhibit/ folder of a git "
             "worktree (usage at the top of mutate.py)")
BASE = os.path.abspath(os.path.expanduser(BASE))
if not os.path.isdir(os.path.join(BASE, "test", "gen_inhibit_shim")):
    sys.exit("refused: BASE=%s holds no test/gen_inhibit_shim/; give the "
             "gen-inhibit/ folder of a git worktree" % BASE)
# THE MUTANTS' COPIES are in this run's own folder in the worktree's scratch/,
# removed when the run ends, pass or fail (AGENTS.md "Removing scratch",
# 2026-10-31; gi_paths.scratch()), and each mutant's copy is removed before the
# next is made. They were in ~/gi_mut, outside the worktree, and cleared with
# shutil.rmtree's ignore_errors, which leaves what it cannot remove in silence.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "tools", "bench"))
import gi_paths
# The five lines dispatch_emits() uses to copy a core frame into a driver
# frame. The round-6 mutations mostly APPEND to it rather than replace it, so
# it is named once here instead of being retyped in each entry and drifting
# from the firmware -- a mutation whose anchor no longer matches does not fail,
# it silently does nothing, and a control that silently does nothing is the
# failure this whole file exists to prevent.
COPY = """    twai_message_t tx = { 0 };
    (void)ctx;
    tx.identifier = f->id;
    tx.extd = f->ext;
    tx.data_length_code = f->dlc;
    memcpy(tx.data, f->data, 8);"""

PREFIX = "\n    "


def _IF_FORCE(on, off=""):
    """Mutant text that names gi_state_t.force_inhibit, which exists only with
    GI_FORCE_INHIBIT (spec 6.5): `on` in that build, `off` in every other, so
    shim_test still builds and the mutant is judged by shim_test_forceinh."""
    return "#if GI_FORCE_INHIBIT\n" + on + ("#else\n" + off if off else "") + "#endif\n"


MUT = {
 "M2_no_diag_deferral": ("firmware/main/gen_inhibit_core.c", [(
  "    if (st->ic.tx_pending)\n    {\n        /* fall through to the interlocks; the page goes out next tick */\n    }\n    else if (",
  "    if (0)\n    {\n    }\n    else if (")]),
 "M4_quiesce_self_off_removed": ("firmware/main/gen_inhibit.c", [(
  "        gm_bus_lost(&s_core, GM_N, GI_SELF_OFF_QUIESCE);\n",
  "        gm_bus_lost(&s_core, GM_N, GI_SELF_OFF_NONE);\n")]),
 "M5_rx_error_self_off_removed": ("firmware/main/gi_inhibit_module.c", [(
  "    st->self_off = why;\n", "    (void)why;\n")]),
 "M6_passive_builds_frame": ("firmware/main/gi_intercept.c", [(
  "        ic->would_tx++;\n        return GI_ABORT_NONE;", "        ic->would_tx++;")]),
 "M7_no_predrain": ("firmware/main/gen_inhibit.c", [(
  "            (void)twai_port_poll_alerts();\n            (void)twai_port_take_tx_failed();",
  "            ")]),
 "N1_completion_off_by_one": ("firmware/main/gen_inhibit.c", [(
  "    return info.tx_pending != 0;", "    return info.tx_pending > 1;")]),
 "N3_bringup_failure_ignored": ("firmware/main/gen_inhibit.c", [(
  "        const esp_err_t up = can_port_stock_enable();\n        if (up != ESP_OK)",
  "        const esp_err_t up = can_port_stock_enable();\n        if (0 && up != ESP_OK)")]),
 "N4_observe_not_listen_only": ("firmware/main/gen_inhibit.c", [(
  "    const bool want_listen_only = (want == GM_PORT_LISTEN_ONLY);",
  "    const bool want_listen_only = false;")]),
 "N5_quiesce_does_not_wait": ("firmware/main/gen_inhibit.c", [(
  "        if (served)",
  "        if (1)")]),
 "N6_offset_limit_relaxed": ("firmware/main/gi_inhibit_dev.c", [(
  "    if (offset_us > 4000)", "    if (offset_us > 40000)")]),
 "N7_skip_trip_ignored": ("firmware/main/gi_intercept.c", [(
  "    return (trip && live) ? GI_ABORT_SKIPS : GI_ABORT_NONE;",
  "    (void)trip; (void)live;\n    return GI_ABORT_NONE;")]),
 "T1_credit_never_held": ("firmware/main/gen_inhibit.c", [(
  "            gs_rx_dequeued(&s_sched, rx.identifier == GI_VCM_ID, rx_waiting);",
  "            gs_rx_dequeued(&s_sched, rx.identifier == GI_VCM_ID, 0u);")]),
 "T2_waiting_never_read": ("firmware/main/gen_inhibit.c", [(
  "            gs_timed_in_flight(&s_sched) ? can_msgs_to_rx() : 0;",
  "            gs_timed_in_flight(&s_sched) ? 0u : 0u;")]),
 # Spec 7 trip 7's decision with frames waiting, and spec 11's probe on the
 # same path (user, 2026-11-23). T3 and T4 are the reviewer's: the count order
 # and the dequeue limit. gi_sched.c is compiled into the shim as shipped.
 "T3_count_before_completion": ("firmware/main/gi_sched.c", [
  ("static void see_departure(gs_t *s, int64_t now, bool at_deadline)\n{",
   "static uint32_t g_mut_before;\n"
   "static void see_departure(gs_t *s, int64_t now, bool at_deadline)\n{"),
  ("        waiting = s->hal->rx_waiting(s->hal->ctx);",
   "        waiting = g_mut_before;"),
  ("     */\n    if (s->held && !s->aborting && !credit_held(s)\n"
   "        && !s->hal->outstanding(s->hal->ctx))",
   "     */\n    g_mut_before = s->held ? s->hal->rx_waiting(s->hal->ctx) : 0;\n"
   "    if (s->held && !s->aborting && !credit_held(s)\n"
   "        && !s->hal->outstanding(s->hal->ctx))"),
  ("    const bool late_hold = credit_held(s) && s->credit_hold;",
   "    g_mut_before = s->held ? s->hal->rx_waiting(s->hal->ctx) : 0;\n"
   "    const bool late_hold = credit_held(s) && s->credit_hold;")]),
 "T4_waits_one_frame_more": ("firmware/main/gi_sched.c", [(
  "            s->verdict_left = waiting;",
  "            s->verdict_left = waiting + 1;")]),
 "T5_wait_is_inhibit_only": ("firmware/main/gi_sched.c", [(
  "    return s->held && s->held_class == s->timed_class\n"
  "        && (s->credit_hold || s->verdict_left > 0);",
  "    return s->held && s->held_class == GS_CLASS_INHIBIT\n"
  "        && (s->credit_hold || s->verdict_left > 0);")]),
 "T6_dequeue_never_reported": ("firmware/main/gen_inhibit.c", [(
  "            gs_rx_dequeued(&s_sched, rx.identifier == GI_VCM_ID, rx_waiting);",
  "            (void)rx_waiting;")]),
 # Spec 5.2 item 5, the withdrawal at the latch (reviewer ruling, 2026-11-27).
 # L1 drops the falling-edge check after gi_tick()'s dispatch_emits(), which
 # puts back 3d6e36cf's next-pass withdrawal; case 69 kills it. L2 drops the
 # one after gi_on_frame()'s and SURVIVES, as an equivalent mutant: the loop
 # top's sched_advance() runs its own check a few microseconds later, with
 # nothing blocking in between. Kept as a tripwire on that order, as V08 is.
 "L1_tick_latch_withdrawn_next_pass": ("firmware/main/gen_inhibit.c", [(
  "             * receive below (spec 5.2 item 5; withdraw_fallen()).\n"
  "             */\n"
  "            withdraw_fallen(-1);\n",
  "             * receive below (spec 5.2 item 5; withdraw_fallen()).\n"
  "             */\n")]),
 "L2_frame_latch_withdrawn_at_loop_top": ("firmware/main/gen_inhibit.c", [(
  "            /* The same for a release or a trip gi_on_frame() latched. */\n"
  "            withdraw_fallen(-1);\n",
  "            /* The same for a release or a trip gi_on_frame() latched. */\n")]),
 # Round 3 (reviewing session, 2026-09-25) mutated the CORE. These four were
 # real survivors and now have scenarios; K01 and K12 were judged equivalent and
 # are not here -- K01's reasoning is recorded in gi_sig_alive_since()'s comment.
 "K06_rearm_keeps_abort_latch": ("firmware/main/gi_inhibit.c", [(
  "    inh->abort_latched = false;\n    inh->rpm_over = false;",
  "    inh->rpm_over = false;")]),
 # K08's text moved on 2026-12-08: the key-on reset of fb_ever and rpm_ever is
 # above the "nothing was latched" return now (spec 7.1, Q39).
 "K08_keyon_keeps_rpm_ever": ("firmware/main/gi_inhibit.c", [(
  "    inh->fb_ever       = false;\n    inh->rpm_ever      = false;\n",
  "    inh->fb_ever       = false;\n")]),
 "K17_soc_threshold_le": ("firmware/main/gi_inhibit.c", [(
  "            if (raw < cfg->soc_min_raw)",
  "            if (raw <= cfg->soc_min_raw)")]),
 "K21_soc_recovery_unlatches": ("firmware/main/gi_inhibit.c", [(
  "            else\n            {\n                inh->soc_low_count = 0;\n            }",
  "            else\n            {\n                inh->soc_low_count = 0;\n                inh->disabled = false;\n            }")]),
 # ---- ROUND 6: the shim -> driver copy boundary ---------------------------
 #
 # Every one of these lives in dispatch_emits(), in the four lines that copy a
 # gi_frame_t into a twai_message_t. Five of them survived EVERY suite on
 # 2026-09-25 -- goldens, passive_diff, invariants and E1 alike -- because all
 # four watch the CORE's emit list, which is upstream of the copy and was
 # correct in every case. Nothing anywhere asserted what the driver was handed.
 #
 # V04 and V05 are the two that would matter on the truck. V04 sends the
 # inhibit on a 29-bit identifier: the GENE inverter filters on the 11-bit
 # 0x051 and never sees it, so the VCM's torque stands while tx_ok counts up
 # and every diag page reports a healthy inhibit. V05 makes the controller
 # deliver our own frame back to us; the worker cannot tell it from the VCM's
 # and answers it, which is received, and answered.
 #
 # They are killed by the wire invariant in shim_harness.c, which checks every
 # frame handed to twai_transmit(), and -- for V05 -- by the reactive-ratio
 # check in shim_test.c's teardown, which catches the loop by its behaviour
 # rather than by the flag that caused it.

 "V01_rtr_set": ("firmware/main/gen_inhibit.c", [(
  COPY, COPY + PREFIX + "tx.rtr = 1;")]),

 "V02_dlc_8_not_6": ("firmware/main/gen_inhibit.c", [(
  "    tx.data_length_code = f->dlc;",
  "    tx.data_length_code = 8;")]),

 "V03_memcpy_6_of_8": ("firmware/main/gen_inhibit.c", [(
  "    memcpy(tx.data, f->data, 8);",
  "    memcpy(tx.data, f->data, 6);")]),

 "V04_extd_set": ("firmware/main/gen_inhibit.c", [(
  COPY, COPY + PREFIX + "tx.extd = 1;")]),

 "V05_self_set": ("firmware/main/gen_inhibit.c", [(
  COPY, COPY + PREFIX + "tx.self = 1;")]),

 "V06_probe_ignores_offset": ("firmware/main/gen_inhibit.c", [(
  "        if (f->have_due)", "        if (0)")]),

 "V07_single_shot": ("firmware/main/gen_inhibit.c", [(
  COPY, COPY + PREFIX + "tx.ss = 1;")]),
 # These three are the reviewing session's own round-6 mutations, carried over
 # rather than paraphrased. They reach past the copy boundary into what the
 # diag and probe frames SAY, and into which modes may emit at all.
 #
 # V08 AND V09 BOTH SURVIVE, and both are equivalent mutants rather than
 # coverage gaps. They have the same shape: each edits an OUTER guard that sits
 # in front of a standing INNER one, so removing it changes nothing.
 #
 #   V08  dispatch_emits() skips gi_on_tx_result() for a diag frame. Remove
 #        that and gi_on_tx_result() STILL returns early for GI_TX_DIAG, in
 #        gi_intercept.c. Nothing downstream can tell.
 #   V09  removes gi_tick()'s return while no module wants the bus, and
 #        diag_step()'s while no armed module has pages. The worker still never
 #        calls gi_tick() while no module wants the bus: it `continue`s first.
 #        And each module of the list has pages, so while one is armed the
 #        pages go out anyway (spec 10; engine-monitor SPEC M8.3).
 #
 # V09 was caught for a short time (the run on c39dccb7, 2026-12-31): the
 # engine monitor had no pages yet, so the mutant's pages were wrong while it
 # was armed alone. A module with no pages would make V09 fail again.
 #
 # Kept in the set for the reason K21 is: each is a tripwire on the inner
 # guard. The day the inner one moves, the outer one stops being redundant and
 # these two start failing, which is exactly when someone needs to know.
 #
 # ONE REAL GAP IS VISIBLE IN V09: gi_tick()'s guard is unreachable from the
 # DRIVER, but the host harness in ../gen_inhibit_host calls the pure core
 # directly and could reach it. No scenario there ticks with every module off,
 # so nothing tests what the core does if asked to. That is a small gap in the
 # host suite, not in the shim.

 # The `continue` that keeps a diag frame's result away from the core. Without
 # it a diag completion is reported as an inhibit's -- the dc571cb
 # mis-crediting class, arriving by a different route.
 # Since the gi_sched switchover the same `continue` also skips the probe,
 # which is reported at handover instead, so only the diag half is removed.
 "V08_diag_fed_to_core": ("firmware/main/gen_inhibit.c", [(
  "        if (f->kind == GI_TX_DIAG || f->kind == GI_TX_PROBE)",
  "        if (f->kind == GI_TX_PROBE)")]),

 # Diag pages emitted with every module off, when the device is meant to be
 # silent. Survives (above).
 "V09_diag_in_off_mode": ("firmware/main/gen_inhibit_core.c", [(
  "    if (!gi_bus_wanted(st))\n    {\n        return;\n    }\n    record_errors(", "    record_errors("), (
  "    if (!pages_wanted(st))\n", "    if (0)\n")]),

 # The probe's offset field zeroed. It still waits the right length of time --
 # only its report of that is wrong, which no timing assertion can see. Since
 # stage (b) batch 2 the field is packed through the DBC table (spec 10), so
 # the anchor is its GI_PUT_CAP; 0u keeps the macro's unsigned check happy.
 "V10_probe_offset_byte": ("firmware/main/gi_inhibit_module.c", [(
  "    GI_PUT_CAP(v, WICAN_Probe, probe_offset_us, st->offset_us);",
  "    GI_PUT_CAP(v, WICAN_Probe, probe_offset_us, 0u);")]),
 # ---- THE 2026-09-25 RULINGS ----------------------------------------------
 #
 # Each ruling changed behaviour, so each needs a mutation showing that a test
 # would notice it going away. W01 and W02 are the two that produced golden
 # changes; W03 and W04 guard the numbers rather than the shape.

 # Ruling 1: 0x617 back on the common 0.5 s window. This is the state the
 # firmware was in yesterday, and the one that latched the inhibit off for a
 # whole key cycle on a 300 ms bus glitch while blaming 0x617 for it.
 # Caught by bus-dropout-450-fault-worst-phase, which is written to sit 70 ms
 # inside the 1.0 s window at 0x617's worst phase.
 "W01_fault_window_back_to_fresh_us": ("firmware/main/gen_inhibit_core.c", [(
  'c->fault_fresh_us = 1000000;    /* 0x617 only; spec 7 "Freshness" */',
  'c->fault_fresh_us = 500000;')]),

 # Ruling 1, the subtler half: stale judged on 1.0 s but the EVIDENCE test
 # still asking for an 0x051 after 0.5 s. That is a different and much weaker
 # rule than spec 7 states, and it is the mistake the call site's comment
 # exists to warn against -- so it needs a mutation rather than a comment.
 "W02_evidence_window_mismatch": ("firmware/main/gi_inhibit.c", [(
  """        && gi_sig_alive_since(sig, sig->have_fault, sig->seen_fault,
                              (int64_t)cfg->fault_fresh_us))""",
  """        && gi_sig_alive_since(sig, sig->have_fault, sig->seen_fault,
                              (int64_t)cfg->fresh_us))""")]),

 # Ruling 2: the GENE family ordering put back the way it was, by making the
 # inverter trip fire only when 0x054 is ALSO still fresh -- which is the
 # behaviour the old ordering produced whenever both went quiet together.
 # Caught by gene-family-quiet-together; gene-rpm-stale-while-fb-fresh proves
 # the other direction is not broken by the fix.
 "W03_gene_order_reverted": ("firmware/main/gi_inhibit.c", [(
  "    if (inh->fb_ever && !gi_sig_fresh(sig->have_fb, sig->seen_fb, now, w)",
  """    if (inh->fb_ever && gi_sig_fresh(sig->have_rpm, sig->seen_rpm, now, w)
        && !gi_sig_fresh(sig->have_fb, sig->seen_fb, now, w)""")]),

 # Ruling 3: the debounce count. The behaviour was already pinned by
 # low-soc-debounce; what changed today is that spec 6.2 states the number, so
 # config_vs_spec can trace it. Both should object -- the scenario because four
 # readings now release, the build check because 4 != 5.
 "W04_soc_debounce_4": ("firmware/main/gen_inhibit_core.c", [(
  "c->soc_debounce = 5;", "c->soc_debounce = 4;")]),

 # The gate review fixes (gen-inhibit reviewer's batch of 2026-12-08). G1 is
 # F2 as it was: the once-heard flags reset only by a key-on that lifts a
 # latch (case 71). G2 and G3 take out F7's gate test or move its boundary
 # (case 72). G4 takes out Q41's guard (case 74), G5 shortens it to 1 s (case
 # 74). G6 and G7 take out condition 10's two halves (cases 75, 76).
 "G1_keyon_once_heard_only_on_a_latch": ("firmware/main/gi_inhibit.c", [(
  "    inh->fb_ever       = false;\n    inh->rpm_ever      = false;\n", ""), (
  "    if (!inh->abort_latched && !inh->disabled)\n    {\n        return;                 /* nothing was latched */\n    }\n",
  "    if (!inh->abort_latched && !inh->disabled)\n    {\n        return;                 /* nothing was latched */\n    }\n    inh->fb_ever       = false;\n    inh->rpm_ever      = false;\n")]),
 "G2_gate_ignores_soc": ("firmware/main/gi_inhibit.c", [(
  "    if (inh->soc_gate_raw < cfg->soc_min_raw)\n",
  "    if (0)\n")]),
 "G3_gate_soc_le": ("firmware/main/gi_inhibit.c", [(
  "    if (inh->soc_gate_raw < cfg->soc_min_raw)\n",
  "    if (inh->soc_gate_raw <= cfg->soc_min_raw)\n")]),
 "G4_no_wake_guard": ("firmware/main/gi_inhibit.c", [(
  "    return inh->soc_valid\n        && (now - inh->soc_wake_at) >= cfg->soc_wake_guard_us;\n",
  "    return inh->soc_valid;\n")]),
 "G5_wake_guard_1s": ("firmware/main/gen_inhibit_core.c", [(
  "c->soc_wake_guard_us = 1500000;", "c->soc_wake_guard_us = 1000000;")]),
 "G6_image_state_ignored": ("firmware/main/gen_inhibit.c", [(
  "                || state != ESP_OTA_IMG_PENDING_VERIFY)\n",
  "                || 1)\n")]),
 "G7_radio_ignored": ("firmware/main/gen_inhibit.c", [(
  "    s_core.boot_writes_pending = !(s_image_settled && s_radio_started);\n",
  "    s_core.boot_writes_pending = !s_image_settled;\n")]),
 # Spec 7 trip 6's error events and spec 11's ctr_bad (user, 2026-12-10, Q58,
 # Q61, Q62 and Q64), cases 77-81. E1 chains the window: it is measured from
 # the latest interrupt, not the event's first (cases 77, 80). E2 drops the
 # first-good-frame gate (78, 79); E3 keeps it open across a driver start (78,
 # 79). E4 judges a frame-and-error interrupt's error before its frame (78).
 # E5 makes "within W" strict (77). E6 hands the core the raw count, not the
 # events (79, 80). E7 counts a jump after 0x051 was stale (81).
 "E1_window_chained": ("firmware/main/gi_intercept.c", [(
  "    if (ev->in_event && (t_us - ev->ev_start_us) <= w_us)\n    {\n        return;\n    }",
  "    if (ev->in_event && (t_us - ev->ev_start_us) <= w_us)\n    {\n        ev->ev_start_us = t_us;\n        return;\n    }")]),
 "E2_no_first_frame_gate": ("firmware/main/gi_intercept.c", [(
  "    if (!ev->gate_open)\n    {\n        ev->dropped++;",
  "    if (0)\n    {\n        ev->dropped++;")]),
 "E3_gate_kept_at_start": ("firmware/main/gi_intercept.c", [(
  "    ev->gate_open = false;\n    ev->in_event  = false;",
  "    ev->in_event  = false;")]),
 "E4_error_before_frame": ("firmware/main/gi_intercept.c", [
  ("    if (rx_frame)\n    {\n        ev->gate_open = true;\n    }\n    if (!bus_error)\n    {\n        return;\n    }",
   "    if (!bus_error)\n    {\n        ev->gate_open = ev->gate_open || rx_frame;\n        return;\n    }"),
  ("    if (!ev->gate_open)\n    {\n        ev->dropped++;\n        return;",
   "    if (!ev->gate_open)\n    {\n        ev->dropped++;\n        ev->gate_open = rx_frame;\n        return;")]),
 "E5_window_strict": ("firmware/main/gi_intercept.c", [(
  "(t_us - ev->ev_start_us) <= w_us)", "(t_us - ev->ev_start_us) < w_us)")]),
 "E6_raw_count_to_core": ("firmware/main/gen_inhibit.c", [(
  "        b->bus_error_count = errev_since_install();",
  "        b->bus_error_count = st.bus_errors - s_at_install.bus_errors;")]),
 "E7_ctr_jump_after_stale": ("firmware/main/gi_intercept.c", [(
  "            else if (!stale_051)                       ic->ctr_steps_bad++;",
  "            else                                       ic->ctr_steps_bad++;")]),
 # Spec 11's decide histogram (user, 2026-12-12, Q68), case 82. E8 records it
 # in every mode, not only INHIBIT and PASSIVE.
 "E8_decide_every_mode": ("firmware/main/gen_inhibit_core.c", [(
  "    if (id != GI_VCM_ID || !gi_mode_decides(mode))\n",
  "    if (id != GI_VCM_ID)\n")]),
 # Spec 11's boot_sha256 (user, 2026-12-12, Q74), case 83. E9 reads the
 # bootloader on every page; E10 asks for the appended digest (PART_TYPE_APP);
 # E11 hashes the whole region, not the header's length; E12 makes it at init,
 # on the boot path; E13 retries after a failure.
 "E9_boot_sha_every_page": ("firmware/main/gi_page.c", [(
  "    if (s_boot_sha_read)\n    {\n        return;\n    }\n", "")]),
 "E10_boot_sha_app_digest": ("firmware/main/gi_page.c", [(
  "                                                  PART_TYPE_DATA, sha)",
  "                                                  PART_TYPE_APP, sha)")]),
 "E11_boot_sha_whole_region": ("firmware/main/gi_page.c", [(
  "bootloader_common_get_sha256_of_partition(region.offset, md.image_len,",
  "bootloader_common_get_sha256_of_partition(region.offset, region.size,")]),
 "E12_boot_sha_at_init": ("firmware/main/gi_page.c", [(
  "    s_boot_sha_ok   = false;\n",
  "    s_boot_sha_ok   = false;\n    boot_sha256_once();\n")]),
 "E13_boot_sha_retried": ("firmware/main/gi_page.c", [(
  "    s_boot_sha_read = true;\n", "")]),
 # Spec 6.5's force-inhibit (user, 2026-12-13, Q87 to Q91), cases 85-92 in
 # shim_test_forceinh. E14 M mode releases anyway; E15 a key-on leaves it on;
 # E16 a key-on turns it off only when it lifts a latch; E17 an arm turns it
 # off; E18 it also stops the low-SoC release; E19 turning it on lifts an
 # m_mode latch; E20 the poster applies it, not the worker; E21 it is on at
 # boot; E22 it holds in INHIBIT only, not in PASSIVE's dry run.
 "E14_force_m_mode_releases": ("firmware/main/gi_inhibit.c", [(
  "        if (pos == GI_MMODE_VALUE && !inh->force_inhibit)\n",
  "        if (pos == GI_MMODE_VALUE)\n")]),
 "E15_force_kept_at_key_on": ("firmware/main/gi_inhibit.c", [(
  "    inh->force_inhibit = false;\n", "")]),
 "E16_force_off_only_with_a_latch": ("firmware/main/gi_inhibit.c", [(
  "    inh->force_inhibit = false;\n", ""), (
  "    inh->disable_code  = GI_DISABLE_NONE;\n",
  "    inh->disable_code  = GI_DISABLE_NONE;\n" + _IF_FORCE("    inh->force_inhibit = false;\n"))]),
 "E17_force_off_at_arm": ("firmware/main/gen_inhibit_core.c", [(
  "    st->other_frames = 0;\n",
  "    st->other_frames = 0;\n" + _IF_FORCE("    st->inh.force_inhibit = false;\n"))]),
 "E18_force_stops_low_soc": ("firmware/main/gi_inhibit.c", [(
  "            if (raw < cfg->soc_min_raw)\n",
  _IF_FORCE("            if (raw < cfg->soc_min_raw && !inh->force_inhibit)\n",
            "            if (raw < cfg->soc_min_raw)\n"))]),
 "E19_force_lifts_m_mode": ("firmware/main/gi_inhibit_module.c", [(
  "    st->inh.force_inhibit = on;     /* spec 6.5; see the header */\n",
  "    st->inh.force_inhibit = on;\n    if (on) { st->inh.disabled = false; "
  "st->inh.disable_code = GI_DISABLE_NONE; }\n")]),
 "E20_force_not_by_the_worker": ("firmware/main/gi_inhibit_dev.c", [(
  "    return gm_request(GM_INHIBIT, REQ_INH_FORCE, on ? 1 : 0, 0);\n",
  "    gi_set_force_inhibit(&s_core, on);\n    return ESP_OK;\n")]),
 "E21_force_on_at_boot": ("firmware/main/gen_inhibit_core.c", [(
  "    memset(st, 0, sizeof(*st));\n",
  "    memset(st, 0, sizeof(*st));\n" + _IF_FORCE("    st->inh.force_inhibit = true;\n"))]),
 "E22_force_inhibit_only": ("firmware/main/gi_inhibit_module.c", [(
  "    gi_inh_take(&st->inh, &st->sig, &st->cfg, rx->id, rx->dlc, rx->data,\n                rx->news, rx->t_us, ev);\n",
  _IF_FORCE("    const bool forced = st->inh.force_inhibit;\n"
            "    st->inh.force_inhibit = forced && st->mode == GI_INHIBIT;\n")
  + "    gi_inh_take(&st->inh, &st->sig, &st->cfg, rx->id, rx->dlc, rx->data,\n                rx->news, rx->t_us, ev);\n"
  + _IF_FORCE("    st->inh.force_inhibit = forced;\n"))]),
 # Spec 6.5, "a miss still stands down" (user, 2026-12-13), cases 91 and 92:
 # E23 force-inhibit stops trip 4 (engine turning); E24 it stops trip 1 (the
 # VCM fault).
 "E23_force_stops_trip4": ("firmware/main/gi_inhibit.c", [(
  "    if (sig->gene_rpm >= cfg->start_abort_rpm)\n",
  _IF_FORCE("    if (sig->gene_rpm >= cfg->start_abort_rpm && !inh->force_inhibit)\n",
            "    if (sig->gene_rpm >= cfg->start_abort_rpm)\n"))]),
 "E24_force_stops_trip1": ("firmware/main/gi_inhibit.c", [(
  "    if (sig->vcm_fault == GI_FAULT_ACTIVE)\n    {\n"
  "        gi_inh_abort(inh, GI_ABORT_VCM_FAULT",
  _IF_FORCE("    if (sig->vcm_fault == GI_FAULT_ACTIVE && !inh->force_inhibit)\n",
            "    if (sig->vcm_fault == GI_FAULT_ACTIVE)\n")
  + "    {\n        gi_inh_abort(inh, GI_ABORT_VCM_FAULT")]),
 # Spec 7 trip 6, "any 10 error frames within 10 s of each other, wherever
 # they fall in time" (the tester's g57 norm-wide, 2026-12-13), cases 93 to
 # 95: E25 the verdict follows only the newest ten again (a frame whose run
 # does not qualify forgets the burst), the defect on a4e4d3d4; E26 the
 # verdict scans every run of ten still in the ring, which loses a burst whose
 # oldest frame has left it; E27 a key-on keeps the burst (spec 7: only a
 # key-on clears the history, so it must).
 "E25_trip6_newest_ten_only": ("firmware/main/gi_intercept.c", [(
  "                ic->have_err_burst = true;\n            }\n",
  "                ic->have_err_burst = true;\n            }\n"
  "            else\n            {\n                ic->have_err_burst = false;\n            }\n")]),
 "E26_trip6_ring_scan": ("firmware/main/gi_intercept.c", [(
  "    return ic->have_err_burst\n"
  "           && (now - ic->err_burst_at) <= cfg->err_window_us;\n",
  "    for (uint32_t k = cfg->err_min_trip; k <= (uint32_t)ic->err_n; k++)\n"
  "    {\n"
  "        const uint32_t ring = (uint32_t)GI_ERR_RING;\n"
  "        const uint8_t nw = (uint8_t)(((uint32_t)ic->err_head + ring\n"
  "                                      - (k - cfg->err_min_trip) - 1u) % ring);\n"
  "        const uint8_t od = (uint8_t)(((uint32_t)ic->err_head + ring - k) % ring);\n"
  "        if ((ic->err_at[nw] - ic->err_at[od]) <= cfg->err_window_us\n"
  "            && (now - ic->err_at[nw]) <= cfg->err_window_us)\n"
  "        {\n"
  "            return true;\n"
  "        }\n"
  "    }\n"
  "    return false;\n")]),
 "E27_trip6_burst_kept_at_key_on": ("firmware/main/gi_intercept.c", [(
  "    ic->have_err_burst = false;\n", "")]),
 # Spec 7 trip 6's 200 and spec 11's history depth of 200 (user, 2026-12-13,
 # Q95), cases 42 and 79: E28 the threshold back to 10; E29 the ring back to
 # 16, which also clamps the threshold to 16; E30 the page's err_n search one
 # short.
 "E28_trip6_threshold_10": ("firmware/main/gen_inhibit_core.c", [(
  "    c->err_min_trip  = 200;\n", "    c->err_min_trip  = 10;\n")]),
 "E29_trip6_ring_16": ("firmware/main/gi_intercept.h", [(
  "#define GI_ERR_RING 200\n", "#define GI_ERR_RING 16\n")]),
 "E30_err_n_search_one_short": ("firmware/main/gi_intercept.c", [(
  "    out->n = lo;\n", "    out->n = (lo > 0u) ? lo - 1u : 0u;\n")]),
 # Spec 6.6's failed-start release, gate condition 11 and trip 5 for 0x5A0
 # (user, 2026-12-15, Q96), and 0x5A0's 1.0 s window (Q98), cases 96 to 100:
 # E31 the threshold 91 and E32 "more than 90" (case 96); E33 no freshness
 # test in condition 11 (only the no-B5 test left, 2026-12-16; case 107)
 # and E34 condition 11 checked late, after condition 2 (case 97); E35 no
 # trip 5 for 0x5A0 and E36 no evidence rule for it (case 98); E37 the 0.5 s
 # window (cases 98, 99); E38 the evidence test on 0.5 s while the stale test
 # is on 1.0 s, as W02 is for 0x617 (case 98); E39 force-inhibit stops the
 # release (case 100, shim_test_forceinh).
 "E31_fail_count_threshold_91": ("firmware/main/gen_inhibit_core.c", [(
  "    c->fail_count_release = 90;\n", "    c->fail_count_release = 91;\n")]),
 "E32_fail_count_more_than": ("firmware/main/gi_inhibit.c", [(
  "        if (count >= cfg->fail_count_release && !inh->hold)\n",
  "        if (count > cfg->fail_count_release && !inh->hold)\n")]),
 "E33_gate_no_condition_11": ("firmware/main/gi_inhibit.c", [(
  "    if (!gi_sig_fresh(sig->have_failcount, sig->seen_failcount, now,\n"
  "                      cfg->failcount_fresh_us)\n"
  "        || !sig->have_fail_count_val)\n    {\n"
  "        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;",
  "    if (!sig->have_fail_count_val)\n    {\n"
  "        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;")]),
 "E34_gate_condition_11_late": ("firmware/main/gi_inhibit.c", [
  ("    if (!gi_sig_fresh(sig->have_failcount, sig->seen_failcount, now,\n"
   "                      cfg->failcount_fresh_us)\n"
   "        || !sig->have_fail_count_val)\n    {\n"
   "        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;\n        return false;\n    }\n",
   ""),
  ("    if (!boot_writes_done)\n",
   "    if (!gi_sig_fresh(sig->have_failcount, sig->seen_failcount, now,\n"
   "                      cfg->failcount_fresh_us)\n"
   "        || !sig->have_fail_count_val)\n    {\n"
   "        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;\n        return false;\n    }\n"
   "    if (!boot_writes_done)\n")]),
 "E35_trip5_no_5a0": ("firmware/main/gi_inhibit.c", [(
  "        && gi_sig_alive_since(sig, sig->have_failcount, sig->seen_failcount,\n"
  "                              cfg->failcount_fresh_us))",
  "        && 0)")]),
 "E36_trip5_5a0_no_evidence": ("firmware/main/gi_inhibit.c", [(
  "        && gi_sig_alive_since(sig, sig->have_failcount, sig->seen_failcount,\n"
  "                              cfg->failcount_fresh_us))",
  "        && 1)")]),
 "E37_5a0_window_half": ("firmware/main/gen_inhibit_core.c", [(
  "    c->failcount_fresh_us = 1000000;", "    c->failcount_fresh_us = 500000;")]),
 "E38_5a0_evidence_window_mismatch": ("firmware/main/gi_inhibit.c", [(
  "        && gi_sig_alive_since(sig, sig->have_failcount, sig->seen_failcount,\n"
  "                              cfg->failcount_fresh_us))",
  "        && gi_sig_alive_since(sig, sig->have_failcount, sig->seen_failcount,\n"
  "                              cfg->fresh_us))")]),
 "E39_force_stops_fail_count": ("firmware/main/gi_inhibit.c", [(
  "        if (count >= cfg->fail_count_release && !inh->hold)\n",
  _IF_FORCE("        if (count >= cfg->fail_count_release && !inh->hold && !inh->force_inhibit)\n",
            "        if (count >= cfg->fail_count_release && !inh->hold)\n"))]),
 # Spec 6.7's hold and gate condition 11's B5 test (user, 2026-12-16, Q99 to
 # Q104), cases 101 to 106: E40 the hold does not stop the 6.6 release, E45
 # no 0x7F8 B1 bit4, E47 the page's hold always 0 and E51 the poster sets it
 # itself, outside the worker and before the slot (case 101); E48 the hold
 # stops the M-mode release (case 102), E49 the low-SoC release (case 103)
 # and E50 trip 5 for 0x5A0 (case 104); E41 a key-on leaves the hold on and
 # E46 turning it on clears a fail_count latch (case 105); E42 no B5 test in
 # condition 11, E43 the test ignores the hold and E44 "more than 90"
 # (case 106); E52 the gate passes with no B5 seen since boot, and E53 the
 # hold waives that (reviewer, 2026-12-16; case 107).
 "E40_hold_ignored_by_release": ("firmware/main/gi_inhibit.c", [(
  "        if (count >= cfg->fail_count_release && !inh->hold)\n",
  "        if (count >= cfg->fail_count_release)\n")]),
 "E41_hold_kept_at_key_on": ("firmware/main/gi_inhibit.c", [(
  "    inh->hold = false;\n", "")]),
 "E42_gate_no_b5_check": ("firmware/main/gi_inhibit.c", [(
  "    if (!inh->hold && sig->last_fail_count >= cfg->fail_count_release)\n",
  "    if (0 && sig->last_fail_count >= cfg->fail_count_release)\n")]),
 "E43_gate_b5_ignores_hold": ("firmware/main/gi_inhibit.c", [(
  "    if (!inh->hold && sig->last_fail_count >= cfg->fail_count_release)\n",
  "    if (sig->last_fail_count >= cfg->fail_count_release)\n")]),
 "E44_gate_b5_more_than": ("firmware/main/gi_inhibit.c", [(
  "    if (!inh->hold && sig->last_fail_count >= cfg->fail_count_release)\n",
  "    if (!inh->hold && sig->last_fail_count > cfg->fail_count_release)\n")]),
 "E52_gate_passes_with_no_b5": ("firmware/main/gi_inhibit.c", [(
  "        || !sig->have_fail_count_val)\n",
  "        || 0)\n")]),
 "E53_hold_waives_no_b5": ("firmware/main/gi_inhibit.c", [(
  "        || !sig->have_fail_count_val)\n",
  "        || (!inh->hold && !sig->have_fail_count_val))\n")]),
 "E45_diag_no_hold_bit": ("firmware/main/gi_inhibit_module.c", [(
  "                                       | (st->inh.hold            ? 0x10 : 0));\n",
  "                                       | 0);\n")]),
 "E46_hold_on_clears_latch": ("firmware/main/gi_inhibit_module.c", [(
  "    st->inh.hold = on;              /* spec 6.7; see the header */\n",
  "    st->inh.hold = on;              /* spec 6.7; see the header */\n"
  "    if (on) { st->inh.disabled = false; st->inh.disable_code = GI_DISABLE_NONE; }\n")]),
 "E47_page_hold_always_0": ("firmware/main/gi_page.c", [(
  "                     st->inh.hold ? 1 : 0,      /* spec 6.7 and 11, 0 or 1 */\n",
  "                     0,      /* spec 6.7 and 11, 0 or 1 */\n")]),
 "E48_hold_stops_m_mode": ("firmware/main/gi_inhibit.c", [(
  "        if (pos == GI_MMODE_VALUE)\n#endif\n",
  "        if (pos == GI_MMODE_VALUE && !inh->hold)\n#endif\n")]),
 "E49_hold_stops_low_soc": ("firmware/main/gi_inhibit.c", [(
  "            if (raw < cfg->soc_min_raw)\n",
  "            if (raw < cfg->soc_min_raw && !inh->hold)\n")]),
 "E50_hold_stops_trip5": ("firmware/main/gi_inhibit.c", [(
  "        gi_inh_abort(inh, GI_ABORT_STALE_FAILCOUNT, now, ev);\n",
  "        if (!inh->hold) gi_inh_abort(inh, GI_ABORT_STALE_FAILCOUNT, now, ev);\n")]),
 "E51_hold_set_by_the_poster": ("firmware/main/gi_inhibit_dev.c", [(
  "    return gm_request(GM_INHIBIT, REQ_INH_HOLD, on ? 1 : 0, 0);\n",
  "    (void)gi_set_hold(&s_core, on);\n"
  "    return gm_request(GM_INHIBIT, REQ_INH_HOLD, on ? 1 : 0, 0);\n")]),
 # Spec 7, the first trip's reason stays (user, 2026-12-28, Q148), case 108:
 # E54 the last trip's reason wins, as before that ruling; E55 a trip after the
 # first raises no event.
 "E54_last_trip_wins": ("firmware/main/gi_inhibit.c", [(
  "    if (!inh->abort_latched)\n    {\n        inh->abort_reason = why;\n    }\n",
  "    inh->abort_reason = why;\n")]),
 "E55_later_trip_no_event": ("firmware/main/gi_inhibit.c", [(
  "    if (!inh->abort_latched)\n    {\n        inh->abort_reason = why;\n    }\n",
  "    if (inh->abort_latched)\n    {\n        return;\n    }\n"
  "    inh->abort_reason = why;\n")]),
 # The worker's copy for the page (spec 11) and two cores (spec 3, 7 trip 6;
 # user, 2026-12-29, Q165), cases 109 to 114. P01 the worker never serves it,
 # P02 only while armed, P03 the page does not wake it (case 109); P04 the wait
 # is 2 s, P05 the unanswered page has the last copy's uptime_ms, P06 it says it
 # was answered (case 110); P07 the stock receive asks nobody (case 111); P08 ownership ends
 # before the teardown and P09 it ignores the driver we brought up (case 112);
 # P10 the worker on the network core, which fails in the two-core build only
 # (case 113); P11 the interrupt takes no lock (case 114).
 "P01_page_never_served": ("firmware/main/gi_page.c", [(
  "        (void)state_copy_serve(s_page_copy);\n", "")]),
 "P02_page_served_only_armed": ("firmware/main/gi_page.c", [(
  "        (void)state_copy_serve(s_page_copy);\n",
  "            if (s_core.mode != GI_OFF) (void)state_copy_serve(s_page_copy);\n")]),
 "P03_page_does_not_wake": ("firmware/main/gi_page.c", [(
  "    (void)ctx;\n    worker_wake();\n", "    (void)ctx;\n")]),
 "P04_page_waits_2s": ("firmware/main/gi_page.c", [(
  "#define GI_PAGE_WAIT_MS 1000\n", "#define GI_PAGE_WAIT_MS 2000\n")]),
 "P05_unanswered_page_old_uptime": ("firmware/main/gi_page.c", [(
  "page_own_json(esp_timer_get_time(), buf + m,", "page_own_json(s_page.t_now, buf + m,")]),
 "P06_unanswered_page_says_true": ("firmware/main/gi_page.c", [(
  "{\\\"worker_answered\\\":false,", "{\\\"worker_answered\\\":true,")]),
 "P07_stock_receive_not_refused": ("firmware/main/gen_inhibit.c", [(
  "    ops.receive = stock_receive;\n", "    (void)stock_receive;\n")]),
 "P08_ownership_ends_before_teardown": ("firmware/main/gen_inhibit.c", [(
  "                worker_teardown();      /* spec 8.1 rows 6 and 7 */\n",
  "                s_we_enabled_bus = false;\n"
  "                worker_teardown();      /* spec 8.1 rows 6 and 7 */\n")]),
 "P09_ownership_ignores_our_driver": ("firmware/main/gen_inhibit.c", [(
  " || s_wstate != GI_WORKER_IDLE || s_we_enabled_bus;", " || s_wstate != GI_WORKER_IDLE;")]),
 "P10_worker_on_the_network_core": ("firmware/main/gen_inhibit.c", [(
  "                            BOARD_CORE_CAN);\n", "                            BOARD_CORE_NET);\n")]),
 "P11_error_interrupt_without_the_lock": ("firmware/main/gen_inhibit.c", [
  ("    taskENTER_CRITICAL_ISR(&s_errev_lock);\n", ""),
  ("    taskEXIT_CRITICAL_ISR(&s_errev_lock);\n", "")]),
 # The bus is ours from before the bring-up (gen-inhibit reviewer, 2026-12-29),
 # case 115: P12 only from after it, as before; P13 still after a failed one.
 "P12_ours_only_after_the_bringup": ("firmware/main/gen_inhibit.c", [
  ("        s_we_enabled_bus = true;\n        const esp_err_t up = can_port_stock_enable();\n",
   "        const esp_err_t up = can_port_stock_enable();\n"
   "        if (up == ESP_OK) s_we_enabled_bus = true;\n")]),
 "P13_ours_after_a_failed_bringup": ("firmware/main/gen_inhibit.c", [(
  "            s_we_enabled_bus = false;\n            ESP_LOGE(",
  "            ESP_LOGE(")]),
 # The wait before a teardown (spec 8.1 rows 5 and 6), case 119: P14 ends at a
 # frame that still awaits arbitration, as before 2026-12-31; P15 aborts such a
 # frame but does not wait for one on the wire.
 "P14_teardown_leaves_a_waiting_frame": ("firmware/main/gen_inhibit.c", [(
  "    while (dev_abort_if_awaiting(NULL) != GS_BUF_EMPTY\n",
  "    while (buf_from_port(twai_port_buf_state()) == GS_BUF_TRANSMITTING\n")]),
 "P15_teardown_waits_for_no_frame": ("firmware/main/gen_inhibit.c", [(
  "    while (dev_abort_if_awaiting(NULL) != GS_BUF_EMPTY\n",
  "    while (dev_abort_if_awaiting(NULL) == GS_BUF_AWAITING\n")]),
 # The engine monitor module on the shim (engine-monitor/SPEC.md, user, 2026-12-30,
 # Q188), shim_test_engmon. Its code is in that build only, so no other suite can
 # judge them. The hook: X01 to X14; the bus and the requests: X15 to X28.
 "X01_one_answer_a_run": ("firmware/main/gi_intercept.c", [(
  "    ic->answered = false;\n", "")]),
 "X02_a_second_answer_of_the_module": ("firmware/main/gi_intercept.c", [(
  "    if (ic->answered)\n    {\n        ic->emit_refused++;\n        return false;\n    }\n", "")]),
 "X03_the_inhibit_answers_after_the_module": ("firmware/main/gi_intercept.c", [(
  "    if (ic->answered)\n    {\n        ic->emit_refused++;\n        return GI_ABORT_NONE;\n    }\n", "")]),
 "X04_the_inhibits_answer_is_the_modules": ("firmware/main/gi_intercept.c", [(
  "    ic->owner    = ic->asking;\n#endif\n", "#endif\n")]),
 "X05_the_modules_trips_go_to_the_inhibit": ("firmware/main/gen_inhibit_core.c", [(
  "    GM_LIST[GM_N > 1 ? owner : 0].sent(", "    GM_LIST[GM_N - 1].sent(")]),
 "X06_no_trip_6_before_the_answer": ("firmware/main/gi_engmon_module.c", [(
  "                           : gi_ic_error_trip(&st->ic, &st->cfg, rx->t_us);\n",
  "                           : GI_ABORT_NONE;\n")]),
 "X07_no_trip_8": ("firmware/main/gi_engmon_module.c", [(
  "    const gi_abort_t why = (rx->dlc < 6)\n", "    const gi_abort_t why = (0)\n")]),
 "X08_no_error_history_with_the_inhibit_off": ("firmware/main/gi_engmon_module.c", [(
  "    return st->em.mode != EM_OFF;\n", "    return false;\n")]),
 "X09_respond_drops_the_history": ("firmware/main/gen_inhibit_core.c", [(
  "        if (GM_LIST[i].records_errors(st))\n",
  "        if (st->mode != GI_OFF ? gi_mode_decides(st->mode) : GM_LIST[i].records_errors(st))\n")]),
 "X10_the_module_is_not_told_of_the_inhibit": ("firmware/main/gi_engmon_module.c", [(
  "    em_set_busy(&st->em, others_answer(st));\n    const bool answers",
  "    const bool answers"), (
  "    em_set_busy(&st->em, others_answer(st));\n    em_tick(", "    em_tick(")]),
 "X11_off_leaves_the_inhibit_live": ("firmware/main/gi_inhibit_module.c", [(
  "    else if (GM_N > 1)\n    {\n        gi_inh_off(&st->inh);\n    }\n", "")]),
 "X12_the_probe_goes_first": ("firmware/main/gm_image.h", [(
  "#define GM_MODULES(X)     X(ENGMON) X(INHIBIT)\n", "#define GM_MODULES(X)     X(INHIBIT) X(ENGMON)\n")]),
 "X13_a_page_any_time_in_a_run": ("firmware/main/gi_engmon_module.c", [(
  "    return em_sending(&st->em);\n", "    return false;\n")]),
 "X14_a_new_install_keeps_the_error_count": ("firmware/main/gi_engmon_module.c", [(
  "        gi_ic_arm(&st->ic);\n        gi_ic_err_reseed(&st->ic);\n", "        gi_ic_arm(&st->ic);\n")]),
 "X15_a_new_install_keeps_the_counts": ("firmware/main/gi_engmon_module.c", [(
  "        gi_ic_arm(&st->ic);\n        gi_ic_err_reseed(&st->ic);\n", "        gi_ic_err_reseed(&st->ic);\n")]),
 "X16_an_arm_keeps_the_last_self_off": ("firmware/main/gi_engmon_module.c", [(
  "        st->self_off      = GI_SELF_OFF_NONE;\n", "")]),
 "X17_a_run_that_ends_leaves_its_answer": ("firmware/main/gi_engmon_module.c", [(
  "    return st->em.run.on;\n", "    return false;\n")]),
 "X18_the_inhibits_off_releases_the_bus": ("firmware/main/gen_inhibit.c", [(
  "        if (!gi_bus_wanted(&s_core))\n        {\n", "        if (s_core.mode == GI_OFF)\n        {\n")]),
 "X19_observe_taken": ("firmware/main/gi_inhibit_dev.c", [(
  "    if (mode == GEN_INHIBIT_OBSERVE && others == GM_PORT_NORMAL)", "    if (0)")]),
 "X20_armed_in_observe": ("firmware/main/gi_engmon_dev.c", [(
  "    if (others == GM_PORT_LISTEN_ONLY)\n", "    if (0)\n")]),
 "X21_a_second_off_starts_the_scheduler_again": ("firmware/main/gi_inhibit_dev.c", [(
  "(s_wstate == GI_WORKER_IDLE || (others != GM_PORT_OFF && s_core.mode == GI_OFF))",
  "(s_wstate == GI_WORKER_IDLE)")]),
 "X22_armed_after_a_failed_reinstall": ("firmware/main/gi_inhibit_dev.c", [(
  "    if (others != GM_PORT_OFF && !can_is_enabled())\n", "    if (0)\n")]),
 "X23_armed_after_receive_errors": ("firmware/main/gen_inhibit_core.c", [(
  "        gm_bus_lost(st, GM_N, GI_SELF_OFF_RX_ERRORS);\n",
  "        gm_inh_bus_lost(st, GI_SELF_OFF_RX_ERRORS);\n")]),
 "X24_armed_after_a_forced_quiesce": ("firmware/main/gen_inhibit.c", [(
  "        gm_bus_lost(&s_core, GM_N, GI_SELF_OFF_QUIESCE);\n",
  "        gm_inh_bus_lost(&s_core, GI_SELF_OFF_QUIESCE);\n")]),
 "X25_a_request_during_an_update": ("firmware/main/gi_engmon_dev.c", [(
  "        return ESP_ERR_NOT_ALLOWED;                     /* spec 8.1 row 12 */\n", "        ;\n")]),
 "X26_the_driver_reinstalled_under_the_inhibit": ("firmware/main/gi_engmon_dev.c", [(
  "            return GEN_INHIBIT_ERR_EM_CONTROLLER;\n", "            ;\n")]),
 "X27_the_bus_kept_after_the_disarm": ("firmware/main/gen_inhibit.c", [(
  "    if (s_wstate == GI_WORKER_IDLE && s_we_enabled_bus)\n    {\n        s_release_bus = true;\n    }\n}\n", "}\n")]),
 "X28_armed_before_the_boots_flash_writes": ("firmware/main/gi_engmon_dev.c", [(
  "    if (st->boot_writes_pending)\n", "    if (0)\n")]),
 # The module's diag frames (engine monitor spec M8.3), cases engmon 22 and 23.
 "X29_five_pages_times_for_seven": ("firmware/main/gen_inhibit_core.c", [(
  "    c->diag_period_ms = GM_DIAG_ROTATION_MS / (uint32_t)page_count();\n", "    c->diag_period_ms = 240;\n")]),
 "X30_no_pages_of_the_module": ("firmware/main/gi_engmon_module.h", [(
  "        .diag_pages = GM_EM_DIAG_PAGES, ", "        .diag_pages = 0, ")]),
 "X31_the_two_frames_swapped": ("firmware/main/gi_engmon_diag.c", [(
  "&em_dbc_messages[n];", "&em_dbc_messages[1 - n];")]),
 "X32_a_wait_shown_in_a_run": ("firmware/main/gi_engmon_diag.c", [(
  "(uint32_t)em_shown_wait(m)", "(uint32_t)m->run.wait")]),
 "X33_the_intercepts_number_with_any_trip": ("firmware/main/gi_engmon_diag.c", [(
  "m->trip == EM_TRIP_INTERCEPT ? m->ic_reason : 0", "m->ic_reason")]),
 "X34_a_speed_below_0_sent_as_the_largest": ("firmware/main/gi_engmon_diag.c", [(
  "from_zero(m->sig.engine_rpm)", "(uint32_t)m->sig.engine_rpm")]),
 "X35_the_torque_with_no_offset": ("firmware/main/gi_engmon_diag.c", [(
  "(m->torque_mnm + TORQUE_OFFSET_MNM)", "(m->torque_mnm)")]),
 "X36_the_cap_rounded_up": ("firmware/main/gi_engmon_diag.c", [(
  "(cap + CAP_OFFSET_MNM)", "(cap + CAP_OFFSET_MNM + CAP_COUNT_MNM - 1)")]),
 "X37_the_running_time_in_ms": ("firmware/main/gi_engmon_diag.c", [(
  "m->running_us / 1000000", "m->running_us / 1000")]),
 "X38_monitors_not_received_shown_as_none": ("firmware/main/gi_engmon_page.c", [(
  "        return EM_MONITORS_NOT_RECEIVED;\n", "        return 0;\n")]),
 # The shared part's calls of the modules (spec 3.4; user, 2026-12-31): Y01 the
 # check comes before the diag page, Y02 a module answers before it has read the
 # frame, Y03 the inhibit's pages never go out.
 "Y01_the_check_before_the_page": ("firmware/main/gen_inhibit_core.c", [(
  "    diag_step(st, now, bus, out);\n    for", "    for"), (
  "            GM_LIST[i].check(st, now, bus, ev);\n        }\n    }\n",
  "            GM_LIST[i].check(st, now, bus, ev);\n        }\n    }\n    diag_step(st, now, bus, out);\n")]),
 "Y02_an_answer_before_the_reading": ("firmware/main/gen_inhibit_core.c", [(
  "        if (GM_LIST[i].take != NULL)\n", "        if (0)\n"), (
  "            GM_LIST[i].decide(st, &rx, out, ev);\n",
  "            GM_LIST[i].decide(st, &rx, out, ev);\n"
  "            if (GM_LIST[i].take != NULL) GM_LIST[i].take(st, &rx, ev);\n")]),
 "Y03_no_page_of_the_inhibit": ("firmware/main/gen_inhibit_core.c", [(
  "        if (GM_LIST[i].diag_pages > 0\n", "        if (GM_LIST[i].diag_pages > 5\n")]),
 # Y04 an ended run also withdraws the other module's answers, Y05 it withdraws
 # nothing in the controller, Y06 a module's object is not on the page, Y07 a
 # request of a module goes to the inhibit.
 "Y04_every_modules_answers_withdrawn": ("firmware/main/gi_sched.c", [(
  "    return GM_N == 1 || owner < 0 || f->owner == owner;\n", "    (void)f;\n    (void)owner;\n    return true;\n")]),
 "Y05_the_held_answer_is_kept": ("firmware/main/gi_sched.c", [(
  "s->held_class == GS_CLASS_INHIBIT && is_from(&s->held_f, owner))",
  "s->held_class == GS_CLASS_INHIBIT && owner < 0)")]),
 "Y06_no_object_of_a_module": ("firmware/main/gi_page.c", [(
  "        if (GM_LIST[i].status_json != NULL)\n", "        if (0)\n")]),
 "Y07_requests_go_to_the_inhibit": ("firmware/main/gen_inhibit.c", [(
  "GM_APPLY[GM_N > 1 ? module : 0](what, value, arg);", "GM_APPLY[GM_INHIBIT](what, value, arg);")]),
 # The page's object twai_port (spec 12.4; user, 2026-12-30, Q199), cases arb 1
 # and arb 2 in shim_test_abortarb: A01 two figures change places, A02 the
 # longest time is another figure, A03 the counts are never read, A04 the web
 # server's task reads them, not the worker.
 "A01_arb_figures_swapped": ("firmware/main/gi_page.c", [(
  "(unsigned long)s_page.arb.aborts_in_arbitration,\n                     (unsigned long)s_page.arb.waits_ran_out,",
  "(unsigned long)s_page.arb.waits_ran_out,\n                     (unsigned long)s_page.arb.aborts_in_arbitration,")]),
 "A02_arb_longest_time_wrong": ("firmware/main/gi_page.c", [(
  "(unsigned long)s_page.arb.free_max_us)", "(unsigned long)s_page.arb.waits_ran_out)")]),
 "A03_arb_counts_not_read": ("firmware/main/gi_page.c", [(
  "    twai_port_abort_arb_counts(&p->arb);\n", "")]),
 "A04_arb_counts_read_by_the_page": ("firmware/main/gi_page.c", [
  ("    twai_port_abort_arb_counts(&p->arb);\n", ""),
  ("    n = gi_clamp(n + snprintf(buf + n, buflen - n,\n                     \",\\\"twai_port\\\":{",
   "    twai_port_abort_arb_counts(&s_page.arb);\n"
   "    n = gi_clamp(n + snprintf(buf + n, buflen - n,\n                     \",\\\"twai_port\\\":{")]),
 # Nothing is loaded while the controller still sends (Q201), cases 117 and 118:
 # Q01 step 4 does not look, Q02 the worker always waits 200 ms, Q03 it looks at
 # every tick past the bound too, Q04 an abort of an earlier arm counts in the
 # longest one, Q05 the buffer is read with no driver installed. Q05 IS EXPECTED
 # TO SURVIVE: no case of any shim build runs the scheduler with the driver down
 # and a frame to hand over (counted, 2026-12-31). The guard is a second wall.
 "Q01_loads_while_transmitting": ("firmware/main/gi_sched.c", [(
  "        if (s->hal->buf_state(s->hal->ctx) == GS_BUF_TRANSMITTING)\n        {\n            return;",
  "        if (0)\n        {\n            return;")]),
 "Q02_answer_waits_for_the_next_frame": ("firmware/main/gen_inhibit.c", [(
  "gs_answer_waits(&s_sched)\n                                   ? 1 :",
  "gs_answer_waits(&s_sched) && 0\n                                   ? 1 :")]),
 "Q03_no_long_wait_past_the_bound": ("firmware/main/gi_sched.c", [(
  "    return s->q[GS_CLASS_INHIBIT].n > 0\n"
  "        && !(s->held && s->held_class == GS_CLASS_INHIBIT && s->aborting\n"
  "             && s->abort_past_bound);",
  "    return s->q[GS_CLASS_INHIBIT].n > 0;")]),
 "Q04_carried_abort_is_counted": ("firmware/main/gi_sched.c", [(
  "    s->abort_carried = aborting;\n", "")]),
 "Q05_buffer_read_without_a_driver": ("firmware/main/gen_inhibit.c", [(
  "    if (!can_is_enabled())\n    {\n        return GS_BUF_EMPTY;",
  "    if (0)\n    {\n        return GS_BUF_EMPTY;")]),
}


def chosen(args):
    """The mutants that `args` name: a label (E1), or a letter for its group (P).
    A name that matches nothing is refused, or a typing error would read as a
    run with nothing wrong."""
    out = {}
    for a in args:
        hit = {n: m for n, m in MUT.items()
               if a in (n.split("_")[0], n.split("_")[0].rstrip("0123456789"))}
        if not hit:
            sys.exit("refused: no mutant is named %s" % a)
        out.update(hit)
    return out


if sys.argv[1:]:
    _all = len(MUT)
    MUT = chosen(sys.argv[1:])
    print("%d of %d mutants: %s" % (len(MUT), _all,
                                    " ".join(n.split("_")[0] for n in MUT)))
# THE COPY HAS NO PINNED CHECKOUT BESIDE IT. The shim finds vtrux/wican through
# wican_ref.py, and the host build finds shared/diag through diag_host.py, both
# relative to the worktree root, which a copy in scratch/ does not have. Until
# 2026-11-23 the host build failed in every copy, rc 2, so every mutant the
# shim suite missed was reported CAUGHT -- N3, K21, V08 and V09, the expected
# survivors of that time, among them (the full run on 30cc9236). So WICANDIR is found once
# from BASE and handed to every make, and the pinned shared/diag goes into each
# copy's shared/diag, the folder diag_host.py takes first (as gi_host_run.sh
# does in its copy).
# THE COPY HAS NO GIT EITHER, so the goldens' diag decoder (tools/bench/
# gi_diag.py) refused every scenario, and the first run with the fix above
# stopped on a red baseline (81 of 81 goldens failed, b50950fd). Each copy
# gets gi_diag's diag_schemas/ export at its root, written from BASE's git, as
# gi_host_run.sh and baseline_host_run.sh do for theirs.
_wr =subprocess.run([sys.executable, "-B", "wican_ref.py"], capture_output=True,
                     text=True, cwd=os.path.join(BASE, "test/gen_inhibit_shim"))
WICANDIR = os.environ.get("WICANDIR") or _wr.stdout.strip()
if not WICANDIR:
    sys.exit("no vtrux/wican checkout: wican_ref.py said: " + _wr.stderr.strip())
DIAGDIR = os.path.join(os.path.dirname(WICANDIR), "diag")
if not os.path.isfile(os.path.join(DIAGDIR, "diag_pack.c")):
    sys.exit("no pinned shared/diag at " + DIAGDIR)
ENV = dict(os.environ, WICANDIR=WICANDIR, PYTHONDONTWRITEBYTECODE="1")
HOST = ("run_tests.py", "passive_diff.py", "invariants.py")
# One shim run takes about a minute on an idle machine. With the other sessions'
# builds beside it, 300 s ran out in a healthy run and ended the whole tool
# (2026-12-31), so the limit is only for a mutant that hangs.
SHIM_LIMIT_S = 1200


def make_copy(d):
    """A copy of BASE at d, with the pinned shared/diag and the diag_schemas/
    export in it, all writable."""
    shutil.copytree(BASE, d)
    shutil.copytree(DIAGDIR, os.path.join(d, "shared", "diag"))
    x = subprocess.run([sys.executable, "-B", os.path.join(BASE, "tools/bench/gi_diag.py"),
                        "export", os.path.join(d, "diag_schemas")],
                       capture_output=True, text=True, env=ENV)
    if x.returncode:
        sys.exit("gi_diag.py export failed (rc %d): %s" % (x.returncode, x.stderr.strip()[-400:]))
    for root, dirs, files in os.walk(os.path.join(d, "shared")):
        for n in dirs + files:
            q = os.path.join(root, n)
            os.chmod(q, os.stat(q).st_mode | stat.S_IWUSR)


def score(d):
    """Build and run the shim suite and the three host suites in the copy at d.
    Returns (rc, output); rc is None when the shim did not build."""
    t = os.path.join(d, "test/gen_inhibit_shim")
    b = subprocess.run(["make", "-s"], cwd=t, capture_output=True, text=True,
                       env=ENV)
    if b.returncode:
        return None, b.stderr[-300:]
    r = subprocess.run(["./shim_test"], cwd=t, capture_output=True, text=True,
                       timeout=SHIM_LIMIT_S, env=ENV)
    out = r.stdout + r.stderr
    rc = r.returncode
    # Spec 6.5's cases are in their own build, with GI_FORCE_INHIBIT on.
    f = subprocess.run(["./shim_test_forceinh"], cwd=t, capture_output=True,
                       text=True, timeout=SHIM_LIMIT_S, env=ENV)
    out += f.stdout + f.stderr
    rc = rc or f.returncode
    # The engine monitor module's cases, in the build that has it.
    e = subprocess.run(["./shim_test_engmon"], cwd=t, capture_output=True,
                       text=True, timeout=300, env=ENV)
    out += e.stdout + e.stderr
    rc = rc or e.returncode
    # The page of the abort-in-arbitration build (spec 12.4) is in its own too.
    f = subprocess.run(["./shim_test_abortarb"], cwd=t, capture_output=True,
                       text=True, timeout=SHIM_LIMIT_S, env=ENV)
    out += f.stdout + f.stderr
    rc = rc or f.returncode
    # The same cases with two cores, the WiCAN Pro's configuration: only if the
    # others passed, because it takes as long as shim_test does.
    if not rc:
        q = subprocess.run(["./shim_test_pro"], cwd=t, capture_output=True,
                           text=True, timeout=SHIM_LIMIT_S, env=ENV)
        out += q.stdout + q.stderr
        rc = q.returncode
    # THE CORE IS WHERE MOST OF THE LOGIC LIVES, so a mutation control that
    # only runs E1 scores the wrong thing. Round 3 mutated the core and found
    # that 15 of 15 caught mutations were caught by the GOLDENS alone -- never
    # by an invariant and never by E1. Scoring all three suites together is the
    # only honest total.
    h = os.path.join(d, "test/gen_inhibit_host")
    if not os.path.isdir(os.path.join(h, "scenarios")):
        return 2, out + "\n[note] no scenarios/ in this copy: host suite NOT scored"
    for cmd in HOST:
        hr = subprocess.run([sys.executable, "-B", cmd], cwd=h, capture_output=True,
                            text=True, timeout=900, env=ENV)
        if hr.returncode:
            rc = rc or hr.returncode
            out += "\n[%s] %s" % (cmd, (hr.stdout + hr.stderr)[-400:])
    return rc, out


RUN = gi_paths.scratch("gen-inhibit-shim-mutants")

# A GREEN MUTATION RUN MEANS NOTHING IF THE BASELINE IS RED: every mutant is
# then reported caught by a failure that was already there. That happened once,
# with all fourteen "caught" and two baseline assertions failing, and again
# with the host build failing in every copy (above). So the baseline is an
# unmutated copy, scored exactly as each mutant is.
_d = os.path.join(RUN, "gi")
make_copy(_d)
_rc, _out = score(_d)
if _rc != 0:
    print("BASELINE IS RED (rc=%s) -- fix it before reading anything below" % _rc)
    for _l in _out.splitlines():
        if _l.strip().startswith(("FAIL:", "[")):
            print("   ", _l.strip()[:200])
    print(_out[-600:])
    sys.exit(2)
print("baseline green (shim suite and the three host suites, in a copy)")

# A STALE ANCHOR IS A FAILURE OF THIS FILE, not a skip: a mutation whose
# pattern no longer matches runs nothing, and until 2026-10-31 thirteen of the
# thirty-two had gone that way without the run failing. They are listed at the
# end and the run exits 3.
stale = []
for name, (f, reps) in MUT.items():
    d = os.path.join(RUN, "gi")
    if not gi_paths.remove_tree(d): sys.exit("the last mutant's copy is still there (above)")
    make_copy(d)
    p = os.path.join(d, f); s = open(p).read()
    ok = True
    for a, b in reps:
        if s.count(a) != 1: ok = False; print(name, "PATTERN NOT FOUND", s.count(a)); break
        s = s.replace(a, b)
    if not ok:
        stale.append(name)
        continue
    open(p, "w").write(s)
    rc, out = score(d)
    if rc is None: print(name, "BUILD FAIL", out); continue
    # rc, not text: "FAIL" also matches the harness's own ESP_FAIL log lines,
    # which reported surviving mutations as caught.
    fails = [l.strip() for l in out.splitlines() if l.strip().startswith("FAIL:")][:3]
    verdict = ("CAUGHT" if rc else "*** SURVIVED ***")
    print("%-32s rc=%d  %-16s %s" % (name, rc, verdict, " | ".join(fails)))

if stale:
    print("STALE ANCHORS (%d, nothing run for them): %s" % (len(stale), ", ".join(stale)))
    sys.exit(3)
