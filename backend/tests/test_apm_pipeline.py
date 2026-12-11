from __future__ import annotations

import io
import json
import numpy as np
import rasterio
from rasterio.transform import from_bounds
from fastapi.testclient import TestClient

from app.main import app
from app.models import BoundingBox, SiteRecord
from app.services.data_sources import deduplicate_sites, parse_sites_file
from app.services.serbia_heritage import parse_geosrbija_records

client = TestClient(app)

SAMPLE_BBOX = {"south": 44.60, "west": 22.60, "north": 44.68, "east": 22.72}
SAMPLE_SITES = [
    {"id": "s1", "name": "Roman Castrum Alpha", "lat": 44.624, "lon": 22.667, "epoch": "Roman", "site_type": "Castrum", "source": "Test"},
    {"id": "s2", "name": "Neolithic Terrace Beta", "lat": 44.635, "lon": 22.630, "epoch": "Neolithic", "site_type": "Settlement", "source": "Test"},
    {"id": "s3", "name": "Bronze Mound Gamma", "lat": 44.655, "lon": 22.685, "epoch": "Bronze Age", "site_type": "Mound", "source": "Test"},
    {"id": "s4", "name": "Iron Age Hillfort Delta", "lat": 44.662, "lon": 22.625, "epoch": "Iron Age", "site_type": "Fort", "source": "Test"},
]


def test_health_and_presets() -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    presets = client.get("/api/presets")
    assert presets.status_code == 200
    preset_list = presets.json()["presets"]
    assert len(preset_list) >= 3
    palanka = next(preset for preset in preset_list if preset["id"] == "smederevska-palanka")
    assert palanka["bbox"] == {
        "south": 44.014,
        "west": 20.460,
        "north": 44.732,
        "east": 21.456,
    }
    BoundingBox(**palanka["bbox"])
    assert palanka["sample_sites"] == []


def test_site_parsing_and_deduplication() -> None:
    csv_bytes = (
        "name,lat,lon,epoch,type\n"
        "Drobeta Fort,44.6244,22.6675,Roman,Castrum\n"
        "Drobeta Fort,44.6246,22.6677,Unknown,Fort\n"
        "Schela Cladovei,44.6267,22.6172,Neolithic,Settlement\n"
    ).encode("utf-8")
    parsed = parse_sites_file("sites.csv", csv_bytes)
    assert len(parsed) == 3
    deduped, merged = deduplicate_sites(parsed, radius_m=150.0)
    assert len(deduped) == 2
    assert merged == 1
    assert deduped[0].epoch == "Roman"


def test_apm_run_and_point_inspection_offline() -> None:
    payload = {
        "bbox": SAMPLE_BBOX,
        "use_osm_overpass": False,
        "use_live_dem": False,
        "include_serbia_register": False,
        "sites": SAMPLE_SITES,
        "min_display_tier": 1.0,
    }
    resp = client.post("/api/apm/run", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["raster_data_url"].startswith("data:image/png;base64,")
    assert len(data["tier_stats"]) == 6
    assert abs(sum(t["percent"] for t in data["tier_stats"]) - 100.0) < 0.5
    assert data["total_area_ha"] > 0

    inspect_resp = client.get(
        f"/api/apm/{data['analysis_id']}/inspect",
        params={"lat": 44.64, "lon": 22.66},
    )
    assert inspect_resp.status_code == 200
    inspected = inspect_resp.json()
    assert inspected["in_bounds"] is True
    assert 0.0 <= inspected["apm_score"] <= 100.0
    assert inspected["apm_tier"] in {1.0, 2.0, 3.0, 4.0, 4.5, 5.0}


def test_triangulation_and_terrain_and_report() -> None:
    apm_resp = client.post(
        "/api/apm/run",
        json={
            "bbox": SAMPLE_BBOX,
            "use_osm_overpass": False,
            "use_live_dem": False,
            "include_serbia_register": False,
            "sites": SAMPLE_SITES,
        },
    ).json()

    tri_resp = client.post(
        "/api/triangulation/run",
        json={
            "bbox": SAMPLE_BBOX,
            "sites": SAMPLE_SITES,
            "analysis_id": apm_resp["analysis_id"],
        },
    )
    assert tri_resp.status_code == 200
    tri = tri_resp.json()
    assert tri["site_count"] == 4
    assert tri["triangle_count"] >= 2
    assert len(tri["network_geojson"]["features"]) >= 5

    terr_resp = client.post(
        "/api/terrain/analyze",
        json={
            "bbox": SAMPLE_BBOX,
            "layer": "lrm",
            "use_live_dem": False,
            "anomaly_z_threshold": 1.5,
        },
    )
    assert terr_resp.status_code == 200
    terr = terr_resp.json()
    assert terr["raster_data_url"].startswith("data:image/png;base64,")

    rep_resp = client.post(
        "/api/report/generate",
        json={
            "title": "Test Landscape Report",
            "region_name": "Iron Gates Test",
            "bbox": SAMPLE_BBOX,
            "sites": SAMPLE_SITES,
            "apm_result": apm_resp,
            "triangulation_result": tri,
            "terrain_result": terr,
        },
    )
    assert rep_resp.status_code == 200
    rep = rep_resp.json()
    assert rep["deduplicated_site_count"] == 4
    assert "APM Probability Raster Summary" in rep["markdown"]
    assert "<!DOCTYPE html>" in rep["html"]


def test_geotiff_dem_and_geojson_site_uploads() -> None:
    # Create a tiny valid WGS84 GeoTIFF in memory covering SAMPLE_BBOX
    buf = io.BytesIO()
    arr = np.linspace(80.0, 160.0, 64 * 64, dtype=np.float32).reshape((64, 64))
    transform = from_bounds(
        SAMPLE_BBOX["west"],
        SAMPLE_BBOX["south"],
        SAMPLE_BBOX["east"],
        SAMPLE_BBOX["north"],
        64,
        64,
    )
    with rasterio.open(
        buf,
        "w",
        driver="GTiff",
        height=64,
        width=64,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(arr, 1)

    dem_resp = client.post(
        "/api/dem/upload",
        files={"file": ("lidar_test.tif", buf.getvalue(), "image/tiff")},
    )
    assert dem_resp.status_code == 200
    dem_meta = dem_resp.json()
    assert dem_meta["filename"] == "lidar_test.tif"

    geojson_payload = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [22.66, 44.64]},
                    "properties": {"name": "Uploaded Terrace", "epoch": "Bronze Age"},
                }
            ],
        }
    ).encode("utf-8")
    site_resp = client.post(
        "/api/sites/upload",
        files={"file": ("sites.geojson", geojson_payload, "application/geo+json")},
    )
    assert site_resp.status_code == 200
    assert site_resp.json()["count"] == 1

    apm_resp = client.post(
        "/api/apm/run",
        json={
            "bbox": SAMPLE_BBOX,
            "dem_id": dem_meta["dem_id"],
            "use_osm_overpass": False,
            "use_live_dem": False,
            "include_serbia_register": False,
            "sites": site_resp.json()["sites"],
        },
    )
    assert apm_resp.status_code == 200
    assert "GeoTIFF (lidar_test.tif)" in apm_resp.json()["dem_source"]


def test_geosrbija_heritage_parser() -> None:
    raw_rows = [
        {
            "id": 10,
            "broj_u_centralnom_registru": "АН 045",
            "ime_nkd": "Виминацијум",
            "kategorija": "Непокретно културно добро од изузетног значаја",
            "kratak_opis": "Римски војни логор и антички град.",
            "x": 21.22561,
            "y": 44.73698,
        },
        {
            "id": 11,
            "broj_u_centralnom_registru": "СК 1124",
            "ime_nkd": "Манастир Ковиљ",
            "kategorija": "Непокретно културно добро од великог значаја",
            "kratak_opis": "Средњовековни манастир.",
            "x": 20.0353,
            "y": 45.2141,
        },
    ]
    parsed = parse_geosrbija_records(raw_rows)
    assert len(parsed) == 2
    assert parsed[0]["is_archaeological"] is True
    assert parsed[0]["epoch"] == "Roman / Late Antiquity"
    assert parsed[1]["is_archaeological"] is False
    assert parsed[1]["epoch"] == "Medieval"
