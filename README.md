# Geospatial & Agronomic Modeling Workflows (`GIT-RemoteSensing`)

This repository contains modular Python and Streamlit applications, geospatial scripts, and notebooks developed to connect **agronomic field realities** (soils, topography, water dynamics, and crop performance) with **spatial data and modeling workflows**.

## Repository Structure

### Integrated Applications
* **`04_Geohub/`**: Modular Streamlit application integrating area-of-interest (AOI) handling, soil data services (USDA/SSURGO), climate/weather datasets, and crop/remote-sensing modules (`core/`, `modules/`, `services/`).
* **`05_Water_Model/`**: Terrain, surface hydrology, and water-dynamics workflow (`pipeline.py`, `hydro_model.py`, `geo_utils.py`, `soil_client.py`, `gee_client.py`, `map_utils.py`, `plots.py`, and `ui_tabs.py`) built to explore spatial water accumulation and environmental context.

### Foundational Modules (`modules_base/`)
Earlier prototype modules and notebooks documenting progressive development across soils, climate, and crop monitoring:
* **`modules_base/01_USA_Soils_analysis/`**: Soil data, terrain/3D DEM exploration, and spatial analysis tabs/utilities.
* **`modules_base/02_Climate_Analyzer/`**: Climate series, anomalies, water balance, risk indicators, and comparison views.
* **`modules_base/03_CropMonitor/`**: Crop monitoring workflows and notebooks.

## Key Focus Areas
* **Field-to-Model Alignment:** Grounding remote sensing, weather, and soil layers in agronomic context and spatial variability.
* **Modular & Reproducible Pipelines:** Separating data access, processing/modeling logic, visualization, and interactive interfaces.
* **Precision & Sustainable Ag Support:** Translating heterogeneous soil, terrain, and climate signals into clearer decision-support workflows.

## Getting Started
Each module includes its own `requirements.txt` (and a `.devcontainer/devcontainer.json` is provided at the root). Example execution:

```bash
pip install -r 04_Geohub/requirements.txt
streamlit run 04_Geohub/app.py
```

*(Note: Google Earth Engine and external API calls require prior authentication/credentials in your local environment.)*