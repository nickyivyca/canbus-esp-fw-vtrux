# Host tests of the jammer, on the fakes in fake/. TEST EQUIPMENT, NOT FOR
# VEHICLE. They need no board and no ESP-IDF.
#   make -C test            build and run every test: ALL PASS, exit 0
#   make -C test PARSE=<file> ENGINE=<file> MAIN=<file> MCP=<file> \
#        CONSOLE=<file> BOARD=<dir> OUT=<dir>
#                           against other copies of the sources (mutate.py)
CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -Werror -O1
PARSE ?= ../components/jam_pulse/jam_parse.c
ENGINE ?= ../components/jam_pulse/jam_engine.c
MAIN ?= ../main/jammer_main.c
MCP ?= ../main/mcp2515_reset.c
CONSOLE ?= ../main/console_usj.c
OUT ?= build

# The banner's ELF hash length is the image's sdkconfig value, and the fakes
# cut the hash to it as ESP-IDF does (README.md, the banner).
ELF_SHA_LEN := $(shell sed -n 's/^CONFIG_APP_RETRIEVE_LEN_ELF_SHA=//p' ../sdkconfig)
ifeq ($(ELF_SHA_LEN),)
$(error no CONFIG_APP_RETRIEVE_LEN_ELF_SHA in ../sdkconfig)
endif

# The board layer is the real one: vtrux/x2's board.c, board.h and
# board_pins.h at the version ../main/idf_component.yml takes, from git
# (`git show <version>:shared/boards/x2/...`), into $(BOARD_GIT). The
# jammer's sources are built against BOARD, that folder unless given. The
# tests' expected ports and pins come from a second build of the same git
# board.c with every board_* name given a ref_ prefix (board_ref.o), so a
# BOARD with another host or pins fails them (mutate.py's board mutants).
BOARD_VER := $(shell sed -n '/^  vtrux\/x2:/,/^  [^ ]/s/^    version: *"\(.*\)" *$$/\1/p' ../main/idf_component.yml)
ifeq ($(BOARD_VER),)
$(error no vtrux/x2 version in ../main/idf_component.yml)
endif
BOARD_GIT := $(OUT)/board-$(BOARD_VER)
BOARD ?= $(BOARD_GIT)
BOARD_FILES := board.c include/board.h include/board_pins.h
BOARD_NAMES := board_can_ports board_can_kind board_twai_pins board_spi_can \
               board_can_init board_can_standby board_led board_hw_name
REF_DEFS := $(foreach n,$(BOARD_NAMES),-D$(n)=ref_$(n))

INC = -Ifake -I$(BOARD)/include -I../components/jam_pulse/include -I../components/jam_pulse -I../main \
      -DCONFIG_APP_RETRIEVE_LEN_ELF_SHA=$(ELF_SHA_LEN)
HDRS = fake/fake_idf.h check.h ../components/jam_pulse/include/jam_pulse.h \
       ../components/jam_pulse/jam_internal.h ../main/console_usj.h \
       ../main/jammer_main.h ../main/mcp2515_reset.h ../sdkconfig
FAKE = fake/fake_idf.c
BOARD_SRC = $(BOARD)/board.c
BOARD_HDRS = $(BOARD)/include/board.h $(BOARD)/include/board_pins.h

TESTS = test_jam_parse test_jam_engine_ab test_jam_engine_a \
        test_jam_engine_b test_mcp2515_reset test_main

all: run

# Each file from git at BOARD_VER; a failed `git show` leaves no file.
$(BOARD_GIT)/%:
	mkdir -p $(dir $@)
	git -C .. show "$(BOARD_VER):shared/boards/x2/$*" > $@.tmp
	mv $@.tmp $@

$(OUT)/board_ref.o: $(addprefix $(BOARD_GIT)/,$(BOARD_FILES)) $(HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -Ifake -I$(BOARD_GIT)/include $(REF_DEFS) \
	  -DCONFIG_APP_RETRIEVE_LEN_ELF_SHA=$(ELF_SHA_LEN) -c -o $@ $(BOARD_GIT)/board.c

$(OUT)/test_jam_parse: test_jam_parse.c $(PARSE) $(HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_jam_parse.c $(PARSE)

$(OUT)/test_jam_engine_ab: test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE) $(HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE)

$(OUT)/test_jam_engine_a: test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE) $(HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DJAM_TEST_STOP_A_ONLY $(INC) -o $@ test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE)

$(OUT)/test_jam_engine_b: test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE) $(HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DJAM_TEST_STOP_B_ONLY $(INC) -o $@ test_jam_engine.c $(PARSE) $(ENGINE) $(FAKE)

$(OUT)/test_mcp2515_reset: test_mcp2515_reset.c $(MCP) $(FAKE) $(HDRS) $(BOARD_SRC) $(BOARD_HDRS) $(OUT)/board_ref.o
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_mcp2515_reset.c $(MCP) $(FAKE) $(BOARD_SRC) $(OUT)/board_ref.o

$(OUT)/test_main: test_main.c $(MAIN) $(CONSOLE) $(MCP) $(PARSE) $(ENGINE) $(FAKE) $(HDRS) $(BOARD_SRC) $(BOARD_HDRS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_main.c $(MAIN) $(CONSOLE) $(MCP) $(PARSE) $(ENGINE) $(FAKE) $(BOARD_SRC)

# Every test runs, and the exit is non-zero if any failed.
run: $(addprefix $(OUT)/,$(TESTS))
	@rc=0; for t in $(TESTS); do $(abspath $(OUT))/$$t || rc=1; done; exit $$rc

clean:
	rm -rf $(OUT)

.PHONY: all run clean
