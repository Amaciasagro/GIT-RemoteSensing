# 💧 Water Model (`05_Water_Model`) — Terrain, Hydrology & Water Dynamics

**Event-based surface and subsurface hydrological modeling platform integrating microtopography, restrictive soil horizons, and storm forcing to simulate runoff and depression ponding.**

---

## Overview

**Water Model** (`05_Water_Model`) is an interactive Streamlit geospatial simulation tool designed to analyze how terrain micro-relief, soil hydraulic properties, and precipitation events interact at field and corridor scale.

By coupling Digital Elevation Models (DEM), **USDA-NRCS SSURGO** soil profiles, and historical or near-real-time storm forcing via **Google Earth Engine (GEE)**, the module identifies flow accumulation pathways, infiltration bottlenecks, and low-lying depressions prone to surface ponding and restricted field access.

---

## Key Analytical Capabilities

### 1. 🗺️ Dual-Map Spatial Comparison (Runoff, Infiltration & Drainage)
Synchronized split-screen Folium viewer comparing event-driven hydrological outputs alongside hydrographic reference networks:
* **Accumulated Water Depth & Ponding (mm):** Spatial distribution of surface water accumulation and depression storage across the Area of Interest (AOI).
* **Subsurface Infiltration Dynamics (mm):** Pixel-level infiltration tracking governed by soil saturated hydraulic conductivity ($K_{\text{sat}}$), available water capacity ($\text{AWC}$), and restrictive horizons.
* **Drainage Network Integration:** Overlays **HydroSHEDS** and **NHD** channel hierarchies scaled by discharge and flow accumulation, plus subwatershed summary statistics (mean and maximum ponding depth).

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
├── app_water_model.py      # Main Streamlit entry point & application state
├── pipeline.py             # End-to-end hydrological simulation orchestrator
├── hydro_model.py          # Runoff generation, infiltration & ponding engine
├── geo_utils.py            # Spatial reprojection (EPSG:5070), DEM & raster utilities
├── soil_client.py          # USDA-NRCS SSURGO SDA soil parameter extraction
├── gee_client.py           # Google Earth Engine Sentinel-2 & storm forcing client
├── map_utils.py            # Split-screen Folium map & HydroSHEDS/NHD overlays
├── plots.py                # Plotly 3D surface meshes & hydrological charts
├── ui_tabs.py              # Modular Streamlit UI layout & interactive controls
├── requirements.txt        # Module-specific Python dependencies
└── assets/                 # Simulation screenshots & 3D renders
    ├── Image1.png
    └── Image2.png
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