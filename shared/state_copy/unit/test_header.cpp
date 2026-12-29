/* S2: the public header builds in C++, and the calls link from it. */
#include "state_copy.h"

#include <cstdio>
#include <cstring>

int64_t s_now;
static uint32_t s_ticks;
static state_copy_t *s_sc;

extern "C" int64_t esp_timer_get_time(void) { return s_now; }
extern "C" TickType_t xTaskGetTickCount(void) { return s_ticks; }
extern "C" void vTaskDelay(TickType_t ticks) { s_ticks += ticks; }

struct State { int a; char b[3]; };

int main()
{
    State state = { 5, "ab" };
    state_copy_config_t cfg = {};
    cfg.size = sizeof(State);
    cfg.fill = [](void *ctx, void *dst, size_t size) { std::memcpy(dst, ctx, size); };
    cfg.wake = [](void *) { (void)state_copy_serve(s_sc); };
    cfg.ctx = &state;
    State mine = {};
    uint32_t last = 1, longest = 1;
    const bool made = state_copy_create(&cfg, &s_sc) == ESP_OK
                      && state_copy_read(s_sc, &mine, 1) == STATE_COPY_OK;
    state_copy_times(s_sc, &last, &longest);
    const bool ok = made && mine.a == 5 && std::strcmp(mine.b, "ab") == 0 && last == 0 && longest == 0;
    std::printf("%s: C++\n", ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
