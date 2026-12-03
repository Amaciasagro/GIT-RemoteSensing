"""Folium maps: base map, AOI drawing and raster thematic layers with gradients."""
import math
import numpy as np
import folium
from folium import plugins
from branca.element import MacroElement, Template
import branca.colormap as bcm

FALLBACK_CENTRO = [39.50, -98.35]
FALLBACK_ZOOM = 4
MAX_AUTO_ZOOM = 16
FIT_PADDING_PX = (48, 48)


class _AutoFitBounds(MacroElement):
    """Re-runs invalidateSize() + fitBounds() once as soon as the map container has visible dimensions."""

    def __init__(self, bounds_sw_ne, padding=FIT_PADDING_PX, max_zoom=MAX_AUTO_ZOOM):
        super().__init__()
        self._name = "AutoFitBounds"
        self.bounds = bounds_sw_ne
        self.padding = list(padding)
        self.max_zoom = int(max_zoom)
        self._template = Template(
            """
            {% macro script(this, kwargs) %}
            (function() {
                var m = {{ this._parent.get_name() }};
                var b = {{ this.bounds|tojson }};
                var pad = {{ this.padding|tojson }};
                var mz = {{ this.max_zoom }};
                var done = false;
                function fitNow() {
                    if (done) return;
                    var el = m.getContainer();
                    if (el && el.clientWidth > 80 && el.clientHeight > 80) {
                        done = true;
                        m.invalidateSize();
                        m.fitBounds(b, {padding: pad, maxZoom: mz});
                    }
                }
                if (typeof ResizeObserver !== 'undefined') {
                    var ro = new ResizeObserver(function() {
                        fitNow();
                        if (done) ro.disconnect();
                    });
                    ro.observe(m.getContainer());
                }
                setTimeout(fitNow, 120);
                setTimeout(fitNow, 400);
            })();
            {% endmacro %}
            """
        )


def aplicar_auto_fit(m, bounds_sw_ne, padding=FIT_PADDING_PX, max_zoom=MAX_AUTO_ZOOM):
    """Applies fit_bounds with comfortable padding and attaches a visibility-aware ResizeObserver re-fit."""
    if bounds_sw_ne is None or m is None:
        return
    if isinstance(m, plugins.DualMap):
        aplicar_auto_fit(m.m1, bounds_sw_ne, padding=padding, max_zoom=max_zoom)
        aplicar_auto_fit(m.m2, bounds_sw_ne, padding=padding, max_zoom=max_zoom)
        return
    if hasattr(m, "fit_bounds"):
        m.fit_bounds(bounds_sw_ne, padding=padding, max_zoom=max_zoom)
    prev_keys = [k for k, v in getattr(m, "_children", {}).items() if getattr(v, "_name", "") == "AutoFitBounds"]
    for k in prev_keys:
        del m._children[k]
    _AutoFitBounds(bounds_sw_ne, padding=padding, max_zoom=max_zoom).add_to(m)


def _extraer_bbox_wm(item):
    """Extract `(min_lon, min_lat, max_lon, max_lat)` from AOI/watershed dict, `((s,w),(n,e))` bounds, GeoJSON, Shapely, or GeoDataFrame."""
    from shapely.geometry import shape

    if item is None:
        return None
    if hasattr(item, "total_bounds"):
        tb = item.total_bounds
        if len(tb) == 4 and all(math.isfinite(float(v)) for v in tb):
            return float(tb[0]), float(tb[1]), float(tb[2]), float(tb[3])
        return None
    if hasattr(item, "bounds") and not isinstance(item, dict):
        b = item.bounds
        if len(b) == 4 and all(math.isfinite(float(v)) for v in b):
            return float(b[0]), float(b[1]), float(b[2]), float(b[3])
        return None
    if isinstance(item, dict):
        if "bounds" in item and isinstance(item["bounds"], (list, tuple)) and len(item["bounds"]) == 4:
            b = item["bounds"]
            return float(b[0]), float(b[1]), float(b[2]), float(b[3])
        if "geom" in item and item["geom"]:
            return _extraer_bbox_wm(item["geom"])
        if "features_geojson" in item and item["features_geojson"]:
            return _extraer_bbox_wm(item["features_geojson"])
        if item.get("type") == "FeatureCollection":
            cajas = [_extraer_bbox_wm(f) for f in item.get("features", [])]
            cajas = [c for c in cajas if c is not None]
            if not cajas:
                return None
            return min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas)
        if item.get("type") == "Feature" and item.get("geometry"):
            return _extraer_bbox_wm(item["geometry"])
        if "type" in item and "coordinates" in item:
            shp = shape(item)
            return shp.bounds if not shp.is_empty else None
    if isinstance(item, (list, tuple)):
        if (
            len(item) == 2
            and isinstance(item[0], (list, tuple))
            and isinstance(item[1], (list, tuple))
            and len(item[0]) == 2
            and len(item[1]) == 2
            and all(isinstance(v, (int, float, np.floating, np.integer)) for p in item for v in p)
        ):
            (s, w), (n, e) = item
            return float(w), float(s), float(e), float(n)
        cajas = [_extraer_bbox_wm(x) for x in item]
        cajas = [c for c in cajas if c is not None]
        if cajas:
            return min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas)
    return None


def encuadre_geometria(objetos=None, pad_frac=0.20, fallback_centro=None, fallback_zoom=FALLBACK_ZOOM):
    """Computes total bounding box, center, conservative Web-Mercator zoom, and padded `bounds_sw_ne`."""
    bbox = _extraer_bbox_wm(objetos)
    if bbox is None:
        return list(fallback_centro or FALLBACK_CENTRO), int(fallback_zoom), None
    min_lon, min_lat, max_lon, max_lat = bbox
    c_lat = 0.5 * (min_lat + max_lat)
    c_lon = 0.5 * (min_lon + max_lon)
    span_lat = max(max_lat - min_lat, 1e-4)
    span_lon = max(max_lon - min_lon, 1e-4)
    pad_lat = max(span_lat * pad_frac, 0.0008)
    pad_lon = max(span_lon * pad_frac, 0.0008)
    s_lat = max(-85.0, min_lat - pad_lat)
    n_lat = min(85.0, max_lat + pad_lat)
    w_lon = min_lon - pad_lon
    e_lon = max_lon + pad_lon

    dlon = max(e_lon - w_lon, 1e-4)
    zx = math.log2((420.0 * 360.0) / (256.0 * dlon))
    merc_n = math.log(math.tan(math.pi / 4.0 + math.radians(n_lat) / 2.0))
    merc_s = math.log(math.tan(math.pi / 4.0 + math.radians(s_lat) / 2.0))
    dy_merc = max(abs(merc_n - merc_s) / (2.0 * math.pi), 1e-7)
    zy = math.log2(250.0 / (256.0 * dy_merc))
    dyn_zoom = math.floor(max(3.0, min(float(MAX_AUTO_ZOOM), min(zx, zy))) * 4.0) / 4.0
    bounds_sw_ne = [[s_lat, w_lon], [n_lat, e_lon]]
    return [c_lat, c_lon], dyn_zoom, bounds_sw_ne

ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
ESRI_DARK = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
GOOGLE_SAT = "https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}"
GOOGLE_HYB = "https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}"

AZULES = [(0, (190, 230, 255)), (0.3, (60, 160, 255)), (0.65, (20, 70, 200)), (1, (90, 20, 140))]
CALIDOS = [(0, (255, 255, 178)), (0.4, (253, 141, 60)), (0.7, (227, 26, 28)), (1, (128, 0, 38))]
VERDES = [(0, (247, 252, 185)), (0.5, (120, 198, 121)), (1, (0, 90, 50))]
TERRENO = [(0, (40, 90, 60)), (0.35, (180, 200, 110)), (0.7, (190, 150, 100)), (1, (245, 245, 245))]
HUMEDAD = [(0, (180, 110, 40)), (0.5, (230, 230, 160)), (1, (30, 100, 200))]
CLASES = {1: (120, 200, 255), 2: (30, 110, 255), 3: (150, 30, 200)}
CLASES_TXT = {1: "Light", 2: "Moderate", 3: "Severe"}

# name -> (key in results, anchors, unit, vmin, vmax ('auto' = 98th percentile), hide values <=)
CAPAS = {
    "💧 Accumulated water depth (mm)": ("lamina", AZULES, "mm", 0, "auto", 0.05),
    "🚨 Ponding zones (classes)": ("categoria", None, "", 0, 3, None),
    "🌊 Generated runoff (mm)": ("escorrentia", CALIDOS, "mm", 0, "auto", None),
    "⬇️ Infiltration (mm)": ("infiltracion", AZULES, "mm", 0, "auto", None),
    "🔄 Subsurface flow / Interflow (mm)": ("interflow", AZULES, "mm", 0, "auto", 0.02),
    "⚓ Estimated water table depth (m)": ("prof_napa_m", HUMEDAD, "m", 0.3, 4.0, None),
    "🌱 Final soil moisture (% AWC)": ("humedad1_pct", HUMEDAD, "%", 0, 100, None),
    "📈 Curve number (CN)": ("cn", CALIDOS, "", 30, 98, None),
    "⛰️ Slope (%)": ("pendiente", CALIDOS, "%", 0, "auto", None),
    "🗻 Elevation (m)": ("dem", TERRENO, "m", "auto0", "auto", None),
    "🌿 NDVI": ("ndvi", VERDES, "", 0, 0.9, None),
    "💦 NDWI": ("ndwi", HUMEDAD, "", -0.6, 0.3, None),
}


def mapa_base(centro=None, zoom=None, dibujo=False, satelite_primero=False, aoi=None):
    """Folium map with satellite/dark basemaps dynamically fitted to the total bounding box of `aoi` (or safe fallback)."""
    dyn_c, dyn_z, bounds_sw_ne = encuadre_geometria(
        aoi, fallback_centro=centro or FALLBACK_CENTRO, fallback_zoom=zoom or FALLBACK_ZOOM
    )
    m = folium.Map(location=dyn_c, zoom_start=dyn_z, tiles=None, control_scale=True, zoom_snap=0.25, zoom_delta=0.5)
    if bounds_sw_ne is not None:
        aplicar_auto_fit(m, bounds_sw_ne)
    oscuro = dict(tiles=ESRI_DARK, attr="Esri", name="Dark", show=not satelite_primero)
    gsat = dict(tiles=GOOGLE_SAT, attr="Google Satellite", name="Google Satellite", show=False)
    ghyb = dict(tiles=GOOGLE_HYB, attr="Google Hybrid", name="Google Hybrid", show=False)
    sat = dict(tiles=ESRI, attr="Esri World Imagery", name="Esri Satellite", show=satelite_primero)
    for cfg in ([oscuro, gsat, ghyb, sat] if satelite_primero else [sat, gsat, ghyb, oscuro]):
        folium.TileLayer(**cfg).add_to(m)
    if dibujo:
        plugins.Draw(export=False, draw_options={
            "polygon": True, "rectangle": True, "polyline": False,
            "circle": False, "marker": False, "circlemarker": False}).add_to(m)
    return m


def _color_y_grosor_subcuenca(val, vmin, vmax):
    """Returns (color_hex, border_width_px) proportional to the hydrological magnitude of the subwatershed."""
    t = float(np.clip((val - vmin) / (vmax - vmin + 1e-6), 0.0, 1.0)) if vmax > vmin else 0.55
    pos = [a[0] for a in CALIDOS]
    rgb = [int(np.interp(t, pos, [a[1][k] for a in CALIDOS])) for k in range(3)]
    grosor = round(2.2 + 3.8 * t, 2)  # 2.2 px to 6.0 px depending on magnitude
    return _hex(rgb), grosor


def agregar_red_drenaje(m, red_drenaje, criterio_grosor="grosor_px"):
    """Overlays the drainage network (HydroSHEDS / NHD / DEM D8 / Local) with variable width according to hierarchy/discharge/accumulation."""
    if not red_drenaje or not red_drenaje.get("features_geojson"):
        return
    feats = red_drenaje["features_geojson"].get("features", [])
    if not feats:
        return
    folium.GeoJson(
        red_drenaje["features_geojson"],
        name=f"Drainage network ({red_drenaje.get('fuente', 'HydroSHEDS')})",
        style_function=lambda f, cg=criterio_grosor: {
            "color": f.get("properties", {}).get("color", "#00b4d8"),
            "weight": float(f.get("properties", {}).get(cg, f.get("properties", {}).get("grosor_px", 2.5))),
            "opacity": 0.92,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=["nombre", "orden", "descarga_cms", "acumulacion", "longitud_km", "fuente"],
            aliases=["Channel:", "Hierarchy / Order:", "Mean discharge (m³/s):", "Drained area / Accum. (km²):", "Length (km):", "Source:"],
        ),
    ).add_to(m)


def agregar_aoi(m, geom, cuenca_geom=None, cuenca_meta=None, campo_metrica=None, etiqueta_metrica=None, ajustar_vista=True):
    """
    Outline of the AOI and, optionally, hydrological subwatersheds, automatically fitting `fit_bounds`
    to the total bounding box of the displayed domain.
    """
    if ajustar_vista and hasattr(m, "fit_bounds"):
        _, _, bounds_sw_ne = encuadre_geometria([geom, cuenca_geom, cuenca_meta])
        if bounds_sw_ne is not None:
            aplicar_auto_fit(m, bounds_sw_ne)
    if cuenca_meta and isinstance(cuenca_meta, dict) and cuenca_meta.get("features_geojson"):
        feats = cuenca_meta["features_geojson"].get("features", [])
        usar_mag = campo_metrica and feats and (campo_metrica in feats[0].get("properties", {}))
        if usar_mag:
            vals = [float(f["properties"].get(campo_metrica, 0.0)) for f in feats]
            vmin, vmax = min(vals), max(vals)
            for f in feats:
                v = float(f["properties"].get(campo_metrica, 0.0))
                c_hex, w_px = _color_y_grosor_subcuenca(v, vmin, vmax)
                f["properties"]["_color_mag"] = c_hex
                f["properties"]["_weight_mag"] = w_px
                f["properties"]["_val_activo"] = round(v, 2)

            campos_tt = ["huc", "nombre", "area_ha", "_val_activo", "lamina_mean_mm", "lamina_max_mm", "escorrentia_mean_mm"]
            alias_tt = [
                "HUC code:", "Subwatershed:", "Area (ha):",
                f"{etiqueta_metrica or campo_metrica}:",
                "Mean depth (mm):", "Max. depth (mm):", "Mean runoff (mm):",
            ]
            folium.GeoJson(
                cuenca_meta["features_geojson"],
                name=f"Subwatersheds by magnitude ({etiqueta_metrica or campo_metrica})",
                style_function=lambda f: {
                    "color": f["properties"].get("_color_mag", "#ff9f43"),
                    "weight": float(f["properties"].get("_weight_mag", 3.5)),
                    "fillColor": f["properties"].get("_color_mag", "#ff9f43"),
                    "fillOpacity": 0.14,
                },
                tooltip=folium.GeoJsonTooltip(fields=campos_tt, aliases=alias_tt),
            ).add_to(m)
        else:
            folium.GeoJson(
                cuenca_meta["features_geojson"],
                name=f"Subwatershed ({cuenca_meta.get('nivel', 'WBD')}: {cuenca_meta.get('huc_codigo', '')})",
                style_function=lambda _: {
                    "color": "#2f9bff", "weight": 2.4, "dashArray": "6, 4",
                    "fillColor": "#2f9bff", "fillOpacity": 0.07,
                },
                tooltip=folium.GeoJsonTooltip(
                    fields=["huc", "nombre", "area_ha", "states"],
                    aliases=["HUC code:", "Subwatershed:", "Area (ha):", "State(s):"],
                ),
            ).add_to(m)
    elif cuenca_geom:
        try:
            from shapely.geometry import mapping, shape
            borde_cuenca = mapping(shape(cuenca_geom).boundary)
        except Exception:
            borde_cuenca = cuenca_geom
        folium.GeoJson(
            {"type": "Feature", "properties": {}, "geometry": borde_cuenca},
            name="Contributing zonal watershed",
            interactive=False,
            style_function=lambda _: {
                "color": "#2f9bff", "weight": 2.4, "dashArray": "6, 4",
                "fill": False, "fillOpacity": 0, "interactive": False,
            },
        ).add_to(m)

    # Draw the AOI boundary only as a perimeter line (LineString/MultiLineString) with a double high-contrast
    # stroke and interactive=False: this way the AOI boundaries look crisp above any
    # thematic layer (such as soil Map Units) without ever intercepting the cursor inside the field.
    try:
        from shapely.geometry import mapping, shape
        borde_aoi = mapping(shape(geom).boundary)
    except Exception:
        borde_aoi = geom

    folium.GeoJson(
        {"type": "Feature", "properties": {}, "geometry": borde_aoi},
        name="AOI (halo)",
        control=False,
        interactive=False,
        style_function=lambda _: {
            "color": "#0b1320", "weight": 6.0, "opacity": 0.85,
            "fill": False, "fillOpacity": 0, "interactive": False,
        },
    ).add_to(m)
    folium.GeoJson(
        {"type": "Feature", "properties": {}, "geometry": borde_aoi},
        name="AOI (Main field)",
        interactive=False,
        style_function=lambda _: {
            "color": "#00ff9d", "weight": 3.4, "opacity": 1.0, "dashArray": "7, 4",
            "fill": False, "fillOpacity": 0, "interactive": False,
        },
    ).add_to(m)


def colorear(arr, vmin, vmax, anclas, alpha, oculta_menor=None):
    """Converts an array into an RGBA image with a continuous gradient."""
    t = np.nan_to_num(np.clip((arr - vmin) / (vmax - vmin + 1e-9), 0, 1))
    pos = [a[0] for a in anclas]
    rgb = np.stack([np.interp(t, pos, [a[1][k] for a in anclas]) for k in range(3)], -1)
    rgba = np.dstack([rgb, np.full(arr.shape, 255.0 * alpha)])
    inval = ~np.isfinite(arr)
    if oculta_menor is not None:
        inval |= arr <= oculta_menor
    rgba[inval, 3] = 0
    return rgba.astype(np.uint8)


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c)


def _preparar_rgba_capa(res, nombre_capa, opacidad, recortar_aoi=True, arr_override=None):
    """Prepares the RGBA matrix and the scale metadata for a thematic variable of `CAPAS`."""
    clave, anclas, unidad, vmin, vmax, oculta = CAPAS[nombre_capa]
    a = res["arrays"]
    campos = {**a, "dem": res["dem"], "ndvi": res["ndvi"], "ndwi": res["ndwi"],
              "humedad1_pct": a["humedad1"] * 100.0}
    arr = (arr_override if arr_override is not None else campos[clave]).astype(float).copy()
    mask = res["mascara"] if recortar_aoi else res.get("mascara_dominio", res["mascara"])
    arr[~mask] = np.nan
    if vmax == "auto":
        v = arr[np.isfinite(arr)]
        vmax = max(float(np.percentile(v, 98)) if v.size else 1.0, 1e-3)
    if vmin == "auto0":
        v = arr[np.isfinite(arr)]
        vmin = float(v.min()) if v.size else 0.0
        vmax = float(v.max()) if v.size else 1.0

    if clave == "categoria":
        rgba = np.zeros(arr.shape + (4,), np.uint8)
        for k, col in CLASES.items():
            sel = (arr == k)
            rgba[sel] = [*col, int(255 * opacidad)]
    else:
        rgba = colorear(arr, vmin, vmax, anclas, opacidad, oculta)
    return dict(clave=clave, anclas=anclas, unidad=unidad, vmin=vmin, vmax=vmax, rgba=rgba, arr=arr)


def _html_leyenda_compacta(nombre_capa, info_capa, umbral, lado="left", etiqueta_panel=None):
    """Builds a floating HTML legend for a thematic layer (left or right)."""
    pos_css = "left:12px;" if lado == "left" else "right:12px;"
    titulo_base = nombre_capa.split(" ", 1)[1] if " " in nombre_capa else nombre_capa
    encabezado = f"<div style='color:#00f5d4;font-weight:700;font-size:11px;margin-bottom:2px'>{etiqueta_panel}</div>" if etiqueta_panel else ""
    if info_capa["clave"] == "categoria":
        filas = "".join(
            f"<div><span style='background:{_hex(c)};display:inline-block;width:13px;height:13px;"
            f"margin-right:6px;border-radius:3px;vertical-align:middle'></span>{CLASES_TXT[k]}</div>"
            for k, c in CLASES.items()
        )
        return (
            f"<div style='position:fixed;bottom:28px;{pos_css}z-index:9999;background:rgba(13,23,39,.92);"
            f"color:#dce6f2;padding:8px 12px;border-radius:8px;font-size:12px;border:1px solid #1f3350;"
            f"box-shadow:0 2px 8px rgba(0,0,0,.45)'>"
            f"{encabezado}<b>{titulo_base}</b> (threshold {umbral:g} mm)<br>{filas}</div>"
        )
    anclas = info_capa["anclas"]
    vmin, vmax = float(info_capa["vmin"]), float(info_capa["vmax"])
    stops = ", ".join(f"{_hex(c)} {int(round(p * 100))}%" for p, c in anclas)
    v_med = 0.5 * (vmin + vmax)
    fmt = ".2f" if (vmax - vmin) < 2.0 else (".1f" if (vmax - vmin) < 25.0 else ".0f")
    return (
        f"<div style='position:fixed;bottom:28px;{pos_css}z-index:9999;background:rgba(13,23,39,.92);"
        f"color:#dce6f2;padding:8px 12px;border-radius:8px;font-size:11.5px;border:1px solid #1f3350;"
        f"min-width:190px;box-shadow:0 2px 8px rgba(0,0,0,.45)'>"
        f"{encabezado}<b>{titulo_base}</b>"
        f"<div style='height:10px;border-radius:4px;margin:5px 0 3px 0;background:linear-gradient(90deg, {stops});"
        f"border:1px solid rgba(255,255,255,.2)'></div>"
        f"<div style='display:flex;justify-content:space-between;font-size:10.5px;color:#b8c7dc'>"
        f"<span>{vmin:{fmt}}</span><span>{v_med:{fmt}}</span><span>{vmax:{fmt}}</span></div></div>"
    )


def mapa_resultado(res, nombre_capa, opacidad, aoi_geom, umbral, cuenca_geom=None, cuenca_meta=None,
                   recortar_aoi=True, arr_override=None, campo_metrica_sub=None, etiqueta_metrica_sub=None,
                   red_drenaje=None, criterio_grosor_red="grosor_px", s2_rgb=None, s2_fecha=None):
    """2D thematic map of a result variable, Sentinel-2 image of the available date, subwatersheds and drainage network."""
    info = _preparar_rgba_capa(res, nombre_capa, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override)
    clave, anclas, vmin, vmax, rgba = info["clave"], info["anclas"], info["vmin"], info["vmax"], info["rgba"]

    objetos_encuadre = [aoi_geom] if (recortar_aoi and cuenca_geom is None and cuenca_meta is None) else [aoi_geom, cuenca_geom, cuenca_meta, res.get("bounds")]
    m = mapa_base(satelite_primero=True, aoi=objetos_encuadre)
    if s2_rgb is not None and s2_rgb.ndim == 3:
        etq_s2 = f"🛰️ Sentinel-2 ({s2_fecha})" if s2_fecha else "🛰️ Sentinel-2 (event date)"
        folium.raster_layers.ImageOverlay(
            image=s2_rgb, bounds=res["bounds"], name=etq_s2,
            opacity=1.0, origin="upper", interactive=False, show=True,
        ).add_to(m)
    folium.raster_layers.ImageOverlay(image=rgba, bounds=res["bounds"], name=nombre_capa,
                                      opacity=1.0, origin="upper", interactive=False).add_to(m)
    agregar_aoi(
        m, aoi_geom,
        cuenca_geom=cuenca_geom,
        cuenca_meta=cuenca_meta,
        campo_metrica=campo_metrica_sub,
        etiqueta_metrica=etiqueta_metrica_sub,
        ajustar_vista=False,
    )
    if red_drenaje is not None:
        agregar_red_drenaje(m, red_drenaje, criterio_grosor=criterio_grosor_red)
    if clave == "categoria":
        m.get_root().html.add_child(folium.Element(_html_leyenda_compacta(nombre_capa, info, umbral, lado="left")))
    else:
        idx = [vmin + p * (vmax - vmin) for p, _ in anclas]
        cmap = bcm.LinearColormap([_hex(c) for _, c in anclas], index=idx, vmin=vmin, vmax=vmax,
                                  caption=f"{nombre_capa.split(' ', 1)[1]}")
        cmap.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    return m


def mapa_comparativo_2d(res, capa_izq, capa_der, opacidad, aoi_geom, umbral, cuenca_geom=None, cuenca_meta=None,
                        recortar_aoi=True, arr_override_izq=None, arr_override_der=None,
                        campo_metrica_sub=None, etiqueta_metrica_sub=None,
                        red_drenaje=None, criterio_grosor_red="grosor_px", s2_rgb=None, s2_fecha=None,
                        subtitulo_izq=None, subtitulo_der=None):
    """Synchronized comparison map (`DualMap`) to contrast two thematic maps from `CAPAS` with linked zoom and panning."""
    info_izq = _preparar_rgba_capa(res, capa_izq, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override_izq)
    info_der = _preparar_rgba_capa(res, capa_der, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override_der)

    objetos_encuadre = [aoi_geom] if (recortar_aoi and cuenca_geom is None and cuenca_meta is None) else [aoi_geom, cuenca_geom, cuenca_meta, res.get("bounds")]
    dyn_c, dyn_z, bounds_sw_ne = encuadre_geometria(objetos_encuadre)
    dm = plugins.DualMap(location=dyn_c, zoom_start=dyn_z, tiles=None, control_scale=True)
    if bounds_sw_ne is not None:
        aplicar_auto_fit(dm, bounds_sw_ne)

    for sub_m, nom_capa, info_c in ((dm.m1, capa_izq, info_izq), (dm.m2, capa_der, info_der)):
        oscuro = dict(tiles=ESRI_DARK, attr="Esri", name="Dark", show=False)
        gsat = dict(tiles=GOOGLE_SAT, attr="Google Satellite", name="Google Satellite", show=False)
        ghyb = dict(tiles=GOOGLE_HYB, attr="Google Hybrid", name="Google Hybrid", show=False)
        sat = dict(tiles=ESRI, attr="Esri World Imagery", name="Esri Satellite", show=True)
        for cfg in (oscuro, gsat, ghyb, sat):
            folium.TileLayer(**cfg).add_to(sub_m)
        if s2_rgb is not None and s2_rgb.ndim == 3:
            etq_s2 = f"🛰️ Sentinel-2 ({s2_fecha})" if s2_fecha else "🛰️ Sentinel-2 (event date)"
            folium.raster_layers.ImageOverlay(
                image=s2_rgb, bounds=res["bounds"], name=etq_s2,
                opacity=1.0, origin="upper", interactive=False, show=True,
            ).add_to(sub_m)
        folium.raster_layers.ImageOverlay(
            image=info_c["rgba"], bounds=res["bounds"], name=nom_capa,
            opacity=1.0, origin="upper", interactive=False,
        ).add_to(sub_m)
        agregar_aoi(
            sub_m, aoi_geom,
            cuenca_geom=cuenca_geom,
            cuenca_meta=cuenca_meta,
            campo_metrica=campo_metrica_sub,
            etiqueta_metrica=etiqueta_metrica_sub,
            ajustar_vista=False,
        )
        if red_drenaje is not None:
            agregar_red_drenaje(sub_m, red_drenaje, criterio_grosor=criterio_grosor_red)
        folium.LayerControl(collapsed=True).add_to(sub_m)

    etq_i = f"Map 1 · {subtitulo_izq}" if subtitulo_izq else "Map 1"
    etq_d = f"Map 2 · {subtitulo_der}" if subtitulo_der else "Map 2"
    dm.get_root().html.add_child(folium.Element(_html_leyenda_compacta(capa_izq, info_izq, umbral, lado="left", etiqueta_panel=etq_i)))
    dm.get_root().html.add_child(folium.Element(_html_leyenda_compacta(capa_der, info_der, umbral, lado="right", etiqueta_panel=etq_d)))
    return dm


def construir_mapa_2d_panel(
    res,
    nombre_capa,
    opacidad,
    aoi_geom,
    umbral,
    cuenca_geom=None,
    cuenca_meta=None,
    recortar_aoi=True,
    arr_override=None,
    campo_metrica_sub=None,
    etiqueta_metrica_sub=None,
    red_drenaje=None,
    criterio_grosor_red="grosor_px",
    s2_rgb=None,
    s2_fecha=None,
    etiqueta_panel=None,
    habilitar_dibujo=False,
    items_semilla=None,
    color_dibujo="#00f5d4",
    grosor_dibujo=4,
    habilitar_medicion=True,
    agregar_layer_control=True,
):
    """
    Builds a standalone `folium.Map` instance for one panel of the 2D comparison view
    (never mutating or sharing a Map object across panels).
    Supports `folium.plugins.Draw` (seeded with editable persisted shapes) and `folium.plugins.MeasureControl`.
    """
    from .draw_measure import poblar_feature_group_editable

    info = _preparar_rgba_capa(res, nombre_capa, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override)
    objetos_encuadre = [aoi_geom] if (recortar_aoi and cuenca_geom is None and cuenca_meta is None) else [aoi_geom, cuenca_geom, cuenca_meta, res.get("bounds")]
    m = mapa_base(satelite_primero=True, aoi=objetos_encuadre)

    if s2_rgb is not None and s2_rgb.ndim == 3:
        etq_s2 = f"🛰️ Sentinel-2 ({s2_fecha})" if s2_fecha else "🛰️ Sentinel-2 (event date)"
        folium.raster_layers.ImageOverlay(
            image=s2_rgb, bounds=res["bounds"], name=etq_s2,
            opacity=1.0, origin="upper", interactive=False, show=True,
        ).add_to(m)

    folium.raster_layers.ImageOverlay(
        image=info["rgba"], bounds=res["bounds"], name=nombre_capa,
        opacity=1.0, origin="upper", interactive=False,
    ).add_to(m)

    agregar_aoi(
        m, aoi_geom,
        cuenca_geom=cuenca_geom,
        cuenca_meta=cuenca_meta,
        campo_metrica=campo_metrica_sub,
        etiqueta_metrica=etiqueta_metrica_sub,
        ajustar_vista=False,
    )
    if red_drenaje is not None:
        agregar_red_drenaje(m, red_drenaje, criterio_grosor=criterio_grosor_red)

    if habilitar_dibujo:
        fg_edit = folium.FeatureGroup(name="✏️ Drawn Geometries (Editable)", show=True)
        poblar_feature_group_editable(fg_edit, items_semilla or [])
        fg_edit.add_to(m)

        shape_opts = {
            "color": str(color_dibujo),
            "weight": int(grosor_dibujo),
            "opacity": 0.95,
            "fillColor": str(color_dibujo),
            "fillOpacity": 0.22,
        }
        line_opts = {
            "color": str(color_dibujo),
            "weight": int(grosor_dibujo),
            "opacity": 0.95,
        }
        plugins.Draw(
            export=False,
            feature_group=fg_edit,
            position="topleft",
            show_geometry_on_click=False,
            draw_options={
                "polyline": {"allowIntersection": True, "metric": True, "shapeOptions": line_opts},
                "polygon": {"allowIntersection": False, "showArea": True, "metric": True, "shapeOptions": shape_opts},
                "rectangle": {"showArea": True, "metric": True, "shapeOptions": shape_opts},
                "marker": True,
                "circle": False,
                "circlemarker": False,
            },
            edit_options={"edit": True, "remove": True},
        ).add_to(m)

    if habilitar_medicion:
        plugins.MeasureControl(
            position="topright",
            primary_length_unit="meters",
            secondary_length_unit="kilometers",
            primary_area_unit="hectares",
            secondary_area_unit="sqmeters",
            active_color="#00f5d4",
            completed_color="#ffbe0b",
        ).add_to(m)

    if agregar_layer_control:
        folium.LayerControl(position="bottomright", collapsed=True).add_to(m)
    m.get_root().html.add_child(
        folium.Element(_html_leyenda_compacta(nombre_capa, info, umbral, lado="left", etiqueta_panel=etiqueta_panel))
    )
    return m
