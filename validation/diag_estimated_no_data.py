"""Month ends that say ``estimated`` although the system recorded no data in that month. A count, not a check.

The monthly capacity tables (``validation/results/phase2/system_*_monthly.csv``, release 0.4.0's held-out and development
run as published) carry the fit with forgetting forward from the last pair, so across a gap in the record the status can
stay ``estimated`` while no new data came in. A month "has data" when ``validation/results/coverage.csv`` lists it for the
system: the rule of the README figure (``make_readme.py``), which leaves such month ends blank.

For each of the 21 systems it writes: month ends, ``estimated`` month ends, month ends without data, and those without data
that say ``estimated``, with their first and last date, the longest such run, and the days from the last month with data to
the latest of them. Writes ``validation/results/diag_estimated_no_data.csv`` (one row per system and a row "all").

Usage:
    python validation/diag_estimated_no_data.py    # seconds
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

RESULTS = Path(__file__).resolve().parent / "results"
OUT = RESULTS / "diag_estimated_no_data.csv"


def count() -> pd.DataFrame:
    coverage = pd.read_csv(RESULTS / "coverage.csv", parse_dates=["month"])
    rows = []
    for path in sorted((RESULTS / "phase2").glob("system_*_monthly.csv")):
        sid = int(path.stem.split("_")[1])
        monthly = pd.read_csv(path, parse_dates=["time"])
        with_data = coverage.loc[coverage["system_id"] == sid, "month"]
        periods = set(with_data.dt.to_period("M"))
        has = monthly["time"].dt.to_period("M").isin(periods).to_numpy()
        est = (monthly["status"] == "estimated").to_numpy()
        bad = est & ~has
        run = longest = 0
        for b in bad:
            run = run + 1 if b else 0
            longest = max(longest, run)
        bad_times = monthly.loc[bad, "time"]
        last_data_before = None
        if len(bad_times):
            before = with_data[with_data.dt.to_period("M") < bad_times.max().to_period("M")]
            last_data_before = (before.max() + pd.offsets.MonthEnd(0)) if len(before) else None
        rows.append({
            "system": f"{sid:02d}", "month_ends": int(len(monthly)), "estimated": int(est.sum()),
            "without_data": int((~has).sum()), "estimated_without_data": int(bad.sum()),
            "first": bad_times.min().date().isoformat() if len(bad_times) else "",
            "last": bad_times.max().date().isoformat() if len(bad_times) else "",
            "longest_run": int(longest),
            "days_since_data_at_last": int((bad_times.max() - last_data_before).days) if last_data_before is not None else "",
        })
    out = pd.DataFrame(rows)
    total = {"system": "all", **{c: int(out[c].sum()) for c in ("month_ends", "estimated", "without_data", "estimated_without_data")},
             "first": "", "last": "", "longest_run": int(out["longest_run"].max()), "days_since_data_at_last": ""}
    out = pd.concat([out, pd.DataFrame([total])], ignore_index=True)
    out.insert(1, "systems_affected", "")
    out.loc[out["system"] == "all", "systems_affected"] = str(int((out["estimated_without_data"].iloc[:-1] > 0).sum()))
    out.to_csv(OUT, index=False)
    return out


if __name__ == "__main__":
    print(count().to_string())
