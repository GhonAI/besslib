"""Version 0.4 check F1: the settings of releases 0.1.0, 0.2.0 and 0.3.0 give those releases' numbers.

As version 0.3's F1 (``check_v03.py``), for three releases. The run scripts write the results of each
release's settings to ``DIR/v0.1``, ``DIR/v0.2`` and ``DIR/v0.3`` (``run_capacity.py`` and
``run_annex_vii.py``, each with ``--settings 0.1``, ``0.2`` or ``0.3`` and ``--out DIR/v0.x/phase2`` or
``/phase3``). Every phase 2 and phase 3 file found there is compared with the tag's (equal text in every
column and at every key the release has; what a later version adds is named, not compared), and the
systems compared are named. The core vectors are compared byte for byte with each tag's (for 0.3.0 every
file the tag has in ``tests/vectors/``); that the core still gives them is ``tests/test_core.py``. The
configuration hashes must be the releases'.

With ``--sim DIR`` it also compares a sample of the simulator's held-out seeds run at today's settings (one CSV per
case in ``DIR``, as ``results/sim_v03/`` has them) with version 0.3's held-out run, value by value. Version 0.4
changes only the fade rate's band, which no case reads; the sample shows that the 0.3 run, and so checks R,
T6a and W, stand for 0.4.

Writes ``validation/results/checks_v04.csv``, or the file given with ``--out``.

Usage:
    python validation/check_v04.py --f1 data/f1_s24
    python validation/check_v04.py --f1 data/f1_s24 --out data/dev_s24/checks_v04.csv
    python validation/check_v04.py --f1 data/f1_s25 --sim data/s25/sim_sample
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pandas as pd

import check_v02
import check_v03

ROOT = Path(__file__).resolve().parents[1]
TAGS = ("v0.1.0", "v0.2.0", "v0.3.0")


def tag_vectors(tag: str) -> tuple[str, ...]:
    """Every file of ``tests/vectors/`` in the tag, as paths below that folder."""
    done = subprocess.run(["git", "ls-tree", "-r", "--name-only", tag, "tests/vectors"], cwd=ROOT,
                          capture_output=True, text=True, check=True)
    return tuple(line.removeprefix("tests/vectors/") for line in done.stdout.split())


def sim_sample(folder: Path) -> list[dict]:
    """The sample at today's settings against version 0.3's held-out run: every value of the same packs."""
    from besslib.soh.config import CapacityConfig, RecordConfig, config_hash

    v03 = ROOT / "validation" / "results" / "sim_v03"
    today = (config_hash(CapacityConfig().v0_4()), config_hash(RecordConfig()))  # release 0.4.0's settings
    then = (config_hash(CapacityConfig().v0_3()), config_hash(RecordConfig().v0_3()))
    off = config_hash(CapacityConfig().v0_4().with_(fade_gain_term=False))
    skip = {"capacity_config_hash", "record_config_hash", "machine", "seed_set"}
    files, packs, values, wrong, differ, seeds, machines = 0, 0, 0, 0, [], set(), set()
    for path in sorted(folder.glob("*.csv")):
        new = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype=str)
        old = pd.read_csv(v03 / path.name, keep_default_na=False, na_values=[""], dtype=str)
        if set(zip(new["capacity_config_hash"], new["record_config_hash"])) != {today}:
            raise SystemExit(f"{path}: not release 0.4.0's settings {today}")
        if set(zip(old["capacity_config_hash"], old["record_config_hash"])) != {then}:
            raise SystemExit(f"sim_v03/{path.name}: not version 0.3's settings {then}")
        old = old[old["seed"].isin(set(new["seed"]))]
        cols = [c for c in new.columns if c not in skip]
        if sorted(cols) != sorted(c for c in old.columns if c not in skip) or len(new) != len(old):
            differ.append(f"{path.name}: other columns or rows")
            continue
        a = new[cols].sort_values(["setting", "seed"], kind="stable").reset_index(drop=True)
        b = old[cols].sort_values(["setting", "seed"], kind="stable").reset_index(drop=True)
        files += 1
        packs += len(set(zip(new["setting"], new["seed"])))
        values += a.size
        bad = (a.fillna("") != b.fillna("")).to_numpy().sum()
        wrong += int(bad)
        if bad:
            differ.append(f"{path.name}: {bad} values")
        seeds |= {int(s) for s in new["seed"]}
        machines |= set(new["machine"])
    ok = files > 0 and not differ and off == then[0]
    return [check_v02.row(
        "Simulator sample at 0.4", "0 values differ from version 0.3's held-out run",
        f"{wrong} of {values} values differ "
        f"in {packs} packs ({files} cases, seeds {min(seeds)}-{max(seeds)})" if seeds else "no sample", ok,
        f"0.4's settings {today[0]} with fade_gain_term off hash to 0.3's {off}; columns compared: all but the "
        f"hashes, the machine and the seed set; computed on {', '.join(sorted(machines))}; "
        + ("; ".join(differ) if differ else "so version 0.3's held-out run (sim_v03/, seeds 2000-2199) and its R, T6a and W stand for 0.4"),
    )]


def main(argv: list[str]) -> None:
    if "--f1" not in argv:
        sys.exit("--f1 DIR: the folder with v0.1, v0.2 and v0.3 results")
    check_v03.FOLDER = Path(argv[argv.index("--f1") + 1])
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "validation" / "results" / "checks_v04.csv"
    check_v03.VECTORS["v0.3.0"] = tag_vectors("v0.3.0")
    rows = [r for tag in TAGS for r in check_v03.f1(tag)]
    if "--sim" in argv:
        rows += sim_sample(Path(argv[argv.index("--sim") + 1]))
    pd.DataFrame(rows, columns=check_v02.COLUMNS).to_csv(out, index=False)
    for r in rows:
        print(f"{r['check']}: {r['value']} -> {r['result']}  {r['note']}")
    print(f"written: {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
