# vtrux/web_ota's unit tests (the implementor's; README.md): web_ota.c,
# ota_health.c (twice: without and with the fault hook's switch) and
# wifi_network.c, compiled on the host against the scripted stub.
#
#   make -C shared/web_ota/unit run
#
# The binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders"),
# never into this folder; give OUT=<folder> to put them elsewhere.

CC     ?= gcc
OUT    ?= ../../../scratch/web_ota-unit
CFLAGS ?= -std=gnu11 -O1 -g -Wall -Wextra -Werror -Wno-unused-parameter -Imock -I..

COMMON := stub.c stub.h ../web_ota.h ../ota_health.h ../wifi_network.h $(wildcard mock/*.h mock/*/*.h)
BINS := $(OUT)/test_web_ota $(OUT)/test_ota_health $(OUT)/test_ota_health_fault \
        $(OUT)/test_wifi_network

all: $(BINS)

$(OUT)/test_web_ota: test_web_ota.c ../web_ota.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -o $@ test_web_ota.c stub.c

$(OUT)/test_ota_health: test_ota_health.c ../ota_health.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -o $@ test_ota_health.c stub.c

# The rollback rehearsal's switch (N10, shared/wican W7): mask 2 suppresses
# the HTTP server's report.
$(OUT)/test_ota_health_fault: test_ota_health.c ../ota_health.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -DOTA_HEALTH_FAULT_INJECT=2 -o $@ test_ota_health.c stub.c

$(OUT)/test_wifi_network: test_wifi_network.c ../wifi_network.c $(COMMON)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -o $@ test_wifi_network.c stub.c

run: all
	@set -e; for b in $(BINS); do $$b; done

asan: CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
asan: clean run

clean:
	rm -f $(BINS)

.PHONY: all run asan clean
