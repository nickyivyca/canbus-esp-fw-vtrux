# shared/state_copy/unit/

The component's unit tests (the implementor's): `state_copy.c` compiled on the
host, with no ESP-IDF, against the stand-ins in `mock/`. Self-checks, not
verification.

    make -C shared/state_copy/unit run      # from the repo root

The binaries go to `scratch/state_copy-unit/` at the worktree's root.

| File | What |
|---|---|
| `test_cases.c` | the scripted cases, on one thread, built with AddressSanitizer: the refusals of `state_copy_create()`; the owner's call with no request, which calls nothing (S4); a copy, its size, one look per tick and the reader's own buffer (S3); the wake after the request is posted, and none (S8); the timeout, the request withdrawn with no copy made for it, and the next one free (S7); an answer in the last tick; a second reader refused at once (S6); reads while a late copy is not finished refused, and the next one answered with a copy of its own (S7); the numbers' wrap; the times (S10). A refusal leaves the reader's buffer as it was. |
| `test_orders.c` | every order of the two sides (S7): the reader and the owner run as two coroutines that stop before each load and store of the three numbers and in the middle of each copy, and the search runs each way to take their steps in turn, about 290,000 orders for one to three reads and one or two owner's calls. In each: no copy half written, none older than its request, no refusal that writes the reader's buffer, no copy for a request that the reader gave up on as not begun, and a read answered at the end. One memory for both sides, so it does not cover the fences. |
| `test_threads.c` | one owner and two readers on real threads, built plain and with ThreadSanitizer, which reports an access that the atomics do not order (S5). Not covered: a weaker order in place of the sequentially consistent one in `state_copy.c`'s GIVING UP. With one, the owner could make a copy for a request that the reader gave up on as not begun. That copy is still never returned. |
| `test_header.cpp` | the public header in C++ (S2), and the calls linked from it |
| `mock/` | stand-ins for `esp_err.h`, `esp_timer.h`, `freertos/FreeRTOS.h` and `freertos/task.h`; each test defines the clock, the tick and the sleep |
| `mutate.py` | the mutants: each breaks one behaviour of `state_copy.c` in a copy, and the run passes only if the unmutated build passes and every mutant builds and fails one of the binaries. `python3 shared/state_copy/unit/mutate.py [--only N,N...]` from the repo root, on Linux; its copies go in its own folder under `scratch/state_copy-unit-mutants/`, removed when it ends. |
| `Makefile` | the build |
