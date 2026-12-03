"""Shared Folium maps (with support for Google Satellite, Google Hybrid, Esri World Imagery and DualMap)."""
import math
import folium
from folium import plugins
from branca.element import MacroElement, Template

ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
OSCURO = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
GOOGLE_SAT = "https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}"
GOOGLE_HYB = "https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}"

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


def _extraer_bbox_item(item):
    """Extract `(min_lon, min_lat, max_lon, max_lat)` from an AOI dict, GeoJSON, Shapely geom, or GeoDataFrame."""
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
            return _extraer_bbox_item(item["geom"])
        if item.get("type") == "FeatureCollection":
            cajas = [_extraer_bbox_item(f) for f in item.get("features", [])]
            cajas = [c for c in cajas if c is not None]
            if not cajas:
                return None
            return min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas)
        if item.get("type") == "Feature" and item.get("geometry"):
            return _extraer_bbox_item(item["geometry"])
        if "type" in item and "coordinates" in item:
            shp = shape(item)
            return shp.bounds if not shp.is_empty else None
    if isinstance(item, (list, tuple)):
        cajas = [_extraer_bbox_item(x) for x in item]
        cajas = [c for c in cajas if c is not None]
        if cajas:
            return min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas)
    return None


def encuadre_geometria(aoi_o_geom=None, pad_frac=0.20, fallback_centro=None, fallback_zoom=FALLBACK_ZOOM):
    """
    Dynamically compute the total bounding box, center, conservative Web-Mercator zoom,
    and padded `[[min_lat, min_lon], [max_lat, max_lon]]` bounds for Folium.
    """
    bbox = _extraer_bbox_item(aoi_o_geom)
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


def mapa_base(centro=None, zoom=None, dibujo=False, base_preferida="Esri World Imagery", aoi=None):
    """
    Satellite base (Google Satellite, Google Hybrid, Esri World Imagery) + dark;
    dynamically fits map bounds and zoom to the total bounding box of `aoi` when present.
    """
    dyn_c, dyn_z, bounds_sw_ne = encuadre_geometria(
        aoi, fallback_centro=centro or FALLBACK_CENTRO, fallback_zoom=zoom or FALLBACK_ZOOM
    )
    m = folium.Map(location=dyn_c, zoom_start=dyn_z, tiles=None, control_scale=True, zoom_snap=0.25, zoom_delta=0.5)
    if bounds_sw_ne is not None:
        aplicar_auto_fit(m, bounds_sw_ne)
    pref = str(base_preferida).lower()
    show_google = "google" in pref and "hyb" not in pref and "híb" not in pref
    show_hyb = "hyb" in pref or "híb" in pref
    show_oscuro = "oscur" in pref or "dark" in pref
    show_esri = not (show_google or show_hyb or show_oscuro)

    folium.TileLayer(tiles=OSCURO, attr="Esri", name="Dark", show=show_oscuro).add_to(m)
    folium.TileLayer(tiles=GOOGLE_HYB, attr="Google Hybrid", name="Google Hybrid", show=show_hyb).add_to(m)
    folium.TileLayer(tiles=GOOGLE_SAT, attr="Google Satellite", name="Google Satellite", show=show_google).add_to(m)
    folium.TileLayer(tiles=ESRI, attr="Esri World Imagery", name="Esri World Imagery", show=show_esri).add_to(m)
    if dibujo:
        plugins.Draw(export=False, draw_options={"polygon": True, "rectangle": True, "polyline": False,
                                                 "circle": False, "marker": False, "circlemarker": False}).add_to(m)
    return m


def agregar_aoi(m, geom, nombre="AOI boundary", ajustar_vista=True):
    """
    Draws the AOI outline only as a perimeter line (LineString/MultiLineString) with a double high-contrast
    stroke and `interactive=False`, and automatically fits map bounds to its envelope.
    """
    from shapely.geometry import mapping, shape

    if ajustar_vista and hasattr(m, "fit_bounds"):
        _, _, bounds_sw_ne = encuadre_geometria(geom)
        if bounds_sw_ne is not None:
            aplicar_auto_fit(m, bounds_sw_ne)

    try:
        borde_geom = mapping(shape(geom).boundary)
    except Exception:
        borde_geom = geom

    # Dark outer halo for contrast over any texture color or satellite
    folium.GeoJson(
        {"type": "Feature", "properties": {}, "geometry": borde_geom},
        name=f"{nombre} (halo)",
        control=False,
        interactive=False,
        style_function=lambda _: {
            "color": "#0b1320",
            "weight": 6.0,
            "opacity": 0.85,
            "fill": False,
            "fillOpacity": 0,
            "interactive": False,
        },
    ).add_to(m)
    # Bright main line on top of the thematic layers
    folium.GeoJson(
        {"type": "Feature", "properties": {}, "geometry": borde_geom},
        name=nombre,
        interactive=False,
        style_function=lambda _: {
            "color": "#00ff9d",
            "weight": 3.4,
            "opacity": 1.0,
            "dashArray": "7, 4",
            "fill": False,
            "fillOpacity": 0,
            "interactive": False,
        },
    ).add_to(m)


def mapa_dual_comparativo(centro=None, zoom=None, aoi_geom=None, cfg_izq=None, cfg_der=None, base_preferida="Google Satellite"):
    """
    Builds a synchronized side-by-side DualMap viewer to compare two dates and/or two satellite layers,
    dynamically fitting bounds and zoom to `aoi_geom`.
    """
    cfg_izq = cfg_izq or {}
    cfg_der = cfg_der or {}
    dyn_c, dyn_z, bounds_sw_ne = encuadre_geometria(
        aoi_geom, fallback_centro=centro or FALLBACK_CENTRO, fallback_zoom=zoom or FALLBACK_ZOOM
    )
    m = plugins.DualMap(location=dyn_c, zoom_start=dyn_z, tiles=None)
    if bounds_sw_ne is not None:
        aplicar_auto_fit(m, bounds_sw_ne)
    pref = str(base_preferida).lower()
    usar_google = "google" in pref

    for sub_m in (m.m1, m.m2):
        folium.TileLayer(tiles=OSCURO, attr="Esri", name="Dark", show=False).add_to(sub_m)
        folium.TileLayer(tiles=ESRI, attr="Esri World Imagery", name="Esri World Imagery", show=not usar_google).add_to(sub_m)
        folium.TileLayer(tiles=GOOGLE_SAT, attr="Google Satellite", name="Google Satellite", show=usar_google).add_to(sub_m)

    for sub_m, cfg in ((m.m1, cfg_izq), (m.m2, cfg_der)):
        if cfg.get("url_rgb") and cfg.get("url_rgb") != cfg.get("url_capa"):
            folium.TileLayer(
                tiles=cfg["url_rgb"],
                attr="Sentinel-2 / Landsat RGB",
                name=cfg.get("nombre_rgb", "RGB Date"),
                overlay=True,
                show=False,
                opacity=1.0,
            ).add_to(sub_m)
        if cfg.get("url_capa"):
            folium.TileLayer(
                tiles=cfg["url_capa"],
                attr="Google Earth Engine",
                name=cfg.get("nombre_capa", "Layer"),
                overlay=True,
                show=True,
                opacity=float(cfg.get("opacidad", 0.85)),
            ).add_to(sub_m)
        if aoi_geom:
            folium.GeoJson(
                {"type": "Feature", "properties": {}, "geometry": aoi_geom},
                name="AOI",
                style_function=lambda _: {"color": "#2fd4a7", "weight": 2.5, "dashArray": "6,4", "fillOpacity": 0},
            ).add_to(sub_m)

    folium.LayerControl(collapsed=True).add_to(m)
    return m


def leyenda_gradiente_html(titulo, palette, val_min, val_max, unidad=""):
    """Generates floating gradient color legend HTML matching `02_Climate_Analyzer`."""
    gradient = ", ".join(palette)
    mid = (float(val_min) + float(val_max)) / 2.0
    fmt = "+.0f" if float(val_min) < 0 else ".0f"
    suf = f" {unidad}" if unidad else ""
    return f"""
    <div style="
        position: fixed; bottom: 40px; left: 40px; z-index: 9999;
        background: rgba(13,21,32,0.88); border-radius: 8px;
        padding: 10px 16px; font-family: sans-serif; min-width: 195px;
        border: 1px solid #1a2d42;
    ">
      <div style="color:#d4e2f0; font-size:12px; font-weight:600; margin-bottom:6px;">
        {titulo}
      </div>
      <div style="
        height: 14px; border-radius: 4px; width: 100%;
        background: linear-gradient(to right, {gradient});
        margin-bottom: 4px;
      "></div>
      <div style="display:flex; justify-content:space-between;
                  color:#7a99b8; font-size:10px; gap:8px;">
        <span>{val_min:{fmt}}{suf}</span>
        <span>{mid:{fmt}}{suf}</span>
        <span>{val_max:{fmt}}{suf}</span>
      </div>
    </div>
    """


def mapa_tematico_clima(
    aoi,
    tile_url,
    nombre_capa,
    palette,
    val_min,
    val_max,
    titulo_leyenda,
    unidad="",
    capas_extra=None,
    opacidad=0.85,
):
    """
    Builds a Folium climate/event thematic map identical in style to `02_Climate_Analyzer`
    (Esri World Imagery basemap + GEE raster tile layer + optional extra layers + AOI boundary + gradient legend),
    dynamically framed to the AOI's bounding box.
    """
    m = mapa_base(base_preferida="Esri World Imagery", aoi=aoi)

    if tile_url:
        folium.TileLayer(
            tiles=tile_url,
            attr="Google Earth Engine",
            name=nombre_capa,
            overlay=True,
            show=True,
            opacity=float(opacidad),
        ).add_to(m)

    if capas_extra:
        for capa in capas_extra:
            if capa.get("tile_url"):
                folium.TileLayer(
                    tiles=capa["tile_url"],
                    attr="Google Earth Engine",
                    name=capa.get("nombre", "Extra layer"),
                    overlay=True,
                    show=False,
                    opacity=float(opacidad),
                ).add_to(m)

    geom = aoi.get("geom") if isinstance(aoi, dict) else aoi
    if geom:
        agregar_aoi(m, geom, nombre="AOI boundary", ajustar_vista=True)

    if palette:
        m.get_root().html.add_child(
            folium.Element(leyenda_gradiente_html(titulo_leyenda, palette, val_min, val_max, unidad))
        )

    folium.LayerControl(collapsed=False).add_to(m)
    return m


def exportar_mapa_html(mapa) -> bytes:
    """Exports a Folium map as HTML bytes for `st.download_button`."""
    from io import BytesIO

    buf = BytesIO()
    mapa.save(buf, close_file=False)
    return buf.getvalue()
