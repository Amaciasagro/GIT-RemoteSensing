# ============================================================
# map_utils.py — Mapas Folium + utilidades espaciales
# ============================================================

import math
import folium
from folium.plugins import Draw
from branca.element import MacroElement, Template
import json, io, zipfile, tempfile, os
import geopandas as gpd
from shapely.geometry import shape, mapping
from shapely.ops import unary_union
from config import COLORES_LOTES, DARK_BG

FALLBACK_CENTER = [-32.0, -63.0]
FALLBACK_ZOOM = 5
MAX_AUTO_ZOOM = 16
FIT_PADDING_PX = (48, 48)


class _AutoFitBounds(MacroElement):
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
                    var ro = new ResizeObserver(function() { fitNow(); if (done) ro.disconnect(); });
                    ro.observe(m.getContainer());
                }
                setTimeout(fitNow, 120);
                setTimeout(fitNow, 400);
            })();
            {% endmacro %}
            """
        )


def _aplicar_auto_fit(m, bounds_sw_ne):
    if bounds_sw_ne is None or m is None:
        return
    m.fit_bounds(bounds_sw_ne, padding=FIT_PADDING_PX, max_zoom=MAX_AUTO_ZOOM)
    _AutoFitBounds(bounds_sw_ne).add_to(m)


def encuadre_lotes(
    lotes: list | None,
    pad_frac: float = 0.20,
    fallback_center: list | None = None,
    fallback_zoom: int = FALLBACK_ZOOM,
) -> tuple[list, float, list | None]:
    """
    Calcula dinámicamente la envolvente total (bounding box) de uno o múltiples lotes,
    retornando `(centro_dinamico, zoom_dinamico, bounds_sw_ne_con_margen)`.
    """
    geoms = [shape(l["geom"]) for l in (lotes or []) if l.get("geom")]
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return list(fallback_center or FALLBACK_CENTER), int(fallback_zoom), None
    union = unary_union(geoms) if len(geoms) > 1 else geoms[0]
    min_lon, min_lat, max_lon, max_lat = union.bounds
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


# ════════════════════════════════════════════════════════════
# MAPA BASE
# ════════════════════════════════════════════════════════════
def build_mapa(
    center: list | None = None,
    zoom: int | None = None,
    lotes: list | None = None,   # [{"nombre": str, "geom": dict, "color": str}]
    allow_draw: bool = False,
) -> folium.Map:
    """
    Construye un mapa Folium con imagen satelital ajustado dinámicamente a la envolvente de `lotes`.
    """
    dyn_center, dyn_zoom, bounds_sw_ne = encuadre_lotes(
        lotes, fallback_center=center or FALLBACK_CENTER, fallback_zoom=zoom or FALLBACK_ZOOM
    )
    m = folium.Map(location=dyn_center, zoom_start=dyn_zoom, tiles=None, zoom_snap=0.25, zoom_delta=0.5)
    if bounds_sw_ne is not None:
        _aplicar_auto_fit(m, bounds_sw_ne)
    folium.TileLayer(
        tiles=(
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ),
        attr="Esri", name="Satélite (Esri)", show=True,
    ).add_to(m)

    if lotes:
        for lote in lotes:
            geom  = lote.get("geom")
            color = lote.get("color", "#f1c40f")
            nombre = lote.get("nombre", "Lote")
            if geom:
                folium.GeoJson(
                    {"type": "Feature", "geometry": geom,
                     "properties": {"nombre": nombre}},
                    style_function=lambda _, c=color: {
                        "color": c, "weight": 2.5,
                        "dashArray": "6,4", "fillOpacity": 0.12,
                        "fillColor": c,
                    },
                    tooltip=folium.GeoJsonTooltip(fields=["nombre"]),
                    name=nombre,
                ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)

    if allow_draw:
        Draw(
            draw_options={
                "polygon": True, "rectangle": True,
                "polyline": False, "circle": False,
                "marker": False, "circlemarker": False,
            },
            edit_options={"edit": False},
        ).add_to(m)
    return m


# ════════════════════════════════════════════════════════════
# MAPA TEMÁTICO (tiles GEE sobre Folium)
# ════════════════════════════════════════════════════════════
def agregar_tile_gee(
    mapa: folium.Map,
    tile_url: str,
    nombre_capa: str,
    show: bool = True,
) -> None:
    """Agrega un tile layer de GEE al mapa Folium."""
    folium.TileLayer(
        tiles=tile_url,
        attr="Google Earth Engine",
        name=nombre_capa,
        overlay=True,
        show=show,
        opacity=0.85,
    ).add_to(mapa)


def agregar_lotes_overlay(mapa: folium.Map, lotes: list) -> None:
    """Agrega los contornos de los lotes sobre el raster temático."""
    for lote in lotes:
        geom  = lote.get("geom")
        color = lote.get("color", "#ffffff")
        nombre = lote.get("nombre", "Lote")
        if geom:
            folium.GeoJson(
                {"type": "Feature", "geometry": geom,
                 "properties": {"nombre": nombre}},
                style_function=lambda _, c=color: {
                    "color": c, "weight": 2.5,
                    "fillOpacity": 0.0,
                },
                tooltip=folium.GeoJsonTooltip(fields=["nombre"]),
            ).add_to(mapa)


def leyenda_gradiente_html(
    titulo: str,
    palette: list,
    val_min: float,
    val_max: float,
    unidad: str = "",
) -> str:
    """
    Genera HTML de leyenda de gradiente de color para incrustar en Folium.
    """
    gradient = ", ".join(palette)
    mid = (val_min + val_max) / 2
    return f"""
    <div style="
        position: fixed; bottom: 40px; left: 40px; z-index: 9999;
        background: rgba(13,21,32,0.88); border-radius: 8px;
        padding: 10px 16px; font-family: sans-serif; min-width: 180px;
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
                  color:#7a99b8; font-size:10px;">
        <span>{val_min:+.0f} {unidad}</span>
        <span>{mid:+.0f} {unidad}</span>
        <span>{val_max:+.0f} {unidad}</span>
      </div>
    </div>
    """


def build_mapa_tematico(
    center: list | None = None,
    zoom: int | None = None,
    tile_url: str = "",
    nombre_capa: str = "",
    lotes: list | None = None,
    palette: list | None = None,
    val_min: float = 0.0,
    val_max: float = 1.0,
    titulo_leyenda: str = "",
    unidad: str = "",
    capas_extra: list | None = None,  # [{"tile_url": str, "nombre": str}]
) -> folium.Map:
    """
    Construye un mapa Folium con raster temático GEE + contornos + leyenda,
    ajustando dinámicamente el encuadre y zoom a la envolvente total de `lotes`.
    """
    dyn_center, dyn_zoom, bounds_sw_ne = encuadre_lotes(
        lotes, fallback_center=center or FALLBACK_CENTER, fallback_zoom=zoom or FALLBACK_ZOOM
    )
    m = folium.Map(location=dyn_center, zoom_start=dyn_zoom, tiles=None, zoom_snap=0.25, zoom_delta=0.5)
    if bounds_sw_ne is not None:
        _aplicar_auto_fit(m, bounds_sw_ne)

    # Satélite base
    folium.TileLayer(
        tiles=(
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ),
        attr="Esri", name="Satélite (Esri)", show=True,
    ).add_to(m)

    # Capa temática principal
    agregar_tile_gee(m, tile_url, nombre_capa)

    # Capas adicionales opcionales
    if capas_extra:
        for capa in capas_extra:
            agregar_tile_gee(m, capa["tile_url"], capa["nombre"], show=False)

    # Contornos de lotes
    agregar_lotes_overlay(m, lotes)

    # Leyenda
    leyenda_html = leyenda_gradiente_html(
        titulo_leyenda, palette, val_min, val_max, unidad
    )
    m.get_root().html.add_child(folium.Element(leyenda_html))

    folium.LayerControl(collapsed=False).add_to(m)
    return m


# ════════════════════════════════════════════════════════════
# CARGA DE ARCHIVOS AOI
# ════════════════════════════════════════════════════════════
def cargar_aoi_desde_archivo(archivos) -> dict | None:
    """Lee .shp (zip) o .geojson y retorna geometría GeoJSON dict."""
    tmp = tempfile.mkdtemp()
    for f in archivos:
        with open(os.path.join(tmp, f.name), "wb") as fp:
            fp.write(f.read())
    for fname in os.listdir(tmp):
        if fname.endswith(".zip"):
            with zipfile.ZipFile(os.path.join(tmp, fname), "r") as z:
                z.extractall(tmp)
    validos = [f for f in os.listdir(tmp) if f.endswith((".shp", ".geojson"))]
    if not validos:
        return None
    gdf  = gpd.read_file(os.path.join(tmp, validos[0])).to_crs(epsg=4326)
    geom = unary_union(gdf.geometry)
    return mapping(geom)


# ════════════════════════════════════════════════════════════
# CENTROIDE Y ÁREA
# ════════════════════════════════════════════════════════════
def centroide_y_area(geom_dict: dict) -> tuple[float, float, float]:
    """Retorna (lat, lon, area_ha) del polígono."""
    shp = shape(geom_dict)
    lat = shp.centroid.y
    lon = shp.centroid.x
    area_ha = shp.area * 111320 ** 2 / 10000
    return lat, lon, area_ha


def bbox_lotes(lotes: list) -> list:
    """Calcula el centro [lat, lon] del bounding box de todos los lotes."""
    geoms = [shape(l["geom"]) for l in lotes if l.get("geom")]
    if not geoms:
        return [-32.0, -63.0]
    union  = unary_union(geoms)
    bounds = union.bounds  # (minx, miny, maxx, maxy)
    return [
        (bounds[1] + bounds[3]) / 2,
        (bounds[0] + bounds[2]) / 2,
    ]
    
    
# ════════════════════════════════════════════════════════════
# DESCARGA DE CAPAS
# ════════════════════════════════════════════════════════════

def exportar_mapa_html(mapa: folium.Map) -> bytes:
    """Exporta un mapa Folium como bytes HTML para st.download_button."""
    from io import BytesIO
    buffer = BytesIO()
    mapa.save(buffer, close_file=False)
    return buffer.getvalue()

