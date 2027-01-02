"""Three.js + glTF (.glb) 3D facility viewer backed by `vessels/` parametric kit.

Replaces the previous Plotly 3D scene builder with authentic PBR oilfield models
generated on the fly (only `numpy` required — no Blender needed on the server)
and rendered interactively in Streamlit via Three.js (`GLTFLoader` +
`OrbitControls` + raycast hover tooltips).

Coordinate conversion:
    DB layout columns are stored in **feet** (`x_ft` East-West, `y_ft`
    North-South, `z_ft` Elevation). glTF / Three.js uses **meters, Y-up**:
        three_x = x_ft * 0.3048
        three_y = z_ft * 0.3048
        three_z = y_ft * 0.3048
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import streamlit.components.v1 as components

import physics

PROJECT_ROOT = Path(__file__).resolve().parent
VESSELS_DIR = PROJECT_ROOT / "vessels"
MODELS_DIR = PROJECT_ROOT / "models"
EDITOR_COMPONENT_DIR = PROJECT_ROOT / "threejs_editor_component"

_EDITOR_COMPONENT = components.declare_component(
    "threejs_facility_editor",
    path=str(EDITOR_COMPONENT_DIR),
)

if str(VESSELS_DIR) not in sys.path:
    sys.path.insert(0, str(VESSELS_DIR))

import build_vessels as bv  # type: ignore  # noqa: E402
from mesh_lib import SceneBuilder, build_palette  # type: ignore  # noqa: E402

FT = bv.FT  # 0.3048 m/ft

STATUS_COLORS: Dict[str, str] = {
    "Retire / Below t_min": "#8B0000",
    "Critical": "#D64545",
    "Watch": "#E09F3E",
    "Healthy": "#2A9D8F",
}

ALERT_COLORS: Dict[str, str] = {
    "critical": "#D946EF",
    "warning": "#F59E0B",
    "ok": "#3B82F6",
}

STREAM_COLORS: Dict[str, str] = {
    "Multiphase": "#64748B",
    "Crude Oil": "#1F5F3B",
    "Produced Water": "#1D6FA5",
    "Wet Gas": "#CA9A1B",
}

CONTOUR_MODES: List[str] = [
    "Realistic PBR + Flow",
    "Pressure (psig)",
    "Velocity / API 14E (%)",
    "Stress (% Allowable)",
    "Corrosion Rate (mpy)",
    "Remaining Life (yr)",
    "Water Cut / Phase (%)",
]

OPERATOR_PRESET_MAP: Dict[str, str] = {
    "Flow Path": "Realistic PBR + Flow",
    "Pressure": "Pressure (psig)",
    "Risk Hotspots": "Corrosion Rate (mpy)",
}

CONTOUR_META_DEF: Dict[str, Dict[str, Any]] = {
    "Realistic PBR + Flow": {"label": "Flow Path & Phase", "unit": "ft/s", "inverted": False, "threshold": None},
    "Pressure (psig)": {"label": "Pressure Contour", "unit": "psig", "inverted": False, "threshold": None},
    "Velocity / API 14E (%)": {"label": "Velocity / API 14E", "unit": "% Ve", "inverted": False, "threshold": 100.0},
    "Stress (% Allowable)": {"label": "Barlow Stress Ratio", "unit": "% allow", "inverted": False, "threshold": 90.0},
    "Corrosion Rate (mpy)": {"label": "Corrosion Rate (incl. Elbows)", "unit": "mpy", "inverted": False, "threshold": 10.0},
    "Remaining Life (yr)": {"label": "Remaining Life (capped 25 yr)", "unit": "yr", "inverted": True, "threshold": 2.0},
    "Water Cut / Phase (%)": {"label": "Water Cut / Phase", "unit": "% H₂O", "inverted": False, "threshold": None},
}

KIT_VESSEL_TYPES: List[str] = list(bv.BUILDERS.keys())


def _export_glb_bytes_safe(sb: SceneBuilder) -> bytes:
    """Windows-safe .glb export returning raw binary bytes in memory."""
    with tempfile.NamedTemporaryFile(suffix=".glb", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        sb.export_glb(tmp_path)
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def _build_wellhead_scene(diameter_ft: float = 2.0, height_ft: float = 10.0) -> SceneBuilder:
    """Detailed parametric Christmas tree wellhead built with shared mesh_lib."""
    sb = SceneBuilder("Wellhead_Christmas_Tree", build_palette())
    h = max(2.2, height_ft * FT)
    r = max(0.14, min(0.32, (diameter_ft * FT) * 0.28))

    sb.set_node("Well_Cellar_Pad")
    sb.add_box((0.0, 0.14, 0.0), (2.2, 0.28, 2.2), "concrete")
    sb.add_box((0.0, 0.30, 0.0), (1.1, 0.06, 1.1), "concrete_dark")
    for sx in (-0.95, 0.95):
        for sz in (-0.95, 0.95):
            sb.add_cylinder((sx, 0.28, sz), (sx, 1.18, sz), 0.06, 0.06, "safety_yellow", segs=12)

    sb.set_node("Casing_Head_And_Spool")
    sb.add_cylinder((0.0, 0.32, 0.0), (0.0, h * 0.32, 0.0), r * 1.45, r * 1.25, "dark_steel", segs=24)
    sb.add_flange((0.0, h * 0.32, 0.0), (0, 1, 0), r * 1.2, "cast_iron", n_bolts=10, paired=True)
    sb.add_cylinder((0.0, h * 0.32, 0.0), (0.0, h * 0.72, 0.0), r * 0.85, r * 0.85, "vessel_teal", segs=24)
    # Lower & upper master valves
    sb.add_valve((0.0, h * 0.44, 0.0), (0, 1, 0), r * 0.72, stem_dir=(0, 0, 1), kind="gate")
    sb.add_valve((0.0, h * 0.62, 0.0), (0, 1, 0), r * 0.70, stem_dir=(0, 0, -1), kind="gate")

    sb.set_node("Wing_And_Choke_Assembly")
    cross_y = h * 0.74
    sb.add_cylinder((0.0, cross_y - 0.14, 0.0), (0.0, cross_y + 0.14, 0.0), r * 1.05, r * 1.05, "cast_iron", segs=20)
    sb.add_cylinder((-0.65, cross_y, 0.0), (0.95, cross_y, 0.0), r * 0.62, r * 0.62, "pipe_steel", segs=18)
    sb.add_valve((-0.42, cross_y, 0.0), (1, 0, 0), r * 0.56, stem_dir=(0, 0, 1), kind="gate")
    sb.add_valve((0.42, cross_y, 0.0), (1, 0, 0), r * 0.56, stem_dir=(0, 1, 0), kind="gate")
    # Adjustable choke body + pressure gauge + flowline drop
    sb.add_box((0.86, cross_y, 0.0), (0.28, 0.28, 0.28), "valve_red")
    sb.add_pipe_sweep(
        [(0.96, cross_y, 0.0), (1.32, cross_y, 0.0), (1.32, 0.58, 0.0), (1.85, 0.58, 0.0)],
        r * 0.52, "pipe_steel", corner_r=0.16, segs=16,
    )
    sb.add_flange((1.85, 0.58, 0.0), (1, 0, 0), r * 0.52, "cast_iron", n_bolts=8, paired=False)
    sb.add_gauge((0.20, cross_y + 0.24, 0.14), (0, 0, 1), radius=0.068, stem_len=0.10)

    sb.set_node("Tree_Cap_And_Swab")
    sb.add_flange((0.0, cross_y + 0.14, 0.0), (0, 1, 0), r * 0.72, "cast_iron", n_bolts=8, paired=True)
    sb.add_valve((0.0, cross_y + 0.34, 0.0), (0, 1, 0), r * 0.58, stem_dir=(1, 0, 0), kind="gate")
    sb.add_cylinder((0.0, cross_y + 0.50, 0.0), (0.0, h * 0.96, 0.0), r * 0.65, r * 0.45, "dark_steel", segs=18)
    sb.add_gauge((0.0, h * 0.96 + 0.12, 0.0), (0, 0, 1), radius=0.065, stem_len=0.08)
    return sb


def _build_single_storage_tank(
    height_ft: float = 18.0,
    diameter_ft: float = 14.0,
    is_water: bool = False,
) -> SceneBuilder:
    """Single API storage tank built from the shared `build_vessels` helpers."""
    sb = SceneBuilder("Produced_Water_Tank" if is_water else "Crude_Oil_Stock_Tank", build_palette())
    pad_h = 0.16
    r = max(1.15, (diameter_ft * FT) * 0.5)
    shell_h = max(3.0, height_ft * FT)
    roof_h = max(0.30, r * 0.236)

    sb.set_node("Foundation_Pad")
    sb.add_cylinder((0, 0.0, 0), (0, pad_h, 0), r + 0.40, r + 0.34, "concrete", segs=48)

    sb.set_node("Tank_Shell_And_Roof")
    body_mat = "tank_gray" if is_water else "tank_tan"
    band_mat = "water_band" if is_water else "oil_band"
    top_y = bv._add_api_tank(sb, 0.0, 0.0, pad_h, r, shell_h, roof_h, body_mat, band_mat, 0.64)
    sb.add_manway((0.0, pad_h + 0.60, r - 0.03), (0, 0, 1), radius=0.28, depth=0.18)
    bv._add_thief_hatch(sb, (r * 0.30, bv._roof_y_at(top_y, roof_h, r, r * 0.30, r * 0.32), r * 0.32))
    bv._add_pv_vent(sb, (-r * 0.38, bv._roof_y_at(top_y, roof_h, r, -r * 0.38, -r * 0.34), -r * 0.34))
    bv._add_gauge_board(sb, 0.0, 0.0, r, pad_h + 0.16, shell_h - 0.35, math.radians(58.0 if is_water else 122.0))

    sb.set_node("Safety_Ladder")
    lad_ang = math.radians(-125.0 if is_water else -55.0)
    lx, lz = math.cos(lad_ang), math.sin(lad_ang)
    sb.add_ladder((lx * (r + 0.24), pad_h, lz * (r + 0.24)), (lx, 0, lz), shell_h + 0.05, caged=True, rail_mat="safety_yellow")

    sb.set_node("Outlet_Nozzle")
    pipe_mat = "water_blue" if is_water else "oil_green"
    oy = pad_h + 0.44
    sb.add_pipe_sweep([(0.0, oy, r - 0.12), (0.0, oy, r + 0.85)], 0.072, pipe_mat, corner_r=0.16, segs=18)
    sb.add_flange((0.0, oy, r + 0.06), (0, 0, 1), 0.072, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((0.0, oy, r + 0.36), (0, 0, 1), 0.072, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange((0.0, oy, r + 0.85), (0, 0, 1), 0.072, "cast_iron", n_bolts=8, paired=False)
    return sb


def _build_esp_wellhead_scene(diameter_ft: float = 2.0, height_ft: float = 10.0) -> SceneBuilder:
    """ESP wellhead with surface junction box, armored cable, and VSD drive cabinet."""
    sb = _build_wellhead_scene(diameter_ft=diameter_ft, height_ft=height_ft)
    sb.set_node("ESP_Power_And_VSD")
    # Pad-mounted Variable Speed Drive (VSD) cabinet
    sb.add_box((-1.55, 0.28, 0.25), (0.95, 0.16, 0.72), "concrete")
    sb.add_box((-1.55, 1.15, 0.25), (0.76, 1.58, 0.52), "panel_gray")
    sb.add_box((-1.55, 1.48, 0.52), (0.42, 0.30, 0.04), "nameplate")
    sb.add_cylinder((-1.32, 1.72, 0.51), (-1.32, 1.72, 0.55), 0.045, 0.045, "led_green", segs=12)
    # Junction box & armored cable to wellhead motor penetrator
    sb.add_cylinder((-0.82, 0.28, 0.25), (-0.82, 1.12, 0.25), 0.04, 0.04, "dark_steel", segs=10)
    sb.add_box((-0.82, 1.16, 0.25), (0.28, 0.34, 0.22), "vessel_gray")
    sb.add_pipe_sweep(
        [(-1.20, 0.72, 0.25), (-0.98, 0.72, 0.25), (-0.98, 1.10, 0.25), (-0.82, 1.10, 0.25), (-0.38, 1.10, 0.16), (-0.22, 0.65, 0.10)],
        0.032, "safety_yellow", corner_r=0.10, segs=10,
    )
    return sb


def _build_manifold_scene(diameter_ft: float = 4.0, length_ft: float = 12.0) -> SceneBuilder:
    """Skid-mounted gathering manifold with parallel Test and Bulk headers & valve wheels."""
    sb = SceneBuilder("Gathering_Manifold_Skid", build_palette())
    L = max(2.6, length_ft * FT)
    W = max(1.1, diameter_ft * FT * 0.85)

    sb.set_node("Skid_Frame")
    sb.add_box((0.0, 0.10, 0.0), (L + 0.6, 0.20, W + 0.6), "concrete")
    sb.add_box((0.0, 0.24, 0.0), (L + 0.2, 0.12, W + 0.2), "dark_steel")

    sb.set_node("Parallel_Headers")
    hy1, hy2 = 0.78, 1.38
    sb.add_cylinder((-L * 0.48, hy1, -W * 0.22), (L * 0.48, hy1, -W * 0.22), 0.16, 0.16, "vessel_teal", segs=22)
    sb.add_cylinder((-L * 0.48, hy2, W * 0.22), (L * 0.48, hy2, W * 0.22), 0.18, 0.18, "pipe_steel", segs=22)
    for sx in (-L * 0.48, L * 0.48):
        sb.add_flange((sx, hy1, -W * 0.22), (1, 0, 0), 0.16, "cast_iron", n_bolts=8, paired=False)
        sb.add_flange((sx, hy2, W * 0.22), (1, 0, 0), 0.18, "cast_iron", n_bolts=8, paired=False)

    sb.set_node("Diverter_Valves")
    for idx, rx in enumerate((-L * 0.26, 0.0, L * 0.26)):
        sb.add_pipe_sweep([(rx, 0.30, -W * 0.22), (rx, hy1, -W * 0.22)], 0.085, "pipe_steel", corner_r=0.10, segs=14)
        sb.add_pipe_sweep([(rx, hy1, -W * 0.22), (rx, hy2, -W * 0.22), (rx, hy2, W * 0.22)], 0.085, "pipe_steel", corner_r=0.14, segs=14)
        sb.add_valve((rx, hy1 + 0.30, -W * 0.22), (0, 1, 0), 0.085, stem_dir=(0, 0, -1), kind="gate")
        sb.add_valve((rx, hy2, 0.0), (0, 0, 1), 0.085, stem_dir=(0, 1, 0), kind="gate")
        if idx == 1:
            sb.add_gauge((rx, hy2 + 0.34, W * 0.22), (0, 0, 1), radius=0.075, stem_len=0.12)
    sb.add_cylinder((L * 0.42, hy2 + 0.32, W * 0.22), (L * 0.42, hy2 + 0.40, W * 0.22), 0.05, 0.05, "led_green", segs=10)
    return sb


def _build_transfer_pump_scene(diameter_ft: float = 3.5, length_ft: float = 7.0) -> SceneBuilder:
    """Horizontal centrifugal booster / SWD transfer pump skid."""
    sb = SceneBuilder("Transfer_Pump_Skid", build_palette())
    L = max(1.9, length_ft * FT)
    W = max(0.95, diameter_ft * FT * 0.85)

    sb.set_node("Pump_Skid")
    sb.add_box((0.0, 0.12, 0.0), (L + 0.5, 0.24, W + 0.45), "concrete")
    sb.add_box((0.0, 0.30, 0.0), (L, 0.16, W), "dark_steel")

    sb.set_node("Drive_Motor")
    sb.add_cylinder((-L * 0.36, 0.78, 0.0), (0.08, 0.78, 0.0), 0.30, 0.30, "vessel_teal", segs=24)
    for fx in (-0.30, -0.18, -0.06, 0.06):
        sb.add_box((fx, 0.78, 0.0), (0.025, 0.66, 0.66), "dark_steel")
    sb.add_box((-L * 0.16, 1.14, 0.0), (0.22, 0.16, 0.22), "panel_gray")
    # Coupling guard
    sb.add_cylinder((0.08, 0.78, 0.0), (0.34, 0.78, 0.0), 0.14, 0.14, "safety_yellow", segs=16)

    sb.set_node("Pump_Volute")
    sb.add_cylinder((0.34, 0.78, 0.0), (0.64, 0.78, 0.0), 0.26, 0.24, "water_blue", segs=22)
    sb.add_pipe_sweep([(0.64, 0.78, 0.0), (L * 0.54, 0.78, 0.0)], 0.095, "water_blue", segs=16)
    sb.add_flange((L * 0.54, 0.78, 0.0), (1, 0, 0), 0.095, "cast_iron", n_bolts=8, paired=False)
    sb.add_pipe_sweep([(0.49, 0.96, 0.0), (0.49, 1.52, 0.0)], 0.090, "water_blue", segs=16)
    sb.add_flange((0.49, 1.52, 0.0), (0, 1, 0), 0.090, "cast_iron", n_bolts=8, paired=False)
    sb.add_gauge((0.49, 1.32, 0.20), (0, 0, 1), radius=0.072, stem_len=0.10)
    return sb


def _build_choke_heater_scene(diameter_ft: float = 3.5, length_ft: float = 8.0) -> SceneBuilder:
    """Inline choke and indirect line heater skid."""
    sb = SceneBuilder("Choke_Heater_Skid", build_palette())
    L = max(2.2, length_ft * FT)
    r = max(0.36, (diameter_ft * FT) * 0.34)
    sb.set_node("Heater_Skid")
    sb.add_box((0.0, 0.12, 0.0), (L + 0.5, 0.24, r * 3.0 + 0.4), "concrete")
    sb.add_box((-L * 0.28, 0.52, 0.0), (0.20, 0.62, r * 1.6), "dark_steel")
    sb.add_box((L * 0.22, 0.52, 0.0), (0.20, 0.62, r * 1.6), "dark_steel")

    sb.set_node("Heater_Barrel")
    cy = 0.85 + r
    sb.add_cylinder((-L * 0.42, cy, 0.0), (L * 0.32, cy, 0.0), r, r, "vessel_charcoal", segs=24)
    sb.add_cylinder((-L * 0.32, cy + r, 0.0), (-L * 0.32, cy + r + 1.15, 0.0), r * 0.28, r * 0.24, "heat_tint", segs=16)

    sb.set_node("Choke_Body")
    sb.add_pipe_sweep([(L * 0.32, cy, 0.0), (L * 0.56, cy, 0.0)], 0.095, "pipe_steel", segs=16)
    sb.add_box((L * 0.46, cy, 0.0), (0.30, 0.30, 0.30), "valve_red")
    sb.add_valve((L * 0.46, cy + 0.18, 0.0), (0, 1, 0), 0.085, stem_dir=(0, 1, 0), kind="gate")
    sb.add_gauge((L * 0.46, cy + 0.32, 0.22), (0, 0, 1), radius=0.072, stem_len=0.10)
    return sb


def _build_chem_skid_scene(diameter_ft: float = 3.5, length_ft: float = 6.0) -> SceneBuilder:
    """Chemical inhibitor tote, containment tray, metering pump & NEMA cabinet."""
    sb = SceneBuilder("Chemical_Injection_Skid", build_palette())
    w = max(1.15, diameter_ft * FT * 0.95)
    h = max(1.3, length_ft * FT * 0.72)

    sb.set_node("Containment_Tray")
    sb.add_box((0.0, 0.10, 0.0), (w + 0.55, 0.20, w + 0.35), "concrete")
    sb.add_box((0.0, 0.24, 0.0), (w + 0.25, 0.14, w + 0.08), "safety_yellow")

    sb.set_node("Chemical_Tote")
    sb.add_box((-0.18, 0.31 + h * 0.5, 0.0), (0.85, h, 0.85), "water_band")
    sb.add_box((-0.18, 0.31 + h * 0.5, 0.0), (0.90, h * 0.96, 0.90), "glass")
    sb.add_cylinder((-0.18, 0.31 + h, 0.0), (-0.18, 0.44 + h, 0.0), 0.12, 0.12, "cast_iron", segs=16)

    sb.set_node("Metering_Pump_And_Panel")
    sb.add_box((0.46, 0.56, 0.0), (0.28, 0.46, 0.28), "stainless")
    sb.add_box((0.46, 1.12, -0.22), (0.34, 0.48, 0.24), "panel_gray")
    sb.add_cylinder((0.46, 1.38, -0.18), (0.46, 1.44, -0.18), 0.038, 0.038, "led_green", segs=10)
    sb.add_pipe_sweep([(0.46, 0.62, 0.14), (0.46, 0.62, 0.72), (0.78, 0.62, 0.72)], 0.028, "stainless", corner_r=0.06, segs=10)
    return sb


def _build_lact_scene(diameter_ft: float = 4.5, length_ft: float = 9.0) -> SceneBuilder:
    """Crude oil LACT metering and proving skid."""
    sb = SceneBuilder("Sales_Oil_LACT_Skid", build_palette())
    L = max(2.4, length_ft * FT)
    W = max(1.2, diameter_ft * FT * 0.82)

    sb.set_node("LACT_Skid")
    sb.add_box((0.0, 0.12, 0.0), (L + 0.4, 0.24, W + 0.4), "concrete")
    sb.add_box((0.0, 0.28, 0.0), (L, 0.12, W), "dark_steel")

    sb.set_node("Meter_Run_And_Prover")
    sb.add_pipe_sweep([(-L * 0.46, 0.82, -0.25), (L * 0.46, 0.82, -0.25)], 0.105, "oil_green", segs=18)
    sb.add_pipe_sweep([(-L * 0.30, 0.82, -0.25), (-L * 0.30, 0.82, 0.35), (L * 0.30, 0.82, 0.35), (L * 0.30, 0.82, -0.25)], 0.095, "oil_amber", corner_r=0.14, segs=16)
    sb.add_flange((-L * 0.46, 0.82, -0.25), (1, 0, 0), 0.105, "cast_iron", n_bolts=8, paired=False)
    sb.add_flange((L * 0.46, 0.82, -0.25), (1, 0, 0), 0.105, "cast_iron", n_bolts=8, paired=False)
    sb.add_cylinder((-0.05, 0.82, -0.25), (0.25, 0.82, -0.25), 0.18, 0.18, "oil_band", segs=18)
    sb.add_box((0.0, 1.38, -0.02), (0.48, 0.62, 0.32), "panel_gray")
    sb.add_gauge((0.10, 1.15, -0.25), (0, 0, 1), radius=0.072, stem_len=0.10)
    return sb


def _build_gas_sales_scene(diameter_ft: float = 3.5, length_ft: float = 8.0) -> SceneBuilder:
    """Gas sales orifice meter run on twin stands."""
    sb = SceneBuilder("Gas_Sales_Meter_Run", build_palette())
    L = max(2.2, length_ft * FT)
    sb.set_node("Meter_Pad")
    sb.add_box((0.0, 0.10, 0.0), (L + 0.5, 0.20, 1.5), "concrete")
    for sx in (-L * 0.30, L * 0.30):
        sb.add_cylinder((sx, 0.20, 0.0), (sx, 0.96, 0.0), 0.06, 0.06, "dark_steel", segs=12)

    sb.set_node("Gas_Meter_Tube")
    sb.add_cylinder((-L * 0.48, 1.02, 0.0), (L * 0.48, 1.02, 0.0), 0.13, 0.13, "gas_yellow", segs=22)
    sb.add_flange((-L * 0.48, 1.02, 0.0), (1, 0, 0), 0.13, "cast_iron", n_bolts=8, paired=False)
    sb.add_flange((0.0, 1.02, 0.0), (1, 0, 0), 0.15, "cast_iron", n_bolts=10, paired=True)
    sb.add_flange((L * 0.48, 1.02, 0.0), (1, 0, 0), 0.13, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((-L * 0.32, 1.02, 0.0), (1, 0, 0), 0.12, stem_dir=(0, 1, 0), kind="gate")
    sb.add_box((0.0, 1.52, 0.0), (0.34, 0.38, 0.24), "panel_gray")
    sb.add_cylinder((0.0, 1.74, 0.08), (0.0, 1.78, 0.08), 0.036, 0.036, "led_green", segs=10)
    return sb


def _build_flare_scene(diameter_ft: float = 2.0, length_ft: float = 28.0) -> SceneBuilder:
    """Tall emergency / maintenance flare stack with base knockout drum & pilot tip."""
    sb = SceneBuilder("Flare_Stack", build_palette())
    h = max(6.0, min(11.0, length_ft * FT))
    r = max(0.16, min(0.32, diameter_ft * FT * 0.34))

    sb.set_node("Flare_Base")
    sb.add_box((0.0, 0.16, 0.0), (2.2, 0.32, 2.2), "concrete")
    sb.add_cylinder((-0.65, 0.62, 0.0), (0.65, 0.62, 0.0), 0.26, 0.26, "vessel_charcoal", segs=18)

    sb.set_node("Flare_Riser")
    sb.add_cylinder((0.0, 0.32, 0.0), (0.0, h * 0.90, 0.0), r * 1.15, r * 0.85, "dark_steel", segs=22)
    sb.add_ladder((r + 0.18, 0.32, 0.0), (1, 0, 0), h * 0.72, caged=True, rail_mat="safety_yellow")

    sb.set_node("Flare_Tip")
    sb.add_cylinder((0.0, h * 0.90, 0.0), (0.0, h, 0.0), r * 1.10, r * 1.25, "heat_black", segs=20)
    sb.add_cylinder((0.0, h, 0.0), (0.0, h + 0.26, 0.0), r * 0.65, 0.04, "led_red", segs=14)
    return sb


def _build_swd_scene(diameter_ft: float = 2.5, length_ft: float = 10.0) -> SceneBuilder:
    """High-pressure saltwater disposal (SWD) injection wellhead tree."""
    sb = SceneBuilder("SWD_Injection_Wellhead", build_palette())
    h = max(2.2, length_ft * FT)
    r = max(0.15, min(0.32, diameter_ft * FT * 0.30))

    sb.set_node("SWD_Pad")
    sb.add_box((0.0, 0.14, 0.0), (2.2, 0.28, 2.2), "concrete")
    for sx in (-0.95, 0.95):
        for sz in (-0.95, 0.95):
            sb.add_cylinder((sx, 0.28, sz), (sx, 1.15, sz), 0.055, 0.055, "water_blue", segs=10)

    sb.set_node("Injection_Tree")
    sb.add_cylinder((0.0, 0.28, 0.0), (0.0, h * 0.36, 0.0), r * 1.38, r * 1.18, "dark_steel", segs=22)
    sb.add_flange((0.0, h * 0.36, 0.0), (0, 1, 0), r * 1.15, "cast_iron", n_bolts=10, paired=True)
    sb.add_cylinder((0.0, h * 0.36, 0.0), (0.0, h * 0.85, 0.0), r * 0.85, r * 0.85, "water_blue", segs=22)
    sb.add_valve((0.0, h * 0.56, 0.0), (0, 1, 0), r * 0.72, stem_dir=(0, 0, 1), kind="gate")
    sb.add_pipe_sweep([(-1.05, h * 0.68, 0.0), (0.0, h * 0.68, 0.0)], r * 0.55, "water_blue", segs=16)
    sb.add_flange((-1.05, h * 0.68, 0.0), (1, 0, 0), r * 0.55, "cast_iron", n_bolts=8, paired=False)
    sb.add_gauge((0.0, h * 0.88 + 0.14, 0.0), (0, 0, 1), radius=0.070, stem_len=0.10)
    return sb


def build_asset_spec(asset: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Map an asset DB row to a canonical parametric model key + kwargs."""
    eq_type = str(asset.get("equipment_type", "Bulk Separator"))
    lift_type = str(asset.get("lift_type", "Flowing") or "Flowing").upper()
    diam = max(1.5, float(asset.get("diameter_ft", 6.0) or 6.0))
    length = max(3.0, float(asset.get("length_ft", 16.0) or 16.0))
    orientation = str(asset.get("orientation", "horizontal") or "horizontal").lower()
    service = str(asset.get("service", "") or "").lower()
    wc = float(asset.get("water_cut_pct", 50.0) or 0.0)

    if eq_type == "Well":
        if lift_type == "ESP":
            return "esp_wellhead", {"diameter_ft": round(diam, 1), "height_ft": round(length, 1)}
        return "wellhead", {"diameter_ft": round(diam, 1), "height_ft": round(length, 1)}
    if eq_type == "Storage Tank":
        is_water = ("water" in service or "brine" in service) or wc >= 70.0
        return "single_storage_tank", {
            "height_ft": round(length, 1),
            "diameter_ft": round(diam, 1),
            "is_water": is_water,
        }
    if eq_type == "Manifold":
        return "manifold", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Transfer Pump":
        return "transfer_pump", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Choke / Heater":
        return "choke_heater", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Chemical Injection Skid":
        return "chem_skid", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Sales Oil (LACT)":
        return "lact_skid", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Gas Sales":
        return "gas_sales", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Flare":
        return "flare_stack", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Water Disposal (SWD)":
        return "swd_tree", {"diameter_ft": round(diam, 1), "length_ft": round(length, 1)}
    if eq_type == "Gun Barrel":
        return "gun_barrel", {
            "tank_height_ft": round(length, 1),
            "tank_diameter_ft": round(diam, 1),
        }
    if eq_type == "Test Separator":
        return "tester_vessel", {
            "shell_length_ft": round(length, 1),
            "vessel_diameter_ft": round(diam, 1),
        }
    if eq_type == "2-Phase Separator":
        return "two_phase_separator", {
            "shell_height_ft": round(length, 1),
            "vessel_diameter_ft": round(diam, 1),
        }
    if eq_type == "Bulk Separator":
        if orientation == "vertical":
            return "two_phase_separator", {
                "shell_height_ft": round(length, 1),
                "vessel_diameter_ft": round(diam, 1),
            }
        return "three_phase_heater_treater", {
            "shell_length_ft": round(length, 1),
            "vessel_diameter_ft": round(diam, 1),
            "stack_height_ft": round(max(14.0, diam + 10.5), 1),
        }
    # 3-Phase Separator
    return "three_phase_heater_treater", {
        "shell_length_ft": round(length, 1),
        "vessel_diameter_ft": round(diam, 1),
        "stack_height_ft": round(max(14.0, diam + 11.2), 1),
    }


def generate_model_glb_bytes(model_key: str, **params: Any) -> bytes:
    """Build a single parametric .glb in memory (Windows-safe)."""
    custom_builders = {
        "wellhead": _build_wellhead_scene,
        "esp_wellhead": _build_esp_wellhead_scene,
        "single_storage_tank": _build_single_storage_tank,
        "manifold": _build_manifold_scene,
        "transfer_pump": _build_transfer_pump_scene,
        "choke_heater": _build_choke_heater_scene,
        "chem_skid": _build_chem_skid_scene,
        "lact_skid": _build_lact_scene,
        "gas_sales": _build_gas_sales_scene,
        "flare_stack": _build_flare_scene,
        "swd_tree": _build_swd_scene,
    }
    if model_key in custom_builders:
        sb = custom_builders[model_key](**params)
    else:
        sb = bv.build_vessel(model_key, **params)
    return _export_glb_bytes_safe(sb)


def generate_asset_glb_bytes(asset: Dict[str, Any]) -> Tuple[bytes, str]:
    """Return (glb_bytes, descriptive_model_key) for one DB asset row."""
    model_key, params = build_asset_spec(asset)
    return generate_model_glb_bytes(model_key, **params), model_key


def corrosion_zone_note(equipment_type: str) -> str:
    """Field guidance for primary corrosion zone of each equipment family."""
    notes = {
        "Well": "Primary risk zone: **choke body & first downstream elbow** (velocity-assisted CO₂/H₂S erosion-corrosion).",
        "Storage Tank": "Primary risk zone: **floor plates & bottom chime** (stagnant free-water bottom, sludge under-deposit corrosion, & vapor-space H₂S/O₂).",
        "Gun Barrel": "Primary risk zone: **emulsion interface band & U-tube water leg** (continuous brine contact, under-deposit & pitting risk).",
        "Test Separator": "Primary risk zone: **inlet diverter & 6 o'clock liquid sump** (alternating sweet/sour wells & sand impingement).",
        "Bulk Separator": "Primary risk zone: **inlet nozzle & bottom sand/water settling band** (high-rate throughput & scale deposits).",
        "2-Phase Separator": "Primary risk zone: **12 o'clock wet-gas condensation & 6 o'clock liquid sump**.",
        "3-Phase Separator": "Primary risk zone: **water section / weir / firetube interface** (100% water-wet; verify Cl⁻-SCC & pitting limits).",
        "Manifold": "Primary risk zone: **header tee junctions & diverter valve bodies** (turbulent commingling & uninhibited inlet wear).",
        "Transfer Pump": "Primary risk zone: **suction/discharge nozzles & volute casing** (velocity, cavitation, and O₂-bearing brine).",
        "Choke / Heater": "Primary risk zone: **downstream choke throat & heated firetube skin** (erosion-corrosion & high-temperature attack).",
        "Chemical Injection Skid": "Primary risk zone: **injection quill & check valve** (verify continuous uptime to protect downstream headers).",
        "Sales Oil (LACT)": "Primary risk zone: **low-point water trap & proving loop** (trace BS&W settling & under-deposit pitting).",
        "Gas Sales": "Primary risk zone: **orifice flange taps & 12 o'clock crown** (wet-gas condensation & liquid carryover).",
        "Flare": "Primary risk zone: **knockout stub & tip shroud** (intermittent wet sour gas & thermal cycling).",
        "Water Disposal (SWD)": "Primary risk zone: **injection wellhead & first bend** (high-pressure brine + dissolved O₂ pitting).",
    }
    return notes.get(equipment_type, "Inspect lower water-wet zones and inlet impingement areas.")


def _cr_to_color(cr_mpy: float, max_cr: float) -> str:
    if max_cr <= 0.0:
        return "#2A9D8F"
    t = min(1.0, max(0.0, cr_mpy / max(1.0, max_cr)))
    if t < 0.5:
        u = t * 2.0
        r = int(42 + u * (224 - 42))
        g = int(157 + u * (159 - 157))
        b = int(143 + u * (62 - 143))
    else:
        u = (t - 0.5) * 2.0
        r = int(224 + u * (214 - 224))
        g = int(159 + u * (69 - 159))
        b = int(62 + u * (69 - 62))
    return f"#{r:02x}{g:02x}{b:02x}"


def _status_tint(
    corr: physics.CorrosionResult,
    rl: physics.RemainingLifeResult,
    color_by: str,
    max_cr: float,
) -> str:
    if color_by == "Corrosion Rate Tint":
        return _cr_to_color(rl.governing_cr_mpy, max_cr)
    if color_by == "Material Alerts Tint":
        sevs = {a.severity for a in corr.alerts}
        if "critical" in sevs:
            return ALERT_COLORS["critical"]
        if "warning" in sevs:
            return ALERT_COLORS["warning"]
        return ALERT_COLORS["ok"]
    return STATUS_COLORS.get(rl.status, "#64748B")


def build_single_glb_html(glb_bytes: bytes, accent_color: str = "#2A9D8F", height: int = 440) -> str:
    """Return self-contained Three.js HTML for one parametric .glb model."""
    b64 = base64.b64encode(glb_bytes).decode("ascii")
    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    html, body, #c {{ margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: #eef2f6; font-family: system-ui, -apple-system, sans-serif; }}
    #hud {{ position: absolute; top: 10px; right: 10px; z-index: 5; display: flex; gap: 6px; }}
    .btn {{ border: 1px solid #cbd5e1; background: rgba(255,255,255,0.88); color: #0f172a; padding: 5px 10px; border-radius: 6px; font-size: 12px; cursor: pointer; }}
    .btn:hover {{ background: #fff; }}
    #badge {{ position: absolute; top: 10px; left: 10px; z-index: 5; background: rgba(255,255,255,0.88); border-left: 4px solid {accent_color}; padding: 5px 10px; border-radius: 4px; font-size: 12px; color: #0f172a; box-shadow: 0 1px 4px rgba(15,23,42,0.12); }}
  </style>
  <script type="importmap">
    {{
      "imports": {{
        "three": "https://unpkg.com/three@0.170.0/build/three.module.js",
        "three/addons/": "https://unpkg.com/three@0.170.0/examples/jsm/"
      }}
    }}
  </script>
</head>
<body>
  <div id="badge">Three.js glTF 2.0 • Drag to orbit • Scroll to zoom</div>
  <div id="hud"><button class="btn" id="resetBtn">Reset View</button></div>
  <div id="c"></div>
  <script type="module">
    import * as THREE from 'three';
    import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
    import {{ GLTFLoader }} from 'three/addons/loaders/GLTFLoader.js';

    const container = document.getElementById('c');
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xeef2f6);
    scene.add(new THREE.GridHelper(28, 28, 0x94a3b8, 0xcbd5e1));

    const camera = new THREE.PerspectiveCamera(38, container.clientWidth / container.clientHeight, 0.1, 300);
    const renderer = new THREE.WebGLRenderer({{ antialias: true }});
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    container.appendChild(renderer.domElement);

    scene.add(new THREE.HemisphereLight(0xffffff, 0x94a3b8, 1.15));
    const sun = new THREE.DirectionalLight(0xffffff, 1.65);
    sun.position.set(16, 26, 18);
    scene.add(sun);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.55);
    fill.position.set(-14, 10, -14);
    scene.add(fill);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;

    let initialPos = new THREE.Vector3(12, 8, 14);
    let initialTarget = new THREE.Vector3(0, 2, 0);

    const bin = Uint8Array.from(atob("{b64}"), c => c.charCodeAt(0));
    const loader = new GLTFLoader();
    loader.parse(bin.buffer, '', (gltf) => {{
      const root = gltf.scene;
      scene.add(root);
      const box = new THREE.Box3().setFromObject(root);
      const center = box.getCenter(new THREE.Vector3());
      const size = box.getSize(new THREE.Vector3());
      const maxDim = Math.max(size.x, size.y, size.z, 2.0);
      initialTarget.copy(center);
      initialPos.set(center.x + maxDim * 1.15, center.y + maxDim * 0.65, center.z + maxDim * 1.25);
      camera.position.copy(initialPos);
      controls.target.copy(initialTarget);
      controls.update();

      // Subtle status ring underneath asset
      const ringR = Math.max(size.x, size.z) * 0.58;
      const ring = new THREE.Mesh(
        new THREE.RingGeometry(ringR * 0.94, ringR, 64),
        new THREE.MeshBasicMaterial({{ color: "{accent_color}", side: THREE.DoubleSide, transparent: true, opacity: 0.72 }})
      );
      ring.rotation.x = -Math.PI / 2;
      ring.position.set(center.x, 0.015, center.z);
      scene.add(ring);
    }});

    document.getElementById('resetBtn').addEventListener('click', () => {{
      camera.position.copy(initialPos);
      controls.target.copy(initialTarget);
      controls.update();
    }});

    window.addEventListener('resize', () => {{
      camera.aspect = container.clientWidth / container.clientHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(container.clientWidth, container.clientHeight);
    }});

    (function animate() {{
      requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    }})();
  </script>
</body>
</html>"""


def render_single_glb_viewer(glb_bytes: bytes, accent_color: str = "#2A9D8F", height: int = 440) -> None:
    """Embed a single-asset Three.js .glb viewer inside Streamlit."""
    components.html(build_single_glb_html(glb_bytes, accent_color=accent_color, height=height), height=height)


def build_facility_html(
    assets: Sequence[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    glb_cache: Dict[str, bytes],
    connections: Sequence[Dict[str, Any]] = (),
    color_by: str = "Realistic PBR + Status Rings",
    show_piping: bool = True,
    show_labels: bool = True,
    highlight_asset_id: Optional[int] = None,
    height: int = 620,
) -> str:
    """Build self-contained Three.js HTML for the entire facility pad."""
    max_cr = max(
        (evaluations[int(a["id"])][1].governing_cr_mpy for a in assets if int(a["id"]) in evaluations),
        default=10.0,
    )
    max_cr = max(10.0, max_cr)

    # Deduplicate identical .glb binaries across instances (e.g. twin 3-phase vessels)
    model_b64: Dict[str, str] = {}
    asset_payload: List[Dict[str, Any]] = []
    pos_by_id: Dict[int, Tuple[float, float, float]] = {}

    for asset in assets:
        aid = int(asset["id"])
        model_key, params = build_asset_spec(asset)
        sig = hashlib.md5(json.dumps([model_key, params], sort_keys=True).encode("utf-8")).hexdigest()[:12]
        if sig not in model_b64:
            raw = glb_cache.get(sig)
            if raw is None:
                raw = generate_model_glb_bytes(model_key, **params)
                glb_cache[sig] = raw
            model_b64[sig] = base64.b64encode(raw).decode("ascii")

        corr, rl, meas = evaluations[aid]
        tx = float(asset.get("x_ft", 0.0) or 0.0) * FT
        ty = float(asset.get("z_ft", 0.0) or 0.0) * FT
        tz = float(asset.get("y_ft", 0.0) or 0.0) * FT
        rot_deg = float(asset.get("rotation_deg", 0.0) or 0.0)
        pos_by_id[aid] = (tx, ty, tz)

        rl_str = f"{rl.remaining_life_yr:.1f} yr" if rl.remaining_life_yr is not None else "> 50 yr"
        meas_str = f"{meas[0]:.2f} mpy" if meas is not None else "N/A"
        alerts_txt = ", ".join(a.title for a in corr.alerts if a.severity in {"critical", "warning"}) or "None"

        asset_payload.append(
            {
                "id": aid,
                "sig": sig,
                "tag": str(asset["tag"]),
                "name": str(asset["name"]),
                "site": str(asset["site"]),
                "type": str(asset["equipment_type"]),
                "material": str(asset["material"]),
                "x": round(tx, 3),
                "y": round(ty, 3),
                "z": round(tz, 3),
                "rot_deg": rot_deg,
                "status": rl.status,
                "ring_color": _status_tint(corr, rl, color_by, max_cr),
                "cr_modeled": f"{corr.modeled_cr_mpy:.2f} mpy",
                "cr_measured": meas_str,
                "rl": rl_str,
                "ptwc": f"{asset['pressure_psig']:.0f} psig | {asset['temp_f']:.0f} °F | WC {asset['water_cut_pct']:.0f}%",
                "alerts": alerts_txt,
                "selected": highlight_asset_id is not None and aid == highlight_asset_id,
            }
        )

    pipe_payload: List[Dict[str, Any]] = []
    if show_piping and connections:
        for conn in connections:
            sid = int(conn["from_asset_id"])
            did = int(conn["to_asset_id"])
            if sid not in pos_by_id or did not in pos_by_id:
                continue
            sx, sy, sz = pos_by_id[sid]
            dx, dy, dz = pos_by_id[did]
            stream = str(conn.get("fluid_type", "Multiphase"))
            pipe_payload.append(
                {
                    "sx": sx, "sy": sy + 0.72, "sz": sz,
                    "dx": dx, "dy": dy + 0.72, "dz": dz,
                    "color": STREAM_COLORS.get(stream, "#64748B"),
                    "stream": stream,
                    "label": f"{conn.get('from_tag', '')} → {conn.get('to_tag', '')} ({stream})",
                }
            )

    tint_mode = color_by != "Realistic PBR + Status Rings"
    dim_unselected = highlight_asset_id is not None

    payload_json = json.dumps(
        {
            "models": model_b64,
            "assets": asset_payload,
            "pipes": pipe_payload,
            "tintMode": tint_mode,
            "showLabels": bool(show_labels),
            "dimUnselected": dim_unselected,
        }
    )

    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    html, body, #wrap {{ margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: #e8eef5; font-family: system-ui, -apple-system, sans-serif; }}
    #c {{ width: 100%; height: 100%; }}
    #hud {{ position: absolute; top: 10px; right: 10px; z-index: 10; display: flex; gap: 6px; }}
    .btn {{ border: 1px solid #cbd5e1; background: rgba(255,255,255,0.9); color: #0f172a; padding: 5px 10px; border-radius: 6px; font-size: 12px; cursor: pointer; box-shadow: 0 1px 3px rgba(15,23,42,0.1); }}
    .btn:hover {{ background: #fff; }}
    #tooltip {{
      position: absolute; display: none; pointer-events: none; z-index: 20;
      background: rgba(15,23,42,0.92); color: #f8fafc; padding: 9px 11px; border-radius: 8px;
      font-size: 12px; line-height: 1.45; max-width: 290px; box-shadow: 0 6px 18px rgba(0,0,0,0.28);
    }}
    .tag-label {{
      position: absolute; transform: translate(-50%, -100%); pointer-events: none; z-index: 5;
      background: rgba(255,255,255,0.9); color: #0f172a; font-size: 11px; font-weight: 600;
      padding: 2px 6px; border-radius: 4px; border: 1px solid #cbd5e1; white-space: nowrap;
      box-shadow: 0 1px 3px rgba(15,23,42,0.15);
    }}
    .tag-label.selected {{
      background: #0f172a; color: #f8fafc; border-color: #0f172a; transform: translate(-50%, -105%) scale(1.08);
    }}
    #statusHint {{
      position: absolute; bottom: 10px; left: 10px; z-index: 10;
      background: rgba(255,255,255,0.86); color: #334155; font-size: 11px;
      padding: 4px 8px; border-radius: 6px; border: 1px solid #cbd5e1;
    }}
  </style>
  <script type="importmap">
    {{
      "imports": {{
        "three": "https://unpkg.com/three@0.170.0/build/three.module.js",
        "three/addons/": "https://unpkg.com/three@0.170.0/examples/jsm/"
      }}
    }}
  </script>
</head>
<body>
  <div id="wrap">
    <div id="c"></div>
    <div id="hud"><button class="btn" id="resetBtn">Reset Camera</button></div>
    <div id="tooltip"></div>
    <div id="labels"></div>
    <div id="statusHint">Three.js glTF 2.0 Pad (1 unit = 1 m) • Hover any vessel for telemetry • Drag to orbit • Scroll to zoom</div>
  </div>
  <script type="module">
    import * as THREE from 'three';
    import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
    import {{ GLTFLoader }} from 'three/addons/loaders/GLTFLoader.js';

    const DATA = {payload_json};
    const container = document.getElementById('c');
    const tooltip = document.getElementById('tooltip');
    const labelsDiv = document.getElementById('labels');

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe8eef5);
    scene.fog = new THREE.Fog(0xe8eef5, 90, 260);

    const camera = new THREE.PerspectiveCamera(40, container.clientWidth / container.clientHeight, 0.2, 500);
    const renderer = new THREE.WebGLRenderer({{ antialias: true }});
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.06;
    container.appendChild(renderer.domElement);

    scene.add(new THREE.HemisphereLight(0xffffff, 0x94a3b8, 1.15));
    const sun = new THREE.DirectionalLight(0xffffff, 1.55);
    sun.position.set(45, 70, 50);
    scene.add(sun);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.45);
    fill.position.set(-40, 25, -35);
    scene.add(fill);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.maxPolarAngle = Math.PI * 0.495;

    // Ground pad sized around visible assets
    const xs = DATA.assets.map(a => a.x);
    const zs = DATA.assets.map(a => a.z);
    const padX0 = Math.min(...xs) - 9, padX1 = Math.max(...xs) + 9;
    const padZ0 = Math.min(...zs) - 9, padZ1 = Math.max(...zs) + 9;
    const padW = Math.max(20, padX1 - padX0);
    const padD = Math.max(20, padZ1 - padZ0);
    const padCx = (padX0 + padX1) / 2, padCz = (padZ0 + padZ1) / 2;

    const ground = new THREE.Mesh(
      new THREE.PlaneGeometry(padW, padD),
      new THREE.MeshStandardMaterial({{ color: 0xdbe2ea, roughness: 0.96, metalness: 0.0 }})
    );
    ground.rotation.x = -Math.PI / 2;
    ground.position.set(padCx, -0.02, padCz);
    scene.add(ground);

    const gridSize = Math.ceil(Math.max(padW, padD) / 4) * 4;
    const grid = new THREE.GridHelper(gridSize, Math.round(gridSize / 2), 0x94a3b8, 0xcbd5e1);
    grid.position.set(padCx, -0.005, padCz);
    scene.add(grid);

    // Build orthogonally routed 3D piping tubes
    DATA.pipes.forEach(p => {{
      const midX = (p.sx + p.dx) / 2;
      const pipeY = Math.max(p.sy, p.dy) + 0.25;
      const pts = [
        new THREE.Vector3(p.sx, p.sy, p.sz),
        new THREE.Vector3(p.sx, pipeY, p.sz),
        new THREE.Vector3(midX, pipeY, p.sz),
        new THREE.Vector3(midX, pipeY, p.dz),
        new THREE.Vector3(p.dx, pipeY, p.dz),
        new THREE.Vector3(p.dx, p.dy, p.dz),
      ];
      const curve = new THREE.CurvePath();
      for (let i = 0; i < pts.length - 1; i++) {{
        if (pts[i].distanceTo(pts[i + 1]) > 0.01) {{
          curve.add(new THREE.LineCurve3(pts[i], pts[i + 1]));
        }}
      }}
      if (curve.curves.length > 0) {{
        const tube = new THREE.Mesh(
          new THREE.TubeGeometry(curve, Math.max(12, curve.curves.length * 4), 0.11, 8, false),
          new THREE.MeshStandardMaterial({{ color: p.color, roughness: 0.45, metalness: 0.35 }})
        );
        scene.add(tube);
      }}
    }});

    // Parse unique GLBs once
    const loader = new GLTFLoader();
    const parseGlb = (b64) => new Promise((resolve, reject) => {{
      const bin = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
      loader.parse(bin.buffer, '', (gltf) => resolve(gltf.scene), reject);
    }});

    const pickables = [];
    const labelItems = [];
    let initialPos = new THREE.Vector3(padCx + padW * 0.65, Math.max(padW, padD) * 0.42, padCz + padD * 0.95);
    let initialTarget = new THREE.Vector3(padCx, 2.5, padCz);

    const parsedCache = {{}};
    Promise.all(
      Object.entries(DATA.models).map(async ([sig, b64]) => {{
        parsedCache[sig] = await parseGlb(b64);
      }})
    ).then(() => {{
      const worldBox = new THREE.Box3();
      DATA.assets.forEach(a => {{
        const clone = parsedCache[a.sig].clone(true);
        clone.position.set(a.x, a.y, a.z);
        clone.rotation.y = THREE.MathUtils.degToRad(a.rot_deg || 0);

        const dim = DATA.dimUnselected && !a.selected;
        const tintColor = new THREE.Color(a.ring_color);

        clone.traverse(node => {{
          if (node.isMesh) {{
            node.userData.assetInfo = a;
            pickables.push(node);
            if (node.material) {{
              node.material = node.material.clone();
              if (DATA.tintMode) {{
                node.material.color.lerp(tintColor, 0.72);
              }}
              if (dim) {{
                node.material.transparent = true;
                node.material.opacity = 0.36;
              }}
            }}
          }}
        }});

        scene.add(clone);
        const abox = new THREE.Box3().setFromObject(clone);
        worldBox.union(abox);

        // Status ring around asset base
        const size = abox.getSize(new THREE.Vector3());
        const center = abox.getCenter(new THREE.Vector3());
        const ringR = Math.max(size.x, size.z) * 0.56 + 0.35;
        const ring = new THREE.Mesh(
          new THREE.RingGeometry(ringR * (a.selected ? 0.88 : 0.92), ringR, 48),
          new THREE.MeshBasicMaterial({{
            color: a.ring_color,
            side: THREE.DoubleSide,
            transparent: true,
            opacity: a.selected ? 0.95 : (dim ? 0.32 : 0.78),
          }})
        );
        ring.rotation.x = -Math.PI / 2;
        ring.position.set(center.x, a.y + 0.02, center.z);
        scene.add(ring);

        if (DATA.showLabels) {{
          const el = document.createElement('div');
          el.className = 'tag-label' + (a.selected ? ' selected' : '');
          el.style.borderBottom = `3px solid ${{a.ring_color}}`;
          el.textContent = a.tag;
          labelsDiv.appendChild(el);
          labelItems.push({{ el, pos: new THREE.Vector3(center.x, abox.max.y + 0.75, center.z) }});
        }}
      }});

      if (!worldBox.isEmpty()) {{
        const c = worldBox.getCenter(new THREE.Vector3());
        const s = worldBox.getSize(new THREE.Vector3());
        const maxD = Math.max(s.x, s.z, 12);
        initialTarget.set(c.x, Math.max(1.5, s.y * 0.32), c.z);
        initialPos.set(c.x + maxD * 0.42, Math.max(10, maxD * 0.42), c.z + maxD * 0.72);
        camera.position.copy(initialPos);
        controls.target.copy(initialTarget);
        controls.update();
      }}
    }});

    // Raycast hover tooltip
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2(-9, -9);
    renderer.domElement.addEventListener('pointermove', (ev) => {{
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(pickables, false);
      if (hits.length > 0) {{
        const a = hits[0].object.userData.assetInfo;
        tooltip.style.display = 'block';
        tooltip.style.left = Math.min(rect.width - 300, ev.clientX - rect.left + 14) + 'px';
        tooltip.style.top = Math.max(10, ev.clientY - rect.top + 14) + 'px';
        tooltip.innerHTML =
          `<b>${{a.tag}} — ${{a.name}}</b><br>` +
          `${{a.site}} • ${{a.type}} (${{a.material}})<br>` +
          `Status: <span style="color:${{a.ring_color}};font-weight:700">${{a.status}}</span> • RL: ${{a.rl}}<br>` +
          `Modeled CR: ${{a.cr_modeled}} | Meas: ${{a.cr_measured}}<br>` +
          `${{a.ptwc}}<br>` +
          `<span style="color:#fcd34d">Alerts: ${{a.alerts}}</span>`;
      }} else {{
        tooltip.style.display = 'none';
      }}
    }});
    renderer.domElement.addEventListener('pointerleave', () => {{ tooltip.style.display = 'none'; }});

    document.getElementById('resetBtn').addEventListener('click', () => {{
      camera.position.copy(initialPos);
      controls.target.copy(initialTarget);
      controls.update();
    }});

    const projVec = new THREE.Vector3();
    function updateLabels() {{
      const w = container.clientWidth, h = container.clientHeight;
      for (const item of labelItems) {{
        projVec.copy(item.pos).project(camera);
        if (projVec.z < -1 || projVec.z > 1) {{
          item.el.style.display = 'none';
        }} else {{
          item.el.style.display = 'block';
          item.el.style.left = ((projVec.x * 0.5 + 0.5) * w) + 'px';
          item.el.style.top = ((-projVec.y * 0.5 + 0.5) * h) + 'px';
        }}
      }}
    }}

    window.addEventListener('resize', () => {{
      camera.aspect = container.clientWidth / container.clientHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(container.clientWidth, container.clientHeight);
    }});

    (function animate() {{
      requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
      updateLabels();
    }})();
  </script>
</body>
</html>"""


def build_facility_payload(
    assets: Sequence[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    glb_cache: Dict[str, bytes],
    connections: Sequence[Dict[str, Any]] = (),
    color_by: str = "Realistic PBR + Flow",
    show_piping: bool = True,
    show_labels: bool = True,
    highlight_asset_id: Optional[int] = None,
    default_site: Optional[str] = None,
    sites: Optional[Sequence[str]] = None,
    height: int = 660,
    solution: Optional[Any] = None,
    animate_flow: bool = True,
    show_hotspots: bool = True,
    custom_bounds: Optional[Tuple[float, float]] = None,
    selected_entity: Optional[Dict[str, Any]] = None,
    experience_mode: str = "Operator",
) -> Dict[str, Any]:
    """Build JSON payload sent to the bidirectional Three.js editor component.

    Separates `layoutHash` (geometry/positions/topology) from `visualHash`
    (contours, particles, valves, selection) so Three.js updates live colors
    and particles in place without rebuilding meshes or resetting the camera.
    """
    # Normalize legacy color labels smoothly
    legacy_map = {
        "Realistic PBR + Status Rings": "Realistic PBR + Flow",
        "Risk Status Tint": "Remaining Life (yr)",
        "Corrosion Rate Tint": "Corrosion Rate (mpy)",
        "Material Alerts Tint": "Corrosion Rate (mpy)",
    }
    contour_mode = legacy_map.get(color_by, color_by)
    if contour_mode not in CONTOUR_MODES:
        contour_mode = "Realistic PBR + Flow"

    node_map = solution.nodes if solution is not None else {}
    pipe_map = solution.pipes if solution is not None else {}

    max_cr = max(
        (
            (node_map[int(a["id"])].remaining_life.governing_cr_mpy if int(a["id"]) in node_map else evaluations[int(a["id"])][1].governing_cr_mpy)
            for a in assets
            if int(a["id"]) in evaluations or int(a["id"]) in node_map
        ),
        default=10.0,
    )
    max_cr = max(10.0, max_cr)

    # Deduplicate identical .glb binaries across instances (e.g. twin 3-phase vessels)
    model_b64: Dict[str, str] = {}
    asset_payload: List[Dict[str, Any]] = []
    visible_ids: set[int] = set()
    scalar_samples: List[float] = []

    def _asset_scalar(eq_p: float, vel_pct: float, stress_pct: float, cr: float, rl_yr: Optional[float], wc: float) -> float:
        if contour_mode == "Pressure (psig)":
            return eq_p
        if contour_mode == "Velocity / API 14E (%)":
            return vel_pct
        if contour_mode == "Stress (% Allowable)":
            return stress_pct
        if contour_mode == "Corrosion Rate (mpy)":
            return cr
        if contour_mode == "Remaining Life (yr)":
            return min(25.0, rl_yr if rl_yr is not None else 25.0)
        if contour_mode == "Water Cut / Phase (%)":
            return wc
        return vel_pct

    sel_kind = selected_entity.get("kind") if selected_entity else ("asset" if highlight_asset_id is not None else None)
    sel_id = int(selected_entity["id"]) if (selected_entity and selected_entity.get("id") is not None) else highlight_asset_id

    for asset in assets:
        aid = int(asset["id"])
        visible_ids.add(aid)
        model_key, params = build_asset_spec(asset)
        sig = hashlib.md5(json.dumps([model_key, params], sort_keys=True).encode("utf-8")).hexdigest()[:12]
        if sig not in model_b64:
            raw = glb_cache.get(sig)
            if raw is None:
                raw = generate_model_glb_bytes(model_key, **params)
                glb_cache[sig] = raw
            model_b64[sig] = base64.b64encode(raw).decode("ascii")

        ns = node_map.get(aid)
        if ns is not None:
            corr, rl, meas = ns.corrosion, ns.remaining_life, ns.measured_cr
            eff_p = ns.stream_out.pressure_psig if ns.is_propagated else float(asset.get("pressure_psig", 0.0) or 0.0)
            eff_t = ns.stream_out.temp_f
            oil_bpd = ns.stream_in.oil_bpd if ns.equipment_type in {"Sales Oil (LACT)", "Gas Sales", "Flare", "Water Disposal (SWD)"} else ns.stream_out.oil_bpd
            wat_bpd = ns.stream_in.water_bpd if ns.equipment_type in {"Sales Oil (LACT)", "Gas Sales", "Flare", "Water Disposal (SWD)"} else ns.stream_out.water_bpd
            gas_mcfd = ns.stream_in.gas_mcfd if ns.equipment_type in {"Sales Oil (LACT)", "Gas Sales", "Flare", "Water Disposal (SWD)"} else ns.stream_out.gas_mcfd
            eff_wc = ns.stream_out.water_cut_pct if ns.stream_out.liquid_bpd > 0 else float(asset.get("water_cut_pct", 50.0) or 0.0)
            sizing_status = ns.sizing.status if ns.sizing else ""
            why_red = list(ns.corrosion.why_red)
            gov_mech = ns.corrosion.governing_mechanism
        else:
            corr, rl, meas = evaluations[aid]
            eff_p = float(asset.get("pressure_psig", 0.0) or 0.0)
            eff_t = float(asset.get("temp_f", 100.0) or 100.0)
            oil_bpd = float(asset.get("oil_bpd", 0.0) or 0.0)
            wat_bpd = float(asset.get("water_bpd", 0.0) or 0.0)
            gas_mcfd = float(asset.get("gas_mcfd", 0.0) or 0.0)
            eff_wc = float(asset.get("water_cut_pct", 50.0) or 0.0)
            sizing_status = ""
            why_red = list(getattr(corr, "why_red", []))
            gov_mech = getattr(corr, "governing_mechanism", "Sweet CO₂")

        # Approx Barlow vessel stress % allowable
        diam_in = max(12.0, float(asset.get("diameter_ft", 6.0) or 6.0) * 12.0)
        t_curr = max(0.05, float(asset.get("current_thk_in", 0.45) or 0.45))
        sigma_h = (max(0.0, eff_p) * diam_in) / (2.0 * t_curr)
        s_allow = {"Duplex 2205": 30000.0, "Super Duplex 2507": 34000.0, "Inconel 625": 30000.0, "FRP": 3000.0}.get(str(asset.get("material", "Carbon Steel")), 20000.0)
        stress_pct = round(min(200.0, sigma_h / s_allow * 100.0), 1)
        cr_val = float(rl.governing_cr_mpy)
        rl_num = float(rl.remaining_life_yr) if rl.remaining_life_yr is not None else 25.0
        scalar_val = _asset_scalar(eff_p, 0.0, stress_pct, cr_val, rl.remaining_life_yr, eff_wc)
        if contour_mode != "Velocity / API 14E (%)":
            scalar_samples.append(scalar_val)

        x_ft = float(asset.get("x_ft", 0.0) or 0.0)
        y_ft = float(asset.get("y_ft", 0.0) or 0.0)
        z_ft = float(asset.get("z_ft", 0.0) or 0.0)
        rot_deg = float(asset.get("rotation_deg", 0.0) or 0.0)

        rl_str = f"{rl.remaining_life_yr:.1f} yr" if rl.remaining_life_yr is not None else "> 50 yr"
        meas_str = f"{meas[0]:.2f} mpy" if meas is not None else "N/A"
        alerts_txt = ", ".join(a.title for a in corr.alerts if a.severity in {"critical", "warning"}) or "None"
        eq_type = str(asset["equipment_type"])
        liq_fill = 0.72 if eq_type == "Gun Barrel" else (0.68 if eq_type == "Storage Tank" else (0.54 if "Separator" in eq_type else 0.0))

        asset_payload.append(
            {
                "id": aid,
                "sig": sig,
                "tag": str(asset["tag"]),
                "name": str(asset["name"]),
                "site": str(asset["site"]),
                "type": eq_type,
                "lift_type": str(asset.get("lift_type", "Flowing") or "Flowing"),
                "material": str(asset["material"]),
                "x": round(x_ft * FT, 3),
                "y": round(z_ft * FT, 3),
                "z": round(y_ft * FT, 3),
                "x_ft": round(x_ft, 2),
                "y_ft": round(y_ft, 2),
                "z_ft": round(z_ft, 2),
                "rot_deg": rot_deg,
                "status": rl.status,
                "ring_color": _status_tint(corr, rl, "Corrosion Rate Tint" if contour_mode == "Corrosion Rate (mpy)" else "Risk Status Tint", max_cr),
                "cr_modeled": f"{corr.modeled_cr_mpy:.2f} mpy",
                "cr_measured": meas_str,
                "rl": rl_str,
                "ptwc": f"{eff_p:.0f} psig | {eff_t:.0f} °F | WC {eff_wc:.0f}%",
                "rates": f"{oil_bpd:,.0f} oil / {wat_bpd:,.0f} H₂O bbl/d | {gas_mcfd:,.0f} Mcf/d",
                "alerts": alerts_txt,
                "selected": sel_kind == "asset" and sel_id == aid,
                "metrics": {
                    "pressure_psig": round(eff_p, 1),
                    "temp_f": round(eff_t, 1),
                    "stress_pct": stress_pct,
                    "cr_mpy": round(cr_val, 2),
                    "rl_yr": round(rl_num, 2),
                    "water_cut_pct": round(eff_wc, 1),
                    "liq_fill_frac": liq_fill,
                    "oil_bpd": round(oil_bpd, 1),
                    "water_bpd": round(wat_bpd, 1),
                    "gas_mcfd": round(gas_mcfd, 1),
                    "sizing_status": sizing_status,
                    "governing_mechanism": gov_mech,
                    "why_red": why_red[:3],
                    "scalar": round(scalar_val, 3),
                },
            }
        )

    pipe_payload: List[Dict[str, Any]] = []
    for conn in connections:
        cid = int(conn["id"])
        src_id = int(conn["from_asset_id"]) if conn.get("from_asset_id") is not None else None
        dst_id = int(conn["to_asset_id"]) if conn.get("to_asset_id") is not None else None
        try:
            wps = json.loads(conn.get("waypoints_json") or "[]")
        except (TypeError, ValueError):
            wps = []
        if src_id is not None and dst_id is not None:
            if src_id not in visible_ids or dst_id not in visible_ids:
                continue

        ps = pipe_map.get(cid)
        if ps is not None:
            h = ps.hydraulics
            p_in, p_out, dp_psi = float(h.p_in_psig), float(h.p_out_psig), float(h.dp_total_psi)
            v_mix, v_ero, ero_pct = float(h.v_mix_fps), float(h.v_erosional_fps), round(float(h.erosion_ratio) * 100.0, 1)
            shear_pa, stress_pct = float(h.wall_shear_pa), float(h.stress_utilization_pct)
            cr_s, cr_e, cr_tol = float(ps.corrosion.modeled_cr_mpy), float(ps.corrosion.elbow_cr_mpy), float(ps.corrosion.tol_cr_mpy)
            cr_max = max(cr_s, cr_e, cr_tol)
            rl_yr = float(ps.remaining_life.remaining_life_yr) if ps.remaining_life.remaining_life_yr is not None else 25.0
            wc_pct = float(ps.stream.water_cut_pct)
            oil_bpd, wat_bpd, gas_mcfd = float(ps.stream.oil_bpd), float(ps.stream.water_bpd), float(ps.stream.gas_mcfd)
            valve_open = bool(ps.valve_open)
            flow_regime = str(h.flow_regime)
            nps_in = float(h.geom.nps_in)
            schedule = str(h.geom.schedule)
            p_tag = str(ps.pipe_tag)
            elbow_indices = list(h.path.elbow_indices)
            elbow_count = int(h.path.elbow_count)
            pts_ft = ps.points_ft
            rl_status = str(ps.remaining_life.status)
            why_red = list(ps.corrosion.why_red)
            warnings = list(ps.network_warnings)
            p_mat = str(conn.get("material", "Carbon Steel") or "Carbon Steel")
        else:
            p_in = p_out = dp_psi = v_mix = v_ero = ero_pct = shear_pa = stress_pct = cr_s = cr_e = cr_tol = cr_max = oil_bpd = wat_bpd = gas_mcfd = 0.0
            rl_yr, wc_pct = 25.0, 50.0
            valve_open = bool(int(conn.get("valve_open", 1) if conn.get("valve_open") is not None else 1))
            flow_regime = "Stagnant / Shut-In" if not valve_open else "Unpropagated"
            nps_in = float(conn.get("nps_in", 4.0) or 4.0)
            schedule = str(conn.get("schedule", "SCH 40") or "SCH 40")
            p_tag = str(conn.get("pipe_tag", "") or f"P-{cid:03d}")
            elbow_indices, elbow_count, pts_ft, why_red, warnings = [], 0, [], [], []
            rl_status = "Healthy"
            p_mat = str(conn.get("material", "Carbon Steel") or "Carbon Steel")

        scalar_samples.extend([
            _asset_scalar(p_in, ero_pct, stress_pct, cr_s, rl_yr, wc_pct),
            _asset_scalar(p_out, ero_pct, stress_pct, cr_max, rl_yr, wc_pct),
        ])

        pipe_payload.append(
            {
                "id": cid,
                "pipe_tag": p_tag,
                "from_asset_id": src_id,
                "to_asset_id": dst_id,
                "from_tag": str(conn.get("from_tag", "")),
                "to_tag": str(conn.get("to_tag", "")),
                "fluid_type": str(conn.get("fluid_type", "Multiphase")),
                "notes": str(conn.get("notes", "")),
                "waypoints": wps if isinstance(wps, list) else [],
                "points_ft": pts_ft,
                "nps_in": nps_in,
                "schedule": schedule,
                "material": p_mat,
                "valve_open": valve_open,
                "selected": sel_kind == "pipe" and sel_id == cid,
                "metrics": {
                    "p_in": round(p_in, 1),
                    "p_out": round(p_out, 1),
                    "dp_psi": round(dp_psi, 2),
                    "v_mix": round(v_mix, 2),
                    "v_erosional": round(v_ero, 2),
                    "erosion_pct": ero_pct,
                    "wall_shear_pa": round(shear_pa, 2),
                    "stress_pct": round(stress_pct, 1),
                    "cr_straight": round(cr_s, 2),
                    "cr_elbow": round(cr_e, 2),
                    "cr_tol": round(cr_tol, 2),
                    "cr_max": round(cr_max, 2),
                    "rl_yr": round(rl_yr, 2),
                    "rl_status": rl_status,
                    "wc_pct": round(wc_pct, 1),
                    "oil_bpd": round(oil_bpd, 1),
                    "water_bpd": round(wat_bpd, 1),
                    "gas_mcfd": round(gas_mcfd, 1),
                    "flow_regime": flow_regime,
                    "elbow_count": elbow_count,
                    "elbow_indices": elbow_indices,
                    "why_red": why_red[:3],
                    "warnings": warnings[:2],
                },
            }
        )

    # Colorbar scale bounds (auto or Engineer custom override)
    meta_def = CONTOUR_META_DEF[contour_mode]
    if custom_bounds is not None and custom_bounds[1] > custom_bounds[0]:
        c_min, c_max = float(custom_bounds[0]), float(custom_bounds[1])
    elif scalar_samples:
        c_min = min(scalar_samples)
        c_max = max(scalar_samples)
        if contour_mode == "Remaining Life (yr)":
            c_min, c_max = 0.0, max(10.0, c_max)
        elif contour_mode == "Water Cut / Phase (%)":
            c_min, c_max = 0.0, 100.0
        elif contour_mode == "Velocity / API 14E (%)":
            c_min, c_max = 0.0, max(100.0, c_max)
        elif c_max <= c_min:
            c_max = c_min + 1.0
    else:
        c_min, c_max = 0.0, 100.0
    c_mean = sum(scalar_samples) / len(scalar_samples) if scalar_samples else 0.0

    # Reusable vessel catalog for interactive "+ Add Vessel" placement inside Three.js
    import db_config  # local import avoids any circular import issues at module load

    tag_prefixes = {
        "Well": "WL",
        "Storage Tank": "TK",
        "Gun Barrel": "GB",
        "Test Separator": "TS",
        "Bulk Separator": "BK",
        "2-Phase Separator": "SP2",
        "3-Phase Separator": "SP3",
        "Manifold": "MAN",
        "Transfer Pump": "PMP",
        "Choke / Heater": "CHK",
        "Chemical Injection Skid": "CHEM",
        "Sales Oil (LACT)": "LACT",
        "Gas Sales": "GAS",
        "Flare": "FLR",
        "Water Disposal (SWD)": "SWD",
    }
    catalog: List[Dict[str, Any]] = []
    for eq_type in db_config.EQUIPMENT_TYPES:
        geom = db_config.DEFAULT_GEOMETRY_3D.get(
            eq_type, {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"}
        )
        dummy_asset = {
            "equipment_type": eq_type,
            "lift_type": "ESP" if eq_type == "Well" else "Flowing",
            "diameter_ft": geom["diameter_ft"],
            "length_ft": geom["length_ft"],
            "orientation": geom["orientation"],
            "service": "Oil" if eq_type == "Storage Tank" else eq_type,
            "water_cut_pct": 10.0 if eq_type == "Storage Tank" else 50.0,
        }
        model_key, params = build_asset_spec(dummy_asset)
        sig = hashlib.md5(json.dumps([model_key, params], sort_keys=True).encode("utf-8")).hexdigest()[:12]
        if sig not in model_b64:
            raw = glb_cache.get(sig)
            if raw is None:
                raw = generate_model_glb_bytes(model_key, **params)
                glb_cache[sig] = raw
            model_b64[sig] = base64.b64encode(raw).decode("ascii")
        catalog.append(
            {
                "equipment_type": eq_type,
                "sig": sig,
                "prefix": tag_prefixes.get(eq_type, "EQ"),
                "default_diameter_ft": float(geom["diameter_ft"]),
                "default_length_ft": float(geom["length_ft"]),
                "orientation": str(geom["orientation"]),
            }
        )

    resolved_sites = sorted({str(s) for s in (sites or []) if s} | {str(a["site"]) for a in assets if a.get("site")})
    resolved_default_site = default_site or (assets[0]["site"] if assets else (resolved_sites[0] if resolved_sites else "Battery 1"))

    # layoutHash ONLY changes when physical scene topology/positions/models change!
    layout_hash = hashlib.md5(
        json.dumps(
            {
                "assets": [(a["id"], a["sig"], a["x"], a["y"], a["z"], a["rot_deg"], a["site"]) for a in asset_payload],
                "pipes": [(p["id"], p["from_asset_id"], p["to_asset_id"], p["waypoints"], p["nps_in"]) for p in pipe_payload],
                "show_piping": bool(show_piping),
                "default_site": resolved_default_site,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    # visualHash changes whenever sliders, valves, contour fields, or selection change!
    visual_hash = hashlib.md5(
        json.dumps(
            {
                "contour_mode": contour_mode,
                "bounds": [round(c_min, 3), round(c_max, 3)],
                "animate_flow": bool(animate_flow),
                "show_hotspots": bool(show_hotspots),
                "show_labels": bool(show_labels),
                "sel": [sel_kind, sel_id],
                "exp": experience_mode,
                "assets_m": [(a["id"], a["ring_color"], a["selected"], a["metrics"]) for a in asset_payload],
                "pipes_m": [(p["id"], p["valve_open"], p["selected"], p["metrics"]) for p in pipe_payload],
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    return {
        "models": model_b64,
        "catalog": catalog,
        "materials": db_config.MATERIALS,
        "sites": resolved_sites,
        "defaultSite": resolved_default_site,
        "assets": asset_payload,
        "pipes": pipe_payload,
        "contourMode": contour_mode,
        "contourMeta": {
            "mode": contour_mode,
            "label": meta_def["label"],
            "unit": meta_def["unit"],
            "min": round(c_min, 2),
            "max": round(c_max, 2),
            "mean": round(c_mean, 2),
            "inverted": meta_def["inverted"],
            "threshold": meta_def["threshold"],
        },
        "animateFlow": bool(animate_flow),
        "showHotspots": bool(show_hotspots),
        "tintMode": contour_mode != "Realistic PBR + Flow",
        "showPiping": bool(show_piping),
        "showLabels": bool(show_labels),
        "dimUnselected": False,
        "highlightAssetId": sel_id if sel_kind == "asset" else None,
        "selectedEntity": {"kind": sel_kind, "id": sel_id} if (sel_kind and sel_id is not None) else None,
        "experienceMode": experience_mode,
        "height": int(height),
        "layoutHash": layout_hash,
        "visualHash": visual_hash,
        "stateHash": f"{layout_hash}_{visual_hash}",
    }


def render_facility_scene(
    assets: Sequence[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    glb_cache: Dict[str, bytes],
    connections: Sequence[Dict[str, Any]] = (),
    color_by: str = "Realistic PBR + Flow",
    show_piping: bool = True,
    show_labels: bool = True,
    highlight_asset_id: Optional[int] = None,
    default_site: Optional[str] = None,
    sites: Optional[Sequence[str]] = None,
    height: int = 660,
    key: str = "threejs_facility_editor_main",
    solution: Optional[Any] = None,
    animate_flow: bool = True,
    show_hotspots: bool = True,
    custom_bounds: Optional[Tuple[float, float]] = None,
    selected_entity: Optional[Dict[str, Any]] = None,
    experience_mode: str = "Operator",
) -> Optional[Dict[str, Any]]:
    """Render the interactive bidirectional Three.js editor inside Streamlit.

    Returns either a selection event (`action='select'`, `kind`, `id`, `nonce`)
    or a layout save payload (`save_nonce`, `asset_transforms`, ...), else None.
    """
    payload = build_facility_payload(
        assets=assets,
        evaluations=evaluations,
        glb_cache=glb_cache,
        connections=connections,
        color_by=color_by,
        show_piping=show_piping,
        show_labels=show_labels,
        highlight_asset_id=highlight_asset_id,
        default_site=default_site,
        sites=sites,
        height=height,
        solution=solution,
        animate_flow=animate_flow,
        show_hotspots=show_hotspots,
        custom_bounds=custom_bounds,
        selected_entity=selected_entity,
        experience_mode=experience_mode,
    )
    return _EDITOR_COMPONENT(payload=payload, default=None, key=key)
