from __future__ import annotations

import math
from pyproj import CRS, Transformer

from app.models import BoundingBox


def select_metric_crs(
    bbox: BoundingBox,
    crs_override: str | None = None,
) -> tuple[str, Transformer, Transformer]:
    """Select an appropriate metric CRS for the AOI bounding box.

    Defaults to the local UTM zone determined from the AOI centroid, or uses an
    explicit EPSG override such as EPSG:3844 (Romania Stereo 70).
    """
    if crs_override:
        target_crs = CRS.from_user_input(crs_override)
        epsg_label = target_crs.to_string()
    else:
        lat_c, lon_c = bbox.center
        utm_zone = int(math.floor((lon_c + 180.0) / 6.0) + 1)
        utm_zone = max(1, min(60, utm_zone))
        epsg_code = (32600 + utm_zone) if lat_c >= 0 else (32700 + utm_zone)
        target_crs = CRS.from_epsg(epsg_code)
        epsg_label = f"EPSG:{epsg_code}"

    wgs84 = CRS.from_epsg(4326)
    to_metric = Transformer.from_crs(wgs84, target_crs, always_xy=True)
    to_wgs84 = Transformer.from_crs(target_crs, wgs84, always_xy=True)
    return epsg_label, to_metric, to_wgs84
