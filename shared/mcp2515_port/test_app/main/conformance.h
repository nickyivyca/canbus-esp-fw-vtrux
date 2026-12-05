/* The MCP2515 conformance sequence (../../SPEC.md M14): one script, two
 * subjects. The same sequence runs on the host fake (test/test_conformance.c)
 * and on the board's chip (this test app), and the two transcripts are
 * diffed. A DATASHEET line that differs means the model or its reading is
 * wrong; an UNKNOWN or DEFERRED line that differs is the chip answering what
 * the datasheet does not.
 *
 * Moved to C from the charge-interposer's host_bridge conformance.cpp
 * (charge-interposer/main 843558ae), with the same steps, keys and line
 * format, so a transcript diffs against the interposer's earlier silicon
 * records; C14 to C16 are new (2026-12-02), C17 too (2026-12-05).
 *
 * Every frame sent carries a tag in data[0], and the order of tags on the
 * wire is the observable: a CAN frame carries no trace of the buffer it
 * came from, so the board's witness can only report tags. The transcript is
 * one `step key value status cite` line per observation, in a fixed order,
 * with nothing that varies from run to run. */
#ifndef MCP_CONFORMANCE_H
#define MCP_CONFORMANCE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
  MCPC_MEASURED,
  MCPC_DATASHEET,
  MCPC_DEFERRED,
  MCPC_RECALLED,
  MCPC_UNKNOWN,
  MCPC_ASSUMED,
  MCPC_NOT_MODELLED,
} mcpc_status_t;

/* What a subject must do. ctx is passed back to every call. */
typedef struct {
  void *ctx;
  void (*cs_low)(void *ctx);
  uint8_t (*transfer)(void *ctx, uint8_t out);
  void (*cs_high)(void *ctx);
  /* At least this long; transmissions may complete meanwhile. */
  void (*advance_us)(void *ctx, uint64_t us);
  uint64_t (*now_us)(void *ctx);
  /* data[0] of every frame acknowledged on the wire since clear_wire(),
   * oldest first; returns the count, at most max. */
  size_t (*wire_tags)(void *ctx, uint8_t *out, size_t max);
  void (*clear_wire)(void *ctx);
  /* Whether the subject can stop acknowledging (on the board: nothing else
   * on the segment, confirmed by the host). */
  bool (*can_withhold_ack)(void *ctx);
  void (*set_acknowledged)(void *ctx, bool yes);
  /* Put one frame on the segment carrying payload mcpc_payload_byte(tag, i)
   * and return once the chip has it. */
  bool (*can_inject)(void *ctx);
  void (*inject_frame)(void *ctx, uint32_t id, bool ext, uint8_t tag, uint8_t dlc);
  const char *subject;
} mcpc_target_t;

#define MCPC_MAX_OBS 256

typedef struct {
  char step[32];
  char key[32];
  char value[64];
  mcpc_status_t status;
  const char *cite;
} mcpc_obs_t;

typedef struct {
  mcpc_obs_t obs[MCPC_MAX_OBS];
  size_t n;
  size_t dropped;
} mcpc_rec_t;

void mcpc_rec_init(mcpc_rec_t *r);
void mcpc_note(mcpc_rec_t *r, const char *step, const char *key, const char *value, mcpc_status_t st,
               const char *cite);
/* The diffable artifact, to stdout. */
void mcpc_print(const mcpc_rec_t *r, const char *subject);
const char *mcpc_status_name(mcpc_status_t s);
/* The value recorded for step/key, NULL if none. */
const char *mcpc_value(const mcpc_rec_t *r, const char *step, const char *key);

/* The whole sequence, or one step by name ("C1" .. "C17", or "all"); false,
 * with nothing recorded, for any other name. */
void mcpc_run(const mcpc_target_t *t, mcpc_rec_t *r);
bool mcpc_run_named(const mcpc_target_t *t, mcpc_rec_t *r, const char *name);

/* The payload of every injected frame: byte 0 the tag, byte i tag + 1Dh * i. */
uint8_t mcpc_payload_byte(uint8_t tag, int i);
/* A frame read back whole (SIDH..D7) against what was injected: writes ""
 * when id, ext, dlc and the dlc data bytes match, else what differs. */
void mcpc_compare_whole(const uint8_t b[13], uint32_t id, bool ext, uint8_t dlc, uint8_t tag, char *out,
                        size_t outlen);

/* Primitives, exposed for the tests. */
uint8_t mcpc_read_reg(const mcpc_target_t *t, uint8_t addr);
void mcpc_write_reg(const mcpc_target_t *t, uint8_t addr, uint8_t v);
void mcpc_bit_modify(const mcpc_target_t *t, uint8_t addr, uint8_t mask, uint8_t v);
uint8_t mcpc_read_status(const mcpc_target_t *t);

#ifdef __cplusplus
}
#endif

#endif
