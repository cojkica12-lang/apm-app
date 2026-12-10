from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.spatial import Delaunay

from app.models import PotentialZone, SiteRecord, TriangulationRequest, TriangulationResult
from app.services.apm_engine import ANALYSIS_STORE
from app.services.crs import select_metric_crs
from app.services.data_sources import deduplicate_sites


def _sample_apm_mean(analysis_id: str | None, lat: float, lon: float, radius_px: int = 3) -> float:
    if not analysis_id or analysis_id not in ANALYSIS_STORE:
        return 50.0
    session = ANALYSIS_STORE[analysis_id]
    bbox = session["bbox"]
    if not (bbox.south <= lat <= bbox.north and bbox.west <= lon <= bbox.east):
        return 50.0
    score_grid = session["combined_score"]
    rows, cols = score_grid.shape
    c = min(cols - 1, max(0, int((lon - bbox.west) / (bbox.east - bbox.west) * (cols - 1))))
    r = min(rows - 1, max(0, int((bbox.north - lat) / (bbox.north - bbox.south) * (rows - 1))))
    r0, r1 = max(0, r - radius_px), min(rows, r + radius_px + 1)
    c0, c1 = max(0, c - radius_px), min(cols, c + radius_px + 1)
    return float(score_grid[r0:r1, c0:c1].mean())


def _triangle_circumcenter(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
) -> tuple[float, float, float] | None:
    ax, ay = p0
    bx, by = p1
    cx, cy = p2
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-6:
        return None
    ux = (
        (ax * ax + ay * ay) * (by - cy)
        + (bx * bx + by * by) * (cy - ay)
        + (cx * cx + cy * cy) * (ay - by)
    ) / d
    uy = (
        (ax * ax + ay * ay) * (cx - bx)
        + (bx * bx + by * by) * (ax - cx)
        + (cx * cx + cy * cy) * (bx - ax)
    ) / d
    radius = math.hypot(ux - ax, uy - ay)
    return ux, uy, radius


def run_site_triangulation(req: TriangulationRequest) -> TriangulationResult:
    warnings: list[str] = []
    deduped, _ = deduplicate_sites(req.sites)

    if req.epoch_filter and req.epoch_filter.lower() != "all":
        filtered = [s for s in deduped if s.epoch.lower() == req.epoch_filter.lower()]
    else:
        filtered = deduped

    # Keep sites inside or close to the AOI (0.05 deg pad for edge triangles)
    pad = 0.05
    local_sites = [
        s
        for s in filtered
        if (req.bbox.south - pad <= s.lat <= req.bbox.north + pad)
        and (req.bbox.west - pad <= s.lon <= req.bbox.east + pad)
    ]

    empty_fc = {"type": "FeatureCollection", "features": []}
    if len(local_sites) < 3:
        warnings.append(
            f"Need at least 3 sites for Delaunay triangulation (found {len(local_sites)}). Upload sites or load a sample preset."
        )
        return TriangulationResult(
            site_count=len(local_sites),
            triangle_count=0,
            edge_count=0,
            network_geojson=empty_fc,
            zones_geojson=empty_fc,
            potential_zones=[],
            warnings=warnings,
        )

    _, to_metric, to_wgs84 = select_metric_crs(req.bbox, req.crs_override)
    pts_metric = np.array([to_metric.transform(s.lon, s.lat) for s in local_sites], dtype=np.float64)

    try:
        tri = Delaunay(pts_metric)
    except Exception as exc:
        warnings.append(f"Triangulation failed (sites may be collinear): {exc}")
        return TriangulationResult(
            site_count=len(local_sites),
            triangle_count=0,
            edge_count=0,
            network_geojson=empty_fc,
            zones_geojson=empty_fc,
            potential_zones=[],
            warnings=warnings,
        )

    edge_set: set[tuple[int, int]] = set()
    edge_features: list[dict[str, Any]] = []
    candidate_zones: list[tuple[float, PotentialZone]] = []

    for simplex in tri.simplices:
        i0, i1, i2 = int(simplex[0]), int(simplex[1]), int(simplex[2])
        for a, b in ((i0, i1), (i1, i2), (i2, i0)):
            key = (min(a, b), max(a, b))
            if key not in edge_set:
                edge_set.add(key)
                sa, sb = local_sites[key[0]], local_sites[key[1]]
                length_m = float(np.hypot(*(pts_metric[key[0]] - pts_metric[key[1]])))
                edge_features.append(
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[sa.lon, sa.lat], [sb.lon, sb.lat]],
                        },
                        "properties": {
                            "from": sa.name,
                            "to": sb.name,
                            "length_m": round(length_m, 1),
                        },
                    }
                )

        p0 = (float(pts_metric[i0, 0]), float(pts_metric[i0, 1]))
        p1 = (float(pts_metric[i1, 0]), float(pts_metric[i1, 1]))
        p2 = (float(pts_metric[i2, 0]), float(pts_metric[i2, 1]))

        e01 = math.hypot(p0[0] - p1[0], p0[1] - p1[1])
        e12 = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
        e20 = math.hypot(p2[0] - p0[0], p2[1] - p0[1])
        mean_edge_m = (e01 + e12 + e20) / 3.0

        circ = _triangle_circumcenter(p0, p1, p2)
        if circ is None:
            continue
        ux, uy, circumradius_m = circ

        # Blend centroid & circumcenter when triangle is obtuse so zone stays inside hull
        cx = (p0[0] + p1[0] + p2[0]) / 3.0
        cy = (p0[1] + p1[1] + p2[1]) / 3.0
        zx, zy = (0.55 * cx + 0.45 * ux, 0.55 * cy + 0.45 * uy)
        z_lon, z_lat = to_wgs84.transform(zx, zy)

        if not (req.bbox.south <= z_lat <= req.bbox.north and req.bbox.west <= z_lon <= req.bbox.east):
            continue

        apm_score = _sample_apm_mean(req.analysis_id, float(z_lat), float(z_lon))
        # Sweet-spot network gap: ~600m..4500m circumradius combined with high APM suitability
        gap_factor = math.exp(-((max(0.0, circumradius_m - 1200.0)) / 3800.0) ** 1.4)
        if circumradius_m < 350.0:
            gap_factor *= 0.5
        priority_score = 0.65 * apm_score + 0.35 * (gap_factor * 100.0)

        zone = PotentialZone(
            zone_id=0,
            lat=round(float(z_lat), 6),
            lon=round(float(z_lon), 6),
            circumradius_m=round(circumradius_m, 1),
            mean_edge_m=round(mean_edge_m, 1),
            apm_mean_score=round(apm_score, 1),
            priority_score=round(priority_score, 1),
            connecting_sites=[
                local_sites[i0].name,
                local_sites[i1].name,
                local_sites[i2].name,
            ],
        )
        candidate_zones.append((priority_score, zone))

    candidate_zones.sort(key=lambda item: item[0], reverse=True)
    ranked_zones: list[PotentialZone] = []
    zone_features: list[dict[str, Any]] = []

    for idx, (_, zone) in enumerate(candidate_zones[:15], start=1):
        updated = zone.model_copy(update={"zone_id": idx})
        ranked_zones.append(updated)
        zone_features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [updated.lon, updated.lat]},
                "properties": {
                    "zone_id": idx,
                    "priority_score": updated.priority_score,
                    "apm_mean_score": updated.apm_mean_score,
                    "circumradius_m": updated.circumradius_m,
                    "connecting_sites": ", ".join(updated.connecting_sites),
                },
            }
        )

    return TriangulationResult(
        site_count=len(local_sites),
        triangle_count=int(len(tri.simplices)),
        edge_count=len(edge_set),
        network_geojson={"type": "FeatureCollection", "features": edge_features},
        zones_geojson={"type": "FeatureCollection", "features": zone_features},
        potential_zones=ranked_zones,
        warnings=warnings,
    )
