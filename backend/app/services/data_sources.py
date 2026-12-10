from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image
import rasterio
from rasterio.warp import Resampling, reproject
from rasterio.transform import from_bounds
from shapely.geometry import LineString, MultiPoint, Point, Polygon, mapping, shape

from app.models import BoundingBox, SiteRecord
from app.services.crs import select_metric_crs

CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
OVERPASS_URLS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]
OSM_HEADERS = {"User-Agent": "APMSpatialWorkbench/1.0 (spatial-research)"}

# In-memory registry of uploaded GeoTIFF DEMs (path + metadata)
UPLOADED_DEMS: dict[str, dict[str, Any]] = {}


@dataclass
class DEMGrid:
    elevation: np.ndarray  # shape (rows, cols), float32, north-up (row 0 = north)
    bbox: BoundingBox
    pixel_size_m: float
    source: str
    warnings: list[str]


def _lon_to_tile_x(lon: float, z: int) -> int:
    return int(math.floor((lon + 180.0) / 360.0 * (2**z)))


def _lat_to_tile_y(lat: float, z: int) -> int:
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    return int(
        math.floor(
            (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi)
            / 2.0
            * (2**z)
        )
    )


def _tile_x_to_lon(x: int, z: int) -> float:
    return x / (2**z) * 360.0 - 180.0


def _tile_y_to_lat(y: int, z: int) -> float:
    n = math.pi - 2.0 * math.pi * y / (2**z)
    return math.degrees(math.atan(math.sinh(n)))


def _choose_terrarium_zoom(bbox: BoundingBox, max_tiles: int = 16) -> int:
    for z in (13, 12, 11, 10):
        x0 = _lon_to_tile_x(bbox.west, z)
        x1 = _lon_to_tile_x(bbox.east, z)
        y0 = _lat_to_tile_y(bbox.north, z)
        y1 = _lat_to_tile_y(bbox.south, z)
        count = (x1 - x0 + 1) * (y1 - y0 + 1)
        if count <= max_tiles:
            return z
    return 10


def compute_grid_dimensions(
    bbox: BoundingBox,
    crs_override: str | None = None,
    max_dim: int = 220,
) -> tuple[int, int, float]:
    """Return (rows, cols, pixel_size_m) balanced for fast responsive computation."""
    _, to_metric, _ = select_metric_crs(bbox, crs_override)
    x_min, y_min = to_metric.transform(bbox.west, bbox.south)
    x_max, y_max = to_metric.transform(bbox.east, bbox.north)
    width_m = max(100.0, abs(x_max - x_min))
    height_m = max(100.0, abs(y_max - y_min))

    if width_m >= height_m:
        cols = max_dim
        rows = max(48, int(round(max_dim * (height_m / width_m))))
    else:
        rows = max_dim
        cols = max(48, int(round(max_dim * (width_m / height_m))))

    pixel_size_m = float((width_m / cols + height_m / rows) / 2.0)
    return rows, cols, pixel_size_m


def _generate_synthetic_dem(rows: int, cols: int, bbox: BoundingBox) -> np.ndarray:
    """Deterministic fallback DEM representing river terraces and gentle hills."""
    y_idx = np.linspace(-1.0, 1.0, rows)[:, None]
    x_idx = np.linspace(-1.0, 1.0, cols)[None, :]
    seed_val = int(abs(bbox.center[0] * 1000 + bbox.center[1] * 100)) % 100
    phase = seed_val * 0.1
    valley = 45.0 * (y_idx**2)
    ridge = 28.0 * np.sin(2.4 * x_idx + phase) * np.cos(1.8 * y_idx)
    terrace = 12.0 * np.tanh(3.0 * (y_idx - 0.15 * np.sin(3.0 * x_idx)))
    micro = 2.5 * np.sin(14.0 * x_idx) * np.cos(14.0 * y_idx)
    elev = 110.0 + valley + ridge + terrace + micro
    return elev.astype(np.float32)


def register_uploaded_dem(filename: str, content: bytes) -> dict[str, Any]:
    """Validate and store an uploaded GeoTIFF DEM."""
    dem_id = str(uuid.uuid4())[:12]
    dem_dir = CACHE_DIR / "uploaded_dems"
    dem_dir.mkdir(parents=True, exist_ok=True)
    file_path = dem_dir / f"{dem_id}_{Path(filename).name}"
    file_path.write_bytes(content)

    with rasterio.open(file_path) as src:
        bounds = src.bounds
        crs_str = src.crs.to_string() if src.crs else "EPSG:4326"
        shape_info = [src.height, src.width]
        band1 = src.read(1, masked=True)
        min_elev = float(band1.min()) if band1.count() > 0 else 0.0
        max_elev = float(band1.max()) if band1.count() > 0 else 0.0

        # Transform bounds to WGS84 for map zoom helper
        if src.crs and str(src.crs) != "EPSG:4326":
            from pyproj import Transformer
            tf = Transformer.from_crs(src.crs, "EPSG:4326", always_xy=True)
            west, south = tf.transform(bounds.left, bounds.bottom)
            east, north = tf.transform(bounds.right, bounds.top)
        else:
            west, south, east, north = bounds.left, bounds.bottom, bounds.right, bounds.top

    meta = {
        "dem_id": dem_id,
        "filename": Path(filename).name,
        "path": str(file_path),
        "crs": crs_str,
        "shape": shape_info,
        "elevation_min_m": round(min_elev, 2),
        "elevation_max_m": round(max_elev, 2),
        "bbox": {
            "south": round(float(south), 6),
            "west": round(float(west), 6),
            "north": round(float(north), 6),
            "east": round(float(east), 6),
        },
    }
    UPLOADED_DEMS[dem_id] = meta
    return meta


def _load_uploaded_dem_grid(
    dem_id: str,
    bbox: BoundingBox,
    rows: int,
    cols: int,
) -> np.ndarray | None:
    meta = UPLOADED_DEMS.get(dem_id)
    if not meta:
        return None
    file_path = Path(meta["path"])
    if not file_path.exists():
        return None

    with rasterio.open(file_path) as src:
        dst = np.empty((rows, cols), dtype=np.float32)
        dst_transform = from_bounds(bbox.west, bbox.south, bbox.east, bbox.north, cols, rows)
        src_crs = src.crs if src.crs else "EPSG:4326"
        reproject(
            source=rasterio.band(src, 1),
            destination=dst,
            src_transform=src.transform,
            src_crs=src_crs,
            dst_transform=dst_transform,
            dst_crs="EPSG:4326",
            resampling=Resampling.bilinear,
            dst_nodata=np.nan,
        )
        if np.isnan(dst).all():
            return None
        if np.isnan(dst).any():
            median_val = float(np.nanmedian(dst))
            dst = np.where(np.isnan(dst), median_val, dst)
        return dst


def fetch_dem_grid(
    bbox: BoundingBox,
    use_live_dem: bool = True,
    dem_id: str | None = None,
    crs_override: str | None = None,
    max_dim: int = 220,
) -> DEMGrid:
    rows, cols, pixel_size_m = compute_grid_dimensions(bbox, crs_override, max_dim=max_dim)
    warnings: list[str] = []

    if dem_id:
        uploaded = _load_uploaded_dem_grid(dem_id, bbox, rows, cols)
        if uploaded is not None:
            return DEMGrid(
                elevation=uploaded,
                bbox=bbox,
                pixel_size_m=pixel_size_m,
                source=f"GeoTIFF ({UPLOADED_DEMS[dem_id]['filename']})",
                warnings=warnings,
            )
        warnings.append(
            f"Uploaded GeoTIFF '{dem_id}' did not cover the selected AOI; falling back to Terrarium DEM."
        )

    if not use_live_dem:
        return DEMGrid(
            elevation=_generate_synthetic_dem(rows, cols, bbox),
            bbox=bbox,
            pixel_size_m=pixel_size_m,
            source="Synthetic Terrain (Offline Mode)",
            warnings=warnings,
        )

    z = _choose_terrarium_zoom(bbox)
    x0 = _lon_to_tile_x(bbox.west, z)
    x1 = _lon_to_tile_x(bbox.east, z)
    y0 = _lat_to_tile_y(bbox.north, z)
    y1 = _lat_to_tile_y(bbox.south, z)

    tile_dir = CACHE_DIR / "terrarium" / str(z)
    tile_dir.mkdir(parents=True, exist_ok=True)

    n_x = x1 - x0 + 1
    n_y = y1 - y0 + 1
    mosaic = np.zeros((n_y * 256, n_x * 256), dtype=np.float32)

    try:
        with httpx.Client(timeout=12.0, follow_redirects=True) as client:
            for ty in range(y0, y1 + 1):
                for tx in range(x0, x1 + 1):
                    cache_file = tile_dir / f"{tx}_{ty}.png"
                    if cache_file.exists():
                        raw_bytes = cache_file.read_bytes()
                    else:
                        url = TERRARIUM_URL.format(z=z, x=tx, y=ty)
                        resp = client.get(url)
                        resp.raise_for_status()
                        raw_bytes = resp.content
                        cache_file.write_bytes(raw_bytes)

                    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                    arr = np.asarray(img, dtype=np.float32)
                    elev_tile = (arr[:, :, 0] * 256.0 + arr[:, :, 1] + arr[:, :, 2] / 256.0) - 32768.0
                    py = (ty - y0) * 256
                    px = (tx - x0) * 256
                    mosaic[py : py + 256, px : px + 256] = elev_tile

        mosaic_west = _tile_x_to_lon(x0, z)
        mosaic_east = _tile_x_to_lon(x1 + 1, z)
        mosaic_north = _tile_y_to_lat(y0, z)
        mosaic_south = _tile_y_to_lat(y1 + 1, z)

        m_h, m_w = mosaic.shape
        c_left = max(0, int(math.floor((bbox.west - mosaic_west) / (mosaic_east - mosaic_west) * m_w)))
        c_right = min(m_w, int(math.ceil((bbox.east - mosaic_west) / (mosaic_east - mosaic_west) * m_w)))
        r_top = max(0, int(math.floor((mosaic_north - bbox.north) / (mosaic_north - mosaic_south) * m_h)))
        r_bottom = min(m_h, int(math.ceil((mosaic_north - bbox.south) / (mosaic_north - mosaic_south) * m_h)))

        if c_right <= c_left or r_bottom <= r_top:
            raise ValueError("Invalid mosaic crop bounds")

        cropped = mosaic[r_top:r_bottom, c_left:c_right]
        pil_crop = Image.fromarray(cropped, mode="F")
        resized = pil_crop.resize((cols, rows), resample=Image.Resampling.BILINEAR)
        elev_grid = np.asarray(resized, dtype=np.float32)
        return DEMGrid(
            elevation=elev_grid,
            bbox=bbox,
            pixel_size_m=pixel_size_m,
            source=f"Terrarium DEM (z{z})",
            warnings=warnings,
        )
    except Exception as exc:
        warnings.append(
            f"Live Terrarium DEM unavailable ({exc}); using synthetic fallback terrain."
        )
        return DEMGrid(
            elevation=_generate_synthetic_dem(rows, cols, bbox),
            bbox=bbox,
            pixel_size_m=pixel_size_m,
            source="Synthetic Fallback Terrain",
            warnings=warnings,
        )


def _overpass_cache_path(bbox: BoundingBox) -> Path:
    key = f"{bbox.south:.4f}_{bbox.west:.4f}_{bbox.north:.4f}_{bbox.east:.4f}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    overpass_dir = CACHE_DIR / "overpass"
    overpass_dir.mkdir(parents=True, exist_ok=True)
    return overpass_dir / f"{digest}.json"


def _parse_overpass_elements(
    elements: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], list[SiteRecord]]:
    water_features: list[dict[str, Any]] = []
    builtup_features: list[dict[str, Any]] = []
    osm_sites: list[SiteRecord] = []

    for el in elements:
        tags = el.get("tags") or {}
        el_type = el.get("type")
        el_id = el.get("id")

        if tags.get("historic") == "archaeological_site":
            lat = el.get("lat")
            lon = el.get("lon")
            if (lat is None or lon is None) and el.get("geometry"):
                pts = [(g["lon"], g["lat"]) for g in el["geometry"] if "lat" in g and "lon" in g]
                if pts:
                    lon = sum(p[0] for p in pts) / len(pts)
                    lat = sum(p[1] for p in pts) / len(pts)
            if lat is not None and lon is not None:
                epoch = (
                    tags.get("historic:period")
                    or tags.get("historic:civilization")
                    or tags.get("period")
                    or "Unknown"
                )
                osm_sites.append(
                    SiteRecord(
                        id=f"osm-{el_type}-{el_id}",
                        name=tags.get("name") or f"OSM Site #{el_id}",
                        lat=float(lat),
                        lon=float(lon),
                        epoch=str(epoch),
                        site_type=tags.get("site_type") or "Archaeological Site",
                        source="OpenStreetMap",
                        notes=tags.get("description") or "",
                    )
                )
            continue

        is_water = bool(tags.get("waterway") or tags.get("natural") in {"water", "spring"})
        is_builtup = bool(tags.get("landuse") in {"residential", "industrial", "commercial", "retail"})

        if el_type == "node" and "lat" in el and "lon" in el and is_water:
            water_features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [el["lon"], el["lat"]]},
                    "properties": {"kind": tags.get("natural") or "water_point", "name": tags.get("name", "")},
                }
            )
        elif el_type == "way" and el.get("geometry"):
            coords = [[pt["lon"], pt["lat"]] for pt in el["geometry"] if "lat" in pt and "lon" in pt]
            if len(coords) < 2:
                continue
            is_closed = len(coords) >= 4 and coords[0] == coords[-1]
            if is_water:
                geom = (
                    {"type": "Polygon", "coordinates": [coords]}
                    if is_closed and tags.get("natural") == "water"
                    else {"type": "LineString", "coordinates": coords}
                )
                water_features.append(
                    {
                        "type": "Feature",
                        "geometry": geom,
                        "properties": {
                            "kind": tags.get("waterway") or tags.get("natural") or "water",
                            "name": tags.get("name", ""),
                        },
                    }
                )
            elif is_builtup and is_closed:
                builtup_features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Polygon", "coordinates": [coords]},
                        "properties": {"landuse": tags.get("landuse", "urban"), "name": tags.get("name", "")},
                    }
                )

    return (
        {"type": "FeatureCollection", "features": water_features},
        {"type": "FeatureCollection", "features": builtup_features},
        osm_sites,
    )


def fetch_osm_context(
    bbox: BoundingBox,
    use_osm_overpass: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], list[SiteRecord], list[str]]:
    empty_fc = {"type": "FeatureCollection", "features": []}
    if not use_osm_overpass:
        return empty_fc, empty_fc, [], []

    cache_file = _overpass_cache_path(bbox)
    warnings: list[str] = []

    if cache_file.exists():
        try:
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and isinstance(payload.get("elements"), list) and not payload.get("error"):
                water_fc, builtup_fc, osm_sites = _parse_overpass_elements(payload["elements"])
                return water_fc, builtup_fc, osm_sites, warnings
        except Exception:
            pass

    s, w, n, e = bbox.south, bbox.west, bbox.north, bbox.east
    query = f"""
[out:json][timeout:25];
(
  way["waterway"~"river|stream|canal|brook"]({s},{w},{n},{e});
  way["natural"="water"]({s},{w},{n},{e});
  node["natural"="spring"]({s},{w},{n},{e});
  way["landuse"~"residential|industrial|commercial"]({s},{w},{n},{e});
  node["historic"="archaeological_site"]({s},{w},{n},{e});
  way["historic"="archaeological_site"]({s},{w},{n},{e});
);
out geom;
""".strip()

    last_err: str | None = None
    for endpoint in OVERPASS_URLS:
        try:
            with httpx.Client(timeout=30.0, headers=OSM_HEADERS) as client:
                resp = client.post(endpoint, data={"data": query})
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("elements"), list):
                    raise ValueError(payload.get("error") or "Invalid Overpass JSON payload")
                cache_file.write_text(json.dumps(payload), encoding="utf-8")
                water_fc, builtup_fc, osm_sites = _parse_overpass_elements(payload["elements"])
                return water_fc, builtup_fc, osm_sites, warnings
        except Exception as exc:
            last_err = str(exc)
            continue

    warnings.append(
        f"OSM Overpass query unavailable ({last_err}); continuing with terrain-only / uploaded layers."
    )
    return empty_fc, empty_fc, [], warnings


def parse_sites_file(filename: str, content: bytes) -> list[SiteRecord]:
    """Parse GeoJSON or CSV site files into normalized SiteRecord objects."""
    lower = filename.lower()
    records: list[SiteRecord] = []

    if lower.endswith(".geojson") or lower.endswith(".json"):
        data = json.loads(content.decode("utf-8-sig"))
        features = data.get("features", []) if isinstance(data, dict) else []
        for idx, feat in enumerate(features):
            geom = feat.get("geometry")
            props = feat.get("properties") or {}
            if not geom:
                continue
            shp = shape(geom)
            if shp.is_empty:
                continue
            pt = shp if isinstance(shp, Point) else shp.centroid
            name = str(
                props.get("name")
                or props.get("title")
                or props.get("site")
                or f"Site {idx + 1}"
            )
            epoch = str(
                props.get("epoch")
                or props.get("period")
                or props.get("era")
                or "Unknown"
            )
            site_type = str(
                props.get("site_type")
                or props.get("type")
                or props.get("category")
                or "Archaeological Site"
            )
            records.append(
                SiteRecord(
                    id=f"upload-{uuid.uuid4().hex[:8]}",
                    name=name,
                    lat=float(pt.y),
                    lon=float(pt.x),
                    epoch=epoch,
                    site_type=site_type,
                    source=f"Uploaded ({Path(filename).name})",
                    notes=str(props.get("notes") or props.get("description") or ""),
                )
            )
        return records

    if lower.endswith(".csv"):
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        for idx, row in enumerate(reader):
            norm = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k is not None}
            lat_raw = norm.get("lat") or norm.get("latitude") or norm.get("y")
            lon_raw = norm.get("lon") or norm.get("lng") or norm.get("longitude") or norm.get("x")
            if not lat_raw or not lon_raw:
                continue
            try:
                lat = float(lat_raw)
                lon = float(lon_raw)
            except ValueError:
                continue
            name = norm.get("name") or norm.get("title") or norm.get("site") or f"Site {idx + 1}"
            epoch = norm.get("epoch") or norm.get("period") or norm.get("era") or "Unknown"
            site_type = norm.get("site_type") or norm.get("type") or norm.get("category") or "Archaeological Site"
            notes = norm.get("notes") or norm.get("description") or ""
            records.append(
                SiteRecord(
                    id=f"upload-{uuid.uuid4().hex[:8]}",
                    name=name,
                    lat=lat,
                    lon=lon,
                    epoch=epoch,
                    site_type=site_type,
                    source=f"Uploaded ({Path(filename).name})",
                    notes=notes,
                )
            )
        return records

    raise ValueError("Unsupported file format. Upload a .geojson, .json, or .csv file.")


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def deduplicate_sites(
    sites: list[SiteRecord],
    radius_m: float = 150.0,
) -> tuple[list[SiteRecord], int]:
    """Deduplicate records within radius_m when names match or one is generic."""
    if not sites:
        return [], 0

    kept: list[SiteRecord] = []
    merged_count = 0

    for candidate in sites:
        matched_idx: int | None = None
        cand_norm = _normalize_name(candidate.name)

        for idx, existing in enumerate(kept):
            # Approximate metric distance (equirectangular, accurate locally)
            d_lat = (candidate.lat - existing.lat) * 111_320.0
            d_lon = (candidate.lon - existing.lon) * 111_320.0 * math.cos(math.radians(existing.lat))
            dist_m = math.hypot(d_lat, d_lon)
            if dist_m <= radius_m:
                ex_norm = _normalize_name(existing.name)
                same_name = (
                    cand_norm == ex_norm
                    or cand_norm in ex_norm
                    or ex_norm in cand_norm
                    or cand_norm.startswith("osm site")
                    or ex_norm.startswith("osm site")
                )
                if same_name or dist_m <= 40.0:
                    matched_idx = idx
                    break

        if matched_idx is None:
            kept.append(candidate)
        else:
            merged_count += 1
            existing = kept[matched_idx]
            # Prefer richer epoch & notes
            best_epoch = existing.epoch if existing.epoch.lower() != "unknown" else candidate.epoch
            best_name = existing.name if not existing.name.startswith("OSM Site") else candidate.name
            best_notes = existing.notes or candidate.notes
            kept[matched_idx] = existing.model_copy(
                update={
                    "name": best_name,
                    "epoch": best_epoch,
                    "notes": best_notes,
                }
            )

    return kept, merged_count
