/*
 * wican_jammer.h -- wican_jammer.c's line handling, declared for its host
 * test (../test/test_wican_jammer.c). TEST EQUIPMENT, NOT FOR VEHICLE
 * (wican_test_images SPEC W3).
 */
#ifndef WICAN_JAMMER_H
#define WICAN_JAMMER_H

#include <stddef.h>
#include <stdint.h>

#define WJAM_LINE_MAX 64        /* longer lines are cut */
#define WJAM_CAN_PORT 0         /* the board's one CAN port, a TWAI port */

/* Bytes from the host: lines end at '\n', '\r' is dropped. */
void wjam_feed(const uint8_t *buf, size_t n);

/* One command line: ID prints the banner, everything else goes to
 * jam_line(), and a word neither knows gets "ERR unknown_command". */
void wjam_handle_line(const char *line);

void wjam_banner(void);

#endif
