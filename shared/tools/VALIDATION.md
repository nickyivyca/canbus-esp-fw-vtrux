# Shared build tooling: validation evidence

Why each requirement in `SPEC.md` is written as it is. Test evidence, that
the tooling meets them, is in `VERIFICATION.md`.

**How to read this file.** Each requirement has:
- **Basis:** the ruling, measurement or reading the requirement rests on.
  Most rest on a user ruling, cited with its date and where it is recorded.
- **Exposed by** (where there is one): the finding that showed the earlier
  wording or tooling was wrong. A finding is cited as what exposed the
  problem. The basis is the correction or ruling that followed.
- **Context** (where there is one): a measurement made on another toolchain,
  board or code base. It points the same way but is not a basis for this
  requirement.
- **Status:** *validated*, or *basis pending*, saying what is missing.
  Validation may be incomplete, but never silently.

A pass recorded against the tooling this replaces (gen-inhibit's
`prod_build.py` and build checks, the interposer's PlatformIO build scripts)
verified that tooling. It is not cited here.

**Where things are.** The port plan is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`.
gen-inhibit's spec and test evidence are `gen-inhibit/SPEC.md` and
`gen-inhibit/VERIFICATION.md` on `gen-inhibit/main` (moved from reverse-it
2026-11-07, with their section numbers kept, so "gen-inhibit test evidence,
section N" below is that file's section N); its tracker is
`$REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-review-2026-09-22.md`. The
interposer's test evidence is `charge-interposer-test-evidence.md` in that
same folder.

## 2. Identity

### R1. Image hash
- **Basis:** port plan goal 13 (user, 2026-10-17).
- **Status:** validated.

### R2. Code hash
- **Basis:** port plan goal 13, "The code hash covers the flashed image, not
  the ELF" (user, 2026-10-17). The ELF's debug sections, never flashed,
  differ between host OSes because each host's prebuilt toolchain records
  its own internal header paths, so the code hash is taken over the `.bin`
  with the host-dependent fields blanked.
- **Context:** interposer test evidence, "Reproducible builds and the
  manifest's git fields", part (b), 2026-10-08. Same commit built on
  NICKY-XPS and on madhouse-debian, six images: equal lengths, differing
  only in 32 bytes at 0xb0 (the descriptor's ELF hash) and the trailing 33
  bytes. Those were PlatformIO/Arduino images, not ESP-IDF 5.4.1 project
  builds.
- **Measurement:** gen-inhibit test evidence, section 13, "What a cross-host IDF 5.4.1 build differs in, for the code-identical clause" (tester, 2026-10-23; run files `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/runs/repro_a24de99/`, `compare_cross_host.json` sha256 `362121ef...`, `compare_madhouse.json` sha256 `1d526a5d...`). `gen-inhibit/main` `a24de99` with
  `CONFIG_APP_REPRODUCIBLE_BUILD` on, built at two paths on madhouse-debian
  and two on NICKY-XPS. Across hosts the `.bin`s have the same length and
  segments and differ in three runs only: the descriptor's ELF hash (32
  bytes at 0xb0), the trailing checksum (1) and the trailing SHA-256 (32),
  all inside the blank list. The ELFs differ only in `.debug_info`,
  `.debug_line` and `.debug_line_str`, as goal 13 expected. A control with
  one line of code duplicated differs throughout the code segment.
  Checked by the reviewer: the code hash as R2 defines it, computed
  independently on the four images, is the same for all four
  (`8f02c415...`) and different for the control.
- **Why version and date/time are blanked too:** they do not differ across
  hosts (the date and time are zero with the reproducible option on). The
  version is blanked so that a commit that changes no code keeps its code
  hash (R3); the date and time cover a build without the option.
- **Status:** validated.

### R3. Evidence cites the code hash
- **Basis:** port plan goal 13 (user, 2026-10-17): a commit that changes no
  code keeps its evidence across branches and merges. gen-inhibit tracker A5
  (user, 2026-10-19): bench results carry to a release build by code hash.
- **Status:** validated.

### R4. The commit enters the image once
- **Basis:** port plan goal 13 (user, 2026-10-17). gen-inhibit's `0x7F3`
  moves to the image-hash prefix with the tooling (user, 2026-10-19, tracker
  A3/A8; plan step 0c).
- **The version string's form** (user, 2026-10-25, in the gen-inhibit
  reviewer's session): ESP-IDF's default, written once here so that both
  projects cite one rule. In ESP-IDF v5.4.1, `tools/cmake/project.cmake`
  takes `PROJECT_VER` from, in order, a set `PROJECT_VER`, `version.txt`,
  `project()`'s `VERSION` argument, then `git describe` with `--always
  --tags --dirty` (`GetGitRevisionDescription.cmake`), and
  `CONFIG_APP_PROJECT_VER_FROM_CONFIG` overrides it. The string is a label
  (R6). A fixed form, the commit cut to a set length, was put to the user
  and not taken: evidence carries by the code hash, which blanks the field
  (R2, R3), and the image hash only has to name a build, which a
  clone-dependent string still does. A rule that no tag is cut on a project
  branch, which would keep the commit in every version string (a build at a
  tagged commit gets the tag name alone), was also put to the user and not
  taken (user, 2026-10-25): tags may later name a project commit, for
  example a development build promoted to a truck build.
- **`project_name`** (user, 2026-10-25, in the gen-inhibit reviewer's
  session): written once here because both projects set it the same way.
  gen-inhibit's spec 12.3 item 3 keeps its variant suffixes (`_man` or
  `_auto`, `_flt`, `_rt`), which its build-output checks read, for
  example to refuse a flight image named for a test-only variant. The
  interposer's spec 8.2 takes `interposer_<variant>` from its step 2a
  (user, 2026-10-25, in the interposer reviewer's session), moving the
  variant tag from the image's file name into the descriptor. The variant
  is the label inside the image; the image hash is its identity (R6).
- **Status:** validated.

### R5. Identity independent of branch, clone path and host OS
- **Basis:** port plan goal 11 (user, 2026-10-17): a feature-branch build
  and a `main` build of the same files get the same identity. Goal 13 for
  the code hash across host OSes. Plan step 0b (user, 2026-10-17): without
  `CONFIG_APP_REPRODUCIBLE_BUILD`, absolute source paths baked in by
  `ESP_ERROR_CHECK` and `assert` give identical code in two clones two code
  hashes.
- **Context:** the interposer's same-host builds at two paths gave identical
  ELF and `.bin` (interposer test evidence, same entry as R2, part (a)).
  PlatformIO, not ESP-IDF 5.4.1.
- **Measurement:** the R2 entry. Same host at two paths: byte-identical,
  `.bin` and ELF, on both hosts. Across hosts: the same code hash.
  On NICKY-XPS the first pair was built with ccache on; rebuilt with it
  off (gen-inhibit test evidence, section 13, "x1 and x2 again with
  ccache off", 2026-10-23), both gave the same bytes.
- **Corrected 2026-10-23 (user):** the first bullet read "the same files ...
  give the same image hash", which R4 makes false across commits. Exposed by
  the implementor's reading on C6f. The basis, goal 11's "same files, same
  identity", is met by the code hash.
- **Narrowed 2026-10-25 (user, in the gen-inhibit reviewer's session):** the
  first bullet read "at any clone path". ESP-IDF's default version string
  (R4) depends on the clone: git lengthens its abbreviation of the commit as
  the clone's object count grows, and a reachable tag prefixes the commit
  (`<tag>-<n>-g<sha>`), while a commit exactly at a tag gets the tag name
  alone. So the image hash is promised across worktrees
  of one clone only; across clones, the code hash. Step 0b's two-path
  rebuild (two worktrees of one clone, gen-inhibit tracker, 2026-10-25) is
  within the narrowed bullet.
- **Narrowed again 2026-11-07 (user, in the gen-inhibit reviewer's
  session):** the first bullet promised the image hash across worktrees of
  one clone. The clone's growth changes it too. The interposer's release
  stand-in of `cf1b911`, built in one clone on 2026-11-03 and 2026-11-05,
  gave image hashes `640a94ea...` and `da2d2d41...`. The two images differ
  only in the version string (`cf1b911` against `cf1b9113`) and the fields
  that follow from it; the clone had passed 2^14 objects between the two
  builds; both records give one code hash (`745231a6...`). The interposer
  tester's finding (interposer test evidence, section 9, "Port step 2a
  acceptance", item (g)) is cited only as what exposed this. The user chose to say so in R5 and R19, not to fix the
  abbreviation length in the tooling or to have the tooling set the
  version (the other two of three options). The bullet now promises the
  code hash for one commit in any clone, and says when the image hash can
  differ.
- **Status:** validated.

### R6. Identity never rests on the version string or the file name
- **Basis:** user, 2026-10-23 (requirements list review), following goals 11
  and 13: with identity in the image hash and code hash, a name is only a
  label.
- **Exposed by:** gen-inhibit spec 12.3 item 3 records two builds that
  produced new code under an old clean-looking name: 2026-09-29 (five edited
  files rebuilt as `5364648`, overwriting the verified image of that name)
  and 2026-10-13 (an `idf.py build` over edited `.c` files, named `a3394ca`).
- **Status:** validated.

### R7. Component digest
- **Basis:** port plan goal 13 and "The split", Rules (user, 2026-10-17):
  content plus relative paths, never a git ref, so a component that moves
  folder keeps its digest. The documents are left out by name rather than
  code being listed by type (user, 2026-10-23; gen-inhibit tracker D6):
  writing evidence into `VERIFICATION.md` beside the code would otherwise
  change the digest that evidence names, and a new or unexpected file type
  is counted rather than missed.
- **Line endings** (user, 2026-10-23): the digest hashes bytes on disk, so
  line endings change it. Checkouts are pinned to LF by `.gitattributes`
  (`shared/` `440aa80`). A file an editor saves as CRLF still changes the
  digest; that gap is accepted, with no byte check (ruled in the
  methodology owner's session, recorded in the port plan; AGENTS.md "Line
  endings").
- **Edges** (user, 2026-10-24, in the gen-inhibit reviewer's session): a
  `.gitignore` is left out in any folder, not only at the root; only names
  ending `.md`, matched case-sensitively, are documents, so `.markdown` and
  `README.MD` are counted, by the same rule that an unexpected file is
  counted rather than missed; paths use `/` on every host OS, so a pin (R23)
  checks the same on Windows and on Linux. Raised by the gen-inhibit
  tester's R7 cases, C6f part A.
- **Exposed by:** the gen-inhibit reviewer's read of the bench lock spec's
  move to `shared/bench/SPEC.md` (2026-10-23). Under the definition then in
  force, adding `SPEC.md` changed `shared/bench`'s digest, and goal 20 item 6
  puts `VERIFICATION.md` beside the code.
- **Status:** validated.

## 3. Release builds

### R8. Clean worktree
- **Basis:** gen-inhibit spec 12.3 item 3, "Prod builds are built on a clean
  tree" (user, 2026-10-05). Port plan goal 13 (user, 2026-10-17) and Layer 0,
  which keeps `prod_build.py` refusal 1 as a generic mechanism.
- **Why it stays** (user, 2026-10-23, in the gen-inhibit reviewer's session,
  on the reviewer's reading): the original reason was a stale image name
  (R6). With identity no longer in the name, what remains is that the
  record's commit (R13) must describe the image, which holds only if nothing
  outside that commit was built.
- **Extended 2026-10-23 (user):** the checks after the reconfigure and at the
  end follow from the same reason: a reconfigure that rewrites a tracked
  file (`sdkconfig`, `dependencies.lock`), or a HEAD that moves during the
  build, leaves an image the record's commit does not describe. Raised by
  the implementor on C6f; not yet seen on a real build.
- **`sdkconfig` committed** (user, 2026-10-24, in the gen-inhibit reviewer's
  session, option a of two): raised by the interposer reviewer on reading
  R18. R18 compares only the options a profile names and leaves the rest to
  the committed `sdkconfig` through this check, but a project that ignored
  `sdkconfig` would pass it, since git does not report ignored files.
  gen-inhibit commits its `sdkconfig` today; the interposer will in its
  step 2a. It is the file the build used, since IDF lets a build take
  `SDKCONFIG` from elsewhere (the interposer reviewer, on reading this
  clause). That file is `project_description.json`'s `config_file`, IDF's
  `SDKCONFIG` build property: it covers `-D SDKCONFIG`, a preset, a
  `set(SDKCONFIG)` in the project's `CMakeLists.txt` and the default
  `<project>/sdkconfig` (IDF v5.4.1 `tools/cmake/project.cmake`,
  `build.cmake`, `project_description.json.in`). `CMakeCache.txt`, named
  first, holds `SDKCONFIG` only when it was given with `-D` or a preset
  (the implementor, on reading the clause).
- **Not covered, accepted** (user, 2026-10-23): a file whose CRLF bytes are
  what git last checked out or added passes the clean check, while the
  build and the R7 digest see the CRLF bytes. No byte check is added (see
  R7). Corrected 2026-10-24: this note first said any CRLF save passes. The
  gen-inhibit tester measured on git 2.52.0.windows.1 and 2.47.3 that a CRLF
  save over a file committed as LF shows as modified, so R8 refuses it
  (shared/tools VERIFICATION.md, "R9, R13 fixes, and R17's shared/ roots";
  AGENTS.md corrected by the methodology owner, 2026-10-24).
- **Status:** validated.

### R9. Reconfigure first
- **Basis:** gen-inhibit spec 12.3 item 3 (user, 2026-10-05): ESP-IDF fixes
  the embedded version when CMake configures, not when it builds. Under R4
  the commit is in that version field, so a build without a reconfigure can
  carry an old commit. Port plan Layer 0 keeps refusal 4.
- **Changed 2026-10-23 (user): ccache off.** The implementor's end-to-end
  self-check on `3b6da97` showed `idf.py`'s CMake call carrying
  `-DCCACHE_ENABLE=1` on NICKY-XPS. Read in ESP-IDF v5.4.1: `idf.py`'s
  `--ccache/--no-ccache` option defaults off but reads `IDF_CCACHE_ENABLE`
  (`tools/idf_py_actions/core_ext.py`), and the IDF export sets
  `IDF_CCACHE_ENABLE=1` wherever the ccache tool is installed (its
  `export_vars` in `tools/tools.json`). So whether a release build used the
  cache depended on how the host's IDF was installed. With the cache on, the
  R19 rebuild is served from the first build's objects and shows nothing
  about the compile. A release build gains little from the cache: every
  source includes `sdkconfig.h`, so bench and dev builds with other options
  leave nothing a release build can reuse. Ruled off (option A of three).
- **The fixed `SOURCE_DATE_EPOCH`:** see R19's readings (user, 2026-10-24).
- **Status:** validated.

### R10. Downloaded components checked after the reconfigure
- **Basis:** gen-inhibit spec 12.3 item 3 (user, 2026-10-05): the
  `CHECKSUMS.json` and `dependencies.lock` checks. Port plan Layer 0 keeps
  refusal 3. "After the reconfigure" is the correction below.
- **Exposed by:** gen-inhibit test evidence, 12.3, on `e3d9437`, NOT AS
  SPECIFIED (reviewer's ruling): on a fresh clone the component check ran
  before the reconfigure fetched `espressif__mdns`, reported "managed
  components: none on disk", and no row covered the component in the image.
  Fixed in `2df3c17`.
- **Changed 2026-10-23 (user), option (a):** as first written, R10 required
  a `CHECKSUMS.json` for every component, which the Component Manager
  supplies only for registry downloads, so a shared component pinned by git
  (port plan goal 12) would have refused every release build. Raised by the
  implementor on C6f. From the Component Manager's source (2.5.2, in
  IDF 5.4.1's environment; the implementor's read, 2026-10-23):
  - `dependencies.lock` carries a `component_hash` for every downloaded
    component, git sources included;
  - strict mode (`IDF_COMPONENT_STRICT_CHECKSUM`, off by default) re-hashes
    each component's folder at configure time and stops the configure on a
    changed file; for a git component that re-hash also catches an added
    file;
  - `IDF_COMPONENT_OVERWRITE_MANAGED_COMPONENTS` skips the check entirely;
  - for a component with a `CHECKSUMS.json`, strict mode checks only the
    files it lists and never looks for an unlisted one, so R10's own
    unlisted-file check stays.
  Using the manager's own check, rather than recomputing its hash, avoids
  keeping a copy of its file rules in step with it.
- **No lock** (user, 2026-10-24, in the gen-inhibit reviewer's session,
  option A of two): a release build without `dependencies.lock` is refused,
  rather than allowed when nothing is downloaded. One rule with no carve-out,
  and it fails closed: a project that does download components but has no
  lock after the reconfigure is caught by the same refusal. The cost is a
  one-line manifest in a project that downloads nothing. gen-inhibit has a
  lock today. The interposer, still PlatformIO, has none of its own (the
  manifest and lock at its branch's root are upstream WiCAN's); its IDF
  project gets a manifest, and so a lock, at port stage (a) step 2a, where
  arduino-esp32 comes from the Component Manager. Raised by the gen-inhibit tester's R22 case (IDF's
  hello_world, C6f part A), which was refused with a raw file-not-found
  error.
- **Status:** validated.

### R11. The image is the one the build names
- **Basis:** reviewer's reading of gen-inhibit spec 12.3 item 3, 2026-10-21
  (tracker finding row): the image is `build/project_description.json`'s
  `app_bin`, and a missing name or file is a refusal.
- **Exposed by:** `prod_build.py` recorded the newest `.bin` in `build/`,
  not the image the build named. Fixed in `95aa77a`, closed on tester
  evidence 2026-10-21.
- **Status:** validated.

### R12. Reproducible build on
- **Basis:** gen-inhibit tracker A4 (user, 2026-10-19); port plan step 0b
  (user, 2026-10-17), for the reason under R5.
- **Measurement, in part:** the R2 entry shows the second half of step 0b's
  acceptance, a rebuild from a second clone path giving the same code hash,
  with the option on.
- **Status:** basis pending for the first half: a comparison of builds with
  the option off and on, showing that only path strings and the build date
  and time change. Every build in the R2 entry had the option on.

### R13. One record per release build
- **Basis:** port plan goal 13 (user, 2026-10-17): one record named by the
  image hash, with the `.elf` and `.bin`, under `$REVERSE_IT_DIR`, stopping
  if it is unset; never edited, so SeaDrive has nothing to conflict on. The
  record's contents: user, 2026-10-23 (requirements list review). The pin
  fields follow goal 20 item 8 (user, 2026-10-23): reproducing a result
  needs the project commit and each pinned shared version. Recording the
  build tooling's own pin: user, 2026-10-23, in the gen-inhibit reviewer's
  session.
- **The lock's hash is taken LF-normalised** (user, 2026-10-24, in the
  gen-inhibit reviewer's session, option A of three, per AGENTS.md "Line
  endings"). On NICKY-XPS two release builds of one commit to one image
  recorded two lock hashes (the gen-inhibit tester's C6f follow-ups, an
  observation): the Component Manager writes `dependencies.lock` as CRLF on
  Windows, and that CRLF lock was what git had last added, so `git status`
  showed it clean (the tester's "R9, R13 fixes" entry, 2026-10-24, which
  corrects the first account, that the reconfigure rewrites it unseen).
  Hashing the committed blob instead would tie
  the record to git, which R7 avoids; hashing the bytes on disk would let
  records differ by host.
- **Status:** validated.

### R14. Bench and dev builds exempt
- **Basis:** gen-inhibit spec 12.3 item 3 (user, 2026-10-07): a bench image
  is normally built on a dirty tree, so applying the release rules to it
  would fire on every bench run and mean nothing. gen-inhibit tracker A5
  (user, 2026-10-19) for carrying results by code hash.
- **Status:** validated.

### R15. Bench runs log the code hash
- **Basis:** gen-inhibit tracker A5 (user, 2026-10-19); port plan, shared
  bench toolkit item 8 (user, 2026-10-17).
- **Status:** validated.

### R16. Shared code only at a pinned tag
- **Basis:** port plan goal 12 (user, 2026-10-17): every shared component
  pinned at a tag, `override_path` only while working on a shared change.
  Goal 20 item 8 (user, 2026-10-23, confirmed in the gen-inhibit reviewer's
  session): a pin may name a topic commit only on a project's topic branch,
  never on its main branch. The refusal of a build tooling pin that names a
  commit: user, 2026-10-23, in the gen-inhibit reviewer's session.
- **Status:** validated.

### R24. A release build's environment
- **Basis:** user, 2026-10-24, in the gen-inhibit reviewer's session: "we
  should constrain how env vars can affect the builds", as a list of what
  passes rather than of what is refused, which would miss a route nobody
  listed (option b of two), for release builds only.
- **Exposed by:** the R20 readings, which asked how environment variables
  reach a build. Read by the gen-inhibit reviewer in ESP-IDF v5.4.1:
  `tools/cmake/project.cmake` adds `EXTRA_CFLAGS`, `EXTRA_CXXFLAGS` and
  `EXTRA_CPPFLAGS` to every compile, and its comment there says the
  environment's `CFLAGS`, `CXXFLAGS` and `CPPFLAGS` also reach builds (not
  tried). The release script passed its caller's environment through,
  refusing only R10's overwrite setting and a cache left on, so a `-D` for a
  test-only switch could reach a release build with no file changed.
- **Status:** validated. The list itself is the implementor's to find,
  for each host OS. **Amended 2026-11-03** (user, in the gen-inhibit
  reviewer's session): it sets no default for a variable it passes. See
  R32.

### R32. The IDF environment check
- **Basis:** user, 2026-11-03, in the gen-inhibit reviewer's session, on
  the draft for gen-inhibit's port step 1d: the environment check for
  release and dev builds, every gen-inhibit build passing it from 1d. The
  check's form is the charge interposer's launcher's (`check_idf_env` in
  `charge-interposer/vtrux_tools.py`, `charge-interposer/main` `3c03edf`).
  Also ruled 2026-11-03 (user, in the methodology session, confirmed in the
  gen-inhibit reviewer's session): the port unifies the launchers.
- **Exposed by:** the charge-interposer reviewer's reading, 2026-11-03:
  `buildenv.py` (R24's environment, `shared/main` `f4e7578`, lines 88-94)
  defaults an unset `IDF_TOOLS_PATH` to `~/.espressif`. With two ESP-IDF
  installs on one machine (v5.4.1 for gen-inhibit until its step 1d,
  v5.4.2 for the interposer, each with its own tools folder; user,
  2026-11-03), that default builds with the other install's Python
  environment and tools, and R9 may not catch it while the toolchains
  match.
- **`IDF_PATH` set and not empty** (gen-inhibit reviewer, 2026-11-03, on
  the gen-inhibit tester's question, a wording fix): the check refuses an
  empty `IDF_PATH` as it does an empty `IDF_TOOLS_PATH`; "set" alone read
  narrower in the text than the check.
- **`IDF_TOOLS_PATH` with no spaces around it** (user, 2026-11-04, in the
  gen-inhibit reviewer's session). Exposed by: the charge-interposer
  reviewer's reading of `idfenv.py`, 2026-11-04: the check stripped the
  value to test it for blank but compared the unstripped value, and ESP-IDF
  gets it unstripped. The implementor's `308d7f65` refused it ahead of the
  text; the gen-inhibit tester asked for the text. The ruling writes it in.
- **Status:** validated. Not covered here: an `IDF_PATH` of one version with
  the other's tools. R33 covers that, as far as it reaches (see R33).

## 4. Checks

### R17. Scope
- **Basis:** port plan goal 13 (user, 2026-10-17). The release-build clause
  (shared code only from `managed_components/`): user, 2026-10-23, in goal
  13, confirmed in the gen-inhibit reviewer's session.
- **Readings** (user, 2026-10-24, in the gen-inhibit reviewer's session),
  raised by the gen-inhibit tester before writing the check:
  - IDF includes the chosen toolchain's folder and `CMAKE_ROOT`, both from
    the build's own record (option a of three). Measured on a gen-inhibit
    release build on NICKY-XPS: of 5400 files read, 258 are under the
    toolchain's folder (newlib and gcc headers and libraries) and 42 under
    CMake's modules, both outside `IDF_PATH`; IDF_PATH alone would fail
    every build. All of the IDF tools folder would also accept another
    toolchain or ccache's folder.
  - "At the version" is the manifest `version` (option a of three). Content
    is R10's, for release builds; R14 frees bench and dev builds from R10.
  - Bench and dev `shared/` reads may come from any worktree of this repo or
    a `../shared-<tag>/` checkout (option a of two), so a bench build can test
    a shared change through `override_path` to the worktree it is made in.
    A board cannot be (`shared/boards/SPEC.md` B1, 2026-10-27).
- **Git-sourced components** (user, 2026-10-27, in the gen-inhibit
  reviewer's session, raised by the gen-inhibit implementor's first build
  of `wican_v3`): for a component taken from git, the Component Manager's
  lock records the commit it resolved, not a version, so the manifest
  clause would fail every shared component. Read as the lock's commit
  being the pinned tag's, with no `version` in the component's own
  manifest, so no second record can disagree with the tag.
  - Readings (gen-inhibit reviewer, 2026-10-27, raised by the gen-inhibit
    tester before writing the check, and shown to the user): the pinned
    tag is the dependency's `version` in the manifests of the project's own
    components that the build used (not those in `managed_components/`);
    none, or two that differ, fails. It must resolve under `refs/tags/` in
    the project's repository; a branch or a commit hash fails, even one
    naming the lock's commit. The dependency's `git` URL is not checked:
    the lock's commit must still be the tag's commit in this repository.
  - **Annotated tags** (user, 2026-10-28, in the gen-inhibit reviewer's
    session, raised by the gen-inhibit tester's real-build run
    `c1a_realbuild_475f4cc_20261028`): pinned at an annotated tag, IDF
    v5.4.1's Component Manager writes the tag object's hash in
    `dependencies.lock`, not the commit's, so the clause as worded failed a
    build that downloaded exactly the tag's commit. The lock's hash is
    followed to its commit (option a of two). Requiring shared/main's tags
    to be lightweight (R25) was turned down. Every tag cut so far is
    lightweight.
- **Git's record of the checkout** (user, 2026-10-28, in the gen-inhibit
  reviewer's session, raised by the gen-inhibit tester's real builds, F1 in
  shared/tools VERIFICATION.md "Real builds of gen-inhibit's step 1a C"):
  with no version set, IDF names the version with `git describe`. So that
  CMake runs again when the commit moves, its
  `tools/cmake/third_party/GetGitRevisionDescription.cmake` (IDF v5.4.1)
  copies `HEAD`, and the branch file `HEAD` names (that branch's log when
  the file is absent; `HEAD` alone when detached), into the build folder
  with `configure_file`, so ninja records both as read. `git describe`
  itself runs as a process, which ninja does not record. Since gen-inhibit's
  port step 0d its project root is `gen-inhibit/firmware/`, and git's
  folder is outside it; in a linked worktree it is in the anchor clone's
  `.git/`. The files hold a branch name and a commit hash, no code, and R8
  already holds a release build to its commit. Allowed as those files only
  (option a of three). A fixed version would reverse gen-inhibit's version
  ruling (its spec 12.3 item 3, port step 0c). Counting the whole
  repository as the root would let a release build read uncommitted files
  at the worktree's root, such as `scratch/`.
  - **Widened to the whole git folder** (user, 2026-10-28, later, in the
    gen-inhibit reviewer's session, raised by the gen-inhibit tester before
    the check's real-build run): in a detached linked worktree the `.in`
    file, having moved to the clone's folder through `commondir`, copies
    the clone's `HEAD`, not the worktree's, so the list above failed that
    build (a real configure of a fixture repository and a worktree added
    with `--detach`; the gen-inhibit tester's run
    `f1_gitrecord_23b57b1_20261028`). Rather than follow IDF's internals
    file by file, any file in the repository's git folder counts, the
    worktree's own and the clone's (option a of two; adding the clone's
    `HEAD` alone was turned down). The folder holds git's own records and
    no source a compiler includes (the clone's holds the other worktrees'
    records too, under `worktrees/`); another worktree's checked-out
    files, the worktree's uncommitted files and any other outside header
    still fail.
- **Status:** validated.

### R18. Options
- **Basis:** port plan goal 13 (user, 2026-10-17).
- **Readings** (user, 2026-10-24, in the gen-inhibit reviewer's session),
  raised by the gen-inhibit tester before writing the check:
  - The build's options are its `sdkconfig.json` in each CMake build folder
    (option a of three; compiler flags follow from it, and `-D` switches are
    R20's).
  - "Match" means the options the profile names (option a of two). A stored
    copy of the whole `sdkconfig` was turned down: git is the reference
    copy, and R8 already holds the build to the commit.
  - gen-inhibit's release profile is the first five settings of its spec
    12.3 item 3, the build-output checks (rollback on; secure boot and
    flash encryption unset; virtual eFuses off; `CONFIG_TWAI_ISR_IN_IRAM`
    unset; the watchdogs as its spec 9.1 records them), plus R12.
  - It is a check on the finished release build, run by any session, not a
    refusal in the release build (option a of three), and only for release
    builds. Port plan step 0b's "the options check refuses a release build"
    is read as this check failing it.
- **Folders** (user, 2026-10-27, in the gen-inhibit reviewer's session,
  raised by the gen-inhibit tester on a real build, gen-inhibit `6926fb0`):
  a build folder holds only the options of the components it builds. The
  bootloader's has 652 of the app's 1351, all with the app's values, and
  lacks for example `CONFIG_BT_ENABLED`, defined in `components/bt/Kconfig`.
  Read as absent, so as unset, a profile's `CONFIG_BT_ENABLED=y` would fail
  every release build. So an option set to a value must be in the app's
  folder with it, and elsewhere has it where the folder has the option;
  both folders read the same `sdkconfig`.
- **Status:** validated.

### R19. Reproducible
- **Basis:** port plan goal 13 (user, 2026-10-17).
- **Measurement:** the R2 entry. The madhouse-debian builds, run twice, gave
  the same sha256s both times, and the builds at two paths on each host are
  byte-identical.
  On NICKY-XPS the first pair was built with ccache on; rebuilt with it
  off (gen-inhibit test evidence, section 13, "x1 and x2 again with
  ccache off", 2026-10-23), both gave the same bytes.
- **Readings** (user, 2026-10-24, in the gen-inhibit reviewer's session),
  raised by the gen-inhibit tester before writing the test:
  - A test of the tooling, rerun when a change could reach the image, not a
    check run on each release build. The test makes its own two builds, so
    whether a check only compares or also builds is not a question for it.
  - "The same tree" is one clean commit in any two folders on one machine
    (option b of two; the other was the same folder rebuilt). With
    reproducible builds on, ESP-IDF maps the project, IDF, build and
    toolchain paths to placeholders (its guide, "Reproducible Builds"), and
    the R2 measurement's builds at two paths were byte-identical.
  - A project's reproducible-build setting is not this test's concern. For
    gen-inhibit it is in the release profile
    (`CONFIG_APP_REPRODUCIBLE_BUILD`), so R18 checks it on each release
    build. gen-inhibit fails R18 until port plan step 0b turns it on.
  - **The compile date: a fixed `SOURCE_DATE_EPOCH`** (R9), a stopgap until
    no project compiles the Arduino core (user, 2026-10-24). ESP-IDF's
    guide says source that uses `__DATE__` or `__TIME__` makes a build
    unreproducible whatever the setting. The user first accepted that as a
    known gap, since gen-inhibit's `main/` and `components/` use neither
    macro (option a of three; the others were a rerun before each truck
    flash and a text check beside R20). The interposer reviewer's read then
    showed it live: from port step 2a the interposer compiles the
    arduino-esp32 core, which uses both (`cores/esp32/chip-debug-report.cpp`
    and `cores/esp32/firmware_msc_fat.c`, read in 3.2.1), and its PlatformIO
    build already fixes `SOURCE_DATE_EPOCH` for this
    (`charge-interposer/firmware/reproducible.py`: "the same sources built
    a minute apart differed"). GCC takes both macros from
    `SOURCE_DATE_EPOCH` when it is set; ESP-IDF v5.4.1's `tools/cmake` never
    sets it. The other options were the commit's own time, which would give
    two commits with identical files two different dates and so break the
    code-hash carry-over (R3, R5), a value in each project's data, and
    keeping the gap. Because gcc applies it to every `__DATE__`, it also
    fixes the date and time in the app descriptor when
    `CONFIG_APP_COMPILE_TIME_DATE` is on.
  - **Rerun on the Python environment too** (user, 2026-10-24, raised by the
    interposer reviewer): esptool writes the `.bin`, and ESP-IDF pins it only
    to a range (`esptool~=4.8` in v5.4's `espidf.constraints.v5.4.txt`), so
    reinstalling the environment can move it within one ESP-IDF version.
  - **Once per project** (user, 2026-10-24, raised by the interposer
    reviewer): causes in a project's own source, like the date above, show
    only on that project.
  - **One clone at one time** (user, 2026-11-07, in the gen-inhibit
    reviewer's session, under R5's second narrowing): the test's two builds
    share the clone, so it cannot show a version-string change from the
    clone's growth or a new tag. R5 no longer promises the image hash
    across either; builds compared across them are compared by code hash.
  - **The code hash, not the image hash** (user, 2026-11-08, in the
    charge-interposer reviewer's session): the test compares the two
    builds' code hashes. Builds are compared by code hash everywhere (R5's
    closing line, R3, R6); the image hash only identifies one binary. What
    the change gives up is a check that the version and date fields, and
    the ELF's content outside the image, such as its debug information,
    reproduce; no identity rests on either (R6). Its `repro_off` case,
    whose two `.bin` files differed only in the descriptor's `elf_sha256`,
    then meets R19 and is no longer a can-fail; `build_path` still is
    (accepted by the user, 2026-11-08, in the gen-inhibit reviewer's
    session). A pair with equal image hashes also has equal code hashes,
    so earlier passing runs stand.
    Exposed by the interposer's shared/tools pin move (2026-11-08), whose
    acceptance had predicted two dev builds byte-identical; they differed
    by the Arduino core's compile time, which only release builds fix (R9,
    R14).
- **Status:** validated.

### R20. Build switches
- **Basis:** gen-inhibit spec 12.3 item 3, "Every build-time switch is
  classified" (user, 2026-10-13; the stock-off class 2026-10-16). Port plan
  Layer 0 (user, 2026-10-17) keeps the mechanism, with the tables as
  per-project data.
- **Exposed by:** the restart trial's linker wrap, a switch that lived in a
  CMake file with no `#if` (recorded in spec 12.3 item 3, 2026-10-13). It is
  why CMake files are in scope and are taken from the build's own record
  rather than a list kept by hand.
- **Readings** (user, 2026-10-24, in the gen-inhibit reviewer's session),
  raised by the gen-inhibit tester before writing the shared check:
  - The source scanned is what the release build compiled, from its own
    record (option a of three; the others were folders named in the
    project's data, and the project root minus `build/`,
    `managed_components/` and `test/`). A file the release build does not
    compile cannot reach its image, and what decides whether it is compiled
    is in the CMake files, which are scanned. On a gen-inhibit fixture
    release build the record names 44 of the 63 tracked files in `main/` and
    `components/` (the gen-inhibit tester, an observation); the others are
    stock-off sources and headers nothing includes, and their entries leave
    the table.
  - A shared firmware component's switches are its owner's to classify, in
    its own table, applied in each release build that uses it (option a of
    three; the others were listing them in each project's table, in full or
    only for components the project names as shared).
  - The scan rules carry over from gen-inhibit spec 12.3 item 3 and its
    check: the scan is textual and over-inclusive (every identifier in an
    `#if` counts, function-like macros included); a header guard is
    recognised only in its exact shape (first directive `#ifndef X`, then
    `#define X` with no value); "sets itself" is read narrowly (only a
    file-scope `set(VAR value)` before the test, with no `CACHE`), every
    `$ENV{}` is a build option, and CMake's built-ins are the recorded
    `cmake`'s `--help-variable-list`; and a listed symbol no longer tested
    fails, so a stale entry cannot pass as coverage.
  - Refusal rows are data where they can be, a named project test otherwise
    (option c of three). On gen-inhibit's rows only the RealDash one (no
    boot-time bus enable in `app_main`, an objdump call-site check) needs a
    project test.
  - The switch-on proof is test evidence, made once per row and made again
    on a change (option a of two; the other built every switch-on variant on
    every run).
  - Release builds only (option a of two): "release builds are the only ones
    that really need the check anyways" (user).
  - "Judges the image and the ELF" sets the build's outputs against the
    flag; it does not require a rule on each (gen-inhibit reviewer,
    2026-10-24). The image embeds the ELF's SHA-256 (R1), so an ELF rule
    judges the code in that image. gen-inhibit's RealDash row, ELF only,
    closed under its spec 12.3 item 3.
  - A compile definition a project's CMake sets (for example a `-D` on a
    target) is not listed for itself; it is listed only when the project's
    own compiled source tests it, which the C scan finds (user, 2026-10-24,
    option b of two, raised by the interposer reviewer; the other listed
    every definition the project's CMake sets on a target in its table).
- **Build switches are CMake build options:** user, 2026-10-25, in the
  interposer reviewer's session, for every project and every shared
  firmware component. Raised by the interposer's switch table for port step
  2a: its PlatformIO variants (bench, witness, flight and the separate
  test images) need a new way to be chosen under ESP-IDF. It replaces the
  open item that asked for R20 to be extended if the port turned switches
  into `CONFIG_*` options (gen-inhibit spec 12.3 item 3), since that case
  no longer arises.
  - **Context:** gen-inhibit already chooses its variants this way: its
    arm, fault-injection, restart-test and TX-abort builds and its four
    stock-off switches are CMake options its CMake files turn into compile
    definitions, and its `main/Kconfig.projbuild` holds only upstream
    WiCAN's example menu (gen-inhibit/main `0c707e9`, read 2026-10-25).
- **Entries in a shared component's table may name their chips:** user,
  2026-12-03, in the gen-inhibit reviewer's session (option b of two). The
  other option counted a listed symbol as still tested if any source file
  of the component tests it, whether or not the build compiled that file.
  - **Exposed by:** at `shared/main` tag `2026.12.02.2`, the check failed
    every gen-inhibit ESP32-C3 release build on two `vtrux/twai_port`
    entries, `RTC_NOINIT_ATTR` and `S3_PROBE_BUILD`, as no longer tested.
    Only `twai_port_ll_esp32s3.c` tests them, and a C3 build does not
    compile that file (gen-inhibit reviewer's reading, 2026-12-02).
- **Status:** validated.

### R21. Board data
- **Basis:** port plan Layer 0 (user, 2026-10-17): the partition row with
  its reference and the slot and flash-size rows become board data, and the
  tool prefix comes from `IDF_TARGET`. Goal 5 (user, 2026-10-16/17): the
  build checks take the toolchain from the board's chip, not from the C3's
  RISC-V tool names. gen-inhibit spec 12.3 item 3 for the WiCAN's values
  (partition table byte-identical to stock, 1,781,760-byte slot).
- **Flash size** (user, 2026-10-24, option B of three, in the gen-inhibit
  reviewer's session): checked against the board's. No check had it until
  then. A flash size smaller than the chip already fails the build, since
  the partition table no longer fits; a larger one builds and passes the
  partition check. The other options were leaving it out, and naming it in
  each project's release profile, which would put a board fact in project
  data (R22).
- **Readings** (gen-inhibit reviewer, 2026-10-24, raised by the gen-inhibit
  tester before writing the check, and shown to the user):
  - The table compared is the build's own `partition-table.bin`, byte for
    byte, as gen-inhibit's check does today.
  - The reference is a `.bin` named by path in the board data, with no
    stored hash beside it: git is the reference copy (user, 2026-10-24,
    R18).
  - The slot is the smallest app partition of the board's reference table,
    not a separate number, and the image fits when its `.bin` is no larger.
    For the WiCAN, `ota_0` and `ota_1` are both 1,781,760 bytes, today's
    number.
  - The tool prefix is a property of the checks (goal 5): no check
    hard-codes a tool name, and each tool a check runs is named from the
    board's `IDF_TARGET`, by ESP-IDF's own per-target files. A build whose
    target is not the board's fails.
  - The first reading put the data of a board used by one project in that
    project's `vtrux_checks.json`. R22 superseded it (user, 2026-10-25):
    every board's data is under `shared/boards/`. A board's data reaches a release
    build only inside the board component pinned in `dependencies.lock`,
    under `managed_components/` (R17, goal 20).
- **Which board** (user, 2026-10-26, in the gen-inhibit reviewer's session,
  proposed by the charge-interposer reviewer): the project's one
  `shared/boards/*` dependency, and nothing else, so the fact is recorded
  once (`shared/boards/VALIDATION.md` B2).
  - Release builds only, like R18 and R20. The bootloader's contents are
    not compared, only the partition table.
- **Status:** validated. The board values are in `shared/boards/VALIDATION.md`,
  section 2 for the WiCAN and section 3 for the X2 (2026-10-27).

### R29. Board settings
- **Folders and choices** (user, 2026-10-27, in the gen-inhibit reviewer's
  session, read by the gen-inhibit tester on a real build): judged folder
  by folder as R18 is, and a required choice is named by exactly one member
  on (`shared/boards/VALIDATION.md` B3).
- **Basis:** user, 2026-10-26, in the gen-inhibit reviewer's session: a
  board fixes some settings, and lists others that every project building
  for it must set itself, such as the console, the watchdogs and Bluetooth
  (`shared/boards/VALIDATION.md` B3). Checked in the options check, as R26
  to R28 are, so a committed `sdkconfig` cannot drift from its board, and a
  project cannot leave a required setting to a default.
- **The core options' values** (user, 2026-12-29, Q168, in the gen-inhibit
  reviewer's session, on the gen-inhibit tester's question): elsewhere the
  project's spec sets a required setting's value. B12 sets these itself, so
  without this a profile could name a wrong value and pass.
- **Status:** validated.

### R30. Pins stay in the board
- **Basis:** user, 2026-10-26, in the gen-inhibit reviewer's session: pins
  in a separate header, with a listed exception for stock files that still
  use them (`shared/boards/VALIDATION.md` B6). The dependency records are
  the ones R17 reads, so the check sees every header an object read.
- **A shared component's own list** (user, 2026-10-29, in the gen-inhibit
  reviewer's session): listed and checked, for the stock code in
  `shared/wican/` (`shared/wican/VALIDATION.md` W10). Listed only, with no
  check, was the other option.
- **Status:** validated.

### R26. No eFuse-burning features in a release build
- **Basis:** user, 2026-10-25, in the interposer reviewer's session: the
  rule is common to every project, so it is written once here rather than
  in each project's release profile. Secure boot and flash encryption burn
  eFuses on the first boot of an image that enables them, which cannot be
  undone on a vehicle's board. Virtual eFuses are a test feature, which
  keeps eFuse state in memory or flash instead of burning the eFuses.
- **Context:** gen-inhibit's spec names three of the four, in section 2
  ("Never burn eFuses") and 12.3 item 3, settings 2 and 3, and its release
  profile holds all four (R18 readings above). The interposer's
  Arduino build has all four off: the prebuilt arduino-esp32 libraries'
  `esp32s3/sdkconfig`, as installed for its pinned PlatformIO platform
  on NICKY-XPS (read 2026-10-25). It had no release profile before port
  step 2a.
- **Status:** validated.

### R27. Each project sets its own FreeRTOS tick rate
- **Basis:** user, 2026-10-25, in the interposer reviewer's session: no
  shared tick rate, but every project must define one. A project's
  timings are written against its tick, so the value is a project
  requirement, and a profile that leaves it out would let the committed
  `sdkconfig` change it unchecked.
- **Context:** both projects run at 1000 Hz today: gen-inhibit's committed
  `sdkconfig`, and the prebuilt arduino-esp32 libraries' `esp32s3/sdkconfig`
  for the interposer (read 2026-10-25). The interposer's spec section 9
  sets 1000 Hz (port plan goal 3, user, 2026-10-22). gen-inhibit's spec
  names it in 12.3 item 3, setting 6 (1000 Hz, user, 2026-10-25), and its
  release profile does too (`vtrux_checks.json`, from gen-inhibit
  `064d73b`).
- **Status:** validated.

### R28. One set of log levels for every release build
- **Basis:** user, 2026-10-25, in the interposer reviewer's session:
  log levels made common between the projects "in a sensible way for
  each", as the same mechanism with each project's own values. Raised by
  the interposer's review of its PlatformIO `-D` lines for port step 2a,
  where `CORE_DEBUG_LEVEL` set the Arduino core's level per variant. A
  level set in the `sdkconfig` is seen by the options check (R18); a `-D`
  is not, since R20 does not list compile definitions for themselves
  (ruling b, 2026-10-24).
- **Context** (read 2026-10-25): both projects compile framework logs in
  and silence them at run time today. gen-inhibit's committed `sdkconfig`
  has ESP-IDF's default and maximum levels at info, and `app_main` calls
  `esp_log_level_set("*", ESP_LOG_NONE)` (upstream WiCAN code); its spec
  sets no level. The interposer's flight build compiles the Arduino
  core's logs out with `CORE_DEBUG_LEVEL=0` and silences ESP-IDF's prebuilt
  logs (error level) in `setup()`. A run-time silence misses what prints
  before the call, and arduino-esp32 3.2.1's `isr_log_*` macros print with
  `ets_printf`, ignoring the run-time level. The interposer's spec 8.3 sets
  none for ESP-IDF and the Arduino core and error for the bootloader, from
  its step 2a (user, 2026-10-25).
- **Made common 2026-10-25** (user, in the gen-inhibit reviewer's session):
  one value set for every project's release builds, the interposer's,
  where the first wording left each project to its own. Test-only and
  development builds may raise theirs, so gen-inhibit's OTA rollback
  rehearsal, which reads bootloader and app log lines, keeps them on its
  fault-injection build. Its other console tools match the ROM's reset
  banner and panic output, which ESP-IDF's log levels do not silence.
  gen-inhibit adopts the values at its own port step after 1a (which brings
  the `sdkconfig` layering its test builds need), accepted by a full suite
  run; until then its release builds do not meet R28, a known anomaly of
  the port. The value names are ESP-IDF v5.4.1's (`components/log/Kconfig.level`,
  `components/bootloader/Kconfig.log`).
- **Status:** validated.

## 5. Data, not code

### R22
- **Basis:** port plan goal 13 (user, 2026-10-17): the shared tooling knows
  nothing about Arduino, so removing Arduino in the interposer's stage (b)
  changes data, not tooling. Layer 0 for the per-project and per-board
  split. Goal 3 (user, 2026-10-22): the interposer has its own project
  root. Where board data lives: user, 2026-10-23, in the gen-inhibit
  reviewer's session; **changed 2026-10-25** (user, same session): every
  board under `shared/boards/`, as the port plan's Layer 1 has it, the
  WiCAN's included. The 2026-10-23 rule kept a board's data in a project's
  root when only that project builds for it, which put the WiCAN's apart
  from the plan's `shared/boards/wican_v3/`; the interposer reviewer found
  the conflict. The WiCAN's board config sits beside the stock WiCAN code
  that moves to `shared/` at step 1a and is written for that hardware.
  gen-inhibit's board data stays in its `vtrux_checks.json` until step 1a
  moves it. The X2 jammer is shared test tooling, alongside the
  bench toolkit, not part of the shared firmware code, and it builds for the
  X2 as the interposer does.
- **Status:** validated.

### R33. Each project names its IDF version
- **Basis:** user, 2026-11-03, in the gen-inhibit reviewer's session, on
  the draft for gen-inhibit's port step 1d. While two ESP-IDF installs are
  in use, a build in a shell exported for the other one must fail, and the
  Component Manager resolves the manifest's `idf` dependency against the
  IDF that runs the configure. The charge interposer's manifest already
  pins `idf: "5.4.2"`; gen-inhibit's names `>=4.1.0` (`gen-inhibit/main`
  `f2f64b2`), which any IDF meets.
- **Exposed by:** the gen-inhibit tester's run at port step 1d part A
  (shared/tools `VERIFICATION.md`, "R31, R32, R33 and R24's 'no default':
  port step 1d part A", run `step1d_partA_06b471c`, v5.4.2 with v5.4.1 as
  the other install): copies naming `5.4.2` or `==5.4.2` with no
  `dependencies.lock` were refused under v5.4.1, exit 2; the same copies
  with the lock v5.4.2 wrote for them configured under v5.4.1, which
  rewrote the lock's `idf` to 5.4.1, exit 0. So the exact version alone
  stops a configure under another IDF only where there is no current lock.
- **What guards it, ruled** (user, 2026-11-04, in the gen-inhibit
  reviewer's session): only release builds need it. A release build's R8
  clean-worktree check after the reconfigure sees the rewritten lock, a
  tracked file, and refuses (`release.py`, R8 again). A bench or dev build
  is left unguarded (R14): its image records the ESP-IDF it was built on,
  and its evidence is of that image's code hash (R3), which a release
  build on the other IDF does not share.
- **The R8 refusal, shown** by the gen-inhibit tester's run
  `step1d_r33r8_4794368` (shared/tools `VERIFICATION.md`, "R33 with R8, and
  the minimal project's board", `shared/tools/env-cases-1d` `325b450`, on
  `308d7f65`): a release build under v5.4.1 of a project committed with
  v5.4.2's lock was refused after the reconfigure, naming
  `dependencies.lock`, with no record.
- **Exposed by:** the same run's can-fail, `r33_release_other_own`: with
  every tracked file as v5.4.1 writes it, the lock's `idf` 5.4.1 included,
  nothing is rewritten and the release build under v5.4.1 is recorded with
  IDF v5.4.1 while the manifest names `==5.4.2`.
- **The IDF version check, ruled** (user, 2026-11-04, in the gen-inhibit
  reviewer's session): a release build is also refused unless the IDF it
  runs under is the manifest's version. Release builds only, as the ruling
  above; bench and dev builds stay unguarded. The match is exact (user,
  2026-11-04, on the charge-interposer reviewer's note): `v` and the
  manifest's version, with no suffix, so a modified IDF tree (`-dirty`) or
  one past its tag is refused, as R8 wants a clean project worktree; both
  installs on NICKY-XPS describe as `v5.4.1` and `v5.4.2`. Where it is read
  (gen-inhibit reviewer, a wording fix on the same note): after the
  reconfigure, from `project_description.json`'s `git_revision`, the value
  the record names, so the check and the record cannot disagree and no
  reading of IDF's version rule is copied into the tooling.
- **Status:** validated.

## 6. Running the tooling

### R31. Dev builds by the tooling
- **Basis:** user, 2026-11-03, in the methodology session, confirmed in the
  gen-inhibit reviewer's session the same day: the port unifies the
  launchers, and the interposer's dev build moves into `shared/tools`. Its
  form is that build's (`charge-interposer/vtrux_tools.py build`,
  `charge-interposer/main` `3c03edf`): one folder per variant, a reconfigure
  with the variant's options, then ninja, `--jobs` for AGENTS.md "Builds
  during wall-clock tests" point 3's throttled form. The variant list
  becomes project data (R22) rather than a line read out of the project's
  `CMakeLists.txt`. gen-inhibit's bench builds move onto it in its stage
  (b), with a variant table; until then they pass R32 only (user,
  2026-11-03).
- **Status:** validated.

### R23. From a clean checkout at the pin
- **The check through git, not read-only** (user, 2026-11-17, in the
  charge-interposer reviewer's session: "should we swap from read only to
  code integrity checked via git? I don't think we should be scared of
  python cache files and such which tripped us up before"). Exposed by the
  charge-interposer's acceptance run a91a (2026-11-16): another session's
  tests wrote `__pycache__` into `../shared-2026.11.16.5/`, the on-disk R7
  digest then differed, and the pin check refused. The interim answer, a
  read-only `shared/` with `-B` (methodology 99fc947c, 2026-11-17), then
  stopped six of shared/bench's own mutant runs, whose copies of a
  read-only tree are read-only too (the charge-interposer tester,
  2026-11-17). Checked through git, a changed, missing or added file still
  refuses, and a file git is told to ignore does not. Only the checkout's
  committed `.gitignore` counts, so a machine's own excludes cannot hide a
  file. The bytes are compared without line-ending filters, so a file
  rewritten with CRLF still refuses, as it did under the on-disk digest.
  The mode is compared as git records it, not as full permission bits, so
  the checkouts already made read-only under 99fc947c pass unchanged (the
  gen-inhibit reviewer's read, 2026-11-17).
- **What the pin does not cover:** a file the committed `.gitignore` files
  list is not checked, wherever it sits. That includes Python's bytecode,
  and also `shared/x2_test_images`' `/build/`, `/managed_components/` and
  `sdkconfig.old`. Nothing trusts those as pinned content: the X2 images are
  pinned by their own hashes (the gen-inhibit reviewer's read, 2026-11-17).
- **Basis:** port plan goal 20 item 8 (user, 2026-10-23): shared Python
  tooling is used from a separate checkout at the pinned tag, with the
  harness checking the checkout's digest against the pin. Applied to the
  build tooling: user, 2026-10-23, in the gen-inhibit reviewer's session.
- **A release build only** (user, 2026-11-04, in the gen-inhibit reviewer's
  session, on the gen-inhibit implementor's question at port step 1d part
  A): what a bench or dev build made is identified by its image's code
  hash (R3), whichever copy of the tooling made it, so the pin check guards
  release builds only. `build`, `check-env`, `image` and `digest` do not
  run it.
- **Status:** validated.

### R25. Tags on `shared/main`
- **Basis:** port plan goal 12 (user, 2026-10-17) pins shared code at tags,
  and goal 20 item 7 left the naming scheme open. Ruled by the user,
  2026-10-24, in the gen-inhibit reviewer's session, on four questions:
  - One sequence for all of `shared/main` (option A of two; the other was a
    sequence per component). Each project still chooses a tag per
    component, and the one checkout per tag (R23) needs no change.
  - The date as the name (option A of two; the other was a counter, `v1`,
    `v2`, which reads like upstream WiCAN's version numbers).
  - Cut only when a project is about to pin it (option A of two; the other
    was a tag after every merge), so every tag is one a project uses. By
    the reviewer of the project about to pin it, since a commit may hold
    merges by both reviewers (the interposer reviewer's reading of the
    first wording, "the reviewer who merged the change").
  - Never moved or deleted: pins and run records name tags, and a pin's
    digest (R7) would refuse a moved tag anyway.
- **Status:** validated.

### R35. Pins on outside packages
- **Basis:** user, 2026-11-26, in the gen-inhibit reviewer's session, on
  the draft put to the user on 2026-11-25 (port plan step 4 item 6). The
  rules are the ones both projects' copies already share: gen-inhibit's
  `tools/can_tools_pin.py` and `tools/bench/canre_pin.py`, and the
  interposer's `can_tools_pin.py` and `canre_pin.py`. The gen-inhibit
  implementor compared the copies on 2026-11-25. The charge-interposer
  reviewer's keep-list, relayed on 2026-11-25, asks for the same rules.
- **Other keys in the pins file** (user, 2026-11-26): gen-inhibit keeps its
  package pins beside its input-file pins in `tools/bench/pins.json`.
- **Only `CANRE_DIR` outside a git worktree** (user, 2026-11-26): the
  interposer used `CANRE_DIR`. gen-inhibit's host-suite copy, which has no
  git, found canre from the location of its own files. One rule for both
  projects means that a copy never finds its canre folder by its own
  location. gen-inhibit's host-suite runner sets `CANRE_DIR` when it moves
  to the shared tool.
- **Install only into the worktree** (user, 2026-11-27, in the gen-inhibit
  reviewer's session): the sentence "If `CANRE_DIR` is set, it names
  canre's folder instead" could be read to mean that install also writes
  into `CANRE_DIR`. It does not. `vtrux_pins` (shared/main `4eed8ee4`)
  installs only into the worktree and reads `CANRE_DIR` only to find the
  folder that it checks and loads, as the interposer's `canre_pin.py` did.
  So a copy with no git does not install canre. Its harness copies in the
  folder installed in the worktree, as gen-inhibit's `gi_host_run.sh`
  copies `scratch/`.
- **Status:** validated.

### R36. Pins on outside images
- **Basis:** user, 2026-11-26, in the gen-inhibit reviewer's session, on
  the draft put to the user on 2026-11-25 (port plan step 4 item 7). The
  rules are the ones both projects' copies already share: gen-inhibit's
  `tools/x2_pin.py` and `tools/x2_pin.json`, and the interposer's
  `wican_pin.py` and `wican_pin.json`. The charge-interposer reviewer's
  keep-list, relayed on 2026-11-25, asks for the same rules.
- **The file layout** (user, 2026-11-26): gen-inhibit's layout, with plain
  file names. The interposer's WiCAN files, which had names with
  sub-folders, move into it.
- **Both hashes required and compared** (user, 2026-11-26): the interposer
  recorded its WiCAN image's code hash but did not compare it with the
  file. gen-inhibit's X2 pin has no code hash. Bench results carry by the
  code hash (R3), so the pin compares it with the file. gen-inhibit's X2
  pin moves to this check only after it is re-pinned to ESP-IDF builds.
  Until then the X2 pin stays on gen-inhibit's own check: the user ruled on
  2026-11-26 to keep the current X2 images until one of them needs a
  change.
- **Status:** validated.
