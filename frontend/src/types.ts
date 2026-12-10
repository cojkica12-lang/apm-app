export interface BoundingBox {
  south: number;
  west: number;
  north: number;
  east: number;
}

export interface APMWeights {
  water_proximity: number;
  slope: number;
  topographic_prominence: number;
  aspect: number;
  site_corridor: number;
}

export interface SiteRecord {
  id: string;
  name: string;
  lat: number;
  lon: number;
  epoch: string;
  site_type: string;
  source: string;
  notes?: string;
}

export interface RegionPreset {
  id: string;
  name: string;
  crs_hint: string | null;
  bbox: BoundingBox;
  sample_sites: SiteRecord[];
}

export interface TierStat {
  tier: string;
  tier_value: number;
  pixel_count: number;
  area_ha: number;
  percent: number;
  color_hex: string;
}

export interface HighPotentialCluster {
  cluster_id: number;
  lat: number;
  lon: number;
  peak_score: number;
  mean_score: number;
  tier: number;
  area_ha: number;
  mean_elevation_m: number;
  mean_slope_deg: number;
  mean_water_dist_m: number;
}

export interface APMResult {
  analysis_id: string;
  crs: string;
  bbox: BoundingBox;
  image_coordinates: [number, number][];
  raster_data_url: string;
  dem_source: string;
  grid_shape: [number, number];
  pixel_size_m: number;
  total_area_ha: number;
  high_potential_area_ha: number;
  high_potential_percent: number;
  masked_builtup_percent: number;
  tier_stats: TierStat[];
  clusters: HighPotentialCluster[];
  clusters_geojson: GeoJSON.FeatureCollection;
  water_geojson: GeoJSON.FeatureCollection;
  builtup_geojson: GeoJSON.FeatureCollection;
  osm_sites: SiteRecord[];
  register_sites: SiteRecord[];
  warnings: string[];
}

export interface InspectPointResponse {
  lat: number;
  lon: number;
  in_bounds: boolean;
  elevation_m?: number;
  slope_deg?: number;
  aspect_deg?: number;
  aspect_cardinal?: string;
  tpi_m?: number;
  water_distance_m?: number;
  is_builtup_masked: boolean;
  apm_score?: number;
  apm_tier?: number;
  factor_breakdown: Record<string, number>;
}

export interface PotentialZone {
  zone_id: number;
  lat: number;
  lon: number;
  circumradius_m: number;
  mean_edge_m: number;
  apm_mean_score: number;
  priority_score: number;
  connecting_sites: string[];
}

export interface TriangulationResult {
  site_count: number;
  triangle_count: number;
  edge_count: number;
  network_geojson: GeoJSON.FeatureCollection;
  zones_geojson: GeoJSON.FeatureCollection;
  potential_zones: PotentialZone[];
  warnings: string[];
}

export type TerrainLayerType = "hillshade" | "slope" | "tpi" | "lrm";

export interface ReliefAnomaly {
  anomaly_id: number;
  lat: number;
  lon: number;
  kind: "positive_mound" | "negative_ditch";
  relief_delta_m: number;
  z_score: number;
  elevation_m: number;
  slope_deg: number;
}

export interface TerrainAnalyzeResult {
  layer: TerrainLayerType;
  dem_source: string;
  bbox: BoundingBox;
  image_coordinates: [number, number][];
  raster_data_url: string;
  min_value: number;
  max_value: number;
  unit: string;
  anomalies: ReliefAnomaly[];
  anomalies_geojson: GeoJSON.FeatureCollection;
  warnings: string[];
}

export interface EpochCount {
  epoch: string;
  count: number;
  percent: number;
}

export interface ReportResponse {
  generated_at: string;
  title: string;
  region_name: string;
  deduplicated_site_count: number;
  duplicates_merged: number;
  epoch_profile: EpochCount[];
  markdown: string;
  html: string;
}
