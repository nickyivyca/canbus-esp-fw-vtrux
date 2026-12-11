# Host test of the WiCAN jammer, on the X2 jammer's fakes plus each board's
# own fakes. TEST EQUIPMENT, NOT FOR VEHICLE. No board and no ESP-IDF needed.
#   make -C test            build and run every build of both boards: ALL
#                           PASS, exit 0
#   make -C test WJAM_BOARD=<wican_v3|wican_pro> [MAIN=<file>] [BOARD=<dir>]
#                [OUT=<dir>]
#                           one board's builds, against other copies
#                           (mutate.py)
#
# From x2_test_images, in this checkout, unchanged and by path (wican SPEC
# W11; the charge-interposer reviewer, 2026-12-05): jam_pulse (parse and
# engine), console_usj.c (the OBD's console), and the X2 jammer's host fakes
# and check.h.
#
# One source, one build per board (SPEC W1). Per board:
#   wican_v3   fake_c3/, console_usj.c, ../main/wjam_board_wican_v3.c,
#              ../sdkconfig
#   wican_pro  fake_s3/, ../main/console_uart.c,
#              ../main/wjam_board_wican_pro.c, ../sdkconfig.wican_pro;
#              the test built with WJAM_TEST_BOARD_PRO
CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -Werror -O1
OUT ?= build
MAIN ?= ../main/wican_jammer.c

ifeq ($(WJAM_BOARD),)

# Both boards, each in its own folder under OUT; the exit is non-zero if any
# build of either failed.
all run:
	@rc=0; for b in wican_v3 wican_pro; do \
	  $(MAKE) -s WJAM_BOARD=$$b OUT=$(OUT)/$$b run || rc=1; done; exit $$rc

clean:
	rm -rf $(OUT)

.PHONY: all run clean

else

X2J := ../../../x2_test_images/jammer
JP := $(X2J)/components/jam_pulse
X2FAKE := $(X2J)/test/fake
PARSE := $(JP)/jam_parse.c
ENGINE := $(JP)/jam_engine.c

ifeq ($(WJAM_BOARD),wican_v3)
BFAKE := fake_c3
CONSOLE := $(X2J)/main/console_usj.c
SDKCONFIG := ../sdkconfig
BDEF :=
BHDRS := fake_c3/fake_c3.h fake_c3/driver/gpio.h fake_c3/soc/soc.h \
         fake_c3/soc/gpio_reg.h
else ifeq ($(WJAM_BOARD),wican_pro)
BFAKE := fake_s3
CONSOLE := ../main/console_uart.c
SDKCONFIG := ../sdkconfig.wican_pro
BDEF := -DWJAM_TEST_BOARD_PRO
BHDRS := fake_s3/fake_s3.h fake_s3/driver/gpio.h fake_s3/driver/uart.h \
         fake_s3/soc/soc.h fake_s3/soc/gpio_reg.h
else
$(error WJAM_BOARD is '$(WJAM_BOARD)': not wican_v3 or wican_pro)
endif
BOARDSRC := ../main/wjam_board_$(WJAM_BOARD).c
FAKE := $(X2FAKE)/fake_idf.c $(BFAKE)/$(BFAKE).c

# The banner's ELF hash length is the board's sdkconfig value; the fakes cut
# the hash to it as ESP-IDF does.
ELF_SHA_LEN := $(shell sed -n 's/^CONFIG_APP_RETRIEVE_LEN_ELF_SHA=//p' $(SDKCONFIG))
ifeq ($(ELF_SHA_LEN),)
$(error no CONFIG_APP_RETRIEVE_LEN_ELF_SHA in $(SDKCONFIG))
endif

# The board layer is the real one: vtrux/<board>'s board.c, board.h and
# board_pins.h at the version ../main/idf_component.yml takes, from git
# (`git show <version>:shared/boards/<board>/...`), into $(BOARD_GIT). The
# app is built against BOARD, that folder unless given. The test's expected
# pins are the spec's (SPEC W12), so a BOARD with other pins fails it
# (mutate.py's board mutants).
BOARD_VER := $(shell sed -n '/^  vtrux\/$(WJAM_BOARD):/,/^  [^ ]/s/^    version: *"\(.*\)" *$$/\1/p' ../main/idf_component.yml)
ifeq ($(BOARD_VER),)
$(error no vtrux/$(WJAM_BOARD) version in ../main/idf_component.yml)
endif
BOARD_GIT := $(OUT)/board-$(BOARD_VER)
BOARD ?= $(BOARD_GIT)

# The board's fakes first: their driver/gpio.h (and the Pro's driver/uart.h)
# add to the X2 fakes'.
INC = -I$(BFAKE) -I$(X2FAKE) -I$(X2J)/test -I$(BOARD)/include -I$(JP)/include \
      -I$(JP) -I$(X2J)/main -I../main \
      -DCONFIG_APP_RETRIEVE_LEN_ELF_SHA=$(ELF_SHA_LEN) $(BDEF)
HDRS = $(X2FAKE)/fake_idf.h $(X2J)/test/check.h $(BHDRS) \
       $(JP)/include/jam_pulse.h $(JP)/jam_internal.h $(X2J)/main/console_usj.h \
       ../main/wican_jammer.h ../main/wjam_board.h $(SDKCONFIG)
SRCS = test_wican_jammer.c $(MAIN) $(BOARDSRC) $(CONSOLE) $(PARSE) $(ENGINE) \
       $(FAKE) $(BOARD)/board.c
DEPS = $(SRCS) $(HDRS) $(BOARD)/include/board.h $(BOARD)/include/board_pins.h

TESTS = test_wican_jammer_ab test_wican_jammer_a test_wican_jammer_b

all: run

# Each file from git at BOARD_VER; a failed `git show` leaves no file.
$(BOARD_GIT)/%:
	mkdir -p $(dir $@)
	git -C .. show "$(BOARD_VER):shared/boards/$(WJAM_BOARD)/$*" > $@.tmp
	mv $@.tmp $@

$(OUT)/test_wican_jammer_ab: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ $(SRCS)

$(OUT)/test_wican_jammer_a: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DJAM_TEST_STOP_A_ONLY $(INC) -o $@ $(SRCS)

$(OUT)/test_wican_jammer_b: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DJAM_TEST_STOP_B_ONLY $(INC) -o $@ $(SRCS)

# Every build runs, and the exit is non-zero if any failed.
run: $(addprefix $(OUT)/,$(TESTS))
	@rc=0; for t in $(TESTS); do $(abspath $(OUT))/$$t || rc=1; done; exit $$rc

clean:
	rm -rf $(OUT)

.PHONY: all run clean

endif
