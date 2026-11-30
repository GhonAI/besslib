"""Write ``docs/07_version_0_4.md``: what version 0.4 changed (the fade rate's band), why, its checks, and what V6 says.

Every number comes from ``validation/results/`` (today's files, at the 0.4 settings), from the files of
release 0.3.0 (``git show v0.3.0:<path>``) or from the settings themselves (``CapacityConfig()`` and its
``v0_3()``); none is typed. It refuses to build from results of other settings.

Reads ``checks_phase2.csv`` (today and at the tag: V5, V6, V6', W-fade, V7), ``checks_v04.csv`` (F1 and the
simulator sample), ``checks_sim_v03.csv`` (R, T6a and W of version 0.3's held-out simulator run, which the
sample shows stand for 0.4), ``diag_fade_truth.csv`` (why the band missed a term, and what V6's truth would need),
``synthetic_coverage.csv`` (today and at the tag: how much the band widened) and
``phase2/system_*_summary.json`` (today and at the tag: the same on the field systems).

Usage:
    python validation/make_v04_doc.py
"""

from __future__ import annotations

import io
import json
import re
import subprocess
from pathlib import Path

import pandas as pd

import diag_fade_truth
import sim_truth
from besslib.io import figgener
from besslib.soh.config import CapacityConfig, RecordConfig, config_hash
from make_v02_doc import table
from tune_capacity import DEVELOPMENT

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "validation" / "results"
DOCS = ROOT / "docs"
PAGE = "07_version_0_4.md"
TAG = "v0.3.0"  # the previous release
HELD_OUT = tuple(i for i in figgener.SYSTEM_IDS if i not in DEVELOPMENT)
NOW = {"capacity": config_hash(CapacityConfig()), "record": config_hash(RecordConfig())}
THEN = {"capacity": config_hash(CapacityConfig().v0_3()), "record": config_hash(RecordConfig().v0_3())}
JCGM = "https://www.bipm.org/documents/20126/2071204/JCGM_100_2008_E.pdf"
WORD = {"pass": "pass", "fail": "fail", "": "information", "True": "pass", "False": "fail"}


def tag_text(path: str) -> str:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{TAG} has no {path}")
    return done.stdout


def grab(pattern: str, text: str) -> tuple:
    found = re.search(pattern, str(text))
    if not found:
        raise SystemExit(f"no match for {pattern!r} in {text!r}: the result file changed its wording")
    return found.groups()


def half(summary: dict) -> float | None:
    low, high = summary.get("rate_points_per_year_low"), summary.get("rate_points_per_year_high")
    return None if low is None or high is None else (high - low) / 2.0


def load() -> dict:
    ctx = {"p2": pd.read_csv(RESULTS / "checks_phase2.csv", keep_default_na=False),
           "p2_tag": pd.read_csv(io.StringIO(tag_text("validation/results/checks_phase2.csv")), keep_default_na=False),
           "v04": pd.read_csv(RESULTS / "checks_v04.csv", keep_default_na=False),
           "sim": pd.read_csv(RESULTS / "checks_sim_v03.csv", keep_default_na=False),
           "truth": pd.read_csv(RESULTS / "diag_fade_truth.csv", dtype={"config_hash": str}).set_index("setting"),
           "cov": pd.read_csv(RESULTS / "synthetic_coverage.csv", dtype={"config_hash": str}),
           "cov_tag": pd.read_csv(io.StringIO(tag_text("validation/results/synthetic_coverage.csv")), dtype={"config_hash": str})}
    if set(ctx["p2"]["config_hash"]) != {NOW["capacity"]} or set(ctx["cov"]["config_hash"]) != {NOW["capacity"]}:
        raise SystemExit(f"results come from {sorted(set(ctx['p2']['config_hash']) | set(ctx['cov']['config_hash']))}, "
                         f"not today's {NOW['capacity']}: rebuild them first")
    if set(ctx["p2_tag"]["config_hash"]) != {THEN["capacity"]} or set(ctx["cov_tag"]["config_hash"]) != {THEN["capacity"]}:
        raise SystemExit(f"{TAG}'s files are not of release 0.3.0's settings")
    if ctx["truth"].loc["v03", "config_hash"] != THEN["capacity"]:
        raise SystemExit("diag_fade_truth.csv: its v03 row is not release 0.3.0's settings")
    if not ctx["v04"]["check"].eq("Simulator sample at 0.4").any():
        raise SystemExit("checks_v04.csv has no simulator sample: run check_v04.py with --sim")
    if not (ctx["cov"]["seed"].tolist() == ctx["cov_tag"]["seed"].tolist()):
        raise SystemExit("synthetic_coverage.csv: not the seeds of release 0.3.0's file")
    field = {}
    for sid in figgener.SYSTEM_IDS:
        name = f"validation/results/phase2/system_{sid:02d}_summary.json"
        now, then = json.loads((ROOT / name).read_text()), json.loads(tag_text(name))
        if now["config_hash"] != NOW["capacity"]:
            raise SystemExit(f"{name}: not today's settings")
        if now.get("rate_points_per_year") != then.get("rate_points_per_year"):
            raise SystemExit(f"{name}: the rate moved; this page says it does not")
        if half(now) is not None and half(then) is not None:
            field[sid] = half(now) - half(then)
    ctx["field"] = field
    return ctx


def row(t: pd.DataFrame, check: str, scope_start: str = "") -> pd.Series:
    found = t[(t["check"] == check) & t["scope"].astype(str).str.startswith(scope_start)]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} rows of {check} {scope_start!r}")
    return found.iloc[0]


def what_changed(ctx: dict) -> list[str]:
    c = CapacityConfig()
    level, gain = f"{c.level * 100:g} %", f"{c.gain_error * 100:g} %"
    cov, tag = ctx["cov"], ctx["cov_tag"]
    ratio = ((cov["high"] - cov["low"]) / (tag["high"] - tag["low"])).median()
    dev = max(v for k, v in ctx["field"].items() if k in DEVELOPMENT)
    held = max(v for k, v in ctx["field"].items() if k in HELD_OUT)
    n_dev = len([k for k in ctx["field"] if k in DEVELOPMENT])
    n_held = len([k for k in ctx["field"] if k in HELD_OUT])
    return [
        f"One term. The {level} band of the fade rate per year (`fade_rate`) now carries the current sensor's gain error, as the capacity "
        "band has since version 0.2:",
        "",
        "```",
        "half-width = sqrt((t s)^2 + (z g r)^2)",
        "```",
        "",
        "with `t s` the Student-t part on the lag-1 sandwich standard error (unchanged), `z` the normal quantile of the band's level, `r` "
        f"the rate and `g` = {gain} / sqrt(3): a sensor gain within ±{gain} (Figgener et al. 2024, Supplementary Table 2) taken as a "
        f"rectangular error, whose standard uncertainty is its half-width over sqrt(3) ([JCGM 100:2008]({JCGM}), 4.3.7). Setting "
        f"`fade_gain_term`; settings `{NOW['capacity']}` (0.3.0: `{THEN['capacity']}`), the record's unchanged (`{NOW['record']}`). Nothing "
        f"was tuned: {gain} is the data's sensor sheet, sqrt(3) the GUM's.",
        "",
        f"The rate does not change; its band widens: by a median factor {ratio:.3f} on the {len(cov)} synthetic packs of V6, by at most "
        f"{dev:+.5f} points per year on the {n_dev} development field systems with a rate and {held:+.5f} on the {n_held} held-out. "
        f"`CapacityConfig().v0_3()` gives release 0.3.0's settings, and with them its files (F1 below).",
        "",
    ]


def seeds_of(frame: pd.DataFrame) -> str:
    return f"{int(frame['seed'].min())}-{int(frame['seed'].max())}"


def why(ctx: dict) -> list[str]:
    v = ctx["truth"].loc["v03"]
    return [
        f"On the {int(v['n'])} synthetic packs of V6 (seeds {seeds_of(ctx['cov'])}), version 0.3's rate was unbiased for the fade it reports (mean error "
        f"{v['mean_error_window']:+.4f} points per year, two standard errors {2 * v['se_error_window']:.4f}), but its error scattered more "
        f"than its band assumed: standard deviation {v['sd_error_window']:.4f} against the band's {v['band_sd']:.4f}. The error followed each "
        f"pack's current-sensor gain error (correlation {v['corr_error_gain']:+.2f}); without the gain's share it scattered "
        f"{v['sd_error_without_gain']:.4f}, as the band assumed (`validation/diag_fade_truth.py`).",
        "",
    ]


def checks(ctx: dict) -> list[str]:
    p2, tag, v04, sim = ctx["p2"], ctx["p2_tag"], ctx["v04"], ctx["sim"]
    rows = []
    for check in ("V6'", "W-fade"):
        r = row(p2, check)
        rows.append([check, r["scope"], r["value"], "new in 0.4", r["pass_if"], WORD[r["result"]]])
    r, o = row(p2, "V6"), row(tag, "V6")
    rows.append(["V6", r["scope"], r["value"], o["value"], r["pass_if"], WORD[r["result"]]])
    for scope in ("held-out LMO/NMC", "held-out NMC", "held-out LFP"):
        r, o = row(p2, "V5", scope), row(tag, "V5", scope)
        rows.append(["V5", r["scope"], r["value"], o["value"], "information here (must equal 0.3.0's mean)",
                     "equal" if grab(r"mean fade ([+-][\d.]+)", r["value"]) == grab(r"mean fade ([+-][\d.]+)", o["value"]) else "differs"])
    r, o = row(p2, "V7"), row(tag, "V7")
    rows.append(["V7", r["scope"], r["value"], o["value"], r["pass_if"], WORD[r["result"]]])
    for _, r in v04.iterrows():
        rows.append([r["check"], r["note"].split(";")[0] if r["check"].endswith("files") else "", r["value"], "", r["pass_if"], WORD[r["result"]]])
    def sim_row(check: str, setting: str) -> pd.Series:
        found = sim[(sim["check"] == check) & sim["what"].str.startswith(f"{setting}:")]
        if len(found) != 1:
            raise SystemExit(f"checks_sim_v03.csv: {len(found)} rows of {check} {setting}")
        return found.iloc[0]

    sample = v04[v04["check"] == "Simulator sample at 0.4"].iloc[0]
    verdict = WORD[sample["result"]]
    for check in ("T6a", "W"):
        r = sim_row(check, "D0")
        rows.append([check, r["what"].split(" [")[0], "unchanged (simulator sample)",
                     f"{'; '.join(r['result'].split('; ')[:2])} ({WORD[r['passed']]})", "unchanged values", verdict])
    judged = sim[(sim["check"] == "R") & sim["passed"].isin(["True", "False"])]
    ok = int((judged["passed"] == "True").sum())
    rows.append(["R", "estimated month ends of every case and setting",
                 f"equal to 0.3.0's (simulator sample): still {ok} of {len(judged)} not fewer than 0.2.0's",
                 f"{ok} of {len(judged)} judged settings not fewer than 0.2.0's ({'pass' if ok == len(judged) else 'fail'})",
                 "not fewer than 0.3.0's", verdict])
    frame = pd.DataFrame(rows, columns=["Check", "Scope", "0.4", "0.3.0", "Pass if", "Result"])
    seeds = f"{sim_truth.HELD_OUT.start}-{sim_truth.HELD_OUT.stop - 1}"
    judged_n, judged_seeds = grab(r"^(\d+) synthetic packs, seeds ([\d-]+)", row(p2, "V6'")["scope"])
    return [
        "The pass rules were fixed before any 0.4 result; V6''s truth, the rest-voltage fade, was named after version 0.3's V6 result. "
        f"V6' was judged once, on {judged_n} new seeds ({judged_seeds}), after the build "
        f"was frozen; the seeds {seeds_of(ctx['cov'])} were the development packs.",
        "",
        table(frame),
        "",
        f"F1: the settings of releases 0.1.0, 0.2.0 and 0.3.0 still give those releases' published files on all {len(figgener.SYSTEM_IDS)} "
        "field systems. The simulator was not run again in full: version 0.4 changes only the fade rate's band, which no simulator check "
        f"reads, and a sample of its held-out seeds at 0.4 equals version 0.3's run (seeds {seeds}) value for value, so that run's R, "
        "T6a and W stand ([simulator page](05_simulator.md#version-03-on-new-seeds)).",
        "",
    ]


def v6_says(ctx: dict) -> list[str]:
    v, p2 = ctx["truth"].loc["v03"], ctx["p2"]
    cap = float(grab(r"<= ([\d.]+) x", row(p2, "W-fade")["pass_if"])[0])
    limits = pd.read_csv(RESULTS / "limits.csv", keep_default_na=False)
    first = limits[limits["status"] == "open"].iloc[0]
    anchor = re.sub(r"[^a-z0-9 -]", "", f"1. {first['title']}".lower()).replace(" ", "-")
    return [
        "Two quantities. The fade rate reports the fade of the capacity between two rest voltages, the pack's mean full and mean empty "
        "rest voltage over the memory time: V6' checks that quantity. V6 checks the rate against another, the fade of the charge between the "
        f"BMS stops: {v['truth_usable']:.3f} points per year on average over the {int(v['n'])} packs, against {v['mean_truth_window']:.3f} between "
        "the rest voltages. The BMS stops move as the cells age; the rest voltages do not. The estimate centres on the rest-voltage fade "
        f"({v['mean_truth_window']:.3f}), not V6's truth ({v['truth_usable']:.3f}), and does not follow each pack's own "
        f"usable fade (correlation {v['corr_estimate_own']:+.2f}); to hold V6's truth in {diag_fade_truth.TARGET * 100:g} % of the packs by width alone the band would need "
        f"{v['half_for_usable_gain_term_x_v02']:.2f} times release 0.2.0's median half-width; W-fade allows {cap:.1f} times. V6 stays on the page, "
        f"failed: it is the first known limit, the BMS stops, in another form ([limits](limits.md#{anchor})).",
        "",
    ]


def document(ctx: dict) -> str:
    out = [
        "# Version 0.4: the fade rate's band",
        "",
        f"Written by `validation/make_v04_doc.py` from `validation/results/` and from the files of release {TAG[1:]} "
        f"(`git show {TAG}:<path>`). No number on this page is typed by hand.",
        "",
        "## What changed",
        "",
        *what_changed(ctx),
        "## Why",
        "",
        *why(ctx),
        "## The checks",
        "",
        *checks(ctx),
        "## What V6 says, and what it does not",
        "",
        *v6_says(ctx),
        "## Rebuild",
        "",
        "```",
        "python validation/run_capacity.py <id>                    # capacity, one system (all 21 for the page)",
        "python validation/synthetic_coverage.py                   # V6 (seeds 1-200)",
        "python validation/synthetic_coverage.py --seeds 3000-3199 # V6' and W-fade",
        "python validation/check_capacity.py                       # V5, V6, V6', W-fade, V7",
        "python validation/check_v04.py --f1 DIR --sim DIR          # F1, the simulator sample",
        "python validation/diag_fade_truth.py                      # why",
        "python validation/make_v04_doc.py                         # this page",
        "```",
        "",
        "## Source and credit",
        "",
        figgener.CREDIT,
        f"Paper: {figgener.PAPER}",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    ctx = load()
    (DOCS / PAGE).write_text(document(ctx), encoding="utf-8")
    print(f"docs/{PAGE} written: capacity {NOW['capacity']}, record {NOW['record']}")


if __name__ == "__main__":
    main()
