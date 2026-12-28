"""The boundary every model in shared/models/ has (AGENTS.md, "Who owns
what"): CAN ports, named signals, and a clock passed in. MODELS.md describes
it for the harness that connects the models.

A model opens no bus and reads no host clock. The harness moves the frames
and advances the clock, so the same model runs on a virtual bus, on a bench
adapter, or in one process on virtual time.

One pass of a harness, in this order:

    clock.advance(dt)               # or HostClock.tick()
    for each frame from the bus:    model.ports[p].deliver(frame)
    for each model, in order:       model.step()
    for each model, in order:       model.emit()
    for each port:                  for frame in port.drain(): send it

deliver() acts at once. step() moves the model's state on to the clock's
time. emit() makes the frames that are due, from the state every model
reached in this pass. The two are apart so that a harness can change a model
between them (a fault, a pulled handle), and so that no frame shows one
model a pass behind another.
"""

import collections
import time


class InterfaceError(Exception):
    """A port, signal or clock used in a way the interface does not allow."""


# t: seconds on the model's clock, when the frame is on the bus. sender: who
# sent it, for a harness or model that keeps count of it (genuine frames and
# injected ones, say). A real receiver cannot see it, so no model's behaviour
# may depend on it.
Frame = collections.namedtuple("Frame", "t arb_id data ext sender",
                               defaults=(False, None))

_NO_DEFAULT = object()


class Signal(object):
    """What a named signal is: its unit, its meaning and, for an input, its
    value while nothing drives it. An input with no default must be driven."""

    def __init__(self, unit, doc, default=_NO_DEFAULT):
        self.unit = unit
        self.doc = doc
        self.default = default

    @property
    def has_default(self):
        return self.default is not _NO_DEFAULT


class Clock(object):
    """Simulated time in seconds, moved only by advance(). Every model of one
    harness takes the same clock, so all of them see one time in a pass."""

    def __init__(self, t=0.0):
        self._t = t
        self._dt = 0.0
        self._before = t

    def now(self):
        return self._t

    def advance(self, dt):
        if dt < 0:
            raise InterfaceError("the clock cannot go back (dt %r s)" % dt)
        self._before = self._t
        self._dt = dt
        self._t += dt
        return self._t

    def since(self, t):
        """The seconds from t to now. From the time of the last pass it is
        that pass's dt exactly, without the rounding of now() - t, so a step
        of 10 ms is 0.01 however long the run."""
        return self._dt if t == self._before and t != self._t else self._t - t


class HostClock(Clock):
    """Simulated time that follows the host's. tick() is called once a pass
    and moves the clock by the host time since the last call, times `scale`.
    Between calls now() does not move.

    max_gap_s: the most host time one tick() counts (None: all of it). A
    process that was not scheduled for a while then loses that time, instead
    of sending the models through it in one step."""

    def __init__(self, scale=1.0, max_gap_s=None, source=time.perf_counter):
        super().__init__()
        if scale <= 0:
            raise InterfaceError("scale %r is not above 0" % scale)
        self.scale = scale
        self.max_gap_s = max_gap_s
        self._source = source
        self._last = source()

    def tick(self):
        host = self._source()
        gap = host - self._last
        self._last = host
        if self.max_gap_s is not None:
            gap = min(gap, self.max_gap_s)
        return self.advance(gap * self.scale)


class CanPort(object):
    """One model's connection to one CAN bus."""

    def __init__(self, name, model):
        self.name = name
        self._model = model
        self._tx = []

    def deliver(self, frame):
        """A frame on the bus reaches the model, which acts on it at once."""
        self._model.on_frame(self.name, frame)

    def drain(self):
        """The frames the model has sent since the last drain, in order."""
        out, self._tx = self._tx, []
        return out

    def _send(self, frame):
        self._tx.append(frame)


class Inputs(object):
    """A model's inputs, read as attributes: self.inputs.pack_v."""

    def __init__(self, model_name, spec):
        self.__dict__["_name"] = model_name
        self.__dict__["_spec"] = spec
        self.__dict__["_read"] = {}
        self.__dict__["_linked"] = set()

    def _known(self, name):
        if name not in self._spec:
            raise InterfaceError("%s has no input %r (it has: %s)" % (
                self._name, name, ", ".join(sorted(self._spec)) or "none"))

    def _set(self, name, value):
        self._known(name)
        if name in self._linked:
            raise InterfaceError("%s input %r is connected to a model; it "
                                 "cannot be set too" % (self._name, name))
        self._read[name] = lambda: value

    def _link(self, name, read):
        self._known(name)
        if name in self._linked:
            raise InterfaceError("%s input %r is already connected"
                                 % (self._name, name))
        self._linked.add(name)
        self._read[name] = read

    def _undriven(self):
        return sorted(n for n, s in self._spec.items()
                      if n not in self._read and not s.has_default)

    def __getattr__(self, name):
        read = self._read.get(name)
        if read is not None:
            return read()
        self._known(name)
        sig = self._spec[name]
        if not sig.has_default:
            raise InterfaceError("%s input %r is not driven: connect it or "
                                 "set it" % (self._name, name))
        return sig.default

    def __setattr__(self, name, value):
        raise InterfaceError("set an input with model.set_input(%r, value)"
                             % name)


class Model(object):
    """The base of every model. A subclass gives:

      NAME      the model's name, its folder's
      PORTS     the names of its CAN ports
      INPUTS    {name: Signal} it reads through self.inputs
      OUTPUTS   {name: Signal}; each is an attribute or property of the
                model with that name, read at the moment it is asked for

    and any of _on_step(t, dt), _on_emit(t) and on_frame(port, frame)."""

    NAME = "model"
    PORTS = ()
    INPUTS = {}
    OUTPUTS = {}

    def __init__(self, clock):
        self.clock = clock
        self.ports = {p: CanPort(p, self) for p in self.PORTS}
        self.inputs = Inputs(self.NAME, self.INPUTS)
        self._last_step = clock.now()

    # ---- the harness's side ------------------------------------------------
    def step(self):
        """Move the state on to the clock's time."""
        t = self.clock.now()
        dt = self.clock.since(self._last_step)
        self._last_step = t
        self._on_step(t, dt)

    def emit(self):
        """Send the frames that are due at the clock's time."""
        self._on_emit(self.clock.now())

    def next_due(self):
        """When the model next has a frame to send, or None. A harness on the
        host's clock can sleep until then. State that moves between frames,
        such as a charge, still needs step() at the harness's own rate."""
        return None

    def set_input(self, name, value):
        """Drive an input by hand, for a link the harness carries itself."""
        self.inputs._set(name, value)

    def output(self, name):
        """The value of an output now."""
        self._known_output(name)
        return getattr(self, name)

    def _known_output(self, name):
        if name not in self.OUTPUTS:
            raise InterfaceError("%s has no output %r (it has: %s)" % (
                self.NAME, name, ", ".join(sorted(self.OUTPUTS)) or "none"))

    def undriven(self):
        """The inputs that have no default and that nothing drives."""
        return self.inputs._undriven()

    # ---- the model's side --------------------------------------------------
    def send(self, port, arb_id, data, ext=False):
        self.ports[port]._send(Frame(self.clock.now(), arb_id, bytes(data),
                                     ext, self.NAME))

    def on_frame(self, port, frame):
        pass

    def _on_step(self, t, dt):
        pass

    def _on_emit(self, t):
        pass


def connect(src, output, dst, name=None):
    """Drive dst's input `name` (default: the same name) from src's output.
    The input reads the output's value at the moment dst asks for it."""
    src._known_output(output)               # its value may not be ready yet
    dst.inputs._link(name or output, lambda: getattr(src, output))


class Cadence(object):
    """The slots of a periodic frame. due(t) yields once per slot at or
    before t. At most max_catchup slots come in one call; when that many
    were due, the rest are dropped and the next slot is one period after t,
    so a late pass cannot build up a backlog."""

    def __init__(self, period, max_catchup, start=0.0):
        self.period = period
        self.max_catchup = max_catchup
        self.next_t = start

    def due(self, t):
        n = 0
        while self.next_t is not None and t >= self.next_t and n < self.max_catchup:
            self.next_t += self.period
            n += 1
            yield n
        if n >= self.max_catchup:
            self.next_t = t + self.period
