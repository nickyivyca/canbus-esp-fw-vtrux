/*
 * The T23 cases' can-fail (test_arb_on_fake.c, arb_standin.c): with this
 * header, the cases' calls go to the tester's own T23 in front of the real
 * port, which is built without TWAI_PORT_ABORT_IN_ARBITRATION.
 * arb_standin.c defines T23_STANDIN_IMPL, so its own calls reach the port.
 */
#ifndef TWAI_PORT_ARB_STANDIN_H
#define TWAI_PORT_ARB_STANDIN_H

#include "twai_port.h"

/* As twai_port.h declares it with the switch. */
typedef struct {
    uint32_t aborts_in_arbitration;
    uint32_t waits_ran_out;
    uint32_t free_max_us;
} twai_port_abort_arb_t;

extern const char t23_build[];
void t23_counts(twai_port_abort_arb_t *out);
twai_port_buf_t t23_abort_if_awaiting(void);
twai_port_buf_t t23_buf_state(void);
esp_err_t t23_send(const twai_message_t *m, TickType_t wait);
esp_err_t t23_send_tagged(const twai_message_t *m, TickType_t wait, uint32_t tag);
esp_err_t t23_install(void);
esp_err_t t23_teardown(void);
esp_err_t t23_restart_stop(can_port_restart_report_t *out);
esp_err_t t23_set_mode(can_port_mode_t mode);

#ifndef T23_STANDIN_IMPL
#define twai_port_abort_arb_build       t23_build
#define twai_port_abort_arb_counts      t23_counts
#define twai_port_abort_if_awaiting     t23_abort_if_awaiting
#define twai_port_buf_state             t23_buf_state
#define twai_port_send                  t23_send
#define twai_port_send_tagged           t23_send_tagged
#define twai_port_install               t23_install
#define twai_port_teardown              t23_teardown
#define twai_port_restart_stop          t23_restart_stop
#define twai_port_set_mode              t23_set_mode
#endif

#endif
