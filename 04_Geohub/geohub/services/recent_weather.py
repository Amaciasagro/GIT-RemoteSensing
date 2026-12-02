"""
Automatic update of recent days ("gap filling" up to the current date) with a multi-source fallback network
and automatic discovery/download of nearby stations (NWS/ASOS, USCRN, Experimental and COOP).
All external queries have strict timeouts, caching and non-blocking exception handling.
"""
import datetime as dt
import numpy as np
import pandas as pd
import requests
import streamlit as st

FUENTES_RELLENO = [
    "Auto (Best available)",
    "Open-Meteo REST API",
    "NOAA/NWS RTMA (GEE)",
    "NOAA GFS (GEE)",
    "NCEP Stage IV / MRMS (Support)",
]

_HEADERS_WEB = {
    "User-Agent": "GeoHubWaterModel/2.0 (Agronomy-GIS-DecisionSupport; contact: research@geohub.local)",
    "Accept": "application/json, application/geo+json",
}

# Keywords to identify experimental, university or climate-reference stations
_KW_EXP = (
    "EXP", "RESEARCH", "AG ", "AGRIC", "UNIV", "FARM", "USCRN", "CRN ",
    "STN", "LAB", "ARS", "NRCS", "SCAN", "MESONET", "WSW", "ENE", "NNW", "SSE",
)


# ── Physical and geometric utilities ─────────────────────────────────────────

def distancia_haversine_km(lat1, lon1, lat2, lon2):
    """Approximate geodesic distance (km) between two WGS84 coordinates."""
    r_tierra = 6371.0
    p1, p2 = np.radians(float(lat1)), np.radians(float(lat2))
    dp = np.radians(float(lat2) - float(lat1))
    dl = np.radians(float(lon2) - float(lon1))
    a = np.sin(dp / 2.0) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2.0) ** 2
    return float(2.0 * r_tierra * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0))))


def _estimar_pet_hargreaves(fechas, t_med, t_min, t_max, lat):
    """
    Physical fallback estimate for daily potential evapotranspiration (PET / ET0, mm/day)
    using Hargreaves-Samani (FAO-56) when a real-time source only reports temperatures.
    """
    doy = pd.to_datetime(fechas).dt.dayofyear.to_numpy(dtype=float)
    phi = np.radians(np.clip(float(lat), -66.5, 66.5))
    dr = 1.0 + 0.033 * np.cos(2.0 * np.pi * doy / 365.0)
    delta = 0.409 * np.sin(2.0 * np.pi * doy / 365.0 - 1.39)
    ws = np.arccos(np.clip(-np.tan(phi) * np.tan(delta), -1.0, 1.0))
    ra_mj = (24.0 * 60.0 / np.pi) * 0.0820 * dr * (
        ws * np.sin(phi) * np.sin(delta) + np.cos(phi) * np.cos(delta) * np.sin(ws)
    )
    ra_mm = np.maximum(0.408 * ra_mj, 0.0)
    td = np.maximum(np.asarray(t_max, dtype=float) - np.asarray(t_min, dtype=float), 0.5)
    tm = np.asarray(t_med, dtype=float)
    pet = 0.0023 * np.maximum(tm + 17.8, 0.0) * np.sqrt(td) * ra_mm
    return np.where(np.isfinite(pet), np.clip(pet, 0.0, 15.0), np.nan)


def _esquema_vacio():
    return pd.DataFrame(columns=["fecha", "p_mm", "t_media", "t_min", "t_max", "pet", "swvl1", "swvl3", "swvl4"])


def _normalizar_df_fuente(df, lat_ref=None):
    if df is None or df.empty:
        return _esquema_vacio()
    out = df.copy()
    out["fecha"] = pd.to_datetime(out["fecha"]).dt.normalize()
    for c in ("p_mm", "t_media", "t_min", "t_max", "pet", "swvl1", "swvl3", "swvl4"):
        if c not in out.columns:
            out[c] = np.nan
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out["p_mm"] = out["p_mm"].clip(lower=0.0)
    # Fill t_media if t_max and t_min exist
    m_tm = out["t_media"].isna() & out["t_max"].notna() & out["t_min"].notna()
    if m_tm.any():
        out.loc[m_tm, "t_media"] = 0.5 * (out.loc[m_tm, "t_max"] + out.loc[m_tm, "t_min"])
    # Estimate PET by Hargreaves if missing but temperatures are available
    if lat_ref is not None:
        m_pet = out["pet"].isna() & out["t_media"].notna() & out["t_max"].notna() & out["t_min"].notna()
        if m_pet.any():
            out.loc[m_pet, "pet"] = _estimar_pet_hargreaves(
                out.loc[m_pet, "fecha"], out.loc[m_pet, "t_media"],
                out.loc[m_pet, "t_min"], out.loc[m_pet, "t_max"], lat_ref,
            )
    return out.groupby("fecha", as_index=False).mean(numeric_only=True).sort_values("fecha").reset_index(drop=True)


# ── Gap-filling providers for recent days (Gap Filling) ─────────────────

@st.cache_data(show_spinner=False, ttl=1800)
def _fetch_open_meteo(lat, lon, f_ini_str, f_fin_str):
    """Queries the Open-Meteo REST API (Forecast + Archive if the gap exceeds 85 days)."""
    hoy = pd.Timestamp.today().normalize()
    t0 = pd.Timestamp(f_ini_str).normalize()
    t1 = min(pd.Timestamp(f_fin_str).normalize(), hoy)
    if t0 > t1:
        return _esquema_vacio()

    tramos = []
    corte_fc = hoy - pd.Timedelta(days=80)
    if t0 < corte_fc:
        fin_arch = min(t1, corte_fc - pd.Timedelta(days=1))
        tramos.append(("https://archive-api.open-meteo.com/v1/archive", t0, fin_arch))
    if t1 >= corte_fc:
        ini_fc = max(t0, corte_fc)
        tramos.append(("https://api.open-meteo.com/v1/forecast", ini_fc, t1))

    partes = []
    for url_base, d0, d1 in tramos:
        es_archivo = "archive-api" in url_base
        vars_suelo = (
            "soil_moisture_0_to_7cm,soil_moisture_28_to_100cm"
            if es_archivo else
            "soil_moisture_0_to_1cm,soil_moisture_3_to_9cm,soil_moisture_27_to_81cm"
        )
        params = {
            "latitude": round(float(lat), 5),
            "longitude": round(float(lon), 5),
            "start_date": d0.strftime("%Y-%m-%d"),
            "end_date": d1.strftime("%Y-%m-%d"),
            "daily": "precipitation_sum,temperature_2m_mean,temperature_2m_max,temperature_2m_min,et0_fao_evapotranspiration",
            "hourly": vars_suelo,
            "timezone": "UTC",
        }
        r = requests.get(url_base, params=params, headers=_HEADERS_WEB, timeout=10)
        if r.status_code != 200:
            params.pop("hourly", None)
            r = requests.get(url_base, params=params, headers=_HEADERS_WEB, timeout=10)
            r.raise_for_status()
        js = r.json()
        d_blk = js.get("daily", {})
        fechas = d_blk.get("time", [])
        if not fechas:
            continue
        df_p = pd.DataFrame({
            "fecha": pd.to_datetime(fechas),
            "p_mm": d_blk.get("precipitation_sum"),
            "t_media": d_blk.get("temperature_2m_mean"),
            "t_max": d_blk.get("temperature_2m_max"),
            "t_min": d_blk.get("temperature_2m_min"),
            "pet": d_blk.get("et0_fao_evapotranspiration"),
        })
        h_blk = js.get("hourly", {})
        if h_blk and h_blk.get("time"):
            df_h = pd.DataFrame({"fh": pd.to_datetime(h_blk["time"])})
            df_h["fecha"] = df_h["fh"].dt.normalize()
            if "soil_moisture_0_to_7cm" in h_blk:
                df_h["swvl1"] = pd.to_numeric(h_blk["soil_moisture_0_to_7cm"], errors="coerce")
            elif "soil_moisture_0_to_1cm" in h_blk or "soil_moisture_3_to_9cm" in h_blk:
                s01 = pd.to_numeric(h_blk.get("soil_moisture_0_to_1cm"), errors="coerce")
                s39 = pd.to_numeric(h_blk.get("soil_moisture_3_to_9cm"), errors="coerce")
                df_h["swvl1"] = 0.4 * pd.Series(s01) + 0.6 * pd.Series(s39)
            if "soil_moisture_28_to_100cm" in h_blk:
                df_h["swvl3"] = pd.to_numeric(h_blk["soil_moisture_28_to_100cm"], errors="coerce")
                df_h["swvl4"] = df_h["swvl3"]
            elif "soil_moisture_27_to_81cm" in h_blk:
                df_h["swvl3"] = pd.to_numeric(h_blk["soil_moisture_27_to_81cm"], errors="coerce")
                df_h["swvl4"] = df_h["swvl3"]
            cols_sw = [c for c in ("swvl1", "swvl3", "swvl4") if c in df_h.columns]
            if cols_sw:
                sw_d = df_h.groupby("fecha", as_index=False)[cols_sw].mean()
                df_p = df_p.merge(sw_d, on="fecha", how="left")
        partes.append(df_p)

    if not partes:
        return _esquema_vacio()
    return _normalizar_df_fuente(pd.concat(partes, ignore_index=True), lat_ref=lat)


@st.cache_data(show_spinner=False, ttl=1800)
def _fetch_stage4_mrms(lat, lon, f_ini_str, f_fin_str):
    """
    Queries daily multi-sensor estimates NCEP Stage IV + NOAA MRMS (radar + rain gauges)
    through the IEMRE service (Iowa Environmental Mesonet) for the continental U.S.
    """
    hoy = pd.Timestamp.today().normalize()
    t0 = pd.Timestamp(f_ini_str).normalize()
    t1 = min(pd.Timestamp(f_fin_str).normalize(), hoy)
    if t0 > t1:
        return _esquema_vacio()

    # IEM multiday requires queries within the same calendar year
    anios = range(t0.year, t1.year + 1)
    filas = []
    for yr in anios:
        s_d = max(t0, pd.Timestamp(yr, 1, 1)).strftime("%Y-%m-%d")
        e_d = min(t1, pd.Timestamp(yr, 12, 31)).strftime("%Y-%m-%d")
        url = f"https://mesonet.agron.iastate.edu/iemre/multiday/{s_d}/{e_d}/{float(lat):.4f}/{float(lon):.4f}/json"
        r = requests.get(url, headers=_HEADERS_WEB, timeout=10)
        if r.status_code != 200:
            continue
        for item in r.json().get("data", []):
            p_mrms = item.get("mrms_precip_in")
            p_st4 = item.get("daily_precip_in")
            p_in = p_mrms if (p_mrms is not None and p_mrms >= 0) else p_st4
            hi_f = item.get("daily_high_f")
            lo_f = item.get("daily_low_f")
            tmax = (float(hi_f) - 32.0) * (5.0 / 9.0) if hi_f is not None else np.nan
            tmin = (float(lo_f) - 32.0) * (5.0 / 9.0) if lo_f is not None else np.nan
            p_mm = float(p_in) * 25.4 if (p_in is not None and p_in >= 0) else np.nan
            filas.append({
                "fecha": item.get("date"),
                "p_mm": p_mm,
                "t_max": tmax,
                "t_min": tmin,
                "t_media": 0.5 * (tmax + tmin) if (np.isfinite(tmax) and np.isfinite(tmin)) else np.nan,
            })
    if not filas:
        return _esquema_vacio()
    return _normalizar_df_fuente(pd.DataFrame(filas), lat_ref=lat)


@st.cache_data(show_spinner=False, ttl=1800)
def _fetch_rtma_gee(lat, lon, f_ini_str, f_fin_str):
    """
    Queries NOAA/NWS Real-Time Mesoscale Analysis (`NOAA/NWS/RTMA`, 2.5 km hourly in GEE)
    extracting the point series and aggregating it in Pandas (immune to ongoing days or empty collections).
    """
    from .gee import ee

    hoy = pd.Timestamp.today().normalize()
    t0 = pd.Timestamp(f_ini_str).normalize()
    t1 = min(pd.Timestamp(f_fin_str).normalize(), hoy)
    n_dias = int((t1 - t0).days) + 1
    if n_dias <= 0 or n_dias > 35:
        return _esquema_vacio()

    pt = ee.Geometry.Point([float(lon), float(lat)])
    fin_excl = (t1 + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    col = ee.ImageCollection("NOAA/NWS/RTMA").filterDate(t0.strftime("%Y-%m-%d"), fin_excl).select(["TMP", "ACPC01"]).limit(900)

    def _ext_hr(img):
        vals = img.reduceRegion(ee.Reducer.first(), pt, 2500)
        return ee.Feature(None, vals).set("fecha", img.date().format("YYYY-MM-dd"))

    feats = col.map(_ext_hr).getInfo().get("features", [])
    if not feats:
        return _esquema_vacio()

    conv_t = lambda v: (float(v) - 273.15 if float(v) > 150.0 else float(v)) if v is not None else np.nan
    rows = []
    for f in feats:
        pr = f.get("properties", {})
        if not pr.get("fecha"):
            continue
        p_h = pr.get("ACPC01")
        rows.append({
            "fecha": pr["fecha"],
            "p_h": max(float(p_h), 0.0) if p_h is not None else np.nan,
            "t_c": conv_t(pr.get("TMP")),
        })
    if not rows:
        return _esquema_vacio()
    df_d = pd.DataFrame(rows).groupby("fecha", as_index=False).agg(
        p_mm=("p_h", lambda s: s.sum(min_count=1)),
        t_media=("t_c", "mean"),
        t_min=("t_c", "min"),
        t_max=("t_c", "max"),
    )
    return _normalizar_df_fuente(df_d, lat_ref=lat)


@st.cache_data(show_spinner=False, ttl=1800)
def _fetch_gfs_gee(lat, lon, f_ini_str, f_fin_str):
    """
    Queries short steps (`forecast_hours` = 6 h) of NOAA GFS 0.25° (`NOAA/GFS0P25` in GEE)
    and aggregates by day in Pandas without empty-band errors.
    """
    from .gee import ee

    hoy = pd.Timestamp.today().normalize()
    t0 = pd.Timestamp(f_ini_str).normalize()
    t1 = min(pd.Timestamp(f_fin_str).normalize(), hoy)
    n_dias = int((t1 - t0).days) + 1
    if n_dias <= 0 or n_dias > 45:
        return _esquema_vacio()

    pt = ee.Geometry.Point([float(lon), float(lat)])
    fin_excl = (t1 + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    col = (
        ee.ImageCollection("NOAA/GFS0P25")
        .filterDate(t0.strftime("%Y-%m-%d"), fin_excl)
        .filter(ee.Filter.eq("forecast_hours", 6))
        .select(["temperature_2m_above_ground", "precipitation_rate"])
        .limit(400)
    )

    def _ext_step(img):
        t_valid = ee.Date(img.get("creation_time")).advance(6, "hour")
        vals = img.reduceRegion(ee.Reducer.first(), pt, 27830)
        return ee.Feature(None, vals).set("fecha", t_valid.format("YYYY-MM-dd"))

    feats = col.map(_ext_step).getInfo().get("features", [])
    if not feats:
        return _esquema_vacio()

    conv_t = lambda v: (float(v) - 273.15 if float(v) > 150.0 else float(v)) if v is not None else np.nan
    rows = []
    for f in feats:
        pr = f.get("properties", {})
        if not pr.get("fecha"):
            continue
        prate = pr.get("precipitation_rate")
        rows.append({
            "fecha": pr["fecha"],
            "p_step": max(float(prate) * 21600.0, 0.0) if prate is not None else np.nan,
            "t_c": conv_t(pr.get("temperature_2m_above_ground")),
        })
    if not rows:
        return _esquema_vacio()
    df_d = pd.DataFrame(rows).groupby("fecha", as_index=False).agg(
        p_mm=("p_step", lambda s: s.sum(min_count=1)),
        t_media=("t_c", "mean"),
        t_min=("t_c", "min"),
        t_max=("t_c", "max"),
    )
    df_d = df_d[(pd.to_datetime(df_d["fecha"]) >= t0) & (pd.to_datetime(df_d["fecha"]) <= t1)]
    return _normalizar_df_fuente(df_d, lat_ref=lat)


def _orden_red_soporte(fuente_preferida, gee_ok=True):
    base_auto = [
        "Open-Meteo REST API",
        "NCEP Stage IV / MRMS (Support)",
        "NOAA/NWS RTMA (GEE)",
        "NOAA GFS (GEE)",
    ]
    if not gee_ok:
        base_auto = [f for f in base_auto if "(GEE)" not in f]
    if fuente_preferida in base_auto:
        return [fuente_preferida] + [f for f in base_auto if f != fuente_preferida]
    return base_auto


def completar_dias_recientes(df_base, lat, lon, f_fin=None, fuente_preferida="Auto (Best available)",
                             gee_ok=True, df_estacion_prioritaria=None, nombre_estacion=None):
    """
    Keeps `CHIRPS + ERA5-Land` as the base historical series and automatically fills the gap
    of the latest days up to `f_fin` (default `hoy`) using the chosen source and the rest
    as an automatic fallback network (`fallback`).
    Returns `(df_completo, meta_info_dict)`.
    """
    if df_base is None or df_base.empty:
        return df_base, {"activo": False, "n_dias_rellenos": 0}

    df = df_base.copy()
    df["fecha"] = pd.to_datetime(df["fecha"]).dt.normalize()
    df = df.sort_values("fecha").reset_index(drop=True)

    hoy = pd.Timestamp.today().normalize()
    fin_obj = min(pd.Timestamp(f_fin).normalize(), hoy) if f_fin is not None else hoy
    ini_obj = df["fecha"].min()

    # Ensure continuous daily grid up to fin_obj
    calendario = pd.DataFrame({"fecha": pd.date_range(ini_obj, max(df["fecha"].max(), fin_obj), freq="D")})
    df = calendario.merge(df, on="fecha", how="left")

    col_tmed = "t_media" if "t_media" in df.columns else "t2m"
    tiene_p_base = df["p_chirps"].notna() | df["p_era5"].notna()
    tiene_t_base = df[col_tmed].notna() if col_tmed in df.columns else pd.Series(False, index=df.index)

    ult_p_chirps = df.loc[df["p_chirps"].notna(), "fecha"].max() if df["p_chirps"].notna().any() else None
    ult_p = df.loc[tiene_p_base, "fecha"].max() if tiene_p_base.any() else None
    ult_t = df.loc[tiene_t_base, "fecha"].max() if tiene_t_base.any() else None
    fechas_validas_base = [d for d in (ult_p, ult_t) if d is not None and pd.notna(d)]
    ult_completa_base = min(fechas_validas_base) if fechas_validas_base else ini_obj

    # Detect recent gap: from the day after the last complete CHIRPS/ERA5 data point (limited to the last 45 days)
    corte_reciente = max(ini_obj, fin_obj - pd.Timedelta(days=45))
    gap_mask = (df["fecha"] > ult_completa_base) & (df["fecha"] >= corte_reciente) & (df["fecha"] <= fin_obj)
    # If recent CHIRPS is missing or base precipitation/temperature is missing, query the gap-fill network
    faltan_vars = (~tiene_p_base) | (~tiene_t_base)
    mask_objetivo = gap_mask & faltan_vars

    df["p_reciente"] = np.nan
    df["fuente_reciente"] = np.where(
        df["p_chirps"].notna() & tiene_t_base,
        "CHIRPS + ERA5-Land",
        np.where(tiene_p_base & tiene_t_base, "ERA5-Land (base)", "No base data"),
    )

    rango_base_txt = (
        f"{ini_obj:%Y-%m-%d} → {ult_completa_base:%Y-%m-%d}"
        if ult_completa_base >= ini_obj else "Incomplete coverage"
    )
    meta = {
        "activo": True,
        "fuente_preferida": fuente_preferida,
        "rango_base_str": rango_base_txt,
        "ult_chirps_str": ult_p_chirps.strftime("%Y-%m-%d") if ult_p_chirps is not None else "—",
        "ult_era5_str": ult_t.strftime("%Y-%m-%d") if ult_t is not None else "—",
        "rango_relleno_str": "No recent gap (up to date)",
        "n_dias_rellenos": 0,
        "fuentes_usadas": {},
        "avisos_soporte": [],
    }

    if not mask_objetivo.any():
        return df, meta

    gap_ini_str = df.loc[mask_objetivo, "fecha"].min().strftime("%Y-%m-%d")
    gap_fin_str = df.loc[mask_objetivo, "fecha"].max().strftime("%Y-%m-%d")

    proveedores_fn = {
        "Open-Meteo REST API": _fetch_open_meteo,
        "NCEP Stage IV / MRMS (Support)": _fetch_stage4_mrms,
        "NOAA/NWS RTMA (GEE)": _fetch_rtma_gee,
        "NOAA GFS (GEE)": _fetch_gfs_gee,
    }
    orden = _orden_red_soporte(fuente_preferida, gee_ok=gee_ok)

    candidatos = []
    if df_estacion_prioritaria is not None and not df_estacion_prioritaria.empty:
        etq_est = f"Station {nombre_estacion}" if nombre_estacion else "Nearby station"
        df_est_norm = _normalizar_df_fuente(
            df_estacion_prioritaria.rename(columns={"p_estacion": "p_mm"}), lat_ref=lat
        )
        candidatos.append((etq_est, df_est_norm))

    for idx_prov, nom_prov in enumerate(orden):
        fn = proveedores_fn.get(nom_prov)
        if fn is None:
            continue
        try:
            df_prov = fn(float(lat), float(lon), gap_ini_str, gap_fin_str)
            if df_prov is not None and not df_prov.empty:
                rol = nom_prov if idx_prov == 0 else f"{nom_prov} [soporte]"
                candidatos.append((rol, df_prov))
            else:
                meta["avisos_soporte"].append(f"{nom_prov}: no records in {gap_ini_str} → {gap_fin_str}.")
        except Exception as e_p:  # noqa: BLE001
            meta["avisos_soporte"].append(f"{nom_prov} not available ({str(e_p)[:90]}); fallback network activated.")

    if not candidatos:
        return df, meta

    conteo_fuentes = {}
    fechas_rellenas = set()

    for etiqueta_fte, df_src in candidatos:
        mapa_src = df_src.set_index("fecha")
        fechas_comunes = df.index[mask_objetivo & df["fecha"].isin(mapa_src.index)]
        for idx_row in fechas_comunes:
            f_d = df.at[idx_row, "fecha"]
            fila_s = mapa_src.loc[f_d]
            aporto = False

            # Fill recent precipitation only if both CHIRPS and ERA5 are missing on that day
            if pd.isna(df.at[idx_row, "p_chirps"]) and pd.isna(df.at[idx_row, "p_era5"]) and pd.isna(df.at[idx_row, "p_reciente"]):
                if pd.notna(fila_s.get("p_mm")):
                    val_p = float(fila_s["p_mm"])
                    df.at[idx_row, "p_reciente"] = val_p
                    df.at[idx_row, "p_era5"] = val_p
                    aporto = True

            # Fill missing temperatures, PET and surface/deep moisture
            pares_cols = [
                (col_tmed, "t_media"),
                ("t_min", "t_min"),
                ("t_max", "t_max"),
                ("pet", "pet"),
                ("swvl1", "swvl1"),
                ("swvl3", "swvl3"),
                ("swvl4", "swvl4"),
            ]
            for c_dest, c_orig in pares_cols:
                if c_dest in df.columns and pd.isna(df.at[idx_row, c_dest]) and pd.notna(fila_s.get(c_orig)):
                    df.at[idx_row, c_dest] = float(fila_s[c_orig])
                    aporto = True

            if aporto:
                fechas_rellenas.add(f_d)
                actual_lbl = str(df.at[idx_row, "fuente_reciente"])
                if actual_lbl in ("CHIRPS + ERA5-Land", "ERA5-Land (base)", "No base data"):
                    df.at[idx_row, "fuente_reciente"] = etiqueta_fte
                    conteo_fuentes[etiqueta_fte] = conteo_fuentes.get(etiqueta_fte, 0) + 1
                elif etiqueta_fte not in actual_lbl:
                    df.at[idx_row, "fuente_reciente"] = f"{actual_lbl} + {etiqueta_fte}"
                    conteo_fuentes[etiqueta_fte] = conteo_fuentes.get(etiqueta_fte, 0) + 1

    # If t2m and t_media coexist, keep them synchronized
    if "t2m" in df.columns and "t_media" in df.columns:
        df["t2m"] = df["t2m"].fillna(df["t_media"])
        df["t_media"] = df["t_media"].fillna(df["t2m"])

    # Smooth continuity of soil moisture (swvl) in the latest days if only precipitation/temperature came through
    for c_sw in ("swvl1", "swvl3", "swvl4"):
        if c_sw in df.columns and df[c_sw].notna().any():
            df[c_sw] = df[c_sw].ffill()

    if fechas_rellenas:
        f_min_r, f_max_r = min(fechas_rellenas), max(fechas_rellenas)
        meta["n_dias_rellenos"] = len(fechas_rellenas)
        meta["rango_relleno_str"] = f"{f_min_r:%Y-%m-%d} → {f_max_r:%Y-%m-%d}"
        meta["fuentes_usadas"] = conteo_fuentes

    return df, meta


# ── Discovery and download of Nearby Stations (NWS/ASOS and Experimental) ─

def _clasificar_estacion(nombre, sids_lista):
    nom_u = str(nombre).upper()
    cod_icao = None
    cod_principal = None
    for s in sids_lista:
        partes = str(s).strip().split()
        if not partes:
            continue
        cid = partes[0]
        tcode = partes[1] if len(partes) > 1 else ""
        if cod_principal is None:
            cod_principal = cid
        if tcode == "3" or (len(cid) == 4 and cid.startswith("K") and cid.isalpha()):
            cod_icao = cid if len(cid) == 4 else f"K{cid}"
        elif tcode == "6" and cid.startswith(("USW", "USC", "USR")):
            cod_principal = cid

    if cod_icao:
        return "NWS / ASOS", cod_icao, cod_principal or cod_icao
    if any(k in nom_u for k in _KW_EXP):
        return "Experimental / Ref.", cod_principal or "STN", cod_principal or "STN"
    return "COOP / Climate Ref.", cod_principal or "STN", cod_principal or "STN"


@st.cache_data(show_spinner=False, ttl=3600)
def buscar_estaciones_cercanas(lat, lon, radio_km=125.0, max_estaciones=18):
    """
    Generates and queries the list of weather stations near the AOI combining:
      1) NOAA RCC-ACIS (`StnMeta`: active NWS/ASOS stations, USCRN, experimental farms and COOP).
      2) Official NOAA/NWS API (`api.weather.gov/points/.../stations`: ASOS/AWOS synoptic stations).
    Returns a list sorted by distance (km) with `id`, `sid_acis`, `icao`, `nombre`, `tipo`, `distancia_km` and `etiqueta`.
    """
    lat_f, lon_f = float(lat), float(lon)
    estaciones = {}
    anio_min_activo = dt.date.today().year - 1

    # 1) Query to NOAA RCC-ACIS (covers ASOS, USCRN, university/USDA Experimental and COOP)
    try:
        dlat = radio_km / 111.0
        dlon = radio_km / max(111.0 * np.cos(np.radians(lat_f)), 25.0)
        payload = {
            "bbox": f"{lon_f - dlon:.4f},{lat_f - dlat:.4f},{lon_f + dlon:.4f},{lat_f + dlat:.4f}",
            "elems": "maxt,mint,pcpn",
            "meta": "name,state,sids,ll,valid_daterange",
        }
        r = requests.post("https://data.rcc-acis.org/StnMeta", json=payload, headers=_HEADERS_WEB, timeout=9)
        if r.status_code == 200:
            for m in r.json().get("meta", []):
                ll = m.get("ll")
                if not ll or len(ll) < 2:
                    continue
                vdr = m.get("valid_daterange", [])
                # Keep stations with active recent data
                activo = False
                for rng in vdr:
                    if isinstance(rng, list) and len(rng) == 2 and rng[1]:
                        try:
                            if int(str(rng[1])[:4]) >= anio_min_activo:
                                activo = True
                                break
                        except ValueError:
                            pass
                if not activo:
                    continue

                slon, slat = float(ll[0]), float(ll[1])
                dist = distancia_haversine_km(lat_f, lon_f, slat, slon)
                if dist > radio_km * 1.25:
                    continue
                sids = m.get("sids", [])
                tipo, codigo_vis, sid_acis = _clasificar_estacion(m.get("name", ""), sids)
                estado = m.get("state", "")
                nom_limpio = str(m.get("name", codigo_vis)).strip().title()
                if estado:
                    nom_limpio = f"{nom_limpio}, {estado}"
                clave = codigo_vis.upper()
                if clave not in estaciones or dist < estaciones[clave]["distancia_km"]:
                    estaciones[clave] = {
                        "id": codigo_vis,
                        "sid_acis": sid_acis,
                        "icao": codigo_vis if tipo == "NWS / ASOS" else None,
                        "nombre": nom_limpio,
                        "tipo": tipo,
                        "lat": slat,
                        "lon": slon,
                        "distancia_km": round(dist, 1),
                    }
    except Exception:  # noqa: BLE001
        pass

    # 2) Direct complement from the NOAA/NWS API (api.weather.gov) to ensure ASOS/AWOS airports
    try:
        rp = requests.get(f"https://api.weather.gov/points/{lat_f:.4f},{lon_f:.4f}", headers=_HEADERS_WEB, timeout=7)
        if rp.status_code == 200:
            url_st = rp.json().get("properties", {}).get("observationStations")
            if url_st:
                rs = requests.get(url_st, headers=_HEADERS_WEB, timeout=8)
                if rs.status_code == 200:
                    for feat in rs.json().get("features", [])[:15]:
                        pr = feat.get("properties", {})
                        coords = feat.get("geometry", {}).get("coordinates", [])
                        sid = str(pr.get("stationIdentifier", "")).strip().upper()
                        if not sid or len(coords) < 2:
                            continue
                        slon, slat = float(coords[0]), float(coords[1])
                        dist = distancia_haversine_km(lat_f, lon_f, slat, slon)
                        if dist <= radio_km * 1.4 and sid not in estaciones:
                            estaciones[sid] = {
                                "id": sid,
                                "sid_acis": sid,
                                "icao": sid,
                                "nombre": str(pr.get("name", sid)).strip(),
                                "tipo": "NWS / ASOS",
                                "lat": slat,
                                "lon": slon,
                                "distancia_km": round(dist, 1),
                            }
    except Exception:  # noqa: BLE001
        pass

    lista = sorted(estaciones.values(), key=lambda x: (x["distancia_km"], 0 if x["tipo"] == "NWS / ASOS" else 1))[:max_estaciones]
    for st_it in lista:
        icono = "✈️" if st_it["tipo"] == "NWS / ASOS" else ("🧪" if "Experimental" in st_it["tipo"] else "🌡️")
        st_it["etiqueta"] = f"{icono} [{st_it['tipo']}] {st_it['id']} — {st_it['nombre']} ({st_it['distancia_km']:.1f} km)"
    return lista


def _parse_val_acis(v, es_precip=False):
    if v is None:
        return np.nan
    s = str(v).strip().upper()
    if s in ("", "M", "S", "A", "-999", "-999.0"):
        return np.nan
    if s == "T":
        return 0.0
    try:
        num = float(s.rstrip("A"))
        return max(num * 25.4, 0.0) if es_precip else (num - 32.0) * (5.0 / 9.0)
    except ValueError:
        return np.nan


@st.cache_data(show_spinner=False, ttl=1800)
def descargar_datos_estacion(sid_acis, icao, st_lat, st_lon, f_ini_str, f_fin_str):
    """
    Downloads and normalizes the available daily observations of the selected station:
      1) Primary: NOAA RCC-ACIS (`StnData`: daily precipitation and T max/min/mean measured at the station).
      2) Real-time complement (last 48 h): hourly observations API of `api.weather.gov/stations/{icao}/observations`.
      3) Fallback at the station's exact location (`Open-Meteo` at `st_lat, st_lon`) if the climate server fails.
    Returns `(df_estacion, fuente_usada_str)`.
    """
    hoy = pd.Timestamp.today().normalize()
    t0 = pd.Timestamp(f_ini_str).normalize()
    t1 = min(pd.Timestamp(f_fin_str).normalize(), hoy)
    s0, s1 = t0.strftime("%Y-%m-%d"), t1.strftime("%Y-%m-%d")

    filas = []
    fuentes_st = []

    # 1) Official daily tabular query to NOAA RCC-ACIS
    for candidato_sid in dict.fromkeys([s for s in (sid_acis, icao, icao[1:] if (icao and len(icao) == 4 and icao.startswith("K")) else None) if s]):
        try:
            payload = {
                "sid": candidato_sid,
                "sdate": s0,
                "edate": s1,
                "elems": [{"name": "pcpn"}, {"name": "maxt"}, {"name": "mint"}, {"name": "avgt"}],
            }
            r = requests.post("https://data.rcc-acis.org/StnData", json=payload, headers=_HEADERS_WEB, timeout=10)
            if r.status_code == 200 and r.json().get("data"):
                for row in r.json()["data"]:
                    if len(row) < 5:
                        continue
                    p_v = _parse_val_acis(row[1], es_precip=True)
                    tx_v = _parse_val_acis(row[2], es_precip=False)
                    tn_v = _parse_val_acis(row[3], es_precip=False)
                    tm_v = _parse_val_acis(row[4], es_precip=False)
                    if np.isnan(tm_v) and np.isfinite(tx_v) and np.isfinite(tn_v):
                        tm_v = 0.5 * (tx_v + tn_v)
                    filas.append({"fecha": row[0], "p_estacion": p_v, "t_max": tx_v, "t_min": tn_v, "t_media": tm_v})
                if any(pd.notna(x["p_estacion"]) or pd.notna(x["t_media"]) for x in filas):
                    fuentes_st.append(f"NOAA RCC-ACIS ({candidato_sid})")
                    break
                filas = []
        except Exception:  # noqa: BLE001
            continue

    df_st = pd.DataFrame(filas) if filas else pd.DataFrame(columns=["fecha", "p_estacion", "t_max", "t_min", "t_media"])
    if not df_st.empty:
        df_st["fecha"] = pd.to_datetime(df_st["fecha"]).dt.normalize()

    # 2) NWS API complement for the latest hours/current day at ASOS/AWOS stations
    if icao:
        try:
            ro = requests.get(
                f"https://api.weather.gov/stations/{icao}/observations?limit=96",
                headers=_HEADERS_WEB, timeout=8,
            )
            if ro.status_code == 200:
                obs_rows = []
                for feat in ro.json().get("features", []):
                    pr = feat.get("properties", {})
                    ts = pr.get("timestamp")
                    if not ts:
                        continue
                    tc = (pr.get("temperature") or {}).get("value")
                    pm_m = (pr.get("precipitationLastHour") or {}).get("value")
                    # NWS reports precipitationLastHour in meters (or mm depending on wmoUnit)
                    u_p = str((pr.get("precipitationLastHour") or {}).get("unitCode", ""))
                    if pm_m is not None:
                        p_hr = float(pm_m) * 1000.0 if ":m" in u_p and "mm" not in u_p else float(pm_m)
                    else:
                        p_hr = np.nan
                    obs_rows.append({
                        "fecha": pd.to_datetime(ts).tz_localize(None).normalize(),
                        "t_c": float(tc) if tc is not None else np.nan,
                        "p_h": max(p_hr, 0.0) if np.isfinite(p_hr) else 0.0,
                        "tiene_p": np.isfinite(p_hr),
                    })
                if obs_rows:
                    dfo = pd.DataFrame(obs_rows)
                    dfo = dfo[(dfo["fecha"] >= t0) & (dfo["fecha"] <= t1)]
                    if not dfo.empty:
                        res_nws = dfo.groupby("fecha", as_index=False).agg(
                            t_media=("t_c", "mean"),
                            t_min=("t_c", "min"),
                            t_max=("t_c", "max"),
                            p_sum=("p_h", "sum"),
                            n_p=("tiene_p", "sum"),
                        )
                        res_nws["p_estacion"] = np.where(res_nws["n_p"] > 0, res_nws["p_sum"], np.nan)
                        res_nws = res_nws[["fecha", "p_estacion", "t_max", "t_min", "t_media"]]
                        if df_st.empty:
                            df_st = res_nws
                            fuentes_st.append(f"NWS Live ({icao})")
                        else:
                            df_st = df_st.merge(res_nws, on="fecha", how="outer", suffixes=("", "_nws"))
                            for col_m in ("p_estacion", "t_max", "t_min", "t_media"):
                                df_st[col_m] = df_st[col_m].fillna(df_st[f"{col_m}_nws"])
                                df_st.drop(columns=[f"{col_m}_nws"], inplace=True)
                            fuentes_st.append(f"NWS Live ({icao})")
        except Exception:  # noqa: BLE001
            pass

    # 3) Non-blocking fallback at the station's exact coordinates if the in-situ network did not respond
    if df_st.empty or (df_st["p_estacion"].notna().sum() == 0 and df_st["t_media"].notna().sum() == 0):
        try:
            df_om = _fetch_open_meteo(st_lat, st_lon, s0, s1)
            if not df_om.empty:
                df_st = df_om.rename(columns={"p_mm": "p_estacion"})[["fecha", "p_estacion", "t_max", "t_min", "t_media", "pet"]]
                fuentes_st.append("Open-Meteo at station coords (fallback)")
        except Exception:  # noqa: BLE001
            pass

    if df_st.empty:
        return pd.DataFrame(columns=["fecha", "p_estacion", "t_media", "t_min", "t_max", "pet"]), "No data available"

    df_st = df_st[(df_st["fecha"] >= t0) & (df_st["fecha"] <= t1)].sort_values("fecha").reset_index(drop=True)
    if "pet" not in df_st.columns:
        df_st["pet"] = np.nan
    m_pet = df_st["pet"].isna() & df_st["t_media"].notna() & df_st["t_max"].notna() & df_st["t_min"].notna()
    if m_pet.any():
        df_st.loc[m_pet, "pet"] = _estimar_pet_hargreaves(
            df_st.loc[m_pet, "fecha"], df_st.loc[m_pet, "t_media"],
            df_st.loc[m_pet, "t_min"], df_st.loc[m_pet, "t_max"], st_lat,
        )
    return df_st[["fecha", "p_estacion", "t_media", "t_min", "t_max", "pet"]], " + ".join(fuentes_st)
