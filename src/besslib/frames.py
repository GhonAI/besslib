"""The one data contract of besslib: column names, units and the sign convention.

Every function in ``besslib.soh`` reads a *frame*: a pandas DataFrame with a sorted,
timezone-naive ``DatetimeIndex`` and the columns below. ``besslib.sim`` (A2) writes
the same format.

Sign convention
---------------
Positive ``current_a`` and positive ``power_w`` mean **charging**: energy flows into
the battery and its state of charge rises. Discharging is negative.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

#: Most points of ``PackSpec.ocv_curve`` (the estimator core keeps the curve in a table of this size).
OCV_CURVE_MAX_POINTS = 101

#: Required columns and their units.
REQUIRED = {
    "voltage_v": "V, at the battery terminals",
    "current_a": "A, positive = charging",
    "power_w": "W, positive = charging",
    "temp_pack_c": "degrees C, battery pack",
}

#: Optional columns and their units.
OPTIONAL = {
    "temp_ambient_c": "degrees C, room or ambient",
    "interpolated": "bool, True where the value was filled in, not measured",
}


class FrameError(ValueError):
    """The DataFrame does not follow the besslib frame format."""


def check_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Return ``frame`` unchanged if it follows the format; raise ``FrameError`` if not."""
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise FrameError("the index must be a DatetimeIndex")
    if frame.index.tz is not None:
        raise FrameError("the index must be timezone-naive")
    missing = [name for name in REQUIRED if name not in frame.columns]
    if missing:
        raise FrameError(f"missing columns: {', '.join(missing)}")
    if not frame.index.is_monotonic_increasing:
        raise FrameError("the index must be sorted by time")
    if frame.index.has_duplicates:
        raise FrameError("the index has duplicate timestamps")
    return frame


@dataclass(frozen=True)
class PackSpec:
    """What is known about a battery pack from its documents, not from its data.

    ``reference_capacity_ah`` is the value every state-of-health share is divided by.
    besslib prints it with every share, because the same pack can read 100 % or 65 %
    depending on the reference chosen.

    ``voltage_max_v`` and ``voltage_min_v`` are the documented limits of the whole pack (V, at
    its terminals). With both, the capacity estimate checks that the full and empty levels it
    finds lie near them (``CapacityConfig.limits_share``); without them it cannot. A limit that
    is not a positive number, limits in the wrong order, or a limit on the wrong side of the
    nominal voltage (``nominal_voltage_v`` when given, else ``1000 * nominal_energy_kwh /
    nominal_capacity_ah``) raise ``ValueError``.

    ``ocv_curve`` (version 0.5) is the documented relaxed voltage of one cell against its state of
    charge: pairs ``(state of charge, volts)`` from state of charge 0 to 1, both rising, 2 to
    ``OCV_CURVE_MAX_POINTS`` points; between them the curve is read as straight lines.
    ``ocv_hysteresis_v`` is the documented largest half-width of the cell's hysteresis around that
    curve (V per cell; 0 for a chemistry without one). One needs the other. With a curve, the capacity
    estimate reads the state of charge of every rest from its relaxed voltage
    (``CapacityConfig.partial_window``), so it needs no full or empty rest; the capacity it gives is
    the one between state of charge 0 and 1 of this curve. A curve that is not of one cell (its range
    times ``cells_in_series`` does not hold the pack's nominal voltage), not rising, not from 0 to 1, or
    a hysteresis that is not a finite number of volts at or above 0 raise ``ValueError``.
    """

    nominal_capacity_ah: float
    nominal_energy_kwh: float
    cells_in_series: int
    cells_in_parallel: int = 1
    chemistry: str = ""
    nominal_voltage_v: float | None = None
    voltage_max_v: float | None = None
    voltage_min_v: float | None = None
    reference_capacity_ah: float | None = None
    date_of_manufacture: date | None = None
    date_put_into_service: date | None = None
    name: str = ""
    extra: dict = field(default_factory=dict, compare=False)
    ocv_curve: tuple | None = None  # version 0.5
    ocv_hysteresis_v: float | None = None  # version 0.5

    def __post_init__(self) -> None:
        if self.nominal_capacity_ah <= 0 or self.nominal_energy_kwh <= 0:
            raise ValueError("nominal capacity and energy must be positive")
        if self.cells_in_series < 1 or self.cells_in_parallel < 1:
            raise ValueError("cell counts must be at least 1")
        if self.reference_capacity_ah is None:
            object.__setattr__(self, "reference_capacity_ah", self.nominal_capacity_ah)
        self._check_limits()
        self._check_curve()

    def _check_limits(self) -> None:
        """The documented voltage limits: finite, positive, in order, and of the whole pack.

        The pack's nominal voltage lies inside its voltage window; a limit on the wrong side of it
        is not the pack's (a limit of one cell given for the pack is the usual slip). The nominal
        voltage is ``nominal_voltage_v`` when given, else ``1000 * nominal_energy_kwh /
        nominal_capacity_ah`` (a usable energy below the nominal one gives a lower value)."""
        limits = {"voltage_max_v": self.voltage_max_v, "voltage_min_v": self.voltage_min_v}
        for name, value in limits.items():
            if value is not None and not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be a positive number of volts, not {value!r}")
        given = self.nominal_voltage_v
        if given is not None and not (math.isfinite(given) and given > 0):
            raise ValueError(f"nominal_voltage_v must be a positive number of volts, not {given!r}")
        nominal = given if given is not None else 1000.0 * self.nominal_energy_kwh / self.nominal_capacity_ah
        source = "nominal_voltage_v" if given is not None else "nominal energy over nominal capacity"
        if self.voltage_max_v is not None and self.voltage_min_v is not None and not self.voltage_max_v > self.voltage_min_v:
            raise ValueError(f"voltage_max_v ({self.voltage_max_v} V) must lie above voltage_min_v ({self.voltage_min_v} V)")
        if self.voltage_max_v is not None and not self.voltage_max_v > nominal:
            raise ValueError(
                f"voltage_max_v ({self.voltage_max_v} V) lies at or below the pack's nominal voltage ({nominal:.4g} V, "
                f"{source}): the limits are of the whole pack, at its terminals, not of one cell"
            )
        if self.voltage_min_v is not None and not self.voltage_min_v < nominal:
            raise ValueError(
                f"voltage_min_v ({self.voltage_min_v} V) lies at or above the pack's nominal voltage ({nominal:.4g} V, "
                f"{source})"
            )

    def _nominal_v(self) -> float:
        given = self.nominal_voltage_v
        return given if given is not None else 1000.0 * self.nominal_energy_kwh / self.nominal_capacity_ah

    def _check_curve(self) -> None:
        """The documented cell curve and its hysteresis (version 0.5): both or neither; the curve from state of
        charge 0 to 1, both columns rising, of one cell; the hysteresis a finite number of volts at or above 0."""
        curve, hyst = self.ocv_curve, self.ocv_hysteresis_v
        if curve is None and hyst is None:
            return
        if curve is None or hyst is None:
            raise ValueError("ocv_curve and ocv_hysteresis_v go together: give both (a hysteresis of 0 is allowed) or neither")
        try:
            points = tuple((float(s), float(v)) for s, v in curve)
        except (TypeError, ValueError):
            raise ValueError("ocv_curve must be pairs (state of charge, volts)") from None
        if not 2 <= len(points) <= OCV_CURVE_MAX_POINTS:
            raise ValueError(f"ocv_curve needs 2 to {OCV_CURVE_MAX_POINTS} points, not {len(points)}")
        if not all(math.isfinite(s) and math.isfinite(v) and v > 0 for s, v in points):
            raise ValueError("ocv_curve must hold finite states of charge and positive volts")
        if points[0][0] != 0.0 or points[-1][0] != 1.0:
            raise ValueError("ocv_curve must run from state of charge 0 to 1")
        if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(points, points[1:])):
            raise ValueError("ocv_curve must rise: each point above the one before in state of charge and in volts")
        if not (isinstance(hyst, (int, float)) and math.isfinite(hyst) and hyst >= 0):
            raise ValueError(f"ocv_hysteresis_v must be a finite number of volts at or above 0, not {hyst!r}")
        nominal = self._nominal_v() / self.cells_in_series
        if not points[0][1] < nominal < points[-1][1]:
            raise ValueError(
                f"ocv_curve runs from {points[0][1]:.4g} V to {points[-1][1]:.4g} V and does not hold the nominal voltage of "
                f"one cell ({nominal:.4g} V, the pack's over cells_in_series): the curve is of one cell"
            )
        object.__setattr__(self, "ocv_curve", points)
        object.__setattr__(self, "ocv_hysteresis_v", float(hyst))
