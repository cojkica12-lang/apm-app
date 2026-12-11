# APM Spatial Analysis & Archaeological Prediction Workbench

A full-stack geospatial workbench inspired by **DetectLab's APM 2.0**, built with **React + Vite + TypeScript + MapLibre GL JS** and **Python FastAPI + NumPy/SciPy/Shapely/PyProj/Rasterio**.

## Modules

0. **Historical map context**
   - Starts centered on Smederevska Palanka with an approximately 40 km surrounding analysis area.
   - The `Historic data` basemap uses OpenHistoricalMap's open historical features and styles (CC0); it is not a scanned historical topographic sheet.
   - The `1869–1887 map` link opens Arcanum's Third Military Survey viewer for the area. Arcanum states that high-resolution archival access requires a subscription.

1. **APM Probability Raster Engine**
   - Multi-factor spatial modeling over any Area of Interest (AOI) using live Terrarium DEM tiles (or uploaded GeoTIFF DTM/LiDAR) and OpenStreetMap Overpass hydrography & built-up exclusion masks.
   - Multi-factor alignment gate classifies cells into APM tiers (`1`, `2`, `3`, `4`, `4.5`, `5`), filtering high-potential zones (`>= 4.0`).
   - Click any point on the map to inspect exact elevation, slope, aspect, water distance, APM score, and tier.

2. **Archaeological Potential Zones (Delaunay Triangulation)**
   - Constructs a Delaunay settlement network across known/uploaded archaeological sites and scores un-surveyed network gaps against the APM probability raster.

3. **Terrain & Micro-Relief / LiDAR Viewer**
   - Generates directional Hillshade, Slope, Topographic Position Index (TPI), and Local Relief Model (LRM) rasters plus positive/negative micro-relief anomaly markers.

4. **Epoch Corpus Profiler & Area Report Export**
   - Deduplicates multi-source site records, computes epoch breakdowns, and exports structured Markdown / HTML / print-PDF reports with heritage compliance notices.

## Quick Start

### Backend
```powershell
cd C:\Users\Jovan\apm-app\backend
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

### Frontend
```powershell
cd C:\Users\Jovan\apm-app\frontend
npm install
npm run dev
```

Or run `.\start-dev.ps1` from `C:\Users\Jovan\apm-app`.

## Deploy to Render

This repository includes a Render Blueprint for the FastAPI backend and static frontend.

1. Push the repository to GitHub.
2. In Render, choose **New → Blueprint**, connect this repository, and apply the `render.yaml` configuration.
3. Wait for both services to finish deploying. Open the `apm-app-frontend` service URL.

The Blueprint connects the frontend to the backend and restricts backend CORS to the deployed frontend. The free backend may sleep while idle, so its first request can take longer. Uploaded DEM files and cached data are stored on the service filesystem and may not persist across redeploys on the free plan.

> **Disclaimer:** This platform is a non-invasive landscape research and spatial modeling tool. Probability tiers measure environmental suitability—not subsurface verification. Always obtain landowner permission, respect protected heritage registers, and comply with national archaeological and metal-detecting regulations.
