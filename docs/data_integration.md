# 2025 collision integration

The notebook and CLI call the same offline pipeline. It preserves one row per crash, links at most one road and one prior GHCN-hourly observation, and creates a nullable injury/fatality target. Unmatched crashes remain in the output.

## Execution and outputs

Run all cells in `COMP_333_Project_phase_1.ipynb` from the repository root, or use the CLI after collection:

```sh
python -m crashes_severity.integration --crashes data/raw/crashes/crashes_66dc793040656e22.parquet
```

Add `--sample-only` to print validation for the deterministic 2,000-row month × borough sample (seed 333), without writing files. Every full run validates that sample first. Pass explicit `--crashes`/`--roads` paths when multiple caches exist. 

Full runs stage `collisions_2025.parquet`, `validation.json` and `manifest.json` under `data/integrated/`. All three must be generated and the staged Parquet revalidated before replacement. Each rename is atomic; the three renames are not one filesystem transaction. Sample-only runs leave existing outputs untouched. Generated files are ignored by Git.

| Module | Responsibility |
| --- | --- |
| `schema.py` | Selected columns, type/configuration checks and initial predictor allowlist |
| `roads.py` | Spatial candidates, normalized names, scoring and ambiguity rejection |
| `weather.py` | NYC-to-UTC timestamps, station preparation and backward observation matching |
| `pipeline.py` | Target, sample, row invariants, reports and staged output |
| `__main__.py` | CLI discovery and options |

Only selected columns are loaded. Missing fields, incompatible Arrow types, duplicate crash IDs and conflicting road IDs fail explicitly. GeoParquet needs a source CRS. The exact working schema is in `schema.py`; Validation reports contain statuses, missingness and score/distance/time distributions. The manifest retains source paths, hashes, sizes/row counts, configuration, code hashes, runtime versions and preparation diagnostics; raw source schemas and repeated validation summaries are omitted.

## Road matching

Validate crash coordinates against longitude −74.30 to −73.65 and latitude 40.45 to 40.95. Project points and road geometries to **EPSG:32618**, measured in metres. Restrict roads to the five NYC counties and search within **50 m**.

Normalize case, punctuation, diacritics, whitespace, common abbreviations, compass directions and numbered-street ordinals. Prefer the on-street name; use off-/cross-street fallbacks when absent. Split explicit intersection names. Recognize house numbers in cross-street addresses without removing numbered-street identities (`39-31 65 PL` can match `65TH PL`). Use `SequenceMatcher(..., autojunk=False)`; different number tokens or opposing explicit directions score zero.

```text
score = 0.65 × name_similarity + 0.35 × (1 − distance_m / 50)
```

Accept a named match only when similarity ≥ **0.80**, score ≥ **0.70** and the lead over any runner-up ≥ **0.08**. Without a crash name, require a road within **10 m** and a distance lead ≥ **10 m**. These configurable thresholds are conservative assumptions, not calibrated probabilities.

Reversed line geometries are normalized for duplicate detection. Equivalent segments collapse only when all selected attributes/segment identities agree; equivalent IDs are retained. Conflicting or adjacent segments remain competitors. Keep selected road attributes, best/runner-up IDs and scores, distance, normalized query names and match status. Rejected candidates never populate selected road attributes.

## Weather, target and modeling

Collect weather for `[2025-01-01, 2026-01-02)` UTC, covering late December 31 NYC crashes. 

Convert `America/New_York` crash wall times to UTC. Ambiguous fall-back and nonexistent spring-forward times stay unresolved. Use station coordinates from the observations, or optional metadata (`station_id,latitude,longitude`). Conflicting station IDs or station displacement over 100 m require resolution.

Resolve duplicate station–timestamp reports by core-measurement completeness, then a stable content hash; never combine fields across reports. Keep duplicate/conflict evidence. Exclude all-core-missing observations. Parse numeric strings, reject nonfinite values, humidity outside 0–100, direction outside 0–360, and negative visibility/wind/precipitation. Preserve original measurement values and QC codes; missing precipitation is not zero. QC is source-dependent and needs preparation-stage review; see [NOAA documentation](https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/doc/ghcnh_DOCUMENTATION.pdf).

Select the nearest station within **30 km** with a usable observation at or before the crash within **90 minutes**. At each station use the latest eligible observation; try the next nearest station if necessary. Keep station ID, UTC observation timestamp, distance, age, station rank and status. No future fallback or interpolation is used.

`severity_target` is 1 when either reliably known person-injury/death count is positive, 0 when both are known zero, otherwise null. Reliable counts are finite, nonnegative integers. Outcome counts are audit-only. `MODEL_FEATURES` explicitly excludes outcomes, IDs, exact locations, match evidence, raw/QC fields and conditional attributes. Review availability at prediction time, and fit encoding/imputation/scaling on training data only.

## Measured results and limitations

The first run produced **85,546 rows × 82 columns**, with no lost or duplicate crashes. Raw inputs contain 35,300 road segments (23,174 in NYC counties) and 56,475 weather observations from five available stations.

| Measure | 2,000-row sample | Full dataset |
| --- | ---: | ---: |
| Road matches | 1,628 (81.40%) | 69,432 (81.16%) |
| Ambiguous roads | 168 | 7,296 |
| Low-confidence roads | 115 | 5,216 |
| No nearby road | 17 | 760 |
| Invalid coordinates | 72 | 2,842 |
| Weather matches | 1,927 (96.35%) | 82,674 (96.64%) |
| No prior weather within limits | 1 | 22 |
| Unresolved DST timestamps | 0 | 8 |

Accepted road name similarity averages **0.9944**, with median distance **1.80 m** and 95th percentile **21.14 m**. Weather median station distance is **6.77 km** and median age **24 minutes**. Targets are 37,420 positive and 48,126 zero. Full reports retain per-field missingness; selected missingness includes road class **18.84%**, temperature **9.20%**, humidity **18.81%** and precipitation **68.59%**.
