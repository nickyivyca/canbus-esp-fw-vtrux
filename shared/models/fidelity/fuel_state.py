"""What the ECM did with the fuel at a closed throttle, told from its fuel flow and the
engine's speed: which share of the fuel was left as it cut the cylinders one after
another, and whether it was in the state with about 30 % extra fuel. The checks drive
the engine model's `fueling` and `extra_fuel` with it (engine/engine.md, "The extra
fuel").

THE RULE. x is the fuel per turn, in the frame's own counts. Above 2700 rpm each turn
takes in more air, and BY_RPM allows for it.
  - Over EXTRA, the state with extra fuel. From CUT to EXTRA, the normal state.
  - Under CUT, cylinders are being cut. The state before it is held, and the share is x
    over that state's own FULL.
  - Extra fuel with a third of it cut away looks like the normal state for about 0.1 s.
    So a fall from EXTRA that goes on to under CUT within SOON is such a cut.
From 1600 rpm on the two states lie clearly apart. Under it about one row in ten is on
the wrong side of the line (engine.md).
"""

import numpy as np

FUEL_ID = 0x1ED                  # on the OBD bus
CLOSED_RPM = 1000                # the rule holds from here on, at a throttle reading of 0
CUT, EXTRA = (250, 180), (375, 245)     # on all cylinders, on four
FULL = ((320, 425), (215, 290))         # of each: the normal state, the one with extra fuel
BY_RPM = (2700, 3500, 4300), (1.0, 1.24, 1.33)
SOON = 20                        # rows of 10 ms
LATE = 3                         # rows: the torque follows the fuel flow


def fuel_flow(data):
    """The fuel flow of FUEL_ID, in counts, by byte position alone (user, 2026-12-29,
    Q163). data: a row of 8 bytes for each frame"""
    return 256.0 * data[:, 2] + data[:, 3]


def fuel_state(n, app, cut, four, fuel):
    """(share of the fuel, extra fuel or not) for each row of 10 ms, as they act on the
    torque. n: rpm; app: throttle reading; cut: the cut-off bit; four: on four cylinders;
    fuel: fuel_flow, nan where there is none. With the throttle open or under CLOSED_RPM:
    the share by the cut-off bit, and no extra fuel. nan where a closed throttle has no
    fuel flow."""
    closed = (np.nan_to_num(app, nan=1.0) == 0) & (np.nan_to_num(n) > CLOSED_RPM)
    m = (np.nan_to_num(four) > 0).astype(int)
    with np.errstate(invalid="ignore"):
        x = np.where(closed, fuel / np.maximum(np.nan_to_num(n), 1) * 1000 / np.interp(np.nan_to_num(n), *BY_RPM), np.nan)
    whole = np.nan_to_num(x) >= np.take(CUT, m)
    full = np.array(FULL, float)
    share, extra, st = 1.0 - np.nan_to_num(cut), np.zeros(len(n)), 0
    for i in np.flatnonzero(closed):
        if i and not closed[i - 1]:
            st = 0
        if not np.isfinite(x[i]):
            share[i] = extra[i] = np.nan
            continue
        if whole[i]:
            st = int(x[i] > EXTRA[m[i]])
        share[i], extra[i] = 1.0 if whole[i] else min(1.0, x[i] / full[m[i], st]), st
    for i in np.flatnonzero(np.diff(extra) < 0) + 1:
        j = i
        while j < len(n) and j - i <= SOON and closed[j] and whole[j] and extra[j] == 0:
            j += 1
        if j < len(n) and j - i <= SOON and closed[j] and np.isfinite(x[j]) and not whole[j]:
            while j < len(n) and closed[j] and np.isfinite(x[j]) and not whole[j]:
                j += 1
            extra[i:j] = 1
            share[i:j] = np.minimum(1.0, x[i:j] / full[m[i:j], 1])
    return tuple(np.concatenate([v[:1].repeat(LATE), v[:-LATE]]) for v in (share, extra))
