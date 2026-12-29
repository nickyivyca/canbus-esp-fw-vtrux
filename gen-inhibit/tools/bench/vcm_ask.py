"""Does the VCM ask for the engine? The raw value of gen_rpm_ref, 0x051 B3-B4.

Spec 7 condition 6 (reworded 2026-12-28, user, Q129): the VCM does not ask while
gen_rpm_ref is below raw 0x8000. It sends raw 0x7FFF, which is 0 rpm, while it does not
ask. The harness judged this on the scaled value until then (>= 0 rpm), with the DBC's
offset of -32768. With the correct offset, -32767 (user, Q130), raw 0x7FFF reads 0 rpm and
that test would say the VCM always asks. The raw count is the same under both, so every
tool that needs the answer takes it here. Gen-inhibit tester, 2026-12-28.

db is the cantools database of vtrux-powertrain-experimental.dbc, which gives the signal's
place in the frame. test_vcm_ask.py runs the users of this under both offsets.
"""
CMD_ID = 0x051
ASKS_FROM_RAW = 0x8000          # spec 7 condition 6
NOT_ASKING_RAW = 0x7FFF         # what the VCM sends while it does not ask


def rpm_ref_raw(db, data):
    """gen_rpm_ref of an 0x051 as the raw count, with no scale or offset."""
    return int(db.decode_message(CMD_ID, bytes(data), decode_choices=False, scaling=False)["gen_rpm_ref"])


def asks_by_speed(raw):
    """Spec 7 condition 6's first half fails: the speed reference is raw 0x8000 or more."""
    return raw >= ASKS_FROM_RAW


def encode(db, rpm_ref_raw=NOT_ASKING_RAW, torque=0):
    """An 0x051 with this raw speed reference and this torque in counts from its zero, raw
    0x8000. For a test's frames: the same bytes whatever offsets the DBC gives."""
    return db.encode_message(CMD_ID, {"gen_rpm_ref": rpm_ref_raw, "gen_torque_cmd": torque + 0x8000},
                             scaling=False, strict=False)
