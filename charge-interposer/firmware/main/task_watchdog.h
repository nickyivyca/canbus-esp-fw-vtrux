// Spec 2.3, "A hung bridge restarts the board" (T = 2 s, user 2026-12-04):
// the bridge task on ESP-IDF's task watchdog.
//
// main.cpp's setup() adds the task it runs in, Arduino's loop task, to the
// watchdog first, and resets it between its bring-up steps; loop() resets
// it at the start of every pass. A pass, or a bring-up step, that does not
// end within T panics the board (CONFIG_ESP_TASK_WDT_PANIC), and the
// restart takes both controllers off their buses first (restart_guard, spec
// 2.3's restart rule).
//
// The settings are the committed sdkconfig's, and the build stops here if
// one differs from spec 2.3 and section 9: the watchdog started at boot, a
// timeout panics, T is 2 s, and CPU0's idle task is watched with the same
// T (ESP-IDF has one timeout for every watched task).
//
// Only an ESP-IDF build has the watchdog. ESP-IDF defines ESP_PLATFORM for
// every component it builds. Without it (the tester's host L2 build of
// main.cpp), the two calls do nothing.

#pragma once

#ifdef ESP_PLATFORM
#include "esp_err.h"
#include "esp_task_wdt.h"
#include "sdkconfig.h"

#if !CONFIG_ESP_TASK_WDT_INIT
#error "spec 2.3: the task watchdog must start at boot (CONFIG_ESP_TASK_WDT_INIT)"
#endif
#if !CONFIG_ESP_TASK_WDT_PANIC
#error "spec 2.3, section 9: a task watchdog timeout must panic (CONFIG_ESP_TASK_WDT_PANIC)"
#endif
#if CONFIG_ESP_TASK_WDT_TIMEOUT_S != 2
#error "spec 2.3: T is 2 s (CONFIG_ESP_TASK_WDT_TIMEOUT_S)"
#endif
#if !CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU0
#error "spec 2.3: CPU0's idle task stays watched (CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU0)"
#endif
#endif

namespace interposer {

#ifdef ESP_PLATFORM
// Adds the calling task to the watchdog. False if ESP-IDF refused it.
inline bool bridgeWatchStart() { return esp_task_wdt_add(NULL) == ESP_OK; }
// Resets the watchdog for the calling task.
inline void bridgeWatchReset() { (void)esp_task_wdt_reset(); }
#else
inline bool bridgeWatchStart() { return true; }
inline void bridgeWatchReset() {}
#endif

}  // namespace interposer
