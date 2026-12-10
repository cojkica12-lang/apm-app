from __future__ import annotations

import base64
import io
import math
from typing import Any

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, maximum_filter, minimum_filter

from app.models import ReliefAnomaly, TerrainAnalyzeRequest, TerrainAnalyzeResult
from app.services.data_sources import fetch_dem_grid


def _colormap_diverging(norm: np.ndarray, alpha: int = 195) -> np.ndarray:
    """Blue (negative ditch) -> Transparent/Neutral -> Amber/Red (positive mound)."""
    rows, cols = norm.shape
    rgba = np.zeros((rows, cols, 4), dtype=np.uint8)
    # norm in [-1, 1]
    pos = np.clip(norm, 0.0, 1.0)
    neg = np.clip(-norm, 0.0, 1.0)

    rgba[:, :, 0] = np.clip(255 * pos + 40 * neg, 0, 255).astype(np.uint8)
    rgba[:, :, 1] = np.clip(165 * pos + 130 * neg, 0, 255).astype(np.uint8)
    rgba[:, :, 2] = np.clip(30 * pos + 255 * neg, 0, 255).astype(np.uint8)
    mag = np.maximum(pos, neg)
    rgba[:, :, 3] = np.where(mag < 0.12, 0, np.clip(mag * alpha + 35, 0, 235)).astype(np.uint8)
    return rgba


def _colormap_slope(slope_deg: np.ndarray) -> np.ndarray:
    norm = np.clip(slope_deg / 30.0, 0.0, 1.0)
    rows, cols = norm.shape
    rgba = np.zeros((rows, cols, 4), dtype=np.uint8)
    rgba[:, :, 0] = np.clip(34 + 220 * norm, 0, 255).astype(np.uint8)
    rgba[:, :, 1] = np.clip(197 - 140 * norm, 0, 255).astype(np.uint8)
    rgba[:, :, 2] = np.clip(94 - 60 * norm, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = 175
    return rgba


def analyze_terrain(req: TerrainAnalyzeRequest) -> TerrainAnalyzeResult:
    dem = fetch_dem_grid(
        bbox=req.bbox,
        use_live_dem=req.use_live_dem,
        dem_id=req.dem_id,
        crs_override=req.crs_override,
        max_dim=240,
    )
    elev = dem.elevation
    rows, cols = elev.shape
    px_m = dem.pixel_size_m

    dy, dx = np.gradient(elev, px_m, px_m)
    slope_rad = np.arctan(np.hypot(dx, dy))
    slope_deg = np.degrees(slope_rad)

    # Local Relief Model (LRM) & TPI
    smooth_lrm = gaussian_filter(elev, sigma=req.lrm_sigma_px)
    lrm = elev - smooth_lrm
    tpi = elev - gaussian_filter(elev, sigma=max(4.0, req.lrm_sigma_px * 2.2))

    # Render requested layer
    if req.layer == "hillshade":
        az_rad = math.radians(360.0 - req.azimuth_deg + 90.0)
        alt_rad = math.radians(req.altitude_deg)
        aspect_rad = np.arctan2(-dx, dy)
        shaded = (
            math.sin(alt_rad) * np.cos(slope_rad)
            + math.cos(alt_rad) * np.sin(slope_rad) * np.cos(az_rad - aspect_rad)
        )
        shade_u8 = np.clip((shaded + 1.0) * 0.5 * 255.0, 0, 255).astype(np.uint8)
        rgba = np.zeros((rows, cols, 4), dtype=np.uint8)
        rgba[:, :, 0] = shade_u8
        rgba[:, :, 1] = shade_u8
        rgba[:, :, 2] = shade_u8
        rgba[:, :, 3] = 195
        min_v, max_v, unit = float(elev.min()), float(elev.max()), "m"
    elif req.layer == "slope":
        rgba = _colormap_slope(slope_deg)
        min_v, max_v, unit = float(slope_deg.min()), float(slope_deg.max()), "deg"
    elif req.layer == "tpi":
        scale = max(1.0, float(np.percentile(np.abs(tpi), 98)))
        rgba = _colormap_diverging(tpi / scale)
        min_v, max_v, unit = float(tpi.min()), float(tpi.max()), "m"
    else:  # "lrm"
        scale = max(0.5, float(np.percentile(np.abs(lrm), 98)))
        rgba = _colormap_diverging(lrm / scale)
        min_v, max_v, unit = float(lrm.min()), float(lrm.max()), "m"

    img = Image.fromarray(rgba, mode="RGBA")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    # Detect micro-relief anomalies via local extrema on LRM z-scores
    lrm_std = float(lrm.std()) or 1.0
    lrm_z = (lrm - float(lrm.mean())) / lrm_std

    pos_peaks = (lrm_z >= req.anomaly_z_threshold) & (lrm == maximum_filter(lrm, size=9))
    neg_pits = (lrm_z <= -req.anomaly_z_threshold) & (lrm == minimum_filter(lrm, size=9))

    candidates: list[tuple[float, int, int, str]] = []
    for r, c in zip(*np.where(pos_peaks)):
        if 2 <= r < rows - 2 and 2 <= c < cols - 2:
            candidates.append((abs(float(lrm_z[r, c])), int(r), int(c), "positive_mound"))
    for r, c in zip(*np.where(neg_pits)):
        if 2 <= r < rows - 2 and 2 <= c < cols - 2:
            candidates.append((abs(float(lrm_z[r, c])), int(r), int(c), "negative_ditch"))

    candidates.sort(key=lambda item: item[0], reverse=True)
    anomalies: list[ReliefAnomaly] = []
    anomaly_features: list[dict[str, Any]] = []

    for idx, (z_abs, r, c, kind) in enumerate(candidates[:20], start=1):
        lat = req.bbox.north - (r / max(1, rows - 1)) * (req.bbox.north - req.bbox.south)
        lon = req.bbox.west + (c / max(1, cols - 1)) * (req.bbox.east - req.bbox.west)
        z_signed = float(lrm_z[r, c])
        delta_m = float(lrm[r, c])
        anomalies.append(
            ReliefAnomaly(
                anomaly_id=idx,
                lat=round(lat, 6),
                lon=round(lon, 6),
                kind=kind,  # type: ignore[arg-type]
                relief_delta_m=round(delta_m, 2),
                z_score=round(z_signed, 2),
                elevation_m=round(float(elev[r, c]), 1),
                slope_deg=round(float(slope_deg[r, c]), 1),
            )
        )
        anomaly_features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                "properties": {
                    "anomaly_id": idx,
                    "kind": kind,
                    "relief_delta_m": round(delta_m, 2),
                    "z_score": round(z_signed, 2),
                    "elevation_m": round(float(elev[r, c]), 1),
                },
            }
        )

    return TerrainAnalyzeResult(
        layer=req.layer,
        dem_source=dem.source,
        bbox=req.bbox,
        image_coordinates=req.bbox.as_maplibre_coords(),
        raster_data_url=data_url,
        min_value=round(min_v, 2),
        max_value=round(max_v, 2),
        unit=unit,
        anomalies=anomalies,
        anomalies_geojson={"type": "FeatureCollection", "features": anomaly_features},
        warnings=dem.warnings,
    )
