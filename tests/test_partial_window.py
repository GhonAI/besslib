"""Version 0.5: the partial window (a documented cell curve), the voltage meter's gain in the band, and the refusal
of a month without data.

The synthetic rests here are drawn on a known cell curve: each rest has a true state of charge, a relaxed voltage
read through the curve (with a voltage meter's gain and noise when asked), and the charge counted to it. The pairs,
the fit and the band are the library's.

The vectors in ``tests/vectors/`` (``rest_soc_v05.csv``, ``capacity_core_v05_pairs.csv``,
``capacity_core_v05_expected.csv``) are the core's inputs and outputs for the C port (A3):

    python tests/test_partial_window.py --write-v05-vectors
"""

from __future__ import annotations

import math
import struct
import sys
from dataclasses import replace
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest

from besslib.frames import OCV_CURVE_MAX_POINTS, PackSpec
from besslib.soh import _core
from besslib.soh.capacity import capacity_state_at, estimate_capacity, fade_rate, run_core
from besslib.soh.config import CapacityConfig
from besslib.soh.rests import partial_soc, partial_window, rest_chain, rest_pairs

VECTORS = Path(__file__).parent / "vectors"
Z90 = NormalDist().inv_cdf(0.95)
SERIES = 14
NOMINAL = 100.0
# An NMC-like cell curve every 0.05 (rising), and a flat LFP-like one.
_S = np.round(np.linspace(0.0, 1.0, 21), 2)
_V = 3.0 + 1.2 * _S - 0.35 * np.sin(np.pi * _S) * 0.5 + 0.05 * _S**2
CURVE = tuple(zip(_S.tolist(), _V.tolist()))
FLAT = tuple(zip(_S.tolist(), (3.2 + 0.08 * _S + 0.02 * (_S - 0.5) ** 3).tolist()))
SPEC = PackSpec(nominal_capacity_ah=NOMINAL, nominal_energy_kwh=NOMINAL * 3.6 * SERIES / 1000.0, cells_in_series=SERIES,
                ocv_curve=CURVE, ocv_hysteresis_v=0.0)
NO_CURVE = replace(SPEC, ocv_curve=None, ocv_hysteresis_v=None)
FLAT_SPEC = replace(SPEC, nominal_voltage_v=3.24 * SERIES, ocv_curve=FLAT, ocv_hysteresis_v=0.03)
CONFIG = CapacityConfig()


def curve_v(s):
    return np.interp(s, _S, _V)


def rest_table(seed=0, days=420, cap=100.0, fade_per_year=-2.0, beta=-0.6, gain=0.0, noise_v=0.0005, noise_q=0.05,
               flat=False, gap=None, start="2021-01-01", current_gain=0.0, soc=(0.2, 0.85)):
    """About three accepted rests a day at random states of charge in 0.2-0.85, as ``classify_rests`` writes them.

    The charge between rests is the true change of state of charge times the capacity at the time, plus the offset
    ``beta`` (Ah per day) and noise; ``gain`` is the voltage meter's gain error; ``gap`` (first, last day) leaves
    out the rests in that interval; ``current_gain`` the current sensor's, which scales every counted charge; ``soc``
    the range of the true states of charge."""
    rng = np.random.default_rng(seed)
    n = days * 3
    t = np.sort(rng.uniform(0.0, days, n))
    if gap is not None:
        t = t[(t < gap[0]) | (t > gap[1])]
        n = len(t)
    s = rng.uniform(soc[0], soc[1], n)
    c = cap + fade_per_year * t / 365.25
    dq = np.diff(s) * c[1:] + beta * np.diff(t) + rng.normal(0.0, noise_q, n - 1)
    charge = np.concatenate([[0.0], np.cumsum(dq)]) * (1.0 + current_gain)
    curve = FLAT if flat else CURVE
    v = np.interp(s, [p[0] for p in curve], [p[1] for p in curve])
    u = v * (1.0 + gain) + rng.normal(0.0, noise_v, n)
    throughput = np.concatenate([[0.0], np.cumsum(np.abs(dq) + 30.0)])
    start = pd.Timestamp(start) + pd.to_timedelta(t, unit="D")
    rests = pd.DataFrame({
        "start": start, "end": start + pd.Timedelta(minutes=150), "duration_min": 150.0, "truncated": False,
        "edge_v": u * SERIES, "edge_current_a": np.where(rng.uniform(size=n) > 0.5, 10.0, -10.0),
        "v_end": u * SERIES, "ocv_v": u * SERIES, "ocv_sigma_v": 0.001, "temp_pack_c": 25.0, "charge_ah": charge,
        "throughput_ah": throughput, "throughput_end_ah": throughput, "missing_s": 0.0, "interpolated_s": 0.0,
        "energy_in_wh": 0.0, "energy_out_wh": 0.0, "accepted": True,
    })
    rests["direction"] = np.where(rests["edge_current_a"] > 0, "charge", "discharge")
    rests["level_full_v"] = np.nan
    rests["level_empty_v"] = np.nan
    rests["kind"] = "other"
    return rests, s, c


def truth_at(times, start="2021-01-01", cap=100.0, fade_per_year=-2.0):
    days = (pd.DatetimeIndex(times) - pd.Timestamp(start)).total_seconds().to_numpy() / 86400.0
    return cap + fade_per_year * days / 365.25


# --- the documents -----------------------------------------------------------------------------


def test_the_curve_is_checked_as_the_limits_are():
    assert SPEC.ocv_curve == tuple((float(a), float(b)) for a, b in CURVE) and SPEC.ocv_hysteresis_v == 0.0
    base = dict(nominal_capacity_ah=NOMINAL, nominal_energy_kwh=5.04, cells_in_series=SERIES)
    PackSpec(**base, ocv_curve=[[0, 3.0], [1, 4.2]], ocv_hysteresis_v=0)  # lists are fine; 0 V of hysteresis too
    bad = [
        (dict(ocv_curve=CURVE), "go together"),
        (dict(ocv_hysteresis_v=0.0), "go together"),
        (dict(ocv_curve=CURVE, ocv_hysteresis_v=-0.01), "at or above 0"),
        (dict(ocv_curve=CURVE, ocv_hysteresis_v=float("nan")), "at or above 0"),
        (dict(ocv_curve=((0.0, 3.0), (0.9, 4.1)), ocv_hysteresis_v=0.0), "from state of charge 0 to 1"),
        (dict(ocv_curve=((0.0, 3.0), (0.5, 3.0), (1.0, 4.1)), ocv_hysteresis_v=0.0), "must rise"),
        (dict(ocv_curve=((0.0, 3.0), (0.6, 3.7), (0.5, 3.8), (1.0, 4.1)), ocv_hysteresis_v=0.0), "must rise"),
        (dict(ocv_curve=((0.0, 3.0),), ocv_hysteresis_v=0.0), "2 to"),
        (dict(ocv_curve=tuple((k / 101, 3.0 + k / 100) for k in range(101)) + ((1.0, 4.2),), ocv_hysteresis_v=0.0), "2 to"),
        (dict(ocv_curve=((0.0, 3.0 * SERIES), (1.0, 4.2 * SERIES)), ocv_hysteresis_v=0.0), "of one cell"),
        (dict(ocv_curve=((0.0, 3.0), ("a", 3.5), (1.0, 4.2)), ocv_hysteresis_v=0.0), "pairs"),
    ]
    for extra, match in bad:
        with pytest.raises(ValueError, match=match):
            PackSpec(**base, **extra)
    assert OCV_CURVE_MAX_POINTS == _core.CURVE_MAX == 101


def test_sim_spec_gives_a_valid_curve_for_every_preset():
    from besslib import sim

    for case in sim.case_names():
        data = sim.load_case(case)
        pack, _ = sim.build(data, 0)
        spec = sim.spec(data, pack)
        assert spec.ocv_curve[0][0] == 0.0 and spec.ocv_curve[-1][0] == 1.0, case
        assert spec.ocv_hysteresis_v >= 0.0
    lfp = sim.load_case("grid-duty", {"cell.preset": "lfp", "cell.scale_to_ah": 280.0, "pack.series": 16,
                                      "duty.capacity_ah": 280.0, "bms.v_cell_max": 3.6, "bms.v_cell_min": 2.8,
                                      "case.chemistry": "LFP", "case.nominal_cell_v": 3.2})
    pack, _ = sim.build(lfp, 0)
    spec = sim.spec(lfp, pack)
    assert spec.ocv_curve == tuple(zip(pack.cell.ocv_soc, pack.cell.ocv_v))  # the cell's own table
    assert spec.ocv_hysteresis_v == pytest.approx(0.041, abs=0.001)  # the largest half-width between 0.1 and 0.9


# --- the curve in the core -----------------------------------------------------------------------


def test_rest_soc_reads_the_curve_its_slope_and_its_gain():
    s, v = [0.0, 0.5, 1.0], [3.0, 3.5, 4.5]
    out = [0.0] * 3
    assert _core.rest_soc(3, s, v, 3.25, 0.01, 0.002, out) == 1
    assert out[0] == pytest.approx(0.25)
    assert out[1] == pytest.approx(math.hypot(0.01, 0.002 * 3.25) / 1.0)
    assert out[2] == pytest.approx(3.25 / 1.0)
    _core.rest_soc(3, s, v, 4.0, 0.0, 0.002, out)
    assert out[0] == pytest.approx(0.75) and out[1] == pytest.approx(0.002 * 4.0 / 2.0) and out[2] == pytest.approx(2.0)
    _core.rest_soc(3, s, v, 3.5, 0.0, 0.0, out)  # on a point: the segment above it
    assert out[0] == pytest.approx(0.5) and out[2] == pytest.approx(3.5 / 2.0) and out[1] == 0.0
    # across a knot: half the spread of the states over u +- d, not the local slope
    _core.rest_soc(3, s, v, 3.49, 0.05, 0.0, out)
    assert out[1] == pytest.approx(0.5 * ((0.5 + 0.04 / 2.0) - (3.44 - 3.0) / 1.0))
    for u in (2.9, 4.6, float("nan")):  # outside the curve, or no voltage: no state
        assert _core.rest_soc(3, s, v, u, 0.0, 0.002, out) == 0 and math.isnan(out[0]) and math.isnan(out[1])
    assert _core.rest_soc(3, s, v, 3.0, 0.0, 0.0, out) == 1 and out[0] == 0.0  # its ends are on it
    assert _core.rest_soc(1, s, v, 3.2, 0.0, 0.0, out) == 0
    # on a curve of 101 points the bounded search finds every segment
    big_s = np.linspace(0.0, 1.0, 101)
    big_v = 3.0 + big_s + 0.1 * big_s**2
    u = np.linspace(3.0, 4.1, 997)
    got = []
    for x in u:
        _core.rest_soc(101, big_s.tolist(), big_v.tolist(), float(x), 0.0, 0.0, out)
        got.append(out[0])
    np.testing.assert_allclose(got, np.interp(u, big_v, big_s), rtol=0, atol=1e-12)


def test_a_rest_read_on_the_steep_side_of_a_knot_is_not_used():
    """An LFP-like curve, flat up to 0.95 and steep above: a rest on the plateau whose voltage lies a hysteresis
    above the curve reads near the knee, where the local slope alone would let it pass."""
    knee = ((0.0, 2.6), (0.05, 3.2), (0.95, 3.32), (1.0, 3.6))
    spec = replace(SPEC, nominal_voltage_v=3.25 * SERIES, ocv_curve=knee, ocv_hysteresis_v=0.03)
    out = [0.0] * 3
    u = 3.32 + 0.02  # just above the knee
    _core.rest_soc(4, [p[0] for p in knee], [p[1] for p in knee], u, 0.03, CONFIG.voltage_gain_error / math.sqrt(3.0), out)
    local = math.hypot(0.03, CONFIG.voltage_gain_error / math.sqrt(3.0) * u) / ((3.6 - 3.32) / 0.05)
    assert local < CONFIG.pw_soc_sigma_max < out[1]
    rests, _, _ = rest_table(days=10)
    rests["ocv_v"] = u * SERIES
    assert not partial_soc(rests, spec, CONFIG)["soc_used"].any()


def test_the_rest_gate_separates_a_steep_curve_from_a_flat_one():
    rests, _, _ = rest_table(days=30)
    steep = partial_soc(rests, SPEC, CONFIG)
    assert steep["soc_used"].all() and steep["soc_sigma"].max() < CONFIG.pw_soc_sigma_max
    flat = partial_soc(rest_table(days=30, flat=True)[0], FLAT_SPEC, CONFIG)
    assert not flat["soc_used"].any() and flat["soc_sigma"].min() > CONFIG.pw_soc_sigma_max
    assert (partial_soc(rest_table(days=5)[0].assign(ocv_v=4.5 * SERIES), SPEC, CONFIG)["soc_used"] == False).all()  # noqa: E712
    rests.loc[rests.index[:5], "accepted"] = False
    assert not partial_soc(rests, SPEC, CONFIG)["soc_used"].iloc[:5].any()


def test_pairs_of_consecutive_used_rests():
    rests, s, _ = rest_table(days=20, noise_v=0.0)
    assert partial_window(SPEC, CONFIG) and not partial_window(NO_CURVE, CONFIG) and not partial_window(SPEC, CONFIG.v0_4())
    chain = rest_chain(rests, SPEC, CONFIG)
    pairs = rest_pairs(chain, CONFIG)
    assert (pairs["kind"] == "P").all() and len(pairs) == len(rests) - 1
    np.testing.assert_allclose(pairs["x"], np.diff(s), atol=1e-12)
    assert pairs["linked"].iloc[1:].eq(1).all()
    soc = partial_soc(rests, SPEC, CONFIG)
    sig = soc["soc_sigma"].to_numpy()
    np.testing.assert_allclose(pairs["sigma_x"], np.hypot(sig[:-1], sig[1:]))
    np.testing.assert_allclose(pairs["dx_dg"], np.diff(soc["soc_dg"].to_numpy()))
    # a rest left out by the gate does not break the link: its neighbours pair across it
    rests2 = rests.copy()
    kinked = replace(SPEC, ocv_curve=((0.0, 3.0), (0.5, 3.6), (0.9, 3.61), (1.0, 4.2)), ocv_hysteresis_v=0.0)
    rests2.loc[5, "ocv_v"] = 3.605 * SERIES  # on the flat part of this curve
    used = partial_soc(rests2, kinked, CONFIG)["soc_used"].to_numpy()
    assert not used[5] and used[4] and used[6]
    p2 = rest_pairs(rest_chain(rests2, kinked, CONFIG), CONFIG)
    assert len(p2) == used.sum() - 1
    assert ((p2["t_start"] == rests2["start"].iloc[4]) & (p2["t_end"] == rests2["start"].iloc[6]) & (p2["linked"] == 1)).any()
    # a long gap breaks it
    gap, _, _ = rest_table(days=60, gap=(20, 35), noise_v=0.0)
    p3 = rest_pairs(rest_chain(gap, SPEC, CONFIG), CONFIG)
    assert len(p3) == len(gap) - 2 and p3["dt_days"].max() < CONFIG.max_link_days


def test_without_the_partial_window_the_pairs_are_release_04s():
    rests, _, _ = rest_table(days=20)
    a = rest_pairs(rest_chain(rests, NO_CURVE, CONFIG), CONFIG)
    b = rest_pairs(rest_chain(rests, SPEC, CONFIG.v0_4()), CONFIG.v0_4())
    assert len(a) == len(b) == 0 and list(a.columns) == list(b.columns)  # no full or empty rest in this table


# --- the fit -------------------------------------------------------------------------------------


def test_exact_recovery_without_noise():
    rests, _, _ = rest_table(days=400, noise_v=0.0, noise_q=0.0)
    at = pd.date_range("2021-02-28", periods=12, freq="ME")
    table = estimate_capacity(None, SPEC, rests=rests, at=at)
    assert (table["status"] == "estimated").all()
    np.testing.assert_allclose(table["capacity_ah"], truth_at(at), rtol=1e-9)
    np.testing.assert_allclose(table["offset_current_a"], 0.6 / 24.0, rtol=1e-6)
    assert (table["terms"] == "C+beta+r").all() and np.isnan(table["ref_full_v"]).all()


def test_batch_path_equals_core():
    rests, _, _ = rest_table(seed=3, days=300, gain=0.002)
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    at = pd.date_range("2021-01-31", periods=10, freq="ME")
    step = run_core(pairs, SPEC, CONFIG, at)
    batch = estimate_capacity(None, SPEC, pairs=pairs, at=at)
    for e, (_, row) in zip(step, batch.iterrows()):
        assert _core.STATUS_TEXT[e.status] == row["status"]
        if e.status == _core.OK:
            assert e.theta[_core.I_C] == pytest.approx(row["capacity_ah"], rel=1e-10)
            assert e.low == pytest.approx(row["capacity_ah_low"], rel=1e-9)
            assert e.high == pytest.approx(row["capacity_ah_high"], rel=1e-9)
    state = capacity_state_at(pairs, SPEC, CONFIG, float((at[-1] - pd.Timestamp("2000-01-01")).days))
    assert any(v != 0.0 for v in state.gv0) and any(v != 0.0 for v in state.gv1)


def _sigma_c(pairs, at, voltage_gain):
    t = float((pd.Timestamp(at) - pd.Timestamp("2000-01-01")).total_seconds() / 86400.0)
    state = capacity_state_at(pairs, SPEC, CONFIG, t)
    gain = CONFIG.gain_error / math.sqrt(3.0)
    return _core.solve(state, t, Z90, gain, CONFIG.min_cross, 0.0, 1.0, 0.0, 2.0, voltage_gain)


def test_the_voltage_term_is_the_first_order_change_of_the_estimate():
    """Without noise the fit is exact, so the term's first-order change equals the change of a refit at a small
    gain, to second order."""
    rests, _, _ = rest_table(seed=5, days=400, noise_v=0.0, noise_q=0.0)
    at = pd.Timestamp("2022-01-31")
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    unit = 1e-3
    off, on = _sigma_c(pairs, at, 0.0), _sigma_c(pairs, at, unit)
    assert off.status == on.status == _core.OK and on.theta == off.theta
    deriv = math.sqrt(on.sigma[_core.I_C] ** 2 - off.sigma[_core.I_C] ** 2) / unit
    g = 1e-5
    moved = rests.assign(ocv_v=rests["ocv_v"] * (1.0 + g))
    refit = estimate_capacity(None, SPEC, rests=moved, at=[at])["capacity_ah"].iloc[0]
    assert abs(refit - off.theta[_core.I_C]) / g == pytest.approx(deriv, rel=1e-3)
    assert deriv > 10.0  # Ah per unit of gain: about the capacity times u / slope / span
    # the band carries it with the normal quantile, in quadrature with the rest
    table = estimate_capacity(None, SPEC, pairs=pairs, at=[at]).iloc[0]
    k = _core.t_quantile(Z90, off.dof)
    s_main2 = off.sigma[_core.I_C] ** 2 - (CONFIG.gain_error / math.sqrt(3.0) * off.theta[_core.I_C]) ** 2
    vg = CONFIG.voltage_gain_error / math.sqrt(3.0) * deriv
    half = math.sqrt(k * k * s_main2 + Z90**2 * ((CONFIG.gain_error / math.sqrt(3.0) * off.theta[_core.I_C]) ** 2 + vg**2))
    assert table["capacity_ah_high"] - table["capacity_ah"] == pytest.approx(half, rel=1e-9)


def test_band_holds_a_fading_capacity_under_a_voltage_gain():
    """Rests at random states, a voltage meter's gain drawn within its stated 0.25 % and a current sensor's within its
    0.5 % (both uniform, as the band reads them), noise on both: the band holds the truth at the date in about 90 %
    of the records."""
    held, n = 0, 0
    rng = np.random.default_rng(11)
    at = pd.Timestamp("2022-01-31")
    for seed in range(120):
        gain, current = float(rng.uniform(-0.0025, 0.0025)), float(rng.uniform(-0.005, 0.005))
        rests, _, _ = rest_table(seed=100 + seed, days=400, gain=gain, noise_v=0.0006, noise_q=0.3, current_gain=current)
        row = estimate_capacity(None, SPEC, rests=rests, at=[at]).iloc[0]
        truth = truth_at([at])[0]
        n += 1
        held += row["capacity_ah_low"] <= truth <= row["capacity_ah_high"]
    assert 0.83 <= held / n <= 0.99


def test_fade_rate_from_partial_pairs():
    rests, _, _ = rest_table(seed=7, days=700, fade_per_year=-3.0)
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    out = fade_rate(pairs, SPEC, CONFIG, n_boot=0)
    assert out["status"] == "estimated" and out["n_same_kind"] == 0
    assert out["rate_points_per_year_low"] <= -3.0 <= out["rate_points_per_year_high"]


# --- the refusals --------------------------------------------------------------------------------


def test_rests_where_the_curve_is_too_flat_are_refused_with_the_reason():
    flat_spec = FLAT_SPEC
    rests, _, _ = rest_table(days=200, flat=True)
    table = estimate_capacity(None, flat_spec, rests=rests, at=pd.date_range("2021-01-31", periods=6, freq="ME"))
    assert (table["status"] == _core.STATUS_TEXT[_core.TOO_FLAT]).all()
    assert _core.STATUS_TEXT[_core.TOO_FLAT] == (
        "not possible from this data: the rests lie where the given curve is too flat for its hysteresis")
    # with pairs alone the rests are not known: too few events
    pairs = rest_pairs(rest_chain(rests, flat_spec, CONFIG), CONFIG)
    assert len(pairs) == 0
    alone = estimate_capacity(None, flat_spec, pairs=pairs, at=["2021-03-31"])
    assert alone["status"].iloc[0] == _core.STATUS_TEXT[_core.TOO_FEW_EVENTS]
    # the level rules of full and empty rests do not apply: no level, yet an estimate in the first year
    rests, _, _ = rest_table(days=200)
    early = estimate_capacity(None, SPEC, rests=rests, at=["2021-03-31"])
    assert early["status"].iloc[0] == "estimated"


def test_a_month_without_data_is_refused():
    rests, _, _ = rest_table(days=400, gap=(150, 215))
    at = pd.date_range("2021-01-31", periods=13, freq="ME")
    months = pd.DatetimeIndex(rests["start"]).to_period("M").unique().to_timestamp()
    table = estimate_capacity(None, SPEC, rests=rests, at=at, months_with_data=months)
    empty = ~pd.PeriodIndex(at, freq="M").isin(pd.PeriodIndex(months, freq="M"))
    assert empty.sum() == 2  # June and July 2021: no rest at all
    assert (table.loc[empty, "status"] == _core.STATUS_TEXT[_core.NO_DATA]).all()
    assert (table.loc[~empty, "status"] == "estimated").all()
    assert _core.STATUS_TEXT[_core.NO_DATA] == "not possible from this data: no data in this month"
    # release 0.4.0 carries the fit across; without the months the rule is not checked
    old = estimate_capacity(None, SPEC, rests=rests, at=at, months_with_data=months, config=CONFIG.v0_4().with_(
        partial_window=True, voltage_gain_error=0.0025, pw_soc_sigma_max=0.04))
    assert (old["status"] == "estimated").all()
    assert (estimate_capacity(None, SPEC, rests=rests, at=at)["status"] == "estimated").all()
    # a date refused for another reason keeps it
    few = rest_table(days=400, gap=(20, 400))[0]
    late = estimate_capacity(None, SPEC, rests=few, at=["2021-12-31"], months_with_data=["2021-01-01"])
    assert late["status"].iloc[0] != _core.STATUS_TEXT[_core.NO_DATA] and late["status"].iloc[0].startswith("not possible")


def _attenuation(pairs, t_days, config=CONFIG):
    state = capacity_state_at(pairs, SPEC, config, t_days)
    return state.sxs / state.a[0]


def test_rests_too_close_together_are_refused_by_the_resolution_rule():
    """Rests within 0.01 of each other in state of charge: the read changes lie within their own uncertainty, so the
    fit's attenuation exceeds 1 / z^2 and every month end the fit would estimate is refused, with D127's text."""
    rests, _, _ = rest_table(seed=4, days=200, soc=(0.80, 0.81), gain=0.0015)
    at = pd.date_range("2021-01-31", periods=6, freq="ME")
    on = estimate_capacity(None, SPEC, rests=rests, at=at)
    off = estimate_capacity(None, SPEC, rests=rests, at=at, config=CONFIG.with_(pw_resolution=False))
    text = _core.STATUS_TEXT[_core.UNRESOLVED]
    assert text == ("not possible from this data: the rests the given curve reads lie too close together in state of "
                    "charge for their uncertainty")
    assert (off["status"] == "estimated").all() and (on["status"] == text).all()
    assert on["capacity_ah"].isna().all() and on["capacity_ah_low"].isna().all()
    days_at = ((at - pd.Timestamp("2000-01-01")).total_seconds() / 86400.0).to_numpy()
    assert all(_attenuation(on.attrs["pairs"], float(t)) > 1.0 / Z90**2 for t in days_at)


def test_the_resolution_rule_only_refuses():
    """Rests spread over 0.2-0.85: the attenuation is far below 1 / z^2 and the table is the one without the rule."""
    rests, _, _ = rest_table(seed=3, days=300, gain=0.002)
    at = pd.date_range("2021-01-31", periods=10, freq="ME")
    on = estimate_capacity(None, SPEC, rests=rests, at=at)
    off = estimate_capacity(None, SPEC, rests=rests, at=at, config=CONFIG.with_(pw_resolution=False))
    pd.testing.assert_frame_equal(on, off)
    assert (on["status"] == "estimated").sum() >= 9
    t = float(((at[-1] - pd.Timestamp("2000-01-01")).total_seconds()) / 86400.0)
    assert _attenuation(on.attrs["pairs"], t) < 0.01


def test_the_resolution_rule_in_the_core():
    """The step path keeps the same sum as the batch path; the core refuses exactly where z^2 sxs > a[0]; a solve
    without ``resolution`` never sees the rule; release 0.4.0's settings have it off."""
    rests, _, _ = rest_table(seed=4, days=420, soc=(0.80, 0.81))
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    t, x, dt, q, sq, sx, linked = (pairs[c].to_numpy() for c in ("t_end", "x", "dt_days", "q_ah", "sigma_q_ah",
                                                                  "sigma_x", "linked"))
    td = ((pd.DatetimeIndex(t) - pd.Timestamp("2000-01-01")).total_seconds() / 86400.0).to_numpy()
    state = _core.capacity_state(NOMINAL, CONFIG.tau_days, 1, 0, 2, 1)
    for k in range(len(td)):
        _core.update(state, float(td[k]), float(x[k]), float(dt[k]), float(q[k]), float(sq[k]), float(sx[k]),
                     int(linked[k]), 0.0, 0.0, _core.PAIR_PARTIAL, 0.0)
    batch = capacity_state_at(pairs, SPEC, CONFIG, float(td[-1]))
    assert state.sxs == pytest.approx(batch.sxs, rel=1e-12) and state.a[0] == pytest.approx(batch.a[0], rel=1e-12)
    z_edge = math.sqrt(state.a[0] / state.sxs)
    gain = CONFIG.gain_error / math.sqrt(3.0)

    def status(z, resolution=1):
        return _core.solve(state, float(td[-1]), z, gain, 3.0, 0.0, 1.0, 0.0, 2.0, 0.0, resolution).status

    assert status(z_edge * (1.0 + 1e-9)) == _core.UNRESOLVED and status(z_edge * (1.0 - 1e-9)) == _core.OK
    assert status(z_edge * 2.0, resolution=0) == _core.OK
    est = _core.solve(state, float(td[-1]), Z90, gain, 3.0, 0.0, 1.0, 0.0, 2.0, 0.0, 1)
    assert est.status == _core.UNRESOLVED and math.isfinite(est.theta[_core.I_C]) and est.low < est.high
    assert CapacityConfig().v0_4().pw_resolution is False and CapacityConfig().pw_resolution is True
    state.sxs = state.a[0] / 4.0  # exactly at the limit with z = 2 (both scalings exact in binary): not refused
    assert 2.0 * 2.0 * state.sxs == state.a[0] and status(2.0) == _core.OK


def test_the_full_empty_fit_never_takes_the_rule(monkeypatch):
    """``capacity._solve`` passes the rule (and the voltage gain) to the partial window's solve only: the fits of full and
    empty rests keep release 0.4.0's call."""
    from besslib.soh import capacity as module

    seen = []
    monkeypatch.setattr(module._core, "solve", lambda *args: seen.append(args))
    module._solve(None, 0.0, Z90, CONFIG, partial=False)
    module._solve(None, 0.0, Z90, CONFIG, partial=True)
    module._solve(None, 0.0, Z90, CONFIG.with_(pw_resolution=False), partial=True)
    assert [len(a) for a in seen] == [9, 11, 11] and seen[1][10] == 1 and seen[2][10] == 0


def test_the_resolution_rule_refuses_the_fade_rate_too():
    """The fade rate from partial pairs takes the rule (D128 Q1): the record of rests within 0.80-0.81 gives no rate,
    with D127's text, where the fit without the rule gives one; a record spread over 0.2-0.85 keeps its rate unchanged."""
    text = _core.STATUS_TEXT[_core.UNRESOLVED]
    rests, _, _ = rest_table(seed=4, days=420, soc=(0.80, 0.81))
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    on = fade_rate(pairs, SPEC, CONFIG, n_boot=0)
    off = fade_rate(pairs, SPEC, CONFIG.with_(pw_resolution=False), n_boot=0)
    assert off["status"] == "estimated" and math.isfinite(off["rate_points_per_year"])
    assert on["status"] == text
    assert all(math.isnan(on[k]) for k in ("rate_points_per_year", "rate_points_per_year_low",
                                           "rate_points_per_year_high"))
    rests, _, _ = rest_table(seed=7, days=700, fade_per_year=-3.0)
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    on = fade_rate(pairs, SPEC, CONFIG, n_boot=50)
    off = fade_rate(pairs, SPEC, CONFIG.with_(pw_resolution=False), n_boot=50)
    assert on["status"] == "estimated"
    del on["config_hash"], off["config_hash"]
    pd.testing.assert_series_equal(pd.Series(on, dtype=object), pd.Series(off, dtype=object), check_exact=True)


def test_the_frame_gives_the_months_with_data():
    from besslib.soh import capacity as module

    index = pd.date_range("2021-01-01", periods=10, freq="D").append(pd.date_range("2021-03-01", periods=10, freq="D"))
    frame = pd.DataFrame({"voltage_v": 50.0, "current_a": 0.0, "power_w": 0.0, "temp_pack_c": 25.0}, index=index)
    rests, _, _ = rest_table(days=100)
    table = module.estimate_capacity(frame, SPEC, rests=rests, at=pd.date_range("2021-01-31", periods=3, freq="ME"))
    assert list(table["status"] == _core.STATUS_TEXT[_core.NO_DATA]) == [False, True, False]


def test_pairs_that_do_not_match_the_settings_are_refused():
    rests, _, _ = rest_table(days=30)
    pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
    with pytest.raises(ValueError, match="do not match"):
        estimate_capacity(None, NO_CURVE, pairs=pairs, at=["2021-01-31"])


def test_the_efficiency_loops_ignore_the_curve():
    """A3 runs between full and empty rests: a documented curve does not take its loops away."""
    from besslib.soh.rests import rest_chain as chain

    rests, _, _ = rest_table(days=40)
    rests.loc[::3, "kind"] = "full"
    rests.loc[1::3, "kind"] = "empty"
    a = chain(rests, NO_CURVE, CONFIG)
    b = chain(rests, SPEC, CONFIG, partial=False)
    assert a.equals(b) and set(a["kind"]) == {"full", "empty"}


def test_the_record_names_the_curve():
    from besslib.soh import record

    assert "state of charge 0 and 1 of the cell curve" in record._A1_LABELS["curve"]
    assert "documented hysteresis" in record._METHODS["A1 curve"] and "voltage sensors' gain" in record._METHODS["A1 curve"]
    assert "too close together in state of charge for their uncertainty" in record._METHODS["A1 curve"]


# --- the saved vectors of version 0.5 (for A3) -------------------------------------------------


def _to_f32(state):
    def r(v):
        return struct.unpack("f", struct.pack("f", v))[0] if math.isfinite(v) and abs(v) < 3e38 else v

    for name in state.__slots__:
        v = getattr(state, name)
        if isinstance(v, float):
            setattr(state, name, r(v))
        elif isinstance(v, list):
            setattr(state, name, [r(e) for e in v])


_PAIR_COLUMNS = ["record", "t_days", "x", "dt_days", "q_ah", "sigma_q_ah", "sigma_x", "linked", "kind", "dx_dg"]
_OUT = ("status", "low", "high", "chi2", "dof", "birge", "rho", "m", "m_cross", "m_same", "terms", "p", "dof_beta",
        *(f"theta{i}" for i in range(_core.P_MAX)), *(f"sigma{i}" for i in range(_core.P_MAX)))
_SETTINGS = ("record", "fit", "tau_days", "trend", "band", "plausibility", "voltage_gain", "resolution")


def _v05_vector_inputs():
    """Pairs of the partial window from two synthetic records, and the curve's vectors: voltages across the NMC-like
    curve, below and above it, with a hysteresis. Record 0: rests over 0.2-0.85 with a voltage gain and a long gap.
    Record 1: rests within 0.80-0.81, whose read changes lie within their own uncertainty, for the resolution rule
    (``resolution`` 1 refuses there, 0 gives the fit's numbers). Record 2: rests within 0.80-0.82, whose z^2 times the
    attenuation crosses 1 (about 1.3 early, 0.8 later), so the vectors pin the rule's limit. Record 3: as record 1
    over 420 days, for the fade rate under the rule."""
    frames = []
    for record, kw in ((0, dict(seed=46, days=500, gain=0.0015, gap=(240, 262))),
                       (1, dict(seed=4, days=200, gain=0.0015, soc=(0.80, 0.81))),
                       (2, dict(seed=4, days=200, gain=0.0015, soc=(0.80, 0.82))),
                       (3, dict(seed=4, days=420, gain=0.0015, soc=(0.80, 0.81)))):
        rests, _, _ = rest_table(**kw)
        pairs = rest_pairs(rest_chain(rests, SPEC, CONFIG), CONFIG)
        frames.append(pd.DataFrame({
            "record": record,
            "t_days": ((pairs["t_end"] - pd.Timestamp("2000-01-01")).dt.total_seconds() / 86400.0).to_numpy(),
            "x": pairs["x"], "dt_days": pairs["dt_days"], "q_ah": pairs["q_ah"], "sigma_q_ah": pairs["sigma_q_ah"],
            "sigma_x": pairs["sigma_x"], "linked": pairs["linked"], "kind": _core.PAIR_PARTIAL, "dx_dg": pairs["dx_dg"],
        }))
    inputs = pd.concat(frames, ignore_index=True)
    first = inputs[inputs["record"] == 0]
    at = first["t_days"].iloc[[2, 10, 60, 300, 700, 701, 900, 1200, len(first) - 1]].to_numpy() + 0.25
    vg = CONFIG.voltage_gain_error / math.sqrt(3.0)
    settings = [(0, "capacity", 180.0, 1, 2, 1, vg, 1), (0, "capacity", 180.0, 1, 2, 1, 0.0, 1),
                (0, "capacity", 60.0, 0, 2, 1, vg, 1), (0, "capacity", 180.0, 1, 1, 0, vg, 1),
                (0, "fade", 0.0, 1, 2, 1, vg, 1)]
    queries = [s + (a,) for s in settings for a in at]
    second = inputs[inputs["record"] == 1]
    at = second["t_days"].iloc[[2, 30, 150, 300, len(second) - 1]].to_numpy() + 0.25
    queries += [(1, "capacity", 180.0, 1, 2, 1, vg, r, a) for r in (1, 0) for a in at]
    third = inputs[inputs["record"] == 2]
    at = third["t_days"].iloc[[10, 20, 30, 45, 60, 90, 150, 300, len(third) - 1]].to_numpy() + 0.25
    queries += [(2, "capacity", 180.0, 1, 2, 1, vg, r, a) for r in (1, 0) for a in at]
    fourth = inputs[inputs["record"] == 3]
    at = fourth["t_days"].iloc[[len(fourth) - 40, len(fourth) - 1]].to_numpy() + 0.25
    queries += [(3, "fade", 0.0, 1, 2, 1, vg, r, a) for r in (1, 0) for a in at]
    queries = pd.DataFrame(queries, columns=_SETTINGS + ("t_days",))
    u = np.concatenate([[2.9, 3.0], np.linspace(3.01, 4.18, 40), [_V[-1], 4.4, float("nan")]])
    curve = pd.DataFrame({"u": u, "hysteresis_v": 0.012, "gain_sigma": vg})
    return inputs[_PAIR_COLUMNS], queries, curve


def _v05_vector_outputs(inputs: pd.DataFrame, queries: pd.DataFrame, rounder=None) -> pd.DataFrame:
    rows = []
    for key, group in queries.groupby(list(_SETTINGS), sort=False):
        setting = dict(zip(_SETTINGS, key))
        pairs = inputs[inputs["record"] == setting["record"]]
        t0 = float(pairs["t_days"].iloc[0])
        if setting["fit"] == "fade":
            state = _core.fade_state(NOMINAL, t0, 0, int(setting["band"]), int(setting["plausibility"]), 1)
        else:
            state = _core.capacity_state(NOMINAL, float(setting["tau_days"]), int(setting["trend"]), 0,
                                         int(setting["band"]), int(setting["plausibility"]))
        k = 0
        for at in group["t_days"]:
            while k < len(pairs) and pairs["t_days"].iloc[k] <= at:
                r = pairs.iloc[k]
                _core.update(state, float(r["t_days"]), float(r["x"]), float(r["dt_days"]), float(r["q_ah"]),
                             float(r["sigma_q_ah"]), float(r["sigma_x"]), int(r["linked"]), 0.0, 0.0, int(r["kind"]),
                             float(r["dx_dg"]))
                if rounder is not None:
                    rounder(state)
                k += 1
            e = _core.solve(state, float(at), Z90, CONFIG.gain_error / math.sqrt(3.0), 3.0, 0.0, 1.0, 0.0, 2.0,
                            float(setting["voltage_gain"]), int(setting["resolution"]))
            row = dict(setting, t_days=at, status=e.status, low=e.low, high=e.high, chi2=e.chi2, dof=e.dof,
                       birge=e.birge, rho=e.rho, m=e.m, m_cross=e.m_cross, m_same=e.m_same, terms=e.terms, p=e.p,
                       dof_beta=e.dof_beta)
            for i in range(_core.P_MAX):
                row[f"theta{i}"] = e.theta[i]
                row[f"sigma{i}"] = e.sigma[i]
            rows.append(row)
    return pd.DataFrame(rows)[[*_SETTINGS, "t_days", *_OUT]]


def _curve_outputs(curve: pd.DataFrame) -> pd.DataFrame:
    out = [0.0] * 3
    rows = []
    for _, r in curve.iterrows():
        ok = _core.rest_soc(len(_S), _S.tolist(), _V.tolist(), float(r["u"]), float(r["hysteresis_v"]),
                            float(r["gain_sigma"]), out)
        rows.append({**r.to_dict(), "ok": ok, "soc": out[0], "soc_sigma": out[1], "soc_dg": out[2]})
    return pd.DataFrame(rows)


def write_v05_vectors() -> None:
    inputs, queries, curve = _v05_vector_inputs()
    inputs.to_csv(VECTORS / "capacity_core_v05_pairs.csv", index=False, float_format="%.17g")
    _v05_vector_outputs(inputs, queries).to_csv(VECTORS / "capacity_core_v05_expected.csv", index=False, float_format="%.17g")
    pd.DataFrame({"soc": _S, "volts": _V}).to_csv(VECTORS / "rest_soc_v05_curve.csv", index=False, float_format="%.17g")
    _curve_outputs(curve).to_csv(VECTORS / "rest_soc_v05.csv", index=False, float_format="%.17g")


def _read(path: Path) -> pd.DataFrame:
    """The saved vectors, read exactly (as ``test_core._read_vectors``)."""
    if int(pd.__version__.split(".")[0]) < 3:
        return pd.read_csv(path, float_precision="round_trip")
    return pd.read_csv(path)


def test_saved_v05_vectors():
    inputs = _read(VECTORS / "capacity_core_v05_pairs.csv")
    expected = _read(VECTORS / "capacity_core_v05_expected.csv")
    got = _v05_vector_outputs(inputs, expected[[*_SETTINGS, "t_days"]])
    for col in ("status", "terms", "p"):
        assert (got[col].to_numpy() == expected[col].to_numpy()).all(), col
    for col in _OUT:
        if col not in ("status", "terms", "p"):
            np.testing.assert_allclose(got[col].to_numpy(float), expected[col].to_numpy(float), rtol=1e-9, atol=1e-9,
                                       equal_nan=True)
    ok = expected[expected["status"] == _core.OK]
    assert set(ok["fit"]) == {"capacity", "fade"} and (ok["m_same"] == 0).all()
    first = expected[expected["record"] == 0]
    assert not (first["status"] == _core.UNRESOLVED).any()  # the rule does not touch rests spread over 0.2-0.85
    second = expected[expected["record"] == 1]
    on, off = second[second["resolution"] == 1].reset_index(), second[second["resolution"] == 0].reset_index()
    assert len(on) == len(off) > 0 and (on["status"] == _core.UNRESOLVED).sum() >= 4
    hit = (on["status"] == _core.UNRESOLVED).to_numpy()
    assert (off["status"][hit] == _core.OK).all() and (on["status"][~hit] == off["status"][~hit]).all()
    np.testing.assert_array_equal(on["theta0"][hit], off["theta0"][hit])  # it only refuses
    for record, fit in ((2, "capacity"), (3, "fade")):  # across the limit; the fade rate takes the rule
        rows = expected[(expected["record"] == record) & (expected["fit"] == fit)]
        on, off = rows[rows["resolution"] == 1].reset_index(), rows[rows["resolution"] == 0].reset_index()
        hit = (on["status"] == _core.UNRESOLVED).to_numpy()
        assert len(on) == len(off) > 0 and hit.any() and (off["status"][hit] == _core.OK).all()
        assert (on["status"][~hit] == off["status"][~hit]).all()
        assert fit == "fade" or (on["status"][~hit] == _core.OK).any()
    cap = ok[(ok["record"] == 0) & (ok["fit"] == "capacity") & (ok["tau_days"] == 180.0) & (ok["band"] == 2)]
    on, off = cap[cap["voltage_gain"] > 0].reset_index(), cap[cap["voltage_gain"] == 0].reset_index()
    assert len(on) == len(off) > 0 and (on["theta0"] == off["theta0"]).all()
    assert ((on["high"] - on["low"]) > (off["high"] - off["low"])).all()
    assert (expected["status"] != _core.OK).any()  # the first queries have too few pairs
    table = _read(VECTORS / "rest_soc_v05_curve.csv")
    np.testing.assert_array_equal(table["soc"], _S)
    np.testing.assert_array_equal(table["volts"], _V)
    curve = _read(VECTORS / "rest_soc_v05.csv")
    again = _curve_outputs(curve[["u", "hysteresis_v", "gain_sigma"]])
    for col in ("ok", "soc", "soc_sigma", "soc_dg"):
        np.testing.assert_allclose(again[col].to_numpy(float), curve[col].to_numpy(float), rtol=1e-12, atol=0, equal_nan=True)


def v05_float32_errors() -> dict:
    """The largest relative error of the capacity (and the rate) and of the band's width, 32-bit state against
    64-bit, over the rows both estimate; and the rows whose status differs."""
    inputs, queries, _ = _v05_vector_inputs()
    e64 = _v05_vector_outputs(inputs, queries)
    e32 = _v05_vector_outputs(inputs, queries, rounder=_to_f32)
    out = {"status_diff": int((e64["status"] != e32["status"]).sum())}
    for fit, main in (("capacity", "theta0"), ("fade", "theta2")):
        ok = ((e64["status"] == _core.OK) & (e32["status"] == _core.OK) & (e64["fit"] == fit)).to_numpy()
        v64, v32 = e64[main].to_numpy(float)[ok], e32[main].to_numpy(float)[ok]
        w64 = (e64["high"] - e64["low"]).to_numpy(float)[ok]
        w32 = (e32["high"] - e32["low"]).to_numpy(float)[ok]
        out[fit] = (float(np.max(np.abs(v32 - v64) / np.abs(v64))), float(np.max(np.abs(w32 - w64) / np.abs(w64))),
                    int(ok.sum()))
    return out


def test_float32_state_v05():
    """V7 of version 0.5: the capacity to 1e-4 and its band's width to 1e-2, as for 0.2 to 0.4; the rate reported."""
    got = v05_float32_errors()
    assert got["status_diff"] == 0
    value_err, width_err, n = got["capacity"]
    assert n > 0 and value_err < 1e-4 and width_err < 1e-2
    print(f"32-bit, 0.5 vectors: capacity {value_err:.2g} (width {width_err:.2g}, {n} rows); fade {got['fade']}")


if __name__ == "__main__" and "--write-v05-vectors" in sys.argv:
    write_v05_vectors()
    print(f"wrote the 0.5 vectors to {VECTORS}")
    print("32-bit: value, width, rows", v05_float32_errors())
