"""Parametric 3D Plotly scene builders for oilfield surface facilities.

Pure Python + Plotly (no Streamlit or database imports) so the 3D digital twin
geometry stays decoupled from persistence and UI code. Every equipment shape is
built directly from asset metadata stored in `db_config.py` (`x_ft`, `y_ft`,
`z_ft`, `rotation_deg`, `diameter_ft`, `length_ft`, `orientation`,
`equipment_type`) and tinted live from `physics.py` results.
"""

from __future__ import annotations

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

ALERT_COLORS: Dict[str, str] = {
    "critical": "#D946EF",  # High-contrast magenta for critical material/SCC alerts
    "warning": "#F59E0B",
    "ok": "#3B82F6",
}

STREAM_COLORS: Dict[str, str] = {
    "Multiphase": "#64748B",
    "Crude Oil": "#92400E",
    "Produced Water": "#0284C7",
    "Wet Gas": "#EAB308",
}

MESH_LIGHTING = dict(ambient=0.58, diffuse=0.72, specular=0.25, roughness=0.55, fresnel=0.15)


# ---------------------------------------------------------------------------
# Low-level parametric mesh primitives (pure Python -> go.Mesh3d buffers)
# ---------------------------------------------------------------------------

class _MeshBuilder:
    """Accumulates triangulated vertices for a single Plotly Mesh3d trace."""

    def __init__(self) -> None:
        self.x: List[float] = []
        self.y: List[float] = []
        self.z: List[float] = []
        self.i: List[int] = []
        self.j: List[int] = []
        self.k: List[int] = []

    def add_vertex(self, x: float, y: float, z: float) -> int:
        idx = len(self.x)
        self.x.append(x)
        self.y.append(y)
        self.z.append(z)
        return idx

    def add_tri(self, a: int, b: int, c: int) -> None:
        self.i.append(a)
        self.j.append(b)
        self.k.append(c)

    def add_quad(self, a: int, b: int, c: int, d: int) -> None:
        self.add_tri(a, b, c)
        self.add_tri(a, c, d)

    def add_box(
        self, cx: float, cy: float, cz: float, sx: float, sy: float, sz: float
    ) -> None:
        """Axis-aligned box centered at (cx, cy, cz) with full widths (sx, sy, sz)."""
        hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
        v = [
            self.add_vertex(cx - hx, cy - hy, cz - hz),
            self.add_vertex(cx + hx, cy - hy, cz - hz),
            self.add_vertex(cx + hx, cy + hy, cz - hz),
            self.add_vertex(cx - hx, cy + hy, cz - hz),
            self.add_vertex(cx - hx, cy - hy, cz + hz),
            self.add_vertex(cx + hx, cy - hy, cz + hz),
            self.add_vertex(cx + hx, cy + hy, cz + hz),
            self.add_vertex(cx - hx, cy + hy, cz + hz),
        ]
        # 6 faces (12 triangles)
        self.add_quad(v[0], v[3], v[2], v[1])  # bottom
        self.add_quad(v[4], v[5], v[6], v[7])  # top
        self.add_quad(v[0], v[1], v[5], v[4])  # front
        self.add_quad(v[2], v[3], v[7], v[6])  # back
        self.add_quad(v[0], v[4], v[7], v[3])  # left
        self.add_quad(v[1], v[2], v[6], v[5])  # right

    def add_cylinder_z(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        radius: float,
        segs: int = 24,
        cap_bottom: bool = True,
        cap_top: bool = True,
    ) -> None:
        """Vertical cylinder along Z axis."""
        ring_bot: List[int] = []
        ring_top: List[int] = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            px = cx + radius * math.cos(ang)
            py = cy + radius * math.sin(ang)
            ring_bot.append(self.add_vertex(px, py, z0))
            ring_top.append(self.add_vertex(px, py, z1))
        for s in range(segs):
            sn = (s + 1) % segs
            self.add_quad(ring_bot[s], ring_bot[sn], ring_top[sn], ring_top[s])
        if cap_bottom:
            c_bot = self.add_vertex(cx, cy, z0)
            for s in range(segs):
                sn = (s + 1) % segs
                self.add_tri(c_bot, ring_bot[sn], ring_bot[s])
        if cap_top:
            c_top = self.add_vertex(cx, cy, z1)
            for s in range(segs):
                sn = (s + 1) % segs
                self.add_tri(c_top, ring_top[s], ring_top[sn])

    def add_cone_z(
        self,
        cx: float,
        cy: float,
        z_base: float,
        z_apex: float,
        radius: float,
        segs: int = 24,
    ) -> None:
        """Vertical cone roof along Z axis."""
        ring: List[int] = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            ring.append(self.add_vertex(cx + radius * math.cos(ang), cy + radius * math.sin(ang), z_base))
        apex = self.add_vertex(cx, cy, z_apex)
        for s in range(segs):
            sn = (s + 1) % segs
            self.add_tri(ring[s], ring[sn], apex)

    def add_cylinder_x(
        self,
        x0: float,
        x1: float,
        cy: float,
        cz: float,
        radius: float,
        segs: int = 24,
        cap_ends: bool = False,
    ) -> None:
        """Horizontal cylinder along X axis."""
        ring_a: List[int] = []
        ring_b: List[int] = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            py = cy + radius * math.cos(ang)
            pz = cz + radius * math.sin(ang)
            ring_a.append(self.add_vertex(x0, py, pz))
            ring_b.append(self.add_vertex(x1, py, pz))
        for s in range(segs):
            sn = (s + 1) % segs
            self.add_quad(ring_a[s], ring_b[s], ring_b[sn], ring_a[sn])
        if cap_ends:
            ca = self.add_vertex(x0, cy, cz)
            cb = self.add_vertex(x1, cy, cz)
            for s in range(segs):
                sn = (s + 1) % segs
                self.add_tri(ca, ring_a[sn], ring_a[s])
                self.add_tri(cb, ring_b[s], ring_b[sn])

    def add_ellipsoid_cap_x(
        self,
        x_base: float,
        cy: float,
        cz: float,
        radius: float,
        depth: float,
        direction: float,
        segs: int = 24,
        rings: int = 5,
    ) -> None:
        """Semi-ellipsoidal vessel head along +/-X."""
        ring_indices: List[List[int]] = []
        for r in range(rings):
            phi = (math.pi / 2.0) * (r / rings)
            xr = x_base + direction * depth * math.sin(phi)
            rad = radius * math.cos(phi)
            pts: List[int] = []
            for s in range(segs):
                ang = 2.0 * math.pi * s / segs
                pts.append(self.add_vertex(xr, cy + rad * math.cos(ang), cz + rad * math.sin(ang)))
            ring_indices.append(pts)
        for r in range(rings - 1):
            for s in range(segs):
                sn = (s + 1) % segs
                if direction >= 0:
                    self.add_quad(ring_indices[r][s], ring_indices[r + 1][s], ring_indices[r + 1][sn], ring_indices[r][sn])
                else:
                    self.add_quad(ring_indices[r][s], ring_indices[r][sn], ring_indices[r + 1][sn], ring_indices[r + 1][s])
        tip = self.add_vertex(x_base + direction * depth, cy, cz)
        last = ring_indices[-1]
        for s in range(segs):
            sn = (s + 1) % segs
            if direction >= 0:
                self.add_tri(last[s], tip, last[sn])
            else:
                self.add_tri(last[s], last[sn], tip)

    def add_ellipsoid_cap_z(
        self,
        cx: float,
        cy: float,
        z_base: float,
        radius: float,
        depth: float,
        direction: float,
        segs: int = 24,
        rings: int = 5,
    ) -> None:
        """Semi-ellipsoidal vessel head along +/-Z."""
        ring_indices: List[List[int]] = []
        for r in range(rings):
            phi = (math.pi / 2.0) * (r / rings)
            zr = z_base + direction * depth * math.sin(phi)
            rad = radius * math.cos(phi)
            pts: List[int] = []
            for s in range(segs):
                ang = 2.0 * math.pi * s / segs
                pts.append(self.add_vertex(cx + rad * math.cos(ang), cy + rad * math.sin(ang), zr))
            ring_indices.append(pts)
        for r in range(rings - 1):
            for s in range(segs):
                sn = (s + 1) % segs
                if direction >= 0:
                    self.add_quad(ring_indices[r][s], ring_indices[r][sn], ring_indices[r + 1][sn], ring_indices[r + 1][s])
                else:
                    self.add_quad(ring_indices[r][s], ring_indices[r + 1][s], ring_indices[r + 1][sn], ring_indices[r][sn])
        tip = self.add_vertex(cx, cy, z_base + direction * depth)
        last = ring_indices[-1]
        for s in range(segs):
            sn = (s + 1) % segs
            if direction >= 0:
                self.add_tri(last[s], last[sn], tip)
            else:
                self.add_tri(last[s], tip, last[sn])

    def transform(self, tx: float, ty: float, tz: float, rotation_deg: float) -> None:
        """Rotate around Z-axis (degrees) and translate."""
        rad = math.radians(rotation_deg)
        c, s = math.cos(rad), math.sin(rad)
        nx: List[float] = []
        ny: List[float] = []
        nz: List[float] = []
        for px, py, pz in zip(self.x, self.y, self.z):
            nx.append(px * c - py * s + tx)
            ny.append(px * s + py * c + ty)
            nz.append(pz + tz)
        self.x, self.y, self.z = nx, ny, nz


def _build_equipment_mesh(asset: Dict[str, Any]) -> tuple[_MeshBuilder, float]:
    """Construct parametric local-space mesh for an asset; return (mesh, top_z_ft)."""
    eq_type = str(asset.get("equipment_type", "Bulk Separator"))
    diam = max(1.0, float(asset.get("diameter_ft", 6.0) or 6.0))
    length = max(3.0, float(asset.get("length_ft", 16.0) or 16.0))
    orientation = str(asset.get("orientation", "horizontal") or "horizontal").lower()
    r = diam / 2.0
    m = _MeshBuilder()

    if eq_type == "Well":
        # Concrete cellar pad + riser casing + Christmas tree valves + choke wing
        h = length
        m.add_box(0.0, 0.0, 0.4, 5.0, 5.0, 0.8)
        m.add_cylinder_z(0.0, 0.0, 0.8, h * 0.55, r * 0.48, segs=18)
        m.add_cylinder_z(0.0, 0.0, h * 0.55, h * 0.92, r * 0.34, segs=18)
        # Flanges & cross tree
        m.add_cylinder_z(0.0, 0.0, h * 0.35, h * 0.40, r * 0.78, segs=16)
        m.add_cylinder_z(0.0, 0.0, h * 0.65, h * 0.70, r * 0.72, segs=16)
        m.add_cylinder_x(-r * 1.9, r * 2.4, 0.0, h * 0.67, r * 0.24, segs=14, cap_ends=True)
        m.add_box(r * 2.6, 0.0, h * 0.67, 1.0, 1.0, 1.2)  # choke body
        m.add_cylinder_z(0.0, 0.0, h * 0.92, h, r * 0.22, segs=14)
        top_z = h

    elif eq_type == "Storage Tank":
        # Foundation ring + cylindrical shell + conical roof + thief hatch
        m.add_cylinder_z(0.0, 0.0, 0.0, 0.5, r * 1.05, segs=28)
        m.add_cylinder_z(0.0, 0.0, 0.5, length, r, segs=28, cap_bottom=False, cap_top=False)
        roof_h = min(4.0, r * 0.32)
        m.add_cone_z(0.0, 0.0, length, length + roof_h, r * 1.02, segs=28)
        m.add_cylinder_z(r * 0.45, 0.0, length, length + roof_h * 0.95, 0.45, segs=12)
        top_z = length + roof_h

    elif eq_type == "Gun Barrel":
        # Wash tank + conical roof + external water leg standpipe + top vent
        m.add_cylinder_z(0.0, 0.0, 0.0, 0.6, r * 1.06, segs=28)
        m.add_cylinder_z(0.0, 0.0, 0.6, length, r, segs=28, cap_bottom=False, cap_top=False)
        roof_h = min(3.8, r * 0.35)
        m.add_cone_z(0.0, 0.0, length, length + roof_h, r * 1.02, segs=28)
        # External water leg pipe on +Y side
        leg_y = r + 1.15
        m.add_cylinder_z(0.0, leg_y, 0.6, length * 0.78, 0.55, segs=14)
        m.add_box(0.0, r + 0.55, 2.0, 0.9, 1.3, 0.9)
        m.add_box(0.0, r + 0.55, length * 0.74, 0.8, 1.2, 0.8)
        top_z = length + roof_h

    elif orientation == "vertical":
        # Vertical pressure separator with skirt & ellipsoidal heads
        skirt_h = min(4.0, length * 0.22)
        head_d = min(2.8, r * 0.65)
        body_z0 = skirt_h + head_d
        body_z1 = body_z0 + max(2.0, length - 2.0 * head_d)
        m.add_cylinder_z(0.0, 0.0, 0.0, skirt_h, r * 0.92, segs=24, cap_top=False)
        m.add_ellipsoid_cap_z(0.0, 0.0, body_z0, r, head_d, -1.0, segs=24, rings=4)
        m.add_cylinder_z(0.0, 0.0, body_z0, body_z1, r, segs=24, cap_bottom=False, cap_top=False)
        m.add_ellipsoid_cap_z(0.0, 0.0, body_z1, r, head_d, 1.0, segs=24, rings=4)
        m.add_cylinder_z(0.0, 0.0, body_z1 + head_d * 0.6, body_z1 + head_d + 1.4, 0.45, segs=12)
        top_z = body_z1 + head_d + 1.4

    else:
        # Horizontal pressure vessel (2-Phase, 3-Phase, Test, Bulk)
        saddle_clear = 3.0 if eq_type == "3-Phase Separator" else 2.2
        cz = saddle_clear + r
        head_d = min(3.2, r * 0.72)
        half_len = max(1.5, (length - 2.0 * head_d) / 2.0)
        # Main drum + rounded heads
        m.add_cylinder_x(-half_len, half_len, 0.0, cz, r, segs=26, cap_ends=False)
        m.add_ellipsoid_cap_x(-half_len, 0.0, cz, r, head_d, -1.0, segs=26, rings=5)
        m.add_ellipsoid_cap_x(half_len, 0.0, cz, r, head_d, 1.0, segs=26, rings=5)
        # Two saddle supports
        for sx in (-half_len * 0.62, half_len * 0.62):
            m.add_box(sx, 0.0, (cz - r * 0.65) / 2.0, 1.1, diam * 0.78, cz - r * 0.65)
        # Gas outlet nozzle on top
        m.add_cylinder_z(half_len * 0.55, 0.0, cz + r * 0.85, cz + r + 1.6, max(0.35, r * 0.14), segs=12)
        # Inlet nozzle on -X end
        m.add_cylinder_z(-half_len * 0.65, 0.0, cz + r * 0.85, cz + r + 1.4, max(0.35, r * 0.16), segs=12)
        # Water boot underneath 3-Phase Separator
        if eq_type == "3-Phase Separator":
            boot_x = half_len * 0.35
            boot_r = max(0.9, r * 0.38)
            m.add_cylinder_z(boot_x, 0.0, 0.4, cz - r * 0.55, boot_r, segs=18)
        top_z = cz + r + 1.6

    return m, top_z


def _cr_to_color(cr_mpy: float, max_cr: float) -> str:
    """Interpolate a clean teal → amber → red ramp for corrosion rate."""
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
    return f"rgb({r},{g},{b})"


def _asset_color(
    corr: physics.CorrosionResult,
    rl: physics.RemainingLifeResult,
    color_by: str,
    max_cr: float,
) -> str:
    if color_by == "Corrosion Rate (mpy)":
        return _cr_to_color(rl.governing_cr_mpy, max_cr)
    if color_by == "Material Alerts":
        sevs = {a.severity for a in corr.alerts}
        if "critical" in sevs:
            return ALERT_COLORS["critical"]
        if "warning" in sevs:
            return ALERT_COLORS["warning"]
        return ALERT_COLORS["ok"]
    return STATUS_COLORS.get(rl.status, "#64748B")


def _pipe_center_point(asset: Dict[str, Any]) -> Tuple[float, float, float]:
    """Anchor point where flowline connections attach to an asset."""
    x = float(asset.get("x_ft", 0.0) or 0.0)
    y = float(asset.get("y_ft", 0.0) or 0.0)
    z = float(asset.get("z_ft", 0.0) or 0.0)
    eq_type = str(asset.get("equipment_type", ""))
    if eq_type == "Well":
        return x, y, z + 3.2
    if eq_type in {"Storage Tank", "Gun Barrel"}:
        return x, y, z + 2.5
    return x, y, z + 3.0


def build_facility_scene(
    assets: Sequence[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    connections: Sequence[Dict[str, Any]] = (),
    color_by: str = "Risk Status",
    show_piping: bool = True,
    show_labels: bool = True,
    highlight_asset_id: Optional[int] = None,
) -> go.Figure:
    """Build an interactive 3D Plotly pad scene containing all filtered assets."""
    fig = go.Figure()
    if not assets:
        fig.update_layout(height=420, title="No assets to display")
        return fig

    max_cr = max(
        (evaluations[int(a["id"])][1].governing_cr_mpy for a in assets if int(a["id"]) in evaluations),
        default=10.0,
    )
    max_cr = max(10.0, max_cr)

    xs: List[float] = []
    ys: List[float] = []
    label_x: List[float] = []
    label_y: List[float] = []
    label_z: List[float] = []
    label_txt: List[str] = []
    assets_by_id: Dict[int, Dict[str, Any]] = {}

    for asset in assets:
        aid = int(asset["id"])
        assets_by_id[aid] = asset
        tx = float(asset.get("x_ft", 0.0) or 0.0)
        ty = float(asset.get("y_ft", 0.0) or 0.0)
        tz = float(asset.get("z_ft", 0.0) or 0.0)
        rot = float(asset.get("rotation_deg", 0.0) or 0.0)
        xs.append(tx)
        ys.append(ty)

        corr, rl, meas = evaluations[aid]
        color = _asset_color(corr, rl, color_by, max_cr)
        is_selected = highlight_asset_id is not None and aid == highlight_asset_id

        mesh, top_z = _build_equipment_mesh(asset)
        mesh.transform(tx, ty, tz, rot)

        rl_str = f"{rl.remaining_life_yr:.1f} yr" if rl.remaining_life_yr is not None else "> 50 yr"
        meas_str = f"{meas[0]:.2f} mpy" if meas is not None else "N/A"
        alert_summary = (
            ", ".join(a.title for a in corr.alerts if a.severity in {"critical", "warning"})
            or "None"
        )
        hover_text = (
            f"<b>{asset['tag']} — {asset['name']}</b><br>"
            f"Site: {asset['site']} | Type: {asset['equipment_type']}<br>"
            f"Material: {asset['material']} | Status: {rl.status}<br>"
            f"Modeled CR: {corr.modeled_cr_mpy:.2f} mpy | Measured CR: {meas_str}<br>"
            f"Remaining Life: {rl_str}<br>"
            f"P: {asset['pressure_psig']:.0f} psig | T: {asset['temp_f']:.0f} °F | WC: {asset['water_cut_pct']:.0f}%<br>"
            f"Alerts: {alert_summary}"
        )

        fig.add_trace(
            go.Mesh3d(
                x=mesh.x,
                y=mesh.y,
                z=mesh.z,
                i=mesh.i,
                j=mesh.j,
                k=mesh.k,
                color=color,
                opacity=1.0 if (highlight_asset_id is None or is_selected) else 0.62,
                lighting=MESH_LIGHTING,
                lightposition=dict(x=120, y=-80, z=220),
                flatshading=False,
                name=str(asset["tag"]),
                hoverinfo="text",
                hovertext=hover_text,
                showlegend=False,
            )
        )

        # Selection halo ring on ground around active asset
        if is_selected:
            rad = max(float(asset.get("diameter_ft", 6.0) or 6.0), float(asset.get("length_ft", 12.0) or 12.0)) * 0.62
            ring_x = [tx + rad * math.cos(2.0 * math.pi * s / 36) for s in range(37)]
            ring_y = [ty + rad * math.sin(2.0 * math.pi * s / 36) for s in range(37)]
            ring_z = [tz + 0.15] * 37
            fig.add_trace(
                go.Scatter3d(
                    x=ring_x,
                    y=ring_y,
                    z=ring_z,
                    mode="lines",
                    line=dict(color="#111827", width=6),
                    hoverinfo="skip",
                    showlegend=False,
                )
            )

        label_x.append(tx)
        label_y.append(ty)
        label_z.append(tz + top_z + 3.0)
        label_txt.append(str(asset["tag"]))

    # Ground pad surface spanning the filtered fleet
    pad_margin = 18.0
    gx0, gx1 = min(xs) - pad_margin, max(xs) + pad_margin
    gy0, gy1 = min(ys) - pad_margin, max(ys) + pad_margin
    fig.add_trace(
        go.Mesh3d(
            x=[gx0, gx1, gx1, gx0],
            y=[gy0, gy0, gy1, gy1],
            z=[0.0, 0.0, 0.0, 0.0],
            i=[0, 0],
            j=[1, 2],
            k=[2, 3],
            color="#E2E8F0",
            opacity=0.65,
            hoverinfo="skip",
            showlegend=False,
        )
    )

    # Flowline piping connections between visible assets
    if show_piping and connections:
        seen_streams: set[str] = set()
        for conn in connections:
            src = assets_by_id.get(int(conn["from_asset_id"]))
            dst = assets_by_id.get(int(conn["to_asset_id"]))
            if src is None or dst is None:
                continue
            sx, sy, sz = _pipe_center_point(src)
            dx, dy, dz = _pipe_center_point(dst)
            mid_x = (sx + dx) / 2.0
            pipe_z = max(sz, dz) + 0.6
            stream = str(conn.get("fluid_type", "Multiphase"))
            p_color = STREAM_COLORS.get(stream, "#64748B")
            show_leg = stream not in seen_streams
            seen_streams.add(stream)

            fig.add_trace(
                go.Scatter3d(
                    x=[sx, sx, mid_x, mid_x, dx, dx],
                    y=[sy, sy, sy, dy, dy, dy],
                    z=[sz, pipe_z, pipe_z, pipe_z, pipe_z, dz],
                    mode="lines",
                    line=dict(color=p_color, width=5),
                    name=stream,
                    legendgroup=stream,
                    showlegend=show_leg,
                    hoverinfo="text",
                    hovertext=f"{src['tag']} → {dst['tag']}<br>Stream: {stream}<br>{conn.get('notes', '')}",
                )
            )

    if show_labels:
        fig.add_trace(
            go.Scatter3d(
                x=label_x,
                y=label_y,
                z=label_z,
                mode="text",
                text=label_txt,
                textposition="top center",
                textfont=dict(size=12, color="#0F172A"),
                hoverinfo="skip",
                showlegend=False,
            )
        )

    fig.update_layout(
        height=600,
        margin=dict(l=0, r=0, t=24, b=0),
        legend=dict(orientation="h", yanchor="bottom", y=0.98, x=0.02, bgcolor="rgba(255,255,255,0.75)"),
        scene=dict(
            aspectmode="data",
            xaxis=dict(title="East–West (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            yaxis=dict(title="North–South (ft)", backgroundcolor="#F8FAFC", gridcolor="#CBD5E1"),
            zaxis=dict(title="Elevation (ft)", backgroundcolor="#F1F5F9", gridcolor="#CBD5E1"),
            camera=dict(eye=dict(x=1.45, y=-1.55, z=0.85)),
        ),
    )
    return fig


def build_vessel_cutaway(
    asset: Dict[str, Any],
    water_cut_pct: float,
    corr: physics.CorrosionResult,
    rl: physics.RemainingLifeResult,
) -> tuple[go.Figure, str]:
    """Translucent single-asset 3D cutaway showing live fluid bands & corrosion zone.

    Returns (plotly Figure, explanation text of highlighted corrosion zone).
    """
    fig = go.Figure()
    eq_type = str(asset.get("equipment_type", "Bulk Separator"))
    diam = max(1.5, float(asset.get("diameter_ft", 6.0) or 6.0))
    length = max(4.0, float(asset.get("length_ft", 16.0) or 16.0))
    orientation = str(asset.get("orientation", "horizontal") or "horizontal").lower()
    r = diam / 2.0
    wc = min(100.0, max(0.0, water_cut_pct)) / 100.0

    shell_mesh, _ = _build_equipment_mesh(asset)
    shell_color = STATUS_COLORS.get(rl.status, "#64748B")

    # Outer translucent equipment shell
    fig.add_trace(
        go.Mesh3d(
            x=shell_mesh.x,
            y=shell_mesh.y,
            z=shell_mesh.z,
            i=shell_mesh.i,
            j=shell_mesh.j,
            k=shell_mesh.k,
            color=shell_color,
            opacity=0.22,
            lighting=MESH_LIGHTING,
            name=f"{asset['tag']} shell ({rl.status})",
            hoverinfo="text",
            hovertext=f"{asset['tag']} ({eq_type}) — {asset['material']}<br>Status: {rl.status} | CR: {corr.modeled_cr_mpy:.2f} mpy",
        )
    )

    zone_mesh = _MeshBuilder()
    water_mesh = _MeshBuilder()
    oil_mesh = _MeshBuilder()
    zone_note = ""

    if eq_type in {"Storage Tank", "Gun Barrel"} or (eq_type != "Well" and orientation == "vertical"):
        liq_h = length * (0.72 if eq_type == "Gun Barrel" else 0.68)
        if eq_type == "Storage Tank" and water_cut_pct < 15.0:
            # Show realistic thin free-water bottom layer even in stock oil tanks
            water_h = max(0.8, liq_h * max(wc, 0.08))
        else:
            water_h = max(0.6, liq_h * wc) if wc > 0.0 else 0.0
        oil_h = max(0.0, liq_h - water_h)

        inner_r = r * 0.90
        if water_h > 0.05:
            water_mesh.add_cylinder_z(0.0, 0.0, 0.7, 0.7 + water_h, inner_r, segs=24)
        if oil_h > 0.05:
            oil_mesh.add_cylinder_z(0.0, 0.0, 0.7 + water_h, 0.7 + water_h + oil_h, inner_r, segs=24)

        if eq_type == "Gun Barrel":
            iface_z = 0.7 + water_h
            zone_mesh.add_cylinder_z(0.0, 0.0, max(0.8, iface_z - 0.6), iface_z + 0.6, r * 0.97, segs=24, cap_bottom=False, cap_top=False)
            zone_note = "Highlighted zone: oil–water emulsion interface & lower water leg (under-deposit & brine pitting)."
        elif eq_type == "Storage Tank":
            zone_mesh.add_cylinder_z(0.0, 0.0, 0.55, 1.8, r * 0.96, segs=24, cap_bottom=True, cap_top=False)
            zone_note = "Highlighted zone: floor plates / bottom chime (free-water bottom & sludge under-deposit risk)."
        else:
            zone_mesh.add_cylinder_z(0.0, 0.0, 4.0, 5.4, r * 0.96, segs=24, cap_bottom=False, cap_top=False)
            zone_note = "Highlighted zone: lower liquid sump & water-wet shell course."

    elif eq_type == "Well":
        # Highlight choke/first-elbow erosion-corrosion & water-wet lower tree
        h = length
        zone_mesh.add_cylinder_x(r * 0.6, r * 2.5, 0.0, h * 0.67, r * 0.42, segs=16, cap_ends=True)
        water_mesh.add_cylinder_z(0.0, 0.0, 0.9, h * 0.52, r * 0.55, segs=16)
        zone_note = "Highlighted zone: choke & first-elbow impingement (velocity-assisted CO₂/H₂S erosion-corrosion)."

    else:
        # Horizontal separator cutaway: water + oil layers + dominant zone band
        saddle_clear = 3.0 if eq_type == "3-Phase Separator" else 2.2
        cz = saddle_clear + r
        head_d = min(3.2, r * 0.72)
        half_len = max(1.5, (length - 2.0 * head_d) / 2.0)

        liq_total_h = diam * 0.52
        water_h = max(0.35, liq_total_h * wc) if (wc > 0.0 or eq_type == "3-Phase Separator") else 0.0
        oil_h = max(0.0, liq_total_h - water_h)

        # Render schematic horizontal fluid slabs inside vessel bounds
        slab_w = diam * 0.78
        if water_h > 0.05:
            water_mesh.add_box(0.0, 0.0, (cz - r) + water_h / 2.0, half_len * 1.9, slab_w, water_h)
        if oil_h > 0.05:
            oil_mesh.add_box(0.0, 0.0, (cz - r) + water_h + oil_h / 2.0, half_len * 1.9, slab_w * 0.96, oil_h)

        if eq_type == "3-Phase Separator":
            # Highlight water boot + bottom shell
            boot_x = half_len * 0.35
            boot_r = max(0.95, r * 0.42)
            zone_mesh.add_cylinder_z(boot_x, 0.0, 0.35, cz - r * 0.5, boot_r, segs=18)
            zone_mesh.add_box(0.0, 0.0, cz - r + 0.35, half_len * 1.92, diam * 0.55, 0.5)
            zone_note = "Highlighted zone: water boot & bottom weir area (100% water-wet; check Cl⁻-SCC / pitting)."
        elif eq_type == "2-Phase Separator":
            # Highlight 12 o'clock wet-gas condensation zone + 6 o'clock sump
            zone_mesh.add_box(0.0, 0.0, cz + r - 0.3, half_len * 1.85, diam * 0.45, 0.45)
            zone_mesh.add_box(0.0, 0.0, cz - r + 0.3, half_len * 1.85, diam * 0.5, 0.45)
            zone_note = "Highlighted zones: 12 o'clock wet-gas condensation & 6 o'clock liquid sump."
        else:
            zone_mesh.add_box(-half_len * 0.55, 0.0, cz - r + 0.45, half_len * 0.75, diam * 0.62, 0.7)
            zone_note = "Highlighted zone: inlet impingement & 6 o'clock sand/water settling band."

    if water_mesh.x:
        fig.add_trace(
            go.Mesh3d(
                x=water_mesh.x,
                y=water_mesh.y,
                z=water_mesh.z,
                i=water_mesh.i,
                j=water_mesh.j,
                k=water_mesh.k,
                color="#0EA5E9",
                opacity=0.68,
                name="Produced Water",
                hoverinfo="text",
                hovertext=f"Produced Water layer (bulk WC = {water_cut_pct:.0f}%)",
            )
        )

    if oil_mesh.x:
        fig.add_trace(
            go.Mesh3d(
                x=oil_mesh.x,
                y=oil_mesh.y,
                z=oil_mesh.z,
                i=oil_mesh.i,
                j=oil_mesh.j,
                k=oil_mesh.k,
                color="#92400E",
                opacity=0.62,
                name="Crude Oil",
                hoverinfo="text",
                hovertext="Crude Oil layer",
            )
        )

    if zone_mesh.x:
        fig.add_trace(
            go.Mesh3d(
                x=zone_mesh.x,
                y=zone_mesh.y,
                z=zone_mesh.z,
                i=zone_mesh.i,
                j=zone_mesh.j,
                k=zone_mesh.k,
                color="#EF4444",
                opacity=0.78,
                name="Primary Corrosion Zone",
                hoverinfo="text",
                hovertext=zone_note,
            )
        )

    fig.update_layout(
        height=380,
        margin=dict(l=0, r=0, t=12, b=0),
        legend=dict(orientation="h", yanchor="bottom", y=0.98, x=0.02, bgcolor="rgba(255,255,255,0.78)"),
        scene=dict(
            aspectmode="data",
            xaxis=dict(title="Length (ft)", showbackground=False),
            yaxis=dict(title="Width (ft)", showbackground=False),
            zaxis=dict(title="Height (ft)", showbackground=False),
            camera=dict(eye=dict(x=1.55, y=-1.65, z=0.85)),
        ),
    )
    return fig, zone_note
