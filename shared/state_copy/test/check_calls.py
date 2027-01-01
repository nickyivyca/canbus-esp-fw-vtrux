#!/usr/bin/env python3
"""What state_copy calls, read from its compiled object (SPEC.md S2, S4, S5).

S5: the owner's call takes no lock, wakes no task and does not turn interrupts off. A host
run cannot show that, because the host has no such call to make. So this reads the object:
  - the whole component calls nothing but the platform calls agreed for the tests
    (README.md) and the C library's memory functions (S2: no CAN, network or log call);
  - state_copy_serve(), with every function of the object that it calls, calls nothing but
    esp_timer_get_time(), memcpy() and memset(). An atomic library call is refused there:
    on a chip with no atomic instructions, the C3, it masks interrupts;
  - with --chips, on the C3's and the S3's compilers, those functions have no instruction
    that writes the interrupt state (RISC-V: a csr write; Xtensa: rsil, wsr or xsr of PS,
    waiti).

    python3 shared/state_copy/test/check_calls.py [--src FILE] [--cc gcc] [--can-fail]
    python3 shared/state_copy/test/check_calls.py --chips [--can-fail]    # ESP-IDF v5.4.2 exported

--can-fail also checks small planted sources: the clean one must pass, and each of the
others must be refused for its own reason.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SERVE = "state_copy_serve"
MEMORY = {"memcpy", "memset"}
OWNER = MEMORY | {"esp_timer_get_time"}
WHOLE = OWNER | {"vTaskDelay", "xTaskGetTickCount", "malloc", "calloc", "free"}
ATOMIC = re.compile(r"^__(atomic|sync)_")

# name: compiler, objdump, flags, the instructions that write the interrupt state
CHIPS = {
    "esp32c3": ("riscv32-esp-elf-gcc", "riscv32-esp-elf-objdump",
                ["-march=rv32imc_zicsr_zifencei", "-mabi=ilp32"],
                re.compile(r"\t(csr(w|s|c|rw|rs|rc|wi|si|ci|rwi|rsi|rci)|wfi|mret|ecall)\b")),
    "esp32s3": ("xtensa-esp32s3-elf-gcc", "xtensa-esp32s3-elf-objdump", ["-mlongcalls"],
                re.compile(r"\t(rsil|waiti|syscall|[wx]sr\.ps)\b")),
}

PLANT = """#include "state_copy.h"
#include "esp_timer.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include <string.h>
void vPortEnterCritical(void); void xTaskNotifyGive(void *t);
atomic_uint a;
__attribute__((noinline)) static void helper(void) { %(helper)s }
bool state_copy_serve(state_copy_t *sc) { if (atomic_load(&a) == 0) { return false; }
    helper(); memset(sc, 0, 4); %(serve)s; return esp_timer_get_time() != 0; }
"""
PLANTS = [      # the name, helper's body, serve's extra, what the refusal must name (None: clean)
    ("clean", "atomic_store(&a, 0);", "", None),
    ("a lock in the owner's call", "atomic_store(&a, 0);", "vPortEnterCritical()", "vPortEnterCritical"),
    ("a wake in a function it calls", "xTaskNotifyGive(0);", "", "xTaskNotifyGive"),
    ("a sleep in the owner's call", "atomic_store(&a, 0);", "vTaskDelay(1)", "vTaskDelay"),
]
CHIP_PLANTS = {
    "esp32c3": [("an exchange in the owner's call", "atomic_store(&a, 0);", "atomic_exchange(&a, 1)", "__atomic_"),
                ("interrupts off", "__asm__ volatile(\"csrci mstatus, 8\");", "", "csr")],
    "esp32s3": [("interrupts off", "int p; __asm__ volatile(\"rsil %0, 3\" : \"=a\"(p)); (void)p;", "", "rsil")],
}


def out_of(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, check=True, text=True).stdout


def relocations(objdump, obj):
    """{function: the symbols it refers to}, from a build with a section per function. An
    Xtensa long call's symbol is in the function's .literal section."""
    refs, fn = {}, None
    for ln in out_of([objdump, "-r", obj]).split("\n"):
        m = re.match(r"RELOCATION RECORDS FOR \[(\S+)\]:", ln)
        if m:
            s = re.match(r"\.(?:text|literal)\.(\S+)$", m.group(1))
            fn = s.group(1) if s else None
            continue
        m = re.match(r"[0-9a-f]+\s+R_\S+\s+(\S+)", ln)
        if m and fn:
            sym = re.split(r"[-+]0x", m.group(1))[0]
            sym = re.sub(r"^\.(text|literal)\.", "", sym)
            refs.setdefault(fn, set()).add(sym)
    return refs


def judge(cc, objdump, flags, irq, src, work):
    """The reasons that src is refused; [] is a pass."""
    bad = []
    for opt in ("-Os", "-O2"):
        obj = os.path.join(work, "o.o")
        subprocess.run([cc, "-std=c11", opt, "-w", "-ffunction-sections", "-fno-stack-protector"] + flags +
                       ["-I" + os.path.join(HERE, "host"), "-I" + os.path.join(HERE, "..", "include"),
                        "-c", "-o", obj, src], check=True)
        table = out_of([objdump, "-t", obj]).split("\n")
        undefined = {ln.split()[-1] for ln in table if "*UND*" in ln}
        functions = {ln.split()[-1] for ln in table if re.search(r"\sF\s+\.text\.", ln)}
        if SERVE not in functions:
            return ["%s: no %s in the object" % (opt, SERVE)]
        calls = {s for s in undefined if s in WHOLE or ATOMIC.match(s)}
        for s in sorted(undefined - calls):
            bad.append("%s: the component refers to %s" % (opt, s))
        refs = relocations(objdump, obj)
        todo, owner = [SERVE], set()
        while todo:
            f = todo.pop()
            if f in owner:
                continue
            owner.add(f)
            for s in sorted(refs.get(f, ())):
                if s in functions:
                    todo.append(s)
                elif s in undefined and s not in OWNER:
                    bad.append("%s: the owner's call reaches %s, in %s" % (opt, s, f))
        if irq:
            fn = None
            for ln in out_of([objdump, "-d", obj]).split("\n"):
                m = re.match(r"[0-9a-f]+ <([^>]+)>:", ln)
                if m:
                    fn = m.group(1)
                elif fn in owner and irq.search(ln):
                    bad.append("%s: the owner's call has the instruction %s, in %s"
                               % (opt, " ".join(ln.split("\t")[2:]).strip(), fn))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", default=os.path.join(HERE, "..", "state_copy.c"))
    ap.add_argument("--cc", default="gcc")
    ap.add_argument("--chips", action="store_true")
    ap.add_argument("--can-fail", action="store_true")
    a = ap.parse_args()
    builds = CHIPS if a.chips else {"host": (a.cc, "objdump", [], None)}
    for name, b in builds.items():
        if shutil.which(b[0]) is None or shutil.which(b[1]) is None:
            print("REFUSED: %s or %s is not on the PATH (export ESP-IDF v5.4.2)" % (b[0], b[1]))
            return 2
    scratch = os.path.join(ROOT, "scratch")
    os.makedirs(scratch, exist_ok=True)
    ok = True
    with tempfile.TemporaryDirectory(prefix="state_copy-calls_", dir=scratch) as work:
        for name, (cc, objdump, flags, irq) in builds.items():
            bad = judge(cc, objdump, flags, irq, a.src, work)
            for b in bad:
                print("FAIL %s: %s" % (name, b))
            print("%s: %s" % (name, "FAILED" if bad else "pass"))
            ok = ok and not bad
            if not a.can_fail:
                continue
            for what, helper, serve, want in PLANTS + CHIP_PLANTS.get(name, []):
                src = os.path.join(work, "plant.c")
                with open(src, "w", encoding="utf-8", newline="\n") as f:
                    f.write(PLANT % {"helper": helper, "serve": serve})
                bad = judge(cc, objdump, flags, irq, src, work)
                good = not bad if want is None else any(want in b and "owner's call" in b for b in bad)
                print("%s %s, planted: %s: %s" % ("ok  " if good else "FAIL", name, what,
                                                  "; ".join(bad) or "passes"))
                ok = ok and good
    print("check_calls: %s" % ("pass" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
