# 🌐 GeoHub (`04_Geohub`) — Multi-Source Spatial & Agronomic Hub

**Unified geospatial decision-support platform integrating USDA soil profiles, reanalysis climate series, and multi-temporal satellite imagery at field scale.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-App-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)
[![Google Earth Engine](https://img.shields.io/badge/Google%20Earth%20Engine-API-4285F4?logo=google-earth&logoColor=white)](https://earthengine.google.com/)
[![USDA SSURGO](https://img.shields.io/badge/Data-USDA%20SSURGO%20%2F%20SoilWeb-14532D)](https://sdmdataaccess.nrcs.usda.gov/)

---
[![Streamlit App](https://img.shields.io/badge/-Streamlit-FF4B4B?style=flat&logo=streamlit&logoColor=white)]([![Streamlit App](https://img.shields.io/badge/-Streamlit-FF4B4B?style=flat&logo=streamlit&logoColor=white)](https://git-remotesensing-6zxy3ls75v9oqzuczkhsll.streamlit.app/))

## Overview

**GeoHub** eliminates manual multi-portal data gathering by consolidating area-of-interest (AOI) delineation, pedological characterization, meteorological time-series, and multispectral vegetation monitoring into a single interactive Streamlit application.

Built with a modular package architecture (`geohub/core/`, `geohub/modules/`, `geohub/services/`), it allows agronomists, vegetation managers, and spatial analysts to inspect site conditions, compare spectral changes across dates, and export standardized spatial summaries in seconds.

![GeoHub Overview](assets/Image1.png)

---

## Key Analytical Modules

### 1. 🧱 Soils — USDA SSURGO & Terrain Characterization
Automated spatial queries against the **USDA-NRCS Soil Data Access (SDA)** service and **SoilWeb/CASO** layers for any user-defined AOI:
* **Area-Weighted Hydraulic KPIs:** Computes dominant USDA textural class, Field Capacity (mm), Wilting Point (mm), Available Water Capacity (AWC), and saturated hydraulic conductivity ($K_{\text{sat}}$) across the selected depth interval.
* **Thematic Map Unit (MUKEY) Explorer:** Interactive Folium map displaying soil polygons by textural class, drainage class, or hydraulic properties.
* **Subsurface Profiles & Textural Triangle:** Depth-resolved grain-size distribution ($0\text{–}200\text{ cm}$ sand, silt, and clay percentages) alongside an interactive USDA textural triangle and 3D terrain relief view.

| Thematic Soil Map & Hydraulic KPIs | Horizon Profiles & USDA Textural Triangle |
| :---: | :---: |
| ![Soil Thematic Map](assets/Image2.png) | ![Soil Profiles and Triangle](assets/Image3.png) |

---

### 2. 🌦️ Climate — Water Balance & Thermal Accumulation
Spatiotemporal climate extraction powered by **Google Earth Engine** combining **CHIRPS** precipitation and **ERA5-Land** reanalysis datasets:
* **Regional Climatic Water Balance ($P - \text{ET}_o$):** Spatial overlay contrasting precipitation against reference evapotranspiration ($\text{ET}_o$) to detect moisture-deficit stress or water-surplus conditions.
* **Daily & Cumulative Weather Series:** Interactive Plotly charts tracking daily/cumulative rainfall, $T_{\max}$, $T_{\text{mean}}$, $T_{\min}$, and **Growing Degree Days (GDD)** above customizable base thresholds to model vegetation regrowth rates and operational windows.

| Regional Climatic Water Balance Map | Daily Precipitation & GDD Time Series |
| :---: | :---: |
| ![Water Balance Map](assets/Image4.png) | ![Daily Climate and GDD](assets/Image5.png) |

---

### 3. 🛰️ Crop & Vegetation — Multi-Temporal Satellite Monitoring
Cloud-filtered **Sentinel-2 SR Harmonized** and **Landsat** spectral processing via Google Earth Engine:
* **Split-Screen Bi-Temporal & Multi-Index Comparator:** Synchronized dual-map viewer enabling side-by-side comparison across two dates or two spectral indices (e.g., $\text{NDVI}$ green biomass vs. $\text{NDMI}$ canopy moisture content).
* **Spectral Trajectory & Quantitative Change Detection ($\Delta$):** Interactive AOI time-series for $\text{NDVI}$, Leaf Area Index ($\text{LAI}$), $\text{SAVI}$, and $\text{NDWI}$ with automated period-over-period absolute ($\Delta$) and percentage ($\Delta\%$) change tables.

| Split-Screen Dual-Layer Comparator | Spectral Time Series & Numeric Delta Table |
| :---: | :---: |
| ![Split-Screen Satellite Viewer](assets/Image6.png) | ![Spectral Time Series](assets/Image7.png) |

---

## Repository Structure

```text
04_Geohub/
├── app.py                  # Main Streamlit entry point & tab orchestration
├── README.md               # Module documentation
├── requirements.txt        # Module-specific Python dependencies
├── assets/                 # Dashboard screenshots (Image1.png .. Image7.png)
└── geohub/                 # Core application package
    ├── config.py           # Global constants, palettes & styling
    ├── core/               # AOI geometry handling, maps, charts, sidebar, state & export
    │   ├── aoi.py
    │   ├── charts.py
    │   ├── export.py
    │   ├── maps.py
    │   ├── sidebar.py
    │   └── state.py
    ├── modules/            # Analytical UI tabs (Overview, Soils, Climate, Crop)
    │   ├── overview.py
    │   ├── soils.py
    │   ├── climate.py
    │   └── crop.py
    └── services/           # External data clients (GEE, USDA-NRCS SDA, recent weather)
        ├── gee.py
        ├── recent_weather.py
        └── usda.py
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
pip install -r 04_Geohub/requirements.txt

# Authenticate Google Earth Engine (first time only)
earthengine authenticate

# Run GeoHub
streamlit run 04_Geohub/app.py
```

---

## 🛠️ Tech Stack

* **Frontend & Visualization:** Streamlit, Folium (`streamlit-folium`), Plotly (2D/3D interactive charts).
* **Geospatial & Remote Sensing:** Google Earth Engine Python API, GeoPandas, Shapely, PyProj, Rasterio.
* **Data Sources:** USDA-NRCS SSURGO SDA, CHIRPS Daily Precipitation, ERA5-Land Reanalysis, Copernicus Sentinel-2 SR Harmonized, USGS Landsat.

---

## 📬 Author & Links

* **Portfolio Root:** [GIT-RemoteSensing](../README.md)
* **Author:** Ariel Jorge Macías — Agronomist (Agronomic Engineer) & GIS Analyst
* **LinkedIn:** [Ariel Macías](https://www.linkedin.com/in/ariel-macias-509b0718a)
* **Email:** amacias.agro@gmail.com