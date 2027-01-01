/*
 * The T8 cases' can-fail (test_port_on_fake.c): the tester's own buffer state
 * and abort-if-awaiting, written from SPEC.md T8 and the fake's register calls,
 * not from the port's files. Built with -DT8_STANDIN, the T8 cases call them in
 * place of the port's. As written they must pass every T8 case; each form
 * T8_BROKEN names breaks one rule, and `make t8-standins` passes only if each
 * is caught by a check.
 */
#include "twai_port.h"
#include "hal/twai_ll.h"

#include <stdlib.h>
#include <string.h>

twai_port_buf_t t8_standin_buf_state(void);
twai_port_buf_t t8_standin_abort_if_awaiting(void);

static bool broken(const char *name)
{
    const char *b = getenv("T8_BROKEN");
    return b != NULL && strcmp(b, name) == 0;
}

/* "empty at TBS 1" is the rule before Q201 (2026-12-31). */
static twai_port_buf_t state(void)
{
    const uint32_t st = twai_ll_get_status(TWAI_LL_GET_HW(0));
    const bool tbs = (st & TWAI_LL_STATUS_TBS) != 0, ts = (st & TWAI_LL_STATUS_TS) != 0;
    if (broken("empty at TBS 1") && tbs) { return TWAI_PORT_BUF_EMPTY; }
    if (broken("awaiting at TBS 1 with TS 1") && tbs && ts) { return TWAI_PORT_BUF_AWAITING; }
    if (broken("empty at TS 0") && !ts) { return TWAI_PORT_BUF_EMPTY; }
    if (ts) { return TWAI_PORT_BUF_TRANSMITTING; }
    return tbs ? TWAI_PORT_BUF_EMPTY : TWAI_PORT_BUF_AWAITING;
}

twai_port_buf_t t8_standin_buf_state(void)
{
    return state();
}

twai_port_buf_t t8_standin_abort_if_awaiting(void)
{
    const twai_port_buf_t s = state();
    const bool tbs = (twai_ll_get_status(TWAI_LL_GET_HW(0)) & TWAI_LL_STATUS_TBS) != 0;
    if ((s == TWAI_PORT_BUF_AWAITING && !broken("no abort"))
        || (s == TWAI_PORT_BUF_TRANSMITTING && broken("an abort at TS 1"))
        || (s == TWAI_PORT_BUF_TRANSMITTING && tbs && broken("an abort at TBS 1 with TS 1"))
        || (s == TWAI_PORT_BUF_EMPTY && broken("an abort into an empty buffer")))
    {
        twai_ll_set_cmd_abort_tx(TWAI_LL_GET_HW(0));
    }
    if (s == TWAI_PORT_BUF_TRANSMITTING && tbs && broken("the abort reports empty at TBS 1")) { return TWAI_PORT_BUF_EMPTY; }
    return s;
}
