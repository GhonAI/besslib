"""Check V6: on synthetic packs with a known fade, does the 90 % band hold the truth?

200 packs (``tests/synth.py``), each 36 months at a 10-second step, each with its own
random operation, sensor gain error and BMS stop errors. The first year of each record
only sets the full and empty levels (``CapacityConfig.level_warmup_days``); the fade is
measured on the two years after it, which keeps the span of the fade fit above
``fade_min_span_years``. Their capacity (state of charge
0 to 1) fades by 2 points per year. Their BMS stops at voltage limits, so the *usable*
capacity, which the estimator measures, is a few points smaller and fades a little
slower. The truth of the check is the expected usable fade: the mean, over the 200
packs, of each pack's true usable fade from the simulator's own state of charge at its
stops (``synth.true_usable_fade``). The full chain runs on each pack: rest detection,
classification, pairing and the fade rate, with the frozen settings.

Pass: the 90 % band holds the truth in 85-95 % of packs. Also reported: coverage of each
pack's own realised usable fade, and of the 2-point capacity fade.

Information, chosen after the first results (version 0.2): with the voltage terms the
rate is that of the capacity between two fixed rest voltages; its truth is the 2-point
capacity fade times the state-of-charge window between the pack's mean full and mean
empty rest voltage on the simulator's own open-circuit voltage curve
(``window_fade_points_per_year``, ``held_window``).

Check V6' (version 0.4, beside V6): the 90 % band holds each pack's window fade in 85-95 %
of packs (a pack without an estimate counts as not held), and the mean error against it,
over the packs with an estimate, lies within 2 sd / sqrt(n) of zero. Check W-fade: the
median half-width of the band is at most that of release 0.2.0 on V6's packs
(``v02_median_half`` in ``diag_fade_truth.csv``), so V6' cannot be met by widening. Both are
judged once on seeds 3000-3199; on V6's seeds 1-200, where the method was built, they are
information.

Writes ``validation/results/synthetic_coverage.csv`` (seeds 1-200, one row per pack), or
``synthetic_coverage_seeds_<first>-<last>.csv`` for another range of seeds.

Usage:
    python validation/synthetic_coverage.py                       # seeds 1-200, 3 processes
    python validation/synthetic_coverage.py 20                    # seeds 1-20
    python validation/synthetic_coverage.py --seeds 3000-3199     # another range
"""

from __future__ import annotations

import sys
from multiprocessing import Pool
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np  # noqa: E402

import synth  # noqa: E402
from synth import SynthPack, frames, true_usable_fade  # noqa: E402

from besslib.soh.capacity import fade_rate  # noqa: E402
from besslib.soh.config import CapacityConfig, config_hash  # noqa: E402
from besslib.soh.rests import classify_rests, detect_rests_in_parts, rest_chain, rest_pairs  # noqa: E402

RESULTS = ROOT / "validation" / "results"
MONTHS = 36  # one year of level warm-up, then two years of pairs
STEP_S = 10
PASS_RANGE = (0.85, 0.95)
V6_SEEDS = (1, 200)  # check V6, and where the fade band of version 0.4 was built
V6_PRIME_SEEDS = (3000, 3199)  # checks V6' and W-fade, run once after the build was frozen
W_FADE_FACTOR = 1.0  # W-fade: the median half-width at most this times release 0.2.0's on V6's packs


def pack_pairs(seed: int, config: CapacityConfig | None = None):
    """One pack, its spec and its pairs, through the whole chain (rests, classes, pairs)."""
    pack = SynthPack()
    spec = pack.spec()
    config = config or CapacityConfig()
    candidates = detect_rests_in_parts(frames(pack, MONTHS, step_s=STEP_S, seed=seed), spec, config)
    pairs = rest_pairs(rest_chain(classify_rests(candidates, spec, config), spec, config), config)
    return pack, spec, pairs


def one_pack(seed: int) -> dict:
    return pack_row(seed, *pack_pairs(seed))


def pack_row(seed: int, pack: SynthPack, spec, pairs, config: CapacityConfig | None = None) -> dict:
    """The row of one pack: its truths and the fade rate of ``pairs`` with ``config``."""
    config = config or CapacityConfig()
    out = fade_rate(pairs, spec, config)
    truth = -pack.fade_points_per_year
    kind = pairs["kind"].to_numpy()
    starts, ends = np.array([k[0] for k in kind]), np.array([k[-1] for k in kind])
    u = {f: np.r_[pairs["u_start"].to_numpy()[starts == f], pairs["u_end"].to_numpy()[ends == f]] for f in ("F", "E")}
    soc = np.interp(np.array([u["F"].mean(), u["E"].mean()]) / pack.cells_in_series, synth._OCV_V, synth._OCV_SOC)
    return {
        "seed": seed,
        "capacity_fade_points_per_year": truth,
        "usable_fade_points_per_year": true_usable_fade(pack, MONTHS, seed),
        "window_fade_points_per_year": truth * float(soc[0] - soc[1]),
        "rate_points_per_year": out.get("rate_points_per_year"),
        "low": out.get("rate_points_per_year_low"),
        "high": out.get("rate_points_per_year_high"),
        "t_low": out.get("rate_t_band_low"),
        "t_high": out.get("rate_t_band_high"),
        "boot_low": out.get("rate_boot_low"),
        "boot_high": out.get("rate_boot_high"),
        "offset_current_a": out.get("offset_current_a"),
        "true_offset_current_a": pack.hidden_current_a,
        "n_pairs": out.get("n_pairs"),
        "rho": out.get("rho"),
        "birge": out.get("birge"),
        "status": out["status"],
        "config_hash": config_hash(config),
    }


def summarise(rows: list[dict]) -> pd.DataFrame:
    """The table of the packs, with V6's truth and what each band holds."""
    table = pd.DataFrame(rows).sort_values("seed", ignore_index=True)
    truth = float(table["usable_fade_points_per_year"].mean())
    table["truth_points_per_year"] = truth
    table["held"] = (table["low"] <= truth) & (truth <= table["high"])
    table["held_own_usable"] = (table["low"] <= table["usable_fade_points_per_year"]) & (
        table["usable_fade_points_per_year"] <= table["high"]
    )
    table["held_capacity_fade"] = (table["low"] <= table["capacity_fade_points_per_year"]) & (
        table["capacity_fade_points_per_year"] <= table["high"]
    )
    table["held_window"] = (table["low"] <= table["window_fade_points_per_year"]) & (
        table["window_fade_points_per_year"] <= table["high"]
    )
    return table


def result_file(first: int, last: int) -> Path:
    if (first, last) == V6_SEEDS:
        return RESULTS / "synthetic_coverage.csv"
    return RESULTS / f"synthetic_coverage_seeds_{first}-{last}.csv"


def v6_prime(table: pd.DataFrame) -> dict:
    """V6': the share of packs whose band holds their window fade, and the mean error against it."""
    est = table[table["status"] == "estimated"]
    error = est["rate_points_per_year"] - est["window_fade_points_per_year"]
    held = int(table["held_window"].fillna(False).astype(bool).sum())
    share = held / len(table)
    mean, limit = float(error.mean()), float(2.0 * error.std(ddof=1) / len(error) ** 0.5)
    return {"held": held, "n": len(table), "n_estimated": len(est), "share": share, "mean_error": mean, "limit": limit,
            "passed": bool(PASS_RANGE[0] <= share <= PASS_RANGE[1] and abs(mean) <= limit)}


def w_fade(table: pd.DataFrame) -> dict:
    """W-fade: the median half-width of the band against release 0.2.0's on V6's packs (``diag_fade_truth.csv``)."""
    ref = pd.read_csv(RESULTS / "diag_fade_truth.csv")["v02_median_half"].unique()
    if len(ref) != 1:
        raise SystemExit(f"diag_fade_truth.csv holds {len(ref)} values of v02_median_half, not one")
    est = table[table["status"] == "estimated"]
    median = float(((est["high"] - est["low"]) / 2.0).median())
    cap = W_FADE_FACTOR * float(ref[0])
    return {"median_half": median, "v02_median_half": float(ref[0]), "cap": cap, "ratio": median / float(ref[0]),
            "passed": bool(median <= cap)}


def seed_range(argv: list[str]) -> tuple[int, int]:
    if "--seeds" in argv:
        first, last = (int(v) for v in argv[argv.index("--seeds") + 1].split("-"))
        return first, last
    return (V6_SEEDS[0], int(argv[0])) if argv else V6_SEEDS


def report(table: pd.DataFrame) -> None:
    truth = float(table["truth_points_per_year"].iloc[0])
    share = table["held"].mean()
    verdict = "pass" if PASS_RANGE[0] <= share <= PASS_RANGE[1] else "fail"
    print(
        f"V6: truth {truth:.3f} points/year (expected usable fade); the band held it in "
        f"{int(table['held'].sum())} of {len(table)} packs ({share:.1%}): {verdict}. "
        f"Mean estimate {table['rate_points_per_year'].mean():.3f}; own usable fade held in "
        f"{table['held_own_usable'].mean():.1%}; capacity fade -2.0 held in {table['held_capacity_fade'].mean():.1%} "
        f"(config {table['config_hash'].iloc[0]})"
    )
    v, w = v6_prime(table), w_fade(table)
    seeds = f"seeds {int(table['seed'].min())}-{int(table['seed'].max())}"
    print(
        f"V6' ({seeds}): the window fade (mean {table['window_fade_points_per_year'].mean():.3f}) held in {v['held']} of "
        f"{v['n']} packs ({v['share']:.1%}); mean error {v['mean_error']:+.4f}, limit +-{v['limit']:.4f} "
        f"({v['n_estimated']} packs with an estimate): {'pass' if v['passed'] else 'fail'}"
    )
    print(
        f"W-fade ({seeds}): median half-width {w['median_half']:.4f} points/year, {w['ratio']:.2f} x release 0.2.0's "
        f"{w['v02_median_half']:.4f} (cap {W_FADE_FACTOR:.1f} x): {'pass' if w['passed'] else 'fail'}"
    )


def main(argv: list[str]) -> None:
    first, last = seed_range(argv)
    with Pool(3) as pool:
        rows = pool.map(one_pack, range(first, last + 1))
    table = summarise(rows)
    RESULTS.mkdir(parents=True, exist_ok=True)
    table.to_csv(result_file(first, last), index=False, float_format="%.5f")
    report(table)


if __name__ == "__main__":
    main(sys.argv[1:])
