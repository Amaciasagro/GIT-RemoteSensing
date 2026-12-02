# Spatial Agronomy & Hydrological Decision-Support Suite: GeoHub & Water Model

**Turning multi-source spatial, soil, terrain, and hydrometeorological data into field-level agronomic and water-management decisions.**

This repository integrates two Streamlit applications—**GeoHub** (`04_Geohub`) and **Water Model** (`05_Water_Model`)—alongside foundational modules grouped under `modules_base` (**Soils Spatial Analysis**, **Climate Analyzer**, and **CropMonitor**). Together, they support field and subwatershed diagnostics, event-based surface and subsurface water balance modeling, recent-weather gap filling, and site-specific agronomic planning.

For detailed module-level documentation, see the folder READMEs:
* **GeoHub (`04_Geohub`):** [`04_Geohub/README.md`](04_Geohub/README.md)
* **Water Model (`05_Water_Model`):** [`05_Water_Model/README.md`](05_Water_Model/README.md)
* **Foundational Modules (`modules_base`):** [`modules_base/README.md`](modules_base/README.md)

---

## Why This Repository Exists & What It Is For

Agricultural fields rarely respond uniformly to heavy storms, dry periods, or transitions between crops. Microtopography, restrictive soil horizons, shallow water tables, residue cover, and tillage history all shape where water infiltrates, perches, runs off, or ponds—and how crops develop across the season.

This suite helps **agronomists, GIS analysts, researchers, and farm managers**:
1. **Diagnose soil and terrain constraints** prior to field operations (effective rooting/edaphic depth limits, saturated hydraulic conductivity $K_{sat}$, available water capacity $\text{AWC}$, bulk density, and relief).
2. **Simulate storm runoff, ponding, interflow, and water table dynamics** at field or subwatershed scale, complete with 2D maps, 3D terrain/water visualizations, 8-step *timelapse* sequences, and agronomic ponding-threshold reports.
3. **Bridge historical reanalysis and near-real-time weather** by pairing long-term datasets (**CHIRPS**, **ERA5-Land**) with recent-day gap-filling sources (**Open-Meteo REST API**, **NOAA/NWS RTMA**, **NOAA GFS**, **NCEP Stage IV / MRMS** support) and nearby stations (**NWS/ASOS**, **USCRN**, **experimental**, and **COOP**).
4. **Track crop and moisture conditions** using **Sentinel-2** and **Landsat** spectral indices (**NDVI**, **NDWI**, **SAVI**, **EVI**, **NDMI**, **LAI**) alongside daily weather and growing degree days (**GDD**).

---

## Repository Structure

```text
GIT-RemoteSensing/
├── README.md                  # Repository landing page (this file)
├── 04_Geohub/                 # Integrated data compilation, soils, climate & crop app
│   ├── README.md              # GeoHub technical documentation
│   ├── app.py
│   ├── requirements.txt
│   └── geohub/
├── 05_Water_Model/            # Event-based surface/subsurface hydrologic & 3D modeling app
│   ├── README.md              # Water Model technical documentation
│   ├── app.py
│   ├── requirements.txt
│   └── water_model/
├── modules_base/              # Foundational Soils, Climate, and CropMonitor modules & READMEs
│   └── README.md
└── theory/                    # Optional theoretical reference notes (recommended)
```

### Integrated Applications vs. Base Modules
* **Integrated Applications (`04_Geohub` & `05_Water_Model`):** Full interactive Streamlit workflows combining spatial data access, Google Earth Engine processing, hydro-pedological and spectral analytics, visual diagnostics, and exports.
* **Foundational Modules (`modules_base`):** Core building blocks for soil spatial analysis, climate analysis, and crop monitoring that serve as technical foundations and standalone references alongside the integrated apps.

---

## Visual Preview & Demo

> *Short walkthroughs and screenshots illustrating AOI selection, hydro-pedological simulation, 3D ponding timelapse, and agronomic decision support.*

<!-- Drop a short .mp4 walkthrough directly in GitHub's README editor or reference a lightweight GIF: -->
![Water Model 3D Timelapse](assets/water_model_demo.gif)

| Water Model · 3D Surface Ponding | Water Model · Agronomic Report | GeoHub · Soil, Climate & Crop |
| :---: | :---: | :---: |
| ![3D Ponding](assets/water_model_3d.png) | ![Agronomic Report](assets/water_model_report.png) | ![GeoHub Overview](assets/geohub_overview.png) |

---

## Concrete Application Example

Consider a **45 ha agricultural field (AOI)** in **Minnesota** evaluated after a multi-day storm event or during the growing season:

1. **Define AOI & Subwatershed:** Draw or upload the field polygon (`EPSG:4326`, area computed in Albers Equal Area `EPSG:5070`) and optionally include a **USGS WBD (`HUC12` / `HUC10`)** subwatershed to evaluate external runoff inflow or full subwatershed behavior.
2. **Select Event & Recent Weather:** Pick a historical rainfall event from **CHIRPS** (integrating contiguous storm days and hourly duration/intensity via **ERA5-Land Hourly**) or set a manual event, while automatically filling recent days up to today via **Open-Meteo REST**, **NOAA/NWS RTMA**, **NOAA GFS**, or **NCEP Stage IV / MRMS** support—plus optional nearby **NWS/ASOS/experimental** stations sorted by distance to the AOI.
3. **Run Diagnostics & Compare Scenarios:** Inspect **SSURGO** soil constraints (effective depth, $\text{AWC}$, $K_{sat,\text{sup}}$, restrictive $K_{sat,\text{min}}$, porosity, and water table depth), review 2D/3D ponding and 8-stage *timelapse* dissipation in **Water Model**, evaluate the agronomic ponding threshold under different tillage/residue management choices, and cross-check **NDVI / NDWI / SAVI / LAI** in **GeoHub**.

---

## Key Advantages & Limitations

### Advantages
* **End-to-End Physical Link:** Connects microtopography, soil horizon properties, antecedent moisture, deep moisture/water table cues, and rainfall intensity in a unified workflow.
* **Fallback Resilience:** Includes multi-endpoint retries, spatial/GEE fallbacks (such as OpenLandMap USDA 250 m when SSURGO endpoints are unavailable, and elevation fallbacks), and recent-day gap filling.
* **Rich Visuals & Exports:** Provides interactive maps, 2D/3D plots, 3D *timelapse* GIF export with frozen camera angle, CSV/ZIP data exports, and PDF technical guide export.

### Limitations
* **Regional Datasets in U.S. Workflows:** **USDA-NRCS SSURGO** and **USGS WBD (`HUC12`/`HUC10`)** are specific to the United States; non-U.S. areas require alternative/global inputs where supported.
* **Scale & Revisit Constraints:** Grid resolution, meteorological product footprints, and cloud-free **Sentinel-2** / **Landsat** availability affect fine micro-relief and short-duration convective detail.
* **Decision Support, Not Field Calibration:** Ponding thresholds, residue/tillage sensitivity estimates, and subsurface outputs are model-based estimates and do not replace field observations or site calibration.

---

## Theoretical Background (`theory/`)

Recommended reference notes to document the physical and remote-sensing equations behind the tools:

* `theory/01_soil_hydrophysics_and_effective_depth.md` — Soil texture, bulk density, porosity, field capacity, wilting point, $\text{AWC}$, drainable porosity, Saxton & Rawls pedotransfer functions, and agronomic vs. edaphic depth limits.
* `theory/02_infiltration_runoff_and_subsurface_flow.md` — Canopy interception, $\text{CN}$ adjustments (cover, slope, antecedent moisture), hourly Green-Ampt infiltration, restrictive percolation, kinematic *interflow*, and water table / capillary rise.
* `theory/03_surface_routing_and_timelapse.md` — 2D free-surface cellular automaton routing, depression ponding, subwatershed inflows, and post-event recession/evapotranspiration steps.
* `theory/04_remote_sensing_and_agrometeorology.md` — Spectral indices (**NDVI**, **NDWI**, **SAVI**, **EVI**, **NDMI**, **LAI**), **GDD**, **PET**, historical reanalysis vs. near-real-time gap filling, and station data integration.

---

## Agronomic Decision-Making & Action Plan

| Diagnostic Signal | Field Interpretation | Recommended Agronomic Action Plan |
| :--- | :--- | :--- |
| **Persistent ponding in depressions** (slow recession across *timelapse* stages) | Root-zone oxygen stress, nitrogen loss risk, stand gaps, and higher disease pressure in low spots. | Evaluate surface drainage channels or tile/subsurface drainage in chronic lows; adjust seeding rate, planting timing, or variety/hybrid tolerance in low zones. |
| **High runoff on slopes / lower ponding threshold under tillage or low residue** | Reduced surface protection against raindrop impact, crusting/sealing, or lower effective infiltration. | Maintain high residue cover, favor persistent residues (e.g., corn, small grains, cover crops) over fragile/fast-decomposing residues where suitable, limit tillage, and avoid traffic on wet/plastic soils. |
| **Restrictive subsurface layer ($K_{sat,\text{min}} \ll K_{sat,\text{sup}}$ or shallow limit)** | Perched water, lateral *interflow*, or restricted rooting above dense/clayey layers. | Check whether restriction is a tillage pan or natural horizon before subsoiling; align rooting expectations and nitrogen management with realistic zone storage. |
| **Low $\text{AWC}$ or shallow water table dynamics** | Narrow buffer between water deficit and saturation excess. | Delineate management zones by relative elevation and soil constraints; tailor nitrogen splits, planting windows, and water management to each zone. |

---

## Quick Start

1. Install dependencies from the target app folder (`04_Geohub` or `05_Water_Model`):
   ```bash
   pip install -r requirements.txt
   ```
2. Configure Google Earth Engine via `.streamlit/secrets.toml` (`[gee_service_account]` and optional `gee_project`) or `earthengine authenticate` (**GeoHub**'s soil module can still run if GEE is unavailable).
3. Launch the application:
   ```bash
   streamlit run app.py
   ```