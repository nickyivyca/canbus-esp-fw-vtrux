/*
 * core_state.h -- where a field of gi_state_t is, in either layout of the core.
 *
 * Since step 1 of the intercept-layer split (0a357cfd, 2026-12-28) gi_state_t holds one
 * struct per layer: sig (signals), ic (intercept) and inh (inhibit). A core from before it
 * holds the same fields, with the same names, in gi_state_t itself. The controls and the
 * old-against-new differential build this harness against such a core, so a field is
 * reached through its layer here:
 *
 *     SIG(st).key_on    IC(st).tx_ok    INH(st).arm_block        st: a gi_state_t *
 *
 * ../diag_host/diag_host.py's core_args() gives -DGI_FLAT_STATE for a core whose header has
 * no gi_signals_t. Gen-inhibit tester, 2026-12-28.
 */
#ifndef GI_HOST_CORE_STATE_H
#define GI_HOST_CORE_STATE_H

#include "gen_inhibit_core.h"

#ifdef GI_FLAT_STATE
#define SIG(st) (*(st))
#define IC(st)  (*(st))
#define INH(st) (*(st))
#else
#define SIG(st) ((st)->sig)
#define IC(st)  ((st)->ic)
#define INH(st) ((st)->inh)
#endif

#endif
