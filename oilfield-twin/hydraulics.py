"""Transparent oilfield piping hydraulics, stress, and separator sizing checks.

Pure Python module (stdlib only — no Streamlit, DB, or network imports).
Designed for screening, education, and facility digital twin propagation.

Units convention (US oilfield units in/out; SI conversions documented):
    - Flow: oil & water in bbl/d, gas in Mcf/d (1,000 scf/d)
    - Pressure: psig (converted internally to psia)
    - Temperature: °F (converted internally to °R / K)
    - Pipe dimensions: NPS & ID & wall thickness in inches (in.), length in ft
    - Velocity: ft/s
    - Density: lb/ft³ (converted to kg/m³ for wall shear Pa)
    - Stress: psi (Barlow / ASME B31.3 screening)
    - Wall shear stress: Pa (1 psi = 6894.757 Pa)
    - Sand loading: lb per 1,000 bbl liquid

Disclaimer:
    Simplified homogeneous no-slip multiphase screening correlations (Swamee-Jain
    Darcy friction, API RP 14E erosional velocity, Barlow / B31.3 hoop stress,
    Souders-Brown gas capacity). NOT a substitute for OLGA/PIPESIM, formal
    ASME B31.3/VIII stress analysis, or certified engineering sign-off.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

ATM_PSI = 14.696
LB_FT3_TO_KG_M3 = 16.018463
FT_TO_M = 0.3048
PA_PER_PSI = 6894.75729
BBL_TO_FT3 = 5.614583
SEC_PER_DAY = 86400.0
G_FT_S2 = 32.174
WATER_LB_FT3_FRESH = 62.37
R_GAS_PSIA_FT3_LBMOL_R = 10.7316
MW_AIR = 28.9647
STANDARD_P_PSIA = 14.696
STANDARD_T_R = 519.67  # 60 °F

# ASME B36.10 / B36.19 screening lookup: nps_in -> (od_in, {schedule: wall_thk_in})
PIPE_SCHEDULE_DATA: Dict[float, Tuple[float, Dict[str, float]]] = {
    1.0:  (1.315, {"STD": 0.133, "SCH 40": 0.133, "XS": 0.179, "SCH 80": 0.179, "SCH 160": 0.250, "XXS": 0.358}),
    1.5:  (1.900, {"STD": 0.145, "SCH 40": 0.145, "XS": 0.200, "SCH 80": 0.200, "SCH 160": 0.281, "XXS": 0.400}),
    2.0:  (2.375, {"STD": 0.154, "SCH 40": 0.154, "XS": 0.218, "SCH 80": 0.218, "SCH 160": 0.344, "XXS": 0.436}),
    3.0:  (3.500, {"STD": 0.216, "SCH 40": 0.216, "XS": 0.300, "SCH 80": 0.300, "SCH 160": 0.438, "XXS": 0.600}),
    4.0:  (4.500, {"STD": 0.237, "SCH 40": 0.237, "XS": 0.337, "SCH 80": 0.337, "SCH 160": 0.531, "XXS": 0.674}),
    6.0:  (6.625, {"STD": 0.280, "SCH 40": 0.280, "XS": 0.432, "SCH 80": 0.432, "SCH 160": 0.719, "XXS": 0.864}),
    8.0:  (8.625, {"STD": 0.322, "SCH 40": 0.322, "XS": 0.500, "SCH 80": 0.500, "SCH 160": 0.906, "XXS": 0.875}),
    10.0: (10.750, {"STD": 0.365, "SCH 40": 0.365, "XS": 0.500, "SCH 80": 0.594, "SCH 160": 1.125, "XXS": 1.000}),
    12.0: (12.750, {"STD": 0.375, "SCH 40": 0.406, "XS": 0.500, "SCH 80": 0.688, "SCH 160": 1.312, "XXS": 1.000}),
    16.0: (16.000, {"STD": 0.375, "SCH 40": 0.500, "XS": 0.500, "SCH 80": 0.844, "SCH 160": 1.594, "XXS": 1.000}),
    20.0: (20.000, {"STD": 0.375, "SCH 40": 0.594, "XS": 0.500, "SCH 80": 1.031, "SCH 160": 1.969, "XXS": 1.000}),
    24.0: (24.000, {"STD": 0.375, "SCH 40": 0.688, "XS": 0.500, "SCH 80": 1.219, "SCH 160": 2.344, "XXS": 1.000}),
}

PIPE_NPS_OPTIONS: List[float] = list(PIPE_SCHEDULE_DATA.keys())
PIPE_SCHEDULES: List[str] = ["STD", "SCH 40", "XS", "SCH 80", "SCH 160", "XXS", "Custom"]

# Screening allowable tensile stress (psi) at ambient-to-200 °F (ASME B31.3 / VIII approx)
MATERIAL_ALLOWABLE_PSI: Dict[str, float] = {
    "Carbon Steel": 20_000.0,
    "316L SS": 20_000.0,
    "Duplex 2205": 30_000.0,
    "Super Duplex 2507": 34_000.0,
    "Inconel 625": 30_000.0,
    "FRP": 3_000.0,
}

# Screening default pipe roughness (in.)
MATERIAL_ROUGHNESS_IN: Dict[str, float] = {
    "Carbon Steel": 0.0018,
    "316L SS": 0.0006,
    "Duplex 2205": 0.0006,
    "Super Duplex 2507": 0.0006,
    "Inconel 625": 0.0006,
    "FRP": 0.0002,
}

# Recommended liquid residence time targets (min) for screening
RESIDENCE_TIME_BANDS_MIN: Dict[str, Tuple[float, float]] = {
    "2-Phase Separator": (1.5, 6.0),
    "Test Separator": (3.0, 12.0),
    "Bulk Separator": (3.0, 12.0),
    "3-Phase Separator": (4.0, 15.0),
    "Gun Barrel": (15.0, 60.0),
}


@dataclass(frozen=True)
class PipeGeometry:
    """Resolved pipe dimensions and wall thickness."""

    nps_in: float
    schedule: str
    od_in: float
    id_in: float
    nominal_thk_in: float
    current_thk_in: float
    min_thk_in: float
    b313_min_thk_in: float
    roughness_in: float
    area_ft2: float


@dataclass(frozen=True)
class MixtureProperties:
    """Bulk fluid and homogeneous mixture properties at operating P & T."""

    oil_bpd: float
    water_bpd: float
    gas_mcfd: float
    liquid_bpd: float
    water_cut_pct: float
    gor_scf_bbl: Optional[float]
    oil_sg: float
    water_sg: float
    gas_sg: float
    z_factor: float
    q_liq_ft3s: float
    q_gas_actual_ft3s: float
    q_total_ft3s: float
    lambda_liquid: float
    rho_liq_lbft3: float
    rho_gas_lbft3: float
    rho_mix_lbft3: float
    mu_liq_cp: float
    mu_gas_cp: float
    mu_mix_cp: float


@dataclass(frozen=True)
class PipePathMetrics:
    """Length, elevation gain, and bend/elbow detection from 3D waypoints."""

    length_ft: float
    elevation_gain_ft: float
    elbow_count: int
    elbow_k_total: float
    elbow_indices: List[int] = field(default_factory=list)
    bend_angles_deg: List[float] = field(default_factory=list)


@dataclass(frozen=True)
class PipeHydraulicsResult:
    """Full transparent screening hydraulics & pipe stress breakdown."""

    geom: PipeGeometry
    mix: MixtureProperties
    path: PipePathMetrics
    is_shut_in: bool
    v_sl_fps: float
    v_sg_fps: float
    v_mix_fps: float
    flow_regime: str
    reynolds_num: float
    friction_factor: float
    dp_friction_psi: float
    dp_fittings_psi: float
    dp_elevation_psi: float
    dp_total_psi: float
    p_in_psig: float
    p_out_psig: float
    dp_exceeds_inlet: bool
    erosional_c_factor: float
    v_erosional_fps: float
    erosion_ratio: float
    wall_shear_pa: float
    wall_shear_psi: float
    hoop_stress_psi: float
    axial_stress_psi: float
    von_mises_stress_psi: float
    allowable_stress_psi: float
    stress_utilization_pct: float
    elbow_velocity_mult: float
    elbow_shear_mult: float
    warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class SeparatorSizingResult:
    """Screening liquid residence-time & gas Souders-Brown capacity check."""

    equipment_type: str
    liquid_hold_vol_bbl: float
    liquid_rate_bpd: float
    residence_time_min: Optional[float]
    target_min_res_min: float
    target_max_res_min: float
    actual_gas_velocity_fps: float
    souders_brown_vmax_fps: float
    gas_capacity_pct: float
    sand_lb_day: float
    status: str  # "OK", "Watch", "Overloaded"
    notes: List[str] = field(default_factory=list)


def oil_sg_from_api(api_gravity: float) -> float:
    """Convert crude oil °API gravity to specific gravity (water = 1.0)."""
    safe_api = max(5.0, min(80.0, api_gravity))
    return 141.5 / (131.5 + safe_api)


def estimate_z_factor(pressure_psia: float, temp_f: float, gas_sg: float) -> float:
    """Lightweight gas compressibility screening estimate (Papay-lite clamped)."""
    p = max(14.7, pressure_psia)
    t_r = max(460.0, temp_f + 459.67)
    sg = max(0.55, min(1.5, gas_sg))
    # Standing pseudocritical approximation for sweet natural gas
    p_pc = 677.0 + 15.0 * sg - 37.5 * sg * sg
    t_pc = 168.0 + 325.0 * sg - 12.5 * sg * sg
    p_pr = p / max(100.0, p_pc)
    t_pr = max(1.05, t_r / max(100.0, t_pc))
    z = 1.0 - (3.52 * p_pr) / (10.0 ** (0.9813 * t_pr)) + (0.274 * p_pr * p_pr) / (10.0 ** (0.8157 * t_pr))
    return max(0.55, min(1.05, z))


def resolve_b313_min_thk_in(
    od_in: float,
    design_pressure_psig: float,
    material: str,
    joint_eff: float = 0.85,
    corrosion_floor_in: float = 0.050,
) -> float:
    """ASME B31.3 thin-wall pressure-design minimum thickness screening (in.).

    t_m = P * OD / (2 * (S * E + P * Y)) + c_floor, Y = 0.4
    """
    p = max(0.0, design_pressure_psig)
    s_allow = MATERIAL_ALLOWABLE_PSI.get(material, 20_000.0)
    y = 0.4
    t_p = (p * od_in) / max(1.0, 2.0 * (s_allow * joint_eff + p * y))
    return round(max(0.080, t_p + corrosion_floor_in), 4)


def lookup_pipe_dims(nps_in: float, schedule: str) -> Tuple[float, float]:
    """Return (od_in, wall_thk_in) from ASME B36.10 screening table."""
    # Snap to nearest standard NPS if custom value is between keys
    nearest_nps = min(PIPE_SCHEDULE_DATA.keys(), key=lambda k: abs(k - max(1.0, nps_in)))
    od_in, sched_map = PIPE_SCHEDULE_DATA[nearest_nps]
    sched_key = schedule.strip().upper()
    if sched_key == "CUSTOM":
        wall = sched_map["SCH 40"]
    else:
        wall = sched_map.get(sched_key, sched_map["SCH 40"])
    return od_in, wall


def resolve_pipe_geometry(
    nps_in: float = 4.0,
    schedule: str = "SCH 40",
    id_override_in: float = 0.0,
    nominal_thk_override_in: float = 0.0,
    current_thk_override_in: float = 0.0,
    min_thk_override_in: float = 0.0,
    material: str = "Carbon Steel",
    roughness_override_in: float = 0.0,
    design_pressure_psig: float = 200.0,
) -> PipeGeometry:
    """Resolve consistent pipe geometry, wall thickness, roughness, and flow area."""
    od_in, tbl_wall = lookup_pipe_dims(nps_in, schedule)
    nom_thk = nominal_thk_override_in if nominal_thk_override_in > 0.0 else tbl_wall
    if id_override_in > 0.0:
        id_in = id_override_in
        if nominal_thk_override_in <= 0.0 and od_in > id_in:
            nom_thk = (od_in - id_in) / 2.0
    else:
        id_in = max(0.5, od_in - 2.0 * nom_thk)

    curr_thk = current_thk_override_in if current_thk_override_in > 0.0 else nom_thk
    b313_min = resolve_b313_min_thk_in(od_in, design_pressure_psig, material)
    min_thk = min_thk_override_in if min_thk_override_in > 0.0 else b313_min
    rough = roughness_override_in if roughness_override_in > 0.0 else MATERIAL_ROUGHNESS_IN.get(material, 0.0018)
    id_ft = id_in / 12.0
    area_ft2 = math.pi * (id_ft * id_ft) / 4.0

    return PipeGeometry(
        nps_in=round(float(nps_in), 2),
        schedule=schedule,
        od_in=round(od_in, 3),
        id_in=round(id_in, 3),
        nominal_thk_in=round(nom_thk, 4),
        current_thk_in=round(curr_thk, 4),
        min_thk_in=round(min_thk, 4),
        b313_min_thk_in=round(b313_min, 4),
        roughness_in=round(rough, 5),
        area_ft2=area_ft2,
    )


def compute_mixture_properties(
    oil_bpd: float,
    water_bpd: float,
    gas_mcfd: float,
    pressure_psig: float,
    temp_f: float,
    api_gravity: float = 35.0,
    gas_sg: float = 0.70,
    water_sg: float = 1.07,
) -> MixtureProperties:
    """Compute homogeneous no-slip multiphase mixture properties at (P, T)."""
    o = max(0.0, oil_bpd)
    w = max(0.0, water_bpd)
    g = max(0.0, gas_mcfd)
    liq = o + w
    wc = (w / liq * 100.0) if liq > 1e-9 else 0.0
    gor = (g * 1000.0 / o) if o > 1e-9 else None

    p_abs = max(1.0, pressure_psig + ATM_PSI)
    t_r = max(460.0, temp_f + 459.67)
    o_sg = oil_sg_from_api(api_gravity)
    w_sg = max(0.95, min(1.30, water_sg))
    g_sg = max(0.55, min(1.50, gas_sg))
    z = estimate_z_factor(p_abs, temp_f, g_sg)

    q_liq_ft3s = (liq * BBL_TO_FT3) / SEC_PER_DAY
    # Actual gas volumetric rate from standard Mcf/d via real-gas law
    q_std_ft3s = (g * 1000.0) / SEC_PER_DAY
    q_gas_actual_ft3s = q_std_ft3s * (STANDARD_P_PSIA / p_abs) * (t_r / STANDARD_T_R) * z
    q_tot_ft3s = q_liq_ft3s + q_gas_actual_ft3s
    lam_l = (q_liq_ft3s / q_tot_ft3s) if q_tot_ft3s > 1e-12 else 0.0

    rho_oil = o_sg * WATER_LB_FT3_FRESH
    rho_wat = w_sg * WATER_LB_FT3_FRESH
    rho_liq = ((o * rho_oil + w * rho_wat) / liq) if liq > 1e-9 else rho_wat
    rho_gas = (p_abs * g_sg * MW_AIR) / (z * R_GAS_PSIA_FT3_LBMOL_R * t_r)
    rho_mix = lam_l * rho_liq + (1.0 - lam_l) * rho_gas

    # Simple screening viscosities (cP) with gentle emulsion peak near 35-55% WC
    mu_oil_base = max(0.5, min(40.0, 2.5 * math.exp(-0.015 * (temp_f - 100.0)) * (35.0 / max(12.0, api_gravity)) ** 2.2))
    mu_wat = max(0.25, min(1.2, 0.72 * math.exp(-0.011 * (temp_f - 100.0))))
    emul_bump = 1.0 + 0.8 * math.exp(-0.5 * ((wc - 45.0) / 14.0) ** 2) if (o > 0 and w > 0) else 1.0
    mu_liq = ((o * mu_oil_base + w * mu_wat) / liq * emul_bump) if liq > 1e-9 else mu_wat
    mu_gas = max(0.008, min(0.035, 0.011 + 0.000018 * (temp_f - 60.0) + 0.000004 * p_abs))
    mu_mix = max(0.008, lam_l * mu_liq + (1.0 - lam_l) * mu_gas)

    return MixtureProperties(
        oil_bpd=round(o, 2),
        water_bpd=round(w, 2),
        gas_mcfd=round(g, 2),
        liquid_bpd=round(liq, 2),
        water_cut_pct=round(wc, 2),
        gor_scf_bbl=round(gor, 1) if gor is not None else None,
        oil_sg=round(o_sg, 4),
        water_sg=round(w_sg, 4),
        gas_sg=round(g_sg, 4),
        z_factor=round(z, 3),
        q_liq_ft3s=q_liq_ft3s,
        q_gas_actual_ft3s=q_gas_actual_ft3s,
        q_total_ft3s=q_tot_ft3s,
        lambda_liquid=round(lam_l, 4),
        rho_liq_lbft3=round(rho_liq, 3),
        rho_gas_lbft3=round(rho_gas, 4),
        rho_mix_lbft3=round(rho_mix, 3),
        mu_liq_cp=round(mu_liq, 3),
        mu_gas_cp=round(mu_gas, 4),
        mu_mix_cp=round(mu_mix, 4),
    )


def compute_pipe_path_metrics(
    points_ft: Sequence[Sequence[float]],
    length_override_ft: float = 0.0,
    elbow_count_override: int = -1,
    min_bend_deg: float = 25.0,
) -> PipePathMetrics:
    """Calculate total length, elevation gain, and auto-detected elbows from 3D points."""
    cleaned: List[Tuple[float, float, float]] = []
    for pt in points_ft:
        if len(pt) >= 3:
            cleaned.append((float(pt[0]), float(pt[1]), float(pt[2])))
        elif len(pt) == 2:
            cleaned.append((float(pt[0]), float(pt[1]), 0.0))

    if len(cleaned) < 2:
        length = max(1.0, length_override_ft) if length_override_ft > 0.0 else 20.0
        elbows = max(0, elbow_count_override) if elbow_count_override >= 0 else 0
        return PipePathMetrics(
            length_ft=round(length, 2),
            elevation_gain_ft=0.0,
            elbow_count=elbows,
            elbow_k_total=round(elbows * 0.9, 3),
            elbow_indices=[],
            bend_angles_deg=[],
        )

    total_len = 0.0
    for i in range(len(cleaned) - 1):
        ax, ay, az = cleaned[i]
        bx, by, bz = cleaned[i + 1]
        total_len += math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)

    elev_gain = cleaned[-1][2] - cleaned[0][2]

    elbow_indices: List[int] = []
    bend_angles: List[float] = []
    k_auto = 0.0
    for i in range(1, len(cleaned) - 1):
        ax, ay, az = cleaned[i - 1]
        bx, by, bz = cleaned[i]
        cx, cy, cz = cleaned[i + 1]
        v1 = (bx - ax, by - ay, bz - az)
        v2 = (cx - bx, cy - by, cz - bz)
        m1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2 + v1[2] ** 2)
        m2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2 + v2[2] ** 2)
        if m1 < 1e-4 or m2 < 1e-4:
            continue
        cos_ang = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (m1 * m2)))
        angle_deg = math.degrees(math.acos(cos_ang))
        if angle_deg >= min_bend_deg:
            elbow_indices.append(i)
            bend_angles.append(round(angle_deg, 1))
            # Standard threaded/welded fitting loss coefficient scaled smoothly to 90° elbow (K=0.9)
            k_auto += 0.9 * min(1.25, angle_deg / 90.0)

    if elbow_count_override >= 0:
        elbow_count = int(elbow_count_override)
        k_total = k_auto if (elbow_count == len(elbow_indices) and k_auto > 0) else elbow_count * 0.9
    else:
        elbow_count = len(elbow_indices)
        k_total = k_auto

    final_len = length_override_ft if length_override_ft > 0.0 else max(1.0, total_len)
    return PipePathMetrics(
        length_ft=round(final_len, 2),
        elevation_gain_ft=round(elev_gain, 2),
        elbow_count=elbow_count,
        elbow_k_total=round(k_total, 3),
        elbow_indices=elbow_indices,
        bend_angles_deg=bend_angles,
    )


def swamee_jain_friction_factor(reynolds_num: float, roughness_in: float, id_in: float) -> float:
    """Darcy friction factor via laminar 64/Re or Swamee-Jain explicit Colebrook."""
    re = max(0.0, reynolds_num)
    if re <= 1e-6:
        return 0.0
    if re < 2100.0:
        return 64.0 / re
    rel_rough = max(0.0, roughness_in) / max(0.25, id_in)
    denom = math.log10((rel_rough / 3.7) + (5.74 / (re ** 0.9)))
    f = 0.25 / max(1e-6, denom * denom)
    return max(0.008, min(0.15, f))


def _classify_flow_regime(v_sl: float, v_sg: float, oil_bpd: float, water_bpd: float, gas_mcfd: float) -> str:
    has_liq = (oil_bpd + water_bpd) > 0.1
    has_gas = gas_mcfd > 0.1
    if not has_liq and not has_gas:
        return "Stagnant / Shut-In"
    if has_liq and not has_gas:
        return "Liquid-Only"
    if has_gas and not has_liq:
        return "Gas-Only"
    # Screening superficial-velocity map (horizontal/gathering rules of thumb)
    if v_sg >= 20.0:
        return "Annular / Mist"
    if v_sl >= 4.0 and v_sg < 6.0:
        return "Bubble / Dispersed"
    if v_sg >= 2.0 and v_sl >= 0.4:
        return "Slug / Intermittent"
    return "Stratified / Wavy"


def evaluate_pipe_hydraulics(
    oil_bpd: float,
    water_bpd: float,
    gas_mcfd: float,
    p_in_psig: float,
    temp_f: float,
    points_ft: Sequence[Sequence[float]],
    nps_in: float = 4.0,
    schedule: str = "SCH 40",
    material: str = "Carbon Steel",
    api_gravity: float = 35.0,
    gas_sg: float = 0.70,
    water_sg: float = 1.07,
    sand_lb_per_1000bbl: float = 0.0,
    valve_open: bool = True,
    id_override_in: float = 0.0,
    nominal_thk_override_in: float = 0.0,
    current_thk_override_in: float = 0.0,
    min_thk_override_in: float = 0.0,
    roughness_override_in: float = 0.0,
    length_override_ft: float = 0.0,
    elbow_count_override: int = -1,
    intermittent_service: bool = False,
) -> PipeHydraulicsResult:
    """Compute pipe hydraulics, ΔP, API RP 14E erosion ratio, shear, and Barlow stress."""
    geom = resolve_pipe_geometry(
        nps_in=nps_in,
        schedule=schedule,
        id_override_in=id_override_in,
        nominal_thk_override_in=nominal_thk_override_in,
        current_thk_override_in=current_thk_override_in,
        min_thk_override_in=min_thk_override_in,
        material=material,
        roughness_override_in=roughness_override_in,
        design_pressure_psig=p_in_psig,
    )
    path = compute_pipe_path_metrics(
        points_ft=points_ft,
        length_override_ft=length_override_ft,
        elbow_count_override=elbow_count_override,
    )

    eff_oil = oil_bpd if valve_open else 0.0
    eff_wat = water_bpd if valve_open else 0.0
    eff_gas = gas_mcfd if valve_open else 0.0
    is_shut_in = (not valve_open) or (eff_oil + eff_wat + eff_gas <= 1e-6)

    mix = compute_mixture_properties(
        oil_bpd=eff_oil,
        water_bpd=eff_wat,
        gas_mcfd=eff_gas,
        pressure_psig=p_in_psig,
        temp_f=temp_f,
        api_gravity=api_gravity,
        gas_sg=gas_sg,
        water_sg=water_sg,
    )

    area = max(1e-6, geom.area_ft2)
    v_sl = mix.q_liq_ft3s / area
    v_sg = mix.q_gas_actual_ft3s / area
    v_mix = v_sl + v_sg
    regime = _classify_flow_regime(v_sl, v_sg, eff_oil, eff_wat, eff_gas)

    # Reynolds number: Re = 1488 * rho(lb/ft3) * V(ft/s) * D(ft) / mu(cP)
    d_ft = geom.id_in / 12.0
    if is_shut_in or mix.rho_mix_lbft3 <= 1e-6:
        re_num = 0.0
        f_darcy = 0.0
        dp_fric = 0.0
        dp_fit = 0.0
        dp_elev = 0.0
        wall_shear_pa = 0.0
    else:
        re_num = (1488.16 * mix.rho_mix_lbft3 * v_mix * d_ft) / max(1e-4, mix.mu_mix_cp)
        f_darcy = swamee_jain_friction_factor(re_num, geom.roughness_in, geom.id_in)
        dyn_head_psi = (mix.rho_mix_lbft3 * v_mix * v_mix) / (2.0 * G_FT_S2 * 144.0)
        dp_fric = f_darcy * (path.length_ft / max(0.05, d_ft)) * dyn_head_psi
        # Add minor valve loss (open gate/ball valve K=0.2) + detected bends
        k_total = path.elbow_k_total + 0.2
        dp_fit = k_total * dyn_head_psi
        dp_elev = (mix.rho_mix_lbft3 * path.elevation_gain_ft) / 144.0
        # Wall shear stress in SI Pa: tau_w = f * rho_kg_m3 * V_m_s^2 / 8
        rho_si = mix.rho_mix_lbft3 * LB_FT3_TO_KG_M3
        v_si = v_mix * FT_TO_M
        wall_shear_pa = (f_darcy * rho_si * v_si * v_si) / 8.0

    dp_total = dp_fric + dp_fit + dp_elev
    raw_p_out = p_in_psig - dp_total
    dp_exceeds = (not is_shut_in) and (raw_p_out < 0.0)
    p_out = max(0.0, raw_p_out)

    # API RP 14E erosional velocity: V_e = C / sqrt(rho_m) [ft/s, rho in lb/ft3]
    c_factor = 125.0 if intermittent_service else 100.0
    if sand_lb_per_1000bbl >= 10.0:
        c_factor = min(c_factor, 85.0)
    elif sand_lb_per_1000bbl >= 2.0:
        c_factor = min(c_factor, 95.0)
    rho_for_ve = max(0.15, mix.rho_mix_lbft3 if mix.rho_mix_lbft3 > 0 else mix.rho_liq_lbft3)
    v_erosional = c_factor / math.sqrt(rho_for_ve)
    erosion_ratio = (v_mix / v_erosional) if (not is_shut_in and v_erosional > 0) else 0.0

    # Barlow thin-wall pipe stress using actual current wall thickness & inlet pressure
    p_stress = max(0.0, p_in_psig)
    t_curr = max(0.05, geom.current_thk_in)
    sigma_h = (p_stress * geom.od_in) / (2.0 * t_curr)
    sigma_a = (p_stress * geom.od_in) / (4.0 * t_curr)
    sigma_vm = math.sqrt(max(0.0, sigma_h * sigma_h - sigma_h * sigma_a + sigma_a * sigma_a))
    s_allow = MATERIAL_ALLOWABLE_PSI.get(material, 20_000.0)
    stress_util_pct = (sigma_vm / s_allow * 100.0) if s_allow > 0 else 0.0

    # Local bend / elbow intensification screening factors
    if path.elbow_count > 0 and not is_shut_in and v_mix > 1.5:
        sand_boost = min(0.55, sand_lb_per_1000bbl / 40.0)
        elbow_vel_mult = round(min(1.80, 1.18 + 0.15 * min(2.0, erosion_ratio) + sand_boost * 0.4), 3)
        elbow_shear_mult = round(min(2.60, 1.35 + 0.55 * min(1.5, erosion_ratio) + sand_boost), 3)
    else:
        elbow_vel_mult = 1.0
        elbow_shear_mult = 1.0

    warnings: List[str] = []
    if dp_exceeds:
        warnings.append(
            f"Calculated ΔP ({dp_total:.1f} psi) exceeds inlet pressure ({p_in_psig:.1f} psig) — "
            f"line may be undersized (NPS {geom.nps_in:g}\")."
        )
    if erosion_ratio >= 1.0:
        warnings.append(
            f"Velocity ({v_mix:.1f} ft/s) exceeds API RP 14E erosional limit ({v_erosional:.1f} ft/s, C={c_factor:.0f})."
        )
    elif erosion_ratio >= 0.8:
        warnings.append(
            f"Velocity ({v_mix:.1f} ft/s) is at {erosion_ratio * 100:.0f}% of API RP 14E erosional limit."
        )
    if stress_util_pct >= 90.0:
        warnings.append(
            f"Pipe von Mises stress ({sigma_vm:,.0f} psi) is at {stress_util_pct:.0f}% of screening allowable ({s_allow:,.0f} psi)."
        )
    if geom.current_thk_in <= geom.min_thk_in:
        warnings.append(
            f"Pipe current thickness ({geom.current_thk_in:.3f} in.) is at or below t_min ({geom.min_thk_in:.3f} in.)."
        )

    return PipeHydraulicsResult(
        geom=geom,
        mix=mix,
        path=path,
        is_shut_in=is_shut_in,
        v_sl_fps=round(v_sl, 2),
        v_sg_fps=round(v_sg, 2),
        v_mix_fps=round(v_mix, 2),
        flow_regime=regime,
        reynolds_num=round(re_num, 0),
        friction_factor=round(f_darcy, 5),
        dp_friction_psi=round(dp_fric, 2),
        dp_fittings_psi=round(dp_fit, 2),
        dp_elevation_psi=round(dp_elev, 2),
        dp_total_psi=round(dp_total, 2),
        p_in_psig=round(p_in_psig, 2),
        p_out_psig=round(p_out, 2),
        dp_exceeds_inlet=dp_exceeds,
        erosional_c_factor=c_factor,
        v_erosional_fps=round(v_erosional, 2),
        erosion_ratio=round(erosion_ratio, 3),
        wall_shear_pa=round(wall_shear_pa, 2),
        wall_shear_psi=round(wall_shear_pa / PA_PER_PSI, 5),
        hoop_stress_psi=round(sigma_h, 1),
        axial_stress_psi=round(sigma_a, 1),
        von_mises_stress_psi=round(sigma_vm, 1),
        allowable_stress_psi=round(s_allow, 1),
        stress_utilization_pct=round(stress_util_pct, 1),
        elbow_velocity_mult=elbow_vel_mult,
        elbow_shear_mult=elbow_shear_mult,
        warnings=warnings,
    )


def evaluate_separator_sizing(
    equipment_type: str,
    diameter_ft: float,
    length_ft: float,
    orientation: str,
    oil_bpd: float,
    water_bpd: float,
    gas_mcfd: float,
    pressure_psig: float,
    temp_f: float,
    api_gravity: float = 35.0,
    gas_sg: float = 0.70,
    water_sg: float = 1.07,
    sand_lb_per_1000bbl: float = 0.0,
    design_residence_min: float = 0.0,
) -> Optional[SeparatorSizingResult]:
    """Screening check for separator/gun barrel residence time & gas carryover."""
    if equipment_type not in RESIDENCE_TIME_BANDS_MIN:
        return None

    diam = max(1.0, diameter_ft)
    length = max(2.0, length_ft)
    orient = (orientation or "horizontal").lower()
    vol_ft3 = math.pi * (diam / 2.0) ** 2 * length

    if equipment_type == "Gun Barrel":
        liq_frac = 0.75
        gas_frac = 0.25
        k_sb = 0.15
    elif orient == "vertical" or equipment_type == "2-Phase Separator":
        liq_frac = 0.42
        gas_frac = 0.58 if orient == "vertical" else 0.48
        k_sb = 0.22 if orient == "vertical" else 0.35
    else:
        liq_frac = 0.50
        gas_frac = 0.50
        k_sb = 0.35

    hold_ft3 = vol_ft3 * liq_frac
    hold_bbl = hold_ft3 / BBL_TO_FT3
    mix = compute_mixture_properties(
        oil_bpd=oil_bpd,
        water_bpd=water_bpd,
        gas_mcfd=gas_mcfd,
        pressure_psig=pressure_psig,
        temp_f=temp_f,
        api_gravity=api_gravity,
        gas_sg=gas_sg,
        water_sg=water_sg,
    )

    if mix.liquid_bpd > 1e-6:
        res_min = (hold_bbl / mix.liquid_bpd) * 1440.0
    else:
        res_min = None

    target_min, target_max = RESIDENCE_TIME_BANDS_MIN[equipment_type]
    if design_residence_min > 0.0:
        target_min = design_residence_min
        target_max = max(target_max, design_residence_min * 3.0)

    # Effective gas cross-sectional area (horizontal: cross-section * gas fraction; vertical: full area)
    if orient == "vertical" or equipment_type == "Gun Barrel":
        gas_area_ft2 = math.pi * (diam / 2.0) ** 2
    else:
        gas_area_ft2 = math.pi * (diam / 2.0) ** 2 * gas_frac

    v_gas_act = mix.q_gas_actual_ft3s / max(0.1, gas_area_ft2)
    rho_diff = max(0.5, mix.rho_liq_lbft3 - mix.rho_gas_lbft3)
    v_sb_max = k_sb * math.sqrt(rho_diff / max(0.05, mix.rho_gas_lbft3))
    gas_cap_pct = (v_gas_act / max(0.05, v_sb_max)) * 100.0 if mix.gas_mcfd > 0 else 0.0

    sand_lb_day = (mix.liquid_bpd / 1000.0) * max(0.0, sand_lb_per_1000bbl)

    notes: List[str] = []
    status = "OK"

    if res_min is not None:
        if res_min < target_min * 0.70:
            status = "Overloaded"
            notes.append(
                f"Liquid residence time ({res_min:.1f} min) is well below {target_min:.1f} min screening target — high carryover/emulsion risk."
            )
        elif res_min < target_min:
            if status == "OK":
                status = "Watch"
            notes.append(
                f"Liquid residence time ({res_min:.1f} min) is slightly below {target_min:.1f} min target."
            )
        elif res_min > target_max * 2.0 and equipment_type != "Gun Barrel":
            notes.append(
                f"Long residence time ({res_min:.1f} min) — watch for solids settling & under-deposit corrosion."
            )

    if gas_cap_pct >= 100.0:
        status = "Overloaded"
        notes.append(
            f"Gas velocity ({v_gas_act:.2f} ft/s) exceeds Souders-Brown limit ({v_sb_max:.2f} ft/s, {gas_cap_pct:.0f}%) — liquid carryover likely."
        )
    elif gas_cap_pct >= 80.0:
        if status == "OK":
            status = "Watch"
        notes.append(
            f"Gas velocity at {gas_cap_pct:.0f}% of Souders-Brown screening limit ({v_gas_act:.2f} / {v_sb_max:.2f} ft/s)."
        )

    if sand_lb_day >= 15.0:
        if status == "OK":
            status = "Watch"
        notes.append(
            f"Elevated sand throughput ({sand_lb_day:.1f} lb/d) — verify sand jetting & inlet diverter wear."
        )

    if not notes:
        notes.append("Within liquid residence-time and gas-capacity screening envelope.")

    return SeparatorSizingResult(
        equipment_type=equipment_type,
        liquid_hold_vol_bbl=round(hold_bbl, 1),
        liquid_rate_bpd=round(mix.liquid_bpd, 1),
        residence_time_min=round(res_min, 2) if res_min is not None else None,
        target_min_res_min=target_min,
        target_max_res_min=target_max,
        actual_gas_velocity_fps=round(v_gas_act, 2),
        souders_brown_vmax_fps=round(v_sb_max, 2),
        gas_capacity_pct=round(gas_cap_pct, 1),
        sand_lb_day=round(sand_lb_day, 2),
        status=status,
        notes=notes,
    )
