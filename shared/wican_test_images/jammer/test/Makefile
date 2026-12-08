# Host test of the WiCAN jammer, on the X2 jammer's fakes plus fake_c3/.
# TEST EQUIPMENT, NOT FOR VEHICLE. No board and no ESP-IDF needed.
#   make -C test            build and run every build: ALL PASS, exit 0
#   make -C test MAIN=<file> BOARD=<dir> OUT=<dir>
#                           against other copies (mutate.py)
#
# From x2_test_images, in this checkout, unchanged and by path (wican SPEC
# W11; the charge-interposer reviewer, 2026-12-05): jam_pulse (parse and
# engine), console_usj.c, and the X2 jammer's host fakes and check.h.
CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -Werror -O1
X2J := ../../../x2_test_images/jammer
JP := $(X2J)/components/jam_pulse
X2FAKE := $(X2J)/test/fake
PARSE := $(JP)/jam_parse.c
ENGINE := $(JP)/jam_engine.c
CONSOLE := $(X2J)/main/console_usj.c
FAKE := $(X2FAKE)/fake_idf.c fake_c3/fake_c3.c
MAIN ?= ../main/wican_jammer.c
OUT ?= build

# The banner's ELF hash length is the image's sdkconfig value; the fakes cut
# the hash to it as ESP-IDF does.
ELF_SHA_LEN := $(shell sed -n 's/^CONFIG_APP_RETRIEVE_LEN_ELF_SHA=//p' ../sdkconfig)
ifeq ($(ELF_SHA_LEN),)
$(error no CONFIG_APP_RETRIEVE_LEN_ELF_SHA in ../sdkconfig)
endif

# The board layer is the real one: vtrux/wican_v3's board.c, board.h and
# board_pins.h at the version ../main/idf_component.yml takes, from git
# (`git show <version>:shared/boards/wican_v3/...`), into $(BOARD_GIT). The
# app is built against BOARD, that folder unless given. The test's expected
# pins are the spec's (SPEC W12: GPIO0, GPIO6), so a BOARD with other pins
# fails it (mutate.py's board mutants).
BOARD_VER := $(shell sed -n '/^  vtrux\/wican_v3:/,/^  [^ ]/s/^    version: *"\(.*\)" *$$/\1/p' ../main/idf_component.yml)
ifeq ($(BOARD_VER),)
$(error no vtrux/wican_v3 version in ../main/idf_component.yml)
endif
BOARD_GIT := $(OUT)/board-$(BOARD_VER)
BOARD ?= $(BOARD_GIT)
BOARD_FILES := board.c include/board.h include/board_pins.h

# fake_c3/ first: its driver/gpio.h adds gpio_reset_pin() to the X2 fakes'.
INC = -Ifake_c3 -I$(X2FAKE) -I$(X2J)/test -I$(BOARD)/include -I$(JP)/include \
      -I$(JP) -I$(X2J)/main -I../main \
      -DCONFIG_APP_RETRIEVE_LEN_ELF_SHA=$(ELF_SHA_LEN)
HDRS = $(X2FAKE)/fake_idf.h $(X2J)/test/check.h fake_c3/fake_c3.h \
       fake_c3/driver/gpio.h fake_c3/soc/soc.h fake_c3/soc/gpio_reg.h \
       $(JP)/include/jam_pulse.h $(JP)/jam_internal.h $(X2J)/main/console_usj.h \
       ../main/wican_jammer.h ../sdkconfig
SRCS = test_wican_jammer.c $(MAIN) $(CONSOLE) $(PARSE) $(ENGINE) $(FAKE) \
       $(BOARD)/board.c
DEPS = $(SRCS) $(HDRS) $(BOARD)/include/board.h $(BOARD)/include/board_pins.h

TESTS = test_wican_jammer_ab test_wican_jammer_a test_wican_jammer_b

all: run

# Each file from git at BOARD_VER; a failed `git show` leaves no file.
$(BOARD_GIT)/%:
	mkdir -p $(dir $@)
	git -C .. show "$(BOARD_VER):shared/boards/wican_v3/$*" > $@.tmp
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
