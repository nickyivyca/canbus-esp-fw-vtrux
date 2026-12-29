# E3 build-output checks. See elf_checks.py and config_vs_spec.py.
#
# Since stage (b) batch 2 (gen-inhibit/main db1bfeae) the core packs its diag frames
# through shared/diag, so the probe adds the generated table and the pinned packer,
# as ../diag_host/diag_host.py gives them (DIAG_ARGS overrides it).
CC      ?= gcc
PYTHON  ?= python3.13
COREDIR ?= ../../firmware/main
CFLAGS  ?= -std=c11 -O1 -Wall -Wextra -I$(COREDIR)
DIAG_ARGS ?= $(shell $(PYTHON) -B ../diag_host/diag_host.py args)
ifeq ($(strip $(DIAG_ARGS)),)
$(error ../diag_host/diag_host.py gave no arguments: see its message above)
endif
# The core's sources, one file per layer since 2026-12-28 (diag_host.py's CORE_C).
CORE_SRC := $(shell $(PYTHON) -B ../diag_host/diag_host.py core $(COREDIR))
ifeq ($(strip $(CORE_SRC)),)
$(error ../diag_host/diag_host.py found no whole core in $(COREDIR): see its message above)
endif

all: config_probe

config_probe: config_probe.c $(CORE_SRC) $(wildcard $(COREDIR)/gi_*.h) $(COREDIR)/gen_inhibit_core.h $(COREDIR)/gi_diag_table.c
	$(CC) $(CFLAGS) -o $@ config_probe.c $(CORE_SRC) $(DIAG_ARGS)

clean:
	rm -f config_probe

.PHONY: all clean
