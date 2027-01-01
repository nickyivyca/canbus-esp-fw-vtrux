# The port's unit tests (SPEC.md T11): twai_port.c with the C3 register file
# built four times (with none of the switches, with the T19 measurement
# switch, which adds only R20's mark there, with the forced fallback's
# switch, for its mark, and with T23's switch), and with the S3 register file
# built six times (with the T19 measurement switch, with the testers'
# host-only switch, with the forced fallback's switch, with T23's switch, with
# none, and as an image with two cores, for T22's core check; the others have
# one core),
# compiled on the host against the scripted stub. See README.md.
#
#   make -C shared/twai_port/unit run
#
# The binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders"),
# never into this folder; give OUT=<folder> to put them elsewhere.

CC     ?= gcc
OUT    ?= ../../../scratch/twai_port-unit
CFLAGS ?= -std=c11 -O1 -g -Wall -Wextra -Werror -Imock -I../include -I../../can_port/include

COMMON := stub.c stub.h arb_cases.h ../twai_port.c ../twai_port_ll.h ../twai_port_ll_arb.h \
          ../include/twai_port.h \
          ../../can_port/include/can_port.h $(wildcard mock/*.h mock/*/*.h)
BINS := $(OUT)/test_twai_port $(OUT)/test_twai_port_c3_probe $(OUT)/test_twai_port_c3_force \
        $(OUT)/test_twai_port_c3_arb \
        $(OUT)/test_twai_port_s3 $(OUT)/test_twai_port_s3_probe \
        $(OUT)/test_twai_port_s3_host $(OUT)/test_twai_port_s3_force \
        $(OUT)/test_twai_port_s3_arb $(OUT)/test_twai_port_s3_2core

all: $(BINS)

$(OUT)/test_twai_port: test_twai_port.c ../twai_port_ll_esp32c3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -o $@ test_twai_port.c stub.c

# The T19 measurement switch on the C3: R20's mark only (twai_port_ll.h).
$(OUT)/test_twai_port_c3_probe: test_twai_port.c ../twai_port_ll_esp32c3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=1 -o $@ test_twai_port.c stub.c

# The forced fallback's switch on the C3: its R20 mark (twai_port.c). The
# C3 refuses the kept-driver switch, so no switch is forced there.
$(OUT)/test_twai_port_c3_force: test_twai_port.c ../twai_port_ll_esp32c3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_FORCE_FALLBACK=1 -o $@ test_twai_port.c stub.c

# T23's switch, an abort in the arbitration field (arb_cases.h), on each chip.
$(OUT)/test_twai_port_c3_arb: test_twai_port.c ../twai_port_ll_esp32c3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_ABORT_IN_ARBITRATION=1 -o $@ test_twai_port.c stub.c

$(OUT)/test_twai_port_s3_arb: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=0 -DTWAI_PORT_ABORT_IN_ARBITRATION=1 -o $@ test_twai_port_s3.c stub.c

$(OUT)/test_twai_port_s3: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=0 -o $@ test_twai_port_s3.c stub.c

$(OUT)/test_twai_port_s3_probe: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=1 -o $@ test_twai_port_s3.c stub.c

# The testers' host-only switch (twai_port_ll.h, TWAI_PORT_HOST_SWITCH).
$(OUT)/test_twai_port_s3_host: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=0 -DTWAI_PORT_HOST_SWITCH=1 -o $@ test_twai_port_s3.c stub.c

# The forced fallback's measurement switch (TWAI_PORT_FORCE_FALLBACK).
$(OUT)/test_twai_port_s3_force: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=0 -DTWAI_PORT_FORCE_FALLBACK=1 -o $@ test_twai_port_s3.c stub.c

# An image with two cores (T22).
$(OUT)/test_twai_port_s3_2core: test_twai_port_s3.c ../twai_port_ll_esp32s3.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DTWAI_PORT_S3_PROBE=0 -DportNUM_PROCESSORS=2 -o $@ test_twai_port_s3.c stub.c

asan: CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
asan: clean all

run: all
	$(OUT)/test_twai_port
	$(OUT)/test_twai_port_c3_probe
	$(OUT)/test_twai_port_c3_force
	$(OUT)/test_twai_port_c3_arb
	$(OUT)/test_twai_port_s3
	$(OUT)/test_twai_port_s3_probe
	$(OUT)/test_twai_port_s3_host
	$(OUT)/test_twai_port_s3_force
	$(OUT)/test_twai_port_s3_arb
	$(OUT)/test_twai_port_s3_2core

clean:
	rm -f $(BINS)

.PHONY: all asan run clean
