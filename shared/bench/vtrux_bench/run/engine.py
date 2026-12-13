"""The chain runner: executes a Suite.

Lanes run in parallel threads: "bench" (every group that needs the bench,
one after another, then the end pass) and one "logic:<host>" lane per host
for the rest. Within a lane, groups and their checks run in order.

Images are loaded at the start of a run and never restored at its end
(user, 2026-11-11; SPEC.md section 6 and its Ruled entries): each board is
put on the image a case needs before that case, and left on whatever its
last case used. The end pass identifies every board the run has an image
for, and loads a board left on an image its suite marks not safe to leave
idle (Image.idle_safe=False) with that board's idle-safe image
(Suite.idle_safe_images), identified before and after.

The bench lock has two sources, chosen by the settings (reverse-it
firmware/bench-lock-spec.md, sections 6 and 7):
  - bench_lock_log unset (before the cutover): the Holder line of
    bench-holder.md (settings bench_holder) is the lock (bench-holder rule
    2, user 2026-10-17). The tester takes it and messages the other tester
    before starting, and releases it after; the runner never edits the
    file. A pause is manual (user 2026-10-22): the PAUSE file stops the run
    at a case boundary and the role edits the Holder line by hand; the
    paused run waits until the PAUSE file is gone and the Holder is its
    role's again. Between cases with no pause under way, a Holder that is
    not its role's is a lost lock.
  - bench_lock_log set: the event log of vtrux_bench.bench_lock is the
    lock. The runner forms its run id, takes the lock under its own PID and
    that id, and only then makes the run folder (section 8). It goes on
    only while the lock is held by its role, its run id and its PID. At a
    case boundary with a PAUSE file it identifies its boards, runs the end
    hooks, writes free_paused with those reads and waits, opening nothing;
    once the file is gone it takes the lock back under its PID and run id,
    waiting while another role holds it, then runs the start hooks again
    and re-identifies (flashing back) every board its remaining cases use
    before the next case (section 6). At its run's end it releases with
    its board reads, or with
    --keep-lock PID releases and takes again for its role, with no run,
    under PID, in one locked step. With --from-hold PID it starts from a
    hand take instead: the lock held by its role, with no run, under PID
    is released ("not read: handed to run <id>") and taken for its run
    under its own PID in one locked step; held in any other way, or free,
    it refuses as at any start (user, 2026-11-16).
In both, the lock is checked before every bench case, a case in progress
always runs to its end, and any state but the run's own lock is lost: the
record and index.txt open with "LOCK LOST: <state>", every remaining case is
NOT-RUN, the end pass and the end hooks' board actions are skipped, and
nothing is released (the log gets `lost`, unless it does not replay). Board
changes during the run are in the run's own log (progress.jsonl,
record.json, board_state.txt).

The bench supply (DEVICES-SPEC K8, K8a, K9) is supply_run.py's: a run that
needs the bench resolves Suite.supply against the settings' supply key
before its take, and the bench lane calls it at its start (before the start
hooks), before each bench check (for a group's first check, before the
group's image identify), after each bench check that ran (a "cycles"
check marks the run dirty), before a group's identify after its checks
(while dirty, the boards need power; the end pass follows the last
group, so it finds them powered), at each
resume (before its start hooks) and at its end (after the end hooks,
before the release). Its rules and
their tests are in supply_run.py and tests/test_run_supply.py.

Rules the engine enforces (each has a test in tests/test_run_core.py that
fails when the rule is switched off through RULES):
  canmain_check   a run that needs the bench refuses to start, before it
                  takes the lock or makes a folder, unless the settings
                  have a well-formed canmain_check (SPEC.md section 8;
                  canmain.py); no setting refuses too. After the take it
                  makes canmain.bring_down; its line is printed at the
                  start, and is in record.json (canmain_check)
  canmain_down    canmain shown up by probe link after the take is brought
                  down (canctl down) and probed again, not left for the
                  run to stop on (user, 2026-11-13: it refused before)
  canmain_after_take  nothing is probed for action or brought down before
                  the run's own take is in the log, so a run refused the
                  take (another role holds the lock) runs no canctl
  canmain_stops   canmain not shown down after the take (canctl failing,
                  or the probe after it) stops the bench: every group that
                  needs the lock is NOT-RUN, with the reason
  canmain_resume  the same at every resume, before the start hooks: a
                  failure there stops the bench before any hook, identify
                  or flash
  canmain_holder  the line and the run's canmain event name whose run it
                  is ("<role>'s run <id>"), so the next holder sees why
                  canmain is down
  lock_guard      no bench group runs unless the suite's role holds the
                  lock: refused at the start, checked at each group's start
  lock_each_case  the lock is checked again before every bench case, not
                  only at its group's start, in both sources (section 6)
  pause_own_lock  a pause ends only on the run's own lock: the Holder line
                  its role's again, or the runner's own take of its paused
                  run; never on the PAUSE file alone (sections 6, 7)
  lost_record     a lost lock appends `lost` to the log (unless the log does
                  not replay) and opens the record and index.txt with
                  "LOCK LOST: <state>"
  take_first      (log) the lock is taken under the runner's PID and run id
                  before the run folder exists: a refused take leaves none
  folder_release  (log) a take whose run folder then cannot be made is
                  released ("not read: run folder not created") before the
                  runner raises: no lock is left under an exited runner
  self_pause      (log) a PAUSE file makes the runner write free_paused with
                  its board reads at the next case boundary, then wait
  release_end     (log) at the run's end the runner releases with its board
                  reads, or "not read: <why>"; never after a LOCK LOST
  keep_lock_one_step  (log) --keep-lock PID appends the release and the hand
                  take under PID in one locked step, nothing in between
  keep_lock_if    (log) an Engine whose keep_lock_if is set (a callable
                  given the run's results so far, used by the acceptance
                  runner's nested run) hands the lock to the --keep-lock PID
                  at the end only when it returns true, and otherwise
                  releases it as a run without --keep-lock does
  from_hold_one_step  (log) --from-hold PID appends the hand take's release
                  ("not read: handed to run <id>") and the run's take in one
                  locked step, checked there: held by the role, no run,
                  under PID (bench_lock.hand_to_run)
  own_pid         (log) the run goes on only while the lock is held under
                  its runner's own PID: a hand take --run <id> under a
                  session's PID is a lost lock (section 6)
  pause_hooks     (log) at a free_paused the end hooks run as at the end
                  release, and their reads go in it; a paused run leaves
                  its boards as they are (no idle-safe load at a pause)
  resume_identify (log) after the resume take, before the next case, the
                  start hooks run again and every board the remaining cases
                  use is identified against its expected image and flashed
                  back if it differs
  resume_stop     (log) a board the resume cannot put back is a stop, not a
                  lost lock (user, Q6 (i)): the lock stays the run's, the
                  rest is NOT-RUN, the record and index.txt open with
                  "STOPPED: <board> is <read>, expected <image> (<its
                  expect value>), cannot flash", and the end release
                  carries the identities read
  resume_stop_kept  (log) the end pass leaves the board the resume could
                  not put back untouched, as found for the investigation:
                  no identify, no idle-safe load, so the release carries the
                  identity read at the resume (section 6's stop bullet). If
                  it is on a marked image, or cannot be shown off the
                  marked image it was expected on, it gets a LEFT ON
                  IDLE-UNSAFE IMAGE line naming the stop. The other boards
                  go through the end pass as normal
  stop_no_resume  (log) STOP during a pause: the runner takes the lock back
                  for the end pass and the release, but runs no start hooks
                  and re-identifies or flashes nothing for cases that will
                  not run
  flash_gate      a failed flash (or failed auto-reset check) stops what
                  needs that image; no retry; after a failed auto-reset
                  check no further flash at all
  image_schedule  flash only when the board is not already on the image
                  (also in the start pass below)
  start_identify  at the start of the bench lane, before the first group,
                  every board the run uses (test gear included) is
                  identified against the first image the run needs on it,
                  flashed if it reads anything else, and identified again
                  (user 2026-10-20: correctness rests on this, not on what
                  the last run left)
  end_identify    after the last case (however the run ended, unless the
                  lock is lost) every board the run has an image for is
                  identified, and the end release carries those reads
                  (SPEC section 6: every board identified after its last
                  case, and the WiCAN if an end hook read it)
  idle_safe_end   at the end release only, a board left on an image marked
                  idle_safe=False (or, after an identify that recognised
                  nothing, last loaded with one) is loaded with its board's
                  idle-safe image through ensure_image, so identified
                  before and after; one best-effort attempt, also after the
                  bench stopped; the flash gate and a lost lock prevent it
  idle_unsafe_line  a board the end pass leaves on (or cannot show is off)
                  an image marked not safe to leave idle opens the release
                  note, board_state.txt, index.txt and record.json
                  (idle_unsafe_left) with "LEFT ON IDLE-UNSAFE IMAGE:
                  <board> on <image>, <why>"
  identify_after  a group whose board image changed under it is VOID
  no_verdict      a check that returns no verdict is an ERROR
  known_fail      registry FAILs become KNOWN-FAIL; a registry PASS is
                  flagged; registry entries never produced are listed
  stop_pause      STOP ends the lane (the rest NOT-RUN), PAUSE waits; a
                  pause under way ends on the run's own lock even with STOP
  redact_scope    the redaction hook sees only declared outputs
  gate            a gate check that does not PASS makes the rest of its
                  group NOT-RUN
  timeout         a check past its timeout is killed (whole tree), ERROR
  skip            a check with a skip reason is recorded NOT-RUN with it,
                  and never executed
  base_env        a local check with Check.base_env starts from that
                  environment, not the runner's own (ACCEPT-SPEC A7)
  record_settings with Engine(record_settings=...) (run --record-settings
                  FILE) the record holds that masked copy in place of the
                  settings the run used (ACCEPT-SPEC A6); off by default
  after           a group with `after` waits for those groups, and with
                  after_must_pass runs only if they all passed
  own_wallclock_wait
                  a wall-clock check waits while another of this run's
                  wall-clock checks is active on its host (one simulator
                  bench per set of ports); what else may be timing-sensitive
                  there (another role's lock, a wallclock_patterns process)
                  is recorded ("wallclock-others") and never refuses it
                  (AGENTS.md "Parallel work on the shared machine", point 3,
                  user 2026-11-12). Builds keep every core ({jobs}); a
                  build that ran alongside a wall-clock test says so in its
                  result (alongside_wallclock, alongside_reason)
  wallclock_default
                  settings with no wallclock_patterns (or null) scan for
                  procs.DEFAULT_WALLCLOCK_PATTERNS; a list in the settings,
                  an empty one included, replaces it (2026-11-23)
  wallclock_slots
                  up to hosts.<h>.wallclock_slots (default 1) of this run's
                  own wall-clock checks that name their virtual-bus
                  segments (Check.bus) run at once on a host, each in its
                  own slot; one that names none takes every slot (it may
                  use a bench on fixed ports). More than one slot needs
                  settings.bus_alloc. Within a group, consecutive such
                  checks (not a gate, not in a group that needs the lock)
                  run side by side (slot_concurrency) (the charge-interposer
                  reviewer's job B, 2026-11-16; vbus.py)
  bus_alloc     with settings.bus_alloc, a check with Check.bus gets its
                  slot's own groups and ports (vbus.allocation) as {bus_alloc}
                  and VTRUX_BUS_ALLOC, and a token as VTRUX_CHECK_TOKEN;
                  before it starts, a socket already bound to one of its
                  ports (bus_precheck), or a datagram heard on its segments
                  over bus_alloc.listen_s (default 1 s), makes it NOT-RUN
                  "refused" (AGENTS.md "One simulator bench per set of
                  ports"); while it runs its isolation monitor records each
                  datagram's sender ("isolation" event, with each segment's
                  rate), and a datagram from a sender not the check's, or a
                  socket on its ports held by a process not the check's
                  (but one vbus's re-check finds has let go, with the runner
                  or the check as its parent), makes its results VOID with
                  the count (isolation_void)
  hand_roles_wallclock
                  under bench_lock_log, a hand take (android, can-tools)
                  is recorded as not a wall-clock test
  placement_readback
                  with settings.placement on Linux, each check starts as a
                  scope in its slice (placement_for); before a group's
                  checks a probe in each slice reads back from
                  /proc/self/cgroup where it landed, with the slice's
                  CPUWeight and MemoryHigh ("placement" event), and a
                  placement that did not take FAILs the group's setup
                  (<group>/placement), its checks NOT-RUN
  runner_slice  the runner's own work (flash, OTA load, board hooks) runs
                  in its own cgroup, with no placement code of its own (the
                  charge-interposer reviewer, 2026-11-12). At start it reads
                  its slice from /proc/self/cgroup and records it (a
                  "placement" event with runner=true). With
                  settings.placement on Linux, a run with board work (a
                  selected group with images, or board hooks on a bench
                  run) refuses to start unless the runner is in the
                  wall-clock slice (placement.slices["wallclock"], else
                  ["lock"]), printing the systemd-run command that starts
                  it there
  requires     a suite with `requires` starts only when a run of that
                  suite on the same code matched its reference
  requires_run  settings.requires_run {<suite>: <run folder>} names the one
                  run Suite.requires reads for that suite, wherever it is,
                  in place of the newest under runs_root (ACCEPT-SPEC A17:
                  an earlier acceptance record's run); every other rule of
                  the requirement applies to it unchanged
  product_digest  "the same code" (Suite.requires, --resume) is the product
                  digest over Suite.product_files when the suite gives them,
                  not the commit: a harness-only commit keeps it (user
                  2026-10-20). The harness identity is recorded, not gated
  digest_bridge   a record with no product digest (older runs) is given
                  the digest of its commit's tree, from git, if that tree
                  was clean
  requires_whole  the run Suite.requires accepts must have selected the
                  whole suite, with no NOT-RUN but declared skips
  subset_mark     a run with a --group or --check selection is marked a
                  subset run in its record (subset: true, and subset_cases:
                  the ids of the cases selected); a whole run, subset: false
  subset_not_whole  requires_whole refuses a run marked subset, or one
                  whose selection is not empty, whatever the other says
                  (user 2026-10-20: a subset run never satisfies a
                  whole-run requirement)
  resume_code     --resume refuses a run of another suite or other code
  resume_selection  --resume of a subset run selects only the checks that
                  run selected (its start event's subset_cases); a --group
                  or --check given with it narrows that selection further.
                  The resume is itself a subset run, with those ids. Before
                  2026-12-10 a resume selected the whole suite, so the
                  charge-interposer's bench_q1_ab733c20_r1, a resume of a
                  run of one check, ran 4 checks the first run had not
                  selected and listed 102 more NOT-RUN (the charge-interposer
                  reviewer's batch of 2026-12-10, user approved). A subset
                  run whose start event names no subset_cases is refused
  identify_error  an identify hook that fails (raises) stops the bench; it
                  never leads to a flash
  board_hooks     Suite.on_start runs for every board the bench lane uses
                  before the start pass touches it, and Suite.on_end for
                  every one after the end pass, on every run however it
                  ended (not after the lock is lost); both are recorded
                  (user 2026-10-20: the WiCAN is rebooted at the start and
                  at each release, so a killed run cannot leave it armed)
  start_hook_stops  an on_start that fails (or raises) stops the bench
                  before anything is identified or flashed: every group
                  that needs the lock is NOT-RUN
  release_line    an on_end that fails (or raises) opens board_state.txt,
                  index.txt and the record with "RELEASE NOT CONFIRMED: ..."
  end_crash_boards  if the end hooks themselves crash, every board on_end
                  was owed to (the lane's, and every board the run touched)
                  is recorded as a failed on_end
  carry_check_end --resume carries a check only if its check-end event
                  (written after all its results) is in progress.jsonl: a
                  check killed between two results runs again
  carry_finished  --resume carries a check of a group that uses a board only
                  if the group's group-end event (written after
                  identify-after and its amends) is there too: a board group
                  killed mid-way carries nothing; a board-less one keeps its
                  finished checks (user 2026-10-20, option A refined)
  record_device   a flash's serial port and the USB IDs it was found by
                  (the flasher's result: port, device) go into record.json's
                  images_used, as `ports` (DEVICES-SPEC S3)
  boot_check      (shared/boards SPEC B11, user 2026-12-12) after the start
                  hooks and before the start pass, every board the bench
                  lane uses has its bootloader checked through the first
                  esptool image the lane needs on it (flash.boot_check:
                  0x0 read over the board's bootloader.bin and compared,
                  even when the app matches; on a mismatch written and
                  read back); a board with no esptool image in the run is
                  "BOOTLOADER NOT CHECKED"
  boot_every_board  every such board is checked, not only the first
  boot_stops      a check that fails (still differs, not read or written,
                  refused) stops the bench: nothing is identified or
                  flashed after it, every bench group NOT-RUN
  boot_record     record.json's bootloader_checks (each board's result,
                  the SHA-256 found among it) and bootloader_lines (one
                  per board, "BOOTLOADER MISMATCH" on a mismatch), in
                  index.txt and board_state.txt too
  boot_resume     (shared/boards SPEC B11, user 2026-12-13, Q86) at each
                  resume, after the resume's start hooks and before its
                  identify, every board the remaining cases use is checked
                  again in the same way, with the same stop rule; the
                  results are in record.json's bootloader_resume_checks,
                  and their lines, each ending "(at resume <n>)", in
                  bootloader_lines with the start's
"""

import fnmatch
import glob
import hashlib
import io
import json
import os
import shlex
import socket
import subprocess
import sys
import tarfile
import threading
import time
import traceback

from .. import bench_lock as BL
from . import canmain
from . import lock as lockmod
from . import procs
from . import supply_run as SR
from . import vbus as VB
from . import flash as flashmod
from .flash import BUILTIN as BUILTIN_FLASHERS
from .model import Check, CheckRun, Result, SuiteError, Verdict, validate
from .record import (Recorder, compare, load_progress, make_run_id,
                     new_run_dir, stamp, write_record, write_new)

RULES = {k: True for k in (
    "canmain_check", "canmain_down", "canmain_after_take", "canmain_stops",
    "canmain_resume", "canmain_holder", "lock_guard", "lock_each_case", "pause_own_lock", "lost_record",
    "take_first", "folder_release", "self_pause", "release_end",
    "keep_lock_one_step", "keep_lock_if", "from_hold_one_step",
    "own_pid", "pause_hooks", "resume_identify", "resume_stop",
    "resume_stop_kept", "stop_no_resume",
    "flash_gate", "image_schedule", "identify_after",
    "no_verdict", "known_fail", "stop_pause", "redact_scope",
    "gate", "timeout", "skip", "base_env", "record_settings",
    "identify_error", "after",
    "own_wallclock_wait", "placement_readback", "runner_slice",
    "requires", "requires_run", "requires_whole", "resume_code",
    "resume_selection", "subset_mark", "subset_not_whole", "start_identify", "end_identify",
    "idle_safe_end", "idle_unsafe_line", "product_digest", "digest_bridge",
    "board_hooks",
    "start_hook_stops", "release_line", "end_crash_boards", "carry_finished",
    "carry_check_end", "missing_setting", "record_device",
    "hand_roles_wallclock", "wallclock_default", "wallclock_slots",
    "slot_concurrency", "bus_alloc",
    "bus_precheck", "isolation_void",
    "boot_check", "boot_stops", "boot_record", "boot_every_board",
    "boot_resume")}

# sys.platform, read at each placement; the tests set it
PLATFORM = sys.platform
# what systemd-run --user needs from the environment to reach the user manager
USER_BUS_ENV = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
# where the runner reads its own slice (rule runner_slice); the tests set it
RUNNER_CGROUP = "/proc/self/cgroup"

IDENTIFY_ERROR = "<identify failed>"


def read_text(r):
    """An identify read as words, for the STOPPED line."""
    if r == IDENTIFY_ERROR:
        return "unidentified (the identify failed)"
    return "on no image identify knows" if r is None else r


# Where _digest_at extracts a commit's tree: None is digest_root(repo), in the
# repo's worktree's scratch/, never the system temp folder (AGENTS.md "Files
# and folders"; before 2026-11-01 it was <temp>/vtrux-bench/digest). Each call
# makes a folder of its own there and removes it (tests point this at their
# own scratch folder to see that).
DIGEST_ROOT = None


def digest_root(repo):
    """<the worktree holding repo>/scratch/vtrux-bench/digest."""
    top = subprocess.run(["git", "-C", repo, "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return os.path.join(os.path.normpath(top), "scratch", "vtrux-bench", "digest")


def long_path(p):
    """p made absolute, and on Windows in the \\\\?\\ form, which has no
    260-character limit."""
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        p = "\\\\?\\" + p
    return p


def remove_tree(path):
    """Remove path and everything in it (AGENTS.md "Removing scratch"). A file
    or folder that will not go is made writable, with its folder, and tried
    again (Git for Windows' objects are read-only, which shutil.rmtree alone
    cannot remove on Windows). True if path is gone; otherwise the path and
    the reason are printed and False is returned."""
    import shutil
    import stat
    failed = []

    def again(func, p, exc):
        try:
            os.chmod(os.path.dirname(p), stat.S_IRWXU)
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE
                     | (stat.S_IEXEC if os.path.isdir(p) else 0))
            func(p)
        except OSError as e:
            failed.append((p, e))

    lp = long_path(path)
    if not os.path.lexists(lp):
        return True
    if sys.version_info >= (3, 12):
        shutil.rmtree(lp, onexc=again)
    else:
        shutil.rmtree(lp, onerror=lambda func, p, ei: again(func, p, ei[1]))
    if os.path.lexists(lp):
        why = failed[0] if failed else (path, "still there after removal")
        print("could not remove %s: %s (%s)" % (path, why[1], why[0]),
              file=sys.stderr)
        return False
    return True

SHIP_EXCLUDE = {"__pycache__", ".pio", ".git", "build"}
SSH = ("ssh", "-o", "BatchMode=yes")


class MissingSetting(SuiteError):
    """A check's argv, env or cwd names {k}, a setting the run does not
    have: that check is an ERROR, the rest of its lane runs (RULES
    "missing_setting")."""


class _Strict(dict):
    def __missing__(self, k):
        raise MissingSetting("no setting {%s} for formatting" % k)


def fmt(s, ctx):
    if not isinstance(s, str):
        return s
    return s.format_map(_Strict(ctx))


def fmt_any(v, ctx):
    if isinstance(v, str):
        return fmt(v, ctx)
    if isinstance(v, list):
        return [fmt_any(x, ctx) for x in v]
    if isinstance(v, dict):
        return {k: fmt_any(x, ctx) for k, x in v.items()}
    return v


class Engine:
    def __init__(self, suite, settings, runs_root=None, run_id=None,
                 groups=None, checks=None, resume=None, out=print,
                 keep_lock=None, record_settings=None, from_hold=None):
        self.suite = suite
        self.settings = settings
        # what the record holds as the settings: a masked copy, when given
        # (ACCEPT-SPEC A6), else the settings the run used
        self.record_settings = record_settings
        self.out = out
        self.flashers = dict(BUILTIN_FLASHERS)
        self.flashers.update(suite.flashers)
        validate(suite, settings, self.flashers)
        # the slots and the buses, refused before anything runs (job B)
        self.settings = settings
        try:
            VB.alloc_config(settings)
        except VB.BusError as e:
            raise SuiteError(str(e))
        for h in sorted(settings.get("hosts") or {}):
            self.slots(h)
        self.runs_root = runs_root or settings.get("runs_root")
        self.run_id_req = run_id
        self.sel_groups = list(groups or [])
        self.sel_checks = list(checks or [])
        self.resume = resume
        # the ids the resumed run selected, when it was a subset run, else
        # None (rule resume_selection)
        self.resume_cases = self._resume_cases()
        self.bench_holder = settings.get("bench_holder")
        # The lock's source (sections 6, 7): the log when the settings name
        # it, else the Holder line. took: this run holds a take in the log.
        self.lock_log = settings.get("bench_lock_log")
        self.keep_lock = keep_lock
        # None: hand to keep_lock at the end whatever happened; else a
        # callable given the run's results at the release, which decides
        # (the acceptance runner's nested run: keep the hold for a re-run of
        # flagged bench cases only when there will be one)
        self.keep_lock_if = None
        self.handed_to = None
        self.from_hold = from_hold
        self.took = False
        self.lock_lost = None
        self.resume_stopped = None
        self.resume_stopped_board = None
        self.resume_stopped_image = None    # the image it was expected on
        self.lock_release = None
        self.canmain_line = None
        self.bench_work = []
        self.kf = {k.id: k.ref for k in suite.known_fails}
        self._wc_lock = threading.Lock()
        self.active_wallclock = {}
        self.slot_busy = {}             # host -> set of slot indices in use
        # Per board (Image.board): what it is on, what it last read, whether
        # this run flashed it, and boards whose auto-reset check failed.
        self.board_image = {}
        # the last image identify confirmed each board on in this run, kept
        # when board_image goes to None (a failed flash, a VOID group): the
        # end pass's fallback for a board an identify cannot place
        self.board_last = {}
        self.board_read = {}
        self.board_read_ts = {}
        self.hook_ts = {}
        self.board_touched = set()
        # LEFT ON IDLE-UNSAFE IMAGE lines from the end pass (idle_unsafe_line)
        self.idle_lines = []
        self.hook_out = {"on_start": {}, "on_end": {}}
        self.requires_note = None
        self._bridged = {}
        self.no_more_flash = set()
        self.no_flash_why = {}
        self.bench_stopped = None
        self.failed_images = set()
        self.executed_checks = set()
        self.groups_out = []
        self.shipped = set()
        self._ship_lock = threading.Lock()
        self.group_done = {}
        self.images_used = {}
        # shared/boards B11: {bench board: boot_check's result, or why the
        # board was not checked}, and the record's BOOTLOADER lines
        self.boot_checks = {}
        self.boot_lines = []
        # B11 at each resume (user, 2026-12-13, Q86): [{at, bench_board,
        # result}], one per board per resume; resumes counts the resumes
        self.boot_resume_checks = []
        self.resumes = 0
        # the bench supply (supply_run.py, DEVICES-SPEC K8): resolved at the
        # run's start, before the take
        self.supply_cfg = self.supply_plan = self.supply = None
        names = [x.name for x in suite.groups]
        for g in self.sel_groups:
            if g not in names:
                raise SuiteError("no group %r in suite %s" % (g, suite.name))

    # ---- selection ------------------------------------------------------
    def _resume_cases(self):
        """The set of ids the run --resume names selected, read from its
        start event, if it was a subset run; None for a whole run, with no
        --resume, or with the rule off. A start event that cannot be read
        gives None here: resume_matches refuses it at the start."""
        if not self.resume or not RULES["resume_selection"]:
            return None
        try:
            start = next((e for e in load_progress(self.resume)
                          if e.get("type") == "event" and e.get("kind") == "start"),
                         None)
        except (OSError, ValueError):
            return None
        if not start or not start.get("subset"):
            return None
        cases = start.get("subset_cases")
        if not isinstance(cases, list) or not cases:
            raise SuiteError("refusing to resume: %s was a subset run and its "
                             "start event names no subset_cases" % self.resume)
        return set(cases)

    def selected(self):
        """[(group, [checks])] after --group / --check and, on a resume of a
        subset run, that run's selection (rule resume_selection)."""
        out = []
        for g in self.suite.groups:
            if self.sel_groups and g.name not in self.sel_groups:
                continue
            items = [c for c in g.checks
                     if (not self.sel_checks or any(
                         fnmatch.fnmatchcase("%s/%s" % (g.name, c.id), p)
                         for p in self.sel_checks))
                     and (self.resume_cases is None
                          or "%s/%s" % (g.name, c.id) in self.resume_cases)]
            if items:
                out.append((g, items))
        return out

    def needs_bench(self):
        return any(g.needs_lock for g, _ in self.selected())

    def _carried(self):
        if not self.resume:
            return {}
        by = {}
        prog = load_progress(self.resume)
        # Only what finished (user 2026-10-20, option A with the per-check
        # refinement): a check needs its check-end (all its results written);
        # a check in a group that uses a board also needs the group's
        # group-end (written after identify-after and amends). A board-less
        # group killed mid-way keeps its finished checks. A run from before
        # these events carries nothing.
        ev = lambda kind, key: {e.get(key) for e in prog          # noqa: E731
                                if e.get("type") == "event" and e.get("kind") == kind}
        groups_ended, checks_ended = ev("group-end", "group"), ev("check-end", "check")
        board_groups = {g.name for g in self.suite.groups if g.image_list}
        for e in prog:
            if e.get("type") == "result" and (
                    (RULES["carry_check_end"] and e.get("check") not in checks_ended)
                    or (RULES["carry_finished"] and e.get("group") in board_groups
                        and e.get("group") not in groups_ended)):
                continue
            if e.get("type") == "result":
                by.setdefault(e["check"], []).append(e)
            elif e.get("type") == "amend":
                for r in by.get(e["check"], []):
                    if r["id"] == e["id"]:
                        r["verdict"] = e["verdict"]
                        r["detail"] = e["detail"]
        prev = os.path.basename(os.path.normpath(self.resume))
        return {cid: (prev, rs) for cid, rs in by.items()
                if rs and all(r["verdict"] in Verdict.TERMINAL for r in rs)}

    # ---- context --------------------------------------------------------
    def base_ctx(self):
        ctx = {k: v for k, v in self.settings.items() if isinstance(v, str)}
        ctx.update(run_dir=self.run_dir, run_id=self.run_id,
                   suite=self.suite.name)
        return ctx

    def host_cfg(self, host):
        return (self.settings.get("hosts") or {}).get(host) or {}

    def remote_work(self, host):
        root = self.host_cfg(host).get("workroot")
        if not root:
            raise SuiteError("hosts.%s.workroot is not set" % host)
        return "%s/%s" % (root.rstrip("/"), self.run_id)

    # ---- STOP / PAUSE ---------------------------------------------------
    def stop_text(self):
        p = os.path.join(self.run_dir, "STOP")
        if not RULES["stop_pause"] or not os.path.exists(p):
            return None
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read().strip() or "STOP"
        except OSError:
            return "STOP"

    def wait_pause(self):
        if not RULES["stop_pause"]:
            return
        p = os.path.join(self.run_dir, "PAUSE")
        logged = False
        while os.path.exists(p) and self.stop_text() is None:
            if not logged:
                self.rec.event("pause", note="PAUSE file present; waiting")
                logged = True
            time.sleep(float(self.settings.get("pause_poll_s", 10)))
        if logged:
            self.rec.event("resume", note="PAUSE removed")

    # ---- lock -------------------------------------------------------------
    def lock_ours(self):
        """(ok, holder text). Ours = the suite's role holds the lock; under
        the log, its role and this run's id, not paused (section 6)."""
        if not RULES["lock_guard"]:
            return True, "rule off"
        if self.lock_log:
            st, why = self._log_state()
            if st is None:
                return False, "the bench log does not replay: %s" % why
            return self.runner_holds(st), self._log_text(st)
        if not self.bench_holder:
            return False, "settings.bench_holder is not set"
        try:
            h = lockmod.holder(self.bench_holder)
        except (OSError, lockmod.LockError) as e:
            return False, "bench-holder unreadable: %s" % e
        return lockmod.held_by(h, self.suite.role), h

    def _log_state(self):
        """(state, None), or (None, why) when the log does not replay."""
        try:
            return BL.read_state(self.lock_log), None
        except BL.Refused as e:
            return None, str(e)

    @staticmethod
    def _log_text(st):
        out = BL.holder_text(st)
        for who, p in sorted(st["paused"].items()):
            out += "; run %s of %s paused since %s" % (p["run"], who, p["ts"])
        return out

    def _other_holder(self):
        """The holder's text when another role holds the bench lock, else
        None. Raises if the lock cannot be read."""
        if self.lock_log:
            st = BL.read_state(self.lock_log)
            h = st["holder"]
            if h is not None and h["who"] != self.suite.role:
                return BL.holder_text(st)
            return None
        h = lockmod.holder(self.bench_holder)
        if not lockmod.is_free(h) and not lockmod.held_by(h, self.suite.role):
            return h
        return None

    def _lock_other(self):
        """For others_on: None when the bench lock is free or this role's,
        else {who, since, run, text, wallclock}. Raises if the lock cannot
        be read. `wallclock` says whether the hold counts as another role's
        wall-clock test: under bench_lock_log a hand take
        (bench_lock.HAND_ROLES, SPEC section 8) does not, since it runs
        nothing on this suite's segments and its timing-sensitive tools are
        caught by the process scan (wallclock_patterns). The legacy
        bench_holder path counts every other holder. Recorded only: the
        hardware checks (case_gate, runner_holds) still need this run's own
        lock, so a hand take still blocks every bench case."""
        if self.lock_log:
            st = BL.read_state(self.lock_log)
            h = st["holder"]
            if h is None or h["who"] == self.suite.role:
                return None
            hand = RULES["hand_roles_wallclock"] and h["who"] in BL.HAND_ROLES
            return {"who": h["who"], "since": h["ts"], "run": h["run"],
                    "text": BL.holder_text(st), "wallclock": not hand,
                    "note": "hand take: not a wall-clock test" if hand else None}
        h = self._other_holder()
        if not h:
            return None
        return {"who": h, "since": None, "run": None, "text": h,
                "wallclock": True, "note": None}

    def _pause_path(self):
        return os.path.join(self.run_dir, "PAUSE")

    def _poll(self):
        time.sleep(float(self.settings.get("pause_poll_s", 10)))

    def case_gate(self):
        """Before a bench case or group (section 6; the lock-gap fix in both
        sources). None to go on, after any pause it waited through; else the
        LOCK LOST line, the run having lost the lock (lost())."""
        if self.lock_lost:
            return self.lock_lost
        if self.lock_log:
            st, why = self._log_state()
            if st is None:
                return self.lost("the bench log does not replay: %s" % why,
                                 append=False)
            if RULES["lock_guard"] and not self.runner_holds(st):
                return self.lost(self._log_text(st))
            if RULES["stop_pause"] and os.path.exists(self._pause_path()):
                if RULES["self_pause"]:
                    return self.pause_log()
                self.wait_pause()
            return None
        if RULES["stop_pause"] and os.path.exists(self._pause_path()):
            # a pause under way (manual before the cutover, section 7): the
            # Holder may already be another role's, which is not a loss
            self.pause_holder()
        ok, h = self.lock_ours()
        if not ok:
            return self.lost("not held by %s: %s" % (self.suite.role, h))
        return None

    def pause_holder(self):
        """Before the cutover (section 7): wait until the PAUSE file is gone
        (or STOP asks to end) and the Holder is this role's again."""
        self.rec.event("pause", note="PAUSE file present; waiting until it is "
                       "removed and the Holder is %s" % self.suite.role)
        while True:
            if not os.path.exists(self._pause_path()) or \
                    self.stop_text() is not None:
                if not RULES["pause_own_lock"]:
                    break
                ok, _h = self.lock_ours()
                if ok:
                    break
            self._poll()
        self.rec.event("resume", note="PAUSE removed and the lock is ours")

    def pause_log(self):
        """Section 6: free the bench with free_paused and this run's board
        reads, wait (opening nothing) until the PAUSE file is gone or STOP
        asks to end, then take the lock back under this runner's PID and run
        id, waiting while another role holds it. None once the lock is ours
        again; the LOCK LOST line if the run cannot get it back."""
        boards = self.pause_reads()
        try:
            _st, line = BL.free_paused(self.lock_log, self.suite.role,
                                       self.run_id, boards,
                                       note="PAUSE file in the run folder")
        except BL.Refused as e:
            return self.lost("free_paused refused: %s" % e)
        self.rec.event("free-paused", line=line, boards=boards)
        while os.path.exists(self._pause_path()) and self.stop_text() is None:
            self._poll()
        if not RULES["pause_own_lock"]:
            self.rec.event("resume", note="PAUSE removed")
            return None
        waiting = None
        while True:
            try:
                _st, line = BL.take(self.lock_log, self.suite.role, os.getpid(),
                                    run=self.run_id, note="resume")
                self.rec.event("resume", line=line)
                if RULES["stop_no_resume"] and self.stop_text() is not None:
                    # the take is for the end pass and the release; STOP
                    # ends the lane before any case, so no hooks or flashes
                    self.rec.event("resume-skipped", note="STOP during the "
                                   "pause: no start hooks, no re-identify")
                    return None
                return self.resume_check()
            except BL.Refused as e:
                st, why = self._log_state()
                if st is None:
                    return self.lost("the bench log does not replay: %s" % why,
                                     append=False)
                mine = st["paused"].get(self.suite.role)
                if not mine or mine["run"] != self.run_id:
                    return self.lost("run %s is no longer paused: %s"
                                     % (self.run_id, self._log_text(st)))
                if waiting != str(e):
                    waiting = str(e)
                    self.rec.event("resume-waiting", reason=waiting)
            self._poll()

    def lost(self, state, append=True):
        """The run lost the lock (section 6): every remaining case NOT-RUN,
        no end pass, no end-hook board actions, no release. Appends
        `lost` to the log unless the log does not replay. Returns the LOCK
        LOST line."""
        if self.lock_lost:
            return self.lock_lost
        self.lock_lost = "LOCK LOST: %s" % state
        self.bench_stopped = self.lock_lost
        self.rec.event("lock-lost", state=state)
        if self.lock_log and append and self.took and RULES["lost_record"]:
            try:
                _st, line = BL.lost(self.lock_log, self.suite.role,
                                    self.run_id, note=state[:300])
                self.rec.event("lost-appended", line=line)
            except BL.Refused as e:
                self.rec.event("lost-refused", error=str(e))
        return self.lock_lost

    def runner_holds(self, st):
        """Section 6: held by this suite's role, this run's id and this
        runner's PID, not paused. A hand take --run <id> under a session's
        PID is not the runner's lock."""
        if not BL.held_by_run(st, self.suite.role,
                              getattr(self, "run_id", None)):
            return False
        return not RULES["own_pid"] or st["holder"]["pid"] == os.getpid()

    def pause_reads(self):
        """free_paused's board reads (section 6): what the end release does,
        minus the idle-safe load (a paused run leaves its boards as they
        are; user, 2026-11-11). Each board this run has an image for is
        identified, and the end hooks run for every board the lane uses;
        each read is that identify or hook read, or "not read: <why>"."""
        work = self.bench_work
        first = self._first_images(work)
        logdir = os.path.join(self.run_dir, "_bench", "pause")
        os.makedirs(logdir, exist_ok=True)
        for board, name in first.items():
            name = self.board_image.get(board) or name
            self.identify(self.suite.images[name], logdir)
        hooks = {}
        if (self.suite.on_end is not None and RULES["board_hooks"]
                and RULES["pause_hooks"]):
            boards = list(first) + sorted(self.board_touched - set(first))
            for board in boards:
                name = self.board_image.get(board)
                hooks[board] = self._call_hook(
                    "on_end", board, self.suite.images.get(name) if name
                    else None, logdir, record=False)
            self.rec.event("pause-end-hooks", hooks=hooks)
        return self.board_reads(hooks=hooks, why_unread="paused between "
                                "cases")

    def _remaining_work(self):
        """The bench lane's work from the current group on."""
        names = [g.name for g, _items in self.bench_work]
        cur = getattr(self, "current_group", None)
        start = names.index(cur) if cur in names else 0
        return self.bench_work[start:]

    def _expected_images(self):
        """{board: image} the remaining cases use: the current group's
        image on each of its boards, then the first image a later group
        needs on any other board."""
        return self._first_images(self._remaining_work())

    def canmain_start(self, at):
        """SPEC section 8 (user, 2026-11-13): canmain brought down if it is
        up, after the run's own take ("start") and after each resume take,
        before the start hooks ("resume"), through canmain.bring_down,
        which probes then, not earlier. The line is printed and goes in the
        run's canmain event (and, at the start, in record.json's
        canmain_check), naming whose run it is. None when canmain is shown
        down; else the reason, and the bench is stopped with it."""
        holder = ("%s's run %s" % (self.suite.role,
                                   getattr(self, "run_id", None))
                  if RULES["canmain_holder"] else "this run")
        why = None
        try:
            if RULES["canmain_down"]:
                line, info = canmain.bring_down(self.settings, holder)
            else:
                line, info = canmain.check(self.settings), dict(
                    action=None, holder=holder)
        except canmain.Refused as e:
            why = "canmain check at the %s: %s" % (at, e)
            line = "CANMAIN NOT DOWN: %s" % why
            info = dict(action=None, holder=holder, refused=str(e))
        if at == "start":
            self.canmain_line = line
        self.out(line)
        if getattr(self, "rec", None) is not None:
            self.rec.event("canmain", at=at, line=line, **info)
        if why and RULES["canmain_stops"] and not self.bench_stopped:
            self.bench_stopped = why
        return why if RULES["canmain_stops"] else None

    def resume_check(self):
        """Section 6, after the resume take and before the next case: the
        start hooks again, then every board the remaining cases use is
        identified against the image expected on it, as at run start, and
        flashed and identified again if it differs. A board it cannot put
        right is a stop, not a lost lock (user, Q6 (i)): the lock stays the
        run's, the rest is NOT-RUN, the record opens with the STOPPED line
        and the end release carries the identities read. None to go on,
        else the LOCK LOST line."""
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "resume")
        os.makedirs(logdir, exist_ok=True)
        expected = self._expected_images()
        statuses = []
        canmain_why = None
        if RULES["canmain_check"] and RULES["canmain_resume"]:
            # SPEC section 8: another role's take during the pause may have
            # brought canmain up; checked before any hook, identify or flash
            canmain_why = self.canmain_start("resume")
            if canmain_why:
                statuses.append("CANMAIN NOT DOWN: %s" % canmain_why)
        if self.supply is not None and not canmain_why and \
                not self.bench_stopped:
            # K8a: the output read back as the paused run left it, else
            # cycled; the identify below is "identifies the boards again"
            why, st = self.supply.resume()
            statuses.append(st)
            if why and SR.RULES["resume_stops"]:
                self.resume_stopped = "STOPPED: %s" % why
                self.bench_stopped = why
                self.out(self.resume_stopped)
                self.rec.event("resume-stopped", board=None, image=None,
                               why=why, line=self.resume_stopped)
        if (self.suite.on_start is not None and RULES["board_hooks"]
                and not canmain_why and not self.bench_stopped):
            hooks = {}
            for board, name in expected.items():
                out = self._call_hook("on_start", board,
                                      self.suite.images[name], logdir,
                                      record=False)
                hooks[board] = out
                statuses.append("%s: %s%s" % (board, "" if out["ok"] else
                                              "START HOOK FAILED: ",
                                              out["detail"]))
                if not out["ok"] and RULES["start_hook_stops"]:
                    self.bench_stopped = "on_start for %s failed at the " \
                        "resume: %s" % (board, out["detail"])
                    break
            self.rec.event("resume-start-hooks", hooks=hooks)
        self.resumes += 1
        if RULES["boot_resume"]:
            # shared/boards B11 at each resume (user, 2026-12-13, Q86): during
            # the pause another role may have loaded a board, and not every
            # load writes the board's bootloader; checked as at the start,
            # after the hooks and before the identify, with its stop rule
            statuses.extend(self.start_boot_check(
                self._remaining_work(), at="resume %d" % self.resumes))
        lost = None
        if RULES["resume_identify"] and not self.bench_stopped:
            for board, name in expected.items():
                ok, why = self.ensure_image(name, logdir)
                statuses.append(("" if ok else "RESUME FAILED: ") + why)
                if not ok and RULES["resume_stop"]:
                    im = self.suite.images[name]
                    self.resume_stopped = (
                        "STOPPED: %s is %s, expected %s (%s), cannot flash"
                        % (board, read_text(self.board_read.get(board)),
                           name, im.expect))
                    self.resume_stopped_board = board
                    self.resume_stopped_image = name
                    self.bench_stopped = "%s (%s)" % (self.resume_stopped, why)
                    self.rec.event("resume-stopped", board=board, image=name,
                                   why=why, line=self.resume_stopped)
                    break
                if not ok:
                    lost = self.lost("at the resume, %s could not be put back "
                                     "on %s: %s" % (board, name, why))
                    break
        reads = {b: self.board_read.get(b) for b in expected}
        status = "; ".join(statuses)
        self.rec.event("resume-identify", status=status, identities=reads)
        self.groups_out.append(dict(
            name="resume", lane="bench", host="local", needs_lock=True,
            image=list(expected.values()), started=started, ended=stamp(),
            wall_s=round(time.monotonic() - t0, 1), status=status, checks=0))
        return lost

    def board_reads(self, hooks=None, why_unread=None):
        """{board: TEXT} for each of bench_lock.BOARDS (section 8): what
        this run read off the wire and when, or "not read: <why>". hooks:
        {board: end-hook result with its time "t"}. An end hook that failed
        leaves its board not read; an identify that failed or recognised
        nothing counts as no read."""
        out = {}
        rid = self.run_id
        hooks = hooks or {}
        for name in BL.BOARDS:
            hook = hooks.get(name)
            if hook is not None and not hook.get("ok"):
                out[name] = "not read: the end hook failed (%s); run %s" % (
                    hook.get("detail"), rid)
                continue
            parts, unread = [], None
            if name in self.board_read:
                r, ts = self.board_read[name], self.board_read_ts.get(name)
                if r == IDENTIFY_ERROR:
                    unread = "identify failed at %s" % ts
                elif r is None:
                    unread = "identify at %s recognised no image it knows" % ts
                else:
                    parts.append("%s, identified off the wire %s" % (r, ts))
            if hook is not None:
                parts.append("end hook %s: %s" % (
                    hook.get("t"), hook.get("detail") or "ok"))
            if parts:
                out[name] = "; ".join(parts) + "; run %s" % rid
            else:
                out[name] = "not read: %s; run %s" % (
                    unread or why_unread or "run has no image or end hook for "
                    "the %s" % name, rid)
        return out

    def release_end(self):
        """At the run's end, after the end pass and the end hooks (section
        6): release with the board reads, or with --keep-lock PID release
        and take for this role under PID in one step. A LEFT ON IDLE-UNSAFE
        IMAGE line opens the release's note. Nothing after a LOCK LOST."""
        if not (self.lock_log and self.took and RULES["release_end"]) or \
                self.lock_lost:
            return
        boards = self.board_reads(hooks={
            b: dict(o, t=self.hook_ts.get(("on_end", b)))
            for b, o in self.hook_out["on_end"].items()})
        note = "; ".join(self.idle_left() + ["end of run %s" % self.run_id])
        keep = self.keep_lock
        if keep is not None and self.keep_lock_if is not None and \
                RULES["keep_lock_if"] and \
                not self.keep_lock_if(list(self.rec.results)):
            keep = None
        try:
            if keep is None:
                _st, line = BL.release(self.lock_log, self.suite.role, boards,
                                       note=note)
                lines = [line]
            elif RULES["keep_lock_one_step"]:
                _st, lines = BL.release_and_take(
                    self.lock_log, self.suite.role, boards, keep,
                    note=note)
            else:
                lines = [BL.release(self.lock_log, self.suite.role, boards,
                                    note=note)[1],
                         BL.take(self.lock_log, self.suite.role,
                                 keep, note=note)[1]]
            self.handed_to = keep
            self.lock_release = dict(ok=True, lines=lines, boards=boards)
            self.rec.event("lock-release", lines=lines)
        except BL.Refused as e:
            self.lock_release = dict(ok=False, error=str(e), boards=boards)
            self.rec.event("lock-release-refused", error=str(e))

    def lock_lines(self):
        """The lines that open the record, index.txt and board_state.txt
        about the lock."""
        out = []
        if self.resume_stopped:
            out.append(self.resume_stopped)
        if self.lock_lost and RULES["lost_record"]:
            out.append(self.lock_lost)
        r = self.lock_release
        if r is not None and not r["ok"]:
            out.append("LOCK NOT RELEASED: %s" % r["error"])
        if self.supply is not None and self.supply.end_line:
            out.append(self.supply.end_line)
        return out

    def _take_at_start(self):
        """Section 8 under the log: the run id first, then the take under
        this runner's PID and that id, then the folder. A refused take
        means no folder and no run."""
        if self.keep_lock is not None:
            kp = self.keep_lock
            if not isinstance(kp, int) or isinstance(kp, bool) or kp <= 0 \
                    or kp == os.getpid():
                raise lockmod.LockError(
                    "refusing to start: --keep-lock %r is not the long-lived "
                    "process of the session taking over (never the runner's "
                    "own)" % (kp,))
            try:
                BL.check_pid_alive(BL.read_state(self.lock_log), kp)
            except BL.Refused as e:
                raise lockmod.LockError("refusing to start: --keep-lock: %s"
                                        % e)
        fh = self.from_hold
        if fh is not None and (not isinstance(fh, int) or isinstance(fh, bool)
                               or fh <= 0 or fh == os.getpid()):
            raise lockmod.LockError(
                "refusing to start: --from-hold %r is not the long-lived "
                "process of the session holding the bench (never the "
                "runner's own)" % (fh,))
        rid = make_run_id(self.suite.name, self.run_id_req)
        if os.path.exists(os.path.join(self.runs_root, rid)):
            raise FileExistsError(os.path.join(self.runs_root, rid))
        if not RULES["take_first"]:
            self.run_id, self.run_dir = new_run_dir(self.runs_root,
                                                    self.suite.name, rid)
        note = "run of suite %s" % self.suite.name
        try:
            if fh is None:
                BL.take(self.lock_log, self.suite.role, os.getpid(), run=rid,
                        note=note)
            elif RULES["from_hold_one_step"]:
                BL.hand_to_run(self.lock_log, self.suite.role, fh,
                               os.getpid(), rid,
                               note="%s, from the hand take under pid %d "
                               "(--from-hold)" % (note, fh))
            else:
                BL.release(self.lock_log, self.suite.role,
                           BL.handed_reads(rid), note=note)
                BL.take(self.lock_log, self.suite.role, os.getpid(), run=rid,
                        note=note)
        except BL.Refused as e:
            raise lockmod.LockError(
                "refusing to start: the bench log refused the take for run "
                "%s: %s" % (rid, e))
        self.took = True
        if RULES["take_first"]:
            try:
                self.run_id, self.run_dir = new_run_dir(self.runs_root,
                                                        self.suite.name, rid)
            except Exception as e:
                if RULES["folder_release"]:
                    self._release_unstarted(rid, e)
                raise

    def _release_unstarted(self, rid, err):
        """The take succeeded but the run folder could not be made: release
        before raising, so a runner that exits leaves no lock held."""
        why = "not read: run folder not created (%s); run %s" % (err, rid)
        try:
            BL.release(self.lock_log, self.suite.role,
                       {b: why for b in BL.BOARDS},
                       note="run %s never started" % rid)
        except BL.Refused as e:
            raise lockmod.LockError(
                "run folder for %s not created (%s), and the release was "
                "refused: %s" % (rid, err, e))
        self.took = False

    def others_on(self, host, counted=0):
        """What else on `host` may be timing-sensitive while this run starts
        a check there (AGENTS.md "Parallel work on the shared machine",
        point 3, user 2026-11-12: recorded, never a refusal):

          own        this run's wall-clock checks active on the host
          lock       another role's hold of the bench lock (local host only):
                     who, since, run, and whether it counts as a wall-clock
                     test (a hand take, android or can-tools, does not:
                     _lock_other); {"unreadable": why} if the lock could not
                     be read
          processes  each wallclock_patterns match that is not this run's
                     own (other_wallclock_processes); process_error if the
                     process list failed
          patterns   where the scan's patterns came from: "settings"
                     (the settings' wallclock_patterns) or "default"
                     (procs.DEFAULT_WALLCLOCK_PATTERNS; wallclock_patterns)
          wallclock  whether any of these means a wall-clock test may be
                     running (an unreadable lock or a failed process list
                     counts: it could not be ruled out)
          why        one line saying which
        `counted`: how many of this run's active checks on the host are the
        caller's own (1 for a wall-clock check that has counted itself in)."""
        out = {"own": 0, "lock": None, "processes": [], "wallclock": False}
        whys = []
        with self._wc_lock:
            out["own"] = self.active_wallclock.get(host, 0) - counted
        if out["own"]:
            whys.append("this run has %d wall-clock check(s) on %s"
                        % (out["own"], host))
        if host == "local" and (self.bench_holder or self.lock_log):
            try:
                out["lock"] = self._lock_other()
            except Exception as e:
                out["lock"] = {"unreadable": str(e)}
            lk = out["lock"]
            if lk and "unreadable" in lk:
                whys.append("bench lock unreadable (%s): cannot rule a "
                            "wall-clock test out" % lk["unreadable"])
            elif lk and lk["wallclock"]:
                whys.append("bench lock held by another role: %s"
                            % lk["text"][:80])
        hits, err = self.other_wallclock_processes(host)
        out["processes"] = hits
        out["patterns"] = self.wallclock_patterns()[1]
        if err:
            out["process_error"] = err
            whys.append("process list failed (%s): cannot rule a wall-clock "
                        "test out" % err)
        if hits:
            whys.append("process: %s" % hits[0][:100])
        out["wallclock"] = bool(whys)
        out["why"] = "; ".join(whys) if whys else \
            "no other wall-clock test on %s" % host
        return out

    def wallclock_patterns(self):
        """(patterns, "settings" or "default"): the regexes the process scan
        uses. Settings that give wallclock_patterns use that list; an empty
        list scans nothing. Settings without it, or with it null, use
        procs.DEFAULT_WALLCLOCK_PATTERNS (rule wallclock_default)."""
        pats = self.settings.get("wallclock_patterns")
        if pats is not None or not RULES["wallclock_default"]:
            return list(pats or []), "settings"
        return list(procs.DEFAULT_WALLCLOCK_PATTERNS), "default"

    def other_wallclock_processes(self, host):
        """([matching command lines], error or None): processes on the host
        matching wallclock_patterns that are not this runner, its ancestors
        or anything it started (locally by process tree; on a remote host,
        by this run's id in the command line)."""
        pats = self.wallclock_patterns()[0]
        if not pats:
            return [], None
        ssh_host = None if host == "local" else self.host_cfg(host).get("ssh")
        try:
            table = procs.process_table(ssh_host)
        except Exception as e:
            return [], str(e)
        if host == "local":
            mine = procs.own_tree(table, os.getpid())
            lines = [a for p, _pp, a in table if p not in mine]
        else:
            rid = getattr(self, "run_id", None) or "\0"
            lines = [a for _p, _pp, a in table if rid not in a]
        return [h[:300] for h in procs.matching(lines, pats)], None

    def slots(self, host):
        """The host's wall-clock slots (hosts.<h>.wallclock_slots, default
        1; rule wallclock_slots). More than one needs settings.bus_alloc,
        so each slot has a bus of its own."""
        if not RULES["wallclock_slots"]:
            return 1
        n = self.host_cfg(host).get("wallclock_slots", 1)
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise SuiteError("hosts.%s.wallclock_slots must be a whole number >= 1, not %r"
                             % (host, n))
        if n > 1 and VB.alloc_config(self.settings) is None:
            raise SuiteError("hosts.%s.wallclock_slots is %d but the settings give no "
                             "bus_alloc: each slot needs a bus of its own" % (host, n))
        return n

    def slotted(self, c, host="local"):
        """A wall-clock check that names its virtual-bus segments, on the
        runner's own host (where its bus is allocated and watched; a remote
        host's wall-clock checks stay one at a time)."""
        return c.cls == "wallclock" and bool(getattr(c, "bus", None)) and host == "local"

    def _side_by_side(self, g, c):
        """Whether c may start beside the group's other slotted checks:
        slotted, not a gate, in a group that does not need the lock, on a
        host with more than one slot (rule slot_concurrency)."""
        return (RULES["slot_concurrency"] and self.slotted(c, g.host) and not c.gate
                and not g.needs_lock and self.slots(g.host) > 1)

    def _bus_start(self, g, c, fid, host, taken):
        """The check's bus (rule bus_alloc): None when it gets none (no
        Check.bus, a remote host, no settings.bus_alloc); else {slot, alloc,
        token, monitor}, or {refused: why} when its ports are bound or its
        segments not quiet before it starts (bus_precheck)."""
        if not (RULES["bus_alloc"] and self.slotted(c, host)):
            return None
        cfg = VB.alloc_config(self.settings)
        if cfg is None:
            return None
        slot = min(taken) if taken else 0
        try:
            alloc = VB.allocation(self.settings, slot, list(c.bus))
        except VB.BusError as e:
            return {"refused": "refused: no bus for it: %s" % e}
        ports = [p for _g, p in alloc.values()]
        if RULES["bus_precheck"]:
            try:
                lines = VB.bound(ports)
            except (VB.BusError, OSError, subprocess.SubprocessError) as e:
                return {"refused": "refused: its ports cannot be checked: %s" % e}
            if lines:
                return {"refused": "refused: a socket is already bound to a port of its "
                                   "bus %s (AGENTS.md \"One simulator bench per set of "
                                   "ports\"): %s" % (VB.format_alloc(alloc),
                                                     " | ".join(lines[:3]))}
        import uuid
        token = uuid.uuid4().hex
        mon = VB.Monitor(alloc, token, poll_s=float(cfg.get("poll_s", 0.5)))
        try:
            mon.open()
        except OSError as e:
            mon.close()
            return {"refused": "refused: its segments cannot be joined: %s" % e}
        heard = mon.listen(float(cfg.get("listen_s", 1.0)))
        if heard and RULES["bus_precheck"]:
            mon.close()
            return {"refused": "refused: %d datagram(s) heard on its bus %s before it "
                               "started (AGENTS.md \"One simulator bench per set of "
                               "ports\")" % (heard, VB.format_alloc(alloc))}
        mon.start()
        self.rec.event("bus", check=fid, slot=slot, alloc=VB.format_alloc(alloc))
        return {"slot": slot, "alloc": alloc, "token": token, "monitor": mon}

    def _own_wallclock_acquire(self, host, c=None):
        """Wait for a slot on `host` and take it: a check with Check.bus
        takes the lowest free slot, any other wall-clock check every slot
        (none of this run's own may be active: two would share a simulator
        bench's groups and ports, AGENTS.md "One simulator bench per set of
        ports"). A wait, not a refusal. -> the set of slots taken (its
        lowest is the check's slot), or None if STOP came first (nothing
        taken)."""
        poll = float(self.settings.get("wallclock_poll_s", 2))
        slots = self.slots(host)
        whole = c is None or not self.slotted(c, host)
        waited = False
        while True:
            with self._wc_lock:
                busy = self.slot_busy.setdefault(host, set())
                free = [i for i in range(slots) if i not in busy]
                if whole:
                    take = set(range(slots)) if not busy else None
                else:
                    take = {free[0]} if free else None
                if take is not None or not RULES["own_wallclock_wait"]:
                    take = take or set()
                    busy |= take
                    self.active_wallclock[host] = self.active_wallclock.get(host, 0) + 1
                    return take
            if self.stop_text() is not None:
                return None
            if not waited:
                self.rec.event("wallclock-wait", host=host,
                               note="no free wall-clock slot on the host (%d slot(s))"
                                    % slots)
                waited = True
            time.sleep(poll)

    def _own_wallclock_release(self, host, taken=()):
        with self._wc_lock:
            self.active_wallclock[host] -= 1
            self.slot_busy.setdefault(host, set()).difference_update(taken)

    def build_jobs(self, alongside):
        """{jobs} for a build check: every core, whatever runs alongside
        (AGENTS.md "Parallel work on the shared machine", point 1: builds
        are placed in build.slice, not held to one job)."""
        return str(os.cpu_count() or 1)

    # ---- placement (AGENTS.md "Parallel work on the shared machine", 1) --
    def placement_for(self, g, c):
        """The slice check c of group g starts in, or None for none: the
        settings' placement.groups[<group>], else placement.slices["lock"]
        for a group that needs the lock, else placement.slices[<cls>].
        None off Linux, on a remote host, or with no placement setting."""
        p = self.settings.get("placement") or {}
        if not p or g.host != "local" or not PLATFORM.startswith("linux"):
            return None
        groups = p.get("groups") or {}
        if g.name in groups:
            return groups[g.name]
        slices = p.get("slices") or {}
        if g.needs_lock and "lock" in slices:
            return slices["lock"]
        return slices.get(c.cls)

    def board_work(self):
        """Why this run does board work in the runner itself (flash or OTA
        load, board hooks), or None: a selected group with images, or a
        bench run of a suite with start or end hooks."""
        sel = self.selected()
        imgs = sorted(g.name for g, _ in sel if g.image_list)
        if imgs:
            return "groups with images: %s" % ", ".join(imgs)
        if self.needs_bench() and (self.suite.on_start is not None
                                   or self.suite.on_end is not None):
            return "board hooks on a bench run"
        return None

    def runner_placement(self):
        """The runner's own slice, read from RUNNER_CGROUP, as the start's
        "placement" event fields: slice, cgroup, wallclock_slice,
        board_work, and "refuse" with the refusal text when, on Linux with
        settings.placement, a run with board work is not in the wall-clock
        slice (rule runner_slice)."""
        out = {"slice": None, "cgroup": None}
        if not PLATFORM.startswith("linux"):
            out["reason"] = "off Linux"
            return out
        try:
            with open(RUNNER_CGROUP, encoding="utf-8", errors="replace") as f:
                text = f.read()
            out["cgroup"] = text.strip()[:300]
            out["slice"] = procs.cgroup_slice(text)
        except OSError as e:
            out["cgroup"] = "unreadable: %s" % e
        p = self.settings.get("placement") or {}
        if not p:
            out["reason"] = "no placement setting"
            return out
        slices = p.get("slices") or {}
        want = slices.get("wallclock") or slices.get("lock")
        work = self.board_work()
        out["wallclock_slice"] = want
        out["board_work"] = work
        if work and RULES["runner_slice"] and (not want
                                               or out["slice"] != want):
            if not want:
                out["refuse"] = (
                    "refusing to start: this run does board work in the "
                    "runner (%s), and settings.placement names no "
                    "wall-clock slice (slices.wallclock or slices.lock)"
                    % work)
            else:
                # the original command line, interpreter and -m included
                cmd = procs.scope_argv(
                    self._placement_cmd("systemd_run", ["systemd-run"]), want,
                    getattr(sys, "orig_argv", None)
                    or [sys.executable] + sys.argv)
                out["refuse"] = (
                    "refusing to start: this run does board work in the "
                    "runner (%s), which runs in the runner's own cgroup, "
                    "and the runner is in %s, not %s (read from %s). Start "
                    "it there:\n  %s" % (work, out["slice"], want,
                                         RUNNER_CGROUP, shlex.join(cmd)))
        return out

    def _placement_cmd(self, key, default):
        return list((self.settings.get("placement") or {}).get(key) or default)

    def place_group(self, g, items):
        """Before a group's checks: start a probe in each slice its checks
        will use, read where it landed from /proc/self/cgroup and the
        slice's CPUWeight and MemoryHigh, and record them ("placement").
        -> None, or why the placement did not take (the group's setup
        fails)."""
        slices = []
        for c in items:
            if c.skip and RULES["skip"]:
                continue
            s = self.placement_for(g, c)
            if s and s not in slices:
                slices.append(s)
        if not slices:
            why = ("off Linux" if not PLATFORM.startswith("linux") else
                   "remote host" if g.host != "local" else
                   "no placement setting" if not self.settings.get("placement")
                   else "no slice set for its checks")
            self.rec.event("placement", group=g.name, slice=None, reason=why)
            return None
        run = self._placement_cmd("systemd_run", ["systemd-run"])
        ctl = self._placement_cmd("systemctl", ["systemctl"])
        bad = []
        for s in slices:
            argv = procs.scope_argv(run, s, ["cat", "/proc/self/cgroup"])
            try:
                r = subprocess.run(argv, capture_output=True, text=True,
                                   timeout=60, errors="replace")
                text, rc = r.stdout, r.returncode
            except (OSError, subprocess.SubprocessError) as e:
                text, rc = "", "could not run: %s" % e
            got = procs.cgroup_slice(text)
            props = {}
            try:
                r = subprocess.run(list(ctl) + ["--user", "show", s, "-p",
                                                "CPUWeight", "-p", "MemoryHigh"],
                                   capture_output=True, text=True, timeout=60,
                                   errors="replace")
                for ln in r.stdout.splitlines():
                    k, _, v = ln.partition("=")
                    if k in ("CPUWeight", "MemoryHigh"):
                        props[k] = v.strip()
            except (OSError, subprocess.SubprocessError) as e:
                props["error"] = str(e)
            ok = rc == 0 and got == s
            if not RULES["placement_readback"]:
                ok = True
            self.rec.event("placement", group=g.name, slice=s, read_back=got,
                           cgroup=text.strip()[:300], rc=rc, ok=ok, **props)
            if not ok:
                bad.append("%s: asked for %s, read back %s (rc %s)"
                           % (g.name, s, got, rc))
        return "; ".join(bad) if bad else None

    # ---- images ---------------------------------------------------------
    def identify(self, image, logdir):
        """The board's identity, or None if it is on no image identify
        knows. An identify hook that RAISES could not look, which is not
        the same as "not this image": it returns IDENTIFY_ERROR, and the
        caller must not flash on it."""
        try:
            got = self.suite.identify(image, self.base_ctx(), logdir)
        except Exception as e:
            got = IDENTIFY_ERROR
            self.rec.event("identify-error", board=image.board,
                           image=image.name, error=repr(e))
        self.board_read[image.board] = got
        self.board_read_ts[image.board] = stamp()
        self.rec.event("identify", board=image.board, expected_image=image.name,
                       expected=image.expect, read=got)
        return got

    def _flash_failed(self, name, why, recoverable=True):
        if RULES["flash_gate"]:
            if recoverable is False:
                self.no_more_flash.add(self.suite.images[name].board)
                self.no_flash_why.setdefault(self.suite.images[name].board, why)
            self.failed_images.add(name)
            if self.suite.on_flash_failure == "stop-bench":
                self.bench_stopped = why

    def ensure_image(self, name, logdir):
        """Returns (ok, reason)."""
        im = self.suite.images[name]
        if name in self.failed_images:
            return False, "image %s failed to flash earlier in this run" % name
        board = im.board
        got = self.identify(im, logdir)
        self._note_image(im, got, flashed=False)
        if got == IDENTIFY_ERROR and RULES["identify_error"]:
            why = ("could not identify %s (the identify hook failed): no "
                   "flash on an unknown state" % board)
            self.bench_stopped = why
            return False, why
        if got == im.expect and RULES["image_schedule"]:
            self.board_image[board] = name
            self.board_last[board] = name
            return True, "%s already on %s (read %s)" % (board, name, got)
        self.board_image[board] = None
        if board in self.no_more_flash and RULES["flash_gate"]:
            return False, ("no flash of %s allowed: its auto-reset check "
                           "failed earlier" % board)
        params = fmt_any(im.params, self.base_ctx())
        self.board_touched.add(board)
        self.rec.event("flash-start", board=board, image=name, read_before=got)
        flasher = self.flashers[im.flasher]
        if getattr(flasher, "takes_hold", False):
            # FLASH-SPEC O7: a flasher that acts only under the bench's hold
            # (the "ota" flasher's disarm) is given the runner's own lock
            # check, a callable it asks at the moment it would act
            res = flasher(im, params, self.settings, logdir, hold=self.lock_ours)
        else:
            res = flasher(im, params, self.settings, logdir)
        self.rec.event("flash", image=name, **res)
        self._note_image(im, None, flashed=True, md5=res.get("md5"),
                         port=res.get("port"), device=res.get("device"))
        if not res.get("ok"):
            why = "flash of %s failed (%s): %s" % (name, res.get("phase"),
                                                  res.get("detail"))
            self._flash_failed(name, why, res.get("recoverable"))
            return False, why
        got2 = self.identify(im, logdir)
        if got2 != im.expect:
            why = "flashed %s but identify read %s" % (name, got2)
            self._flash_failed(name, why)
            return False, why
        self.board_image[board] = name
        self.board_last[board] = name
        return True, "flashed %s to %s, read %s" % (board, name, got2)

    def _note_image(self, im, read, flashed, md5=None, port=None,
                    device=None):
        """Every image this run used, for the record (user ruling
        2026-10-17: log the code hash of each). code_hash stays null until
        the image library's code-hash tool exists; the identity read off
        the board and the file digests stand in. A flash's serial port and
        the USB IDs it was found by (DEVICES-SPEC S3) go in `ports`, one
        entry per flash that reached a port."""
        e = self.images_used.setdefault(im.name, dict(
            board=im.board, expect=im.expect, flasher=im.flasher, note=im.note,
            code_hash=None, md5=(im.params or {}).get("md5") or {},
            flashed=False, reads=[]))
        if read is not None:
            e["reads"].append(read)
        if flashed:
            e["flashed"] = True
            if md5:
                e["md5"] = md5
            if (port or device) and RULES["record_device"]:
                e.setdefault("ports", []).append(dict(port=port,
                                                      device=device))

    # ---- remote ---------------------------------------------------------
    def _ship(self, g):
        if not g.ship:
            return
        host = g.host
        ssh_host = self.host_cfg(host).get("ssh")
        work = self.remote_work(host)
        for name, local_dir in sorted(g.ship.items()):
            with self._ship_lock:
                if (host, name) in self.shipped:
                    continue
                buf = io.BytesIO()
                manifest = []
                with tarfile.open(fileobj=buf, mode="w") as tf:
                    for root, dirs, files in os.walk(local_dir):
                        dirs[:] = sorted(d for d in dirs if d not in SHIP_EXCLUDE)
                        for fn in sorted(files):
                            p = os.path.join(root, fn)
                            rel = os.path.relpath(p, local_dir).replace("\\", "/")
                            tf.add(p, arcname=rel)
                            with open(p, "rb") as f:
                                manifest.append("%s  %s" % (
                                    hashlib.sha256(f.read()).hexdigest(), rel))
                data = buf.getvalue()
                line = "mkdir -p %s/%s && tar -x -C %s/%s" % (work, name, work,
                                                            name)
                r = subprocess.run(list(SSH) + [ssh_host, line], input=data,
                                   capture_output=True, timeout=600)
                if r.returncode != 0:
                    raise RuntimeError("shipping %s to %s failed: %s" % (
                        name, host, r.stderr[-300:]))
                write_new(os.path.join(self.run_dir, "ship_%s_%s.txt" % (
                    host, name)), "from %s to %s:%s/%s\n%d files\n%s\n" % (
                        local_dir, host, work, name, len(manifest),
                        "\n".join(manifest)))
                self.rec.event("ship", host=host, name=name, files=len(manifest))
                self.shipped.add((host, name))

    def _fetch(self, host, remote_dir, local_dir):
        ssh_host = self.host_cfg(host).get("ssh")
        r = subprocess.run(list(SSH) + [
            ssh_host, "if [ -d %s ]; then tar -C %s -cf - .; fi"
            % (remote_dir, remote_dir)], capture_output=True, timeout=600)
        if not r.stdout:
            return 0
        n = 0
        with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tf:
            for m in tf.getmembers():
                nm = m.name
                if nm.startswith(("/", "..")) or "/../" in nm or \
                        not (m.isfile() or m.isdir()):
                    continue
                tf.extract(m, local_dir)
                n += 1
        return n

    # ---- one check ------------------------------------------------------
    def _not_run(self, g, c, reason):
        fid = "%s/%s" % (g.name, c.id)
        self.rec.result(id=fid, check=fid, group=g.name,
                        verdict=Verdict.NOT_RUN, detail=reason)

    def run_check(self, g, c, carried):
        fid = "%s/%s" % (g.name, c.id)
        if fid in carried:
            prev, rs = carried[fid]
            for r in rs:
                r2 = {k: v for k, v in r.items() if k not in ("type", "t")}
                r2["carried_from"] = prev
                self.rec.result(**r2)
            self.rec.event("check-end", check=fid, group=g.name, results=len(rs))
            return all(r["verdict"] == Verdict.PASS for r in rs)
        host = g.host
        if c.cls == "wallclock":
            # AGENTS.md "Parallel work on the shared machine", point 3 (user,
            # 2026-11-12): what else may be timing-sensitive is recorded and
            # the check runs. Only this run's own wall-clock checks on the
            # host are waited for (one simulator bench per set of ports).
            # Up to the host's slots of them run at once, each on its own bus
            # (wallclock_slots, bus_alloc; job B, 2026-11-16).
            taken = self._own_wallclock_acquire(host, c)
            if taken is None:
                self._not_run(g, c, "STOP: %s" % self.stop_text())
                return False
            others = self.others_on(host, counted=1)    # this check is in
            self.rec.event("wallclock-others", check=fid, host=host, **others)
        bus = None
        try:
            if c.cls == "wallclock":
                bus = self._bus_start(g, c, fid, host, taken)
                if bus is not None and bus.get("refused"):
                    self._not_run(g, c, bus["refused"])
                    return False
            return self._run_check_body(g, c, fid, host, bus=bus)
        finally:
            if bus is not None and bus.get("monitor") is not None:
                bus["monitor"].close()
            if c.cls == "wallclock":
                self._own_wallclock_release(host, taken)
            if self.supply is not None and g.needs_lock and \
                    fid in self.executed_checks:
                # DEVICES-SPEC K8 (2026-11-30): a check that turned the output
                # off and on itself, whatever its verdict, gets the boards
                # identified again before the next check (supply_run.after)
                self.supply.after(c, fid)

    def _run_check_body(self, g, c, fid, host, bus=None):
        self.executed_checks.add(fid)
        outdir = os.path.join(self.run_dir, g.name, c.id)
        os.makedirs(outdir)
        log_path = os.path.join(outdir, "check.log")
        cfg = self.host_cfg(host)
        alongside, why = False, None
        if c.cls == "build":
            o = self.others_on(host)
            alongside, why = o["wallclock"], o["why"]
        slice_ = self.placement_for(g, c)
        ctx = self.base_ctx()
        ctx.update(check_id=c.id, group=g.name, jobs=self.build_jobs(alongside))
        if bus is not None:
            ctx["bus_alloc"] = VB.format_alloc(bus["alloc"])
        if host == "local":
            ctx["outdir"] = outdir
        else:
            self._ship(g)
            work = self.remote_work(host)
            ctx.update(work=work, outdir="%s/out/%s/%s" % (work, g.name, c.id))
        try:
            argv = [fmt(a, ctx) for a in c.argv]
            c_env = {k: fmt(v, ctx) for k, v in c.env.items()}
            cwd = fmt(c.cwd, ctx) if c.cwd else None
        except MissingSetting as e:
            if not RULES["missing_setting"]:
                raise
            # this check alone: one missing setting (a build that failed,
            # so it set no build_<id>) must not hide the other checks' own
            # results by crashing the lane (ACCEPT-SPEC A12)
            detail = "not started: its command names %s" % e
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(detail + "\n")
            self.rec.result(
                id=fid, check=fid, group=g.name, verdict=Verdict.ERROR, detail=detail,
                log=os.path.relpath(log_path, self.run_dir).replace("\\", "/"))
            self.rec.event("check-end", check=fid, group=g.name, results=1)
            return False
        if c.python:
            py = cfg.get("python")
            if not py:
                raise SuiteError("hosts.%s.python is not set" % host)
            argv = list(py) + argv
        env = dict(cfg.get("env") or {})
        env.update(c_env)
        supply_env = (self.supply.env(outdir, c) if self.supply is not None
                      and g.needs_lock and host == "local" else None)
        if supply_env is not None:
            env[SR.ENV] = supply_env
        if bus is not None:
            env[VB.ALLOC_ENV] = VB.format_alloc(bus["alloc"])
            env[VB.TOKEN_ENV] = bus["token"]
        timeout_s = c.timeout_s if RULES["timeout"] else 10 ** 9
        stop_now = lambda: (self.stop_text() or "").lower().startswith("now")
        t0 = time.monotonic()
        if host == "local":
            if slice_:
                argv = procs.scope_argv(
                    self._placement_cmd("systemd_run", ["systemd-run"]),
                    slice_, argv)
                # systemd-run --user finds the user manager through these;
                # a check that starts from its own environment (base_env,
                # ACCEPT-SPEC A7) may not carry them, and the check sees
                # them too (a scope keeps systemd-run's environment)
                for k in USER_BUS_ENV:
                    if k in os.environ and k not in env and \
                            k not in (c.base_env or {}):
                        env[k] = os.environ[k]
            rc, to = procs.run_local(argv, cwd, env, timeout_s, log_path,
                                     stop_now,
                                     c.base_env if RULES["base_env"] else None)
        else:
            procs.run_remote(cfg["ssh"], ["mkdir", "-p", ctx["outdir"]],
                             None, None, 60, log_path)
            rc, to = procs.run_remote(
                cfg["ssh"], argv, cwd, env, timeout_s, log_path, stop_now,
                pidfile=ctx["outdir"] + "/.runner.pid")
            self._fetch(host, ctx["outdir"], outdir)
        dur = time.monotonic() - t0
        if g.cleanup:
            cl = [fmt(a, ctx) for a in g.cleanup]
            if host == "local":
                procs.run_local(cl, cwd, env, 300, log_path)
            else:
                procs.run_remote(cfg["ssh"], cl, cwd, env, 300, log_path)
        iso = None
        if bus is not None:
            # the isolation monitor's verdict on what the check's segments
            # carried while it ran (bus_alloc, isolation_void)
            iso = bus["monitor"].stop()
            self.rec.event("isolation", check=fid, slot=bus["slot"],
                           alloc=VB.format_alloc(bus["alloc"]), **iso)
        run = CheckRun(check=c, full_id=fid, rc=rc, timed_out=to,
                       log_path=log_path, outdir=outdir, duration_s=dur,
                       ctx=ctx)
        try:
            res = c.judge(run)
        except Exception as e:
            res = [Result(Verdict.ERROR, detail="judge raised %r" % (e,))]
        if isinstance(res, Result):
            res = [res]
        res = list(res or [])
        if not res and RULES["no_verdict"]:
            res = [Result(Verdict.ERROR, detail="no verdict from the judge")]
        if to:
            res = [r if r.verdict != Verdict.PASS else
                   Result(Verdict.ERROR, r.sub, r.figures,
                          "timed out after %.0f s (judge said PASS)" % timeout_s)
                   for r in res]
            res.append(Result(Verdict.ERROR, "timeout",
                              detail="timed out after %.0f s; tree killed"
                              % timeout_s))
        if self.supply is not None and g.needs_lock:
            # DEVICES-SPEC K8 (2026-11-30, 2026-12-05): an off run reads the
            # output at each check's end; a check that left it on cannot
            # PASS (ERROR, as the timeout rule; a FAIL stays FAIL)
            kind, text = self.supply.end_read(c, fid)
            if kind in ("on", "stop") and SR.RULES["end_not_pass"]:
                res = [r if r.verdict != Verdict.PASS else
                       Result(Verdict.ERROR, r.sub, r.figures,
                              "%s (judge said PASS: %s)" % (text, r.detail))
                       for r in res]
                res.append(Result(Verdict.ERROR, "supply-end", detail=text))
            if kind == "stop" and SR.RULES["end_stops"]:
                self.bench_stopped = text
                self.out(text)
        refusal = SR.check_refusal(outdir) if supply_env is not None else None
        if self.suite.redact and c.outputs:
            paths = [os.path.join(outdir, o) for o in c.outputs]
            if not RULES["redact_scope"]:
                paths = [os.path.join(outdir, p) for p in os.listdir(outdir)]
            self.suite.redact([p for p in paths if os.path.isfile(p)])
        all_pass = True
        for r in res:
            v = r.verdict
            if v not in Verdict.JUDGE:
                r = Result(Verdict.ERROR, r.sub, r.figures,
                           "judge returned verdict %r" % (v,))
                v = r.verdict
            rid = fid + ("/" + r.sub if r.sub else "")
            extra = {}
            if RULES["known_fail"] and rid in self.kf:
                extra["known_fail"] = self.kf[rid]
                if v == Verdict.FAIL:
                    v = Verdict.KNOWN_FAIL
                elif v == Verdict.PASS:
                    extra["known_fail_passed"] = True
            detail = r.detail
            if iso and iso["void"] and RULES["isolation_void"]:
                extra["judged"] = v
                detail = "isolation: %s; judged %s: %s" % (iso["void"], v, r.detail)
                v = Verdict.VOID
            if refusal:
                # the supply refused the check's own step (supply_run): the
                # check did not run as written, so NOT-RUN, never a FAIL
                extra["judged"] = v
                detail = "supply refused in the check: %s; judged %s: %s" % (
                    refusal, v, detail)
                v = Verdict.NOT_RUN
            if v != Verdict.PASS:
                all_pass = False
            self.rec.result(
                id=rid, check=fid, group=g.name, verdict=v, detail=detail,
                figures={k: vars(f) for k, f in r.figures.items()},
                tolerances={k: vars(t) for k, t in c.tolerances.items()},
                rc=rc, duration_s=round(dur, 1), slice=slice_,
                alongside_wallclock=alongside, alongside_reason=why,
                log=os.path.relpath(log_path, self.run_dir).replace("\\", "/"),
                **extra)
        # Written once every result of the check is: --resume carries a check
        # only with it (a kill between two results leaves none).
        self.rec.event("check-end", check=fid, group=g.name, results=len(res))
        return all_pass

    # ---- the bench supply (supply_run.py, DEVICES-SPEC K8) -----------------
    def supply_start(self):
        """At the bench lane's start, after the take and canmain's
        bring-down, before the start hooks. A failure stops the bench: the
        hooks, the start pass and every bench group do not run."""
        if self.supply is None or self.bench_stopped:
            return
        why = self.supply.start()
        if not why:
            why = self.supply.case_on_limits(
                [("%s/%s" % (g.name, c.id), c) for g in self.suite.groups
                 if g.needs_lock for c in g.checks])
        if why and SR.RULES["start_stops"]:
            self.bench_stopped = why
            self.out(why)

    def supply_entry(self, g, c):
        """Before a bench check (Check.supply). True to run it; False when
        it is recorded NOT-RUN here (a mismatch, or the bench stopped)."""
        kind, text = self.supply.entry(c, "%s/%s" % (g.name, c.id))
        if kind in ("ok",):
            return True
        if kind == "stop" and not SR.RULES["entry_stops"]:
            return True
        if kind == "stop":
            self.bench_stopped = text
            self.out(text)
            self._not_run(g, c, text)
            return False
        if kind == "not-run":
            self.out("%s/%s: %s" % (g.name, c.id, text))
        if not self.supply_plan.off or kind == "identify":
            # an off run: after a CaseOn check, or a check that left the
            # output on (DEVICES-SPEC K8, 2026-12-05)
            # a cycle may have reset a board: identify again every board the
            # remaining checks use, as at a resume
            logdir = os.path.join(self.run_dir, "_bench", g.name, "supply")
            os.makedirs(logdir, exist_ok=True)
            for board, name in self._expected_images().items():
                ok, why = self.ensure_image(name, logdir)
                self.rec.event("supply-identify", check="%s/%s" % (g.name, c.id),
                               board=board, ok=ok, reason=why)
                if not ok:
                    self.bench_stopped = "supply: after the %s at %s/%s, %s" \
                        % ("cycle" if kind != "identify" else
                           "output was on (%s)" % text, g.name, c.id, why)
                    self._not_run(g, c, self.bench_stopped)
                    return False
        if kind == "not-run":
            self._not_run(g, c, text)
            return False
        return True

    # ---- groups and lanes -----------------------------------------------
    def run_group(self, g, items, carried):
        t0 = time.monotonic()
        started = stamp()
        status = "ran"
        n_before = len(self.rec.results)
        logdir = os.path.join(self.run_dir, "_bench", g.name)

        def skip_all(reason):
            for c in items:
                self._not_run(g, c, reason)
            return "not run: %s" % reason

        try:
            waits = [d for d in g.after if d in self.group_done] \
                if RULES["after"] else []
            for d in waits:
                if not self.group_done[d].is_set():
                    self.rec.event("waiting", group=g.name, after=d)
                while not self.group_done[d].wait(2.0):
                    if self.stop_text() is not None:
                        break
            if self.lock_lost:
                status = skip_all(self.lock_lost)
                return
            if self.stop_text() is not None and waits:
                status = skip_all("STOP while waiting for %s" % ", ".join(waits))
                return
            if g.after_must_pass and waits:
                ok_v = (Verdict.PASS, Verdict.KNOWN_FAIL, Verdict.NOT_APPLICABLE)
                bad = [r["id"] for r in self.rec.results
                       if r["group"] in waits and r["verdict"] not in ok_v]
                if bad:
                    status = skip_all("after %s: %d result(s) not PASS (%s)" % (
                        ", ".join(waits), len(bad), ", ".join(bad[:3])))
                    return
            if g.needs_lock:
                self.current_group = g.name
                if self.bench_stopped:
                    status = skip_all("bench stopped (%s)" % self.bench_stopped)
                    return
                lost = self.case_gate()
                if lost:
                    status = skip_all(lost)
                    return
                if self.bench_stopped:          # a resume's start hook
                    status = skip_all("bench stopped (%s)" % self.bench_stopped)
                    return
            # K8: the output on, read back, before any board is identified.
            # The group's first check that runs gets its supply entry here,
            # before the group's image identify; the loop below skips it.
            first, first_ok = None, True
            if g.needs_lock and self.supply is not None and \
                    SR.RULES["entry_first"]:
                first = next((c for c in items
                              if not (c.skip and RULES["skip"])
                              and "%s/%s" % (g.name, c.id) not in carried),
                             None)
                if first is not None:
                    first_ok = self.supply_entry(g, first)
                    if self.bench_stopped:
                        status = "bench stopped (%s)" % self.bench_stopped
                        for c in items:
                            if c is not first:
                                self._not_run(g, c, status)
                        return
            for name in g.image_list:
                os.makedirs(logdir, exist_ok=True)
                ok, why = self.ensure_image(name, logdir)
                self.rec.event("image", group=g.name, ok=ok, reason=why)
                if not ok:
                    status = skip_all(why)
                    return
            bad = self.place_group(g, items)
            if bad:
                # a placement that did not take fails the group's setup; its
                # checks do not run somewhere else unnoticed
                pid = "%s/placement" % g.name
                self.rec.result(id=pid, check=pid, group=g.name,
                                verdict=Verdict.FAIL,
                                detail="placement did not take: %s" % bad)
                status = skip_all("placement did not take: %s" % bad)
                return
            gate_reason = None
            side, side_err, side_sem = [], [], None

            def run_side(c):
                try:
                    self.run_check(g, c, carried)
                except BaseException as e:          # raised in the lane, below
                    side_err.append(e)
                finally:
                    side_sem.release()

            def join_side():
                for t in side:
                    t.join()
                del side[:]
                if side_err:
                    raise side_err[0]
            for c in items:
                if c.skip and RULES["skip"]:
                    self._not_run(g, c, "skipped: %s" % c.skip)
                    continue
                if c is first and not first_ok:
                    continue        # NOT-RUN at its entry, before the identify
                if gate_reason:
                    self._not_run(g, c, gate_reason)
                    continue
                if self.lock_lost:
                    status = self.lock_lost
                    self._not_run(g, c, self.lock_lost)
                    continue
                st = self.stop_text()
                if st is not None:
                    status = "stopped (%s)" % st
                    self._not_run(g, c, "STOP: %s" % st)
                    continue
                if g.needs_lock and RULES["lock_each_case"]:
                    lost = self.case_gate()
                    if lost:
                        status = lost
                        self._not_run(g, c, lost)
                        continue
                    if self.bench_stopped:      # a resume's start hook
                        status = "bench stopped (%s)" % self.bench_stopped
                        self._not_run(g, c, status)
                        continue
                    st = self.stop_text()       # a pause STOP ended
                    if st is not None:
                        status = "stopped (%s)" % st
                        self._not_run(g, c, "STOP: %s" % st)
                        continue
                else:
                    self.wait_pause()
                if g.needs_lock and self.supply is not None and \
                        c is not first and \
                        "%s/%s" % (g.name, c.id) not in carried:
                    if not self.supply_entry(g, c):
                        status = "bench stopped (%s)" % self.bench_stopped \
                            if self.bench_stopped else status
                        continue
                if self._side_by_side(g, c):
                    # this group's consecutive slotted checks run side by
                    # side, up to the host's slots (slot_concurrency); the
                    # next one starts when a place is free, after the same
                    # gates as above
                    if side_sem is None:
                        side_sem = threading.BoundedSemaphore(self.slots(g.host))
                    got = False
                    while not got:
                        got = side_sem.acquire(timeout=2.0)
                        if not got and self.stop_text() is not None:
                            break
                    if not got:
                        st = self.stop_text()
                        status = "stopped (%s)" % st
                        self._not_run(g, c, "STOP: %s" % st)
                        continue
                    t = threading.Thread(target=run_side, args=(c,), daemon=True)
                    t.start()
                    side.append(t)
                    continue
                join_side()
                passed = self.run_check(g, c, carried)
                if c.gate and not passed and RULES["gate"]:
                    gate_reason = "gate %s/%s did not PASS" % (g.name, c.id)
            join_side()
            if g.needs_lock and self.supply is not None and \
                    not self.bench_stopped and not self.lock_lost:
                # a "cycles" check may have left the output off (a timeout
                # in its cut): the boards get power before they are read
                why = self.supply.powered("group %s" % g.name)
                if why:
                    self.bench_stopped = why
                    self.out(why)
                    status = "bench stopped (%s)" % why
            changed = []
            for name in g.image_list:
                im = self.suite.images[name]
                if self.board_image.get(im.board) != name:
                    continue
                got = self.identify(im, logdir)
                if got != im.expect:
                    self.board_image[im.board] = None
                    changed.append((im, got))
            if changed and RULES["identify_after"]:
                why = "; ".join("%s read %s after the group, expected %s" % (
                    im.board, got, im.expect) for im, got in changed)
                status = "VOID: " + why
                for r in self.rec.results[n_before:]:
                    if r["group"] == g.name and not r.get("carried_from") \
                            and r["verdict"] != Verdict.NOT_RUN:
                        r["judged"] = r["verdict"]
                        r["verdict"] = Verdict.VOID
                        r["detail"] = "%s; judged %s: %s" % (
                            why, r["judged"], r.get("detail", ""))
                        self.rec.amend(r)
                self.rec.event("void-group", group=g.name, reason=why)
            # Written last: every result and amend of the group precedes it, so
            # --resume knows the group finished (identify-after included).
            self.rec.event("group-end", group=g.name, status=status)
        finally:
            self.groups_out.append(dict(
                name=g.name, lane=g.lane, host=g.host, needs_lock=g.needs_lock,
                image=g.image, started=started, ended=stamp(),
                wall_s=round(time.monotonic() - t0, 1), status=status,
                checks=len(items)))
            if g.name in self.group_done:
                self.group_done[g.name].set()

    # ---- the end pass (user, 2026-11-11: no restore) ----------------------
    def _end_boards(self, work):
        """{board: an image name the run has for it} for every board the
        lane uses or touched, in lane order: the image the run believes the
        board is on, else the first one the lane needs there."""
        first = self._first_images(work)
        boards = list(first) + sorted(self.board_touched - set(first))
        out = {}
        for board in boards:
            name = self.board_image.get(board) or first.get(board)
            if name is None:
                name = next((n for n, im in sorted(self.suite.images.items())
                             if im.board == board), None)
            if name is not None:
                out[board] = name
        return out

    def _image_read(self, board, read):
        """The image of `board` whose expect is `read`: the one the run
        believes the board is on first, else the first such image by name;
        None if no image of the board reads so."""
        cur = self.board_image.get(board)
        if cur and self.suite.images[cur].expect == read:
            return cur
        return next((n for n, im in sorted(self.suite.images.items())
                     if im.board == board and im.expect == read), None)

    def _idle_line(self, board, image, why):
        line = "LEFT ON IDLE-UNSAFE IMAGE: %s on %s, %s" % (board, image, why)
        self.idle_lines.append(line)
        self.rec.event("idle-unsafe-left", board=board, image=image, why=why)
        return line

    def idle_left(self):
        """The LEFT ON IDLE-UNSAFE IMAGE lines that open the release note,
        board_state.txt, index.txt and the record."""
        return list(self.idle_lines) if RULES["idle_unsafe_line"] else []

    def end_pass(self, work):
        """After the last case, before the end hooks, however the run ended
        (section 6, user 2026-11-11). No board is restored. Every board the
        run has an image for is identified (end_identify), so the release
        carries what it was left on. A board on an image marked
        idle_safe=False, or one an identify could not place whose last image
        in this run was marked, is loaded with its board's idle-safe image
        through ensure_image, identified before and after (idle_safe_end);
        a board left on a marked image, or not shown off it, gets a LEFT ON
        IDLE-UNSAFE IMAGE line (idle_unsafe_line). The board a resume could
        not put back is left untouched (resume_stop_kept). After a LOCK LOST
        nothing touches a board. A run that never identified or flashed a board (a
        start hook stopped the bench before the start pass) has no last
        case and loaded nothing: it leaves the boards unread here too."""
        boards = self._end_boards(work)
        if not boards or not (self.board_read or self.board_touched):
            return
        last = dict(self.board_last)        # the last image confirmed on each
        if not self.lock_lost:
            ok, h = self.lock_ours()
            if not ok:
                self.lost("at the end pass, not held by %s: %s"
                          % (self.suite.role, h))
        if self.lock_lost:
            for board, name in boards.items():
                im = self.suite.images.get(last.get(board) or "")
                if im is not None and not im.idle_safe:
                    self._idle_line(board, im.name, "not loaded: %s"
                                    % self.lock_lost)
            return
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "end")
        os.makedirs(logdir, exist_ok=True)
        statuses = []
        # the board a resume could not put back stays as found for the
        # investigation (section 6's stop bullet): no identify, no load; the
        # release carries the identity read at the resume (resume_stop_kept)
        kept = (self.resume_stopped_board
                if self.resume_stopped and RULES["resume_stop_kept"] else None)
        for board, name in boards.items():
            if not RULES["end_identify"]:
                continue
            if board == kept:
                statuses.append("%s: left as found for the investigation (%s)"
                                % (board, self.resume_stopped))
                continue
            got = self.identify(self.suite.images[name], logdir)
            on = self._image_read(board, got)
            self.board_image[board] = on
            statuses.append("%s read %s (%s)" % (board, read_text(got),
                                                 on or "no image of this suite"))
        for board, name in boards.items():
            if board == kept:
                got = self.board_read.get(board)
                on = None if got == IDENTIFY_ERROR else self._image_read(board, got)
                im = self.suite.images.get(on or "") or (
                    None if on else self.suite.images.get(
                        self.resume_stopped_image or ""))
                if im is not None and not im.idle_safe:
                    self._idle_line(board, im.name, "not loaded, left as found "
                                    "for the investigation (%s)"
                                    % self.resume_stopped)
                continue
            on = self.board_image.get(board)
            got = self.board_read.get(board)
            marked = self.suite.images.get(on or "")
            if marked is None and got != IDENTIFY_ERROR:
                # identify recognised nothing (or did not run): go by what
                # the run last put there
                marked = self.suite.images.get(last.get(board) or "")
            if got == IDENTIFY_ERROR and on is None:
                prev = self.suite.images.get(last.get(board) or "")
                if prev is not None and not prev.idle_safe:
                    self._idle_line(board, prev.name, "identify failed after "
                                    "the last case: not loaded (no flash on "
                                    "an unknown state)")
                continue
            if marked is None or marked.idle_safe:
                continue
            idle = self.suite.idle_safe_images.get(board)
            if not RULES["idle_safe_end"] or idle not in self.suite.images:
                # (validate() refuses a marked image with no idle-safe one)
                self._idle_line(board, marked.name, "not loaded" if idle else
                                "no idle-safe image for the board")
                continue
            if board in self.no_more_flash:
                why = "no further flash allowed (%s)" % self.no_flash_why.get(
                    board, "its auto-reset check failed")
                statuses.append("%s: IDLE-SAFE LOAD NOT RUN, %s" % (board, why))
                self._idle_line(board, marked.name, why)
                continue
            self.failed_images.discard(idle)
            good, why = self.ensure_image(idle, logdir)
            statuses.append(("%s: idle-safe load: " % board if good else
                             "%s: IDLE-SAFE LOAD FAILED: " % board) + why)
            if not good:
                self._idle_line(board, marked.name, "loading the idle-safe "
                                "image %s failed: %s" % (idle, why))
        status = "; ".join(statuses)
        self.rec.event("end-pass", status=status,
                       identities={b: self.board_read.get(b) for b in boards})
        self.groups_out.append(dict(
            name="end-pass", lane="bench", host="local", needs_lock=True,
            image=[self.board_image.get(b) for b in boards], started=started,
            ended=stamp(), wall_s=round(time.monotonic() - t0, 1),
            status=status, checks=0))

    # ---- board hooks ----------------------------------------------------
    def _first_images(self, work):
        """{board: the first image the lane needs on it}, in lane order."""
        first = {}
        for g, _items in work:
            for name in g.image_list:
                first.setdefault(self.suite.images[name].board, name)
        return first

    def _record_hook(self, which, board, image, out):
        self.hook_out[which][board] = out
        self.hook_ts[(which, board)] = stamp()
        self.rec.event(which.replace("_", "-"), board=board,
                       image=image.name if image else None, result=out)
        return out

    def _call_hook(self, which, board, image, logdir, record=True):
        """One board hook; anything but {"ok": bool, ...} is a failure.
        record=False (a pause's or resume's hooks): returned, and kept out
        of the run's start and end hook results."""
        try:
            out = getattr(self.suite, which)(board, image, self.base_ctx(),
                                             logdir)
            if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
                out = dict(ok=False, detail="%s returned %r, not a dict with "
                           "ok" % (which, out))
        except Exception as e:
            out = dict(ok=False, detail="%s raised %r" % (which, e))
        out = dict(out)
        out["detail"] = str(out.get("detail", ""))
        if not record:
            out["t"] = stamp()
            return out
        return self._record_hook(which, board, image, out)

    def start_hooks(self, work):
        """Suite.on_start for every board the lane uses, before the start
        pass identifies or flashes anything; a failure stops the bench."""
        if self.suite.on_start is None or not RULES["board_hooks"]:
            return
        first = self._first_images(work)
        if not first:
            return
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "on_start")
        os.makedirs(logdir, exist_ok=True)
        statuses = []
        for board, name in first.items():
            if self.bench_stopped:
                statuses.append("%s: not run, bench stopped (%s)"
                                % (board, self.bench_stopped))
                continue
            out = self._call_hook("on_start", board, self.suite.images[name],
                                  logdir)
            statuses.append("%s: %s%s" % (board, "" if out["ok"] else
                                          "START HOOK FAILED: ", out["detail"]))
            if not out["ok"] and RULES["start_hook_stops"]:
                self.bench_stopped = "on_start for %s failed: %s" % (
                    board, out["detail"])
        status = "; ".join(statuses)
        self.groups_out.append(dict(
            name="on-start", lane="bench", host="local", needs_lock=True,
            image=list(first.values()), started=started, ended=stamp(),
            wall_s=round(time.monotonic() - t0, 1), status=status, checks=0))

    def end_hooks(self, work):
        """Suite.on_end for every board the lane used, after the end pass,
        however the run ended; not while another role holds the lock."""
        if self.suite.on_end is None or not RULES["board_hooks"]:
            return
        boards = list(self._first_images(work))
        boards += sorted(self.board_touched - set(boards))
        if not boards:
            return
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "on_end")
        os.makedirs(logdir, exist_ok=True)
        if not self.lock_lost:
            ok, h = self.lock_ours()
            if not ok:
                self.lost("at the end hooks, not held by %s: %s"
                          % (self.suite.role, h))
        ok, h = (False, self.lock_lost) if self.lock_lost else (True, None)
        statuses = []
        for board in boards:
            name = self.board_image.get(board)
            image = self.suite.images.get(name) if name else None
            if not ok:
                out = self._record_hook("on_end", board, image, dict(
                    ok=False, detail="not run: the lock is not ours (%s)" % h))
            else:
                out = self._call_hook("on_end", board, image, logdir)
            statuses.append("%s: %s%s" % (board, "" if out["ok"] else
                                          "END HOOK FAILED: ", out["detail"]))
        self.groups_out.append(dict(
            name="on-end", lane="bench", host="local", needs_lock=True,
            image=[self.board_image.get(b) for b in boards], started=started,
            ended=stamp(), wall_s=round(time.monotonic() - t0, 1),
            status="; ".join(statuses), checks=0))

    def release_lines(self):
        """One "RELEASE NOT CONFIRMED" line per board whose on_end failed."""
        return ["RELEASE NOT CONFIRMED: %s: %s" % (board, out["detail"])
                for board, out in sorted(self.hook_out["on_end"].items())
                if not out.get("ok")]

    def start_boot_check(self, work, at=None):
        """shared/boards SPEC B11: before the start pass identifies or
        flashes anything (and so before the first check), each board the
        lane uses has its bootloader checked (flash.boot_check), even when
        its app already matches: 0x0 read over the length of the board's
        bootloader.bin and compared; on a mismatch the mismatch and the
        SHA-256 found recorded, the board's bootloader written (B10) and
        read back. A board is read through the first esptool image the
        lane needs on it (its params' board, chip and device). A board
        with no esptool image in the run is not checked, and says so. A
        check that fails (the bytes still differ, 0x0 not read or not
        written, a refusal) stops the bench; an auto-reset check that
        fails forbids any further flash of that board, as in a flash.

        at: None at the run's start; "resume <n>" at the n-th resume
        (B11, user 2026-12-13, Q86), where `work` is what remains: the
        same check and stop rule, its results in boot_resume_checks, its
        files in _bench/bootcheck/resume<n>/, and each line ending
        "(at resume <n>)". Returns the lines it added."""
        if not RULES["boot_check"]:
            return []
        boards = list(self._first_images(work))
        if not boards:
            return []
        added = []
        esp = {}
        for g, _items in work:
            for name in g.image_list:
                im = self.suite.images[name]
                if im.flasher == "esptool":
                    esp.setdefault(im.board, name)
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "bootcheck")
        if at:
            logdir = os.path.join(logdir, at.replace(" ", ""))
        os.makedirs(logdir, exist_ok=True)
        for n, board in enumerate(boards):
            if n and not RULES["boot_every_board"]:
                break
            name = esp.get(board)
            if self.bench_stopped:
                res = dict(ok=None, detail="not checked: bench stopped (%s)"
                           % self.bench_stopped)
            elif name is None:
                res = dict(ok=None, detail=(
                    "not checked: the run has no esptool image on %s, so no "
                    "shared/boards board and USB device to read it by"
                    % board))
            else:
                params = fmt_any(self.suite.images[name].params,
                                 self.base_ctx())
                try:
                    res = flashmod.boot_check(board, params, self.settings,
                                              logdir)
                except Exception as e:
                    res = dict(ok=False, phase="crash", detail=(
                        "%s: the bootloader check raised %r" % (board, e)))
                res["image"] = name
                if res.get("written"):
                    self.board_touched.add(board)
                if res.get("recoverable") is False and RULES["flash_gate"]:
                    self.no_more_flash.add(board)
                    self.no_flash_why.setdefault(board, res.get("detail"))
            if at:
                self.boot_resume_checks.append(dict(at=at, bench_board=board,
                                                    result=res))
                self.rec.event("boot-check", bench_board=board, result=res,
                               at=at)
            else:
                self.boot_checks[board] = res
                self.rec.event("boot-check", bench_board=board, result=res)
            if res["ok"] is None:
                line = "BOOTLOADER NOT CHECKED: %s: %s" % (board, res["detail"])
            elif not res["ok"]:
                line = "BOOTLOADER CHECK FAILED: %s" % res["detail"]
            elif res.get("mismatch"):
                line = res["detail"]
            else:
                line = "bootloader: %s" % res["detail"]
            if at:
                line = "%s (at %s)" % (line, at)
            self.boot_lines.append(line)
            added.append(line)
            self.out(line)
            if res["ok"] is False and RULES["boot_stops"] and \
                    not self.bench_stopped:
                self.bench_stopped = "bootloader check (shared/boards B11)%s" \
                    ": %s" % (" at %s" % at if at else "", res["detail"])
        self.groups_out.append(dict(
            name="bootloader-check" + ("-%s" % at.replace(" ", "")
                                       if at else ""),
            lane="bench", host="local",
            needs_lock=True, image=[esp.get(b) for b in boards],
            started=started, ended=stamp(),
            wall_s=round(time.monotonic() - t0, 1),
            status="; ".join(added), checks=0))
        return added

    def start_identify(self, work):
        """Identify every board the lane uses against the first image the
        run needs on it, before the first group; flash it if it reads
        anything else (ensure_image). A failure is handled as any flash
        failure (the flash gate, on_flash_failure)."""
        first = self._first_images(work)
        if not first:
            return
        t0 = time.monotonic()
        started = stamp()
        logdir = os.path.join(self.run_dir, "_bench", "start")
        os.makedirs(logdir, exist_ok=True)
        statuses = []
        for board, name in first.items():
            if self.bench_stopped:
                statuses.append("%s: not flashed, bench stopped (%s)"
                                % (board, self.bench_stopped))
                continue
            ok, why = self.ensure_image(name, logdir)
            statuses.append(("" if ok else "START FAILED: ") + why)
        status = "; ".join(statuses)
        self.rec.event("start-identify", status=status)
        self.groups_out.append(dict(
            name="start-identify", lane="bench", host="local", needs_lock=True,
            image=list(first.values()), started=started, ended=stamp(),
            wall_s=round(time.monotonic() - t0, 1), status=status, checks=0))

    def _lane(self, lane, work, carried):
        try:
            self._lane_body(lane, work, carried)
        finally:
            if lane == "bench":
                try:
                    self.end_pass(work)
                except Exception as e:
                    self.rec.event("end-pass-crash", error=repr(e),
                                   tb=traceback.format_exc()[-2000:])
                    for board, name in self._end_boards(work).items():
                        im = self.suite.images.get(
                            self.board_image.get(board) or "")
                        if im is not None and not im.idle_safe:
                            self._idle_line(board, im.name, "the end pass "
                                            "crashed: %r" % (e,))
                try:
                    self.end_hooks(work)
                except Exception as e:
                    self.rec.event("end-hooks-crash", error=repr(e),
                                   tb=traceback.format_exc()[-2000:])
                    boards = list(self._first_images(work))
                    if RULES["end_crash_boards"]:
                        boards += sorted(self.board_touched - set(boards))
                    for board in boards:
                        if board not in self.hook_out["on_end"]:
                            self._record_hook("on_end", board, None, dict(
                                ok=False, detail="end hooks crashed: %r" % (e,)))
                if self.supply is not None:
                    # K8: off at the run's end, read back, after the hooks
                    # that may still need power and before the release; not
                    # after a lost lock (K8a acts). K9's copy in every case.
                    try:
                        if not self.lock_lost or not SR.RULES["lost_skip"]:
                            self.supply.end()
                    except Exception as e:
                        self.supply.end_line = "SUPPLY NOT OFF: the end call " \
                            "crashed: %r" % (e,)
                        self.rec.event("supply-end-crash", error=repr(e),
                                       tb=traceback.format_exc()[-2000:])
                    try:
                        self.supply.copy_journal(self.run_dir)
                    except Exception as e:
                        self.rec.event("supply-journal-crash", error=repr(e))
                try:
                    self.release_end()
                except Exception as e:
                    self.lock_release = dict(ok=False, error="the release "
                                             "crashed: %r" % (e,), boards=None)
                    self.rec.event("lock-release-crash", error=repr(e),
                                   tb=traceback.format_exc()[-2000:])

    def _lane_body(self, lane, work, carried):
        try:
            if lane == "bench":
                self.bench_work = work
                self.supply_start()
                self.start_hooks(work)
                self.start_boot_check(work)
            if lane == "bench" and RULES["start_identify"]:
                self.start_identify(work)
            for g, items in work:
                self.run_group(g, items, carried)
        except Exception as e:
            self.rec.event("lane-crash", lane=lane, error=repr(e),
                           tb=traceback.format_exc()[-2000:])
            for g, _ in work:
                if g.name in self.group_done:
                    self.group_done[g.name].set()
            done = {r["check"] for r in self.rec.results}
            for g, items in work:
                for c in items:
                    fid = "%s/%s" % (g.name, c.id)
                    if fid not in done:
                        self.rec.result(id=fid, check=fid, group=g.name,
                                        verdict=Verdict.ERROR,
                                        detail="lane %s crashed: %r" % (lane, e))

    # ---- the precondition ---------------------------------------------
    def requirement_met(self):
        """Suite.requires names a suite (e.g. the emulated one). Met when
        the newest finished run of it under runs_root (or the one run
        settings.requires_run[<that suite>] names, wherever it is) is on the
        same code as
        this run, and its results match the reference run named in
        settings.references[<that suite>] (no differences by compare); with
        no reference yet (the first baseline), when none of its results is
        FAIL, ERROR or VOID and no known FAIL passed."""
        need = self.suite.requires
        code = self._code()
        ident = _code_ident(code)
        if ident is None:
            return False, ("this run's code is not identifiable (%s): a dirty "
                           "tree has no code identity" % code)
        cands = []
        named = ((self.settings.get("requires_run") or {}).get(need)
                 if RULES["requires_run"] else None)
        if named:
            # the one run the settings name for this suite, wherever it is
            # (ACCEPT-SPEC A17: an earlier acceptance record's run, read in
            # place); runs_root is not looked at
            rec_path = os.path.join(named, "record.json")
            try:
                with open(rec_path, encoding="utf-8") as f:
                    r = json.load(f)
            except (OSError, ValueError) as e:
                return False, ("the run requires_run names for %s (%s) has no "
                               "readable record.json: %r" % (need, named, e))
            if r.get("suite") != need:
                return False, ("the run requires_run names for %s (%s) is a run "
                               "of %s" % (need, named, r.get("suite")))
            cands.append((r.get("ended", ""), rec_path, r))
        for rec_path in [] if named else glob.glob(
                os.path.join(self.runs_root, "*", "record.json")):
            try:
                with open(rec_path, encoding="utf-8") as f:
                    r = json.load(f)
            except (OSError, ValueError):
                continue
            if r.get("suite") == need:
                cands.append((r.get("ended", ""), rec_path, r))
        if not cands:
            return False, "no finished run of %s under %s" % (need, self.runs_root)
        cands.sort()
        _ended, path, r = cands[-1]
        rid, bridged = self._record_ident(r.get("code") or {}, code)
        if rid != ident:
            return False, ("the newest %s run (%s) is on other code: %s, not "
                           "%s%s" % (need, r.get("run_id"), rid, ident, bridged))
        self.requires_note = "%s on %s%s" % (r.get("run_id"), ident, bridged)
        if RULES["requires_whole"]:
            sel = r.get("selection") or {}
            if RULES["subset_not_whole"] and (
                    r.get("subset") or sel.get("groups") or sel.get("checks")):
                return False, ("the newest %s run (%s) was a partial, subset "
                               "run (subset %s, --group %s --check %s, %s "
                               "case(s)): the whole suite must have run"
                               % (need, r.get("run_id"), r.get("subset"),
                                  sel.get("groups"), sel.get("checks"),
                                  len(r.get("subset_cases") or [])))
            nr = [x["id"] for x in r["results"]
                  if x["verdict"] == Verdict.NOT_RUN
                  and not str(x.get("detail", "")).startswith("skipped: ")]
            if nr:
                return False, ("the newest %s run (%s) has %d check(s) NOT-RUN "
                               "that are not declared skips (%s)"
                               % (need, r.get("run_id"), len(nr),
                                  ", ".join(nr[:3])))
        ref = (self.settings.get("references") or {}).get(need)
        if ref:
            with open(os.path.join(ref, "record.json"), encoding="utf-8") as f:
                diffs = compare(json.load(f), r)
            if diffs:
                return False, ("the newest %s run (%s) differs from its "
                               "reference: %s" % (need, r.get("run_id"),
                                                  "; ".join(diffs[:3])))
            return True, "%s matched its reference" % self.requires_note
        bad = [x["id"] for x in r["results"]
               if x["verdict"] in (Verdict.FAIL, Verdict.ERROR, Verdict.VOID)
               or x.get("known_fail_passed")]
        if bad:
            return False, ("the newest %s run (%s) has %d result(s) FAIL, ERROR "
                           "or VOID (%s) and there is no reference to compare "
                           "with" % (need, r.get("run_id"), len(bad),
                                     ", ".join(bad[:3])))
        return True, "%s is clean (no reference yet)" % self.requires_note

    def resume_matches(self):
        """--resume carries verdicts, so the run it carries them from must be
        of this suite and on this code, as its start event records them."""
        start = next((e for e in load_progress(self.resume)
                      if e.get("type") == "event" and e.get("kind") == "start"),
                     None)
        if not start or "suite" not in start or "code" not in start:
            return False, ("%s records no suite and code at its start (a run "
                           "from before resume checked them)" % self.resume)
        if start["suite"] != self.suite.name:
            return False, ("%s is a run of %s, not %s"
                           % (self.resume, start["suite"], self.suite.name))
        now = dict(self._code())
        now.setdefault("code_hash", None)
        then = dict(start["code"])
        if now.get("product_digest") and not then.get("product_digest"):
            rid, _b = self._record_ident(then, now)
            if rid and rid.startswith("product:"):
                then["product_digest"] = rid[len("product:"):]
        if not _same_code(then, now):
            return False, ("%s ran on other code: %s, not %s"
                           % (self.resume, _code_ident(then)
                              or then, _code_ident(now) or now))
        return True, ""

    def _record_ident(self, rcode, now):
        """(identity of a recorded run's code, note). A record with no
        product digest, when this run has one, gets the digest of its
        commit's tree from git (bridge), if that tree was clean."""
        rid = _code_ident(rcode)
        if (not RULES["digest_bridge"] or rcode.get("product_digest")
                or not now.get("product_digest") or not now.get("repo")):
            return rid, ""
        commit = rcode.get("commit")
        if not commit or rcode.get("dirty") is not False:
            return rid, " (no bridge: the record's tree was not clean)"
        try:
            d = self._digest_at(now["repo"], commit)
        except Exception as e:
            return rid, " (no bridge: %r)" % (e,)
        return "product:%s" % d, (" (product digest bridged from commit %s)"
                                  % commit[:12])

    def _digest_at(self, repo, commit):
        """The product digest of the tree at `commit`, read from git
        objects (git archive), never from a working tree."""
        if commit in self._bridged:
            return self._bridged[commit]
        import io
        import tarfile
        import tempfile
        tar = subprocess.run(["git", "-C", repo, "archive", commit],
                             capture_output=True, check=True).stdout
        # A folder of this call's own, removed after: two runners digesting
        # the same commit at once never share one (before 2026-10-24 every
        # call wiped and refilled <temp>/vtrux-bench/digest/<commit>).
        base = DIGEST_ROOT or digest_root(repo)
        os.makedirs(base, exist_ok=True)
        work = tempfile.mkdtemp(prefix=commit[:12] + "_", dir=base)
        try:
            with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
                tf.extractall(work, filter="data")
            d = product_digest(work, self.suite.product_files(work))
        finally:
            remove_tree(work)
        self._bridged[commit] = d
        return d

    def _code(self):
        if not self.suite.code_info:
            return {}
        try:
            code = dict(self.suite.code_info(self.base_ctx() if hasattr(
                self, "run_dir") else {}))
        except Exception as e:
            return {"error": repr(e)}
        return self._with_digest(code)

    def _with_digest(self, code):
        """Adds product_digest (and the file count) when the suite gives
        product_files and its code_info gives the repo root."""
        if (RULES["product_digest"] and self.suite.product_files
                and code.get("repo")):
            try:
                files = self.suite.product_files(code["repo"])
                code["product_digest"] = product_digest(code["repo"], files)
                code["product_files"] = len(set(files))
            except Exception as e:
                code["product_digest_error"] = repr(e)
        return code

    # ---- the run --------------------------------------------------------
    def plan_lines(self):
        lines = []
        lanes = {}
        for g, items in self.selected():
            lanes.setdefault(g.lane, []).append((g, items))
        for lane, work in lanes.items():
            lines.append("lane %s:" % lane)
            for g, items in work:
                lines.append("  group %s  host=%s bench=%s image=%s" % (
                    g.name, g.host, "yes" if g.needs_lock else "no",
                    ",".join(g.image_list) or "-"))
                for c in items:
                    lines.append("    %-9s %s/%s  %s%s" % (
                        c.cls, g.name, c.id, "[python] " if c.python else "",
                        " ".join(c.argv)))
            if lane == "bench":
                lines.insert(lines.index("lane %s:" % lane) + 1,
                             "  " + canmain.plan_line(self.settings))
                unsafe = sorted((im.board, n) for n, im in self.suite.images.items()
                                if not im.idle_safe)
                lines.append("  then no restore: each board stays on what its "
                             "last case used%s" % (
                                 "; a board left on an image not safe to leave "
                                 "idle gets its idle-safe image: %s" % ", ".join(
                                     "%s %s -> %s" % (b, n, self.suite.idle_safe_images.get(b))
                                     for b, n in unsafe) if unsafe else ""))
        return lines

    def run(self):
        if not self.runs_root:
            raise SuiteError("settings.runs_root is not set")
        if self.suite.requires and RULES["requires"]:
            ok, why = self.requirement_met()
            if not ok:
                raise SuiteError("refusing to start: %s" % why)
        if self.resume and RULES["resume_code"]:
            ok, why = self.resume_matches()
            if not ok:
                raise SuiteError("refusing to resume: %s" % why)
        for opt, val, what in (("--keep-lock", self.keep_lock, "hands over"),
                               ("--from-hold", self.from_hold, "takes over")):
            if val is not None and not (self.lock_log and self.needs_bench()):
                raise lockmod.LockError(
                    "refusing to start: %s %s the bench log's lock, and %s"
                    % (opt, what, "this run includes no bench group"
                       if self.lock_log else
                       "the settings name no bench_lock_log: before the "
                       "cutover the Holder line is edited by hand"))
        runner = self.runner_placement()
        if runner.get("refuse"):
            raise SuiteError(runner["refuse"])
        if self.needs_bench() and RULES["canmain_check"]:
            # SPEC section 8: the setting before the take, so a refusal
            # writes nothing to the log and makes no folder; canmain itself
            # only after the take (canmain_start, below)
            try:
                canmain.config(self.settings)
            except canmain.Refused as e:
                raise lockmod.LockError("refusing to start: canmain check: %s"
                                        % e)
            if not RULES["canmain_after_take"]:
                self.canmain_start("start")
        if self.needs_bench():
            # supply_run.resolve: a supply named on one side only, or a plan
            # this suite cannot run, refuses before the take
            try:
                self.supply_cfg, self.supply_plan = SR.resolve(self.suite,
                                                               self.settings)
            except SuiteError as e:
                raise SuiteError("refusing to start: %s" % e)
        if self.needs_bench() and self.lock_log:
            self._take_at_start()
        elif self.needs_bench():
            ok, h = self.lock_ours()
            if not ok:
                raise lockmod.LockError(
                    "refusing to start: the run includes bench groups and the "
                    "bench lock is not held by %s (Holder: %s). Take it and "
                    "message the other tester first (bench-holder rule 2)."
                    % (self.suite.role, h))
        if not self.took:
            self.run_id, self.run_dir = new_run_dir(
                self.runs_root, self.suite.name, self.run_id_req)
        self.rec = Recorder(self.run_dir, self.run_id)
        if self.supply_plan is not None:
            self.supply = SR.RunSupply(self.supply_cfg, self.supply_plan,
                                       self.suite.role, os.getpid(),
                                       rec=self.rec, out=self.out)
        carried = self._carried()
        sel = self.selected()
        subset = bool(self.sel_groups or self.sel_checks
                      or self.resume_cases is not None) and RULES["subset_mark"]
        cases = (["%s/%s" % (g.name, c.id) for g, items in sel for c in items]
                 if subset else None)
        header = dict(
            suite=self.suite.name, role=self.suite.role, started=stamp(),
            host=socket.gethostname(),
            selection=dict(groups=self.sel_groups, checks=self.sel_checks),
            subset=subset, subset_cases=cases,
            resume_from=self.resume,
            settings=(self.record_settings if self.record_settings is not None
                      and RULES["record_settings"] else self.settings),
            plan=self.plan_lines())
        code = self._code()
        code.setdefault("code_hash", None)   # pending a user ruling
        header["code"] = code
        header["requires_met"] = self.requires_note
        clocks = {"local": time.time()}
        for host in sorted({g.host for g, _ in sel if g.host != "local"}):
            try:
                r = subprocess.run(list(SSH) + [self.host_cfg(host)["ssh"],
                                                "date +%s.%N"],
                                   capture_output=True, text=True, timeout=60)
                clocks[host] = float(r.stdout.strip())
            except Exception as e:
                clocks[host] = "unreadable: %r" % (e,)
        header["host_clocks_epoch"] = clocks
        self.rec.event("start", run_id=self.run_id, suite=self.suite.name,
                       code=code, subset=subset, subset_cases=cases)
        self.rec.event("placement", runner=True,
                       **{k: v for k, v in runner.items() if k != "refuse"})
        if self.needs_bench() and RULES["canmain_check"] and \
                RULES["canmain_after_take"]:
            self.canmain_start("start")
        header["canmain_check"] = self.canmain_line
        lanes = {}
        for g, items in sel:
            lanes.setdefault(g.lane, []).append((g, items))
            self.group_done[g.name] = threading.Event()
        threads = [threading.Thread(target=self._lane, args=(ln, w, carried),
                                    name=ln) for ln, w in lanes.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        produced = {r["id"] for r in self.rec.results
                    if r["verdict"] != Verdict.NOT_RUN}
        ran = self.executed_checks | {r["check"] for r in self.rec.results
                                      if r.get("carried_from")}
        unmatched = []
        if RULES["known_fail"]:
            for kid in sorted(self.kf):
                if "/".join(kid.split("/")[:2]) in ran and kid not in produced:
                    unmatched.append(kid)
        off = self.idle_left()
        header["idle_unsafe_left"] = off
        unconfirmed = self.release_lines() if RULES["release_line"] else []
        header["release_not_confirmed"] = unconfirmed
        header["board_hooks"] = self.hook_out
        if RULES["boot_record"]:
            # shared/boards B11: each board's check, the SHA-256 found on a
            # mismatch among it, and one line per board for index.txt
            header["bootloader_checks"] = self.boot_checks
            header["bootloader_resume_checks"] = self.boot_resume_checks
            header["bootloader_lines"] = self.boot_lines
        header["supply"] = self.supply.record() if self.supply is not None \
            else None
        locklines = self.lock_lines()
        header["lock_lines"] = locklines
        header["lock"] = dict(
            source="log" if self.lock_log else "holder",
            path=self.lock_log or self.bench_holder, took=self.took,
            keep_lock=self.keep_lock, from_hold=self.from_hold,
            handed_to=self.handed_to,
            lost=self.lock_lost,
            release=self.lock_release)
        for ln in locklines + off + unconfirmed:
            self.out(ln)
        if self.needs_bench():
            lines = locklines + off + unconfirmed + [
                "Boards at the end of run %s (for the release message and the "
                "board sections, bench-holder rule 4):" % self.run_id]
            for board in sorted(set(self.board_read) | set(self.board_image)
                                | set(self.hook_out["on_start"])
                                | set(self.hook_out["on_end"])):
                lines.append("  %s: last identify read %s; image %s; flashed in "
                             "this run: %s" % (
                                 board, self.board_read.get(board),
                                 self.board_image.get(board) or "unknown",
                                 board in self.board_touched))
                for which in ("on_start", "on_end"):
                    o = self.hook_out[which].get(board)
                    if o is not None:
                        lines.append("    %s: %s, %s" % (
                            which, "ok" if o.get("ok") else "FAILED",
                            o.get("detail")))
            if RULES["boot_record"]:
                lines.extend("  %s" % ln for ln in self.boot_lines)
            lines.append("  bench stopped: %s" % self.bench_stopped)
            r = self.lock_release
            if r is not None and r["ok"]:
                lines.append("Lock released by the runner (bench log):")
                lines.extend("  %s" % ln for ln in r["lines"])
            write_new(os.path.join(self.run_dir, "board_state.txt"),
                      "\n".join(lines) + "\n")
        self.rec.event("end")
        header["images_used"] = self.images_used
        header["harness"] = dict(
            gated=False, commit=code.get("commit"), dirty=code.get("dirty"),
            artifacts_sha256=code.get("artifacts_sha256"),
            ship_lists={os.path.basename(p): _sha256_file(p) for p in sorted(
                glob.glob(os.path.join(self.run_dir, "ship_*.txt")))})
        rec = write_record(self.rec, header, self.groups_out, unmatched)
        self.rec.close()
        return rec


def product_digest(root, rels):
    """sha256 over the product files, sorted by repo-relative path: each
    path, a NUL, its bytes, a NUL."""
    h = hashlib.sha256()
    for rel in sorted(set(r.replace(os.sep, "/") for r in rels)):
        h.update(rel.encode("utf-8") + b"\0")
        with open(os.path.join(root, rel), "rb") as f:
            h.update(f.read())
        h.update(b"\0")
    return h.hexdigest()


def _sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _code_ident(code):
    """What "the same code" means for Suite.requires and --resume: the
    product digest where the suite gives one (user 2026-10-20); else the
    code hash once it is logged; else the commit, and only from a clean
    tree."""
    if RULES["product_digest"] and code.get("product_digest"):
        return "product:%s" % code["product_digest"]
    if code.get("code_hash"):
        return "code_hash:%s" % code["code_hash"]
    if code.get("commit") and code.get("dirty") is False:
        return "commit:%s" % code["commit"]
    return None


def _same_code(a, b):
    """The same code for --resume: the same identity where either side has
    one; otherwise the same recorded code_info."""
    ia, ib = _code_ident(a), _code_ident(b)
    if ia or ib:
        return ia == ib
    strip = lambda d: {k: v for k, v in d.items() if k != "error"}  # noqa: E731
    return strip(a) == strip(b)


def exit_code(record):
    ok = (Verdict.PASS, Verdict.KNOWN_FAIL, Verdict.NOT_APPLICABLE)
    bad = [r for r in record["results"] if r["verdict"] not in ok
           or r.get("known_fail_passed")]
    return 0 if not bad and not record.get("unmatched_known_fails") else 1
