"""Why does the partial window give estimates on the utility string with a weekly calibration charge? A diagnosis, not a check.

Version 0.5's development run of case 5 (``sim_case_grid``, seeds 0-199) gave 0 estimated month ends on every LFP pack and on
the string without a calibration charge, as T5d asks, but 308 on ``string-7`` (172 of 200 strings, all in the first year,
median full band 249 points of nominal, 98 holding the true capacity). This script reads, per pack and development seed:

1. **Every accepted rest** (``operating_rests``, the settings of version 0.5, the pack's documents with the cell curve and its
   hysteresis, no voltage limits, as T5c and T5d): the state of charge the curve reads (``partial_soc``: ``soc``,
   ``soc_sigma``, ``soc_used``), the side (the current before the rest), and the truth at the moment the rest voltage is
   read (``min(duration, ocv_fit_max_min)`` after the start), from snapshots of every cell group every ``SNAPSHOT_S``
   seconds (a diagnosis setting: the simulator records the groups' states at those times and draws nothing for them, so the
   run is the same; checked by the reproduction columns below): the mean state of charge of the groups (``s_true``),
   their spread (sd, min, max), their mean voltage (the true pack voltage per cell) and the mean of the documented curve at
   each group's state (``v_curve_mean``: the mean cell voltage the groups would show without hysteresis or relaxation).
   The read error ``soc - s_true`` is split into three parts that add up exactly:

       meter     curve^-1(meter's ocv_v / n) - curve^-1(true mean cell voltage): the meter's gain and noise, the rest fit
       relax     curve^-1(true mean cell voltage) - curve^-1(v_curve_mean): hysteresis and relaxation not yet over
       spread    curve^-1(v_curve_mean) - s_true: the groups' spread through the curve's bend (a mean of voltages is not
                 the voltage of the mean state where the curve bends)

2. **Every pair** of the partial window (``rest_pairs`` of the chain): the read change ``x``, its ``sigma_x``, the true change
   of the mean state ``ds_true``, the ends' truth.
3. **Every month end**: the library's table (status, value, band) against the true capacity (``Recorder.cells_at``, mean
   over groups, as ``sim_case_grid``), the pairs in memory, and the pair that carries the most of the fit's information on
   the capacity (largest ``lambda w x^2``, the weights of ``capacity.capacity_state_at``) with its read and true change.
   What-if (proposal only, no library change): the same table from the pairs whose read change is at least ``z`` times its
   own uncertainty (``|x| >= z sigma_x``, ``z`` the band's normal quantile at ``config.level``; a pair whose change is
   inside its own noise says nothing about the capacity), with ``linked`` set again for the pairs kept (``wi_``). Second
   what-if (``wb_``), at the month end and with the values unchanged: the fit's attenuation ``a = sum(lambda w sigma_x^2) /
   sum(lambda w x^2)`` (the ratio the effective-variance weights of ``_core`` assume small, Orear 1982: their first-order
   form of total least squares) at most ``1 / z^2``, i.e. the weighted spread of the read changes at least ``z`` times their
   weighted uncertainty; else the month end is refused.

Settings: ``string-7`` (the flaw), ``string-30``, ``lfp-7``, ``lfp-30`` (0 estimates at 0.5), ``nmc-7`` and ``nmc-never``
(contrast, and what the what-if does to T5c's packs). Development seeds only (``sim_truth.DEVELOPMENT``).

The packs are run by a private runner; its rows are written to ``data/diag_s29/`` (git-ignored): ``packs.csv``,
``rests.csv``, ``pairs.csv``, ``months.csv``. ``--summary`` writes ``validation/results/diag_partial_string.csv`` (one row
per setting) and ``validation/results/diag_partial_string_quarters.csv`` (string-7's rests near full, by quarter).

Usage:
    python validation/diag_partial_string.py --one lfp-7 0              # one pack, printed (minutes)
    python validation/diag_partial_string.py --summary data/diag_s29    # the results file from the rows on disk (seconds)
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

from besslib.soh.capacity import estimate_capacity  # noqa: E402
from besslib.soh.config import CapacityConfig  # noqa: E402
from besslib.soh.rests import levels_from, operating_rests, partial_soc, rest_chain, rest_pairs  # noqa: E402

SETTINGS = ("string-7", "string-30", "lfp-7", "lfp-30", "nmc-7", "nmc-never")
SNAPSHOT_S = 600  # the groups' states every 10 min (the case files record them daily)
FIRST_JUDGED_MONTH = grid.FIRST_JUDGED_MONTH
RESULT = HERE / "results" / "diag_partial_string.csv"


class Snapshots:
    """Per snapshot of the groups: mean, sd, min and max state of charge; mean, min and max voltage; mean curve voltage."""

    def __init__(self, curve_s: np.ndarray, curve_v: np.ndarray, n_series: int) -> None:
        self.curve_s, self.curve_v, self.n_series = curve_s, curve_v, int(n_series)
        self.parts = []

    def __call__(self, out) -> None:
        c = out.truth.cells
        if not len(c):
            return
        g = int(c["group"].max()) + 1
        sec = c["seconds"].to_numpy(float)[::g]
        s = c["soc"].to_numpy(float).reshape(-1, g)
        v = c["voltage_v"].to_numpy(float).reshape(-1, g) * g / self.n_series  # per cell (a group may hold cells in series)
        vc = np.interp(s, self.curve_s, self.curve_v)
        self.parts.append(np.column_stack([sec, s.mean(1), s.std(1), s.min(1), s.max(1), v.mean(1), v.min(1), v.max(1),
                                           vc.mean(1)]))

    def at(self, seconds: np.ndarray) -> dict:
        a = np.concatenate(self.parts)
        names = ["s_true", "s_sd", "s_min", "s_max", "v_mean", "v_min", "v_max", "v_curve_mean"]
        return {name: np.interp(seconds, a[:, 0], a[:, k]) for k, name in enumerate(names, start=1)}


def _relink(pairs: pd.DataFrame) -> pd.DataFrame:
    """``linked`` again after pairs were dropped: a pair is linked when it starts where the kept pair before it ended."""
    out = pairs.reset_index(drop=True).copy()
    if len(out):
        prev_end = out["t_end"].shift()
        out["linked"] = ((out["t_start"] == prev_end) & (out["linked"] == 1)).astype(int)
    return out


def _table(pairs, rests, spec, config, at) -> pd.DataFrame:
    return estimate_capacity(None, spec, rests=rests, config=config, pairs=pairs, levels_from=levels_from(rests, config), at=at)


def one_pack(setting: str, seed: int) -> dict:
    if setting not in SETTINGS or seed not in sim_truth.DEVELOPMENT:
        raise ValueError(f"development seeds and these case 5 settings only, not {setting} {seed}")
    config = CapacityConfig()
    cfg = grid.SETTINGS[setting]
    holder = {}

    def on_month(out):
        holder["snap"](out)

    overrides = {**cfg["overrides"], "case.cell_every_s": SNAPSHOT_S}
    rec = sim_truth.Recorder(cfg.get("case", grid.CASE), cfg["months"], seed, overrides, on_month=on_month, curve=True)
    spec = common.without_limits(rec.spec)
    curve = np.array(spec.ocv_curve, dtype=float)
    curve_s, curve_v = curve[:, 0], curve[:, 1]
    snap = Snapshots(curve_s, curve_v, spec.cells_in_series)
    holder["snap"] = snap
    reduced = sim_truth.reduce_pack(rec)
    n_series = int(spec.cells_in_series)

    def inv(volts):
        return np.interp(volts, curve_v, curve_s)

    # 1. rests
    rests = operating_rests(reduced.rests, spec, config)
    acc = rests[rests["accepted"].to_numpy(bool)].sort_values("start").reset_index(drop=True)
    ps = partial_soc(acc, spec, config)
    read_s = ((acc["start"] - rec.start).dt.total_seconds()
              + 60.0 * acc["duration_min"].clip(upper=config.ocv_fit_max_min)).to_numpy(float)
    truth = snap.at(read_s)
    u_meter = acc["ocv_v"].to_numpy(float) / n_series
    r = pd.DataFrame({
        "setting": setting, "seed": int(seed), "start": acc["start"].to_numpy(),
        "month": ((acc["start"].dt.year - rec.start.year) * 12 + acc["start"].dt.month - rec.start.month + 1).to_numpy(int),
        "side": np.where(acc["edge_current_a"].to_numpy(float) > 0, 1, -1), "duration_min": acc["duration_min"].to_numpy(float),
        "u_meter": u_meter, "soc": ps["soc"].to_numpy(float), "soc_sigma": ps["soc_sigma"].to_numpy(float),
        "soc_used": ps["soc_used"].to_numpy(bool), **truth,
    })
    r["err"] = r["soc"] - r["s_true"]
    r["err_meter"] = inv(r["u_meter"]) - inv(r["v_mean"])
    r["err_relax"] = inv(r["v_mean"]) - inv(r["v_curve_mean"])
    r["err_spread"] = inv(r["v_curve_mean"]) - r["s_true"]

    # 2. pairs of the partial window
    pairs = rest_pairs(rest_chain(rests, spec, config), config)
    key = pd.Series(np.arange(len(acc)), index=acc["start"].to_numpy())
    ia = key.reindex(pairs["t_start"].to_numpy()).to_numpy()
    ib = key.reindex(pairs["t_end"].to_numpy()).to_numpy()
    p = pd.DataFrame({"setting": setting, "seed": int(seed), "t_start": pairs["t_start"].to_numpy(),
                      "t_end": pairs["t_end"].to_numpy(), "dt_days": pairs["dt_days"].to_numpy(float),
                      "x": pairs["x"].to_numpy(float), "sigma_x": pairs["sigma_x"].to_numpy(float),
                      "q_ah": pairs["q_ah"].to_numpy(float), "sigma_q_ah": pairs["sigma_q_ah"].to_numpy(float)})
    for end, idx in (("a", ia), ("b", ib)):
        for col in ("soc", "s_true", "s_sd", "u_meter", "err_spread"):
            p[f"{col}_{end}"] = r[col].to_numpy(float)[idx.astype(int)] if len(idx) else np.zeros(0)
    p["ds_true"] = p["s_true_b"] - p["s_true_a"]

    # 3. month ends: the library's table, and the what-if
    at = pd.date_range(rec.start, periods=rec.months, freq="ME")
    table = _table(pairs, rests, spec, config, at)
    z = NormalDist().inv_cdf(0.5 + config.level / 2.0)
    informative = pairs["x"].abs().to_numpy(float) >= z * pairs["sigma_x"].to_numpy(float)
    what_if = _table(_relink(pairs[informative]), rests, spec, config, at)
    c_nom = float(spec.nominal_capacity_ah)
    t_end_d = ((pairs["t_end"] - rec.start).dt.total_seconds() / 86400.0).to_numpy(float)
    w = 1.0 / (pairs["sigma_q_ah"].to_numpy(float) ** 2 + (c_nom * pairs["sigma_x"].to_numpy(float)) ** 2)
    x = pairs["x"].to_numpy(float)
    months = []
    for k, time in enumerate(at, start=1):
        t_d = (time - rec.start).total_seconds() / 86400.0
        cap = float(rec.cells_at(time)[1].mean())
        row = {"setting": setting, "seed": int(seed), "month": k, "truth_ah": cap}
        for name, t in (("", table), ("wi_", what_if)):
            e = t.iloc[k - 1]
            ok = e["status"] == sim_truth.OK
            band = ok and np.isfinite(e["capacity_ah_low"]) and np.isfinite(e["capacity_ah_high"])
            row.update({f"{name}status": e["status"], f"{name}estimate_ah": float(e["capacity_ah"]) if ok else math.nan,
                        f"{name}low_ah": float(e["capacity_ah_low"]) if band else math.nan,
                        f"{name}high_ah": float(e["capacity_ah_high"]) if band else math.nan,
                        f"{name}held": bool(band and e["capacity_ah_low"] <= cap <= e["capacity_ah_high"])})
        use = t_end_d <= t_d
        lam = np.exp(-(t_d - t_end_d) / config.tau_days) * use
        lev = lam * w * x * x
        sxx = float((lam * w * x * x).sum())
        atten = float((lam * w * pairs["sigma_x"].to_numpy(float) ** 2).sum() / sxx) if sxx > 0 else math.nan
        resolved = bool(np.isfinite(atten) and atten <= 1.0 / (z * z))
        row.update({"pairs_in_memory": int(use.sum()), "decayed_count": float(lam.sum()),
                    "informative_decayed": float((lam * informative).sum()), "attenuation": atten,
                    "wb_status": row["status"] if resolved or row["status"] != sim_truth.OK else "refused: not resolved",
                    "wb_held": bool(row["held"] and resolved)})
        if lev.sum() > 0:
            j = int(np.argmax(lev))
            row.update({"top_share": float(lev[j] / lev.sum()), "top_x": float(x[j]), "top_ds_true": float(p["ds_true"].iloc[j]),
                        "top_soc_a": float(p["soc_a"].iloc[j]), "top_soc_b": float(p["soc_b"].iloc[j]),
                        "top_s_true_a": float(p["s_true_a"].iloc[j]), "top_s_true_b": float(p["s_true_b"].iloc[j]),
                        "lev_ratio": float((lev * p["ds_true"].to_numpy(float) / np.where(x != 0, x, np.nan)).sum() / lev.sum())})
        months.append(row)
    m = pd.DataFrame(months)
    pack = {**common.base_row(setting, seed), "series": n_series, "nominal_ah": c_nom,
            "voltage_gain": float(rec.voltage_gain), "rests": int(len(r)), "rests_used": int(r["soc_used"].sum()),
            "pairs": int(len(p)), "pairs_informative": int(informative.sum()),
            # reproduction of sim_case_grid's pw columns (all month ends)
            "pw_with_value_all": int((m["status"] == sim_truth.OK).sum()), "pw_held_all": int(m["held"].sum()),
            "wi_with_value_all": int((m["wi_status"] == sim_truth.OK).sum()), "wi_held_all": int(m["wi_held"].sum()),
            "wb_with_value_all": int((m["wb_status"] == sim_truth.OK).sum()), "wb_held_all": int(m["wb_held"].sum())}
    return {"pack": pack, "rests": r, "pairs": p, "months": m}


def write_rows(results: list[dict], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([x["pack"] for x in results]).sort_values(["setting", "seed"]).to_csv(folder / "packs.csv", index=False, float_format="%.6g")
    for part in ("rests", "pairs", "months"):
        frames = [x[part] for x in results if len(x[part])]
        pd.concat(frames, ignore_index=True).to_csv(folder / f"{part}.csv", index=False, float_format="%.6g")


def _q(values, q) -> float:
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    return float(np.quantile(v, q)) if len(v) else math.nan


def _slopes(used: pd.DataFrame, pr: pd.DataFrame) -> dict:
    """Least-squares slopes against the true state: of the read state and of each part of its error, per used rest;
    of the read change against the true change, per pair (1 and 0 where the curve reads the state without bias)."""
    out = {}
    for col in ("soc", "err", "err_meter", "err_relax", "err_spread"):
        ok = used[["s_true", col]].dropna()
        out[f"slope_{col}"] = float(np.polyfit(ok["s_true"], ok[col], 1)[0]) if len(ok) > 2 and ok["s_true"].std() > 0 else math.nan
    ok = pr[["ds_true", "x"]].dropna()
    out["slope_pair_x"] = float(np.polyfit(ok["ds_true"], ok["x"], 1)[0]) if len(ok) > 2 else math.nan
    return out


QUARTERS = HERE / "results" / "diag_partial_string_quarters.csv"


def quarters(folder: Path, setting: str = "string-7") -> pd.DataFrame:
    """The rests near full (true state above 0.97) of one setting by quarter of the run: count, used, medians of the
    truth and the meter's relaxed voltage per cell; with the documented curve's last voltage beside them."""
    import sim_case_common as common
    from besslib import sim

    r = pd.read_csv(folder / "rests.csv", low_memory=False)
    r = r[(r["setting"] == setting) & (r["s_true"] > 0.97)]
    r = r.assign(quarter=(r["month"] - 1) // 3 + 1)
    cfg = grid.SETTINGS[setting]
    data = sim.load_case(cfg.get("case", grid.CASE), cfg["overrides"])
    top_v = float(sim.spec(data, sim.build(data, 0)[0]).ocv_curve[-1][1])
    out = r.groupby("quarter").agg(rests=("soc", "size"), used=("soc_used", "sum"), s_true_p50=("s_true", "median"),
                                   s_sd_p50=("s_sd", "median"), v_mean_p50=("v_mean", "median"),
                                   u_meter_p50=("u_meter", "median"), soc_sigma_used_p50=("soc_sigma", "median")).reset_index()
    out["above_curve_share"] = r.groupby("quarter")["u_meter"].apply(lambda u: float((u > top_v).mean())).to_numpy()
    out.insert(0, "setting", setting)
    out["curve_top_v"] = top_v
    out.to_csv(QUARTERS, index=False, float_format="%.6g")
    return out


def summarise(folder: Path) -> pd.DataFrame:
    packs = pd.read_csv(folder / "packs.csv")
    rests = pd.read_csv(folder / "rests.csv")
    pairs = pd.read_csv(folder / "pairs.csv")
    months = pd.read_csv(folder / "months.csv")
    rows = []
    for setting in SETTINGS:
        pk = packs[packs["setting"] == setting]
        if not len(pk):
            continue
        rs, pr, mo = (t[t["setting"] == setting] for t in (rests, pairs, months))
        used = rs[rs["soc_used"]]
        first = rs["month"] <= 12
        est = mo[mo["status"] == sim_truth.OK]
        wi = mo[mo["wi_status"] == sim_truth.OK]
        late = mo["month"] >= FIRST_JUDGED_MONTH
        wi_late = wi[wi["month"] >= FIRST_JUDGED_MONTH]
        nominal = float(pk["nominal_ah"].iloc[0])
        width = 100.0 * (est["high_ah"] - est["low_ah"]) / nominal
        wi_width = 100.0 * (wi_late["high_ah"] - wi_late["low_ah"]) / nominal
        rows.append({
            "setting": setting, "packs": int(len(pk)), "seeds": f"{int(pk['seed'].min())}-{int(pk['seed'].max())}",
            "rests": int(len(rs)), "rests_used": int(len(used)),
            "rests_used_year1": int(used["month"].le(12).sum()), "rests_used_later": int(used["month"].gt(12).sum()),
            "rests_year1": int(first.sum()), "rests_later": int((~first).sum()),
            "used_soc_p10": _q(used["soc"], 0.1), "used_soc_p50": _q(used["soc"], 0.5),
            "used_s_true_p10": _q(used["s_true"], 0.1), "used_s_true_p50": _q(used["s_true"], 0.5),
            "used_s_true_p90": _q(used["s_true"], 0.9),
            "used_charge_side_share": float((used["side"] > 0).mean()) if len(used) else math.nan,
            "used_soc_sigma_p50": _q(used["soc_sigma"], 0.5),
            "used_abs_err_p50": _q(used["err"].abs(), 0.5),
            "used_err_over_sigma_p50": _q((used["err"] / used["soc_sigma"]).abs(), 0.5),
            "used_err_p50": _q(used["err"], 0.5), "used_err_meter_p50": _q(used["err_meter"], 0.5),
            "used_err_relax_p50": _q(used["err_relax"], 0.5), "used_err_spread_p50": _q(used["err_spread"], 0.5),
            "used_s_sd_p50": _q(used["s_sd"], 0.5), "used_s_range_p50": _q(used["s_max"] - used["s_min"], 0.5),
            "used_v_range_mv_p50": _q(1e3 * (used["v_max"] - used["v_min"]), 0.5),
            "used_v_mean_p50": _q(used["v_mean"], 0.5), "used_v_max_p50": _q(used["v_max"], 0.5),
            "unused_s_range_p50": _q((rs.loc[~rs["soc_used"], "s_max"] - rs.loc[~rs["soc_used"], "s_min"]), 0.5),
            "year1_s_range_p50": _q((rs.loc[first, "s_max"] - rs.loc[first, "s_min"]), 0.5),
            "later_s_range_p50": _q((rs.loc[~first, "s_max"] - rs.loc[~first, "s_min"]), 0.5),
            "pairs": int(len(pr)), "pair_abs_x_p50": _q(pr["x"].abs(), 0.5), "pair_abs_ds_true_p50": _q(pr["ds_true"].abs(), 0.5),
            "pair_sigma_x_p50": _q(pr["sigma_x"], 0.5),
            "pair_x_over_ds_p50": _q(pr["x"] / pr["ds_true"].where(pr["ds_true"].abs() > 1e-3), 0.5),
            "pairs_informative": int(pk["pairs_informative"].sum()),
            "month_ends": int(len(mo)), "estimated": int(len(est)), "estimated_year1": int(est["month"].le(12).sum()),
            "estimated_packs": int(est["seed"].nunique()), "held": int(mo["held"].sum()),
            "est_over_true_p50": _q(est["estimate_ah"] / est["truth_ah"], 0.5),
            "width_points_p50": _q(width, 0.5),
            "est_top_share_p50": _q(est["top_share"], 0.5), "est_top_abs_x_p50": _q(est["top_x"].abs(), 0.5),
            "est_top_abs_ds_true_p50": _q(est["top_ds_true"].abs(), 0.5), "est_lev_ratio_p50": _q(est["lev_ratio"], 0.5),
            "est_decayed_count_p50": _q(est["decayed_count"], 0.5), "est_informative_decayed_p50": _q(est["informative_decayed"], 0.5),
            "reproduced_estimated": int(pk["pw_with_value_all"].sum()), "reproduced_held": int(pk["pw_held_all"].sum()),
            "wi_estimated": int(len(wi)), "wi_held": int(mo["wi_held"].sum()),
            "wi_late_month_ends": int(late.sum()), "wi_late_estimated": int(len(wi_late)), "wi_late_held": int(mo.loc[late, "wi_held"].sum()),
            "late_held": int(mo.loc[late, "held"].sum()), "late_estimated": int(len(est[est["month"] >= FIRST_JUDGED_MONTH])),
            "wi_late_width_points_p50": _q(wi_width, 0.5),
            "wi_value_changed": int((np.abs(mo["wi_estimate_ah"] - mo["estimate_ah"]) > 1e-9 * mo["truth_ah"]).sum()),
            "wb_estimated": int((mo["wb_status"] == sim_truth.OK).sum()), "wb_held": int(mo["wb_held"].sum()),
            "wb_late_estimated": int(((mo["wb_status"] == sim_truth.OK) & late).sum()), "wb_late_held": int(mo.loc[late, "wb_held"].sum()),
            "est_attenuation_p50": _q(est["attenuation"], 0.5), "est_attenuation_max": _q(est["attenuation"], 1.0),
            "est_attenuation_min": _q(est["attenuation"], 0.0),
            **_slopes(used, pr),
            "used_err_over_2sigma_share": float(((used["err"] / used["soc_sigma"]).abs() > 2).mean()) if len(used) else math.nan,
            "pairs_x_below_sigma_share": float((pr["x"].abs() < pr["sigma_x"]).mean()) if len(pr) else math.nan,
        })
    out = pd.DataFrame(rows)
    out.to_csv(RESULT, index=False, float_format="%.6g")
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--one"]:
        res = one_pack(sys.argv[2], int(sys.argv[3]))
        print(pd.Series(res["pack"]).to_string())
        mo = res["months"]
        print(mo[mo["status"] == sim_truth.OK].to_string())
        print(res["rests"][res["rests"]["soc_used"]].head(20).to_string())
    elif sys.argv[1:2] == ["--summary"]:
        print(summarise(Path(sys.argv[2])).T.to_string())
        print(quarters(Path(sys.argv[2])).to_string())
    else:
        print(__doc__)
