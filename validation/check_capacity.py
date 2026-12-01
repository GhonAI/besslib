"""Phase 2: the checks V2-V8, from the frozen run's result files.

Rules fixed before the held-out run:

* A test without an estimate counts as an infinite error and as not held (as in tuning).
* V2 and V4 use all 28 held-out LMO/NMC tests. Tests 03/3 and 08/1 (more than 1 % of
  their capacity discharged in the hour before) are flagged, with an information line
  without them.
* V5 compares the mean fade rate of the held-out systems of each chemistry with the
  paper's (3.1, 1.9 and 2.0 points per year of decrease for LMO/NMC, NMC and LFP); all 21
  systems are an information line.
* V6 (seeds 1-200), V6' and W-fade (version 0.4; judged on seeds 3000-3199, information
  on seeds 1-200) are read from the synthetic packs' files of ``synthetic_coverage.py``.
* V7 runs the step-by-step core against the batch path at every day of three
  development test months: for systems 01, 07 and 17 (one of each chemistry), the month
  of the first test with an estimate. Only the estimate's status chooses the month; no
  test value enters the choice.

A check without results (no held-out tests or systems yet, or fewer than 21 systems for
V8) is written as ``not run``, never as ``fail``.

Writes ``validation/results/checks_phase2.csv`` and ``validation/results/phase2_tests.csv``.

Usage:
    python validation/check_capacity.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from besslib.io import figgener
from besslib.soh.capacity import _solve, _z, capacity_state_at, days, run_core
from besslib.soh.config import CapacityConfig, config_hash

from tune_capacity import DEVELOPMENT, estimate_at_tests, reference_tests
from reduce_events import rest_file

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "validation" / "results"
PHASE2 = RESULTS / "phase2"
FLAGGED = ("03/3", "08/1")
PAPER_FADE = {"LMO/NMC": -3.1, "NMC": -1.9, "LFP": -2.0}  # points per year, algorithm (Figgener et al. 2024)
NOT_RUN = "not run"
V7_SYSTEMS = (1, 7, 17)  # LMO/NMC, NMC, LFP


def load():
    tests = pd.concat([pd.read_csv(p, parse_dates=["time"]) for p in sorted(PHASE2.glob("system_*_tests.csv"))], ignore_index=True)
    summaries = pd.DataFrame([json.loads(p.read_text()) for p in sorted(PHASE2.glob("system_*_summary.json"))])
    return tests, summaries


def accuracy(rows: pd.DataFrame) -> dict:
    err = rows["error_points"].abs().fillna(np.inf)
    return {
        "n": int(len(rows)),
        "n_estimated": int(rows["capacity_ah"].notna().sum()),
        "median_abs_error": float(np.median(err)) if len(rows) else np.nan,
        "median_error": float(rows["error_points"].median()),
        "coverage": float(rows["held"].fillna(False).astype(bool).mean()) if len(rows) else np.nan,
    }


def v7(config: CapacityConfig) -> dict:
    """Core against batch path, every day of three development test months."""
    tests = reference_tests("development")
    worst = 0.0
    n = 0
    months = []
    for sid in V7_SYSTEMS:
        spec = figgener.pack_spec(sid)
        per_test, pairs, _ = estimate_at_tests(pd.read_parquet(rest_file(sid, config.current_c_rate)), sid, tests, config)
        per_test = per_test.sort_values("time")
        estimated = per_test.loc[per_test["status"] == "estimated", "test_id"]
        if estimated.empty:
            continue
        test_id = estimated.iloc[0]
        months.append(test_id)
        onset = tests.loc[tests["test_id"] == test_id, "onset"].iloc[0]
        at = pd.date_range(onset.to_period("M").start_time, onset.to_period("M").end_time.normalize(), freq="D")
        core = run_core(pairs, spec, config, at)
        z = _z(config.level)
        for when, c in zip(days(at), core):
            b = _solve(capacity_state_at(pairs, spec, config, float(when)), float(when), z, config)
            if c.status == 0 and b.status == 0:
                worst = max(worst, abs(b.theta[0] - c.theta[0]) / abs(c.theta[0]), abs(b.high - c.high) / abs(c.high))
                n += 1
    return {"max_relative_difference": worst, "n_estimates": n, "months_of": months}


def synthetic_rows(digest: str) -> list[tuple]:
    """V6 on seeds 1-200; V6' and W-fade, judged on seeds 3000-3199 and information on seeds 1-200."""
    import synthetic_coverage as sc

    tables = {}
    for seeds in (sc.V6_SEEDS, sc.V6_PRIME_SEEDS):
        path = sc.result_file(*seeds)
        if path.exists():
            t = pd.read_csv(path, dtype={"config_hash": str})
            if set(t["config_hash"]) != {digest}:
                raise SystemExit(f"{path.name} holds results of {sorted(set(t['config_hash']))}, not of {digest}: rerun synthetic_coverage.py")
            tables[seeds] = t
    rows = []
    lo, hi = sc.PASS_RANGE
    v6_rule = f"{lo * 100:.0f}-{hi * 100:.0f} % and mean error within 2 sd / sqrt(n)"
    w_rule = f"median half-width <= {sc.W_FADE_FACTOR:.1f} x release 0.2.0's"

    def fade_pair(t: pd.DataFrame, judged: bool) -> list[tuple]:
        v, w = sc.v6_prime(t), sc.w_fade(t)
        scope = f"{len(t)} synthetic packs, seeds {int(t['seed'].min())}-{int(t['seed'].max())}"
        scope += "" if judged else " (where the fade band was built; information)"
        return [
            ("V6'" if judged else "V6' info", scope,
             f"band held each pack's rest-voltage fade in {v['held']} of {v['n']} ({v['share']:.1%}); mean error "
             f"{v['mean_error']:+.4f} points/year, limit +-{v['limit']:.4f} ({v['n_estimated']} packs with an estimate)",
             v6_rule if judged else "information", v["passed"] if judged else None),
            ("W-fade" if judged else "W-fade info", scope,
             f"median half-width {w['median_half']:.4f} points/year, {w['ratio']:.2f} x release 0.2.0's {w['v02_median_half']:.4f} "
             f"(seeds {sc.V6_SEEDS[0]}-{sc.V6_SEEDS[1]})",
             w_rule if judged else "information", w["passed"] if judged else None),
        ]

    if sc.V6_SEEDS in tables:
        synth = tables[sc.V6_SEEDS]
        share = synth["held"].mean()
        rows.append(("V6", f"{len(synth)} synthetic packs", f"band held the true usable fade ({synth['truth_points_per_year'].iloc[0]:.2f}) in {share:.1%}", "85-95 %", bool(0.85 <= share <= 0.95)))
    if sc.V6_PRIME_SEEDS in tables:
        rows += fade_pair(tables[sc.V6_PRIME_SEEDS], judged=True)
    else:
        seeds = f"seeds {sc.V6_PRIME_SEEDS[0]}-{sc.V6_PRIME_SEEDS[1]}"
        rows += [("V6'", f"200 synthetic packs, {seeds}", f"no results yet ({seeds} not run)", v6_rule, NOT_RUN),
                 ("W-fade", f"200 synthetic packs, {seeds}", f"no results yet ({seeds} not run)", w_rule, NOT_RUN)]
    if sc.V6_SEEDS in tables:
        rows += fade_pair(tables[sc.V6_SEEDS], judged=False)
    return rows


def main() -> None:
    config = CapacityConfig()
    digest = config_hash(config)
    tests, summaries = load()
    hashes = set(tests["config_hash"]) | set(summaries["config_hash"])
    if hashes != {digest}:
        raise SystemExit(f"results come from settings {sorted(hashes)}, not the frozen {digest}: rerun run_capacity.py")
    tests["flag"] = np.where(tests["test_id"].isin(FLAGGED), "discharged >1 % in the hour before", "")
    tests.to_csv(RESULTS / "phase2_tests.csv", index=False, float_format="%.4f")

    held = tests[tests["set"] == "held-out"]
    lmo_nmc = held[held["chemistry"].isin(["LMO/NMC", "NMC"])]
    lfp = held[held["chemistry"] == "LFP"]
    a2 = accuracy(lmo_nmc)
    a2b = accuracy(lmo_nmc[~lmo_nmc["test_id"].isin(FLAGGED)])
    a3 = accuracy(lfp)
    none = "no held-out results yet (0 tests)"
    rows = [
        ("V2", "held-out LMO/NMC and NMC", f"median |error| {a2['median_abs_error']:.2f} points ({a2['n_estimated']}/{a2['n']} estimated)" if a2["n"] else none, "<= 3 points", a2["median_abs_error"] <= 3.0 if a2["n"] else NOT_RUN),
        ("V2 info", "same, without 03/3 and 08/1", f"median |error| {a2b['median_abs_error']:.2f} points ({a2b['n']} tests)" if a2b["n"] else none, "information", None),
        ("V3", "held-out LFP", f"median |error| {a3['median_abs_error']:.2f} points; median error {a3['median_error']:+.2f} ({a3['n_estimated']}/{a3['n']} estimated)" if a3["n"] else none, "<= 5 points, bias shown", a3["median_abs_error"] <= 5.0 if a3["n"] else NOT_RUN),
        ("V4", "held-out LMO/NMC and NMC", f"band held the test in {a2['coverage']:.0%} of {a2['n']}" if a2["n"] else none, ">= 80 %", a2["coverage"] >= 0.80 if a2["n"] else NOT_RUN),
        ("V4 info", "held-out LFP", f"band held the test in {a3['coverage']:.0%} of {a3['n']}" if a3["n"] else none, "information", None),
        ("V4 info", "same as V4, without 03/3 and 08/1", f"band held the test in {a2b['coverage']:.0%} of {a2b['n']}" if a2b["n"] else none, "information", None),
    ]
    for chem, paper in PAPER_FADE.items():
        mine = summaries[(summaries["chemistry"] == chem) & (summaries["set"] == "held-out")]["rate_points_per_year"].dropna()
        every = summaries[summaries["chemistry"] == chem]["rate_points_per_year"].dropna()
        mean = float(mine.mean()) if len(mine) else np.nan
        value = f"mean fade {mean:+.2f} points/year; paper {paper:+.1f}" if len(mine) else "no held-out results yet (0 systems)"
        if len(mine) > 1:  # leave one out: the mean without each system in turn (information; the rule reads the mean)
            loo = [float(mine.drop(i).mean()) for i in mine.index]
            value += f"; without one system {min(loo):+.2f} to {max(loo):+.2f}"
        rows.append(("V5", f"held-out {chem} ({len(mine)} systems)", value, "within +-0.5", bool(abs(mean - paper) <= 0.5) if len(mine) else NOT_RUN))
        rows.append(("V5 info", f"all {chem} ({len(every)} systems)", f"mean fade {every.mean():+.2f} points/year" if len(every) else "no results yet (0 systems)", "information", None))
    rows += synthetic_rows(digest)
    v = v7(config)
    rows.append(("V7", f"core against batch path, {v['n_estimates']} daily estimates (months of tests {', '.join(v['months_of'])})", f"max relative difference {v['max_relative_difference']:.1e}", "<= 1e-6", v["max_relative_difference"] <= 1e-6))
    complete = len(summaries) == 21 and set(summaries["config_hash"]) == {digest}
    rows.append(("V8", "21 systems", "one command per system: python validation/run_capacity.py <id>", "all 21 rebuilt with one hash", complete if len(summaries) == 21 else NOT_RUN))
    table = pd.DataFrame(rows, columns=["check", "scope", "value", "pass_if", "passed"])
    table["result"] = table["passed"].map({True: "pass", False: "fail", None: "", NOT_RUN: "not run"})
    table["config_hash"] = digest
    table.drop(columns="passed").to_csv(RESULTS / "checks_phase2.csv", index=False)
    print(table[["check", "scope", "value", "result"]].to_string(index=False))


if __name__ == "__main__":
    main()
