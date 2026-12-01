"""What can a partial window give on storage that works at a middle state of charge? A diagnosis, not a check.

Case 5 of the pack simulator (``sim_case_grid``: grid duty around 50 %, one arbitrage cycle a day from 25 to 75 %, a
calibration full charge every 7 days, every 30 days or never), NMC and LFP packs, development seeds only. For each pack:

1. **What A1 reads today** (``CapacityConfig()``, the 0.4 settings): estimated month ends without and with the pack's
   documented voltage limits, and the median of the estimate over the true capacity (state of charge 0 to 1 of the curve).
2. **Which rests exist**: every accepted rest (``operating_rests``: at least ``min_duration_min``, throughput filter) with
   its true state of charge (the month's true current integrated from the month's true start state; this case has no
   drain, so that is exact up to the step), its duration, the error of its relaxed voltage per cell (``ocv_v`` / cells in
   series) against the curve at the true state, signed by the direction before the rest, and the curve's slope there.
3. **Which windows exist**: consecutive accepted rests at most ``max_link_days`` apart (a *pair*), with the true change
   of state of charge between them.
4. **What a partial window can reach**: a prototype of the partial-window fit, in this script only (no library code).
   Each rest's state of charge is read from its relaxed voltage through the curve given to it (``s_hat``), and each pair
   gives ``q = C (s_hat_b - s_hat_a) + beta dt``, solved at every month end with the forgetting of the estimator
   (``tau_days``), the effective-variance weights of ``_core`` (Orear 1982) with ``sigma_s = sigma_u / slope`` at each
   end, the lag-1 sandwich band of ``_core`` (Student-t, ``m / (m - p)``) and the gain term in quadrature. It needs a
   decayed count of at least ``MIN_PAIRS`` pairs. As ``_core`` with ``local_trend``, the capacity carries a linear trend
   (``C = c0 + r y``, years since the first pair, the pair's middle) and is read at the date. Variants:

       oracle     the true change of state of charge (no voltage error): the floor of the coulomb-counting side
       ocv+0      the simulator's own cell curve given exactly
       ocv+5      the curve given 5 mV too high (T5e), and ocv+10, 10 mV
       ocv+0-nogain ocv+0 with the meter's voltage gain removed (the voltage the true pack has): the gain's share
       ocv+0-hyst the curve of the side (charge or discharge) given, with the simulator's hysteresis bound (LFP)
       ocv+0-gate ocv+0 without pairs whose two ends both lie where the curve's slope is below ``FLAT_V`` (T5d's form)
       ocv+0-gate-either  the same without pairs with either end there
       *-vterm    the band also carries the voltage meter's gain (``VOLTAGE_ACCURACY``, rectangular) as a systematic
                  term, through the change of the fit per unit of that gain (a what-if for the fix)

   Its error is taken against the true capacity at the month end (``Recorder.cells_at``, mean over groups).

``sigma_u`` is ``SIGMA_U_V`` per cell for every rest: it sets the relative weights only (the band comes from the
scatter of the pairs). ``FLAT_V`` is a diagnosis value, not a threshold of the library.

Per pack, ``one_pack`` returns one row of rest and window figures and the month-end rows of every variant; ``summarise``
writes ``validation/results/diag_partial_window.csv``, one row per setting and variant, counting the month ends after the
first year (months 13-36, T5c's "after the first year"). The packs are run by a private runner; the rows it brings back
are written to ``data/diag_s27/`` (git-ignored). ``gate_table`` writes ``validation/results/diag_partial_window_gate.csv``:
the state-of-charge uncertainty of one rest end on the two cell curves, from the curves alone.

Usage:
    python validation/diag_partial_window.py --one nmc-never 0       # one pack, printed (minutes)
    python validation/diag_partial_window.py --summary data/diag_s27 # the results files from the rows on disk (seconds)
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sim_case_common as common  # noqa: E402
import sim_case_grid as grid  # noqa: E402
import sim_truth  # noqa: E402

from besslib.soh import _core  # noqa: E402
from besslib.soh.config import CapacityConfig  # noqa: E402
from besslib.soh.rests import operating_rests  # noqa: E402

SETTINGS = ("nmc-7", "nmc-30", "nmc-never", "lfp-7", "lfp-30", "lfp-never")
SEEDS = range(0, 20)  # development seeds (sim_truth.DEVELOPMENT)
VARIANTS = ("oracle", "ocv+0", "ocv+5", "ocv+10", "ocv+0-nogain", "ocv+0-hyst", "ocv+0-gate", "ocv+0-gate-either",
            "ocv+0-vterm", "ocv+5-vterm", "ocv+10-vterm", "ocv+0-hyst-vterm")
VOLTAGE_ACCURACY = 0.0025  # the voltage sensor's stated accuracy (RecordConfig.voltage_accuracy; Figgener 2024, SI Table 2)
SIGMA_U_V = 0.005  # per cell; relative weights only
FLAT_V = 0.3  # V per unit state of charge, per cell: "flat" in this diagnosis
MIN_PAIRS = 3.0  # decayed count
YEAR_S = 365.25 * 86400.0
FIRST_JUDGED_MONTH = 13
RESULT = HERE / "results" / "diag_partial_window.csv"


class SocTrace:
    """The true state of charge (mean over groups) at any time of the run, from the month's true current."""

    def __init__(self, rec: sim_truth.Recorder) -> None:
        self.rec = rec
        self.sec, self.soc = [], []
        self.end_check = []  # |integrated - true| state of charge at each month's end

    def __call__(self, out) -> None:
        t = out.truth
        dt = float(t.seconds[1] - t.seconds[0])
        mid = 0.5 * (float(t.seconds[0]) + float(t.seconds[-1]))
        cap = float(np.mean(self.rec._capacity(mid)))
        s0 = float(np.mean(t.soc_start))
        soc = s0 + np.concatenate([[0.0], np.cumsum(t.current_a)]) * dt / 3600.0 / cap
        self.sec.append(np.concatenate([t.seconds, [t.seconds[-1] + dt]]).astype(float))
        self.soc.append(soc)
        self.end_check.append(abs(float(soc[-1]) - float(np.mean(t.soc_end))))

    def at(self, seconds: np.ndarray) -> np.ndarray:
        sec, soc = np.concatenate(self.sec), np.concatenate(self.soc)
        return np.interp(seconds, sec, soc)


def _inverse(curve_soc: np.ndarray, curve_v: np.ndarray, volts: np.ndarray) -> np.ndarray:
    """The state of charge at which the (rising) curve reads ``volts``; clipped to the curve's ends."""
    return np.interp(volts, curve_v, curve_soc)


def _slope(ocv, s: np.ndarray, d: float = 2e-3) -> np.ndarray:
    lo, hi = np.clip(s - d, 0.0, 1.0), np.clip(s + d, 0.0, 1.0)
    return (ocv(hi) - ocv(lo)) / np.maximum(hi - lo, 1e-9)


def fit_month(pairs: pd.DataFrame, x: np.ndarray, sx: np.ndarray, at_s: float, config: CapacityConfig, c_weight: float,
              t0_s: float, dx_dg: np.ndarray | None = None):
    """The prototype partial-window fit at one month end: estimate, half-width (90 %), decayed count, attenuation.

    ``dx_dg``: the change of each pair's ``x`` per unit of the voltage meter's gain; with it the band carries the voltage
    gain as a systematic term (``VOLTAGE_ACCURACY / sqrt(3)``, rectangular, JCGM 100:2008 4.3.7), in quadrature as the
    current gain: to first order ``d theta = -A^-1 sum(lambda w a dx_dg C_k)``, fixed-size sums."""
    use = pairs["t_b"].to_numpy(float) <= at_s
    if not use.any():
        return math.nan, math.nan, 0.0, math.nan
    tb = pairs["t_b"].to_numpy(float)[use]
    q = pairs["q"].to_numpy(float)[use]
    dt = pairs["dt_days"].to_numpy(float)[use]
    y = (0.5 * (pairs["t_a"].to_numpy(float)[use] + tb) - t0_s) / YEAR_S  # years since the first pair
    sq = config.sigma_q_rel * pairs["throughput"].to_numpy(float)[use]
    linked = pairs["linked"].to_numpy(bool)[use]
    x, sx = x[use], sx[use]
    dg = dx_dg[use] if dx_dg is not None else None
    ok = np.isfinite(x) & np.isfinite(sx)
    lam = np.exp(-(at_s - tb) / 86400.0 / config.tau_days) * ok
    m = float(lam.sum())
    if m < MIN_PAIRS:
        return math.nan, math.nan, m, math.nan
    x, sx = np.where(ok, x, 0.0), np.where(ok, sx, 0.0)
    w = 1.0 / (sq**2 + c_weight**2 * sx**2)
    a = np.column_stack([x, x * y, dt])
    lw = lam * w
    A = (a * lw[:, None]).T @ a
    try:
        theta = np.linalg.solve(A, (a * lw[:, None]).T @ q)
    except np.linalg.LinAlgError:
        return math.nan, math.nan, m, math.nan
    e = q - a @ theta
    g = a * (lw * e)[:, None]
    M = g.T @ g
    prev = np.vstack([np.zeros((1, a.shape[1])), g[:-1]])
    lk = linked & np.concatenate([[False], ok[:-1]])  # a link counts only between two used pairs
    cross = g[lk].T @ prev[lk]
    M = M + cross + cross.T
    p = a.shape[1]
    grad = np.array([1.0, (at_s - t0_s) / YEAR_S, 0.0])  # the trend read at the date, as _core
    value = float(grad @ theta)
    if m <= p:
        return value, math.nan, m, math.nan
    Ai = np.linalg.inv(A)
    V = Ai @ M @ Ai * m / (m - p)
    var = float(grad @ V @ grad)
    if not (var > 0):
        return value, math.nan, m, math.nan
    z = NormalDist().inv_cdf(0.5 + config.level / 2.0)
    k = _core.t_quantile(z, m - p)
    sys_part = config.gain_error / math.sqrt(3.0) * value
    v_part = 0.0
    if dg is not None:
        dg = np.where(ok, dg, 0.0)
        c_k = theta[0] + theta[1] * y  # the capacity at each pair's time
        dtheta = -Ai @ ((a * (lw * dg * c_k)[:, None]).sum(axis=0))
        v_part = VOLTAGE_ACCURACY / math.sqrt(3.0) * float(grad @ dtheta)
    half = math.sqrt(k * k * var + z * z * (sys_part * sys_part + v_part * v_part))
    atten = float((lw * c_weight**2 * sx**2).sum() / max((lw * c_weight**2 * x**2).sum(), 1e-12))
    return value, half, m, atten


def one_pack(setting: str, seed: int) -> dict:
    if setting not in SETTINGS or seed not in sim_truth.DEVELOPMENT:
        raise ValueError(f"development seeds and case 5 settings only, not {setting} {seed}")
    config = CapacityConfig()
    holder = {}

    def on_month(out):
        holder["trace"](out)

    rec = common.recorder(grid.CASE, grid.SETTINGS, setting, seed, on_month=on_month)
    trace = SocTrace(rec)
    holder["trace"] = trace
    reduced = sim_truth.reduce_pack(rec)
    spec = common.without_limits(rec.spec)
    series = int(rec.spec.cells_in_series)

    # 1. today's A1
    cap, limited = grid.capacity_tables(reduced, rec.spec, rec.start, rec.months)
    estimated = cap[cap["status"] == sim_truth.OK]
    a1_share = grid.estimate_share(rec, estimated)

    # 2. rests
    rests = operating_rests(reduced.rests, spec, config)
    rests = rests[rests["accepted"].to_numpy(bool)].sort_values("start").reset_index(drop=True)
    r_sec = ((rests["start"] - rec.start).dt.total_seconds()).to_numpy(float)
    s_true = trace.at(r_sec)
    u_meter = rests["ocv_v"].to_numpy(float) / series
    u = u_meter
    side = np.where(rests["edge_current_a"].to_numpy(float) > 0, 1.0, -1.0)
    cell = rec.pack.cell
    err_u = u - rec.ocv(s_true)
    err_u_nogain = rec.true_volts(u) - rec.ocv(s_true)  # the meter's voltage gain removed
    has_h = bool(getattr(cell, "hyst_table", ())) or cell.hyst_v > 0
    hb = cell.hyst_bound(s_true) if has_h else np.zeros_like(s_true)
    slope_true = _slope(rec.ocv, s_true)

    # 3. pairs of consecutive accepted rests
    grid_soc = np.linspace(0.0, 1.0, 2001)
    curve_v = rec.ocv(grid_soc)
    n = len(rests)
    t_a, t_b = r_sec[:-1], r_sec[1:]
    dt_days = (t_b - t_a) / 86400.0
    link_ok = dt_days <= config.max_link_days
    pairs = pd.DataFrame({
        "a": np.arange(n - 1), "b": np.arange(1, n), "t_a": t_a, "t_b": t_b, "dt_days": dt_days,
        "q": np.diff(rests["charge_ah"].to_numpy(float)),
        "throughput": np.abs(np.diff(rests["throughput_ah"].to_numpy(float))),
        "ds_true": np.diff(s_true),
    })[link_ok].reset_index(drop=True) if n > 1 else pd.DataFrame(columns=["a", "b", "t_a", "t_b", "dt_days", "q", "throughput", "ds_true"])
    pairs["linked"] = np.concatenate([[False], pairs["a"].to_numpy()[1:] == pairs["b"].to_numpy()[:-1]]) if len(pairs) else []

    def soc_hat(offset_v: float, hyst: bool, volts=None) -> np.ndarray:
        u = u_meter if volts is None else volts
        if hyst and has_h:
            out = np.empty(n)
            for sgn in (1.0, -1.0):
                v = curve_v + sgn * cell.hyst_bound(grid_soc)
                v = np.maximum.accumulate(v)  # keep it rising for the inverse
                sel = side == sgn
                out[sel] = _inverse(grid_soc, v + offset_v, u[sel])
            return out
        return _inverse(grid_soc, curve_v + offset_v, u)

    a_idx, b_idx = pairs["a"].to_numpy(int), pairs["b"].to_numpy(int)
    c_nom = float(rec.spec.nominal_capacity_ah)
    variants = {}
    for name in VARIANTS:
        if name == "oracle":
            x = pairs["ds_true"].to_numpy(float)
            sx = np.zeros_like(x)
            dx_dg = None
        else:
            offset = {"ocv+5": 0.005, "ocv+10": 0.010}.get(name.removesuffix("-vterm"), 0.0)
            hyst = name.startswith("ocv+0-hyst")
            s = soc_hat(offset, hyst=hyst, volts=rec.true_volts(u_meter) if name == "ocv+0-nogain" else None)
            eps = VOLTAGE_ACCURACY
            sg = (soc_hat(offset, hyst=hyst, volts=u_meter / (1.0 - eps)) - soc_hat(offset, hyst=hyst, volts=u_meter / (1.0 + eps))) / (2.0 * eps)
            dx_dg = sg[b_idx] - sg[a_idx]  # a meter reading high by g reads each state of charge high by g * sg
            sl = np.maximum(_slope(rec.ocv, s), 1e-4)
            ss = SIGMA_U_V / sl
            x = s[b_idx] - s[a_idx]
            sx = np.hypot(ss[a_idx], ss[b_idx])
            if name.startswith("ocv+0-gate"):
                flat_a, flat_b = sl[a_idx] < FLAT_V, sl[b_idx] < FLAT_V
                flat = (flat_a | flat_b) if name == "ocv+0-gate-either" else (flat_a & flat_b)
                x = np.where(flat, np.nan, x)
        variants[name] = (x, sx, dx_dg if name.endswith("-vterm") else None)

    months = []
    t0 = float(pairs["t_b"].iloc[0]) if len(pairs) else 0.0
    at = pd.date_range(rec.start, periods=rec.months, freq="ME")
    for k, time in enumerate(at, start=1):
        at_s = (time + pd.Timedelta(days=1) - rec.start).total_seconds()  # the end of the month's last day
        truth = float(rec.cells_at(time + pd.Timedelta(days=1))[1].mean())
        for name, (x, sx, dx_dg) in variants.items():
            est, half, m, atten = fit_month(pairs, x, sx, at_s, config, c_nom, t0, dx_dg) if len(pairs) else (math.nan, math.nan, 0.0, math.nan)
            months.append({"setting": setting, "seed": int(seed), "variant": name, "month": k, "truth_ah": truth,
                           "estimate_ah": est, "half_ah": half, "m_pairs": m, "attenuation": atten})

    flat_s = _slope(rec.ocv, soc_hat(0.0, False))
    both_flat = (flat_s[a_idx] < FLAT_V) & (flat_s[b_idx] < FLAT_V) if len(pairs) else np.zeros(0, bool)
    ch, dis = side > 0, side < 0
    pack = {
        **common.base_row(setting, seed), "series": series, "nominal_ah": c_nom,
        "soc_check_max": float(max(trace.end_check)),
        "a1_estimated_months": int(len(estimated)), "a1_estimated_months_limits": int((limited["status"] == sim_truth.OK).sum()),
        "a1_estimate_over_true": a1_share, "month_ends": int(len(cap)),
        "rests": int(n), "rests_per_month": n / rec.months,
        "rest_soc_p10": float(np.quantile(s_true, 0.1)) if n else math.nan,
        "rest_soc_p50": float(np.quantile(s_true, 0.5)) if n else math.nan,
        "rest_soc_p90": float(np.quantile(s_true, 0.9)) if n else math.nan,
        "rest_soc_max": float(s_true.max()) if n else math.nan,
        "rest_duration_median_min": float(rests["duration_min"].median()) if n else math.nan,
        "err_u_charge_mean_mv": float(err_u[ch].mean() * 1e3) if ch.any() else math.nan,
        "err_u_discharge_mean_mv": float(err_u[dis].mean() * 1e3) if dis.any() else math.nan,
        "err_u_sd_mv": float(err_u.std() * 1e3) if n > 1 else math.nan,
        "voltage_gain": float(rec.voltage_gain),
        "err_u_nogain_charge_mean_mv": float(err_u_nogain[ch].mean() * 1e3) if ch.any() else math.nan,
        "err_u_nogain_discharge_mean_mv": float(err_u_nogain[dis].mean() * 1e3) if dis.any() else math.nan,
        "err_u_nogain_sd_mv": float(err_u_nogain.std() * 1e3) if n > 1 else math.nan,
        "err_u_abs_p95_mv": float(np.quantile(np.abs(err_u), 0.95) * 1e3) if n else math.nan,
        "hyst_bound_median_mv": float(np.median(hb) * 1e3) if n else math.nan,
        "slope_median_v": float(np.median(slope_true)) if n else math.nan,
        "rests_flat_share": float((slope_true < FLAT_V).mean()) if n else math.nan,
        "pairs": int(len(pairs)),
        "pair_ds_abs_median": float(np.median(np.abs(pairs["ds_true"]))) if len(pairs) else math.nan,
        "pair_ds_ge_03_share": float((np.abs(pairs["ds_true"]) >= 0.3).mean()) if len(pairs) else math.nan,
        "pairs_both_flat_share": float(both_flat.mean()) if len(pairs) else math.nan,
    }
    return {"pack": pack, "months": months}


def summarise(folder: Path) -> pd.DataFrame:
    packs = pd.read_csv(folder / "packs.csv")
    months = pd.read_csv(folder / "months.csv")
    rows = []
    for setting in SETTINGS:
        p = packs[packs["setting"] == setting]
        if not len(p):
            continue
        base = {
            "setting": setting, "packs": int(len(p)), "seeds": f"{int(p['seed'].min())}-{int(p['seed'].max())}",
            "a1_estimated_months": int(p["a1_estimated_months"].sum()), "a1_month_ends": int(p["month_ends"].sum()),
            "a1_estimated_months_limits": int(p["a1_estimated_months_limits"].sum()),
            "a1_estimate_over_true_median": float(p["a1_estimate_over_true"].median()),
            "soc_check_max": float(p["soc_check_max"].max()),
            **{c: float(p[c].median()) for c in (
                "rests_per_month", "rest_soc_p10", "rest_soc_p50", "rest_soc_p90", "rest_soc_max", "rest_duration_median_min",
                "err_u_charge_mean_mv", "err_u_discharge_mean_mv", "err_u_sd_mv", "err_u_nogain_charge_mean_mv",
                "err_u_nogain_discharge_mean_mv", "err_u_nogain_sd_mv", "err_u_abs_p95_mv", "hyst_bound_median_mv",
                "slope_median_v", "rests_flat_share", "pair_ds_abs_median", "pair_ds_ge_03_share", "pairs_both_flat_share")},
        }
        for variant in VARIANTS:
            m = months[(months["setting"] == setting) & (months["variant"] == variant) & (months["month"] >= FIRST_JUDGED_MONTH)]
            val = m[np.isfinite(m["estimate_ah"])]
            band = val[np.isfinite(val["half_ah"])]
            err = band["estimate_ah"] - band["truth_ah"]
            held = int((err.abs() <= band["half_ah"]).sum())
            per_pack = (band.assign(err=err / band["truth_ah"]).groupby("seed")["err"].mean())
            limit = 2.0 * float(per_pack.std(ddof=1)) / math.sqrt(len(per_pack)) if len(per_pack) > 1 else math.nan
            rows.append({
                **base, "variant": variant, "month_ends": int(len(m)), "with_value": int(len(val)), "with_band": int(len(band)),
                "held": held, "held_share": held / len(band) if len(band) else math.nan,
                "mean_error_pct": float(per_pack.mean() * 100) if len(per_pack) else math.nan,
                "mean_error_limit_pct": limit * 100 if np.isfinite(limit) else math.nan,
                "median_abs_error_pct": float((err.abs() / band["truth_ah"]).median() * 100) if len(band) else math.nan,
                "median_half_pct": float((band["half_ah"] / band["truth_ah"]).median() * 100) if len(band) else math.nan,
                "median_width_points": float((2.0 * band["half_ah"] / float(p["nominal_ah"].iloc[0])).median() * 100) if len(band) else math.nan,
                "share_with_value": len(val) / len(m) if len(m) else math.nan,
                "median_m_pairs": float(val["m_pairs"].median()) if len(val) else math.nan,
                "median_attenuation": float(val["attenuation"].median()) if len(val) else math.nan,
            })
    out = pd.DataFrame(rows)
    out.to_csv(RESULT, index=False, float_format="%.6g")
    return out


GATE_RESULT = HERE / "results" / "diag_partial_window_gate.csv"


def gate_table() -> pd.DataFrame:
    """The state-of-charge uncertainty of one rest end, ``sqrt(h^2 + (VOLTAGE_ACCURACY u / sqrt(3))^2) / slope``, on the
    simulator's NMC and LFP cell curves (the case 5 presets), every 0.05 from 0.15 to 0.95: ``h`` is the curve's largest
    hysteresis half-width between 10 and 90 % (0 for NMC), ``slope`` the secant over +-0.01. From the curves alone, no run."""
    from besslib import sim
    from besslib.sim.cell import OcvCurve

    s = np.round(np.arange(0.15, 0.951, 0.05), 2)
    rows = []
    for setting in ("nmc-never", "lfp-never"):
        data = sim.load_case(grid.CASE, grid.SETTINGS[setting]["overrides"])
        pack, _ = sim.build(data, 0)
        cell = pack.cell
        ocv = OcvCurve(cell.ocv_soc, cell.ocv_v)
        has_h = bool(getattr(cell, "hyst_table", ())) or cell.hyst_v > 0
        h = float(np.max(cell.hyst_bound(np.linspace(0.1, 0.9, 81)))) if has_h else 0.0
        hi, lo = np.clip(s + 0.01, 0.0, 1.0), s - 0.01
        slope = (ocv(hi) - ocv(lo)) / (hi - lo)
        sigma = np.sqrt(h**2 + (VOLTAGE_ACCURACY * ocv(s) / math.sqrt(3.0)) ** 2) / slope
        for k in range(len(s)):
            rows.append({"chemistry": setting.split("-")[0].upper(), "soc": float(s[k]), "ocv_v": float(ocv(s[k])),
                         "slope_v": float(slope[k]), "hysteresis_doc_v": h, "sigma_soc": float(sigma[k])})
    out = pd.DataFrame(rows)
    out.to_csv(GATE_RESULT, index=False, float_format="%.6g")
    return out


def write_rows(results: list[dict], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([r["pack"] for r in results]).sort_values(["setting", "seed"]).to_csv(folder / "packs.csv", index=False, float_format="%.6g")
    pd.DataFrame([m for r in results for m in r["months"]]).sort_values(["setting", "seed", "variant", "month"]).to_csv(
        folder / "months.csv", index=False, float_format="%.6g")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--one"]:
        r = one_pack(sys.argv[2], int(sys.argv[3]))
        print(pd.Series(r["pack"]).to_string())
        print(pd.DataFrame(r["months"]).query("month >= 13").groupby("variant")[["estimate_ah", "half_ah", "truth_ah", "m_pairs"]].median())
    elif sys.argv[1:2] == ["--summary"]:
        print(summarise(Path(sys.argv[2])).to_string())
        print(gate_table().groupby("chemistry")["sigma_soc"].agg(["min", "max"]).to_string())
    else:
        print(__doc__)
