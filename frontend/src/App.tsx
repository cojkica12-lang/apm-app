import { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import {
  Compass,
  Crosshair,
  FileText,
  Layers,
  MapPin,
  Mountain,
  Network,
  Play,
  Sliders,
  TriangleAlert,
  Upload,
} from "lucide-react";
import {
  analyzeTerrain,
  fetchPresets,
  fetchSerbiaHeritageInAoi,
  generateReport,
  inspectPoint,
  runAPM,
  runTriangulation,
  uploadDemFile,
  uploadSitesFile,
} from "./api";
import { ReportModal } from "./components/ReportModal";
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

type BasemapId = "osm" | "topo" | "satellite" | "historical";
type DrawerTab = "apm" | "triangulation" | "terrain" | "corpus";

const DEFAULT_BBOX: BoundingBox = {
  south: 44.014,
  west: 20.460,
  north: 44.732,
  east: 21.456,
};

const HISTORICAL_STYLE_URL =
  "https://unpkg.com/@openhistoricalmap/map-styles@0.9.24/dist/historical/historical.json";
const ARCANUM_THIRD_SURVEY_URL =
  "https://maps.arcanum.com/en/map/thirdsurvey25000/?layers=129&bbox=20.460%2C44.014%2C21.456%2C44.732";
const BASE_MAP_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    "base-osm": {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution: "&copy; OpenStreetMap contributors",
    },
    "base-topo": {
      type: "raster",
      tiles: ["https://tile.opentopomap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution: "&copy; OpenTopoMap (CC-BY-SA)",
    },
    "base-sat": {
      type: "raster",
      tiles: [
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      attribution: "Tiles &copy; Esri",
    },
  },
  layers: [
    { id: "layer-osm", type: "raster", source: "base-osm", layout: { visibility: "none" } },
    { id: "layer-topo", type: "raster", source: "base-topo", layout: { visibility: "visible" } },
    { id: "layer-sat", type: "raster", source: "base-sat", layout: { visibility: "none" } },
  ],
};

const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

const TIER_LEGEND = [
  { label: "Class 5 (Prime)", color: "#ef4444" },
  { label: "Class 4.5 (Very High)", color: "#f97316" },
  { label: "Class 4 (High)", color: "#facc15" },
  { label: "Class 3 (Moderate)", color: "#22c55e" },
  { label: "Class 2 (Low)", color: "#3b82f6" },
  { label: "Class 1 (Very Low)", color: "#64748b" },
];

const SMEDEREVSKA_PALANKA_PRESET: RegionPreset = {
  id: "smederevska-palanka",
  name: "Serbia — Smederevska Palanka & surroundings (~40 km)",
  crs_hint: "EPSG:32634",
  bbox: DEFAULT_BBOX,
  sample_sites: [],
};

function bboxToGeoJSON(bbox: BoundingBox): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        geometry: {
          type: "Polygon",
          coordinates: [
            [
              [bbox.west, bbox.south],
              [bbox.east, bbox.south],
              [bbox.east, bbox.north],
              [bbox.west, bbox.north],
              [bbox.west, bbox.south],
            ],
          ],
        },
        properties: {},
      },
    ],
  };
}

function sitesToGeoJSON(sites: SiteRecord[]): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: sites.map((s) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [s.lon, s.lat] },
      properties: {
        id: s.id,
        name: s.name,
        epoch: s.epoch,
        site_type: s.site_type,
        source: s.source,
      },
    })),
  };
}

export default function App() {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const [mapReady, setMapReady] = useState(false);

  // Region & AOI state
  const [presets, setPresets] = useState<RegionPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState("smederevska-palanka");
  const [regionName, setRegionName] = useState(SMEDEREVSKA_PALANKA_PRESET.name);
  const [bbox, setBbox] = useState<BoundingBox>(DEFAULT_BBOX);
  const [coordInput, setCoordInput] = useState("44.3730, 20.9580");
  const [crsOverride, setCrsOverride] = useState<string>(
    SMEDEREVSKA_PALANKA_PRESET.crs_hint || ""
  );

  // Basemap & Layer visibility
  const [basemap, setBasemap] = useState<BasemapId>("topo");
  const [showApmLayer, setShowApmLayer] = useState(true);
  const [showTerrainLayer, setShowTerrainLayer] = useState(false);
  const [showWaterLayer, setShowWaterLayer] = useState(true);
  const [showBuiltupLayer, setShowBuiltupLayer] = useState(true);
  const [showTriLayer, setShowTriLayer] = useState(true);
  const [showSitesLayer, setShowSitesLayer] = useState(true);
  const [rasterOpacity, setRasterOpacity] = useState(0.75);

  // APM Parameters
  const [weights, setWeights] = useState<APMWeights>({
    water_proximity: 0.32,
    slope: 0.24,
    topographic_prominence: 0.2,
    aspect: 0.1,
    site_corridor: 0.14,
  });
  const [maskBuiltup, setMaskBuiltup] = useState(true);
  const [minDisplayTier, setMinDisplayTier] = useState(1.0);
  const [idealWaterDist, setIdealWaterDist] = useState(250);
  const [maxSlopeDeg, setMaxSlopeDeg] = useState(18);
  const [useOsmOverpass, setUseOsmOverpass] = useState(true);
  const [useLiveDem, setUseLiveDem] = useState(true);
  const [includeSerbiaRegister, setIncludeSerbiaRegister] = useState(true);
  const [serbiaArchOnly, setSerbiaArchOnly] = useState(false);

  // Terrain / LiDAR Parameters
  const [terrainLayerType, setTerrainLayerType] = useState<TerrainLayerType>("lrm");
  const [lrmSigma, setLrmSigma] = useState(4.0);
  const [anomalyZ, setAnomalyZ] = useState(2.1);
  const [uploadedDem, setUploadedDem] = useState<{
    dem_id: string;
    filename: string;
    bbox: BoundingBox;
  } | null>(null);

  // Triangulation & Sites
  const [userSites, setUserSites] = useState<SiteRecord[]>([]);
  const [osmSites, setOsmSites] = useState<SiteRecord[]>([]);
  const [registerSites, setRegisterSites] = useState<SiteRecord[]>([]);
  const [epochFilter, setEpochFilter] = useState("All");

  // Results & UI state
  const [drawerTab, setDrawerTab] = useState<DrawerTab>("apm");
  const [apmResult, setApmResult] = useState<APMResult | null>(null);
  const [triResult, setTriResult] = useState<TriangulationResult | null>(null);
  const [terrainResult, setTerrainResult] = useState<TerrainAnalyzeResult | null>(null);
  const [inspected, setInspected] = useState<InspectPointResponse | null>(null);
  const [report, setReport] = useState<ReportResponse | null>(null);

  const [busyTask, setBusyTask] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Combined active sites (user + preset + GeoSrbija + OSM)
  const combinedSites = useMemo(() => {
    const mapByKey = new Map<string, SiteRecord>();
    for (const s of [...userSites, ...registerSites, ...osmSites]) {
      mapByKey.set(`${s.name.toLowerCase()}_${s.lat.toFixed(4)}_${s.lon.toFixed(4)}`, s);
    }
    return Array.from(mapByKey.values());
  }, [userSites, registerSites, osmSites]);

  const availableEpochs = useMemo(() => {
    const set = new Set<string>(["All"]);
    combinedSites.forEach((s) => {
      if (s.epoch) set.add(s.epoch);
    });
    return Array.from(set);
  }, [combinedSites]);

  const epochSummary = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of combinedSites) {
      const k = s.epoch || "Unknown";
      counts.set(k, (counts.get(k) || 0) + 1);
    }
    const total = combinedSites.length || 1;
    return Array.from(counts.entries())
      .map(([epoch, count]) => ({
        epoch,
        count,
        percent: Math.round((count / total) * 1000) / 10,
      }))
      .sort((a, b) => b.count - a.count);
  }, [combinedSites]);

  // Load presets on mount
  useEffect(() => {
    fetchPresets()
      .then((list) => {
        setPresets(list);
        const defaultPreset =
          list.find((preset) => preset.id === SMEDEREVSKA_PALANKA_PRESET.id) ?? list[0];
        if (defaultPreset) {
          setSelectedPresetId(defaultPreset.id);
          setRegionName(defaultPreset.name);
          setBbox(defaultPreset.bbox);
          setUserSites(defaultPreset.sample_sites);
          setCrsOverride(defaultPreset.crs_hint || "");
        }
      })
      .catch(() => {
        // Non-fatal if backend starts slightly after frontend
      });
  }, []);

  // Initialize MapLibre map once
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: mapContainerRef.current,
      style: BASE_MAP_STYLE,
      center: [20.958, 44.373],
      zoom: 9.1,
    });

    map.addControl(new maplibregl.NavigationControl(), "top-right");
    map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");

    const addDataLayers = () => {
      if (map.getSource("aoi-box")) {
        setMapReady(true);
        return;
      }
      // Vector overlay sources
      map.addSource("aoi-box", { type: "geojson", data: bboxToGeoJSON(DEFAULT_BBOX) });
      map.addSource("water-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("builtup-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("tri-net-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("tri-zones-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("clusters-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("anomalies-src", { type: "geojson", data: EMPTY_FC });
      map.addSource("sites-src", { type: "geojson", data: EMPTY_FC });

      // AOI outline
      map.addLayer({
        id: "aoi-outline",
        type: "line",
        source: "aoi-box",
        paint: { "line-color": "#f59e0b", "line-width": 2, "line-dasharray": [4, 2] },
      });

      // Built-up exclusion mask
      map.addLayer({
        id: "builtup-fill",
        type: "fill",
        source: "builtup-src",
        paint: { "fill-color": "#94a3b8", "fill-opacity": 0.28 },
      });

      // Hydrography lines & water
      map.addLayer({
        id: "water-line",
        type: "line",
        source: "water-src",
        paint: { "line-color": "#38bdf8", "line-width": 1.8, "line-opacity": 0.85 },
      });

      // Delaunay mesh
      map.addLayer({
        id: "tri-edges",
        type: "line",
        source: "tri-net-src",
        paint: { "line-color": "#c084fc", "line-width": 1.6, "line-opacity": 0.8 },
      });

      // Triangulation potential zones
      map.addLayer({
        id: "tri-zones",
        type: "circle",
        source: "tri-zones-src",
        paint: {
          "circle-radius": 8,
          "circle-color": "#a855f7",
          "circle-opacity": 0.85,
          "circle-stroke-width": 2,
          "circle-stroke-color": "#faf5ff",
        },
      });

      // High-potential APM cluster centers
      map.addLayer({
        id: "apm-clusters",
        type: "circle",
        source: "clusters-src",
        paint: {
          "circle-radius": 7,
          "circle-color": "#ef4444",
          "circle-opacity": 0.9,
          "circle-stroke-width": 2,
          "circle-stroke-color": "#fef08a",
        },
      });

      // Micro-relief anomalies
      map.addLayer({
        id: "relief-anomalies",
        type: "circle",
        source: "anomalies-src",
        paint: {
          "circle-radius": 6,
          "circle-color": [
            "match",
            ["get", "kind"],
            "positive_mound",
            "#fb923c",
            "#38bdf8",
          ],
          "circle-stroke-width": 1.5,
          "circle-stroke-color": "#0b111e",
        },
      });

      // Known sites
      map.addLayer({
        id: "sites-circles",
        type: "circle",
        source: "sites-src",
        paint: {
          "circle-radius": 6.5,
          "circle-color": "#f59e0b",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#0b111e",
        },
      });

      setMapReady(true);
    };

    map.on("load", addDataLayers);
    map.on("style.load", addDataLayers);

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Basemap visibility sync
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const hasStandardBasemaps = Boolean(map.getSource("base-osm"));
    if (basemap === "historical" && hasStandardBasemaps) {
      setMapReady(false);
      map.setStyle(HISTORICAL_STYLE_URL, { diff: false });
      return;
    }
    if (basemap !== "historical" && !hasStandardBasemaps) {
      setMapReady(false);
      map.setStyle(BASE_MAP_STYLE, { diff: false });
      return;
    }
    if (basemap === "historical") return;
    map.setLayoutProperty("layer-osm", "visibility", basemap === "osm" ? "visible" : "none");
    map.setLayoutProperty("layer-topo", "visibility", basemap === "topo" ? "visible" : "none");
    map.setLayoutProperty("layer-sat", "visibility", basemap === "satellite" ? "visible" : "none");
  }, [basemap, mapReady]);

  // AOI box & Sites sync
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    (map.getSource("aoi-box") as maplibregl.GeoJSONSource | undefined)?.setData(bboxToGeoJSON(bbox));
    (map.getSource("sites-src") as maplibregl.GeoJSONSource | undefined)?.setData(
      sitesToGeoJSON(combinedSites)
    );
  }, [bbox, combinedSites, mapReady]);

  // Layer visibility sync
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const setVis = (id: string, visible: boolean) => {
      if (map.getLayer(id)) {
        map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
      }
    };
    setVis("apm-raster-layer", showApmLayer && Boolean(apmResult));
    setVis("apm-clusters", showApmLayer && Boolean(apmResult));
    setVis("terrain-raster-layer", showTerrainLayer && Boolean(terrainResult));
    setVis("relief-anomalies", showTerrainLayer && Boolean(terrainResult));
    setVis("water-line", showWaterLayer);
    setVis("builtup-fill", showBuiltupLayer);
    setVis("tri-edges", showTriLayer);
    setVis("tri-zones", showTriLayer);
    setVis("sites-circles", showSitesLayer);
  }, [
    mapReady,
    showApmLayer,
    showTerrainLayer,
    showWaterLayer,
    showBuiltupLayer,
    showTriLayer,
    showSitesLayer,
    apmResult,
    terrainResult,
  ]);

  // Raster opacity sync
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    if (map.getLayer("apm-raster-layer")) {
      map.setPaintProperty("apm-raster-layer", "raster-opacity", rasterOpacity);
    }
    if (map.getLayer("terrain-raster-layer")) {
      map.setPaintProperty("terrain-raster-layer", "raster-opacity", rasterOpacity);
    }
  }, [rasterOpacity, mapReady]);

  // Map click -> Point inspection
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const onClick = async (e: maplibregl.MapMouseEvent) => {
      if (!apmResult) return;
      try {
        const res = await inspectPoint(apmResult.analysis_id, e.lngLat.lat, e.lngLat.lng);
        setInspected(res);
      } catch {
        // Ignore stale session click
      }
    };
    map.on("click", onClick);
    return () => {
      map.off("click", onClick);
    };
  }, [mapReady, apmResult]);

  // Update APM raster & vector sources when apmResult changes
  const syncApmToMap = (res: APMResult) => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const coords = res.image_coordinates as [
      [number, number],
      [number, number],
      [number, number],
      [number, number],
    ];
    const existing = map.getSource("apm-raster") as maplibregl.ImageSource | undefined;
    if (existing) {
      existing.updateImage({ url: res.raster_data_url, coordinates: coords });
    } else {
      map.addSource("apm-raster", {
        type: "image",
        url: res.raster_data_url,
        coordinates: coords,
      });
      map.addLayer(
        {
          id: "apm-raster-layer",
          type: "raster",
          source: "apm-raster",
          paint: { "raster-opacity": rasterOpacity, "raster-resampling": "nearest" },
        },
        "aoi-outline"
      );
    }
    (map.getSource("water-src") as maplibregl.GeoJSONSource | undefined)?.setData(res.water_geojson);
    (map.getSource("builtup-src") as maplibregl.GeoJSONSource | undefined)?.setData(
      res.builtup_geojson
    );
    (map.getSource("clusters-src") as maplibregl.GeoJSONSource | undefined)?.setData(
      res.clusters_geojson
    );
  };

  const syncTerrainToMap = (res: TerrainAnalyzeResult) => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const coords = res.image_coordinates as [
      [number, number],
      [number, number],
      [number, number],
      [number, number],
    ];
    const existing = map.getSource("terrain-raster") as maplibregl.ImageSource | undefined;
    if (existing) {
      existing.updateImage({ url: res.raster_data_url, coordinates: coords });
    } else {
      map.addSource("terrain-raster", {
        type: "image",
        url: res.raster_data_url,
        coordinates: coords,
      });
      map.addLayer(
        {
          id: "terrain-raster-layer",
          type: "raster",
          source: "terrain-raster",
          paint: { "raster-opacity": rasterOpacity },
        },
        "aoi-outline"
      );
    }
    (map.getSource("anomalies-src") as maplibregl.GeoJSONSource | undefined)?.setData(
      res.anomalies_geojson
    );
  };

  const flyToBbox = (target: BoundingBox) => {
    mapRef.current?.fitBounds(
      [
        [target.west, target.south],
        [target.east, target.north],
      ],
      { padding: 36, duration: 700 }
    );
  };

  const flyToPoint = (lat: number, lon: number) => {
    mapRef.current?.flyTo({ center: [lon, lat], zoom: 14.2, duration: 700 });
  };

  const handleSelectPreset = (id: string) => {
    setSelectedPresetId(id);
    const p = presets.find((item) => item.id === id);
    if (!p) return;
    setRegionName(p.name);
    setBbox(p.bbox);
    setUserSites(p.sample_sites);
    setOsmSites([]);
    setRegisterSites([]);
    setCrsOverride(p.crs_hint || "");
    setCoordInput(
      `${((p.bbox.south + p.bbox.north) / 2).toFixed(4)}, ${((p.bbox.west + p.bbox.east) / 2).toFixed(4)}`
    );
    flyToBbox(p.bbox);
  };

  const handleJumpCoords = () => {
    const parts = coordInput.split(/[,\s]+/).filter(Boolean).map(Number);
    if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) {
      setErrorMsg("Enter coordinates as 'lat, lon' (for example: 44.635, 22.670).");
      return;
    }
    const [lat, lon] = parts;
    if (lat < -84 || lat > 84 || lon < -179 || lon > 179) {
      setErrorMsg("Coordinates out of valid range.");
      return;
    }
    const nextBbox: BoundingBox = {
      south: Number((lat - 0.055).toFixed(5)),
      north: Number((lat + 0.055).toFixed(5)),
      west: Number((lon - 0.085).toFixed(5)),
      east: Number((lon + 0.085).toFixed(5)),
    };
    setErrorMsg(null);
    setRegionName(`Custom (${lat.toFixed(3)}, ${lon.toFixed(3)})`);
    setBbox(nextBbox);
    flyToBbox(nextBbox);
  };

  const handleLockViewportAoi = () => {
    const map = mapRef.current;
    if (!map) return;
    const b = map.getBounds();
    const center = b.getCenter();
    let halfLat = (b.getNorth() - b.getSouth()) * 0.44;
    let halfLon = (b.getEast() - b.getWest()) * 0.44;
    halfLat = Math.min(0.32, Math.max(0.015, halfLat));
    halfLon = Math.min(0.45, Math.max(0.02, halfLon));
    const nextBbox: BoundingBox = {
      south: Number((center.lat - halfLat).toFixed(5)),
      north: Number((center.lat + halfLat).toFixed(5)),
      west: Number((center.lng - halfLon).toFixed(5)),
      east: Number((center.lng + halfLon).toFixed(5)),
    };
    setBbox(nextBbox);
    setRegionName(`Viewport (${center.lat.toFixed(3)}, ${center.lng.toFixed(3)})`);
    setCoordInput(`${center.lat.toFixed(4)}, ${center.lng.toFixed(4)}`);
    setErrorMsg(null);
  };

  const handleRunAll = async () => {
    setErrorMsg(null);
    setBusyTask("Running APM scoring, triangulation & terrain micro-relief...");
    try {
      const apm = await runAPM({
        bbox,
        weights,
        mask_builtup: maskBuiltup,
        min_display_tier: minDisplayTier,
        ideal_water_dist_m: idealWaterDist,
        max_slope_deg: maxSlopeDeg,
        crs_override: crsOverride || null,
        dem_id: uploadedDem?.dem_id || null,
        use_osm_overpass: useOsmOverpass,
        use_live_dem: useLiveDem,
        include_serbia_register: includeSerbiaRegister,
        serbia_archaeological_only: serbiaArchOnly,
        sites: userSites,
      });
      setApmResult(apm);
      setOsmSites(apm.osm_sites);
      setRegisterSites(apm.register_sites || []);
      setShowApmLayer(true);
      syncApmToMap(apm);

      const mergedSites = [...userSites, ...(apm.register_sites || []), ...apm.osm_sites];
      const tri = await runTriangulation({
        bbox,
        sites: mergedSites,
        analysis_id: apm.analysis_id,
        epoch_filter: epochFilter === "All" ? null : epochFilter,
        crs_override: crsOverride || null,
      });
      setTriResult(tri);
      const map = mapRef.current;
      if (map && mapReady) {
        (map.getSource("tri-net-src") as maplibregl.GeoJSONSource | undefined)?.setData(
          tri.network_geojson
        );
        (map.getSource("tri-zones-src") as maplibregl.GeoJSONSource | undefined)?.setData(
          tri.zones_geojson
        );
      }

      const terr = await analyzeTerrain({
        bbox,
        layer: terrainLayerType,
        azimuth_deg: 315,
        altitude_deg: 45,
        lrm_sigma_px: lrmSigma,
        anomaly_z_threshold: anomalyZ,
        dem_id: uploadedDem?.dem_id || null,
        use_live_dem: useLiveDem,
        crs_override: crsOverride || null,
      });
      setTerrainResult(terr);
      syncTerrainToMap(terr);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setBusyTask(null);
    }
  };

  const handleRunTerrainOnly = async (nextLayer?: TerrainLayerType) => {
    const activeLayer = nextLayer || terrainLayerType;
    setTerrainLayerType(activeLayer);
    setErrorMsg(null);
    setBusyTask(`Rendering ${activeLayer.toUpperCase()} terrain layer...`);
    try {
      const terr = await analyzeTerrain({
        bbox,
        layer: activeLayer,
        azimuth_deg: 315,
        altitude_deg: 45,
        lrm_sigma_px: lrmSigma,
        anomaly_z_threshold: anomalyZ,
        dem_id: uploadedDem?.dem_id || null,
        use_live_dem: useLiveDem,
        crs_override: crsOverride || null,
      });
      setTerrainResult(terr);
      setShowTerrainLayer(true);
      setShowApmLayer(false);
      syncTerrainToMap(terr);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Terrain analysis failed");
    } finally {
      setBusyTask(null);
    }
  };

  const handleSitesUpload = async (file: File | undefined) => {
    if (!file) return;
    setErrorMsg(null);
    setBusyTask(`Importing sites from ${file.name}...`);
    try {
      const res = await uploadSitesFile(file);
      setUserSites((prev) => [...prev, ...res.sites]);
      if (res.sites.length > 0) {
        const lats = res.sites.map((s) => s.lat);
        const lons = res.sites.map((s) => s.lon);
        const minLat = Math.min(...lats);
        const maxLat = Math.max(...lats);
        const minLon = Math.min(...lons);
        const maxLon = Math.max(...lons);
        const pad = 0.025;
        const nextBbox: BoundingBox = {
          south: Number((minLat - pad).toFixed(5)),
          north: Number((maxLat + pad).toFixed(5)),
          west: Number((minLon - pad).toFixed(5)),
          east: Number((maxLon + pad).toFixed(5)),
        };
        if (nextBbox.north - nextBbox.south <= 0.7 && nextBbox.east - nextBbox.west <= 0.95) {
          setBbox(nextBbox);
          flyToBbox(nextBbox);
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Site upload failed");
    } finally {
      setBusyTask(null);
    }
  };

  const handleDemUpload = async (file: File | undefined) => {
    if (!file) return;
    setErrorMsg(null);
    setBusyTask(`Uploading GeoTIFF DEM ${file.name}...`);
    try {
      const meta = await uploadDemFile(file);
      setUploadedDem({ dem_id: meta.dem_id, filename: meta.filename, bbox: meta.bbox });
      if (meta.bbox.north - meta.bbox.south <= 0.7 && meta.bbox.east - meta.bbox.west <= 0.95) {
        setBbox(meta.bbox);
        flyToBbox(meta.bbox);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "GeoTIFF upload failed");
    } finally {
      setBusyTask(null);
    }
  };

  const handleLoadSerbiaRegister = async () => {
    setErrorMsg(null);
    setBusyTask("Loading official GeoSrbija heritage register for AOI...");
    try {
      const res = await fetchSerbiaHeritageInAoi({
        bbox,
        archaeological_only: serbiaArchOnly,
      });
      setRegisterSites(res.sites);
      if (res.warnings.length > 0) {
        setErrorMsg(res.warnings.join(" "));
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "GeoSrbija load failed");
    } finally {
      setBusyTask(null);
    }
  };

  const handleGenerateReport = async () => {
    setErrorMsg(null);
    setBusyTask("Compiling archaeological landscape report...");
    try {
      const rep = await generateReport({
        title: `APM Landscape Report — ${regionName}`,
        region_name: regionName,
        bbox,
        sites: combinedSites,
        apm_result: apmResult,
        triangulation_result: triResult,
        terrain_result: terrainResult,
      });
      setReport(rep);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Report generation failed");
    } finally {
      setBusyTask(null);
    }
  };

  return (
    <div className="app-shell">
      {/* Top Bar */}
      <header className="topbar">
        <div className="brand">
          <div className="brand-badge">APM</div>
          <div>
            <h1>APM Spatial Workbench</h1>
            <span>
              Probability Raster &bull; Delaunay Triangulation &bull; DEM Micro-Relief &bull;
              Corpus Reports
            </span>
          </div>
        </div>

        <div className="topbar-controls">
          <button
            type="button"
            className="btn-secondary"
            onClick={handleLockViewportAoi}
            title="Set Area of Interest to current map center"
          >
            <Crosshair size={14} /> Set AOI to Map View
          </button>
          <button
            type="button"
            className="btn-primary"
            disabled={Boolean(busyTask)}
            onClick={handleRunAll}
          >
            <Play size={14} /> {busyTask ? "Processing..." : "Run APM Analysis"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={Boolean(busyTask)}
            onClick={handleGenerateReport}
          >
            <FileText size={14} /> Export Report
          </button>
        </div>
      </header>

      <div className="workspace">
        {/* Left Sidebar */}
        <aside className="sidebar">
          {errorMsg && <div className="error-box">{errorMsg}</div>}
          {busyTask && <div className="warning-box">{busyTask}</div>}

          {/* Region & AOI */}
          <section className="card">
            <div className="card-title">
              <span className="card-title-left">
                <Compass size={14} className="accent-icon" /> Region &amp; AOI
              </span>
            </div>

            <label className="field">
              Region Preset (or pan map anywhere)
              <select
                value={selectedPresetId}
                onChange={(e) => handleSelectPreset(e.target.value)}
              >
                {presets.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              Jump to Coordinates (lat, lon)
              <div className="row-gap">
                <input
                  type="text"
                  value={coordInput}
                  onChange={(e) => setCoordInput(e.target.value)}
                  placeholder="44.635, 22.670"
                />
                <button type="button" className="btn-secondary" onClick={handleJumpCoords}>
                  Go
                </button>
              </div>
            </label>

            <label className="field">
              Metric Projection Override
              <select value={crsOverride} onChange={(e) => setCrsOverride(e.target.value)}>
                <option value="">Auto UTM Zone (Global)</option>
                <option value="EPSG:3909">EPSG:3909 — MGI 1901 / Balkans Zone 7 (Serbia)</option>
                <option value="EPSG:32634">EPSG:32634 — UTM 34N (Serbia / Balkans)</option>
                <option value="EPSG:3844">EPSG:3844 — Stereo 70 (Romania)</option>
                <option value="EPSG:32635">EPSG:32635 — UTM 35N (Eastern Europe)</option>
              </select>
            </label>

            <div className="row-between" style={{ fontSize: 11, color: "#94a3b8" }}>
              <span>
                AOI: {bbox.south.toFixed(3)}..{bbox.north.toFixed(3)}°N
              </span>
              <span>
                {bbox.west.toFixed(3)}..{bbox.east.toFixed(3)}°E
              </span>
            </div>
          </section>

          {/* APM Factor Weights */}
          <section className="card">
            <div className="card-title">
              <span className="card-title-left">
                <Sliders size={14} className="accent-icon" /> APM Model Weights
              </span>
            </div>

            {(
              [
                ["water_proximity", "Water Proximity", weights.water_proximity],
                ["slope", "Slope Favorability", weights.slope],
                ["topographic_prominence", "Terrace / TPI", weights.topographic_prominence],
                ["aspect", "Solar Aspect (S/SE)", weights.aspect],
                ["site_corridor", "Known Site Corridor", weights.site_corridor],
              ] as const
            ).map(([key, label, val]) => (
              <label key={key} className="field">
                <span className="row-between">
                  <span>{label}</span>
                  <strong>{Math.round(val * 100)}%</strong>
                </span>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.02}
                  value={val}
                  onChange={(e) =>
                    setWeights((prev) => ({ ...prev, [key]: Number(e.target.value) }))
                  }
                />
              </label>
            ))}

            <div className="row-gap">
              <label className="field" style={{ flex: 1 }}>
                Ideal Water (m)
                <input
                  type="number"
                  min={25}
                  max={2000}
                  value={idealWaterDist}
                  onChange={(e) => setIdealWaterDist(Number(e.target.value) || 250)}
                />
              </label>
              <label className="field" style={{ flex: 1 }}>
                Max Slope (°)
                <input
                  type="number"
                  min={3}
                  max={45}
                  value={maxSlopeDeg}
                  onChange={(e) => setMaxSlopeDeg(Number(e.target.value) || 18)}
                />
              </label>
            </div>

            <label className="field">
              Score Display Threshold
              <select
                value={minDisplayTier}
                onChange={(e) => setMinDisplayTier(Number(e.target.value))}
              >
                <option value={1}>Show All Classes (1.0 – 5.0)</option>
                <option value={3}>Moderate &amp; Above (&ge; 3.0)</option>
                <option value={4}>APM Report Standard (&ge; 4.0 only)</option>
                <option value={4.5}>Prime Zones Only (&ge; 4.5)</option>
              </select>
            </label>

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={maskBuiltup}
                onChange={(e) => setMaskBuiltup(e.target.checked)}
              />
              Exclude Modern Built-up Zones (OSM)
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={useOsmOverpass}
                onChange={(e) => setUseOsmOverpass(e.target.checked)}
              />
              Live OpenStreetMap Overpass Context
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={useLiveDem}
                onChange={(e) => setUseLiveDem(e.target.checked)}
              />
              Live Terrarium Elevation Tiles
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={includeSerbiaRegister}
                onChange={(e) => setIncludeSerbiaRegister(e.target.checked)}
              />
              Serbia Official Heritage Register (GeoSrbija)
            </label>
            <label className="checkbox-row" style={{ paddingLeft: 18 }}>
              <input
                type="checkbox"
                checked={serbiaArchOnly}
                onChange={(e) => setSerbiaArchOnly(e.target.checked)}
              />
              Archaeological Sites Only (АН)
            </label>
          </section>

          {/* Data Uploaders */}
          <section className="card">
            <div className="card-title">
              <span className="card-title-left">
                <Upload size={14} className="accent-icon" /> Custom GIS Data
              </span>
            </div>

            <button
              type="button"
              className="btn-secondary"
              disabled={Boolean(busyTask)}
              onClick={handleLoadSerbiaRegister}
            >
              <MapPin size={13} /> Load GeoSrbija Register in AOI
            </button>

            <label className="field">
              Upload Sites (.geojson, .csv)
              <input
                type="file"
                accept=".geojson,.json,.csv"
                onChange={(e) => handleSitesUpload(e.target.files?.[0])}
              />
            </label>

            <label className="field">
              Upload LiDAR / DTM GeoTIFF (.tif)
              <input
                type="file"
                accept=".tif,.tiff"
                onChange={(e) => handleDemUpload(e.target.files?.[0])}
              />
            </label>

            {uploadedDem && (
              <div className="row-between" style={{ fontSize: 11 }}>
                <span className="badge badge-info">{uploadedDem.filename}</span>
                <button
                  type="button"
                  className="btn-tab"
                  onClick={() => setUploadedDem(null)}
                >
                  Clear
                </button>
              </div>
            )}

            <div className="row-between" style={{ fontSize: 11, color: "#94a3b8" }}>
              <span>Active sites: {combinedSites.length}</span>
              {userSites.length > 0 && (
                <button
                  type="button"
                  className="btn-tab"
                  onClick={() => {
                    setUserSites([]);
                    setOsmSites([]);
                    setRegisterSites([]);
                  }}
                >
                  Clear Sites
                </button>
              )}
            </div>
          </section>
        </aside>

        {/* Center Interactive Map */}
        <main className="map-stage">
          <div ref={mapContainerRef} className="map-container" />

          {/* Floating Layer Controls */}
          <div className="map-overlay-top">
            <div className="map-pill-bar">
              {(["topo", "osm", "satellite", "historical"] as const).map((b) => (
                <button
                  key={b}
                  type="button"
                  className={`layer-toggle ${basemap === b ? "active" : ""}`}
                  onClick={() => setBasemap(b)}
                  title={
                    b === "historical"
                      ? "Open historical map features; not a scanned archival sheet"
                      : undefined
                  }
                >
                  {b === "topo"
                    ? "Topo"
                    : b === "osm"
                      ? "Streets"
                      : b === "satellite"
                        ? "Satellite"
                        : "Historic data"}
                </button>
              ))}
              <a
                className="layer-toggle"
                href={ARCANUM_THIRD_SURVEY_URL}
                target="_blank"
                rel="noreferrer"
                title="Open the 1869–1887 Third Military Survey in Arcanum Maps; high-resolution access requires a subscription"
              >
                1869–1887 map ↗
              </a>
            </div>

            <div className="map-pill-bar">
              <button
                type="button"
                className={`layer-toggle ${showApmLayer ? "active" : ""}`}
                onClick={() => {
                  setShowApmLayer((v) => !v);
                  if (!showApmLayer) setShowTerrainLayer(false);
                }}
              >
                <Layers size={12} /> APM Raster
              </button>
              <button
                type="button"
                className={`layer-toggle ${showTerrainLayer ? "active" : ""}`}
                onClick={() => {
                  setShowTerrainLayer((v) => !v);
                  if (!showTerrainLayer) setShowApmLayer(false);
                }}
              >
                <Mountain size={12} /> Relief
              </button>
              <button
                type="button"
                className={`layer-toggle ${showWaterLayer ? "active" : ""}`}
                onClick={() => setShowWaterLayer((v) => !v)}
              >
                Water
              </button>
              <button
                type="button"
                className={`layer-toggle ${showBuiltupLayer ? "active" : ""}`}
                onClick={() => setShowBuiltupLayer((v) => !v)}
              >
                Built-up
              </button>
              <button
                type="button"
                className={`layer-toggle ${showTriLayer ? "active" : ""}`}
                onClick={() => setShowTriLayer((v) => !v)}
              >
                Triangulation
              </button>
              <button
                type="button"
                className={`layer-toggle ${showSitesLayer ? "active" : ""}`}
                onClick={() => setShowSitesLayer((v) => !v)}
              >
                Sites
              </button>
              <input
                type="range"
                min={0.2}
                max={1}
                step={0.05}
                value={rasterOpacity}
                onChange={(e) => setRasterOpacity(Number(e.target.value))}
                style={{ width: 68 }}
                title="Raster opacity"
              />
            </div>
          </div>

          {/* Score Tier Legend */}
          <div className="map-legend">
            <div className="legend-title">APM Probability Classes</div>
            {TIER_LEGEND.map((item) => (
              <div key={item.label} className="legend-row">
                <span>
                  <span className="legend-swatch" style={{ background: item.color }} />
                  {item.label}
                </span>
              </div>
            ))}
            <div className="legend-row" style={{ marginTop: 6, color: "#94a3b8" }}>
              <span>Click inside AOI to inspect cell</span>
            </div>
            <div className="legend-row" style={{ marginTop: 6, color: "#94a3b8" }}>
              <span>
                Historic data: OpenHistoricalMap (not a scanned map). Archival 1869–1887 map
                opens in Arcanum.
              </span>
            </div>
          </div>

          {/* Click-to-Inspect Cell Popup */}
          {inspected && inspected.in_bounds && (
            <div className="inspector-card">
              <div className="row-between">
                <strong style={{ fontSize: 12 }}>
                  Cell Inspection ({inspected.lat.toFixed(4)}, {inspected.lon.toFixed(4)})
                </strong>
                <button
                  type="button"
                  className="btn-icon"
                  onClick={() => setInspected(null)}
                  title="Close inspector"
                >
                  &times;
                </button>
              </div>
              <div className="row-between" style={{ marginTop: 6 }}>
                <span className="badge badge-gold">
                  Tier {inspected.apm_tier} &bull; Score {inspected.apm_score}/100
                </span>
                {inspected.is_builtup_masked && (
                  <span className="badge badge-red">Built-up Masked</span>
                )}
              </div>
              <div className="inspector-grid">
                <div className="metric-box">
                  <span>Elevation</span>
                  <strong>{inspected.elevation_m} m</strong>
                </div>
                <div className="metric-box">
                  <span>Slope / Aspect</span>
                  <strong>
                    {inspected.slope_deg}° {inspected.aspect_cardinal}
                  </strong>
                </div>
                <div className="metric-box">
                  <span>Water Distance</span>
                  <strong>{inspected.water_distance_m} m</strong>
                </div>
                <div className="metric-box">
                  <span>Rel. Prominence (TPI)</span>
                  <strong>
                    {(inspected.tpi_m ?? 0) >= 0 ? `+${inspected.tpi_m}` : inspected.tpi_m} m
                  </strong>
                </div>
              </div>
            </div>
          )}
        </main>

        {/* Right Analytics Drawer */}
        <aside className="drawer">
          <div className="drawer-tabs">
            <button
              type="button"
              className={`btn-tab ${drawerTab === "apm" ? "active" : ""}`}
              onClick={() => setDrawerTab("apm")}
            >
              APM
            </button>
            <button
              type="button"
              className={`btn-tab ${drawerTab === "triangulation" ? "active" : ""}`}
              onClick={() => setDrawerTab("triangulation")}
            >
              Network
            </button>
            <button
              type="button"
              className={`btn-tab ${drawerTab === "terrain" ? "active" : ""}`}
              onClick={() => setDrawerTab("terrain")}
            >
              Relief
            </button>
            <button
              type="button"
              className={`btn-tab ${drawerTab === "corpus" ? "active" : ""}`}
              onClick={() => setDrawerTab("corpus")}
            >
              Corpus
            </button>
          </div>

          {/* TAB 1: APM SUMMARY */}
          {drawerTab === "apm" && (
            <>
              {!apmResult ? (
                <div className="card">
                  <div className="card-title">
                    <span className="card-title-left">
                      <Layers size={14} className="accent-icon" /> Ready to Model
                    </span>
                  </div>
                  <p style={{ margin: 0, color: "#94a3b8", lineHeight: 1.5 }}>
                    Click <strong>Run APM Analysis</strong> in the top bar to fetch elevation,
                    hydrography, and built-up exclusion layers for{" "}
                    <strong>{regionName}</strong>.
                  </p>
                </div>
              ) : (
                <>
                  {apmResult.warnings.length > 0 && (
                    <div className="warning-box">
                      {apmResult.warnings.map((w, i) => (
                        <div key={i}>
                          <TriangleAlert size={11} /> {w}
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="kpi-grid">
                    <div className="kpi-card">
                      <span>High Potential (&ge;4.0)</span>
                      <strong>
                        {apmResult.high_potential_area_ha.toLocaleString()} ha (
                        {apmResult.high_potential_percent}%)
                      </strong>
                    </div>
                    <div className="kpi-card">
                      <span>Total AOI / Grid</span>
                      <strong>
                        {apmResult.total_area_ha.toLocaleString()} ha ({apmResult.pixel_size_m}m)
                      </strong>
                    </div>
                    <div className="kpi-card">
                      <span>DEM Source</span>
                      <strong style={{ fontSize: 12 }}>{apmResult.dem_source}</strong>
                    </div>
                    <div className="kpi-card">
                      <span>CRS / Built-up Mask</span>
                      <strong style={{ fontSize: 12 }}>
                        {apmResult.crs} ({apmResult.masked_builtup_percent}%)
                      </strong>
                    </div>
                  </div>

                  <section className="card">
                    <div className="card-title">Score Class Distribution</div>
                    {apmResult.tier_stats.map((st) => (
                      <div key={st.tier} className="bar-row">
                        <div className="row-between">
                          <span>{st.tier}</span>
                          <span>
                            {st.area_ha} ha ({st.percent}%)
                          </span>
                        </div>
                        <div className="bar-track">
                          <div
                            className="bar-fill"
                            style={{
                              width: `${Math.min(100, st.percent)}%`,
                              background: st.color_hex,
                            }}
                          />
                        </div>
                      </div>
                    ))}
                  </section>

                  <section className="card">
                    <div className="card-title">
                      <span>Top High-Potential Zones (&ge; 4.0)</span>
                      <span className="badge badge-gold">{apmResult.clusters.length}</span>
                    </div>
                    <div className="list-scroll">
                      {apmResult.clusters.length === 0 ? (
                        <span style={{ color: "#94a3b8" }}>
                          No clusters met Class &ge; 4.0 threshold under current weights.
                        </span>
                      ) : (
                        apmResult.clusters.map((cl) => (
                          <button
                            key={cl.cluster_id}
                            type="button"
                            className="item-row"
                            onClick={() => flyToPoint(cl.lat, cl.lon)}
                          >
                            <div className="row-between">
                              <strong>
                                Zone #{cl.cluster_id} &bull; Tier {cl.tier}
                              </strong>
                              <span className="badge badge-gold">Peak {cl.peak_score}</span>
                            </div>
                            <div
                              className="row-between"
                              style={{ fontSize: 11, color: "#94a3b8" }}
                            >
                              <span>
                                {cl.area_ha} ha &bull; {cl.mean_elevation_m}m elev
                              </span>
                              <span>
                                {cl.mean_slope_deg}° slope &bull; {cl.mean_water_dist_m}m water
                              </span>
                            </div>
                          </button>
                        ))
                      )}
                    </div>
                  </section>
                </>
              )}
            </>
          )}

          {/* TAB 2: TRIANGULATION */}
          {drawerTab === "triangulation" && (
            <section className="card">
              <div className="card-title">
                <span className="card-title-left">
                  <Network size={14} className="accent-icon" /> Site Triangulation
                </span>
                {triResult && (
                  <span className="badge badge-info">
                    {triResult.triangle_count} triangles
                  </span>
                )}
              </div>

              <label className="field">
                Filter Sites by Epoch
                <select value={epochFilter} onChange={(e) => setEpochFilter(e.target.value)}>
                  {availableEpochs.map((ep) => (
                    <option key={ep} value={ep}>
                      {ep}
                    </option>
                  ))}
                </select>
              </label>

              {triResult?.warnings.map((w, i) => (
                <div key={i} className="warning-box">
                  {w}
                </div>
              ))}

              <div className="list-scroll" style={{ maxHeight: 360 }}>
                {!triResult || triResult.potential_zones.length === 0 ? (
                  <span style={{ color: "#94a3b8" }}>
                    Run APM analysis with at least 3 sites to map Delaunay network gaps.
                  </span>
                ) : (
                  triResult.potential_zones.map((z) => (
                    <button
                      key={z.zone_id}
                      type="button"
                      className="item-row"
                      onClick={() => flyToPoint(z.lat, z.lon)}
                    >
                      <div className="row-between">
                        <strong>Gap Zone #{z.zone_id}</strong>
                        <span className="badge badge-gold">Priority {z.priority_score}</span>
                      </div>
                      <span style={{ fontSize: 11, color: "#cbd5e1" }}>
                        {z.connecting_sites.join(" — ")}
                      </span>
                      <span style={{ fontSize: 11, color: "#94a3b8" }}>
                        Radius: {z.circumradius_m}m &bull; APM Mean: {z.apm_mean_score}
                      </span>
                    </button>
                  ))
                )}
              </div>
            </section>
          )}

          {/* TAB 3: TERRAIN / MICRO-RELIEF */}
          {drawerTab === "terrain" && (
            <section className="card">
              <div className="card-title">
                <span className="card-title-left">
                  <Mountain size={14} className="accent-icon" /> Terrain &amp; Micro-Relief
                </span>
              </div>

              <div className="row-gap" style={{ flexWrap: "wrap" }}>
                {(
                  [
                    ["lrm", "LRM Anomalies"],
                    ["hillshade", "Hillshade"],
                    ["slope", "Slope (°)"],
                    ["tpi", "TPI Relief"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={`btn-tab ${terrainLayerType === id ? "active" : ""}`}
                    onClick={() => handleRunTerrainOnly(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <label className="field">
                <span className="row-between">
                  <span>LRM Smoothing Kernel (px)</span>
                  <strong>{lrmSigma}</strong>
                </span>
                <input
                  type="range"
                  min={1.5}
                  max={12}
                  step={0.5}
                  value={lrmSigma}
                  onChange={(e) => setLrmSigma(Number(e.target.value))}
                />
              </label>

              <label className="field">
                <span className="row-between">
                  <span>Anomaly Z-Score Threshold</span>
                  <strong>{anomalyZ}</strong>
                </span>
                <input
                  type="range"
                  min={1.2}
                  max={3.5}
                  step={0.1}
                  value={anomalyZ}
                  onChange={(e) => setAnomalyZ(Number(e.target.value))}
                />
              </label>

              <button
                type="button"
                className="btn-secondary"
                disabled={Boolean(busyTask)}
                onClick={() => handleRunTerrainOnly()}
              >
                Recompute Terrain Overlay
              </button>

              {terrainResult && (
                <>
                  <div style={{ fontSize: 11, color: "#94a3b8" }}>
                    Range: {terrainResult.min_value} .. {terrainResult.max_value}{" "}
                    {terrainResult.unit} &bull; {terrainResult.dem_source}
                  </div>
                  <div className="list-scroll" style={{ maxHeight: 280 }}>
                    {terrainResult.anomalies.map((an) => (
                      <button
                        key={an.anomaly_id}
                        type="button"
                        className="item-row"
                        onClick={() => flyToPoint(an.lat, an.lon)}
                      >
                        <div className="row-between">
                          <strong>
                            #{an.anomaly_id}{" "}
                            {an.kind === "positive_mound" ? "Mound / Bank" : "Ditch / Pit"}
                          </strong>
                          <span
                            className={`badge ${
                              an.kind === "positive_mound" ? "badge-gold" : "badge-info"
                            }`}
                          >
                            {an.relief_delta_m >= 0 ? `+${an.relief_delta_m}` : an.relief_delta_m}m
                          </span>
                        </div>
                        <span style={{ fontSize: 11, color: "#94a3b8" }}>
                          z={an.z_score} &bull; Elev {an.elevation_m}m &bull; Slope{" "}
                          {an.slope_deg}°
                        </span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </section>
          )}

          {/* TAB 4: HISTORICAL CORPUS */}
          {drawerTab === "corpus" && (
            <>
              <section className="card">
                <div className="card-title">
                  <span className="card-title-left">
                    <MapPin size={14} className="accent-icon" /> Epoch Breakdown
                  </span>
                  <span className="badge badge-gold">{combinedSites.length} sites</span>
                </div>

                {epochSummary.length === 0 ? (
                  <span style={{ color: "#94a3b8" }}>
                    No site records loaded yet. Upload CSV/GeoJSON or enable OSM Overpass.
                  </span>
                ) : (
                  epochSummary.map((ep) => (
                    <div key={ep.epoch} className="bar-row">
                      <div className="row-between">
                        <span>{ep.epoch}</span>
                        <span>
                          {ep.count} ({ep.percent}%)
                        </span>
                      </div>
                      <div className="bar-track">
                        <div
                          className="bar-fill"
                          style={{ width: `${ep.percent}%`, background: "#f59e0b" }}
                        />
                      </div>
                    </div>
                  ))
                )}
              </section>

              <section className="card">
                <div className="card-title">Known Site Register</div>
                <div className="list-scroll" style={{ maxHeight: 240 }}>
                  {combinedSites.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      className="item-row"
                      onClick={() => flyToPoint(s.lat, s.lon)}
                    >
                      <div className="row-between">
                        <strong>{s.name}</strong>
                        <span className="badge badge-gold">{s.epoch}</span>
                      </div>
                      <span style={{ fontSize: 11, color: "#94a3b8" }}>
                        {s.site_type} &bull; {s.source}
                      </span>
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}

          <div className="legal-box">
            <strong>Research &amp; Compliance:</strong> APM scores measure environmental landscape
            suitability only. Always respect protected heritage sites, secure landowner permission,
            and follow local permitting &amp; discovery-reporting laws.
          </div>
        </aside>
      </div>

      {report && <ReportModal report={report} onClose={() => setReport(null)} />}
    </div>
  );
}
