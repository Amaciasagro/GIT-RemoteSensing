# 💧 Water Model (`05_Water_Model`) — Terrain, Hydrology & Water Dynamics

**Event-based surface and subsurface hydrological modeling platform integrating microtopography, restrictive soil horizons, and storm forcing to simulate runoff and depression ponding.**

---
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Streamlit App](https://img.shields.io/badge/-Streamlit-FF4B4B?style=flat&logo=streamlit&logoColor=white)](https://git-remotesensing-6zxy3ls75v9oqzuczkhsll.streamlit.app/)
[![Google Earth Engine](https://img.shields.io/badge/Google%20Earth%20Engine-API-4285F4?logo=google-earth&logoColor=white)](https://earthengine.google.com/)
[![USDA SSURGO](https://img.shields.io/badge/Data-USDA%20SSURGO%20%2F%20SoilWeb-14532D)](https://sdmdataaccess.nrcs.usda.gov/)


## Overview

**Water Model** (`05_Water_Model`) is an interactive Streamlit geospatial simulation tool designed to analyze how terrain micro-relief, soil hydraulic properties, and precipitation events interact at field and corridor scale.

By coupling Digital Elevation Models (DEM), **USDA-NRCS SSURGO** soil profiles, and historical or near-real-time storm forcing via **Google Earth Engine (GEE)**, the module identifies flow accumulation pathways, infiltration bottlenecks, and low-lying depressions prone to surface ponding and restricted field access.

---

## Key Analytical Capabilities

### 1. 🗺️ Synchronized Dual-Map 2D Comparison, Freehand Sketching & Transect Profiling
Interactive side-by-side Leaflet viewer (built with Streamlit Custom Components v2) comparing any pair of modeled thematic rasters with hydrographic reference networks:
* **Real-Time Bidirectional Camera & Drawing:** Linked pan/zoom camera across any two selected thematic variables (ponding depth, runoff, infiltration, interflow, water table depth, soil moisture, CN, slope, DEM, NDVI, NDWI), with bidirectional freehand sketching and `Leaflet.draw` vertex tools (`EPSG:5070` lengths/areas, `rasterio` longitudinal elevation/runoff profiles, and agronomic inferences).
* **Accumulated Water Depth & Subsurface Infiltration (mm):** Contrasts surface depression storage against pixel-level infiltration governed by saturated hydraulic conductivity ($K_{\text{sat}}$), available water capacity ($\text{AWC}$), and restrictive horizons.
* **Drainage Network & Subwatershed Integration:** Overlays **HydroSHEDS** and **NHD** channel hierarchies scaled by discharge and flow accumulation alongside **USGS WBD** subwatershed metrics.

| Split-Screen Viewer: Accumulated Water Depth vs. Infiltration |
| :---: |
| ![Split-Screen Hydrological Comparison](assets/Image1.png) |

---

### 2. 🏔️ 3D DEM Relief & Surface Ponding Visualization
Interactive three-dimensional terrain surface modeling built with **Plotly 3D** and **Rasterio** in equal-area projection (`EPSG:5070`):
* **DEM Microtopography & Sentinel-2 Draping:** Renders metric elevation surfaces ($x, y, z$ in meters) textured with cloud-free **Sentinel-2 SR Harmonized** satellite imagery for realistic terrain context.
* **Event-Based Ponding & Time-Step Progression:** Visualizes water depth accumulation ($\text{mm}$), ponded area ($\text{ha}$), and soil profile moisture ($\text{AWC}\%$) across pre-storm, peak-runoff, and post-event drainage stages.

| 3D Elevation Mesh with Sentinel-2 Texture & Ponding Depth |
| :---: |
| ![3D Terrain and Water Accumulation View](assets/Image3.gif) |

---

## Repository Structure

```text
05_Water_Model/
├── app_water_model.py          # Main Streamlit entry point & guided workflow orchestration
├── README.md                   # Module documentation
├── requirements.txt            # Module-specific Python dependencies
├── assets/                     # Simulation screenshots & 3D animated render
│   ├── Image1.png
│   ├── Image2.png
│   └── Image3.gif
└── water_model/                # Hydrological engine, data services & UI package
    ├── config.py               # Global constants, crop root depths & UI cards
    ├── pipeline.py             # End-to-end hydrological simulation orchestrator
    ├── hydro_model.py          # SCS-CN + Green-Ampt infiltration, 2D routing & agronomic report
    ├── geo_utils.py            # Spatial validation, EPSG:5070 metrics & UTM grid builder
    ├── draw_measure.py         # Bidirectional CCv2 dual-map sync, freehand pencil & rasterio profiler
    ├── soil_client.py          # USDA-NRCS SSURGO SDA horizon & hydraulic extractor
    ├── gee_client.py           # Google Earth Engine 3DEP DEM, Sentinel-2, CHIRPS, ERA5 & WBD/NHD
    ├── recent_weather.py       # Near-real-time weather gap-filling & NWS/ACIS station integration
    ├── map_utils.py            # 2D thematic rasters, color scales, WBD subwatersheds & drainage layers
    ├── plots.py                # Plotly 3D terrain/water meshes, hyetographs & soil charts
    ├── ui_tabs.py              # Modular Streamlit tabs (Config, Soil, Climate, Balance, 2D, 3D, Report)
    └── guide_utils.py          # Embedded technical guide & downloadable PDF manual generator
```

---

## 🚀 Installation & Quick Start

### 1. Prerequisites
* **Python 3.10+**
* An active **Google Earth Engine (GEE)** account authenticated locally (`earthengine authenticate` or service account credentials).

### 2. Setup & Launch
From the root of the `GIT-RemoteSensing` repository:

```bash
# Install dependencies
pip install -r 05_Water_Model/requirements.txt

# Authenticate Google Earth Engine (first time only)
earthengine authenticate

# Run Water Model
streamlit run 05_Water_Model/app_water_model.py
```

---

## 🛠️ Tech Stack

* **Frontend & 3D Visualization:** Streamlit, Folium (`streamlit-folium`), Plotly 3D.
* **Geospatial & Raster Processing:** Rasterio, Shapely, PyProj (`EPSG:5070`), GeoPandas, NumPy, SciPy.
* **Cloud & Environmental Data:** Google Earth Engine (GEE) API, USDA-NRCS SSURGO SDA, Copernicus Sentinel-2 SR Harmonized, HydroSHEDS / NHD.

---

## 📬 Author & Links

* **Portfolio Root:** [GIT-RemoteSensing](../README.md)
* **Author:** Ariel Jorge Macías — Agronomist (Agronomic Engineer) & GIS Analyst
* **LinkedIn:** [Ariel Macías](https://www.linkedin.com/in/ariel-macias-509b0718a)
* **Email:** amacias.agro@gmail.com