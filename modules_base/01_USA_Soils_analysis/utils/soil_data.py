"""
Soil Data Access (SDA) & WFS utilities for USDA-NRCS data.
"""
import io
import warnings
import requests
import pandas as pd
import geopandas as gpd
from shapely import wkt as sh_wkt
from shapely.geometry import Polygon, box, mapping
from shapely.ops import transform as sh_transform, unary_union

warnings.filterwarnings("ignore", message="Unverified HTTPS request")

WFS_URLS = [
    ("https://sdmdataaccess.nrcs.usda.gov/Spatial/SDMNAD83Geographic.wfs", "MapunitPoly", "GML3"),
    ("https://sdmdataaccess.sc.egov.usda.gov/Spatial/SDMWGS84Geographic.wfs", "mapunitpoly", "GML3"),
    ("https://sdmdataaccess.sc.egov.usda.gov/Spatial/SDMWGS84Geographic.wfs", "mapunitpoly", None),
]
SDA_URLS = [
    "https://sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest",
    "https://sdmdataaccess.nrcs.usda.gov/tabular/post.rest",
]
WFS_URL = WFS_URLS[0][0]
SDA_URL = SDA_URLS[0]

MAX_DEPTH_CM = 80
N_FACTOR = 0.05

TEXTURE_PALETTE = {
    "Clay": "#8B0000",
    "Silty Clay": "#B22222",
    "Sandy Clay": "#CD5C5C",
    "Clay Loam": "#D2691E",
    "Sandy Clay Loam": "#A0522D",
    "Silty Clay Loam": "#C68642",
    "Silt Loam": "#DEB887",
    "Silt": "#F5DEB3",
    "Loam": "#8FBC8F",
    "Loamy Sand": "#F4A460",
    "Sand": "#EDC9Af",
    "No Data": "#AAAAAA",
}

HORIZON_COLS = [
    "mukey", "cokey", "compname", "comppct_r", "majcompflag",
    "chkey", "hzname", "hzdept_r", "hzdepb_r",
    "sandtotal_r", "silttotal_r", "claytotal_r",
    "dbovendry_r",
    "wtenthbar_r", "wthirdbar_r", "wfifteenbar_r",
    "om_r", "ph1to1h2o_r",
    "ec_r", "ecec_r", "esp_r", "sar_r", "cec7_r",
]

NUMERIC_COLS = HORIZON_COLS[3:4] + HORIZON_COLS[7:]

MAP_VARIABLES = {
    "Clay / Arcilla (%)": "claytotal_r",
    "Sand / Arena (%)": "sandtotal_r",
    "Silt / Limo (%)": "silttotal_r",
    "Bulk Density / Dens. ap. (g/cm³)": "dbovendry_r",
    "Water 10 kPa (%)": "wtenthbar_r",
    "Water 33 kPa (%)": "wthirdbar_r",
    "Water 1500 kPa (%)": "wfifteenbar_r",
    "Organic Matter / MO (%)": "om_r",
    "pH (H₂O 1:1)": "ph1to1h2o_r",
    "EC / CE (dS/m)": "ec_r",
    "ECEC (cmol/kg)": "ecec_r",
    "ESP / PSI (%)": "esp_r",
    "SAR": "sar_r",
    "CEC / CIC (cmol/kg)": "cec7_r",
}


def get_texture_class(sand, silt, clay):
    if any(pd.isna([sand, silt, clay])):
        return "No Data"
    s, si, c = float(sand), float(silt), float(clay)
    if c >= 40 and s <= 45 and si <= 40:
        return "Clay"
    if c >= 40 and si >= 40:
        return "Silty Clay"
    if c >= 35 and s >= 45:
        return "Sandy Clay"
    if c >= 27 and s <= 45 and si >= 28:
        return "Clay Loam"
    if c >= 27 and s >= 45:
        return "Sandy Clay Loam"
    if c >= 27 and si >= 60:
        return "Silty Clay Loam"
    if si >= 50 and c < 27:
        return "Silt Loam"
    if si >= 80 and c < 12:
        return "Silt"
    if s >= 85 and c < 10:
        return "Sand"
    if s >= 70 and c < 15:
        return "Loamy Sand"
    return "Loam"


def _post_sda(sql):
    """Query USDA Soil Data Access Tabular service with automatic mirror fallback."""
    ult_err = None
    for url in SDA_URLS:
        for use_json in (False, True):
            try:
                if use_json:
                    r = requests.post(url, json={"query": sql, "format": "JSON"}, verify=False, timeout=60)
                else:
                    r = requests.post(url, data={"query": sql, "format": "JSON"}, verify=False, timeout=60)
                if r.status_code == 200:
                    return r.json()
                ult_err = f"HTTP {r.status_code}"
            except Exception as e:
                ult_err = str(e)
    raise ConnectionError(f"USDA SDA Tabular connection failed ({ult_err}).")


def _fetch_soils_via_sda_sql(field_geom_shp):
    """
    Fallback when USDA WFS throws HTTP 500/502: fetch exact SSURGO mupolygon geometries,
    mukey, and musym directly from USDA Soil Data Access SQL Tabular endpoint.
    """
    minx, miny, maxx, maxy = field_geom_shp.bounds
    for wkt_geom in (field_geom_shp.wkt, box(minx - 0.001, miny - 0.001, maxx + 0.001, maxy + 0.001).wkt):
        sql = f"""
        SELECT CAST(p.mukey AS VARCHAR(30)) AS mukey,
               CAST(ISNULL(mu.musym, p.musym) AS VARCHAR(30)) AS musym,
               p.mupolygongeo.STAsText() AS wkt
        FROM mupolygon AS p
        LEFT JOIN mapunit AS mu ON mu.mukey = p.mukey
        WHERE p.mupolygonkey IN (
            SELECT DISTINCT mupolygonkey
            FROM SDA_Get_Mupolygonkey_from_intersection_with_WktWgs84('{wkt_geom}')
        )"""
        data = _post_sda(sql)
        rows = data.get("Table", []) if isinstance(data, dict) else []
        if rows:
            records = []
            geoms = []
            for r in rows:
                if len(r) >= 3 and r[2]:
                    try:
                        g = sh_wkt.loads(r[2])
                        if not g.is_valid:
                            g = g.buffer(0)
                        records.append({"mukey": str(r[0]), "musym": str(r[1] or r[0])})
                        geoms.append(g)
                    except Exception:
                        continue
            if geoms:
                return gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:4326")
    raise ValueError("No soil polygons returned from USDA SDA SQL.")


def fetch_wfs_soils(field_geom_shp):
    """
    Download soil polygons from USDA WFS for a given Shapely geometry,
    with automatic fallback to USDA SDA SQL (mupolygon WKT) when WFS returns HTTP 500/502.
    """
    minx, miny, maxx, maxy = field_geom_shp.bounds
    bbox_str = f"{minx:.6f},{miny:.6f},{maxx:.6f},{maxy:.6f}"
    gdf_soils = None

    for wfs_url, typename, out_fmt in WFS_URLS:
        try:
            params = {
                "SERVICE": "WFS",
                "VERSION": "1.0.0",
                "REQUEST": "GetFeature",
                "TYPENAME": typename,
                "BBOX": bbox_str,
                "SRSNAME": "EPSG:4326",
            }
            if out_fmt:
                params["OUTPUTFORMAT"] = out_fmt
            response = requests.get(wfs_url, params=params, verify=False, timeout=35)
            if response.status_code != 200 or b"Exception" in response.content[:500]:
                continue
            gdf_tmp = gpd.read_file(io.BytesIO(response.content))
            if not gdf_tmp.empty:
                gdf_tmp.columns = [c.lower() for c in gdf_tmp.columns]
                if gdf_tmp.crs is None:
                    gdf_tmp = gdf_tmp.set_crs("EPSG:4326")
                xmin, ymin, _, _ = gdf_tmp.total_bounds
                if xmin > 0 and ymin < 0:
                    gdf_tmp["geometry"] = gdf_tmp.geometry.apply(lambda g: sh_transform(lambda x, y, z=None: (y, x), g))
                if "musym" not in gdf_tmp.columns:
                    gdf_tmp["musym"] = gdf_tmp["mukey"].astype(str)
                gdf_soils = gdf_tmp
                break
        except Exception:
            continue

    if gdf_soils is None or gdf_soils.empty:
        gdf_soils = _fetch_soils_via_sda_sql(field_geom_shp)

    if gdf_soils.empty:
        raise ValueError("No soil data found in this area. USDA data is limited to US territory.")
    gdf_field = gpd.GeoDataFrame(index=[0], crs="epsg:4326", geometry=[field_geom_shp])
    gdf_soils = gdf_soils.to_crs("EPSG:4326")
    gdf_clipped = gpd.overlay(gdf_soils, gdf_field, how="intersection")
    return gdf_clipped


def fetch_texture_data(mukeys_str):
    """Query dominant texture for each map unit."""
    if not mukeys_str or mukeys_str == "()":
        return pd.DataFrame(columns=["mukey", "pct", "sand", "silt", "clay", "texture"])
    sql = f"""
SELECT c.mukey, c.comppct_r, ch.sandtotal_r, ch.silttotal_r, ch.claytotal_r
FROM component AS c
LEFT JOIN chorizon AS ch ON c.cokey = ch.cokey
WHERE c.mukey IN {mukeys_str}
AND ch.hzdept_r = (SELECT MIN(hzdept_r) FROM chorizon WHERE chorizon.cokey = c.cokey)
ORDER BY c.mukey, c.comppct_r DESC
"""
    df = pd.DataFrame(columns=["mukey", "pct", "sand", "silt", "clay", "texture"])
    data = _post_sda(sql)
    if isinstance(data, dict) and data.get("Table"):
        df = pd.DataFrame(
            data["Table"], columns=["mukey", "pct", "sand", "silt", "clay"]
        )
        df["mukey"] = df["mukey"].astype(str)
        for col in ("pct", "sand", "silt", "clay"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df["pct"] = df["pct"].fillna(0.0)
        df["texture"] = df.apply(
            lambda row: get_texture_class(row["sand"], row["silt"], row["clay"]), axis=1
        )
    return df


def fetch_horizon_data(mukeys_str):
    """Full horizon query with all agronomic properties."""
    sql = (
        "SELECT\n"
        "    c.mukey, c.cokey, c.compname, c.comppct_r, c.majcompflag,\n"
        "    ch.chkey, ch.hzname, ch.hzdept_r, ch.hzdepb_r,\n"
        "    ch.sandtotal_r, ch.silttotal_r, ch.claytotal_r,\n"
        "    ch.dbovendry_r,\n"
        "    ch.wtenthbar_r, ch.wthirdbar_r, ch.wfifteenbar_r,\n"
        "    ch.om_r,\n"
        "    ch.ph1to1h2o_r,\n"
        "    ch.ec_r, ch.ecec_r,\n"
        "    ch.esp_r, ch.sar_r,\n"
        "    ch.cec7_r\n"
        "FROM component AS c\n"
        "LEFT JOIN chorizon AS ch ON c.cokey = ch.cokey\n"
        f"WHERE c.mukey IN {mukeys_str}\n"
        "  AND ch.hzdept_r IS NOT NULL\n"
        "  AND ch.hzdepb_r IS NOT NULL\n"
        "ORDER BY c.mukey, c.comppct_r DESC, ch.hzdept_r ASC"
    )
    df = pd.DataFrame()
    data = _post_sda(sql)
    if "Table" in data:
        df = pd.DataFrame(data["Table"], columns=HORIZON_COLS)
        for col in NUMERIC_COLS:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df["n_estimado_r"] = df["om_r"] * N_FACTOR
        df["thickness_cm"] = df["hzdepb_r"] - df["hzdept_r"]
    return df


def build_mukeys_str(mukeys_series):
    vals = [int(k) for k in pd.Series(mukeys_series).dropna().unique() if str(k).strip()]
    if not vals:
        return "()"
    mukeys = tuple(vals)
    return f"({mukeys[0]})" if len(mukeys) == 1 else str(mukeys).replace(",)", ")")


def calc_weighted_average(df_comp, variable, max_depth=MAX_DEPTH_CM):
    import numpy as np
    df = df_comp.copy()
    df["top_eff"] = df["hzdept_r"].clip(lower=0, upper=max_depth)
    df["bot_eff"] = df["hzdepb_r"].clip(lower=0, upper=max_depth)
    df["esp_eff"] = df["bot_eff"] - df["top_eff"]
    df = df[(df["esp_eff"] > 0) & df[variable].notna()].copy()
    if df.empty:
        return np.nan
    total_esp = df["esp_eff"].sum()
    return (df[variable] * df["esp_eff"]).sum() / total_esp if total_esp > 0 else np.nan
