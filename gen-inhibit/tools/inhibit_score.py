"""How well a run inhibited the generator's torque command: the judge of the
product against the receive rules of the GENE MCU model.

The receive rules are the modeler's, in shared/models/gene/receivers.py
(vtrux_models.gene, taken at the "shared/models" pin through
bench/gi_core_pin.py's use_models()). Each rule turns the frames that reach the
GENE MCU into `timeline`, the torque command it acts on over time. score() here
judges that timeline. It moved from the old tools/models.py when the rules moved
to shared/models/ (file map "Modeler", user 2026-12-28; the gen-inhibit
reviewer's batch of 2026-12-28, item 2b). It is the tester's.

D2, FIXED 2026-12-28 (the gen-inhibit reviewer's batch, item 2b). The old
score() gave a rule with no command in the window zero_fraction 1.0, so a dead
bus, where no frame reached the GENE MCU, scored as a full inhibit; and that
return had no mean_abs. Now such a score says no_frames True, and its measures
are None: it is not a result, and worst() ranks it first, so it never reads as
a success. Every score has the same keys.

Gen-inhibit tester, 2026-12-28.
"""

KEYS = ("model", "no_frames", "zero_fraction", "longest_nonzero_s", "peak_abs",
        "mean_abs", "n_changes")


def score(model, t_start, t_end, threshold=50):
    """How well was the generator torque command inhibited?

    `threshold` is in raw counts. The observed first crank command was +328
    counts, so 50 is comfortably below anything meaningful.

    Returns the fraction of the window during which the effective command was
    within +/- threshold of zero, and -- the number that actually matters for
    stopping an engine start -- the longest unbroken stretch during which it
    was not. Cranking is not an instant: a few hundred microseconds of
    commanded torque leaking through does nothing, a few hundred milliseconds
    starts the engine.

    A rule that acted on no command up to t_end (no frame reached it, or none
    it took) gives no_frames True and None for every measure (D2).
    """
    tl = [x for x in model.timeline if x[0] <= t_end]
    if not tl:
        return {"model": model.name, "no_frames": True, "zero_fraction": None,
                "longest_nonzero_s": None, "peak_abs": None, "mean_abs": None,
                "n_changes": 0}

    zero_time = 0.0
    longest = 0.0
    run = 0.0
    peak = 0
    integral = 0.0
    prev_t = max(t_start, tl[0][0])
    prev_v = tl[0][1]
    for t, v in tl[1:] + [(t_end, tl[-1][1])]:
        if t <= t_start:
            prev_t, prev_v = t, v
            continue
        dur = t - prev_t
        if dur > 0:
            integral += abs(prev_v) * dur
            if abs(prev_v) <= threshold:
                zero_time += dur
                if run > longest:
                    longest = run
                run = 0.0
            else:
                run += dur
                if abs(prev_v) > peak:
                    peak = abs(prev_v)
        prev_t, prev_v = t, v
    if run > longest:
        longest = run

    span = t_end - t_start
    return {
        "model": model.name,
        "no_frames": False,
        "zero_fraction": zero_time / span if span > 0 else 1.0,
        "longest_nonzero_s": longest,
        "peak_abs": peak,
        # Time-averaged magnitude of the command the GENE MCU was acting on.
        # This is the one that decides whether an engine turns over: a torque
        # command chopped to a few per cent duty cycle at 100 Hz does not crank
        # anything, however high its peaks are.
        "mean_abs": integral / span if span > 0 else 0.0,
        "n_changes": len(tl),
    }


def worst(scores):
    """The score that lets the most torque through -- the one that decides.

    A no_frames score comes first: a rule that acted on nothing is not a
    result, and must never read as the best case (D2). Otherwise ranked on
    time-averaged commanded torque, not on the longest single gap: a stray
    10 ms control tick obeying the real command does not turn an engine over,
    and ranking on the max would let one unlucky tick outweigh a strategy that
    suppresses 95 per cent of the command.
    """
    dead = [s for s in scores if s["no_frames"]]
    if dead:
        return dead[0]
    return max(scores, key=lambda s: s["mean_abs"])
