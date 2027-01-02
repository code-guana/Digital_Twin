"""Steady-state source-driven facility flow network solver.

Pure Python module (imports only stdlib + `hydraulics` + `physics` — zero
Streamlit, Plotly, or database imports) so it can be unit-tested, called
directly by Streamlit, and exposed through FastAPI (`api.py`).

Propagation model:
    1. Source nodes (Wells with `not is_shut_in`, or `is_source == 1`) inject
       oil (bbl/d), water (bbl/d), gas (Mcf/d), tubing pressure (psig),
       temperature (°F + delta_t_f), fluid chemistry, sand, O2, and inhibitor.
    2. Chemical Injection Skids propagate filming-amine inhibitor efficiency
       downstream without adding bulk hydrocarbon volume.
    3. Multi-inlet nodes (Manifolds, Separators, Tanks, etc.) commingle incoming
       streams using volume/gas-weighted mixing, exact H+ molar pH blending,
       and minimum arriving pressure (flagging pressure-mismatch warnings).
    4. Active node transforms:
         - Transfer Pump: applies +delta_p_psig & +delta_t_f
         - Choke / Heater: applies -abs(delta_p_psig) & +delta_t_f
         - Unblanketed Tank / Gun Barrel / SWD: adds >= 200 ppb O2 ingress
           (or explicit `dissolved_o2_ppb` if higher) and passes it downstream!
    5. Phase splitting at Separators / Gun Barrels:
         - 3-Phase / Test / Bulk Separator & Gun Barrel split gas -> Wet Gas
           outlets, oil -> Crude Oil outlets, water -> Produced Water outlets
           (or pass multiphase if connected to a Multiphase outlet).
         - 2-Phase Separator splits gas -> Wet Gas, oil+water -> liquid outlets.
         - Parallel outlets of the same phase split by `split_pct` (normalized)
           or equally when `split_pct == 0`.
    6. Every active pipe deducts calculated Darcy-Weisbach + fitting + elevation
       ΔP, flags backpressure mismatches if arrival P < downstream vessel target
       P, evaluates API RP 14E / shear / Barlow stress, and runs straight + elbow
       + TOL + MIC + O2 corrosion & API 570 remaining life.
    7. Isolated nodes (no open incoming pipes and not shut-in sources) fall back
       cleanly to their stored DB conditions (`is_propagated=False`).
"""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import hydraulics
import physics

SEPARATOR_3P_TYPES = {"3-Phase Separator", "Test Separator", "Bulk Separator", "Gun Barrel"}
SEPARATOR_2P_TYPES = {"2-Phase Separator"}
SINK_TYPES = {"Sales Oil (LACT)", "Gas Sales", "Flare", "Water Disposal (SWD)"}
CHEM_TYPES = {"Chemical Injection Skid"}
O2_VULNERABLE_TYPES = {"Storage Tank", "Gun Barrel", "Water Disposal (SWD)"}


@dataclass(frozen=True)
class StreamState:
    """Commingled or separated fluid stream snapshot."""

    oil_bpd: float = 0.0
    water_bpd: float = 0.0
    gas_mcfd: float = 0.0
    pressure_psig: float = 0.0
    temp_f: float = 100.0
    co2_mol_pct: float = 0.0
    h2s_ppm: float = 0.0
    chloride_ppm: float = 0.0
    ph: float = 6.5
    api_gravity: float = 35.0
    gas_sg: float = 0.70
    water_sg: float = 1.07
    sand_lb_per_1000bbl: float = 0.0
    dissolved_o2_ppb: float = 0.0
    inhibitor_efficiency_pct: float = 0.0
    source_tags: Tuple[str, ...] = ()

    @property
    def liquid_bpd(self) -> float:
        return self.oil_bpd + self.water_bpd

    @property
    def water_cut_pct(self) -> float:
        liq = self.liquid_bpd
        return (self.water_bpd / liq * 100.0) if liq > 1e-9 else 0.0

    @property
    def has_flow(self) -> bool:
        return (self.oil_bpd + self.water_bpd + self.gas_mcfd) > 1e-6


@dataclass(frozen=True)
class NodeFlowState:
    """Solved hydraulic, process, corrosion, and sizing state for one asset."""

    asset_id: int
    tag: str
    site: str
    equipment_type: str
    is_propagated: bool
    is_source: bool
    is_shut_in: bool
    stream_in: StreamState
    stream_out: StreamState
    target_pressure_psig: float
    pressure_mismatch_psi: float
    corrosion: physics.CorrosionResult
    remaining_life: physics.RemainingLifeResult
    measured_cr: Optional[Tuple[float, float, str, str]]
    sizing: Optional[hydraulics.SeparatorSizingResult]
    unrouted_oil_bpd: float = 0.0
    unrouted_water_bpd: float = 0.0
    unrouted_gas_mcfd: float = 0.0
    network_warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class PipeFlowState:
    """Solved flow, hydraulics, stress, corrosion, and RL state for one pipe."""

    connection_id: int
    pipe_tag: str
    from_asset_id: Optional[int]
    to_asset_id: Optional[int]
    from_tag: str
    to_tag: str
    fluid_type: str
    design_phase: str
    valve_open: bool
    stream: StreamState
    points_ft: List[List[float]]
    hydraulics: hydraulics.PipeHydraulicsResult
    corrosion: physics.CorrosionResult
    remaining_life: physics.RemainingLifeResult
    backpressure_deficit_psi: float = 0.0
    network_warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class FacilitySummary:
    """Mass-balance and integrity roll-up across the solved network."""

    total_oil_produced_bpd: float
    total_water_produced_bpd: float
    total_gas_produced_mcfd: float
    total_oil_delivered_bpd: float
    total_water_delivered_bpd: float
    total_gas_delivered_mcfd: float
    oil_unrouted_bpd: float
    water_unrouted_bpd: float
    gas_unrouted_mcfd: float
    mass_balance_error_pct: float
    worst_vessel_tag: Optional[str]
    worst_vessel_cr_mpy: float
    worst_pipe_tag: Optional[str]
    worst_pipe_cr_mpy: float
    critical_nodes: int
    critical_pipes: int
    warning_count: int


@dataclass(frozen=True)
class FacilitySolution:
    """Complete solved steady-state digital twin snapshot."""

    nodes: Dict[int, NodeFlowState]
    pipes: Dict[int, PipeFlowState]
    summary: FacilitySummary


def _parse_waypoints(raw: Any) -> List[List[float]]:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def _pipe_points_ft(
    conn: Dict[str, Any],
    assets_by_id: Dict[int, Dict[str, Any]],
) -> List[List[float]]:
    wps = _parse_waypoints(conn.get("waypoints_json"))
    pts: List[List[float]] = []
    for p in wps:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append([float(p[0]), float(p[1]), float(p[2]) if len(p) >= 3 else 0.0])

    src_id = conn.get("from_asset_id")
    dst_id = conn.get("to_asset_id")
    if pts:
        if src_id is not None and int(src_id) in assets_by_id:
            a = assets_by_id[int(src_id)]
            start = [float(a.get("x_ft", 0.0)), float(a.get("y_ft", 0.0)), float(a.get("z_ft", 0.0))]
            if math.dist(pts[0], start) > 0.5:
                pts.insert(0, start)
        if dst_id is not None and int(dst_id) in assets_by_id:
            b = assets_by_id[int(dst_id)]
            end = [float(b.get("x_ft", 0.0)), float(b.get("y_ft", 0.0)), float(b.get("z_ft", 0.0))]
            if math.dist(pts[-1], end) > 0.5:
                pts.append(end)
        return pts

    if src_id is not None and dst_id is not None:
        a = assets_by_id.get(int(src_id))
        b = assets_by_id.get(int(dst_id))
        if a and b:
            return [
                [float(a.get("x_ft", 0.0)), float(a.get("y_ft", 0.0)), float(a.get("z_ft", 0.0))],
                [float(b.get("x_ft", 0.0)), float(b.get("y_ft", 0.0)), float(b.get("z_ft", 0.0))],
            ]
    return []


def _stream_from_asset(asset: Dict[str, Any]) -> StreamState:
    oil = float(asset.get("oil_bpd", 0.0) or 0.0)
    wat = float(asset.get("water_bpd", 0.0) or 0.0)
    gas_m = float(asset.get("gas_mcfd", 0.0) or 0.0)
    # Fallback to legacy fields if oil/water/gas weren't populated yet
    if oil == 0.0 and wat == 0.0 and float(asset.get("flow_bpd", 0.0) or 0.0) > 0.0:
        liq = float(asset["flow_bpd"])
        wc = min(100.0, max(0.0, float(asset.get("water_cut_pct", 50.0) or 0.0)))
        oil = liq * (1.0 - wc / 100.0)
        wat = liq * (wc / 100.0)
    if gas_m == 0.0 and float(asset.get("gas_mmscfd", 0.0) or 0.0) > 0.0:
        gas_m = float(asset["gas_mmscfd"]) * 1000.0

    is_well = str(asset.get("equipment_type", "")) == "Well"
    temp = float(asset.get("temp_f", 100.0) or 100.0)
    if is_well:
        temp += float(asset.get("delta_t_f", 0.0) or 0.0)

    return StreamState(
        oil_bpd=max(0.0, oil),
        water_bpd=max(0.0, wat),
        gas_mcfd=max(0.0, gas_m),
        pressure_psig=max(0.0, float(asset.get("pressure_psig", 0.0) or 0.0)),
        temp_f=temp,
        co2_mol_pct=max(0.0, float(asset.get("co2_mol_pct", 0.0) or 0.0)),
        h2s_ppm=max(0.0, float(asset.get("h2s_ppm", 0.0) or 0.0)),
        chloride_ppm=max(0.0, float(asset.get("chloride_ppm", 0.0) or 0.0)),
        ph=min(12.0, max(1.0, float(asset.get("ph", 6.5) or 6.5))),
        api_gravity=float(asset.get("api_gravity", 35.0) or 35.0),
        gas_sg=float(asset.get("gas_sg", 0.70) or 0.70),
        water_sg=float(asset.get("water_sg", 1.07) or 1.07),
        sand_lb_per_1000bbl=max(0.0, float(asset.get("sand_lb_per_1000bbl", 0.0) or 0.0)),
        dissolved_o2_ppb=max(0.0, float(asset.get("dissolved_o2_ppb", 0.0) or 0.0)),
        inhibitor_efficiency_pct=min(95.0, max(0.0, float(asset.get("inhibitor_efficiency_pct", 0.0) or 0.0))),
        source_tags=(str(asset.get("tag", "")),),
    )


def _mix_streams(streams: Sequence[StreamState]) -> Tuple[StreamState, List[str]]:
    """Commingling rules: volume/gas weights, exact H+ molar pH, min header P."""
    warnings: List[str] = []
    if not streams:
        return StreamState(), warnings

    active = [s for s in streams if s.has_flow]
    # Collect max chemical inhibitor efficiency even from zero-flow chemical skids
    chem_inhib = max((s.inhibitor_efficiency_pct for s in streams), default=0.0)
    chem_tags = [t for s in streams if not s.has_flow and s.inhibitor_efficiency_pct > 0 for t in s.source_tags]

    if not active:
        # Only inhibitor skid(s) or shut-in lines arriving
        max_p = max(s.pressure_psig for s in streams)
        avg_t = sum(s.temp_f for s in streams) / len(streams)
        return StreamState(pressure_psig=max_p, temp_f=avg_t, inhibitor_efficiency_pct=chem_inhib, source_tags=tuple(chem_tags)), warnings

    tot_oil = sum(s.oil_bpd for s in active)
    tot_wat = sum(s.water_bpd for s in active)
    tot_gas = sum(s.gas_mcfd for s in active)
    tot_liq = tot_oil + tot_wat
    tot_vol_equiv = tot_liq + tot_gas * 0.5  # gentle thermal blend weight for gas-only streams

    def _wavg(vals: Sequence[float], weights: Sequence[float], fallback: float) -> float:
        wsum = sum(weights)
        if wsum <= 1e-12:
            return fallback
        return sum(v * w for v, w in zip(vals, weights)) / wsum

    # Temperature & tags
    t_weights = [s.liquid_bpd + s.gas_mcfd * 0.5 for s in active]
    temp_f = _wavg([s.temp_f for s in active], t_weights, active[0].temp_f)

    # Pressures: lowest arriving active stream governs commingled header
    pressures = [s.pressure_psig for s in active]
    p_min = min(pressures)
    p_max = max(pressures)
    if (p_max - p_min) > 25.0:
        warnings.append(
            f"Commingled streams have a {p_max - p_min:.0f} psi pressure difference "
            f"({p_min:.0f}–{p_max:.0f} psig); lowest arrival ({p_min:.0f} psig) governs header."
        )

    # Gas-weighted CO2 / H2S / gas_sg (fallback to liquid weight when gas == 0)
    gas_weights = [s.gas_mcfd for s in active] if tot_gas > 1e-6 else t_weights
    co2 = _wavg([s.co2_mol_pct for s in active], gas_weights, 0.0)
    h2s = _wavg([s.h2s_ppm for s in active], gas_weights, 0.0)
    gas_sg = _wavg([s.gas_sg for s in active], gas_weights, 0.70)

    # Water-weighted chloride / water_sg / O2 / exact H+ molar pH blend
    wat_weights = [s.water_bpd for s in active] if tot_wat > 1e-6 else ([s.liquid_bpd for s in active] if tot_liq > 1e-6 else t_weights)
    cl_ppm = _wavg([s.chloride_ppm for s in active], wat_weights, 0.0)
    water_sg = _wavg([s.water_sg for s in active], wat_weights, 1.07)
    o2_ppb = _wavg([s.dissolved_o2_ppb for s in active], wat_weights, 0.0)

    wsum_ph = sum(wat_weights)
    if wsum_ph > 1e-12:
        h_conc = sum(w * (10.0 ** (-max(1.0, min(12.0, s.ph)))) for s, w in zip(active, wat_weights)) / wsum_ph
        ph = -math.log10(max(1e-12, h_conc))
    else:
        ph = 6.5

    # Oil-weighted API gravity
    oil_weights = [s.oil_bpd for s in active] if tot_oil > 1e-6 else t_weights
    api_g = _wavg([s.api_gravity for s in active], oil_weights, 35.0)

    # Liquid-weighted sand
    liq_weights = [s.liquid_bpd for s in active] if tot_liq > 1e-6 else t_weights
    sand = _wavg([s.sand_lb_per_1000bbl for s in active], liq_weights, 0.0)

    # Combine inhibitor: chemical skid injection overrides/augments active streams via max uptime efficiency
    inhib_active = _wavg([s.inhibitor_efficiency_pct for s in active], t_weights, 0.0)
    inhib = max(inhib_active, chem_inhib)

    tags: List[str] = []
    for s in active:
        for t in s.source_tags:
            if t and t not in tags:
                tags.append(t)
    for t in chem_tags:
        if t and t not in tags:
            tags.append(t)

    _ = tot_vol_equiv
    return StreamState(
        oil_bpd=round(tot_oil, 4),
        water_bpd=round(tot_wat, 4),
        gas_mcfd=round(tot_gas, 4),
        pressure_psig=round(p_min, 3),
        temp_f=round(temp_f, 2),
        co2_mol_pct=round(co2, 4),
        h2s_ppm=round(h2s, 2),
        chloride_ppm=round(cl_ppm, 1),
        ph=round(ph, 3),
        api_gravity=round(api_g, 2),
        gas_sg=round(gas_sg, 3),
        water_sg=round(water_sg, 3),
        sand_lb_per_1000bbl=round(sand, 2),
        dissolved_o2_ppb=round(o2_ppb, 1),
        inhibitor_efficiency_pct=round(min(95.0, inhib), 2),
        source_tags=tuple(tags),
    ), warnings


def _pipe_phase(conn: Dict[str, Any]) -> str:
    dp = str(conn.get("design_phase", "") or "").strip()
    if dp and dp.lower() != "auto":
        return dp
    return str(conn.get("fluid_type", "Multiphase") or "Multiphase")


def _allocate_weights(conns: List[Dict[str, Any]]) -> List[float]:
    raw = [max(0.0, float(c.get("split_pct", 0.0) or 0.0)) for c in conns]
    total = sum(raw)
    if total > 1e-9:
        return [w / total for w in raw]
    n = len(conns)
    return [1.0 / n] * n if n > 0 else []


def _split_outgoing_streams(
    eq_type: str,
    out_stream: StreamState,
    open_out_conns: List[Dict[str, Any]],
) -> Tuple[Dict[int, StreamState], float, float, float]:
    """Allocate a node's outlet stream across its open outgoing pipes.

    Returns (conn_id -> StreamState, unrouted_oil, unrouted_water, unrouted_gas).
    """
    if not open_out_conns:
        # Sinks intentionally absorb all arriving flow with zero "unrouted" error
        if eq_type in SINK_TYPES:
            return {}, 0.0, 0.0, 0.0
        return {}, out_stream.oil_bpd, out_stream.water_bpd, out_stream.gas_mcfd

    if not out_stream.has_flow:
        # Still forward inhibitor efficiency (e.g. Chemical Injection Skid -> Manifold)
        if out_stream.inhibitor_efficiency_pct > 0.0 or eq_type in CHEM_TYPES:
            return {int(c["id"]): out_stream for c in open_out_conns}, 0.0, 0.0, 0.0
        return {int(c["id"]): StreamState(pressure_psig=out_stream.pressure_psig, temp_f=out_stream.temp_f) for c in open_out_conns}, 0.0, 0.0, 0.0

    # Chemical injection skid: send metadata only
    if eq_type in CHEM_TYPES:
        return {int(c["id"]): out_stream for c in open_out_conns}, 0.0, 0.0, 0.0

    assigned: Dict[int, StreamState] = {}
    un_oil = 0.0
    un_wat = 0.0
    un_gas = 0.0

    if eq_type in SEPARATOR_3P_TYPES:
        gas_conns = [c for c in open_out_conns if _pipe_phase(c) == "Wet Gas"]
        oil_conns = [c for c in open_out_conns if _pipe_phase(c) == "Crude Oil"]
        wat_conns = [c for c in open_out_conns if _pipe_phase(c) == "Produced Water"]
        multi_conns = [c for c in open_out_conns if _pipe_phase(c) not in {"Wet Gas", "Crude Oil", "Produced Water"}]

        # If ONLY multiphase outlets exist (e.g., legacy TS-401 -> BK-501), pass full stream through
        if multi_conns and not (gas_conns or oil_conns or wat_conns):
            for c, w in zip(multi_conns, _allocate_weights(multi_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{
                        **out_stream.__dict__,
                        "oil_bpd": round(out_stream.oil_bpd * w, 4),
                        "water_bpd": round(out_stream.water_bpd * w, 4),
                        "gas_mcfd": round(out_stream.gas_mcfd * w, 4),
                    }
                )
            return assigned, 0.0, 0.0, 0.0

        # Dedicated phase splits
        if gas_conns and out_stream.gas_mcfd > 0:
            for c, w in zip(gas_conns, _allocate_weights(gas_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{**out_stream.__dict__, "oil_bpd": 0.0, "water_bpd": 0.0, "gas_mcfd": round(out_stream.gas_mcfd * w, 4), "sand_lb_per_1000bbl": 0.0, "dissolved_o2_ppb": 0.0}
                )
        elif out_stream.gas_mcfd > 1e-6:
            un_gas = out_stream.gas_mcfd

        if oil_conns and out_stream.oil_bpd > 0:
            for c, w in zip(oil_conns, _allocate_weights(oil_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{**out_stream.__dict__, "oil_bpd": round(out_stream.oil_bpd * w, 4), "water_bpd": 0.0, "gas_mcfd": 0.0, "dissolved_o2_ppb": 0.0}
                )
        elif multi_conns and out_stream.oil_bpd > 1e-6:
            # Put remaining oil (+ unrouted water) into multiphase outlet
            for c, w in zip(multi_conns, _allocate_weights(multi_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{
                        **out_stream.__dict__,
                        "oil_bpd": round(out_stream.oil_bpd * w, 4),
                        "water_bpd": round((out_stream.water_bpd if not wat_conns else 0.0) * w, 4),
                        "gas_mcfd": round((out_stream.gas_mcfd if not gas_conns else 0.0) * w, 4),
                    }
                )
            un_gas = 0.0
            un_oil = 0.0
            un_wat = 0.0 if not wat_conns else 0.0
        elif out_stream.oil_bpd > 1e-6:
            un_oil = out_stream.oil_bpd

        if wat_conns and out_stream.water_bpd > 0:
            for c, w in zip(wat_conns, _allocate_weights(wat_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{**out_stream.__dict__, "oil_bpd": 0.0, "water_bpd": round(out_stream.water_bpd * w, 4), "gas_mcfd": 0.0}
                )
        elif not multi_conns and out_stream.water_bpd > 1e-6:
            un_wat = out_stream.water_bpd

        return assigned, round(un_oil, 4), round(un_wat, 4), round(un_gas, 4)

    if eq_type in SEPARATOR_2P_TYPES:
        gas_conns = [c for c in open_out_conns if _pipe_phase(c) == "Wet Gas"]
        liq_conns = [c for c in open_out_conns if _pipe_phase(c) != "Wet Gas"]
        if gas_conns and out_stream.gas_mcfd > 0:
            for c, w in zip(gas_conns, _allocate_weights(gas_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{**out_stream.__dict__, "oil_bpd": 0.0, "water_bpd": 0.0, "gas_mcfd": round(out_stream.gas_mcfd * w, 4)}
                )
        elif out_stream.gas_mcfd > 1e-6:
            un_gas = out_stream.gas_mcfd

        if liq_conns:
            pass_gas = 0.0 if gas_conns else out_stream.gas_mcfd
            if pass_gas > 0:
                un_gas = 0.0
            for c, w in zip(liq_conns, _allocate_weights(liq_conns)):
                assigned[int(c["id"])] = StreamState(
                    **{
                        **out_stream.__dict__,
                        "oil_bpd": round(out_stream.oil_bpd * w, 4),
                        "water_bpd": round(out_stream.water_bpd * w, 4),
                        "gas_mcfd": round(pass_gas * w, 4),
                    }
                )
        elif out_stream.liquid_bpd > 1e-6:
            un_oil = out_stream.oil_bpd
            un_wat = out_stream.water_bpd
        return assigned, round(un_oil, 4), round(un_wat, 4), round(un_gas, 4)

    # Non-separator pass-through (Well, Manifold, Storage Tank, Pump, Choke/Heater)
    for c, w in zip(open_out_conns, _allocate_weights(open_out_conns)):
        assigned[int(c["id"])] = StreamState(
            **{
                **out_stream.__dict__,
                "oil_bpd": round(out_stream.oil_bpd * w, 4),
                "water_bpd": round(out_stream.water_bpd * w, 4),
                "gas_mcfd": round(out_stream.gas_mcfd * w, 4),
            }
        )
    return assigned, 0.0, 0.0, 0.0


def _topological_order(
    asset_ids: List[int],
    open_conns: List[Dict[str, Any]],
) -> List[int]:
    """Kahn topological sort with deterministic cycle fallback."""
    id_set = set(asset_ids)
    indeg: Dict[int, int] = {aid: 0 for aid in asset_ids}
    adj: Dict[int, List[int]] = {aid: [] for aid in asset_ids}
    for c in open_conns:
        u = c.get("from_asset_id")
        v = c.get("to_asset_id")
        if u is None or v is None:
            continue
        ui, vi = int(u), int(v)
        if ui in id_set and vi in id_set and ui != vi:
            adj[ui].append(vi)
            indeg[vi] += 1

    q = deque(sorted(aid for aid, d in indeg.items() if d == 0))
    order: List[int] = []
    seen = set()
    while q:
        u = q.popleft()
        order.append(u)
        seen.add(u)
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    # Append any cyclic leftovers in deterministic id order
    for aid in sorted(asset_ids):
        if aid not in seen:
            order.append(aid)
    return order


def solve_facility_network(
    assets: Sequence[Dict[str, Any]],
    connections: Sequence[Dict[str, Any]],
    inspections_by_asset: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    asset_overrides: Optional[Dict[int, Dict[str, Any]]] = None,
    pipe_overrides: Optional[Dict[int, Dict[str, Any]]] = None,
) -> FacilitySolution:
    """Solve full steady-state flow, ΔP, stress, sizing, and corrosion across all assets & pipes."""
    insp_map = inspections_by_asset or {}
    a_ov = asset_overrides or {}
    p_ov = pipe_overrides or {}

    merged_assets: Dict[int, Dict[str, Any]] = {}
    for raw in assets:
        aid = int(raw["id"])
        row = dict(raw)
        if aid in a_ov:
            row.update(a_ov[aid])
        merged_assets[aid] = row

    merged_conns: Dict[int, Dict[str, Any]] = {}
    for raw in connections:
        cid = int(raw["id"])
        row = dict(raw)
        if cid in p_ov:
            row.update(p_ov[cid])
        merged_conns[cid] = row

    out_conns_by_node: Dict[int, List[Dict[str, Any]]] = {aid: [] for aid in merged_assets}
    open_conns: List[Dict[str, Any]] = []
    for c in merged_conns.values():
        v_open = bool(int(c.get("valve_open", 1) if c.get("valve_open") is not None else 1))
        if v_open:
            open_conns.append(c)
        u = c.get("from_asset_id")
        if u is not None and int(u) in out_conns_by_node:
            out_conns_by_node[int(u)].append(c)

    order = _topological_order(list(merged_assets.keys()), open_conns)

    incoming_streams: Dict[int, List[StreamState]] = {aid: [] for aid in merged_assets}
    pipe_states: Dict[int, PipeFlowState] = {}
    node_states: Dict[int, NodeFlowState] = {}

    total_oil_in = 0.0
    total_wat_in = 0.0
    total_gas_in = 0.0
    total_oil_del = 0.0
    total_wat_del = 0.0
    total_gas_del = 0.0
    total_oil_un = 0.0
    total_wat_un = 0.0
    total_gas_un = 0.0

    for aid in order:
        asset = merged_assets[aid]
        eq_type = str(asset.get("equipment_type", "Bulk Separator"))
        tag = str(asset.get("tag", f"A-{aid}"))
        site = str(asset.get("site", ""))
        is_shut_in = bool(int(asset.get("is_shut_in", 0) or 0))
        is_source = eq_type == "Well" or bool(int(asset.get("is_source", 0) or 0))
        target_p = max(0.0, float(asset.get("pressure_psig", 0.0) or 0.0))
        node_warns: List[str] = []

        arriving = incoming_streams.get(aid, [])
        is_propagated = False

        if is_source:
            if is_shut_in:
                s_in = StreamState(pressure_psig=target_p, temp_f=float(asset.get("temp_f", 100.0) or 100.0), source_tags=(tag,))
                s_out = s_in
            else:
                s_in = _stream_from_asset(asset)
                s_out = s_in
                total_oil_in += s_in.oil_bpd
                total_wat_in += s_in.water_bpd
                total_gas_in += s_in.gas_mcfd
            is_propagated = True
        elif eq_type in CHEM_TYPES:
            eff_inhib = 0.0 if is_shut_in else min(95.0, max(0.0, float(asset.get("inhibitor_efficiency_pct", 0.0) or 0.0)))
            s_in = StreamState(pressure_psig=target_p, temp_f=float(asset.get("temp_f", 85.0) or 85.0), inhibitor_efficiency_pct=eff_inhib, source_tags=(tag,))
            s_out = s_in
            is_propagated = True
        elif arriving:
            s_in, mix_warns = _mix_streams(arriving)
            node_warns.extend(mix_warns)
            is_propagated = True
            # Node operating transforms
            out_p = s_in.pressure_psig
            out_t = s_in.temp_f + float(asset.get("delta_t_f", 0.0) or 0.0)
            dp_cfg = float(asset.get("delta_p_psig", 0.0) or 0.0)
            if eq_type == "Transfer Pump":
                if not is_shut_in:
                    out_p = max(0.0, s_in.pressure_psig + abs(dp_cfg))
            elif eq_type == "Choke / Heater":
                out_p = max(0.0, s_in.pressure_psig - abs(dp_cfg))
            elif eq_type in {"Storage Tank", "Gun Barrel"}:
                # Atmospheric tanks drop pressure to tank operating target and flash off most acid gas
                out_p = target_p
            elif eq_type in SEPARATOR_3P_TYPES or eq_type in SEPARATOR_2P_TYPES:
                # Vessels hold operating pressure when incoming line exceeds target
                if target_p > 0.0 and s_in.pressure_psig >= target_p:
                    out_p = target_p

            # O2 ingress pickup for unblanketed tanks / gun barrels / SWD
            gas_blanketed = bool(int(asset.get("gas_blanketed", 1) if asset.get("gas_blanketed") is not None else 1))
            local_o2 = max(0.0, float(asset.get("dissolved_o2_ppb", 0.0) or 0.0))
            eff_o2 = max(s_in.dissolved_o2_ppb, local_o2)
            if (not gas_blanketed) and eq_type in O2_VULNERABLE_TYPES:
                eff_o2 = max(eff_o2, 200.0)

            # Degas dissolved CO2/H2S when liquid flashes into an atmospheric tank from pressurized service
            out_co2 = s_in.co2_mol_pct
            out_h2s = s_in.h2s_ppm
            if eq_type in {"Storage Tank", "Gun Barrel"} and s_in.pressure_psig > 15.0 and out_p <= 2.0:
                out_co2 = round(out_co2 * 0.25, 4)
                out_h2s = round(out_h2s * 0.25, 2)

            s_out = StreamState(
                **{
                    **s_in.__dict__,
                    "pressure_psig": round(out_p, 3),
                    "temp_f": round(out_t, 2),
                    "co2_mol_pct": out_co2,
                    "h2s_ppm": out_h2s,
                    "dissolved_o2_ppb": round(eff_o2, 1),
                    "inhibitor_efficiency_pct": round(
                        max(s_in.inhibitor_efficiency_pct, float(asset.get("inhibitor_efficiency_pct", 0.0) or 0.0)),
                        2,
                    ),
                }
            )
        else:
            # Isolated asset (no active upstream stream) -> keep DB values cleanly
            s_in = _stream_from_asset(asset)
            s_out = s_in

        # Pressure mismatch warning if upstream arrives below controlled downstream vessel/sink pressure
        p_mismatch = 0.0
        controlled_p_types = SEPARATOR_3P_TYPES | SEPARATOR_2P_TYPES | SINK_TYPES
        if is_propagated and eq_type in controlled_p_types and eq_type != "Gun Barrel" and s_in.has_flow:
            if target_p > 0.0 and s_in.pressure_psig + 0.5 < target_p:
                p_mismatch = round(target_p - s_in.pressure_psig, 2)
                node_warns.append(
                    f"Backpressure mismatch: arriving pressure ({s_in.pressure_psig:.1f} psig) is "
                    f"{p_mismatch:.1f} psi below {tag} target ({target_p:.1f} psig)."
                )

        if eq_type in SINK_TYPES and is_propagated:
            total_oil_del += s_in.oil_bpd
            total_wat_del += s_in.water_bpd
            total_gas_del += s_in.gas_mcfd

        # Build node FluidConditions from solved stream (or DB fallback)
        eval_stream = s_in if eq_type in SINK_TYPES else s_out
        eff_p_for_eval = eval_stream.pressure_psig if is_propagated else target_p
        eff_wc = eval_stream.water_cut_pct if eval_stream.liquid_bpd > 0 else float(asset.get("water_cut_pct", 50.0) or 0.0)
        eff_o2_node = max(eval_stream.dissolved_o2_ppb, float(asset.get("dissolved_o2_ppb", 0.0) or 0.0))

        cond = physics.FluidConditions(
            equipment_type=eq_type,
            material=str(asset.get("material", "Carbon Steel")),
            pressure_psig=eff_p_for_eval,
            temp_f=eval_stream.temp_f,
            water_cut_pct=eff_wc,
            co2_mol_pct=eval_stream.co2_mol_pct,
            h2s_ppm=eval_stream.h2s_ppm,
            chloride_ppm=eval_stream.chloride_ppm,
            ph=eval_stream.ph,
            coating_status=str(asset.get("coating_status", "None") or "None"),
            inhibitor_efficiency_pct=eval_stream.inhibitor_efficiency_pct,
            sand_lb_per_1000bbl=eval_stream.sand_lb_per_1000bbl,
            dissolved_o2_ppb=eff_o2_node,
            gas_blanketed=bool(int(asset.get("gas_blanketed", 1) if asset.get("gas_blanketed") is not None else 1)),
            is_shut_in=is_shut_in or (is_propagated and (not eval_stream.has_flow) and eq_type not in CHEM_TYPES),
            gas_mcfd=eval_stream.gas_mcfd,
        )
        corr = physics.calculate_corrosion(cond)
        meas = physics.calculate_measured_cr_mpy(insp_map.get(aid, []))
        gov_cr = max(corr.modeled_cr_mpy, meas[0]) if meas is not None else corr.modeled_cr_mpy
        rl = physics.calculate_remaining_life(
            current_thk_in=float(asset.get("current_thk_in", 0.45) or 0.45),
            min_thk_in=float(asset.get("min_thk_in", 0.25) or 0.25),
            governing_cr_mpy=gov_cr,
            equipment_type=eq_type,
        )

        # Separator / Gun Barrel sizing & residence-time check
        sizing = hydraulics.evaluate_separator_sizing(
            equipment_type=eq_type,
            diameter_ft=float(asset.get("diameter_ft", 6.0) or 6.0),
            length_ft=float(asset.get("length_ft", 16.0) or 16.0),
            orientation=str(asset.get("orientation", "horizontal") or "horizontal"),
            oil_bpd=eval_stream.oil_bpd,
            water_bpd=eval_stream.water_bpd,
            gas_mcfd=eval_stream.gas_mcfd,
            pressure_psig=eff_p_for_eval,
            temp_f=eval_stream.temp_f,
            api_gravity=eval_stream.api_gravity,
            gas_sg=eval_stream.gas_sg,
            water_sg=eval_stream.water_sg,
            sand_lb_per_1000bbl=eval_stream.sand_lb_per_1000bbl,
            design_residence_min=float(asset.get("design_residence_min", 0.0) or 0.0),
        )
        if sizing is not None and sizing.status in {"Overloaded", "Watch"}:
            node_warns.extend(sizing.notes)

        # Split outgoing streams across open downstream pipes
        all_out = out_conns_by_node.get(aid, [])
        open_out = [c for c in all_out if bool(int(c.get("valve_open", 1) if c.get("valve_open") is not None else 1))]

        # Count standalone root nodes (no active upstream edge, non-zero DB flow pushed downstream)
        # in the facility mass balance so networks without upstream Well rows (e.g. Battery 2) balance cleanly.
        if (not is_propagated) and s_out.has_flow and open_out:
            total_oil_in += s_out.oil_bpd
            total_wat_in += s_out.water_bpd
            total_gas_in += s_out.gas_mcfd

        assigned_out, un_oil, un_wat, un_gas = _split_outgoing_streams(eq_type, s_out, open_out)

        if is_propagated and (un_oil > 0.1 or un_wat > 0.1 or un_gas > 0.1):
            total_oil_un += un_oil
            total_wat_un += un_wat
            total_gas_un += un_gas
            parts = []
            if un_oil > 0.1:
                parts.append(f"{un_oil:,.0f} bbl/d oil")
            if un_wat > 0.1:
                parts.append(f"{un_wat:,.0f} bbl/d water")
            if un_gas > 0.1:
                parts.append(f"{un_gas:,.0f} Mcf/d gas")
            node_warns.append(f"Unrouted outlet stream(s): {', '.join(parts)} (no open downstream pipe).")

        # Attach full causal "Why Is It Red?" chain including upstream source & sizing/pressure warnings
        upstream_note = ""
        if is_propagated and (not is_source) and s_in.source_tags:
            upstream_note = f"Fed by {', '.join(s_in.source_tags)} ({s_in.oil_bpd:,.0f} oil / {s_in.water_bpd:,.0f} water bbl/d, {s_in.gas_mcfd:,.0f} Mcf/d gas)."
        why = physics.build_why_red_chain(
            cond,
            {
                "erosion_add_mpy": corr.erosion_add_mpy,
                "o2_add_mpy": corr.o2_add_mpy,
                "effective_o2_ppb": corr.effective_o2_ppb,
                "f_flow": corr.f_flow,
                "f_elbow": corr.f_elbow,
                "elbow_cr_mpy": corr.elbow_cr_mpy,
                "tol_cr_mpy": corr.tol_cr_mpy,
                "mic_risk_level": corr.mic_risk_level,
                "p_h2s_psia": corr.p_h2s_psia,
                "modeled_cr_mpy": corr.modeled_cr_mpy,
            },
            rl=rl,
            upstream_note=upstream_note,
        )
        if node_warns:
            why = list(node_warns) + why
        corr = physics.CorrosionResult(**{**corr.__dict__, "why_red": why})

        node_states[aid] = NodeFlowState(
            asset_id=aid,
            tag=tag,
            site=site,
            equipment_type=eq_type,
            is_propagated=is_propagated,
            is_source=is_source,
            is_shut_in=is_shut_in,
            stream_in=s_in,
            stream_out=s_out,
            target_pressure_psig=target_p,
            pressure_mismatch_psi=p_mismatch,
            corrosion=corr,
            remaining_life=rl,
            measured_cr=meas,
            sizing=sizing,
            unrouted_oil_bpd=un_oil,
            unrouted_water_bpd=un_wat,
            unrouted_gas_mcfd=un_gas,
            network_warnings=node_warns,
        )

        # Evaluate every outgoing pipe from this node (both open AND closed!)
        for c in all_out:
            cid = int(c["id"])
            v_open = bool(int(c.get("valve_open", 1) if c.get("valve_open") is not None else 1))
            p_stream = assigned_out.get(cid, StreamState(pressure_psig=s_out.pressure_psig, temp_f=s_out.temp_f)) if v_open else StreamState(
                **{**s_out.__dict__, "oil_bpd": 0.0, "water_bpd": 0.0, "gas_mcfd": 0.0}
            )
            pts = _pipe_points_ft(c, merged_assets)
            nps = float(c.get("nps_in", 4.0) or 4.0)
            sched = str(c.get("schedule", "SCH 40") or "SCH 40")
            p_mat = str(c.get("material", "Carbon Steel") or "Carbon Steel")

            hyd = hydraulics.evaluate_pipe_hydraulics(
                oil_bpd=p_stream.oil_bpd,
                water_bpd=p_stream.water_bpd,
                gas_mcfd=p_stream.gas_mcfd,
                p_in_psig=p_stream.pressure_psig,
                temp_f=p_stream.temp_f,
                points_ft=pts,
                nps_in=nps,
                schedule=sched,
                material=p_mat,
                api_gravity=p_stream.api_gravity,
                gas_sg=p_stream.gas_sg,
                water_sg=p_stream.water_sg,
                sand_lb_per_1000bbl=p_stream.sand_lb_per_1000bbl,
                valve_open=v_open,
                id_override_in=float(c.get("id_in", 0.0) or 0.0),
                nominal_thk_override_in=float(c.get("nominal_thk_in", 0.0) or 0.0),
                current_thk_override_in=float(c.get("current_thk_in", 0.0) or 0.0),
                min_thk_override_in=float(c.get("min_thk_in", 0.0) or 0.0),
                roughness_override_in=float(c.get("roughness_in", 0.0) or 0.0),
                length_override_ft=float(c.get("length_override_ft", 0.0) or 0.0),
                elbow_count_override=int(c.get("elbow_count_override", -1) if c.get("elbow_count_override") is not None else -1),
            )

            p_inhib = max(p_stream.inhibitor_efficiency_pct, float(c.get("inhibitor_efficiency_pct", 0.0) or 0.0))
            is_wet_gas = _pipe_phase(c) == "Wet Gas"
            p_corr, p_rl = physics.calculate_pipe_corrosion(
                material=p_mat,
                pressure_psig=hyd.p_in_psig,
                temp_f=p_stream.temp_f,
                water_cut_pct=100.0 if _pipe_phase(c) == "Produced Water" else p_stream.water_cut_pct,
                co2_mol_pct=p_stream.co2_mol_pct,
                h2s_ppm=p_stream.h2s_ppm,
                chloride_ppm=p_stream.chloride_ppm,
                ph=p_stream.ph,
                velocity_fps=hyd.v_mix_fps,
                wall_shear_pa=hyd.wall_shear_pa,
                erosion_ratio=hyd.erosion_ratio,
                current_thk_in=hyd.geom.current_thk_in,
                min_thk_in=hyd.geom.min_thk_in,
                coating_status=str(c.get("coating_status", "None") or "None"),
                inhibitor_efficiency_pct=p_inhib,
                sand_lb_per_1000bbl=p_stream.sand_lb_per_1000bbl,
                dissolved_o2_ppb=p_stream.dissolved_o2_ppb,
                elbow_count=hyd.path.elbow_count,
                is_wet_gas_line=is_wet_gas,
                is_shut_in=hyd.is_shut_in,
                gas_mcfd=p_stream.gas_mcfd,
            )

            pipe_warns = list(hyd.warnings)
            dst_id = c.get("to_asset_id")
            dst_tag = "Freeform"
            bp_def = 0.0
            if dst_id is not None and int(dst_id) in merged_assets:
                dst_asset = merged_assets[int(dst_id)]
                dst_tag = str(dst_asset.get("tag", f"A-{dst_id}"))
                dst_p = max(0.0, float(dst_asset.get("pressure_psig", 0.0) or 0.0))
                dst_type = str(dst_asset.get("equipment_type", ""))
                dst_controlled = dst_type in (SEPARATOR_3P_TYPES | SEPARATOR_2P_TYPES | SINK_TYPES) and dst_type != "Gun Barrel"
                if v_open and dst_controlled and p_stream.has_flow and dst_p > 0.0 and hyd.p_out_psig + 0.5 < dst_p:
                    bp_def = round(dst_p - hyd.p_out_psig, 2)
                    pipe_warns.append(
                        f"Arrival P ({hyd.p_out_psig:.1f} psig) is {bp_def:.1f} psi below {dst_tag} operating pressure ({dst_p:.1f} psig)."
                    )
                if v_open and int(dst_id) in incoming_streams and (p_stream.has_flow or p_stream.inhibitor_efficiency_pct > 0.0):
                    incoming_streams[int(dst_id)].append(
                        StreamState(**{**p_stream.__dict__, "pressure_psig": hyd.p_out_psig})
                    )

            p_tag = str(c.get("pipe_tag", "") or f"P-{cid:03d}")
            pipe_states[cid] = PipeFlowState(
                connection_id=cid,
                pipe_tag=p_tag,
                from_asset_id=aid,
                to_asset_id=int(dst_id) if dst_id is not None else None,
                from_tag=tag,
                to_tag=dst_tag,
                fluid_type=str(c.get("fluid_type", "Multiphase")),
                design_phase=_pipe_phase(c),
                valve_open=v_open,
                stream=p_stream,
                points_ft=pts,
                hydraulics=hyd,
                corrosion=p_corr,
                remaining_life=p_rl,
                backpressure_deficit_psi=bp_def,
                network_warnings=pipe_warns,
            )

    # Freeform pipes (no from_asset_id) still get hydrated cleanly
    for cid, c in merged_conns.items():
        if cid in pipe_states:
            continue
        pts = _pipe_points_ft(c, merged_assets)
        p_mat = str(c.get("material", "Carbon Steel") or "Carbon Steel")
        hyd = hydraulics.evaluate_pipe_hydraulics(
            oil_bpd=0.0,
            water_bpd=0.0,
            gas_mcfd=0.0,
            p_in_psig=0.0,
            temp_f=74.0,
            points_ft=pts,
            nps_in=float(c.get("nps_in", 4.0) or 4.0),
            schedule=str(c.get("schedule", "SCH 40") or "SCH 40"),
            material=p_mat,
            valve_open=False,
        )
        p_corr, p_rl = physics.calculate_pipe_corrosion(
            material=p_mat,
            pressure_psig=0.0,
            temp_f=74.0,
            water_cut_pct=0.0,
            co2_mol_pct=0.0,
            h2s_ppm=0.0,
            chloride_ppm=0.0,
            ph=7.0,
            velocity_fps=0.0,
            wall_shear_pa=0.0,
            erosion_ratio=0.0,
            current_thk_in=hyd.geom.current_thk_in,
            min_thk_in=hyd.geom.min_thk_in,
            is_shut_in=True,
        )
        pipe_states[cid] = PipeFlowState(
            connection_id=cid,
            pipe_tag=str(c.get("pipe_tag", "") or f"P-{cid:03d}"),
            from_asset_id=None,
            to_asset_id=int(c["to_asset_id"]) if c.get("to_asset_id") is not None else None,
            from_tag="Freeform",
            to_tag=str(merged_assets[int(c["to_asset_id"])]["tag"]) if c.get("to_asset_id") is not None and int(c["to_asset_id"]) in merged_assets else "Freeform",
            fluid_type=str(c.get("fluid_type", "Multiphase")),
            design_phase=_pipe_phase(c),
            valve_open=bool(int(c.get("valve_open", 1) if c.get("valve_open") is not None else 1)),
            stream=StreamState(),
            points_ft=pts,
            hydraulics=hyd,
            corrosion=p_corr,
            remaining_life=p_rl,
            network_warnings=["Unconnected freeform pipe segment."],
        )

    # Mass balance error (comparing total produced vs delivered+unrouted across oil+water+gas)
    tot_in_units = total_oil_in + total_wat_in + total_gas_in
    tot_acct_units = (total_oil_del + total_oil_un) + (total_wat_del + total_wat_un) + (total_gas_del + total_gas_un)
    mb_err_pct = (abs(tot_in_units - tot_acct_units) / tot_in_units * 100.0) if tot_in_units > 1e-6 else 0.0

    worst_v = max(node_states.values(), key=lambda n: n.remaining_life.governing_cr_mpy, default=None)
    worst_p = max(pipe_states.values(), key=lambda p: p.remaining_life.governing_cr_mpy, default=None)
    crit_nodes = sum(1 for n in node_states.values() if n.remaining_life.status in {"Critical", "Retire / Below t_min"})
    crit_pipes = sum(1 for p in pipe_states.values() if p.remaining_life.status in {"Critical", "Retire / Below t_min"})
    warn_cnt = sum(len(n.network_warnings) for n in node_states.values()) + sum(len(p.network_warnings) for p in pipe_states.values())

    summary = FacilitySummary(
        total_oil_produced_bpd=round(total_oil_in, 2),
        total_water_produced_bpd=round(total_wat_in, 2),
        total_gas_produced_mcfd=round(total_gas_in, 2),
        total_oil_delivered_bpd=round(total_oil_del, 2),
        total_water_delivered_bpd=round(total_wat_del, 2),
        total_gas_delivered_mcfd=round(total_gas_del, 2),
        oil_unrouted_bpd=round(total_oil_un, 2),
        water_unrouted_bpd=round(total_wat_un, 2),
        gas_unrouted_mcfd=round(total_gas_un, 2),
        mass_balance_error_pct=round(mb_err_pct, 4),
        worst_vessel_tag=worst_v.tag if worst_v else None,
        worst_vessel_cr_mpy=round(worst_v.remaining_life.governing_cr_mpy, 2) if worst_v else 0.0,
        worst_pipe_tag=worst_p.pipe_tag if worst_p else None,
        worst_pipe_cr_mpy=round(worst_p.remaining_life.governing_cr_mpy, 2) if worst_p else 0.0,
        critical_nodes=crit_nodes,
        critical_pipes=crit_pipes,
        warning_count=warn_cnt,
    )
    return FacilitySolution(nodes=node_states, pipes=pipe_states, summary=summary)
