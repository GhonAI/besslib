"""Which truth does the fade rate's band hold, and what does it miss? A diagnosis, not a check.

Reads the 200 synthetic packs of check V6 as already computed: ``synthetic_coverage.csv``
(version 0.3) and ``diag_fade_band.csv`` (the same packs under five settings). Nothing is
estimated again. For each pack the simulator's own current-sensor gain error is read from
``besslib.sim.run`` (it is drawn before the first month, so one month is simulated per pack).

Three truths of the fade, in points of the pack's capacity per year:

    usable   V6's truth: the mean over the packs of each pack's true usable fade (the charge
             between the BMS stops), ``usable_fade_points_per_year``; fixed by the rule
    own      each pack's own usable fade (not the mean)
    window   the 2-point capacity fade times the state-of-charge window between the pack's
             mean full and mean empty rest voltage (``window_fade_points_per_year``): the
             capacity between two rest voltages, which the estimator reports since 0.2

Per setting it writes: the mean estimate and the mean of each truth; the mean error against
``usable`` and against ``window`` with the standard error of the latter; the share of packs whose
band holds each truth; the median half-width; the error's standard deviation against
``window`` and the standard deviation the band assumes (half-width over the normal quantile);
the error's correlation with the gain error and its slope on the gain's share; the standard deviation left after removing the
gain's share (``window * gain``); and, as a what-if, the same band with a gain term added as the
capacity band has it (``gain_error / sqrt(3)`` times the rate, JCGM 100:2008 4.3.7, in quadrature).
Last, the factor on the half-widths that makes each band hold ``usable`` (and ``own``) in 85 % of
packs, with the median half-width it gives, as a multiple of release 0.2's.

Writes ``validation/results/diag_fade_truth.csv`` (one row per setting).

Usage:
    python validation/diag_fade_truth.py            # about 1 minute (200 one-month runs for the gains)
    python validation/diag_fade_truth.py --summary  # the file on disk
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "validation" / "results"
OUT = RESULTS / "diag_fade_truth.csv"
TARGET = 0.85  # the lower end of V6's pass range


def gains(seeds) -> pd.Series:
    """Each V6 pack's current-sensor gain error, as ``frames`` draws it."""
    import synthetic_coverage as sc

    from besslib import sim

    pack = sc.SynthPack()
    return pd.Series({int(s): next(sim.run(pack.case(sc.STEP_S), sc.MONTHS, int(s))).current_gain for s in seeds})


def factor_for(error: pd.Series, half: pd.Series, share: float) -> float:
    """The smallest common factor on ``half`` that makes ``|error| <= factor * half`` in ``share`` of packs."""
    ratio = np.sort((error.abs() / half).to_numpy())
    return float(ratio[math.ceil(share * len(ratio)) - 1])


def table() -> pd.DataFrame:
    from besslib.soh.config import CapacityConfig

    config = CapacityConfig()
    z = NormalDist().inv_cdf(0.5 + config.level / 2.0)
    gain_sd = config.gain_error / math.sqrt(3.0)
    v6 = pd.read_csv(RESULTS / "synthetic_coverage.csv").set_index("seed")
    diag = pd.read_csv(RESULTS / "diag_fade_band.csv")
    gain = gains(v6.index)
    usable = float(v6["usable_fade_points_per_year"].mean())
    window, own = v6["window_fade_points_per_year"], v6["usable_fade_points_per_year"]
    rows = []
    for name, part in diag.groupby("setting", sort=False):
        part = part.set_index("seed").loc[v6.index]
        est, half = part["rate_points_per_year"], (part["high"] - part["low"]) / 2.0
        err_w, err_u, err_o = est - window, est - usable, est - own
        gain_part = window * gain
        half_g = np.sqrt(half**2 + (z * gain_sd * est.abs()) ** 2)
        n = len(part)
        rows.append({
            "setting": name, "config_hash": part["config_hash"].iloc[0], "n": n,
            "estimated": int((part["status"] == "estimated").sum()),
            "mean_estimate": est.mean(), "truth_usable": usable, "mean_truth_window": window.mean(),
            "sd_truth_own": own.std(), "sd_truth_window": window.std(),
            "mean_error_usable": err_u.mean(), "mean_error_window": err_w.mean(),
            "se_error_window": err_w.std() / math.sqrt(n),
            "held_usable": int((err_u.abs() <= half).sum()), "held_own": int((err_o.abs() <= half).sum()),
            "held_window": int((err_w.abs() <= half).sum()),
            "median_half": half.median(), "sd_error_window": err_w.std(), "band_sd": (half / z).median(),
            "z_sd_window": (err_w / (half / z)).std(),
            "corr_estimate_own": float(np.corrcoef(est, own)[0, 1]),
            "corr_estimate_window": float(np.corrcoef(est, window)[0, 1]),
            "corr_error_gain": float(np.corrcoef(err_w, gain)[0, 1]),
            "slope_error_on_gain_part": float(np.polyfit(gain_part, err_w, 1)[0]), "sd_gain_part": gain_part.std(), "sd_error_without_gain": (err_w - gain_part).std(),
            "z_sd_without_gain": ((err_w - gain_part) / (half / z)).std(),
            "held_window_without_gain": int(((err_w - gain_part).abs() <= half).sum()),
            "gain_term_sd": gain_sd,
            "held_window_gain_term": int((err_w.abs() <= half_g).sum()),
            "held_usable_gain_term": int((err_u.abs() <= half_g).sum()),
            "median_half_gain_term": half_g.median(),
            "factor_usable": factor_for(err_u, half, TARGET), "factor_own": factor_for(err_o, half, TARGET),
            "factor_usable_gain_term": factor_for(err_u, half_g, TARGET),
        })
    out = pd.DataFrame(rows)
    ref = float(out.loc[out["setting"] == "v02", "median_half"].iloc[0])
    out["v02_median_half"] = ref
    out["half_for_usable_x_v02"] = out["factor_usable"] * out["median_half"] / ref
    out["half_for_own_x_v02"] = out["factor_own"] * out["median_half"] / ref
    out["half_for_usable_gain_term_x_v02"] = out["factor_usable_gain_term"] * out["median_half_gain_term"] / ref
    return out


def report(out: pd.DataFrame) -> None:
    r = out.set_index("setting").loc["v03"]
    same = abs(r["mean_error_window"]) <= 2.0 * r["se_error_window"]
    print(
        f"0.3: mean estimate {r['mean_estimate']:.4f}, mean window truth {r['mean_truth_window']:.4f}, V6's usable truth "
        f"{r['truth_usable']:.4f}. Error against the window truth {r['mean_error_window']:+.4f} (2 se {2 * r['se_error_window']:.4f}): "
        f"{'the estimate is unbiased for the window truth; the finding holds' if same else 'a bias remains; the finding is refuted'}. "
        f"Band held: usable {int(r['held_usable'])}, window {int(r['held_window'])}, own {int(r['held_own'])} of {int(r['n'])}."
    )
    print(
        f"Variance: error sd {r['sd_error_window']:.4f} against the band's {r['band_sd']:.4f}; correlation with the gain error "
        f"{r['corr_error_gain']:+.2f} (slope {r['slope_error_on_gain_part']:.2f} on the gain's share); without the gain's share {r['sd_error_without_gain']:.4f}. With a gain term: window "
        f"{int(r['held_window_gain_term'])}, usable {int(r['held_usable_gain_term'])} of {int(r['n'])}, median half "
        f"{r['median_half_gain_term']:.4f} ({r['median_half_gain_term'] / r['v02_median_half']:.2f} x 0.2's {r['v02_median_half']:.4f})."
    )
    print(
        f"Widening to hold the usable truth in {TARGET:.0%}: median half {r['half_for_usable_x_v02']:.2f} x 0.2's "
        f"({r['half_for_usable_gain_term_x_v02']:.2f} x with the gain term); each pack's own usable fade: {r['half_for_own_x_v02']:.2f} x."
    )
    with pd.option_context("display.width", 250, "display.max_columns", 50):
        print(out.round(4).to_string(index=False))


def main(argv: list[str]) -> None:
    if "--summary" not in argv:
        out = table()
        out.to_csv(OUT, index=False, float_format="%.6g")
        print(f"written: {OUT.relative_to(ROOT)} ({len(out)} rows)")
    report(pd.read_csv(OUT))


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT / "validation"), str(ROOT / "tests")]
    main(sys.argv[1:])
