# Bench devices: specification

Approved by the user 2026-11-11, in the gen-inhibit reviewer's session,
which drafted it; read by the charge-interposer reviewer before merge
(shared code rules, AGENTS.md "Shared code"). It covers bench devices other
than the lock (`SPEC.md`) and the flasher (`FLASH-SPEC.md`): how serial
devices are found, and the bench's programmable 12 V supply. Both are for
port plan step 3, when the bench moves to madhouse-debian
(`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`).
Named `RIG-SPEC.md` until 2026-11-11 (renamed by the user's ruling).

## 1. Serial devices are found by device ID

- **S1.** Every serial device the bench tooling opens (the X2's esptool and
  slcan ports, the supply, any USB-serial adapter) is named in a suite's
  local settings by its USB vendor ID, product ID and serial number, with
  the interface number on a composite device. The tooling resolves the
  port when it opens it, through `/dev/serial/by-id/`. No tty name is
  written in settings or code. The lookup is Linux only and refuses on
  Windows (user, 2026-11-11: new bench hardware tooling is Linux-only);
  existing tooling that already runs on Windows, such as the esptool
  flasher, keeps its COM-port setting there.
- **S2.** No match, or more than one, refuses, naming every device that was
  found. The tooling never guesses.
- **S3.** The run record keeps the port resolved and the identifiers
  matched. Serial numbers are bench identifiers: they live in local
  settings and run records, never in git.

## 2. The bench supply

A Korad KA3005P, controlled over USB, replaces the fixed supply feeding the
boards' 12 V (user, 2026-11-11). Every rule below, except K8's sequence,
is enforced by the service, in code that sessions and the bench scripts
they edit cannot change or bypass. K8's sequence is the client library's.
A caller that skips it affects only its own run (changed 2026-11-29,
user). The rules guard against a session's mistakes, not against faults
in the supply's hardware (user, 2026-11-29).

- **K1. Pinned.** The supply driver, the protection service (K2) and its
  client library are `shared/bench` code. The service runs from a pinned
  `shared/main` tag, installed on the bench host by the user, read-only.
  A client whose protocol version is not the service's is refused.
- **K2. One owner.** Only the protection service opens the supply. It runs
  as a system service under its own user; the supply's device belongs to
  that user alone (a udev rule matching S1's identifiers), and the service
  holds the port open exclusively. Sessions run as other users and cannot
  open it. Every other caller (bench runs, a session's hand work, any later
  wrapper) is a client of the service, over a local socket, through the
  client library. The service finds the supply per S1 and confirms it by
  its `*IDN?` answer; anything else is refused. Every local user may
  connect to the socket. K7 limits who may write (added 2026-11-29, user).
- **K3. Limits.** The limits are in the service's configuration, owned by
  root and set by the user: 14.5 V and 200 mA (user, 2026-11-11: the
  boards' draw pulses from about 23 to 50 mA, and a 100 mA limit was too
  low before). A suite may ask for any value within them, with no change
  to the configuration (changed 2026-11-29, user). A request above them is
  rejected before anything is sent to the supply, and the rejection is
  logged.
- **K4. Every write is read back.** After each setpoint, current limit or
  output change the service reads the setting back. A readback that
  differs from the request by more than the supply's resolution (10 mV,
  1 mA), a garbled or missing answer, or a timeout makes the service turn
  the output off, read that back, and latch a fault (K6). After each write
  the service also reads the output's state. If the output is on and no
  write by the holder turned it on, as after a garbled write, the service
  turns it off, reads that back, and latches a fault (added 2026-11-28,
  user).
- **K5. The measured output is not checked** (changed 2026-11-29, user).
  The service does not watch the output and does not compare the measured
  voltage with the setpoint or the limits. A measured value different from
  the setpoint can come only from a fault in the supply's hardware, which
  these rules do not guard against. While the output is on, the supply's
  own protection (K8b) acts.
- **K6. A latched fault** refuses every command but reads until the user
  clears it by restarting the service (user, 2026-11-11). No session can
  clear it. Each fault is written to the service's log and to the record
  of the run or hand take that held the bench. If the output does not read
  back off when a fault latches, the fault records that. The service does
  not retry the off (changed 2026-11-29, user). When the service stops, it
  sends the off command and reads it back, a latched fault included (added
  2026-11-28, user).
- **K6a. No supply** (added 2026-11-29, user). The service runs when it
  finds no supply, at the bench host's start or later. That is not a
  fault. Reads answer that there is no supply, and writes are refused. The
  service looks for the supply every few seconds. When the supply appears,
  the service confirms it as K2 says, and turns its output off if it is
  on. A garbled or missing answer while it confirms the supply counts as
  no supply found: the service closes the port and looks again, and no
  fault latches (added 2026-11-29, user). If the port fails while the service runs (the USB unplugged or
  reset, or the supply's mains off), the service closes the port, logs it
  once, and looks for the supply again. If a holder had turned the output
  on, a fault latches (K6), because the output may still be on with
  nothing to turn it off.
- **K7. Only the bench's holder writes** (user, 2026-11-11). Each client
  request carries its role and process ID. The service accepts a write only
  when the bench lock (`SPEC.md`) shows that role and process holding the
  bench. Reads are open to every client. The service also checks that the
  process ID is the connecting process or an ancestor of it, read from
  the socket's peer credentials. A write from any other process is refused
  and logged (added 2026-11-28, user).
- **K8. Sequencing** (user, 2026-11-11, with the charge-interposer
  reviewer's review).
  - A run never assumes the output is off. At its start it turns the output
    off, read back, then sets its setpoint and current limit, each read
    back, then turns it on, before it identifies any board. The measured
    voltage must settle within tolerance.
  - A run that needs no board on the supply powered may instead keep the
    output off for the whole run. At its start it turns the output off and
    reads that back, with no setpoint, no on and no settle. At each case's
    entry and at its end it reads the output back as off. Its record says
    so (added 2026-11-30, user).
  - In such a run, a case that needs a board on the supply powered may
    turn the output on itself, at the setpoint and current limit its suite
    gives it: off, setpoint and limit, on, each read back and settled, as
    at a run's start. Before it ends, it turns the output off and reads
    that back. Which cases may do this is each suite's, in committed code.
    If the read at a case's end finds the output on, the runner turns it
    off and reads that back, and the case cannot PASS. Before the next
    case, the runner identifies the boards again (added 2026-12-05, user).
  - If the measured voltage has not settled within the tolerance 3 s after
    the output turns on, the output is turned off and read back, and the
    caller gets an error. No fault latches. The tolerance is in the
    root-owned configuration (added 2026-11-28, user).
  - A case that needs a power cycle (a power-up or cold-boot test) or a
    setpoint other than the one in force gets the same: off, its setpoint
    and current limit, on, each read back and settled. Every other case
    keeps the output on at the setpoint in force, read back at the case's
    entry. Which cases need a cycle or their own setpoint is each suite's,
    in committed code.
  - Within a case a test may step the setpoint with the output on (for
    example a brownout), each step read back and within the limits.
  - Within a case a test may also turn the output off and on again at a
    time it chooses (for example a power cut during a replay). Each change
    is read back, and each on settles as at a run's start. Such a case
    counts as one that needs a power cycle: before the next case, the
    runner identifies the boards again (added 2026-11-30, user).
  - At a run's end, and at a hand release, the output is turned off and
    read back. Off is the supply's idle state: the 12 V feed is off while
    nobody holds the bench. A board may stay powered another way (an X2 with
    its USB cable in), so a run never assumes a board was reset because the
    supply went off.
- **K8a. The service turns the output off itself** (user, 2026-11-11, on
  the gen-inhibit tester's question). It watches the bench lock, and when
  the lock no longer shows the holder that turned the output on (a
  release, a `clear` of a dead holder, a `lost`, or another role's take),
  it turns the output off and reads that back, so a crashed holder or a
  skipped step cannot leave the 12 V feed on. A run's pause (`free_paused`)
  is the exception: the output stays as it is, as a paused run leaves its
  boards as they are (`SPEC.md`). Another role's take during the pause
  turns it off like any other take (user, 2026-11-11, on the
  charge-interposer reviewer's review). The service also turns the output
  off when the process the bench lock names for that holder has ended,
  during a pause too (added 2026-11-29, user). At the resume the runner reads the
  output back; if it is not as the paused run left it (on, at its
  setpoint), the runner cycles it as at a run's start (K8) and identifies
  the boards again before the next case. The service reads from the bench
  log only what it needs: the holder, and the take, release, pause,
  `clear` and `lost` lines. It ignores events and fields it does not know
  (added 2026-11-29, user). If the bench log cannot be read
  or does not replay, the service treats it as not showing the holder.
  These are the cases: the file is missing, reading it fails, or a line
  does not parse or does not replay. The output goes off, read back, and
  every write is refused until the log replays. No fault latches (added
  2026-11-28, user). If the service's check of the bench log fails with
  any other error while the output is on, the output goes off, read back,
  and a fault latches (K6) (added 2026-11-28, user; moved here from K5,
  2026-11-29).
- **K8b. The supply's own protection** (changed 2026-11-29, user). The
  user sets the trip points of the KA3005P's over-voltage and over-current
  protection by hand, as with the absolute limits. The service never
  changes them. The supply turns both protections off at each power cycle.
  So the service turns both on (`OVP1`, `OCP1`) when it finds the supply
  (K6a) and before each output on. It never turns either off. Before each
  output on, the service reads the supply's STATUS? byte. Bit 7 is set
  when over-voltage protection is on, and bit 5 when over-current
  protection is on. If either is off, the service refuses the request and
  says which one. No fault latches.
- **K9. Recorded.** Every command, and every read-back after a write, goes
  into the service's log and into the record of the run or hand take, with
  the time it was read. Answers to read requests, and measurements, are
  logged only when a value changes. A read by a client that does not hold
  the bench, and the supply's finds and losses (K6a), go into the
  service's log only (changed 2026-11-29, user). The record is one file per holder, written by the service
  in `/var/log/vtrux-supply/`, where sessions can read it (changed
  2026-11-29, user). A run copies its holder's file into its own record.
  If the service cannot write its log or that file, it turns the output
  off, reads that back, and refuses every write until it can write again.
  No fault latches (added 2026-11-28, user).
- **K10. Bring-up acceptance,** part of step 3's characterisation,
  each item recorded:
  - a request above the absolute limit (20 V against 14.5 V) is rejected
    and never reaches the supply;
  - the service starts with the supply unplugged, and finds it when it is
    plugged in (K6a);
  - a power cycle of the supply with the output off is a lost supply and
    then a found one, with no fault (K6a);
  - a second process cannot open the supply's port;
  - a forced readback mismatch, and a garbled answer, each turn the output
    off and latch a fault that only a service restart clears;
  - a client that does not hold the bench cannot write;
  - the output goes off, read back, when the holder that turned it on
    releases, is cleared or another role takes (during a pause too), and
    stays as it is at a pause otherwise; a resume that finds it changed
    cycles it and identifies the boards again (K8a);
  - how the supply's own over-voltage and over-current protection behave,
    so the user can set K8b;
  - whether that protection stays on after the supply is power cycled
    (added 2026-11-28, user);
  - an output on with either protection off is refused, and says which
    one (K8b; added 2026-11-29, user);
  - after a power cycle, the service turns both protections on, and the
    read-back shows them on (K8b; added 2026-11-29, user);
  - the settle tolerance is measured and set (changed 2026-11-28, user:
    the output is not polled);
  - the 200 mA limit is shown to cover every board on the supply at its
    peak (the WiCAN's Wi-Fi transmitting, as in an OTA upload over its
    hotspot), before a current-limit trip can be read as a board fault
    (charge-interposer reviewer's review, user 2026-11-11). The X2 is
    powered over its USB, not by the supply (changed 2026-11-30, user).

## Ruled

- **No MCP server for the supply** (user, 2026-11-11). The protection
  comes from the service owning the device (K2); an MCP server would add a
  process without adding protection. A thin one over the client library
  can come later if interactive power work needs it.
