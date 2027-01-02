"""Synced P&ID-style 2D Process Flow Diagram (PFD) wrapper & payload builder."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import streamlit.components.v1 as components

PROJECT_ROOT = Path(__file__).resolve().parent
PFD_COMPONENT_DIR = PROJECT_ROOT / "pfd_component"

_PFD_COMPONENT = components.declare_component(
    "oilfield_pfd_schematic",
    path=str(PFD_COMPONENT_DIR),
)

STATUS_COLORS: Dict[str, str] = {
    "Retire / Below t_min": "#8B0000",
    "Critical": "#DC2626",
    "Watch": "#D97706",
    "Healthy": "#0D9488",
}

PHASE_COLORS: Dict[str, str] = {
    "Multiphase": "#475569",
    "Crude Oil": "#15803D",
    "Produced Water": "#0284C7",
    "Wet Gas": "#CA8A04",
}


def _compute_topo_positions(
    assets: Sequence[Dict[str, Any]],
    connections: Sequence[Dict[str, Any]],
) -> Dict[int, Tuple[float, float]]:
    """Assign crisp left-to-right SVG coordinates using topological layers."""
    ids = [int(a["id"]) for a in assets]
    id_set = set(ids)
    indeg: Dict[int, int] = {aid: 0 for aid in ids}
    adj: Dict[int, List[int]] = defaultdict(list)

    for c in connections:
        u = c.get("from_asset_id")
        v = c.get("to_asset_id")
        if u is None or v is None:
            continue
        ui, vi = int(u), int(v)
        if ui in id_set and vi in id_set and ui != vi:
            adj[ui].append(vi)
            indeg[vi] += 1

    # Longest-path layer assignment with cycle cap
    layer: Dict[int, int] = {aid: 0 for aid in ids}
    q = deque(sorted(aid for aid, d in indeg.items() if d == 0))
    visited = 0
    while q and visited < len(ids) * 4:
        u = q.popleft()
        visited += 1
        for v in adj[u]:
            if layer[v] < layer[u] + 1:
                layer[v] = min(10, layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    by_layer: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for a in assets:
        by_layer[layer[int(a["id"])]].append(a)

    # Sort within each column by y_ft so visual layout echoes the 3D pad!
    col_keys = sorted(by_layer.keys())
    col_spacing = 195.0
    row_spacing = 128.0
    margin_x = 96.0
    margin_y = 84.0

    max_rows = max((len(by_layer[k]) for k in col_keys), default=1)
    total_h = max(320.0, (max_rows - 1) * row_spacing + 2.0 * margin_y)

    pos: Dict[int, Tuple[float, float]] = {}
    for ci, ck in enumerate(col_keys):
        items = sorted(by_layer[ck], key=lambda a: (float(a.get("y_ft", 0.0) or 0.0), str(a.get("tag", ""))))
        col_h = (len(items) - 1) * row_spacing
        y_start = (total_h - col_h) / 2.0
        for ri, a in enumerate(items):
            pos[int(a["id"])] = (round(margin_x + ci * col_spacing, 1), round(y_start + ri * row_spacing, 1))
    return pos


def build_pfd_payload(
    assets: Sequence[Dict[str, Any]],
    connections: Sequence[Dict[str, Any]],
    solution: Any,
    contour_mode: str = "Realistic PBR + Flow",
    selected_entity: Optional[Dict[str, Any]] = None,
    experience_mode: str = "Operator",
    height: int = 430,
) -> Dict[str, Any]:
    """Build JSON payload for the interactive SVG 2D PFD schematic."""
    ids = {int(a["id"]) for a in assets}
    visible_conns = [
        c for c in connections
        if c.get("from_asset_id") is not None
        and c.get("to_asset_id") is not None
        and int(c["from_asset_id"]) in ids
        and int(c["to_asset_id"]) in ids
    ]
    positions = _compute_topo_positions(assets, visible_conns)

    sel_kind = selected_entity.get("kind") if selected_entity else None
    sel_id = int(selected_entity["id"]) if (selected_entity and selected_entity.get("id") is not None) else None

    nodes: List[Dict[str, Any]] = []
    max_x = 400.0
    max_y = 320.0
    for a in assets:
        aid = int(a["id"])
        px, py = positions.get(aid, (100.0, 100.0))
        max_x = max(max_x, px + 115.0)
        max_y = max(max_y, py + 95.0)
        ns = solution.nodes.get(aid)
        if ns is not None:
            eq_type = ns.equipment_type
            is_sink = eq_type in {"Sales Oil (LACT)", "Gas Sales", "Flare", "Water Disposal (SWD)"}
            st_in = ns.stream_in if is_sink else ns.stream_out
            p_psig = round(float(ns.stream_out.pressure_psig if ns.is_propagated else a.get("pressure_psig", 0.0)), 1)
            oil = round(float(st_in.oil_bpd), 0)
            wat = round(float(st_in.water_bpd), 0)
            gas = round(float(st_in.gas_mcfd), 0)
            wc = round(float(st_in.water_cut_pct), 0)
            cr = round(float(ns.remaining_life.governing_cr_mpy), 1)
            rl_str = f"{ns.remaining_life.remaining_life_yr:.1f} yr" if ns.remaining_life.remaining_life_yr is not None else ">50 yr"
            status = str(ns.remaining_life.status)
            sizing_status = ns.sizing.status if ns.sizing else ""
            o2_ppb = round(float(ns.stream_out.dissolved_o2_ppb), 0)
            inhib = round(float(ns.stream_out.inhibitor_efficiency_pct), 0)
        else:
            eq_type = str(a["equipment_type"])
            p_psig = round(float(a.get("pressure_psig", 0.0) or 0.0), 1)
            oil = round(float(a.get("oil_bpd", 0.0) or 0.0), 0)
            wat = round(float(a.get("water_bpd", 0.0) or 0.0), 0)
            gas = round(float(a.get("gas_mcfd", 0.0) or 0.0), 0)
            wc = round(float(a.get("water_cut_pct", 0.0) or 0.0), 0)
            cr = 0.0
            rl_str = "N/A"
            status = "Healthy"
            sizing_status = ""
            o2_ppb = 0.0
            inhib = 0.0

        nodes.append(
            {
                "id": aid,
                "tag": str(a["tag"]),
                "name": str(a["name"]),
                "type": eq_type,
                "lift_type": str(a.get("lift_type", "Flowing") or "Flowing"),
                "x": px,
                "y": py,
                "pressure_psig": p_psig,
                "oil_bpd": oil,
                "water_bpd": wat,
                "gas_mcfd": gas,
                "water_cut_pct": wc,
                "cr_mpy": cr,
                "rl_str": rl_str,
                "status": status,
                "status_color": STATUS_COLORS.get(status, "#64748B"),
                "sizing_status": sizing_status,
                "gas_blanketed": bool(int(a.get("gas_blanketed", 1) if a.get("gas_blanketed") is not None else 1)),
                "o2_ppb": o2_ppb,
                "inhibitor_pct": inhib,
                "selected": sel_kind == "asset" and sel_id == aid,
            }
        )

    edges: List[Dict[str, Any]] = []
    for c in visible_conns:
        cid = int(c["id"])
        ps = solution.pipes.get(cid)
        if ps is not None:
            v_open = bool(ps.valve_open)
            p_tag = ps.pipe_tag
            fluid = ps.design_phase or ps.fluid_type
            v_mix = round(float(ps.hydraulics.v_mix_fps), 1)
            ero_pct = round(float(ps.hydraulics.erosion_ratio) * 100.0, 0)
            cr_max = round(max(float(ps.corrosion.modeled_cr_mpy), float(ps.corrosion.elbow_cr_mpy), float(ps.corrosion.tol_cr_mpy)), 1)
            p_in = round(float(ps.hydraulics.p_in_psig), 1)
            p_out = round(float(ps.hydraulics.p_out_psig), 1)
            nps = ps.hydraulics.geom.nps_in
            oil = round(float(ps.stream.oil_bpd), 0)
            wat = round(float(ps.stream.water_bpd), 0)
            gas = round(float(ps.stream.gas_mcfd), 0)
            rl_status = str(ps.remaining_life.status)
        else:
            v_open = bool(int(c.get("valve_open", 1) if c.get("valve_open") is not None else 1))
            p_tag = str(c.get("pipe_tag", "") or f"P-{cid:03d}")
            fluid = str(c.get("fluid_type", "Multiphase"))
            v_mix = ero_pct = cr_max = p_in = p_out = oil = wat = gas = 0.0
            nps = float(c.get("nps_in", 4.0) or 4.0)
            rl_status = "Healthy"

        if not v_open:
            edge_color = "#94A3B8"
        elif contour_mode == "Corrosion Rate (mpy)":
            edge_color = "#DC2626" if cr_max >= 20 else ("#D97706" if cr_max >= 8 else "#0D9488")
        elif contour_mode == "Velocity / API 14E (%)":
            edge_color = "#DC2626" if ero_pct >= 100 else ("#D97706" if ero_pct >= 75 else "#0D9488")
        elif contour_mode == "Pressure (psig)":
            edge_color = "#DC2626" if p_in >= 250 else ("#2563EB" if p_in >= 80 else "#0284C7")
        else:
            edge_color = PHASE_COLORS.get(fluid, "#475569")

        edges.append(
            {
                "id": cid,
                "pipe_tag": p_tag,
                "from_id": int(c["from_asset_id"]),
                "to_id": int(c["to_asset_id"]),
                "fluid": fluid,
                "nps_in": nps,
                "valve_open": v_open,
                "color": edge_color,
                "v_mix": v_mix,
                "ero_pct": ero_pct,
                "cr_max": cr_max,
                "p_in": p_in,
                "p_out": p_out,
                "oil_bpd": oil,
                "water_bpd": wat,
                "gas_mcfd": gas,
                "status": rl_status,
                "selected": sel_kind == "pipe" and sel_id == cid,
            }
        )

    state_hash = hashlib.md5(
        json.dumps(
            {
                "n": [(x["id"], x["pressure_psig"], x["cr_mpy"], x["status"], x["selected"], x["oil_bpd"], x["water_bpd"], x["gas_mcfd"]) for x in nodes],
                "e": [(x["id"], x["valve_open"], x["color"], x["v_mix"], x["cr_max"], x["selected"]) for x in edges],
                "m": contour_mode,
                "exp": experience_mode,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    return {
        "nodes": nodes,
        "edges": edges,
        "width": max(760.0, round(max_x, 0)),
        "height": max(340.0, round(max_y, 0)),
        "frameHeight": int(height),
        "contourMode": contour_mode,
        "experienceMode": experience_mode,
        "stateHash": state_hash,
    }


def render_pfd_schematic(
    assets: Sequence[Dict[str, Any]],
    connections: Sequence[Dict[str, Any]],
    solution: Any,
    contour_mode: str = "Realistic PBR + Flow",
    selected_entity: Optional[Dict[str, Any]] = None,
    experience_mode: str = "Operator",
    height: int = 430,
    key: str = "oilfield_pfd_main",
) -> Optional[Dict[str, Any]]:
    """Render the interactive P&ID-style 2D PFD schematic inside Streamlit."""
    payload = build_pfd_payload(
        assets=assets,
        connections=connections,
        solution=solution,
        contour_mode=contour_mode,
        selected_entity=selected_entity,
        experience_mode=experience_mode,
        height=height,
    )
    return _PFD_COMPONENT(payload=payload, default=None, key=key)
