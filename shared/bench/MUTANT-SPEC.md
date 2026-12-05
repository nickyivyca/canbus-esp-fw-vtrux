
**Status:** approved by the user on 2026-11-21, in the charge-interposer
reviewer's session, as a description; held by the user until that time's bench
runs closed and usage reset; written out on 2026-12-04 by the
charge-interposer reviewer from that description, with gen-inhibit's needs
(the gen-inhibit reviewer, 2026-11-21 and 2026-12-04), and approved as
written by the user on 2026-12-04. Read by the
gen-inhibit reviewer before merge. It extends the acceptance runner's can-fails
(`ACCEPT-SPEC.md` A10, `vtrux_bench/accept/canfail.py`); A10 is unchanged.

Why: each project's mutant runners grew apart (the interposer's harness
`--can-fail` modes, gen-inhibit's 67 mutant files and its C rebuilds), and
both ran mutants one at a time in a shared tree. One runner gives every
project the same rules, and parallel workers in `build.slice` cut the wall
time (user, 2026-11-21).

Requirements are numbered U1 to U14. The numbers are stable.

## 1. Mutants

- **U1. One runner.** `vtrux_bench.accept.canfail` runs every mutant set, for
  the acceptance runner (A10) and on its own from the command line, for any
  project's tester. A project's mutant runners move onto it at their next
  change.
- **U2. One mutant form.** A mutant set is a committed TOML file. Each
  `[[mutant]]` has:
  - `id`, unique in the file;
  - `file`, repo-relative, and `old` and `new`: `old` must match exactly once
    in that file, or the set is refused before anything runs;
  - `killer`: the check that must kill it, a name in the set's `[[check]]`
    table;
  - `scope`: `file`, `folder` or `tree`, the smallest copy it needs (U4);
  - optional `command`: its own command (U5);
  - optional `equivalent`, a written reason (U6).
- **U3. The unmutated run first.** Before any mutant, the runner runs every
  named killer on the unmutated copy. Each must PASS, or the set stops as
  `CONTROL FAILED` and no mutant runs.
- **U4. Each mutant in its own copy.** Each mutant runs in a fresh copy of the
  scope it declares, under a scratch root the caller gives (AGENTS.md,
  "Files and folders"). Nothing outside that copy is written: no fixed
  scratch names, no shared install folder, and no git state of the source
  tree. A `tree` copy may be a local git clone of the source at HEAD, so
  that a killer that reads git history, such as a decode from the committed
  DBC, can run in it. The copy is removed after the mutant ends, pass or fail, unless the
  keep switch is set. A copy that cannot be removed is printed with the
  reason.
- **U5. A per-mutant command.** A mutant may give its own command, run in its
  copy, such as gen-inhibit's rebuild of a C unit with the host compiler
  before its killer runs. Its exit and log are kept with the mutant's result.
- **U6. Equivalent mutants.** A mutant marked `equivalent` is run, and is
  expected to survive. It is reported apart, with its reason. It does not
  count as a hole, and it fails the set if it is killed: the reason is then
  wrong.

## 2. Outcomes

- **U7. Five outcomes, each reported apart:**
  - `KILLED`: its killer did not PASS;
  - `KILLED BY ANOTHER`: its killer PASSed, but another check named for the
    set did not;
  - `SURVIVED`: every check PASSed;
  - `BROKEN`: the mutated copy did not build, import or start, or its
    command failed before the killer ran, so the killer did not test it;
  - `EQUIVALENT`: as U6.
- **U8. The set's verdict.** The set PASSes only if the control passed and
  every mutant not marked equivalent is `KILLED`. `KILLED BY ANOTHER`,
  `SURVIVED` and `BROKEN` each fail it, naming the mutant. An expected killer
  that is wrong is a defect in the set, not a pass.

## 3. Running in parallel

- **U9. Workers in `build.slice`.** The runner runs mutants in parallel
  workers. On Linux, each worker's process is placed in `build.slice` and the
  placement is read back (AGENTS.md "Parallel work on the shared machine";
  shared/bench's placement setting). A worker that does not read back fails
  its mutant as `BROKEN`, with the reason.
- **U10. Separate limits for build and Python mutants.** The caller gives two
  worker limits: one for mutants with a build step (U5) and one for the
  others. Each defaults to a value the caller's settings name, so that
  build-class mutants stay within `build.slice`'s MemoryHigh.
- **U11. A per-mutant timeout.** Each mutant has a timeout from the set, with
  a default. A mutant that times out is `BROKEN`, and its process tree is
  killed.

## 4. Side-by-side checks in the chain runner

- **U12. Build-class slots.** The chain runner's host settings may give a
  slot count for build-class checks (a build, a host unit suite, an emulated
  suite, a mutant set), run in `build.slice`. Up to that many run at once,
  beside each other and beside wall-clock checks. Without the setting, they
  run one at a time, as now.
- **U13. Only checks marked safe.** A check runs in a build-class slot only
  if its suite marks it safe: it writes only folders of its own under the
  run's scratch root, uses no fixed path, port or bus group, and takes no
  bench lock. An unmarked check runs alone.
- **U14. Tests.** Each rule above has a test in shared/bench's tests that
  fails when the rule is switched off by a mutant, as `canfail.py`'s RULES
  are today.
