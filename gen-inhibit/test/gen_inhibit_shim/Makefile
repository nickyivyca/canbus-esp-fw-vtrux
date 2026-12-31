# E1: build gen_inhibit.c (the SHIM) on the host against mock platform headers.
#
# The sibling suite in ../gen_inhibit_host compiles only the core
# (gen_inhibit_core.c and its layers' files) and therefore cannot see any of this file. Four defects in the four days to
# 2026-09-25 lived exactly here.
#
# -Wconversion is deliberately NOT on: this compiles upstream wican-fw headers
# as well as our own, and their warnings would drown ours. The core keeps it.

CC      ?= gcc
COREDIR ?= ../../firmware/main
PYTHON  ?= python3

# THE STOCK HEADERS ARE THE SHARED COMPONENT'S (shared/wican W3, port step
# 1a). can.c and gen_inhibit.c include can.h and comm_server.h, which are
# vtrux/wican's now, so the shim compiles against the version gen-inhibit pins:
# its checkout ../shared-<tag>/ beside the worktree root, whose shared/wican
# folder wican_ref.py prints once gi_core_pin has checked the pins of
# shared/wican, shared/twai_port and shared/diag (batch 2026-12-03, group (b)
# item 6). Give WICANDIR, on the command line or in the environment, where
# that checkout is elsewhere -- in a copy of the project folder, as mutate.py
# makes, or on another machine.
ifneq ($(MAKECMDGOALS),clean)
WICANDIR ?= $(shell $(PYTHON) wican_ref.py)
ifeq ($(strip $(WICANDIR)),)
$(error no vtrux/wican headers: see wican_ref.py's message above, or give WICANDIR=<folder>)
endif
endif

# THE CAN PORT IS SHARED TOO (spec 3.3, port step 1b): vtrux/can_port and
# vtrux/twai_port, beside vtrux/wican in the same pinned checkout, and so is the
# TWAI driver the shim runs on: twai_port's one host fake (twai_port T10).
SHAREDDIR = $(WICANDIR)/..
FAKEDIR   = $(SHAREDDIR)/twai_port/test

# THE DIAG FRAMES ARE PACKED BY vtrux/diag (spec 10; stage (b) batch 2): the
# core packs every page from firmware/main/gi_diag_table.c with shared/diag's
# diag_pack.c, and gen_inhibit.c takes the build id from its diag_build_id.c,
# which reads mock/esp_app_desc.h here. All three compiled as shipped, from the
# same pinned checkout (wican_ref.py checks the shared/diag pin and that it is
# in shared/wican's checkout). DIAGDIR overrides it, as WICANDIR does.
DIAGDIR  ?= $(SHAREDDIR)/diag

# The include order is the fake's wiring (its README.md): the shim's own
# stand-ins first, then the fake's ESP-IDF TWAI headers, then its minimal host
# stand-ins for whatever the shim has none of.
CFLAGS  ?= -std=c11 -O1 -g -Wall -Wextra -Wno-unused-parameter \
           -I. -Imock -I$(COREDIR) -I$(WICANDIR) \
           -I$(SHAREDDIR)/can_port/include -I$(SHAREDDIR)/twai_port/include \
           -I$(DIAGDIR)/include \
           -I$(SHAREDDIR)/state_copy -I$(SHAREDDIR)/state_copy/include \
           -I$(FAKEDIR) -I$(FAKEDIR)/include -I$(FAKEDIR)/host
# --wrap: shim_harness.c sees each install at the call, for the thread that made
# it (spec 3), which the fake's install log does not record. The status read and
# the receive count are wrapped so a case can deliver a frame between the
# scheduler's completion read and its count (ft_deliver_at_count(), spec 7
# trip 7), and the status page so that its own status read is left out.
# Abort-if-awaiting is wrapped so a case can see when each read came
# (abort_reads.c; spec 5.2 item 5, the withdrawal at the latch).
LDFLAGS ?= -pthread -Wl,--wrap=twai_driver_install \
           -Wl,--wrap=twai_port_status -Wl,--wrap=can_msgs_to_rx \
           -Wl,--wrap=gen_inhibit_get_stats_json \
           -Wl,--wrap=twai_port_abort_if_awaiting

# The CAN port is compiled AS SHIPPED, not reimplemented: can_port's stock
# calls (can_stock.c, which replaced main/can.c at port step 1b) and the real
# twai_port with its C3 register file, from the pinned shared checkout. The
# reviewing session once mutated the spec 3.2 refusal out of the real can.c and
# every case stayed green, because the old fake_can.c had its own copy of it.
# fake_port.c holds the port's one link stub.
# gi_sched.c is compiled AS SHIPPED for the same reason: spec 5.2 item 8
# says the scheduler is platform-free and compiles unchanged on the host, and a
# reimplementation here would test the copy. The driver, its controller and
# what twai_port's C3 file reaches for past the driver are the shared fake's
# (twai_fake.c): the register calls, and since port step 1c the restart stop's
# (T12) clock and reset bits and its ROM wait, esp_rom_delay_us(), which the
# shim must not define itself. shim_harness.c is the shim's scheduler and
# clock around it. The restart stop itself is not called here: its caller is
# vtrux/restart_guard, which has its own unit tests.
#
# page_copy.c is vtrux/state_copy's state_copy.c, as shipped, with two of its
# calls passed through the harness (spec 11, the status page's copy).
SRC := shim_test.c shim_harness.c deliver_at_count.c abort_reads.c \
       fake_can.c fake_port.c page_copy.c \
       $(FAKEDIR)/twai_fake.c \
       $(COREDIR)/gen_inhibit.c $(COREDIR)/gi_page.c $(COREDIR)/gen_inhibit_core.c \
       $(COREDIR)/gi_signals.c $(COREDIR)/gi_intercept.c $(COREDIR)/gi_inhibit.c \
       $(COREDIR)/gi_inhibit_module.c $(COREDIR)/gi_inhibit_dev.c \
       $(COREDIR)/gi_sched.c $(COREDIR)/gi_diag_table.c \
       $(DIAGDIR)/diag_pack.c $(DIAGDIR)/diag_build_id.c \
       $(SHAREDDIR)/can_port/can_port.c $(SHAREDDIR)/can_port/can_stock.c \
       $(SHAREDDIR)/twai_port/twai_port.c
C3 := $(SHAREDDIR)/twai_port/twai_port_ll_esp32c3.c
S3 := $(SHAREDDIR)/twai_port/twai_port_ll_esp32s3.c

# THE FIRMWARE'S OWN HEADERS ARE PREREQUISITES TOO (2026-12-13). Without
# them a change to a header alone did not rebuild the binaries. mutate.py
# copies a built folder, so its header-only mutant E29 (GI_ERR_RING back to
# 16) ran the unmutated binary and survived. The stock and shared headers
# come from a pinned read-only checkout, which does not change under a build.
HDRS := shim_harness.h $(wildcard $(COREDIR)/*.h)

all: shim_test shim_test_autoarm shim_test_forceinh shim_test_pro shim_test_engmon shim_test_abortarb

# THE LONG-ARM STIMULUS. Cases 33 and 53 replay a real 300 s capture, and the
# file they replay is generated, not in git. build_longarm.py builds it from the
# capture in the project folder named by REVERSE_IT_DIR, rebuilds it when it is
# older than the capture or the converter or was parsed with another canre pin
# (../../tools/bench/pins.json), and stops the build, naming the
# variable, when the folder is not set. It runs on every make and is a no-op when
# the file is current. An order-only prerequisite, so it never relinks shim_test.
# shim_test_autoarm does not replay anything and does not wait on it.
longarm:
	$(PYTHON) build_longarm.py

shim_test: $(SRC) $(C3) $(HDRS) | longarm
	$(CC) $(CFLAGS) -o $@ $(SRC) $(C3) $(LDFLAGS)

# THE WICAN PRO'S CONFIGURATION (spec 2, 12.4 "Per board"): the same cases, with
# two cores, the worker on core 1 and twai_port's ESP32-S3 register file. So
# twai_port's T22 is on: an install from any task but the worker is refused,
# and a case that needs one fails. The board's stand-in stays the OBD's.
shim_test_pro: $(SRC) $(S3) $(HDRS) | longarm
	$(CC) $(CFLAGS) -DSHIM_TWO_CORES=1 -o $@ $(SRC) $(S3) $(LDFLAGS)

# THE AUTO-ARM BUILD (spec 3.2, "arming comes after it"): the same sources with
# the boot auto-arm compiled in, running the one case that needs it. The other
# cases arm by hand and would meet an arm they did not make, so they are not in
# this binary -- hence -Wno-unused-function.
shim_test_autoarm: $(SRC) $(C3) $(HDRS)
	$(CC) $(CFLAGS) -Wno-unused-function -DSHIM_AUTOARM_BUILD=1 -DGEN_INHIBIT_AUTOARM_MODE=GEN_INHIBIT_PASSIVE -o $@ $(SRC) $(C3) $(LDFLAGS)

# THE FORCE-INHIBIT BUILD (spec 6.5): the same sources with GI_FORCE_INHIBIT=1,
# as the forceinh variant builds them, running the cases for that feature
# only (85 to 92). The other cases run in shim_test, which is built without
# the switch as every other build is.
shim_test_forceinh: $(SRC) $(C3) $(HDRS)
	$(CC) $(CFLAGS) -Wno-unused-function -DSHIM_FORCEINH_BUILD=1 -DGI_FORCE_INHIBIT=1 -o $@ $(SRC) $(C3) $(LDFLAGS)

# WITH THE ENGINE MONITOR MODULE (engine-monitor/SPEC.md), as the pro_engmon
# variant builds it: the WiCAN Pro's two cores and GI_ENGINE_MONITOR=1. It runs
# only engmon_cases.h.
EM := $(COREDIR)/gi_engmon.c $(COREDIR)/gi_engmon_dev.c $(COREDIR)/gi_engmon_module.c $(COREDIR)/gi_engmon_page.c \
      $(COREDIR)/gi_engmon_diag.c $(COREDIR)/gi_engmon_diag_table.c
shim_test_engmon: $(SRC) $(EM) $(S3) $(HDRS) engmon_cases.h
	$(CC) $(CFLAGS) -Wno-unused-function -DSHIM_TWO_CORES=1 -DSHIM_ENGMON_BUILD=1 -DGI_ENGINE_MONITOR=1 -o $@ $(SRC) $(EM) $(S3) $(LDFLAGS)

# THE ABORT-IN-ARBITRATION BUILD (spec 12.4; twai_port T23), as the abortarb
# variant builds it. It runs only abortarb_cases.h, about the page's object
# twai_port, and its own --wrap gives the page chosen counts.
shim_test_abortarb: $(SRC) $(C3) $(HDRS) abortarb_cases.h
	$(CC) $(CFLAGS) -Wno-unused-function -DSHIM_ABORTARB_BUILD=1 -DTWAI_PORT_ABORT_IN_ARBITRATION=1 -o $@ $(SRC) $(C3) $(LDFLAGS) -Wl,--wrap=twai_port_abort_arb_counts

# The sanitiser build is where a mock-HAL suite earns its keep: it drives the
# shim's pointer and lifetime handling, which the core-only harness never does.
asan: CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
asan: clean shim_test shim_test_engmon shim_test_abortarb

run: shim_test shim_test_autoarm shim_test_forceinh shim_test_pro shim_test_engmon shim_test_abortarb
	./shim_test && ./shim_test_autoarm && ./shim_test_forceinh && ./shim_test_pro && ./shim_test_engmon && ./shim_test_abortarb

clean:
	rm -f shim_test shim_test_autoarm shim_test_forceinh shim_test_pro shim_test_engmon shim_test_abortarb

.PHONY: all longarm asan run clean
