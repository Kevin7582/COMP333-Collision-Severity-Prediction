"""Conservative point-to-road entity resolution, with rejected-candidate evidence."""

from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata

import numpy as np
import pandas as pd
from shapely import distance

from .schema import IntegrationConfig, ROAD_COLUMNS, NYC_COUNTIES, crash_points, require_columns

ABBREVIATIONS = {
    "STREET": "ST", "STR": "ST", "AVENUE": "AVE", "AV": "AVE",
    "ROAD": "RD", "BOULEVARD": "BLVD", "BOUL": "BLVD", "DRIVE": "DR",
    "PARKWAY": "PKWY", "PWAY": "PKWY", "EXPRESSWAY": "EXPY", "EXPWY": "EXPY",
    "HIGHWAY": "HWY", "PLACE": "PL", "LANE": "LN", "COURT": "CT",
    "TERRACE": "TER", "TURNPIKE": "TPKE", "SQUARE": "SQ",
    "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
}


@lru_cache(maxsize=20000)
def _normalize(value):
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    value = re.sub(r"\b(\d+)(?:ST|ND|RD|TH)\b", r"\1", value)
    value = re.sub(r"[^A-Z0-9 ]", " ", value)
    return " ".join(ABBREVIATIONS.get(token, token) for token in value.split())


def normalize_name(value):
    return "" if pd.isna(value) else _normalize(str(value).strip())


@lru_cache(maxsize=100000)
def name_similarity(left, right):
    if not left or not right:
        return 0.0
    # Adjacent numbered streets are not minor spelling variations.
    if re.findall(r"\d+", left) != re.findall(r"\d+", right):
        return 0.0
    for opposed in (("N", "S"), ("E", "W")):
        if any(a in left.split() and b in right.split() for a, b in (opposed, opposed[::-1])):
            return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def crash_names(row):
    """Use the on-street as primary; otherwise evaluate both fallback streets."""
    primary = row.get("on_street_name")
    fields = [primary] if normalize_name(primary) else [row.get("off_street_name"), row.get("cross_street_name")]
    if not normalize_name(primary):
        # Either fallback field can contain an off-intersection address.
        # Only strip an initial house-number token when the remainder contains
        # at least two tokens and a recognized street type, or is BROADWAY.
        for field in fields.copy():
            if pd.isna(field):
                continue
            address = re.match(r"^\s*\d+[A-Z]?(?:-\d+[A-Z]?)?\s+(.+)$", str(field).upper())
            if address:
                tail = normalize_name(address.group(1))
                types = set(ABBREVIATIONS.values()) - {"N", "S", "E", "W"}
                if (len(tail.split()) >= 2 and types.intersection(tail.split())) or tail == "BROADWAY":
                    fields.append(address.group(1))
    names = set()
    for field in fields:
        if pd.notna(field):
            for part in re.split(r"\s*(?:&|/|@|\bAND\b|\bAT\b)\s*", str(field).upper()):
                if name := normalize_name(part):
                    names.add(name)
    return sorted(names)


class RoadMatcher:
    def __init__(self, roads, config=IntegrationConfig()):
        require_columns(roads, ROAD_COLUMNS, "roads")
        if roads.crs is None:
            raise ValueError("Road geometries need an explicit source CRS")
        if roads.OBJECTID.isna().any():
            raise ValueError("Road OBJECTID cannot be null")
        self.config = config
        self.diagnostics = {"input_rows": len(roads)}
        roads = roads.copy()
        # Normalize line direction so reversed duplicates are recognized too.
        roads["_geometry_key"] = roads.geometry.normalize().to_wkb()
        identity = [c for c in ROAD_COLUMNS if c != "geometry"] + ["_geometry_key"]
        roads = roads.drop_duplicates(identity)
        if roads.OBJECTID.duplicated().any():
            raise ValueError("Conflicting records for the same roadway OBJECTID")
        self.diagnostics["duplicate_rows_removed"] = self.diagnostics["input_rows"] - len(roads)
        in_nyc = roads.County_Name.isin(NYC_COUNTIES)
        self.diagnostics["outside_nyc_county_rows"] = int((~in_nyc).sum())
        usable = roads.geometry.notna() & ~roads.geometry.is_empty & roads.geometry.is_valid
        usable &= roads.geometry.geom_type.isin(["LineString", "MultiLineString"])
        self.diagnostics["unusable_geometry_rows"] = int((~usable & in_nyc).sum())
        roads = roads.loc[in_nyc & usable].sort_values("OBJECTID").copy()
        roads["_name"] = roads.Roadway_Name.map(normalize_name)
        # Only collapse equivalent geometries when ALL selected attributes agree.
        # Conflicting attributes or segment identities remain competing candidates.
        equivalence = [c for c in ROAD_COLUMNS if c not in ("OBJECTID", "geometry", "Roadway_Name")]
        equivalence += ["_geometry_key", "_name"]
        roads["_equivalent_ids"] = roads.groupby(equivalence, dropna=False)["OBJECTID"].transform(
            lambda ids: ",".join(map(str, sorted(ids)))
        )
        before = len(roads)
        roads = roads.drop_duplicates(equivalence).reset_index(drop=True)
        self.diagnostics["equivalent_geometry_rows_collapsed"] = before - len(roads)
        self.roads = roads.to_crs(config.projected_crs)
        self.diagnostics["candidate_segments"] = len(self.roads)
        self.index = self.roads.sindex
        self._names = self.roads["_name"].to_numpy()
        self._ids = self.roads.OBJECTID.to_numpy()
        self._geometries = self.roads.geometry.to_numpy()

    def _rank_candidates(self, point, names):
        cfg = self.config
        indices = self.index.query(point, predicate="dwithin", distance=cfg.road_radius_m)
        distances = distance(point, self._geometries[indices])
        ranked = []
        for idx, metres in zip(indices, distances):
            similarity = max((name_similarity(n, self._names[idx]) for n in names), default=np.nan)
            score = (cfg.road_name_weight * similarity + (1 - cfg.road_name_weight) *
                     (1 - metres / cfg.road_radius_m)) if names else 1 - metres / cfg.road_radius_m
            ranked.append((score, metres, similarity, int(idx), int(self._ids[idx])))
        return sorted(ranked, key=lambda item: (-item[0], item[1], item[4]))

    def match(self, crashes):
        """Select at most one high-confidence road per crash and retain evidence."""
        require_columns(crashes, ["latitude", "longitude", "on_street_name"], "crashes")
        if not crashes.index.is_unique:
            raise ValueError("Crash row index must be unique")
        cfg = self.config
        records = {}
        chosen = pd.Series(index=crashes.index, dtype="Int64")
        for row_index, point in crash_points(crashes, cfg).items():
            row = crashes.loc[row_index]
            names = crash_names(row)
            ranked = self._rank_candidates(point, names)
            record = records[row_index] = {"road_candidate_count": len(ranked), "road_match_status": "no_candidate"}
            if not ranked:
                continue
            score, metres, similarity, idx, road_id = ranked[0]
            record.update(
                road_name_source="on_street" if normalize_name(row.on_street_name) else "fallback" if names else "none",
                road_query_names=" | ".join(names) if names else None,
                road_best_candidate_name=self.roads.Roadway_Name.iat[idx],
                road_best_candidate_OBJECTID=road_id, road_best_candidate_distance_m=metres,
                road_best_candidate_name_similarity=similarity, road_best_candidate_score=score,
            )
            margin = np.nan
            if len(ranked) > 1:
                margin = score - ranked[1][0]
                record.update(road_runner_up_OBJECTID=ranked[1][4], road_runner_up_score=ranked[1][0],
                              road_score_margin=margin)
            if names:
                if similarity < cfg.road_min_name_similarity or score < cfg.road_min_score:
                    status = "low_confidence"
                elif len(ranked) > 1 and margin < cfg.road_min_score_margin:
                    status = "ambiguous"
                else:
                    status = "matched_name_distance"
            elif metres > cfg.road_nameless_max_distance_m:
                status = "low_confidence"
            elif len(ranked) > 1 and ranked[1][1] - metres < cfg.road_nameless_min_gap_m:
                status = "ambiguous"
            else:
                status = "matched_distance_only"
            record["road_match_status"] = status
            if status.startswith("matched"):
                chosen.at[row_index] = idx
                record.update(road_distance_m=metres, road_name_similarity=similarity, road_combined_score=score)
        types = {
            "road_match_status": "str", "road_candidate_count": "int64",
            "road_name_source": "str", "road_query_names": "str", "road_best_candidate_name": "str",
            **dict.fromkeys(("road_distance_m", "road_name_similarity", "road_combined_score", "road_score_margin",
                            "road_best_candidate_distance_m", "road_best_candidate_name_similarity",
                            "road_best_candidate_score", "road_runner_up_score"), "float64"),
            "road_best_candidate_OBJECTID": "Int64", "road_runner_up_OBJECTID": "Int64",
        }
        result = pd.DataFrame.from_dict(records, orient="index").reindex(index=crashes.index, columns=types)
        result = result.fillna({"road_match_status": "invalid_coordinates", "road_candidate_count": 0}).astype(types)
        attributes = self.roads.drop(columns=["geometry", "_geometry_key", "_name"])
        attributes = attributes.rename(columns={"_equivalent_ids": "equivalent_OBJECTIDs"}).add_prefix("road_")
        # Reindex on the chosen segment position, then restore crash row identity.
        attributes = attributes.reindex(chosen.to_numpy(dtype=float, na_value=np.nan))
        attributes.index = result.index
        result = pd.concat([result, attributes], axis=1)
        result["road_OBJECTID"] = result.road_OBJECTID.astype("Int64")
        return result
