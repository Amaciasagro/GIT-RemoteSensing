# AgTech & GeoSpatial Data Science Portfolio (`GIT-RemoteSensing`)

**Turning spatial, soil, terrain, and climate data into intelligent agronomic solutions.**

I am an **Agronomist** and **GIS Analyst**, specialized in translating complex field-level agronomic needs into automated geospatial workflows (*pipelines*) and interactive minimum viable products (MVPs).

---

## Featured Applications

### 🌐 [GeoHub (`04_Geohub`) — Multi-Source Spatial & Agronomic Hub](04_Geohub/README.md)
Modular Streamlit application (`app.py` + `geohub/` package organized into `core/`, `modules/`, and `services/`) uniting area-of-interest (AOI) selection, USDA soil layers, climate/weather services, and multi-temporal satellite crop monitoring in a single workflow.
* **Technologies:** Python, Streamlit, Google Earth Engine (GEE), USDA-NRCS SSURGO SDA, Folium (`streamlit-folium`), Plotly, GeoPandas, Shapely, PyProj.
* **Impact:** Eliminates manual multi-portal data gathering by harmonizing soil horizon profiles ($0\text{–}200\text{ cm}$), historical and near-real-time weather series (CHIRPS + ERA5-Land + station gap-filling), and Sentinel-2 / Landsat spectral trajectories at field scale.

![GeoHub Overview](04_Geohub/assets/Image1.png)

* **Soil Tab (USDA SSURGO Map Units & Hydraulic KPIs):**
  ![Soil Tab](04_Geohub/assets/Image2.png)
* **Climate Tab (Regional Water Balance $P - \text{ET}_o$ & Weather Series):**
  ![Climate Tab](04_Geohub/assets/Image4.png)
* **Crop Tab (Split-Screen Bi-Temporal & Multi-Index Satellite Comparator):**
  ![Crop Tab](04_Geohub/assets/Image6.png)

---

### 💧 [Water Model (`05_Water_Model`) — Terrain, Hydrology & Water Dynamics](05_Water_Model/README.md)
Event-based surface and subsurface hydrological simulation platform (`app_water_model.py` + `water_model/` package: `pipeline.py`, `hydro_model.py`, `geo_utils.py`, `draw_measure.py`, `soil_client.py`, `gee_client.py`, `recent_weather.py`, `map_utils.py`, `plots.py`, `ui_tabs.py`, and `guide_utils.py`) for analyzing microtopography, runoff generation, subsurface infiltration, and depression ponding.
* **Technologies:** Python, Streamlit (Custom Components v2), Google Earth Engine (3DEP DEM, Sentinel-2, CHIRPS, ERA5-Land, USGS WBD / HydroSHEDS), USDA-NRCS SSURGO, Rasterio, Shapely, PyProj (`EPSG:5070`), Plotly 3D, Leaflet / Folium.
* **Impact:** Connects DEM micro-relief, restrictive soil horizons ($K_{\text{sat}}$, AWC), and storm hyetographs to simulate 2D overland routing, 3D surface ponding accumulation, synchronized bi-layer thematic diagnostics (with freehand sketching and `EPSG:5070` transect/zone profiling), and management-specific agronomic ponding thresholds.

* **Synchronized 2D Dual-Map Hydrological Comparison:**
  ![Comparing Maps](05_Water_Model/assets/Image1.png)
* **3D Terrain Relief & Surface Water Accumulation View:**
  ![3D View](05_Water_Model/assets/Image3.gif)

---

## Foundational Modules ([`modules_base/`](modules_base/README.md))

Earlier standalone prototypes and Jupyter notebooks documenting the iterative engineering behind the integrated platforms:

* 🗺️ **[`01_USA_Soils_analysis`](modules_base/01_USA_Soils_analysis/README.md):** Vector geoprocessing, USDA-NRCS soil queries, topographic contour/hillshade modeling, and 3D DEM terrain exploration.
* 🌦️ **[`02_Climate_Analyzer`](modules_base/02_Climate_Analyzer/README.md):** Automated satellite climate extraction (ERA5-Land + CHIRPS), FAO-56 Penman-Monteith $\text{ET}_o$, precipitation anomalies, spatial water balance, and thermal risk indicators.
* 🌱 **[`03_CropMonitor`](modules_base/03_CropMonitor/README.md):** Multispectral crop phenology monitoring and biomass estimation using $\text{NDVI}$, $\text{NDWI}$, $\text{EVI}$, $\text{SAVI}$, and $\text{LAI}$.

---

## 📂 Repository Architecture

```text
GIT-RemoteSensing/
├── 04_Geohub/                      # Integrated Multi-Source Spatial & Agronomic Hub
│   ├── app.py                      # Streamlit entry point
│   ├── README.md
│   ├── requirements.txt
│   ├── assets/                     # Image1.png .. Image7.png
│   └── geohub/                     # Modular package (config.py, core/, modules/, services/)
├── 05_Water_Model/                 # Surface & Subsurface Hydrological Modeling Platform
│   ├── app_water_model.py          # Streamlit entry point
│   ├── README.md
│   ├── requirements.txt
│   ├── assets/                     # Image1.png, Image2.png, Image3.gif
│   └── water_model/                # Hydrological engine, GEE/SSURGO clients & 2D/3D UI
├── modules_base/                   # Standalone foundational prototypes & notebooks
│   ├── 01_USA_Soils_analysis/
│   ├── 02_Climate_Analyzer/
│   └── 03_CropMonitor/
├── .devcontainer/devcontainer.json # Cloud / Codespaces development environment
├── .gitignore
└── README.md
```

---

## 🛠️ Tech Stack

* **Languages & Environments:** Python (Advanced), Jupyter Notebooks, VS Code (Local), Google Colab (Cloud).
* **Data Science & GIS:** Google Earth Engine (GEE) API, GeoPandas, Rasterio, Shapely, PyProj, Pandas, NumPy, QGIS.
* **Visualization & Apps:** Streamlit, Leaflet / Folium, Plotly (2D/3D), Matplotlib.
* **Version Control:** Git & GitHub (modular architecture and collaborative development).

---

## 🚀 Quick Start

Each application defines its own `requirements.txt` and can be launched from the repository root:

```bash
# Run GeoHub (04_Geohub)
pip install -r 04_Geohub/requirements.txt
streamlit run 04_Geohub/app.py

# Run Water Model (05_Water_Model)
pip install -r 05_Water_Model/requirements.txt
streamlit run 05_Water_Model/app_water_model.py
```

---

## 📬 Contact

* **Location:** Forest Lake, MN, USA (Open to relocation & remote projects).
* **LinkedIn:** [Ariel Macías](https://www.linkedin.com/in/ariel-macias-509b0718a)
* **Email:** amacias.agro@gmail.com
