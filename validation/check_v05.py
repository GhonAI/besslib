"""Version 0.5 checks F1, F2 and ND.

F1: the settings of releases 0.1.0 to 0.4.0 give those releases' numbers. As version 0.4's F1 (``check_v04.py``),
for four releases: the run scripts write the results of each release's settings to ``DIR/v0.1`` to ``DIR/v0.4``
(``run_capacity.py`` and ``run_annex_vii.py``, each with ``--settings 0.x`` and ``--out DIR/v0.x/phase2`` or
``/phase3``); every file found there is compared with the tag's, the core vectors byte for byte with each tag's (for
0.3.0 and 0.4.0 every file the tag has in ``tests/vectors/``), and the configuration hashes must be the releases'.

F2: version 0.5 on the 21 field systems (no cell curve in their metadata, so the partial window is off) against
release 0.4.0's published tables (``validation/results/phase2``, ``phase3``, equal to the tag ``v0.4.0``): the only
month ends that may change are those that release 0.4.0 estimated although the system has no data in that month
(``diag_estimated_no_data.csv``: 56 on 14 systems); they must now say ``not possible from this data: no data in this
month``. Every other value of the monthly tables, the test tables, the summaries, the records and the yearly tables
must be byte-identical, except the configuration hash, and except A4 (owner, D125): its year-end values come from the
last estimated month end of each year, so where 31 December lies in a month without data they move to the last month
with data, and A4's trend through them moves with them. These differences are listed, field by field.

ND: no month end of the 21 systems without data (``coverage.csv``) says ``estimated``.

With ``--sim NEW OLD`` it compares a sample of the simulator's other cases (one CSV per case, as ``sim_cases.py``
writes them) run at version 0.5 (``NEW``) and with release 0.4.0's code (``OLD``) on the same development seeds, value
by value: none of those cases gives its pack a curve, so R, T6a and W must be unchanged. The columns version 0.5 adds
(``estimated_months_04``) are named, not compared.

With ``--grid NEW OLD`` it checks the resolution rule (``CapacityConfig.pw_resolution``) on case 5's development
packs: ``NEW`` and ``OLD`` are ``grid.csv`` files of the same packs, with the rule and from the build before it. On
the NMC settings every status, value and band of the old file must be unchanged (the rule's limit lies far above
their attenuation); on ``string-7`` no month end may be estimated, every reason ``not possible from this data``. The
columns the rule adds (``pw_attenuations``) are named, not compared; on the string the columns that changed are
listed.

Writes ``validation/results/checks_v05.csv``, or the file given with ``--out``.

Usage:
    python validation/check_v05.py --f1 data/s28/f1 --f2 data/s28/f2 --sim data/s28/sample05 data/s28/v040/sample04
    python validation/check_v05.py --grid data/s30/dev/grid.csv data/s28/dev/grid.csv --out data/s30/checks_grid_rule.csv
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import pandas as pd

import check_v02
import check_v03
import check_v04
from besslib.io import figgener
from besslib.soh import _core
from besslib.soh.config import CapacityConfig, RecordConfig, config_hash

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "validation" / "results"
TAGS = ("v0.1.0", "v0.2.0", "v0.3.0", "v0.4.0")
OK = _core.STATUS_TEXT[_core.OK]
NO_DATA = _core.STATUS_TEXT[_core.NO_DATA]


def _setup_f1() -> None:
    check_v03.HASHES["v0.4.0"] = ("afc2e725349e", "d49cbfdcd5b6")
    check_v03.SETTINGS["v0.4.0"] = lambda: (CapacityConfig().v0_4(), RecordConfig().v0_4())
    for tag in ("v0.3.0", "v0.4.0"):
        check_v03.VECTORS[tag] = check_v04.tag_vectors(tag)


def without_data() -> dict[int, set]:
    """Per system: the month ends (as periods) of months that ``coverage.csv`` does not list."""
    coverage = pd.read_csv(RESULTS / "coverage.csv", parse_dates=["month"])
    out = {}
    for sid in figgener.SYSTEM_IDS:
        have = set(coverage.loc[coverage["system_id"] == sid, "month"].dt.to_period("M"))
        monthly = pd.read_csv(RESULTS / "phase2" / f"system_{sid:02d}_monthly.csv", parse_dates=["time"])
        out[sid] = {p for p in monthly["time"].dt.to_period("M") if p not in have}
    return out


def _csv_diff(new: Path, old: Path, key: str | None) -> pd.DataFrame:
    """The rows (by ``key``, or by position) whose text differs in any column but the configuration hashes."""
    a = pd.read_csv(new, dtype=str, keep_default_na=False)
    b = pd.read_csv(old, dtype=str, keep_default_na=False)
    skip = {"config_hash", "capacity_config_hash", "record_config_hash"}
    if list(a.columns) != list(b.columns) or len(a) != len(b):
        return pd.DataFrame({"row": ["shape"], "columns": [f"{list(a.columns)} {len(a)} rows / {list(b.columns)} {len(b)} rows"]})
    cols = [c for c in a.columns if c not in skip]
    differ = (a[cols] != b[cols])
    rows = differ.any(axis=1)
    return pd.DataFrame({
        "row": a.loc[rows, key].to_numpy() if key else rows[rows].index.to_numpy(),
        "columns": [",".join(c for c in cols if differ.at[i, c]) for i in rows[rows].index],
        "status_new": a.loc[rows, "status"].to_numpy() if "status" in a else "",
        "status_old": b.loc[rows, "status"].to_numpy() if "status" in b else "",
    })


def _flat(x, path: str = ""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from _flat(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _flat(v, f"{path}[{i}]")
    else:
        yield path, x


#: Where A4 sits in a record, and the parts of it that read the year-end month ends.
A4_PARTS = (".fields[3].details.evolution", ".fields[3].details.year_end_values")


def _record_diff(new: Path, old: Path) -> tuple[list[str], list[str]]:
    """The keys that differ (configuration hashes aside): those of A4's year-end values and trend, and any other."""
    a, b = (dict(_flat(_json_strip(f.read_text()))) for f in (new, old))
    keys = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    a4 = [k for k in keys if k.startswith(A4_PARTS)]
    return a4, [k for k in keys if not k.startswith(A4_PARTS)]


def _yearly_diff(new: Path, old: Path, empty: set) -> tuple[int, int, int]:
    """Rows of the yearly table that differ: A1 rows at a month end without data that release 0.4.0 estimated and
    that now say ``no data in this month`` (the same month ends as the monthly table's), A4 rows, and any other."""
    d = _csv_diff(new, old, None)
    if len(d) and d["row"].iloc[0] == "shape":
        return 0, 0, 1
    table = pd.read_csv(new, dtype=str, keep_default_na=False)
    rows = d["row"].astype(int).to_numpy()
    field = table["field"].to_numpy()[rows]
    month = pd.to_datetime(table["date"].to_numpy()[rows]).to_period("M")
    a1 = (field == "A1") & month.isin(list(empty)) & (d["status_old"].to_numpy() == OK) & (d["status_new"].to_numpy() == NO_DATA)
    a4 = field == "A4"
    return int(a1.sum()), int(a4.sum()), int((~a1 & ~a4).sum())


def _json_strip(text: str) -> object:
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in {"capacity_config_hash", "config_hash"}}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    return strip(json.loads(text))


def f2(folder: Path) -> list[dict]:
    """F2 and ND (module docstring)."""
    empty = without_data()
    expected = pd.read_csv(RESULTS / "diag_estimated_no_data.csv", dtype={"system": str})
    want = int(expected.loc[expected["system"] == "all", "estimated_without_data"].iloc[0])
    changed, wrong, other, files, digests, estimated_empty, a4_moved, yearly_a1 = 0, [], [], 0, set(), 0, [], 0
    for sid in figgener.SYSTEM_IDS:
        name = f"system_{sid:02d}_monthly.csv"
        new, old = folder / "phase2" / name, RESULTS / "phase2" / name
        if not new.exists():
            other.append(f"{name}: missing")
            continue
        files += 1
        table = pd.read_csv(new, parse_dates=["time"], dtype={"config_hash": str})
        digests |= set(table["config_hash"])
        periods = table["time"].dt.to_period("M")
        estimated_empty += int(((table["status"] == OK) & periods.isin(empty[sid])).sum())
        d = _csv_diff(new, old, "time")
        for _, r in d.iterrows():
            month = pd.Timestamp(r["row"]).to_period("M")
            if month in empty[sid] and r["status_old"] == OK and r["status_new"] == NO_DATA:
                changed += 1
            else:
                wrong.append(f"{sid:02d} {r['row']}: {r['columns']} ({r['status_old']} -> {r['status_new']})")
        for kind, key in (("tests.csv", "test"), ("summary.json", None)):
            n, o = folder / "phase2" / f"system_{sid:02d}_{kind}", RESULTS / "phase2" / f"system_{sid:02d}_{kind}"
            if not o.exists():
                continue
            files += 1
            if kind.endswith(".json"):
                if _json_strip(n.read_text()) != _json_strip(o.read_text()):
                    other.append(f"phase2/{n.name}")
            elif len(_csv_diff(n, o, None)):
                other.append(f"phase2/{n.name}")
        for kind in ("record.json", "yearly.csv"):
            n, o = folder / "phase3" / f"system_{sid:02d}_{kind}", RESULTS / "phase3" / f"system_{sid:02d}_{kind}"
            if not o.exists():
                continue
            if not n.exists():
                other.append(f"phase3/{n.name}: missing")
                continue
            files += 1
            if kind.endswith(".json"):
                a4, rest = _record_diff(n, o)
                if a4:
                    a4_moved.append(f"{sid:02d} record ({len(a4)} A4 values)")
                if rest:
                    other.append(f"phase3/{n.name}: {rest[:5]}")
            else:
                a1, a4, rest = _yearly_diff(n, o, empty[sid])
                yearly_a1 += a1
                if a4:
                    a4_moved.append(f"{sid:02d} yearly ({a4} A4 rows)")
                if rest:
                    other.append(f"phase3/{n.name}: {rest} rows outside A4")
    digest = config_hash(CapacityConfig())
    ok = files > 0 and changed == want and not wrong and not other and digests == {digest}
    note = f"settings {digest}; {files} files compared on {len(figgener.SYSTEM_IDS)} systems"
    if wrong:
        note += f"; other month ends changed ({len(wrong)}): " + "; ".join(wrong[:12]) + (" ..." if len(wrong) > 12 else "")
    if other:
        note += f"; other files differ: {other}"
    if yearly_a1:
        note += f"; the yearly tables' A1 rows at those month ends ({yearly_a1} rows) changed with them"
    if a4_moved:
        note += f"; A4's year-end values and trend moved (D125): {', '.join(a4_moved)}"
    rows = [check_v02.row("F2", f"exactly the {want} month ends of diag_estimated_no_data.csv change, to '{NO_DATA}'; "
                                "every other value byte-identical but A4's year-end values (D125)",
                          f"{changed} month ends changed as expected; {len(wrong)} other month ends and {len(other)} other "
                          "files differ", ok, note)]
    rows.append(check_v02.row("ND", "0 estimated", f"{estimated_empty} month ends without data say estimated "
                              f"({sum(len(v) for v in empty.values())} month ends without data)", estimated_empty == 0 and files > 0,
                              f"settings {digest}"))
    return rows


def sim_sample(new_dir: Path, old_dir: Path) -> list[dict]:
    """The sample at 0.5 against the same packs with release 0.4.0's code (module docstring)."""
    skip = {"capacity_config_hash", "record_config_hash", "machine", "seed_set"}
    files, values, wrong, differ, added, seeds = 0, 0, 0, [], set(), set()
    for path in sorted(new_dir.glob("*.csv")):
        old_path = old_dir / path.name
        if not old_path.exists():
            differ.append(f"{path.name}: no 0.4.0 file")
            continue
        new = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype=str)
        old = pd.read_csv(old_path, keep_default_na=False, na_values=[""], dtype=str)
        if set(new["capacity_config_hash"]) != {config_hash(CapacityConfig())}:
            raise SystemExit(f"{path}: not today's settings")
        if set(old["capacity_config_hash"]) != {config_hash(CapacityConfig().v0_4())}:
            raise SystemExit(f"{old_path}: not release 0.4.0's settings")
        extra = set(new.columns) - set(old.columns) - skip
        added |= extra
        cols = [c for c in old.columns if c not in skip]
        if set(cols) - set(new.columns) or len(new) != len(old):
            differ.append(f"{path.name}: other columns or rows")
            continue
        a = new[cols].sort_values(["setting", "seed"], kind="stable").reset_index(drop=True)
        b = old[cols].sort_values(["setting", "seed"], kind="stable").reset_index(drop=True)
        bad = int((a.fillna("") != b.fillna("")).to_numpy().sum())
        files += 1
        values += a.size
        wrong += bad
        if bad:
            differ.append(f"{path.name}: {bad} values")
        seeds |= {int(x) for x in new["seed"]}
    ok = files > 0 and not differ
    return [check_v02.row(
        "Simulator sample at 0.5", "0 values differ from release 0.4.0's code on the same packs",
        f"{wrong} of {values} values differ in {files} cases (seeds {min(seeds)}-{max(seeds)})" if seeds else "no sample", ok,
        ("; ".join(differ) + "; " if differ else "") + f"columns 0.5 adds, not compared: {sorted(added)}; so R, T6a and W "
        "of the cases without a curve stand for 0.5")]


def grid_rule(new_path: Path, old_path: Path) -> list[dict]:
    """The resolution rule on case 5's development packs against the build before it (module docstring)."""
    skip = {"capacity_config_hash", "record_config_hash", "machine", "seed_set"}
    new = pd.read_csv(new_path, keep_default_na=False, na_values=[""], dtype=str)
    old = pd.read_csv(old_path, keep_default_na=False, na_values=[""], dtype=str)
    if set(new["capacity_config_hash"]) != {config_hash(CapacityConfig())}:
        raise SystemExit(f"{new_path}: not today's settings")
    if set(old["capacity_config_hash"]) != {config_hash(CapacityConfig(pw_resolution=False))}:
        raise SystemExit(f"{old_path}: not the build before the resolution rule")
    added = sorted(set(new.columns) - set(old.columns) - skip)
    cols = [c for c in old.columns if c not in skip]
    key = ["setting", "seed"]
    merged = new.merge(old, on=key, how="inner", suffixes=("", "_old"))
    rows = []
    nmc = merged[merged["setting"].str.startswith("nmc-")]
    if len(nmc):
        values = differ = 0
        named = set()
        for c in cols:
            if c in key:
                continue
            bad = (nmc[c].fillna("") != nmc[f"{c}_old"].fillna("")).to_numpy()
            values += len(nmc)
            differ += int(bad.sum())
            if bad.any():
                named.add(c)
        settings = ", ".join(sorted(set(nmc["setting"])))
        rows.append(check_v02.row(
            "Resolution rule, NMC (development)", "every status, value and band unchanged",
            f"{differ} of {values} values differ on {len(nmc)} packs ({settings}; seeds {nmc['seed'].astype(int).min()}-"
            f"{nmc['seed'].astype(int).max()})", len(nmc) > 0 and differ == 0,
            (f"columns that differ: {sorted(named)}; " if named else "") + f"columns the rule adds, not compared: {added}"))
    string = merged[merged["setting"] == "string-7"]
    if len(string):
        est = string["pw_with_value_all"].astype(int)
        says = string["pw_all_refusals_say_not_possible"] == "True"
        before = string["pw_with_value_all_old"].astype(int)
        changed = sorted(c for c in cols if c not in key and
                         (string[c].fillna("") != string[f"{c}_old"].fillna("")).any())
        text = re.escape(_core.STATUS_TEXT[_core.UNRESOLVED])
        refused = string["pw_reasons"].fillna("").str.extract(rf"{text} x(\d+)")[0].fillna("0").astype(int)
        rows.append(check_v02.row(
            "Resolution rule, string-7 (development)", "0 estimated month ends, every reason 'not possible from this data'",
            f"{int(est.sum())} estimated month ends on {len(string)} strings (before the rule: {int(before.sum())} on "
            f"{int((before > 0).sum())} strings); {int((says).sum())} of {len(string)} strings with every reason 'not possible "
            f"from this data'; {int(refused.sum())} month ends refused by the rule's reason",
            bool(len(string) and est.sum() == 0 and says.all()), f"columns that changed: {changed}"))
    return rows


def main(argv: list[str]) -> None:
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else RESULTS / "checks_v05.csv"
    rows = []
    if "--f1" in argv:
        _setup_f1()
        check_v03.FOLDER = Path(argv[argv.index("--f1") + 1])
        rows += [r for tag in TAGS for r in check_v03.f1(tag)]
    if "--f2" in argv:
        rows += f2(Path(argv[argv.index("--f2") + 1]))
    if "--sim" in argv:
        k = argv.index("--sim")
        rows += sim_sample(Path(argv[k + 1]), Path(argv[k + 2]))
    if "--grid" in argv:
        k = argv.index("--grid")
        rows += grid_rule(Path(argv[k + 1]), Path(argv[k + 2]))
    if not rows:
        sys.exit("--f1 DIR, --f2 DIR, --sim NEW OLD and/or --grid NEW OLD")
    pd.DataFrame(rows, columns=check_v02.COLUMNS).to_csv(out, index=False)
    for r in rows:
        print(f"{r['check']}: {r['value']} -> {r['result']}  {r['note'][:600]}")
    print(f"written: {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
