#include "vehicle_port.h"

#include <string.h>

namespace interposer {

bool vehicleSetup(can_port_mode_t install_mode, uint32_t rx_queue,
                  uint32_t tx_queue, bool kept_switch,
                  twai_port_discard_fn on_held, void* hook_ctx) {
  twai_port_config_t c;
  // The defaults (twai_port.h): 500 kbit/s and accept-all, which spec 2.4
  // asks for; the rest is set below whatever the defaults say.
  twai_port_config_defaults(&c);
  c.board_port = VEHICLE_PORT;
  c.mode = install_mode;
  c.filter.acceptance_code = 0;
  c.filter.acceptance_mask = 0xFFFFFFFFu;  // every identifier
  c.filter.single_filter = true;
  c.single_shot = false;  // retries continue (spec 2.2's reasoning)
  c.rx_queue_len = rx_queue;
  c.tx_queue_len = tx_queue;
  c.recovery = TWAI_PORT_RECOVERY_NEVER;  // spec 2 B-7c: off until restart
  c.drop_rtr = true;
  c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
  c.pre_teardown = nullptr;
  c.install_hook = nullptr;
  c.hook_ctx = hook_ctx;
  // Spec 2.4: the bridge's kept-driver switch (twai_port T14) and its hook
  // for the frames a switch to listen-only holds (T17).
  c.kept_driver_switch = kept_switch;
  c.switch_discard = kept_switch ? on_held : nullptr;
  if (twai_port_setup(&c) != ESP_OK) return false;
  return can_port_register(VEHICLE_PORT, &twai_port_ops, nullptr) == ESP_OK;
}

bool vehicleSendTagged(uint32_t id, bool ext, const uint8_t* data,
                       uint8_t len, uint32_t tag) {
  // The frame as PortView::send builds it, so a tagged frame and an
  // untagged one differ only in the tag.
  twai_message_t m;
  memset(&m, 0, sizeof(m));
  m.identifier = id;
  m.extd = ext ? 1 : 0;
  m.data_length_code = len > 8 ? 8 : len;
  for (uint8_t i = 0; i < m.data_length_code; i++) m.data[i] = data[i];
  // A wait of 0: enqueue or fail, never block.
  return twai_port_send_tagged(&m, 0, tag) == ESP_OK;
}

}  // namespace interposer
