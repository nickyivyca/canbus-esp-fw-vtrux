// S2: the public header builds in C++, with every call used. Compiled only.
#include "state_copy.h"

static void fill(void*, void*, size_t) {}

bool use_every_call(state_copy_t** sc) {
  state_copy_config_t cfg = {};
  char out[4];
  uint32_t last, longest;
  cfg.size = sizeof(out);
  cfg.fill = fill;
  if (state_copy_create(&cfg, sc) != ESP_OK) return false;
  const state_copy_result_t rc = state_copy_read(*sc, out, 1);
  state_copy_times(*sc, &last, &longest);
  return rc != STATE_COPY_BUSY && rc != STATE_COPY_NO_ANSWER && state_copy_serve(*sc);
}
