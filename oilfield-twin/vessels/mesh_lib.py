"""Lightweight parametric geometry + glTF 2.0 (.glb / .gltf) builder.

Produces clean, Y-up, metric glTF 2.0 assets with:
- Named scene nodes per sub-assembly
- Crisp vertex normals (smooth curved bodies, flat caps/flanges/plates)
- Planar/cylindrical UVs (TEXCOORD_0)
- PBR metallicRoughness materials (including blended glass)
- Self-contained .glb and embedded-buffer .gltf outputs
"""

from __future__ import annotations

import base64
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Material:
    name: str
    rgba: Tuple[float, float, float, float]
    metallic: float = 0.0
    roughness: float = 0.5
    alpha_mode: str = "OPAQUE"  # OPAQUE | BLEND | MASK
    double_sided: bool = False
    emissive: Tuple[float, float, float] = (0.0, 0.0, 0.0)


def build_palette() -> dict[str, Material]:
    """Authentic oilfield facility PBR material palette."""
    return {
        # Shells & tanks
        "tank_gray": Material("Tank_Steel_Gray", (0.55, 0.58, 0.61, 1.0), 0.30, 0.52),
        "tank_tan": Material("Tank_Sandstone_Tan", (0.69, 0.63, 0.51, 1.0), 0.22, 0.58),
        "tank_cream": Material("Vessel_Industrial_Cream", (0.76, 0.77, 0.74, 1.0), 0.25, 0.46),
        "vessel_gray": Material("Vessel_Steel_Gray", (0.48, 0.52, 0.56, 1.0), 0.42, 0.44),
        "vessel_teal": Material("Tester_Blue_Gray", (0.27, 0.44, 0.54, 1.0), 0.38, 0.42),
        "vessel_charcoal": Material("Treater_Insulated_Charcoal", (0.29, 0.31, 0.34, 1.0), 0.48, 0.48),
        "cladding_alu": Material("Cladding_Aluminum_Bands", (0.74, 0.76, 0.79, 1.0), 0.82, 0.30),
        "dark_steel": Material("Structural_Dark_Steel", (0.20, 0.22, 0.25, 1.0), 0.65, 0.48),
        "cast_iron": Material("Cast_Iron_Flanges", (0.14, 0.15, 0.17, 1.0), 0.72, 0.56),
        "pipe_steel": Material("Pipe_Schedule40_Steel", (0.37, 0.40, 0.44, 1.0), 0.70, 0.42),
        "stainless": Material("Stainless_Steel", (0.80, 0.82, 0.85, 1.0), 0.92, 0.24),
        "galvanized": Material("Galvanized_Grating", (0.62, 0.65, 0.68, 1.0), 0.76, 0.40),
        "brass": Material("Instrument_Brass", (0.78, 0.62, 0.26, 1.0), 0.88, 0.30),
        "heat_black": Material("HighTemp_Burner_Black", (0.11, 0.11, 0.12, 1.0), 0.58, 0.58),
        "heat_tint": Material("Flue_Heat_Oxide", (0.33, 0.26, 0.22, 1.0), 0.68, 0.52),
        "concrete": Material("Concrete_Foundation", (0.58, 0.57, 0.54, 1.0), 0.0, 0.90),
        "concrete_dark": Material("Concrete_Berm_Cap", (0.46, 0.45, 0.43, 1.0), 0.0, 0.92),
        # Industrial oilfield color coding
        "water_blue": Material("Pipe_Produced_Water_Blue", (0.14, 0.42, 0.68, 1.0), 0.32, 0.44),
        "water_band": Material("Tank_Water_Band_Blue", (0.16, 0.46, 0.72, 1.0), 0.18, 0.50),
        "oil_green": Material("Pipe_Crude_Oil_Green", (0.17, 0.37, 0.25, 1.0), 0.32, 0.46),
        "oil_band": Material("Tank_Oil_Band_Green", (0.18, 0.40, 0.26, 1.0), 0.18, 0.50),
        "oil_amber": Material("Skim_Oil_Pipelet_Amber", (0.47, 0.29, 0.13, 1.0), 0.38, 0.42),
        "safety_yellow": Material("Safety_Yellow", (0.90, 0.72, 0.08, 1.0), 0.14, 0.42),
        "valve_red": Material("Valve_Relief_Red", (0.72, 0.14, 0.12, 1.0), 0.28, 0.40),
        "gas_yellow": Material("Pipe_Gas_Ochre", (0.76, 0.60, 0.16, 1.0), 0.30, 0.44),
        "panel_gray": Material("Control_Panel_NEMA", (0.68, 0.70, 0.72, 1.0), 0.20, 0.48),
        "dial_white": Material("Gauge_Dial_Face", (0.94, 0.94, 0.90, 1.0), 0.0, 0.35),
        "glass": Material("Sight_Glass_Lens", (0.72, 0.88, 0.95, 0.42), 0.10, 0.08, "BLEND", True),
        "fluid_oil": Material("Fluid_Crude_Oil", (0.12, 0.08, 0.05, 1.0), 0.12, 0.18),
        "fluid_water": Material("Fluid_Brine_Water", (0.15, 0.46, 0.68, 1.0), 0.05, 0.16),
        "led_green": Material("Indicator_Green", (0.10, 0.82, 0.25, 1.0), 0.0, 0.25, emissive=(0.05, 0.55, 0.12)),
        "led_red": Material("Indicator_Red", (0.90, 0.14, 0.10, 1.0), 0.0, 0.25, emissive=(0.55, 0.06, 0.04)),
        "nameplate": Material("Metal_Nameplate", (0.16, 0.18, 0.20, 1.0), 0.60, 0.35),
    }


# ---------------------------------------------------------------------------
# Vector math helpers
# ---------------------------------------------------------------------------

def v3(x) -> np.ndarray:
    return np.asarray(x, dtype=np.float64)


def normalize(vec: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(vec)
    if n < 1e-12:
        return np.array([0.0, 1.0, 0.0], dtype=np.float64)
    return vec / n


def orthonormal_basis(axis: np.ndarray, hint: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return right-handed (u, v, w) where w = normalize(axis)."""
    w = normalize(v3(axis))
    if hint is not None:
        h = normalize(v3(hint))
        if abs(np.dot(w, h)) < 0.96:
            u = normalize(np.cross(h, w))
            v = np.cross(w, u)
            return u, v, w
    ref = np.array([0.0, 1.0, 0.0]) if abs(w[1]) < 0.92 else np.array([1.0, 0.0, 0.0])
    u = normalize(np.cross(ref, w))
    v = np.cross(w, u)
    return u, v, w


def rot_y(angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def _ensure_outward(pos: np.ndarray, nrm: np.ndarray, idx: np.ndarray, center: np.ndarray) -> np.ndarray:
    """Flip triangle winding if average face normal points inward relative to center."""
    p0 = pos[idx[:, 0]]
    p1 = pos[idx[:, 1]]
    p2 = pos[idx[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    tri_c = (p0 + p1 + p2) / 3.0
    if np.mean(np.sum(fn * (tri_c - center), axis=1)) < 0.0:
        return idx[:, [0, 2, 1]].copy()
    return idx


# ---------------------------------------------------------------------------
# Mesh Buffer & Scene Node
# ---------------------------------------------------------------------------

@dataclass
class MeshChunk:
    material: str
    positions: List[np.ndarray] = field(default_factory=list)
    normals: List[np.ndarray] = field(default_factory=list)
    uvs: List[np.ndarray] = field(default_factory=list)
    indices: List[np.ndarray] = field(default_factory=list)
    vert_count: int = 0

    def append(self, pos: np.ndarray, nrm: np.ndarray, uv: np.ndarray, idx: np.ndarray) -> None:
        pos = np.asarray(pos, dtype=np.float32)
        nrm = np.asarray(nrm, dtype=np.float32)
        uv = np.asarray(uv, dtype=np.float32)
        idx = np.asarray(idx, dtype=np.uint32).reshape(-1, 3)
        if len(pos) == 0 or len(idx) == 0:
            return
        self.positions.append(pos)
        self.normals.append(nrm)
        self.uvs.append(uv)
        self.indices.append(idx + self.vert_count)
        self.vert_count += len(pos)


class SceneBuilder:
    """Collects named sub-assembly nodes and exports clean glTF 2.0 (.glb & .gltf)."""

    def __init__(self, name: str, palette: Optional[dict[str, Material]] = None):
        self.name = name
        self.palette = palette or build_palette()
        self.nodes: dict[str, dict[str, MeshChunk]] = {}
        self.current_node = "Root_Assembly"

    def set_node(self, node_name: str) -> None:
        self.current_node = node_name
        self.nodes.setdefault(node_name, {})

    def _chunk(self, mat: str) -> MeshChunk:
        node = self.nodes.setdefault(self.current_node, {})
        if mat not in node:
            node[mat] = MeshChunk(mat)
        return node[mat]

    def add_raw(self, mat: str, pos: np.ndarray, nrm: np.ndarray, uv: np.ndarray, idx: np.ndarray) -> None:
        self._chunk(mat).append(pos, nrm, uv, idx)

    # ---- Primitives --------------------------------------------------------

    def add_box(
        self,
        center: Sequence[float],
        size: Sequence[float],
        mat: str,
        rot: Optional[np.ndarray] = None,
    ) -> None:
        """Axis-aligned or rotated box with crisp flat normals on each face."""
        c = v3(center)
        hx, hy, hz = v3(size) * 0.5
        R = np.eye(3) if rot is None else np.asarray(rot, dtype=np.float64)

        faces = [
            # normal, 4 corners CCW when viewed from outside
            ((1, 0, 0), [(hx, -hy, hz), (hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz)]),
            ((-1, 0, 0), [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz)]),
            ((0, 1, 0), [(-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz), (-hx, hy, -hz)]),
            ((0, -1, 0), [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)]),
            ((0, 0, 1), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]),
            ((0, 0, -1), [(hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)]),
        ]
        pos_list, nrm_list, uv_list, idx_list = [], [], [], []
        base = 0
        for n, corners in faces:
            rn = R @ v3(n)
            for k, p in enumerate(corners):
                pos_list.append(c + R @ v3(p))
                nrm_list.append(rn)
                uv_list.append([(0, 0), (1, 0), (1, 1), (0, 1)][k])
            idx_list.append([base, base + 1, base + 2])
            idx_list.append([base, base + 2, base + 3])
            base += 4
        self.add_raw(mat, np.array(pos_list), np.array(nrm_list), np.array(uv_list), np.array(idx_list))

    def add_beam(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        width: float,
        height: float,
        mat: str,
        up_hint: Sequence[float] = (0, 1, 0),
    ) -> None:
        a, b = v3(p0), v3(p1)
        d = b - a
        length = float(np.linalg.norm(d))
        if length < 1e-6:
            return
        u, v, w = orthonormal_basis(d, v3(up_hint))
        R = np.column_stack([u, v, w])
        self.add_box((a + b) * 0.5, (width, height, length), mat, R)

    def add_ibeam(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        height: float,
        flange_w: float,
        web_t: float,
        flange_t: float,
        mat: str,
        up_hint: Sequence[float] = (0, 1, 0),
    ) -> None:
        """Structural welded I-beam spanning p0 -> p1 with web oriented along up_hint."""
        a, b = v3(p0), v3(p1)
        d = b - a
        length = float(np.linalg.norm(d))
        if length < 1e-6:
            return
        u, v, w = orthonormal_basis(d, v3(up_hint))
        R = np.column_stack([u, v, w])
        mid = (a + b) * 0.5
        web_h = max(0.01, height - 2.0 * flange_t)
        self.add_box(mid, (web_t, web_h, length), mat, R)
        self.add_box(mid + v * (height * 0.5 - flange_t * 0.5), (flange_w, flange_t, length), mat, R)
        self.add_box(mid - v * (height * 0.5 - flange_t * 0.5), (flange_w, flange_t, length), mat, R)

    def add_disk_cap(
        self,
        center: Sequence[float],
        normal: Sequence[float],
        radius: float,
        mat: str,
        segs: int = 24,
        inner_r: float = 0.0,
    ) -> None:
        c = v3(center)
        u, v, w = orthonormal_basis(normal)
        angles = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
        if inner_r <= 1e-6:
            pos = [c]
            nrm = [w]
            uv = [[0.5, 0.5]]
            for a in angles:
                ca, sa = math.cos(a), math.sin(a)
                pos.append(c + (u * ca + v * sa) * radius)
                nrm.append(w)
                uv.append([0.5 + 0.5 * ca, 0.5 + 0.5 * sa])
            idx = [[0, 1 + i, 1 + ((i + 1) % segs)] for i in range(segs)]
        else:
            pos, nrm, uv, idx = [], [], [], []
            for a in angles:
                ca, sa = math.cos(a), math.sin(a)
                pos.append(c + (u * ca + v * sa) * inner_r)
                nrm.append(w)
                uv.append([0.5 + 0.25 * ca, 0.5 + 0.25 * sa])
                pos.append(c + (u * ca + v * sa) * radius)
                nrm.append(w)
                uv.append([0.5 + 0.5 * ca, 0.5 + 0.5 * sa])
            for i in range(segs):
                ni = (i + 1) % segs
                a0, a1, b0, b1 = 2 * i, 2 * i + 1, 2 * ni, 2 * ni + 1
                idx.append([a0, a1, b1])
                idx.append([a0, b1, b0])
        self.add_raw(mat, np.array(pos), np.array(nrm), np.array(uv), np.array(idx))

    def add_cylinder(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        r0: float,
        r1: Optional[float] = None,
        mat: str = "pipe_steel",
        segs: int = 24,
        cap0: bool = True,
        cap1: bool = True,
    ) -> None:
        if r1 is None:
            r1 = r0
        a, b = v3(p0), v3(p1)
        axis = b - a
        h = float(np.linalg.norm(axis))
        if h < 1e-6:
            return
        u, v, w = orthonormal_basis(axis)
        slope = (r0 - r1) / h
        pos, nrm, uv, idx = [], [], [], []
        for k in range(segs + 1):
            t = k / segs
            ang = 2.0 * math.pi * t
            ca, sa = math.cos(ang), math.sin(ang)
            rad = u * ca + v * sa
            nn = normalize(rad + w * slope)
            pos.append(a + rad * r0)
            nrm.append(nn)
            uv.append([t, 0.0])
            pos.append(b + rad * r1)
            nrm.append(nn)
            uv.append([t, h])
        for k in range(segs):
            i0, i1, i2, i3 = 2 * k, 2 * k + 1, 2 * (k + 1), 2 * (k + 1) + 1
            idx.append([i0, i2, i3])
            idx.append([i0, i3, i1])
        self.add_raw(mat, np.array(pos), np.array(nrm), np.array(uv), np.array(idx))
        if cap0 and r0 > 1e-6:
            self.add_disk_cap(a, -w, r0, mat, segs)
        if cap1 and r1 > 1e-6:
            self.add_disk_cap(b, w, r1, mat, segs)

    def add_hollow_cylinder(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        outer_r: float,
        inner_r: float,
        mat: str,
        segs: int = 24,
    ) -> None:
        a, b = v3(p0), v3(p1)
        axis = b - a
        h = float(np.linalg.norm(axis))
        if h < 1e-6:
            return
        u, v, w = orthonormal_basis(axis)
        # Outer wall
        self.add_cylinder(a, b, outer_r, outer_r, mat, segs, cap0=False, cap1=False)
        # Inner wall (reversed normals)
        pos, nrm, uv, idx = [], [], [], []
        for k in range(segs + 1):
            t = k / segs
            ang = 2.0 * math.pi * t
            rad = u * math.cos(ang) + v * math.sin(ang)
            pos.append(a + rad * inner_r)
            nrm.append(-rad)
            uv.append([t, 0.0])
            pos.append(b + rad * inner_r)
            nrm.append(-rad)
            uv.append([t, h])
        for k in range(segs):
            i0, i1, i2, i3 = 2 * k, 2 * k + 1, 2 * (k + 1), 2 * (k + 1) + 1
            idx.append([i0, i3, i2])
            idx.append([i0, i1, i3])
        self.add_raw(mat, np.array(pos), np.array(nrm), np.array(uv), np.array(idx))
        self.add_disk_cap(a, -w, outer_r, mat, segs, inner_r)
        self.add_disk_cap(b, w, outer_r, mat, segs, inner_r)

    def add_lathe(
        self,
        profile: Sequence[Tuple[float, float]],
        origin: Sequence[float],
        axis: Sequence[float],
        mat: str,
        segs: int = 36,
        flip: bool = False,
    ) -> None:
        """Revolve (r, z) profile around axis starting at origin with smooth normals."""
        o = v3(origin)
        u, v, w = orthonormal_basis(axis)
        pts = list(profile)
        if flip:
            pts = pts[::-1]
        n = len(pts)
        if n < 2:
            return
        # Compute 2D profile normals (outward to the right of curve direction from z0 -> z1)
        prof_n = []
        for i in range(n):
            i0 = max(0, i - 1)
            i1 = min(n - 1, i + 1)
            dr = pts[i1][0] - pts[i0][0]
            dz = pts[i1][1] - pts[i0][1]
            # Right-hand perpendicular in (r, z)
            nr, nz = dz, -dr
            ln = math.hypot(nr, nz)
            if ln < 1e-12:
                nr, nz = 1.0, 0.0
            else:
                nr, nz = nr / ln, nz / ln
            prof_n.append((nr, nz))

        # Check radial sign vs geometric centroid so winding is always outward
        pos, nrm, uv = [], [], []
        arc = [0.0]
        for i in range(1, n):
            arc.append(arc[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
        for k in range(segs + 1):
            t = k / segs
            ang = 2.0 * math.pi * t
            rad = u * math.cos(ang) + v * math.sin(ang)
            for i in range(n):
                r, z = pts[i]
                nr, nz = prof_n[i]
                pos.append(o + rad * r + w * z)
                nrm.append(normalize(rad * nr + w * nz))
                uv.append([t, arc[i]])
        idx = []
        for k in range(segs):
            for i in range(n - 1):
                a0 = k * n + i
                a1 = k * n + i + 1
                b0 = (k + 1) * n + i
                b1 = (k + 1) * n + i + 1
                idx.append([a0, b0, b1])
                idx.append([a0, b1, a1])
        pos_arr = np.array(pos)
        nrm_arr = np.array(nrm)
        idx_arr = np.array(idx, dtype=np.int64)
        # Validate winding against analytic vertex normal average
        p0, p1, p2 = pos_arr[idx_arr[:, 0]], pos_arr[idx_arr[:, 1]], pos_arr[idx_arr[:, 2]]
        fn = np.cross(p1 - p0, p2 - p0)
        vn = nrm_arr[idx_arr[:, 0]] + nrm_arr[idx_arr[:, 1]] + nrm_arr[idx_arr[:, 2]]
        # Ensure normal points outward from axis center
        z_mid = 0.5 * (min(p[1] for p in pts) + max(p[1] for p in pts))
        center = o + w * z_mid
        if np.mean(np.sum(vn * (pos_arr[idx_arr[:, 0]] - center), axis=1)) < 0.0:
            nrm_arr = -nrm_arr
        if np.mean(np.sum(fn * vn, axis=1)) < 0.0:
            idx_arr = idx_arr[:, [0, 2, 1]]
        self.add_raw(mat, pos_arr, nrm_arr, np.array(uv), idx_arr)

    def add_ellipsoidal_head(
        self,
        origin: Sequence[float],
        axis: Sequence[float],
        radius: float,
        depth: float,
        mat: str,
        segs: int = 40,
        rings: int = 12,
    ) -> None:
        """Smooth 2:1 semi-ellipsoidal pressure vessel head protruding along +axis."""
        prof = []
        for i in range(rings + 1):
            theta = (0.5 * math.pi) * (i / rings)
            r = radius * math.cos(theta)
            z = depth * math.sin(theta)
            prof.append((max(1e-4, r), z))
        self.add_lathe(prof, origin, axis, mat, segs=segs)

    def add_pressure_vessel(
        self,
        center: Sequence[float],
        axis: Sequence[float],
        radius: float,
        seam_length: float,
        mat: str,
        head_ratio: float = 0.5,
        segs: int = 44,
        weld_band_mat: Optional[str] = None,
    ) -> None:
        """Complete cylindrical vessel with two semi-ellipsoidal heads."""
        c = v3(center)
        w = normalize(v3(axis))
        p0 = c - w * (seam_length * 0.5)
        p1 = c + w * (seam_length * 0.5)
        head_d = radius * head_ratio
        self.add_cylinder(p0, p1, radius, radius, mat, segs=segs, cap0=False, cap1=False)
        self.add_ellipsoidal_head(p0, -w, radius, head_d, mat, segs=segs, rings=12)
        self.add_ellipsoidal_head(p1, w, radius, head_d, mat, segs=segs, rings=12)
        if weld_band_mat:
            for s in (-0.5, 0.5):
                wp = c + w * (seam_length * s)
                self.add_cylinder(wp - w * 0.018, wp + w * 0.018, radius + 0.010, radius + 0.010, weld_band_mat, segs=segs, cap0=False, cap1=False)

    def add_torus_arc(
        self,
        center: Sequence[float],
        normal: Sequence[float],
        ref_dir: Sequence[float],
        major_r: float,
        minor_r: float,
        angle_start: float,
        angle_end: float,
        mat: str,
        major_segs: int = 24,
        minor_segs: int = 18,
        cap_ends: bool = False,
    ) -> None:
        c = v3(center)
        u, v, w = orthonormal_basis(normal, ref_dir)
        # Re-align u along projected ref_dir so angle_start=0 points exactly along ref_dir
        rd = v3(ref_dir) - w * np.dot(v3(ref_dir), w)
        if np.linalg.norm(rd) > 1e-8:
            u = normalize(rd)
            v = np.cross(w, u)
        pos, nrm, uv, idx = [], [], [], []
        for i in range(major_segs + 1):
            ti = i / major_segs
            phi = angle_start + (angle_end - angle_start) * ti
            cp, sp = math.cos(phi), math.sin(phi)
            radial = u * cp + v * sp
            ring_c = c + radial * major_r
            for j in range(minor_segs + 1):
                tj = j / minor_segs
                th = 2.0 * math.pi * tj
                out = radial * math.cos(th) + w * math.sin(th)
                pos.append(ring_c + out * minor_r)
                nrm.append(out)
                uv.append([ti, tj])
        stride = minor_segs + 1
        for i in range(major_segs):
            for j in range(minor_segs):
                a0 = i * stride + j
                a1 = a0 + 1
                b0 = (i + 1) * stride + j
                b1 = b0 + 1
                idx.append([a0, b0, b1])
                idx.append([a0, b1, a1])
        pos_arr = np.array(pos)
        nrm_arr = np.array(nrm)
        idx_arr = np.array(idx, dtype=np.int64)
        p0, p1, p2 = pos_arr[idx_arr[:, 0]], pos_arr[idx_arr[:, 1]], pos_arr[idx_arr[:, 2]]
        fn = np.cross(p1 - p0, p2 - p0)
        vn = nrm_arr[idx_arr[:, 0]] + nrm_arr[idx_arr[:, 1]] + nrm_arr[idx_arr[:, 2]]
        if np.mean(np.sum(fn * vn, axis=1)) < 0.0:
            idx_arr = idx_arr[:, [0, 2, 1]]
        self.add_raw(mat, pos_arr, nrm_arr, np.array(uv), idx_arr)
        if cap_ends:
            for phi, sgn in ((angle_start, -1.0), (angle_end, 1.0)):
                radial = u * math.cos(phi) + v * math.sin(phi)
                tang = (-u * math.sin(phi) + v * math.cos(phi)) * sgn
                self.add_disk_cap(c + radial * major_r, tang, minor_r, mat, minor_segs)

    def add_pipe_sweep(
        self,
        points: Sequence[Sequence[float]],
        radius: float,
        mat: str,
        corner_r: Optional[float] = None,
        segs: int = 20,
        bend_segs: int = 12,
        cap_start: bool = True,
        cap_end: bool = True,
    ) -> None:
        """Sweep a circular pipe along a polyline with smooth rounded arc elbows."""
        pts = [v3(p) for p in points]
        if len(pts) < 2:
            return
        if corner_r is None:
            corner_r = radius * 2.4

        # Build trimmed straight segments and arc corners
        cur_start = pts[0]
        for i in range(1, len(pts) - 1):
            p_prev, p_cur, p_next = pts[i - 1], pts[i], pts[i + 1]
            v1 = p_prev - p_cur
            v2 = p_next - p_cur
            l1, l2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
            if l1 < 1e-6 or l2 < 1e-6:
                continue
            d1, d2 = v1 / l1, v2 / l2
            dot = max(-0.9999, min(0.9999, float(np.dot(d1, d2))))
            theta = math.acos(dot)
            if theta > math.pi - 1e-3 or corner_r <= 1e-5:
                self.add_cylinder(cur_start, p_cur, radius, radius, mat, segs=segs, cap0=(i == 1 and cap_start), cap1=False)
                cur_start = p_cur
                continue
            tan_len = corner_r / math.tan(theta * 0.5)
            max_tan = 0.48 * min(l1, l2)
            r_use = corner_r
            if tan_len > max_tan:
                tan_len = max_tan
                r_use = tan_len * math.tan(theta * 0.5)
            t1 = p_cur + d1 * tan_len
            t2 = p_cur + d2 * tan_len
            self.add_cylinder(cur_start, t1, radius, radius, mat, segs=segs, cap0=(i == 1 and cap_start), cap1=False)
            bisect = normalize(d1 + d2)
            center = p_cur + bisect * (r_use / math.sin(theta * 0.5))
            nrm = normalize(np.cross(t1 - center, t2 - center))
            ref = normalize(t1 - center)
            arc_ang = math.pi - theta
            self.add_torus_arc(center, nrm, ref, r_use, radius, 0.0, arc_ang, mat, major_segs=bend_segs, minor_segs=segs)
            cur_start = t2

        self.add_cylinder(cur_start, pts[-1], radius, radius, mat, segs=segs, cap0=(len(pts) == 2 and cap_start), cap1=cap_end)

    # ---- Oilfield Hardware -------------------------------------------------

    def add_flange(
        self,
        pos: Sequence[float],
        direction: Sequence[float],
        pipe_r: float,
        mat: str = "cast_iron",
        bolt_mat: str = "stainless",
        flange_r: Optional[float] = None,
        thickness: Optional[float] = None,
        n_bolts: int = 8,
        paired: bool = True,
    ) -> None:
        """Bolted raised-face weld-neck flange (single or mated pair)."""
        p = v3(pos)
        w = normalize(v3(direction))
        fr = flange_r if flange_r is not None else max(pipe_r * 1.55, pipe_r + 0.045)
        th = thickness if thickness is not None else max(0.024, pipe_r * 0.34)
        gap = 0.008 if paired else 0.0
        if paired:
            self.add_cylinder(p - w * (th + gap * 0.5), p - w * (gap * 0.5), fr, fr, mat, segs=24)
            self.add_cylinder(p + w * (gap * 0.5), p + w * (th + gap * 0.5), fr, fr, mat, segs=24)
            self.add_cylinder(p - w * (gap * 0.5), p + w * (gap * 0.5), fr * 0.86, fr * 0.86, "dark_steel", segs=24)
            bolt_len = th * 2.55 + gap
        else:
            self.add_cylinder(p - w * (th * 0.5), p + w * (th * 0.5), fr, fr, mat, segs=24)
            bolt_len = th * 1.55
        # Weld-neck taper
        self.add_cylinder(p - w * (th * 1.5), p - w * (th * 0.9), pipe_r * 1.18, pipe_r * 1.28, mat, segs=20, cap0=False, cap1=False)
        if paired:
            self.add_cylinder(p + w * (th * 0.9), p + w * (th * 1.5), pipe_r * 1.28, pipe_r * 1.18, mat, segs=20, cap0=False, cap1=False)
        # Bolts
        bc_r = pipe_r + (fr - pipe_r) * 0.60
        bolt_r = max(0.008, (fr - pipe_r) * 0.14)
        u, v, _ = orthonormal_basis(w)
        for i in range(n_bolts):
            ang = 2.0 * math.pi * i / n_bolts
            bp = p + (u * math.cos(ang) + v * math.sin(ang)) * bc_r
            self.add_cylinder(bp - w * (bolt_len * 0.5), bp + w * (bolt_len * 0.5), bolt_r, bolt_r, bolt_mat, segs=6)

    def add_handwheel(
        self,
        center: Sequence[float],
        normal: Sequence[float],
        radius: float,
        mat: str = "valve_red",
    ) -> None:
        c = v3(center)
        u, v, w = orthonormal_basis(normal)
        rim_r = max(0.012, radius * 0.10)
        self.add_torus_arc(c, w, u, radius, rim_r, 0.0, 2.0 * math.pi, mat, major_segs=20, minor_segs=10)
        self.add_cylinder(c - w * rim_r * 1.4, c + w * rim_r * 1.4, rim_r * 1.8, rim_r * 1.8, mat, segs=12)
        for i in range(5):
            a = 2.0 * math.pi * i / 5.0
            self.add_cylinder(c, c + (u * math.cos(a) + v * math.sin(a)) * radius, rim_r * 0.65, rim_r * 0.65, mat, segs=8)

    def add_valve(
        self,
        pos: Sequence[float],
        direction: Sequence[float],
        pipe_r: float,
        stem_dir: Sequence[float] = (0, 1, 0),
        kind: str = "gate",
    ) -> None:
        """Industrial valve assemblies: gate, ball, diaphragm control, or prv."""
        p = v3(pos)
        w = normalize(v3(direction))
        s = normalize(v3(stem_dir))
        if abs(np.dot(w, s)) > 0.94:
            s = orthonormal_basis(w)[1]
        s = normalize(s - w * np.dot(s, w))
        body_len = max(0.18, pipe_r * 3.0)
        # Flanged ends
        self.add_flange(p - w * (body_len * 0.5), w, pipe_r, "cast_iron", n_bolts=6, paired=True)
        self.add_flange(p + w * (body_len * 0.5), w, pipe_r, "cast_iron", n_bolts=6, paired=True)
        # Body
        self.add_cylinder(p - w * (body_len * 0.45), p + w * (body_len * 0.45), pipe_r * 1.32, pipe_r * 1.32, "cast_iron", segs=18)

        if kind == "gate":
            bonnet_h = max(0.20, pipe_r * 2.8)
            self.add_cylinder(p, p + s * (bonnet_h * 0.62), pipe_r * 0.85, pipe_r * 0.55, "cast_iron", segs=16)
            self.add_cylinder(p + s * (bonnet_h * 0.60), p + s * (bonnet_h * 0.66), pipe_r * 1.05, pipe_r * 1.05, "cast_iron", segs=16)
            self.add_cylinder(p + s * (bonnet_h * 0.66), p + s * bonnet_h, pipe_r * 0.20, pipe_r * 0.20, "stainless", segs=10)
            self.add_handwheel(p + s * (bonnet_h + 0.02), s, max(0.11, pipe_r * 1.9), "valve_red")
        elif kind == "ball":
            self.add_cylinder(p - w * (body_len * 0.24), p + w * (body_len * 0.24), pipe_r * 1.48, pipe_r * 1.48, "valve_red", segs=18)
            top = p + s * (pipe_r * 1.95)
            self.add_cylinder(p, top, pipe_r * 0.30, pipe_r * 0.30, "stainless", segs=12)
            self.add_beam(top, top + w * max(0.20, pipe_r * 2.9), 0.026, 0.032, "valve_red", up_hint=s)
        elif kind == "control":
            # Pneumatic diaphragm dump / back-pressure control valve
            yoke_h = max(0.32, pipe_r * 4.2)
            self.add_cylinder(p, p + s * (pipe_r * 1.6), pipe_r * 0.90, pipe_r * 0.65, "cast_iron", segs=16)
            side = normalize(np.cross(w, s))
            for sgn in (-1.0, 1.0):
                self.add_cylinder(
                    p + s * (pipe_r * 1.4) + side * (sgn * pipe_r * 0.72),
                    p + s * yoke_h + side * (sgn * pipe_r * 0.55),
                    max(0.014, pipe_r * 0.16), max(0.014, pipe_r * 0.16), "dark_steel", segs=8,
                )
            self.add_cylinder(p + s * (pipe_r * 1.4), p + s * yoke_h, max(0.012, pipe_r * 0.15), max(0.012, pipe_r * 0.15), "stainless", segs=10)
            dome_r = max(0.14, pipe_r * 2.35)
            dome_c = p + s * (yoke_h + 0.05)
            self.add_cylinder(dome_c - s * 0.035, dome_c + s * 0.035, dome_r, dome_r, "oil_green", segs=24)
            self.add_ellipsoidal_head(dome_c + s * 0.035, s, dome_r, dome_r * 0.42, "valve_red", segs=24, rings=8)
            self.add_ellipsoidal_head(dome_c - s * 0.035, -s, dome_r, dome_r * 0.30, "oil_green", segs=24, rings=6)
        elif kind == "prv":
            # Spring-loaded pressure relief valve
            body_h = max(0.32, pipe_r * 4.5)
            self.add_cylinder(p, p + s * body_h, pipe_r * 0.92, pipe_r * 0.68, "valve_red", segs=18)
            self.add_cylinder(p + s * body_h, p + s * (body_h + 0.09), pipe_r * 0.50, pipe_r * 0.46, "brass", segs=16)
            self.add_cylinder(p + s * (body_h + 0.09), p + s * (body_h + 0.14), pipe_r * 0.58, pipe_r * 0.58, "valve_red", segs=16)
            # Side outlet stub
            side = normalize(np.cross(w, s))
            self.add_cylinder(p + s * (pipe_r * 1.1), p + s * (pipe_r * 1.1) + side * (pipe_r * 2.5), pipe_r * 0.85, pipe_r * 0.85, "valve_red", segs=16)

    def add_prv_vertical(self, base_pos: Sequence[float], pipe_r: float = 0.06, out_dir: Sequence[float] = (1, 0, 0)) -> None:
        """Vertical top-mounted spring-loaded Pressure Relief Valve with tailpipe."""
        p = v3(base_pos)
        up = np.array([0.0, 1.0, 0.0])
        od = normalize(v3(out_dir))
        self.add_flange(p, up, pipe_r, "cast_iron", n_bolts=6, paired=True)
        self.add_cylinder(p, p + up * 0.22, pipe_r * 1.15, pipe_r * 1.15, "valve_red", segs=16)
        self.add_cylinder(p + up * 0.22, p + up * 0.56, pipe_r * 1.0, pipe_r * 0.72, "valve_red", segs=16)
        self.add_cylinder(p + up * 0.56, p + up * 0.68, pipe_r * 0.52, pipe_r * 0.48, "brass", segs=12)
        self.add_cylinder(p + up * 0.68, p + up * 0.74, pipe_r * 0.60, pipe_r * 0.60, "valve_red", segs=12)
        # Side discharge & vertical vent stack
        elbow_c = p + up * 0.16 + od * (pipe_r * 3.0)
        self.add_pipe_sweep([p + up * 0.16, elbow_c, elbow_c + up * 0.75], pipe_r * 0.88, "pipe_steel", corner_r=pipe_r * 1.4, cap_end=True)

    def add_gauge(self, pos: Sequence[float], face_dir: Sequence[float], radius: float = 0.075, stem_len: float = 0.10) -> None:
        """Brass-stemmed dial pressure gauge."""
        p = v3(pos)
        fw = normalize(v3(face_dir))
        up = np.array([0.0, 1.0, 0.0])
        self.add_cylinder(p - up * stem_len, p, 0.014, 0.014, "brass", segs=10)
        self.add_cylinder(p - fw * 0.025, p + fw * 0.022, radius, radius, "stainless", segs=20)
        self.add_disk_cap(p + fw * 0.024, fw, radius * 0.86, "dial_white", segs=20)
        u, v, _ = orthonormal_basis(fw, up)
        self.add_beam(p + fw * 0.026 + (u * 0.01 + v * 0.015), p + fw * 0.026 + (u * 0.03 + v * 0.045), 0.008, 0.008, "valve_red", up_hint=fw)

    def add_sight_glass(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        face_dir: Sequence[float],
        level_frac: float = 0.5,
        fluid_mat: str = "fluid_oil",
        width: float = 0.075,
    ) -> None:
        """Armored reflex sight glass with interior fluid level indication and translucent glass."""
        a, b = v3(p0), v3(p1)
        fw = normalize(v3(face_dir))
        axis = b - a
        h = float(np.linalg.norm(axis))
        if h < 1e-4:
            return
        u, _, w = orthonormal_basis(fw, axis)
        R = np.column_stack([u, normalize(axis), fw])
        mid = (a + b) * 0.5
        # Armor frame back + sides
        self.add_box(mid - fw * 0.020, (width, h, 0.032), "cast_iron", R)
        self.add_box(mid + fw * 0.006 - u * (width * 0.42), (width * 0.16, h, 0.028), "dark_steel", R)
        self.add_box(mid + fw * 0.006 + u * (width * 0.42), (width * 0.16, h, 0.028), "dark_steel", R)
        # Fluid column (bottom portion)
        fh = max(0.02, h * 0.88 * max(0.05, min(0.95, level_frac)))
        f_bot = a + normalize(axis) * (h * 0.06)
        self.add_box(f_bot + normalize(axis) * (fh * 0.5) + fw * 0.002, (width * 0.64, fh, 0.012), fluid_mat, R)
        # Translucent glass strip in front
        self.add_box(mid + fw * 0.016, (width * 0.66, h * 0.90, 0.006), "glass", R)

    def add_manway(
        self,
        pos: Sequence[float],
        out_dir: Sequence[float],
        radius: float = 0.28,
        depth: float = 0.20,
        mat: str = "dark_steel",
    ) -> None:
        """Bolted circular inspection manway with hinge davit arm."""
        p = v3(pos)
        w = normalize(v3(out_dir))
        u, v, _ = orthonormal_basis(w, (0, 1, 0))
        self.add_cylinder(p - w * 0.06, p + w * depth, radius, radius, mat, segs=28, cap0=False, cap1=False)
        self.add_flange(p + w * depth, w, radius * 0.96, "cast_iron", flange_r=radius * 1.24, thickness=0.036, n_bolts=12, paired=False)
        self.add_cylinder(p + w * (depth + 0.016), p + w * (depth + 0.046), radius * 1.18, radius * 1.18, mat, segs=28)
        # Davit hinge arm
        hp = p + w * (depth + 0.06) + u * (radius * 1.18)
        self.add_cylinder(hp - v * (radius * 0.6), hp + v * (radius * 0.6), 0.018, 0.018, "dark_steel", segs=10)
        self.add_beam(hp + v * (radius * 0.25), p + w * (depth + 0.065), 0.025, 0.038, "dark_steel", up_hint=v)

    def add_ladder(
        self,
        base_pos: Sequence[float],
        facing_out: Sequence[float],
        height: float,
        width: float = 0.44,
        caged: bool = True,
        rail_mat: str = "safety_yellow",
    ) -> None:
        """Vertical steel access ladder with optional safety cage."""
        b = v3(base_pos)
        fw = normalize(v3(facing_out))
        up = np.array([0.0, 1.0, 0.0])
        side = normalize(np.cross(up, fw))
        # Side rails extending 1.0 m above top for safe roof step-off
        rail_h = height + (0.95 if caged else 0.70)
        for sgn in (-0.5, 0.5):
            r0 = b + side * (sgn * width)
            self.add_beam(r0, r0 + up * rail_h, 0.024, 0.056, rail_mat, up_hint=fw)
            # Wall standoffs
            for frac in (0.18, 0.50, 0.82):
                p_rail = r0 + up * (height * frac)
                self.add_beam(p_rail - fw * 0.22, p_rail, 0.022, 0.026, "dark_steel", up_hint=up)
        # Rungs
        n_rungs = max(4, int(round(height / 0.30)))
        for i in range(n_rungs):
            ry = 0.28 + i * ((height - 0.32) / max(1, n_rungs - 1))
            self.add_cylinder(
                b - side * (width * 0.5) + up * ry,
                b + side * (width * 0.5) + up * ry,
                0.013, 0.013, rail_mat, segs=8,
            )
        if caged and height > 2.4:
            cage_bot = 2.10
            cage_top = height + 0.55
            cage_r = 0.36
            cage_c = b + fw * 0.34
            n_hoops = max(2, int((cage_top - cage_bot) / 0.72) + 1)
            for i in range(n_hoops):
                hy = cage_bot + i * ((cage_top - cage_bot) / max(1, n_hoops - 1))
                arc_s = -math.pi * 0.60
                arc_e = math.pi * 0.60
                self.add_torus_arc(cage_c + up * hy, up, fw, cage_r, 0.014, arc_s, arc_e, rail_mat, major_segs=18, minor_segs=6, cap_ends=True)
                # Connect both hoop ends solidly to the corresponding vertical ladder side rails
                for ang, sgn in ((arc_s, -0.5), (arc_e, 0.5)):
                    hoop_end = cage_c + (fw * math.cos(ang) + side * math.sin(ang)) * cage_r + up * hy
                    rail_pt = b + side * (sgn * width) + up * hy
                    self.add_beam(rail_pt, hoop_end, 0.018, 0.024, rail_mat, up_hint=up)
            for ang in (-1.05, -0.52, 0.0, 0.52, 1.05):
                sp = cage_c + (fw * math.cos(ang) + side * math.sin(ang)) * cage_r
                self.add_beam(sp + up * cage_bot, sp + up * cage_top, 0.018, 0.014, rail_mat, up_hint=fw)

    def add_handrail(
        self,
        points: Sequence[Sequence[float]],
        height: float = 1.05,
        mat: str = "safety_yellow",
        kickplate: bool = True,
        post_spacing: float = 1.4,
    ) -> None:
        """Guardrail along a sequence of deck edge points with top/mid rails & toeboard."""
        pts = [v3(p) for p in points]
        up = np.array([0.0, 1.0, 0.0])
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            d = b - a
            ln = float(np.linalg.norm(d))
            if ln < 1e-4:
                continue
            self.add_cylinder(a + up * height, b + up * height, 0.022, 0.022, mat, segs=10)
            self.add_cylinder(a + up * (height * 0.52), b + up * (height * 0.52), 0.017, 0.017, mat, segs=10)
            if kickplate:
                self.add_beam(a + up * 0.06, b + up * 0.06, 0.014, 0.11, mat, up_hint=up)
            n_posts = max(1, int(math.ceil(ln / post_spacing)))
            for k in range(n_posts + 1):
                if i > 0 and k == 0:
                    continue
                pp = a + d * (k / n_posts)
                self.add_cylinder(pp, pp + up * height, 0.022, 0.022, mat, segs=10)

    def add_stairway(
        self,
        p0: Sequence[float],
        p1: Sequence[float],
        width: float = 0.85,
        mat_struct: str = "dark_steel",
        mat_rail: str = "safety_yellow",
    ) -> None:
        """Industrial oilfield tank stairway from p0 (ground) to p1 (top landing)."""
        a, b = v3(p0), v3(p1)
        run = np.array([b[0] - a[0], 0.0, b[2] - a[2]])
        run_len = float(np.linalg.norm(run))
        if run_len < 0.1:
            return
        fwd = run / run_len
        up = np.array([0.0, 1.0, 0.0])
        side = normalize(np.cross(up, fwd))
        # Stringers (seat bottom thickness cleanly above ground y=0.0 with concrete pad)
        if b[1] < 0.08:
            b = np.array([b[0], 0.08, b[2]], dtype=np.float64)
            self.add_box((b[0], 0.04, b[2]), (width + 0.36, 0.08, 0.65), "concrete_dark", np.column_stack([side, up, fwd]))
        for sgn in (-0.5, 0.5):
            off = side * (sgn * width)
            self.add_beam(a + off, b + off, 0.04, 0.16, mat_struct, up_hint=up)
            self.add_handrail([a + off, b + off], height=0.98, mat=mat_rail, kickplate=False, post_spacing=1.5)
        # Treads
        dy = b[1] - a[1]
        n_steps = max(4, int(round(abs(dy) / 0.24)))
        for i in range(1, n_steps):
            t = i / n_steps
            tp = a + (b - a) * t
            self.add_box(tp, (width - 0.04, 0.032, 0.26), "galvanized", np.column_stack([side, up, fwd]))

    def add_saddle(
        self,
        x_pos: float,
        vessel_cy: float,
        vessel_r: float,
        base_y: float,
        width: float = 0.34,
        mat: str = "dark_steel",
    ) -> None:
        """Curved welded steel cradle saddle supporting a horizontal vessel along X."""
        z_span = vessel_r * 0.72
        n_seg = 12
        zs = np.linspace(-z_span, z_span, n_seg + 1)
        # Build vertical ribs from base_y up to shell arc
        for z in zs:
            y_top = vessel_cy - math.sqrt(max(0.0, vessel_r * vessel_r - z * z))
            h = max(0.05, y_top - base_y)
            self.add_box((x_pos, base_y + h * 0.5, z), (width * 0.88, h, (2 * z_span / n_seg) * 1.04), mat)
        # Outer stiffening webs on front/back edges
        for sgn in (-0.5, 0.5):
            for z in np.linspace(-z_span * 0.88, z_span * 0.88, 5):
                y_top = vessel_cy - math.sqrt(max(0.0, vessel_r * vessel_r - z * z))
                h = max(0.05, y_top - base_y)
                self.add_box((x_pos + sgn * width, base_y + h * 0.5, z), (0.025, h, 0.045), mat)
        # Base plate
        self.add_box((x_pos, base_y + 0.022, 0.0), (width + 0.14, 0.044, z_span * 2.15), mat)

    def add_lifting_lug(self, pos: Sequence[float], normal: Sequence[float], size: float = 0.16, mat: str = "safety_yellow") -> None:
        p = v3(pos)
        u, v, w = orthonormal_basis(normal, (0, 1, 0))
        R = np.column_stack([u, v, w])
        self.add_box(p, (size, size * 0.9, 0.028), mat, R)
        self.add_cylinder(p + v * (size * 0.35) - w * 0.016, p + v * (size * 0.35) + w * 0.016, size * 0.24, size * 0.24, "cast_iron", segs=14)

    # ---- Export ------------------------------------------------------------

    def _compile_gltf(self, embed_uri: bool) -> Tuple[dict, bytes]:
        bin_buf = bytearray()
        buffer_views = []
        accessors = []
        materials = []
        mat_index_map: dict[str, int] = {}
        meshes = []
        gltf_nodes = []
        root_children = []

        def align4():
            pad = (-len(bin_buf)) % 4
            if pad:
                bin_buf.extend(b"\x00" * pad)

        def add_accessor(arr: np.ndarray, target: int, comp_type: int, acc_type: str, calc_minmax: bool = False) -> int:
            align4()
            raw = arr.tobytes()
            bv_idx = len(buffer_views)
            buffer_views.append({
                "buffer": 0,
                "byteOffset": len(bin_buf),
                "byteLength": len(raw),
                "target": target,
            })
            bin_buf.extend(raw)
            acc = {
                "bufferView": bv_idx,
                "componentType": comp_type,
                "count": int(arr.shape[0]),
                "type": acc_type,
            }
            if calc_minmax:
                acc["min"] = [float(x) for x in arr.min(axis=0)]
                acc["max"] = [float(x) for x in arr.max(axis=0)]
            acc_idx = len(accessors)
            accessors.append(acc)
            return acc_idx

        def get_mat_idx(mat_key: str) -> int:
            if mat_key in mat_index_map:
                return mat_index_map[mat_key]
            m = self.palette[mat_key]
            gmat: dict = {
                "name": m.name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [float(c) for c in m.rgba],
                    "metallicFactor": float(m.metallic),
                    "roughnessFactor": float(m.roughness),
                },
            }
            if m.alpha_mode != "OPAQUE":
                gmat["alphaMode"] = m.alpha_mode
            if m.double_sided:
                gmat["doubleSided"] = True
            if any(c > 0 for c in m.emissive):
                gmat["emissiveFactor"] = [float(c) for c in m.emissive]
            idx = len(materials)
            materials.append(gmat)
            mat_index_map[mat_key] = idx
            return idx

        for node_name, chunks in self.nodes.items():
            primitives = []
            for mat_key, chunk in chunks.items():
                if chunk.vert_count == 0:
                    continue
                pos = np.concatenate(chunk.positions, axis=0).astype(np.float32)
                nrm = np.concatenate(chunk.normals, axis=0).astype(np.float32)
                # Ensure unit normals
                lens = np.linalg.norm(nrm, axis=1, keepdims=True)
                nrm = np.where(lens > 1e-8, nrm / np.maximum(lens, 1e-8), np.array([0.0, 1.0, 0.0], dtype=np.float32))
                uv = np.concatenate(chunk.uvs, axis=0).astype(np.float32)
                ind = np.concatenate(chunk.indices, axis=0).reshape(-1).astype(np.uint32)

                pos_i = add_accessor(pos, 34962, 5126, "VEC3", calc_minmax=True)
                nrm_i = add_accessor(nrm, 34962, 5126, "VEC3")
                uv_i = add_accessor(uv, 34962, 5126, "VEC2")
                ind_i = add_accessor(ind, 34963, 5125, "SCALAR")

                primitives.append({
                    "attributes": {"POSITION": pos_i, "NORMAL": nrm_i, "TEXCOORD_0": uv_i},
                    "indices": ind_i,
                    "material": get_mat_idx(mat_key),
                    "mode": 4,
                })
            if not primitives:
                continue
            mesh_idx = len(meshes)
            meshes.append({"name": f"{node_name}_Mesh", "primitives": primitives})
            node_idx = len(gltf_nodes)
            gltf_nodes.append({"name": node_name, "mesh": mesh_idx})
            root_children.append(node_idx)

        root_idx = len(gltf_nodes)
        gltf_nodes.append({"name": self.name, "children": root_children})

        align4()
        buf_entry: dict = {"byteLength": len(bin_buf)}
        if embed_uri:
            buf_entry["uri"] = "data:application/octet-stream;base64," + base64.b64encode(bin_buf).decode("ascii")

        gltf = {
            "asset": {"version": "2.0", "generator": "OilfieldVesselsBuilder/1.0"},
            "scene": 0,
            "scenes": [{"name": self.name, "nodes": [root_idx]}],
            "nodes": gltf_nodes,
            "meshes": meshes,
            "materials": materials,
            "accessors": accessors,
            "bufferViews": buffer_views,
            "buffers": [buf_entry],
        }
        return gltf, bytes(bin_buf)

    def export_glb(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        gltf, bin_bytes = self._compile_gltf(embed_uri=False)
        json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        # Pad JSON chunk to 4-byte boundary with spaces (0x20)
        json_pad = (-len(json_bytes)) % 4
        json_bytes += b" " * json_pad
        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
        with path.open("wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, total_len))
            f.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
            f.write(json_bytes)
            f.write(struct.pack("<II", len(bin_bytes), 0x004E4942))
            f.write(bin_bytes)

    def export_gltf(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        gltf, _ = self._compile_gltf(embed_uri=True)
        path.write_text(json.dumps(gltf, indent=2), encoding="utf-8")

    def stats(self) -> dict:
        verts = 0
        tris = 0
        mats = set()
        for chunks in self.nodes.values():
            for mk, ch in chunks.items():
                if ch.vert_count:
                    verts += ch.vert_count
                    tris += sum(len(x) for x in ch.indices)
                    mats.add(mk)
        return {"nodes": len([c for c in self.nodes.values() if c]), "vertices": verts, "triangles": tris, "materials": len(mats)}
