// Spec 2.4's twai_port settings, as vehicleSetup() (vehicle_port.cpp) gives
// them to twai_port_setup(), on the host.
//
// The claims: bus-off recovery is never (spec 2, B-7c; spec 2.4; user,
// 2026-12-04), whatever twai_port's defaults say; and the other settings
// spec 2.4 names: RTR frames dropped, every identifier accepted, the queue
// depths and mode the caller gives, a failed install reported (2.1, B-7d),
// retries on, no hooks, and the kept-driver switch with its hook only when
// the caller asks for it. Then twai_port is registered with can_port for
// the vehicle port's index.
//
// vehicle_port.cpp is compiled here against the pinned shared twai_port
// and can_port headers, with twai_port's host stand-ins for the ESP-IDF
// headers (run.sh says where they come from). twai_port and can_port
// themselves are replaced by the stubs below, which record what they get.
// The defaults stub sets every field to the opposite of spec 2.4, so each
// check shows vehicleSetup() sets the field itself.
//
// Build and run: host_unit/run.sh.

#include <cstdio>
#include <cstring>

#include "vehicle_port.h"

using namespace interposer;

static twai_port_config_t g_setup_cfg;
static int g_setup_calls = 0;
static int g_reg_port = -1;
static const can_port_ops_t* g_reg_ops = nullptr;
static int g_reg_calls = 0;

extern "C" {
const can_port_ops_t twai_port_ops = {};

void twai_port_config_defaults(twai_port_config_t* cfg) {
  std::memset(cfg, 0, sizeof(*cfg));
  cfg->board_port = 7;
  cfg->mode = CAN_PORT_MODE_LISTEN_ONLY;
  cfg->filter.acceptance_code = 0x123u;
  cfg->filter.acceptance_mask = 0u;
  cfg->filter.single_filter = false;
  cfg->single_shot = true;
  cfg->rx_queue_len = 1;
  cfg->tx_queue_len = 1;
  cfg->recovery = TWAI_PORT_RECOVERY_AUTO;
  cfg->drop_rtr = false;
  cfg->on_install_fail = TWAI_PORT_INSTALL_FAIL_ABORT;
  cfg->kept_driver_switch = false;
}

esp_err_t twai_port_setup(const twai_port_config_t* cfg) {
  g_setup_cfg = *cfg;
  g_setup_calls++;
  return ESP_OK;
}

esp_err_t can_port_register(int port, const can_port_ops_t* ops, void*) {
  g_reg_port = port;
  g_reg_ops = ops;
  g_reg_calls++;
  return ESP_OK;
}

esp_err_t twai_port_send_tagged(const twai_message_t*, TickType_t, uint32_t) {
  return ESP_OK;
}
}

static int failures = 0;

static void check(bool cond, const char* what) {
  if (!cond) {
    std::printf("FAIL  %s\n", what);
    failures++;
  } else {
    std::printf("  ok  %s\n", what);
  }
}

static void held(void*, const twai_message_t*, uint32_t) {}

int main() {
  // The bridge's call (main.cpp setup()).
  {
    g_setup_calls = g_reg_calls = 0;
    const bool ok = vehicleSetup(CAN_PORT_MODE_NORMAL, VEHICLE_RX_QUEUE,
                                 VEHICLE_TX_QUEUE, true, held, nullptr);
    const twai_port_config_t& c = g_setup_cfg;
    check(ok && g_setup_calls == 1, "the bridge's setup: one twai_port_setup()");
    check(c.recovery == TWAI_PORT_RECOVERY_NEVER,
          "B-7c, spec 2.4: bus-off recovery never");
    check(c.board_port == VEHICLE_PORT, "board port 0");
    check(c.mode == CAN_PORT_MODE_NORMAL, "installed in normal mode");
    check(c.rx_queue_len == 64 && c.tx_queue_len == 32,
          "spec 2.4: receive queue 64, transmit queue 32");
    check(c.drop_rtr, "spec 2: RTR frames dropped");
    check(c.filter.acceptance_mask == 0xFFFFFFFFu && c.filter.single_filter,
          "spec 2.4: every identifier accepted in hardware");
    check(!c.single_shot, "retries on");
    check(c.on_install_fail == TWAI_PORT_INSTALL_FAIL_REPORT,
          "2.1, B-7d: a failed install is reported, never a restart");
    check(c.pre_teardown == nullptr && c.install_hook == nullptr,
          "no pre-teardown or install hook");
    check(c.kept_driver_switch && c.switch_discard == held,
          "spec 2.4: the kept-driver switch, with the bridge's held hook");
    check(g_reg_calls == 1 && g_reg_port == VEHICLE_PORT &&
              g_reg_ops == &twai_port_ops,
          "twai_port registered with can_port for the vehicle port");
  }
  // A bench variant without the switch (selftest, diag): recovery is the
  // same setting.
  {
    g_setup_calls = g_reg_calls = 0;
    const bool ok = vehicleSetup(CAN_PORT_MODE_LISTEN_ONLY, 16, 8, false,
                                 held, nullptr);
    const twai_port_config_t& c = g_setup_cfg;
    check(ok && g_setup_calls == 1, "a bench variant's setup");
    check(c.recovery == TWAI_PORT_RECOVERY_NEVER,
          "B-7c: bus-off recovery never without the switch too");
    check(c.mode == CAN_PORT_MODE_LISTEN_ONLY &&
              c.rx_queue_len == 16 && c.tx_queue_len == 8,
          "the mode and queue depths the caller gives");
    check(!c.kept_driver_switch && c.switch_discard == nullptr,
          "no switch asked for: no switch and no held hook");
  }
  if (failures) {
    std::printf("FAIL: %d check(s) failed\n", failures);
    return 1;
  }
  std::printf("PASS: test_vehicle_port\n");
  return 0;
}
