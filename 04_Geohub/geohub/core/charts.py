"""Plotly charts (dark theme) shared by the modules."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

_L = dict(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(17,28,46,.6)",
          margin=dict(l=40, r=20, t=50, b=40), font=dict(color="#dce6f2"))

CONFIG_PLOTLY_2D = {
    "scrollZoom": True,
    "displayModeBar": True,
    "displaylogo": False,
    "modeBarButtonsToAdd": ["zoom2d", "pan2d", "zoomIn2d", "zoomOut2d", "autoScale2d", "resetScale2d"],
}


def aplicar_guia_y_zoom(fig):
    """Enables a dynamic dotted horizontal line following the cursor, a soft vertical line and box zoom."""
    fig.update_layout(
        dragmode="zoom",
        hovermode="closest",
        spikedistance=-1,
        hoverdistance=50,
    )
    fig.update_xaxes(
        showspikes=True,
        spikemode="across+toaxis",
        spikesnap="cursor",
        spikedash="dot",
        spikecolor="rgba(141, 166, 194, 0.55)",
        spikethickness=1.0,
    )
    fig.update_yaxes(
        showspikes=True,
        spikemode="across+toaxis",
        spikesnap="cursor",
        spikedash="dot",
        spikecolor="#00f5d4",
        spikethickness=1.5,
    )
    return fig
COLORES = {
    "NDVI": "#2fd4a7",
    "LAI": "#1b7837",   # Dark green to clearly distinguish it from the NDVI emerald green (#2fd4a7)
    "EVI": "#7bd88f",
    "EVI2": "#ff9f43",
    "SAVI": "#d9a441",
    "NDWI": "#2f9bff",
    "NDMI": "#8f7bff",
}


def fig_clima(df, ventana=None, p_col="p_precip", t_base=None, df_estacion=None, nombre_estacion=None):
    """
    Daily P (CHIRPS/ERA5 + recent gap fill + optional station) + cumulative, and temperatures with:
      - Left Y axis in °C and right Y axis in °F perfectly synchronized.
      - Fixed horizontal dotted line at the Growing-Degree-Day threshold (GDD / t_base).
      - Dynamic horizontal guide line (spikeline) on the temperature axis when moving the cursor.
    """
    fechas_str = pd.to_datetime(df["fecha"]).dt.strftime("%Y-%m-%d")
    tiene_reciente = "p_reciente" in df.columns and df["p_reciente"].notna().any()
    p_era5_base = df["p_era5"].where(df["p_reciente"].isna()) if tiene_reciente else df["p_era5"]

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.52, 0.48], vertical_spacing=0.07,
        specs=[[{"secondary_y": True}], [{"secondary_y": True}]],
        subplot_titles=("Daily and cumulative precipitation (mm)", "Daily temperature (°C / °F) and Growing-Degree-Day threshold (GDD)"),
    )
    fig.add_trace(
        go.Bar(
            x=fechas_str, y=df["p_chirps"], name="CHIRPS (mm)", marker_color="#2f9bff",
            hovertemplate="<b>%{x}</b><br>P CHIRPS: %{y:.1f} mm<extra></extra>",
        ),
        1, 1, secondary_y=False,
    )
    if tiene_reciente:
        ftes_rec = df.get("fuente_reciente", pd.Series(["Relleno reciente"] * len(df)))
        fig.add_trace(
            go.Bar(
                x=fechas_str, y=df["p_reciente"], name="Latest days (Gap fill)",
                marker_color="#00e5ff", customdata=ftes_rec,
                hovertemplate="<b>%{x}</b><br>Recent P: <b>%{y:.1f} mm</b><br>Source: %{customdata}<extra></extra>",
            ),
            1, 1, secondary_y=False,
        )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=p_era5_base, name="ERA5-Land (mm)", line=dict(color="#ffb703", width=1.2),
            hovertemplate="<b>%{x}</b><br>P ERA5-Land: %{y:.1f} mm<extra></extra>",
        ),
        1, 1, secondary_y=False,
    )
    if df_estacion is not None and not df_estacion.empty:
        f_est = pd.to_datetime(df_estacion["fecha"]).dt.strftime("%Y-%m-%d")
        etq_st = nombre_estacion or "Nearby station"
        p_st_col = "p_estacion" if "p_estacion" in df_estacion.columns else "p_precip"
        fig.add_trace(
            go.Scatter(
                x=f_est, y=df_estacion[p_st_col], name=f"P {etq_st} (mm)",
                mode="lines+markers", marker=dict(size=5, symbol="diamond"),
                line=dict(color="#c084fc", width=1.5, dash="dot"),
                hovertemplate=f"<b>%{{x}}</b><br>P {etq_st}: <b>%{{y:.1f}} mm</b><extra></extra>",
            ),
            1, 1, secondary_y=False,
        )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df[p_col].fillna(0).cumsum(), name="Cumulative P",
            line=dict(color="#2fd4a7", dash="dot", width=2),
            hovertemplate="<b>%{x}</b><br>Cumulative P: %{y:.1f} mm<extra></extra>",
        ),
        1, 1, secondary_y=True,
    )

    t_max_f = df["t_max"] * 1.8 + 32.0
    t_med_f = df["t_media"] * 1.8 + 32.0
    t_min_f = df["t_min"] * 1.8 + 32.0

    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_max"], name="T max (°C)",
            customdata=t_max_f,
            line=dict(color="#ff6b6b", width=1.4),
            hovertemplate="<b>%{x}</b><br>T max: <b>%{y:.1f} °C</b> (%{customdata:.1f} °F)<extra></extra>",
        ),
        2, 1, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_media"], name="Mean T (°C)",
            customdata=t_med_f,
            line=dict(color="#ffb703", width=2.2),
            hovertemplate="<b>%{x}</b><br>Mean T: <b>%{y:.1f} °C</b> (%{customdata:.1f} °F)<extra></extra>",
        ),
        2, 1, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_min"], name="T min (°C)",
            customdata=t_min_f,
            line=dict(color="#5aa9ff", width=1.4),
            hovertemplate="<b>%{x}</b><br>T min: <b>%{y:.1f} °C</b> (%{customdata:.1f} °F)<extra></extra>",
        ),
        2, 1, secondary_y=False,
    )
    if df_estacion is not None and not df_estacion.empty and "t_media" in df_estacion.columns:
        f_est_t = pd.to_datetime(df_estacion["fecha"]).dt.strftime("%Y-%m-%d")
        etq_st_t = nombre_estacion or "Station"
        tm_st_f = df_estacion["t_media"] * 1.8 + 32.0
        fig.add_trace(
            go.Scatter(
                x=f_est_t, y=df_estacion["t_media"], name=f"T media {etq_st_t} (°C)",
                customdata=tm_st_f,
                line=dict(color="#c084fc", width=1.6, dash="dot"),
                hovertemplate=f"<b>%{{x}}</b><br>Mean T {etq_st_t}: <b>%{{y:.1f}} °C</b> (%{{customdata:.1f}} °F)<extra></extra>",
            ),
            2, 1, secondary_y=False,
        )
    # Invisible auxiliary trace in °F to activate and synchronize the right secondary Y axis (°F)
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=t_med_f, name="T (°F)",
            mode="lines", line=dict(color="rgba(0,0,0,0)", width=0),
            showlegend=False, hoverinfo="skip",
        ),
        2, 1, secondary_y=True,
    )

    # Compute a consistent temperature range to align °C (left) and °F (right) exactly
    vals_t = pd.concat([df["t_min"], df["t_media"], df["t_max"]]).dropna()
    if t_base is not None:
        vals_t = pd.concat([vals_t, pd.Series([float(t_base)])])
    c_min = float(np.floor(vals_t.min() - 2.0)) if not vals_t.empty else 0.0
    c_max = float(np.ceil(vals_t.max() + 2.0)) if not vals_t.empty else 35.0
    f_min = c_min * 1.8 + 32.0
    f_max = c_max * 1.8 + 32.0

    # Fixed horizontal dotted line at the Growing-Degree-Day (GDD) threshold
    if t_base is not None:
        tb_c = int(round(float(t_base)))
        tb_f = tb_c * 1.8 + 32.0
        fig.add_hline(
            y=float(tb_c), row=2, col=1,
            line_dash="dot", line_color="#00f5d4", line_width=2.2,
            annotation_text=f"GDD threshold: {tb_c} °C ({tb_f:.1f} °F)",
            annotation_position="top left",
            annotation_font=dict(color="#00f5d4", size=11),
            annotation_bgcolor="rgba(11,19,32,0.82)",
            secondary_y=False,
        )

    if ventana:
        v0 = pd.to_datetime(ventana[0]).strftime("%Y-%m-%d")
        v1 = pd.to_datetime(ventana[1]).strftime("%Y-%m-%d")
        fig.add_vrect(x0=v0, x1=v1, fillcolor="#2fd4a7", opacity=0.12, line_width=0)

    fig.update_layout(
        **_L,
        height=630,
        legend=dict(orientation="h", y=-0.11),
        title="Daily precipitation and temperature (drag or use the mouse wheel to zoom into any area)",
    )
    fig.update_yaxes(title_text="mm/day", row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="Cum. (mm)", row=1, col=1, secondary_y=True, showgrid=False)
    fig.update_yaxes(title_text="Temperature (°C)", range=[c_min, c_max], row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="Temperature (°F)", range=[f_min, f_max], row=2, col=1, secondary_y=True, showgrid=False)
    return aplicar_guia_y_zoom(fig)


def fig_temperatura_gdd(df, t_base=10.0, ventana=None):
    """
    Dedicated daily Temperature (°C) chart with fixed Growing-Degree-Day (GDD) threshold
    and dynamic horizontal guide line (spikeline) that follows the cursor's °C value.
    """
    fechas_str = pd.to_datetime(df["fecha"]).dt.strftime("%Y-%m-%d")
    t_med_gdd = ((df["t_max"] + df["t_min"]) / 2.0).fillna(df["t_media"])
    gdd_diario = (t_med_gdd - float(t_base)).clip(lower=0.0)

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            x=fechas_str, y=gdd_diario,
            name=f"Daily GDD (base {t_base:g} °C)",
            marker_color="rgba(47, 212, 167, 0.28)",
            hovertemplate="<b>%{x}</b><br>GDD: <b>%{y:.1f} °C·d</b><extra></extra>",
        ),
        secondary_y=True,
    )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_max"], name="T max (°C)",
            mode="lines", line=dict(color="#ff6b6b", width=1.6),
            hovertemplate="<b>%{x}</b><br>T max: <b>%{y:.1f} °C</b><extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_media"], name="Mean T (°C)",
            mode="lines", line=dict(color="#ffb703", width=2.4),
            hovertemplate="<b>%{x}</b><br>Mean T: <b>%{y:.1f} °C</b><extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=fechas_str, y=df["t_min"], name="T min (°C)",
            mode="lines", line=dict(color="#5aa9ff", width=1.6),
            hovertemplate="<b>%{x}</b><br>T min: <b>%{y:.1f} °C</b><extra></extra>",
        ),
        secondary_y=False,
    )

    # Fixed horizontal dotted line at the Growing-Degree-Day (GDD) threshold
    fig.add_hline(
        y=float(t_base),
        line_dash="dot", line_color="#00f5d4", line_width=2.4,
        annotation_text=f"GDD threshold: {float(t_base):g} °C",
        annotation_position="top left",
        annotation_font=dict(color="#00f5d4", size=12),
        annotation_bgcolor="rgba(11,19,32,0.88)",
        secondary_y=False,
    )

    if ventana:
        v0 = pd.to_datetime(ventana[0]).strftime("%Y-%m-%d")
        v1 = pd.to_datetime(ventana[1]).strftime("%Y-%m-%d")
        fig.add_vrect(x0=v0, x1=v1, fillcolor="#2fd4a7", opacity=0.10, line_width=0)

    fig.update_layout(
        **_L,
        height=390,
        hovermode="closest",
        spikedistance=-1,
        hoverdistance=100,
        title=f"🌡️ Thermal Regime and Growing-Degree-Day Threshold (GDD = {float(t_base):g} °C) — Move the cursor to compare °C",
        legend=dict(orientation="h", y=-0.18),
    )
    fig.update_xaxes(
        showspikes=True, spikemode="across+toaxis", spikesnap="cursor",
        spikedash="dot", spikecolor="#7a99b8", spikethickness=1.2,
    )
    fig.update_yaxes(
        title_text="Temperature (°C)",
        showspikes=True,
        spikemode="across+toaxis+marker",
        spikesnap="cursor",
        spikedash="dash",
        spikecolor="#00f5d4",
        spikethickness=1.8,
        secondary_y=False,
    )
    fig.update_yaxes(
        title_text="Daily GDD (°C·d)",
        showgrid=False,
        secondary_y=True,
    )
    return fig


def fig_mensual(m):
    """Monthly precipitation (bars) by source."""
    fig = go.Figure()
    for col, nom, c in (("p_chirps", "CHIRPS", "#2f9bff"), ("p_era5", "ERA5-Land", "#ffb703")):
        fig.add_trace(go.Bar(x=m["mes"], y=m[col], name=nom, marker_color=c))
    fig.update_layout(**_L, height=320, barmode="group", title="Monthly precipitation (mm)")
    return aplicar_guia_y_zoom(fig)


def fig_indices(df, cols, fecha_seleccionada=None):
    """
    Time series of the indices selected by the user (with secondary axis for LAI)
    and vertical line marking the selected date.
    Configured with hovermode='closest' and clickmode='event+select' so that a click on
    any point directly selects that date and updates the map below.
    """
    tiene_lai = "LAI" in cols and len(cols) > 1
    fig = make_subplots(specs=[[{"secondary_y": True}]]) if tiene_lai else go.Figure()
    fechas_str = pd.to_datetime(df["fecha"]).dt.strftime("%Y-%m-%d").tolist()

    for c in cols:
        if c not in df.columns:
            continue
        es_sec = tiene_lai and (c == "LAI")
        tr = go.Scatter(
            x=fechas_str,
            y=df[c],
            name=f"{c} (m²/m²)" if c == "LAI" else c,
            mode="lines+markers",
            customdata=fechas_str,
            line=dict(color=COLORES.get(c, "#2fd4a7"), width=2.5),
            marker=dict(size=9, line=dict(width=1.2, color="#0b1320")),
            selected=dict(marker=dict(size=12)),
            unselected=dict(marker=dict(opacity=0.85)),
            hovertemplate=f"<b>Date: %{{x}}</b><br>{c}: <b>%{{y:.3f}}</b><br><i>Click the point to see this date on the map</i><extra></extra>",
        )
        if tiene_lai:
            fig.add_trace(tr, secondary_y=es_sec)
        else:
            fig.add_trace(tr)

    if fecha_seleccionada is not None:
        f_sel_str = pd.to_datetime(fecha_seleccionada).strftime("%Y-%m-%d")
        fig.add_vline(x=f_sel_str, line_width=2, line_dash="dash", line_color="#ffb703")
        fig.add_annotation(
            x=f_sel_str, y=1.02, yref="paper",
            text=f"📅 Date on map: {f_sel_str}",
            showarrow=False, font=dict(color="#ffb703", size=11),
            bgcolor="rgba(11,19,32,0.88)", bordercolor="#ffb703",
        )

    fig.update_layout(
        **_L,
        height=400,
        clickmode="event+select",
        hovermode="closest",
        title="Sentinel-2 index time series (AOI mean) — Click any point to view that date on the map",
        legend=dict(orientation="h", y=-0.16),
    )
    if tiene_lai:
        fig.update_yaxes(title_text="Index value", secondary_y=False)
        fig.update_yaxes(title_text="LAI (m²/m²)", showgrid=False, secondary_y=True)
    else:
        fig.update_yaxes(title_text="LAI (m²/m²)" if cols == ["LAI"] else "Index value")
    return aplicar_guia_y_zoom(fig)


PALETA_SERIES = [
    "#2fd4a7", "#ff9f43", "#5aa9ff", "#ff6b6b", "#c084fc",
    "#f9c74f", "#00e5ff", "#f472b6", "#90be6d", "#fb923c",
]


def fig_perfil(h, variable_col="granulometria", variable_label="Grain size (%)"):
    """
    Soil profile chart ordered strictly from shallowest (0 cm at top) to deepest (bottom),
    separating and identifying each Series (component) of the MUKEY with its own distinctive color.
    """
    df = h.dropna(subset=["hzdept_r", "hzdepb_r"]).copy()
    if df.empty:
        fig = go.Figure()
        fig.update_layout(**_L, height=380, title="No horizons available to plot")
        return fig

    df["hzdept_r"] = pd.to_numeric(df["hzdept_r"], errors="coerce")
    df["hzdepb_r"] = pd.to_numeric(df["hzdepb_r"], errors="coerce")
    df["comppct_num"] = pd.to_numeric(df.get("comppct_r", 0), errors="coerce").fillna(0.0)
    # Sort series by % share (highest to lowest) and horizons from shallowest (lowest hzdept_r) to deepest
    df = df.sort_values(["comppct_num", "cokey", "hzdept_r", "hzdepb_r"], ascending=[False, True, True, True])

    series_info = []
    for cok, g_c in df.groupby("cokey", sort=False):
        nom_s = str(g_c["compname"].iloc[0]) if "compname" in g_c.columns and pd.notna(g_c["compname"].iloc[0]) else str(cok)
        pct_s = float(g_c["comppct_num"].iloc[0])
        series_info.append((cok, nom_s, pct_s, g_c.sort_values(["hzdept_r", "hzdepb_r"], ascending=[True, True])))

    prof_max = max(float(df["hzdepb_r"].max()), 30.0)

    if variable_col == "granulometria":
        n_s = max(len(series_info), 1)
        titulos_sub = [
            f"<span style='color:{PALETA_SERIES[i % len(PALETA_SERIES)]}'>● <b>{nom}</b> ({pct:.0f}%)</span>"
            for i, (_, nom, pct, _) in enumerate(series_info)
        ]
        fig = make_subplots(
            rows=1, cols=n_s, shared_yaxes=True,
            horizontal_spacing=max(0.03, min(0.08, 0.22 / n_s)),
            subplot_titles=titulos_sub,
        )
        for idx_s, (_, nom_s, pct_s, g_s) in enumerate(series_info, start=1):
            col_serie = PALETA_SERIES[(idx_s - 1) % len(PALETA_SERIES)]
            ys_mid = 0.5 * (g_s["hzdept_r"] + g_s["hzdepb_r"])
            espesores = (g_s["hzdepb_r"] - g_s["hzdept_r"]).clip(lower=1.0) * 0.92
            etq_hz = [
                f"{r.get('hzname', 'Hz')} ({int(r['hzdept_r'])}–{int(r['hzdepb_r'])} cm)"
                for _, r in g_s.iterrows()
            ]
            for col_t, nom_t, hex_t in (
                ("sandtotal_r", "Sand", "#e9c46a"),
                ("silttotal_r", "Silt", "#8ab17d"),
                ("claytotal_r", "Clay", "#e76f51"),
            ):
                vals_t = pd.to_numeric(g_s[col_t], errors="coerce").fillna(0.0)
                fig.add_trace(
                    go.Bar(
                        y=ys_mid, x=vals_t, width=espesores, orientation="h",
                        name=nom_t, legendgroup=nom_t, showlegend=(idx_s == 1),
                        marker=dict(color=hex_t, line=dict(color=col_serie, width=1.6)),
                        customdata=etq_hz,
                        hovertemplate=(
                            f"<b>Series {nom_s} ({pct_s:.0f}%)</b> · %{{customdata}}<br>"
                            f"{nom_t}: <b>%{{x:.1f}}%</b><extra></extra>"
                        ),
                    ),
                    row=1, col=idx_s,
                )
            fig.update_xaxes(title_text="% peso" if idx_s == 1 else "%", range=[0, 102], row=1, col=idx_s)
        fig.update_layout(
            **_L, barmode="stack", height=420,
            title="Grain-size profile by series (0 cm at top = shallowest → deepest at bottom)",
            legend=dict(orientation="h", y=-0.18),
        )
        fig.update_yaxes(title_text="Profundidad (cm)", range=[prof_max + 4, 0], row=1, col=1)
        for c_i in range(2, n_s + 1):
            fig.update_yaxes(range=[prof_max + 4, 0], row=1, col=c_i)
        return aplicar_guia_y_zoom(fig)

    # Stepped profile of any physico-chemical property separating each series by color
    fig = go.Figure()
    for idx_s, (_, nom_s, pct_s, g_s) in enumerate(series_info):
        col_serie = PALETA_SERIES[idx_s % len(PALETA_SERIES)]
        xs, ys, hzs = [], [], []
        for _, hz in g_s.iterrows():
            v_raw = hz["ksat_r"] * 3.6 if variable_col == "ksat_mmh" and "ksat_mmh" not in g_s.columns else hz.get(variable_col)
            val = float(v_raw) if pd.notna(v_raw) else None
            t0, t1 = float(hz["hzdept_r"]), float(hz["hzdepb_r"])
            etq_h = f"{hz.get('hzname', 'Hz')} ({int(t0)}–{int(t1)} cm)"
            xs.extend([val, val, None])
            ys.extend([t0, t1, None])
            hzs.extend([etq_h, etq_h, ""])
        fig.add_trace(
            go.Scatter(
                x=xs, y=ys, mode="lines+markers",
                name=f"{nom_s} ({pct_s:.0f}%)",
                line=dict(color=col_serie, width=3.0),
                marker=dict(size=7, color=col_serie, line=dict(width=1, color="#0b1320")),
                customdata=hzs,
                hovertemplate=(
                    f"<b>Series {nom_s} ({pct_s:.0f}%)</b> · %{{customdata}}<br>"
                    f"{variable_label}: <b>%{{x:.2f}}</b> · Depth: %{{y:.0f}} cm<extra></extra>"
                ),
            )
        )
    fig.update_layout(
        **_L, height=420,
        title=f"{variable_label} profile by series (0 cm at top = shallowest → deepest at bottom)",
        xaxis_title=variable_label,
        yaxis=dict(title="Profundidad (cm)", range=[prof_max + 4, 0]),
        legend=dict(orientation="h", y=-0.18),
    )
    return aplicar_guia_y_zoom(fig)


def fig_ternario(h):
    """Horizons on the textural triangle (sand-silt-clay) differentiating series by color."""
    d = h.dropna(subset=["sandtotal_r", "silttotal_r", "claytotal_r"]).copy()
    fig = go.Figure()
    if d.empty:
        fig.update_layout(**_L, height=420, title="No grain-size data for the textural triangle")
        return fig

    d["hzdept_num"] = pd.to_numeric(d.get("hzdept_r", 0), errors="coerce").fillna(0.0)
    d["comppct_num"] = pd.to_numeric(d.get("comppct_r", 0), errors="coerce").fillna(0.0)
    d = d.sort_values(["mukey", "comppct_num", "hzdept_num"], ascending=[True, False, True])
    multi_mk = d["mukey"].astype(str).nunique() > 1

    for idx_g, ((mk, nom_s), grp) in enumerate(d.groupby(["mukey", "compname"], sort=False)):
        col_s = PALETA_SERIES[idx_g % len(PALETA_SERIES)]
        pct_s = float(grp["comppct_num"].iloc[0])
        etq_leg = f"MK {mk} · {nom_s} ({pct_s:.0f}%)" if multi_mk else f"{nom_s} ({pct_s:.0f}%)"
        textos = [
            f"MUKEY {mk} · Series {nom_s} ({pct_s:.0f}%)<br>Horizon {r.get('hzname', 'Hz')}: "
            f"{int(r.get('hzdept_r', 0))}–{int(r.get('hzdepb_r', 0))} cm"
            for _, r in grp.iterrows()
        ]
        fig.add_trace(go.Scatterternary(
            a=grp["claytotal_r"],
            b=grp["sandtotal_r"],
            c=grp["silttotal_r"],
            mode="markers",
            name=etq_leg,
            text=textos,
            hovertemplate="%{text}<br>Arcilla: %{a:.1f}% · Arena: %{b:.1f}% · Limo: %{c:.1f}%<extra></extra>",
            marker=dict(size=10, color=col_s, line=dict(width=1.2, color="#0b1320")),
        ))

    fig.update_layout(
        **_L, height=420,
        title="USDA textural triangle (colors by soil series)",
        legend=dict(orientation="h", y=-0.18),
        ternary=dict(
            sum=100,
            aaxis=dict(title="Clay %"),
            baxis=dict(title="Sand %"),
            caxis=dict(title="Silt %"),
            bgcolor="rgba(17,28,46,.6)",
        ),
    )
    return fig
