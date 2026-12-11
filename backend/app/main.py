from __future__ import annotations

import os
from typing import Any
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.models import (
    APMResult,
    APMRunRequest,
    FetchContextRequest,
    FetchContextResponse,
    InspectPointResponse,
    ReportRequest,
    ReportResponse,
    SerbiaHeritageRequest,
    SerbiaHeritageResponse,
    SiteRecord,
    TerrainAnalyzeRequest,
    TerrainAnalyzeResult,
    TriangulationRequest,
    TriangulationResult,
)
from app.services.apm_engine import inspect_analysis_point, run_apm_analysis
from app.services.data_sources import (
    deduplicate_sites,
    fetch_dem_grid,
    fetch_osm_context,
    parse_sites_file,
    register_uploaded_dem,
)
from app.services.report import build_area_report
from app.services.serbia_heritage import query_serbia_heritage_in_bbox
from app.services.terrain import analyze_terrain
from app.services.triangulation import run_site_triangulation

app = FastAPI(
    title="APM Spatial Analysis API",
    version="1.0.0",
    description="Archaeological Prediction Model (APM), Delaunay Triangulation, Terrain Micro-Relief & Report Engine",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin
        if origin.startswith(("http://", "https://"))
        else f"https://{origin}"
        for origin in [os.getenv("FRONTEND_ORIGIN", "*")]
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

REGION_PRESETS: list[dict[str, Any]] = [
    {
        "id": "smederevska-palanka",
        "name": "Serbia — Smederevska Palanka & surroundings (~40 km)",
        "crs_hint": "EPSG:32634",
        "bbox": {"south": 44.014, "west": 20.460, "north": 44.732, "east": 21.456},
        "sample_sites": [],
    },
    {
        "id": "viminacium-mlava",
        "name": "Serbia — Viminacium / Danube & Mlava Basin",
        "crs_hint": "EPSG:32634",
        "bbox": {"south": 44.68, "west": 21.14, "north": 44.78, "east": 21.30},
        "sample_sites": [
            {"id": "v1", "name": "Viminacium Legionary Camp", "lat": 44.7370, "lon": 21.2256, "epoch": "Roman", "site_type": "Castrum", "source": "Preset"},
            {"id": "v2", "name": "Viminacium Amphitheatre", "lat": 44.7392, "lon": 21.2275, "epoch": "Roman", "site_type": "Monument", "source": "Preset"},
            {"id": "v3", "name": "Kostolac Riverside Necropolis", "lat": 44.7211, "lon": 21.1865, "epoch": "Late Roman", "site_type": "Necropolis", "source": "Preset"},
            {"id": "v4", "name": "Drmno Terrace Settlement", "lat": 44.7042, "lon": 21.2498, "epoch": "Iron Age", "site_type": "Settlement", "source": "Preset"},
        ],
    },
    {
        "id": "vinca-belgrade",
        "name": "Serbia — Vinča-Belo Brdo (Danube)",
        "crs_hint": "EPSG:3909",
        "bbox": {"south": 44.72, "west": 20.55, "north": 44.81, "east": 20.70},
        "sample_sites": [
            {"id": "vb1", "name": "Vinča – Belo Brdo Tell", "lat": 44.7619, "lon": 20.6231, "epoch": "Neolithic", "site_type": "Tell Settlement", "source": "Preset"},
            {"id": "vb2", "name": "Ritopek Danube Terrace", "lat": 44.7385, "lon": 20.6530, "epoch": "Roman", "site_type": "Castrum", "source": "Preset"},
            {"id": "vb3", "name": "Boleč Valley Ridge", "lat": 44.7350, "lon": 20.5960, "epoch": "Bronze Age", "site_type": "Settlement", "source": "Preset"},
            {"id": "vb4", "name": "Leštane Loess Spur", "lat": 44.7640, "lon": 20.5780, "epoch": "Iron Age", "site_type": "Settlement", "source": "Preset"},
        ],
    },
    {
        "id": "lepenski-vir-djerdap",
        "name": "Serbia — Lepenski Vir (Đerdap Gorge)",
        "crs_hint": "EPSG:3909",
        "bbox": {"south": 44.51, "west": 21.95, "north": 44.61, "east": 22.10},
        "sample_sites": [
            {"id": "lv1", "name": "Lepenski Vir", "lat": 44.5611, "lon": 22.0242, "epoch": "Mesolithic / Neolithic", "site_type": "Settlement", "source": "Preset"},
            {"id": "lv2", "name": "Boljetin Roman Watchtower", "lat": 44.5390, "lon": 22.0470, "epoch": "Roman", "site_type": "Fort", "source": "Preset"},
            {"id": "lv3", "name": "Padina Gorge Terrace", "lat": 44.5880, "lon": 21.9780, "epoch": "Mesolithic / Neolithic", "site_type": "Settlement", "source": "Preset"},
            {"id": "lv4", "name": "Vlasac Riverside Terrace", "lat": 44.5520, "lon": 22.0380, "epoch": "Mesolithic", "site_type": "Settlement", "source": "Preset"},
        ],
    },
    {
        "id": "gamzigrad-romuliana",
        "name": "Serbia — Felix Romuliana / Gamzigrad (Timok)",
        "crs_hint": "EPSG:3909",
        "bbox": {"south": 43.85, "west": 22.11, "north": 43.95, "east": 22.26},
        "sample_sites": [
            {"id": "fr1", "name": "Felix Romuliana Palace", "lat": 43.8992, "lon": 22.1850, "epoch": "Late Roman", "site_type": "Imperial Palace", "source": "Preset"},
            {"id": "fr2", "name": "Magura Memorial Mausolea", "lat": 43.9025, "lon": 22.1985, "epoch": "Late Roman", "site_type": "Tumulus / Mausoleum", "source": "Preset"},
            {"id": "fr3", "name": "Gamzigradska Banja Crossing", "lat": 43.9180, "lon": 22.1550, "epoch": "Roman", "site_type": "Thermal / Road", "source": "Preset"},
            {"id": "fr4", "name": "Crni Timok Valley Spur", "lat": 43.8760, "lon": 22.2120, "epoch": "Bronze Age", "site_type": "Settlement", "source": "Preset"},
        ],
    },
    {
        "id": "sirmium-sava",
        "name": "Serbia — Sirmium / Sremska Mitrovica (Sava)",
        "crs_hint": "EPSG:32634",
        "bbox": {"south": 44.92, "west": 19.53, "north": 45.02, "east": 19.69},
        "sample_sites": [
            {"id": "sr1", "name": "Sirmium Imperial Palace", "lat": 44.9661, "lon": 19.6106, "epoch": "Roman", "site_type": "Imperial Capital", "source": "Preset"},
            {"id": "sr2", "name": "Sava Bridgehead Sector", "lat": 44.9610, "lon": 19.6020, "epoch": "Roman", "site_type": "Bridge / Harbor", "source": "Preset"},
            {"id": "sr3", "name": "Mačvanska Mitrovica Bank", "lat": 44.9560, "lon": 19.5890, "epoch": "Medieval", "site_type": "Church / Settlement", "source": "Preset"},
            {"id": "sr4", "name": "Šašinci Alluvial Terrace", "lat": 44.9740, "lon": 19.6620, "epoch": "Bronze Age", "site_type": "Settlement", "source": "Preset"},
        ],
    },
]


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "apm-spatial-api"}


@app.get("/api/presets")
def get_presets() -> dict[str, Any]:
    return {"presets": REGION_PRESETS}


@app.post("/api/aoi/fetch-context", response_model=FetchContextResponse)
def api_fetch_context(req: FetchContextRequest) -> FetchContextResponse:
    dem = fetch_dem_grid(
        bbox=req.bbox,
        use_live_dem=req.use_live_dem,
        dem_id=req.dem_id,
        max_dim=180,
    )
    water_fc, builtup_fc, osm_sites, osm_warnings = fetch_osm_context(
        bbox=req.bbox,
        use_osm_overpass=req.use_osm_overpass,
    )
    return FetchContextResponse(
        bbox=req.bbox,
        dem_source=dem.source,
        dem_resolution_m=round(dem.pixel_size_m, 2),
        dem_shape=list(dem.elevation.shape),
        elevation_min_m=round(float(dem.elevation.min()), 1),
        elevation_max_m=round(float(dem.elevation.max()), 1),
        water_geojson=water_fc,
        builtup_geojson=builtup_fc,
        osm_sites=osm_sites,
        warnings=[*dem.warnings, *osm_warnings],
    )


@app.post("/api/sites/upload")
async def api_upload_sites(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    try:
        raw_sites = parse_sites_file(file.filename or "sites.geojson", content)
        deduped, merged = deduplicate_sites(raw_sites)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "filename": file.filename,
        "count": len(deduped),
        "duplicates_merged": merged,
        "sites": [s.model_dump() for s in deduped],
    }


@app.post("/api/sites/deduplicate")
def api_deduplicate_sites(sites: list[SiteRecord]) -> dict[str, Any]:
    deduped, merged = deduplicate_sites(sites)
    return {"count": len(deduped), "duplicates_merged": merged, "sites": [s.model_dump() for s in deduped]}


@app.post("/api/dem/upload")
async def api_upload_dem(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    try:
        meta = register_uploaded_dem(file.filename or "dem.tif", content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid GeoTIFF DEM: {exc}") from exc
    return meta


@app.post("/api/apm/run", response_model=APMResult)
def api_run_apm(req: APMRunRequest) -> APMResult:
    return run_apm_analysis(req)


@app.get("/api/apm/{analysis_id}/inspect", response_model=InspectPointResponse)
def api_inspect_point(
    analysis_id: str,
    lat: float = Query(..., ge=-85.0, le=85.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> InspectPointResponse:
    res = inspect_analysis_point(analysis_id, lat, lon)
    if res is None:
        raise HTTPException(status_code=404, detail="Analysis session expired or not found. Re-run APM.")
    return res


@app.post("/api/triangulation/run", response_model=TriangulationResult)
def api_run_triangulation(req: TriangulationRequest) -> TriangulationResult:
    return run_site_triangulation(req)


@app.post("/api/terrain/analyze", response_model=TerrainAnalyzeResult)
def api_analyze_terrain(req: TerrainAnalyzeRequest) -> TerrainAnalyzeResult:
    return analyze_terrain(req)


@app.post("/api/report/generate", response_model=ReportResponse)
def api_generate_report(req: ReportRequest) -> ReportResponse:
    return build_area_report(req)


@app.post("/api/serbia/heritage", response_model=SerbiaHeritageResponse)
def api_serbia_heritage(req: SerbiaHeritageRequest) -> SerbiaHeritageResponse:
    sites, total_count, warnings = query_serbia_heritage_in_bbox(
        bbox=req.bbox,
        archaeological_only=req.archaeological_only,
    )
    return SerbiaHeritageResponse(
        count=len(sites),
        total_national_count=total_count,
        sites=sites,
        warnings=warnings,
    )
