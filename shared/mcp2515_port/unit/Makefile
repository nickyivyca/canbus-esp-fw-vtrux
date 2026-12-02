# mcp2515_port's unit tests (README.md): mcp2515_port.c and
# mcp2515_port_restart.c compiled on the host against the stub, for three
# targets (MOCK_TARGET: 0 the S3, 1 the C3, 2 a two-core chip the restart
# stop does not know), and for the S3 again with both bench diagnostics.
#
#   make -C shared/mcp2515_port/unit run
#
# The binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders"),
# never into this folder; give OUT=<folder> to put them elsewhere. The frame
# type, esp_err.h, FreeRTOS's ticks, esp_timer.h and the S3's stall-code
# registers come from twai_port's unit stand-ins, after this folder's own.

CC     ?= gcc
OUT    ?= ../../../scratch/mcp2515_port-unit
CFLAGS ?= -std=c11 -O1 -g -Wall -Wextra -Werror -Imock -I../../twai_port/unit/mock \
          -I../include -I.. -I../../can_port/include

DEPS := test_mcp2515_port.c stub.c stub.h ../mcp2515_port.c ../mcp2515_port_restart.c \
        ../mcp2515_port_priv.h ../include/mcp2515_port.h ../../can_port/include/can_port.h \
        $(wildcard mock/*.h mock/*/*.h ../../twai_port/unit/mock/*.h ../../twai_port/unit/mock/*/*.h)
BINS := test_mcp2515_port_s3 test_mcp2515_port_c3 test_mcp2515_port_other test_mcp2515_port_diag

all: $(addprefix $(OUT)/,$(BINS))

$(OUT)/test_mcp2515_port_s3: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DMOCK_TARGET=0 -o $@ test_mcp2515_port.c stub.c

$(OUT)/test_mcp2515_port_c3: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DMOCK_TARGET=1 -o $@ test_mcp2515_port.c stub.c

$(OUT)/test_mcp2515_port_other: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DMOCK_TARGET=2 -o $@ test_mcp2515_port.c stub.c

# The bench diagnostics (M14), as their build switches compile them.
$(OUT)/test_mcp2515_port_diag: $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DMOCK_TARGET=0 -DMCP2515_PORT_ORDER_WITNESS=1 -DMCP2515_PORT_TX_TRACE=1 \
	    -o $@ test_mcp2515_port.c stub.c

asan: CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
asan: clean all

run: all
	$(OUT)/test_mcp2515_port_s3
	$(OUT)/test_mcp2515_port_c3
	$(OUT)/test_mcp2515_port_other
	$(OUT)/test_mcp2515_port_diag

clean:
	rm -f $(addprefix $(OUT)/,$(BINS))

.PHONY: all asan run clean
