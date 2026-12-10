from __future__ import annotations

import base64
import io
import math
import uuid
from collections import OrderedDict
from typing import Any

import numpy as np
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import from_bounds
from scipy.ndimage import distance_transform_edt, gaussian_filter, label
from shapely.geometry import shape

from app.models import (
    APMResult,
    APMRunRequest,
    HighPotentialCluster,
    InspectPointResponse,
    SiteRecord,
    TierStat,
)
from app.services.crs import select_metric_crs
from app.services.data_sources import deduplicate_sites, fetch_dem_grid, fetch_osm_context
from app.services.serbia_heritage import query_serbia_heritage_in_bbox

# Keep most recent 12 analyses in memory for click-to-inspect and triangulation
ANALYSIS_STORE: OrderedDict[str, dict[str, Any]] = OrderedDict()
MAX_STORED_ANALYSES = 12

TIER_SPECS = [
    ("Class 1 (Very Low)", 1.0, (0.0, 30.0), (100, 116, 139, 95), "#64748b"),
    ("Class 2 (Low)", 2.0, (30.0, 45.0), (59, 130, 246, 130), "#3b82f6"),
    ("Class 3 (Moderate)", 3.0, (45.0, 60.0), (34, 197, 94, 150), "#22c55e"),
    ("Class 4 (High)", 4.0, (60.0, 72.0), (250, 204, 21, 185), "#facc15"),
    ("Class 4.5 (Very High)", 4.5, (72.0, 84.0), (249, 115, 22, 205), "#f97316"),
    ("Class 5 (Prime)", 5.0, (84.0, 101.0), (239, 68, 68, 225), "#ef4444"),
]


def _save_analysis(analysis_id: str, payload: dict[str, Any]) -> None:
    ANALYSIS_STORE[analysis_id] = payload
    ANALYSIS_STORE.move_to_end(analysis_id)
    while len(ANALYSIS_STORE) > MAX_STORED_ANALYSES:
        ANALYSIS_STORE.popitem(last=False)


def _aspect_to_cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    idx = int((deg + 22.5) // 45.0) % 8
    return dirs[idx]


def _rasterize_geojson(
    fc: dict[str, Any],
    bbox_tuple: tuple[float, float, float, float],
    rows: int,
    cols: int,
) -> np.ndarray:
    features = fc.get("features") or []
    shapes: list[tuple[Any, int]] = []
    west, south, east, north = bbox_tuple
    transform = from_bounds(west, south, east, north, cols, rows)

    for feat in features:
        geom = feat.get("geometry")
        if not geom:
            continue
        try:
            shp = shape(geom)
            if not shp.is_empty:
                shapes.append((shp, 1))
        except Exception:
            continue

    if not shapes:
        return np.zeros((rows, cols), dtype=bool)

    burned = rasterize(
        shapes=shapes,
        out_shape=(rows, cols),
        transform=transform,
        fill=0,
        all_touched=True,
        dtype="uint8",
    )
    return burned > 0


def _rasterize_sites(
    sites: list[SiteRecord],
    bbox_tuple: tuple[float, float, float, float],
    rows: int,
    cols: int,
) -> np.ndarray:
    west, south, east, north = bbox_tuple
    mask = np.zeros((rows, cols), dtype=bool)
    for site in sites:
        if south <= site.lat <= north and west <= site.lon <= east:
            c = min(cols - 1, max(0, int((site.lon - west) / (east - west) * cols)))
            r = min(rows - 1, max(0, int((north - site.lat) / (north - south) * rows)))
            mask[r, c] = True
    return mask


def run_apm_analysis(req: APMRunRequest) -> APMResult:
    warnings: list[str] = []
    crs_label, _, _ = select_metric_crs(req.bbox, req.crs_override)

    dem = fetch_dem_grid(
        bbox=req.bbox,
        use_live_dem=req.use_live_dem,
        dem_id=req.dem_id,
        crs_override=req.crs_override,
        max_dim=220,
    )
    warnings.extend(dem.warnings)

    water_fc, builtup_fc, osm_sites, osm_warnings = fetch_osm_context(
        bbox=req.bbox,
        use_osm_overpass=req.use_osm_overpass,
    )
    warnings.extend(osm_warnings)

    register_sites: list[SiteRecord] = []
    if req.include_serbia_register:
        reg_sites, _, reg_warnings = query_serbia_heritage_in_bbox(
            bbox=req.bbox,
            archaeological_only=req.serbia_archaeological_only,
        )
        register_sites = reg_sites
        warnings.extend(reg_warnings)

    all_sites, _ = deduplicate_sites([*req.sites, *register_sites, *osm_sites])
    elev = dem.elevation
    rows, cols = elev.shape
    px_m = dem.pixel_size_m
    bbox_tuple = (req.bbox.west, req.bbox.south, req.bbox.east, req.bbox.north)

    # 1. Slope & Aspect (degrees)
    dy, dx = np.gradient(elev, px_m, px_m)
    slope_rad = np.arctan(np.hypot(dx, dy))
    slope_deg = np.degrees(slope_rad)

    # Aspect in clockwise degrees from North (0 = N, 90 = E, 180 = S, 270 = W)
    # Note: dy is positive southward in north-up array
    aspect_rad = np.arctan2(dx, -dy)
    aspect_deg = (np.degrees(aspect_rad) + 360.0) % 360.0

    # 2. Topographic Position Index (TPI) relative to ~400m neighborhood
    sigma_px = max(2.0, min(25.0, 400.0 / px_m))
    smooth_elev = gaussian_filter(elev, sigma=sigma_px)
    tpi_m = elev - smooth_elev

    # 3. Distance to Water (meters)
    water_mask = _rasterize_geojson(water_fc, bbox_tuple, rows, cols)
    if water_mask.any():
        water_dist_m = distance_transform_edt(~water_mask) * px_m
    else:
        # Fallback: infer valley bottoms from negative TPI if no OSM waterways mapped
        inferred_valleys = tpi_m < np.percentile(tpi_m, 12)
        water_dist_m = distance_transform_edt(~inferred_valleys) * px_m
        warnings.append(
            "No hydrography polygons/lines found in AOI; water proximity estimated from topographic valleys."
        )

    # 4. Built-up exclusion mask
    builtup_mask = _rasterize_geojson(builtup_fc, bbox_tuple, rows, cols)
    masked_builtup_percent = float(builtup_mask.mean() * 100.0)

    # 5. Known sites corridor distance
    site_mask = _rasterize_sites(all_sites, bbox_tuple, rows, cols)
    has_sites = bool(site_mask.any())
    if has_sites:
        site_dist_m = distance_transform_edt(~site_mask) * px_m
    else:
        site_dist_m = None

    # ---- Normalize each environmental factor to [0, 1] ----
    # Water proximity: optimal river terraces ~ 40m to ideal_water_dist_m * 1.4
    ideal_w = req.ideal_water_dist_m
    water_score = np.exp(-((np.maximum(0.0, water_dist_m - 40.0)) / max(80.0, ideal_w * 1.6)) ** 1.6)
    # Slight penalty right inside active water channel (< 20m)
    water_score = np.where(water_dist_m < 20.0, water_score * 0.6, water_score)

    # Slope: flat-to-gentle (< 6 deg) ideal; steep (> max_slope_deg) approaches 0
    max_s = req.max_slope_deg
    slope_score = np.clip(1.0 - (np.maximum(0.0, slope_deg - 4.0) / max(4.0, max_s - 4.0)) ** 1.35, 0.0, 1.0)

    # TPI (Terrace / Prominence): mild ridges/terraces (+0.5m .. +12m) favored over deep wet basins
    tpi_score = np.exp(-((tpi_m - 3.0) / 11.0) ** 2)
    tpi_score = np.clip(0.25 + 0.75 * tpi_score, 0.0, 1.0)

    # Aspect: South (180 deg) favored, flat slopes (< 1.5 deg) get high neutral score (0.85)
    south_alignment = 0.5 * (1.0 - np.cos(np.radians(aspect_deg)))  # 0 at N, 1 at S
    aspect_score = np.where(slope_deg < 1.5, 0.85, 0.30 + 0.70 * south_alignment)

    # Site corridor: favors 200m..2500m settlement landscape bands when sites exist
    if site_dist_m is not None:
        corridor_score = np.exp(-((np.maximum(0.0, site_dist_m - 350.0)) / 2200.0) ** 1.5)
    else:
        corridor_score = np.full((rows, cols), 0.55, dtype=np.float32)

    # Weighted sum
    w = req.weights
    w_sum = w.water_proximity + w.slope + w.topographic_prominence + w.aspect + w.site_corridor
    if w_sum <= 1e-6:
        w_sum = 1.0

    raw_linear = (
        w.water_proximity * water_score
        + w.slope * slope_score
        + w.topographic_prominence * tpi_score
        + w.aspect * aspect_score
        + w.site_corridor * corridor_score
    ) / w_sum

    # Multi-factor alignment gate (geometric mean of primary terrain & water factors)
    eps = 1e-4
    alignment_gate = np.cbrt(
        np.clip(water_score, eps, 1.0)
        * np.clip(slope_score, eps, 1.0)
        * np.clip(tpi_score, eps, 1.0)
    )
    combined_score = np.clip((0.62 * raw_linear + 0.38 * alignment_gate) * 100.0, 0.0, 100.0)

    if req.mask_builtup and builtup_mask.any():
        combined_score = np.where(builtup_mask, 0.0, combined_score)

    # Classify into discrete APM tiers
    tier_grid = np.ones((rows, cols), dtype=np.float32)
    rgba = np.zeros((rows, cols, 4), dtype=np.uint8)
    tier_stats: list[TierStat] = []

    pixel_area_ha = (px_m * px_m) / 10_000.0
    total_pixels = rows * cols
    total_area_ha = total_pixels * pixel_area_ha

    for label_str, tier_val, (lo, hi), rgba_color, hex_color in TIER_SPECS:
        mask = (combined_score >= lo) & (combined_score < hi)
        if tier_val == 1.0:
            # Include 0..30 (and masked pixels) in Class 1 stats, but keep masked transparent
            mask = combined_score < hi
        tier_grid[mask] = tier_val

        count = int(mask.sum())
        area_ha = count * pixel_area_ha
        pct = (count / total_pixels) * 100.0
        tier_stats.append(
            TierStat(
                tier=label_str,
                tier_value=tier_val,
                pixel_count=count,
                area_ha=round(area_ha, 2),
                percent=round(pct, 2),
                color_hex=hex_color,
            )
        )

        if tier_val >= req.min_display_tier:
            draw_mask = mask & (~(builtup_mask & req.mask_builtup))
            rgba[draw_mask] = rgba_color

    # Render PNG data URL
    img = Image.fromarray(rgba, mode="RGBA")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    # High potential (>= 4.0) summary & connected clusters
    high_mask = (tier_grid >= 4.0) & (~(builtup_mask & req.mask_builtup))
    high_count = int(high_mask.sum())
    high_area_ha = high_count * pixel_area_ha
    high_pct = (high_count / total_pixels) * 100.0

    labeled, num_features = label(high_mask)
    clusters: list[HighPotentialCluster] = []
    cluster_features: list[dict[str, Any]] = []

    west, south, east, north = bbox_tuple
    raw_clusters: list[tuple[float, int, np.ndarray]] = []
    for cid in range(1, num_features + 1):
        cmask = labeled == cid
        c_pixels = int(cmask.sum())
        if c_pixels < 6:
            continue
        peak = float(combined_score[cmask].max())
        raw_clusters.append((peak * math.log1p(c_pixels), cid, cmask))

    raw_clusters.sort(key=lambda item: item[0], reverse=True)
    for rank_idx, (_, cid, cmask) in enumerate(raw_clusters[:12], start=1):
        rr, cc = np.where(cmask)
        mean_r = float(rr.mean())
        mean_c = float(cc.mean())
        lat = north - (mean_r / max(1, rows - 1)) * (north - south)
        lon = west + (mean_c / max(1, cols - 1)) * (east - west)

        peak_score = float(combined_score[cmask].max())
        mean_score = float(combined_score[cmask].mean())
        tier_val = 5.0 if peak_score >= 84.0 else (4.5 if peak_score >= 72.0 else 4.0)
        area_ha = float(cmask.sum() * pixel_area_ha)
        mean_elev = float(elev[cmask].mean())
        mean_slope = float(slope_deg[cmask].mean())
        mean_wdist = float(water_dist_m[cmask].mean())

        clusters.append(
            HighPotentialCluster(
                cluster_id=rank_idx,
                lat=round(lat, 6),
                lon=round(lon, 6),
                peak_score=round(peak_score, 1),
                mean_score=round(mean_score, 1),
                tier=tier_val,
                area_ha=round(area_ha, 2),
                mean_elevation_m=round(mean_elev, 1),
                mean_slope_deg=round(mean_slope, 1),
                mean_water_dist_m=round(mean_wdist, 1),
            )
        )
        cluster_features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                "properties": {
                    "cluster_id": rank_idx,
                    "peak_score": round(peak_score, 1),
                    "mean_score": round(mean_score, 1),
                    "tier": tier_val,
                    "area_ha": round(area_ha, 2),
                },
            }
        )

    analysis_id = uuid.uuid4().hex[:12]
    _save_analysis(
        analysis_id,
        {
            "bbox": req.bbox,
            "elev": elev,
            "slope_deg": slope_deg,
            "aspect_deg": aspect_deg,
            "tpi_m": tpi_m,
            "water_dist_m": water_dist_m,
            "builtup_mask": builtup_mask & req.mask_builtup,
            "combined_score": combined_score,
            "tier_grid": tier_grid,
            "water_score": water_score,
            "slope_score": slope_score,
            "tpi_score": tpi_score,
            "aspect_score": aspect_score,
            "corridor_score": corridor_score,
        },
    )

    return APMResult(
        analysis_id=analysis_id,
        crs=crs_label,
        bbox=req.bbox,
        image_coordinates=req.bbox.as_maplibre_coords(),
        raster_data_url=data_url,
        dem_source=dem.source,
        grid_shape=[rows, cols],
        pixel_size_m=round(px_m, 2),
        total_area_ha=round(total_area_ha, 2),
        high_potential_area_ha=round(high_area_ha, 2),
        high_potential_percent=round(high_pct, 2),
        masked_builtup_percent=round(masked_builtup_percent, 2),
        tier_stats=tier_stats,
        clusters=clusters,
        clusters_geojson={"type": "FeatureCollection", "features": cluster_features},
        water_geojson=water_fc,
        builtup_geojson=builtup_fc,
        osm_sites=osm_sites,
        register_sites=register_sites,
        warnings=warnings,
    )


def inspect_analysis_point(analysis_id: str, lat: float, lon: float) -> InspectPointResponse | None:
    session = ANALYSIS_STORE.get(analysis_id)
    if not session:
        return None
    bbox = session["bbox"]
    if not (bbox.south <= lat <= bbox.north and bbox.west <= lon <= bbox.east):
        return InspectPointResponse(lat=lat, lon=lon, in_bounds=False)

    elev = session["elev"]
    rows, cols = elev.shape
    c = min(cols - 1, max(0, int((lon - bbox.west) / (bbox.east - bbox.west) * (cols - 1))))
    r = min(rows - 1, max(0, int((bbox.north - lat) / (bbox.north - bbox.south) * (rows - 1))))

    aspect_deg = float(session["aspect_deg"][r, c])
    return InspectPointResponse(
        lat=round(lat, 6),
        lon=round(lon, 6),
        in_bounds=True,
        elevation_m=round(float(elev[r, c]), 1),
        slope_deg=round(float(session["slope_deg"][r, c]), 1),
        aspect_deg=round(aspect_deg, 1),
        aspect_cardinal=_aspect_to_cardinal(aspect_deg),
        tpi_m=round(float(session["tpi_m"][r, c]), 1),
        water_distance_m=round(float(session["water_dist_m"][r, c]), 1),
        is_builtup_masked=bool(session["builtup_mask"][r, c]),
        apm_score=round(float(session["combined_score"][r, c]), 1),
        apm_tier=float(session["tier_grid"][r, c]),
        factor_breakdown={
            "water": round(float(session["water_score"][r, c]) * 100.0, 1),
            "slope": round(float(session["slope_score"][r, c]) * 100.0, 1),
            "prominence": round(float(session["tpi_score"][r, c]) * 100.0, 1),
            "aspect": round(float(session["aspect_score"][r, c]) * 100.0, 1),
            "corridor": round(float(session["corridor_score"][r, c]) * 100.0, 1),
        },
    )
