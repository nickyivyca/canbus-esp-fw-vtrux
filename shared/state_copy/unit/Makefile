# state_copy's unit tests: state_copy.c compiled on the host against the
# stand-ins in mock/: the scripted cases, every order of the two sides, two
# threads (plain, and with ThreadSanitizer), and the header in C++. See
# README.md.
#
#   make -C shared/state_copy/unit run
#
# The binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders"),
# never into this folder; give OUT=<folder> to put them elsewhere.

CC       ?= gcc
CXX      ?= g++
OUT      ?= ../../../scratch/state_copy-unit
WARN     := -Wall -Wextra -Werror
INC      := -Imock -I../include
CFLAGS   ?= -std=c11 -O1 -g
CXXFLAGS ?= -std=c++17 -O1 -g
READS    ?= 20000

DEPS := ../state_copy.c ../include/state_copy.h $(wildcard mock/*.h mock/*/*.h)
BINS := $(addprefix $(OUT)/,test_cases test_orders test_threads test_threads_tsan test_header)

all: $(BINS)

$(OUT)/test_cases: test_cases.c $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(WARN) $(INC) -fsanitize=address,undefined -o $@ $<

# ucontext.h needs the XSI names, which -std=c11 leaves out.
$(OUT)/test_orders: test_orders.c $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(WARN) $(INC) -D_XOPEN_SOURCE=700 -O2 -o $@ $<

$(OUT)/test_threads: test_threads.c $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(WARN) $(INC) -D_POSIX_C_SOURCE=200809L -O2 -pthread -o $@ $<

$(OUT)/test_threads_tsan: test_threads.c $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(WARN) $(INC) -D_POSIX_C_SOURCE=200809L -fsanitize=thread -pthread -o $@ $<

# state_copy.c in C, and the test in C++ on the public header.
$(OUT)/test_header: test_header.cpp $(DEPS)
	mkdir -p $(OUT)
	$(CC) $(CFLAGS) $(WARN) $(INC) -c -o $(OUT)/state_copy.o ../state_copy.c
	$(CXX) $(CXXFLAGS) $(WARN) $(INC) -o $@ $< $(OUT)/state_copy.o

run: all
	$(OUT)/test_cases
	$(OUT)/test_orders
	$(OUT)/test_threads $(READS)
	$(OUT)/test_threads_tsan $(READS)
	$(OUT)/test_header

clean:
	rm -f $(BINS) $(OUT)/state_copy.o

.PHONY: all run clean
