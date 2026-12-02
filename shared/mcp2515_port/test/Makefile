# The MCP2515 fake's own tests (../SPEC.md M14). See README.md.
#
#   make -C shared/mcp2515_port/test run      # from the repo root
#   make -C shared/mcp2515_port/test mutants  # mutate.py: every mutant must fail
#   make -C shared/mcp2515_port/test cxx      # the fake compiled as C++11, as g++ builds it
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

mutants:
	$(PYTHON) -B mutate.py --cc $(CC)

cxx:
	mkdir -p $(OUT)
	$(CXX) -std=c++11 -x c++ $(WARN) $(INC) -c -o $(OUT)/mcp2515_fake_cxx.o mcp2515_fake.c
	$(CXX) -std=c++11 -x c++ $(WARN) $(INC) -c -o $(OUT)/mcp_fake_idf_cxx.o mcp_fake_idf.c

.PHONY: all run mutants cxx
