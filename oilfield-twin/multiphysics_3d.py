"""Analytical multiphysics contours & live water/oil cut views using Plotly 3D.

Pure Python + Plotly (no Streamlit or database imports). Supports all 7
oilfield equipment families stored in `db_config.py`:
    - Well
    - Storage Tank
    - Gun Barrel
    - Test Separator
    - Bulk Separator
    - 2-Phase Separator
    - 3-Phase Separator

Two main builders:
    1. `build_water_oil_cut_figure(...)`
       Translucent equipment shell with live produced-water / crude-oil phase
       layers scaled by bulk `water_cut_pct` and highlighted primary corrosion zone.
    2. `build_multiphysics_figure(...)`
       Structured `go.Mesh3d` surface with per-vertex `intensity` arrays,
       Turbo/Jet colorbar, crisp FEA-style wireframe grid lines, and analytical
       spatial fields:
           - Thin-wall / Barlow hoop, axial & von Mises stress (psi) with SCFs
           - Local corrosion rate (mpy) anchored to `physics.calculate_corrosion`
           - Wall temperature gradient (°F)
           - Remaining thickness / margin to `t_min` (in.) with simulated UT pits

Screening disclaimer:
    Analytical contours are transparent screening visualizations — NOT formal
    FEA, ASME Section VIII Div 2, or API 579 fitness-for-service assessments.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import plotly.graph_objects as go

import physics

STATUS_COLORS: Dict[str, str] = {
    "Retire / Below t_min": "#8B0000",
    "Critical": "#D64545",
    "Watch": "#E09F3E",
    "Healthy": "#2A9D8F",
}

CONTOUR_FIELDS: List[str] = [
    "Barlow / Thin-Wall Stress (psi)",
    "Local Corrosion Rate (mpy)",
    "Wall Temperature Gradient (°F)",
    "Remaining Margin to t_min (in.)",
]

COLORSCALES: List[str] = ["Turbo", "Jet", "Plasma", "Viridis"]

STRESS_COMPONENTS: List[str] = ["von Mises", "Hoop", "Axial"]

# Screening allowable stress approximations (psi) for visual alert comparison
APPROX_ALLOWABLE_PSI: Dict[str, float] = {
    "Carbon Steel": 20_000.0,
    "316L SS": 20_000.0,
    "Duplex 2205": 30_000.0,
    "Super Duplex 2507": 34_000.0,
    "Inconel 625": 30_000.0,
    "FRP": 3_000.0,
}


# ---------------------------------------------------------------------------
# Structured grid mesh accumulator (keeps wireframe lines crisp & fast)
# ---------------------------------------------------------------------------

class _ContourMesh:
    """Accumulates vertices, triangles, per-vertex intensities, and wireframe lines."""

    def __init__(self) -> None:
        self.x: List[float] = []
        self.y: List[float] = []
        self.z: List[float] = []
        self.i: List[int] = []
        self.j: List[int] = []
        self.k: List[int] = []
        self.val: List[float] = []
        self.wire_x: List[Optional[float]] = []
        self.wire_y: List[Optional[float]] = []
        self.wire_z: List[Optional[float]] = []

    def add_vertex(self, x: float, y: float, z: float, v: float) -> int:
        idx = len(self.x)
        self.x.append(x)
        self.y.append(y)
        self.z.append(z)
        self.val.append(v)
        return idx

    def add_tri(self, a: int, b: int, c: int) -> None:
        self.i.append(a)
        self.j.append(b)
        self.k.append(c)

    def add_quad(self, a: int, b: int, c: int, d: int) -> None:
        self.add_tri(a, b, c)
        self.add_tri(a, c, d)

    def add_wire_polyline(self, pts: Sequence[Tuple[float, float, float]]) -> None:
        for px, py, pz in pts:
            self.wire_x.append(px)
            self.wire_y.append(py)
            self.wire_z.append(pz)
        self.wire_x.append(None)
        self.wire_y.append(None)
        self.wire_z.append(None)

    def add_structured_grid(
        self,
        grid_pts: List[List[Tuple[float, float, float, float]]],
        wrap_v: bool = True,
        wire_step_u: int = 4,
        wire_step_v: int = 4,
    ) -> None:
        """Insert a 2D (nu × nv) surface patch of (x, y, z, value) vertices."""
        nu = len(grid_pts)
        nv = len(grid_pts[0]) if nu else 0
        if nu < 2 or nv < 2:
            return
        idx_grid: List[List[int]] = []
        for iu in range(nu):
            row: List[int] = []
            for iv in range(nv):
                px, py, pz, pv = grid_pts[iu][iv]
                row.append(self.add_vertex(px, py, pz, pv))
            idx_grid.append(row)

        v_limit = nv if wrap_v else nv - 1
        for iu in range(nu - 1):
            for iv in range(v_limit):
                ivn = (iv + 1) % nv
                self.add_quad(
                    idx_grid[iu][iv],
                    idx_grid[iu][ivn],
                    idx_grid[iu + 1][ivn],
                    idx_grid[iu + 1][iv],
                )

        # Circumferential / cross wireframe lines
        for iu in range(0, nu, max(1, wire_step_u)):
            pts = [(grid_pts[iu][iv][0], grid_pts[iu][iv][1], grid_pts[iu][iv][2]) for iv in range(nv)]
            if wrap_v:
                pts.append(pts[0])
            self.add_wire_polyline(pts)
        if (nu - 1) % max(1, wire_step_u) != 0:
            pts = [(grid_pts[-1][iv][0], grid_pts[-1][iv][1], grid_pts[-1][iv][2]) for iv in range(nv)]
            if wrap_v:
                pts.append(pts[0])
            self.add_wire_polyline(pts)

        # Longitudinal / axial wireframe lines
        for iv in range(0, nv, max(1, wire_step_v)):
            pts = [(grid_pts[iu][iv][0], grid_pts[iu][iv][1], grid_pts[iu][iv][2]) for iu in range(nu)]
            self.add_wire_polyline(pts)


def _deterministic_pits(asset_tag: str, count: int = 7) -> List[Tuple[float, float, float, float]]:
    """Generate stable pseudo-random simulated UT pitting spots from asset tag.

    Returns list of (u_norm in [0.1, 0.9], theta_rad, width, depth_frac_of_ca).
    """
    pits: List[Tuple[float, float, float, float]] = []
    for idx in range(count):
        h = hashlib.sha256(f"{asset_tag}:pit:{idx}".encode("utf-8")).digest()
        u_pos = 0.08 + (h[0] / 255.0) * 0.84
        # Bias slightly toward lower hemisphere (around -pi/2 or pi) for realism
        theta = (h[1] / 255.0) * 2.0 * math.pi
        width = 0.08 + (h[2] / 255.0) * 0.14
        depth_frac = 0.18 + (h[3] / 255.0) * 0.55
        pits.append((u_pos, theta, width, depth_frac))
    return pits


def _ang_dist(a: float, b: float) -> float:
    d = abs((a - b + math.pi) % (2.0 * math.pi) - math.pi)
    return d


def _gauss(d: float, sigma: float) -> float:
    return math.exp(-0.5 * (d / max(1e-6, sigma)) ** 2)


# ---------------------------------------------------------------------------
# Analytical Multiphysics Field Evaluators
# ---------------------------------------------------------------------------

def _eval_base_stress_psi(
    pressure_psig: float,
    diam_ft: float,
    t_curr_in: float,
    stress_component: str,
) -> float:
    """Thin-wall / Barlow baseline stress (psi) using P (psig), D (in.), t (in.)."""
    p = max(0.0, pressure_psig)
    d_in = max(1.0, diam_ft * 12.0)
    t_in = max(0.05, t_curr_in)
    sigma_h = (p * d_in) / (2.0 * t_in)
    sigma_a = (p * d_in) / (4.0 * t_in)
    if stress_component == "Hoop":
        return sigma_h
    if stress_component == "Axial":
        return sigma_a
    # von Mises equivalent for thin-wall biaxial state
    return math.sqrt(max(0.0, sigma_h * sigma_h - sigma_h * sigma_a + sigma_a * sigma_a))


def _evaluate_point_field(
    field_name: str,
    eq_type: str,
    orientation: str,
    u_norm: float,       # 0..1 along vessel axis (left->right or bottom->top)
    z_frac: float,       # 0..1 local elevation from vessel bottom to top
    clock_rad: float,    # 0 = +side, pi/2 = top (12 o'clock), -pi/2 = bottom (6 o'clock)
    is_head_seam: bool,
    hotspots: Sequence[Tuple[float, float, float, float]],  # (u0, theta0, sigma, amp)
    pits: Sequence[Tuple[float, float, float, float]],
    cond: physics.FluidConditions,
    corr: physics.CorrosionResult,
    asset: Dict[str, Any],
    stress_component: str,
) -> float:
    """Evaluate exact analytical field value at one normalized surface point."""
    wc_frac = min(1.0, max(0.0, cond.water_cut_pct / 100.0))
    diam_ft = max(1.0, float(asset.get("diameter_ft", 6.0) or 6.0))
    length_ft = max(2.0, float(asset.get("length_ft", 16.0) or 16.0))
    t_curr = max(0.05, float(asset.get("current_thk_in", 0.45) or 0.45))
    t_min = max(0.01, float(asset.get("min_thk_in", 0.25) or 0.25))

    # Liquid fill & oil–water interface elevation fraction
    liq_top_frac = 0.72 if eq_type == "Gun Barrel" else (0.68 if eq_type == "Storage Tank" else 0.56)
    if eq_type == "Storage Tank" and cond.water_cut_pct < 15.0:
        water_top_frac = max(0.08, liq_top_frac * max(wc_frac, 0.08))
    elif eq_type in {"Well", "Flare", "Water Disposal (SWD)"}:
        water_top_frac = 0.52
        liq_top_frac = 0.78
    else:
        water_top_frac = max(0.06, liq_top_frac * wc_frac) if (wc_frac > 0.0 or eq_type == "3-Phase Separator") else 0.0

    # --- 1. Barlow / Thin-Wall Stress (psi) -------------------------------
    if field_name == CONTOUR_FIELDS[0]:
        # Include hydrostatic fluid head for atmospheric tanks & gun barrels
        sg_mix = 1.07 * wc_frac + 0.85 * (1.0 - wc_frac)
        head_psi = 0.0
        if eq_type in {"Storage Tank", "Gun Barrel"} or orientation == "vertical":
            col_ft = max(0.0, (liq_top_frac - z_frac) * length_ft)
            head_psi = 0.433 * sg_mix * col_ft
        elif cond.pressure_psig < 5.0:
            col_ft = max(0.0, (liq_top_frac - z_frac) * diam_ft)
            head_psi = 0.433 * sg_mix * col_ft

        base_psi = _eval_base_stress_psi(cond.pressure_psig + head_psi, diam_ft, t_curr, stress_component)

        # Analytical stress-concentration factor (SCF)
        scf = 1.0
        # Head-to-shell tangent seam discontinuity (knuckle bending)
        if eq_type not in {"Storage Tank", "Gun Barrel", "Well"}:
            seam_prox = max(_gauss(u_norm - 0.0, 0.045), _gauss(u_norm - 1.0, 0.045))
            scf += 0.35 * seam_prox
            if is_head_seam:
                scf += 0.12
        else:
            # Tank floor-to-shell chime corner bending peak
            if eq_type in {"Storage Tank", "Gun Barrel"}:
                scf += 0.55 * _gauss(z_frac - 0.0, 0.06)

        # Nozzle, inlet, gas outlet, & water-boot junctions
        for u0, th0, sig, amp in hotspots:
            du = u_norm - u0
            dth = _ang_dist(clock_rad, th0) / math.pi
            d = math.hypot(du, dth * 1.15)
            scf += (amp - 1.0) * _gauss(d, sig)

        return base_psi * scf

    # --- 2. Local Corrosion Rate (mpy) ------------------------------------
    if field_name == CONTOUR_FIELDS[1]:
        base_cr = max(0.02, corr.modeled_cr_mpy)
        mult = 0.72

        # 6 o'clock / bottom brine contact
        if orientation == "horizontal" and eq_type != "Well":
            bottom_prox = _gauss(_ang_dist(clock_rad, -math.pi / 2.0), 0.72)
            top_prox = _gauss(_ang_dist(clock_rad, math.pi / 2.0), 0.65)
            iface_prox = _gauss(z_frac - water_top_frac, 0.09)
            mult += 0.72 * bottom_prox * (0.45 + 0.55 * wc_frac)
            if eq_type == "3-Phase Separator":
                mult += 0.55 * _gauss(u_norm - 0.72, 0.12) * bottom_prox
                mult += 0.42 * iface_prox
            elif eq_type == "2-Phase Separator":
                mult += 0.62 * top_prox  # wet-gas 12 o'clock condensation
            else:
                # Test / Bulk separator: inlet impingement + sand edge
                mult += 0.75 * _gauss(u_norm - 0.16, 0.12) * (0.5 + 0.5 * bottom_prox)
                mult += 0.35 * top_prox
        elif eq_type in {"Storage Tank", "Gun Barrel"}:
            floor_prox = _gauss(z_frac - 0.0, 0.10)
            iface_prox = _gauss(z_frac - water_top_frac, 0.075)
            vapor_prox = _gauss(z_frac - 0.96, 0.10)
            mult += 0.85 * floor_prox
            mult += (0.68 if eq_type == "Gun Barrel" else 0.38) * iface_prox
            mult += (0.35 if cond.h2s_ppm > 20 else 0.18) * vapor_prox
        elif eq_type in {"Well", "Flare", "Water Disposal (SWD)"}:
            # Choke / wing impingement hotspot
            mult += 0.95 * _gauss(u_norm - 0.68, 0.11)
            mult += 0.35 * _gauss(z_frac - 0.28, 0.18)
        else:
            # Vertical separator
            sump_prox = _gauss(z_frac - 0.08, 0.16)
            top_prox = _gauss(z_frac - 0.94, 0.12)
            mult += 0.65 * sump_prox + 0.48 * top_prox

        # Subtle nozzle turbulence bump
        for u0, th0, sig, amp in hotspots:
            du = u_norm - u0
            dth = _ang_dist(clock_rad, th0) / math.pi
            d = math.hypot(du, dth * 1.15)
            mult += 0.22 * (amp - 1.0) * _gauss(d, sig * 1.15)

        return base_cr * mult

    # --- 3. Wall Temperature Gradient (°F) --------------------------------
    if field_name == CONTOUR_FIELDS[2]:
        t_proc = cond.temp_f
        t_amb = 74.0
        # Vapor space cools toward ambient; liquid section holds process temp
        liq_blend = 1.0 / (1.0 + math.exp((z_frac - liq_top_frac) * 14.0))
        t_vapor = t_amb + 0.42 * (t_proc - t_amb)
        temp = t_vapor + liq_blend * (t_proc - t_vapor)

        # Slight heat-loss drop at exposed tank roofs / upper separator shells
        temp -= max(0.0, (z_frac - 0.80)) * 0.18 * max(0.0, t_proc - t_amb)

        # Burner / firetube local warming on 3-phase separator (treater)
        if eq_type == "3-Phase Separator":
            temp += 22.0 * _gauss(u_norm - 0.16, 0.14) * _gauss(z_frac - 0.30, 0.22)
        elif eq_type in {"Well", "Flare", "Water Disposal (SWD)"}:
            temp = t_proc - 10.0 * max(0.0, z_frac - 0.5)
        return temp

    # --- 4. Remaining Thickness Margin to t_min (in.) ---------------------
    ca_rem = t_curr - t_min
    # Base local wall thinning correlates with local corrosion profile over 2.5 yr screening horizon
    local_cr = _evaluate_point_field(
        CONTOUR_FIELDS[1], eq_type, orientation, u_norm, z_frac, clock_rad,
        is_head_seam, hotspots, pits, cond, corr, asset, stress_component,
    )
    nominal_cr = max(0.05, corr.modeled_cr_mpy)
    extra_wear_in = max(0.0, (local_cr - nominal_cr) / 1000.0) * 2.5
    margin = ca_rem - extra_wear_in

    # Simulated local UT grid pitting spots (seeded deterministically by asset tag)
    pit_scale = max(0.015, abs(ca_rem) * 0.85)
    for pu, pth, pwidth, pdepth in pits:
        du = u_norm - pu
        dth = _ang_dist(clock_rad, pth) / math.pi
        d = math.hypot(du, dth * 1.15)
        margin -= pit_scale * pdepth * _gauss(d, pwidth * 0.55)

    return margin


def _asset_hotspots(eq_type: str, orientation: str) -> List[Tuple[float, float, float, float]]:
    """Normalized (u_pos, clock_rad, sigma, peak_SCF) for nozzles, boots & impingement."""
    if eq_type == "3-Phase Separator":
        return [
            (0.18, math.pi / 2.0, 0.085, 2.25),   # inlet / flue nozzle
            (0.72, -math.pi / 2.0, 0.115, 2.35),  # water boot junction
            (0.82, math.pi / 2.0, 0.080, 2.05),   # gas outlet nozzle
            (0.22, -math.pi / 2.0, 0.095, 1.45),  # left saddle support
            (0.78, -math.pi / 2.0, 0.095, 1.45),  # right saddle support
        ]
    if eq_type in {"Test Separator", "Bulk Separator"} and orientation == "horizontal":
        return [
            (0.16, math.pi / 2.0, 0.090, 2.30),   # inlet nozzle
            (0.82, math.pi / 2.0, 0.085, 2.05),   # gas outlet
            (0.52, -math.pi / 2.0, 0.090, 2.00),  # liquid dump nozzle
            (0.20, -math.pi / 2.0, 0.090, 1.40),  # saddle
            (0.80, -math.pi / 2.0, 0.090, 1.40),  # saddle
        ]
    if eq_type == "Gun Barrel":
        return [
            (0.10, 0.25, 0.11, 2.20),             # U-tube water leg exit nozzle
            (0.90, math.pi / 2.0, 0.10, 1.75),    # skim-oil pipelet band
            (0.16, math.pi, 0.10, 1.95),          # emulsion inlet manway
        ]
    if eq_type == "Storage Tank":
        return [
            (0.10, 0.0, 0.10, 2.15),              # outlet nozzle / chime
            (0.14, math.pi / 2.0, 0.09, 1.80),    # cleanout manway
        ]
    if eq_type == "Well":
        return [
            (0.68, 0.0, 0.11, 2.45),              # choke / wing tee cross
            (0.38, math.pi / 2.0, 0.10, 1.90),    # master valve flange
        ]
    # Vertical 2-phase / vertical bulk separator
    return [
        (0.52, math.pi, 0.10, 2.25),              # side inlet nozzle
        (0.96, 0.0, 0.10, 2.10),                  # top gas outlet nozzle
        (0.08, 0.0, 0.10, 1.95),                  # bottom liquid dump
    ]


# ---------------------------------------------------------------------------
# Parametric Surface Builders (emit structured grids with evaluated intensity)
# ---------------------------------------------------------------------------

def _build_vessel_contour_mesh(
    asset: Dict[str, Any],
    cond: physics.FluidConditions,
    corr: physics.CorrosionResult,
    field_name: str,
    stress_component: str,
) -> Tuple[_ContourMesh, Dict[str, Any]]:
    eq_type = str(asset.get("equipment_type", "Bulk Separator"))
    diam = max(1.5, float(asset.get("diameter_ft", 6.0) or 6.0))
    length = max(4.0, float(asset.get("length_ft", 16.0) or 16.0))
    orientation = str(asset.get("orientation", "horizontal") or "horizontal").lower()
    r = diam / 2.0

    hotspots = _asset_hotspots(eq_type, orientation)
    pits = _deterministic_pits(str(asset.get("tag", "ASSET")), count=8)
    cm = _ContourMesh()

    def eval_pt(u_norm: float, z_frac: float, clock_rad: float, is_head_seam: bool = False) -> float:
        return _evaluate_point_field(
            field_name, eq_type, orientation, u_norm, z_frac, clock_rad,
            is_head_seam, hotspots, pits, cond, corr, asset, stress_component,
        )

    if eq_type in {"Storage Tank", "Gun Barrel"}:
        # Vertical cylindrical shell + conical roof + external water leg stub on gun barrel
        nu_shell, nv = 28, 44
        shell_grid = []
        for iu in range(nu_shell):
            uf = iu / (nu_shell - 1)
            pz = uf * length
            row = []
            for iv in range(nv):
                th = 2.0 * math.pi * iv / nv
                px = r * math.cos(th)
                py = r * math.sin(th)
                row.append((px, py, pz, eval_pt(uf, uf, th, is_head_seam=(iu == 0 or iu == nu_shell - 1))))
            shell_grid.append(row)
        cm.add_structured_grid(shell_grid, wrap_v=True, wire_step_u=4, wire_step_v=4)

        # Conical roof
        roof_h = min(4.0, r * 0.34)
        roof_grid = []
        for iu in range(8):
            rf = iu / 7.0
            rad = r * (1.0 - rf * 0.96)
            pz = length + roof_h * rf
            row = []
            for iv in range(nv):
                th = 2.0 * math.pi * iv / nv
                row.append((rad * math.cos(th), rad * math.sin(th), pz, eval_pt(0.95 + 0.05 * rf, 0.97 + 0.03 * rf, th)))
            roof_grid.append(row)
        cm.add_structured_grid(roof_grid, wrap_v=True, wire_step_u=3, wire_step_v=6)

        if eq_type == "Gun Barrel":
            # External water leg pipe on +X side
            leg_x = r + 1.25
            leg_r = max(0.35, r * 0.085)
            leg_grid = []
            for iu in range(14):
                lf = iu / 13.0
                pz = 0.8 + lf * (length * 0.82)
                row = []
                for iv in range(18):
                    th = 2.0 * math.pi * iv / 18
                    row.append((leg_x + leg_r * math.cos(th), leg_r * math.sin(th), pz, eval_pt(0.10, lf * 0.85, 0.25)))
                leg_grid.append(row)
            cm.add_structured_grid(leg_grid, wrap_v=True, wire_step_u=4, wire_step_v=5)

    elif eq_type in {"Well", "Flare", "Water Disposal (SWD)"}:
        # Vertical wellhead tree + choke/wing arm
        nu, nv = 28, 32
        body_r = max(0.45, r * 0.60)
        tree_grid = []
        for iu in range(nu):
            uf = iu / (nu - 1)
            pz = uf * length
            rad = body_r * (1.18 if uf < 0.25 else (0.72 if uf > 0.82 else 0.92))
            row = []
            for iv in range(nv):
                th = 2.0 * math.pi * iv / nv
                row.append((rad * math.cos(th), rad * math.sin(th), pz, eval_pt(uf, uf, th)))
            tree_grid.append(row)
        cm.add_structured_grid(tree_grid, wrap_v=True, wire_step_u=4, wire_step_v=4)

        # Horizontal wing / choke branch
        arm_z = length * 0.68
        arm_r = body_r * 0.45
        arm_grid = []
        for iu in range(16):
            af = iu / 15.0
            px = -body_r * 1.4 + af * (body_r * 4.4)
            rad = arm_r * (1.35 if 0.65 <= af <= 0.82 else 1.0)
            row = []
            for iv in range(18):
                th = 2.0 * math.pi * iv / 18
                row.append((px, rad * math.cos(th), arm_z + rad * math.sin(th), eval_pt(0.68, 0.68, 0.0)))
            arm_grid.append(row)
        cm.add_structured_grid(arm_grid, wrap_v=True, wire_step_u=4, wire_step_v=5)

    elif orientation == "vertical":
        # Vertical pressure separator with 2:1 semi-ellipsoidal heads
        head_d = min(2.8, r * 0.62)
        cyl_len = max(2.0, length - 2.0 * head_d)
        z0 = head_d
        z1 = head_d + cyl_len
        total_h = z1 + head_d
        nv = 44
        prof: List[Tuple[float, float, bool]] = []
        for i in range(8):
            phi = (math.pi / 2.0) * (1.0 - i / 8.0)
            prof.append((max(0.06, r * math.cos(phi)), z0 - head_d * math.sin(phi), i == 7))
        for i in range(20):
            t = i / 19.0
            prof.append((r, z0 + t * cyl_len, i == 0 or i == 19))
        for i in range(1, 9):
            phi = (math.pi / 2.0) * (i / 8.0)
            prof.append((max(0.06, r * math.cos(phi)), z1 + head_d * math.sin(phi), i == 0))

        vgrid = []
        for rad, pz, is_seam in prof:
            zf = max(0.0, min(1.0, pz / total_h))
            row = []
            for iv in range(nv):
                th = 2.0 * math.pi * iv / nv
                row.append((rad * math.cos(th), rad * math.sin(th), pz, eval_pt(zf, zf, th, is_seam)))
            vgrid.append(row)
        cm.add_structured_grid(vgrid, wrap_v=True, wire_step_u=4, wire_step_v=4)

        # Side inlet nozzle stub
        nz_grid = []
        for iu in range(6):
            nf = iu / 5.0
            px = -(r * 0.85 + nf * 1.4)
            nr = max(0.28, r * 0.16)
            row = []
            for iv in range(16):
                th = 2.0 * math.pi * iv / 16
                row.append((px, nr * math.cos(th), total_h * 0.52 + nr * math.sin(th), eval_pt(0.52, 0.52, math.pi)))
            nz_grid.append(row)
        cm.add_structured_grid(nz_grid, wrap_v=True, wire_step_u=3, wire_step_v=4)

    else:
        # Horizontal pressure vessel (Test, Bulk, 2-Phase, 3-Phase) + 2:1 ellipsoidal heads
        head_d = min(3.2, r * 0.70)
        cyl_len = max(2.5, length - 2.0 * head_d)
        x0 = -cyl_len / 2.0
        x1 = cyl_len / 2.0
        x_min = x0 - head_d
        x_span = cyl_len + 2.0 * head_d
        cz = (3.2 if eq_type == "3-Phase Separator" else 2.2) + r
        nv = 44

        prof = []
        for i in range(8):
            phi = (math.pi / 2.0) * (1.0 - i / 8.0)
            prof.append((x0 - head_d * math.sin(phi), max(0.08, r * math.cos(phi)), i == 7))
        for i in range(26):
            t = i / 25.0
            prof.append((x0 + t * cyl_len, r, i == 0 or i == 25))
        for i in range(1, 9):
            phi = (math.pi / 2.0) * (i / 8.0)
            prof.append((x1 + head_d * math.sin(phi), max(0.08, r * math.cos(phi)), i == 0))

        hgrid = []
        for px, rad, is_seam in prof:
            uf = max(0.0, min(1.0, (px - x_min) / x_span))
            row = []
            for iv in range(nv):
                th = 2.0 * math.pi * iv / nv  # -pi/2 bottom, +pi/2 top
                py = rad * math.cos(th)
                pz = cz + rad * math.sin(th)
                zf = max(0.0, min(1.0, (pz - (cz - r)) / max(0.1, diam)))
                row.append((px, py, pz, eval_pt(uf, zf, th, is_seam)))
            hgrid.append(row)
        cm.add_structured_grid(hgrid, wrap_v=True, wire_step_u=4, wire_step_v=4)

        # Top nozzles (inlet & gas outlet)
        for u_nz in (0.18, 0.82):
            nx = x_min + u_nz * x_span
            nr = max(0.30, r * 0.14)
            nz_grid = []
            for iu in range(6):
                nf = iu / 5.0
                pz = cz + r * 0.82 + nf * 1.45
                row = []
                for iv in range(16):
                    th = 2.0 * math.pi * iv / 16
                    row.append((nx + nr * math.cos(th), nr * math.sin(th), pz, eval_pt(u_nz, 1.0, math.pi / 2.0)))
                nz_grid.append(row)
            cm.add_structured_grid(nz_grid, wrap_v=True, wire_step_u=3, wire_step_v=4)

        # Bottom water boot on 3-Phase Separator
        if eq_type == "3-Phase Separator":
            bx = x_min + 0.72 * x_span
            br = max(0.85, r * 0.38)
            boot_grid = []
            for iu in range(10):
                bf = iu / 9.0
                pz = 0.4 + bf * (cz - r * 0.65 - 0.4)
                row = []
                for iv in range(22):
                    th = 2.0 * math.pi * iv / 22
                    row.append((bx + br * math.cos(th), br * math.sin(th), pz, eval_pt(0.72, 0.0, -math.pi / 2.0)))
                boot_grid.append(row)
            cm.add_structured_grid(boot_grid, wrap_v=True, wire_step_u=3, wire_step_v=4)

    vals = cm.val
    vmin = min(vals) if vals else 0.0
    vmax = max(vals) if vals else 0.0
    vmean = sum(vals) / len(vals) if vals else 0.0

    # Summary metadata for UI KPIs & annotations
    if field_name == CONTOUR_FIELDS[0]:
        unit = "psi"
        allowable = APPROX_ALLOWABLE_PSI.get(cond.material, 20_000.0)
        exceed = vmax > allowable
        note = (
            f"Thin-wall Barlow **{stress_component}** stress with analytical SCFs at head seams, nozzles, "
            f"chime/saddles, and water boot. Screening allowable ({cond.material}): ~{allowable:,.0f} psi."
        )
        formula = r"\sigma_h = \frac{P D}{2 t},\quad \sigma_a = \frac{P D}{4 t},\quad \sigma_{\text{vm}} = \sqrt{\sigma_h^2 - \sigma_h\sigma_a + \sigma_a^2},\quad \sigma_{\text{local}} = \text{SCF}(x,\theta)\cdot\sigma"
    elif field_name == CONTOUR_FIELDS[1]:
        unit = "mpy"
        exceed = vmax >= 10.0
        note = (
            f"Spatially modulated around modeled rate **{corr.modeled_cr_mpy:.2f} mpy** "
            "(6 o'clock brine bottom, oil–water interface, 12 o'clock wet-gas condensation, choke/inlet impingement)."
        )
        formula = r"\text{CR}(x,\theta) = \text{CR}_{\text{model}} \cdot M_{\text{zone}}(x,\theta,\text{WC})"
    elif field_name == CONTOUR_FIELDS[2]:
        unit = "°F"
        exceed = cond.material == "FRP" and vmax >= 180.0
        note = (
            f"Process liquid zone near **{cond.temp_f:.0f} °F** transitioning across the liquid interface "
            "toward cooler ambient vapor space (~74 °F ambient reference)."
        )
        formula = r"T(z) = T_{\text{vapor}} + \frac{T_{\text{proc}} - T_{\text{vapor}}}{1 + e^{14(z/H - f_{\text{liq}})}}"
    else:
        unit = "in."
        exceed = vmin <= 0.0
        note = (
            f"Remaining wall margin `t_local - t_min` from current thickness **{asset['current_thk_in']:.3f} in.** "
            f"to `t_min` (**{asset['min_thk_in']:.3f} in.**), including deterministic simulated UT pitting spots."
        )
        formula = r"m(x,\theta) = (t_{\text{curr}} - t_{\text{min}}) - \Delta t_{\text{local}}(x,\theta) - \Delta t_{\text{pit}}(x,\theta)"

    meta = {
        "field": field_name,
        "unit": unit,
        "min": round(vmin, 3 if unit == "in." else 1),
        "mean": round(vmean, 3 if unit == "in." else 1),
        "max": round(vmax, 3 if unit == "in." else 1),
        "exceed": exceed,
        "note": note,
        "formula": formula,
    }
    return cm, meta


def build_multiphysics_figure(
    asset: Dict[str, Any],
    cond: physics.FluidConditions,
    corr: physics.CorrosionResult,
    rl: physics.RemainingLifeResult,
    field_name: str = CONTOUR_FIELDS[0],
    colorscale: str = "Turbo",
    show_wireframe: bool = True,
    stress_component: str = "von Mises",
) -> Tuple[go.Figure, Dict[str, Any]]:
    """Build interactive Plotly Mesh3d multiphysics contour figure + summary metadata."""
    cm, meta = _build_vessel_contour_mesh(asset, cond, corr, field_name, stress_component)
    unit = meta["unit"]
    fmt = ".3f" if unit == "in." else (".0f" if unit == "psi" else ".1f")

    hover_text = [
        f"<b>{asset['tag']}</b> ({asset['equipment_type']})<br>"
        f"{field_name}: <b>{v:{fmt}} {unit}</b><br>"
        f"x={x:.1f} ft, y={y:.1f} ft, z={z:.1f} ft"
        for x, y, z, v in zip(cm.x, cm.y, cm.z, cm.val)
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Mesh3d(
            x=cm.x,
            y=cm.y,
            z=cm.z,
            i=cm.i,
            j=cm.j,
            k=cm.k,
            intensity=cm.val,
            colorscale=colorscale,
            reversescale=(field_name == CONTOUR_FIELDS[3]),  # Red = low margin to t_min!
            intensitymode="vertex",
            showscale=True,
            colorbar=dict(
                title=dict(text=unit, side="right"),
                thickness=16,
                len=0.82,
            ),
            lighting=dict(ambient=0.62, diffuse=0.68, specular=0.22, roughness=0.55),
            lightposition=dict(x=80, y=-80, z=120),
            hoverinfo="text",
            hovertext=hover_text,
            name=field_name,
        )
    )

    if show_wireframe and cm.wire_x:
        fig.add_trace(
            go.Scatter3d(
                x=cm.wire_x,
                y=cm.wire_y,
                z=cm.wire_z,
                mode="lines",
                line=dict(color="rgba(15, 23, 42, 0.30)", width=1.4),
                hoverinfo="skip",
                showlegend=False,
            )
        )

    fig.update_layout(
        height=460,
        margin=dict(l=0, r=0, t=18, b=0),
        scene=dict(
            aspectmode="data",
            xaxis=dict(title="Length / X (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            yaxis=dict(title="Width / Y (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            zaxis=dict(title="Height / Z (ft)", backgroundcolor="#F1F5F9", gridcolor="#CBD5E1"),
            camera=dict(eye=dict(x=1.55, y=-1.65, z=0.82)),
        ),
    )
    return fig, meta


# ---------------------------------------------------------------------------
# Translucent Water & Oil Cut View (Plotly 3D)
# ---------------------------------------------------------------------------

def _add_simple_cylinder_z(
    cm: _ContourMesh, cx: float, cy: float, z0: float, z1: float, radius: float, segs: int = 28
) -> None:
    if z1 <= z0:
        return
    grid = []
    for pz in (z0, z1):
        row = []
        for iv in range(segs):
            th = 2.0 * math.pi * iv / segs
            row.append((cx + radius * math.cos(th), cy + radius * math.sin(th), pz, 0.0))
        grid.append(row)
    cm.add_structured_grid(grid, wrap_v=True, wire_step_u=1, wire_step_v=999)
    # Caps
    c_bot = cm.add_vertex(cx, cy, z0, 0.0)
    c_top = cm.add_vertex(cx, cy, z1, 0.0)
    bot_ring = [cm.add_vertex(cx + radius * math.cos(2 * math.pi * iv / segs), cy + radius * math.sin(2 * math.pi * iv / segs), z0, 0.0) for iv in range(segs)]
    top_ring = [cm.add_vertex(cx + radius * math.cos(2 * math.pi * iv / segs), cy + radius * math.sin(2 * math.pi * iv / segs), z1, 0.0) for iv in range(segs)]
    for iv in range(segs):
        ivn = (iv + 1) % segs
        cm.add_tri(c_bot, bot_ring[ivn], bot_ring[iv])
        cm.add_tri(c_top, top_ring[iv], top_ring[ivn])


def _add_simple_box(
    cm: _ContourMesh, cx: float, cy: float, cz: float, sx: float, sy: float, sz: float
) -> None:
    hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
    v = [
        cm.add_vertex(cx - hx, cy - hy, cz - hz, 0.0),
        cm.add_vertex(cx + hx, cy - hy, cz - hz, 0.0),
        cm.add_vertex(cx + hx, cy + hy, cz - hz, 0.0),
        cm.add_vertex(cx - hx, cy + hy, cz - hz, 0.0),
        cm.add_vertex(cx - hx, cy - hy, cz + hz, 0.0),
        cm.add_vertex(cx + hx, cy - hy, cz + hz, 0.0),
        cm.add_vertex(cx + hx, cy + hy, cz + hz, 0.0),
        cm.add_vertex(cx - hx, cy + hy, cz + hz, 0.0),
    ]
    cm.add_quad(v[0], v[3], v[2], v[1])
    cm.add_quad(v[4], v[5], v[6], v[7])
    cm.add_quad(v[0], v[1], v[5], v[4])
    cm.add_quad(v[2], v[3], v[7], v[6])
    cm.add_quad(v[0], v[4], v[7], v[3])
    cm.add_quad(v[1], v[2], v[6], v[5])


def build_water_oil_cut_figure(
    asset: Dict[str, Any],
    water_cut_pct: float,
    corr: physics.CorrosionResult,
    rl: physics.RemainingLifeResult,
) -> Tuple[go.Figure, str]:
    """Translucent Plotly 3D cutaway showing live water/oil levels & corrosion zone."""
    eq_type = str(asset.get("equipment_type", "Bulk Separator"))
    diam = max(1.5, float(asset.get("diameter_ft", 6.0) or 6.0))
    length = max(4.0, float(asset.get("length_ft", 16.0) or 16.0))
    orientation = str(asset.get("orientation", "horizontal") or "horizontal").lower()
    r = diam / 2.0
    wc = min(100.0, max(0.0, water_cut_pct)) / 100.0

    # Reuse outer geometry silhouette
    dummy_cond = physics.FluidConditions(
        equipment_type=eq_type,
        material=str(asset.get("material", "Carbon Steel")),
        pressure_psig=float(asset.get("pressure_psig", 0.0) or 0.0),
        temp_f=float(asset.get("temp_f", 100.0) or 100.0),
        water_cut_pct=water_cut_pct,
        co2_mol_pct=float(asset.get("co2_mol_pct", 1.0) or 1.0),
        h2s_ppm=float(asset.get("h2s_ppm", 0.0) or 0.0),
        chloride_ppm=float(asset.get("chloride_ppm", 25000.0) or 25000.0),
        ph=float(asset.get("ph", 6.0) or 6.0),
    )
    shell_mesh, _ = _build_vessel_contour_mesh(asset, dummy_cond, corr, CONTOUR_FIELDS[1], "von Mises")

    water_m = _ContourMesh()
    oil_m = _ContourMesh()
    zone_m = _ContourMesh()
    note = ""

    if eq_type in {"Storage Tank", "Gun Barrel"} or (eq_type != "Well" and orientation == "vertical"):
        liq_h = length * (0.72 if eq_type == "Gun Barrel" else 0.68)
        if eq_type == "Storage Tank" and water_cut_pct < 15.0:
            water_h = max(0.8, liq_h * max(wc, 0.08))
        else:
            water_h = max(0.5, liq_h * wc) if wc > 0.0 else 0.0
        oil_h = max(0.0, liq_h - water_h)
        base_z = 0.25 if eq_type in {"Storage Tank", "Gun Barrel"} else max(0.8, min(2.8, r * 0.62))
        inner_r = r * 0.91

        if water_h > 0.05:
            _add_simple_cylinder_z(water_m, 0.0, 0.0, base_z, base_z + water_h, inner_r)
        if oil_h > 0.05:
            _add_simple_cylinder_z(oil_m, 0.0, 0.0, base_z + water_h, base_z + water_h + oil_h, inner_r)

        if eq_type == "Gun Barrel":
            iface_z = base_z + water_h
            _add_simple_cylinder_z(zone_m, 0.0, 0.0, max(base_z, iface_z - 0.55), iface_z + 0.55, r * 0.96)
            _add_simple_cylinder_z(water_m, r + 1.25, 0.0, 0.85, 0.85 + length * 0.72, max(0.28, r * 0.07))
            note = "Gun Barrel: **emulsion interface band** & continuous **U-tube water leg** drive brine pitting and under-deposit attack."
        elif eq_type == "Storage Tank":
            _add_simple_cylinder_z(zone_m, 0.0, 0.0, base_z, base_z + 1.15, r * 0.96)
            note = "Storage Tank: **floor plates & bottom chime** see stagnant free-water bottoms even when bulk inlet water cut is low."
        else:
            _add_simple_cylinder_z(zone_m, 0.0, 0.0, base_z, base_z + 1.4, r * 0.96)
            note = "Vertical Separator: **lower liquid sump** (continuous water wetting) & upper wet-gas demister zone."

    elif eq_type in {"Well", "Flare", "Water Disposal (SWD)"}:
        body_r = max(0.35, r * 0.45)
        water_h = max(0.8, length * 0.52 * max(0.2, wc))
        oil_h = max(0.5, length * 0.52 - water_h)
        _add_simple_cylinder_z(water_m, 0.0, 0.0, 0.2, 0.2 + water_h, body_r)
        if oil_h > 0.05:
            _add_simple_cylinder_z(oil_m, 0.0, 0.0, 0.2 + water_h, 0.2 + water_h + oil_h, body_r)
        _add_simple_box(zone_m, body_r * 2.1, 0.0, length * 0.68, body_r * 2.6, body_r * 1.4, body_r * 1.4)
        note = "Wellhead: **choke body & first downstream elbow** suffer velocity-assisted CO₂/H₂S erosion-corrosion."

    else:
        head_d = min(3.2, r * 0.70)
        cyl_len = max(2.5, length - 2.0 * head_d)
        cz = (3.2 if eq_type == "3-Phase Separator" else 2.2) + r
        liq_total_h = diam * 0.56
        water_h = max(0.35, liq_total_h * wc) if (wc > 0.0 or eq_type == "3-Phase Separator") else 0.0
        oil_h = max(0.0, liq_total_h - water_h)
        slab_w = diam * 0.78

        if water_h > 0.05:
            _add_simple_box(water_m, 0.0, 0.0, (cz - r) + water_h / 2.0, cyl_len * 0.96, slab_w, water_h)
        if oil_h > 0.05:
            _add_simple_box(oil_m, 0.0, 0.0, (cz - r) + water_h + oil_h / 2.0, cyl_len * 0.96, slab_w * 0.96, oil_h)

        if eq_type == "3-Phase Separator":
            bx = -cyl_len / 2.0 - head_d + 0.72 * (cyl_len + 2.0 * head_d)
            _add_simple_cylinder_z(water_m, bx, 0.0, 0.45, cz - r * 0.60, max(0.75, r * 0.34))
            _add_simple_cylinder_z(zone_m, bx, 0.0, 0.40, cz - r * 0.55, max(0.90, r * 0.40))
            _add_simple_box(zone_m, 0.0, 0.0, cz - r + 0.25, cyl_len * 0.98, diam * 0.52, 0.45)
            note = "3-Phase Separator: **water boot & bottom weir** stay 100% water-wet even at low bulk WC — check Cl⁻-SCC & pitting."
        elif eq_type == "2-Phase Separator":
            _add_simple_box(zone_m, 0.0, 0.0, cz + r - 0.25, cyl_len * 0.94, diam * 0.44, 0.42)
            _add_simple_box(zone_m, 0.0, 0.0, cz - r + 0.25, cyl_len * 0.94, diam * 0.48, 0.42)
            note = "2-Phase Separator: **12 o'clock wet-gas condensation** & **6 o'clock liquid sump**."
        else:
            _add_simple_box(zone_m, -cyl_len * 0.30, 0.0, cz - r + 0.35, cyl_len * 0.38, diam * 0.60, 0.55)
            note = "Separator: **inlet impingement & 6 o'clock sand/water settling zone**."

    fig = go.Figure()
    shell_color = STATUS_COLORS.get(rl.status, "#64748B")
    fig.add_trace(
        go.Mesh3d(
            x=shell_mesh.x,
            y=shell_mesh.y,
            z=shell_mesh.z,
            i=shell_mesh.i,
            j=shell_mesh.j,
            k=shell_mesh.k,
            color=shell_color,
            opacity=0.20,
            lighting=dict(ambient=0.62, diffuse=0.65, specular=0.22),
            name=f"{asset['tag']} Shell ({rl.status})",
            hoverinfo="text",
            hovertext=f"{asset['tag']} ({eq_type}) — {asset['material']}<br>Status: {rl.status} | CR: {corr.modeled_cr_mpy:.2f} mpy",
        )
    )
    if water_m.x:
        fig.add_trace(
            go.Mesh3d(
                x=water_m.x, y=water_m.y, z=water_m.z,
                i=water_m.i, j=water_m.j, k=water_m.k,
                color="#0EA5E9", opacity=0.68, name="Produced Water",
                hoverinfo="text", hovertext=f"Produced Water layer (bulk WC = {water_cut_pct:.0f}%)",
            )
        )
    if oil_m.x:
        fig.add_trace(
            go.Mesh3d(
                x=oil_m.x, y=oil_m.y, z=oil_m.z,
                i=oil_m.i, j=oil_m.j, k=oil_m.k,
                color="#92400E", opacity=0.62, name="Crude Oil",
                hoverinfo="text", hovertext=f"Crude Oil layer ({100.0 - water_cut_pct:.0f}% oil cut)",
            )
        )
    if zone_m.x:
        fig.add_trace(
            go.Mesh3d(
                x=zone_m.x, y=zone_m.y, z=zone_m.z,
                i=zone_m.i, j=zone_m.j, k=zone_m.k,
                color="#EF4444", opacity=0.72, name="Primary Corrosion Zone",
                hoverinfo="text", hovertext=note,
            )
        )

    fig.update_layout(
        height=440,
        margin=dict(l=0, r=0, t=18, b=0),
        legend=dict(orientation="h", yanchor="bottom", y=0.98, x=0.02, bgcolor="rgba(255,255,255,0.8)"),
        scene=dict(
            aspectmode="data",
            xaxis=dict(title="Length / X (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            yaxis=dict(title="Width / Y (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            zaxis=dict(title="Height / Z (ft)", backgroundcolor="#F1F5F9", gridcolor="#CBD5E1"),
            camera=dict(eye=dict(x=1.55, y=-1.65, z=0.82)),
        ),
    )
    return fig, note
