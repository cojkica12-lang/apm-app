from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import html as html_lib

from app.models import EpochCount, ReportRequest, ReportResponse
from app.services.data_sources import deduplicate_sites


def build_area_report(req: ReportRequest) -> ReportResponse:
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    deduped, merged_count = deduplicate_sites(req.sites)

    epoch_counter = Counter((s.epoch.strip() or "Unknown") for s in deduped)
    total_sites = len(deduped)
    epoch_profile: list[EpochCount] = []
    for epoch, count in epoch_counter.most_common():
        pct = (count / total_sites * 100.0) if total_sites > 0 else 0.0
        epoch_profile.append(EpochCount(epoch=epoch, count=count, percent=round(pct, 1)))

    bbox = req.bbox
    lines: list[str] = [
        f"# {req.title}",
        "",
        f"- **Study Region:** {req.region_name}",
        f"- **Generated:** {generated_at}",
        f"- **AOI Bounds (WGS84):** S `{bbox.south:.5f}`, W `{bbox.west:.5f}`, N `{bbox.north:.5f}`, E `{bbox.east:.5f}`",
        "",
    ]

    if req.apm_result:
        apm = req.apm_result
        lines.extend(
            [
                "## 1. APM Probability Raster Summary",
                f"- **Metric Projection:** `{apm.crs}` ({apm.pixel_size_m} m/px, grid `{apm.grid_shape[1]}x{apm.grid_shape[0]}`)",
                f"- **DEM Source:** {apm.dem_source}",
                f"- **Total Analyzed Area:** {apm.total_area_ha:,.2f} ha",
                f"- **High-Potential Land (Class >= 4.0):** **{apm.high_potential_area_ha:,.2f} ha ({apm.high_potential_percent:.2f}%)**",
                f"- **Modern Built-Up Exclusion Masked:** {apm.masked_builtup_percent:.2f}%",
                "",
                "| Score Tier | Area (ha) | Share (%) |",
                "|---|---:|---:|",
            ]
        )
        for st in apm.tier_stats:
            lines.append(f"| {st.tier} | {st.area_ha:,.2f} | {st.percent:.2f}% |")

        if apm.clusters:
            lines.extend(
                [
                    "",
                    "### Top High-Potential Clusters (Class >= 4.0)",
                    "| # | Coordinates | Peak Score | Tier | Area (ha) | Mean Elev (m) | Mean Slope | Water Dist (m) |",
                    "|---:|---|---:|---:|---:|---:|---:|---:|",
                ]
            )
            for cl in apm.clusters[:8]:
                lines.append(
                    f"| {cl.cluster_id} | `{cl.lat:.5f}, {cl.lon:.5f}` | {cl.peak_score:.1f} | {cl.tier} | {cl.area_ha:.2f} | {cl.mean_elevation_m:.1f} | {cl.mean_slope_deg:.1f}° | {cl.mean_water_dist_m:.0f} |"
                )
        lines.append("")

    lines.extend(
        [
            "## 2. Historical Corpus & Epoch Profile",
            f"- **Deduplicated Archaeological Records:** {total_sites} (merged {merged_count} duplicate entries)",
            "",
        ]
    )
    if epoch_profile:
        lines.append("| Epoch / Period | Sites | Share (%) |")
        lines.append("|---|---:|---:|")
        for ep in epoch_profile:
            lines.append(f"| {ep.epoch} | {ep.count} | {ep.percent:.1f}% |")
        lines.append("")
    else:
        lines.append("_No archaeological site records were supplied for this AOI._\n")

    if req.triangulation_result and req.triangulation_result.potential_zones:
        tri = req.triangulation_result
        lines.extend(
            [
                "## 3. Delaunay Triangulation & Potential Network Gaps",
                f"- **Sites Triangulated:** {tri.site_count} ({tri.triangle_count} triangles, {tri.edge_count} links)",
                "",
                "| Zone # | Coordinates | Priority Score | APM Mean | Circumradius (m) | Connecting Sites |",
                "|---:|---|---:|---:|---:|---|",
            ]
        )
        for z in tri.potential_zones[:8]:
            lines.append(
                f"| {z.zone_id} | `{z.lat:.5f}, {z.lon:.5f}` | {z.priority_score:.1f} | {z.apm_mean_score:.1f} | {z.circumradius_m:.0f} | {', '.join(z.connecting_sites)} |"
            )
        lines.append("")

    if req.terrain_result and req.terrain_result.anomalies:
        terr = req.terrain_result
        lines.extend(
            [
                "## 4. Micro-Relief & Terrain Anomalies",
                f"- **Active Layer:** `{terr.layer.upper()}` (`{terr.dem_source}`)",
                "",
                "| # | Coordinates | Type | Relief Delta (m) | Z-Score | Slope |",
                "|---:|---|---|---:|---:|---:|",
            ]
        )
        for an in terr.anomalies[:10]:
            label = "Positive Mound/Bank" if an.kind == "positive_mound" else "Negative Ditch/Pit"
            lines.append(
                f"| {an.anomaly_id} | `{an.lat:.5f}, {an.lon:.5f}` | {label} | {an.relief_delta_m:+.2f} | {an.z_score:+.2f} | {an.slope_deg:.1f}° |"
            )
        lines.append("")

    lines.extend(
        [
            "## 5. Legal Compliance & Heritage Protection Notice",
            "- **Non-Invasive Model:** APM scores indicate environmental landscape suitability only; they do not verify subsurface artifacts.",
            "- **Protected Zones:** Always cross-check national heritage registers and exclusion buffers before field visits.",
            "- **Permissions & Reporting:** Obtain explicit landowner consent, hold any legally required survey/detector permits, and immediately report accidental archaeological finds to heritage authorities.",
        ]
    )

    markdown = "\n".join(lines)

    # Clean standalone HTML export suitable for browser print-to-PDF
    esc_title = html_lib.escape(req.title)
    esc_region = html_lib.escape(req.region_name)

    tier_rows = ""
    if req.apm_result:
        tier_rows = "".join(
            f"<tr><td><span class='dot' style='background:{st.color_hex}'></span>{html_lib.escape(st.tier)}</td>"
            f"<td>{st.area_ha:,.2f} ha</td><td>{st.percent:.2f}%</td></tr>"
            for st in req.apm_result.tier_stats
        )
    epoch_rows = "".join(
        f"<tr><td>{html_lib.escape(ep.epoch)}</td><td>{ep.count}</td><td>{ep.percent:.1f}%</td></tr>"
        for ep in epoch_profile
    ) or "<tr><td colspan='3'>No archaeological site records supplied.</td></tr>"

    cluster_rows = ""
    if req.apm_result and req.apm_result.clusters:
        cluster_rows = "".join(
            f"<tr><td>#{cl.cluster_id}</td><td>{cl.lat:.5f}, {cl.lon:.5f}</td><td>{cl.peak_score:.1f}</td>"
            f"<td>{cl.tier}</td><td>{cl.area_ha:.2f} ha</td><td>{cl.mean_water_dist_m:.0f} m</td></tr>"
            for cl in req.apm_result.clusters[:8]
        )

    zone_rows = ""
    if req.triangulation_result and req.triangulation_result.potential_zones:
        zone_rows = "".join(
            f"<tr><td>#{z.zone_id}</td><td>{z.lat:.5f}, {z.lon:.5f}</td><td>{z.priority_score:.1f}</td>"
            f"<td>{z.circumradius_m:.0f} m</td><td>{html_lib.escape(', '.join(z.connecting_sites))}</td></tr>"
            for z in req.triangulation_result.potential_zones[:8]
        )

    apm_summary_html = ""
    if req.apm_result:
        a = req.apm_result
        apm_summary_html = f"""
        <section>
          <h2>1. APM Probability Raster Summary</h2>
          <div class="kpis">
            <div class="kpi"><span>Projection</span><strong>{html_lib.escape(a.crs)}</strong></div>
            <div class="kpi"><span>Total Area</span><strong>{a.total_area_ha:,.1f} ha</strong></div>
            <div class="kpi"><span>Class &ge; 4.0 Area</span><strong>{a.high_potential_area_ha:,.1f} ha ({a.high_potential_percent:.1f}%)</strong></div>
            <div class="kpi"><span>Built-up Masked</span><strong>{a.masked_builtup_percent:.1f}%</strong></div>
          </div>
          <table>
            <thead><tr><th>Score Tier</th><th>Area</th><th>Share</th></tr></thead>
            <tbody>{tier_rows}</tbody>
          </table>
          {f"<h3>Top High-Potential Clusters (&ge; 4.0)</h3><table><thead><tr><th>ID</th><th>Coordinates</th><th>Peak</th><th>Tier</th><th>Area</th><th>Water Dist</th></tr></thead><tbody>{cluster_rows}</tbody></table>" if cluster_rows else ""}
        </section>
        """

    tri_html = ""
    if zone_rows:
        tri_html = f"""
        <section>
          <h2>3. Delaunay Triangulation Potential Zones</h2>
          <table>
            <thead><tr><th>Zone</th><th>Coordinates</th><th>Priority</th><th>Circumradius</th><th>Network Nodes</th></tr></thead>
            <tbody>{zone_rows}</tbody>
          </table>
        </section>
        """

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{esc_title}</title>
<style>
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; color: #0f172a; max-width: 900px; margin: 2rem auto; padding: 0 1.25rem; line-height: 1.5; }}
  h1 {{ margin-bottom: 0.25rem; font-size: 1.65rem; }}
  .meta {{ color: #475569; font-size: 0.9rem; margin-bottom: 1.5rem; border-bottom: 2px solid #e2e8f0; padding-bottom: 0.75rem; }}
  h2 {{ margin-top: 1.75rem; font-size: 1.15rem; border-left: 4px solid #f59e0b; padding-left: 0.6rem; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 0.75rem; margin: 1rem 0; }}
  .kpi {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 0.6rem 0.75rem; }}
  .kpi span {{ display: block; font-size: 0.75rem; color: #64748b; text-transform: uppercase; }}
  .kpi strong {{ font-size: 1rem; }}
  table {{ width: 100%; border-collapse: collapse; margin: 0.75rem 0 1.25rem; font-size: 0.9rem; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 0.45rem 0.6rem; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 600; }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }}
  .notice {{ background: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; padding: 0.85rem 1rem; font-size: 0.88rem; margin-top: 1.5rem; }}
</style>
</head>
<body>
  <h1>{esc_title}</h1>
  <div class="meta">
    <strong>Region:</strong> {esc_region} &bull;
    <strong>Generated:</strong> {generated_at} &bull;
    <strong>AOI:</strong> {bbox.south:.5f}, {bbox.west:.5f} to {bbox.north:.5f}, {bbox.east:.5f}
  </div>
  {apm_summary_html}
  <section>
    <h2>2. Historical Corpus &amp; Epoch Profile</h2>
    <p>Deduplicated site records: <strong>{total_sites}</strong> (merged {merged_count} duplicate entries).</p>
    <table>
      <thead><tr><th>Epoch / Period</th><th>Sites</th><th>Share</th></tr></thead>
      <tbody>{epoch_rows}</tbody>
    </table>
  </section>
  {tri_html}
  <div class="notice">
    <strong>Legal Compliance &amp; Heritage Notice:</strong> This report models landscape suitability for research purposes only. Always verify protected archaeological registers, secure landowner permission, obtain any legally required permits, and report accidental finds to heritage authorities.
  </div>
</body>
</html>"""

    return ReportResponse(
        generated_at=generated_at,
        title=req.title,
        region_name=req.region_name,
        deduplicated_site_count=total_sites,
        duplicates_merged=merged_count,
        epoch_profile=epoch_profile,
        markdown=markdown,
        html=html_doc,
    )
