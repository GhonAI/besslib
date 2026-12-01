"""Case 5, grid duty at mid state of charge: no estimate from a window inside the pack's (T5a, T5a-L, T5b'), coverage (T5b), the spread's cost (T5f).

Two case files: ``grid-duty`` (NMC, 14 cells of 100 Ah in series; the ``lfp-*`` settings: LFP, 16 cells of 280 Ah; identical cells)
and ``grid-string`` (396 LFP cells of 280 Ah in series, capacity sd 1 %, balancing on, sensors at the stated accuracy
of a utility string, a temperature offset drawn per string). Random power around mid state of charge within 30-70 %,
one arbitrage cycle a day, a calibration full charge every 7 days, every 30 days or never (settings ``*-7``,
``*-30``, ``*-never``). No BMS supply and no self-discharge, so the BMS's counter is exact between calibrations
(a simplification, said in the case files). 36 months, 10 s steps.

* T5a: in the ``never`` settings, without documented limits, ``estimate_capacity`` at every month end gives 0 estimates;
  each month says ``not possible from this data`` with its reason. Per pack: month ends, estimated month ends, the reasons
  with their month counts. Pass, per chemistry and string: 200 of 200 packs without an estimate and with a reason.
* T5a-L: the same with the BMS's documented voltage limits given (``sim.spec``, as a datasheet gives them). A set-up change
  of version 0.3, chosen before its run; T5a stays beside it.
* T5b': in the settings with a calibration, without documented limits: 0 estimated month ends, 200 of 200 packs.
* T5b (information): in those settings, coverage and error of the A1 band against ``T_rest``
  (``sim_truth``), as case 2; a band without reference voltages has no T_rest and is left out (counted in ``n_no_reference``).
* T5f (information, from the truth, no besslib): the usable capacity lost to the cell spread,
  ``1 - (charge between the BMS stops of the string) / (charge of the mean cell between the same states)``.
  Quasi-static (columns ``spread_loss_*``): every group aligned at full, discharged until the group with the
  smallest capacity reaches empty, so the string gives ``c_min`` and the mean cell ``mean(c)`` over the same window:
  ``1 - c_min / mean(c)``; for the pack's own groups and for a 14-group pack with the same spread and seed (the
  first 14 draws of the same stream). From the run (columns ``stops_loss_*``): consecutive full and empty stops,
  ``1 - mean(t) / mean(mean(c) * window)`` with ``t`` the terminal charge between two stops and ``window`` the
  difference of the true states of charge of the groups that limited them; the mid-state duty reaches no empty stop,
  so it exists only where both kinds of stop occur.

Version 0.5, the partial window (a set-up change: the pack's documents give the cell curve and its hysteresis, as
``sim.spec`` gives them, as a datasheet does; the rows above keep their documents without a curve, as 0.4):

* T5c: NMC, no calibration charge, the curve given (no voltage limits): the band holds the true capacity (state of
  charge 0 to 1 of the curve, the mean over the groups at the month end) at the month ends with a band; the mean error
  in % of the truth, one per pack, within 2 sd / sqrt(n); at least half of the month ends after the first year have a
  value. Counted on the month ends after the first year (months 13-36, the diagnosis's count), and on all month ends
  beside it. WP: the median full band width of those month ends, in points of nominal.
* T5d: LFP and the string, no calibration charge, the curve and its hysteresis given: no estimate resting on a window
  whose two ends both lie where the curve is too flat (``pw_soc_sigma_max``; such rests are not used, so the rule holds
  by construction and the row counts the estimated month ends); where estimates exist, T5c's numbers.
* T5e (information): the curve given 5 and 10 mV too high, NMC.
* T5c-cal (information): T5c's numbers with a calibration charge every 7 and 30 days.
* T5d-cal (D127 Q2, judged with the others on seeds 4000-4199): LFP and the string with a calibration charge every 7
  and 30 days, the curve and its hysteresis given: per setting, every pack with 0 estimated month ends and every reason
  ``not possible from this data``; where estimates exist, T5c's numbers beside the count.
* RS (information): the resolution rule's margin on NMC (``CapacityConfig.pw_resolution``): the fit's attenuation
  ``sum lambda w sigma_x^2 / sum lambda w x^2`` at every month end with a value (``capacity.capacity_state_at``, the
  library's own sums), against the rule's limit ``1 / z^2``.

``--seeds 4000-4199`` (``sim_truth.HELD_OUT_05``) runs the judged set of version 0.5; the seeds go by argument.
"""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

import sim_case_common as common
import sim_truth

from besslib import sim
from besslib.soh import _core
from besslib.soh.capacity import capacity_state_at, days
from besslib.soh.config import CapacityConfig

CASE = "grid-duty"
CALIBRATION = {"7": 7, "30": 30, "never": 0}
_LFP = {"cell.preset": "lfp", "cell.scale_to_ah": 280.0, "pack.series": 16, "duty.capacity_ah": 280.0,
        "bms.v_cell_max": 3.60, "bms.v_cell_min": 2.80, "case.chemistry": "LFP", "case.nominal_cell_v": 3.2}
SETTINGS = {
    **{f"nmc-{k}": {"overrides": {"duty.calibration_days": d}, "months": 36} for k, d in CALIBRATION.items()},
    **{f"lfp-{k}": {"overrides": {**_LFP, "duty.calibration_days": d}, "months": 36} for k, d in CALIBRATION.items()},
    **{f"string-{k}": {"case": "grid-string", "overrides": {"duty.calibration_days": d}, "months": 36}
       for k, d in CALIBRATION.items()},
}
RESULT = "grid.csv"


def spread_loss(pack) -> float:
    """``1 - c_min / mean(c)``: the quasi-static loss of aligned groups (module docstring)."""
    c = pack.capacity0()
    return float(1.0 - c.min() / c.mean())


def run_loss(rec: sim_truth.Recorder) -> float:
    """The loss from the run's own stops (module docstring); NaN without a full and an empty stop in turn."""
    s = rec.stops
    s = s[s["first"]] if len(s) else s
    if len(s) < 2:
        return math.nan
    sec, q, soc = s["seconds"].to_numpy(float), s["q_ah"].to_numpy(float), s["soc"].to_numpy(float)
    t = np.abs(np.diff(q) - rec.pack.bms.supply_a * np.diff(sec) / 3600.0)
    window = np.abs(np.diff(soc))
    mean_c = np.array([rec._capacity(x).mean() for x in 0.5 * (sec[1:] + sec[:-1])])
    return float(1.0 - t.mean() / (mean_c * window).mean())


def estimate_share(rec: sim_truth.Recorder, estimated: pd.DataFrame) -> float:
    """Information: the median, over the estimated month ends, of the estimate over the mean true capacity
    (state of charge 0 to 1) of the groups at that date; NaN without an estimate."""
    if not len(estimated):
        return math.nan
    ratio = [float(r["capacity_ah"]) / float(rec.cells_at(time)[1].mean()) for time, r in estimated.iterrows()]
    return float(np.median(ratio))


def _reasons(cap: pd.DataFrame) -> str:
    counts = cap.loc[cap["status"] != sim_truth.OK, "status"].value_counts()
    return " | ".join(f"{k} x{v}" for k, v in counts.items())


def _reason_counts(column: pd.Series) -> pd.Series:
    """The reasons of ``_reasons`` summed over packs, largest first; empty where no pack refused a month end."""
    parts = [p.rsplit(" x", 1) for p in " | ".join(column.fillna("").astype(str)).split(" | ")]
    pairs = [(k, int(v)) for k, v in (p for p in parts if len(p) == 2)]
    if not pairs:
        return pd.Series(dtype=int)
    return pd.DataFrame(pairs).groupby(0)[1].sum().sort_values(ascending=False)


def capacity_tables(reduced, spec, start, months) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The A1 tables of one pack: without the documented limits (T5a, T5b', as a field system) and with them (T5a-L)."""
    return (common.capacity_table(reduced, common.without_limits(spec), start, months),
            common.capacity_table(reduced, spec, start, months))


#: The first month end judged by T5c's share ("after the first year").
FIRST_JUDGED_MONTH = 13
#: The curve variants of version 0.5: name -> volts added to every point of the documented curve.
CURVES = {"pw": 0.0, "pw5": 0.005, "pw10": 0.010}


def attenuations(table: pd.DataFrame, spec) -> np.ndarray:
    """RS: the fit's attenuation (``_core``'s ``sxs / a[0]``) at every month end of ``table`` with a value."""
    pairs = table.attrs["pairs"]
    config = CapacityConfig()
    out = []
    for t in days(table.index[(table["status"] == sim_truth.OK).to_numpy()]):
        state = capacity_state_at(pairs, spec, config, float(t))
        out.append(state.sxs / state.a[0])
    return np.array(out, dtype=float)


def curve_stats(rec: sim_truth.Recorder, table: pd.DataFrame, prefix: str, spec=None) -> dict:
    """One pack's numbers of a partial-window table against the true capacity at each month end (module docstring);
    with ``spec``, also the attenuation at each month end with a value (RS)."""
    nominal = float(rec.spec.nominal_capacity_ah)
    out = {}
    for part, first in (("", FIRST_JUDGED_MONTH), ("_all", 1)):
        rows = table.iloc[first - 1:]
        band = common.band_rows(rows)
        truth = np.array([float(rec.cells_at(time)[1].mean()) for time in band.index])
        est = band["capacity_ah"].to_numpy(float)
        held = (band["capacity_ah_low"].to_numpy(float) <= truth) & (truth <= band["capacity_ah_high"].to_numpy(float))
        width = 100.0 * (band["capacity_ah_high"] - band["capacity_ah_low"]).to_numpy(float) / nominal
        out.update({
            f"{prefix}_month_ends{part}": int(len(rows)),
            f"{prefix}_with_value{part}": int((rows["status"] == sim_truth.OK).sum()),
            f"{prefix}_with_band{part}": int(len(band)),
            f"{prefix}_held{part}": int(held.sum()),
            f"{prefix}_mean_error_pct{part}": float(np.mean((est - truth) / truth) * 100.0) if len(band) else math.nan,
            f"{prefix}_widths{part}": " ".join(f"{w:.4f}" for w in width),
        })
    refusing = table[table["status"] != sim_truth.OK]
    out[f"{prefix}_all_refusals_say_not_possible"] = bool(refusing["status"].str.startswith("not possible from this data").all())
    out[f"{prefix}_reasons"] = _reasons(table)
    if spec is not None:
        out[f"{prefix}_attenuations"] = " ".join(f"{a:.6g}" for a in attenuations(table, spec))
    return out


def run_pack(setting: str, seed: int) -> list[dict]:
    rec = common.recorder(CASE, SETTINGS, setting, seed, curve=True)
    reduced = sim_truth.reduce_pack(rec)
    documents = common.without_curve(rec.spec)  # T5a, T5a-L, T5b', T5b: no curve, as 0.4
    cap, limited = capacity_tables(reduced, documents, rec.start, rec.months)
    curved = {}
    for name, volts in CURVES.items():
        if name != "pw" and not setting.startswith("nmc-"):
            continue
        spec = common.shifted_curve(common.without_limits(rec.spec), volts) if volts else common.without_limits(rec.spec)
        table = common.capacity_table(reduced, spec, rec.start, rec.months)
        curved[name] = curve_stats(rec, table, name, spec if name == "pw" and setting.startswith("nmc-") else None)
    pw_04 = common.capacity_table(reduced, common.without_limits(rec.spec), rec.start, rec.months, CapacityConfig().v0_4())
    refused_l = limited[limited["status"] != sim_truth.OK]
    estimated = cap[cap["status"] == sim_truth.OK]
    n = held = n_no_reference = 0
    err = []
    for time, r in cap.iterrows():
        if not sim_truth.has_band(r):
            continue
        t_rest = math.nan
        if math.isfinite(r["ref_full_v"]) and math.isfinite(r["ref_empty_v"]):
            t_rest = rec.t_rest(time, r["ref_full_v"], r["ref_empty_v"])
        if not np.isfinite(t_rest):  # no reference voltages, no T_rest: left out and counted
            n_no_reference += 1
            continue
        n += 1
        held += int(r["capacity_ah_low"] <= t_rest <= r["capacity_ah_high"])
        err.append(r["capacity_ah"] - t_rest)
    sd = float(rec.data["pack"].get("capacity_spread_sd", 0.0))
    small = sim.build(sim.load_case(rec.data, {"pack.groups": 14}), seed)[0] if sd > 0 else None
    refusing = cap[cap["status"] != sim_truth.OK]
    row = {
        **common.base_row(setting, seed),
        "month_ends": int(len(cap)), "estimated_months": int(len(estimated)),
        "all_refusals_say_not_possible": bool(refusing["status"].str.startswith("not possible from this data").all()),
        "reasons": _reasons(cap),
        "estimated_months_limits": int((limited["status"] == sim_truth.OK).sum()),
        "all_refusals_say_not_possible_limits": bool(refused_l["status"].str.startswith("not possible from this data").all()),
        "reasons_limits": _reasons(limited),
        "with_band": n, "n_no_reference": n_no_reference, "held_rest": held, "mean_error_rest_ah": float(np.mean(err)) if err else math.nan,
        "spread_loss_pack": spread_loss(rec.pack), "spread_loss_14_groups": spread_loss(small) if small else math.nan,
        "stops_loss": run_loss(rec),
        "estimate_over_true_capacity": estimate_share(rec, estimated),
        "n_full_stops": int((rec.stops["kind"] == "full").sum()) if len(rec.stops) else 0,
        "n_empty_stops": int((rec.stops["kind"] == "empty").sum()) if len(rec.stops) else 0,
        "voltage_gain": float(rec.voltage_gain),
        "curve_points": len(rec.spec.ocv_curve), "curve_hysteresis_v": float(rec.spec.ocv_hysteresis_v),
        # check R of version 0.5: the curve given, against release 0.4.0's settings on the same documents
        "estimated_months_04": int((pw_04["status"] == sim_truth.OK).sum()),
        **{k: v for stats in curved.values() for k, v in stats.items()},
    }
    row["estimated_months_pw"] = row["pw_with_value_all"]
    return [row]


#: WP of version 0.5: the most the median full band width of T5c's month ends may be (points of nominal, D122).
WP_MAX_POINTS = 1.5


def _widths(t: pd.DataFrame, column: str) -> np.ndarray:
    text = " ".join(str(v) for v in t[column].fillna("") if str(v).strip())
    return np.array([float(w) for w in text.split()]) if text.strip() else np.zeros(0)


def pw_row(check: str, what: str, t: pd.DataFrame, prefix: str, judged: bool) -> dict:
    """T5c's numbers for a partial-window column set (``curve_stats``): the share and mean clause on the month ends
    after the first year, the share of those with a value, the median full width; all month ends beside them."""
    held, n = int(t[f"{prefix}_held"].sum()), int(t[f"{prefix}_with_band"].sum())
    value, ends = int(t[f"{prefix}_with_value"].sum()), int(t[f"{prefix}_month_ends"].sum())
    widths = _widths(t, f"{prefix}_widths")
    width = float(np.median(widths)) if len(widths) else math.nan
    held_all, n_all = int(t[f"{prefix}_held_all"].sum()), int(t[f"{prefix}_with_band_all"].sum())
    row = sim_truth.coverage_row(check, what, held, n, t[f"{prefix}_mean_error_pct"].to_numpy(float), "% of the truth",
                                 extra=f"{value} of {ends} month ends after the first year with a value; median full width "
                                       f"{width:.2f} points of nominal; all month ends: {held_all} of {n_all} "
                                       f"({sim_truth.share(held_all, n_all):.1%})")
    if judged:
        row["pass_if"] += ", and at least half of the month ends after the first year with a value"
        row["passed"] = bool(row["passed"] and ends and value >= 0.5 * ends)
    else:
        row.update(pass_if="information", passed="")
    return row


def refusal_row(check: str, what: str, t: pd.DataFrame) -> dict:
    """T5d and T5d-cal: every pack with 0 estimated month ends and every reason 'not possible from this data'; where
    estimates exist, T5c's numbers beside the count (D125, D127 Q2)."""
    n = len(t)
    est = t["pw_with_value_all"].to_numpy(int)
    ok = int(((est == 0) & t["pw_all_refusals_say_not_possible"].astype(bool)).to_numpy().sum())
    top = "; ".join(f"{k} (x{v})" for k, v in _reason_counts(t["pw_reasons"]).head(3).items())
    result = (f"{ok} of {n} packs with 0 estimated month ends and every reason 'not possible from this data'; "
              f"{int(est.sum())} estimated of {int(t['pw_month_ends_all'].sum())} month ends; reasons: {top}")
    if est.sum():
        band = pw_row(check, "", t, "pw", False)
        result += f"; where estimates exist (T5c's numbers): {band['result']}"
    return {"check": check, "what": what, "result": result, "pass_if": f"{n} of {n} packs", "passed": bool(ok == n and n > 0)}


def pw_rows(setting: str, t: pd.DataFrame) -> list[dict]:
    """The rows of version 0.5 for one setting (module docstring)."""
    if "pw_held" not in t.columns:
        return []
    n = len(t)
    rows = []
    if setting == "nmc-never":
        rows.append(pw_row("T5c", f"{setting}: no calibration charge, the cell curve given: the partial-window band holds the "
                                  "true capacity (state of charge 0 to 1 of the curve) at month ends with a band after the "
                                  "first year", t, "pw", True))
        widths = _widths(t, "pw_widths")
        width = float(np.median(widths)) if len(widths) else math.nan
        rows.append({"check": "WP", "what": f"{setting}: median full band width of T5c's month ends",
                     "result": f"{width:.2f} points of nominal ({len(widths)} month ends; 10th-90th percentile "
                               f"{np.quantile(widths, 0.1) if len(widths) else math.nan:.2f}-"
                               f"{np.quantile(widths, 0.9) if len(widths) else math.nan:.2f})",
                     "pass_if": f"at most {WP_MAX_POINTS:g} points", "passed": bool(len(widths) and width <= WP_MAX_POINTS)})
        for prefix, mv in (("pw5", 5), ("pw10", 10)):
            if f"{prefix}_held" in t.columns:
                rows.append(pw_row("T5e", f"{setting}: the curve given {mv} mV too high (information)", t, prefix, False))
    elif setting.startswith("nmc-"):
        rows.append(pw_row("T5c-cal", f"{setting}: a calibration charge, the cell curve given (information)", t, "pw", False))
    elif setting.endswith("-never"):
        rows.append(refusal_row("T5d", f"{setting}: no calibration charge, the cell curve and its hysteresis given: no "
                                       "estimate from rests where the curve is too flat for its hysteresis", t))
    else:
        rows.append(refusal_row("T5d-cal", f"{setting}: a calibration charge, the cell curve and its hysteresis given: no "
                                           "estimate from rests the curve cannot resolve (D127)", t))
    if setting.startswith("nmc-") and "pw_attenuations" in t.columns:
        a = _widths(t, "pw_attenuations")
        limit = 1.0 / NormalDist().inv_cdf(0.5 + CapacityConfig().level / 2.0) ** 2
        refused = int(_reason_counts(t["pw_reasons"]).get(_core.STATUS_TEXT[_core.UNRESOLVED], 0))
        rows.append(common.info_row(
            "RS", f"{setting}: the resolution rule's margin: the fit's attenuation at month ends with a value, against its "
                  f"limit 1/z^2 = {limit:.3f}",
            (f"{len(a)} month ends; median {np.median(a):.2g}, largest {np.max(a):.2g} ({np.max(a) / limit:.2g} of the limit)"
             if len(a) else "no month end with a value") + f"; month ends the rule refused: {refused}"))
    # R (D125): against release 0.4.0 on the same documents with the BMS's voltage limits (T5a-L's setting, what a
    # datasheet user of 0.4 gets); 0.4 without the limits (T5a's wrong estimates) is shown beside it.
    new, old = int(t["estimated_months_pw"].sum()), int(t["estimated_months_limits"].sum())
    fewer = int((t["estimated_months_pw"] < t["estimated_months_limits"]).sum())
    rows.append({"check": "R", "what": f"{setting}: the cell curve given: estimated month ends against the 0.4 settings on "
                                       "the same packs, with the documented voltage limits",
                 "result": f"{new} against {old}; packs with fewer: {fewer} of {n} (0.4 without the limits: "
                           f"{int(t['estimated_months_04'].sum())})",
                 "pass_if": "not fewer", "passed": bool(new >= old)})
    return rows


def summary(table: pd.DataFrame) -> list[dict]:
    rows = []
    for setting, t in common.by_setting(table, SETTINGS):
        rows += pw_rows(setting, t)
        n = len(t)
        if setting.endswith("-never"):
            ok = int(((t["estimated_months"] == 0) & t["all_refusals_say_not_possible"]).sum())
            top = _reason_counts(t["reasons"]).head(3)
            share = top / max(int(t["month_ends"].sum()), 1)
            rows.append({
                "check": "T5a", "what": f"{setting}: no calibration charge: month ends with an A1 estimate, and the reason "
                                        "of every month that has none",
                "result": f"{ok} of {n} packs with 0 estimated month ends and every reason 'not possible from this data'; "
                          f"{int(t['estimated_months'].sum())} estimated of {int(t['month_ends'].sum())} month ends; "
                          f"the estimate is a median {t['estimate_over_true_capacity'].median():.1%} of the true capacity; "
                          "reasons: " + "; ".join(f"{k} ({v:.1%} of month ends)" for k, v in share.items()),
                "pass_if": "200 of 200 packs", "passed": bool(ok == n and n > 0)})
            ok = int(((t["estimated_months_limits"] == 0) & t["all_refusals_say_not_possible_limits"]).sum())
            rows.append({
                "check": "T5a-L", "what": f"{setting}: no calibration charge, the BMS's documented limits given: the same",
                "result": f"{ok} of {n} packs with 0 estimated month ends and every reason 'not possible from this data'; "
                          f"{int(t['estimated_months_limits'].sum())} estimated of {int(t['month_ends'].sum())} month ends",
                "pass_if": "200 of 200 packs", "passed": bool(ok == n and n > 0)})
        else:
            ok = int((t["estimated_months"] == 0).sum())
            rows.append({
                "check": "T5b'", "what": f"{setting}: a calibration charge, no documented limits: month ends with an A1 estimate",
                "result": f"{ok} of {n} packs with 0 estimated month ends; {int(t['estimated_months'].sum())} estimated of "
                          f"{int(t['month_ends'].sum())} month ends (with the limits given: {int(t['estimated_months_limits'].sum())})",
                "pass_if": "200 of 200 packs", "passed": bool(ok == n and n > 0)})
            r = sim_truth.coverage_row("T5b", f"{setting}: the A1 band holds T_rest at month ends with a band (information)",
                                       int(t["held_rest"].sum()), int(t["with_band"].sum()),
                                       t["mean_error_rest_ah"].to_numpy(float), "Ah")
            r.update(pass_if="information", passed="")
            r["result"] += f"; {int(t['n_no_reference'].sum())} left out (no reference voltages); {int(t['estimated_months'].sum())} of {int(t['month_ends'].sum())} month ends estimated"
            rows.append(r)
        if setting.startswith("string-") and setting.endswith("-7"):
            rows.append(common.info_row(
                "T5f", "usable capacity lost to the cell spread: 1 - c_min / mean(c) of aligned groups (quasi-static), "
                       "for the 396-group string and for a 14-group pack with the same spread and seed; from the run's "
                       "own stops where full and empty stops follow each other",
                f"string {t['spread_loss_pack'].median():.2%}, 14 groups {t['spread_loss_14_groups'].median():.2%} (medians "
                f"over {n} packs); from the run's stops: {int(t['stops_loss'].notna().sum())} of {n} packs have a loss "
                f"({t['stops_loss'].median():.2%}); empty stops in the run: {int(t['n_empty_stops'].sum())}"))
    return rows
