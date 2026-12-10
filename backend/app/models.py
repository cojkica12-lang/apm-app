from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


class BoundingBox(BaseModel):
    south: float = Field(..., ge=-85.0, le=85.0)
    west: float = Field(..., ge=-180.0, le=180.0)
    north: float = Field(..., ge=-85.0, le=85.0)
    east: float = Field(..., ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "BoundingBox":
        if self.south >= self.north:
            raise ValueError("south must be strictly less than north")
        if self.west >= self.east:
            raise ValueError("west must be strictly less than east")
        if (self.north - self.south) > 0.75 or (self.east - self.west) > 1.0:
            raise ValueError(
                "AOI bounding box is too large (max ~0.75° lat x 1.0° lon). Zoom in closer for accurate analysis."
            )
        return self

    @property
    def center(self) -> tuple[float, float]:
        return ((self.south + self.north) / 2.0, (self.west + self.east) / 2.0)

    def as_maplibre_coords(self) -> list[list[float]]:
        """Top-left, top-right, bottom-right, bottom-left as [lon, lat]."""
        return [
            [self.west, self.north],
            [self.east, self.north],
            [self.east, self.south],
            [self.west, self.south],
        ]


class APMWeights(BaseModel):
    water_proximity: float = Field(0.32, ge=0.0, le=1.0)
    slope: float = Field(0.24, ge=0.0, le=1.0)
    topographic_prominence: float = Field(0.20, ge=0.0, le=1.0)
    aspect: float = Field(0.10, ge=0.0, le=1.0)
    site_corridor: float = Field(0.14, ge=0.0, le=1.0)


class SiteRecord(BaseModel):
    id: str
    name: str
    lat: float = Field(..., ge=-85.0, le=85.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    epoch: str = "Unknown"
    site_type: str = "Archaeological Site"
    source: str = "Uploaded"
    notes: str = ""


class FetchContextRequest(BaseModel):
    bbox: BoundingBox
    use_osm_overpass: bool = True
    use_live_dem: bool = True
    dem_id: str | None = None


class FetchContextResponse(BaseModel):
    bbox: BoundingBox
    dem_source: str
    dem_resolution_m: float
    dem_shape: list[int]
    elevation_min_m: float
    elevation_max_m: float
    water_geojson: dict[str, Any]
    builtup_geojson: dict[str, Any]
    osm_sites: list[SiteRecord]
    register_sites: list[SiteRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class APMRunRequest(BaseModel):
    bbox: BoundingBox
    weights: APMWeights = Field(default_factory=APMWeights)
    mask_builtup: bool = True
    min_display_tier: float = Field(1.0, ge=1.0, le=5.0)
    ideal_water_dist_m: float = Field(250.0, ge=25.0, le=2000.0)
    max_slope_deg: float = Field(18.0, ge=3.0, le=45.0)
    crs_override: str | None = None
    dem_id: str | None = None
    use_osm_overpass: bool = True
    use_live_dem: bool = True
    include_serbia_register: bool = True
    serbia_archaeological_only: bool = False
    sites: list[SiteRecord] = Field(default_factory=list)


class SerbiaHeritageRequest(BaseModel):
    bbox: BoundingBox
    archaeological_only: bool = False


class SerbiaHeritageResponse(BaseModel):
    count: int
    total_national_count: int
    sites: list[SiteRecord]
    warnings: list[str] = Field(default_factory=list)


class TierStat(BaseModel):
    tier: str
    tier_value: float
    pixel_count: int
    area_ha: float
    percent: float
    color_hex: str


class HighPotentialCluster(BaseModel):
    cluster_id: int
    lat: float
    lon: float
    peak_score: float
    mean_score: float
    tier: float
    area_ha: float
    mean_elevation_m: float
    mean_slope_deg: float
    mean_water_dist_m: float


class APMResult(BaseModel):
    analysis_id: str
    crs: str
    bbox: BoundingBox
    image_coordinates: list[list[float]]
    raster_data_url: str
    dem_source: str
    grid_shape: list[int]
    pixel_size_m: float
    total_area_ha: float
    high_potential_area_ha: float
    high_potential_percent: float
    masked_builtup_percent: float
    tier_stats: list[TierStat]
    clusters: list[HighPotentialCluster]
    clusters_geojson: dict[str, Any]
    water_geojson: dict[str, Any]
    builtup_geojson: dict[str, Any]
    osm_sites: list[SiteRecord]
    register_sites: list[SiteRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InspectPointResponse(BaseModel):
    lat: float
    lon: float
    in_bounds: bool
    elevation_m: float | None = None
    slope_deg: float | None = None
    aspect_deg: float | None = None
    aspect_cardinal: str | None = None
    tpi_m: float | None = None
    water_distance_m: float | None = None
    is_builtup_masked: bool = False
    apm_score: float | None = None
    apm_tier: float | None = None
    factor_breakdown: dict[str, float] = Field(default_factory=dict)


class TriangulationRequest(BaseModel):
    bbox: BoundingBox
    sites: list[SiteRecord]
    analysis_id: str | None = None
    epoch_filter: str | None = None
    crs_override: str | None = None


class PotentialZone(BaseModel):
    zone_id: int
    lat: float
    lon: float
    circumradius_m: float
    mean_edge_m: float
    apm_mean_score: float
    priority_score: float
    connecting_sites: list[str]


class TriangulationResult(BaseModel):
    site_count: int
    triangle_count: int
    edge_count: int
    network_geojson: dict[str, Any]
    zones_geojson: dict[str, Any]
    potential_zones: list[PotentialZone]
    warnings: list[str] = Field(default_factory=list)


class TerrainAnalyzeRequest(BaseModel):
    bbox: BoundingBox
    layer: Literal["hillshade", "slope", "tpi", "lrm"] = "lrm"
    azimuth_deg: float = Field(315.0, ge=0.0, le=360.0)
    altitude_deg: float = Field(45.0, ge=5.0, le=85.0)
    lrm_sigma_px: float = Field(4.0, ge=1.5, le=15.0)
    anomaly_z_threshold: float = Field(2.1, ge=1.0, le=4.5)
    dem_id: str | None = None
    use_live_dem: bool = True
    crs_override: str | None = None


class ReliefAnomaly(BaseModel):
    anomaly_id: int
    lat: float
    lon: float
    kind: Literal["positive_mound", "negative_ditch"]
    relief_delta_m: float
    z_score: float
    elevation_m: float
    slope_deg: float


class TerrainAnalyzeResult(BaseModel):
    layer: str
    dem_source: str
    bbox: BoundingBox
    image_coordinates: list[list[float]]
    raster_data_url: str
    min_value: float
    max_value: float
    unit: str
    anomalies: list[ReliefAnomaly]
    anomalies_geojson: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class EpochCount(BaseModel):
    epoch: str
    count: int
    percent: float


class ReportRequest(BaseModel):
    title: str = "Archaeological Landscape Suitability Report"
    region_name: str = "Custom Study Area"
    bbox: BoundingBox
    sites: list[SiteRecord] = Field(default_factory=list)
    apm_result: APMResult | None = None
    triangulation_result: TriangulationResult | None = None
    terrain_result: TerrainAnalyzeResult | None = None


class ReportResponse(BaseModel):
    generated_at: str
    title: str
    region_name: str
    deduplicated_site_count: int
    duplicates_merged: int
    epoch_profile: list[EpochCount]
    markdown: str
    html: str
