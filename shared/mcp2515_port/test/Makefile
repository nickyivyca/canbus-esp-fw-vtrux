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
INC    := -I.

FAKE := mcp2515_fake.c mcp2515_fake.h

all: $(OUT)/test_mcp2515_fake

$(OUT)/test_mcp2515_fake: test_mcp2515_fake.c $(FAKE)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(INC) -o $@ test_mcp2515_fake.c mcp2515_fake.c

run: all
	$(OUT)/test_mcp2515_fake

mutants:
	$(PYTHON) -B mutate.py --cc $(CC)

cxx:
	mkdir -p $(OUT)
	$(CXX) -std=c++11 -x c++ $(WARN) $(INC) -c -o $(OUT)/mcp2515_fake_cxx.o mcp2515_fake.c

.PHONY: all run mutants cxx
