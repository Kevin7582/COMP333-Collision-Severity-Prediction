"""Reproducible, offline sample validation and full integration."""

from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .roads import RoadMatcher
from .weather import WeatherMatcher, crash_timestamps
from .schema import (
    CRASH_COLUMNS, ROAD_COLUMNS, WEATHER_COLUMNS, MODEL_FEATURES,
    IntegrationConfig, read_selected, require_columns, valid_coordinates,
)


def file_hash(path):
    digest = sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_crashes(crashes):
    require_columns(crashes, CRASH_COLUMNS, "crashes")
    if crashes.crash_id.isna().any() or crashes.crash_id.duplicated().any():
        raise ValueError("Crash IDs must be nonnull and unique; resolve duplicate source records first")
    crashes = crashes.reset_index(drop=True).copy()
    dates = pd.to_datetime(crashes.crash_date, errors="coerce", format="mixed")
    if dates.dropna().dt.year.ne(2025).any():
        raise ValueError("The 2025 integration received crashes from another year")
    crashes = pd.concat([crashes, crash_timestamps(crashes)], axis=1)
    outcomes = crashes[["number_of_persons_injured", "number_of_persons_killed"]].apply(pd.to_numeric, errors="coerce")
    reliable = outcomes.where(outcomes.ge(0) & outcomes.mod(1).eq(0) & np.isfinite(outcomes))
    positive = reliable.gt(0).any(axis=1)
    zero = reliable.eq(0).all(axis=1)
    crashes["severity_target"] = pd.Series(pd.NA, index=crashes.index, dtype="Int8")
    crashes.loc[positive, "severity_target"] = 1
    crashes.loc[zero, "severity_target"] = 0
    crashes["target_status"] = "unknown_outcome"
    crashes.loc[positive, "target_status"] = "known_positive"
    crashes.loc[zero, "target_status"] = "known_zero"
    crashes["outcome_invalid_count"] = (outcomes.notna() & reliable.isna()).any(axis=1)
    return crashes


def integrate(crashes, road_matcher, weather_matcher):
    result = pd.concat([crashes, road_matcher.match(crashes), weather_matcher.match(crashes)], axis=1)
    validate_output(crashes, result, road_matcher.config)
    return result


def validate_output(crashes, integrated, config):
    """Hard invariants; coverage rates are diagnostics, not claimed accuracy."""
    if len(crashes) != len(integrated) or not integrated.crash_id.equals(crashes.crash_id):
        raise AssertionError("Integration changed crash row count, IDs or order")
    if integrated.crash_id.duplicated().any():
        raise AssertionError("Integration duplicated crashes")
    roads = integrated.road_match_status.str.startswith("matched")
    weather = integrated.weather_match_status.eq("matched")
    if not roads.equals(integrated.road_OBJECTID.notna()):
        raise AssertionError("Road match status and selected ID disagree")
    if not weather.equals(integrated.weather_station_id.notna()):
        raise AssertionError("Weather match status and selected ID disagree")
    if not integrated.loc[roads, "road_distance_m"].between(0, config.road_radius_m + 1e-6).all():
        raise AssertionError("Road selection exceeds radius")
    if not integrated.loc[weather, "weather_time_difference_minutes"].between(0, config.weather_tolerance_minutes).all():
        raise AssertionError("Weather selection is future-dated or exceeds time tolerance")
    if not integrated.loc[weather, "weather_station_distance_km"].between(0, config.weather_max_station_distance_km).all():
        raise AssertionError("Weather selection exceeds station radius")
    if not integrated.severity_target.dropna().isin([0, 1]).all():
        raise AssertionError("Target is not binary/unknown")


def representative_sample(crashes, config):
    """Proportional month × borough sample with at least one row per stratum.

    Largest-remainder allocation gives exactly min(sample_size, input_rows).
    Sampling remains deterministic even when the source row order changes.
    """
    if len(crashes) <= config.sample_size:
        return crashes.copy()
    ordered = crashes.sort_values("crash_id")
    groups = list(ordered.groupby([ordered.crash_month.fillna(-1), ordered.borough.fillna("UNKNOWN")], sort=True))
    if config.sample_size < len(groups):
        raise ValueError(f"sample_size must be >= {len(groups)} to cover every month/borough stratum")
    capacity = np.array([len(group) - 1 for _, group in groups])
    quota = capacity * ((config.sample_size - len(groups)) / capacity.sum())
    counts = np.floor(quota).astype(int) + 1
    remainder = config.sample_size - counts.sum()
    for index in np.argsort(-(quota - np.floor(quota)), kind="stable")[:remainder]:
        counts[index] += 1
    selected = [group.sample(n=int(count), random_state=config.random_seed) for (_, group), count in zip(groups, counts)]
    return pd.concat(selected).sort_index()


def distribution(values):
    values = pd.to_numeric(values, errors="coerce").dropna()
    if values.empty:
        return {"count": 0}
    quantiles = values.quantile([0, .25, .5, .75, .95, 1])
    return {"count": len(values), "mean": float(values.mean()),
            **dict(zip(("min", "p25", "p50", "p75", "p95", "max"), map(float, quantiles)))}


def report(crashes, integrated, config):
    roads = integrated.road_match_status.str.startswith("matched")
    weather = integrated.weather_match_status.eq("matched")
    valid = valid_coordinates(crashes, config)
    count = len(crashes)
    metrics = {
        "crash_rows": count, "integrated_rows": len(integrated),
        "unique_crash_ids": int(integrated.crash_id.nunique()),
        "road_match_percent": float(100 * roads.mean()) if count else None,
        "road_match_percent_valid_coordinates": float(100 * roads[valid].mean()) if valid.any() else None,
        "weather_match_percent": float(100 * weather.mean()) if count else None,
        "valid_coordinate_rows": int(valid.sum()),
        "road_status_counts": integrated.road_match_status.value_counts().to_dict(),
        "weather_status_counts": integrated.weather_match_status.value_counts().to_dict(),
        "timestamp_status_counts": integrated.crash_timestamp_status.value_counts().to_dict(),
        "target_counts": integrated.severity_target.astype("string").fillna("unknown").value_counts().to_dict(),
        "month_counts": crashes.crash_month.astype("string").fillna("unknown").value_counts().sort_index().to_dict(),
        "borough_counts": crashes.borough.fillna("UNKNOWN").value_counts().to_dict(),
        "date_min": str(crashes.crash_date.min()) if count else None,
        "date_max": str(crashes.crash_date.max()) if count else None,
        "distributions": {column: distribution(integrated[column]) for column in (
            "road_name_similarity", "road_distance_m", "road_combined_score", "road_score_margin",
            "road_best_candidate_name_similarity", "road_best_candidate_distance_m", "road_candidate_count",
            "weather_station_distance_km", "weather_time_difference_minutes", "weather_station_rank",
        )},
        "missing_percent": (integrated.isna().mean() * 100).to_dict(),
        "weather_selected_station_counts": integrated.weather_station_id.value_counts().to_dict(),
        "weather_fallback_station_rows": int(integrated.weather_station_rank.gt(1).sum()),
    }
    return metrics


def run_pipeline(crash_file, road_file, weather_files, *, output_dir="data/integrated", config=IntegrationConfig(),
                 sample_only=False, station_metadata_file=None):
    """Read existing caches, validate sample, then integrate all input crashes."""
    output_dir = Path(output_dir).resolve()
    weather_files = sorted({Path(path).resolve() for path in weather_files})
    source_files = [Path(crash_file).resolve(), Path(road_file).resolve(), *weather_files]
    if not weather_files:
        raise ValueError("No GHCN-hourly Parquet files supplied")
    if station_metadata_file:
        source_files.append(Path(station_metadata_file).resolve())
    raw_dir = Path(__file__).resolve().parents[2] / "data" / "raw"
    if output_dir == raw_dir or raw_dir in output_dir.parents or any(output_dir == p.parent for p in source_files):
        raise ValueError("Integration output cannot overwrite or share a raw input directory")
    fingerprints = {str(path): file_hash(path) for path in source_files}
    print("Loading selected columns and validating schemas", flush=True)
    crashes = prepare_crashes(read_selected(crash_file, CRASH_COLUMNS))
    if crashes.empty:
        raise ValueError("Crash cache is empty")
    roads = RoadMatcher(read_selected(road_file, ROAD_COLUMNS, geometry=True), config)
    weather_frame = pd.concat([read_selected(path, WEATHER_COLUMNS) for path in weather_files], ignore_index=True)
    metadata = pd.read_csv(station_metadata_file, dtype={"station_id": "string"}) if station_metadata_file else None
    weather = WeatherMatcher(weather_frame, config, station_metadata=metadata)
    sample = representative_sample(crashes, config)
    print(f"Validating stratified sample: {len(sample):,} of {len(crashes):,} crashes", flush=True)
    sample_integrated = integrate(sample, roads, weather)
    sample_report = report(sample, sample_integrated, config)
    print(f"Sample passed: roads {sample_report['road_match_percent']:.2f}%, weather {sample_report['weather_match_percent']:.2f}%", flush=True)
    if sample_only:
        final_report = sample_report
    else:
        print(f"Integrating all {len(crashes):,} crashes", flush=True)
        integrated = integrate(crashes, roads, weather)
        final_report = report(crashes, integrated, config)
    changed = [str(path) for path in source_files if file_hash(path) != fingerprints[str(path)]]
    if changed:
        raise RuntimeError(f"Input files changed during integration: {changed}")
    if sample_only:
        print("Sample validation results:", flush=True)
        print(json.dumps(sample_report, indent=2, allow_nan=False), flush=True)
    else:
        manifest = {
            "config": asdict(config), "python": platform.python_version(),
            "packages": {name: version(name) for name in ("pandas", "pyarrow", "geopandas", "shapely", "numpy", "pyproj")},
            "input_files": [{"path": str(path), "sha256": fingerprints[str(path)], "bytes": path.stat().st_size,
                             **({"rows": pq.ParquetFile(path).metadata.num_rows} if path.suffix == ".parquet" else {})}
                            for path in source_files],
            "code_sha256": {path.name: file_hash(path) for path in sorted(Path(__file__).parent.glob("*.py"))},
            "road_preparation": roads.diagnostics, "weather_preparation": weather.diagnostics,
            "model_feature_allowlist": list(MODEL_FEATURES),
        }
        manifest["input_fingerprints_unchanged"] = True
        output_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output_dir, prefix=".integration-") as temporary:
            staged = Path(temporary)
            integrated.to_parquet(staged / "collisions_2025.parquet", index=False)
            for name, payload in (("validation.json", final_report), ("manifest.json", manifest)):
                (staged / name).write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n")
            validate_output(crashes, pd.read_parquet(staged / "collisions_2025.parquet"), config)
            # Generate and validate the complete new result before replacing any
            # existing output. Each rename is atomic on this filesystem.
            for name in ("collisions_2025.parquet", "validation.json", "manifest.json"):
                (staged / name).replace(output_dir / name)
    print(f"Finished: {final_report['integrated_rows']:,} rows; roads {final_report['road_match_percent']:.2f}%; weather {final_report['weather_match_percent']:.2f}%", flush=True)
    return final_report
