"""The truck's side of a charge: the pack, the loads, the BMS, the VCU and the
VCM, wired together and run in one process.

It is a convenience, not a model: every behaviour is in the models. A harness
that wants another set of them makes the models itself and connects them as
connect_truck() does.
"""

from vtrux_models.bms import BMS
from vtrux_models.interface import connect
from vtrux_models.loads import Loads
from vtrux_models.pack import Pack
from vtrux_models.vcm import VCM
from vtrux_models.vcu import VCU

VCU_TO_BMS = ("mode", "flow", "complete_t", "closeout_due", "flow_off_t",
              "flow_off_mode", "flow_off_src", "standby_t", "restarts")
PACK_TO_BMS = ("soc_pct", "vmax", "vmin", "pack_v", "current_a",
               "balancing_cnt", "temp_c")


def connect_truck(pack, loads, bms, vcu):
    """Wire the four by signal. The pack's charger_current_a stays open: the
    harness drives it, or connects it to a charger."""
    connect(pack, "pack_v", loads)
    connect(bms, "chg_max", loads)
    connect(loads, "load_current_a", pack)
    connect(bms, "contactors_closed", pack)
    for name in PACK_TO_BMS:
        connect(pack, name, bms)
    for name in VCU_TO_BMS:
        connect(vcu, name, bms, "vcu_" + name)
    for name in ("soc_pct", "spread_mv", "vmin"):
        connect(pack, name, vcu)
    connect(bms, "chg_max", vcu)


class Truck(object):
    """The five models on one clock. pack, loads, bms and vcu are the
    keyword arguments of those models; evap is the VCU's and the VCM's, and
    the VCU's start_soc is the pack's soc_pct. The VCU sends nothing until
    vcu.start().

    A pass: clock.advance(), deliver() each frame, step(), emit(), drain().
    """

    def __init__(self, clock, evap=False, pack=None, loads=None, bms=None,
                 vcu=None):
        self.clock = clock
        pack = dict(pack or {})
        pack.setdefault("soc_pct", 50.0)
        self.pack = Pack(clock, **pack)
        self.loads = Loads(clock, **(loads or {}))
        self.bms = BMS(clock, **(bms or {}))
        self.vcu = VCU(clock, evap=evap, start_soc=pack["soc_pct"],
                       **(vcu or {}))
        self.vcm = VCM(clock, evap=evap)
        connect_truck(self.pack, self.loads, self.bms, self.vcu)
        # The order matters: the loads and the pack take the contactors as
        # the BMS left them, and the BMS sees the VCU as its last step left it.
        self.models = (self.loads, self.pack, self.bms, self.vcu, self.vcm)
        self._senders = (self.vcu, self.vcm, self.bms)

    def deliver(self, frame):
        """A frame on the powertrain bus reaches every model that reads it."""
        for m in self._senders:
            m.ports["pt"].deliver(frame)

    def step(self):
        for m in self.models:
            m.step()

    def emit(self):
        for m in self._senders:
            m.emit()

    def drain(self):
        """The frames sent since the last drain: the VCU's, the VCM's, the
        BMS's."""
        return [f for m in self._senders for f in m.ports["pt"].drain()]

    def next_due(self):
        due = [d for d in (m.next_due() for m in self._senders)
               if d is not None]
        return min(due) if due else None
