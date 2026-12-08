// The firmware's entry point, in every variant (spec 9, "The interposer
// builds on ESP-IDF v5.4.2 with no Arduino component": "The bridge runs in
// a task of its own"; plan accepted by the charge-interposer reviewer
// 2026-12-04, go 2026-12-05).
//
// ESP-IDF calls app_main() once its startup is done. It does the one thing
// of the Arduino core's start that this firmware needs (the rollback mark,
// below), then starts the task that runs the variant's setup() once and
// its loop() forever, and returns. Each variant has exactly one *_main.cpp
// with setup() and loop() (main/CMakeLists.txt).
//
// THE TASK has the Arduino loop task's stack, priority and core: 8192
// bytes (ESP-IDF counts a task's stack in bytes), priority 1 and CPU1. So
// the bridge runs where it ran before, and CPU0's idle task, which spec
// 2.3's task watchdog watches, still runs on its own core. The watchdog is
// unchanged (task_watchdog.h): setup() adds this task to it first.
//
// THE ROLLBACK MARK. The sdkconfig has CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE,
// so an image loaded by OTA boots once in the state PENDING_VERIFY, and the
// bootloader goes back to the previous image at the next reset unless the
// running image marks itself valid. The Arduino core's initArduino() marked
// it valid at boot with no check. This does the same: today's behaviour,
// pending the held OTA spec (spec-drafts-held.md; the charge-interposer
// reviewer, 2026-12-04).
//
// Not taken from the Arduino core's start, because this firmware does not
// use them: nvs_flash_init() (no code here reads or writes NVS), the log
// level (spec 8.3 compiles the logs out), the Bluetooth memory release
// (CONFIG_BT_ENABLED is not set) and the CPU clock (F_CPU was
// CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ, 240 MHz, the clock ESP-IDF starts with).

#include "esp_err.h"
#include "esp_ota_ops.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

void setup();
void loop();

namespace {

constexpr uint32_t APP_TASK_STACK_BYTES = 8192;
constexpr UBaseType_t APP_TASK_PRIORITY = 1;
constexpr BaseType_t APP_TASK_CORE = 1;

void appTask(void*) {
  setup();
  for (;;) {
    loop();
  }
}

void markAppValid() {
#if CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
  const esp_partition_t* running = esp_ota_get_running_partition();
  esp_ota_img_states_t state;
  if (running != nullptr &&
      esp_ota_get_state_partition(running, &state) == ESP_OK &&
      state == ESP_OTA_IMG_PENDING_VERIFY) {
    (void)esp_ota_mark_app_valid_cancel_rollback();
  }
#endif
}

}  // namespace

extern "C" void app_main() {
  markAppValid();
  xTaskCreatePinnedToCore(appTask, "bridge", APP_TASK_STACK_BYTES, nullptr,
                          APP_TASK_PRIORITY, nullptr, APP_TASK_CORE);
}
