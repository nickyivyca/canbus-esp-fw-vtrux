"""vtrux_models: the shared models and their common interface.

Put shared/models/python on sys.path, then import a model by its folder's
name:

    from vtrux_models import Clock, connect
    from vtrux_models.pack import Pack

This package holds the interface. The models are in shared/models/<model>/,
one folder each. The line below adds shared/models/ to this package's search
path, so shared/models/pack/ is vtrux_models.pack. No model is then a
top-level name such as `pack`, which a project's own files may use.

The interface is described in shared/models/MODELS.md.
"""

import os

__path__.append(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from .interface import (Cadence, CanPort, Clock, Frame, HostClock,  # noqa: E402
                        InterfaceError, Model, Signal, connect)

__all__ = ["Cadence", "CanPort", "Clock", "Frame", "HostClock",
           "InterfaceError", "Model", "Signal", "connect"]
