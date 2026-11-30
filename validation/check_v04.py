"""Version 0.4 check F1: the settings of releases 0.1.0, 0.2.0 and 0.3.0 give those releases' numbers.

As version 0.3's F1 (``check_v03.py``), for three releases. The run scripts write the results of each
release's settings to ``DIR/v0.1``, ``DIR/v0.2`` and ``DIR/v0.3`` (``run_capacity.py`` and
``run_annex_vii.py``, each with ``--settings 0.1``, ``0.2`` or ``0.3`` and ``--out DIR/v0.x/phase2`` or
``/phase3``). Every phase 2 and phase 3 file found there is compared with the tag's (equal text in every
column and at every key the release has; what a later version adds is named, not compared), and the
systems compared are named. The core vectors are compared byte for byte with each tag's (for 0.3.0 every
file the tag has in ``tests/vectors/``); that the core still gives them is ``tests/test_core.py``. The
configuration hashes must be the releases'.

Writes ``validation/results/checks_v04.csv``, or the file given with ``--out``.

Usage:
    python validation/check_v04.py --f1 data/f1_s24
    python validation/check_v04.py --f1 data/f1_s24 --out data/dev_s24/checks_v04.csv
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


def main(argv: list[str]) -> None:
    if "--f1" not in argv:
        sys.exit("--f1 DIR: the folder with v0.1, v0.2 and v0.3 results")
    check_v03.FOLDER = Path(argv[argv.index("--f1") + 1])
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "validation" / "results" / "checks_v04.csv"
    check_v03.VECTORS["v0.3.0"] = tag_vectors("v0.3.0")
    rows = [r for tag in TAGS for r in check_v03.f1(tag)]
    pd.DataFrame(rows, columns=check_v02.COLUMNS).to_csv(out, index=False)
    for r in rows:
        print(f"{r['check']}: {r['value']} -> {r['result']}  {r['note']}")
    print(f"written: {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
