#!/usr/bin/env python3
"""Parametric generator for authentic oilfield facility vessels (.glb / .gltf).

All public dimensions use real oilfield units (feet) and convert internally to
metric glTF 2.0 (Y-up, 1 unit = 1 meter, grounded cleanly at y = 0.0).

Can be used in three ways:
  1. CLI batch export:    `python3 build_vessels.py`
  2. Blender UI add-on:   via `oilfield_vessels_blender.py` (live sliders!)
  3. Streamlit + Three.js: via `generate_glb_bytes(vessel_type, **params)`
"""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from mesh_lib import SceneBuilder, build_palette, rot_y


OUT_DIR = Path(__file__).resolve().parent
FT = 0.3048  # meters per foot


# ---------------------------------------------------------------------------
# Helpers shared across tank vessels
# ---------------------------------------------------------------------------

def _roof_y_at(top_y: float, roof_h: float, radius: float, dx: float, dz: float) -> float:
    """Return conical roof surface Y at local offset (dx, dz) from tank center."""
    d = math.hypot(dx, dz)
    t = max(0.0, min(1.0, d / max(0.01, radius)))
    return top_y + roof_h * (1.0 - t)


def _add_api_tank(
    sb: SceneBuilder,
    cx: float,
    cz: float,
    base_y: float,
    radius: float,
    shell_h: float,
    roof_h: float,
    body_mat: str,
    band_mat: str | None = None,
    band_y_frac: float = 0.62,
    segs: int = 48,
) -> float:
    """Build bolted/welded API storage tank shell, course seams, and conical roof."""
    top_y = base_y + shell_h
    sb.add_cylinder((cx, base_y, cz), (cx, top_y, cz), radius, radius, body_mat, segs=segs, cap0=True, cap1=False)
    # Bottom chime flange ring
    sb.add_cylinder((cx, base_y, cz), (cx, base_y + 0.08, cz), radius + 0.06, radius + 0.06, "dark_steel", segs=segs)
    # Course seam rings roughly every ~4 ft (1.22 m) — scales naturally for 16, 20, 25 ft tanks!
    n_courses = max(2, int(round(shell_h / (4.0 * FT))))
    for k in range(1, n_courses):
        sy = base_y + shell_h * (k / n_courses)
        sb.add_cylinder((cx, sy - 0.018, cz), (cx, sy + 0.018, cz), radius + 0.016, radius + 0.016, "dark_steel", segs=segs, cap0=False, cap1=False)
    # Optional color identification band
    if band_mat:
        band_h = min(0.46, max(0.28, shell_h * 0.085))
        by0 = base_y + shell_h * band_y_frac
        sb.add_cylinder((cx, by0, cz), (cx, min(top_y - 0.14, by0 + band_h), cz), radius + 0.010, radius + 0.010, band_mat, segs=segs, cap0=False, cap1=False)
    # Top rim eave angle
    sb.add_cylinder((cx, top_y - 0.05, cz), (cx, top_y + 0.05, cz), radius + 0.055, radius + 0.055, "dark_steel", segs=segs)
    # Conical roof
    sb.add_cylinder((cx, top_y + 0.02, cz), (cx, top_y + roof_h, cz), radius + 0.04, 0.03, body_mat, segs=segs, cap0=False, cap1=True)
    # Radial roof stiffener seam ribs
    n_ribs = max(10, int(round(radius * 6.8)))
    for i in range(n_ribs):
        ang = 2.0 * math.pi * i / n_ribs
        p0 = (cx + math.cos(ang) * 0.25, top_y + roof_h * (1.0 - 0.25 / radius) + 0.015, cz + math.sin(ang) * 0.25)
        p1 = (cx + math.cos(ang) * (radius - 0.04), top_y + 0.045, cz + math.sin(ang) * (radius - 0.04))
        sb.add_beam(p0, p1, 0.028, 0.032, "dark_steel", up_hint=(0, 1, 0))
    return top_y


def _add_thief_hatch(sb: SceneBuilder, pos) -> None:
    x, y, z = pos
    sb.add_cylinder((x, y - 0.08, z), (x, y + 0.16, z), 0.16, 0.16, "dark_steel", segs=20)
    sb.add_flange((x, y + 0.16, z), (0, 1, 0), 0.16, "cast_iron", flange_r=0.22, thickness=0.026, n_bolts=8, paired=False)
    sb.add_cylinder((x, y + 0.18, z), (x, y + 0.24, z), 0.20, 0.18, "valve_red", segs=20)
    sb.add_beam((x - 0.22, y + 0.26, z), (x + 0.24, y + 0.26, z), 0.035, 0.028, "cast_iron", up_hint=(0, 1, 0))
    sb.add_cylinder((x + 0.24, y + 0.23, z), (x + 0.24, y + 0.30, z), 0.045, 0.045, "dark_steel", segs=12)


def _add_pv_vent(sb: SceneBuilder, pos) -> None:
    x, y, z = pos
    sb.add_cylinder((x, y - 0.08, z), (x, y + 0.36, z), 0.065, 0.065, "pipe_steel", segs=16)
    sb.add_flange((x, y + 0.36, z), (0, 1, 0), 0.065, "cast_iron", n_bolts=6, paired=False)
    sb.add_cylinder((x, y + 0.38, z), (x, y + 0.56, z), 0.11, 0.11, "valve_red", segs=18)
    sb.add_cylinder((x, y + 0.56, z), (x, y + 0.65, z), 0.16, 0.03, "dark_steel", segs=18)


def _add_gauge_board(sb: SceneBuilder, cx: float, cz: float, radius: float, base_y: float, height: float, angle: float) -> None:
    """Classic vertical float-level tank gauge board with red target slider."""
    dx, dz = math.cos(angle), math.sin(angle)
    dist = radius + 0.14
    bx, bz = cx + dx * dist, cz + dz * dist
    rot = rot_y(-angle + math.pi * 0.5)
    sb.add_box((bx, base_y + height * 0.5, bz), (0.24, height, 0.035), "dial_white", rot)
    n_br = max(3, int(round(height / 1.8)) + 1)
    for k in range(n_br):
        by = base_y + height * (0.10 + 0.80 * k / max(1, n_br - 1))
        sb.add_beam((cx + dx * (radius - 0.02), by, cz + dz * (radius - 0.02)), (bx, by, bz), 0.03, 0.03, "dark_steel")
    n_ticks = max(8, int(round(height / 0.3048)))  # 1-ft graduation marks
    for k in range(1, n_ticks):
        ty = base_y + height * (k / n_ticks)
        w = 0.14 if k % 4 == 0 else 0.08
        sb.add_box((bx + dx * 0.020, ty, bz + dz * 0.020), (w, 0.016, 0.008), "cast_iron", rot)
    sb.add_box((bx + dx * 0.032, base_y + height * 0.58, bz + dz * 0.032), (0.28, 0.14, 0.035), "valve_red", rot)
    sb.add_cylinder((bx, base_y + height + 0.04, bz), (cx + dx * (radius - 0.25), base_y + height + 0.04, cz + dz * (radius - 0.25)), 0.022, 0.022, "dark_steel", segs=10)
    sb.add_cylinder((bx + dx * 0.04, base_y + height * 0.62, bz + dz * 0.04), (bx + dx * 0.04, base_y + height + 0.04, bz + dz * 0.04), 0.006, 0.006, "stainless", segs=6)


# ---------------------------------------------------------------------------
# 1. Gun Barrel (Wash Tank) with Traditional U-Tube Water Leg & Top Oil Pipelets
# ---------------------------------------------------------------------------

def build_gun_barrel(
    tank_height_ft: float = 15.7,
    tank_diameter_ft: float = 11.8,
    water_leg_crest_pct: float = 86.0,
    num_pipelets: int = 6,
    include_ladder: bool = True,
    include_pad: bool = True,
) -> SceneBuilder:
    sb = SceneBuilder("Gun_Barrel_Wash_Tank", build_palette())
    base_y = 0.18 if include_pad else 0.0
    r = max(1.15, (tank_diameter_ft * FT) * 0.5)
    shell_h = max(3.0, tank_height_ft * FT)
    roof_h = max(0.30, r * 0.245)

    if include_pad:
        sb.set_node("Foundation_Concrete_Pad")
        sb.add_cylinder((0, 0.0, 0), (0, base_y, 0), r + 0.38, r + 0.32, "concrete", segs=48)
        sb.add_cylinder((0, base_y - 0.02, 0), (0, base_y + 0.01, 0), r + 0.14, r + 0.12, "concrete_dark", segs=48)

    sb.set_node("Gun_Barrel_Shell_Roof")
    top_y = _add_api_tank(sb, 0.0, 0.0, base_y, r, shell_h, roof_h, "tank_gray", "oil_band", 0.72)

    sb.set_node("Cleanout_Manway")
    sb.add_manway((0.0, base_y + 0.62, r - 0.03), (0, 0, 1), radius=0.30, depth=0.18, mat="dark_steel")

    # Traditional external U-Tube Water Leg ("Grasshopper")
    sb.set_node("U_Tube_Water_Leg")
    u_ang = math.radians(14.0)
    ux, uz = math.cos(u_ang), math.sin(u_ang)
    tx, tz = -uz, ux
    pipe_r = 0.092
    y_exit = base_y + 0.42
    crest_frac = max(0.55, min(0.92, water_leg_crest_pct / 100.0))
    y_crest = base_y + shell_h * crest_frac
    y_out = base_y + 0.42
    d_inner_riser = r + 0.56
    d_outer_drop = r + 1.12

    def pt_rad(d: float, y: float, lat: float = 0.0):
        return (ux * d + tx * lat, y, uz * d + tz * lat)

    sb.add_pipe_sweep(
        [
            pt_rad(r - 0.06, y_exit),
            pt_rad(d_inner_riser, y_exit),
            pt_rad(d_inner_riser, y_crest),
            pt_rad(d_outer_drop, y_crest),
            pt_rad(d_outer_drop, y_out),
            pt_rad(d_outer_drop + 0.55, y_out),
        ],
        pipe_r,
        "water_blue",
        corner_r=0.28,
        segs=24,
        bend_segs=16,
    )
    sb.add_flange(pt_rad(r + 0.09, y_exit), (ux, 0, uz), pipe_r, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve(pt_rad(r + 0.34, y_exit), (ux, 0, uz), pipe_r, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange(pt_rad(d_inner_riser, y_crest - 0.70), (0, 1, 0), pipe_r, "cast_iron", n_bolts=8, paired=True)
    sb.add_flange(pt_rad(d_inner_riser, y_crest - 0.46), (0, 1, 0), pipe_r, "cast_iron", n_bolts=8, paired=True)
    d_mid = 0.5 * (d_inner_riser + d_outer_drop)
    sb.add_cylinder(pt_rad(d_mid - 0.10, y_crest), pt_rad(d_mid + 0.10, y_crest), pipe_r * 1.18, pipe_r * 1.18, "cast_iron", segs=20)
    sb.add_cylinder(pt_rad(d_mid, y_crest), pt_rad(d_mid, top_y + 0.85), 0.048, 0.048, "water_blue", segs=16)
    sb.add_flange(pt_rad(d_mid, y_crest + 0.14), (0, 1, 0), 0.048, "cast_iron", n_bolts=6, paired=True)
    sb.add_cylinder(pt_rad(d_mid, top_y + 0.85), pt_rad(d_mid, top_y + 0.96), 0.088, 0.015, "dark_steel", segs=16)
    sb.add_valve(pt_rad(d_outer_drop + 0.28, y_out), (ux, 0, uz), pipe_r, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange(pt_rad(d_outer_drop + 0.55, y_out), (ux, 0, uz), pipe_r, "cast_iron", n_bolts=8, paired=False)
    n_clamps = max(2, int(round((y_crest - y_exit) / 1.8)))
    for k in range(1, n_clamps + 1):
        by = y_exit + (y_crest - y_exit) * (k / (n_clamps + 1))
        sb.add_beam(pt_rad(r - 0.02, by), pt_rad(d_outer_drop + 0.12, by), 0.07, 0.08, "dark_steel", up_hint=(0, 1, 0))
        for dd in (d_inner_riser, d_outer_drop):
            sb.add_cylinder(pt_rad(dd, by - 0.05), pt_rad(dd, by + 0.05), pipe_r + 0.024, pipe_r + 0.024, "dark_steel", segs=18)

    # Top Oil Pipelets for Skim Oil + curved collector manifold header
    sb.set_node("Skim_Oil_Pipelets")
    y_pipelet = top_y - 0.36
    y_header = top_y - 0.72
    r_pipelet = 0.046
    r_header = 0.072
    r_col = r + 0.44
    n_p = max(2, min(12, int(num_pipelets)))
    if n_p == 1:
        pipelet_angles = [math.radians(95.0)]
    else:
        pipelet_angles = [math.radians(48.0 + 100.0 * i / (n_p - 1)) for i in range(n_p)]
    for ang in pipelet_angles:
        ca, sa = math.cos(ang), math.sin(ang)
        sb.add_pipe_sweep(
            [((r - 0.05) * ca, y_pipelet, (r - 0.05) * sa), (r_col * ca, y_pipelet, r_col * sa), (r_col * ca, y_header, r_col * sa)],
            r_pipelet, "oil_amber", corner_r=0.11, segs=16, bend_segs=10,
        )
        sb.add_flange(((r + 0.05) * ca, y_pipelet, (r + 0.05) * sa), (ca, 0, sa), r_pipelet, "cast_iron", n_bolts=6, paired=False)
        sb.add_valve(((r + 0.22) * ca, y_pipelet, (r + 0.22) * sa), (ca, 0, sa), r_pipelet, stem_dir=(0, 1, 0), kind="ball")
        sb.add_cylinder((r_col * ca, y_header - 0.085, r_col * sa), (r_col * ca, y_header + 0.085, r_col * sa), r_header * 1.18, r_header * 1.18, "cast_iron", segs=16)

    ang_start = pipelet_angles[0] - 0.08
    ang_end = pipelet_angles[-1] + 0.14
    sb.add_torus_arc(
        (0.0, y_header, 0.0), (0, -1, 0), (math.cos(ang_start), 0, math.sin(ang_start)),
        r_col, r_header, 0.0, ang_end - ang_start, "oil_amber", major_segs=32, minor_segs=18, cap_ends=True,
    )
    for idx in sorted({0, n_p // 2, n_p - 1}):
        ca, sa = math.cos(pipelet_angles[idx]), math.sin(pipelet_angles[idx])
        sb.add_beam(((r - 0.02) * ca, y_header, (r - 0.02) * sa), (r_col * ca, y_header, r_col * sa), 0.05, 0.06, "dark_steel")

    da = ang_end - 0.03
    dca, dsa = math.cos(da), math.sin(da)
    sb.add_pipe_sweep(
        [
            (r_col * dca, y_header, r_col * dsa),
            ((r_col + 0.08) * dca, y_header, (r_col + 0.08) * dsa),
            ((r_col + 0.08) * dca, base_y + 0.46, (r_col + 0.08) * dsa),
            ((r_col + 0.72) * dca, base_y + 0.46, (r_col + 0.72) * dsa),
        ],
        r_header, "oil_green", corner_r=0.20, segs=20,
    )
    sb.add_valve(((r_col + 0.42) * dca, base_y + 0.46, (r_col + 0.42) * dsa), (dca, 0, dsa), r_header, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange(((r_col + 0.72) * dca, base_y + 0.46, (r_col + 0.72) * dsa), (dca, 0, dsa), r_header, "cast_iron", n_bolts=8, paired=False)
    for frac in (0.32, 0.64):
        by = base_y + shell_h * frac
        sb.add_beam(((r - 0.02) * dca, by, (r - 0.02) * dsa), ((r_col + 0.14) * dca, by, (r_col + 0.14) * dsa), 0.055, 0.065, "dark_steel")

    # Roof Gas Boot + Emulsion Inlet Riser + Gas Vent Line
    sb.set_node("Roof_Gas_Boot_And_Inlet")
    gbx, gbz = -r * 0.19, -r * 0.17
    gb_base = top_y + 0.08
    gb_top = top_y + 1.52
    sb.add_cylinder((gbx, gb_base, gbz), (gbx, gb_top, gbz), 0.36, 0.36, "tank_gray", segs=28)
    sb.add_ellipsoidal_head((gbx, gb_top, gbz), (0, 1, 0), 0.36, 0.16, "tank_gray", segs=28, rings=8)
    sb.add_flange((gbx, gb_base + 0.12, gbz), (0, 1, 0), 0.36, "dark_steel", flange_r=0.45, thickness=0.04, n_bolts=12, paired=False)
    for k in range(4):
        a = k * math.pi * 0.5 + 0.4
        lx, lz = gbx + math.cos(a) * 0.32, gbz + math.sin(a) * 0.32
        sb.add_beam((lx, top_y + 0.08, lz), (lx, gb_base + 0.25, lz), 0.05, 0.05, "dark_steel")

    in_x = -(r + 0.42)
    sb.add_pipe_sweep(
        [(in_x - 0.52, base_y + 0.48, gbz), (in_x, base_y + 0.48, gbz), (in_x, gb_base + 0.85, gbz), (gbx - 0.30, gb_base + 0.85, gbz)],
        0.078, "pipe_steel", corner_r=0.22, segs=20,
    )
    sb.add_valve((in_x - 0.28, base_y + 0.48, gbz), (1, 0, 0), 0.078, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange((in_x - 0.52, base_y + 0.48, gbz), (1, 0, 0), 0.078, "cast_iron", n_bolts=8, paired=False)
    sb.add_gauge((in_x - 0.14, base_y + 0.48 + 0.078 + 0.10, gbz), (0, 0, 1), radius=0.07)

    sb.add_pipe_sweep(
        [(gbx, gb_top + 0.14, gbz), (gbx, gb_top + 0.42, gbz), (gbx, gb_top + 0.42, -(r + 0.32)), (gbx, base_y + 0.55, -(r + 0.32)), (gbx, base_y + 0.55, -(r + 0.78))],
        0.055, "gas_yellow", corner_r=0.16, segs=18,
    )
    sb.add_flange((gbx, base_y + 0.55, -(r + 0.78)), (0, 0, -1), 0.055, "cast_iron", n_bolts=6, paired=False)

    sb.set_node("Roof_Accessories_And_Gauge")
    th_x, th_z = r * 0.36, r * 0.29
    pv_x, pv_z = r * 0.40, -r * 0.32
    _add_thief_hatch(sb, (th_x, _roof_y_at(top_y, roof_h, r, th_x, th_z), th_z))
    _add_pv_vent(sb, (pv_x, _roof_y_at(top_y, roof_h, r, pv_x, pv_z), pv_z))
    _add_gauge_board(sb, 0.0, 0.0, r, base_y + 0.15, shell_h - 0.35, math.radians(34.0))

    if include_ladder:
        sb.set_node("Safety_Ladder_And_Handrails")
        lad_ang = math.radians(-128.0)
        lx, lz = math.cos(lad_ang), math.sin(lad_ang)
        sb.add_ladder((lx * (r + 0.24), base_y, lz * (r + 0.24)), (lx, 0, lz), shell_h + 0.05, caged=True, rail_mat="safety_yellow")
        hr_pts = [(math.cos(math.radians(deg)) * (r - 0.08), top_y + 0.04, math.sin(math.radians(deg)) * (r - 0.08)) for deg in range(-108, 45, 25)]
        sb.add_handrail(hr_pts, height=1.02, mat="safety_yellow", kickplate=True, post_spacing=1.2)

    return sb


# ---------------------------------------------------------------------------
# 2. Water / Oil Tanks (Paired Tank Battery on Containment Berm)
# ---------------------------------------------------------------------------

def build_water_oil_tanks(
    oil_height_ft: float = 15.7,
    water_height_ft: float = 15.7,
    tank_diameter_ft: float = 11.7,
    include_berm: bool = True,
    include_catwalk: bool = True,
    include_stairway: bool = True,
    include_equalizer: bool = True,
) -> SceneBuilder:
    sb = SceneBuilder("Water_Oil_Tank_Battery", build_palette())
    pad_h = 0.14 if include_berm else 0.0
    r = max(1.15, (tank_diameter_ft * FT) * 0.5)
    oil_h = max(3.0, oil_height_ft * FT)
    wat_h = max(3.0, water_height_ft * FT)
    roof_h = max(0.30, r * 0.236)
    gap = 1.0
    oil_x = -(r + gap * 0.5)
    wat_x = r + gap * 0.5

    if include_berm:
        berm_h = 0.44
        bw = 2.0 * (wat_x + r + 1.52)
        bd = max(5.2, r * 2.0 + 1.64)
        wt = 0.28
        sb.set_node("Containment_Berm_Pad")
        sb.add_box((0, pad_h * 0.5, 0), (bw, pad_h, bd), "concrete")
        sb.add_box((0, berm_h * 0.5, bd * 0.5 - wt * 0.5), (bw, berm_h, wt), "concrete_dark")
        sb.add_box((0, berm_h * 0.5, -bd * 0.5 + wt * 0.5), (bw, berm_h, wt), "concrete_dark")
        sb.add_box((-bw * 0.5 + wt * 0.5, berm_h * 0.5, 0), (wt, berm_h, bd - 2 * wt), "concrete_dark")
        sb.add_box((bw * 0.5 - wt * 0.5, berm_h * 0.5, 0), (wt, berm_h, bd - 2 * wt), "concrete_dark")
        for sx in (-1, 1):
            for sz in (-1, 1):
                sb.add_cylinder((sx * (bw * 0.5 + 0.18), 0.0, sz * (bd * 0.5 + 0.18)), (sx * (bw * 0.5 + 0.18), 0.96, sz * (bd * 0.5 + 0.18)), 0.075, 0.075, "safety_yellow", segs=14)

    # Crude Oil Stock Tank (left)
    sb.set_node("Crude_Oil_Stock_Tank")
    oil_top = _add_api_tank(sb, oil_x, 0.0, pad_h, r, oil_h, roof_h, "tank_tan", "oil_band", 0.64)
    sb.add_manway((oil_x, pad_h + 0.60, r - 0.03), (0, 0, 1), radius=0.28, depth=0.18)
    _add_thief_hatch(sb, (oil_x + r * 0.31, _roof_y_at(oil_top, roof_h, r, r * 0.31, r * 0.33), r * 0.33))
    _add_pv_vent(sb, (oil_x - r * 0.38, _roof_y_at(oil_top, roof_h, r, -r * 0.38, -r * 0.35), -r * 0.35))
    ry_o = _roof_y_at(oil_top, roof_h, r, -r * 0.22, r * 0.38)
    sb.add_cylinder((oil_x - r * 0.22, ry_o - 0.05, r * 0.38), (oil_x - r * 0.22, ry_o + 0.34, r * 0.38), 0.09, 0.09, "stainless", segs=16)
    sb.add_box((oil_x - r * 0.22, ry_o + 0.38, r * 0.38), (0.22, 0.16, 0.18), "panel_gray")
    _add_gauge_board(sb, oil_x, 0.0, r, pad_h + 0.16, oil_h - 0.35, math.radians(122.0))

    # Produced Water Tank (right)
    sb.set_node("Produced_Water_Tank")
    wat_top = _add_api_tank(sb, wat_x, 0.0, pad_h, r, wat_h, roof_h, "tank_gray", "water_band", 0.64)
    sb.add_manway((wat_x, pad_h + 0.60, r - 0.03), (0, 0, 1), radius=0.28, depth=0.18)
    _add_thief_hatch(sb, (wat_x - r * 0.31, _roof_y_at(wat_top, roof_h, r, -r * 0.31, r * 0.33), r * 0.33))
    _add_pv_vent(sb, (wat_x + r * 0.38, _roof_y_at(wat_top, roof_h, r, r * 0.38, -r * 0.35), -r * 0.35))
    ry_w = _roof_y_at(wat_top, roof_h, r, r * 0.22, r * 0.38)
    sb.add_cylinder((wat_x + r * 0.22, ry_w - 0.05, r * 0.38), (wat_x + r * 0.22, ry_w + 0.34, r * 0.38), 0.09, 0.09, "stainless", segs=16)
    sb.add_box((wat_x + r * 0.22, ry_w + 0.38, r * 0.38), (0.22, 0.16, 0.18), "panel_gray")
    _add_gauge_board(sb, wat_x, 0.0, r, pad_h + 0.16, wat_h - 0.35, math.radians(58.0))

    max_top = max(oil_top, wat_top)

    if include_equalizer:
        sb.set_node("Gas_Equalizer_Manifold")
        eq_y = max_top + 0.92
        eq_z = -r * 0.20
        sb.add_pipe_sweep(
            [
                (oil_x, _roof_y_at(oil_top, roof_h, r, 0, eq_z) - 0.08, eq_z),
                (oil_x, eq_y, eq_z),
                (wat_x, eq_y, eq_z),
                (wat_x, _roof_y_at(wat_top, roof_h, r, 0, eq_z) - 0.08, eq_z),
            ],
            0.064, "gas_yellow", corner_r=0.18, segs=18,
        )
        sb.add_valve((oil_x + r * 0.48, eq_y, eq_z), (1, 0, 0), 0.064, stem_dir=(0, 1, 0), kind="ball")
        sb.add_valve((wat_x - r * 0.48, eq_y, eq_z), (1, 0, 0), 0.064, stem_dir=(0, 1, 0), kind="ball")
        drop_z = -(r + 0.27)
        sb.add_pipe_sweep(
            [(0.0, eq_y, eq_z), (0.0, eq_y, drop_z), (0.0, pad_h + 0.58, drop_z), (0.0, pad_h + 0.58, drop_z - 0.90)],
            0.062, "gas_yellow", corner_r=0.16, segs=18,
        )
        sb.add_cylinder((-0.14, eq_y, 0.5 * (eq_z + drop_z)), (0.14, eq_y, 0.5 * (eq_z + drop_z)), 0.11, 0.11, "valve_red", segs=18)
        sb.add_flange((0.0, pad_h + 0.58, drop_z - 0.90), (0, 0, -1), 0.062, "cast_iron", n_bolts=6, paired=False)

    if include_catwalk or include_stairway:
        sb.set_node("Catwalk_And_Stairway")
        cw_y = max_top + 0.14
        cw_z = r * 0.59
        cw_w = 0.88
        cw_x0, cw_x1 = oil_x - r * 0.65, wat_x + r * 0.87
        if include_catwalk:
            sb.add_box((0.5 * (cw_x0 + cw_x1), cw_y, cw_z), (cw_x1 - cw_x0, 0.05, cw_w), "galvanized")
            for sz in (-0.42, 0.42):
                sb.add_beam((cw_x0, cw_y - 0.06, cw_z + sz), (cw_x1, cw_y - 0.06, cw_z + sz), 0.06, 0.14, "dark_steel")
            for sx, st_top in (
                (oil_x - r * 0.58, oil_top),
                (oil_x + r * 0.52, oil_top),
                (wat_x - r * 0.52, wat_top),
                (wat_x + r * 0.58, wat_top),
            ):
                for sz in (-0.36, 0.36):
                    sb.add_beam((sx, st_top - 0.05, cw_z + sz), (sx, cw_y - 0.05, cw_z + sz), 0.05, 0.05, "dark_steel")
            sb.add_handrail([(cw_x0, cw_y + 0.02, cw_z + cw_w * 0.5), (cw_x1, cw_y + 0.02, cw_z + cw_w * 0.5)], height=1.02, mat="safety_yellow")
            sb.add_handrail([(cw_x1, cw_y + 0.02, cw_z - cw_w * 0.5), (cw_x0, cw_y + 0.02, cw_z - cw_w * 0.5), (cw_x0, cw_y + 0.02, cw_z + cw_w * 0.5)], height=1.02, mat="safety_yellow")
        if include_stairway:
            # Keep stairway slope natural regardless of tank height (16 ft vs 20 ft vs 25 ft!)
            run_total = max(3.2, cw_y * 0.72)
            sb.add_stairway(
                (cw_x1 + 0.02, cw_y, cw_z),
                (cw_x1 + run_total * 0.78, 0.0, cw_z + run_total * 0.63),
                width=0.84,
                mat_struct="dark_steel",
                mat_rail="safety_yellow",
            )
            for sz in (-0.38, 0.38):
                sb.add_beam((cw_x1 - 0.05, 0.0, cw_z + sz), (cw_x1 - 0.05, cw_y - 0.04, cw_z + sz), 0.075, 0.075, "dark_steel")

    sb.set_node("Bottom_Piping_Manifold")
    front_z = r + 0.50
    ox = oil_x + 0.62
    oy = pad_h + 0.42
    sb.add_pipe_sweep([(ox, oy, r - 0.15), (ox, oy, front_z), (ox - 1.55, oy, front_z)], 0.072, "oil_green", corner_r=0.18, segs=18)
    sb.add_flange((ox, oy, r + 0.06), (0, 0, 1), 0.072, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((ox, oy, r + 0.24), (0, 0, 1), 0.072, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange((ox - 1.55, oy, front_z), (-1, 0, 0), 0.072, "cast_iron", n_bolts=8, paired=False)
    sb.add_beam((ox - 0.85, pad_h, front_z), (ox - 0.85, oy - 0.07, front_z), 0.065, 0.065, "dark_steel")

    wx = wat_x - 0.62
    wy = pad_h + 0.42
    sb.add_pipe_sweep([(wx, wy, r - 0.15), (wx, wy, front_z), (wx + 1.55, wy, front_z)], 0.072, "water_blue", corner_r=0.18, segs=18)
    sb.add_flange((wx, wy, r + 0.06), (0, 0, 1), 0.072, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((wx, wy, r + 0.24), (0, 0, 1), 0.072, stem_dir=(0, 1, 0), kind="gate")
    sb.add_flange((wx + 1.55, wy, front_z), (1, 0, 0), 0.072, "cast_iron", n_bolts=8, paired=False)
    sb.add_beam((wx + 0.85, pad_h, front_z), (wx + 0.85, wy - 0.07, front_z), 0.065, 0.065, "dark_steel")

    return sb


# ---------------------------------------------------------------------------
# 3. Tester Vessel (Skid-Mounted 3-Phase Well Test Separator)
# ---------------------------------------------------------------------------

def build_tester_vessel(
    shell_length_ft: float = 10.2,
    vessel_diameter_ft: float = 3.8,
    include_orifice_run: bool = True,
    include_rtu: bool = True,
) -> SceneBuilder:
    sb = SceneBuilder("Well_Tester_Vessel_Skid", build_palette())
    vr = max(0.38, (vessel_diameter_ft * FT) * 0.5)
    vlen = max(2.0, shell_length_ft * FT)
    skid_l = vlen + 2.30
    skid_w = max(2.10, vr * 2.0 + 1.02)
    skid_h = 0.24
    deck_y = skid_h
    vcy = deck_y + 0.50 + vr
    vcx = -0.15

    sb.set_node("Structural_Skid_Base")
    for sz in (-skid_w * 0.44, skid_w * 0.44):
        sb.add_ibeam((-skid_l * 0.5, skid_h * 0.5, sz), (skid_l * 0.5, skid_h * 0.5, sz), skid_h, 0.18, 0.024, 0.028, "dark_steel")
    for sx in np.linspace(-skid_l * 0.46, skid_l * 0.46, 5):
        sb.add_ibeam((sx, skid_h * 0.5, -skid_w * 0.44), (sx, skid_h * 0.5, skid_w * 0.44), skid_h * 0.88, 0.14, 0.020, 0.022, "dark_steel")
    sb.add_box((0, deck_y + 0.015, 0), (skid_l * 0.96, 0.03, skid_w * 0.92), "galvanized")
    for sx in (-1, 1):
        for sz in (-1, 1):
            sb.add_lifting_lug((sx * (skid_l * 0.47), deck_y + 0.10, sz * (skid_w * 0.47)), (0, 0, sz), size=0.16)

    sb.set_node("Test_Separator_Shell")
    sb.add_pressure_vessel((vcx, vcy, 0.0), (1, 0, 0), vr, vlen, "vessel_teal", head_ratio=0.5, segs=44, weld_band_mat="cladding_alu")
    sb.add_saddle(vcx - vlen * 0.32, vcy, vr, deck_y + 0.02, width=0.26)
    sb.add_saddle(vcx + vlen * 0.32, vcy, vr, deck_y + 0.02, width=0.26)
    sb.add_manway((vcx + vlen * 0.5 + vr * 0.45, vcy - 0.04, 0.0), (1, 0, 0), radius=min(0.24, vr * 0.38), depth=0.16)
    for lx in (vcx - vlen * 0.28, vcx + vlen * 0.28):
        sb.add_lifting_lug((lx, vcy + vr + 0.07, 0.0), (0, 0, 1), size=0.14)
    sb.add_box((vcx - 0.15, vcy + 0.08, vr + 0.02), (0.36, 0.22, 0.018), "nameplate")

    sb.set_node("Well_Inlet_Manifold")
    in_x = vcx - vlen * 0.5 - 0.48
    sb.add_pipe_sweep(
        [(-skid_l * 0.5 + 0.05, deck_y + 0.48, 0.0), (in_x - 0.22, deck_y + 0.48, 0.0), (in_x - 0.22, vcy + 0.10, 0.0), (vcx - vlen * 0.5 - vr * 0.35, vcy + 0.10, 0.0)],
        0.068, "pipe_steel", corner_r=0.16, segs=18,
    )
    sb.add_flange((-skid_l * 0.5 + 0.05, deck_y + 0.48, 0.0), (1, 0, 0), 0.068, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((in_x - 0.22, deck_y + 0.88, 0.0), (0, 1, 0), 0.068, stem_dir=(0, 0, 1), kind="gate")
    sb.add_gauge((in_x - 0.04, vcy + 0.10 + 0.068 + 0.10, 0.0), (0, 0, 1), radius=0.065, stem_len=0.10)

    if include_orifice_run:
        sb.set_node("Gas_Orifice_Meter_Run")
        gy = vcy + vr + 0.56
        gx_r = vcx + vlen * 0.25
        gx_l = vcx - vlen * 0.44
        sb.add_pipe_sweep(
            [(gx_r, vcy + vr - 0.04, 0.0), (gx_r, gy, 0.0), (gx_l, gy, 0.0), (gx_l, gy, -0.68), (gx_l, deck_y + 0.46, -0.68), (gx_l, deck_y + 0.46, -skid_w * 0.48)],
            0.062, "gas_yellow", corner_r=0.15, segs=18,
        )
        mid_gx = 0.5 * (gx_r + gx_l)
        sb.add_flange((mid_gx, gy, 0.0), (1, 0, 0), 0.062, "cast_iron", flange_r=0.145, thickness=0.036, n_bolts=8, paired=True)
        sb.add_box((mid_gx, gy + 0.14, 0.0), (0.14, 0.14, 0.18), "dark_steel")
        sb.add_cylinder((mid_gx, gy + 0.21, 0.0), (mid_gx, gy + 0.35, 0.0), 0.016, 0.016, "stainless", segs=8)
        sb.add_cylinder((mid_gx, gy + 0.38, -0.06), (mid_gx, gy + 0.38, 0.06), 0.062, 0.062, "vessel_teal", segs=16)
        sb.add_valve((gx_l, deck_y + 1.05, -0.68), (0, 1, 0), 0.062, stem_dir=(0, 0, -1), kind="control")
        sb.add_flange((gx_l, deck_y + 0.46, -skid_w * 0.48), (0, 0, -1), 0.062, "cast_iron", n_bolts=6, paired=False)
        sb.add_prv_vertical((vcx - vlen * 0.31, vcy + vr - 0.02, 0.0), pipe_r=0.052, out_dir=(-0.6, 0, -0.8))

    if include_rtu:
        sb.set_node("Flow_Computer_RTU")
        px, pz = skid_l * 0.365, skid_w * 0.33
        sb.add_cylinder((px, deck_y + 0.02, pz), (px, 1.48, pz), 0.042, 0.042, "dark_steel", segs=12)
        sb.add_box((px, 1.66, pz), (0.48, 0.52, 0.28), "panel_gray")
        sb.add_box((px, 1.72, pz + 0.145), (0.28, 0.18, 0.012), "nameplate")
        sb.add_cylinder((px - 0.10, 1.54, pz + 0.145), (px - 0.10, 1.54, pz + 0.165), 0.020, 0.020, "led_green", segs=12)
        sb.add_cylinder((px + 0.04, 1.54, pz + 0.145), (px + 0.04, 1.54, pz + 0.165), 0.020, 0.020, "led_red", segs=12)
        sb.add_cylinder((px + 0.16, 1.92, pz), (px + 0.16, 2.52, pz), 0.012, 0.008, "stainless", segs=8)

    sb.set_node("Level_Bridles_Sight_Glasses")
    for bx, fluid, frac in ((vcx + vlen * 0.18, "fluid_oil", 0.58), (vcx - vlen * 0.14, "fluid_water", 0.42)):
        bz = vr + 0.20
        by0, by1 = vcy - vr * 0.58, vcy + vr * 0.58
        for by in (by0, by1):
            sb.add_cylinder((bx, by, vr - 0.08), (bx, by, bz), 0.026, 0.026, "pipe_steel", segs=12)
            sb.add_flange((bx, by, vr + 0.09), (0, 0, 1), 0.026, "cast_iron", n_bolts=4, paired=False)
        sb.add_cylinder((bx, by0 - 0.06, bz), (bx, by1 + 0.06, bz), 0.036, 0.036, "pipe_steel", segs=14)
        sb.add_sight_glass((bx, by0 + 0.04, bz + 0.048), (bx, by1 - 0.04, bz + 0.048), (0, 0, 1), level_frac=frac, fluid_mat=fluid, width=0.072)

    sb.set_node("Liquid_Metering_Runs")
    for bx, mat in ((vcx + vlen * 0.21, "oil_green"), (vcx - vlen * 0.17, "water_blue")):
        ly = deck_y + 0.42
        sb.add_pipe_sweep([(bx, vcy - vr + 0.04, 0.0), (bx, ly, 0.0), (bx, ly, skid_w * 0.48)], 0.052, mat, corner_r=0.14, segs=16)
        sb.add_valve((bx, ly, 0.36), (0, 0, 1), 0.052, stem_dir=(0, 1, 0), kind="control")
        sb.add_cylinder((bx, ly, 0.68), (bx, ly, 0.88), 0.082, 0.082, "stainless", segs=18)
        sb.add_box((bx, ly + 0.14, 0.78), (0.14, 0.10, 0.12), "panel_gray")
        sb.add_flange((bx, ly, skid_w * 0.48), (0, 0, 1), 0.052, "cast_iron", n_bolts=6, paired=False)

    return sb


# ---------------------------------------------------------------------------
# 4. 2-Phase Separator (Vertical Gas/Liquid Separator on Skirt & Skid)
# ---------------------------------------------------------------------------

def build_two_phase_separator(
    shell_height_ft: float = 10.6,
    vessel_diameter_ft: float = 4.5,
    include_ladder: bool = True,
) -> SceneBuilder:
    sb = SceneBuilder("Two_Phase_Vertical_Separator", build_palette())
    vr = max(0.42, (vessel_diameter_ft * FT) * 0.5)
    vlen = max(2.2, shell_height_ft * FT)
    skid_s = max(2.40, vr * 2.0 + 1.04)
    skid_h = 0.22
    deck_y = skid_h
    skirt_top = deck_y + 1.02
    seam_top = skirt_top + vlen

    sb.set_node("Skid_Base")
    for sz in (-skid_s * 0.44, skid_s * 0.44):
        sb.add_ibeam((-skid_s * 0.5, skid_h * 0.5, sz), (skid_s * 0.5, skid_h * 0.5, sz), skid_h, 0.18, 0.024, 0.026, "dark_steel")
    for sx in (-skid_s * 0.44, 0.0, skid_s * 0.44):
        sb.add_ibeam((sx, skid_h * 0.5, -skid_s * 0.44), (sx, skid_h * 0.5, skid_s * 0.44), skid_h * 0.88, 0.14, 0.020, 0.022, "dark_steel")
    sb.add_box((0, deck_y + 0.015, 0), (skid_s * 0.96, 0.03, skid_s * 0.96), "galvanized")
    for sx in (-1, 1):
        for sz in (-1, 1):
            sb.add_lifting_lug((sx * (skid_s * 0.46), deck_y + 0.10, sz * (skid_s * 0.46)), (sx, 0, sz), size=0.15)

    sb.set_node("Vessel_Skirt_And_Shell")
    sb.add_hollow_cylinder((0, deck_y + 0.02, 0), (0, skirt_top, 0), vr, max(0.2, vr - 0.045), "dark_steel", segs=40)
    sb.add_cylinder((0, deck_y + 0.02, 0), (0, deck_y + 0.07, 0), vr + 0.11, vr + 0.11, "cast_iron", segs=40)
    for i in range(12):
        a = 2.0 * math.pi * i / 12.0
        bx, bz = math.cos(a) * (vr + 0.065), math.sin(a) * (vr + 0.065)
        sb.add_cylinder((bx, deck_y + 0.06, bz), (bx, deck_y + 0.13, bz), 0.018, 0.018, "stainless", segs=6)

    vcy = 0.5 * (skirt_top + seam_top)
    sb.add_pressure_vessel((0, vcy, 0), (0, 1, 0), vr, vlen, "vessel_gray", head_ratio=0.5, segs=44, weld_band_mat="dark_steel")
    sb.add_cylinder((0, skirt_top + 0.28, 0), (0, skirt_top + 0.58, 0), vr + 0.009, vr + 0.009, "oil_band", segs=44, cap0=False, cap1=False)
    sb.add_box((0.0, skirt_top + vlen * 0.56, vr + 0.02), (0.38, 0.24, 0.018), "nameplate")

    sb.set_node("Inlet_Nozzle")
    in_y = skirt_top + vlen * 0.53
    in_x = -(vr + 0.37)
    sb.add_pipe_sweep([(-skid_s * 0.5 + 0.04, deck_y + 0.52, 0.0), (in_x, deck_y + 0.52, 0.0), (in_x, in_y, 0.0), (-(vr - 0.06), in_y, 0.0)], 0.082, "pipe_steel", corner_r=0.18, segs=20)
    sb.add_flange((-skid_s * 0.5 + 0.04, deck_y + 0.52, 0.0), (1, 0, 0), 0.082, "cast_iron", n_bolts=8, paired=False)
    sb.add_valve((in_x, deck_y + 1.46, 0.0), (0, 1, 0), 0.082, stem_dir=(0, 0, 1), kind="gate")
    sb.add_flange((-(vr + 0.14), in_y, 0.0), (1, 0, 0), 0.082, "cast_iron", n_bolts=8, paired=False)
    sb.add_gauge((-(vr + 0.22), in_y + 0.082 + 0.10, 0.0), (0, 0, 1), radius=0.072, stem_len=0.10)

    sb.set_node("Gas_Outlet_And_PRVs")
    top_crown = seam_top + vr * 0.5
    gas_z = -(vr + 0.28)
    sb.add_pipe_sweep([(0.0, top_crown - 0.04, 0.0), (0.0, top_crown + 0.52, 0.0), (0.0, top_crown + 0.52, gas_z), (0.0, deck_y + 0.52, gas_z), (0.0, deck_y + 0.52, -skid_s * 0.5 + 0.04)], 0.078, "gas_yellow", corner_r=0.18, segs=20)
    sb.add_flange((0.0, top_crown + 0.16, 0.0), (0, 1, 0), 0.078, "cast_iron", n_bolts=8, paired=True)
    sb.add_valve((0.0, 1.55, gas_z), (0, 1, 0), 0.078, stem_dir=(1, 0, 0), kind="control")
    sb.add_flange((0.0, deck_y + 0.52, -skid_s * 0.5 + 0.04), (0, 0, -1), 0.078, "cast_iron", n_bolts=8, paired=False)
    sb.add_prv_vertical((vr * 0.53, seam_top + vr * 0.42, 0.16), pipe_r=0.052, out_dir=(1, 0, 0.4))
    sb.add_prv_vertical((-vr * 0.53, seam_top + vr * 0.42, 0.16), pipe_r=0.052, out_dir=(-1, 0, 0.4))

    sb.set_node("Level_Bridle_And_Controls")
    bz = vr + 0.24
    by0, by1 = skirt_top + 0.24, skirt_top + 1.34
    for by in (by0, by1):
        sb.add_cylinder((0.0, by, vr - 0.08), (0.0, by, bz), 0.030, 0.030, "pipe_steel", segs=14)
        sb.add_flange((0.0, by, vr + 0.10), (0, 0, 1), 0.030, "cast_iron", n_bolts=4, paired=False)
    sb.add_cylinder((0.0, by0 - 0.08, bz), (0.0, by1 + 0.08, bz), 0.044, 0.044, "pipe_steel", segs=16)
    sb.add_sight_glass((0.0, by0 + 0.05, bz + 0.055), (0.0, by1 - 0.05, bz + 0.055), (0, 0, 1), level_frac=0.52, fluid_mat="fluid_oil", width=0.082)
    sb.add_box((0.20, 0.5 * (by0 + by1), bz), (0.20, 0.24, 0.16), "panel_gray")
    sb.add_gauge((0.20, 0.5 * (by0 + by1) + 0.22, bz + 0.04), (0, 0, 1), radius=0.058, stem_len=0.09)

    sb.set_node("Liquid_Dump_Line")
    dump_y = deck_y + 0.48
    sb.add_pipe_sweep([(0.0, skirt_top - 0.25, 0.0), (0.0, dump_y, 0.0), (skid_s * 0.5 - 0.04, dump_y, 0.0)], 0.068, "oil_green", corner_r=0.16, segs=18)
    sb.add_valve((vr + 0.18, dump_y, 0.0), (1, 0, 0), 0.068, stem_dir=(0, 1, 0), kind="control")
    sb.add_flange((skid_s * 0.5 - 0.04, dump_y, 0.0), (1, 0, 0), 0.068, "cast_iron", n_bolts=8, paired=False)

    sb.set_node("Manway_And_Ladder")
    sb.add_manway((vr - 0.04, skirt_top + 0.91, 0.0), (1, 0, 0), radius=min(0.24, vr * 0.35), depth=0.16)
    if include_ladder:
        lad_ang = math.radians(-42.0)
        lx, lz = math.cos(lad_ang), math.sin(lad_ang)
        sb.add_ladder((lx * (vr + 0.24), deck_y + 0.02, lz * (vr + 0.24)), (lx, 0, lz), seam_top - deck_y - 0.10, width=0.40, caged=True, rail_mat="safety_yellow")

    return sb


# ---------------------------------------------------------------------------
# 5. 3-Phase Separator (Horizontal Heater Treater)
# ---------------------------------------------------------------------------

def build_three_phase_heater_treater(
    shell_length_ft: float = 16.6,
    vessel_diameter_ft: float = 6.3,
    stack_height_ft: float = 17.5,
    include_platform: bool = True,
) -> SceneBuilder:
    sb = SceneBuilder("Three_Phase_Heater_Treater", build_palette())
    vr = max(0.65, (vessel_diameter_ft * FT) * 0.5)
    vlen = max(3.6, shell_length_ft * FT)
    skid_l = vlen + 2.35
    skid_w = max(2.40, vr * 2.0 + 0.63)
    skid_h = 0.28
    deck_y = skid_h
    vcy = deck_y + 0.58 + vr
    vcx = 0.15

    sb.set_node("Heavy_Skid_Base")
    for sz in (-skid_w * 0.44, skid_w * 0.44):
        sb.add_ibeam((-skid_l * 0.5, skid_h * 0.5, sz), (skid_l * 0.5, skid_h * 0.5, sz), skid_h, 0.22, 0.028, 0.032, "dark_steel")
    for sx in np.linspace(-skid_l * 0.46, skid_l * 0.46, 6):
        sb.add_ibeam((sx, skid_h * 0.5, -skid_w * 0.44), (sx, skid_h * 0.5, skid_w * 0.44), skid_h * 0.88, 0.16, 0.022, 0.024, "dark_steel")
    sb.add_box((0, deck_y + 0.018, 0), (skid_l * 0.96, 0.036, skid_w * 0.92), "galvanized")
    for sx in (-1, 1):
        for sz in (-1, 1):
            sb.add_lifting_lug((sx * (skid_l * 0.47), deck_y + 0.12, sz * (skid_w * 0.47)), (0, 0, sz), size=0.18)

    sb.set_node("Insulated_Treater_Shell")
    sb.add_pressure_vessel((vcx, vcy, 0.0), (1, 0, 0), vr, vlen, "vessel_charcoal", head_ratio=0.5, segs=48, weld_band_mat="cladding_alu")
    n_bands = max(4, int(round(vlen / 0.72)))
    for bx in np.linspace(vcx - vlen * 0.42, vcx + vlen * 0.42, n_bands):
        sb.add_cylinder((bx - 0.022, vcy, 0.0), (bx + 0.022, vcy, 0.0), vr + 0.012, vr + 0.012, "cladding_alu", segs=48, cap0=False, cap1=False)
    sb.add_saddle(vcx - vlen * 0.31, vcy, vr, deck_y + 0.03, width=0.38)
    sb.add_saddle(vcx + vlen * 0.31, vcy, vr, deck_y + 0.03, width=0.38)
    sb.add_manway((vcx + vlen * 0.5 + vr * 0.45, vcy + 0.05, 0.0), (1, 0, 0), radius=min(0.28, vr * 0.29), depth=0.20)
    sb.add_box((vcx - 0.55, vcy + 0.18, vr + 0.024), (0.44, 0.28, 0.020), "nameplate")

    sb.set_node("Firetube_Burner_Assembly")
    head_x = vcx - vlen * 0.5
    fire_y = vcy - vr * 0.35
    sb.add_cylinder((head_x - 0.34, fire_y, 0.0), (head_x - 0.56, fire_y, 0.0), 0.46, 0.46, "heat_black", segs=32)
    sb.add_flange((head_x - 0.56, fire_y, 0.0), (-1, 0, 0), 0.44, "cast_iron", flange_r=0.54, thickness=0.044, n_bolts=16, paired=False)
    sb.add_box((head_x - 0.84, fire_y, 0.0), (0.52, 0.62, 0.64), "heat_black")
    sb.add_cylinder((head_x - 1.12, fire_y - 0.04, 0.26), (head_x - 0.88, fire_y - 0.04, 0.26), 0.16, 0.16, "dark_steel", segs=20)
    fgx, fgz = head_x - 0.72, 0.78
    sb.add_cylinder((fgx, deck_y + 0.22, fgz), (fgx, deck_y + 1.02, fgz), 0.16, 0.16, "gas_yellow", segs=20)
    sb.add_ellipsoidal_head((fgx, deck_y + 1.02, fgz), (0, 1, 0), 0.16, 0.08, "gas_yellow", segs=20, rings=6)
    sb.add_ellipsoidal_head((fgx, deck_y + 0.22, fgz), (0, -1, 0), 0.16, 0.08, "gas_yellow", segs=20, rings=6)
    sb.add_beam((fgx, deck_y + 0.02, fgz), (fgx, deck_y + 0.22, fgz), 0.08, 0.08, "dark_steel")
    sb.add_pipe_sweep([(fgx, deck_y + 1.06, fgz), (fgx, fire_y - 0.08, fgz), (fgx - 0.18, fire_y - 0.08, 0.22), (head_x - 0.84, fire_y - 0.08, 0.22)], 0.032, "gas_yellow", corner_r=0.09, segs=14)
    sb.add_valve((fgx - 0.08, fire_y - 0.08, 0.56), (0, 0, -1), 0.032, stem_dir=(0, 1, 0), kind="ball")
    sb.add_gauge((fgx - 0.04, fire_y - 0.08 + 0.032 + 0.08, fgz - 0.14), (0, 0, 1), radius=0.055, stem_len=0.08)

    pcx, pcz = head_x - 0.68, -0.78
    sb.add_cylinder((pcx, deck_y + 0.02, pcz), (pcx, 1.50, pcz), 0.048, 0.048, "dark_steel", segs=12)
    sb.add_box((pcx, 1.72, pcz), (0.34, 0.56, 0.50), "panel_gray")
    sb.add_cylinder((pcx - 0.175, 1.82, pcz + 0.10), (pcx - 0.195, 1.82, pcz + 0.10), 0.022, 0.022, "led_green", segs=12)
    sb.add_cylinder((pcx - 0.175, 1.70, pcz + 0.10), (pcx - 0.195, 1.70, pcz + 0.10), 0.022, 0.022, "led_red", segs=12)

    sb.set_node("Flue_Exhaust_Stack")
    st_x = head_x + 0.22
    stack_top = max(vcy + vr + 1.4, stack_height_ft * FT)
    sb.add_box((st_x, vcy + vr + 0.08, 0.0), (0.58, 0.54, 0.56), "heat_tint")
    sb.add_cylinder((st_x, vcy + vr + 0.30, 0.0), (st_x, stack_top - 0.22, 0.0), 0.22, 0.20, "heat_black", segs=28)
    sb.add_cylinder((st_x, vcy + vr + 0.27, 0.0), (st_x, vcy + vr + 0.58, 0.0), 0.27, 0.27, "heat_tint", segs=28)
    for sz in (-0.36, 0.36):
        sb.add_beam((st_x + 0.42, vcy + vr - 0.05, sz), (st_x, vcy + vr + 1.07, sz * 0.45), 0.036, 0.036, "dark_steel")
    for a in (0, 2.09, 4.18):
        dx, dz = math.cos(a) * 0.18, math.sin(a) * 0.18
        sb.add_cylinder((st_x + dx, stack_top - 0.28, dz), (st_x + dx, stack_top, dz), 0.012, 0.012, "dark_steel", segs=6)
    sb.add_cylinder((st_x, stack_top - 0.04, 0.0), (st_x, stack_top + 0.18, 0.0), 0.33, 0.02, "heat_black", segs=28)

    sb.set_node("Gas_Dome_And_PRVs")
    gdx = vcx + vlen * 0.13
    gd_base = vcy + vr - 0.06
    gd_top = vcy + vr + 0.72
    sb.add_cylinder((gdx, gd_base, 0.0), (gdx, gd_top, 0.0), 0.32, 0.32, "vessel_charcoal", segs=28)
    sb.add_ellipsoidal_head((gdx, gd_top, 0.0), (0, 1, 0), 0.32, 0.15, "vessel_charcoal", segs=28, rings=8)
    sb.add_pipe_sweep([(gdx, gd_top + 0.12, 0.0), (gdx, gd_top + 0.48, 0.0), (gdx, gd_top + 0.48, -1.16), (gdx, deck_y + 0.56, -1.16), (gdx, deck_y + 0.56, -skid_w * 0.48)], 0.078, "gas_yellow", corner_r=0.18, segs=20)
    sb.add_valve((gdx, 1.56, -1.16), (0, 1, 0), 0.078, stem_dir=(1, 0, 0), kind="control")
    sb.add_flange((gdx, deck_y + 0.56, -skid_w * 0.48), (0, 0, -1), 0.078, "cast_iron", n_bolts=8, paired=False)
    sb.add_prv_vertical((vcx + vlen * 0.31, vcy + vr - 0.04, 0.0), pipe_r=0.058, out_dir=(0.4, 0, -0.9))
    sb.add_prv_vertical((vcx + vlen * 0.39, vcy + vr - 0.04, 0.0), pipe_r=0.058, out_dir=(0.4, 0, -0.9))

    sb.set_node("Emulsion_Feed_Inlet")
    fx = vcx - vlen * 0.11
    sb.add_pipe_sweep([(fx, deck_y + 0.56, -skid_w * 0.48), (fx, deck_y + 0.56, -1.18), (fx, vcy + 0.34, -1.18), (fx, vcy + 0.34, -(vr - 0.08))], 0.082, "pipe_steel", corner_r=0.18, segs=20)
    sb.add_valve((fx, 1.48, -1.18), (0, 1, 0), 0.082, stem_dir=(1, 0, 0), kind="gate")
    sb.add_flange((fx, deck_y + 0.56, -skid_w * 0.48), (0, 0, -1), 0.082, "cast_iron", n_bolts=8, paired=False)

    sb.set_node("Dual_Interface_Level_Bridles")
    for bx, by_mid, fluid, frac in (
        (vcx + vlen * 0.12, vcy - 0.24, "fluid_water", 0.46),
        (vcx + vlen * 0.36, vcy + 0.10, "fluid_oil", 0.62),
    ):
        bz = vr + 0.24
        by0, by1 = by_mid - 0.38, by_mid + 0.38
        for by in (by0, by1):
            sb.add_cylinder((bx, by, vr - 0.10), (bx, by, bz), 0.028, 0.028, "pipe_steel", segs=12)
            sb.add_flange((bx, by, vr + 0.08), (0, 0, 1), 0.028, "cast_iron", n_bolts=4, paired=False)
        sb.add_cylinder((bx, by0 - 0.06, bz), (bx, by1 + 0.06, bz), 0.040, 0.040, "pipe_steel", segs=16)
        sb.add_sight_glass((bx, by0 + 0.05, bz + 0.052), (bx, by1 - 0.05, bz + 0.052), (0, 0, 1), level_frac=frac, fluid_mat=fluid, width=0.078)
        sb.add_box((bx + 0.18, by_mid, bz), (0.18, 0.22, 0.14), "panel_gray")

    sb.set_node("Water_And_Oil_Dump_Lines")
    for bx, mat in ((vcx + vlen * 0.07, "water_blue"), (vcx + vlen * 0.34, "oil_green")):
        ly = deck_y + 0.46
        sb.add_pipe_sweep([(bx, vcy - vr + 0.06, 0.0), (bx, ly, 0.0), (bx, ly, skid_w * 0.48)], 0.064, mat, corner_r=0.16, segs=18)
        sb.add_valve((bx, ly, 0.56), (0, 0, 1), 0.064, stem_dir=(0, 1, 0), kind="control")
        sb.add_flange((bx, ly, skid_w * 0.48), (0, 0, 1), 0.064, "cast_iron", n_bolts=8, paired=False)

    if include_platform:
        sb.set_node("Access_Ladder_And_Platform")
        sb.add_ladder((vcx + 0.18, deck_y + 0.02, -(vr + 0.24)), (0, 0, -1), vcy + vr - deck_y - 0.10, width=0.42, caged=False, rail_mat="safety_yellow")
        pw_y = vcy + vr + 0.06
        pw_z = -0.68
        pw_x0, pw_x1 = vcx - 0.06, vcx + vlen * 0.47
        sb.add_box((0.5 * (pw_x0 + pw_x1), pw_y, pw_z), (pw_x1 - pw_x0, 0.04, 0.72), "galvanized")
        for sx in (pw_x0 + 0.04, 0.5 * (pw_x0 + pw_x1), pw_x1 - 0.04):
            sb.add_beam((sx, deck_y + 0.02, pw_z - 0.30), (sx, pw_y - 0.02, pw_z - 0.30), 0.06, 0.06, "dark_steel")
            sb.add_beam((sx, pw_y - 0.05, -0.35), (sx, pw_y - 0.05, pw_z - 0.30), 0.05, 0.08, "dark_steel")
        sb.add_handrail([(pw_x0, pw_y + 0.02, pw_z - 0.34), (pw_x1, pw_y + 0.02, pw_z - 0.34), (pw_x1, pw_y + 0.02, pw_z + 0.34)], height=0.98, mat="safety_yellow", kickplate=True)

    return sb


# ---------------------------------------------------------------------------
# Dispatcher & Convenience Helpers (for Blender UI and Streamlit + Three.js)
# ---------------------------------------------------------------------------

BUILDERS = {
    "gun_barrel": build_gun_barrel,
    "water_oil_tanks": build_water_oil_tanks,
    "tester_vessel": build_tester_vessel,
    "two_phase_separator": build_two_phase_separator,
    "three_phase_heater_treater": build_three_phase_heater_treater,
}


def build_vessel(vessel_type: str, **params: Any) -> SceneBuilder:
    if vessel_type not in BUILDERS:
        raise ValueError(f"Unknown vessel_type {vessel_type!r}. Choose from {list(BUILDERS)}")
    return BUILDERS[vessel_type](**params)


def generate_glb_bytes(vessel_type: str, **params: Any) -> bytes:
    """Return raw .glb binary bytes in memory (ideal for Streamlit + Three.js)."""
    sb = build_vessel(vessel_type, **params)
    with tempfile.NamedTemporaryFile(suffix=".glb") as tmp:
        p = Path(tmp.name)
        sb.export_glb(p)
        return p.read_bytes()


def main() -> None:
    manifest = []
    for slug in BUILDERS:
        sb = build_vessel(slug)
        glb_path = OUT_DIR / f"{slug}.glb"
        gltf_path = OUT_DIR / f"{slug}.gltf"
        sb.export_glb(glb_path)
        sb.export_gltf(gltf_path)
        st = sb.stats()
        entry = {
            "name": slug,
            "glb": glb_path.name,
            "glb_kb": round(glb_path.stat().st_size / 1024, 1),
            "gltf": gltf_path.name,
            "gltf_kb": round(gltf_path.stat().st_size / 1024, 1),
            **st,
        }
        manifest.append(entry)
        print(f"Built {slug:28s} | {st['nodes']:2d} nodes | {st['triangles']:6d} tris | {entry['glb_kb']:6.1f} KB .glb | {entry['gltf_kb']:6.1f} KB .gltf")

    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
