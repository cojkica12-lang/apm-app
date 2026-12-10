import type {
  APMResult,
  APMWeights,
  BoundingBox,
  InspectPointResponse,
  RegionPreset,
  ReportResponse,
  SiteRecord,
  TerrainAnalyzeResult,
  TerrainLayerType,
  TriangulationResult,
} from "./types";

const configuredApiUrl = import.meta.env.VITE_API_URL?.trim();
const apiBaseUrl = configuredApiUrl
  ? configuredApiUrl.startsWith("http")
    ? configuredApiUrl.replace(/\/+$/, "")
    : `https://${configuredApiUrl.replace(/\/+$/, "")}`
  : "";

function apiUrl(path: string): string {
  return `${apiBaseUrl}${path}`;
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export async function fetchPresets(): Promise<RegionPreset[]> {
  const res = await fetch(apiUrl("/api/presets"));
  if (!res.ok) throw new Error("Failed to load presets");
  const data = (await res.json()) as { presets: RegionPreset[] };
  return data.presets;
}

export async function runAPM(params: {
  bbox: BoundingBox;
  weights: APMWeights;
  mask_builtup: boolean;
  min_display_tier: number;
  ideal_water_dist_m: number;
  max_slope_deg: number;
  crs_override: string | null;
  dem_id: string | null;
  use_osm_overpass: boolean;
  use_live_dem: boolean;
  include_serbia_register: boolean;
  serbia_archaeological_only: boolean;
  sites: SiteRecord[];
}): Promise<APMResult> {
  return postJson<APMResult>(apiUrl("/api/apm/run"), params);
}

export async function fetchSerbiaHeritageInAoi(params: {
  bbox: BoundingBox;
  archaeological_only: boolean;
}): Promise<{
  count: number;
  total_national_count: number;
  sites: SiteRecord[];
  warnings: string[];
}> {
  return postJson(apiUrl("/api/serbia/heritage"), params);
}

export async function inspectPoint(
  analysisId: string,
  lat: number,
  lon: number
): Promise<InspectPointResponse> {
  const res = await fetch(
    apiUrl(`/api/apm/${encodeURIComponent(analysisId)}/inspect?lat=${lat}&lon=${lon}`)
  );
  if (!res.ok) throw new Error(await res.text());
  return (await res.json()) as InspectPointResponse;
}

export async function runTriangulation(params: {
  bbox: BoundingBox;
  sites: SiteRecord[];
  analysis_id: string | null;
  epoch_filter: string | null;
  crs_override: string | null;
}): Promise<TriangulationResult> {
  return postJson<TriangulationResult>(apiUrl("/api/triangulation/run"), params);
}

export async function analyzeTerrain(params: {
  bbox: BoundingBox;
  layer: TerrainLayerType;
  azimuth_deg: number;
  altitude_deg: number;
  lrm_sigma_px: number;
  anomaly_z_threshold: number;
  dem_id: string | null;
  use_live_dem: boolean;
  crs_override: string | null;
}): Promise<TerrainAnalyzeResult> {
  return postJson<TerrainAnalyzeResult>(apiUrl("/api/terrain/analyze"), params);
}

export async function uploadSitesFile(file: File): Promise<{
  filename: string;
  count: number;
  duplicates_merged: number;
  sites: SiteRecord[];
}> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(apiUrl("/api/sites/upload"), { method: "POST", body: form });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function uploadDemFile(file: File): Promise<{
  dem_id: string;
  filename: string;
  crs: string;
  shape: [number, number];
  elevation_min_m: number;
  elevation_max_m: number;
  bbox: BoundingBox;
}> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(apiUrl("/api/dem/upload"), { method: "POST", body: form });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function generateReport(params: {
  title: string;
  region_name: string;
  bbox: BoundingBox;
  sites: SiteRecord[];
  apm_result: APMResult | null;
  triangulation_result: TriangulationResult | null;
  terrain_result: TerrainAnalyzeResult | null;
}): Promise<ReportResponse> {
  return postJson<ReportResponse>(apiUrl("/api/report/generate"), params);
}
