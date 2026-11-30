# Version 0.4: the fade rate's band

Written by `validation/make_v04_doc.py` from `validation/results/` and from the files of release 0.3.0 (`git show v0.3.0:<path>`). No number on this page is typed by hand.

## What changed

One term. The 90 % band of the fade rate per year (`fade_rate`) now carries the current sensor's gain error, as the capacity band has since version 0.2:

```
half-width = sqrt((t s)^2 + (z g r)^2)
```

with `t s` the Student-t part on the lag-1 sandwich standard error (unchanged), `z` the normal quantile of the band's level, `r` the rate and `g` = 0.5 % / sqrt(3): a sensor gain within ±0.5 % (Figgener et al. 2024, Supplementary Table 2) taken as a rectangular error, whose standard uncertainty is its half-width over sqrt(3) ([JCGM 100:2008](https://www.bipm.org/documents/20126/2071204/JCGM_100_2008_E.pdf), 4.3.7). Setting `fade_gain_term`; settings `afc2e725349e` (0.3.0: `b30137b3f868`), the record's unchanged (`d49cbfdcd5b6`). Nothing was tuned: 0.5 % is the data's sensor sheet, sqrt(3) the GUM's.

The rate does not change; its band widens: by a median factor 1.135 on the 200 synthetic packs of V6, by at most +0.00075 points per year on the 7 development field systems with a rate and +0.00356 on the 12 held-out. `CapacityConfig().v0_3()` gives release 0.3.0's settings, and with them its files (F1 below).

## Why

On the 200 synthetic packs of V6 (seeds 1-200), version 0.3's rate was unbiased for the fade it reports (mean error +0.0001 points per year, two standard errors 0.0017), but its error scattered more than its band assumed: standard deviation 0.0121 against the band's 0.0102. The error followed each pack's current-sensor gain error (correlation -0.55); without the gain's share it scattered 0.0102, as the band assumed (`validation/diag_fade_truth.py`).

## The checks

The pass rules were fixed before any 0.4 result; V6''s truth, the rest-voltage fade, was named after version 0.3's V6 result. V6' was judged once, on 200 new seeds (3000-3199), after the build was frozen; the seeds 1-200 were the development packs.

| Check | Scope | 0.4 | 0.3.0 | Pass if | Result |
|---|---|---|---|---|---|
| V6' | 200 synthetic packs, seeds 3000-3199 | band held each pack's rest-voltage fade in 175 of 200 (87.5%); mean error +0.0005 points/year, limit +-0.0018 (200 packs with an estimate) | new in 0.4 | 85-95 % and mean error within 2 sd / sqrt(n) | pass |
| W-fade | 200 synthetic packs, seeds 3000-3199 | median half-width 0.0190 points/year, 0.75 x release 0.2.0's 0.0252 (seeds 1-200) | new in 0.4 | median half-width <= 1.0 x release 0.2.0's | pass |
| V6 | 200 synthetic packs | band held the true usable fade (-1.88) in 35.5% | band held the true usable fade (-1.88) in 27.0% | 85-95 % | fail |
| V5 | held-out LMO/NMC (4 systems) | mean fade -3.44 points/year; paper -3.1; without one system -3.51 to -3.39 | mean fade -3.44 points/year; paper -3.1; without one system -3.51 to -3.39 | information here (must equal 0.3.0's mean) | equal |
| V5 | held-out NMC (4 systems) | mean fade -1.15 points/year; paper -1.9; without one system -1.74 to -0.86 | mean fade -1.15 points/year; paper -1.9; without one system -1.74 to -0.86 | information here (must equal 0.3.0's mean) | equal |
| V5 | held-out LFP (4 systems) | mean fade -2.73 points/year; paper -2.0; without one system -3.18 to -2.09 | mean fade -2.73 points/year; paper -2.0; without one system -3.18 to -2.09 | information here (must equal 0.3.0's mean) | equal |
| V7 | core against batch path, 90 daily estimates (months of tests 01/1, 07/1, 17/2) | max relative difference 2.0e-13 | max relative difference 2.0e-13 | <= 1e-6 | pass |
| F1 v0.1.0 files | 21 systems compared | 0 of 102 files differ |  | 0 differences, except the A3 text and the W4/W6 rows | pass |
| F1 v0.1.0 vectors |  | 0 of 6 test-vector files differ |  | 0 differences | pass |
| F1 v0.1.0 hashes |  | 109e9eb1efa5, c2f7f545cebb |  | the release's | pass |
| F1 v0.2.0 files | 21 systems compared | 0 of 102 files differ |  | 0 differences | pass |
| F1 v0.2.0 vectors |  | 0 of 8 test-vector files differ |  | 0 differences | pass |
| F1 v0.2.0 hashes |  | b3959941c19b, d49cbfdcd5b6 |  | the release's | pass |
| F1 v0.3.0 files | 21 systems compared | 0 of 102 files differ |  | 0 differences | pass |
| F1 v0.3.0 vectors |  | 0 of 17 test-vector files differ |  | 0 differences | pass |
| F1 v0.3.0 hashes |  | b30137b3f868, d49cbfdcd5b6 |  | the release's | pass |
| Simulator sample at 0.4 |  | 0 of 24045 values differ in 351 packs (6 cases, seeds 2000-2009) |  | 0 values differ from version 0.3's held-out run | pass |
| T6a | D0: the A1 band holds T_rest at the month end | unchanged (simulator sample) | 10416 of 11031 (94.4%); mean error -0.004 Ah, limit +-0.005 (200 packs) (pass) | unchanged values | pass |
| W | D0: median band width of the month ends, points of nominal, against version 0.2's | unchanged (simulator sample) | 0.694 against 0.695 (1.00 times) (pass) | unchanged values | pass |
| R | estimated month ends of every case and setting | equal to 0.3.0's (simulator sample): still 20 of 22 not fewer than 0.2.0's | 20 of 22 judged settings not fewer than 0.2.0's (fail) | not fewer than 0.3.0's | pass |

F1: the settings of releases 0.1.0, 0.2.0 and 0.3.0 still give those releases' published files on all 21 field systems. The simulator was not run again in full: version 0.4 changes only the fade rate's band, which no simulator check reads, and a sample of its held-out seeds at 0.4 equals version 0.3's run (seeds 2000-2199) value for value, so that run's R, T6a and W stand ([simulator page](05_simulator.md#version-03-on-new-seeds)).

## What V6 says, and what it does not

Two quantities. The fade rate reports the fade of the capacity between two rest voltages, the pack's mean full and mean empty rest voltage over the memory time: V6' checks that quantity. V6 checks the rate against another, the fade of the charge between the BMS stops: -1.875 points per year on average over the 200 packs, against -1.899 between the rest voltages. The BMS stops move as the cells age; the rest voltages do not. The estimate centres on the rest-voltage fade (-1.899), not V6's truth (-1.875), and does not follow each pack's own usable fade (correlation -0.08); to hold V6's truth in 85 % of the packs by width alone the band would need 1.40 times release 0.2.0's median half-width; W-fade allows 1.0 times. V6 stays on the page, failed: it is the first known limit, the BMS stops, in another form ([limits](limits.md#1-the-capacity-band-does-not-hold-the-charge-between-the-bms-stops)).

## Rebuild

```
python validation/run_capacity.py <id>                    # capacity, one system (all 21 for the page)
python validation/synthetic_coverage.py                   # V6 (seeds 1-200)
python validation/synthetic_coverage.py --seeds 3000-3199 # V6' and W-fade
python validation/check_capacity.py                       # V5, V6, V6', W-fade, V7
python validation/check_v04.py --f1 DIR --sim DIR          # F1, the simulator sample
python validation/diag_fade_truth.py                      # why
python validation/make_v04_doc.py                         # this page
```

## Source and credit

Data: Figgener, J. et al., Data for: Multi-year field measurements of home storage systems and their use in capacity estimation, Zenodo (2024), https://doi.org/10.5281/zenodo.12091223, licence CC BY 4.0.
Paper: Figgener, J. et al., Multi-year field measurements of home storage systems and their use in capacity estimation, Nature Energy 9, 1438-1447 (2024), https://doi.org/10.1038/s41560-024-01620-9, licence CC BY-NC-ND 4.0: cited, nothing copied.
