"""
Advanced synchronized 2D drawing, EPSG:5070 measurement, rasterio profile/zonal extraction,
and agronomic/hydrological technical inference engine for Water Model.
"""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import folium
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from pyproj import Transformer
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds, from_origin
import shapely
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, mapping, shape
from shapely.ops import linemerge, transform as shp_transform, unary_union
import streamlit as st

# Cached coordinate transformers (WGS84 <-> Conus Albers Equal Area EPSG:5070)
_TO_5070 = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
_FROM_5070 = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)
_TRANSFORMERS_CACHE: dict[tuple[str, str], Transformer] = {}

COLORES_SUGERIDOS = [
    "#00f5d4", "#ffbe0b", "#ff595e", "#3a86ff", "#8ac926", "#ff9f1c", "#c77dff", "#ffffff",
]

PREFIJOS_TIPO = {
    "Point": "Punto",
    "LineString": "Línea",
    "Polygon": "Zona",
}


def _get_transformer(crs_origen: str, crs_destino: str) -> Transformer:
    key = (str(crs_origen), str(crs_destino))
    if key not in _TRANSFORMERS_CACHE:
        _TRANSFORMERS_CACHE[key] = Transformer.from_crs(crs_origen, crs_destino, always_xy=True)
    return _TRANSFORMERS_CACHE[key]


def init_draw_session_state() -> None:
    """Initializes persistent session_state keys for synchronized 2D drawings."""
    defaults: dict[str, Any] = {
        "wm_draw_items": [],          # Authoritative list of dicts: {uid, label, color, weight, geom_type, geometry}
        "wm_draw_seed": [],           # Snapshot seeded into Map 1's Draw FeatureGroup to avoid remount flicker
        "wm_draw_seed_rev": 0,        # Incremented on Python-side mutations (Undo, Clear, Style apply, Delete)
        "_wm_last_map1_sig": None,    # Tracks Map 1 base signature to re-seed drawings across layer/tab changes
        "wm_draw_default_color": "#00f5d4",
        "wm_draw_default_weight": 4,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = copy.deepcopy(v)


def reset_draw_session_state() -> None:
    """Clears all drawn geometries cleanly and refreshes Map 1 seed."""
    st.session_state["wm_draw_items"] = []
    st.session_state["wm_draw_seed"] = []
    st.session_state["wm_draw_seed_rev"] = int(st.session_state.get("wm_draw_seed_rev", 0)) + 1


def deshacer_ultimo_trazo() -> bool:
    """Removes the last drawn geometry and refreshes Map 1 seed. Returns True if an item was removed."""
    items = list(st.session_state.get("wm_draw_items", []))
    if not items:
        return False
    items.pop()
    st.session_state["wm_draw_items"] = items
    st.session_state["wm_draw_seed"] = copy.deepcopy(items)
    st.session_state["wm_draw_seed_rev"] = int(st.session_state.get("wm_draw_seed_rev", 0)) + 1
    return True


def sincronizar_semilla_si_cambia_mapa(firma_mapa_izq: str) -> None:
    """
    Ensures that if Map 1 changes its base configuration (layer, opacity, S2 toggle) or re-renders
    after switching tabs, `wm_draw_seed` has the latest `wm_draw_items` so no strokes are ever lost.
    """
    init_draw_session_state()
    prev_sig = st.session_state.get("_wm_last_map1_sig")
    if prev_sig != firma_mapa_izq:
        st.session_state["wm_draw_seed"] = copy.deepcopy(st.session_state["wm_draw_items"])
        st.session_state["_wm_last_map1_sig"] = firma_mapa_izq


def _normalizar_geometria_dibujo(geom_dict: dict | None) -> tuple[str | None, dict | None]:
    """
    Validates and normalizes a GeoJSON geometry dict into ('Point' | 'LineString' | 'Polygon', clean_geojson_dict).
    Returns (None, None) if invalid or empty.
    """
    if not geom_dict or not isinstance(geom_dict, dict):
        return None, None
    try:
        g = shapely.make_valid(shape(geom_dict))
    except Exception:
        return None, None
    if g is None or g.is_empty:
        return None, None

    if g.geom_type == "GeometryCollection":
        polys = [sub for sub in g.geoms if sub.geom_type in ("Polygon", "MultiPolygon") and not sub.is_empty]
        lines = [sub for sub in g.geoms if sub.geom_type in ("LineString", "MultiLineString") and not sub.is_empty]
        pts = [sub for sub in g.geoms if sub.geom_type == "Point" and not sub.is_empty]
        if polys:
            g = unary_union(polys)
        elif lines:
            g = linemerge(lines) if len(lines) > 1 else lines[0]
        elif pts:
            g = pts[0]
        else:
            return None, None

    if g.geom_type == "MultiPoint":
        pts = list(g.geoms)
        if not pts:
            return None, None
        g = pts[0]

    if g.geom_type == "Point":
        tipo_base = "Point"
    elif g.geom_type in ("LineString", "MultiLineString"):
        if g.length <= 0:
            return None, None
        tipo_base = "LineString"
    elif g.geom_type in ("Polygon", "MultiPolygon"):
        if g.area <= 0:
            return None, None
        tipo_base = "Polygon"
    else:
        return None, None

    # Round coordinates to 7 decimals (~1 cm) for stable hashing across Leaflet <-> JSON roundtrips
    clean_geojson = json.loads(json.dumps(mapping(g)), parse_float=lambda x: round(float(x), 7))
    return tipo_base, clean_geojson


def _hash_geometria(geom_geojson: dict) -> str:
    try:
        g = shape(geom_geojson)
        wkb_hex = shapely.to_wkb(shapely.normalize(g), hex=True, rounding_precision=6)
        return hashlib.md5(wkb_hex.encode("utf-8")).hexdigest()[:12]
    except Exception:
        raw = json.dumps(geom_geojson, sort_keys=True)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def _siguiente_etiqueta(tipo_base: str, existentes: list[dict]) -> str:
    pref = PREFIJOS_TIPO.get(tipo_base, "Elemento")
    usados = {str(it.get("label", "")).strip() for it in existentes}
    n = sum(1 for it in existentes if it.get("geom_type") == tipo_base) + 1
    while f"{pref} {n}" in usados:
        n += 1
    return f"{pref} {n}"


def reconciliar_dibujos_folium(
    all_drawings: list[dict] | None,
    default_color: str = "#00f5d4",
    default_weight: int = 4,
) -> bool:
    """
    Reconciles `all_drawings` returned by `st_folium` on Map 1 with `st.session_state["wm_draw_items"]`.
    Preserves custom labels, colors, and weights across vertex edits and deletions; assigns sequential
    labels ("Línea 1", "Zona 1", "Punto 1") and active style to newly created geometries.
    Returns True if `wm_draw_items` changed.
    """
    if all_drawings is None:
        return False
    if not isinstance(all_drawings, list):
        return False

    actuales: list[dict] = list(st.session_state.get("wm_draw_items", []))

    # Extract normalized geometries from Leaflet's FeatureCollection list
    entrantes: list[tuple[str, dict, str]] = []
    for feat in all_drawings:
        if not isinstance(feat, dict):
            continue
        geom_raw = feat.get("geometry", feat if "coordinates" in feat else None)
        t_base, g_clean = _normalizar_geometria_dibujo(geom_raw)
        if t_base and g_clean:
            entrantes.append((t_base, g_clean, _hash_geometria(g_clean)))

    # Quick equality check: same order and exact geometry hashes -> nothing changed
    if len(entrantes) == len(actuales) and all(
        eh == it.get("geom_hash") for (_, _, eh), it in zip(entrantes, actuales)
    ):
        return False

    # Step 1: Match exact geometry hashes first (unmodified shapes)
    pool_por_hash: dict[str, list[int]] = {}
    for idx_a, it in enumerate(actuales):
        h = it.get("geom_hash") or _hash_geometria(it["geometry"])
        pool_por_hash.setdefault(h, []).append(idx_a)

    usados_actuales: set[int] = set()
    resultado_parcial: list[dict | None] = [None] * len(entrantes)

    for idx_e, (t_base, g_clean, g_hash) in enumerate(entrantes):
        candidatos = pool_por_hash.get(g_hash, [])
        elegido = next((i for i in candidatos if i not in usados_actuales), None)
        if elegido is not None:
            usados_actuales.add(elegido)
            copia = copy.deepcopy(actuales[elegido])
            copia["geometry"] = g_clean
            copia["geom_hash"] = g_hash
            resultado_parcial[idx_e] = copia

    # Step 2: Match edited geometries (same geometry type among unmatched existing items in order)
    restantes_por_tipo: dict[str, list[int]] = {}
    for idx_a, it in enumerate(actuales):
        if idx_a not in usados_actuales:
            restantes_por_tipo.setdefault(it.get("geom_type", ""), []).append(idx_a)

    # Only treat unmatched existing shapes as "edited in place" when total count did not grow
    # (i.e. vertex edit via Leaflet.draw Edit toolbar, where count stays equal or shrinks)
    permitir_emparejar_edicion = len(entrantes) <= len(actuales)

    nuevos_items: list[dict] = [it for it in resultado_parcial if it is not None]
    for idx_e, (t_base, g_clean, g_hash) in enumerate(entrantes):
        if resultado_parcial[idx_e] is not None:
            continue
        cands_tipo = restantes_por_tipo.get(t_base, [])
        if permitir_emparejar_edicion and cands_tipo:
            elegido = cands_tipo.pop(0)
            usados_actuales.add(elegido)
            copia = copy.deepcopy(actuales[elegido])
            copia["geometry"] = g_clean
            copia["geom_hash"] = g_hash
            resultado_parcial[idx_e] = copia
            nuevos_items.append(copia)
        else:
            etiqueta = _siguiente_etiqueta(t_base, nuevos_items)
            uid = f"{t_base[:3].lower()}_{g_hash[:8]}_{len(nuevos_items) + 1}"
            nuevo = {
                "uid": uid,
                "label": etiqueta,
                "color": str(default_color or "#00f5d4"),
                "weight": int(np.clip(default_weight, 1, 12)),
                "geom_type": t_base,
                "geometry": g_clean,
                "geom_hash": g_hash,
            }
            resultado_parcial[idx_e] = nuevo
            nuevos_items.append(nuevo)

    lista_final = [it for it in resultado_parcial if it is not None]
    st.session_state["wm_draw_items"] = lista_final
    return True


def _coords_latlon_linea(line_geom: LineString) -> list[tuple[float, float]]:
    return [(float(y), float(x)) for x, y in line_geom.coords]


def _coords_latlon_poligono(poly_geom: Polygon) -> tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]:
    ext = [(float(y), float(x)) for x, y in poly_geom.exterior.coords]
    holes = [[(float(y), float(x)) for x, y in ring.coords] for ring in poly_geom.interiors]
    return ext, holes


def poblar_feature_group_editable(fg: folium.FeatureGroup, items: list[dict]) -> folium.FeatureGroup:
    """
    Adds native Leaflet primitive layers (`PolyLine`, `Polygon`, `Marker`) into `fg` so that
    `folium.plugins.Draw(feature_group=fg)` allows editing vertices and deleting any persisted shape.
    """
    for it in items or []:
        try:
            g = shape(it["geometry"])
        except Exception:
            continue
        color = str(it.get("color", "#00f5d4"))
        weight = int(it.get("weight", 4))
        label = str(it.get("label", "Drawing"))

        if g.geom_type == "Point":
            folium.Marker(
                location=[float(g.y), float(g.x)],
                tooltip=label,
            ).add_to(fg)
        elif g.geom_type == "LineString":
            folium.PolyLine(
                locations=_coords_latlon_linea(g),
                color=color,
                weight=weight,
                opacity=0.95,
                tooltip=label,
            ).add_to(fg)
        elif g.geom_type == "MultiLineString":
            for sub in g.geoms:
                folium.PolyLine(
                    locations=_coords_latlon_linea(sub),
                    color=color,
                    weight=weight,
                    opacity=0.95,
                    tooltip=label,
                ).add_to(fg)
        elif g.geom_type == "Polygon":
            ext, holes = _coords_latlon_poligono(g)
            folium.Polygon(
                locations=[ext, *holes] if holes else ext,
                color=color,
                weight=weight,
                opacity=0.95,
                fill=True,
                fill_color=color,
                fill_opacity=0.22,
                tooltip=label,
            ).add_to(fg)
        elif g.geom_type == "MultiPolygon":
            for sub in g.geoms:
                ext, holes = _coords_latlon_poligono(sub)
                folium.Polygon(
                    locations=[ext, *holes] if holes else ext,
                    color=color,
                    weight=weight,
                    opacity=0.95,
                    fill=True,
                    fill_color=color,
                    fill_opacity=0.22,
                    tooltip=label,
                ).add_to(fg)
    return fg


def construir_feature_group_sincronizado(
    items: list[dict],
    metricas_por_uid: dict[str, dict] | None = None,
) -> folium.FeatureGroup:
    """
    Builds a rich, read-only synchronized `folium.FeatureGroup` for Map 2 (Right map)
    displaying every geometry with its custom label badge, stroke color, width, and hydrological tooltip.
    Never mutates Map 1's layers or Map object.
    """
    fg = folium.FeatureGroup(name="📐 Synchronized Measurements")
    metricas_por_uid = metricas_por_uid or {}

    for it in items or []:
        try:
            g = shape(it["geometry"])
        except Exception:
            continue
        uid = it.get("uid", "")
        color = str(it.get("color", "#00f5d4"))
        weight = int(it.get("weight", 4))
        label = str(it.get("label", "Drawing"))
        met = metricas_por_uid.get(uid, {})

        # Build concise HTML tooltip with synchronized metrics
        partes_tt = [f"<b>{label}</b>"]
        if g.geom_type == "Point":
            partes_tt.append(f"Coords: {g.y:.5f}°, {g.x:.5f}°")
            if np.isfinite(met.get("elev_mean_m", np.nan)):
                partes_tt.append(f"Z: {met['elev_mean_m']:.1f} m | Slope: {met.get('slope_mean_pct', 0):.2f}%")
            if np.isfinite(met.get("lamina_mean_mm", np.nan)):
                partes_tt.append(f"Depth: {met['lamina_mean_mm']:.1f} mm | Runoff: {met.get('runoff_mean_mm', 0):.1f} mm")
        elif g.geom_type in ("LineString", "MultiLineString"):
            if np.isfinite(met.get("length_m", np.nan)):
                partes_tt.append(f"Length (EPSG:5070): <b>{met['length_m']:,.1f} m</b>")
            if np.isfinite(met.get("delta_z_m", np.nan)):
                partes_tt.append(f"ΔZ: {met['delta_z_m']:+.2f} m | Mean slope: {met.get('slope_mean_pct', 0):.2f}%")
            if np.isfinite(met.get("lamina_max_mm", np.nan)):
                partes_tt.append(f"Max depth: {met['lamina_max_mm']:.1f} mm | Mean runoff: {met.get('runoff_mean_mm', 0):.1f} mm")
        else:
            if np.isfinite(met.get("area_ha", np.nan)):
                partes_tt.append(f"Area (EPSG:5070): <b>{met['area_ha']:,.2f} ha</b>")
            if np.isfinite(met.get("slope_mean_pct", np.nan)):
                partes_tt.append(f"Mean slope: {met['slope_mean_pct']:.2f}% (max {met.get('slope_max_pct', 0):.1f}%)")
            if np.isfinite(met.get("vol_escorrentia_m3", np.nan)):
                partes_tt.append(f"Runoff vol.: {met['vol_escorrentia_m3']:,.0f} m³ | Ponded vol.: {met.get('vol_lamina_m3', 0):,.0f} m³")
        tt_html = "<br>".join(partes_tt)

        if g.geom_type == "Point":
            folium.CircleMarker(
                location=[float(g.y), float(g.x)],
                radius=max(6, weight + 3),
                color="#0b1320",
                weight=2,
                fill=True,
                fill_color=color,
                fill_opacity=0.95,
                tooltip=folium.Tooltip(tt_html),
            ).add_to(fg)
            anchor_lat, anchor_lon = float(g.y), float(g.x)
        elif g.geom_type in ("LineString", "MultiLineString"):
            lineas = [g] if g.geom_type == "LineString" else list(g.geoms)
            for ln in lineas:
                coords_ll = _coords_latlon_linea(ln)
                # Subtle dark halo for crisp contrast on satellite + bright rasters
                folium.PolyLine(
                    locations=coords_ll,
                    color="#0b1320",
                    weight=weight + 3,
                    opacity=0.65,
                ).add_to(fg)
                folium.PolyLine(
                    locations=coords_ll,
                    color=color,
                    weight=weight,
                    opacity=0.98,
                    tooltip=folium.Tooltip(tt_html),
                ).add_to(fg)
            pt_mid = g.interpolate(0.5, normalized=True)
            anchor_lat, anchor_lon = float(pt_mid.y), float(pt_mid.x)
        else:
            polys = [g] if g.geom_type == "Polygon" else list(g.geoms)
            for pl in polys:
                ext, holes = _coords_latlon_poligono(pl)
                locs = [ext, *holes] if holes else ext
                folium.Polygon(
                    locations=locs,
                    color=color,
                    weight=weight,
                    opacity=0.98,
                    fill=True,
                    fill_color=color,
                    fill_opacity=0.22,
                    tooltip=folium.Tooltip(tt_html),
                ).add_to(fg)
            pt_c = g.representative_point()
            anchor_lat, anchor_lon = float(pt_c.y), float(pt_c.x)

        # Compact floating label badge on Map 2
        badge_html = (
            f"<div style='display:inline-block;background:rgba(11,19,32,0.86);color:#f1f5f9;"
            f"border:1.5px solid {color};border-radius:5px;padding:1px 6px;font-size:11px;"
            f"font-weight:700;white-space:nowrap;box-shadow:0 1px 4px rgba(0,0,0,.5);"
            f"transform:translate(-50%,-125%);pointer-events:none'>{label}</div>"
        )
        folium.Marker(
            location=[anchor_lat, anchor_lon],
            icon=folium.DivIcon(html=badge_html),
        ).add_to(fg)

    return fg


# ── Rasterio Context & Extraction Engine ─────────────────────────────────────
def _construir_contexto_rasters(res: dict | None, grid: dict | None) -> dict[str, Any]:
    """
    Collects available hydrological/topographic numpy arrays and builds their `rasterio.Affine`
    georeferencing transform and CRS. Safely tolerates missing rasters or missing `grid`.
    """
    if not res or not isinstance(res, dict):
        return {"ok": False, "capas": {}, "crs": None, "transform": None, "shape": None, "res_m": 10.0}

    arrays = res.get("arrays") or {}
    dem = res.get("dem")
    pend = arrays.get("pendiente")
    if pend is None and isinstance(dem, np.ndarray) and res.get("res_m"):
        try:
            from .hydro_model import pendiente as calc_pendiente
            pend = calc_pendiente(dem, float(res["res_m"]))
        except Exception:
            pend = None

    hum1 = arrays.get("humedad1")
    hum_pct = (hum1 * 100.0) if isinstance(hum1, np.ndarray) else None

    candidatos = {
        "dem": dem,
        "pendiente": pend,
        "escorrentia": arrays.get("escorrentia"),
        "lamina": arrays.get("lamina"),
        "infiltracion": arrays.get("infiltracion"),
        "humedad_pct": hum_pct,
        "cn": arrays.get("cn"),
        "prof_napa_m": arrays.get("prof_napa_m"),
        "ndvi": res.get("ndvi"),
    }

    mask_dom = res.get("mascara_dominio")
    if not isinstance(mask_dom, np.ndarray):
        mask_dom = res.get("mascara")

    capas_limpias: dict[str, np.ndarray] = {}
    ref_shape = None
    for k, arr in candidatos.items():
        if isinstance(arr, np.ndarray) and arr.ndim == 2 and arr.size > 0:
            a_f = arr.astype(np.float64).copy()
            if isinstance(mask_dom, np.ndarray) and mask_dom.shape == a_f.shape:
                a_f[~mask_dom] = np.nan
            capas_limpias[k] = a_f
            if ref_shape is None:
                ref_shape = a_f.shape

    if ref_shape is None:
        return {"ok": False, "capas": {}, "crs": None, "transform": None, "shape": None, "res_m": 10.0}

    ny, nx = ref_shape
    malla = (grid or {}).get("malla") if isinstance(grid, dict) else None
    if isinstance(malla, dict) and all(k in malla for k in ("crs", "x0", "y1", "res")):
        crs_r = str(malla["crs"])
        res_m = float(malla["res"])
        transform_r = from_origin(float(malla["x0"]), float(malla["y1"]), res_m, res_m)
    elif res.get("bounds"):
        (south, west), (north, east) = res["bounds"]
        crs_r = "EPSG:4326"
        res_m = float(res.get("res_m", 10.0))
        transform_r = from_bounds(float(west), float(south), float(east), float(north), nx, ny)
    else:
        return {"ok": False, "capas": {}, "crs": None, "transform": None, "shape": None, "res_m": 10.0}

    return {
        "ok": True,
        "capas": capas_limpias,
        "crs": crs_r,
        "transform": transform_r,
        "shape": (ny, nx),
        "res_m": res_m,
        "umbral_mm": float(res.get("umbral", 5.0)),
    }


def _muestrear_coordenadas_rasterio(
    ctx: dict[str, Any],
    coords_xy_raster_crs: list[tuple[float, float]],
) -> dict[str, np.ndarray]:
    """
    Samples all available rasters at `coords_xy_raster_crs` using an in-memory multi-band
    `rasterio.io.MemoryFile` GeoTIFF dataset, returning `{layer_name: 1D float array}` with `np.nan` out-of-bounds.
    """
    n_pts = len(coords_xy_raster_crs)
    if not ctx.get("ok") or not ctx.get("capas") or n_pts == 0:
        return {}

    nombres = list(ctx["capas"].keys())
    ny, nx = ctx["shape"]
    profile = {
        "driver": "GTiff",
        "height": ny,
        "width": nx,
        "count": len(nombres),
        "dtype": "float64",
        "crs": ctx["crs"],
        "transform": ctx["transform"],
        "nodata": np.nan,
    }

    resultados = {nom: np.full(n_pts, np.nan, dtype=np.float64) for nom in nombres}
    try:
        with MemoryFile() as memfile:
            with memfile.open(**profile) as ds:
                for idx_b, nom in enumerate(nombres, start=1):
                    ds.write(ctx["capas"][nom], idx_b)
                muestras = np.array(list(ds.sample(coords_xy_raster_crs)), dtype=np.float64)
        if muestras.ndim == 2 and muestras.shape == (n_pts, len(nombres)):
            for idx_b, nom in enumerate(nombres):
                col = muestras[:, idx_b]
                resultados[nom] = np.where(np.isfinite(col), col, np.nan)
    except Exception:
        # Safe row/col fallback if GDAL/PROJ env lacks local proj.db inside sandboxed deployment
        tf = ctx["transform"]
        for idx_p, (x_c, y_c) in enumerate(coords_xy_raster_crs):
            try:
                r_idx, c_idx = rasterio.transform.rowcol(tf, x_c, y_c)
                if 0 <= r_idx < ny and 0 <= c_idx < nx:
                    for nom in nombres:
                        v = ctx["capas"][nom][r_idx, c_idx]
                        resultados[nom][idx_p] = float(v) if np.isfinite(v) else np.nan
            except Exception:
                continue
    return resultados


def _estadisticas_zonales_poligono(ctx: dict[str, Any], geom_wgs84: Polygon | MultiPolygon) -> dict[str, float]:
    """
    Computes zonal statistics inside `geom_wgs84` over all available rasters using
    `rasterio.features.geometry_mask` (falling back to `all_touched=True` or centroid sample for sub-pixel zones).
    """
    out: dict[str, float] = {}
    if not ctx.get("ok") or not ctx.get("capas"):
        return out

    crs_r = ctx["crs"]
    tf = ctx["transform"]
    ny, nx = ctx["shape"]

    if crs_r != "EPSG:4326":
        tr_to_r = _get_transformer("EPSG:4326", crs_r)
        geom_r = shp_transform(tr_to_r.transform, geom_wgs84)
    else:
        geom_r = geom_wgs84

    if geom_r.is_empty:
        return out

    mask_in = ~geometry_mask([mapping(geom_r)], out_shape=(ny, nx), transform=tf, invert=False, all_touched=False)
    if not mask_in.any():
        mask_in = ~geometry_mask([mapping(geom_r)], out_shape=(ny, nx), transform=tf, invert=False, all_touched=True)

    # Sub-pixel polygon fallback: sample centroid
    if not mask_in.any():
        c_pt = geom_r.centroid
        muestras_c = _muestrear_coordenadas_rasterio(ctx, [(float(c_pt.x), float(c_pt.y))])
        for nom, vals in muestras_c.items():
            v = float(vals[0]) if len(vals) and np.isfinite(vals[0]) else np.nan
            out[f"{nom}_mean"] = v
            out[f"{nom}_min"] = v
            out[f"{nom}_max"] = v
            out[f"{nom}_p90"] = v
        out["pct_encharcado"] = (
            100.0 if np.isfinite(out.get("lamina_mean", np.nan)) and out["lamina_mean"] >= ctx.get("umbral_mm", 5.0) else 0.0
        )
        out["n_pixeles"] = 1 if any(np.isfinite(v) for v in out.values()) else 0
        return out

    n_px = int(mask_in.sum())
    out["n_pixeles"] = n_px
    for nom, arr in ctx["capas"].items():
        vals = arr[mask_in]
        vals = vals[np.isfinite(vals)]
        if vals.size > 0:
            out[f"{nom}_mean"] = float(np.mean(vals))
            out[f"{nom}_min"] = float(np.min(vals))
            out[f"{nom}_max"] = float(np.max(vals))
            out[f"{nom}_p90"] = float(np.percentile(vals, 90))
        else:
            out[f"{nom}_mean"] = np.nan
            out[f"{nom}_min"] = np.nan
            out[f"{nom}_max"] = np.nan
            out[f"{nom}_p90"] = np.nan

    if "lamina" in ctx["capas"]:
        lam_v = ctx["capas"]["lamina"][mask_in]
        lam_v = lam_v[np.isfinite(lam_v)]
        umbral = float(ctx.get("umbral_mm", 5.0))
        out["pct_encharcado"] = float(np.mean(lam_v >= umbral) * 100.0) if lam_v.size > 0 else np.nan
    else:
        out["pct_encharcado"] = np.nan

    return out


def _inferencia_item(m: dict[str, Any], umbral_mm: float = 5.0) -> tuple[str, str, str]:
    """
    Generates `(severity_badge, hydrological_process, technical_recommendation)` for a single drawn geometry.
    """
    gtype = m["geom_type"]
    slope_mean = m.get("slope_mean_pct", np.nan)
    slope_max = m.get("slope_max_pct", np.nan)
    runoff_mean = m.get("runoff_mean_mm", np.nan)
    lamina_mean = m.get("lamina_mean_mm", np.nan)
    lamina_max = m.get("lamina_max_mm", np.nan)
    delta_z = m.get("delta_z_m", np.nan)
    length_m = m.get("length_m", np.nan)
    vol_runoff = m.get("vol_escorrentia_m3", np.nan)
    vol_lamina = m.get("vol_lamina_m3", np.nan)
    pct_enc = m.get("pct_encharcado", np.nan)
    napa_m = m.get("napa_mean_m", np.nan)

    if gtype == "LineString":
        grad_long = abs(delta_z) / max(length_m, 1e-3) * 100.0 if (np.isfinite(delta_z) and np.isfinite(length_m) and length_m > 0) else np.nan
        if np.isfinite(slope_max) and (slope_max >= 8.0 or (np.isfinite(slope_mean) and slope_mean >= 5.0)):
            if np.isfinite(lamina_max) and lamina_max >= umbral_mm:
                return (
                    "🔴 High Risk",
                    "Concentrated erosive flow on steep transect",
                    f"Max slope {slope_max:.1f}% (mean {slope_mean:.1f}%) with flow concentration ({lamina_max:.1f} mm). "
                    "High ephemeral gully hazard: design a parabolic grassed waterway and broad-base terraces upslope.",
                )
            return (
                "🟠 Moderate-High",
                "Critical hillslope gradient (sheet & rill erosion)",
                f"Mean slope {slope_mean:.1f}% (peak {slope_max:.1f}%), ΔZ = {delta_z:+.2f} m over {length_m:,.0f} m. "
                "Recommended: contour planting, ≥75% permanent residue cover (no-till) and terrace spacing verification.",
            )
        if np.isfinite(lamina_max) and lamina_max >= 2.0 * umbral_mm:
            if np.isfinite(grad_long) and grad_long < 0.20:
                return (
                    "🔴 High Risk",
                    "Impeded drainage / ponded thalweg",
                    f"Very low longitudinal grade ({grad_long:.2f}%) with ponding up to {lamina_max:.1f} mm. "
                    "Evaluate shallow surface ditching (0.2%–0.5% grade) or subsurface tile collector along this alignment.",
                )
            return (
                "🟠 Moderate",
                "Active runoff collector pathway",
                f"Transect intercepts accumulated depth up to {lamina_max:.1f} mm (ΔZ = {delta_z:+.2f} m). "
                "Maintain perennial vegetative buffer / grassed waterway; avoid tillage furrows aligned with slope.",
            )
        if np.isfinite(slope_mean):
            return (
                "🟢 Low Risk",
                "Low-gradient / contour-compatible alignment",
                f"Mean slope {slope_mean:.1f}% (ΔZ = {delta_z:+.2f} m). Suitable alignment for contour operations, "
                "field access or low-velocity terrace channel.",
            )
        return ("⚪ No Raster", "Geometric transect outside active grid", "Line length measured in EPSG:5070; draw inside the modeled domain to sample DEM/runoff.")

    if gtype == "Polygon":
        vol_r_txt = f"{vol_runoff:,.0f} m³" if np.isfinite(vol_runoff) else "—"
        vol_l_txt = f"{vol_lamina:,.0f} m³" if np.isfinite(vol_lamina) else "—"
        if (np.isfinite(lamina_max) and lamina_max >= 2.0 * umbral_mm) or (np.isfinite(pct_enc) and pct_enc >= 25.0):
            return (
                "🔴 High Risk",
                "Runoff reception & surface ponding depression",
                f"Ponded over {pct_enc:.1f}% of zone (max depth {lamina_max:.1f} mm; stored surface water ≈ {vol_l_txt}; "
                f"local runoff ≈ {vol_r_txt}). High root hypoxia & N-loss risk: prioritize surface outlet / tile drainage, "
                "waterlogging-tolerant hybrids and split N fertilization.",
            )
        if np.isfinite(slope_mean) and slope_mean >= 5.0 and np.isfinite(runoff_mean) and runoff_mean >= 12.0:
            return (
                "🔴 High Risk",
                "Erosive runoff source zone",
                f"Steep mean slope ({slope_mean:.1f}%, max {slope_max:.1f}%) exporting ≈ {vol_r_txt} of surface runoff ({runoff_mean:.1f} mm). "
                "Prioritize winter cover crops (rye/oats), strict no-till and contour strips to increase Ksat and reduce CN.",
            )
        if (np.isfinite(runoff_mean) and runoff_mean >= 10.0) or (np.isfinite(slope_mean) and slope_mean >= 2.5):
            return (
                "🟠 Moderate",
                "Transitional runoff transfer zone",
                f"Mean slope {slope_mean:.1f}%, generated runoff {runoff_mean:.1f} mm (≈ {vol_r_txt}), retained ponding ≈ {vol_l_txt}. "
                "Preserve ≥70% stubble cover and avoid wheel-track compaction to sustain infiltration.",
            )
        if np.isfinite(slope_mean):
            return (
                "🟢 Favorable",
                "Well-drained / high-infiltration zone",
                f"Gentle relief ({slope_mean:.1f}% mean slope) with low ponding ({lamina_mean:.1f} mm) and runoff ≈ {vol_r_txt}. "
                "Stable agronomic management zone suitable as reference benchmark.",
            )
        return ("⚪ No Raster", "Polygon outside modeled raster domain", "Area computed in EPSG:5070; place polygon inside the modeled extent for zonal hydro-stats.")

    # Point
    if np.isfinite(lamina_mean) and lamina_mean >= umbral_mm:
        severidad = "🔴 High Risk" if lamina_mean >= 2.0 * umbral_mm else "🟠 Moderate"
        extra_napa = f" Shallow water table ({napa_m:.2f} m)." if (np.isfinite(napa_m) and napa_m < 1.3) else ""
        return (
            severidad,
            "Local ponding / accumulation point",
            f"Accumulated water depth {lamina_mean:.1f} mm, local runoff {runoff_mean:.1f} mm, slope {slope_mean:.1f}%.{extra_napa} "
            "Candidate control point for stand-loss scouting, soil penetrometer check or surface drain inlet.",
        )
    if np.isfinite(slope_mean) and slope_mean >= 5.0:
        return (
            "🟠 Moderate",
            "Steep local hillslope point",
            f"Local slope {slope_mean:.1f}% at Z = {m.get('elev_mean_m', np.nan):.1f} m (runoff {runoff_mean:.1f} mm). "
            "Monitor surface sealing and rill initiation after intense storms.",
        )
    if np.isfinite(m.get("elev_mean_m", np.nan)):
        extra_napa = f" (water table {napa_m:.2f} m)" if np.isfinite(napa_m) else ""
        return (
            "🟢 Stable",
            "Well-drained control point",
            f"Elevation {m['elev_mean_m']:.1f} m, slope {slope_mean:.1f}%, negligible ponding ({lamina_mean:.1f} mm){extra_napa}. "
            "Suitable reference site for soil moisture sensor or benchmark sampling.",
        )
    return ("⚪ No Raster", "Control point outside raster grid", "WGS84 & EPSG:5070 coordinates recorded; move inside modeled AOI/watershed for raster values.")


def calcular_metricas_dibujos(
    items: list[dict],
    res: dict | None,
    grid: dict | None,
) -> tuple[list[dict[str, Any]], dict[str, pd.DataFrame]]:
    """
    Computes complete geometric (`EPSG:5070`), raster (`rasterio`), profile, and agronomic inference
    metrics for all drawn items.
    Returns `(metrics_list, line_profiles_by_uid)`.
    """
    ctx = _construir_contexto_rasters(res, grid)
    crs_r = ctx.get("crs")
    res_m = float(ctx.get("res_m", 10.0))
    umbral_mm = float(ctx.get("umbral_mm", 5.0))

    metricas: list[dict[str, Any]] = []
    perfiles_lineas: dict[str, pd.DataFrame] = {}

    for it in items or []:
        uid = str(it.get("uid", ""))
        label = str(it.get("label", "Drawing"))
        color = str(it.get("color", "#00f5d4"))
        weight = int(it.get("weight", 4))
        gtype = str(it.get("geom_type", ""))

        try:
            g_wgs = shape(it["geometry"])
            g_5070 = shp_transform(_TO_5070.transform, g_wgs)
        except Exception:
            continue

        base: dict[str, Any] = {
            "uid": uid,
            "label": label,
            "geom_type": gtype,
            "tipo_es": {"Point": "Point (Punto)", "LineString": "Line (Línea)", "Polygon": "Polygon (Zona)"}.get(gtype, gtype),
            "color": color,
            "weight": weight,
            "coords_txt": "",
            "lat_ref": np.nan,
            "lon_ref": np.nan,
            "length_m": 0.0,
            "area_ha": 0.0,
            "elev_mean_m": np.nan,
            "elev_min_m": np.nan,
            "elev_max_m": np.nan,
            "delta_z_m": np.nan,
            "slope_mean_pct": np.nan,
            "slope_max_pct": np.nan,
            "runoff_mean_mm": np.nan,
            "runoff_max_mm": np.nan,
            "lamina_mean_mm": np.nan,
            "lamina_max_mm": np.nan,
            "infil_mean_mm": np.nan,
            "humedad_mean_pct": np.nan,
            "cn_mean": np.nan,
            "napa_mean_m": np.nan,
            "pct_encharcado": np.nan,
            "vol_escorrentia_m3": np.nan,
            "vol_lamina_m3": np.nan,
        }

        if gtype == "Point":
            lon_p, lat_p = float(g_wgs.x), float(g_wgs.y)
            base["lat_ref"], base["lon_ref"] = lat_p, lon_p
            base["coords_txt"] = f"({lat_p:.5f}°, {lon_p:.5f}°)"
            if ctx.get("ok") and crs_r:
                if crs_r != "EPSG:4326":
                    x_r, y_r = _get_transformer("EPSG:4326", crs_r).transform(lon_p, lat_p)
                else:
                    x_r, y_r = lon_p, lat_p
                smp = _muestrear_coordenadas_rasterio(ctx, [(float(x_r), float(y_r))])
                z_v = float(smp["dem"][0]) if "dem" in smp else np.nan
                sl_v = float(smp["pendiente"][0]) if "pendiente" in smp else np.nan
                ro_v = float(smp["escorrentia"][0]) if "escorrentia" in smp else np.nan
                la_v = float(smp["lamina"][0]) if "lamina" in smp else np.nan
                in_v = float(smp["infiltracion"][0]) if "infiltracion" in smp else np.nan
                hu_v = float(smp["humedad_pct"][0]) if "humedad_pct" in smp else np.nan
                cn_v = float(smp["cn"][0]) if "cn" in smp else np.nan
                na_v = float(smp["prof_napa_m"][0]) if "prof_napa_m" in smp else np.nan

                base.update(
                    elev_mean_m=z_v, elev_min_m=z_v, elev_max_m=z_v, delta_z_m=0.0 if np.isfinite(z_v) else np.nan,
                    slope_mean_pct=sl_v, slope_max_pct=sl_v,
                    runoff_mean_mm=ro_v, runoff_max_mm=ro_v,
                    lamina_mean_mm=la_v, lamina_max_mm=la_v,
                    infil_mean_mm=in_v, humedad_mean_pct=hu_v, cn_mean=cn_v, napa_mean_m=na_v,
                )

        elif gtype == "LineString":
            ln_wgs = linemerge(g_wgs) if g_wgs.geom_type == "MultiLineString" else g_wgs
            if ln_wgs.geom_type == "MultiLineString":
                ln_wgs = max(ln_wgs.geoms, key=lambda s: s.length)
            ln_5070 = shp_transform(_TO_5070.transform, ln_wgs)
            length_m = float(ln_5070.length)
            c_ini = ln_wgs.coords[0]
            c_fin = ln_wgs.coords[-1]
            pt_c = ln_wgs.interpolate(0.5, normalized=True)
            base["lat_ref"], base["lon_ref"] = float(pt_c.y), float(pt_c.x)
            base["length_m"] = length_m
            base["coords_txt"] = f"Start ({c_ini[1]:.5f}°, {c_ini[0]:.5f}°) → End ({c_fin[1]:.5f}°, {c_fin[0]:.5f}°)"

            if ctx.get("ok") and crs_r and length_m > 0:
                paso_m = max(res_m * 0.5, length_m / 140.0, 2.0)
                n_muestras = int(np.clip(np.ceil(length_m / paso_m) + 1, 25, 160))
                dists_m = np.linspace(0.0, length_m, n_muestras)
                pts_5070 = [ln_5070.interpolate(float(d)) for d in dists_m]
                xs_5070 = [p.x for p in pts_5070]
                ys_5070 = [p.y for p in pts_5070]
                lons_s, lats_s = _FROM_5070.transform(xs_5070, ys_5070)

                if crs_r != "EPSG:4326":
                    tr_r = _get_transformer("EPSG:4326", crs_r)
                    xs_r, ys_r = tr_r.transform(lons_s, lats_s)
                    coords_r = list(zip(xs_r, ys_r))
                else:
                    coords_r = list(zip(lons_s, lats_s))

                smp = _muestrear_coordenadas_rasterio(ctx, coords_r)
                df_prof = pd.DataFrame({
                    "distancia_m": np.round(dists_m, 2),
                    "lat": np.round(lats_s, 6),
                    "lon": np.round(lons_s, 6),
                    "elevacion_m": smp.get("dem", np.full(n_muestras, np.nan)),
                    "pendiente_pct": smp.get("pendiente", np.full(n_muestras, np.nan)),
                    "escorrentia_mm": smp.get("escorrentia", np.full(n_muestras, np.nan)),
                    "lamina_mm": smp.get("lamina", np.full(n_muestras, np.nan)),
                    "infiltracion_mm": smp.get("infiltracion", np.full(n_muestras, np.nan)),
                })
                perfiles_lineas[uid] = df_prof

                z_arr = df_prof["elevacion_m"].to_numpy(dtype=float)
                z_val = z_arr[np.isfinite(z_arr)]
                if z_val.size > 0:
                    base["elev_mean_m"] = float(np.mean(z_val))
                    base["elev_min_m"] = float(np.min(z_val))
                    base["elev_max_m"] = float(np.max(z_val))
                    base["delta_z_m"] = float(z_val[-1] - z_val[0])

                for col_df, k_mean, k_max in (
                    ("pendiente_pct", "slope_mean_pct", "slope_max_pct"),
                    ("escorrentia_mm", "runoff_mean_mm", "runoff_max_mm"),
                    ("lamina_mm", "lamina_mean_mm", "lamina_max_mm"),
                ):
                    v_a = df_prof[col_df].to_numpy(dtype=float)
                    v_ok = v_a[np.isfinite(v_a)]
                    if v_ok.size > 0:
                        base[k_mean] = float(np.mean(v_ok))
                        base[k_max] = float(np.max(v_ok))

                inf_ok = df_prof["infiltracion_mm"].dropna()
                if not inf_ok.empty:
                    base["infil_mean_mm"] = float(inf_ok.mean())

        elif gtype == "Polygon":
            area_ha = float(g_5070.area / 10000.0)
            perim_m = float(g_5070.length)
            c_wgs = g_wgs.centroid
            base["lat_ref"], base["lon_ref"] = float(c_wgs.y), float(c_wgs.x)
            base["area_ha"] = area_ha
            base["length_m"] = perim_m
            base["coords_txt"] = f"Centroid ({c_wgs.y:.5f}°, {c_wgs.x:.5f}°)"

            if ctx.get("ok"):
                zs = _estadisticas_zonales_poligono(ctx, g_wgs)
                z_min = zs.get("dem_min", np.nan)
                z_max = zs.get("dem_max", np.nan)
                ro_m = zs.get("escorrentia_mean", np.nan)
                la_m = zs.get("lamina_mean", np.nan)
                base.update(
                    elev_mean_m=zs.get("dem_mean", np.nan),
                    elev_min_m=z_min,
                    elev_max_m=z_max,
                    delta_z_m=(z_max - z_min) if (np.isfinite(z_min) and np.isfinite(z_max)) else np.nan,
                    slope_mean_pct=zs.get("pendiente_mean", np.nan),
                    slope_max_pct=zs.get("pendiente_max", np.nan),
                    runoff_mean_mm=ro_m,
                    runoff_max_mm=zs.get("escorrentia_max", np.nan),
                    lamina_mean_mm=la_m,
                    lamina_max_mm=zs.get("lamina_max", np.nan),
                    infil_mean_mm=zs.get("infiltracion_mean", np.nan),
                    humedad_mean_pct=zs.get("humedad_pct_mean", np.nan),
                    cn_mean=zs.get("cn_mean", np.nan),
                    napa_mean_m=zs.get("prof_napa_m_mean", np.nan),
                    pct_encharcado=zs.get("pct_encharcado", np.nan),
                    vol_escorrentia_m3=(ro_m * area_ha * 10.0) if np.isfinite(ro_m) else np.nan,
                    vol_lamina_m3=(la_m * area_ha * 10.0) if np.isfinite(la_m) else np.nan,
                )

        sev, proc, rec = _inferencia_item(base, umbral_mm=umbral_mm)
        base["severidad"] = sev
        base["proceso_hidrologico"] = proc
        base["inferencia_tecnica"] = rec
        metricas.append(base)

    return metricas, perfiles_lineas


def construir_dataframe_metricas(metricas: list[dict[str, Any]]) -> pd.DataFrame:
    """Formats the extracted metrics list into a clean display/export DataFrame."""
    if not metricas:
        return pd.DataFrame()

    filas = []
    for m in metricas:
        filas.append({
            "Label": m["label"],
            "Geometry Type": m["tipo_es"],
            "Coordinates (WGS84)": m["coords_txt"],
            "Length / Perimeter (m, EPSG:5070)": round(m["length_m"], 1) if np.isfinite(m["length_m"]) else np.nan,
            "Area (ha, EPSG:5070)": round(m["area_ha"], 3) if m["geom_type"] == "Polygon" and np.isfinite(m["area_ha"]) else np.nan,
            "Mean Elev. (m)": round(m["elev_mean_m"], 2) if np.isfinite(m["elev_mean_m"]) else np.nan,
            "ΔZ Relief / Drop (m)": round(m["delta_z_m"], 2) if np.isfinite(m["delta_z_m"]) else np.nan,
            "Mean Slope (%)": round(m["slope_mean_pct"], 2) if np.isfinite(m["slope_mean_pct"]) else np.nan,
            "Max Slope (%)": round(m["slope_max_pct"], 2) if np.isfinite(m["slope_max_pct"]) else np.nan,
            "Mean Runoff (mm)": round(m["runoff_mean_mm"], 2) if np.isfinite(m["runoff_mean_mm"]) else np.nan,
            "Mean Water Depth (mm)": round(m["lamina_mean_mm"], 2) if np.isfinite(m["lamina_mean_mm"]) else np.nan,
            "Max Water Depth (mm)": round(m["lamina_max_mm"], 2) if np.isfinite(m["lamina_max_mm"]) else np.nan,
            "Mean Infiltration (mm)": round(m["infil_mean_mm"], 2) if np.isfinite(m["infil_mean_mm"]) else np.nan,
            "Ponded Area (%)": round(m["pct_encharcado"], 1) if np.isfinite(m["pct_encharcado"]) else np.nan,
            "Est. Runoff Vol. (m³)": round(m["vol_escorrentia_m3"], 1) if np.isfinite(m["vol_escorrentia_m3"]) else np.nan,
            "Est. Ponded Vol. (m³)": round(m["vol_lamina_m3"], 1) if np.isfinite(m["vol_lamina_m3"]) else np.nan,
            "Risk Level": m["severidad"],
            "Hydrological Process": m["proceso_hidrologico"],
            "Technical Agronomic Inference": m["inferencia_tecnica"],
        })
    return pd.DataFrame(filas)


def exportar_dibujos_geojson_bytes(items: list[dict], metricas: list[dict[str, Any]]) -> bytes:
    """Exports all drawn geometries with their EPSG:5070 metrics, styles, and technical inferences as RFC 7946 GeoJSON."""
    met_map = {m["uid"]: m for m in metricas}
    features = []
    for it in items or []:
        uid = it.get("uid", "")
        m = met_map.get(uid, {})
        props: dict[str, Any] = {
            "uid": uid,
            "label": it.get("label", ""),
            "geom_type": it.get("geom_type", ""),
            "color": it.get("color", "#00f5d4"),
            "weight": int(it.get("weight", 4)),
        }
        for k_num in (
            "length_m", "area_ha", "elev_mean_m", "elev_min_m", "elev_max_m", "delta_z_m",
            "slope_mean_pct", "slope_max_pct", "runoff_mean_mm", "runoff_max_mm",
            "lamina_mean_mm", "lamina_max_mm", "infil_mean_mm", "humedad_mean_pct",
            "cn_mean", "napa_mean_m", "pct_encharcado", "vol_escorrentia_m3", "vol_lamina_m3",
        ):
            val = m.get(k_num, np.nan)
            props[k_num] = round(float(val), 4) if (val is not None and np.isfinite(val)) else None
        props["risk_level"] = m.get("severidad", "")
        props["hydrological_process"] = m.get("proceso_hidrologico", "")
        props["technical_inference"] = m.get("inferencia_tecnica", "")
        features.append({
            "type": "Feature",
            "properties": props,
            "geometry": it["geometry"],
        })

    fc = {
        "type": "FeatureCollection",
        "name": "water_model_measurements_wgs84",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }
    return json.dumps(fc, ensure_ascii=False, indent=2).encode("utf-8")


def figura_perfil_linea(df_prof: pd.DataFrame, meta_linea: dict[str, Any]) -> go.Figure:
    """
    Builds a dual-panel Plotly longitudinal profile chart for a drawn line:
      Top panel: Terrain Elevation (m, DEM) + ΔZ annotation
      Bottom panel: Slope (%) and Runoff / Accumulated Water Depth (mm) along the transect.
    """
    color_ln = meta_linea.get("color", "#00f5d4")
    etq = meta_linea.get("label", "Line")
    dz = meta_linea.get("delta_z_m", np.nan)
    dz_txt = f" · ΔZ = {dz:+.2f} m" if np.isfinite(dz) else ""

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        row_heights=[0.52, 0.48],
        specs=[[{"secondary_y": False}], [{"secondary_y": True}]],
        subplot_titles=(
            f"🗻 Topographic Elevation Profile — {etq} (L = {meta_linea.get('length_m', 0):,.1f} m{dz_txt})",
            "⛰️ Slope (%) & 💧 Runoff / Accumulated Depth (mm) along transect",
        ),
    )

    x_d = df_prof["distancia_m"]
    if df_prof["elevacion_m"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=x_d,
                y=df_prof["elevacion_m"],
                name="Elevation (m)",
                mode="lines",
                line=dict(color=color_ln, width=2.8),
                fill="tozeroy",
                fillcolor="rgba(0, 245, 212, 0.10)",
                hovertemplate="Dist: %{x:.1f} m<br>Elev: %{y:.2f} m<extra></extra>",
            ),
            row=1,
            col=1,
        )
        z_min = float(df_prof["elevacion_m"].min())
        z_max = float(df_prof["elevacion_m"].max())
        pad_z = max((z_max - z_min) * 0.15, 0.5)
        fig.update_yaxes(range=[z_min - pad_z, z_max + pad_z], title_text="Elev. (m)", row=1, col=1)

    if df_prof["pendiente_pct"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=x_d,
                y=df_prof["pendiente_pct"],
                name="Slope (%)",
                mode="lines",
                line=dict(color="#ff9f1c", width=2.2),
                hovertemplate="Dist: %{x:.1f} m<br>Slope: %{y:.2f}%<extra></extra>",
            ),
            row=2,
            col=1,
            secondary_y=False,
        )

    if df_prof["lamina_mm"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=x_d,
                y=df_prof["lamina_mm"],
                name="Accumulated depth (mm)",
                mode="lines",
                line=dict(color="#3a86ff", width=2.2),
                fill="tozeroy",
                fillcolor="rgba(58, 134, 255, 0.16)",
                hovertemplate="Dist: %{x:.1f} m<br>Depth: %{y:.2f} mm<extra></extra>",
            ),
            row=2,
            col=1,
            secondary_y=True,
        )

    if df_prof["escorrentia_mm"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=x_d,
                y=df_prof["escorrentia_mm"],
                name="Generated runoff (mm)",
                mode="lines",
                line=dict(color="#ff595e", width=1.9, dash="dot"),
                hovertemplate="Dist: %{x:.1f} m<br>Runoff: %{y:.2f} mm<extra></extra>",
            ),
            row=2,
            col=1,
            secondary_y=True,
        )

    fig.update_yaxes(title_text="Slope (%)", row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="Water (mm)", row=2, col=1, secondary_y=True)
    fig.update_xaxes(title_text="Distance from line start (m, EPSG:5070)", row=2, col=1)

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(17,28,46,.65)",
        height=430,
        margin=dict(l=12, r=12, t=38, b=36),
        hovermode="x unified",
        legend=dict(orientation="h", y=-0.18, x=0.0),
    )
    return fig
