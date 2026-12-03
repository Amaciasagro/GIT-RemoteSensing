# Geospatial & Agronomic Modeling Workflows (`GIT-RemoteSensing`)

Modular Python and Streamlit applications, spatial scripts, and notebooks connecting **field-level agronomic context** (soils, topography, water dynamics, and crop behavior) with **data and modeling workflows**.

## Integrated Applications

### [`04_Geohub`](04_Geohub/) — Multi-Source Spatial & Agronomic Hub
![Geohub](04_Geohub/assets/Image1.png)
Modular Streamlit application (`core/`, `modules/`, `services/`) bringing together area-of-interest (AOI) selection, soil layers (USDA/SSURGO), climate/weather services, and crop/remote-sensing modules in a single workflow.

* ![Soil Tab](04_Geohub/assets/Image2.png)

* ![Climate Tab](04_Geohub/assets/Image4.png)

* ![Crop Tab](04_Geohub/assets/Image6.png)

### [`05_Water_Model`](05_Water_Model/) — Terrain, Hydrology & Water Dynamics
Focused workflow (`pipeline.py`, `hydro_model.py`, `geo_utils.py`, `soil_client.py`, `gee_client.py`, `map_utils.py`, `plots.py`, and `ui_tabs.py`) for exploring elevation/terrain, surface water accumulation, and environmental context.

* ![Comparing Maps](05_Water_Model/assets/Image1.png)

* ![3D View](05_Water_Model/assets/Image2.png)

---

## Foundational Modules ([`modules_base/`](modules_base/))
Earlier prototype modules and notebooks documenting iterative development prior to the integrated apps:
* **[`01_USA_Soils_analysis`](modules_base/01_USA_Soils_analysis/README.md)**: Soil data, terrain/3D DEM exploration, and spatial analysis tabs/utilities.
* **[`02_Climate_Analyzer`](modules_base/02_Climate_Analyzer/README.md)**: Climate series, anomalies, water balance, risk indicators, and comparison views.
* **[`03_CropMonitor`](modules_base/03_CropMonitor/README.md)**: Crop monitoring workflows and notebooks.

## Approach
* **Field-to-Model Alignment:** Grounding remote sensing, weather, and soil layers in real agronomic and spatial variability.
* **Modular Structure:** Separating data clients, processing/modeling logic, visualization, and interactive UI tabs.
* **Decision-Support Orientation:** Turning multi-source environmental and terrain inputs into clearer analytical views.

## Quick Start
Each app includes its own `requirements.txt` (with `.devcontainer/devcontainer.json` at the root):

```bash
pip install -r 04_Geohub/requirements.txt
streamlit run 04_Geohub/app.py

pip install -r 05_Water_Model/requirements.txt
streamlit run 05_Water_Model/app_water_model.py
```

```