# AgTech & GeoSpatial Data Science Portfolio (`GIT-RemoteSensing`)

**Turning spatial, soil, terrain, and climate data into intelligent agronomic solutions.**

I am an **Agronomist (Agricultural Engineer)** and **GIS Analyst**, specialized in translating complex field-level agronomic needs into automated geospatial workflows (*pipelines*) and interactive minimum viable products (MVPs).

---

## Featured Applications

### 🌐 [GeoHub (`04_Geohub`) — Multi-Source Spatial & Agronomic Hub](04_Geohub/)
Modular Streamlit application (`core/`, `modules/`, `services/`) uniting area-of-interest (AOI) selection, soil layers, climate/weather services, and satellite crop monitoring in a single workflow.
* **Technologies:** Python, Streamlit, Google Earth Engine (GEE), USDA-NRCS SSURGO SDA, Folium, Plotly, GeoPandas.
* **Impact:** Eliminates manual multi-portal data gathering by harmonizing soil horizon profiles, historical and near-real-time weather series, and Sentinel-2 / Landsat spectral trajectories at field scale.

![GeoHub Overview](04_Geohub/assets/Image1.png)

* **Soil Tab:** ![Soil Tab](04_Geohub/assets/Image2.png)
* **Climate Tab:** ![Climate Tab](04_Geohub/assets/Image4.png)
* **Crop Tab:** ![Crop Tab](04_Geohub/assets/Image6.png)

---

### 💧 [Water Model (`05_Water_Model`) — Terrain, Hydrology & Water Dynamics](05_Water_Model/)
Event-based surface and subsurface hydrological workflow (`pipeline.py`, `hydro_model.py`, `geo_utils.py`, `soil_client.py`, `gee_client.py`, `map_utils.py`, `plots.py`, and `ui_tabs.py`) for exploring microtopography, runoff generation, and depression ponding.
* **Technologies:** Python, Streamlit, GEE, USDA SSURGO, Rasterio, Shapely, PyProj (`EPSG:5070`), Plotly 3D, Folium.
* **Impact:** Connects DEM micro-relief, restrictive soil horizons, and historical/near-real-time storm forcing to simulate runoff, ponding depths, 3D surface accumulation, and agronomic ponding thresholds.

* **Comparing Maps (Slope vs. Runoff / Ponding):** ![Comparing Maps](05_Water_Model/assets/Image1.png)
* **3D Terrain & Water Accumulation View:** ![3D View](05_Water_Model/assets/Image2.png)

---

## Foundational Modules ([`modules_base/`](modules_base/))

Earlier prototype modules and notebooks documenting iterative development prior to the integrated applications:

* 🗺️ **[`01_USA_Soils_analysis`](modules_base/01_USA_Soils_analysis/README.md):** Vector geoprocessing, USDA soil data queries, terrain/3D DEM exploration, and spatial attribute mapping.
* 🌦️ **[`02_Climate_Analyzer`](modules_base/02_Climate_Analyzer/README.md):** Automated satellite climate extraction (ERA5 + CHIRPS), reference evapotranspiration ($\text{ET}_o$), anomalies, water balance, and risk indicators.
* 🌱 **[`03_CropMonitor`](modules_base/03_CropMonitor/README.md):** Multispectral crop phenology monitoring and biomass estimation using $\text{NDVI}$, $\text{NDWI}$, $\text{EVI}$, $\text{SAVI}$, and $\text{LAI}$.

---

## 🛠️ Tech Stack

* **Languages & Environments:** Python (Advanced), Jupyter Notebooks, VS Code (Local), Google Colab (Cloud).
* **Data Science & GIS:** Google Earth Engine (GEE) API, GeoPandas, Rasterio, Shapely, PyProj, Pandas, NumPy, QGIS.
* **Visualization & Apps:** Streamlit, Folium, Plotly (2D/3D), Matplotlib.
* **Version Control:** Git & GitHub (modular architecture and collaborative development).

---

## 🚀 Quick Start

Each integrated application includes its own `requirements.txt` (with `.devcontainer/devcontainer.json` at the root):

```bash
# Run GeoHub
pip install -r 04_Geohub/requirements.txt
streamlit run 04_Geohub/app.py

# Run Water Model
pip install -r 05_Water_Model/requirements.txt
streamlit run 05_Water_Model/app_water_model.py
```

---

## 🎓 Education & Certifications

* **Agricultural Engineer** (Faculty of Agricultural Sciences - UNNE // Corrientes, Argentina).
* **GIS Analyst Assistant** (Instituto Superior Escuela de Robótica e Inglés // Misiones, Argentina).
* **Fundamentals of Remote Sensing** (ARSET - NASA).
* **Data Analysis with Python for Agriculture** (UNC).

---

## 📬 Contact

* **Location:** Forest Lake, MN, USA (Open to relocation & remote projects).
* **LinkedIn:** [Ariel Macías](https://www.linkedin.com/in/ariel-macias-509b0718a)
* **Email:** amacias.agro@gmail.com