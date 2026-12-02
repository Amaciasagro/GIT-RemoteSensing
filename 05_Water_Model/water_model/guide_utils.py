"""
User guide, physical fundamentals, function reference, agronomic interpretation and bibliography,
both for interactive display in the application and for direct download as a multi-page PDF document.
"""
import io
import textwrap
import pandas as pd
import streamlit as st

from .config import AUTOR


# ── Common structured content (Interactive Panel + PDF Document) ─────────

PASOS_USO = [
    (
        "Step 1 · Delineating the Area of Interest (AOI — Main field)",
        [
            "In the '1. Configure Data' tab, choose how to enter the polygon of your agricultural field (within the U.S., up to 5,000 ha): drawing it directly on the satellite image, uploading a zipped Shapefile (.zip), GeoPackage (.gpkg) or GeoJSON, or pasting GeoJSON text.",
            "When you confirm the polygon ('Use drawn polygon' or 'Load AOI'), the system validates the geometry in WGS84 (EPSG:4326), computes the exact area in the Albers equal-area projection (EPSG:5070) and determines the centroid for climate queries.",
        ],
    ),
    (
        "Step 2 · Choosing the Precipitation Event and Threshold",
        [
            "Define the rainfall forcing of the event: (a) Select a real historical event from the past year on the interactive CHIRPS bar chart by clicking on a storm or choosing it from the list sorted by magnitude (automatically merging the contiguous days of the front and extracting the real hourly duration and intensity from ERA5-Land Hourly); (b) Manual Rainfall (mm and duration in hours); or (c) Daily maximum, 3-day maximum or Last 7 days.",
            "Adjust the 'Ponding threshold (mm)' (default 5 mm), above which a cell is classified as ponded: Light (1x to 2x threshold), Moderate (2x to 5x threshold) and Severe (>= 5x threshold).",
        ],
    ),
    (
        "Step 3 · Spatial Scope, Subwatersheds and Drainage Network",
        [
            "Select the spatial extent that will govern the modeling: (1) Main field (AOI) only, evaluating only the water that falls within the property; (2) AOI + external subwatershed inflow, quantifying the surface runoff entering from neighboring slopes into the field; or (3) Whole subwatershed as the hydrological unit.",
            "If you model with a subwatershed, you can query the official USGS Watershed Boundary Dataset delineation (HUC12 or HUC10) in Google Earth Engine with one click or upload a local file (.zip/.gpkg/.geojson). Optionally, overlay the official drainage network (WWF HydroSHEDS FreeFlowingRivers, NHD Flowline or D8 topographic derivation from the 3DEP DEM).",
            "The sidebar provides the advanced Soil, UTM Grid and Routing parameters with recommended agronomic default values (effective depth criterion, reference crop, spatial resolution, DEM smoothing, NDWI weight and iterations).",
        ],
    ),
    (
        "Step 4 · Running the Model and Analyzing Results",
        [
            "Press 'Run Hydrological Model' (at the end of Step 4 or from the sidebar at any time). The engine downloads and harmonizes in cache the 3DEP DEM (10 m), Sentinel-2 SR mosaics, SSURGO soils (USDA-NRCS) and CHIRPS/ERA5-Land series.",
            "Explore the results from left to right: Soil (texture maps, Ksat and profiles by horizon), Climate and Vegetation (temperature series °C/°F, rainfall and spectral indices), Water Balance (physical partitioning, hyetograph and 8-stage Timelapse sequence), 2D Map (single or two-variable comparison), 3D Model (with camera freezing to export an animated GIF) and Agronomic Report (minimum thresholds by tillage/cover and action plan).",
        ],
    ),
]

FUNDAMENTOS_FISICOS = [
    (
        "1. Regular UTM Grid, 3DEP Microtopography and Spectral Indices",
        "The domain (AOI or subwatershed) is automatically projected to the corresponding UTM zone in meters. On that grid the USGS 3DEP Digital Elevation Model (10 m, with global SRTM/NASADEM fallback and AWS Terrarium tiles) is resampled with bilinear interpolation, applying a robust despike filter (3.5 MAD) and conservative edge-preserving Gaussian smoothing. From Sentinel-2 SR Harmonized (cloud/shadow masking via the SCL band) NDVI, NDWI (McFeeters), SAVI and the Leaf Area Index (LAI) are computed. Canopy interception is modeled as I = min(0.3 * LAI, 2.5, P).",
    ),
    (
        "2. Soil Hydrophysical Parameterization and Edaphic Coherence (SSURGO)",
        "Spatial polygons (WFS) and tabular horizons (SDA) from USDA-NRCS SSURGO are queried (with automatic fallback to OpenLandMap 250 m if the USDA server is under maintenance). In each map unit (MUKEY), the following are integrated down to the effective depth —defined by the most restrictive criterion between the crop root depth and the lithic/dense contact reported by SSURGO—: total porosity (phi = 1 - DA/2.65), Field Capacity (FC), Permanent Wilting Point (PWP), Available Water (AWC = FC - PWP) and gravitational macroporosity (Gs = phi - FC). Surface infiltration uses the Ksat of the upper horizon (Ksat_sup), while deep percolation is limited by the most impeding layer of the profile (Ksat_min).",
    ),
    (
        "3. Antecedent Moisture, Water Table and Capillary Rise",
        "The initial water state w0 (0 = PWP, 1 = FC) combines the surface volumetric moisture of ERA5-Land (swvl1, 0-7 cm) with the spatial signal of the Sentinel-2 NDWI index. The spatial depth of the water table is estimated by integrating the deep ERA5-Land layers (swvl3 and swvl4, 28-289 cm), the porosity and the relative topographic position with respect to the DEM median. When the water table and its capillary fringe (psi_m) approach the root zone, the effective storage capacity of the profile is proportionally reduced and the exponential capillary rise flux (Gardner type) is explicitly accounted for within the mass balance closure.",
    ),
    (
        "4. Direct Runoff (SCS-CN) + Green-Ampt Hourly Excess",
        "The base Curve Number by hydrologic group (HSG A-D) is interpolated according to vegetation cover fraction (NDVI), corrected for topographic slope (Williams equation) and continuously adjusted for antecedent moisture (AMC I to III conditions). In parallel, when an ERA5-Land + CHIRPS hourly hyetograph exists, each hourly net precipitation pulse is compared against the instantaneous Green-Ampt infiltration capacity f(t) = Ksat_sup * [1 + (psi * Delta_theta) / F(t)]. The runoff generated in each cell adopts the physical envelope Q = max(Q_SCS, Q_Horton), ensuring sensitivity both to intense convective rains and to prolonged storms over saturated soils.",
    ),
    (
        "5. Restricted Percolation, Kinematic Interflow and 2D Surface Routing",
        "The infiltrated water plus the capillary rise first recharges the deficit up to Field Capacity; the surplus percolates to the deep aquifer up to the physical cap Ksat_min * duracion_h, fills the gravitational macropores (Gs), and the remainder moves laterally over the top of the restrictive horizon through an 8-neighbor kinematic Darcy scheme (interflow), exfiltrating at the foot of slopes if it exceeds Gs. Finally, a two-dimensional cellular automaton routes the surface water over the free-surface elevation (H = DEM + h), physically leveling the water surfaces within topographic basins with strict volume conservation and quantifying the net inflow from external subwatersheds into the AOI.",
    ),
    (
        "6. Temporal Evolution (Post-Rain Timelapse) and Agronomic Thresholds",
        "The temporal simulation breaks the event down into 8 chronological milestones: start (25%), middle (55%), end of storm (90%), accumulation peak (100%) and post-rain drying (+24 h, +48 h, +72 h and +7 days), separating at each interval the surface depth loss between actual atmospheric evaporation (ERA5 PET) and remaining percolation. Finally, the agronomic module adjusts CN, effective surface Ksat and residue retention according to the tillage system, the persistence of the preceding crop's stubble and the cover percentage to estimate the minimum rainfall that triggers accumulation and ponding in low-lying areas.",
    ),
]

CATALOGO_FUNCIONES = [
    ("geo_utils.py", "normalizar_aoi / normalizar_cuenca", "Validates geometries in the U.S., reprojects to EPSG:5070 for exact areas and extracts HUC attributes."),
    ("geo_utils.py", "definir_malla / mascara_aoi", "Builds the adaptive regular UTM grid (10-50 m) and the boolean masks of the field and subwatershed."),
    ("geo_utils.py", "extraer_red_drenaje_dem", "Derives hierarchical channels via D8 flow directions and accumulation when there are no vectors in GEE."),
    ("geo_utils.py", "calcular_metricas_subcuencas", "Zones the mean and maximum of depth, runoff, infiltration and moisture within each HUC polygon."),
    ("gee_client.py", "descargar_malla", "Gets the USGS 3DEP DEM (10 m) and the Sentinel-2 composite (NDVI, NDWI, SAVI, LAI) from GEE."),
    ("gee_client.py", "serie_clima / hietograma_era5_horario", "Downloads CHIRPS + ERA5-Land daily series and calibrates the real hourly hyetograph of the event."),
    ("gee_client.py", "obtener_textura_s2_evento", "Retrieves the cloud-free Sentinel-2 RGB scene closest to the event to dress 2D and 3D maps."),
    ("soil_client.py", "descargar_poligonos / consultar_horizontes", "Queries WFS polygons and per-layer physical tables in USDA-NRCS Soil Data Access (SSURGO)."),
    ("soil_client.py", "resumir_suelo / rasterizar_suelo", "Ensures physical coherence (porosity > FC > PWP), weights profiles and rasterizes to the UTM grid."),
    ("hydro_model.py", "estimar_napa_y_ascenso", "Models spatial water table depth, capillary invasion of the profile and Gardner rise."),
    ("hydro_model.py", "ajustar_cn / escorrentia_scs", "Adjusts the Curve Number by NDVI, slope (Williams) and continuous antecedent moisture."),
    ("hydro_model.py", "rutear_interflow / rutear_agua", "Runs the subsurface lateral flow (Darcy 8D) and the conservative 2D surface routing."),
    ("hydro_model.py", "simular_evento / simular_secuencia_temporal", "Integrates the complete hydro-pedological balance with mass closure and the 8 Timelapse steps."),
    ("hydro_model.py", "estimar_informe_agronomico_acumulacion", "Computes threshold rainfalls according to tillage/stubble/cover, limiting factors in low areas and the action plan."),
    ("map_utils.py", "mapa_resultado / mapa_comparativo_2d", "Renders simple Folium viewers and synchronized DualMaps with legends, channels and crisp edges."),
    ("plots.py", "figura_3d / generar_gif_timelapse_3d", "Builds the WebGL 3D terrain without Z-fighting and projects the animated GIF from the active camera."),
]

GUIA_INTERPRETACION = [
    (
        "Direct Runoff vs. Saturation Excess and Exfiltration",
        "If 'Direct runoff' predominates, the problem is superficial (sealing by raindrop impact, bare soil, high hourly intensity relative to Ksat_sup or steep slope): it responds very well to no-till, cover crops and grass stubble. In contrast, if 'Saturation excess / Exfiltration' or 'Capillary rise' dominates, the profile fills from below ('full bucket' due to a shallow water table or a Bt/compacted layer of low Ksat_min): there the solution involves surface drainage, leveling of low areas, rotation with deep-rooted crops/strategic water consumption and avoiding heavy traffic.",
    ),
    (
        "Surface Ksat vs. Minimum Profile Ksat Ratio (Ksat_sup / Ksat_min)",
        "Both rates are reported in the Soil tab. A ratio Ksat_sup >> Ksat_min (for example, 25 mm/h above and 1.5 mm/h in the subsoil) indicates a subsurface hydraulic bottleneck (argillic Bt horizon, fragipan or plow pan). In these fields water enters quickly at the start of the rain, but slows down at mid-depth, activating lateral flow (interflow) toward the mid-slopes and low areas.",
    ),
    (
        "Reading Ponding Classes and Comparing 2D Maps",
        "The Light (1x-2x threshold), Moderate (2x-5x) and Severe (>= 5x threshold) classes make it possible to distinguish ephemeral puddles (which drain in < 24-48 h in the Timelapse) from persistent closed basins (+72 h to +7 days, high risk of root anoxia and plant stand loss). Use the 'Compare two thematic maps' mode in 2D Map by crossing 'Accumulated depth' against 'Water table depth' or 'Elevation' to verify whether the patches coincide with topographic basins or with low-infiltration areas.",
    ),
    (
        "Interpreting the Agronomic Report and Trafficability Windows",
        "The 'Accumulation onset threshold' indicates from how many millimeters of rain the microdepressions begin to fill, while the 'Ponding threshold' estimates the storm able to exceed the critical depth in the low areas. Compare your current management against the conservation reference: a gap > 5-8 mm indicates a concrete margin for improvement through stubble retention. Never enter with planters, sprayers or harvesters when the profile moisture in the Timelapse exceeds 85-90% of AWC (plastic state), since compaction will further reduce Ksat_min in subsequent seasons.",
    ),
]

BIBLIOGRAFIA = [
    "USDA-NRCS (2004). National Engineering Handbook, Part 630: Hydrology (Chapters 7, 9 & 10: Hydrologic Soil Groups and Estimation of Direct Runoff from Storm Rainfall). U.S. Department of Agriculture.",
    "Green, W. H., & Ampt, G. A. (1911). Studies on Soil Physics, Part 1: The Flow of Air and Water Through Soils. The Journal of Agricultural Science, 4(1), 1-24.",
    "Saxton, K. E., & Rawls, W. J. (2006). Soil Water Characteristic Estimates by Texture and Organic Matter for Hydrologic Solutions. Soil Science Society of America Journal, 70(5), 1569-1578.",
    "Rawls, W. J., Brakensiek, D. L., & Saxton, K. E. (1982). Estimation of Soil Water Properties. Transactions of the ASAE, 25(5), 1316-1320.",
    "Williams, J. R. (1995). The EPIC Model (Slope-adjusted Curve Number formulation). In V. P. Singh (Ed.), Computer Models of Watershed Hydrology (pp. 909-1000). Water Resources Publications.",
    "Hawkins, R. H., Ward, T. J., Woodward, D. E., & Van Mullem, J. A. (2009). Curve Number Hydrology: State of the Practice. American Society of Civil Engineers (ASCE).",
    "Gardner, W. R. (1958). Some Steady-State Solutions of the Unsaturated Moisture Flow Equation with Application to Evaporation from a Water Table. Soil Science, 85(4), 228-232.",
    "Baret, F., & Guyot, G. (1991). Potentials and Limits of Vegetation Indices for LAI and APAR Assessment. Remote Sensing of Environment, 35(2-3), 161-173.",
    "McFeeters, S. K. (1996). The Use of the Normalized Difference Water Index (NDWI) in the Delineation of Open Water Features. International Journal of Remote Sensing, 17(7), 1425-1432.",
    "Allen, R. G., Pereira, L. S., Raes, D., & Smith, M. (1998). Crop Evapotranspiration - Guidelines for Computing Crop Water Requirements (FAO Irrigation and Drainage Paper 56). FAO, Rome.",
    "Funk, C., Peterson, P., Landsfeld, M., et al. (2015). The Climate Hazards Infrared Precipitation with Stations - A New Environmental Record for Monitoring Extremes (CHIRPS). Scientific Data, 2, 150066.",
    "Muñoz-Sabater, J., Dutra, E., Agustí-Panareda, A., et al. (2021). ERA5-Land: A State-of-the-Art Global Reanalysis Dataset for Land Applications. Earth System Science Data, 13(9), 4349-4383.",
    "Grill, G., Lehner, B., Thieme, M., et al. (2019). Mapping the World's Free-Flowing Rivers (WWF HydroSHEDS). Nature, 569, 215-221.",
    "Soil Survey Staff, USDA-NRCS. Soil Survey Geographic (SSURGO) Database & Soil Data Access (SDA); USGS 3D Elevation Program (3DEP 10 m) & Watershed Boundary Dataset (WBD HUC10/HUC12).",
]


# ── Multi-page PDF document generator (vector, no extra dependencies) ──

@st.cache_data(show_spinner=False)
def generar_guia_pdf_bytes(_version="v1"):
    """
    Generates in memory a technical manual and user guide in multi-page A4 PDF format
    using `matplotlib.backends.backend_pdf.PdfPages` (crisp, selectable vector text).
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.patches import FancyBboxPatch

    buf = io.BytesIO()
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Segoe UI", "Arial", "sans-serif"]

    paginas_fig = []

    def _nueva_pagina(titulo_sec, subtitulo_sec=""):
        fig = plt.figure(figsize=(8.27, 11.69), facecolor="#ffffff")
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.axis("off")

        # Banda superior institucional
        ax.add_patch(FancyBboxPatch(
            (0.0, 0.915), 1.0, 0.085,
            boxstyle="square,pad=0", facecolor="#0d1b2a", edgecolor="none",
        ))
        ax.add_patch(FancyBboxPatch(
            (0.0, 0.911), 1.0, 0.004,
            boxstyle="square,pad=0", facecolor="#2fd4a7", edgecolor="none",
        ))
        ax.text(0.055, 0.963, "WATER MODEL · User Guide, Physical Fundamentals and Agronomic Interpretation",
                fontsize=11.2, fontweight="bold", color="#e8f1fb", va="center")
        ax.text(0.055, 0.935, titulo_sec + (f"  —  {subtitulo_sec}" if subtitulo_sec else ""),
                fontsize=9.2, color="#8ecae6", va="center")

        paginas_fig.append((fig, ax))
        return fig, ax, 0.882

    def _escribir_bloque(ax_actual, y_cur, titulo_sec, subtitulo_sec, encabezado, parrafos, color_borde="#1d6fa5"):
        lineas_envueltas = []
        for p in parrafos:
            pref = "• " if len(parrafos) > 1 else ""
            wrapped = textwrap.wrap(pref + p, width=96, subsequent_indent="   " if pref else "")
            lineas_envueltas.extend(wrapped)
            lineas_envueltas.append("")
        if lineas_envueltas and lineas_envueltas[-1] == "":
            lineas_envueltas.pop()

        alto_est = 0.032 + 0.0155 * len(lineas_envueltas) + 0.018
        if y_cur - alto_est < 0.065:
            _, ax_actual, y_cur = _nueva_pagina(titulo_sec, subtitulo_sec + " (cont.)")

        y_top = y_cur
        y_box_bottom = y_top - alto_est + 0.010
        ax_actual.add_patch(FancyBboxPatch(
            (0.055, y_box_bottom), 0.89, alto_est - 0.010,
            boxstyle="round,pad=0.006,rounding_size=0.008",
            facecolor="#f6f9fc", edgecolor="#d5e1ee", linewidth=0.8,
        ))
        ax_actual.add_patch(FancyBboxPatch(
            (0.055, y_box_bottom), 0.006, alto_est - 0.010,
            boxstyle="square,pad=0", facecolor=color_borde, edgecolor="none",
        ))
        ax_actual.text(0.072, y_top - 0.016, encabezado, fontsize=9.8, fontweight="bold", color="#0d1b2a", va="top")
        y_txt = y_top - 0.036
        for ln in lineas_envueltas:
            if ln:
                ax_actual.text(0.072, y_txt, ln, fontsize=8.35, color="#243447", va="top")
            y_txt -= 0.0152
        return ax_actual, y_box_bottom - 0.016

    # ── PAGE 1: Executive cover + Section 1 (How to use the app step by step) ──
    _, ax, y = _nueva_pagina("1. Logical Step-by-Step Workflow", "From field delineation to the action plan")
    ax.add_patch(FancyBboxPatch(
        (0.055, y - 0.092), 0.89, 0.088,
        boxstyle="round,pad=0.006,rounding_size=0.01",
        facecolor="#eaf4f4", edgecolor="#2a9d8f", linewidth=1.0,
    ))
    ax.text(0.072, y - 0.018, "Summary of the Recommended Operating Flow (4 Sequential Steps)",
            fontsize=10.2, fontweight="bold", color="#0d3b4c", va="top")
    ax.text(
        0.072, y - 0.042,
        "1) Define AOI (Field)   ->   2) Choose Rainfall Event   ->   3) Configure Watersheds/Scope   ->   4) Run Model\n"
        "Once run, explore Soil, Climate, Balance/Timelapse, 2D Map, 3D Model and finish with the Agronomic Report.",
        fontsize=8.5, color="#1d3557", va="top", linespacing=1.45,
    )
    y -= 0.112

    for tit_p, lista_p in PASOS_USO:
        ax, y = _escribir_bloque(
            ax, y,
            "1. Logical Step-by-Step Workflow",
            "Orderly data entry",
            tit_p, lista_p, color_borde="#2a9d8f",
        )

    # ── SECTION 2: How the model works (Physical fundamentals and equations) ──
    _, ax, y = _nueva_pagina("2. How the Hydrological and Edaphic Model Works", "Coupled physical and numerical architecture")
    # Key equations box
    ax.add_patch(FancyBboxPatch(
        (0.055, y - 0.118), 0.89, 0.112,
        boxstyle="round,pad=0.006,rounding_size=0.01",
        facecolor="#eff6ff", edgecolor="#3b82f6", linewidth=0.9,
    ))
    ax.text(0.072, y - 0.016, "Main Governing Equations",
            fontsize=9.8, fontweight="bold", color="#1e3a8a", va="top")
    ecuaciones_txt = (
        "• SCS-CN Runoff:   Q_scs = (P_n - 0.2 S)^2 / (P_n + 0.8 S),   with  S = 25.4 * (1000 / CN_aj - 10)\n"
        "• Green-Ampt hourly infiltration:   f(t) = Ksat_sup * [ 1 + (psi * Delta_theta) / F(t) ]   ->   Q = max(Q_scs, Q_Horton)\n"
        "• Capillary rise (Gardner):   q_cap = Ksat_min * exp(-z_napa / psi) * S_prof^1.5\n"
        "• Balance closure per cell and AOI:   P + Cap_rise + Basin_inflow = I + dTheta + Perc + Gs + Reinf + Depth + Net_outflow"
    )
    ax.text(0.072, y - 0.038, ecuaciones_txt, fontsize=8.1, color="#1e293b", va="top", linespacing=1.45, family="monospace")
    y -= 0.136

    for tit_f, desc_f in FUNDAMENTOS_FISICOS:
        ax, y = _escribir_bloque(
            ax, y,
            "2. How the Hydrological and Edaphic Model Works",
            "Surface and subsurface processes",
            tit_f, [desc_f], color_borde="#2563eb",
        )

    # ── SECTION 3: Functions used in each module ──
    _, ax, y = _nueva_pagina("3. Modular Architecture and Main Functions", "Technical reference of the source code")
    ax.text(0.055, y - 0.005,
            "The application is structured in decoupled modules within the `water_model/` package. The key functions are listed below:",
            fontsize=8.6, color="#334155", va="top")
    y -= 0.028

    for mod_nom, fn_nom, desc_fn in CATALOGO_FUNCIONES:
        lineas_fn = textwrap.wrap(desc_fn, width=92)
        alto_f = 0.028 + 0.0145 * len(lineas_fn)
        if y - alto_f < 0.065:
            _, ax, y = _nueva_pagina("3. Modular Architecture and Main Functions", "Continuation")
        ax.add_patch(FancyBboxPatch(
            (0.055, y - alto_f + 0.006), 0.89, alto_f - 0.006,
            boxstyle="round,pad=0.004,rounding_size=0.006",
            facecolor="#f8fafc", edgecolor="#cbd5e1", linewidth=0.7,
        ))
        ax.text(0.068, y - 0.011, f"[{mod_nom}]  {fn_nom}", fontsize=8.6, fontweight="bold", color="#0f172a", va="top", family="monospace")
        yt = y - 0.026
        for lf in lineas_fn:
            ax.text(0.068, yt, lf, fontsize=8.1, color="#334155", va="top")
            yt -= 0.0142
        y -= (alto_f + 0.006)

    # ── SECTION 4: Agronomic Interpretation + SECTION 5: Bibliography ──
    _, ax, y = _nueva_pagina("4. Agronomic and Hydrological Interpretation Guide", "Diagnostic and management criteria")
    for tit_i, desc_i in GUIA_INTERPRETACION:
        ax, y = _escribir_bloque(
            ax, y,
            "4. Agronomic and Hydrological Interpretation Guide",
            "Diagnosis and decision making",
            tit_i, [desc_i], color_borde="#d97706",
        )

    # Scientific bibliography
    _, ax, y = _nueva_pagina("5. Scientific Bibliography and Official Data Sources", "Methodological references")
    for idx_b, ref_b in enumerate(BIBLIOGRAFIA, start=1):
        lineas_b = textwrap.wrap(f"[{idx_b}] {ref_b}", width=98, subsequent_indent="     ")
        alto_b = 0.0155 * len(lineas_b) + 0.008
        if y - alto_b < 0.070:
            _, ax, y = _nueva_pagina("5. Scientific Bibliography and Official Data Sources", "Continuation")
        for lb in lineas_b:
            ax.text(0.058, y, lb, fontsize=8.15, color="#1e293b", va="top")
            y -= 0.0150
        y -= 0.007

    # Footer with total page numbering on all pages and saving to PDF
    total_pags = len(paginas_fig)
    with PdfPages(buf) as pdf:
        for num_p, (fig_p, ax_p) in enumerate(paginas_fig, start=1):
            ax_p.plot([0.055, 0.945], [0.048, 0.048], color="#cbd5e1", linewidth=0.8)
            ax_p.text(0.055, 0.030, AUTOR, fontsize=7.8, color="#64748b", va="center")
            ax_p.text(0.945, 0.030, f"Page {num_p} of {total_pags}", fontsize=8.0, fontweight="bold",
                      color="#475569", va="center", ha="right")
            pdf.savefig(fig_p)
            plt.close(fig_p)

    return buf.getvalue()


# ── Interactive panel in the Streamlit application ──────────────────────────────

def render_tab_guia():
    """Renders the interactive 'Guide and Methodology' tab with a direct PDF download option."""
    c_tit, c_btn = st.columns([2.4, 1.1])
    with c_tit:
        st.subheader("📘 User Guide, Physical Fundamentals, Functions and Interpretation")
        st.caption(
            "Here you can see how to use the tool step by step, the coupled physical equations, "
            "the catalog of functions per module, the agronomic interpretation criteria and the scientific bibliography, "
            "or download the full manual in **PDF** format."
        )
    with c_btn:
        pdf_bytes = generar_guia_pdf_bytes()
        st.download_button(
            "⬇️ Download Full Guide (.PDF)",
            data=pdf_bytes,
            file_name="Technical_and_User_Guide_Water_Model.pdf",
            mime="application/pdf",
            type="primary",
            use_container_width=True,
            key="btn_dl_guia_pdf_tab",
            help="Downloads the full manual (step-by-step usage, model physics, functions, interpretation and bibliography) as an A4 PDF.",
        )

    sub_uso, sub_fis, sub_fun, sub_int, sub_bib = st.tabs([
        "🧭 1. How to use the app",
        "⚙️ 2. How it works (Physics)",
        "🧩 3. Functions used",
        "🔍 4. Interpretation",
        "📚 5. Bibliography",
    ])

    with sub_uso:
        st.markdown("#### Recommended logical work sequence")
        st.info(
            "💡 **Guided 4-step flow:** Go to the first tab (**📍 1. Configure Data**) and move from top to bottom: "
            "**Step 1 (AOI)** → **Step 2 (Rainfall event)** → **Step 3 (Watersheds and spatial scope)** → **Step 4 (Run model)**. "
            "Then go through the diagnostic tabs and finish at **🌾 Agronomic Report**."
        )
        for tit, puntos in PASOS_USO:
            with st.expander(f"✅ {tit}", expanded=True):
                for pt in puntos:
                    st.markdown(f"- {pt}")

    with sub_fis:
        st.markdown("#### Hydro-pedological architecture and coupled equations")
        st.latex(r"Q_{\text{SCS}} = \frac{(P_n - 0.2\,S)^2}{P_n + 0.8\,S}, \qquad S = 25.4\left(\frac{1000}{CN_{\text{aj}}} - 10\right)")
        st.latex(r"f(t) = K_{\text{sat,sup}}\left[1 + \frac{\psi\,\Delta\theta}{F(t)}\right], \qquad Q = \max\left(Q_{\text{SCS}},\, Q_{\text{Horton}}\right)")
        st.latex(r"P + \text{Cap. rise}_{\text{cap}} + \text{Basin inflow}_{\text{basin}} = I + \Delta\theta + \text{Perc}_{\text{deep}} + G_s + \text{Reinf} + \text{Depth} + \text{Net outflow}_{\text{net}}")
        for tit_f, txt_f in FUNDAMENTOS_FISICOS:
            with st.expander(f"🔬 {tit_f}", expanded=True):
                st.write(txt_f)

    with sub_fun:
        st.markdown("#### Technical reference of modules and functions of the `water_model` engine")
        df_fn = pd.DataFrame(CATALOGO_FUNCIONES, columns=["Module", "Function / Component", "Purpose and implemented logic"])
        st.dataframe(df_fn, use_container_width=True, hide_index=True)

    with sub_int:
        st.markdown("#### Practical criteria for interpreting hydropedological and agronomic results")
        for tit_i, txt_i in GUIA_INTERPRETACION:
            with st.expander(f"🌾 {tit_i}", expanded=True):
                st.write(txt_i)
        st.caption(
            "⚠️ **Scope and assumptions:** The model integrates official global/national databases (3DEP 10 m, SSURGO, Sentinel-2, CHIRPS and ERA5-Land) "
            "through parsimonious physical formulations. The management thresholds and accumulated depths are diagnostic tools "
            "and site-specific planning aids that complement —not replace— in situ monitoring with piezometers, soil pits and infiltrometers."
        )

    with sub_bib:
        st.markdown("#### Scientific bibliography and official data sources")
        for idx, ref in enumerate(BIBLIOGRAFIA, start=1):
            st.markdown(f"**[{idx}]** {ref}")
