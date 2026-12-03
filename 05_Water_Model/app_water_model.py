# ============================================================
# 💧 Water Model — Surface water balance and 3D hydrological modeling
# © 2026 Ariel Macías | Agronomy Engineer & GIS Analyst
# Data: Sentinel-2 · 3DEP · USDA-NRCS (SSURGO) · CHIRPS · ERA5-Land
# Run with:  streamlit run app_water_model.py
# ============================================================
import time
import warnings
import streamlit as st
import streamlit.components.v1 as components

warnings.filterwarnings("ignore")

# Page config must be the first Streamlit command
st.set_page_config(page_title="Water Model · Water balance", page_icon="💧",
                   layout="wide", initial_sidebar_state="expanded")

from water_model.config import CSS_GLOBAL, CSS_WATERMARK, PROF_RADICULAR_CULTIVOS  # noqa: E402
from water_model.gee_client import init_gee  # noqa: E402
from water_model.pipeline import ejecutar_pipeline  # noqa: E402
from water_model.guide_utils import render_tab_guia, generar_guia_pdf_bytes  # noqa: E402
from water_model.draw_measure import init_draw_session_state  # noqa: E402
from water_model import ui_tabs as ui  # noqa: E402

st.markdown(CSS_GLOBAL, unsafe_allow_html=True)
st.markdown(CSS_WATERMARK, unsafe_allow_html=True)
st.markdown("<h1 style='font-size:28px;padding:10px 0 0'>💧 Water Model · Surface and subsurface water balance</h1>",
            unsafe_allow_html=True)
st.caption("Guided flow: 1) AOI → 2) CHIRPS/ERA5 event → 3) Watersheds and Network → 4) Hydro-pedological simulation, 2D/3D and Agronomic Report")
st.markdown(
    "<div style='background:rgba(47,155,255,.11);border:1px solid #1f3d63;border-left:4px solid #00f5d4;"
    "border-radius:8px;padding:8px 14px;margin:4px 0 10px 0;font-size:13px;color:#dce6f2'>"
    "📘 <b>User guide and technical information available:</b> In the <b>final tab (<code>📘 Guide & PDF</code>)</b> "
    "you will find step-by-step instructions for using the application, how the model works physically, "
    "the functions used, how to interpret each result, and the bibliography (also downloadable as a <b>PDF</b>)."
    "</div>",
    unsafe_allow_html=True,
)

# ── Session state ─────────────────────────────────────────
for k, v in {"gee_ok": False, "aoi": None, "cuenca": None}.items():
    st.session_state.setdefault(k, v)
init_draw_session_state()

# ── Google Earth Engine connection ───────────────────────────
if not st.session_state["gee_ok"]:
    ok, metodo, err = init_gee()
    st.session_state["gee_ok"] = ok
    if not ok:
        st.error(f"❌ Could not connect to Google Earth Engine ({metodo}): {err}")
        st.info("Configure `.streamlit/secrets.toml` with `[gee_service_account]` (and optionally `gee_project`) "
                "or authenticate with `earthengine authenticate`.")
        st.stop()

# ── Top anchor, progress bar (Steps 1 to 4) and loading container ──
st.markdown("<div id='ancla-tope-ejecucion'></div>", unsafe_allow_html=True)
contenedor_stepper = st.container()
contenedor_carga = st.container()


def _desplazar_vista_arriba():
    """Automatically scrolls the window to the top loading panel as soon as the model starts running."""
    marca_ts = int(time.time() * 1000)
    components.html(
        f"""
        <!-- scroll-trigger-{marca_ts} -->
        <script>
        (function() {{
          function irArriba() {{
            try {{
              const pdoc = window.parent.document;
              const ancla = pdoc.getElementById('ancla-tope-ejecucion');
              if (ancla && ancla.scrollIntoView) {{
                ancla.scrollIntoView({{behavior: 'smooth', block: 'start'}});
              }}
              const selectores = [
                '[data-testid="stMain"]',
                'section.main',
                '[data-testid="stAppViewContainer"]',
                '.main'
              ];
              selectores.forEach(function(sel) {{
                const el = pdoc.querySelector(sel);
                if (el && typeof el.scrollTo === 'function') {{
                  el.scrollTo({{top: 0, behavior: 'smooth'}});
                }} else if (el) {{
                  el.scrollTop = 0;
                }}
              }});
              if (window.parent && typeof window.parent.scrollTo === 'function') {{
                window.parent.scrollTo({{top: 0, behavior: 'smooth'}});
              }}
            }} catch (e) {{}}
          }}
          irArriba();
          setTimeout(irArriba, 90);
          setTimeout(irArriba, 260);
        }})();
        </script>
        """,
        height=0,
    )

# ── Main tabs ordered according to the logical workflow ──
tabs = st.tabs([
    "🧭 1. Configure Data",
    "🧱 Soil",
    "🌦️ Climate and Vegetation",
    "💧 Water Balance",
    "🗺️ 2D Map",
    "🧊 3D Model",
    "🌾 Agronomic Report",
    "📘 Guide & PDF",
])

# 1) Render the guided configuration tab first (Steps 1 -> 4)
par_entrada = {}
run_paso4 = False
with tabs[0]:
    try:
        par_entrada, run_paso4 = ui.render_tab_configuracion()
    except Exception as e_cfg:  # noqa: BLE001
        st.error(f"Error in the configuration panel: {e_cfg}")

# 2) Sidebar: step summary + quick run + advanced parameters + Guide PDF download
with st.sidebar:
    st.markdown("### 🧭 Workflow")
    aoi_sb = st.session_state.get("aoi")
    cuenca_sb = st.session_state.get("cuenca")
    modo_sb = str(par_entrada.get("modo_p", "Manual (mm)"))
    det_sb = par_entrada.get("detalle_evento")
    lim_sb = par_entrada.get("limite_analisis", "aoi")

    txt_sb_aoi = f"`{aoi_sb['area_ha']:,.1f} ha`" if aoi_sb else "⚠️ *Define it in Step 1*"
    if det_sb:
        txt_sb_ev = f"`{det_sb['fecha_pico_str']}` ({det_sb['p_total_mm']:.0f} mm)"
    elif modo_sb.startswith("Manual"):
        txt_sb_ev = f"`Manual {par_entrada.get('p_manual', 60):.0f} mm`"
    else:
        txt_sb_ev = f"`{modo_sb.split(' (')[0]}`"

    if lim_sb == "aoi":
        txt_sb_alc = "`AOI only`"
    elif lim_sb == "aoi_aporte_cuenca":
        txt_sb_alc = f"`AOI + {cuenca_sb['huc_codigo']}`" if cuenca_sb else "`AOI + Subwatershed`"
    else:
        txt_sb_alc = "`Whole subwatershed`"

    st.markdown(
        f"**1️⃣ AOI:** {txt_sb_aoi}  \n"
        f"**2️⃣ Event:** {txt_sb_ev}  \n"
        f"**3️⃣ Scope:** {txt_sb_alc}"
    )

    run_sidebar = st.button(
        "▶️ Run model",
        type="primary",
        use_container_width=True,
        disabled=aoi_sb is None,
        key="btn_ejecutar_sidebar",
        help="Run or update the model from any tab using the active configuration.",
    )
    if aoi_sb is None:
        st.caption("First complete **Step 1 (AOI)** in the **🧭 1. Configure Data** tab.")

    st.download_button(
        "📘 Download User Guide (.PDF)",
        data=generar_guia_pdf_bytes(),
        file_name="Technical_and_User_Guide_Water_Model.pdf",
        mime="application/pdf",
        use_container_width=True,
        key="btn_dl_guia_sidebar",
        help="Download the full manual (usage steps, physics, functions, interpretation and bibliography).",
    )

    st.markdown("---")
    st.markdown("### ⚙️ Model Parameters")
    st.caption("Recommended values are preconfigured. Adjust them if you want to refine soil, grid or routing.")

    with st.expander("🧱 Soil Profile and Roots", expanded=True):
        modo_prof_etq = st.selectbox(
            "Effective depth criterion",
            [
                ("restrictivo", "Most restrictive: min(Agronomic, Edaphic SSURGO)"),
                ("agronomica", "Agronomic / Crop root depth"),
                ("edafica", "Actual edaphic profile depth (SSURGO)"),
            ],
            format_func=lambda x: x[1],
            help=(
                "Defines how to compute the profile retention volume: 'Most restrictive' compares the crop "
                "root depth with the actual SSURGO effective depth and adopts the lower value."
            ),
        )
        modo_prof = modo_prof_etq[0]

        cultivo_sel = st.selectbox(
            "Reference crop (root depth)",
            list(PROF_RADICULAR_CULTIVOS.keys()),
            help="Preselects the typical root depth of field crops or lets you adjust it manually.",
        )
        prof_preset = PROF_RADICULAR_CULTIVOS[cultivo_sel]
        prof_cm = st.slider(
            "Agronomic / root depth (cm)",
            30, 200, int(prof_preset) if prof_preset is not None else 100, 10,
            disabled=(modo_prof == "edafica" or prof_preset is not None),
            help="Target root depth (cm) to integrate FC, PWP, AWC, porosity and Ksat.",
        )
        if prof_preset is not None:
            prof_cm = int(prof_preset)

    with st.expander("🛰️ UTM Grid, DEM and Sentinel-2", expanded=False):
        res_m = st.selectbox(
            "Grid resolution (m)",
            [0, 10, 20, 30, 50],
            format_func=lambda x: "Automatic" if x == 0 else f"{x} m",
            help="Cell size (m) of the UTM grid. 'Automatic' adjusts between 10 and 50 m depending on the evaluated area.",
        )
        suavizado = st.slider(
            "DEM smoothing (iterations)",
            0, 3, 1,
            help="Passes of an edge-preserving conservative Gaussian filter with despiking (3.5 MAD) on the 3DEP DEM.",
        )
        dias_s2 = st.slider(
            "Sentinel-2 window (days)",
            15, 120, 45, 5,
            help="Prior window used to build the cloud-free Sentinel-2 mosaic (NDVI, NDWI, SAVI, LAI).",
        )

    with st.expander("🧮 Antecedent Moisture and Routing", expanded=False):
        peso_ndwi = st.slider(
            "NDWI weight in antecedent moisture",
            0.0, 1.0, 0.3, 0.05,
            help="Weighting between surface ERA5-Land (0 = ERA5 only) and Sentinel-2 NDWI (1 = NDWI only).",
        )
        n_iter = st.slider(
            "2D routing iterations",
            100, 1500, 500, 50,
            help="Maximum number of 2D cellular automaton steps for runoff toward depressions.",
        )

# 3) Run the pipeline when either button is pressed (Step 4 or sidebar)
if (run_paso4 or run_sidebar) and par_entrada:
    with contenedor_carga:
        _desplazar_vista_arriba()
        ejecutar_pipeline({
            **par_entrada,
            "prof_cm": prof_cm,
            "modo_prof": modo_prof,
            "dias_s2": dias_s2,
            "res_m": res_m,
            "suavizado": suavizado,
            "peso_ndwi": peso_ndwi,
            "n_iter": n_iter,
        })

# 4) Update the top steps bar and notices with the latest state
with contenedor_stepper:
    ui.render_barra_pasos(par_entrada)

with contenedor_carga:
    for aviso in st.session_state.get("avisos", []):
        st.warning(aviso)

# 5) Render results tabs, Agronomic Report (at the end of results) and Guide / PDF
vistas_restantes = [
    (tabs[1], ui.render_tab_suelo),
    (tabs[2], ui.render_tab_clima),
    (tabs[3], ui.render_tab_balance),
    (tabs[4], ui.render_tab_mapa),
    (tabs[5], ui.render_tab_3d),
    (tabs[6], ui.render_tab_agronomico),
    (tabs[7], render_tab_guia),
]
for tab_obj, fn_vista in vistas_restantes:
    with tab_obj:
        try:
            fn_vista()
        except Exception as e:  # noqa: BLE001  (a tab with an error must not bring down the app)
            st.error(f"Error rendering the tab: {e}")
