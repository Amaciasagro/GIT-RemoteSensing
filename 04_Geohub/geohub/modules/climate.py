"""Climate module (Climate_analyzer): CHIRPS + ERA5-Land + recent-day gap filling (fallback network) and stations near the AOI."""
import json

import numpy as np
import pandas as pd
import streamlit as st

from ..config import tarjeta
from ..core import state, export, charts
from ..services import gee, recent_weather as rw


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
