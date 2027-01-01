# shared/state_copy's tests (README.md).
#
#   make -C shared/state_copy/test run        # the cases and the stress run, on the component
#   make -C shared/state_copy/test standins   # the tests' can-fail: each broken form must be caught
#   make -C shared/state_copy/test calls      # what the owner's call may do (S5), on the host's object
#   make -C shared/state_copy/test calls-chips  # the same on the C3's and the S3's compilers (needs ESP-IDF v5.4.2 exported)
#   make -C shared/state_copy/test cxx        # the public header in C++11 (S2)
#
# Binaries go to the worktree's scratch/ (AGENTS.md, "Files and folders");
# give OUT=<folder> to put them elsewhere.

CC     ?= gcc
CXX    ?= g++
PYTHON ?= python3.13 -B
OUT    ?= ../../../scratch/state_copy-test
SRC    ?= ../state_copy.c
WARN   := -Wall -Wextra -Werror
BASE   := -std=c11 -O1 -g $(WARN) -pthread -fno-omit-frame-pointer -D_POSIX_C_SOURCE=200809L
INC    := -Ihost -I../include
HDR    := ../include/state_copy.h $(wildcard host/*.h host/*/*.h)
ASAN   := -fsanitize=address,undefined
TSAN   := -fsanitize=thread
READS  ?= 200000

# No destroy call, so what create allocated is still held at the end.
export ASAN_OPTIONS := detect_leaks=0:exitcode=99
export UBSAN_OPTIONS := halt_on_error=1:exitcode=98
export TSAN_OPTIONS := exitcode=66:halt_on_error=1

all: $(OUT)/cases_asan $(OUT)/cases_tsan $(OUT)/stress_asan $(OUT)/stress_tsan

$(OUT)/cases_asan: test_state_copy.c $(SRC) $(HDR)
	mkdir -p $(OUT)
	$(CC) $(BASE) $(ASAN) $(INC) -o $@ test_state_copy.c $(SRC)
$(OUT)/cases_tsan: test_state_copy.c $(SRC) $(HDR)
	mkdir -p $(OUT)
	$(CC) $(BASE) $(TSAN) $(INC) -o $@ test_state_copy.c $(SRC)
$(OUT)/stress_asan: stress_state_copy.c $(SRC) $(HDR)
	mkdir -p $(OUT)
	$(CC) $(BASE) $(ASAN) $(INC) -o $@ stress_state_copy.c $(SRC)
$(OUT)/stress_tsan: stress_state_copy.c $(SRC) $(HDR)
	mkdir -p $(OUT)
	$(CC) $(BASE) $(TSAN) $(INC) -o $@ stress_state_copy.c $(SRC)

# One process per case.
run: all
	@fail=0; for b in cases_asan cases_tsan; do \
	    cases=$$($(OUT)/$$b); test -n "$$cases" || { echo "FAIL $$b: no cases"; fail=1; }; \
	    for c in $$cases; do $(OUT)/$$b $$c || { echo "FAIL $$b $$c"; fail=1; }; done; done; \
	for b in stress_asan stress_tsan; do $(OUT)/$$b $(READS) || { echo "FAIL $$b"; fail=1; }; done; \
	test $$fail -eq 0 && echo "state_copy: every case and both stress runs passed"

standins:
	$(PYTHON) standins.py --cc $(CC) --out $(OUT)/standins

calls:
	$(PYTHON) check_calls.py --cc $(CC) --src $(SRC) --can-fail

calls-chips:
	$(PYTHON) check_calls.py --src $(SRC) --can-fail --chips

cxx:
	mkdir -p $(OUT)
	$(CXX) -std=c++11 $(WARN) $(INC) -c -o $(OUT)/cxx.o cxx_header.cpp

clean:
	rm -rf $(OUT)

.PHONY: all run standins calls calls-chips cxx clean
