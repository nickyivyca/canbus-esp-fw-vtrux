# The TWAI driver fake's own tests, and the real twai_port built on it
# (SPEC.md T10). See README.md.
#
#   make -C shared/twai_port/test run        # from the repo root
#   make -C shared/twai_port/test mutants    # mutate.py: every mutant must fail
#   make -C shared/twai_port/test mutate-test  # mutate.py removes its scratch folder, pass or fail
#   make -C shared/twai_port/test cxx        # the fake and cpp/ as C++11, as g++ builds them
#   make -C shared/twai_port/test cxx-test   # cpp/'s own tests (test_cpp_wrapper.cpp)
#   make -C shared/twai_port/test t12-standins  # the T12 cases fail on each broken restart stop
#   make -C shared/twai_port/test t8-standins   # the T8 cases fail on each broken buffer state and abort
#   make -C shared/twai_port/test switch-standins  # the switch cases fail on each broken switch
#   make -C shared/twai_port/test switch-knobs  # the real switch on every unmeasured knob (a report)
#   make -C shared/twai_port/test t22-standins  # the T22 cases fail on each broken core check
#   make -C shared/twai_port/test standby-standins  # T4's standby cases fail on each broken order
#   make -C shared/twai_port/test t23-standins  # the T23 cases fail on each broken abort in the arbitration field
#   make -C shared/twai_port/test host-switch-refused # an ESP-IDF build refuses TWAI_PORT_HOST_SWITCH (needs ESP-IDF exported)
#   make -C shared/twai_port/test switch-rows  # the build-switch table (R20), with its can-fails
#
# Binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders");
# give OUT=<folder> to put them elsewhere.

CC     ?= gcc
CXX    ?= g++
PYTHON ?= python3
OUT    ?= ../../../scratch/twai_port-test
WARN   := -Wall -Wextra -Werror
CFLAGS ?= -std=c11 -O1 -g $(WARN) -fsanitize=address,undefined -fno-omit-frame-pointer
INC    := -Iinclude -Ihost -I. -I../include -I../../can_port/include

FAKE := twai_fake.c twai_fake.h include/driver/twai.h include/hal/twai_ll.h \
        $(wildcard include/soc/*.h) host/esp_rom_sys.h host/esp_timer.h host/esp_cpu.h
PORT := ../twai_port.c ../include/twai_port.h ../../can_port/include/can_port.h \
        $(wildcard ../twai_port_ll*.h) $(wildcard host/*.h host/*/*.h) host_platform.c

PORT_BUILDS := test_port_on_fake_c3 test_port_on_fake_s3 test_port_on_fake_other test_port_on_fake_s3probe

# The T22 cases (test_core_on_fake.c): an image with two cores, and one with
# one core on each chip's file.
CORE_BUILDS := test_core_on_fake_two test_core_on_fake_one_s3 test_core_on_fake_one_c3

# T4's order of the transceiver and the controller (test_standby_on_fake.c),
# on each chip's file; the kept-driver cases on the S3's. The calls whose order
# it checks are wrapped at link time.
STANDBY_BUILDS := test_standby_on_fake_c3 test_standby_on_fake_s3
STANDBY_WRAP := -Wl,--wrap=twai_driver_install,--wrap=twai_start,--wrap=twai_driver_uninstall,--wrap=board_can_standby

# T23's abort in the arbitration field (test_arb_on_fake.c), on each chip's
# file built with the switch. The status read, the abort command and the busy
# wait are wrapped at link time, and the critical section is the test's.
ARB_BUILDS := test_arb_on_fake_c3 test_arb_on_fake_s3
ARB_FLAGS := -DHOST_CRITICAL_HOOKS \
             -Wl,--wrap=twai_ll_get_status,--wrap=twai_ll_set_cmd_abort_tx,--wrap=esp_rom_delay_us

all: $(OUT)/test_twai_fake $(OUT)/test_esp_timer_strong $(addprefix $(OUT)/,$(PORT_BUILDS)) \
     $(OUT)/test_switch_on_fake $(addprefix $(OUT)/,$(CORE_BUILDS)) \
     $(addprefix $(OUT)/,$(STANDBY_BUILDS)) $(addprefix $(OUT)/,$(ARB_BUILDS))

$(OUT)/test_twai_fake: test_twai_fake.c $(FAKE)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_twai_fake.c twai_fake.c

# a build with its own esp_timer_get_time keeps it: the fake's is weak
$(OUT)/test_esp_timer_strong: test_esp_timer_strong.c $(FAKE)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_esp_timer_strong.c twai_fake.c

$(OUT)/test_port_on_fake_c3: test_port_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_port_on_fake.c twai_fake.c host_platform.c \
	    ../twai_port.c ../twai_port_ll_esp32c3.c

# The S3's register file as shipped: supported in every build once T19
# passes on the S3 (the implementor's shared/twai_port/s3-supported,
# 2026-12-01), so T8, T12 (with the two-core cases) and the switch act.
$(OUT)/test_port_on_fake_s3: test_port_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DPORT_ON_S3 -o $@ test_port_on_fake.c twai_fake.c host_platform.c \
	    ../twai_port.c ../twai_port_ll_esp32s3.c

# Any other chip's file, on the fake's S3: T8, T12 and the switch report
# unsupported.
$(OUT)/test_port_on_fake_other: test_port_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_unsupported.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DPORT_ON_S3 -DPORT_UNSUPPORTED_FILE -o $@ test_port_on_fake.c \
	    twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_unsupported.c

# The S3's file as the T19 measurement build compiles it (TWAI_PORT_S3_PROBE):
# as shipped, plus the measurement build's stall record.
$(OUT)/test_port_on_fake_s3probe: test_port_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DPORT_ON_S3 -DPORT_S3_PROBE -DTWAI_PORT_S3_PROBE=1 -o $@ \
	    test_port_on_fake.c twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

# The switch cases on the real port: the S3's file with the host-only
# TWAI_PORT_HOST_SWITCH, which lets it report the switch supported.
$(OUT)/test_switch_on_fake: test_switch_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DTWAI_PORT_HOST_SWITCH=1 -o $@ test_switch_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

$(OUT)/test_core_on_fake_two: test_core_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DportNUM_PROCESSORS=2 -o $@ test_core_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

$(OUT)/test_core_on_fake_one_s3: test_core_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DportNUM_PROCESSORS=1 -o $@ test_core_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

$(OUT)/test_core_on_fake_one_c3: test_core_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DportNUM_PROCESSORS=1 -DPORT_ON_C3 -o $@ test_core_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_standby_on_fake_c3: test_standby_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(STANDBY_WRAP) -o $@ test_standby_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_standby_on_fake_s3: test_standby_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(STANDBY_WRAP) -DPORT_ON_S3 -o $@ test_standby_on_fake.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

$(OUT)/test_arb_on_fake_c3: test_arb_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(ARB_FLAGS) -DTWAI_PORT_ABORT_IN_ARBITRATION=1 -o $@ test_arb_on_fake.c \
	    twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_arb_on_fake_s3: test_arb_on_fake.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(ARB_FLAGS) -DTWAI_PORT_ABORT_IN_ARBITRATION=1 -DPORT_ON_S3 -o $@ \
	    test_arb_on_fake.c twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

# One process per case for the port: its state is file statics. The switch
# cases run here on the fake's defaults; `switch-knobs` runs them on every
# value of its unmeasured knobs.
run: all
	$(OUT)/test_twai_fake
	$(OUT)/test_esp_timer_strong
	@fail=0; for b in $(PORT_BUILDS) test_switch_on_fake $(CORE_BUILDS) $(STANDBY_BUILDS) $(ARB_BUILDS); do \
	    cases=$$($(OUT)/$$b); test -n "$$cases" || { echo "FAIL $$b: no cases"; fail=1; }; \
	    for c in $$cases; do $(OUT)/$$b $$c || fail=1; done; \
	done; test $$fail -eq 0 && echo "test_port_on_fake: every case passed on every build"

switch-knobs: $(OUT)/test_switch_on_fake
	@b=$(OUT)/test_switch_on_fake; for k in $(SWITCH_KNOBS); do n=0; f=""; \
	    for c in $$($$b); do n=$$((n+1)); \
	        SWITCH_RESET_TX=$${k%%:*} SWITCH_ABORT_REPORT=$${k##*:} $$b $$c > /dev/null || f="$$f $$c"; \
	    done; \
	    if [ -z "$$f" ]; then echo "$$k: all $$n passed"; else echo "$$k: FAILED$$f"; fi; \
	done

# The T12 cases on the tester's own restart stop (t12_standin.c): as written
# it must pass every one, and each broken form must fail one by a check (exit
# 1 with a FAIL line), not by a sanitizer, whose exit codes are moved off 1.
# Built twice: on the C3's file (one core), and on the S3's file in its T19
# measurement build with -DT12_STANDIN_TWO_CORES, where the two-core names
# apply too.
T12_BROKEN_NAMES := "no wait" "no bound" "no reset on timeout" "no abort" "ignores the clock" \
                    "ignores reset held" "wrong step" "status not recorded" "counters not read"
T12_BROKEN_C3 := $(T12_BROKEN_NAMES) "stalls a core" "resets a core"
T12_BROKEN_S3 := $(T12_BROKEN_NAMES) "no stall" "stall after steps" "restalls" "unstalls" \
                 "reset before stall" "reset after stall" "resets own core" "resets stalled core"

$(OUT)/test_port_on_fake_t12: test_port_on_fake.c t12_standin.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT12_STANDIN -o $@ test_port_on_fake.c t12_standin.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_port_on_fake_t12_s3: test_port_on_fake.c t12_standin.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT12_STANDIN -DT12_STANDIN_TWO_CORES -DPORT_ON_S3 -DPORT_S3_PROBE \
	    -DTWAI_PORT_S3_PROBE=1 -o $@ test_port_on_fake.c t12_standin.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

t12-standins: $(OUT)/test_port_on_fake_t12 $(OUT)/test_port_on_fake_t12_s3
	@ok=1; export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	run() { b=$(OUT)/$$1; shift; echo "$$b:"; cases=$$($$b | grep '^t12_'); \
	    test -n "$$cases" || { echo "no t12 cases"; ok=0; }; \
	    for c in $$cases; do $$b $$c > /dev/null || { echo "FAIL the standin as written fails $$c"; ok=0; }; done; \
	    for n in "$$@"; do caught=""; \
	        for c in $$cases; do out=$$(T12_BROKEN="$$n" $$b $$c); rc=$$?; \
	            if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c"; \
	            elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c exited $$rc, not by a check"; ok=0; fi; \
	        done; \
	        if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	    done; }; \
	run test_port_on_fake_t12 $(T12_BROKEN_C3); \
	run test_port_on_fake_t12_s3 $(T12_BROKEN_S3); \
	test $$ok -eq 1 && echo "t12-standins: the standin as written passed every T12 case on both builds, every broken one caught"

# The T8 cases on the tester's own buffer state and abort-if-awaiting
# (t8_standin.c), on each chip's file: as written it must pass every one, and
# each broken form must fail one by a check.
T8_BROKEN_NAMES := "empty at TBS 1" "awaiting at TBS 1 with TS 1" "empty at TS 0" "no abort" \
                   "an abort at TS 1" "an abort at TBS 1 with TS 1" "an abort into an empty buffer" \
                   "the abort reports empty at TBS 1"

$(OUT)/test_port_on_fake_t8: test_port_on_fake.c t8_standin.c $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT8_STANDIN -o $@ test_port_on_fake.c t8_standin.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_port_on_fake_t8_s3: test_port_on_fake.c t8_standin.c $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT8_STANDIN -DPORT_ON_S3 -o $@ test_port_on_fake.c t8_standin.c twai_fake.c \
	    host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

t8-standins: $(OUT)/test_port_on_fake_t8 $(OUT)/test_port_on_fake_t8_s3
	@ok=1; export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	for b in $^; do echo "$$b:"; cases=$$($$b | grep -x 'register_file\|t8_.*'); \
	    test -n "$$cases" || { echo "no t8 cases"; ok=0; }; \
	    for c in $$cases; do $$b $$c > /dev/null || { echo "FAIL the standin as written fails $$c"; ok=0; }; done; \
	    for n in $(T8_BROKEN_NAMES); do caught=""; \
	        for c in $$cases; do out=$$(T8_BROKEN="$$n" $$b $$c); rc=$$?; \
	            if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c"; \
	            elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c exited $$rc, not by a check"; ok=0; fi; \
	        done; \
	        if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	    done; \
	done; \
	test $$ok -eq 1 && echo "t8-standins: the standin as written passed every T8 case on both files, every broken one caught"

# The switch cases (test_switch_on_fake.c, T14-T18) on the tester's own
# stand-in port (switch_standin.c): as written it must pass every case on
# every value of the fake's unmeasured knobs, and each broken form must fail
# a case by a check, under the fake's defaults or with the abort reported
# failed.
SWITCH_BROKEN_NAMES := "no held bound" "no REC 128" "no REC 0" "REC not read back" \
                       "sends not refused" "teardown switch" "no hook" "held reversed" \
                       "queue left" "head only counted" "aborted head counted failed" "no last poll" \
                       "accepts unmeasured" "aborted head counted sent" \
                       "lost arbitration ignored" "completed head counted removed" "TEC not read" \
                       "single abort" "abort again at TS 1" \
                       "empty at TBS 1" "no wait with no frame held" "aborts with no frame held" \
                       "counts a frame with none held" "waits with no frame sent" \
                       "a frame sent before the install waited for" "the abort before the queue is cleared" \
                       "half the bound" "no bound" "no fallback" "the fallback not counted" \
                       "the fallback's frames counted at the teardown" "a head still going out counted as sent" \
                       "a frame sent before a switch forgotten" "falls back at once with no frame held"
SWITCH_KNOBS := keep:success keep:failed resume:success resume:failed release:success release:failed

$(OUT)/test_switch_standin: test_switch_on_fake.c switch_standin.c $(FAKE) ../include/twai_port.h \
        ../../can_port/include/can_port.h
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_switch_on_fake.c switch_standin.c twai_fake.c

switch-standins: $(OUT)/test_switch_standin
	@ok=1; b=$(OUT)/test_switch_standin; cases=$$($$b); \
	export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	test -n "$$cases" || { echo "no switch cases"; ok=0; }; \
	um() { [ "$$1" = t14_unmeasured_refused ] && echo SWITCH_UNMEASURED=1 || echo SWITCH_X=0; }; \
	for k in $(SWITCH_KNOBS); do \
	    for c in $$cases; do env $$(um $$c) SWITCH_RESET_TX=$${k%%:*} SWITCH_ABORT_REPORT=$${k##*:} $$b $$c > /dev/null \
	        || { echo "FAIL the standin as written fails $$c ($$k)"; ok=0; }; done; \
	done; \
	for n in $(SWITCH_BROKEN_NAMES); do caught=""; \
	    for a in success failed; do for c in $$cases; do \
	        out=$$(env $$(um $$c) SWITCH_BROKEN="$$n" SWITCH_ABORT_REPORT=$$a $$b $$c); rc=$$?; \
	        if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c/$$a"; \
	        elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c ($$a) exited $$rc, not by a check"; ok=0; fi; \
	    done; done; \
	    if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	done; \
	test $$ok -eq 1 && echo "switch-standins: the standin as written passed every switch case on every knob, every broken one caught"

# The T22 cases on the tester's own core check in front of the real port
# (core_standin.c): as written it must pass every one, and each broken form
# must fail one by a check. The last form breaks the image with one core, so
# it has a build of its own.
T22_BROKEN_TWO := "no check" "the running core read" "no affinity allowed" "core 0 taken as none" \
                  "checked with no core named" "the setup checked" "the install not checked" \
                  "the mode change not checked" "the settings not checked" "a filter change not checked" \
                  "the kept-driver switch not checked" "the switch to normal not checked" \
                  "a mode change while down checked" "settings while down checked" \
                  "the same mode checked" "the same settings checked" "an install while up checked" \
                  "the teardown checked" "the install hook run first" "the pre-teardown hook run first" \
                  "checked after the teardown" "bus-off refused first" "aborts on a refusal" \
                  "another error" "the step recorded" "the switch report written" \
                  "the new mode recorded" "the new settings recorded" "sends refused after it"
T22_BROKEN_ONE := "checked on one core"

$(OUT)/test_core_standin_two: test_core_on_fake.c core_standin.c core_standin.h $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT22_STANDIN -DportNUM_PROCESSORS=2 -o $@ test_core_on_fake.c \
	    core_standin.c twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

$(OUT)/test_core_standin_one: test_core_on_fake.c core_standin.c core_standin.h $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -DT22_STANDIN -DportNUM_PROCESSORS=1 -o $@ test_core_on_fake.c \
	    core_standin.c twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

t22-standins: $(OUT)/test_core_standin_two $(OUT)/test_core_standin_one
	@ok=1; export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	run() { b=$(OUT)/$$1; shift; echo "$$b:"; cases=$$($$b); \
	    test -n "$$cases" || { echo "no t22 cases"; ok=0; }; \
	    for c in $$cases; do $$b $$c > /dev/null || { echo "FAIL the standin as written fails $$c"; ok=0; }; done; \
	    for n in "$$@"; do caught=""; \
	        for c in $$cases; do out=$$(T22_BROKEN="$$n" $$b $$c); rc=$$?; \
	            if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c"; \
	            elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c exited $$rc, not by a check"; ok=0; fi; \
	        done; \
	        if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	    done; }; \
	run test_core_standin_two $(T22_BROKEN_TWO); \
	run test_core_standin_one $(T22_BROKEN_ONE); \
	test $$ok -eq 1 && echo "t22-standins: the standin as written passed every T22 case, every broken one caught"

# T4's standby cases on the tester's own port (standby_standin.c): as written
# it must pass every one, and each broken form must fail one by a check.
STANDBY_BROKEN_C3 := "started first" "no wait" "waits the longest wake time only" "waits with no line" \
                     "released before the install" "released at a failed install" \
                     "awake after a failed start" "installed after a failed start" \
                     "awake after failed alerts" "awake across a teardown" "every listen-only excepted"
STANDBY_BROKEN_S3 := $(STANDBY_BROKEN_C3) "no exception" "exception by the set-up's mode" \
                     "the fallback not excepted" "every kept driver excepted" "released before the switch" \
                     "released in reset mode" "not released after the switch" "the switch moves the line"

$(OUT)/test_standby_standin_c3: test_standby_on_fake.c standby_standin.c $(FAKE) $(PORT)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(STANDBY_WRAP) -o $@ test_standby_on_fake.c standby_standin.c \
	    twai_fake.c host_platform.c

$(OUT)/test_standby_standin_s3: test_standby_on_fake.c standby_standin.c $(FAKE) $(PORT)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(STANDBY_WRAP) -DPORT_ON_S3 -o $@ test_standby_on_fake.c standby_standin.c \
	    twai_fake.c host_platform.c

standby-standins: $(OUT)/test_standby_standin_c3 $(OUT)/test_standby_standin_s3
	@ok=1; export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	run() { b=$(OUT)/$$1; shift; echo "$$b:"; cases=$$($$b); \
	    test -n "$$cases" || { echo "no standby cases"; ok=0; }; \
	    for c in $$cases; do $$b $$c > /dev/null || { echo "FAIL the standin as written fails $$c"; ok=0; }; done; \
	    for n in "$$@"; do caught=""; \
	        for c in $$cases; do out=$$(STANDBY_BROKEN="$$n" $$b $$c); rc=$$?; \
	            if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c"; \
	            elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c exited $$rc, not by a check"; ok=0; fi; \
	        done; \
	        if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	    done; }; \
	run test_standby_standin_c3 $(STANDBY_BROKEN_C3); \
	run test_standby_standin_s3 $(STANDBY_BROKEN_S3); \
	test $$ok -eq 1 && echo "standby-standins: the standin as written passed every standby case, every broken one caught"

# The T23 cases on the tester's own abort in the arbitration field
# (arb_standin.c) in front of the real port built without the switch: as
# written it must pass every one, and each broken form must fail one by a check.
T23_BROKEN_C3 := "no wait" "no abort" "every abort waits" "the first frame only" "a refused frame counts" \
                 "a queued frame does not count" "used up at TS 1" "no bound" "half the bound" \
                 "no abort at the end" "an abort at the end whatever the state" "an abort into a free buffer" \
                 "a free buffer reported awaiting" "a late abort" "TS 1 reported transmitting" \
                 "two critical sections" "TS 1 not counted" "the ran-out wait counted as TS 1" \
                 "the ran-out wait not counted" "the time from the last abort" "the time from the call" \
                 "the time ends at a state read only" "the time ends at an abort only" \
                 "the time ends at any read" "the time runs past the next frame" "the last time kept" \
                 "the counts cleared at an install" "an open time kept at a teardown" \
                 "an open time ended at a teardown" "an open time kept at a mode change" "the restart stop waits" \
                 "empty at TBS 1"
T23_BROKEN_S3 := $(T23_BROKEN_C3) "the kept-driver switch waits"

$(OUT)/test_arb_standin_c3: test_arb_on_fake.c arb_standin.c arb_standin.h $(FAKE) $(PORT) ../twai_port_ll_esp32c3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(ARB_FLAGS) -DT23_STANDIN -o $@ test_arb_on_fake.c arb_standin.c \
	    twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32c3.c

$(OUT)/test_arb_standin_s3: test_arb_on_fake.c arb_standin.c arb_standin.h $(FAKE) $(PORT) ../twai_port_ll_esp32s3.c
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) $(ARB_FLAGS) -DT23_STANDIN -DPORT_ON_S3 -o $@ test_arb_on_fake.c arb_standin.c \
	    twai_fake.c host_platform.c ../twai_port.c ../twai_port_ll_esp32s3.c

t23-standins: $(OUT)/test_arb_standin_c3 $(OUT)/test_arb_standin_s3
	@ok=1; export ASAN_OPTIONS=exitcode=99 UBSAN_OPTIONS=halt_on_error=1:exitcode=98; \
	run() { b=$(OUT)/$$1; shift; echo "$$b:"; cases=$$($$b); \
	    test -n "$$cases" || { echo "no t23 cases"; ok=0; }; \
	    for c in $$cases; do $$b $$c > /dev/null || { echo "FAIL the standin as written fails $$c"; ok=0; }; done; \
	    for n in "$$@"; do caught=""; \
	        for c in $$cases; do out=$$(T23_BROKEN="$$n" $$b $$c); rc=$$?; \
	            if [ $$rc -eq 1 ] && printf '%s\n' "$$out" | grep -q '^FAIL '; then caught="$$caught $$c"; \
	            elif [ $$rc -ne 0 ]; then echo "FAIL $$n: $$c exited $$rc, not by a check"; ok=0; fi; \
	        done; \
	        if [ -n "$$caught" ]; then echo "CAUGHT  $$n:$$caught"; else echo "MISSED  $$n"; ok=0; fi; \
	    done; }; \
	run test_arb_standin_c3 $(T23_BROKEN_C3); \
	run test_arb_standin_s3 $(T23_BROKEN_S3); \
	test $$ok -eq 1 && echo "t23-standins: the standin as written passed every T23 case, every broken one caught"

host-switch-refused:
	bash host_switch_refused.sh
	HOST_SWITCH_REFUSED_BROKEN=1 bash host_switch_refused.sh; test $$? -eq 1 && echo "host-switch-refused: the broken form FAILED, as it must"

switch-rows:
	$(PYTHON) -B test_switch_rows.py --cc $(CC) --can-fail

mutants:
	$(PYTHON) mutate.py --cc $(CC)

mutate-test:
	$(PYTHON) test_mutate.py

cxx:
	mkdir -p $(OUT)
	$(CXX) -std=c++11 -O1 -Wall -Wextra $(INC) -Icpp -x c++ -c twai_fake.c -o $(OUT)/twai_fake_cxx.o
	$(CXX) -std=c++11 -O1 -Wall -Wextra $(INC) -Icpp -c cpp/twai_fake.cpp -o $(OUT)/twai_fake_cpp.o

cxx-test: cxx
	$(CXX) -std=c++11 -O1 -g -Wall -Wextra -fsanitize=address,undefined $(INC) -Icpp \
	    -o $(OUT)/test_cpp_wrapper cpp/test_cpp_wrapper.cpp cpp/twai_fake.cpp -x c++ twai_fake.c
	$(OUT)/test_cpp_wrapper

clean:
	rm -f $(OUT)/test_twai_fake $(OUT)/test_esp_timer_strong $(OUT)/test_port_on_fake_c3 $(OUT)/test_port_on_fake_s3 \
	    $(OUT)/test_port_on_fake_t12 $(OUT)/twai_fake_cxx.o $(OUT)/twai_fake_cpp.o $(OUT)/test_cpp_wrapper

.PHONY: all run t12-standins t8-standins switch-standins switch-knobs t22-standins standby-standins t23-standins mutants mutate-test cxx cxx-test clean host-switch-refused switch-rows
