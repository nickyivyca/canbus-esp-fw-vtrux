/* What the files of the engine monitor's unit tests share. */
#ifndef ENGMON_TEST_H
#define ENGMON_TEST_H

#include "gi_engmon.h"

#define MS 1000LL       /* in us */

void ck(bool ok, const char *what);
void ck_eq(long got, long want, const char *what);

/* engmon_module_test.c */
void case_answer(void);
void case_road(void);
void case_modes(void);
void case_key(void);
void case_two_hours(void);
void case_overspeed(void);
void case_band(void);
void case_follow(void);
void case_lost(void);
void case_intercept(void);
void case_busy(void);
void case_bus(void);

/* engmon_page_test.c */
void case_page(void);
void case_names(void);

#endif /* ENGMON_TEST_H */
