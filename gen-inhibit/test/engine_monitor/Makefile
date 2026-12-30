# The engine monitor module's unit tests. Needs only gcc. See README.md.
#
#   make && ./engmon_test
#   make asan && ./engmon_test
#   make switches            the test switches stop a firmware build

CC      ?= gcc
CFLAGS  ?= -std=c11 -O2 -g -Wall -Wextra -Wpedantic -Werror -Wconversion \
           -Wshadow -Wstrict-prototypes -Wmissing-prototypes
MAIN    ?= ../../firmware/main
SRC     := engmon_test.c engmon_module_test.c engmon_page_test.c \
           $(MAIN)/gi_engmon.c $(MAIN)/gi_engmon_page.c

all: engmon_test

engmon_test: $(SRC) engmon_test.h $(MAIN)/gi_engmon.h
	$(CC) $(CFLAGS) -I$(MAIN) $(SRC) -o $@

asan: CFLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all \
                -fno-omit-frame-pointer
asan: clean engmon_test

# Engine monitor spec M9.1 and M6.3. -DESP_PLATFORM is what every ESP-IDF
# compile has. The module itself must compile with it, and each host switch too.
TRY = $(CC) $(CFLAGS) -I$(MAIN) -fsyntax-only $(MAIN)/gi_engmon.c
switches:
	$(TRY) -DESP_PLATFORM
	$(TRY) -DEM_SIM_STUCK_AT_CAP=1 -DEM_SIM_NO_CAP=1
	$(TRY) -DESP_PLATFORM -DEM_CAP_ZERO_RPM=2300
	! $(TRY) -DESP_PLATFORM -DEM_SIM_STUCK_AT_CAP=1 2>/dev/null
	! $(TRY) -DESP_PLATFORM -DEM_SIM_NO_CAP=1 2>/dev/null
	! $(TRY) -DEM_CAP_ZERO_RPM=2200 2>/dev/null
	@echo "the switches are right"

clean:
	rm -f engmon_test

.PHONY: all asan switches clean
