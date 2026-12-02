"""Export: CSV buttons per table and global ZIP (CSV + variable glossary at the end + metadata)."""
import csv
import io
import json
import zipfile
import pandas as pd
import streamlit as st

# Master dictionary of meanings and units to include at the end of each exported CSV
GLOSARIO_VARIABLES = {
    # Suelos (SSURGO / USDA-NRCS)
    "mukey": "Unique numeric identifier of the soil Map Unit in USDA-NRCS SSURGO (Map Unit Key)",
    "musym": "Local cartographic symbol of the Map Unit (Map Unit Symbol)",
    "muname": "Official descriptive name of the soil Map Unit",
    "pct_aoi": "Percentage of the field (AOI) area occupied by this Map Unit (%)",
    "area_ha": "Area within the field (AOI) corresponding to the unit (ha)",
    "area_uc_ha": "Area within the field (AOI) corresponding to the Map Unit (ha)",
    "cokey": "Unique identifier of the soil series or component within the MUKEY (Component Key)",
    "compname": "Name of the soil series or component (USDA Soil Series)",
    "comppct_r": "Representative percentage share of the series within the Map Unit (%)",
    "majcompflag": "Indicates whether the series is a major ('Yes') or minor ('No') component within the map unit",
    "n_componentes": "Number of series/components recorded within the Map Unit",
    "hydgrp": "USDA Soil Hydrologic Group (A = high infiltration to D = very low infiltration / high runoff)",
    "hsg": "Effective Soil Hydrologic Group (A, B, C or D)",
    "drainagecl": "Natural drainage class of the soil profile according to USDA",
    "slope_r": "Representative topographic slope of the component (%)",
    "taxclname": "Full taxonomic classification of the series according to Soil Taxonomy (USDA)",
    "hzname": "Genetic designation of the soil horizon (e.g. Ap, A, Bt, Bk, C)",
    "hzdept_r": "Depth of the upper boundary (top) of the horizon from the surface (cm)",
    "hzdepb_r": "Depth of the lower boundary (base) of the horizon from the surface (cm)",
    "depth_cm": "Effective depth integrated in the profile calculation (cm)",
    "textura": "USDA textural class weighted over the evaluated thickness",
    "textura_hz": "USDA textural class specific to the horizon",
    "sand": "Weighted mean sand content (% by weight, 0.05–2.0 mm)",
    "silt": "Weighted mean silt content (% by weight, 0.002–0.05 mm)",
    "clay": "Weighted mean clay content (% by weight, < 0.002 mm)",
    "sandtotal_r": "Total sand fraction in the horizon (% by weight)",
    "silttotal_r": "Total silt fraction in the horizon (% by weight)",
    "claytotal_r": "Total clay fraction in the horizon (% by weight)",
    "dbthirdbar_r": "Soil bulk density measured at 33 kPa / field capacity (g/cm³)",
    "dbovendry_r": "Oven-dry soil bulk density (g/cm³)",
    "ksat_r": "SSURGO tabular saturated hydraulic conductivity (µm/s)",
    "ksat_mmh": "Saturated hydraulic conductivity converted to infiltration/percolation rate (mm/h)",
    "wtenthbar_r": "Volumetric water content retained at 10 kPa (%)",
    "wthirdbar_r": "Volumetric water content at 33 kPa — Field Capacity, FC (%)",
    "wfifteenbar_r": "Volumetric water content at 1500 kPa — Permanent Wilting Point, PWP (%)",
    "awc_r": "Available Water Capacity per centimeter of soil (cm of water / cm of soil)",
    "fc_mm": "Water depth retained at Field Capacity over the integrated depth (mm)",
    "wp_mm": "Water depth at the Permanent Wilting Point over the integrated depth (mm)",
    "awc_mm": "Total Available / Plant-Available Water depth (FC - PWP) over the integrated depth (mm)",
    "om_r": "Soil Organic Matter — OM (% by weight)",
    "n_estimado_r": "Total nitrogen estimated by stoichiometric relationship with organic matter (~0.05 × OM, %)",
    "p_estimado_r": "Measured total/organic phosphorus (ptotal_r) or estimated from the organic fraction (~0.005 × OM, %)",
    "ph1to1h2o_r": "Soil reaction (pH measured in 1:1 soil:water suspension)",
    "ec_r": "Electrical Conductivity of the saturation extract — EC salinity (dS/m)",
    "ecec_r": "Effective Cation Exchange Capacity — ECEC (cmol(+)/kg)",
    "cec7_r": "Cation Exchange Capacity at pH 7.0 — CEC (cmol(+)/kg)",
    "esp_r": "Exchangeable Sodium Percentage — sodicity ESP (%)",
    "sar_r": "Sodium Adsorption Ratio in saturated paste — SAR (dimensionless)",
    # Climate (CHIRPS / ERA5-Land / Gap fill / Stations)
    "fecha": "Calendar date of the record (YYYY-MM-DD)",
    "mes": "Year and month of monthly aggregation (YYYY-MM)",
    "p_chirps": "Daily precipitation estimated by satellite + CHIRPS v2.0 stations (mm/day)",
    "p_era5": "Daily precipitation from the ECMWF ERA5-Land reanalysis + recent gap fill (mm/day)",
    "p_reciente": "Precipitation of the latest days covered by the recent update / fallback network (mm/day)",
    "p_precip": "Active daily precipitation series selected for the analysis (mm/day)",
    "t_media": "Daily mean air temperature at 2 m height (°C)",
    "t_min": "Daily minimum air temperature at 2 m height (°C)",
    "t_max": "Daily maximum air temperature at 2 m height (°C)",
    "pet": "Daily reference potential evapotranspiration — PET / ET0 (mm/day)",
    "swvl1": "Volumetric surface soil moisture (ERA5-Land 0–7 cm layer, m³ of water / m³ of soil)",
    "fuente_dia": "Origin or weather provider of the record on each date",
    "inicio": "Start date of the detected rainfall event (YYYY-MM-DD)",
    "fin": "End date of the detected rainfall event (YYYY-MM-DD)",
    "dias": "Total duration of the precipitation event (days)",
    "total_mm": "Total cumulative precipitation during the event (mm)",
    "max_dia_mm": "Maximum daily precipitation recorded within the event (mm)",
    "fecha_max": "Date on which the daily peak of the event occurred (YYYY-MM-DD)",
    "variable": "Name of the variable or parameter evaluated",
    "dias_con_dato": "Number of days with valid observations within the period",
    "faltantes_pct": "Percentage of days with no data available relative to the total range (%)",
    "ultima_fecha": "Latest date with valid data available in the series (YYYY-MM-DD)",
    # Crop / Sentinel-2 spectral indices
    "NDVI": "Normalized Difference Vegetation Index ((NIR - Red)/(NIR + Red), photosynthetic vigor)",
    "LAI": "Estimated Leaf Area Index (m² of leaf / m² of soil)",
    "EVI": "Enhanced Vegetation Index (lower saturation in dense canopies)",
    "EVI2": "2-band Enhanced Vegetation Index (red and near-infrared)",
    "SAVI": "Soil-Adjusted Vegetation Index (attenuates bare soil brightness)",
    "NDWI": "McFeeters Normalized Difference Water Index ((Green - NIR)/(Green + NIR))",
    "NDMI": "Normalized Difference Moisture Index ((NIR - SWIR1)/(NIR + SWIR1), leaf water content)",
    "valid": "Percentage of valid cloud- and shadow-free pixels within the AOI (%)",
    "Index": "Spectral vegetation index evaluated",
    "Value Date A": "Spatial mean value of the index in the field for the first selected date",
    "Value Date B": "Spatial mean value of the index in the field for the second selected date",
    "Cambio (B − A)": "Absolute difference of the index between Date B and Date A",
    "Change (%)": "Relative percentage change of the index between both dates (%)",
}


def csv_con_glosario_bytes(df):
    """
    Serializes a DataFrame to CSV bytes (UTF-8 with BOM so accents open correctly in Excel)
    appending at the end the Glossary of all variables present in the table.
    """
    buf = io.StringIO()
    df.to_csv(buf, index=False, lineterminator="\n")
    buf.write("\n\n")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["=== VARIABLE GLOSSARY (FINAL SECTION) ===", ""])
    writer.writerow(["Variable / Columna", "Agronomic / physical meaning and unit"])
    for col in df.columns:
        col_s = str(col)
        desc = GLOSARIO_VARIABLES.get(col_s)
        if desc is None:
            desc = GLOSARIO_VARIABLES.get(col_s.lower(), f"Data column '{col_s}' reported in the table.")
        writer.writerow([col_s, desc])
    return buf.getvalue().encode("utf-8-sig")


def registrar(nombre, df):
    """Saves a table for the global ZIP."""
    if isinstance(df, pd.DataFrame) and not df.empty:
        st.session_state.setdefault("exportables", {})[nombre] = df


def boton_csv(df, nombre, key, etiqueta="⬇️ Download CSV"):
    st.download_button(etiqueta, csv_con_glosario_bytes(df),
                       file_name=f"{nombre}.csv", mime="text/csv", key=key)


def zip_bytes(meta):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre, df in st.session_state.get("exportables", {}).items():
            z.writestr(f"{nombre}.csv", csv_con_glosario_bytes(df))
        z.writestr("metadata.json", json.dumps(meta, ensure_ascii=False, indent=2, default=str))
    return buf.getvalue()
