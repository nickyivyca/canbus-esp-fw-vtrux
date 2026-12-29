"""The generator set, wired: the VCM with its generator command, the inverter
and the engine (MODELS.md, "The generator set"). A harness may wire them itself.

    clock = Clock()
    gs = GenSet(clock, gen_command=dict(start_at=1.0), extra_fuel=False)
    while clock.now() < 20:
        clock.advance(0.01)
        frames = gs.run_pass()
"""

from vtrux_models.engine import Engine
from vtrux_models.gene import Gene
from vtrux_models.interface import connect
from vtrux_models.vcm import GenCommand, VCM


class GenSet(object):
    """gen_command, gene, engine: keywords for GenCommand, Gene and Engine.

    extra_fuel: the engine's input of that name at the start. It has no default, because a
    runaway needs it (engine/engine.md). A harness may set the input again at any time.

    between(frame, to) stands for what sits on the bus between the two: it gets
    each frame of one side, `to` being "gene" or "vcm", and gives the frames that
    reach the other side. None: a plain wire."""

    def __init__(self, clock, gen_command=None, gene=None, engine=None, between=None, *, extra_fuel):
        self.clock = clock
        self.vcm = VCM(clock, gen_command=GenCommand(**(gen_command or {})))
        self.gene = Gene(clock, **(gene or {}))
        self.engine = Engine(clock, **(engine or {}))
        self.engine.set_input("extra_fuel", extra_fuel)
        self.between = between or (lambda frame, to: [frame])
        connect(self.engine, "rpm", self.gene, "shaft_rpm")
        connect(self.gene, "torque_nm", self.engine, "gen_torque_nm")
        connect(self.vcm, "throttle_pct", self.engine, "throttle_pct")

    def run_pass(self):
        """One pass at the clock's time: [every frame that the VCM and the
        inverter sent, in order]."""
        sent = []
        self.vcm.step()
        self.vcm.emit()
        for f in self.vcm.ports["pt"].drain():
            sent.append(f)
            for x in self.between(f, "gene"):
                self.gene.ports["pt"].deliver(x)
        self.gene.step()
        self.gene.emit()
        for f in self.gene.ports["pt"].drain():
            sent.append(f)
            for x in self.between(f, "vcm"):
                self.vcm.ports["pt"].deliver(x)
        self.engine.step()
        return sent
