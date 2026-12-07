"""
Synchronized 2D dual-map comparison component (Streamlit Custom Components v2 + Leaflet + Leaflet.draw)
combining:
  1) Real-time bidirectional camera (pan/zoom) sync with `isSyncing` guard + `st.session_state` persistence
  2) Bidirectional freehand pencil on BOTH maps across any thematic layer pair (no vertices)
  3) Interactive vertex drawing/editing (`LineString`, `Polygon`, `Point`), `EPSG:5070` measurement,
     `rasterio` longitudinal profiles & zonal stats, agronomic inferences, and CSV/GeoJSON export.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
from typing import Any

import numpy as np
import pandas as pd
from PIL import Image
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

from .map_utils import (
    ESRI,
    ESRI_DARK,
    GOOGLE_HYB,
    GOOGLE_SAT,
    _color_y_grosor_subcuenca,
    _html_leyenda_compacta,
    _preparar_rgba_capa,
    encuadre_geometria,
)

COMP_KEY = "wm_dual_2d_sync_instance"

_TO_5070 = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
_FROM_5070 = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)
_TRANSFORMERS_CACHE: dict[tuple[str, str], Transformer] = {}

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


def _leer_campo_comp(comp_state: Any, campo: str, default: Any = None) -> Any:
    """Safely reads a state field from a CCv2 component state/result object or dict."""
    if comp_state is None:
        return default
    if isinstance(comp_state, dict):
        return comp_state.get(campo, default)
    try:
        if hasattr(comp_state, campo):
            return getattr(comp_state, campo)
        if hasattr(comp_state, "get"):
            return comp_state.get(campo, default)
    except Exception:
        pass
    return default


def _sanitizar_trazos(raw_strokes: Any) -> list[dict[str, Any]]:
    """Validates and normalizes persisted freehand strokes `{id, color, weight, pts}`."""
    if not isinstance(raw_strokes, list):
        return []
    limpios: list[dict[str, Any]] = []
    for idx, st_it in enumerate(raw_strokes):
        if not isinstance(st_it, dict):
            continue
        pts_raw = st_it.get("pts")
        if not isinstance(pts_raw, list) or len(pts_raw) == 0:
            continue
        pts: list[list[float]] = []
        for p in pts_raw:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    lat = float(p[0])
                    lng = float(p[1])
                    if np.isfinite(lat) and np.isfinite(lng):
                        pts.append([round(lat, 6), round(lng, 6)])
                except (TypeError, ValueError):
                    continue
        if not pts:
            continue
        if len(pts) == 1:
            pts.append(list(pts[0]))
        color = str(st_it.get("color") or "#00f5d4").strip()
        if not color.startswith("#") or len(color) not in (4, 7):
            color = "#00f5d4"
        try:
            weight = int(np.clip(int(st_it.get("weight", 4)), 1, 16))
        except (TypeError, ValueError):
            weight = 4
        limpios.append({
            "id": str(st_it.get("id") or f"s_{idx}"),
            "color": color,
            "weight": weight,
            "pts": pts,
        })
    return limpios


def init_draw_session_state() -> None:
    """Initializes persistent session_state keys for synchronized 2D camera, freehand strokes, and vertex shapes."""
    defaults: dict[str, Any] = {
        "wm_freehand_strokes": [],
        "wm_strokes_ver": 0,
        "wm_draw_items": [],
        "wm_draw_ver": 0,
        "wm_action_stack": [],
        "wm_2d_camera": None,
        "wm_pencil_enabled": False,
        "wm_draw_default_color": "#00f5d4",
        "wm_draw_default_weight": 4,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = copy.deepcopy(v)


def _normalizar_geometria_dibujo(geom_dict: dict | None) -> tuple[str | None, dict | None]:
    """Validates and normalizes a GeoJSON geometry dict into ('Point' | 'LineString' | 'Polygon', clean_geojson_dict)."""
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
    Reconciles GeoJSON features emitted by `Leaflet.draw` with `st.session_state["wm_draw_items"]`.
    Preserves custom `uid`, `label`, `color`, and `weight` across edits/deletions and assigns sequential labels to new shapes.
    """
    if all_drawings is None or not isinstance(all_drawings, list):
        return False

    actuales: list[dict] = list(st.session_state.get("wm_draw_items", []))
    por_uid = {str(it.get("uid")): it for it in actuales if it.get("uid")}

    entrantes: list[tuple[str, dict, str, dict]] = []
    for feat in all_drawings:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}
        geom_raw = feat.get("geometry", feat if "coordinates" in feat else None)
        t_base, g_clean = _normalizar_geometria_dibujo(geom_raw)
        if t_base and g_clean:
            entrantes.append((t_base, g_clean, _hash_geometria(g_clean), props))

    if len(entrantes) == len(actuales) and all(
        eh == it.get("geom_hash") for (_, _, eh, _), it in zip(entrantes, actuales)
    ):
        return False

    usados_uids: set[str] = set()
    resultado_parcial: list[dict | None] = [None] * len(entrantes)

    # 1) Match by explicit uid preserved on the Leaflet layer properties
    for idx_e, (t_base, g_clean, g_hash, props) in enumerate(entrantes):
        uid_p = str(props.get("uid") or "")
        if uid_p and uid_p in por_uid and uid_p not in usados_uids:
            usados_uids.add(uid_p)
            copia = copy.deepcopy(por_uid[uid_p])
            copia["geom_type"] = t_base
            copia["geometry"] = g_clean
            copia["geom_hash"] = g_hash
            resultado_parcial[idx_e] = copia

    # 2) Fallback match by geometry hash
    pool_por_hash: dict[str, list[dict]] = {}
    for it in actuales:
        u = str(it.get("uid") or "")
        if u not in usados_uids:
            h = it.get("geom_hash") or _hash_geometria(it["geometry"])
            pool_por_hash.setdefault(h, []).append(it)

    for idx_e, (t_base, g_clean, g_hash, _props) in enumerate(entrantes):
        if resultado_parcial[idx_e] is not None:
            continue
        cands = pool_por_hash.get(g_hash, [])
        elegido = next((c for c in cands if str(c.get("uid")) not in usados_uids), None)
        if elegido is not None:
            usados_uids.add(str(elegido.get("uid")))
            copia = copy.deepcopy(elegido)
            copia["geometry"] = g_clean
            copia["geom_hash"] = g_hash
            resultado_parcial[idx_e] = copia

    # 3) Create new items
    nuevos_items: list[dict] = [it for it in resultado_parcial if it is not None]
    for idx_e, (t_base, g_clean, g_hash, props) in enumerate(entrantes):
        if resultado_parcial[idx_e] is not None:
            continue
        etiqueta = _siguiente_etiqueta(t_base, nuevos_items)
        uid = f"{t_base[:3].lower()}_{g_hash[:8]}_{len(nuevos_items) + 1}"
        col = str(props.get("color") or default_color or "#00f5d4")
        wt = int(np.clip(int(props.get("weight") or default_weight or 4), 1, 12))
        nuevo = {
            "uid": uid,
            "label": etiqueta,
            "color": col,
            "weight": wt,
            "geom_type": t_base,
            "geometry": g_clean,
            "geom_hash": g_hash,
        }
        resultado_parcial[idx_e] = nuevo
        nuevos_items.append(nuevo)

    lista_final = [it for it in resultado_parcial if it is not None]
    n_prev = len(actuales)
    st.session_state["wm_draw_items"] = lista_final
    if len(lista_final) > n_prev:
        stack = list(st.session_state.get("wm_action_stack", []))
        for _ in range(len(lista_final) - n_prev):
            stack.append("vertex")
        st.session_state["wm_action_stack"] = stack
    return True


def _siguiente_version(session_key: str, comp_field: str) -> int:
    py_ver = int(st.session_state.get(session_key, 0))
    comp_ver = _leer_campo_comp(st.session_state.get(COMP_KEY), comp_field, 0)
    try:
        c_v = int(comp_ver) if comp_ver is not None else 0
    except (TypeError, ValueError):
        c_v = 0
    return max(py_ver, c_v) + 1


def incrementar_version_dibujos_vertices() -> int:
    """Bumps `wm_draw_ver` when Python mutates `wm_draw_items` (table edits, undo, clear)."""
    v = _siguiente_version("wm_draw_ver", "draw_version")
    st.session_state["wm_draw_ver"] = v
    return v


def sincronizar_estado_desde_componente(
    aoi_id: str | None = None,
    default_color: str = "#00f5d4",
    default_weight: int = 4,
) -> None:
    """
    Reconciles newly emitted frontend state (freehand strokes, vertex geometries, and live camera)
    from the CCv2 dual-map component into `st.session_state` before toolbar controls render.
    """
    init_draw_session_state()
    comp_state = st.session_state.get(COMP_KEY)
    if comp_state is None:
        return

    # 1) Freehand strokes
    comp_ver = _leer_campo_comp(comp_state, "version", None)
    py_ver = int(st.session_state.get("wm_strokes_ver", 0))
    if isinstance(comp_ver, (int, float)) and int(comp_ver) > py_ver:
        prev_n = len(st.session_state.get("wm_freehand_strokes", []))
        nuevos_trazos = _sanitizar_trazos(_leer_campo_comp(comp_state, "strokes", []))
        st.session_state["wm_freehand_strokes"] = nuevos_trazos
        st.session_state["wm_strokes_ver"] = int(comp_ver)
        if len(nuevos_trazos) > prev_n:
            stack = list(st.session_state.get("wm_action_stack", []))
            for _ in range(len(nuevos_trazos) - prev_n):
                stack.append("freehand")
            st.session_state["wm_action_stack"] = stack

    # 2) Vertex geometries (Leaflet.draw)
    comp_dver = _leer_campo_comp(comp_state, "draw_version", None)
    py_dver = int(st.session_state.get("wm_draw_ver", 0))
    if isinstance(comp_dver, (int, float)) and int(comp_dver) > py_dver:
        raw_drawings = _leer_campo_comp(comp_state, "drawings", [])
        reconciliar_dibujos_folium(raw_drawings, default_color=default_color, default_weight=default_weight)
        st.session_state["wm_draw_ver"] = int(comp_dver)

    # 3) Camera
    comp_cam = _leer_campo_comp(comp_state, "camera", None)
    if isinstance(comp_cam, dict):
        try:
            lat = float(comp_cam["lat"])
            lng = float(comp_cam["lng"])
            zoom = float(comp_cam["zoom"])
            cam_aoi = str(comp_cam.get("aoi_id") or "")
            if np.isfinite(lat) and np.isfinite(lng) and np.isfinite(zoom):
                if aoi_id is None or cam_aoi == str(aoi_id):
                    st.session_state["wm_2d_camera"] = {
                        "lat": round(lat, 6),
                        "lng": round(lng, 6),
                        "zoom": round(zoom, 3),
                        "aoi_id": cam_aoi or str(aoi_id or ""),
                    }
        except (KeyError, TypeError, ValueError):
            pass


def reset_draw_session_state(reset_camera: bool = False) -> None:
    """Clears all freehand strokes and vertex geometries across both maps (and optionally resets the 2D camera)."""
    init_draw_session_state()
    st.session_state["wm_freehand_strokes"] = []
    st.session_state["wm_strokes_ver"] = _siguiente_version("wm_strokes_ver", "version")
    st.session_state["wm_draw_items"] = []
    st.session_state["wm_draw_ver"] = _siguiente_version("wm_draw_ver", "draw_version")
    st.session_state["wm_action_stack"] = []
    if reset_camera:
        st.session_state["wm_2d_camera"] = None


def deshacer_ultimo_trazo() -> bool:
    """Removes the most recently added item (freehand stroke or vertex shape) from both maps."""
    sincronizar_estado_desde_componente()
    strokes = list(st.session_state.get("wm_freehand_strokes", []))
    items = list(st.session_state.get("wm_draw_items", []))
    stack = list(st.session_state.get("wm_action_stack", []))

    while stack:
        ultimo = stack.pop()
        if ultimo == "freehand" and strokes:
            strokes.pop()
            st.session_state["wm_freehand_strokes"] = strokes
            st.session_state["wm_strokes_ver"] = _siguiente_version("wm_strokes_ver", "version")
            st.session_state["wm_action_stack"] = stack
            return True
        if ultimo == "vertex" and items:
            items.pop()
            st.session_state["wm_draw_items"] = items
            st.session_state["wm_draw_ver"] = _siguiente_version("wm_draw_ver", "draw_version")
            st.session_state["wm_action_stack"] = stack
            return True

    if strokes:
        strokes.pop()
        st.session_state["wm_freehand_strokes"] = strokes
        st.session_state["wm_strokes_ver"] = _siguiente_version("wm_strokes_ver", "version")
        return True
    if items:
        items.pop()
        st.session_state["wm_draw_items"] = items
        st.session_state["wm_draw_ver"] = _siguiente_version("wm_draw_ver", "draw_version")
        return True
    return False


# ── Rasterio Context & Extraction Engine (EPSG:5070 + MemoryFile) ────────────
def _construir_contexto_rasters(res: dict | None, grid: dict | None) -> dict[str, Any]:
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

    out["n_pixeles"] = int(mask_in.sum())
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
    """Computes complete geometric (`EPSG:5070`), raster (`rasterio`), profile, and agronomic inference metrics."""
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


def _serializar_items_para_js(items: list[dict], metricas_por_uid: dict[str, dict]) -> list[dict[str, Any]]:
    """Prepares vertex items with anchor coordinates and synchronized tooltip HTML for the dual-map frontend."""
    out: list[dict[str, Any]] = []
    for it in items or []:
        try:
            g = shape(it["geometry"])
        except Exception:
            continue
        uid = str(it.get("uid", ""))
        label = str(it.get("label", "Drawing"))
        color = str(it.get("color", "#00f5d4"))
        weight = int(it.get("weight", 4))
        met = metricas_por_uid.get(uid, {})

        partes_tt = [f"<b>{label}</b>"]
        if g.geom_type == "Point":
            partes_tt.append(f"Coords: {g.y:.5f}°, {g.x:.5f}°")
            if np.isfinite(met.get("elev_mean_m", np.nan)):
                partes_tt.append(f"Z: {met['elev_mean_m']:.1f} m | Slope: {met.get('slope_mean_pct', 0):.2f}%")
            if np.isfinite(met.get("lamina_mean_mm", np.nan)):
                partes_tt.append(f"Depth: {met['lamina_mean_mm']:.1f} mm | Runoff: {met.get('runoff_mean_mm', 0):.1f} mm")
            anchor = [float(g.y), float(g.x)]
        elif g.geom_type in ("LineString", "MultiLineString"):
            if np.isfinite(met.get("length_m", np.nan)):
                partes_tt.append(f"Length (EPSG:5070): <b>{met['length_m']:,.1f} m</b>")
            if np.isfinite(met.get("delta_z_m", np.nan)):
                partes_tt.append(f"ΔZ: {met['delta_z_m']:+.2f} m | Mean slope: {met.get('slope_mean_pct', 0):.2f}%")
            if np.isfinite(met.get("lamina_max_mm", np.nan)):
                partes_tt.append(f"Max depth: {met['lamina_max_mm']:.1f} mm | Mean runoff: {met.get('runoff_mean_mm', 0):.1f} mm")
            pt_m = g.interpolate(0.5, normalized=True)
            anchor = [float(pt_m.y), float(pt_m.x)]
        else:
            if np.isfinite(met.get("area_ha", np.nan)):
                partes_tt.append(f"Area (EPSG:5070): <b>{met['area_ha']:,.2f} ha</b>")
            if np.isfinite(met.get("slope_mean_pct", np.nan)):
                partes_tt.append(f"Mean slope: {met['slope_mean_pct']:.2f}% (max {met.get('slope_max_pct', 0):.1f}%)")
            if np.isfinite(met.get("vol_escorrentia_m3", np.nan)):
                partes_tt.append(f"Runoff vol.: {met['vol_escorrentia_m3']:,.0f} m³ | Ponded vol.: {met.get('vol_lamina_m3', 0):,.0f} m³")
            pt_c = g.representative_point()
            anchor = [float(pt_c.y), float(pt_c.x)]

        out.append({
            "uid": uid,
            "label": label,
            "color": color,
            "weight": weight,
            "geom_type": it.get("geom_type", ""),
            "geometry": it["geometry"],
            "anchor": anchor,
            "tooltip_html": "<br>".join(partes_tt),
        })
    return out


def _rgba_to_data_url(arr_uint8: np.ndarray | None) -> str | None:
    if arr_uint8 is None or not isinstance(arr_uint8, np.ndarray) or arr_uint8.ndim != 3:
        return None
    mode = "RGBA" if arr_uint8.shape[2] == 4 else "RGB"
    img = Image.fromarray(np.ascontiguousarray(arr_uint8, dtype=np.uint8), mode=mode)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=3)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _leyenda_embebida_html(nombre_capa: str, info_capa: dict[str, Any], umbral: float, etiqueta_panel: str | None = None) -> str:
    raw = _html_leyenda_compacta(nombre_capa, info_capa, umbral, lado="left", etiqueta_panel=etiqueta_panel)
    return raw.replace(
        "position:fixed;bottom:28px;left:12px;z-index:9999;",
        "position:absolute;bottom:12px;left:12px;z-index:620;pointer-events:none;",
    )


def _preparar_overlays_vectoriales(
    aoi_geom: dict[str, Any],
    cuenca_geom: dict[str, Any] | None,
    cuenca_meta: dict[str, Any] | None,
    campo_metrica_sub: str | None,
    etiqueta_metrica_sub: str | None,
    red_drenaje: dict[str, Any] | None,
    criterio_grosor_red: str,
    idioma: str = "en",
) -> dict[str, Any]:
    try:
        borde_aoi = mapping(shape(aoi_geom).boundary)
    except Exception:
        borde_aoi = aoi_geom

    sub_payload: dict[str, Any] | None = None
    if cuenca_meta and isinstance(cuenca_meta, dict) and cuenca_meta.get("features_geojson"):
        fc_sub = copy.deepcopy(cuenca_meta["features_geojson"])
        feats = fc_sub.get("features", [])
        usar_mag = bool(campo_metrica_sub and feats and (campo_metrica_sub in feats[0].get("properties", {})))
        if usar_mag:
            vals = [float(f["properties"].get(campo_metrica_sub, 0.0)) for f in feats]
            vmin, vmax = min(vals), max(vals)
            for f in feats:
                v = float(f["properties"].get(campo_metrica_sub, 0.0))
                c_hex, w_px = _color_y_grosor_subcuenca(v, vmin, vmax)
                f["properties"]["_color_mag"] = c_hex
                f["properties"]["_weight_mag"] = w_px
                f["properties"]["_val_activo"] = round(v, 2)
            sub_payload = {"mode": "magnitude", "geojson": fc_sub, "metric_label": str(etiqueta_metrica_sub or campo_metrica_sub)}
        else:
            sub_payload = {"mode": "outline_fc", "geojson": fc_sub, "metric_label": ""}
    elif cuenca_geom:
        try:
            borde_cuenca = mapping(shape(cuenca_geom).boundary)
        except Exception:
            borde_cuenca = cuenca_geom
        sub_payload = {"mode": "boundary", "geojson": {"type": "Feature", "properties": {}, "geometry": borde_cuenca}, "metric_label": ""}

    red_payload: dict[str, Any] | None = None
    if red_drenaje and isinstance(red_drenaje, dict) and red_drenaje.get("features_geojson"):
        feats_r = red_drenaje["features_geojson"].get("features", [])
        if feats_r:
            red_payload = {"geojson": red_drenaje["features_geojson"], "weight_field": str(criterio_grosor_red or "grosor_px")}

    es_es = (idioma == "es")
    i18n = {
        "pencil_badge": "✏️ Lápiz libre activo (arrastre en cualquier mapa)" if es_es else "✏️ Freehand pencil active (drag on either map)",
        "basemaps": {
            "esri_sat": "Esri Satélite" if es_es else "Esri Satellite",
            "google_sat": "Google Satélite" if es_es else "Google Satellite",
            "google_hyb": "Google Híbrido" if es_es else "Google Hybrid",
            "dark": "Oscuro" if es_es else "Dark",
        },
        "tt_sub": {
            "huc": "Código HUC:" if es_es else "HUC code:",
            "nombre": "Subcuenca:" if es_es else "Subwatershed:",
            "area": "Área (ha):" if es_es else "Area (ha):",
            "lam_mean": "Lámina media (mm):" if es_es else "Mean depth (mm):",
            "lam_max": "Lámina máx. (mm):" if es_es else "Max. depth (mm):",
            "esc_mean": "Escorrentía media (mm):" if es_es else "Mean runoff (mm):",
            "states": "Estado(s):" if es_es else "State(s):",
        },
        "tt_red": {
            "nombre": "Cauce:" if es_es else "Channel:",
            "orden": "Jerarquía / Orden:" if es_es else "Hierarchy / Order:",
            "descarga": "Descarga media (m³/s):" if es_es else "Mean discharge (m³/s):",
            "acum": "Área drenada / Acum. (km²):" if es_es else "Drained area / Accum. (km²):",
            "long": "Longitud (km):" if es_es else "Length (km):",
            "fuente": "Fuente:" if es_es else "Source:",
        },
    }

    return {
        "aoi_boundary": {"type": "Feature", "properties": {}, "geometry": borde_aoi},
        "subwatersheds": sub_payload,
        "drainage": red_payload,
        "i18n": i18n,
    }


_DUAL_HTML = """
<div class="wm-dual2d-root">
  <div class="wm-dual2d-card">
    <div class="wm-dual2d-header">
      <div class="wm-dual2d-title" id="wm-title-left"></div>
      <select class="wm-dual2d-basemap" id="wm-base-left" aria-label="Left map basemap"></select>
    </div>
    <div class="wm-dual2d-viewport" id="wm-vp-left">
      <div class="wm-dual2d-map" id="wm-map-left"></div>
      <div class="wm-dual2d-badge" id="wm-badge-left" style="display:none"></div>
      <div class="wm-dual2d-legend" id="wm-leg-left"></div>
    </div>
  </div>
  <div class="wm-dual2d-card">
    <div class="wm-dual2d-header">
      <div class="wm-dual2d-title" id="wm-title-right"></div>
      <select class="wm-dual2d-basemap" id="wm-base-right" aria-label="Right map basemap"></select>
    </div>
    <div class="wm-dual2d-viewport" id="wm-vp-right">
      <div class="wm-dual2d-map" id="wm-map-right"></div>
      <div class="wm-dual2d-badge" id="wm-badge-right" style="display:none"></div>
      <div class="wm-dual2d-legend" id="wm-leg-right"></div>
    </div>
  </div>
</div>
"""

_DUAL_CSS = """
.wm-dual2d-root {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
  width: 100%;
  box-sizing: border-box;
  font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
}
@media (max-width: 860px) {
  .wm-dual2d-root {
    grid-template-columns: minmax(0, 1fr);
  }
}
.wm-dual2d-card {
  background: #0f1a2b;
  border: 1px solid #1f3554;
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.32);
}
.wm-dual2d-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 11px;
  background: #122036;
  border-bottom: 1px solid #1f3554;
}
.wm-dual2d-title {
  color: #e6effa;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.wm-dual2d-basemap {
  background: #0b1524;
  color: #cfe0f5;
  border: 1px solid #29466e;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 11.5px;
  cursor: pointer;
  outline: none;
}
.wm-dual2d-viewport {
  position: relative;
  width: 100%;
  height: 535px;
  background: #0b1320;
}
.wm-dual2d-map {
  width: 100%;
  height: 100%;
}
.wm-dual2d-map.wm-pencil-active,
.wm-dual2d-map.wm-pencil-active .leaflet-grab,
.wm-dual2d-map.wm-pencil-active .leaflet-interactive {
  cursor: crosshair !important;
}
.wm-dual2d-map.wm-pencil-active {
  touch-action: none;
  user-select: none;
}
.wm-dual2d-map.wm-pencil-active .leaflet-overlay-pane svg,
.wm-dual2d-map.wm-pencil-active .leaflet-overlay-pane canvas,
.wm-dual2d-map.wm-pencil-active .leaflet-marker-pane,
.wm-dual2d-map.wm-pencil-active .leaflet-interactive {
  pointer-events: none !important;
}
.wm-dual2d-map.wm-pencil-active .leaflet-draw {
  opacity: 0.35;
  pointer-events: none !important;
}
.wm-dual2d-badge {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 630;
  background: rgba(11, 19, 32, 0.88);
  color: #00f5d4;
  border: 1px solid rgba(0, 245, 212, 0.55);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11px;
  font-weight: 600;
  pointer-events: none;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.4);
}
.wm-dual2d-legend {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
"""

_DUAL_JS = """
const LEAFLET_CSS_URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
const LEAFLET_JS_URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
const DRAW_CSS_URL = "https://cdnjs.cloudflare.com/ajax/libs/leaflet.draw/1.0.4/leaflet.draw.css";
const DRAW_JS_URL = "https://cdnjs.cloudflare.com/ajax/libs/leaflet.draw/1.0.4/leaflet.draw.js";

function loadStyleOnce(id, href) {
  if (!document.getElementById(id)) {
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = href;
    document.head.appendChild(link);
  }
}

function loadScriptOnce(id, src) {
  return new Promise((resolve, reject) => {
    const existing = document.getElementById(id);
    if (existing) {
      if (existing.dataset.loaded === "1") {
        resolve();
        return;
      }
      existing.addEventListener("load", () => resolve());
      existing.addEventListener("error", reject);
      return;
    }
    const script = document.createElement("script");
    script.id = id;
    script.src = src;
    script.async = true;
    script.onload = () => {
      script.dataset.loaded = "1";
      resolve();
    };
    script.onerror = reject;
    document.head.appendChild(script);
  });
}

function ensureLeafletAndDrawLoaded() {
  loadStyleOnce("wm-leaflet-css-194", LEAFLET_CSS_URL);
  loadStyleOnce("wm-leaflet-draw-css-104", DRAW_CSS_URL);
  if (window.L && window.L.Control && window.L.Control.Draw) {
    return Promise.resolve(window.L);
  }
  if (!window.__wmLeafletDrawPromise) {
    window.__wmLeafletDrawPromise = (
      window.L && typeof window.L.map === "function"
        ? Promise.resolve()
        : loadScriptOnce("wm-leaflet-js-194", LEAFLET_JS_URL)
    )
      .then(() => {
        if (window.L && window.L.Control && window.L.Control.Draw) return;
        return loadScriptOnce("wm-leaflet-draw-js-104", DRAW_JS_URL);
      })
      .then(() => window.L);
  }
  return window.__wmLeafletDrawPromise;
}

const instances = new WeakMap();

function cloneStrokes(arr) {
  if (!Array.isArray(arr)) return [];
  return arr.map((s, idx) => ({
    id: String(s?.id ?? `s_${idx}`),
    color: String(s?.color || "#00f5d4"),
    weight: Number(s?.weight || 4),
    pts: Array.isArray(s?.pts) ? s.pts.map((p) => [Number(p[0]), Number(p[1])]) : [],
  })).filter((s) => s.pts.length >= 2);
}

function escapeHtml(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function buildBasemapLayers(L, urls) {
  return {
    esri_sat: L.tileLayer(urls.esri_sat, { maxZoom: 20 }),
    google_sat: L.tileLayer(urls.google_sat, { maxZoom: 20 }),
    google_hyb: L.tileLayer(urls.google_hyb, { maxZoom: 20 }),
    dark: L.tileLayer(urls.dark, { maxZoom: 20 }),
  };
}

function populateBasemapSelect(sel, labels, currentVal) {
  if (!sel) return;
  const keys = ["esri_sat", "google_sat", "google_hyb", "dark"];
  const sig = JSON.stringify(labels);
  if (sel.dataset.sig !== sig) {
    sel.innerHTML = "";
    for (const k of keys) {
      const opt = document.createElement("option");
      opt.value = k;
      opt.textContent = labels?.[k] || k;
      sel.appendChild(opt);
    }
    sel.dataset.sig = sig;
  }
  if (currentVal && sel.value !== currentVal) {
    sel.value = currentVal;
  }
}

function renderStrokesOnBoth(L, inst) {
  if (!inst.strokesLeft || !inst.strokesRight) return;
  inst.strokesLeft.clearLayers();
  inst.strokesRight.clearLayers();
  for (const s of inst.strokes) {
    if (!Array.isArray(s.pts) || s.pts.length < 2) continue;
    const opts = {
      color: s.color || "#00f5d4",
      weight: Number(s.weight || 4),
      opacity: 0.96,
      lineCap: "round",
      lineJoin: "round",
      interactive: false,
      smoothFactor: 0.8,
      pane: "wmFreehandPane",
    };
    L.polyline(s.pts, opts).addTo(inst.strokesLeft);
    L.polyline(s.pts, opts).addTo(inst.strokesRight);
  }
}

function addEditableLayerFromItem(L, fg, it) {
  const g = it.geometry;
  if (!g || !g.type) return;
  const color = it.color || "#00f5d4";
  const weight = Number(it.weight || 4);
  const props = { uid: it.uid, color, weight, label: it.label };

  const attachMeta = (lyr) => {
    lyr.__wmProps = props;
    if (it.tooltip_html) {
      lyr.bindTooltip(it.tooltip_html, { sticky: true });
    }
    fg.addLayer(lyr);
  };

  if (g.type === "Point") {
    const [lng, lat] = g.coordinates;
    attachMeta(L.marker([lat, lng]));
  } else if (g.type === "LineString") {
    const latlngs = g.coordinates.map((c) => [c[1], c[0]]);
    attachMeta(L.polyline(latlngs, { color, weight, opacity: 0.96 }));
  } else if (g.type === "MultiLineString") {
    for (const part of g.coordinates) {
      attachMeta(L.polyline(part.map((c) => [c[1], c[0]]), { color, weight, opacity: 0.96 }));
    }
  } else if (g.type === "Polygon") {
    const rings = g.coordinates.map((ring) => ring.map((c) => [c[1], c[0]]));
    attachMeta(L.polygon(rings, { color, weight, opacity: 0.96, fillColor: color, fillOpacity: 0.22 }));
  } else if (g.type === "MultiPolygon") {
    for (const poly of g.coordinates) {
      const rings = poly.map((ring) => ring.map((c) => [c[1], c[0]]));
      attachMeta(L.polygon(rings, { color, weight, opacity: 0.96, fillColor: color, fillOpacity: 0.22 }));
    }
  }
}

function renderVertexItems(L, inst, items) {
  if (!inst.editGroupLeft || !inst.mirrorGroupRight || !inst.badgesLeft || !inst.badgesRight) return;
  inst.editGroupLeft.clearLayers();
  inst.mirrorGroupRight.clearLayers();
  inst.badgesLeft.clearLayers();
  inst.badgesRight.clearLayers();

  for (const it of items || []) {
    addEditableLayerFromItem(L, inst.editGroupLeft, it);

    // Rich mirror on right map + label badges on BOTH maps
    const g = it.geometry;
    const color = it.color || "#00f5d4";
    const weight = Number(it.weight || 4);
    if (g?.type === "Point") {
      const [lng, lat] = g.coordinates;
      L.circleMarker([lat, lng], {
        radius: Math.max(6, weight + 3),
        color: "#0b1320",
        weight: 2,
        fill: true,
        fillColor: color,
        fillOpacity: 0.95,
      }).bindTooltip(it.tooltip_html || it.label, { sticky: true }).addTo(inst.mirrorGroupRight);
    } else if (g) {
      L.geoJSON(
        { type: "Feature", properties: {}, geometry: g },
        {
          style: () => ({
            color,
            weight,
            opacity: 0.98,
            fillColor: color,
            fillOpacity: g.type.includes("Polygon") ? 0.22 : 0,
          }),
          onEachFeature: (_f, lyr) => {
            if (it.tooltip_html) lyr.bindTooltip(it.tooltip_html, { sticky: true });
          },
        }
      ).addTo(inst.mirrorGroupRight);
    }

    if (Array.isArray(it.anchor) && it.anchor.length === 2) {
      const badgeHtml =
        `<div style="display:inline-block;background:rgba(11,19,32,0.88);color:#f1f5f9;` +
        `border:1.5px solid ${escapeHtml(color)};border-radius:5px;padding:1px 6px;font-size:11px;` +
        `font-weight:700;white-space:nowrap;box-shadow:0 1px 4px rgba(0,0,0,.5);` +
        `transform:translate(-50%,-125%);pointer-events:none">${escapeHtml(it.label)}</div>`;
      const icon = L.divIcon({ html: badgeHtml, className: "wm-empty-divicon", iconSize: [0, 0] });
      L.marker(it.anchor, { icon, interactive: false }).addTo(inst.badgesLeft);
      L.marker(it.anchor, { icon, interactive: false }).addTo(inst.badgesRight);
    }
  }
}

function collectEditableFeatures(inst) {
  const feats = [];
  if (!inst.editGroupLeft) return feats;
  inst.editGroupLeft.eachLayer((lyr) => {
    try {
      const gj = lyr.toGeoJSON();
      gj.properties = Object.assign({}, gj.properties || {}, lyr.__wmProps || {});
      feats.push(gj);
    } catch (_) {}
  });
  return feats;
}

function emitVertexDrawings(inst) {
  const feats = collectEditableFeatures(inst);
  inst.drawVer = Number(inst.drawVer || 0) + 1;
  inst.latestSetStateValue("drawings", feats);
  inst.latestSetStateValue("draw_version", inst.drawVer);
}

function rebuildDrawControls(L, inst) {
  const styleSig = `${inst.pencilColor}|${inst.pencilWeight}`;
  if (inst.lastDrawStyleSig === styleSig) return;
  inst.lastDrawStyleSig = styleSig;

  if (inst.drawCtrlLeft) inst.mapLeft.removeControl(inst.drawCtrlLeft);
  if (inst.drawCtrlRight) inst.mapRight.removeControl(inst.drawCtrlRight);

  const shapeOpts = {
    color: inst.pencilColor,
    weight: inst.pencilWeight,
    opacity: 0.95,
    fillColor: inst.pencilColor,
    fillOpacity: 0.22,
  };
  const lineOpts = {
    color: inst.pencilColor,
    weight: inst.pencilWeight,
    opacity: 0.95,
  };
  const drawOpts = {
    polyline: { allowIntersection: TrueBool(), metric: true, shapeOptions: lineOpts },
    polygon: { allowIntersection: false, showArea: true, metric: true, shapeOptions: shapeOpts },
    rectangle: { showArea: true, metric: true, shapeOptions: shapeOpts },
    marker: true,
    circle: false,
    circlemarker: false,
  };

  inst.drawCtrlLeft = new L.Control.Draw({
    position: "topleft",
    draw: drawOpts,
    edit: { featureGroup: inst.editGroupLeft, edit: true, remove: true },
  });
  inst.mapLeft.addControl(inst.drawCtrlLeft);

  inst.drawCtrlRight = new L.Control.Draw({
    position: "topleft",
    draw: drawOpts,
    edit: false,
  });
  inst.mapRight.addControl(inst.drawCtrlRight);
}

function TrueBool() {
  return true;
}

function updateRasterOverlay(L, map, holder, keyName, url, bounds, zIndex) {
  const bSig = JSON.stringify(bounds || null);
  const prev = holder[keyName];
  if (!url || !bounds) {
    if (prev?.layer) map.removeLayer(prev.layer);
    holder[keyName] = null;
    return;
  }
  if (prev?.layer) {
    if (prev.url !== url) {
      prev.layer.setUrl(url);
      prev.url = url;
    }
    if (prev.bSig !== bSig) {
      prev.layer.setBounds(bounds);
      prev.bSig = bSig;
    }
  } else {
    const layer = L.imageOverlay(url, bounds, {
      opacity: 1.0,
      interactive: false,
      zIndex,
    }).addTo(map);
    holder[keyName] = { layer, url, bSig };
  }
}

function updateVectors(L, map, vecGroup, vectors) {
  vecGroup.clearLayers();
  if (!vectors) return;
  const ttSub = vectors.i18n?.tt_sub || {};
  const ttRed = vectors.i18n?.tt_red || {};

  if (vectors.subwatersheds?.geojson) {
    const sub = vectors.subwatersheds;
    if (sub.mode === "magnitude") {
      L.geoJSON(sub.geojson, {
        style: (f) => ({
          color: f?.properties?._color_mag || "#ff9f43",
          weight: Number(f?.properties?._weight_mag || 3.5),
          fillColor: f?.properties?._color_mag || "#ff9f43",
          fillOpacity: 0.14,
        }),
        onEachFeature: (f, layer) => {
          const p = f?.properties || {};
          const html = [
            `<b>${escapeHtml(ttSub.huc)}</b> ${escapeHtml(p.huc)}`,
            `<b>${escapeHtml(ttSub.nombre)}</b> ${escapeHtml(p.nombre)}`,
            `<b>${escapeHtml(ttSub.area)}</b> ${escapeHtml(p.area_ha)}`,
            `<b>${escapeHtml(sub.metric_label)}:</b> ${escapeHtml(p._val_activo)}`,
            `<b>${escapeHtml(ttSub.lam_mean)}</b> ${escapeHtml(p.lamina_mean_mm)}`,
            `<b>${escapeHtml(ttSub.lam_max)}</b> ${escapeHtml(p.lamina_max_mm)}`,
            `<b>${escapeHtml(ttSub.esc_mean)}</b> ${escapeHtml(p.escorrentia_mean_mm)}`,
          ].join("<br>");
          layer.bindTooltip(html, { sticky: true });
        },
      }).addTo(vecGroup);
    } else if (sub.mode === "outline_fc") {
      L.geoJSON(sub.geojson, {
        style: () => ({ color: "#2f9bff", weight: 2.4, dashArray: "6, 4", fillColor: "#2f9bff", fillOpacity: 0.07 }),
        onEachFeature: (f, layer) => {
          const p = f?.properties || {};
          const html = [
            `<b>${escapeHtml(ttSub.huc)}</b> ${escapeHtml(p.huc)}`,
            `<b>${escapeHtml(ttSub.nombre)}</b> ${escapeHtml(p.nombre)}`,
            `<b>${escapeHtml(ttSub.area)}</b> ${escapeHtml(p.area_ha)}`,
            `<b>${escapeHtml(ttSub.states)}</b> ${escapeHtml(p.states)}`,
          ].join("<br>");
          layer.bindTooltip(html, { sticky: true });
        },
      }).addTo(vecGroup);
    } else {
      L.geoJSON(sub.geojson, {
        interactive: false,
        style: () => ({ color: "#2f9bff", weight: 2.4, dashArray: "6, 4", fill: false }),
      }).addTo(vecGroup);
    }
  }

  if (vectors.drainage?.geojson) {
    const wf = vectors.drainage.weight_field || "grosor_px";
    L.geoJSON(vectors.drainage.geojson, {
      style: (f) => ({
        color: f?.properties?.color || "#00b4d8",
        weight: Number(f?.properties?.[wf] ?? f?.properties?.grosor_px ?? 2.5),
        opacity: 0.92,
      }),
      onEachFeature: (f, layer) => {
        const p = f?.properties || {};
        const html = [
          `<b>${escapeHtml(ttRed.nombre)}</b> ${escapeHtml(p.nombre)}`,
          `<b>${escapeHtml(ttRed.orden)}</b> ${escapeHtml(p.orden)}`,
          `<b>${escapeHtml(ttRed.descarga)}</b> ${escapeHtml(p.descarga_cms)}`,
          `<b>${escapeHtml(ttRed.acum)}</b> ${escapeHtml(p.acumulacion)}`,
          `<b>${escapeHtml(ttRed.long)}</b> ${escapeHtml(p.longitud_km)}`,
          `<b>${escapeHtml(ttRed.fuente)}</b> ${escapeHtml(p.fuente)}`,
        ].join("<br>");
        layer.bindTooltip(html, { sticky: true });
      },
    }).addTo(vecGroup);
  }

  if (vectors.aoi_boundary) {
    L.geoJSON(vectors.aoi_boundary, {
      interactive: false,
      style: () => ({ color: "#0b1320", weight: 6.0, opacity: 0.85, fill: false }),
    }).addTo(vecGroup);
    L.geoJSON(vectors.aoi_boundary, {
      interactive: false,
      style: () => ({ color: "#00ff9d", weight: 3.4, opacity: 1.0, dashArray: "7, 4", fill: false }),
    }).addTo(vecGroup);
  }
}

function applyPencilMode(inst) {
  if (!inst.mapLeft || !inst.mapRight) return;
  const on = Boolean(inst.pencilEnabled);
  for (const [m, el, badge] of [
    [inst.mapLeft, inst.elLeft, inst.badgeLeft],
    [inst.mapRight, inst.elRight, inst.badgeRight],
  ]) {
    if (on) {
      m.dragging.disable();
      m.doubleClickZoom.disable();
      el.classList.add("wm-pencil-active");
      if (badge) {
        badge.textContent = inst.pencilBadgeText || "✏️ Freehand";
        badge.style.display = "block";
      }
    } else {
      m.dragging.enable();
      m.doubleClickZoom.enable();
      el.classList.remove("wm-pencil-active");
      if (badge) {
        badge.style.display = "none";
      }
    }
  }
}

function attachFreehandHandlers(L, inst, srcMap, srcEl) {
  const onPointerDown = (e) => {
    if (!inst.pencilEnabled) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    if (e.target && e.target.closest && e.target.closest(".leaflet-control")) return;

    e.preventDefault();
    e.stopPropagation();
    try {
      srcEl.setPointerCapture(e.pointerId);
    } catch (_) {}

    const rect = srcEl.getBoundingClientRect();
    const pt = L.point(e.clientX - rect.left, e.clientY - rect.top);
    const ll = srcMap.containerPointToLatLng(pt);
    const p0 = [Number(ll.lat.toFixed(6)), Number(ll.lng.toFixed(6))];
    const color = inst.pencilColor || "#00f5d4";
    const weight = Number(inst.pencilWeight || 4);
    const opts = {
      color,
      weight,
      opacity: 0.96,
      lineCap: "round",
      lineJoin: "round",
      interactive: false,
      smoothFactor: 0.8,
      pane: "wmFreehandPane",
    };
    const polyL = L.polyline([p0, p0], opts).addTo(inst.strokesLeft);
    const polyR = L.polyline([p0, p0], opts).addTo(inst.strokesRight);

    inst.activeStroke = {
      pointerId: e.pointerId,
      srcMap,
      srcEl,
      lastPt: pt,
      color,
      weight,
      pts: [p0],
      polyL,
      polyR,
    };
  };

  const onPointerMove = (e) => {
    const act = inst.activeStroke;
    if (!act || act.srcEl !== srcEl || e.pointerId !== act.pointerId) return;
    e.preventDefault();
    e.stopPropagation();

    const rect = srcEl.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
    const pt = L.point(x, y);
    if (pt.distanceTo(act.lastPt) < 2.0) return;

    act.lastPt = pt;
    const ll = srcMap.containerPointToLatLng(pt);
    const p = [Number(ll.lat.toFixed(6)), Number(ll.lng.toFixed(6))];
    act.pts.push(p);
    if (act.pts.length === 2) {
      act.polyL.setLatLngs(act.pts);
      act.polyR.setLatLngs(act.pts);
    } else {
      act.polyL.addLatLng(p);
      act.polyR.addLatLng(p);
    }
  };

  const finishStroke = (e) => {
    const act = inst.activeStroke;
    if (!act || act.srcEl !== srcEl || e.pointerId !== act.pointerId) return;
    e.preventDefault();
    e.stopPropagation();
    try {
      if (srcEl.hasPointerCapture(e.pointerId)) {
        srcEl.releasePointerCapture(e.pointerId);
      }
    } catch (_) {}

    const pts = act.pts.length >= 2 ? act.pts : [act.pts[0], [...act.pts[0]]];
    const strokeObj = {
      id: `s_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      color: act.color,
      weight: act.weight,
      pts,
    };
    inst.activeStroke = null;
    inst.strokes.push(strokeObj);
    inst.version = Number(inst.version || 0) + 1;
    inst.latestSetStateValue("strokes", inst.strokes);
    inst.latestSetStateValue("version", inst.version);
  };

  srcEl.addEventListener("pointerdown", onPointerDown);
  srcEl.addEventListener("pointermove", onPointerMove);
  srcEl.addEventListener("pointerup", finishStroke);
  srcEl.addEventListener("pointercancel", finishStroke);

  return () => {
    srcEl.removeEventListener("pointerdown", onPointerDown);
    srcEl.removeEventListener("pointermove", onPointerMove);
    srcEl.removeEventListener("pointerup", finishStroke);
    srcEl.removeEventListener("pointercancel", finishStroke);
  };
}

function hydrateInstance(L, inst) {
  const data = inst.latestData;
  if (!data || !inst.mapLeft || !inst.mapRight) return;

  inst.aoiId = String(data.aoiId || "");
  inst.pencilEnabled = Boolean(data.pencilEnabled);
  inst.pencilColor = String(data.pencilColor || "#00f5d4");
  inst.pencilWeight = Number(data.pencilWeight || 4);
  inst.pencilBadgeText = data.vectors?.i18n?.pencil_badge || "✏️ Freehand";

  if (inst.titleLeft) inst.titleLeft.textContent = data.leftTitle || "";
  if (inst.titleRight) inst.titleRight.textContent = data.rightTitle || "";
  if (inst.legLeft && inst.lastLeftLeg !== data.leftLegendHtml) {
    inst.legLeft.innerHTML = data.leftLegendHtml || "";
    inst.lastLeftLeg = data.leftLegendHtml;
  }
  if (inst.legRight && inst.lastRightLeg !== data.rightLegendHtml) {
    inst.legRight.innerHTML = data.rightLegendHtml || "";
    inst.lastRightLeg = data.rightLegendHtml;
  }

  populateBasemapSelect(inst.selLeft, data.vectors?.i18n?.basemaps, inst.baseKeyLeft);
  populateBasemapSelect(inst.selRight, data.vectors?.i18n?.basemaps, inst.baseKeyRight);

  updateRasterOverlay(L, inst.mapLeft, inst.rastersLeft, "s2", data.s2Url, data.imageBounds, 210);
  updateRasterOverlay(L, inst.mapRight, inst.rastersRight, "s2", data.s2Url, data.imageBounds, 210);
  updateRasterOverlay(L, inst.mapLeft, inst.rastersLeft, "thematic", data.leftUrl, data.imageBounds, 220);
  updateRasterOverlay(L, inst.mapRight, inst.rastersRight, "thematic", data.rightUrl, data.imageBounds, 220);

  if (inst.lastVectorSig !== data.vectorSig) {
    inst.lastVectorSig = data.vectorSig;
    updateVectors(L, inst.mapLeft, inst.vecLeft, data.vectors);
    updateVectors(L, inst.mapRight, inst.vecRight, data.vectors);
  }

  rebuildDrawControls(L, inst);

  const incomingDrawVer = Number(data.drawVersion ?? 0);
  const itemsSig = JSON.stringify(data.vertexItems || []);
  if (incomingDrawVer !== inst.drawVer || itemsSig !== inst.lastVertexItemsSig) {
    inst.drawVer = incomingDrawVer;
    inst.lastVertexItemsSig = itemsSig;
    renderVertexItems(L, inst, data.vertexItems || []);
  }

  const incomingVer = Number(data.version ?? 0);
  if (!inst.activeStroke && incomingVer !== inst.version) {
    inst.version = incomingVer;
    inst.strokes = cloneStrokes(data.strokes);
    renderStrokesOnBoth(L, inst);
  }

  applyPencilMode(inst);
  inst.tryInitializeCamera();
}

export default function (component) {
  const { data, parentElement, setStateValue } = component;

  let inst = instances.get(parentElement);
  if (!inst) {
    inst = {
      mounted: true,
      latestData: data,
      latestSetStateValue: setStateValue,
      isSyncing: false,
      viewInitialized: false,
      initializedAoiId: null,
      aoiId: String(data?.aoiId || ""),
      camTimer: null,
      lastSentCamSig: null,
      baseKeyLeft: "esri_sat",
      baseKeyRight: "esri_sat",
      rastersLeft: {},
      rastersRight: {},
      lastVectorSig: null,
      lastLeftLeg: null,
      lastRightLeg: null,
      lastDrawStyleSig: null,
      lastVertexItemsSig: null,
      drawVer: -1,
      version: -1,
      strokes: [],
      activeStroke: null,
      cleanups: [],
      tryInitializeCamera: () => {},
    };
    instances.set(parentElement, inst);

    ensureLeafletAndDrawLoaded().then((L) => {
      if (!inst.mounted) return;
      const elLeft = parentElement.querySelector("#wm-map-left");
      const elRight = parentElement.querySelector("#wm-map-right");
      if (!elLeft || !elRight) return;

      inst.elLeft = elLeft;
      inst.elRight = elRight;
      inst.titleLeft = parentElement.querySelector("#wm-title-left");
      inst.titleRight = parentElement.querySelector("#wm-title-right");
      inst.selLeft = parentElement.querySelector("#wm-base-left");
      inst.selRight = parentElement.querySelector("#wm-base-right");
      inst.legLeft = parentElement.querySelector("#wm-leg-left");
      inst.legRight = parentElement.querySelector("#wm-leg-right");
      inst.badgeLeft = parentElement.querySelector("#wm-badge-left");
      inst.badgeRight = parentElement.querySelector("#wm-badge-right");

      const mapOpts = {
        zoomControl: true,
        attributionControl: false,
        zoomSnap: 0.25,
        zoomDelta: 0.5,
        wheelPxPerZoomLevel: 90,
        preferCanvas: false,
      };
      const mapLeft = L.map(elLeft, mapOpts);
      const mapRight = L.map(elRight, mapOpts);
      inst.mapLeft = mapLeft;
      inst.mapRight = mapRight;

      for (const m of [mapLeft, mapRight]) {
        const pane = m.createPane("wmFreehandPane");
        pane.style.zIndex = "615";
        pane.style.pointerEvents = "none";
        L.control.scale({ metric: true, imperial: false, position: "bottomright" }).addTo(m);
      }

      const tileUrls = inst.latestData?.tileUrls || {};
      inst.basesLeft = buildBasemapLayers(L, tileUrls);
      inst.basesRight = buildBasemapLayers(L, tileUrls);
      inst.basesLeft[inst.baseKeyLeft].addTo(mapLeft);
      inst.basesRight[inst.baseKeyRight].addTo(mapRight);

      if (inst.selLeft) {
        inst.selLeft.onchange = (e) => {
          const next = e.target.value;
          if (inst.basesLeft[inst.baseKeyLeft]) mapLeft.removeLayer(inst.basesLeft[inst.baseKeyLeft]);
          inst.baseKeyLeft = next;
          if (inst.basesLeft[next]) inst.basesLeft[next].addTo(mapLeft);
        };
      }
      if (inst.selRight) {
        inst.selRight.onchange = (e) => {
          const next = e.target.value;
          if (inst.basesRight[inst.baseKeyRight]) mapRight.removeLayer(inst.basesRight[inst.baseKeyRight]);
          inst.baseKeyRight = next;
          if (inst.basesRight[next]) inst.basesRight[next].addTo(mapRight);
        };
      }

      inst.vecLeft = L.layerGroup().addTo(mapLeft);
      inst.vecRight = L.layerGroup().addTo(mapRight);
      inst.editGroupLeft = new L.FeatureGroup().addTo(mapLeft);
      inst.mirrorGroupRight = L.layerGroup().addTo(mapRight);
      inst.badgesLeft = L.layerGroup().addTo(mapLeft);
      inst.badgesRight = L.layerGroup().addTo(mapRight);
      inst.strokesLeft = L.layerGroup().addTo(mapLeft);
      inst.strokesRight = L.layerGroup().addTo(mapRight);

      // Leaflet.draw events on BOTH maps!
      mapLeft.on(L.Draw.Event.CREATED, (e) => {
        const lyr = e.layer;
        lyr.__wmProps = { color: inst.pencilColor, weight: inst.pencilWeight };
        inst.editGroupLeft.addLayer(lyr);
        emitVertexDrawings(inst);
      });
      mapRight.on(L.Draw.Event.CREATED, (e) => {
        const lyr = e.layer;
        lyr.__wmProps = { color: inst.pencilColor, weight: inst.pencilWeight };
        inst.editGroupLeft.addLayer(lyr);
        emitVertexDrawings(inst);
      });
      mapLeft.on(L.Draw.Event.EDITED, () => emitVertexDrawings(inst));
      mapLeft.on(L.Draw.Event.DELETED, () => emitVertexDrawings(inst));

      const syncCamera = (src, dst) => {
        if (inst.isSyncing || !inst.viewInitialized) return;
        inst.isSyncing = true;
        try {
          dst.setView(src.getCenter(), src.getZoom(), { animate: false, noMoveStart: true });
        } finally {
          inst.isSyncing = false;
        }
      };

      const scheduleSaveCamera = (src) => {
        if (inst.isSyncing || !inst.viewInitialized) return;
        if (inst.camTimer) clearTimeout(inst.camTimer);
        inst.camTimer = setTimeout(() => {
          if (!inst.mounted || !inst.viewInitialized) return;
          const c = src.getCenter();
          const z = src.getZoom();
          const cam = {
            lat: Number(c.lat.toFixed(6)),
            lng: Number(c.lng.toFixed(6)),
            zoom: Number(z.toFixed(3)),
            aoi_id: inst.aoiId,
          };
          const sig = `${cam.lat}|${cam.lng}|${cam.zoom}|${cam.aoi_id}`;
          if (sig !== inst.lastSentCamSig) {
            inst.lastSentCamSig = sig;
            inst.latestSetStateValue("camera", cam);
          }
        }, 180);
      };

      mapLeft.on("move zoom", () => syncCamera(mapLeft, mapRight));
      mapRight.on("move zoom", () => syncCamera(mapRight, mapLeft));
      mapLeft.on("moveend zoomend", () => scheduleSaveCamera(mapLeft));
      mapRight.on("moveend zoomend", () => scheduleSaveCamera(mapRight));

      inst.tryInitializeCamera = () => {
        if (!inst.mapLeft || !inst.mapRight || !inst.elLeft) return;
        if (inst.elLeft.clientWidth < 80 || inst.elLeft.clientHeight < 80) return;

        const d = inst.latestData || {};
        const targetAoi = String(d.aoiId || "");
        if (inst.viewInitialized && inst.initializedAoiId === targetAoi) return;

        inst.isSyncing = true;
        let usedSaved = false;
        try {
          mapLeft.invalidateSize(false);
          mapRight.invalidateSize(false);
          const cam = d.camera;
          if (
            cam &&
            String(cam.aoi_id || "") === targetAoi &&
            Number.isFinite(Number(cam.lat)) &&
            Number.isFinite(Number(cam.lng)) &&
            Number.isFinite(Number(cam.zoom))
          ) {
            const cLat = Number(cam.lat);
            const cLng = Number(cam.lng);
            const cZoom = Number(cam.zoom);
            mapLeft.setView([cLat, cLng], cZoom, { animate: false });
            mapRight.setView([cLat, cLng], cZoom, { animate: false });
            inst.lastSentCamSig = `${Number(cLat.toFixed(6))}|${Number(cLng.toFixed(6))}|${Number(cZoom.toFixed(3))}|${targetAoi}`;
            usedSaved = true;
          } else if (Array.isArray(d.initialBounds) && d.initialBounds.length === 2) {
            mapLeft.fitBounds(d.initialBounds, { padding: [44, 44], maxZoom: 16, animate: false });
            mapRight.setView(mapLeft.getCenter(), mapLeft.getZoom(), { animate: false });
          } else if (Array.isArray(d.fallbackCenter)) {
            mapLeft.setView(d.fallbackCenter, Number(d.fallbackZoom || 13), { animate: false });
            mapRight.setView(d.fallbackCenter, Number(d.fallbackZoom || 13), { animate: false });
          }
          inst.initializedAoiId = targetAoi;
          inst.viewInitialized = true;
        } finally {
          inst.isSyncing = false;
        }
        if (!usedSaved) {
          scheduleSaveCamera(mapLeft);
        }
      };

      if (typeof ResizeObserver !== "undefined") {
        const ro = new ResizeObserver(() => {
          if (!inst.mounted || !inst.mapLeft || !inst.mapRight) return;
          if (!inst.viewInitialized || inst.initializedAoiId !== String(inst.latestData?.aoiId || "")) {
            inst.tryInitializeCamera();
          } else if (inst.elLeft.clientWidth > 80 && inst.elLeft.clientHeight > 80) {
            const c = inst.mapLeft.getCenter();
            const z = inst.mapLeft.getZoom();
            inst.isSyncing = true;
            try {
              inst.mapLeft.invalidateSize(false);
              inst.mapRight.invalidateSize(false);
              inst.mapLeft.setView(c, z, { animate: false });
              inst.mapRight.setView(c, z, { animate: false });
            } finally {
              inst.isSyncing = false;
            }
          }
        });
        ro.observe(elLeft);
        inst.cleanups.push(() => ro.disconnect());
      }

      inst.cleanups.push(attachFreehandHandlers(L, inst, mapLeft, elLeft));
      inst.cleanups.push(attachFreehandHandlers(L, inst, mapRight, elRight));

      hydrateInstance(L, inst);
      setTimeout(() => inst.tryInitializeCamera(), 90);
      setTimeout(() => inst.tryInitializeCamera(), 320);
    });
  } else {
    inst.latestData = data;
    inst.latestSetStateValue = setStateValue;
    if (window.L && inst.mapLeft && inst.mapRight) {
      hydrateInstance(window.L, inst);
    }
  }

  return () => {
    const cur = instances.get(parentElement);
    if (!cur) return;
    cur.mounted = false;
    if (cur.camTimer) clearTimeout(cur.camTimer);
    for (const fn of cur.cleanups) {
      try {
        fn();
      } catch (_) {}
    }
    try {
      if (cur.mapLeft) cur.mapLeft.remove();
      if (cur.mapRight) cur.mapRight.remove();
    } catch (_) {}
    instances.delete(parentElement);
  };
}
"""

_DUAL_MAP_SYNC_COMPONENT = st.components.v2.component(
    "water_model_dual_2d_sync",
    html=_DUAL_HTML,
    css=_DUAL_CSS,
    js=_DUAL_JS,
    isolate_styles=False,
)


def render_comparacion_2d_sincronizada(
    *,
    res: dict[str, Any],
    capa_izq: str,
    capa_der: str,
    opacidad: float,
    aoi_id: str,
    aoi_geom: dict[str, Any],
    umbral: float,
    cuenca_geom: dict[str, Any] | None = None,
    cuenca_meta: dict[str, Any] | None = None,
    recortar_aoi: bool = True,
    arr_override_izq: np.ndarray | None = None,
    arr_override_der: np.ndarray | None = None,
    campo_metrica_sub: str | None = None,
    etiqueta_metrica_sub: str | None = None,
    red_drenaje: dict[str, Any] | None = None,
    criterio_grosor_red: str = "grosor_px",
    s2_rgb: np.ndarray | None = None,
    subtitulo_izq: str | None = None,
    subtitulo_der: str | None = None,
    pencil_enabled: bool = False,
    pencil_color: str = "#00f5d4",
    pencil_weight: int = 4,
    vertex_items: list[dict] | None = None,
    metricas_por_uid: dict[str, dict] | None = None,
    idioma: str = "en",
) -> None:
    """
    Renders the side-by-side 2D thematic comparison viewer over ANY selected pair of `CAPAS`
    with real-time bidirectional camera sync (`st.session_state["wm_2d_camera"]`),
    bidirectional freehand pencil (`st.session_state["wm_freehand_strokes"]`),
    and bidirectional `Leaflet.draw` vertex geometries (`st.session_state["wm_draw_items"]`).
    """
    init_draw_session_state()

    info_izq = _preparar_rgba_capa(res, capa_izq, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override_izq)
    info_der = _preparar_rgba_capa(res, capa_der, opacidad, recortar_aoi=recortar_aoi, arr_override=arr_override_der)

    objetos_encuadre = (
        [aoi_geom]
        if (recortar_aoi and cuenca_geom is None and cuenca_meta is None)
        else [aoi_geom, cuenca_geom, cuenca_meta, res.get("bounds")]
    )
    dyn_c, dyn_z, bounds_sw_ne = encuadre_geometria(objetos_encuadre)

    es_es = (idioma == "es")
    etq_i = f"Mapa 1 · {subtitulo_izq}" if (es_es and subtitulo_izq) else (
        "Mapa 1" if es_es else (f"Map 1 · {subtitulo_izq}" if subtitulo_izq else "Map 1")
    )
    etq_d = f"Mapa 2 · {subtitulo_der}" if (es_es and subtitulo_der) else (
        "Mapa 2" if es_es else (f"Map 2 · {subtitulo_der}" if subtitulo_der else "Map 2")
    )
    titulo_izq = f"{capa_izq} ({subtitulo_izq})" if subtitulo_izq else capa_izq
    titulo_der = f"{capa_der} ({subtitulo_der})" if subtitulo_der else capa_der

    vectors = _preparar_overlays_vectoriales(
        aoi_geom=aoi_geom,
        cuenca_geom=cuenca_geom,
        cuenca_meta=cuenca_meta,
        campo_metrica_sub=campo_metrica_sub,
        etiqueta_metrica_sub=etiqueta_metrica_sub,
        red_drenaje=red_drenaje,
        criterio_grosor_red=criterio_grosor_red,
        idioma=idioma,
    )
    vector_sig = (
        f"{aoi_id}|{cuenca_meta.get('huc_codigo') if isinstance(cuenca_meta, dict) else 'none'}|"
        f"{campo_metrica_sub}|{etiqueta_metrica_sub}|{bool(red_drenaje)}|{criterio_grosor_red}|{idioma}"
    )

    cam_guardada = st.session_state.get("wm_2d_camera")
    if isinstance(cam_guardada, dict) and str(cam_guardada.get("aoi_id", "")) != str(aoi_id):
        cam_guardada = None

    strokes_actuales = list(st.session_state.get("wm_freehand_strokes", []))
    ver_actual = int(st.session_state.get("wm_strokes_ver", 0))
    draw_ver_actual = int(st.session_state.get("wm_draw_ver", 0))
    vertex_js = _serializar_items_para_js(vertex_items or [], metricas_por_uid or {})

    img_bounds = [[float(res["bounds"][0][0]), float(res["bounds"][0][1])],
                  [float(res["bounds"][1][0]), float(res["bounds"][1][1])]]

    payload = {
        "aoiId": str(aoi_id),
        "fallbackCenter": [float(dyn_c[0]), float(dyn_c[1])],
        "fallbackZoom": float(dyn_z),
        "initialBounds": bounds_sw_ne,
        "camera": cam_guardada,
        "imageBounds": img_bounds,
        "leftTitle": titulo_izq,
        "rightTitle": titulo_der,
        "leftUrl": _rgba_to_data_url(info_izq["rgba"]),
        "rightUrl": _rgba_to_data_url(info_der["rgba"]),
        "s2Url": _rgba_to_data_url(s2_rgb) if s2_rgb is not None else None,
        "leftLegendHtml": _leyenda_embebida_html(capa_izq, info_izq, umbral, etiqueta_panel=etq_i),
        "rightLegendHtml": _leyenda_embebida_html(capa_der, info_der, umbral, etiqueta_panel=etq_d),
        "vectors": vectors,
        "vectorSig": vector_sig,
        "tileUrls": {
            "esri_sat": ESRI,
            "google_sat": GOOGLE_SAT,
            "google_hyb": GOOGLE_HYB,
            "dark": ESRI_DARK,
        },
        "pencilEnabled": bool(pencil_enabled),
        "pencilColor": str(pencil_color),
        "pencilWeight": int(pencil_weight),
        "strokes": strokes_actuales,
        "version": ver_actual,
        "vertexItems": vertex_js,
        "drawVersion": draw_ver_actual,
    }

    _DUAL_MAP_SYNC_COMPONENT(
        key=COMP_KEY,
        data=payload,
        on_strokes_change=lambda: None,
        on_version_change=lambda: None,
        on_drawings_change=lambda: None,
        on_draw_version_change=lambda: None,
        on_camera_change=lambda: None,
    )
