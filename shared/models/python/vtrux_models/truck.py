"""The truck's side of a charge: the pack, the loads, the BMS and the VCM with
its charge control, wired together and run in one process.

It is a convenience, not a model: every behaviour is in the models. A harness
that wants another set of them makes the models itself and connects them as
connect_truck() does.
"""

from vtrux_models import wire as P
from vtrux_models.bms import BMS
from vtrux_models.interface import connect
from vtrux_models.loads import P12_MAIN_W, AuxSchedule, Loads
from vtrux_models.pack import Pack
from vtrux_models.vcm import VCM, ChargeControl

PACK_TO_BMS = ("soc_pct", "vmax", "vmin", "pack_v", "current_a",
               "balancing_cnt", "temp_c")


def connect_truck(pack, loads, bms, vcm):
    """Wire the four by signal. Two inputs stay open, for the harness to drive
    or to connect to a charger: the pack's charger_current_a and the VCM's
    evse_wake. The VCM also reads the BMS's frames (Truck). The loads' p12_w may
    be driven too: Truck does it, for the load steps."""
    connect(pack, "pack_v", loads)
    connect(loads, "load_current_a", pack)
    connect(bms, "contactors_closed", pack)
    for name in PACK_TO_BMS:
        connect(pack, name, bms)
    connect(vcm, "hvil_line", bms)
    connect(vcm, "bms_wake", bms)


class Truck(object):
    """The four models on one clock. pack, loads and bms are the keyword
    arguments of those models, and charge_control those of the VCM's
    ChargeControl, whose start_soc is the pack's soc_pct. evap is the VCM's. It
    commands no charge until vcm.charge_control.start().

    loads may also hold steps, the 12 V load steps that a scenario injects:
    schedule (AuxSchedule) times them from the BMS's 0x420 on the bus.

    A pass: clock.advance(), deliver() each frame, step(), emit(), drain().
    emit() also gives each model the frames of the others, as the bus does. A
    harness that reads its own frames back may deliver them again: the models
    act on a frame's content, not on how often it comes.
    """

    def __init__(self, clock, evap=False, pack=None, loads=None, bms=None,
                 charge_control=None):
        self.clock = clock
        pack = dict(pack or {})
        pack.setdefault("soc_pct", 50.0)
        self.pack = Pack(clock, **pack)
        loads = dict(loads or {})
        self.schedule = AuxSchedule(loads.get("p12_w", P12_MAIN_W),
                                    loads.pop("steps", ()))
        self.loads = Loads(clock, **loads)
        self.bms = BMS(clock, **(bms or {}))
        self.vcm = VCM(clock, evap=evap, charge_control=ChargeControl(
            start_soc=pack["soc_pct"], **(charge_control or {})))
        connect_truck(self.pack, self.loads, self.bms, self.vcm)
        self._sent = []
        self._chg_max = None            # bcm_chg_max, as last sent
        # The order matters: the loads and the pack take the contactors as
        # the BMS left them, and the BMS sees the HVIL line as the VCM's last
        # step left it.
        self.models = (self.loads, self.pack, self.bms, self.vcm)
        self._senders = (self.vcm, self.bms)

    def deliver(self, frame):
        """A frame on the powertrain bus reaches every model that reads it."""
        for m in self._senders:
            m.ports["pt"].deliver(frame)

    def step(self):
        self.loads.set_input("p12_w", self.schedule.run(self.clock.now(),
                                                        self._chg_max))
        for m in self.models:
            m.step()

    def emit(self):
        for m in self._senders:
            m.emit()
        for m in self._senders:
            for f in m.ports["pt"].drain():
                self._sent.append(f)
                if f.arb_id == 0x420:
                    self._chg_max = P.decode(P.EPRI, 0x420, f.data).get(
                        "bcm_chg_max", self._chg_max)
                for other in self._senders:
                    if other is not m:
                        other.ports["pt"].deliver(f)

    def drain(self):
        """The frames sent since the last drain: in each pass the VCM's, then
        the BMS's."""
        out, self._sent = self._sent, []
        return out

    def next_due(self):
        due = [d for d in (m.next_due() for m in self._senders)
               if d is not None]
        return min(due) if due else None
