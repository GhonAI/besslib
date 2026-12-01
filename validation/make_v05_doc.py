"""Write ``docs/08_version_0_5.md``: what version 0.5 changed (the partial window, the refusal of a month without data),
its checks, T5c's failure, and what the method does not see.

Every number comes from ``validation/results/`` (today's files) or from the settings themselves (``CapacityConfig()`` and
release 0.4.0's ``v0_4()``); none is typed. It refuses to build from results of other settings, and where a sentence's words
(fails, holds, did not bind) no longer fit its numbers.

Reads ``checks_sim_v05.csv`` (case 5, judged once on the seeds of ``sim_v05/grid.csv``), ``sim_v05/checks_development.csv``
(the same checks on the development seeds, the last development run), ``sim_v05/grid.csv`` (seeds, packs, the hysteresis given),
``checks_v05.csv`` (F1, F2, ND, the simulator sample, the resolution rule on development packs),
``diag_estimated_no_data.csv`` (the month ends without data), ``diag_partial_string.csv`` and
``diag_partial_string_quarters.csv`` (string-7 and the simulator's LFP rest above its curve) and ``checks_phase2.csv``
(today's capacity hash).

Usage:
    python validation/make_v05_doc.py
"""

from __future__ import annotations

import re
from pathlib import Path
from statistics import NormalDist

import pandas as pd

from besslib.io import figgener
from besslib.soh import _core
from besslib.soh.config import CapacityConfig, RecordConfig, config_hash
from make_v02_doc import table

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "validation" / "results"
DOCS = ROOT / "docs"
PAGE = "08_version_0_5.md"
TAG = "v0.4.0"  # the previous release: its settings are CapacityConfig().v0_4()
NOW = {"capacity": config_hash(CapacityConfig()), "record": config_hash(RecordConfig())}
THEN = {"capacity": config_hash(CapacityConfig().v0_4()), "record": config_hash(RecordConfig().v0_4())}
JCGM = "https://www.bipm.org/documents/20126/2071204/JCGM_100_2008_E.pdf"
PLETT = "https://patents.google.com/patent/US8041522B2/en"
LIN = "https://doi.org/10.1149/2.0791509jes"
TAGS = re.compile(r" \(D\d+\)")  # the project's own decision numbers in result-file texts: not shown on the page
COUNT = {"2": "two", "3": "three", "4": "four", "5": "five", "6": "six"}
WORD = {"pass": "pass", "fail": "fail", "": "information", "True": "pass", "False": "fail", "information": "information"}
NMC = ("nmc-never", "nmc-7", "nmc-30")
REFUSED = ("lfp-never", "string-never", "lfp-7", "lfp-30", "string-7", "string-30")


def grab(pattern: str, text: str) -> tuple:
    found = re.search(pattern, str(text))
    if not found:
        raise SystemExit(f"no match for {pattern!r} in {text!r}: the result file changed its wording")
    return found.groups()


def load() -> dict:
    ctx = {"sim": pd.read_csv(RESULTS / "checks_sim_v05.csv", keep_default_na=False),
           "dev": pd.read_csv(RESULTS / "sim_v05" / "checks_development.csv", keep_default_na=False),
           "grid": pd.read_csv(RESULTS / "sim_v05" / "grid.csv", usecols=["setting", "seed", "capacity_config_hash",
                                                                         "curve_hysteresis_v", "pw_held"], dtype={"capacity_config_hash": str}),
           "v05": pd.read_csv(RESULTS / "checks_v05.csv", keep_default_na=False),
           "p2": pd.read_csv(RESULTS / "checks_phase2.csv", keep_default_na=False),
           "nodata": pd.read_csv(RESULTS / "diag_estimated_no_data.csv", dtype={"system": str}),
           "string": pd.read_csv(RESULTS / "diag_partial_string.csv").set_index("setting"),
           "quarters": pd.read_csv(RESULTS / "diag_partial_string_quarters.csv")}  # fmt: skip
    if set(ctx["grid"]["capacity_config_hash"]) != {NOW["capacity"]}:
        raise SystemExit(f"sim_v05/grid.csv comes from {sorted(set(ctx['grid']['capacity_config_hash']))}, not today's {NOW['capacity']}")
    if set(ctx["p2"]["config_hash"]) != {NOW["capacity"]}:
        raise SystemExit(f"checks_phase2.csv comes from {sorted(set(ctx['p2']['config_hash']))}, not today's {NOW['capacity']}: rebuild first")
    for check in ("F2", "ND"):
        note = ctx["v05"].loc[ctx["v05"]["check"] == check, "note"]
        if len(note) != 1 or f"settings {NOW['capacity']}" not in note.iloc[0]:
            raise SystemExit(f"checks_v05.csv: {check} is not judged at today's settings {NOW['capacity']}: run check_v05.py --f2 again")
    held = int(ctx["grid"].loc[ctx["grid"]["setting"] == "nmc-never", "pw_held"].sum())
    if f"{held} of " not in sim_row(ctx["sim"], "T5c", "nmc-never")["result"]:
        raise SystemExit(f"checks_sim_v05.csv's T5c does not show sim_v05/grid.csv's {held} held month ends: run summary --v05 again")
    return ctx


def sim_row(t: pd.DataFrame, check: str, setting: str, required: bool = True) -> pd.Series | None:
    found = t[(t["check"] == check) & (t["what"].str.split(":").str[0] == setting)]
    if len(found) == 1:
        return found.iloc[0]
    if required or len(found) > 1:
        raise SystemExit(f"{len(found)} rows of {check} {setting}")
    return None


def numbers(result: str) -> dict:
    held, n, share = grab(r"^(\d+) of (\d+) \(([\d.]+)%\)", result)
    mean, limit = grab(r"mean error ([+-][\d.]+) % of the truth, limit \+-([\d.]+)", result)
    (width,) = grab(r"median full width ([\d.]+) points", result)
    return {"held": held, "n": n, "share": share, "mean": mean, "limit": limit, "width": width}


def seeds_of(frame: pd.DataFrame) -> str:
    return f"{int(frame['seed'].min())}-{int(frame['seed'].max())}"


def v05_row(ctx: dict, check: str) -> pd.Series:
    found = ctx["v05"][ctx["v05"]["check"] == check]
    if len(found) != 1:
        raise SystemExit(f"checks_v05.csv: {len(found)} rows of {check}")
    return found.iloc[0]


def no_data(ctx: dict) -> tuple[int, int, int]:
    every = ctx["nodata"][ctx["nodata"]["system"] == "all"].iloc[0]
    f2 = v05_row(ctx, "F2")
    if f2["result"] != "pass" or not f2["value"].startswith(f"{int(every['estimated_without_data'])} month ends changed"):
        raise SystemExit("checks_v05.csv: F2 does not show the month ends of diag_estimated_no_data.csv")
    moved = sorted(set(re.findall(r"(\d\d) record \(\d+ A4 values\)", f2["note"])))
    return int(every["estimated_without_data"]), int(every["systems_affected"]), len(moved)


def what_changed(ctx: dict) -> list[str]:
    c = CapacityConfig()
    z = NormalDist().inv_cdf(0.5 + c.level / 2)
    gain = f"{c.voltage_gain_error * 100:g} %"
    months, systems, a4 = no_data(ctx)
    return [
        "1. **The partial window.** Where the pack's documents give the cell's open-circuit curve and its hysteresis "
        "(`PackSpec.ocv_curve`, `ocv_hysteresis_v`), every accepted rest reads its state of charge from its relaxed voltage on that "
        "curve, and two consecutive rests make a pair: the change of state of charge against the charge counted between them. No full "
        "or empty rest is needed. The capacity is the one between state of charge 0 and 1 of the given curve, and the record says so. "
        "The fit is the core's (the offset current, the trend, the forgetting, the effective-variance weights, the lag-1 sandwich): "
        f"the first-order form of weighted total least squares for the capacity ([Plett, US 8041522 B2]({PLETT})).",
        "2. **Three rules from the documents and the band's level, none tuned on a result.** A rest is used only where its "
        "state-of-charge uncertainty, the curve read across the documented hysteresis and the voltage meter's gain, is at most "
        f"{c.pw_soc_sigma_max:g} (`pw_soc_sigma_max`): `\"{_core.STATUS_TEXT[_core.TOO_FLAT]}\"`. The band adds the voltage meter's "
        f"gain error, {gain} / sqrt(3) (Figgener et al. 2024, Supplementary Table 2; [JCGM 100:2008]({JCGM}), 4.3.7, carried to the "
        "estimate to first order, 5.1.2), in quadrature beside the current sensor's. A date is refused where the fit's attenuation "
        f"(the weighted variance of the read changes of state of charge over their weighted square) exceeds 1/z² = {1 / z ** 2:.3f} "
        f"at the {c.level * 100:g} % level: the read changes must spread at least z times beyond their own uncertainty "
        f"(`pw_resolution`): `\"{_core.STATUS_TEXT[_core.UNRESOLVED]}\"`. Lin and Stefanopoulou's bound on the capacity "
        f"([J. Electrochem. Soc. 162, A1879 (2015)]({LIN}), Eq. 15 and Note 2) says the same from the other side: the information "
        "grows with the spread of the states against their uncertainty.",
        f"3. **A month without data is refused** (`refuse_no_data`): `\"{_core.STATUS_TEXT[_core.NO_DATA]}\"`. Release 0.4.0 gave "
        f"{months} such month ends on {systems} field systems as estimated, carrying the fit forward from the last pair. A4's "
        f"year-end values move on {a4} systems, because a month without data no longer gives a value.",
        f"4. Settings `{NOW['capacity']}` (0.4.0: `{THEN['capacity']}`), the record's unchanged (`{NOW['record']}`). "
        "`CapacityConfig().v0_4()` gives release 0.4.0's settings, and with them its files (F1 below). Without a curve nothing else "
        "changes, and no field system's documents give one.",
        "5. **The simulator's set-up.** Case 5's packs now give the cell curve and its hysteresis bound in their documents (`sim.spec`), "
        "as a datasheet gives them, as the voltage limits were given for T5a-L. The rows without a curve (T5a, T5a-L) stay beside them.",
        "",
    ]


def checks(ctx: dict) -> list[str]:
    sim, dev, grid = ctx["sim"], ctx["dev"], ctx["grid"]
    packs = grid.groupby("setting")["seed"].nunique()
    if packs.nunique() != 1:
        raise SystemExit("sim_v05/grid.csv: the settings have different numbers of packs")
    order = [("T5c", ("nmc-never",)), ("WP", ("nmc-never",)), ("T5d", ("lfp-never", "string-never")),
             ("T5d-cal", ("lfp-7", "lfp-30", "string-7", "string-30")), ("T5e", ("nmc-never",)),
             ("T5c-cal", ("nmc-7", "nmc-30")), ("RS", NMC), ("R", NMC + REFUSED), ("T5a", ("nmc-never", "lfp-never", "string-never")),
             ("T5a-L", ("nmc-never", "lfp-never", "string-never"))]  # fmt: skip
    rows = []
    for check, settings in order:
        for setting in settings:
            found = sim[(sim["check"] == check) & (sim["what"].str.split(":").str[0] == setting)]
            had = dev[(dev["check"] == check) & (dev["what"].str.split(":").str[0] == setting)]
            if not len(found):
                raise SystemExit(f"checks_sim_v05.csv has no {check} {setting}")
            for _, r in found.iterrows():
                same = had[had["what"].str.split(" [", regex=False).str[0] == r["what"].split(" [")[0]]
                if len(same) > 1:
                    raise SystemExit(f"checks_development.csv has {len(same)} rows for {r['what']!r}")
                d = same.iloc[0]["result"] if len(same) else "–"
                what = r["what"].split(" [")[0].split(": ", 1)[1]
                rows.append([check, setting, TAGS.sub("", what), r["result"], d, r["pass_if"], WORD[str(r["passed"])]])
    (dev_seeds,) = grab(r"seeds ([\d-]+)\)", v05_row(ctx, "Resolution rule, NMC (development)")["value"])
    frame = pd.DataFrame(rows, columns=["Check", "Setting", "What", f"0.5, seeds {seeds_of(grid)}",
                                        f"Development, seeds {dev_seeds}", "Pass if", "Result"])
    changed = [s for s in sorted(set(dev["what"].str.split(":").str[0])) if s in NMC + REFUSED]
    (cases,) = grab(r"in (\d+) cases", v05_row(ctx, "Simulator sample at 0.5")["value"])
    field = [[r["check"], r["value"], TAGS.sub("", r["pass_if"]), WORD[r["result"]]] for _, r in ctx["v05"].iterrows()]
    return [
        f"The pass rules were fixed before any 0.5 result and judged once on {packs.iloc[0]} new seeds per setting ({seeds_of(grid)}), after "
        f"the build was frozen; the development packs were seeds {dev_seeds} (the last development run, of the "
        f"{COUNT.get(str(len(changed)), str(len(changed)))} settings the resolution rule can change; a dash where it did not "
        "include the setting).",
        "",
        table(frame),
        "",
        "On the field systems and the other simulator cases:",
        "",
        table(pd.DataFrame(field, columns=["Check", "0.5", "Pass if", "Result"])),
        "",
        "F1: the settings of releases 0.1.0 to 0.4.0 still give those releases' published files. F2: version 0.5 on the "
        f"{len(figgener.SYSTEM_IDS)} field systems changes only the month ends without data, and A4's year-end values with them. The "
        f"simulator sample: the {COUNT.get(cases, cases)} cases without a curve give the same values at 0.5 as with release 0.4.0's code, so their R, T6a "
        "and W stand ([simulator page](05_simulator.md#version-03-on-new-seeds)).",
        "",
    ]


def t5c_failed(ctx: dict) -> list[str]:
    now = numbers(sim_row(ctx["sim"], "T5c", "nmc-never")["result"])
    dev = numbers(sim_row(ctx["dev"], "T5c", "nmc-never")["result"])
    row = sim_row(ctx["sim"], "T5c", "nmc-never")
    if row["passed"] != "False":
        raise SystemExit("T5c no longer fails: write this section again")
    low, high = grab(r"^(\d+)-(\d+) %", row["pass_if"])
    if not (float(low) <= float(now["share"]) <= float(high) and abs(float(now["mean"])) > float(now["limit"])
            and abs(float(dev["mean"])) <= float(dev["limit"])):
        raise SystemExit("T5c no longer fails on its mean clause alone, or the development run no longer passes it: write this section again")
    (dev_seeds,) = grab(r"seeds ([\d-]+)\)", v05_row(ctx, "Resolution rule, NMC (development)")["value"])
    return [
        f"The band holds the true capacity at {now['held']} of {now['n']} ({now['share']}%) month ends after the first year, inside "
        f"{low}-{high} %; the mean error, {now['mean']} % of the truth, lies outside its limit ±{now['limit']} (2 sd / sqrt(n) over "
        f"{grab(r'\((\d+) packs\)', row['result'])[0]} packs). On the development seeds {dev_seeds}: {dev['share']} %, mean error {dev['mean']} within "
        f"±{dev['limit']}. Published as measured: no second run, no rule moved. Version 0.5 ships the partial window with this failure.",
        "",
    ]


def not_seen(ctx: dict) -> list[str]:
    sim = ctx["sim"]
    t5e = []
    for _, r in sim[(sim["check"] == "T5e")].iterrows():
        (mv,) = grab(r"(\d+) mV too high", r["what"])
        x = numbers(r["result"])
        t5e.append((int(mv), x))
    t5e.sort(key=lambda p: p[0])
    first, *rest = t5e
    t5e_text = (f"{first[0]} mV too high: the band holds {first[1]['share']} %, mean error {first[1]['mean']} %"
                + "".join(f"; {mv} mV: {x['share']} %, {x['mean']} %" for mv, x in rest))
    q = ctx["quarters"]
    q = q[(q["setting"] == "string-7") & (q["quarter"] >= 4)]
    top = float(q["curve_top_v"].iloc[0])
    vmin, vmax = q["v_mean_p50"].min(), q["v_mean_p50"].max()
    p90 = float(ctx["string"].loc["string-7", "used_s_true_p90"])
    hyst = ctx["grid"].loc[ctx["grid"]["setting"] == "string-7", "curve_hysteresis_v"].unique()
    if len(hyst) != 1:
        raise SystemExit("sim_v05/grid.csv: string-7's packs give different hysteresis bounds")
    rs = [sim_row(sim, "RS", s) for s in NMC]
    largest = max(float(grab(r"largest ([\d.]+)", r["result"])[0]) for r in rs)
    refused = sum(int(grab(r"month ends the rule refused: (\d+)", r["result"])[0]) for r in rs)
    (limit,) = grab(r"limit 1/z\^2 = ([\d.]+)", rs[0]["what"])
    if refused != 0:
        raise SystemExit("the resolution rule refused NMC month ends: 'it did not bind' is no longer true, write item 3 again")
    nmc = {s: numbers(sim_row(sim, "T5c" if s == "nmc-never" else "T5c-cal", s)["result"]) for s in NMC}
    means = [float(x["mean"]) for x in nmc.values()]
    if min(means) <= 0 or not all(abs(float(x["mean"])) > float(x["limit"]) for x in nmc.values()):
        raise SystemExit("the NMC mean errors are no longer all positive and outside their limits: write item 4 again")
    shares = [float(x["share"]) for x in nmc.values()]
    label = {"nmc-never": "no calibration charge, limit ", "nmc-7": "every 7 days, ", "nmc-30": "every 30 days, "}  # fmt: skip
    rule = v05_row(ctx, "Resolution rule, string-7 (development)")
    before, before_on = grab(r"before the rule: (\d+) on (\d+) strings", rule["value"])
    (strings,) = grab(r"month ends on (\d+) strings", rule["value"])
    s7 = ctx["string"].loc["string-7"]
    reasons = sim_row(sim, "T5d-cal", "string-7")["result"]
    (estimated,) = grab(r"; (\d+) estimated of \d+ month ends", reasons)
    if float(s7["pairs_x_below_sigma_share"]) != 1.0:
        raise SystemExit("diag_partial_string.csv: not every string-7 pair lies below its uncertainty: write item 5 again")
    count = lambda status: grab(re.escape(_core.STATUS_TEXT[status]) + r" \(x(\d+)\)", reasons)[0]  # noqa: E731
    return [
        "1. **A wrong curve.** A curve given wrong is a bias that neither the band nor the resolution rule sees; the rule detects rests "
        f"the curve cannot resolve, not a curve that is wrong. Check T5e (information): {t5e_text}.",
        "2. **The simulator's LFP rest lies above its own curve.** On the string with a weekly calibration charge, from the fourth "
        f"quarter on, the median relaxed rest voltage after the charge is {vmin:.3f} to {vmax:.3f} V per cell, {(vmin - top) * 1000:.0f} "
        f"to {(vmax - top) * 1000:.0f} mV above the last point of the curve its own `sim.spec` documents ({top:.3f} V), and the cells "
        f"reach a true state of charge above 1 (90th percentile {p90:.4f}). No estimate rests on it: a voltage above the curve gives no "
        f"state. Said here because the documented hysteresis ({float(hyst[0]) * 1000:.0f} mV) does not cover it.",
        "3. **The rule may refuse where the fit holds.** The rule's uncertainty of a pair holds the voltage meter's gain at each end, "
        "and a gain moves both ends alike, so the rule may refuse where the fit still holds. On the NMC packs it did not bind: the "
        f"largest attenuation was {largest:g} against {limit}, and {refused} month ends were refused (check RS).",
        "4. **The NMC mean error is positive in every setting.** On the judged seeds: "
        + ", ".join(f"{x['mean']} % ({label[s]}±{x['limit']})" for s, x in nmc.items())
        + f", outside its limit in all {COUNT.get(str(len(nmc)), str(len(nmc)))}, while the band holds {min(shares):.1f}-{max(shares):.1f} %. Its source is not "
        "diagnosed and nothing was tuned on these seeds. A diagnosis on development seeds is planned for version 0.6.",
        "5. **Why the resolution rule exists.** On the string with a weekly calibration charge, the first-year rests the curve could "
        "read all lay on its top knee; their read changes were smaller than their own uncertainty in "
        f"{float(s7['pairs_x_below_sigma_share']) * 100:.0f} % of the pairs, and {before} month ends on {before_on} of {strings} development "
        f"strings were estimated, a median {float(s7['est_over_true_p50']):.2f} times the true capacity (seeds {s7['seeds']}). The rule "
        f"refuses them: on the judged seeds {count(_core.UNRESOLVED)} month ends, beside {count(_core.TOO_FLAT)} too flat and "
        f"{count(_core.OUT_OF_RANGE)} out of range; {estimated} estimated.",
        "",
    ]


def document(ctx: dict) -> str:
    out = [
        "# Version 0.5: the capacity at a middle state of charge, from the pack's cell curve",
        "",
        f"Written by `validation/make_v05_doc.py` from `validation/results/` and from the settings of release {TAG[1:]} "
        "(`CapacityConfig().v0_4()`). No number on this page is typed by hand.",
        "",
        "## What changed",
        "",
        *what_changed(ctx),
        "## The checks",
        "",
        *checks(ctx),
        "## T5c failed",
        "",
        *t5c_failed(ctx),
        "## What it does not see",
        "",
        *not_seen(ctx),
        "## Rebuild",
        "",
        "```",
        "python validation/sim_cases.py run grid --seeds held-out-0.5  # case 5, the judged run, the held-out seeds",
        "python validation/sim_cases.py summary --v05                  # checks_sim_v05.csv",
        "python validation/run_capacity.py <id>                        # capacity, one system (every field system for F2)",
        "python validation/check_v05.py --f1 DIR --f2 DIR --sim NEW OLD # F1, F2, ND, the simulator sample",
        "python validation/check_v05.py --grid NEW OLD                  # the resolution rule on case 5's development packs",
        "python validation/diag_partial_string.py --summary DIR        # string-7 and the LFP rest, from its rows",
        "python validation/make_v05_doc.py                             # this page",
        "```",
        "",
        "## Source and credit",
        "",
        figgener.CREDIT,
        f"Paper: {figgener.PAPER}",
        f"Plett, G. L., US 8041522 B2 (2011), {PLETT}: the form of the capacity fit, cited.",
        f"Lin, X. and Stefanopoulou, A. G., J. Electrochem. Soc. 162, A1879 (2015), {LIN}, licence CC BY 4.0: cited, nothing copied.",
        f"JCGM 100:2008, Evaluation of measurement data: Guide to the expression of uncertainty in measurement, {JCGM}.",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    ctx = load()
    (DOCS / PAGE).write_text(document(ctx), encoding="utf-8")
    print(f"docs/{PAGE} written: capacity {NOW['capacity']}, record {NOW['record']}")


if __name__ == "__main__":
    main()
