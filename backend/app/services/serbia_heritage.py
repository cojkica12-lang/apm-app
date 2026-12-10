from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.models import BoundingBox, SiteRecord

CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "serbia_heritage"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_FILE = CACHE_DIR / "kulturnadobra.json"

GEOSRBIJA_ENDPOINT = "https://opendata.geosrbija.rs/kulturnadobra"
GEOSRBIJA_CATEGORIES = [
    "Непокретно културно добро од изузетног значаја",
    "Непокретно културно добро од великог значаја",
    "Непокретно културно добро",
]
HEADERS = {"User-Agent": "APMSpatialWorkbench/1.0 (spatial-research)"}


def _infer_site_type(reg_code: str) -> tuple[str, bool]:
    upper = reg_code.strip().upper()
    if upper.startswith("АН") or upper.startswith("AN"):
        return "Archaeological Site (АН)", True
    if upper.startswith("ПКИЦ") or upper.startswith("PKIC"):
        return "Spatial Heritage Unit (ПКИЦ)", False
    if upper.startswith("ЗМ") or upper.startswith("ZM"):
        return "Historic Landmark (ЗМ)", False
    if upper.startswith("СК") or upper.startswith("SK"):
        return "Cultural Monument (СК)", False
    return "Registered Heritage", False


def _infer_epoch(description: str, name: str) -> str:
    text = f"{name} {description}".lower()
    if re.search(r"неолит|мезолит|палеолит|старчев|винча|лепенск|neolit|mezolit|vinč", text):
        return "Prehistoric / Neolithic"
    if re.search(r"бронзан|гвозден|праисториј|трачк|илир|келт|дачк|praistor|bronzan|gvozden", text):
        return "Bronze / Iron Age"
    if re.search(r"римск|антич|касноантич|каструм|виминаци|сирмиј|ромулијан|царичин|rimsk|antič|castrum", text):
        return "Roman / Late Antiquity"
    if re.search(r"средњовеков|средњи век|византи|немањић|манастир|утврђењ|тврђав|srednjovekov", text):
        return "Medieval"
    if re.search(r"турск|осман|xviii|xix|18\.|19\.|xx\s+век", text):
        return "Post-Medieval / 18th–19th c."
    return "Unknown"


def parse_geosrbija_records(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw GeoSrbija JSON objects into lightweight cached dicts."""
    normalized: list[dict[str, Any]] = []
    for row in raw_rows:
        lat = row.get("y")
        lon = row.get("x")
        if lat is None or lon is None:
            continue
        try:
            lat_f = float(lat)
            lon_f = float(lon)
        except (TypeError, ValueError):
            continue
        if not (41.0 <= lat_f <= 47.0 and 18.0 <= lon_f <= 24.0):
            continue

        reg_code = str(row.get("broj_u_centralnom_registru") or "").strip()
        name = str(row.get("ime_nkd") or "Registered Site").strip()
        category = str(row.get("kategorija") or "").strip()
        desc = str(row.get("kratak_opis") or "").strip()
        site_type, is_arch = _infer_site_type(reg_code)
        epoch = _infer_epoch(desc, name)

        normalized.append(
            {
                "id": f"rs-nkd-{row.get('id', len(normalized))}",
                "reg_code": reg_code,
                "name": f"{name} ({reg_code})" if reg_code else name,
                "lat": round(lat_f, 6),
                "lon": round(lon_f, 6),
                "epoch": epoch,
                "site_type": site_type,
                "is_archaeological": is_arch,
                "category": category,
                "notes": desc[:280],
            }
        )
    return normalized


def load_serbia_heritage_catalog(force_refresh: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """Load the official GeoSrbija Cultural Heritage catalog with local disk caching."""
    warnings: list[str] = []
    if CACHE_FILE.exists() and not force_refresh:
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and len(data) > 0:
                return data, warnings
        except Exception:
            pass

    all_rows: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=25.0, headers=HEADERS, follow_redirects=True) as client:
            for cat in GEOSRBIJA_CATEGORIES:
                got: list[dict[str, Any]] = []
                for use_quote in (True, False):
                    try:
                        if use_quote:
                            url = f"{GEOSRBIJA_ENDPOINT}?kategorija={quote(cat)}&f=json&user=opendata"
                            resp = client.get(url)
                        else:
                            resp = client.get(
                                GEOSRBIJA_ENDPOINT,
                                params={"kategorija": cat, "f": "json", "user": "opendata"},
                            )
                        resp.raise_for_status()
                        parsed = resp.json()
                        if isinstance(parsed, list) and len(parsed) > 10:
                            got = parsed
                            break
                    except Exception:
                        continue
                all_rows.extend(got)
    except Exception as exc:
        warnings.append(f"Could not fetch GeoSrbija heritage register ({exc}).")

    normalized = parse_geosrbija_records(all_rows)
    if normalized:
        CACHE_FILE.write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
    else:
        warnings.append("GeoSrbija heritage register returned 0 records.")
    return normalized, warnings


def query_serbia_heritage_in_bbox(
    bbox: BoundingBox,
    archaeological_only: bool = False,
) -> tuple[list[SiteRecord], int, list[str]]:
    """Return official Serbian cultural heritage sites inside the given AOI bounding box."""
    # Quick geographic check: skip network fetch when AOI is completely outside Serbia
    if bbox.north < 41.8 or bbox.south > 46.3 or bbox.east < 18.8 or bbox.west > 23.1:
        return [], 0, []

    catalog, warnings = load_serbia_heritage_catalog()
    sites: list[SiteRecord] = []
    for row in catalog:
        if archaeological_only and not row.get("is_archaeological"):
            continue
        lat = float(row["lat"])
        lon = float(row["lon"])
        if bbox.south <= lat <= bbox.north and bbox.west <= lon <= bbox.east:
            sites.append(
                SiteRecord(
                    id=row["id"],
                    name=row["name"],
                    lat=lat,
                    lon=lon,
                    epoch=row["epoch"],
                    site_type=row["site_type"],
                    source="GeoSrbija Register",
                    notes=row.get("notes", ""),
                )
            )
    return sites, len(catalog), warnings
