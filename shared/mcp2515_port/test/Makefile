# The MCP2515 fake's own tests (../SPEC.md M14). See README.md.
#
#   make -C shared/mcp2515_port/test run      # from the repo root
#   make -C shared/mcp2515_port/test mutants  # mutate.py: every mutant must fail
#   make -C shared/mcp2515_port/test cxx      # the fake compiled as C++11, as g++ builds it
#   make -C shared/mcp2515_port/test port     # the port's cases on the fake, on the three chips
#   make -C shared/mcp2515_port/test switch-rows  # the build-switch tables, with their can-fails
#   make -C shared/mcp2515_port/test standins # the port cases' can-fail: each broken stand-in caught
#
# Binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders");
# give OUT=<folder> to put them elsewhere.

CC     ?= gcc
CXX    ?= g++
PYTHON ?= python3.13
OUT    ?= ../../../scratch/mcp2515_port-test
WARN   := -Wall -Wextra -Werror
CFLAGS ?= -std=c11 -O1 -g $(WARN) -fsanitize=address,undefined -fno-sanitize-recover=all \
          -fno-omit-frame-pointer
INC    := -Ihost -I.

CHIP := mcp2515_fake.c mcp2515_fake.h
IDF  := mcp_fake_idf.c mcp_fake_idf.h $(wildcard host/*.h host/*/*.h)

CONF := ../test_app/main/conformance.c ../test_app/main/conformance.h ../test_app/main/mcp2515_regs.h

all: $(OUT)/test_mcp2515_fake $(OUT)/test_mcp_fake_idf $(OUT)/test_conformance

# The board's conformance sequence on the fake: the transcript the board's is
# diffed against.
$(OUT)/test_conformance: test_conformance.c $(CHIP) $(CONF)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -I. -I../test_app/main -o $@ test_conformance.c ../test_app/main/conformance.c mcp2515_fake.c

$(OUT)/test_mcp2515_fake: test_mcp2515_fake.c $(CHIP)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) -I. -o $@ test_mcp2515_fake.c mcp2515_fake.c

$(OUT)/test_mcp_fake_idf: test_mcp_fake_idf.c $(CHIP) $(IDF)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_mcp_fake_idf.c mcp_fake_idf.c mcp2515_fake.c

run: all
	$(OUT)/test_mcp2515_fake
	$(OUT)/test_mcp_fake_idf
	$(OUT)/test_conformance

# The port's cases (test_port_on_fake.c) against the port and can_port's
# restart stop (C7), with no TWAI driver in the build: MCP_FAKE_TARGET 0 is
# the S3, 1 the C3, 2 a two-core chip M12's stop does not know.
PORT_SRC := ../mcp2515_port.c ../mcp2515_port_restart.c ../../can_port/can_port.c \
            ../../can_port/can_port_restart.c
PORT_DEP := test_port_on_fake.c $(PORT_SRC) ../include/mcp2515_port.h ../mcp2515_port_priv.h \
            ../../can_port/include/can_port.h $(CHIP) $(IDF)
PORT_INC := $(INC) -I../../twai_port/test/include -I../include -I.. -I../../can_port/include \
            -I../../can_port -DCAN_PORT_HAVE_TWAI_PORT=0 -DCAN_PORT_HAVE_MCP2515_PORT=1
PORT_BIN := $(OUT)/test_port_on_fake_s3 $(OUT)/test_port_on_fake_c3 $(OUT)/test_port_on_fake_other

$(OUT)/test_port_on_fake_s3: $(PORT_DEP)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(PORT_INC) -DMCP_FAKE_TARGET=0 -o $@ test_port_on_fake.c $(PORT_SRC) mcp_fake_idf.c mcp2515_fake.c
$(OUT)/test_port_on_fake_c3: $(PORT_DEP)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(PORT_INC) -DMCP_FAKE_TARGET=1 -o $@ test_port_on_fake.c $(PORT_SRC) mcp_fake_idf.c mcp2515_fake.c
$(OUT)/test_port_on_fake_other: $(PORT_DEP)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(PORT_INC) -DMCP_FAKE_TARGET=2 -o $@ test_port_on_fake.c $(PORT_SRC) mcp_fake_idf.c mcp2515_fake.c

port: $(PORT_BIN)
	fail=0; for b in $(PORT_BIN); do $$b || fail=1; done; \
	test $$fail -eq 0 && echo "test_port_on_fake: every case passed on every chip"

switch-rows:
	$(PYTHON) -B test_switch_rows.py --cc $(CC) --can-fail

# The port cases' can-fail: port_standin.c passes every case unbroken, and
# fails one by a check with each rule broken.
standins:
	$(PYTHON) -B standins.py --cc $(CC)

mutants:
	$(PYTHON) -B mutate.py --cc $(CC)

cxx:
	mkdir -p $(OUT)
	$(CXX) -std=c++11 -x c++ $(WARN) $(INC) -c -o $(OUT)/mcp2515_fake_cxx.o mcp2515_fake.c
	$(CXX) -std=c++11 -x c++ $(WARN) $(INC) -c -o $(OUT)/mcp_fake_idf_cxx.o mcp_fake_idf.c

.PHONY: all run port switch-rows standins mutants cxx
