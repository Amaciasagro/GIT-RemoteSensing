"""Interface tabs: AOI + Zonal Watershed, Soil (Ksat/Porosity/Eff. Depth), Climate, Balance + Timelapse, 2D Map and 3D Model."""
import copy
import re
import numpy as np
import pandas as pd
import streamlit as st
import folium
from streamlit_folium import st_folium

from .config import tarjeta, TEXTURA_ES
from .geo_utils import gdf_desde_geojson, gdf_desde_archivo, normalizar_aoi, normalizar_cuenca, normalizar_red_drenaje
from .gee_client import obtener_textura_s2_evento, obtener_textura_esri_malla, obtener_textura_google_malla
from .map_utils import (
    mapa_base, agregar_aoi, agregar_red_drenaje, mapa_resultado, mapa_comparativo_2d,
    construir_mapa_2d_panel, CAPAS, TERRENO, VERDES, CALIDOS, HUMEDAD,
)
from .draw_measure import (
    init_draw_session_state, reset_draw_session_state, deshacer_ultimo_trazo,
    sincronizar_semilla_si_cambia_mapa, reconciliar_dibujos_folium,
    construir_feature_group_sincronizado, calcular_metricas_dibujos,
    construir_dataframe_metricas, exportar_dibujos_geojson_bytes, figura_perfil_linea,
)
from .pipeline import limpiar_resultados, listar_eventos_chirps, extraer_detalle_evento, obtener_cuenca_wbd_gee, obtener_red_drenaje
from . import plots


def _cols_tarjetas(items):
    """Shows a row of cards: items = [(title, value, unit, sub, type), ...]."""
    cols = st.columns(len(items))
    for c, it in zip(cols, items):
        c.markdown(tarjeta(*it), unsafe_allow_html=True)


def _fijar_aoi(fn):
    try:
        st.session_state["aoi"] = normalizar_aoi(fn())
    except Exception as e:  # noqa: BLE001
        st.error(f"Invalid AOI: {e}")
        return False
    limpiar_resultados()
    return True


def _fijar_cuenca(fn, fuente="Local file", nivel="Local"):
    try:
        aoi = st.session_state.get("aoi")
        st.session_state["cuenca"] = normalizar_cuenca(fn(), aoi=aoi, fuente=fuente, nivel=nivel)
    except LookupError as e_lk:
        avisos = st.session_state.setdefault("avisos", [])
        msg = f"⚠️ No intersection between the watershed and the AOI: {e_lk}"
        if msg not in avisos:
            avisos.append(msg)
        st.warning(msg)
        return False
    except Exception as e:  # noqa: BLE001
        st.error(f"Invalid watershed: {e}")
        return False
    limpiar_resultados()
    return True


def _sincronizar_clima_con_relleno(aoi, fuente_gap, est_elegida=None, rol_estacion="📊 Compare as visual reference"):
    """
    Ensures that `clima_base` (`CHIRPS + ERA5-Land`) is loaded up to `today` and runs `completar_dias_recientes`
    with the support network and the optional nearby station, keeping Step 2 and the Climate tab in sync.
    Returns `(df_clima_integrado, meta_gap_dict, df_estacion, fuente_estacion_str)`.
    """
    from .gee_client import serie_clima
    from . import recent_weather as rw

    if aoi is None:
        return None, {}, None, ""

    hoy_cl = pd.Timestamp.today().normalize()
    ini_cl = (hoy_cl - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
    fin_cl = hoy_cl.strftime("%Y-%m-%d")

    # If there was a previous `clima` table in session without `clima_base` or whose range does not reach today, refresh `clima_base`
    cb = st.session_state.get("clima_base")
    necesita_descarga_base = (
        cb is None
        or cb.empty
        or st.session_state.get("_clima_base_aoi_id") != aoi["id"]
        or pd.to_datetime(cb["fecha"]).max().normalize() < (hoy_cl - pd.Timedelta(days=1))
    )
    if necesita_descarga_base:
        try:
            with st.spinner("Downloading base historical series CHIRPS + ERA5-Land up to the current date…"):
                cb = serie_clima(aoi["lon"], aoi["lat"], ini_cl, fin_cl)
                st.session_state["clima_base"] = cb
                st.session_state["_clima_base_aoi_id"] = aoi["id"]
        except Exception as e_cb:  # noqa: BLE001
            st.warning(f"Could not download CHIRPS/ERA5 ({e_cb}).")
            return st.session_state.get("clima"), {}, None, ""

    df_estacion = None
    fuente_est_txt = ""
    if est_elegida is not None:
        with st.spinner(f"Downloading daily data from station {est_elegida['id']} ({est_elegida['nombre']})…"):
            try:
                df_estacion, fuente_est_txt = rw.descargar_datos_estacion(
                    est_elegida["sid_acis"], est_elegida["icao"],
                    est_elegida["lat"], est_elegida["lon"], ini_cl, fin_cl,
                )
                st.session_state["estacion_activa_info"] = dict(
                    meta=est_elegida, df=df_estacion, fuente=fuente_est_txt, rol=rol_estacion
                )
            except Exception as e_st:  # noqa: BLE001
                st.warning(f"Could not query station {est_elegida['id']}: {e_st}")
                df_estacion = None
    else:
        st.session_state.pop("estacion_activa_info", None)

    cl_actual = st.session_state.get("clima")
    firma_gap = (
        aoi["id"], fin_cl, str(fuente_gap),
        est_elegida["id"] if est_elegida else None,
        str(rol_estacion),
    )
    falta_columna_rec = cl_actual is None or "p_reciente" not in cl_actual.columns
    if st.session_state.get("_firma_gap_activa") != firma_gap or falta_columna_rec:
        est_gap_df = df_estacion if (est_elegida is not None and str(rol_estacion).startswith("🩹")) else None
        with st.spinner(f"Updating latest days up to today ({fuente_gap})…"):
            cl_up, meta_g = rw.completar_dias_recientes(
                cb, aoi["lat"], aoi["lon"], f_fin=fin_cl,
                fuente_preferida=fuente_gap,
                gee_ok=st.session_state.get("gee_ok", True),
                df_estacion_prioritaria=est_gap_df,
                nombre_estacion=est_elegida["id"] if est_elegida else None,
            )
            if est_elegida is not None and str(rol_estacion).startswith("🎯") and df_estacion is not None:
                cl_up = rw.aplicar_forzamiento_estacion(cl_up, df_estacion)
        st.session_state["clima"] = cl_up
        st.session_state["meta_gap_clima"] = meta_g
        st.session_state["_firma_gap_activa"] = firma_gap
        st.session_state.pop("cache_detalle_eventos", None)

    return st.session_state.get("clima"), st.session_state.get("meta_gap_clima") or {}, df_estacion, fuente_est_txt


def _mostrar_banner_trazabilidad_gap(mg):
    """Shows a clear box differentiating the CHIRPS/ERA5 historical stretch from the filled recent days."""
    if not mg:
        return
    if mg.get("n_dias_rellenos", 0) > 0:
        detalle_ftes = " · ".join(f"**{k}** ({v} d)" for k, v in mg.get("fuentes_usadas", {}).items())
        st.info(
            f"🗓️ **Integrated temporal coverage up to today:**  \n"
            f"• **Base historical series (`CHIRPS + ERA5-Land`):** `{mg['rango_base_str']}` "
            f"*(last CHIRPS: `{mg.get('ult_chirps_str', '—')}` · last ERA5: `{mg.get('ult_era5_str', '—')}`)*  \n"
            f"• **Latest-days update (*Gap filling*):** `{mg['rango_relleno_str']}` "
            f"(**{mg['n_dias_rellenos']} day(s)** covered by {detalle_ftes})"
        )
    elif mg.get("rango_base_str"):
        st.caption(
            f"🗓️ **Temporal coverage:** Base series `CHIRPS + ERA5-Land` in `{mg['rango_base_str']}` "
            f"*(last CHIRPS: `{mg.get('ult_chirps_str', '—')}` · last ERA5: `{mg.get('ult_era5_str', '—')}`)*."
        )


# ── Visual panel for selecting historical events (CHIRPS + ERA5 Hourly) ─
def render_panel_selector_historico(solo_dia_pico=False):
    """
    Displays the interactive bar chart of historical precipitation (Climate Analyzer style),
    allows selecting a storm by clicking on the bar or via the selector,
    and automatically extracts accumulated millimeters, start/end, real duration (ERA5-Land Hourly)
    and the hourly intensity hyetograph that feeds the hydrological model.
    """
    aoi = st.session_state.get("aoi")
    clima = st.session_state.get("clima")
    if aoi is None or clima is None or clima.empty:
        return None

    with st.expander("🌧️ Visual Selection of Historical Event (CHIRPS + ERA5-Land Hourly Hyetograph)", expanded=True):
        c_per, c_ev, c_opt = st.columns([1.2, 2.2, 1.1])
        periodo = c_per.selectbox(
            "Chart time window",
            ["Last year (365 days)", "Last 6 months", "Last 3 months", "Custom range"],
            key="chirps_ventana_grafico",
            help="Filter the period visible in the bar chart to identify storms more clearly.",
        )

        df_c = clima.copy().sort_values("fecha").reset_index(drop=True)
        f_max_d = df_c["fecha"].max()
        if periodo == "Last 6 months":
            df_c = df_c[df_c["fecha"] >= (f_max_d - pd.Timedelta(days=180))]
        elif periodo == "Last 3 months":
            df_c = df_c[df_c["fecha"] >= (f_max_d - pd.Timedelta(days=90))]
        elif periodo == "Custom range":
            r_ini, r_fin = st.date_input(
                "Select start and end of the period",
                value=(df_c["fecha"].min().date(), f_max_d.date()),
                min_value=df_c["fecha"].min().date(),
                max_value=f_max_d.date(),
                key="chirps_rango_fechas",
            )
            df_c = df_c[(df_c["fecha"].dt.date >= r_ini) & (df_c["fecha"].dt.date <= r_fin)]

        eventos = listar_eventos_chirps(df_c, min_mm=2.0)
        if not eventos:
            st.warning("No rainfall ≥ 2 mm was recorded in the selected window.")
            return None

        fechas_disp = [e["fecha_str"] for e in eventos]
        f_guardada = st.session_state.get("evento_chirps_fecha_str")
        idx_def = fechas_disp.index(f_guardada) if f_guardada in fechas_disp else 0

        ev_elegido = c_ev.selectbox(
            "Selected storm (sorted from largest to smallest magnitude)",
            eventos,
            index=idx_def,
            format_func=lambda x: f"🏆 {x['label']}" if x == eventos[0] else x["label"],
            key="sel_evento_chirps_main",
            help="Storms are sorted from largest to smallest daily rainfall to immediately identify extreme events.",
        )
        ventana_completa = c_opt.checkbox(
            "Merge contiguous storm days",
            value=not solo_dia_pico,
            key="chk_ventana_tormenta",
            help="If enabled, automatically adds up the consecutive rain days of the same storm (start to end of the front).",
        )

        fecha_activa_str = ev_elegido["fecha_str"]
        cache_ev = st.session_state.setdefault("cache_detalle_eventos", {})

        def _obtener_detalle_cacheado(f_str):
            clave_ev = (aoi["id"], str(f_str), bool(ventana_completa))
            if clave_ev not in cache_ev:
                cache_ev[clave_ev] = extraer_detalle_evento(
                    df_c, aoi["lon"], aoi["lat"],
                    f_str,
                    solo_dia_pico=not ventana_completa,
                )
            return cache_ev[clave_ev]

        # Extract automatic details and ERA5-Land hourly hyetograph for the active date (with session cache)
        det = _obtener_detalle_cacheado(fecha_activa_str)

        # Interactive CHIRPS bar chart (supports direct click on any bar)
        fig_barras = plots.fig_selector_eventos_chirps(
            df_c,
            fecha_sel=fecha_activa_str,
            f_ini_ev=det["fecha_inicio"] if det else None,
            f_fin_ev=det["fecha_fin"] if det else None,
        )
        try:
            sel_chart = st.plotly_chart(
                fig_barras,
                use_container_width=True,
                on_select="rerun",
                selection_mode="points",
                config=plots.CONFIG_PLOTLY_2D,
                key="plotly_selector_chirps",
            )
            pts = sel_chart.get("selection", {}).get("points", []) if isinstance(sel_chart, dict) else getattr(getattr(sel_chart, "selection", None), "points", [])
            if pts:
                f_clic = str(pts[0].get("x", ""))[:10]
                if f_clic and f_clic != fecha_activa_str:
                    st.session_state["evento_chirps_fecha_str"] = f_clic
                    fecha_activa_str = f_clic
                    det = _obtener_detalle_cacheado(fecha_activa_str)
        except TypeError:
            # Fallback for Streamlit versions without on_select in plotly_chart
            st.plotly_chart(fig_barras, use_container_width=True, config=plots.CONFIG_PLOTLY_2D)

        st.session_state["evento_chirps_fecha_str"] = fecha_activa_str
        st.session_state["detalle_evento_activo"] = det

        if det is not None:
            _cols_tarjetas([
                ("Total event rainfall", f"{det['p_total_mm']:.1f}", "mm", f"Peak day ({det['fecha_pico_str']}): {det['p_pico_mm']:.1f} mm", "agua"),
                ("Start → End", det["fecha_inicio"], "", f"Until {det['fecha_fin']} ({det['n_dias']} day(s))", ""),
                ("Real duration (ERA5)", f"{det['duracion_real_h']}", "h", f"Effective rain hours ({det['fuente_horaria']})", "suelo"),
                ("Peak / mean intensity", f"{det['intensidad_max_mmh']:.1f}", "mm/h", f"Mean intensity: {det['intensidad_media_mmh']:.2f} mm/h", "alerta"),
            ])
            st.plotly_chart(plots.fig_hietograma_evento(det), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_hieto_selector_top")
            st.caption(
                "✅ **Integrated with the hydrological engine:** When you press **▶️ Run model**, the SCS-CN balance, "
                "the Green-Ampt hourly infiltration ($K_{sat}$) and the 2D routing will automatically use "
                f"**P = {det['p_total_mm']:.1f} mm**, **Duration = {det['duracion_real_h']} h** and this **hourly hyetograph**."
            )
        return det


# ── Logical steps progress bar (1. AOI -> 2. Event -> 3. Watersheds -> 4. Run) ─
def render_barra_pasos(par_entrada=None):
    """Shows at the top the live status of the 4 logical loading and execution steps."""
    aoi = st.session_state.get("aoi")
    cuenca = st.session_state.get("cuenca")
    res = st.session_state.get("resultado")
    par = par_entrada or {}

    # Step 1: AOI
    if aoi:
        c1_cls, c1_t, c1_d = "ok", "✅ Field delineated", f"{aoi['area_ha']:,.1f} ha ({aoi['lat']:.3f}°, {aoi['lon']:.3f}°)"
    else:
        c1_cls, c1_t, c1_d = "activo", "🔵 Pending: Define AOI", "Draw or upload your polygon in Step 1"

    # Step 2: Event
    modo_p = str(par.get("modo_p", "Manual (mm)"))
    det_ev = par.get("detalle_evento") or st.session_state.get("detalle_evento_activo")
    if modo_p.startswith("Select real historical event"):
        if det_ev:
            c2_cls, c2_t = "ok", f"✅ Storm {det_ev['fecha_pico_str']}"
            c2_d = f"{det_ev['p_total_mm']:.1f} mm in {det_ev['duracion_real_h']} h (Imax {det_ev['intensidad_max_mmh']:.1f} mm/h)"
        else:
            c2_cls, c2_t, c2_d = ("activo" if aoi else ""), "⏳ Choose CHIRPS storm", "Requires AOI to list real rainfall events"
    elif modo_p.startswith("Manual"):
        c2_cls = "ok" if aoi else ""
        c2_t = f"✅ Manual: {float(par.get('p_manual', 60.0)):.0f} mm"
        c2_d = f"Duration: {int(par.get('dur_h', 24))} h · Threshold: {float(par.get('umbral', 5.0)):g} mm"
    else:
        c2_cls = "ok" if aoi else ""
        c2_t = f"✅ {modo_p.split(' (')[0]}"
        c2_d = f"Ponding threshold: {float(par.get('umbral', 5.0)):g} mm"

    # Step 3: Watersheds
    lim = par.get("limite_analisis", "aoi")
    red_act = st.session_state.get("red_drenaje")
    suf_red = f" + Red ({red_act['n_tramos']} tr.)" if red_act else ""
    if lim == "aoi":
        c3_cls, c3_t, c3_d = ("ok" if aoi else ""), "✅ Field only (AOI)", f"No external inflow{suf_red}"
    elif cuenca:
        etq_l = "AOI + Subwatershed" if lim == "aoi_aporte_cuenca" else "Whole subwatershed"
        c3_cls, c3_t, c3_d = "ok", f"✅ {etq_l}", f"{cuenca.get('huc_codigo', '')} ({cuenca['area_ha']:,.0f} ha){suf_red}"
    else:
        niv = par.get("nivel_wbd", "HUC12")
        c3_cls, c3_t, c3_d = ("ok" if aoi else ""), f"⚙️ Auto-consulta {niv}", f"It will be obtained from USGS WBD upon running{suf_red}"

    # Step 4: Run
    if res:
        c4_cls, c4_t = "ok", "✅ Model executed"
        c4_d = f"P={res['p_mm']:.1f} mm · Ponding: {res['area_enc_ha']:.2f} ha"
    elif aoi:
        c4_cls, c4_t, c4_d = "activo", "▶️ Ready to run", "Press 'Run Model' in Step 4 or the sidebar"
    else:
        c4_cls, c4_t, c4_d = "", "⏳ Waiting for the AOI", "Complete steps 1 to 3 first"

    html = (
        "<div class='stepper-wrap'>"
        f"<div class='step-box {c1_cls}'><div class='sn'>Step 1 · Location</div><div class='st'>{c1_t}</div><div class='sd'>{c1_d}</div></div>"
        f"<div class='step-box {c2_cls}'><div class='sn'>Step 2 · Rainfall Event</div><div class='st'>{c2_t}</div><div class='sd'>{c2_d}</div></div>"
        f"<div class='step-box {c3_cls}'><div class='sn'>Step 3 · Watersheds and Network</div><div class='st'>{c3_t}</div><div class='sd'>{c3_d}</div></div>"
        f"<div class='step-box {c4_cls}'><div class='sn'>Step 4 · Simulation</div><div class='st'>{c4_t}</div><div class='sd'>{c4_d}</div></div>"
        "</div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _encabezado_paso(numero, titulo, subtitulo, completado=False):
    cls = "ok" if completado else ""
    st.markdown(
        f"<div class='paso-header {cls}'>"
        f"<div class='pt'>Step {numero} — {titulo}</div>"
        f"<div class='ps'>{subtitulo}</div></div>",
        unsafe_allow_html=True,
    )


# ── 1. Guided step-by-step configuration (AOI -> Event -> Watersheds -> Run) ─
def render_tab_configuracion():
    """
    Guided sequential flow in a single logical line:
      Step 1: AOI delineation (main field)
      Step 2: Choice of the precipitation event (historical CHIRPS+ERA5, manual or extremes) and threshold
      Step 3: Spatial scope, contributing subwatershed (USGS WBD / local) and drainage network
      Step 4: Quick review and main button to run the hydrological model
    Returns `(input_parameters_dict, run_click_bool)`.
    """
    from .gee_client import serie_clima

    st.subheader("🧭 Guided Model Configuration (Steps 1 → 4)")
    st.caption(
        "Complete the steps in order from top to bottom: **1) Field (AOI)** → **2) Rainfall event** → "
        "**3) Watersheds and spatial scope** → **4) Run model**. Then explore the results tabs, "
        "the **🌾 Agronomic Report** and the **📘 Guide & PDF**."
    )

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 1: AOI SELECTION
    # ══════════════════════════════════════════════════════════════════════════
    aoi = st.session_state.get("aoi")
    cuenca = st.session_state.get("cuenca")
    _encabezado_paso(
        1, "📍 Area of Interest (AOI — Main field in the U.S.) Selection",
        "Draw the polygon on the satellite map, upload a Shapefile (.zip) / GeoPackage / GeoJSON or paste GeoJSON coordinates.",
        completado=aoi is not None,
    )

    c_met, c_rst = st.columns([3.6, 1.0])
    metodo = c_met.radio(
        "Main field (AOI) delineation method",
        ["✏️ Draw on the map", "📁 Upload Shapefile (.zip) / GeoJSON", "📋 Paste GeoJSON"],
        horizontal=True,
        key="aoi_metodo",
        help="Choose how to define the polygon of the main agricultural field you want to evaluate.",
    )
    if aoi and c_rst.button("🗑️ Change / Clear AOI", use_container_width=True, key="btn_limpiar_aoi"):
        st.session_state["aoi"] = None
        st.session_state["cuenca"] = None
        st.session_state.pop("red_drenaje", None)
        reset_draw_session_state()
        limpiar_resultados()
        st.rerun()

    ok = False
    if metodo.startswith("✏️"):
        m = mapa_base(dibujo=True, satelite_primero=True, aoi=[aoi, cuenca] if (aoi and cuenca) else aoi)
        if aoi:
            agregar_aoi(m, aoi["geom"], cuenca_geom=cuenca["geom"] if cuenca else None, cuenca_meta=cuenca)
            if st.session_state.get("red_drenaje"):
                agregar_red_drenaje(m, st.session_state["red_drenaje"])
            folium.LayerControl(collapsed=True).add_to(m)
        sal = st_folium(m, height=470, use_container_width=True, returned_objects=["last_active_drawing"], key="mapa_dibujo")
        dib = sal.get("last_active_drawing") if sal else None
        if dib and st.button("✅ Confirm drawn polygon as AOI", type="primary", key="btn_usar_dibujo"):
            ok = _fijar_aoi(lambda: gdf_desde_geojson(dib))
    elif metodo.startswith("📁"):
        f = st.file_uploader(
            "Zipped Shapefile (.zip), GeoPackage (.gpkg) or GeoJSON of the field",
            type=["zip", "gpkg", "shp", "geojson", "json"],
            key="up_aoi_file",
            help="Upload your field boundary in .zip (Shapefile), .gpkg (GeoPackage) or .geojson format.",
        )
        if f and st.button("✅ Load file as AOI", type="primary", key="btn_cargar_aoi_file"):
            ok = _fijar_aoi(lambda: gdf_desde_archivo(f))
    else:
        txt = st.text_area(
            "GeoJSON (Feature, FeatureCollection or geometry)",
            height=160,
            key="txt_aoi_geojson",
            help="Paste directly the JSON text of a GeoJSON polygon in EPSG:4326.",
        )
        if txt.strip() and st.button("✅ Load GeoJSON as AOI", type="primary", key="btn_cargar_aoi_txt"):
            ok = _fijar_aoi(lambda: gdf_desde_geojson(txt))
    if ok:
        st.rerun()

    aoi = st.session_state.get("aoi")
    if aoi:
        red_act = st.session_state.get("red_drenaje")
        tarjetas_aoi = [
            ("Field area (AOI)", f"{aoi['area_ha']:,.1f}", "ha", "Validated main field", ""),
            ("Centroid latitude", f"{aoi['lat']:.4f}", "°", "WGS84", ""),
            ("Centroid longitude", f"{aoi['lon']:.4f}", "°", "WGS84", ""),
        ]
        if cuenca:
            tarjetas_aoi.append((
                f"Subwatershed {cuenca.get('nivel', 'HUC')}", f"{cuenca['area_ha']:,.1f}", "ha",
                f"{cuenca.get('huc_codigo', '')} · {cuenca.get('nombre', '')}", "agua",
            ))
        _cols_tarjetas(tarjetas_aoi)

        if not metodo.startswith("✏️"):
            m = mapa_base(satelite_primero=True, aoi=[aoi, cuenca] if cuenca else aoi)
            agregar_aoi(m, aoi["geom"], cuenca_geom=cuenca["geom"] if cuenca else None, cuenca_meta=cuenca)
            if red_act:
                agregar_red_drenaje(m, red_act)
            folium.LayerControl(collapsed=True).add_to(m)
            st_folium(m, height=410, use_container_width=True, returned_objects=[], key="mapa_aoi_vista")
    else:
        st.info("👆 **To get started:** Draw a polygon on the map (polygon or rectangle icon on the left of the map) and press **Confirm**, or upload your Shapefile/GeoJSON file.")

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 2: PRECIPITATION EVENT SELECTION
    # ══════════════════════════════════════════════════════════════════════════
    _encabezado_paso(
        2, "🌧️ Precipitation Event Selection and Ponding Threshold",
        "Select a real historical storm (CHIRPS + ERA5-Land Hourly), a recorded maximum or define a manual design rainfall.",
        completado=aoi is not None,
    )

    st.session_state.setdefault("cfg_modo_p", "Select real historical event (CHIRPS last year)")
    ce1, ce2, ce3, ce4 = st.columns([2.1, 1.0, 1.0, 1.1])
    modo_p = ce1.selectbox(
        "Event precipitation source",
        [
            "Select real historical event (CHIRPS last year)",
            "Manual (mm)",
            "Daily maximum (last year)",
            "3-day maximum (last year)",
            "Last 7 days",
        ],
        key="cfg_modo_p",
        help=(
            "Choose how to define the storm: by selecting it visually on the CHIRPS + ERA5-Land Hourly historical series, "
            "by entering a manual amount (mm and hours) or by automatically taking the maximum events of the last year."
        ),
    )

    es_historico = modo_p.startswith("Select real historical event")
    requiere_clima = not modo_p.startswith("Manual")

    # ── Visible controls for recent update (Gap-Filling up to today) and Nearby NWS/ASOS Stations ──
    from . import recent_weather as rw

    st.session_state.setdefault("clim_wm_fuente_gap", rw.FUENTES_RELLENO[0])
    st.session_state.setdefault("clim_wm_rol_est", "📊 Compare as visual reference")
    k_est_p2 = f"clim_wm_est_sel_{aoi['id'] if aoi else 'none'}"
    k_est_tc = f"tab_clima_est_sel_{aoi['id'] if aoi else 'none'}"

    def _sync_gap_desde_paso2():
        st.session_state["tab_clima_fuente_gap"] = st.session_state.get("clim_wm_fuente_gap", rw.FUENTES_RELLENO[0])
        st.session_state["tab_clima_rol_est"] = st.session_state.get("clim_wm_rol_est", "📊 Compare as visual reference")
        if k_est_p2 in st.session_state:
            st.session_state[k_est_tc] = st.session_state[k_est_p2]

    cg1, cg2, cg3 = st.columns([1.45, 2.05, 1.35])
    fuente_gap = cg1.selectbox(
        "🔄 Source for latest days (Gap filling up to today)",
        rw.FUENTES_RELLENO,
        key="clim_wm_fuente_gap",
        on_change=_sync_gap_desde_paso2,
        help=(
            "Automatically fills the most recent days not yet published in CHIRPS/ERA5 up to today. "
            "The other options act as an automatic support network (fallback)."
        ),
    )
    estaciones_disp = []
    if aoi is not None:
        try:
            estaciones_disp = rw.buscar_estaciones_cercanas(aoi["lat"], aoi["lon"])
        except Exception:  # noqa: BLE001
            estaciones_disp = []

    est_elegida = cg2.selectbox(
        f"📡 Station near the AOI (NWS/ASOS · Experimental · {len(estaciones_disp)} detected)",
        [None] + estaciones_disp,
        format_func=lambda x: "— No station selected (use CHIRPS/ERA5 + fill network) —" if x is None else x["etiqueta"],
        disabled=aoi is None or not estaciones_disp,
        key=k_est_p2,
        on_change=_sync_gap_desde_paso2,
        help="Select a weather station near the field to compare its records or use it in the filling/forcing.",
    )
    rol_estacion = cg3.selectbox(
        "Station application mode",
        [
            "📊 Compare as visual reference",
            "🩹 Prioritize station in latest days",
            "🎯 Use station as forcing",
        ],
        disabled=est_elegida is None,
        key="clim_wm_rol_est",
        on_change=_sync_gap_desde_paso2,
        help="Define whether the station is used only as a visual reference in Climate, to fill the recent days or as direct forcing.",
    )

    df_estacion = None
    fuente_est_txt = ""
    if aoi is not None and (requiere_clima or est_elegida is not None or st.session_state.get("clima_base") is not None):
        _, mg_paso2, df_estacion, fuente_est_txt = _sincronizar_clima_con_relleno(
            aoi, fuente_gap, est_elegida=est_elegida, rol_estacion=rol_estacion
        )
        if est_elegida is not None and df_estacion is not None and not df_estacion.empty:
            st.caption(
                f"✅ **Station `{est_elegida['id']}` ({est_elegida['nombre']}):** at **{est_elegida['distancia_km']:.1f} km** from the AOI · "
                f"**{int(df_estacion['p_estacion'].notna().sum())} days** with records · Annual P: **{float(df_estacion['p_estacion'].sum(min_count=1) or 0):.0f} mm** · `{fuente_est_txt}`"
            )
        _mostrar_banner_trazabilidad_gap(mg_paso2)

    det_activo = st.session_state.get("detalle_evento_activo") if es_historico else None
    p_def_ev = float(det_activo["p_total_mm"]) if det_activo else 60.0
    dur_def_ev = int(det_activo["duracion_real_h"]) if det_activo else 24

    p_manual = ce2.number_input(
        "Event P (mm)",
        min_value=1.0, max_value=500.0,
        value=float(np.clip(p_def_ev, 1.0, 500.0)) if es_historico else 60.0,
        step=5.0,
        disabled=not modo_p.startswith("Manual"),
        key="cfg_p_manual",
        help="Total millimeters of rain when the 'Manual (mm)' mode is chosen.",
    )
    dur_h = ce3.slider(
        "Effective duration (h)",
        min_value=1, max_value=72,
        value=int(np.clip(dur_def_ev, 1, 72)) if es_historico else 24,
        disabled=es_historico,
        key="cfg_dur_h",
        help="Storm duration in hours. In historical mode it is automatically extracted from ERA5-Land Hourly.",
    )
    umbral = ce4.slider(
        "Ponding thresh. (mm)",
        min_value=1.0, max_value=30.0, value=5.0, step=0.5,
        key="cfg_umbral",
        help="Minimum surface depth (mm) to classify a cell as ponded (Light ≥1×, Moderate ≥2×, Severe ≥5×).",
    )

    det_panel = None
    if es_historico:
        if aoi is None:
            st.info("ℹ️ Complete **Step 1 (AOI)** above first to load the interactive CHIRPS + ERA5-Land storm chart of your field.")
        else:
            det_panel = render_panel_selector_historico()
    elif requiere_clima and aoi is not None and st.session_state.get("clima") is not None:
        df_cl = st.session_state["clima"]
        p_s = df_cl["p_chirps"].fillna(df_cl["p_era5"]).fillna(0.0)
        if modo_p.startswith("Daily maximum") and not p_s.empty:
            idx_m = int(p_s.idxmax())
            st.caption(f"🌧️ **Event detected ({modo_p}):** `{pd.to_datetime(df_cl['fecha'].iloc[idx_m]).strftime('%Y-%m-%d')}` with **{float(p_s.iloc[idx_m]):.1f} mm**.")
        elif modo_p.startswith("3-day maximum") and not p_s.empty:
            r3 = p_s.rolling(3, min_periods=1).sum()
            idx_m = int(r3.idxmax())
            st.caption(f"🌧️ **Event detected ({modo_p}):** Peak around `{pd.to_datetime(df_cl['fecha'].iloc[idx_m]).strftime('%Y-%m-%d')}` with **{float(r3.iloc[idx_m]):.1f} mm** accumulated over 3 days.")
        elif modo_p.startswith("Last 7") and not p_s.empty:
            st.caption(f"🌧️ **Accumulated rainfall recorded in the last 7 days:** **{float(p_s.tail(7).sum()):.1f} mm**.")

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 3: CONTRIBUTING WATERSHEDS AND DRAINAGE NETWORK
    # ══════════════════════════════════════════════════════════════════════════
    _encabezado_paso(
        3, "🌊 Spatial Scope, Contributing Subwatersheds (USGS WBD / Local) and Drainage Network",
        "Define whether you want to evaluate only the field (AOI) or incorporate the runoff contributed by its watershed and channels.",
        completado=aoi is not None,
    )

    cc1, cc2 = st.columns([2.8, 1.2])
    opciones_alcance = [
        ("aoi", "🟢 Main field (AOI) only — evaluate only rain that falls within the field"),
        ("aoi_aporte_cuenca", "🌊 Field (AOI) + External surface inflow from subwatershed (USGS WBD / Local)"),
        ("subcuenca", "🗺️ Whole subwatershed as hydrological unit (USGS WBD / Local)"),
    ]
    limite_etq = cc1.radio(
        "Spatial extent of the hydrological modeling",
        opciones_alcance,
        format_func=lambda x: x[1],
        key="cfg_limite_etq",
        help=(
            "Choose 'Main field only' for a quick within-field analysis, 'AOI + External inflow' to measure how much water "
            "enters from neighboring upstream fields, or 'Whole subwatershed' to model the entire HUC12/HUC10 watershed."
        ),
    )
    limite_analisis = limite_etq[0]

    nivel_wbd = cc2.selectbox(
        "Official USGS WBD level (GEE auto-query)",
        ["HUC12", "HUC10"],
        disabled=(limite_analisis == "aoi"),
        key="cfg_nivel_wbd",
        help="If you choose to model with a subwatershed and have not loaded one yet, the model will automatically query USGS/WBD/2017/HUC12 (or HUC10) in GEE.",
    )

    if aoi is not None:
        expandir_cuenca = (limite_analisis != "aoi") or (cuenca is not None) or (st.session_state.get("red_drenaje") is not None)
        with st.expander(
            "🗺️ Configure / Preview Hydrological Subwatershed (USGS WBD or Local File) and Drainage Network (Optional)",
            expanded=expandir_cuenca,
        ):
            st.caption(
                "You can preview here the official **USGS Watershed Boundary Dataset (`HUC12` / `HUC10`)** subwatershed "
                "in Google Earth Engine or upload your own polygon (`.zip`, `.gpkg`, `.shp`, `.geojson`). "
                "If you leave an option with subwatershed selected above and do not press query, the model will download it automatically when running."
            )
            c_orig, c_act, c_del = st.columns([2.6, 1.3, 1.0])
            origen_cuenca = c_orig.radio(
                "Subwatershed source",
                [
                    "🛰️ GEE: USGS/WBD/2017/HUC12 (Subwatershed)",
                    "🛰️ GEE: USGS/WBD/2017/HUC10 (Watershed)",
                    "📂 Local file (.zip Shapefile, .gpkg, .shp, .geojson)",
                ],
                horizontal=True,
                key="origen_cuenca_sel",
            )

            if origen_cuenca.startswith("🛰️"):
                nivel_btn = "HUC10" if "HUC10" in origen_cuenca else "HUC12"
                if c_act.button(f"🔍 Query {nivel_btn} in GEE", use_container_width=True, key="btn_wbd_gee"):
                    with st.spinner(f"Querying USGS/WBD/2017/{nivel_btn} with .filterBounds(aoi)…"):
                        limpiar_resultados()
                        c_res = obtener_cuenca_wbd_gee(aoi, nivel=nivel_btn)
                    if c_res is not None:
                        st.success(f"Subwatershed {nivel_btn} loaded: **{c_res['huc_codigo']} — {c_res['nombre']}** ({c_res['area_ha']:,.1f} ha)")
                    st.rerun()
            else:
                f_cuenca = st.file_uploader(
                    "Zonal watershed file (.zip Shapefile, .gpkg GeoPackage, .shp or .geojson)",
                    type=["zip", "gpkg", "shp", "geojson", "json"],
                    key="up_cuenca_file",
                )
                if c_act.button("📌 Load local watershed", disabled=f_cuenca is None, use_container_width=True, key="btn_wbd_local"):
                    if _fijar_cuenca(lambda: gdf_desde_archivo(f_cuenca), fuente=f"Local ({f_cuenca.name})", nivel="Local"):
                        st.rerun()

            if cuenca and c_del.button("🗑️ Remove subwatershed", use_container_width=True, key="btn_del_cuenca"):
                st.session_state.pop("cuenca", None)
                limpiar_resultados()
                st.rerun()

            cuenca = st.session_state.get("cuenca")
            if cuenca:
                if limite_analisis == "aoi":
                    st.info(
                        "💡 You have a subwatershed loaded, but **'Main field only (AOI)'** is selected above. "
                        "Change the option to **'Field (AOI) + External surface inflow'** if you want to include its runoff in the calculation."
                    )
                _cols_tarjetas([
                    (f"{cuenca.get('nivel', 'HUC')} code", cuenca.get("huc_codigo", "—"), "", f"Source: {cuenca.get('fuente', 'WBD')}", "agua"),
                    ("Subwatershed name", cuenca.get("nombre", "—"), "", f"State(s): {cuenca.get('states', 'US')}", "agua"),
                    ("Total subwatershed area", f"{cuenca['area_ha']:,.1f}", "ha", f"{cuenca['n_subcuencas']} polygon(s)", "agua"),
                    ("External contributing area", f"{cuenca['area_externa_ha']:,.1f}", "ha", f"Watershed/AOI ratio: {cuenca['area_ha']/max(aoi['area_ha'], 0.1):.1f}×", "suelo"),
                ])
                if cuenca.get("subcuencas"):
                    df_sub = pd.DataFrame(cuenca["subcuencas"]).rename(columns={
                        "huc": "HUC code", "nombre": "Subwatershed Name",
                        "area_ha": "Area (ha)", "states": "State(s)",
                        "tohuc": "Drains to HUC", "fuente": "Collection / Source",
                    })
                    st.dataframe(df_sub, use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown("**🏞️ Drainage Network (`WWF/HydroSHEDS/v1/FreeFlowingRivers`, fallback `NHD_FLOWLINE` or Local File)**")
            c_rd0, c_rd1, c_rd2, c_rd3 = st.columns([1.6, 2.0, 1.3, 0.9])
            pref_gee_red = c_rd0.selectbox(
                "Preferred GEE collection",
                ["HydroSHEDS (WWF/FreeFlowingRivers)", "NHD (NHD_FLOWLINE)"],
                key="pref_gee_red_sel",
            )
            f_red = c_rd1.file_uploader(
                "Optional local drainage network (.zip, .gpkg, .shp, .geojson)",
                type=["zip", "gpkg", "shp", "geojson", "json"],
                key="up_red_drenaje_file",
            )
            if c_rd2.button("🛰️ Query HydroSHEDS / NHD", use_container_width=True, key="btn_red_gee"):
                st.session_state.pop("red_drenaje", None)
                pref_k = "NHD" if "NHD" in pref_gee_red else "HydroSHEDS"
                with st.spinner(f"Querying {pref_gee_red} with .filterBounds(aoi)…"):
                    red_g = obtener_red_drenaje(aoi, cuenca=cuenca, grid=st.session_state.get("grid"), preferir=pref_k)
                if red_g:
                    st.success(f"Network loaded ({red_g['fuente']}): {red_g['n_tramos']} reaches ({red_g['longitud_total_km']} km)")
                st.rerun()
            if f_red is not None and c_rd2.button("📌 Load local network", type="primary", use_container_width=True, key="btn_red_loc"):
                try:
                    red_l = normalizar_red_drenaje(
                        gdf_desde_archivo(f_red), aoi=aoi, cuenca=cuenca, fuente=f"Local ({f_red.name})"
                    )
                    st.session_state["red_drenaje"] = red_l
                    st.rerun()
                except Exception as e_rl:  # noqa: BLE001
                    st.error(f"Could not load the local drainage network: {e_rl}")
            if st.session_state.get("red_drenaje") and c_rd3.button("🗑️ Remove network", use_container_width=True, key="btn_del_red"):
                st.session_state.pop("red_drenaje", None)
                st.rerun()

            red_act = st.session_state.get("red_drenaje")
            if red_act:
                st.caption(
                    f"🏞️ **Active drainage network:** `{red_act['fuente']}` · "
                    f"**{red_act['n_tramos']} tramos** · Longitud total: **{red_act['longitud_total_km']} km**."
                )

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 4: RUN THE MODEL
    # ══════════════════════════════════════════════════════════════════════════
    res_existente = st.session_state.get("resultado")
    _encabezado_paso(
        4, "▶️ Running the Hydrological and Edaphic Model",
        "Review the configuration summary and press the button to compute soils, climate, balance, 2D/3D maps and agronomic report.",
        completado=res_existente is not None,
    )

    det_usar = det_panel or (st.session_state.get("detalle_evento_activo") if es_historico else None)
    cr1, cr2 = st.columns([2.7, 1.3])
    with cr1:
        if aoi is None:
            st.warning("⚠️ **Step 1 (AOI)** must be defined above before the simulation can be run.")
        else:
            txt_ev = (
                f"Historical storm `{det_usar['fecha_pico_str']}` ({det_usar['p_total_mm']:.1f} mm in {det_usar['duracion_real_h']} h)"
                if (es_historico and det_usar) else
                (f"Manual ({p_manual:.1f} mm in {dur_h} h)" if modo_p.startswith("Manual") else modo_p)
            )
            txt_alc = dict(opciones_alcance)[limite_analisis].split(" — ")[0]
            st.markdown(
                f"- **Field (AOI):** `{aoi['area_ha']:,.1f} ha`  |  **Event:** {txt_ev}  |  **Threshold:** `{umbral:g} mm`\n"
                f"- **Spatial scope:** {txt_alc} *(fine soil, UTM grid and routing parameters adjustable in the sidebar)*."
            )
    with cr2:
        run_paso4 = st.button(
            "▶️ Run Hydrological Model",
            type="primary",
            use_container_width=True,
            disabled=aoi is None,
            key="btn_ejecutar_paso4",
            help="Runs the whole hydro-pedological flow and updates all results tabs.",
        )
        if res_existente is not None:
            st.caption("✅ Active results ready in the tabs above.")

    par_entrada = dict(
        modo_p=modo_p,
        p_manual=p_manual,
        dur_h=dur_h,
        umbral=umbral,
        limite_analisis=limite_analisis,
        nivel_wbd=nivel_wbd,
        fuente_gap=fuente_gap,
        df_estacion=df_estacion,
        df_estacion_gap=df_estacion if (est_elegida is not None and rol_estacion.startswith("🩹")) else None,
        usar_estacion_forzamiento=bool(est_elegida is not None and rol_estacion.startswith("🎯")),
        nombre_estacion=est_elegida["id"] if est_elegida is not None else None,
        evento_hist_fecha=det_usar["fecha_pico"] if det_usar else st.session_state.get("evento_chirps_fecha_str"),
        evento_hist_ventana_completa=st.session_state.get("chk_ventana_tormenta", True),
        detalle_evento=det_usar if es_historico else None,
    )
    return par_entrada, run_paso4


# Compatibility alias
render_tab_aoi = render_tab_configuracion


# ── 2. Soil ─────────────────────────────────────────────────────────────────
def render_tab_suelo():
    st.subheader("🧱 Soil hydrophysical properties (SSURGO / USDA-NRCS)")
    s = st.session_state.get("suelo")
    if not s:
        st.info("Run the model to query the soils.")
        return
    tabla = s["tabla"]
    sg, g = st.session_state["suelo_grid"], st.session_state["grid"]
    m = g["mascara"]
    mean = lambda k: float(np.nanmean(sg[k][m])) if k in sg else 0.0
    tex_dom = pd.Series(sg["textura"][m]).mode().iloc[0]
    hsg_dom = pd.Series(sg["hsg"][m]).mode().iloc[0]

    prof_ef = mean("depth_cm")
    prof_agro = mean("prof_agro_cm") if "prof_agro_cm" in sg else prof_ef
    prof_edaf = mean("prof_ssurgo_cm") if "prof_ssurgo_cm" in sg else prof_ef
    limitante = "SSURGO Edaphic" if prof_edaf < prof_agro else "Agronomic / Root"

    _cols_tarjetas([
        ("Dominant texture", TEXTURA_ES.get(tex_dom, tex_dom), "", f"Hydrologic group HSG {hsg_dom}", "suelo"),
        ("Effective depth", f"{prof_ef:.0f}", "cm", f"Agron.: {prof_agro:.0f} cm · SSURGO: {prof_edaf:.0f} cm ({limitante})", "suelo"),
        ("Available water (AWC)", f"{mean('awc_mm'):.0f}", "mm", f"CC: {mean('fc_mm'):.0f} mm · PMP: {mean('wp_mm'):.0f} mm", "agua"),
        ("Ksat inf. / perc.", f"{mean('ksat_sup_mmh'):.1f} / {mean('ksat_min_mmh'):.1f}", "mm/h", f"Harmonic mean: {mean('ksat_mmh'):.1f} mm/h", "agua"),
        ("Porosity / Bulk dens.", f"{mean('porosidad')*100:.1f}%", "", f"DA: {mean('da_gcm3'):.2f} g/cm³ · Macroporos: {mean('gs_mm'):.0f} mm", "suelo"),
    ])
    st.caption(
        f"**Source:** {s['fuente']} · **Depth criterion:** `{s.get('modo_prof', 'restrictivo')}`. "
        "The maximum basic infiltration rate is governed by the surface $K_{sat}$ and the capillary suction ($\\psi$), "
        "while the deep percolation and interflow velocity is controlled by the $K_{sat}$ of the most restrictive horizon."
    )

    # Texture map
    if s["gdf"] is not None:
        t = tabla.set_index("mukey")
        gdf = s["gdf"].copy()
        gdf["textura"] = gdf["mukey"].map(t["textura"])
        gdf["textura_es"] = gdf["textura"].map(lambda x: TEXTURA_ES.get(x, str(x)))
        gdf["muname"] = gdf["mukey"].map(t["muname"])
        gdf["compname"] = gdf["mukey"].map(t["compname"]) if "compname" in t.columns else gdf["muname"]
        gdf["awc_mm"] = gdf["mukey"].map(t["awc_mm"]).round(1)
        gdf["ksat_mmh"] = gdf["mukey"].map(t["ksat_mmh"]).round(1)
        paleta = ["#e9c46a", "#f4a261", "#e76f51", "#8ab17d", "#2a9d8f", "#264653", "#b5838d", "#6d6875",
                  "#90be6d", "#43aa8b", "#577590", "#f9c74f"]
        col = {k: paleta[i % 12] for i, k in enumerate(sorted(gdf["textura"].dropna().unique()))}
        cuenca = st.session_state.get("cuenca")
        mp = mapa_base(satelite_primero=True, aoi=[st.session_state["aoi"], gdf, cuenca] if cuenca else [st.session_state["aoi"], gdf])
        folium.GeoJson(
            gdf[["mukey", "muname", "compname", "textura", "textura_es", "awc_mm", "ksat_mmh", "geometry"]].to_json(),
            name="Soil units (SSURGO)",
            style_function=lambda f: {
                "fillColor": col.get(f["properties"].get("textura"), "#888"),
                "color": "#0b1320",
                "weight": 1.4,
                "fillOpacity": 0.58,
            },
            highlight_function=lambda _: {
                "weight": 3.2,
                "color": "#ffffff",
                "fillOpacity": 0.82,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["mukey", "muname", "compname", "textura_es", "awc_mm", "ksat_mmh"],
                aliases=["🔑 MUKey:", "📍 Map Unit:", "🌱 Dom. series:", "🎨 Texture:", "💧 AWC (mm):", "⏬ Harm. Ksat (mm/h):"],
                sticky=True,
            ),
        ).add_to(mp)
        cuenca = st.session_state.get("cuenca")
        # agregar_aoi draws only the perimeter line with interactive=False above the map units
        # so that the AOI and watershed boundaries are seen with total clarity without blocking the map unit tooltip
        agregar_aoi(mp, st.session_state["aoi"]["geom"], cuenca_geom=cuenca["geom"] if cuenca else None)
        folium.LayerControl().add_to(mp)
        st_folium(mp, height=420, use_container_width=True, returned_objects=[], key="mapa_suelos")

    tb = tabla.copy()
    tb["textura"] = tb["textura"].map(lambda x: TEXTURA_ES.get(x, x))
    if "porosidad" in tb.columns:
        tb["porosidad_pct"] = (tb["porosidad"] * 100.0).round(1)
    cols_mostrar = [c for c in (
        "mukey", "muname", "compname", "textura", "hsg",
        "depth_cm", "prof_ssurgo_cm", "da_gcm3", "porosidad_pct",
        "fc_mm", "wp_mm", "awc_mm", "ksat_sup_mmh", "ksat_mmh", "ksat_min_mmh",
    ) if c in tb.columns]
    st.dataframe(tb[cols_mostrar].round(2), use_container_width=True, hide_index=True)

    if s["horizontes"] is not None:
        mk = st.selectbox(
            "Detailed profile by horizon (mukey)",
            list(tabla["mukey"]),
            help="Select a map unit to inspect its grain size, Ksat and porosity per layer.",
        )
        h = s["horizontes"]
        st.plotly_chart(plots.fig_perfil(h[h["mukey"] == mk]), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_perfil_suelo")


# ── 3. Climate and vegetation ────────────────────────────────────────────────────
def render_tab_clima():
    from . import recent_weather as rw

    st.subheader("🌦️ Climate (CHIRPS + ERA5-Land + Recent Update and Stations) and Vegetation (Sentinel-2)")
    aoi_c = st.session_state.get("aoi")
    if aoi_c is None:
        st.info("First define a field (AOI) in the **🧭 1. Configure Data** tab to query and update the climate up to today.")
        return

    # Interactive Gap-Filling and Stations controls in the Climate tab itself (same as in GeoHub)
    fuente_actual = st.session_state.get("clim_wm_fuente_gap", rw.FUENTES_RELLENO[0])
    rol_actual = st.session_state.get("clim_wm_rol_est", "📊 Compare as visual reference")
    est_guardada = (st.session_state.get("estacion_activa_info") or {}).get("meta")
    k_est_p2 = f"clim_wm_est_sel_{aoi_c['id']}"
    k_est_tc = f"tab_clima_est_sel_{aoi_c['id']}"

    def _sync_gap_desde_tab_clima():
        st.session_state["clim_wm_fuente_gap"] = st.session_state.get("tab_clima_fuente_gap", rw.FUENTES_RELLENO[0])
        st.session_state["clim_wm_rol_est"] = st.session_state.get("tab_clima_rol_est", "📊 Compare as visual reference")
        if k_est_tc in st.session_state:
            st.session_state[k_est_p2] = st.session_state[k_est_tc]

    estaciones_cl = []
    try:
        estaciones_cl = rw.buscar_estaciones_cercanas(aoi_c["lat"], aoi_c["lon"])
    except Exception:  # noqa: BLE001
        estaciones_cl = []

    cc1, cc2, cc3 = st.columns([1.45, 2.05, 1.35])
    idx_fg = rw.FUENTES_RELLENO.index(fuente_actual) if fuente_actual in rw.FUENTES_RELLENO else 0
    fuente_gap_cl = cc1.selectbox(
        "🔄 Source for latest days (Gap filling)",
        rw.FUENTES_RELLENO,
        index=idx_fg,
        key="tab_clima_fuente_gap",
        on_change=_sync_gap_desde_tab_clima,
        help="Automatically covers the missing days from the last CHIRPS/ERA5 data point up to today using an automatic support network.",
    )
    ids_cl = [e["id"] for e in estaciones_cl]
    idx_est = (ids_cl.index(est_guardada["id"]) + 1) if (est_guardada and est_guardada.get("id") in ids_cl) else 0
    est_cl_sel = cc2.selectbox(
        f"📡 Station near the AOI ({len(estaciones_cl)} detected)",
        [None] + estaciones_cl,
        index=idx_est,
        format_func=lambda x: "— No station selected (use satellite series + fill network) —" if x is None else x["etiqueta"],
        disabled=not estaciones_cl,
        key=k_est_tc,
        on_change=_sync_gap_desde_tab_clima,
        help="Select a nearby NWS/ASOS or experimental station to compare its data or integrate it into the filling/forcing.",
    )
    opciones_rol_cl = [
        "📊 Compare as visual reference",
        "🩹 Prioritize station in latest days",
        "🎯 Use station as forcing",
    ]
    idx_rol = opciones_rol_cl.index(rol_actual) if rol_actual in opciones_rol_cl else 0
    rol_cl = cc3.selectbox(
        "Station application mode",
        opciones_rol_cl,
        index=idx_rol,
        disabled=est_cl_sel is None,
        key="tab_clima_rol_est",
        on_change=_sync_gap_desde_tab_clima,
    )

    clima, mg, df_est_vis, fte_s = _sincronizar_clima_con_relleno(
        aoi_c, fuente_gap_cl, est_elegida=est_cl_sel, rol_estacion=rol_cl
    )
    ind = st.session_state.get("indices")

    if clima is None and ind is None:
        st.info("No climate data yet or the services did not respond.")
        return

    if clima is not None and not clima.empty:
        _mostrar_banner_trazabilidad_gap(mg)
        nom_est_vis = est_cl_sel["id"] if est_cl_sel is not None else None
        if est_cl_sel is not None and df_est_vis is not None and not df_est_vis.empty:
            st.caption(
                f"📍 **Active station:** `{est_cl_sel['id']}` — **{est_cl_sel['nombre']}** ({est_cl_sel['tipo']}) · "
                f"Distance to AOI: **{est_cl_sel['distancia_km']:.1f} km** · "
                f"Valid days: **{int(df_est_vis['p_estacion'].notna().sum())}** · Source: `{fte_s}`"
            )

        p = clima["p_chirps"].fillna(clima["p_era5"]).fillna(0)
        sw4_med = float(clima["swvl4"].dropna().tail(30).mean()) if "swvl4" in clima and not clima["swvl4"].dropna().empty else np.nan
        t_min_txt = f"Min: {clima['t_min'].min():.1f}°C · Max: {clima['t_max'].max():.1f}°C" if ("t_min" in clima and clima["t_min"].notna().any()) else "ERA5-Land"
        sub_sw = f"{t_min_txt} · Hum. prof.: {sw4_med:.2f} m³/m³" if np.isfinite(sw4_med) else t_min_txt
        _cols_tarjetas([
            ("P last 30 d", f"{p.tail(30).sum():.0f}", "mm", "CHIRPS/ERA5 + Fill", "agua"),
            ("P last 365 d", f"{p.sum():.0f}", "mm", "annual cumulative", "agua"),
            ("Daily max.", f"{p.max():.0f}", "mm", str(clima['fecha'].iloc[int(p.idxmax())].date()), "alerta"),
            ("Mean T (range)", f"{clima['t2m'].mean():.1f}", "°C", sub_sw, ""),
        ])
        st.plotly_chart(
            plots.fig_clima(clima, df_estacion=df_est_vis, nombre_estacion=nom_est_vis),
            use_container_width=True,
            config=plots.CONFIG_PLOTLY_2D,
            key="plt_clima_serie",
        )
        st.caption("💡 *Zoom and comparison tip:* Drag a box or turn the mouse wheel over any section of the chart to enlarge it; double-click to reset. The dotted horizontal line follows the cursor to compare levels.*")

        with st.expander("📅 View / Download integrated daily table and support network status"):
            cols_ver = [c for c in ("fecha", "p_chirps", "p_era5", "p_reciente", "t2m", "t_min", "t_max", "pet", "swvl1", "fuente_reciente") if c in clima.columns]
            df_ver = clima[cols_ver].copy()
            df_ver["fecha"] = pd.to_datetime(df_ver["fecha"]).dt.strftime("%Y-%m-%d")
            st.dataframe(df_ver.round(2), use_container_width=True, hide_index=True)
            if mg.get("avisos_soporte"):
                st.caption("**Support network switching log (fallback):** " + " | ".join(mg["avisos_soporte"]))
            st.download_button(
                "⬇️ Download Integrated Climate (.CSV)",
                data=df_ver.round(3).to_csv(index=False).encode("utf-8-sig"),
                file_name="clima_integrado_gapfill.csv",
                mime="text/csv",
                key="dl_wm_clima_gap_csv",
            )
            if df_est_vis is not None and not df_est_vis.empty:
                df_st_dl = df_est_vis.copy()
                df_st_dl["fecha"] = pd.to_datetime(df_st_dl["fecha"]).dt.strftime("%Y-%m-%d")
                st.download_button(
                    f"⬇️ Download Station Series {nom_est_vis} (.CSV)",
                    data=df_st_dl.round(2).to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"station_{nom_est_vis}.csv",
                    mime="text/csv",
                    key="dl_wm_est_csv",
                )
    if ind is not None and not ind.empty:
        u = ind.iloc[-1]
        _cols_tarjetas([("NDVI", f"{u['NDVI']:.2f}", "", str(u["fecha"].date()), ""),
                        ("NDWI", f"{u['NDWI']:.2f}", "", "latest data", "agua"),
                        ("SAVI", f"{u['SAVI']:.2f}", "", "latest data", ""),
                        ("LAI", f"{u['LAI']:.2f}", "m²/m²", "latest data", "")])
        st.plotly_chart(plots.fig_indices(ind), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_indices_s2")


# ── 4. Balance and Timelapse ───────────────────────────────────────────────────
def render_tab_balance():
    st.subheader("💧 Event water balance, water table dynamics and time sequence")
    r = st.session_state.get("resultado")
    if not r:
        st.info("Complete the **📍 1. Configure Data** tab and press **▶️ Run Hydrological Model**.")
        return
    b = r["balance"]
    ev = f" ({pd.to_datetime(r['fecha_evento']).strftime('%Y-%m-%d')})" if r.get("fecha_evento") is not None else " (Manual)"
    pct_enc = 100 * r["area_enc_ha"] / max(r["area_aoi_ha"], 1e-9)

    _cols_tarjetas([
        ("Precipitation", f"{r['p_mm']:.1f}", "mm", f"Event{ev}", "agua"),
        ("Runoff / Watershed", f"{b['escorrentia']:.1f}", "mm", f"CN {b['cn_medio']:.0f} · Ext. inflow: +{b.get('aporte_cuenca_mm', 0.0):.1f} mm", "alerta"),
        ("Recharge / Interflow", f"{b['humedad_suelo']:.1f}", "mm", f"Lat. interflow: {b.get('flujo_subsuperficial', 0.0):.1f} mm", ""),
        ("Water table / Cap. rise", f"{b.get('prof_napa_m', 2.2):.2f}", "m", f"Capillary rise: +{b.get('ascenso_capilar', 0.0):.1f} mm", "suelo"),
        ("Ponded area", f"{r['area_enc_ha']:.2f}", "ha", f"{pct_enc:.1f}% of the AOI (max. {r['lamina_max']:.0f} mm)", "alerta"),
    ])

    c1, c2 = st.columns([1.25, 1])
    c1.plotly_chart(plots.fig_balance_evento(b), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_balance_evento")
    with c2:
        st.markdown("**Surface and subsurface physical components (mm, AOI mean)**")
        st.dataframe(pd.DataFrame({
            "Hydrological component": [
                "Final accumulated surface depth",
                "Lateral subsurface flow (Interflow)",
                "Deep percolation (controlled by Ksat_min)",
                "Capillary rise from water table",
                "Surface inflow from external watershed into the AOI",
                "Re-infiltration from depressions",
                "Net export out of the AOI",
                "Mean estimated water table depth (m)",
            ],
            "Value": [
                b["lamina_final"],
                b.get("flujo_subsuperficial", 0.0),
                b["drenaje_profundo"],
                b.get("ascenso_capilar", 0.0),
                b.get("aporte_cuenca_mm", 0.0),
                b["reinfiltracion"],
                b["salida_neta"],
                b.get("prof_napa_m", 2.2),
            ],
        }).round(2), hide_index=True, use_container_width=True)
        st.caption(
            f"Grid resolution: {r['res_m']:.0f} m · Effective duration: {r.get('duracion_h', 24):.0f} h · S2 scenes: {r['n_s2']}"
            + (f" · ERA5 sup.: {r['swvl1']:.3f} m³/m³" if r.get("swvl1") is not None else "")
            + (f" · ERA5 deep (layer 4): {r['swvl4']:.3f} m³/m³" if r.get("swvl4") is not None and np.isfinite(r["swvl4"]) else "")
        )

    det_ev = r.get("detalle_evento")
    if det_ev is not None and "df" in det_ev:
        with st.expander(
            f"⏱️ Real Hourly Hyetograph applied in the simulation ({det_ev['fecha_inicio']} → {det_ev['fecha_fin']} · "
            f"{det_ev['p_total_mm']:.1f} mm in {det_ev['duracion_real_h']} h · Imax {det_ev['intensidad_max_mmh']:.1f} mm/h)",
            expanded=True,
        ):
            st.plotly_chart(plots.fig_hietograma_evento(det_ev), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_hieto_tab_balance")

    # ── Secuencia temporal (Timelapse) ──
    secuencia = r.get("timelapse", [])
    if secuencia:
        st.markdown("---")
        st.markdown("### ⏱️ Time-step simulation (Event *Timelapse*)")
        st.caption(
            "Slide the chronological control to inspect how water enters the profile, saturates the pores, "
            "accumulates depth in the topographic depressions and then drains or evapotranspires in the following days."
        )
        paso_idx = st.slider(
            "Chronological progress of the simulation",
            min_value=1, max_value=len(secuencia), value=4, step=1,
            format="Step %d",
            key="tl_slider_balance",
            help="Move forward or backward in time from the start of the rain up to +7 days post-rain.",
        )
        st.session_state["tl_paso_activo"] = paso_idx
        actual = secuencia[paso_idx - 1]
        _cols_tarjetas([
            ("Active phase", actual["etiqueta"].split("·")[-1].strip(), "", f"Ref. date: {actual['fecha_txt']}", "agua"),
            ("Mean depth", f"{actual['lamina_media_mm']:.1f}", "mm", f"Max. in low areas: {actual['lamina_max_mm']:.1f} mm", "agua"),
            ("Ponded area", f"{actual['area_enc_ha']:.2f}", "ha", f"Threshold ≥ {r['umbral']:g} mm", "alerta"),
            ("Profile moisture", f"{actual['humedad_media_pct']:.1f}", "% AWC", f"Cumul. infiltration: {actual['infiltracion_acum_mm']:.1f} mm", "suelo"),
        ])
        st.plotly_chart(plots.fig_timelapse(secuencia, paso_actual=paso_idx), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_timelapse_balance")

    bd = st.session_state.get("balance_diario")
    if bd is not None:
        st.plotly_chart(plots.fig_balance_diario(bd), use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_balance_diario_anual")
        with st.expander("Daily balance table (last year)"):
            st.dataframe(bd.round(2), use_container_width=True, hide_index=True)


# ── 7. Agronomic Report (Dedicated tab, visible at the end of the results) ─
def render_tab_agronomico():
    """
    Main tab dedicated to the Agronomic Report: minimum surface accumulation threshold,
    prone zones, edaphic limiting factors and site-specific action plan.
    """
    import plotly.graph_objects as go
    from .hydro_model import estimar_informe_agronomico_acumulacion, SISTEMAS_MANEJO, CULTIVOS_ANTECESORES

    st.subheader("🌾 Agronomic Report: Accumulation Threshold, Prone Zones and Action Plan")
    r = st.session_state.get("resultado")
    if not r:
        st.info(
            "Complete the steps in **📍 1. Configure Data** and press **▶️ Run Hydrological Model** "
            "to generate the agronomic diagnosis and action plan for your field."
        )
        return

    st.caption(
        "Evaluate how the **tillage system**, the **preceding crop** and the **percentage of stubble cover** "
        "modify the minimum rainfall threshold capable of initiating accumulation and ponding in the low areas of the field."
    )

    c1, c2, c3 = st.columns([1.5, 1.7, 1.1])
    sistema = c1.selectbox(
        "Soil management system",
        SISTEMAS_MANEJO,
        key="inf_agro_sistema",
        help="No-till preserves continuous biopores and protects against surface crusting; tillage favors sealing.",
    )
    antecesor = c2.selectbox(
        "Preceding crop / stubble type",
        CULTIVOS_ANTECESORES,
        key="inf_agro_antecesor",
        help="Corn, wheat and grasses leave stubble with a high C/N ratio and greater persistence than soybean or fallow.",
    )
    cobertura = c3.slider(
        "Surface cover (%)",
        10, 95, 70, 5,
        key="inf_agro_cobertura",
        help="Estimated percentage of soil covered by plant residue at the time of the event.",
    )

    try:
        ss = st.session_state.get("suelo_grid") or {}
        a = r["arrays"]
        inf = estimar_informe_agronomico_acumulacion(
            r["dem"], a["lamina"], r["mascara"], ss, r["res_m"], r["umbral"],
            a["humedad0"], a["prof_napa_m"], a["cn"],
            sistema_manejo=sistema, cultivo_antecesor=antecesor, cobertura_pct=float(cobertura),
            duracion_h=float(r.get("duracion_h", 24.0)), ndvi=r.get("ndvi"),
        )
    except Exception as e:  # noqa: BLE001
        st.warning(f"Could not generate the agronomic report: {e}")
        return

    z, esc = inf["zonas"], inf["escenarios"]
    _cols_tarjetas([
        ("Accumulation onset threshold", f"{inf['p_min_acum_mm']:.0f}", "mm", f"Range P10–P90: {esc[0]['p_min_acum_p10_mm']:.0f}–{esc[0]['p_min_acum_p90_mm']:.0f} mm", "agua"),
        ("Ponding threshold", f"{inf['p_min_encharc_mm']:.0f}", "mm", f"For depth ≥ {r['umbral']:g} mm in low areas", "alerta"),
        ("Prone zones of the field", f"{z['area_propensa_ha']:.2f}", "ha", f"{z['area_propensa_pct']:.1f}% of the evaluated domain", "alerta"),
        ("Relative elevation in low areas", f"{z['cota_rel_media_m']:+.2f}", "m", f"Total field elevation difference: {z['desnivel_lote_m']:.1f} m", "suelo"),
    ])

    st.info(f"📋 **Comprehensive Diagnosis:** {inf['diagnostico']}")

    col_izq, col_der = st.columns([1.25, 1.0])
    df_esc = pd.DataFrame([{
        "Scenario": e["nombre"],
        "Effective cover (%)": e["cobertura_efectiva_pct"],
        "Mean CN": e["cn_medio"],
        "Accumulation onset (mm)": e["p_min_acum_mm"],
        "Ponding (mm)": e["p_min_encharc_mm"],
    } for e in esc]).round(1)

    with col_izq:
        st.markdown("#### ⚖️ Comparison of Rainfall Thresholds by Management")
        fig_esc = go.Figure()
        fig_esc.add_trace(go.Bar(
            y=[e["nombre"].replace("Reference: ", "Ref.: ") for e in esc],
            x=[e["p_min_acum_mm"] for e in esc],
            name="Accumulation onset (mm)",
            orientation="h",
            marker_color="#2f9bff",
            text=[f"{e['p_min_acum_mm']:.0f} mm" for e in esc],
            textposition="auto",
        ))
        fig_esc.add_trace(go.Bar(
            y=[e["nombre"].replace("Reference: ", "Ref.: ") for e in esc],
            x=[e["p_min_encharc_mm"] for e in esc],
            name=f"Ponding ≥ {r['umbral']:g} mm",
            orientation="h",
            marker_color="#2fd4a7",
            text=[f"{e['p_min_encharc_mm']:.0f} mm" for e in esc],
            textposition="auto",
        ))
        fig_esc.update_layout(
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(17,28,46,.6)",
            barmode="group",
            height=260,
            margin=dict(l=10, r=15, t=15, b=30),
            xaxis_title="Minimum required precipitation (mm)",
            yaxis=dict(autorange="reversed"),
            legend=dict(orientation="h", y=-0.28),
        )
        plots.aplicar_guia_y_zoom(fig_esc)
        st.plotly_chart(fig_esc, use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="plt_agro_umbrales")
        st.dataframe(df_esc, hide_index=True, use_container_width=True)

    with col_der:
        st.markdown("#### 🧱 Detected Edaphic and Hydrogeological Limiting Factors")
        df_lim = pd.DataFrame([
            {"Evaluated limiting factor": k, "% in prone zones": v["pct_zonas"], "% across the whole field": v["pct_lote"]}
            for k, v in inf["limitantes"].items()
        ]).round(1)
        st.dataframe(df_lim, hide_index=True, use_container_width=True)
        st.markdown(
            f"- **Area in topographic depression (lowest 20%):** `{z['area_bajos_ha']:.2f} ha`\n"
            f"- **Area with depth ≥ {r['umbral']:g} mm in the current event:** `{z['area_enc_modelada_ha']:.2f} ha`\n"
            f"- **Maximum depth reached in basins:** `{z['lamina_max_mm']:.1f} mm`\n"
            f"- **Margin vs. conventional tillage:** `{inf['diferencia_vs_laboreo_mm']:+.1f} mm`"
        )

    st.markdown("---")
    c_pa_t, c_pa_dl = st.columns([2.6, 1.1])
    c_pa_t.markdown("#### 🛠️ Prioritized Agronomic Action Plan")
    df_plan_csv = pd.DataFrame(inf["recomendaciones"]).rename(columns={
        "prioridad": "Priority", "categoria": "Category",
        "accion": "Recommended action", "justificacion": "Technical justification",
    })
    c_pa_dl.download_button(
        "⬇️ Export Action Plan (.CSV)",
        data=df_plan_csv.to_csv(index=False).encode("utf-8-sig"),
        file_name="reporte_agronomico_plan_accion.csv",
        mime="text/csv",
        use_container_width=True,
        key="btn_dl_plan_agro_csv",
    )

    icono = {"High": "🔴", "Medium": "🟠", "Low": "🟢"}
    for it in inf["recomendaciones"]:
        st.markdown(
            f"<div style='background:#111c2e;border:1px solid #1f3350;border-radius:8px;padding:10px 14px;margin-bottom:8px'>"
            f"{icono.get(it['prioridad'], '•')} <b>{it['categoria']} — Prioridad {it['prioridad']}:</b> {it['accion']}<br>"
            f"<span style='color:#8da6c2;font-size:12.5px'>↳ <i>Rationale:</i> {it['justificacion']}</span></div>",
            unsafe_allow_html=True,
        )
    st.caption(f"⚠️ {inf['nota']}")


# ── 5. 2D Map ───────────────────────────────────────────────────────────────
def render_tab_mapa():
    st.subheader("🗺️ 2D thematic map, subwatersheds by magnitude and hierarchical drainage network")
    r = st.session_state.get("resultado")
    if not r:
        st.info("Run the model from the sidebar.")
        return
    cuenca = st.session_state.get("cuenca")
    red_dren = st.session_state.get("red_drenaje") or r.get("red_drenaje")
    secuencia = r.get("timelapse", [])
    lista_capas = list(CAPAS)

    c_modo, c_tl, c_s2, c_op = st.columns([1.8, 1.15, 1.35, 0.9])
    modo_comp = c_modo.radio(
        "Display mode",
        ["🗺️ Single map", "🔀 Compare 2 maps + ✏️ Draw & Measure"],
        index=1,
        horizontal=True,
        key="mapa2d_modo_vis",
        help="Compare two thematic layers side-by-side with synchronized interactive drawing, EPSG:5070 measurement and rasterio extraction, or view a single map.",
    )
    es_comparacion = modo_comp.startswith("🔀")
    modo_tl = c_tl.checkbox(
        "⏱️ Use Timelapse step",
        value=False,
        help="If enabled, the map shows the spatial evolution of the water depth or moisture at the chosen time step.",
    )
    usar_s2_2d = c_s2.checkbox(
        "🛰️ Sentinel-2 Base (event date)",
        value=False,
        help="Overlays as base image the cloud-free Sentinel-2 capture of the date closest to the event (same as in the 3D Model).",
    )
    op = c_op.slider("Opacity", 0.2, 1.0, 0.8, 0.05, help="Transparency of the raster layer over the satellite image.")

    if not es_comparacion:
        capa = st.selectbox(
            "Raster thematic variable",
            lista_capas,
            index=0,
            key="mapa2d_capa_unica",
            help="Select the spatial layer to display over the satellite/dark map.",
        )
        capa_der = None
    else:
        idx_def_izq = lista_capas.index("⛰️ Slope (%)") if "⛰️ Slope (%)" in lista_capas else 0
        idx_def_der = lista_capas.index("💧 Accumulated water depth (mm)") if "💧 Accumulated water depth (mm)" in lista_capas else min(2, len(lista_capas) - 1)
        col_m1, col_m2 = st.columns(2)
        capa = col_m1.selectbox(
            "Thematic variable 1 (Left — Main / Drawing map)",
            lista_capas,
            index=idx_def_izq,
            key="mapa2d_capa_izq",
            help="Primary thematic variable where interactive drawing, editing and deletion take place (e.g. Slope %).",
        )
        capa_der = col_m2.selectbox(
            "Thematic variable 2 (Right — Synchronized map)",
            lista_capas,
            index=idx_def_der,
            key="mapa2d_capa_der",
            help="Secondary thematic variable that automatically mirrors all drawn geometries and styles (e.g. Accumulated depth or Runoff).",
        )

    s2_rgb_2d, s2_fecha_2d = None, None
    malla_2d = st.session_state.get("grid", {}).get("malla")
    if usar_s2_2d and malla_2d is not None:
        f_ev_2d = pd.to_datetime(r["fecha_evento"]).strftime("%Y-%m-%d") if r.get("fecha_evento") is not None else None
        try:
            with st.spinner("Loading Sentinel-2 image of the available date…"):
                s2_rgb_2d, s2_fecha_2d, nub_2d, dt_2d, fte_2d = obtener_textura_s2_evento(malla_2d, f_ev_2d)
            st.caption(f"🛰️ **Active Sentinel-2 image on 2D map:** Capture of **`{s2_fecha_2d}`** (±{dt_2d} d · cloud cover {nub_2d:.1f}% · {fte_2d}).")
        except Exception as e_s2m:  # noqa: BLE001
            st.warning(f"Could not load the Sentinel-2 capture ({e_s2m}).")

    # Controls for styling subwatersheds by magnitude (mean or maximum) and overlaying the HydroSHEDS drainage network
    c_sub1, c_sub2, c_sub3, c_sub4, c_sub5 = st.columns([1.5, 1.1, 1.4, 1.1, 1.1])
    metricas_opciones = {
        "Depth / Ponding (mm)": "lamina",
        "Surface runoff (mm)": "escorrentia",
        "Cumulative infiltration (mm)": "infiltracion",
        "Net retained balance (mm)": "balance",
        "Soil moisture (% AWC)": "humedad",
    }
    nom_met_sub = c_sub1.selectbox(
        "Subwatershed metric (color and border)",
        list(metricas_opciones.keys()),
        disabled=cuenca is None,
        help="Variable derived from ejecutar_pipeline(...) that governs the color and border width of each subwatershed.",
    )
    est_sub = c_sub2.radio(
        "Subwatershed statistic",
        ["Mean", "Maximum"],
        horizontal=True,
        disabled=cuenca is None,
        help="Choose between the mean value or the maximum value within each HUC12/HUC10/Local subwatershed.",
    )
    criterios_red = {
        "Combined (Hierarchy + Discharge + Accum.)": "grosor_px",
        "Hierarchy / Order (RIV_ORD / Strahler)": "grosor_jerarquia_px",
        "Mean discharge (DIS_AV_CMS m³/s)": "grosor_descarga_px",
        "Accumulation / Area (UPLAND_SKM km²)": "grosor_acumulacion_px",
    }
    crit_red_etq = c_sub3.selectbox(
        "Channel width (HydroSHEDS/NHD)",
        list(criterios_red.keys()),
        help="Defines which HydroSHEDS/NHD attribute governs the variable width of the drainage lines.",
    )
    criterio_grosor_red = criterios_red[crit_red_etq]
    mostrar_red_2d = c_sub4.checkbox(
        "🏞️ Drainage network",
        value=True,
        help="Shows the channels (WWF/HydroSHEDS/v1/FreeFlowingRivers / NHD_FLOWLINE / DEM D8) with variable width.",
    )
    recortar_aoi = True
    if cuenca is not None:
        recortar_aoi = c_sub5.checkbox(
            "Clip to AOI only",
            value=False,
            key="mapa2d_recortar_aoi",
            help="Uncheck to view the raster over the entire modeled subwatershed.",
        )

    campo_met_sub = None
    etq_met_sub = None
    if cuenca is not None:
        base_m = metricas_opciones[nom_met_sub]
        suf_m = "mean_pct" if (base_m == "humedad" and est_sub == "Mean") else (
            "max_pct" if base_m == "humedad" else ("mean_mm" if est_sub == "Mean" else "max_mm")
        )
        campo_met_sub = f"{base_m}_{suf_m}"
        etq_met_sub = f"{nom_met_sub} ({est_sub})"

    def _extraer_arr_timelapse(nombre_c, paso_d):
        clave_c = CAPAS[nombre_c][0]
        if clave_c == "lamina":
            return paso_d["lamina"]
        if clave_c == "categoria":
            from .hydro_model import clases_encharcamiento
            return clases_encharcamiento(paso_d["lamina"], r["umbral"])
        if clave_c == "humedad1_pct":
            return paso_d["humedad_pct"]
        return None

    arr_override = None
    arr_override_der = None
    sub_tl_izq = None
    sub_tl_der = None
    sufijo_key = f"est_{campo_met_sub}_{mostrar_red_2d}_{criterio_grosor_red}"
    if modo_tl and secuencia:
        if not es_comparacion:
            paso_m = st.slider(
                "Time step to display on the 2D map",
                min_value=1, max_value=len(secuencia),
                value=int(st.session_state.get("tl_paso_activo", 4)),
                key="tl_slider_mapa2d",
                help="Explore spatially how ponding grows and dissipates step by step.",
            )
            paso_info = secuencia[paso_m - 1]
            st.info(
                f"⏱️ **{paso_info['etiqueta']}** ({paso_info['fecha_txt']}) — "
                f"Mean depth: **{paso_info['lamina_media_mm']:.1f} mm** · "
                f"Ponded area: **{paso_info['area_enc_ha']:.2f} ha** · "
                f"Soil moisture: **{paso_info['humedad_media_pct']:.1f}% AWC**"
            )
            arr_override = _extraer_arr_timelapse(capa, paso_info)
            sufijo_key = f"tl_{paso_m}_{campo_met_sub}_{mostrar_red_2d}_{criterio_grosor_red}"
        else:
            ct1, ct2 = st.columns(2)
            paso_m1 = ct1.slider(
                "Time step Map 1 (Left)",
                min_value=1, max_value=len(secuencia),
                value=int(st.session_state.get("tl_paso_activo", 4)),
                key="tl_slider_mapa2d_izq",
            )
            paso_m2 = ct2.slider(
                "Time step Map 2 (Right)",
                min_value=1, max_value=len(secuencia),
                value=min(len(secuencia), int(st.session_state.get("tl_paso_activo", 4)) + 2),
                key="tl_slider_mapa2d_der",
            )
            p_info1 = secuencia[paso_m1 - 1]
            p_info2 = secuencia[paso_m2 - 1]
            ct1.caption(
                f"⏱️ **{p_info1['etiqueta']}** ({p_info1['fecha_txt']}) · "
                f"Depth: **{p_info1['lamina_media_mm']:.1f} mm** · Moisture: **{p_info1['humedad_media_pct']:.1f}%**"
            )
            ct2.caption(
                f"⏱️ **{p_info2['etiqueta']}** ({p_info2['fecha_txt']}) · "
                f"Depth: **{p_info2['lamina_media_mm']:.1f} mm** · Moisture: **{p_info2['humedad_media_pct']:.1f}%**"
            )
            arr_override = _extraer_arr_timelapse(capa, p_info1)
            arr_override_der = _extraer_arr_timelapse(capa_der, p_info2)
            sub_tl_izq = p_info1["etiqueta"]
            sub_tl_der = p_info2["etiqueta"]
            sufijo_key = f"tl_{paso_m1}_{paso_m2}_{campo_met_sub}_{mostrar_red_2d}_{criterio_grosor_red}"

    if not es_comparacion:
        mp = mapa_resultado(
            r, capa, op, st.session_state["aoi"]["geom"], r["umbral"],
            cuenca_geom=cuenca["geom"] if cuenca else None,
            cuenca_meta=cuenca,
            recortar_aoi=recortar_aoi,
            arr_override=arr_override,
            campo_metrica_sub=campo_met_sub,
            etiqueta_metrica_sub=etq_met_sub,
            red_drenaje=red_dren if mostrar_red_2d else None,
            criterio_grosor_red=criterio_grosor_red,
            s2_rgb=s2_rgb_2d,
            s2_fecha=s2_fecha_2d,
        )
        st_folium(mp, height=560, use_container_width=True, returned_objects=[], key=f"mapa_res_{capa}_{recortar_aoi}_{usar_s2_2d}_{sufijo_key}")
    else:
        _render_comparacion_y_medicion_2d(
            r=r,
            capa_izq=capa,
            capa_der=capa_der,
            op=op,
            cuenca=cuenca,
            recortar_aoi=recortar_aoi,
            arr_override_izq=arr_override,
            arr_override_der=arr_override_der,
            campo_metrica_sub=campo_met_sub,
            etq_met_sub=etq_met_sub,
            red_dren=red_dren if mostrar_red_2d else None,
            criterio_grosor_red=criterio_grosor_red,
            s2_rgb_2d=s2_rgb_2d,
            s2_fecha_2d=s2_fecha_2d,
            usar_s2_2d=usar_s2_2d,
            sub_tl_izq=sub_tl_izq,
            sub_tl_der=sub_tl_der,
            sufijo_key=sufijo_key,
        )

    if cuenca and cuenca.get("subcuencas") and campo_met_sub:
        with st.expander(f"📊 Hydrological metrics per subwatershed — Active: {etq_met_sub}", expanded=True):
            df_sm = pd.DataFrame(cuenca["subcuencas"])
            cols_sm = [c for c in (
                "huc", "nombre", "area_ha", campo_met_sub,
                "lamina_mean_mm", "lamina_max_mm", "escorrentia_mean_mm", "escorrentia_max_mm",
                "balance_mean_mm", "area_enc_ha", "pct_enc",
            ) if c in df_sm.columns]
            cols_unicas = list(dict.fromkeys(cols_sm))
            st.dataframe(df_sm[cols_unicas], use_container_width=True, hide_index=True)

    if red_dren and mostrar_red_2d:
        st.caption(
            f"🏞️ **Overlaid drainage network:** `{red_dren.get('fuente', 'NHD')}` · "
            f"**{red_dren.get('n_tramos', 0)} reaches** ({red_dren.get('longitud_total_km', 0)} km) with width scaled by hierarchy/accumulation."
        )

    cat = r["arrays"]["categoria"][r["mascara"]]
    ha = r["res_m"] ** 2 / 1e4
    _cols_tarjetas([(n, f"{(cat == k).sum() * ha:.2f}", "ha", f"{100 * (cat == k).mean():.1f}% del dominio evaluado", t)
                    for k, n, t in ((1, "Light ponding", ""), (2, "Moderate", "agua"), (3, "Severe", "alerta"))])


def _render_comparacion_y_medicion_2d(
    r,
    capa_izq,
    capa_der,
    op,
    cuenca,
    recortar_aoi,
    arr_override_izq,
    arr_override_der,
    campo_met_sub,
    etq_met_sub,
    red_dren,
    criterio_grosor_red,
    s2_rgb_2d,
    s2_fecha_2d,
    usar_s2_2d,
    sub_tl_izq,
    sub_tl_der,
    sufijo_key,
):
    """
    Renders the synchronized 2D comparison workspace with `folium.plugins.Draw` + `MeasureControl`,
    real-time cross-map geometry synchronization, EPSG:5070 distance/area measurement,
    rasterio profile/zonal sampling, agronomic/hydrological inferences, and CSV/GeoJSON export.
    """
    init_draw_session_state()
    aoi_geom = st.session_state["aoi"]["geom"]
    cuenca_geom = cuenca["geom"] if cuenca else None

    st.markdown(
        "<div style='background:rgba(0,245,212,.08);border:1px solid #1f3d63;border-left:4px solid #00f5d4;"
        "border-radius:8px;padding:8px 14px;margin:4px 0 10px 0;font-size:13px;color:#dce6f2'>"
        "📐 <b>Synchronized 2D Drawing & Hydrological Measurement Studio:</b> Draw, edit or delete lines, "
        "polygons/rectangles or markers on <b>Map 1 (Left)</b> using the top-left toolbar — every geometry "
        "persists in session and mirrors automatically onto <b>Map 2 (Right)</b> with identical style, "
        "computing <b>EPSG:5070</b> lengths/areas, <b>rasterio</b> profiles/zonal statistics and agronomic inferences."
        "</div>",
        unsafe_allow_html=True,
    )

    tb1, tb2, tb3, tb4, tb5 = st.columns([2.0, 0.75, 1.05, 0.85, 0.85])
    submodo_comp = tb1.radio(
        "2D comparison engine",
        ["✏️ Synchronized Draw & Measure (2 Maps)", "🔗 Classic Linked DualMap (Pan/Zoom only)"],
        horizontal=True,
        key="wm_dm_submodo_comp",
        help="Use 'Synchronized Draw & Measure' for full interactive drawing, editing, measurement and cross-map geometry sync.",
    )
    color_trazo = tb2.color_picker(
        "Stroke color",
        value=str(st.session_state.get("wm_draw_default_color", "#00f5d4")),
        key="wm_dm_color_picker",
        help="Active color applied to newly drawn lines, polygons and markers.",
    )
    st.session_state["wm_draw_default_color"] = color_trazo

    grosor_trazo = int(tb3.slider(
        "Line width (px)",
        min_value=1,
        max_value=10,
        value=int(st.session_state.get("wm_draw_default_weight", 4)),
        step=1,
        key="wm_dm_grosor_slider",
        help="Stroke thickness (px) applied to newly drawn lines and polygons.",
    ))
    st.session_state["wm_draw_default_weight"] = grosor_trazo

    n_actuales = len(st.session_state.get("wm_draw_items", []))
    with tb4:
        st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
        if st.button(
            "↩️ Undo last",
            use_container_width=True,
            disabled=(n_actuales == 0),
            key="wm_dm_btn_undo",
            help="Removes the last drawn geometry from both maps.",
        ):
            if deshacer_ultimo_trazo():
                st.rerun()
    with tb5:
        st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
        if st.button(
            "🗑️ Clear all",
            use_container_width=True,
            disabled=(n_actuales == 0),
            key="wm_dm_btn_clear",
            help="Deletes all drawn geometries and clears the measurement tables.",
        ):
            reset_draw_session_state()
            st.rerun()

    if submodo_comp.startswith("🔗"):
        mp_comp = mapa_comparativo_2d(
            r, capa_izq, capa_der, op, aoi_geom, r["umbral"],
            cuenca_geom=cuenca_geom,
            cuenca_meta=cuenca,
            recortar_aoi=recortar_aoi,
            arr_override_izq=arr_override_izq,
            arr_override_der=arr_override_der,
            campo_metrica_sub=campo_met_sub,
            etiqueta_metrica_sub=etq_met_sub,
            red_drenaje=red_dren,
            criterio_grosor_red=criterio_grosor_red,
            s2_rgb=s2_rgb_2d,
            s2_fecha=s2_fecha_2d,
            subtitulo_izq=sub_tl_izq,
            subtitulo_der=sub_tl_der,
        )
        st_folium(
            mp_comp, height=560, use_container_width=True, returned_objects=[],
            key=f"mapa_comp_{capa_izq}_{capa_der}_{recortar_aoi}_{usar_s2_2d}_{sufijo_key}",
        )
        return

    seed_rev = int(st.session_state.get("wm_draw_seed_rev", 0))
    firma_base_izq = (
        f"{st.session_state['aoi']['id']}_{capa_izq}_{op:.2f}_{recortar_aoi}_{usar_s2_2d}_"
        f"{sufijo_key}_{color_trazo}_{grosor_trazo}_r{seed_rev}"
    )
    sincronizar_semilla_si_cambia_mapa(firma_base_izq)

    etq_i = f"Map 1 (Draw/Edit) · {sub_tl_izq}" if sub_tl_izq else "Map 1 · Draw & Edit"
    etq_d = f"Map 2 (Synced) · {sub_tl_der}" if sub_tl_der else "Map 2 · Synced Mirror"

    col_map_izq, col_map_der = st.columns(2)

    with col_map_izq:
        st.caption(f"✏️ **Primary Map (Draw / Edit / Delete):** `{capa_izq}`")
        m_izq = construir_mapa_2d_panel(
            res=r,
            nombre_capa=capa_izq,
            opacidad=op,
            aoi_geom=aoi_geom,
            umbral=r["umbral"],
            cuenca_geom=cuenca_geom,
            cuenca_meta=cuenca,
            recortar_aoi=recortar_aoi,
            arr_override=arr_override_izq,
            campo_metrica_sub=campo_met_sub,
            etiqueta_metrica_sub=etq_met_sub,
            red_drenaje=red_dren,
            criterio_grosor_red=criterio_grosor_red,
            s2_rgb=s2_rgb_2d,
            s2_fecha=s2_fecha_2d,
            etiqueta_panel=etq_i,
            habilitar_dibujo=True,
            items_semilla=st.session_state.get("wm_draw_seed", []),
            color_dibujo=color_trazo,
            grosor_dibujo=grosor_trazo,
            habilitar_medicion=True,
            agregar_layer_control=True,
        )
        out_izq = st_folium(
            m_izq,
            height=535,
            use_container_width=True,
            returned_objects=["all_drawings", "last_active_drawing"],
            key=f"wm_dm_map1_{firma_base_izq}",
        )

    reconciliar_dibujos_folium(
        out_izq.get("all_drawings") if isinstance(out_izq, dict) else None,
        default_color=color_trazo,
        default_weight=grosor_trazo,
    )
    items_activos = list(st.session_state.get("wm_draw_items", []))
    metricas_dib, perfiles_dib = calcular_metricas_dibujos(items_activos, r, st.session_state.get("grid"))
    met_por_uid = {m["uid"]: m for m in metricas_dib}

    with col_map_der:
        st.caption(f"🔄 **Synchronized Mirror Map ({len(items_activos)} active shape(s)):** `{capa_der}`")
        m_der = construir_mapa_2d_panel(
            res=r,
            nombre_capa=capa_der,
            opacidad=op,
            aoi_geom=aoi_geom,
            umbral=r["umbral"],
            cuenca_geom=cuenca_geom,
            cuenca_meta=cuenca,
            recortar_aoi=recortar_aoi,
            arr_override=arr_override_der,
            campo_metrica_sub=campo_met_sub,
            etiqueta_metrica_sub=etq_met_sub,
            red_drenaje=red_dren,
            criterio_grosor_red=criterio_grosor_red,
            s2_rgb=s2_rgb_2d,
            s2_fecha=s2_fecha_2d,
            etiqueta_panel=etq_d,
            habilitar_dibujo=False,
            habilitar_medicion=True,
            agregar_layer_control=False,
        )
        fg_sync_der = construir_feature_group_sincronizado(items_activos, met_por_uid)
        lc_der = folium.LayerControl(position="bottomright", collapsed=True)
        firma_base_der = f"{st.session_state['aoi']['id']}_{capa_der}_{op:.2f}_{recortar_aoi}_{usar_s2_2d}_{sufijo_key}"
        st_folium(
            m_der,
            height=535,
            use_container_width=True,
            feature_group_to_add=fg_sync_der,
            layer_control=lc_der,
            returned_objects=[],
            key=f"wm_dm_map2_{firma_base_der}",
        )

    if not items_activos:
        st.info(
            "👆 **No geometries drawn yet.** Use the drawing toolbar on **Map 1 (top-left)** to draw:\n"
            "- **Polyline (`Línea 1`, `Línea 2`, …):** extracts EPSG:5070 length (m), longitudinal DEM profile, ΔZ drop, slope (%) and runoff/depth (mm).\n"
            "- **Polygon / Rectangle (`Zona 1`, `Zona 2`, …):** computes EPSG:5070 area (ha), zonal statistics and estimated runoff / ponded volumes (m³).\n"
            "- **Marker (`Punto 1`, …):** extracts exact WGS84 coordinates and local raster values.\n"
            "*(Tip: You can also use the top-right ruler icon on either map for quick interactive distance/area checks.)*"
        )
        return

    n_pts = sum(1 for m in metricas_dib if m["geom_type"] == "Point")
    n_lns = sum(1 for m in metricas_dib if m["geom_type"] == "LineString")
    n_pols = sum(1 for m in metricas_dib if m["geom_type"] == "Polygon")
    long_lineas_m = sum(m["length_m"] for m in metricas_dib if m["geom_type"] == "LineString" and np.isfinite(m["length_m"]))
    area_zonas_ha = sum(m["area_ha"] for m in metricas_dib if m["geom_type"] == "Polygon" and np.isfinite(m["area_ha"]))
    vol_esc_tot = sum(m["vol_escorrentia_m3"] for m in metricas_dib if m["geom_type"] == "Polygon" and np.isfinite(m["vol_escorrentia_m3"]))
    vol_lam_tot = sum(m["vol_lamina_m3"] for m in metricas_dib if m["geom_type"] == "Polygon" and np.isfinite(m["vol_lamina_m3"]))

    _cols_tarjetas([
        ("Synced geometries", f"{len(items_activos)}", "", f"{n_lns} line(s) · {n_pols} zone(s) · {n_pts} point(s)", ""),
        ("Transect length (EPSG:5070)", f"{long_lineas_m:,.1f}", "m", f"{long_lineas_m / 1000.0:.2f} km across drawn lines", "suelo"),
        ("Delineated area (EPSG:5070)", f"{area_zonas_ha:,.2f}", "ha", "Conus Albers Equal Area", "agua"),
        ("Est. zone runoff / ponded vol.", f"{vol_esc_tot:,.0f}", "m³", f"Ponded surface vol.: {vol_lam_tot:,.0f} m³", "alerta"),
    ])

    with st.expander("🎨 Customize Labels, Colors, Line Widths & Manage Drawn Geometries", expanded=True):
        st.caption(
            "Edit any **Label** (e.g. `Línea 1`, `Zona 1`, `Grass Waterway`), **Color (`#RRGGBB`)** or **Width (1–12 px)**, "
            "or check **Delete** to remove individual shapes — changes synchronize automatically across both maps."
        )
        df_gestor_in = pd.DataFrame([
            {
                "uid": it["uid"],
                "Label": str(it["label"]),
                "Type": str(it["geom_type"]),
                "Color (#HEX)": str(it["color"]),
                "Width (px)": int(it["weight"]),
                "Delete": False,
            }
            for it in items_activos
        ])
        df_gestor_out = st.data_editor(
            df_gestor_in,
            hide_index=True,
            use_container_width=True,
            disabled=["uid", "Type"],
            column_config={
                "uid": None,
                "Label": st.column_config.TextColumn("Label / Name", max_chars=60, required=True),
                "Type": st.column_config.TextColumn("Geometry"),
                "Color (#HEX)": st.column_config.TextColumn("Color (#HEX)", max_chars=7, help="Hex color such as #00f5d4, #ffbe0b or #ff595e"),
                "Width (px)": st.column_config.NumberColumn("Line Width (px)", min_value=1, max_value=12, step=1),
                "Delete": st.column_config.CheckboxColumn("🗑️ Delete"),
            },
            key=f"wm_dm_editor_items_{len(items_activos)}_{seed_rev}",
        )

        hubo_edicion_tabla = False
        nuevos_items_gestor = []
        pat_hex = re.compile(r"^#[0-9a-fA-F]{6}$")
        for row_orig, (_, row_ed) in zip(items_activos, df_gestor_out.iterrows()):
            if bool(row_ed["Delete"]):
                hubo_edicion_tabla = True
                continue
            etq_nueva = str(row_ed["Label"]).strip() or row_orig["label"]
            col_cand = str(row_ed["Color (#HEX)"]).strip()
            col_nuevo = col_cand if pat_hex.match(col_cand) else row_orig["color"]
            w_nuevo = int(np.clip(int(row_ed["Width (px)"] or row_orig["weight"]), 1, 12))
            if (etq_nueva != row_orig["label"]) or (col_nuevo.lower() != row_orig["color"].lower()) or (w_nuevo != int(row_orig["weight"])):
                hubo_edicion_tabla = True
            copia_it = copy.deepcopy(row_orig)
            copia_it["label"] = etq_nueva
            copia_it["color"] = col_nuevo
            copia_it["weight"] = w_nuevo
            nuevos_items_gestor.append(copia_it)

        if hubo_edicion_tabla:
            st.session_state["wm_draw_items"] = nuevos_items_gestor
            st.session_state["wm_draw_seed"] = copy.deepcopy(nuevos_items_gestor)
            st.session_state["wm_draw_seed_rev"] = seed_rev + 1
            st.rerun()

    lineas_con_perfil = [m for m in metricas_dib if m["geom_type"] == "LineString" and m["uid"] in perfiles_dib]
    if lineas_con_perfil:
        with st.expander("📈 Longitudinal Transect Profile (Elevation, Slope %, Runoff & Water Depth)", expanded=True):
            c_lp1, c_lp2 = st.columns([2.4, 1.1])

            def _fmt_linea_sel(x):
                dz_s = f"ΔZ = {x['delta_z_m']:+.2f} m" if np.isfinite(x["delta_z_m"]) else "ΔZ = —"
                sl_s = f"Mean slope {x['slope_mean_pct']:.2f}%" if np.isfinite(x["slope_mean_pct"]) else "outside raster"
                return f"{x['label']} — {x['length_m']:,.1f} m ({dz_s} · {sl_s})"

            lin_sel = c_lp1.selectbox(
                "Select drawn line to inspect longitudinal profile",
                lineas_con_perfil,
                format_func=_fmt_linea_sel,
                key="wm_dm_sel_linea_perfil",
            )
            df_p_sel = perfiles_dib[lin_sel["uid"]]
            with c_lp2:
                st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
                st.download_button(
                    f"⬇️ Download Profile '{lin_sel['label']}' (.CSV)",
                    data=df_p_sel.round(3).to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"transect_profile_{lin_sel['label'].replace(' ', '_')}.csv",
                    mime="text/csv",
                    use_container_width=True,
                    key="wm_dm_dl_perfil_csv",
                )
            fig_prof = figura_perfil_linea(df_p_sel, lin_sel)
            plots.aplicar_guia_y_zoom(fig_prof)
            st.plotly_chart(fig_prof, use_container_width=True, config=plots.CONFIG_PLOTLY_2D, key="wm_dm_plt_perfil_linea")

    st.markdown("#### 🌾 Extracted Spatial Metrics (`EPSG:5070` + `rasterio`) & Technical Hydrological Inferences")
    df_tabla_met = construir_dataframe_metricas(metricas_dib)
    st.dataframe(df_tabla_met, use_container_width=True, hide_index=True)

    for m in metricas_dib:
        borde_c = "#ff595e" if m["severidad"].startswith("🔴") else ("#ffbe0b" if m["severidad"].startswith("🟠") else "#2fd4a7")
        resumen_dim = (
            f"L = {m['length_m']:,.1f} m · ΔZ = {m['delta_z_m']:+.2f} m"
            if m["geom_type"] == "LineString" and np.isfinite(m["delta_z_m"])
            else (
                f"Area = {m['area_ha']:,.2f} ha · Runoff vol. ≈ {m['vol_escorrentia_m3']:,.0f} m³"
                if m["geom_type"] == "Polygon" and np.isfinite(m["vol_escorrentia_m3"])
                else m["coords_txt"]
            )
        )
        st.markdown(
            f"<div style='background:#111c2e;border:1px solid #1f3350;border-left:4px solid {borde_c};"
            f"border-radius:8px;padding:9px 14px;margin-bottom:7px;font-size:13px;color:#dce6f2'>"
            f"<b>{m['label']}</b> <span style='color:#8da6c2'>({m['tipo_es']} · {resumen_dim})</span> — "
            f"<b>{m['severidad']} · {m['proceso_hidrologico']}:</b><br>"
            f"<span style='color:#cbd5e1'>{m['inferencia_tecnica']}</span></div>",
            unsafe_allow_html=True,
        )

    c_ex1, c_ex2 = st.columns(2)
    c_ex1.download_button(
        "⬇️ Export Metrics & Technical Inferences (.CSV)",
        data=df_tabla_met.to_csv(index=False).encode("utf-8-sig"),
        file_name="water_model_2d_measurements_inferences.csv",
        mime="text/csv",
        use_container_width=True,
        key="wm_dm_dl_metricas_csv",
    )
    c_ex2.download_button(
        "⬇️ Export Drawn Geometries + Metrics (.GeoJSON)",
        data=exportar_dibujos_geojson_bytes(items_activos, metricas_dib),
        file_name="water_model_2d_geometries_metrics.geojson",
        mime="application/geo+json",
        use_container_width=True,
        key="wm_dm_dl_geometrias_geojson",
    )


# ── 6. Modelo 3D ─────────────────────────────────────────────────────────────
def _puente_js_camara_3d():
    """
    Injects a lightweight JavaScript bridge that reads the 3D camera (`getCamera()`:
    eye, center, up) in real time while the user rotates, pans or zooms with the mouse on the Plotly 3D chart.
    When the generate GIF button is pressed (or 'Freeze current 3D view and Generate GIF'), it freezes that exact
    mouse orientation, sends it to Streamlit and triggers GIF generation from that position.
    """
    import streamlit.components.v1 as components

    html_code = """
    <div id="bar_cam3d" style="font-family:'Segoe UI',sans-serif;background:#111c2e;border:1px solid #1f3350;
         border-left:4px solid #00f5d4;border-radius:9px;padding:10px 14px;display:flex;flex-wrap:wrap;
         align-items:center;justify-content:space-between;gap:10px;color:#dce6f2;box-sizing:border-box;">
      <div style="font-size:12.5px;line-height:1.4;">
        <span style="color:#00f5d4;font-weight:700;">🎥 Live 3D orientation (move the 3D model above with the mouse):</span>
        <span id="lbl_cam3d" style="color:#e8f1fb;margin-left:6px;font-family:monospace;font-size:12.5px;">
          Azimuth: 45°  |  Tilt: 27°  |  Zoom/Dist.: 2.05
        </span>
      </div>
      <button id="btn_freeze_gif" style="background:linear-gradient(135deg,#00b4d8,#0077b6);color:#ffffff;
              border:none;border-radius:7px;padding:8px 16px;font-weight:700;font-size:12.5px;cursor:pointer;
              box-shadow:0 2px 6px rgba(0,180,216,0.35);white-space:nowrap;">
        📸 Freeze this 3D mouse view and Generate GIF
      </button>
    </div>
    <script>
    (function() {
      const pdoc = window.parent.document;
      let lastCam = {azim: 45, elev: 27, dist: 2.05, eye: {x: 1.35, y: 1.35, z: 0.85}, center: {x: 0, y: 0, z: 0}};

      function ocultarInputPuente() {
        const inp = pdoc.querySelector('input[aria-label="cam3d_bridge_input"]');
        if (inp) {
          let box = inp.closest('div[data-testid="stTextInput"]');
          if (box) {
            box.style.position = 'fixed';
            box.style.left = '-9999px';
            box.style.width = '1px';
            box.style.height = '1px';
            box.style.opacity = '0';
            box.style.pointerEvents = 'none';
          }
        }
      }

      function leerCamaraPlotly() {
        ocultarInputPuente();
        const plots = pdoc.querySelectorAll('.js-plotly-plot');
        let gd = null;
        for (let i = 0; i < plots.length; i++) {
          if (plots[i]._fullLayout && plots[i]._fullLayout.scene && plots[i]._fullLayout.scene._scene) {
            gd = plots[i];
            break;
          }
        }
        if (!gd) return null;
        try {
          const cam = gd._fullLayout.scene._scene.getCamera();
          if (!cam || !cam.eye) return null;
          const cx = (cam.center && cam.center.x) || 0;
          const cy = (cam.center && cam.center.y) || 0;
          const cz = (cam.center && cam.center.z) || 0;
          const vx = cam.eye.x - cx;
          const vy = cam.eye.y - cy;
          const vz = cam.eye.z - cz;
          const dist = Math.max(Math.hypot(vx, vy, vz), 0.35);
          const elev = Math.round(Math.max(5, Math.min(88, Math.atan2(vz, Math.hypot(vx, vy)) * 180 / Math.PI)));
          const azim = Math.round(((Math.atan2(vy, vx) * 180 / Math.PI) + 360) % 360);
          lastCam = {
            azim: azim,
            elev: elev,
            dist: Number(dist.toFixed(2)),
            eye: {x: Number(cam.eye.x.toFixed(4)), y: Number(cam.eye.y.toFixed(4)), z: Number(cam.eye.z.toFixed(4))},
            center: {x: Number(cx.toFixed(4)), y: Number(cy.toFixed(4)), z: Number(cz.toFixed(4))}
          };
          const lbl = document.getElementById('lbl_cam3d');
          if (lbl) {
            lbl.textContent = 'Azimuth: ' + azim + '°  |  Tilt: ' + elev + '°  |  Zoom/Dist.: ' + dist.toFixed(2);
          }
          return lastCam;
        } catch (e) {
          return null;
        }
      }

      function enviarCamaraAStreamlit(autoGen) {
        leerCamaraPlotly();
        const inp = pdoc.querySelector('input[aria-label="cam3d_bridge_input"]');
        if (!inp) return;
        const payload = JSON.stringify({
          azim: lastCam.azim,
          elev: lastCam.elev,
          dist: lastCam.dist,
          eye: lastCam.eye,
          center: lastCam.center,
          auto_gen: Boolean(autoGen),
          ts: Date.now()
        });
        const nativeSetter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, 'value').set;
        nativeSetter.call(inp, payload);
        inp.dispatchEvent(new Event('input', {bubbles: true}));
        inp.dispatchEvent(new Event('change', {bubbles: true}));
        inp.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true}));
      }

      const btn = document.getElementById('btn_freeze_gif');
      if (btn) {
        btn.addEventListener('click', function() {
          btn.textContent = '⏳ Freezing orientation and generating 3D GIF...';
          enviarCamaraAStreamlit(true);
        });
      }

      setInterval(leerCamaraPlotly, 250);
      setTimeout(leerCamaraPlotly, 100);
    })();
    </script>
    """
    components.html(html_code, height=64, scrolling=False)


def render_tab_3d():
    import json as _json

    st.subheader("🧊 3D Model: relief + water depth + drainage network and temporal evolution")
    r = st.session_state.get("resultado")
    if not r:
        st.info("Run the model from the sidebar.")
        return
    red_dren = st.session_state.get("red_drenaje") or r.get("red_drenaje")

    # Process frozen orientation from the mouse of the 3D viewer if sent by the JS bridge
    if "cam3d_state" not in st.session_state:
        st.session_state["cam3d_state"] = dict(
            azim=45.0, elev=27.0, dist=2.05,
            eye=dict(x=1.35, y=1.35, z=0.85),
            center=dict(x=0.0, y=0.0, z=0.0),
            last_ts=0,
        )
    disparar_gif_auto = False
    bridge_raw = st.text_input("cam3d_bridge_input", value="", key="cam3d_bridge_widget", label_visibility="collapsed")
    if bridge_raw and bridge_raw.strip().startswith("{"):
        try:
            datos_cam = _json.loads(bridge_raw)
            ts_nuevo = int(datos_cam.get("ts", 0))
            if ts_nuevo != st.session_state["cam3d_state"].get("last_ts", 0):
                st.session_state["cam3d_state"] = dict(
                    azim=float(datos_cam.get("azim", 45.0)),
                    elev=float(datos_cam.get("elev", 27.0)),
                    dist=float(datos_cam.get("dist", 2.05)),
                    eye=datos_cam.get("eye"),
                    center=datos_cam.get("center"),
                    last_ts=ts_nuevo,
                )
                if datos_cam.get("auto_gen"):
                    disparar_gif_auto = True
        except Exception:
            pass

    cam_st = st.session_state["cam3d_state"]
    cam_azim = float(cam_st["azim"])
    cam_elev = float(cam_st["elev"])
    cam_dist = float(cam_st["dist"])
    cam_eye = cam_st.get("eye")
    cam_center = cam_st.get("center")

    # ── Main controls for exaggeration and layers in the upper 3D Model ──
    c1, c2, c3, c4, c5 = st.columns(5)
    exag_z = c1.slider(
        "Vertical relief exaggeration (×)",
        min_value=0.5, max_value=25.0, value=3.0, step=0.5,
        key="mod3d_exag_z_slider",
        help="Multiplier factor for topographic altitude (DEM). Applied both to the interactive 3D Model and to the GIF projection.",
    )
    exag_a = c2.slider(
        "Water depth exaggeration",
        min_value=1, max_value=2000, value=150, step=10,
        key="mod3d_exag_a_slider",
        help="Visual factor applied to the thickness of the surface water sheet (mm -> m).",
    )
    vis = c3.slider(
        "Minimum visible depth (mm)",
        min_value=0.1, max_value=20.0, value=float(max(r["umbral"] * 0.5, 0.5)), step=0.1,
        key="mod3d_vis_slider",
        help="Hides very thin depths to highlight the basins and accumulation depressions.",
    )
    recortar = c4.checkbox(
        "Clip to domain", value=True,
        key="mod3d_recortar_chk",
        help="Clips the 3D mesh exactly to the boundaries of the AOI (or active subwatershed).",
    )
    ver_red_3d = c5.checkbox(
        "🏞️ 3D drainage network", value=True,
        key="mod3d_red_chk",
        help="Overlays the drainage network channels on the 3D topographic surface.",
    )

    secuencia = r.get("timelapse", [])
    lamina_3d = r["arrays"]["lamina"]
    lam_ref_fija = None
    if secuencia:
        lam_ref_fija = max([float(s["lamina_max_mm"]) for s in secuencia] + [10.0])
        usar_tl_3d = st.checkbox(
            "⏱️ Step through the 3D time sequence (Interactive Timelapse)",
            value=False,
            key="usar_tl_3d",
            help="Lets you step through the chronological stages of the storm, accumulation, drainage and drying on the 3D model without delay.",
        )
        if usar_tl_3d:
            paso_3d = st.slider(
                "3D time step",
                min_value=1, max_value=len(secuencia),
                value=int(st.session_state.get("tl_paso_activo", 4)),
                key="tl_slider_3d",
            )
            info_3d = secuencia[paso_3d - 1]
            lamina_3d = info_3d["lamina"]
            est_txt, _ = plots._estado_proceso_timelapse(paso_3d)
            st.caption(
                f"⏱️ **{info_3d['etiqueta']}** — State: **{est_txt}** · "
                f"Max. depth: **{info_3d['lamina_max_mm']:.1f} mm** · "
                f"Ponded area: **{info_3d['area_enc_ha']:.2f} ha** · "
                f"Soil moisture: **{info_3d['humedad_media_pct']:.0f}% AWC**"
            )

    a = r["arrays"]
    dem_dom = r["dem"][r["mascara"]] if r["mascara"].any() else r["dem"]
    z_min_d, z_max_d = float(np.nanmin(dem_dom)), float(np.nanmax(dem_dom))
    pend_med = float(np.nanmean(a["pendiente"][r["mascara"]])) if r["mascara"].any() else float(np.nanmean(a["pendiente"]))
    _cols_tarjetas([
        ("Minimum elevation", f"{z_min_d:,.1f}", "m s.n.m.", "3DEP DEM in domain", ""),
        ("Maximum elevation", f"{z_max_d:,.1f}", "m s.n.m.", "3DEP DEM in domain", ""),
        ("Elevation difference (ΔZ)", f"{z_max_d - z_min_d:,.1f}", "m", f"Malla: {r['dem'].shape[1]}×{r['dem'].shape[0]} celdas ({r['res_m']:.0f} m)", "suelo"),
        ("Mean slope", f"{pend_med:.1f}", "%", f"Max.: {float(np.nanmax(a['pendiente'][r['mascara']])):.1f}%", "alerta"),
    ])

    # ── Visual base / texture selector over the 3D surface ──
    modo_base_3d = st.radio(
        "Visual base / Texture over the 3D relief",
        [
            "🛰️ Satellite image of the event date (cloud-free Sentinel-2)",
            "🗻 Current relief / topography (thematic variable)",
            "🌐 High-resolution satellite image (Google Satellite)",
            "🌎 High-resolution satellite image (Esri World Imagery base)",
        ],
        horizontal=True,
        key="modo_base_textura_3d",
        help=(
            "Choose how to dress the 3D surface: Sentinel-2 capture of the event date (temporal coherence with the state of the field), "
            "thematic gradient (Elevation/NDVI/NDWI/Slope/Water table), "
            "Google Satellite or Esri World Imagery for maximum detail of roads, edges and depressions."
        ),
    )

    opciones = {
        "Elevation (m)": (r["dem"], TERRENO),
        "NDVI": (r["ndvi"], VERDES),
        "NDWI": (r["ndwi"], HUMEDAD),
        "Slope (%)": (a["pendiente"], CALIDOS),
        "Water table depth (m)": (a.get("prof_napa_m", r["dem"]), HUMEDAD),
    }
    nombre = "Elevation (m)"
    rgb_textura = None
    fecha_s2_activa = None
    malla_actual = st.session_state.get("grid", {}).get("malla")
    f_ev_str = pd.to_datetime(r["fecha_evento"]).strftime("%Y-%m-%d") if r.get("fecha_evento") is not None else None

    if modo_base_3d.startswith("🗻"):
        nombre = st.radio(
            "Terrain thematic variable",
            list(opciones),
            horizontal=True,
            help="Variable used to color the 3D topographic surface beneath the water sheet.",
        )
    elif modo_base_3d.startswith("🛰️") and malla_actual is not None:
        try:
            with st.spinner("Downloading Sentinel-2 satellite texture close to the event…"):
                rgb_textura, f_cap, nub_pct, dt_d, fte_s2 = obtener_textura_s2_evento(malla_actual, f_ev_str)
                fecha_s2_activa = f_cap
            ref_txt = f" (±{dt_d} days from the {f_ev_str} event)" if f_ev_str else " (most recent available)"
            st.info(
                f"📅 **Temporal satellite texture applied:** Capture of **`{f_cap}`**{ref_txt} · "
                f"Source: **{fte_s2}** · Scene cloud cover: **{nub_pct:.1f}%**."
            )
        except Exception as e_s2:  # noqa: BLE001
            st.warning(f"Could not load the temporal Sentinel-2 texture ({e_s2}); the base relief is shown.")
            rgb_textura = None
    elif modo_base_3d.startswith("🌐") and malla_actual is not None:
        try:
            with st.spinner("Downloading high-resolution satellite texture (Google Satellite)…"):
                rgb_textura, fte_goog = obtener_textura_google_malla(malla_actual)
            st.caption(f"🌐 **Base texture applied:** `{fte_goog}` — high resolution for detail of roads, edges and low areas.")
        except Exception as e_gg:  # noqa: BLE001
            st.warning(f"Could not download the Google Satellite texture ({e_gg}); the base relief is shown.")
            rgb_textura = None
    elif modo_base_3d.startswith("🌎") and malla_actual is not None:
        try:
            with st.spinner("Downloading high-resolution satellite texture (Esri World Imagery)…"):
                rgb_textura, fte_esri = obtener_textura_esri_malla(malla_actual)
            st.caption(f"🌎 **Base texture applied:** `{fte_esri}` — high resolution for detail of roads, edges and low areas.")
        except Exception as e_es:  # noqa: BLE001
            st.warning(f"Could not download the base satellite texture ({e_es}); the base relief is shown.")
            rgb_textura = None

    campo, anclas = opciones[nombre]
    escala = [[p, f"rgb{c}"] for p, c in anclas]
    fig = plots.figura_3d(
        r["dem"], lamina_3d, r["mascara"], campo, nombre, escala, r["res_m"],
        exag_z, exag_a, vis, recortar,
        red_drenaje=red_dren if ver_red_3d else None,
        bounds=r.get("bounds"),
        rgb_textura=rgb_textura,
        lamina_ref_fija=lam_ref_fija,
        cam_elev=cam_elev,
        cam_azim=cam_azim,
        cam_dist=cam_dist,
        cam_eye=cam_eye,
        cam_center=cam_center,
    )
    st.plotly_chart(fig, use_container_width=True, key="plt_modelo_3d_main")

    # Interactive bar connected to the Plotly 3D viewer: reads live the orientation the user sets with the mouse
    # and allows freezing it and generating the GIF with 1 click
    _puente_js_camara_3d()

    # ── On-demand export of the 3D Timelapse GIF ──
    if secuencia:
        st.markdown("---")
        with st.expander("🎬 Export 3D Timelapse GIF animation (With the 3D viewer orientation)", expanded=True):
            st.caption(
                "Freely move the **3D Model above with the mouse** (rotate up/down/left/right and zoom in or out with the wheel) "
                "and press **📸 Freeze this 3D mouse view and Generate GIF** (right below the 3D model) or configure additional options here."
            )
            cg_ex, cg_tex, cg_res, cg_vel = st.columns([1.3, 1.6, 1.4, 1.1])
            exag_z_gif = cg_ex.slider(
                "Relief exaggeration in the GIF (×)",
                min_value=0.5, max_value=25.0, value=float(exag_z), step=0.5,
                key="gif_exag_z_slider",
                help="Vertical relief exaggeration level in the GIF (by default it takes that of the upper 3D Model).",
            )
            tex_gif_sel = cg_tex.selectbox(
                "3D texture in the GIF",
                [
                    "🛰️ Sentinel-2 of the available date",
                    "🔄 Same as the upper 3D viewer",
                    "🌐 Google Satellite (high res.)",
                    "🌎 Esri World Imagery (high res.)",
                    "🗻 Selected thematic variable",
                ],
                index=0,
                key="gif_textura_sel",
                help="By default the GIF's 3D relief is dressed with the cloud-free Sentinel-2 image of the available date.",
            )
            calidad_gif = cg_res.selectbox(
                "GIF quality / Resolution",
                ["High definition HD (1120×680 px — very sharp)", "Standard (920×560 px — fast)"],
                index=0,
                key="gif_calidad_sel",
                help="Renders the continuous 3D surface with real axes, color bar and photographic palette.",
            )
            dur_gif_ms = cg_vel.slider(
                "Duration per frame (ms)",
                min_value=350, max_value=1400, value=750, step=50,
                key="gif_dur_ms_slider",
                help="Playback speed of the GIF animation (lower value = faster).",
            )

            c_g1, c_g2 = st.columns([1.4, 2.6])
            click_manual_gif = c_g1.button("🎬 Generate 3D GIF", type="primary", use_container_width=True, key="btn_gen_gif_3d")
            if disparar_gif_auto or click_manual_gif:
                try:
                    with st.spinner(
                        f"Rendering 3D GIF with the frozen orientation (Azimuth {cam_azim:.0f}° · Tilt {cam_elev:.0f}° · Zoom {cam_dist:.2f} · Exag. ×{exag_z_gif:g})…"
                    ):
                        rgb_gif = rgb_textura
                        f_s2_gif = fecha_s2_activa
                        if tex_gif_sel.startswith("🛰️") and malla_actual is not None:
                            if modo_base_3d.startswith("🛰️") and rgb_textura is not None:
                                rgb_gif = rgb_textura
                                f_s2_gif = fecha_s2_activa
                            else:
                                rgb_gif, f_s2_gif, _, _, _ = obtener_textura_s2_evento(malla_actual, f_ev_str)
                        elif tex_gif_sel.startswith("🌐") and malla_actual is not None:
                            rgb_gif, _ = obtener_textura_google_malla(malla_actual)
                            f_s2_gif = None
                        elif tex_gif_sel.startswith("🌎") and malla_actual is not None:
                            rgb_gif, _ = obtener_textura_esri_malla(malla_actual)
                            f_s2_gif = None
                        elif tex_gif_sel.startswith("🗻"):
                            rgb_gif = None
                            f_s2_gif = None

                        gif_bytes = plots.generar_gif_timelapse_3d(
                            r["dem"], r["mascara"], campo, anclas, secuencia, r["res_m"],
                            exag_z_gif, exag_a, vis, recortar=recortar,
                            rgb_textura=rgb_gif,
                            red_drenaje=red_dren if ver_red_3d else None,
                            bounds=r.get("bounds"),
                            duracion_ms=dur_gif_ms,
                            alta_definicion=calidad_gif.startswith("High"),
                            fecha_s2_txt=f_s2_gif,
                            cam_elev=cam_elev,
                            cam_azim=cam_azim,
                            cam_dist=cam_dist,
                            cam_center=cam_center,
                        )
                        st.session_state["gif_3d_bytes"] = gif_bytes
                        st.session_state["gif_3d_meta"] = f"Frozen view: Azimuth {cam_azim:.0f}° · Tilt {cam_elev:.0f}° · Dist. {cam_dist:.2f} · Exaggeration ×{exag_z_gif:g}"
                except Exception as e_gif:  # noqa: BLE001
                    st.error(f"Could not generate the 3D GIF: {e_gif}")

            gif_guardado = st.session_state.get("gif_3d_bytes")
            if gif_guardado:
                c_g2.download_button(
                    "⬇️ Download 3D GIF (timelapse_3d.gif)",
                    data=gif_guardado,
                    file_name="timelapse_hidrologico_3d.gif",
                    mime="image/gif",
                    use_container_width=True,
                    key="btn_dl_gif_3d",
                )
                meta_txt = st.session_state.get("gif_3d_meta", f"Relief exaggeration ×{exag_z_gif:g}")
                st.image(gif_guardado, caption=f"Preview of the 3D Timelapse GIF ({meta_txt})", use_container_width=True)
