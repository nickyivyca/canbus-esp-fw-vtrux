/*
 * The T22 cases' can-fail (test_core_on_fake.c, core_standin.c): with this
 * header, the cases' calls go to the tester's own T22 in front of the real
 * port. core_standin.c defines T22_STANDIN_IMPL, so its own calls reach the
 * port.
 */
#ifndef TWAI_PORT_CORE_STANDIN_H
#define TWAI_PORT_CORE_STANDIN_H

#include "twai_port.h"

esp_err_t t22_setup(const twai_port_config_t *cfg);
esp_err_t t22_install(void);
esp_err_t t22_teardown(void);
esp_err_t t22_set_mode(can_port_mode_t mode);
esp_err_t t22_configure(const twai_timing_config_t *timing, can_port_mode_t mode,
                        const twai_port_filter_t *filter);
can_port_mode_t t22_mode(void);
twai_port_step_t t22_last_step(void);
esp_err_t t22_last_switch(twai_port_switch_report_t *out);
esp_err_t t22_send(const twai_message_t *m, TickType_t wait);

#ifndef T22_STANDIN_IMPL
#define twai_port_setup         t22_setup
#define twai_port_install       t22_install
#define twai_port_teardown      t22_teardown
#define twai_port_set_mode      t22_set_mode
#define twai_port_configure     t22_configure
#define twai_port_mode          t22_mode
#define twai_port_last_step     t22_last_step
#define twai_port_last_switch   t22_last_switch
#define twai_port_send          t22_send
#endif

#endif
