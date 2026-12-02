"""Global configuration: authorship, hydrological reference tables and styles (dark theme)."""

AUTOR = "© 2026 Ariel Macías | Agronomy Engineer & GIS Analyst"

# Default hydrophysical properties by USDA textural class (approx. Rawls et al. / Saxton & Rawls)
# fc / wp: volumetric %; ksat: mm/h; por: porosity (m3/m3); hsg: hydrologic group; psi_m: mean capillary suction (m)
TEXTURA_DEFECTO = {
    "Sand":            dict(fc=12, wp=5,  ksat=210.0, hsg="A", por=0.43, psi_m=0.07),
    "Loamy sand":      dict(fc=14, wp=6,  ksat=60.0,  hsg="A", por=0.44, psi_m=0.10),
    "Sandy loam":      dict(fc=20, wp=9,  ksat=26.0,  hsg="B", por=0.45, psi_m=0.18),
    "Loam":            dict(fc=28, wp=14, ksat=13.0,  hsg="B", por=0.46, psi_m=0.32),
    "Silt loam":       dict(fc=31, wp=11, ksat=7.0,   hsg="B", por=0.48, psi_m=0.50),
    "Silt":            dict(fc=30, wp=6,  ksat=7.0,   hsg="B", por=0.48, psi_m=0.55),
    "Sandy clay loam": dict(fc=27, wp=17, ksat=4.0,   hsg="C", por=0.42, psi_m=0.38),
    "Clay loam":       dict(fc=36, wp=22, ksat=2.5,   hsg="D", por=0.47, psi_m=0.52),
    "Silty clay loam": dict(fc=38, wp=22, ksat=1.5,   hsg="C", por=0.50, psi_m=0.60),
    "Sandy clay":      dict(fc=36, wp=25, ksat=1.2,   hsg="C", por=0.43, psi_m=0.48),
    "Silty clay":      dict(fc=41, wp=27, ksat=0.9,   hsg="D", por=0.51, psi_m=0.68),
    "Clay":            dict(fc=42, wp=30, ksat=0.6,   hsg="D", por=0.50, psi_m=0.75),
}

# Typical effective root depth per crop (cm) for the agronomic vs. edaphic criterion
PROF_RADICULAR_CULTIVOS = {
    "Custom (use slider)": None,
    "Corn (Zea mays) — 120 cm": 120,
    "Soybean (Glycine max) — 100 cm": 100,
    "Wheat / Winter cereals — 90 cm": 90,
    "Grain sorghum — 110 cm": 110,
    "Sunflower — 130 cm": 130,
    "Cotton — 110 cm": 110,
    "Alfalfa / Pastures — 150 cm": 150,
    "Vegetables / Shallow roots — 60 cm": 60,
}

TEXTURA_ES = {
    "Sand": "Sand", "Loamy sand": "Loamy sand", "Sandy loam": "Sandy loam",
    "Loam": "Loam", "Silt loam": "Silt loam", "Silt": "Silt",
    "Sandy clay loam": "Sandy clay loam", "Clay loam": "Clay loam",
    "Silty clay loam": "Silty clay loam", "Sandy clay": "Sandy clay",
    "Silty clay": "Silty clay", "Clay": "Clay",
}

# Curve number (SCS-CN, AMC II condition) by hydrologic group
CN_DESNUDO  = {"A": 77.0, "B": 86.0, "C": 91.0, "D": 94.0}   # bare soil / fallow
CN_VEGETADO = {"A": 39.0, "B": 61.0, "C": 74.0, "D": 80.0}   # dense cover (high NDVI)

CSS_GLOBAL = """
<style>
.stApp {background: linear-gradient(180deg,#0b1320 0%,#0e1a2c 100%); color:#dce6f2;}
section[data-testid="stSidebar"] {background:#0d1727; border-right:1px solid #1f3350;}
h1,h2,h3,h4 {color:#e8f1fb;}
.tarjeta {background:#111c2e; border:1px solid #1f3350; border-left:4px solid #2fd4a7;
          border-radius:10px; padding:12px 14px; margin-bottom:8px;}
.tarjeta.agua {border-left-color:#2f9bff;}
.tarjeta.alerta {border-left-color:#ff6b6b;}
.tarjeta.suelo {border-left-color:#d9a441;}
.tarjeta .t {font-size:11px; color:#7a99b8; text-transform:uppercase; letter-spacing:.06em;}
.tarjeta .v {font-size:24px; font-weight:700; color:#e8f1fb;}
.tarjeta .u {font-size:12px; color:#7a99b8; margin-left:4px;}
.tarjeta .s {font-size:11px; color:#5f7c9b;}
div[data-testid="stTabs"] button {font-weight:600;}
.stepper-wrap {display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin:6px 0 12px 0;}
.step-box {background:#101b2d; border:1px solid #1f3350; border-top:3px solid #3c5a78;
           border-radius:9px; padding:9px 12px;}
.step-box.ok {border-top-color:#2fd4a7; background:#0f2030;}
.step-box.activo {border-top-color:#2f9bff; background:#12243b;}
.step-box .sn {font-size:10.5px; font-weight:700; color:#8da6c2; text-transform:uppercase; letter-spacing:.05em;}
.step-box .st {font-size:13.5px; font-weight:700; color:#e8f1fb; margin-top:2px;}
.step-box .sd {font-size:11.5px; color:#7a99b8; margin-top:2px;}
.paso-header {background:linear-gradient(90deg,rgba(47,155,255,.14),rgba(17,28,46,.35));
              border:1px solid #1f3350; border-left:4px solid #2f9bff; border-radius:9px;
              padding:10px 14px; margin:14px 0 10px 0;}
.paso-header.ok {border-left-color:#2fd4a7;}
.paso-header .pt {font-size:15.5px; font-weight:700; color:#e8f1fb; margin:0;}
.paso-header .ps {font-size:12px; color:#9bb3cc; margin-top:2px;}
</style>
"""

CSS_WATERMARK = (
    "<style>.marca-agua{position:fixed;right:14px;bottom:8px;z-index:9999;font-size:11px;"
    "color:rgba(160,185,210,.55);pointer-events:none;letter-spacing:.03em;}</style>"
    "<div class='marca-agua'>__AUTOR__</div>"
).replace("__AUTOR__", AUTOR)


def tarjeta(titulo, valor, unidad="", sub="", tipo=""):
    """Returns the HTML of a styled metric card."""
    return (f"<div class='tarjeta {tipo}'><div class='t'>{titulo}</div>"
            f"<div class='v'>{valor}<span class='u'>{unidad}</span></div>"
            f"<div class='s'>{sub}</div></div>")
