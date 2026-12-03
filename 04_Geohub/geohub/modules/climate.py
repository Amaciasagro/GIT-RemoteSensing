"""Climate module (Climate_analyzer): CHIRPS + ERA5-Land + recent-day gap filling (fallback network) and stations near the AOI."""
import inspect
import json

import numpy as np
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from ..config import tarjeta
from ..core import state, export, charts, maps
from ..services import gee, recent_weather as rw

_TABS_HAS_ON_CHANGE = "on_change" in inspect.signature(st.tabs).parameters


def _tabs_compat(labels, key: str):
    if _TABS_HAS_ON_CHANGE:
        return st.tabs(labels, key=key, on_change="rerun")
    return st.tabs(labels)


def _tab_abierta(tab_obj) -> bool:
    est = getattr(tab_obj, "open", None)
    return True if est is None else bool(est)


# ── Pure calculations (no Streamlit) ───────────────────────────────────────────
def serie_precip(df, fuente):
    """Precipitation column according to the chosen base source, integrating the gap-filled latest days."""
    p_rec = df["p_reciente"] if "p_reciente" in df.columns else pd.Series(np.nan, index=df.index)
    if fuente == "CHIRPS":
        return df["p_chirps"].fillna(p_rec)
    if fuente == "ERA5-Land":
        return df["p_era5"].fillna(p_rec)
    return df["p_chirps"].fillna(df["p_era5"]).fillna(p_rec)


def racha_seca(p, umbral):
    """Longest run of consecutive days with P < threshold."""
    mejor = act = 0
    for v in (p < umbral).to_numpy():
        act = act + 1 if v else 0
        mejor = max(mejor, act)
    return mejor


def detectar_eventos(df, umbral_dia, hueco, min_total):
    """Groups rainy days (P ≥ threshold) separated by ≤ `hueco` (gap) dry days; filters by minimum total."""
    p = df["p_precip"]
    idx = np.flatnonzero((p >= umbral_dia).to_numpy())
    cols = ["inicio", "fin", "dias", "total_mm", "max_dia_mm", "fecha_max"]
    if idx.size == 0:
        return pd.DataFrame(columns=cols)
    filas = []
    for g in np.split(idx, np.where(np.diff(idx) > hueco + 1)[0] + 1):
        sub = df.iloc[g[0]:g[-1] + 1]
        ps = sub["p_precip"].fillna(0)
        filas.append(dict(inicio=sub["fecha"].iloc[0], fin=sub["fecha"].iloc[-1], dias=len(sub),
                          total_mm=ps.sum(), max_dia_mm=ps.max(), fecha_max=sub["fecha"].iloc[int(ps.to_numpy().argmax())]))
    ev = pd.DataFrame(filas, columns=cols)
    return ev[ev["total_mm"] >= min_total].sort_values("total_mm", ascending=False).reset_index(drop=True)


def metricas(w, umbral_dia, t_base):
    """Metrics for a window (DataFrame with p_precip, t_*, pet)."""
    p = w["p_precip"]
    t_med_gdd = ((w["t_max"] + w["t_min"]) / 2.0).fillna(w["t_media"])
    gdd = ((t_med_gdd - t_base).clip(lower=0)).sum(min_count=1)
    p3 = p.rolling(3, min_periods=3).sum()
    pet = w["pet"].sum(min_count=1)
    return dict(
        p_total=p.sum(min_count=1), dias_lluvia=int((p >= umbral_dia).sum()),
        p_max=p.max(), fecha_pmax=w["fecha"].loc[p.idxmax()] if p.notna().any() else None,
        p3_max=p3.max(), racha=racha_seca(p, umbral_dia),
        t_media=w["t_media"].mean(), t_min=w["t_min"].min(), t_max=w["t_max"].max(),
        gdd=gdd, pet=pet, balance=(p.sum(min_count=1) - pet) if pd.notna(pet) else np.nan)


def resumen_mensual(df):
    d = df.copy()
    d["mes"] = pd.to_datetime(d["fecha"]).dt.strftime("%Y-%m")
    return (d.groupby("mes").agg(p_chirps=("p_chirps", lambda s: s.sum(min_count=1)),
                                 p_era5=("p_era5", lambda s: s.sum(min_count=1)),
                                 p_precip=("p_precip", lambda s: s.sum(min_count=1)),
                                 t_media=("t_media", "mean"), pet=("pet", lambda s: s.sum(min_count=1)))
            .reset_index().round(2))


def calidad(df, f_fin):
    """Per-variable availability summary (with clean YYYY-MM-DD date, no latency notices)."""
    filas, avisos = [], []
    pares = [
        ("p_chirps", "P CHIRPS (base)"),
        ("p_era5", "P ERA5-Land + relleno"),
        ("p_precip", "P Active integrated series"),
        ("t_media", "T media (ERA5 + relleno)"),
        ("pet", "PET (ERA5 + relleno)"),
        ("swvl1", "Soil moisture (swvl1)"),
    ]
    for col, nom in pares:
        if col not in df.columns:
            continue
        v = df[col].dropna()
        ult_f = pd.to_datetime(df.loc[v.index[-1], "fecha"]).strftime("%Y-%m-%d") if len(v) else "—"
        filas.append(dict(variable=nom, dias_con_dato=len(v), faltantes_pct=round(100 * (1 - len(v) / len(df)), 1),
                          ultima_fecha=ult_f))
        if not len(v) and col in ("p_precip", "t_media"):
            avisos.append(f"{nom}: no data in the range.")
    return pd.DataFrame(filas), avisos


def limpiar_fechas_tabla(df_in, cols_fecha=("fecha", "inicio", "fin", "fecha_max", "ultima_fecha")):
    """Formats all date columns to YYYY-MM-DD, removing any 00:00:00 time part."""
    out = df_in.copy()
    for c in cols_fecha:
        if c in out.columns:
            out[c] = pd.to_datetime(out[c], errors="coerce").dt.strftime("%Y-%m-%d").fillna("—")
    if isinstance(out.index, pd.DatetimeIndex):
        out.index = out.index.strftime("%Y-%m-%d")
    return out


# ── Interface ────────────────────────────────────────────────────────────────
def _cards(items):
    for c, it in zip(st.columns(len(items)), items):
        c.markdown(tarjeta(*it), unsafe_allow_html=True)


def _f(v, fmt="{:.0f}"):
    return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else fmt.format(v)


def _render_mapas_tematicos(aoi, f_fin_rango, v_ini, v_fin, eventos):
    """Renders the Spatial Thematic & Event Maps tab identical to `02_Climate_Analyzer/app.py`."""
    st.markdown(
        "<p style='color:#7a99b8; font-size:13px; margin-bottom:10px;'>"
        "Pixel-by-pixel spatial visualization · CHIRPS + ERA5-Land · Google Earth Engine"
        "</p>",
        unsafe_allow_html=True,
    )

    fin_ref = pd.Timestamp(f_fin_rango).normalize()
    ini_12m = (fin_ref - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
    fin_12m = fin_ref.strftime("%Y-%m-%d")

    opciones_per = [
        "🗓️ Last 12 months (Climate Analyzer standard)",
        f"📅 Active window ({pd.Timestamp(v_ini):%Y-%m-%d} → {pd.Timestamp(v_fin):%Y-%m-%d})",
    ]
    if eventos is not None and not eventos.empty:
        opciones_per.append("⛈️ Detected PP event")

    c_per1, c_per2 = st.columns([2.2, 1.4])
    modo_per = c_per1.radio(
        "Spatial map period",
        opciones_per,
        horizontal=True,
        key="clim_mapas_modo_periodo",
    )

    if modo_per.startswith("⛈️") and eventos is not None and not eventos.empty:
        etq_ev = [
            f"{pd.to_datetime(r.inicio):%Y-%m-%d} → {pd.to_datetime(r.fin):%Y-%m-%d} · {r.total_mm:.0f} mm ({r.dias} d)"
            for r in eventos.itertuples()
        ]
        idx_ev = c_per2.selectbox(
            "Select storm event to map",
            range(len(etq_ev)),
            format_func=lambda i: etq_ev[i],
            key="clim_mapas_sel_evento",
        )
        f_map_ini = pd.to_datetime(eventos.loc[idx_ev, "inicio"]).strftime("%Y-%m-%d")
        f_map_fin = pd.to_datetime(eventos.loc[idx_ev, "fin"]).strftime("%Y-%m-%d")
    elif modo_per.startswith("📅"):
        f_map_ini = pd.Timestamp(v_ini).strftime("%Y-%m-%d")
        f_map_fin = pd.Timestamp(v_fin).strftime("%Y-%m-%d")
    else:
        f_map_ini, f_map_fin = ini_12m, fin_12m

    aoi_nombre = aoi.get("nombre") or aoi.get("id") or "AOI"
    aoi_slug = str(aoi.get("id", "aoi")).replace(" ", "_")
    aoi_json = json.dumps(aoi["geom"])

    sub_anom, sub_bal, sub_riesgo = _tabs_compat(
        [
            "🌧️ CHIRPS Anomalies",
            "💧 Water Balance",
            "🌡️ Thermal Risk",
        ],
        key="clim_subtabs_mapas",
    )

    # ── SUB-TAB 1: CHIRPS ANOMALIES ───────────────────────────
    with sub_anom:
        if _tab_abierta(sub_anom):
            st.markdown("### 🌧️ CHIRPS Precipitation Anomalies")
            fin_dt = pd.to_datetime(f_map_fin)
            ini_dt = pd.to_datetime(f_map_ini)
            if (fin_dt - ini_dt).days > 365:
                ini_dt = fin_dt - pd.Timedelta(days=365)
            periodo_label = f"{ini_dt.strftime('%d %b %Y')} → {fin_dt.strftime('%d %b %Y')}"
            st.caption(
                f"Analyzed period: **{periodo_label}** · "
                f"Compared against the historical average of the last "
                f"{gee.CHIRPS_BASELINE_YEARS} years for the equivalent day-of-year window."
            )

            tipo_mapa = st.radio(
                "Anomaly type",
                ["Absolute (mm)", "Percentage (%)"],
                horizontal=True,
                key="clim_anomalia_tipo",
            )

            with st.spinner("⏳ Computing CHIRPS spatial anomaly…"):
                try:
                    res_a = gee.mapa_anomalia_chirps(aoi_json, f_map_ini, f_map_fin)
                except Exception as e_a:  # noqa: BLE001
                    st.error(f"Error computing CHIRPS anomaly: {e_a}")
                    res_a = None

            if res_a is not None:
                es_pct = "Percentage" in tipo_mapa
                tile_url = res_a["tile_url_pct"] if es_pct else res_a["tile_url"]
                unidad = "%" if es_pct else "mm"
                val_min = -100 if es_pct else res_a["vis_min"]
                val_max = 100 if es_pct else res_a["vis_max"]

                st.markdown(f"#### Statistics — **{aoi_nombre}**")
                m1, m2, m3, m4, m5 = st.columns(5)
                m1.metric("🌧️ Period rainfall", f"{res_a['precip_actual_mm']:.0f} mm")
                m2.metric("📊 Historical mean", f"{res_a['precip_hist_mm']:.0f} mm")
                anom_mm = res_a["anomalia_mm"]
                m3.metric(
                    "⚠️ Mean anomaly",
                    f"{anom_mm:+.0f} mm",
                    delta="Deficit" if anom_mm < 0 else "Excess",
                    delta_color="inverse" if anom_mm < 0 else "normal",
                )
                m4.metric("📉 Min anomaly", f"{res_a['anomalia_min']:+.0f} mm")
                m5.metric("📈 Max anomaly", f"{res_a['anomalia_max']:+.0f} mm")

                st.divider()

                anom_pct = res_a["anomalia_pct"]
                if anom_pct <= -30:
                    nivel, color_alerta = "⚠️ Severe water deficit", "red"
                elif anom_pct <= -10:
                    nivel, color_alerta = "🟠 Moderate deficit", "orange"
                elif anom_pct >= 30:
                    nivel, color_alerta = "🔵 Significant excess", "blue"
                elif anom_pct >= 10:
                    nivel, color_alerta = "🟢 Slight excess", "green"
                else:
                    nivel, color_alerta = "✅ Normal condition", "green"

                st.markdown(
                    f"<div style='background:#111c2a; border-radius:8px; "
                    f"padding:10px 16px; border-left: 4px solid {color_alerta}; margin-bottom:10px;'>"
                    f"<b>Moisture condition:</b> {nivel} "
                    f"(<b>{anom_pct:+.1f}%</b> vs. historical mean)"
                    f"</div>",
                    unsafe_allow_html=True,
                )

                st.markdown("#### 🗺️ Anomaly Map")
                mapa_a = maps.mapa_tematico_clima(
                    aoi=aoi,
                    tile_url=tile_url,
                    nombre_capa=f"Anomaly {unidad}",
                    palette=res_a["palette"],
                    val_min=val_min,
                    val_max=val_max,
                    titulo_leyenda=f"Precipitation anomaly ({unidad})",
                    unidad=unidad,
                )
                st_folium(
                    mapa_a,
                    height=480,
                    use_container_width=True,
                    returned_objects=[],
                    key=f"mapa_anomalia_{aoi_slug}_{unidad}_{f_map_ini}_{f_map_fin}",
                )
                st.download_button(
                    "⬇️ Download map (.html)",
                    data=maps.exportar_mapa_html(mapa_a),
                    file_name=f"chirps_anomaly_{aoi_slug}_{f_map_ini}_{f_map_fin}.html",
                    mime="text/html",
                    key="dl_html_anomalia_chirps",
                )

            with st.expander("ℹ️ Methodology"):
                st.markdown(f"""
**Source:** CHIRPS (Climate Hazards Group InfraRed Precipitation with Station data)  
**Spatial resolution:** ~5 km (~0.05°)  
**Reference baseline:** last {gee.CHIRPS_BASELINE_YEARS} calendar years  
**Calculation:**
- Cumulative precipitation of the analyzed period (mm)
- Historical average for the same day-of-year range across the baseline
- Absolute anomaly = Current − Historical (mm)  
- Percentage anomaly = (Current − Historical) / Historical × 100 (%)

**Map interpretation:**  
🟥 Red tones → water deficit (rainfall < normal)  
⬜ White → normal condition  
🟦 Blue tones → excess rainfall  
                """)

    # ── SUB-TAB 2: WATER BALANCE ──────────────────────────────
    with sub_bal:
        if _tab_abierta(sub_bal):
            st.markdown("### 💧 Spatial Water Balance")
            st.caption(
                f"Pixel-by-pixel difference (**{f_map_ini} → {f_map_fin}**) between cumulative precipitation (CHIRPS) "
                "and potential evapotranspiration estimated from ERA5-Land (Hargreaves-Samani)."
            )

            capa_visible = st.radio(
                "Layer to display",
                ["Balance (P - ETo)", "Precipitation only (CHIRPS)", "ETo only (ERA5)"],
                horizontal=True,
                key="clim_balance_capa",
            )

            with st.spinner("⏳ Computing spatial water balance…"):
                try:
                    res_b = gee.mapa_balance_hidrico(aoi_json, f_map_ini, f_map_fin)
                except Exception as e_b:  # noqa: BLE001
                    st.error(f"Error computing water balance: {e_b}")
                    res_b = None

            if res_b is not None:
                st.markdown(f"#### Statistics — **{aoi_nombre}**")
                b1, b2, b3, b4 = st.columns(4)
                b1.metric("🌧️ Mean Precip. (CHIRPS)", f"{res_b['precip_mean']:.0f} mm")
                b2.metric("💧 Mean ETo (ERA5-HS)", f"{res_b['eto_mean']:.0f} mm")
                bal = res_b["balance_mean"]
                b3.metric(
                    "⚖️ Mean Balance",
                    f"{bal:+.0f} mm",
                    delta="Surplus" if bal >= 0 else "Deficit",
                    delta_color="normal" if bal >= 0 else "inverse",
                )
                b4.metric("📊 Spatial range", f"{res_b['balance_min']:+.0f} / {res_b['balance_max']:+.0f} mm")

                st.divider()

                vmax_acum = res_b.get("vis_acum_max", 800)
                if "Balance" in capa_visible:
                    tile_url = res_b["tile_url_balance"]
                    palette = res_b["palette"]
                    val_min, val_max = res_b["vis_min"], res_b["vis_max"]
                    titulo_ley = "Water balance (mm)"
                    nombre_capa = "Balance P - ETo"
                elif "Precipitation" in capa_visible:
                    tile_url = res_b["tile_url_chirps"]
                    palette = gee.PALETA_PRECIPITACION
                    val_min, val_max = 0, vmax_acum
                    titulo_ley = "CHIRPS Precipitation (mm)"
                    nombre_capa = "CHIRPS Precipitation"
                else:
                    tile_url = res_b["tile_url_eto"]
                    palette = list(reversed(gee.PALETA_TEMPERATURA))
                    val_min, val_max = 0, vmax_acum
                    titulo_ley = "Estimated ETo (mm)"
                    nombre_capa = "ETo ERA5"

                capas_extra = [
                    {"tile_url": res_b["tile_url_balance"], "nombre": "Balance P - ETo"},
                    {"tile_url": res_b["tile_url_chirps"], "nombre": "CHIRPS Precipitation"},
                    {"tile_url": res_b["tile_url_eto"], "nombre": "ETo ERA5"},
                ]

                st.markdown("#### 🗺️ Water Balance Map")
                mapa_b = maps.mapa_tematico_clima(
                    aoi=aoi,
                    tile_url=tile_url,
                    nombre_capa=nombre_capa,
                    palette=palette,
                    val_min=val_min,
                    val_max=val_max,
                    titulo_leyenda=titulo_ley,
                    unidad="mm",
                    capas_extra=[c for c in capas_extra if c["nombre"] != nombre_capa],
                )
                st_folium(
                    mapa_b,
                    height=480,
                    use_container_width=True,
                    returned_objects=[],
                    key=f"mapa_balance_{aoi_slug}_{nombre_capa}_{f_map_ini}_{f_map_fin}",
                )
                st.download_button(
                    "⬇️ Download map (.html)",
                    data=maps.exportar_mapa_html(mapa_b),
                    file_name=f"water_balance_{aoi_slug}_{f_map_ini}_{f_map_fin}.html",
                    mime="text/html",
                    key="dl_html_balance_hidrico",
                )

                if "Balance" in capa_visible:
                    st.markdown("**Balance map color guide:**")
                    col_a, col_b, col_c = st.columns(3)
                    col_a.error("🟥 Dark red — Severe water stress (deficit)")
                    col_b.warning("🟡 Yellow — Neutral condition (±50 mm)")
                    col_c.success("🟢 Dark green — Water surplus (excess)")

            with st.expander("ℹ️ Methodology"):
                st.markdown("""
**Precipitation source:** CHIRPS (~5 km, daily)  
**Temperature / radiation source:** ERA5-Land (~11 km, daily)  
**ETo:** Simplified Hargreaves-Samani (pixel-by-pixel raster calculation)  
> ETo = 0.0023 × (Tmean + 17.8) × √(Tmax − Tmin) × Ra × 0.408

**Balance = P (CHIRPS) − ETo (ERA5-HS)**

ETo is reprojected to CHIRPS resolution (~5 km) before subtraction.  
The map reflects the spatial distribution of water stress across the AOI and surroundings.
                """)

    # ── SUB-TAB 3: THERMAL RISK ───────────────────────────────
    with sub_riesgo:
        if _tab_abierta(sub_riesgo):
            st.markdown("### 🌡️ Thermal Risk Zoning (Frost & Extreme Heat Events)")
            cr1, cr2, cr3 = st.columns([1.6, 1.0, 1.0])
            riesgo_tipo = cr1.radio(
                "Risk event type",
                ["🧊 Frost (Tmin)", "🔥 Extreme heat (Tmax)"],
                horizontal=True,
                key="clim_riesgo_tipo",
            )
            t_helada = float(cr2.number_input(
                "🧊 Frost threshold Tmin (°C)",
                min_value=-15.0, max_value=15.0, value=3.0, step=0.5,
                key="clim_map_t_helada",
            ))
            t_calor = float(cr3.number_input(
                "🔥 Extreme heat threshold Tmax (°C)",
                min_value=25.0, max_value=50.0, value=35.0, step=0.5,
                key="clim_map_t_calor",
            ))

            st.caption(
                f"Pixel-by-pixel day count (**{f_map_ini} → {f_map_fin}**, ERA5-Land) with "
                f"Tmin < **{t_helada:.1f}°C** (frost) or Tmax > **{t_calor:.1f}°C** (heat stress)."
            )

            with st.spinner("⏳ Counting thermal risk event days…"):
                try:
                    res_r = gee.mapa_riesgo_termico(aoi_json, f_map_ini, f_map_fin, t_helada, t_calor)
                except Exception as e_r:  # noqa: BLE001
                    st.error(f"Error computing thermal risk: {e_r}")
                    res_r = None

            if res_r is not None:
                n_dias = res_r["n_dias_total"]
                st.markdown(f"#### Statistics — **{aoi_nombre}** ({n_dias} days analyzed)")
                es_helada = "Frost" in riesgo_tipo

                if es_helada:
                    dias_m = res_r["helada_dias_mean"]
                    dias_x = res_r["helada_dias_max"]
                    pct = dias_m / n_dias * 100.0 if n_dias > 0 else 0.0
                    k1, k2, k3, k4 = st.columns(4)
                    k1.metric("🧊 Frost days (mean)", f"{dias_m:.1f}")
                    k2.metric("📍 Frost days (max px)", f"{dias_x:.0f}")
                    k3.metric("📊 % days with frost", f"{pct:.1f}%")
                    k4.metric("🌡️ Threshold", f"Tmin < {t_helada:.1f}°C")
                    if pct > 20:
                        st.error(f"⚠️ HIGH risk: {pct:.0f}% of days recorded frost.")
                    elif pct > 10:
                        st.warning(f"🟠 MODERATE risk: {pct:.0f}% of days with frost.")
                    else:
                        st.success(f"✅ Low risk: {pct:.0f}% of days with frost.")
                else:
                    dias_m = res_r["calor_dias_mean"]
                    dias_x = res_r["calor_dias_max"]
                    pct = dias_m / n_dias * 100.0 if n_dias > 0 else 0.0
                    k1, k2, k3, k4 = st.columns(4)
                    k1.metric("🔥 Extreme heat days (mean)", f"{dias_m:.1f}")
                    k2.metric("📍 Heat days (max px)", f"{dias_x:.0f}")
                    k3.metric("📊 % days with extreme heat", f"{pct:.1f}%")
                    k4.metric("🌡️ Threshold", f"Tmax > {t_calor:.1f}°C")
                    if pct > 20:
                        st.error(f"⚠️ HIGH heat stress: {pct:.0f}% of days.")
                    elif pct > 10:
                        st.warning(f"🟠 MODERATE heat stress: {pct:.0f}% of days.")
                    else:
                        st.success(f"✅ Low heat stress: {pct:.0f}% of days.")

                st.divider()
                st.markdown("#### 🗺️ Thermal Risk Map")

                if es_helada:
                    tile_url = res_r["tile_url_helada"]
                    palette = res_r["palette_helada"]
                    vis = res_r["vis_helada"]
                    titulo_ley = f"Days with Tmin < {t_helada:.1f}°C"
                    nombre_capa = "Frost days"
                    capa_extra = [{"tile_url": res_r["tile_url_calor"], "nombre": "Extreme heat days"}]
                else:
                    tile_url = res_r["tile_url_calor"]
                    palette = res_r["palette_calor"]
                    vis = res_r["vis_calor"]
                    titulo_ley = f"Days with Tmax > {t_calor:.1f}°C"
                    nombre_capa = "Extreme heat days"
                    capa_extra = [{"tile_url": res_r["tile_url_helada"], "nombre": "Frost days"}]

                mapa_r = maps.mapa_tematico_clima(
                    aoi=aoi,
                    tile_url=tile_url,
                    nombre_capa=nombre_capa,
                    palette=palette,
                    val_min=vis["min"],
                    val_max=vis["max"],
                    titulo_leyenda=titulo_ley,
                    unidad="days",
                    capas_extra=capa_extra,
                )
                st_folium(
                    mapa_r,
                    height=480,
                    use_container_width=True,
                    returned_objects=[],
                    key=f"mapa_riesgo_{aoi_slug}_{nombre_capa}_{t_helada}_{t_calor}_{f_map_ini}_{f_map_fin}",
                )
                st.download_button(
                    "⬇️ Download map (.html)",
                    data=maps.exportar_mapa_html(mapa_r),
                    file_name=f"thermal_risk_{aoi_slug}_{f_map_ini}_{f_map_fin}.html",
                    mime="text/html",
                    key="dl_html_riesgo_termico",
                )

                if es_helada:
                    st.caption("🟦 Deep blue = more frost days · ⬜ White = no frost days")
                else:
                    st.caption("🔴 Deep red = more extreme heat days · 🟡 Yellow = few heat-stress days")

            with st.expander("ℹ️ Methodology"):
                st.markdown(f"""
**Source:** ERA5-Land (ECMWF) · Resolution ~11 km · Daily data  
**Calculation:** For each pixel and each day in the period:
- Frost: `Tmin (°C) < {t_helada:.1f}°C` → sum of TRUE days
- Extreme heat: `Tmax (°C) > {t_calor:.1f}°C` → sum of TRUE days

**Agronomic applications:**
- Hybrid / cultivar tolerance selection
- Safe planting window definition
- Identification of higher-risk topographic zones
- Crop insurance risk quantification
                """)


def render(ctx):
    st.subheader("🌦️ Climate · CHIRPS + ERA5-Land + Recent Update and Nearby Stations")
    aoi, rango = ctx["aoi"], ctx["rango"]
    if aoi is None or rango is None:
        st.info("Define an AOI and a valid date range in the sidebar.")
        return
    if not ctx["gee_ok"]:
        st.error("Google Earth Engine is not connected: this module is not available.")
        return
    f_ini, f_fin = rango
    firma = state.firma(aoi["id"], f_ini, f_fin)
    df_base, vigente = state.obtener("clima", firma)
    if df_base is None or not vigente:
        with st.spinner("Automatically downloading base historical CHIRPS and ERA5-Land series…"):
            try:
                df_base = gee.serie_clima(json.dumps(aoi["geom"]), aoi["lon"], aoi["lat"], aoi["area_ha"] > 3000, f_ini, f_fin)
                state.guardar("clima", df_base, firma)
            except Exception as e:  # noqa: BLE001
                st.error(f"Could not query the climate: {e}")
                return

    # ── Main controls: Base source, Recent gap-fill source and GDD Threshold ──
    c_p1, c_p2, c_p3 = st.columns([1.3, 1.5, 1.1])
    fuente = c_p1.selectbox("Precipitation source (PP)", ["CHIRPS (ERA5 gap-fill)", "CHIRPS", "ERA5-Land"], key="clim_fuente_p")
    fuente_gap = c_p2.selectbox(
        "🔄 Source for latest days (Gap filling)",
        rw.FUENTES_RELLENO,
        index=0,
        key="clim_fuente_gap",
        help=(
            "Automatically covers the most recent days not yet published in CHIRPS/ERA5 up to today. "
            "The other options act as an automatic fallback network if the main one fails or has gaps."
        ),
    )
    t_base = int(c_p3.number_input(
        "🌡️ GDD threshold / T base (°C, integer)",
        min_value=-10, max_value=40, value=10, step=1, format="%d",
        key="clim_t_base_gdd_int",
        help="Enter an integer base temperature (°C) for the Growing-Degree-Day (GDD) calculation and its threshold line in the chart.",
    ))

    # ── Automatic selector of stations near the AOI (NWS/ASOS and Experimental) ──
    estaciones = []
    try:
        estaciones = rw.buscar_estaciones_cercanas(aoi["lat"], aoi["lon"])
    except Exception:  # noqa: BLE001
        estaciones = []

    est_elegida = None
    df_estacion = None
    fuente_est_txt = ""
    rol_estacion = "📊 Compare as visual reference"

    with st.expander(
        f"📡 Weather Stations Near the AOI (NWS/ASOS and Experimental · {len(estaciones)} detected)",
        expanded=bool(estaciones),
    ):
        if not estaciones:
            st.caption("No active NWS/ASOS or experimental stations detected within the search radius; the satellite grid + gap-fill network is used.")
        else:
            cs1, cs2 = st.columns([2.2, 1.3])
            opciones_st = [None] + estaciones
            est_elegida = cs1.selectbox(
                "Select a nearby station (sorted by distance to the AOI)",
                opciones_st,
                format_func=lambda x: "— No station selected (use satellite series + gap-fill network only) —" if x is None else x["etiqueta"],
                key=f"clim_sel_estacion_{aoi['id']}",
            )
            rol_estacion = cs2.selectbox(
                "Station application mode",
                [
                    "📊 Compare as visual reference",
                    "🩹 Prioritize station in latest-days gap filling",
                    "🎯 Use station as main forcing",
                ],
                disabled=est_elegida is None,
                key="clim_rol_estacion",
                help="View the station records alongside the satellite model, prioritize it to cover the latest days or use it as the main series.",
            )
            if est_elegida is not None:
                with st.spinner(f"Downloading daily data from {est_elegida['id']} ({est_elegida['nombre']})…"):
                    try:
                        df_estacion, fuente_est_txt = rw.descargar_datos_estacion(
                            est_elegida["sid_acis"], est_elegida["icao"],
                            est_elegida["lat"], est_elegida["lon"], f_ini, f_fin,
                        )
                    except Exception as e_st:  # noqa: BLE001
                        st.warning(f"Could not obtain records for station {est_elegida['id']}: {e_st}")
                        df_estacion = None
                if df_estacion is not None and not df_estacion.empty:
                    n_p_st = int(df_estacion["p_estacion"].notna().sum())
                    p_sum_st = float(df_estacion["p_estacion"].sum(min_count=1) or 0.0)
                    tm_st = float(df_estacion["t_media"].mean()) if df_estacion["t_media"].notna().any() else np.nan
                    st.caption(
                        f"✅ **Active station:** `{est_elegida['id']}` — **{est_elegida['nombre']}** · "
                        f"Distance to AOI: **{est_elegida['distancia_km']:.1f} km** · "
                        f"Days with data: **{n_p_st}** · Cum. P: **{p_sum_st:.1f} mm** · "
                        + (f"T media: **{tm_st:.1f} °C** · " if np.isfinite(tm_st) else "")
                        + f"Source: `{fuente_est_txt}`"
                    )

    # ── Run automatic recent-day gap filling with fallback network ──
    est_para_gap = df_estacion if (est_elegida is not None and rol_estacion.startswith("🩹")) else None
    df, meta_gap = rw.completar_dias_recientes(
        df_base, aoi["lat"], aoi["lon"], f_fin=f_fin,
        fuente_preferida=fuente_gap, gee_ok=ctx["gee_ok"],
        df_estacion_prioritaria=est_para_gap,
        nombre_estacion=est_elegida["id"] if est_elegida else None,
    )

    # Show clear traceability of ranges: CHIRPS/ERA5 vs. Recent source and fallback network
    if meta_gap.get("n_dias_rellenos", 0) > 0:
        detalle_ftes = " · ".join(f"**{k}** ({v} d)" for k, v in meta_gap["fuentes_usadas"].items())
        st.info(
            f"🗓️ **Integrated temporal coverage up to date:**  \n"
            f"• **Base historical series (`CHIRPS + ERA5-Land`):** `{meta_gap['rango_base_str']}` "
            f"*(last CHIRPS: `{meta_gap['ult_chirps_str']}` · last ERA5: `{meta_gap['ult_era5_str']}`)*  \n"
            f"• **Latest-days update (*Gap filling*):** `{meta_gap['rango_relleno_str']}` "
            f"(**{meta_gap['n_dias_rellenos']} day(s)** covered by {detalle_ftes})"
        )
    else:
        st.caption(
            f"🗓️ **Temporal coverage:** Base series `CHIRPS + ERA5-Land` complete in `{meta_gap.get('rango_base_str', f'{f_ini} → {f_fin}')}` "
            f"(no pending gap with respect to the end of the range)."
        )

    umbral = 1.0
    hueco = 1
    min_total = 10

    df = df.copy()
    df["p_precip"] = serie_precip(df, "CHIRPS" if fuente == "CHIRPS" else "ERA5-Land" if fuente == "ERA5-Land" else "mix")

    # If the user chose to use the station as main forcing, substitute wherever there are valid observations
    if est_elegida is not None and rol_estacion.startswith("🎯") and df_estacion is not None and not df_estacion.empty:
        mapa_est = df_estacion.set_index("fecha")
        com = df["fecha"].isin(mapa_est.index)
        for c_df, c_st in (("p_precip", "p_estacion"), ("t_media", "t_media"), ("t_min", "t_min"), ("t_max", "t_max"), ("pet", "pet")):
            vals_st = df.loc[com, "fecha"].map(mapa_est[c_st])
            df.loc[com, c_df] = vals_st.combine_first(df.loc[com, c_df])

    q, avisos = calidad(df, f_fin)
    for a in avisos:
        st.warning(a)
    if df["p_precip"].notna().sum() == 0:
        st.error("No precipitation available with the chosen source in this range.")
        return

    eventos = detectar_eventos(df, umbral, hueco, min_total)
    modo = st.radio("Analysis window", ["Entire range", "Detected event", "Sub-range"], horizontal=True)
    v_ini, v_fin = df["fecha"].iloc[0], df["fecha"].iloc[-1]
    if modo == "Detected event":
        if eventos.empty:
            st.info("No events detected with these parameters; showing the entire range.")
        else:
            etiquetas = [f"{pd.to_datetime(r.inicio):%Y-%m-%d} → {pd.to_datetime(r.fin):%Y-%m-%d} · {r.total_mm:.0f} mm ({r.dias} d)" for r in eventos.itertuples()]
            k = st.selectbox("Event (sorted by total)", range(len(etiquetas)), format_func=lambda i: etiquetas[i])
            v_ini, v_fin = eventos.loc[k, "inicio"], eventos.loc[k, "fin"]
    elif modo == "Sub-range":
        r = st.date_input("Sub-range", value=(v_ini.date(), v_fin.date()), min_value=v_ini.date(), max_value=v_fin.date())
        if isinstance(r, (tuple, list)) and len(r) == 2:
            v_ini, v_fin = pd.Timestamp(r[0]), pd.Timestamp(r[1])
    w = df[(df["fecha"] >= v_ini) & (df["fecha"] <= v_fin)]
    m = metricas(w, umbral, t_base)
    etq_p_activa = f"Station {est_elegida['id']}" if (est_elegida and rol_estacion.startswith("🎯")) else f"{fuente} + {fuente_gap}"
    st.caption(f"Window: {v_ini:%Y-%m-%d} → {v_fin:%Y-%m-%d} ({len(w)} days) · Active P: {etq_p_activa} · GDD threshold: {t_base:g} °C")
    _cards([("Total precipitation", _f(m["p_total"]), "mm", f"{m['dias_lluvia']} rainy days", "agua"),
            ("Max. daily", _f(m["p_max"]), "mm", f"{m['fecha_pmax']:%Y-%m-%d}" if m["fecha_pmax"] is not None else "", "alerta"),
            ("Max. 3 days", _f(m["p3_max"]), "mm", "rolling total", "agua"),
            ("Dry spell", f"{m['racha']}", "days", "consecutive days without rain", ""),
            ("P − PET balance", _f(m["balance"]), "mm", f"PET {_f(m['pet'])} mm", "suelo")])
    _cards([("Mean T", _f(m["t_media"], "{:.1f}"), "°C", "ERA5 + Relleno", ""),
            ("Abs. min T", _f(m["t_min"], "{:.1f}"), "°C", "", ""),
            ("Abs. max T", _f(m["t_max"], "{:.1f}"), "°C", "", "alerta"),
            ("Growing degree days (GDD)", _f(m["gdd"]), "°C·d", f"Umbral base {t_base:g} °C", "suelo")])

    tab_graficos, tab_mapas = _tabs_compat(
        [
            "📊  Charts & Tables",
            "🗺️  Thematic Maps",
        ],
        key="clim_tabs_principal",
    )

    with tab_graficos:
        if _tab_abierta(tab_graficos):
            st.markdown(
                "<p style='color:#7a99b8; font-size:13px; margin-bottom:10px;'>"
                "CHIRPS + ERA5-Land time series · Agronomic metrics · Precipitation events & nearby stations"
                "</p>",
                unsafe_allow_html=True,
            )
            zoom = None
            plot = df
            df_est_plot = df_estacion
            if modo != "Entire range":
                plot = df[(df["fecha"] >= v_ini - pd.Timedelta(days=5)) & (df["fecha"] <= v_fin + pd.Timedelta(days=5))]
                if df_est_plot is not None and not df_est_plot.empty:
                    df_est_plot = df_est_plot[(df_est_plot["fecha"] >= v_ini - pd.Timedelta(days=5)) & (df_est_plot["fecha"] <= v_fin + pd.Timedelta(days=5))]
                zoom = (v_ini, v_fin)

            st.plotly_chart(
                charts.fig_clima(
                    plot, zoom, t_base=t_base,
                    df_estacion=df_est_plot if est_elegida is not None else None,
                    nombre_estacion=est_elegida["id"] if est_elegida is not None else None,
                ),
                use_container_width=True,
                config=charts.CONFIG_PLOTLY_2D,
                key="plt_clima_combinado",
            )

            t1, t2, t3, t4, t5 = st.tabs(["📅 Daily (PP and Climate)", "🗓️ Monthly", "⛈️ PP events", "📡 Nearby Station", "🩺 Quality and Fallback Network"])
            with t1:
                cols_num = [c for c in ("p_chirps", "p_era5", "p_reciente", "p_precip", "t_media", "t_min", "t_max", "pet") if c in w.columns]
                out = w[["fecha", *cols_num]].copy()
                out[cols_num] = out[cols_num].round(2)
                if "swvl1" in w.columns:
                    out["swvl1"] = w["swvl1"].round(3)
                if "fuente_reciente" in w.columns:
                    out["fuente_dia"] = w["fuente_reciente"]
                out = limpiar_fechas_tabla(out, cols_fecha=("fecha",))
                st.dataframe(out, use_container_width=True, hide_index=True)
                st.caption(
                    "📖 **Glossary of variables:** "
                    "**`p_chirps`**: P diaria CHIRPS (mm) · "
                    "**`p_era5`**: P diaria ERA5-Land + relleno (mm) · "
                    "**`p_reciente`**: rainfall of the latest days covered by the fallback network (mm) · "
                    "**`p_precip`**: active integrated precipitation series (mm) · "
                    "**`t_media` / `t_min` / `t_max`**: temperaturas diarias a 2 m (°C) · "
                    "**`pet`**: daily potential evapotranspiration (mm/day) · "
                    "**`swvl1`**: volumetric surface soil moisture 0–7 cm (m³/m³) · **`fuente_dia`**: provider of each record."
                )
                export.boton_csv(out, "clima_diario", "dl_clima_d")
                export.registrar("clima_diario", out)
            with t2:
                mm = resumen_mensual(w)
                st.plotly_chart(charts.fig_mensual(mm), use_container_width=True, config=charts.CONFIG_PLOTLY_2D, key="plt_clima_mensual")
                st.dataframe(mm, use_container_width=True, hide_index=True)
                st.caption(
                    "📖 **Glossary:** **`mes`**: year-month (`YYYY-MM`) · **`p_chirps` / `p_era5` / `p_precip`**: monthly cumulative rainfall (mm) · "
                    "**`t_media`**: monthly mean temperature (°C) · **`pet`**: monthly cumulative potential evapotranspiration (mm)."
                )
                export.boton_csv(mm, "clima_mensual", "dl_clima_m")
                export.registrar("clima_mensual", mm)
            with t3:
                if eventos.empty:
                    st.info("No events with the current criteria.")
                else:
                    ev = limpiar_fechas_tabla(eventos.round(1), cols_fecha=("inicio", "fin", "fecha_max"))
                    st.dataframe(ev, use_container_width=True, hide_index=True)
                    st.caption(
                        "📖 **Glossary:** **`inicio` / `fin`**: storm start and end dates · "
                        "**`dias`**: event duration in days · **`total_mm`**: cumulative rainfall of the event (mm) · "
                        "**`max_dia_mm`**: precipitation of the rainiest day of the event (mm) · **`fecha_max`**: date of the daily peak."
                    )
                    export.boton_csv(ev, "clima_eventos", "dl_clima_e")
                    export.registrar("clima_eventos", ev)
            with t4:
                if est_elegida is None:
                    st.info("Select an NWS/ASOS or experimental station in the top panel to view and download its normalized series.")
                elif df_estacion is None or df_estacion.empty:
                    st.warning(f"Station `{est_elegida['id']}` returned no daily observations in this period.")
                else:
                    df_st_out = df_estacion.rename(columns={"p_estacion": "p_precip"}).copy()
                    for col_r in ("p_precip", "t_media", "t_min", "t_max", "pet"):
                        if col_r in df_st_out.columns:
                            df_st_out[col_r] = df_st_out[col_r].round(2)
                    df_st_out = limpiar_fechas_tabla(df_st_out, cols_fecha=("fecha",))
                    st.markdown(
                        f"**Station:** `{est_elegida['id']}` — **{est_elegida['nombre']}** ({est_elegida['tipo']}) · "
                        f"Distance to AOI centroid: **{est_elegida['distancia_km']:.1f} km** · Source: `{fuente_est_txt}`"
                    )
                    st.dataframe(df_st_out, use_container_width=True, hide_index=True)
                    export.boton_csv(df_st_out, f"clima_estacion_{est_elegida['id']}", "dl_clima_est")
                    export.registrar(f"clima_estacion_{est_elegida['id']}", df_st_out)
            with t5:
                q_clean = limpiar_fechas_tabla(q, cols_fecha=("ultima_fecha",))
                st.dataframe(q_clean, use_container_width=True, hide_index=True)
                if meta_gap.get("avisos_soporte"):
                    with st.expander("Fallback network switching detail"):
                        for av_s in meta_gap["avisos_soporte"]:
                            st.caption(f"• {av_s}")
                both = df[["p_chirps", "p_era5"]].dropna()
                if len(both) > 5:
                    st.caption(f"CHIRPS vs ERA5-Land correlation (daily P): r = {both.corr().iloc[0, 1]:.2f} · n = {len(both)}")

    with tab_mapas:
        if _tab_abierta(tab_mapas):
            _render_mapas_tematicos(aoi, f_fin, v_ini, v_fin, eventos)
