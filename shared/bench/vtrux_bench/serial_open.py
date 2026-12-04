"""Opening an ESP32 USB-Serial-JTAG port without resetting the chip.

Both bench boards' consoles are the chip's USB-Serial-JTAG: the X2's
(ESP32-S3) and the WiCAN's (ESP32-C3). There the host's DTR and RTS drive
the chip's reset: RTS asserted while DTR is not holds the chip in reset, and
releasing it boots the chip.

  Windows (usbser.sys)  DTR and RTS set low BEFORE open(): neither the open
                        nor the close resets the board (the charge-interposer
                        tester's bench facts, 2026-10-14).
  Linux (cdc_acm)       that order RESETS the board at every open: the
                        kernel asserts both lines on open, and pyserial then
                        clears DTR before RTS, which leaves DTR=0/RTS=1 for
                        an instant (rst:0x15, a power-up round 0.32 s after
                        the open, 2 of 2). Opening with pyserial's defaults
                        and THEN setting RTS low, then DTR low, did not reset
                        it (2 of 2). So on Linux: open(), then rts=False,
                        then dtr=False.

The Linux facts are the CAN replay tooling session's adapter
characterisation step 7 on madhouse-debian, 2026-11-11
($REVERSE_IT_DIR/tools/plans/madhouse-adapter-characterisation.md).

Either way the port is left open with both lines low, so a deliberate reset
pulse that follows starts from the same lines on both systems, and a later
close does not reset the board on Windows; on Linux the close after this
order has not been measured. A deliberate reset is not this module's.

    from vtrux_bench import serial_open
    s = serial_open.open_quiet(port, 115200, 0.1)

Moved here from the charge-interposer's serial_open.py (charge-interposer
tester, 2026-11-11) and gen-inhibit's serial_noreset.py (gen-inhibit tester,
2026-11-11), which made the same line changes on Linux. On Windows
gen-inhibit's set both lines low a second time after open(); this module
does not (the gen-inhibit reviewer, 2026-12-03, with no objection from the
charge-interposer reviewer). Each project keeps its own list of the call
sites and its own scan for a bare serial.Serial() with lines preset.
tests/test_serial_open.py checks the line changes from the open on, on a
fake port, for both systems.
"""

import os

# (system, the line changes in order): what open_quiet does, as the tests
# record it on a fake port. "pre" is before open(), "post" after.
ORDER = {
    "nt": [("pre", "dtr", False), ("pre", "rts", False), ("open",)],
    "posix": [("open",), ("post", "rts", False), ("post", "dtr", False)],
}


def system(name=None):
    """"nt" or "posix" (from os.name), or the name given."""
    return name or ("nt" if os.name == "nt" else "posix")


def open_quiet(port, baudrate=115200, timeout=0.1, serial_mod=None,
               os_name=None):
    """An open pyserial port on `port` with DTR and RTS low, opened in the
    order that does not reset the chip on this system (ORDER). serial_mod: a
    stand-in for the pyserial module (tests; default `import serial`);
    os_name: "nt" or "posix" (tests; default from os.name)."""
    S = serial_mod
    if S is None:
        import serial as S
    s = S.Serial()
    s.port, s.baudrate, s.timeout = port, baudrate, timeout
    if system(os_name) == "nt":
        s.dtr = False
        s.rts = False
        s.open()
    else:
        s.open()            # the kernel asserts both lines: no reset
        s.rts = False       # RTS first: DTR asserted with RTS clear is no reset
        s.dtr = False
    return s
