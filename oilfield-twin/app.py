"""Oilfield Facilities Digital Twin — Streamlit GUI.

Run locally:
    pip install -r requirements.txt
    streamlit run app.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db_config
import multiphysics_3d
import network_solver
import pfd_viewer
import physics
import threejs_viewer

PROJECT_ROOT = Path(__file__).resolve().parent
WIKI_DIR = PROJECT_ROOT / "wiki"

STATUS_COLORS = threejs_viewer.STATUS_COLORS
ALERT_ORDER = {"critical": 0, "warning": 1, "info": 2}


@st.cache_data(show_spinner=False)
def _cached_model_glb(model_key: str, params_json: str) -> bytes:
    import json

    return threejs_viewer.generate_model_glb_bytes(model_key, **json.loads(params_json))


def _get_asset_glb(asset: Dict[str, Any]) -> tuple[bytes, str]:
    import json

    model_key, params = threejs_viewer.build_asset_spec(asset)
    return _cached_model_glb(model_key, json.dumps(params, sort_keys=True)), model_key


def _bootstrap_db() -> None:
    db_config.init_db(seed_if_empty=True)


def _format_rl(rl_yr: Optional[float]) -> str:
    if rl_yr is None:
        return "> 50 yr (low rate)"
    if rl_yr >= 100.0:
        return "> 100 yr"
    return f"{rl_yr:.1f} yr"


def _top_alert_label(alerts: List[physics.MaterialRuleAlert]) -> str:
    if not alerts:
        return "None"
    ranked = sorted(alerts, key=lambda a: ALERT_ORDER.get(a.severity, 9))
    top = ranked[0]
    prefix = {"critical": "CRIT", "warning": "WARN", "info": "INFO"}.get(top.severity, "INFO")
    return f"[{prefix}] {top.title}"


def _evaluate_all(
    assets: List[Dict[str, Any]], inspections_by_asset: Dict[int, List[Dict[str, Any]]]
) -> Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]]:
    evals = {}
    for asset in assets:
        aid = int(asset["id"])
        evals[aid] = physics.evaluate_asset(asset, inspections_by_asset.get(aid, []))
    return evals


def _build_fleet_dataframe(
    assets: List[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
    rows: List[Dict[str, Any]] = []
    all_alerts: List[Dict[str, Any]] = []

    for asset in assets:
        aid = int(asset["id"])
        corr, rl, meas = evaluations[aid]

        rows.append(
            {
                "id": aid,
                "Tag": asset["tag"],
                "Name": asset["name"],
                "Site": asset["site"],
                "Type": asset["equipment_type"],
                "Material": asset["material"],
                "P (psig)": float(asset["pressure_psig"]),
                "T (°F)": float(asset["temp_f"]),
                "WC (%)": float(asset["water_cut_pct"]),
                "P_CO2 (psia)": corr.p_co2_psia,
                "P_H2S (psia)": corr.p_h2s_psia,
                "Cl- (ppm)": float(asset["chloride_ppm"]),
                "pH": float(asset["ph"]),
                "Regime": corr.regime,
                "Modeled CR (mpy)": corr.modeled_cr_mpy,
                "Measured CR (mpy)": meas[0] if meas is not None else None,
                "Governing CR (mpy)": rl.governing_cr_mpy,
                "t_curr (in.)": float(asset["current_thk_in"]),
                "t_min (in.)": float(asset["min_thk_in"]),
                "RL (yr)": rl.remaining_life_yr,
                "Next Insp (yr)": rl.next_inspection_yr,
                "Status": rl.status,
                "Alerts": len(corr.alerts),
                "Crit/Warn": sum(1 for a in corr.alerts if a.severity in {"critical", "warning"}),
                "Top Alert": _top_alert_label(corr.alerts),
            }
        )

        for alert in corr.alerts:
            all_alerts.append(
                {
                    "Tag": asset["tag"],
                    "Site": asset["site"],
                    "Type": asset["equipment_type"],
                    "Material": asset["material"],
                    "Severity": alert.severity.upper(),
                    "Code": alert.code,
                    "Alert": alert.title,
                    "Detail": alert.detail,
                }
            )

    df = pd.DataFrame(rows)
    return df, all_alerts


def _sync_facility_state(sites: List[str]) -> List[str]:
    """Keep selected_facilities valid; default first load to ESP Pad when present."""
    known = set(st.session_state.get("known_facilities", []))
    if "selected_facilities" not in st.session_state:
        if db_config.ESP_DEMO_SITE in sites:
            st.session_state["selected_facilities"] = [db_config.ESP_DEMO_SITE]
        else:
            st.session_state["selected_facilities"] = list(sites)
    else:
        current = [s for s in st.session_state["selected_facilities"] if s in sites]
        newly_added = [s for s in sites if s not in known]
        merged = current + [s for s in newly_added if s not in current]
        st.session_state["selected_facilities"] = merged
    st.session_state["known_facilities"] = list(sites)
    return list(st.session_state["selected_facilities"])


def _ensure_ui_state() -> None:
    """Initialize M2 session-state keys in one predictable place."""
    st.session_state.setdefault("experience_mode", "Operator")
    st.session_state.setdefault("nav_page", "3D Facility View")
    st.session_state.setdefault("selected_entity", None)
    st.session_state.setdefault("what_if_asset_overrides", {})
    st.session_state.setdefault("what_if_pipe_overrides", {})
    st.session_state.setdefault("last_threejs_select_nonce", None)
    st.session_state.setdefault("last_pfd_nonce", None)
    st.session_state.setdefault("last_layout_save_nonce", None)


def _clear_what_if() -> None:
    st.session_state["what_if_asset_overrides"] = {}
    st.session_state["what_if_pipe_overrides"] = {}


def _save_what_if_to_db(all_assets: List[Dict[str, Any]]) -> Dict[str, int]:
    """Persist active What-If asset and pipe overrides into the database."""
    a_ov: Dict[int, Dict[str, Any]] = st.session_state.get("what_if_asset_overrides", {})
    p_ov: Dict[int, Dict[str, Any]] = st.session_state.get("what_if_pipe_overrides", {})
    by_id = {int(a["id"]): a for a in all_assets}
    n_a = 0
    n_p = 0
    for aid, patch in a_ov.items():
        if aid in by_id:
            merged = dict(by_id[aid])
            merged.update(patch)
            db_config.update_asset(aid, merged)
            n_a += 1
    for cid, patch in p_ov.items():
        db_config.update_connection(cid, patch)
        n_p += 1
    _clear_what_if()
    return {"assets": n_a, "pipes": n_p}


def _apply_live_overrides(
    assets: List[Dict[str, Any]],
    connections: List[Dict[str, Any]],
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    a_ov: Dict[int, Dict[str, Any]] = st.session_state.get("what_if_asset_overrides", {})
    p_ov: Dict[int, Dict[str, Any]] = st.session_state.get("what_if_pipe_overrides", {})
    eff_assets = []
    for a in assets:
        aid = int(a["id"])
        if aid in a_ov:
            row = dict(a)
            row.update(a_ov[aid])
            eff_assets.append(row)
        else:
            eff_assets.append(a)
    eff_conns = []
    for c in connections:
        cid = int(c["id"])
        if cid in p_ov:
            row = dict(c)
            row.update(p_ov[cid])
            eff_conns.append(row)
        else:
            eff_conns.append(c)
    return eff_assets, eff_conns


def _jump_to_asset_simulator(asset_id: int) -> None:
    st.session_state["sim_asset_id"] = int(asset_id)
    st.session_state["nav_page"] = "Asset Twin & Simulator"


def _select_walkthrough_step(
    all_assets: List[Dict[str, Any]],
    connections: List[Dict[str, Any]],
    kind: str,
    tag: str,
    contour_preset: Optional[str] = None,
) -> None:
    st.session_state["selected_facilities"] = [db_config.ESP_DEMO_SITE]
    if kind == "asset":
        match = next((a for a in all_assets if a["tag"] == tag), None)
        if match:
            st.session_state["selected_entity"] = {"kind": "asset", "id": int(match["id"])}
    else:
        match_c = next((c for c in connections if str(c.get("pipe_tag", "")) == tag), None)
        if match_c:
            st.session_state["selected_entity"] = {"kind": "pipe", "id": int(match_c["id"])}
    if contour_preset:
        st.session_state["op_contour_preset"] = contour_preset
        st.session_state["eng_contour_mode"] = threejs_viewer.OPERATOR_PRESET_MAP.get(contour_preset, contour_preset)


def _set_facilities_cb(target: List[str]) -> None:
    st.session_state["selected_facilities"] = list(target)


def _render_facility_quick_bar(all_assets: List[Dict[str, Any]], key_prefix: str) -> None:
    """One-click top-of-page facility switcher synced with the sidebar multiselect."""
    sites = sorted({a["site"] for a in all_assets})
    if len(sites) <= 1:
        return
    counts = {s: sum(1 for a in all_assets if a["site"] == s) for s in sites}
    selected = list(st.session_state.get("selected_facilities", sites))
    is_all = len(selected) == len(sites)

    btn_cols = st.columns([1.0] + [1.1] * len(sites))
    btn_cols[0].button(
        f"All ({len(all_assets)})",
        key=f"{key_prefix}_fac_all",
        type="primary" if is_all else "secondary",
        width="stretch",
        on_click=_set_facilities_cb,
        args=(list(sites),),
    )
    for idx, site in enumerate(sites, start=1):
        is_single = selected == [site]
        btn_cols[idx].button(
            f"{site} ({counts[site]})",
            key=f"{key_prefix}_fac_{idx}",
            type="primary" if is_single else "secondary",
            width="stretch",
            on_click=_set_facilities_cb,
            args=([site],),
        )


def _render_sidebar(assets: List[Dict[str, Any]]) -> tuple[str, List[Dict[str, Any]], List[str]]:
    st.sidebar.title("Oilfield Digital Twin")
    st.sidebar.caption("Fluid simulator + corrosion screening • US oilfield units")

    exp_mode = st.sidebar.segmented_control(
        "Experience Mode",
        options=["Operator", "Engineer"],
        key="experience_mode",
        width="stretch",
        help="Operator shows plain-language presets & risk stories; Engineer unlocks all 7 contour fields, equations & hydraulic tables.",
    )
    if not exp_mode:
        exp_mode = "Operator"
        st.session_state["experience_mode"] = "Operator"

    cfg = db_config.get_db_config_info()
    if cfg["backend"] == "turso":
        st.sidebar.success(f"DB: **Turso / LibSQL**\n\n`{cfg['target']}`")
    else:
        st.sidebar.info(f"DB: **Local SQLite**\n\n`{Path(cfg['target']).name}`")

    sites = sorted({a["site"] for a in assets})
    _sync_facility_state(sites)

    st.sidebar.subheader("Facility Filter")
    sel_sites = st.sidebar.multiselect(
        "Facilities (select 1 or more)",
        options=sites,
        key="selected_facilities",
        help="Pick one facility to focus on a single pad, or select multiple to compare side by side.",
    )
    fb1, fb2 = st.sidebar.columns(2)
    fb1.button("All", width="stretch", on_click=_set_facilities_cb, args=(list(sites),))
    fb2.button("Clear", width="stretch", on_click=_set_facilities_cb, args=([],))

    st.sidebar.divider()
    page = st.sidebar.radio(
        "Navigate",
        [
            "3D Facility View",
            "Fleet Overview",
            "Asset Twin & Simulator",
            "Manage Assets",
            "Knowledge Wiki",
            "Database & Equations",
        ],
        key="nav_page",
    )

    st.sidebar.divider()
    st.sidebar.subheader("Equipment Filter")
    types = [t for t in db_config.EQUIPMENT_TYPES if any(a["equipment_type"] == t for a in assets)]
    sel_types = st.sidebar.multiselect("Equipment Type", types, default=types)

    filtered = [
        a for a in assets if a["site"] in sel_sites and a["equipment_type"] in sel_types
    ]
    st.sidebar.caption(
        f"Showing **{len(filtered)} / {len(assets)}** assets across "
        f"**{len(sel_sites)} / {len(sites)}** facilities"
    )

    st.sidebar.divider()
    with st.sidebar.expander("Maintenance"):
        confirm_reset = st.checkbox("Confirm reset to demo data", key="confirm_reset_cb")
        if st.button("Reset Demo Data", disabled=not confirm_reset, width="stretch"):
            db_config.reset_demo_data()
            _clear_what_if()
            st.session_state["selected_entity"] = None
            st.session_state.pop("selected_facilities", None)
            st.session_state.pop("known_facilities", None)
            st.success("Demo facilities re-seeded.")
            st.rerun()

    st.sidebar.caption(
        "Screening tool only — not formal API 579 FFS or NACE MR0175 certification."
    )
    return page, filtered, sel_sites


def _render_fleet_overview(
    assets: List[Dict[str, Any]],
    all_assets: List[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
) -> None:
    st.header("Fleet Integrity & Corrosion Overview")
    _render_facility_quick_bar(all_assets, "fleet")
    if not assets:
        st.warning("No assets match the selected facilities/filters. Pick one or more facilities above or in the sidebar.")
        return

    df, all_alerts = _build_fleet_dataframe(assets, evaluations)

    if df["Site"].nunique() > 1:
        st.subheader("Facility Comparison Summary")
        fac_rows = []
        for site_name, grp in df.groupby("Site"):
            f_rl = grp["RL (yr)"].dropna()
            fac_rows.append(
                {
                    "Facility": site_name,
                    "Assets": len(grp),
                    "Critical / Below t_min": int(grp["Status"].isin(["Critical", "Retire / Below t_min"]).sum()),
                    "Watch": int((grp["Status"] == "Watch").sum()),
                    "Healthy": int((grp["Status"] == "Healthy").sum()),
                    "Avg Governing CR (mpy)": round(float(grp["Governing CR (mpy)"].mean()), 2),
                    "Min RL (yr)": round(float(f_rl.min()), 2) if not f_rl.empty else None,
                    "Crit/Warn Alerts": int(grp["Crit/Warn"].sum()),
                }
            )
        st.dataframe(pd.DataFrame(fac_rows), use_container_width=True, hide_index=True)

    critical_count = int(df["Status"].isin(["Critical", "Retire / Below t_min"]).sum())
    watch_count = int((df["Status"] == "Watch").sum())
    crit_warn_alerts = sum(1 for a in all_alerts if a["Severity"] in {"CRITICAL", "WARNING"})
    finite_rl = df["RL (yr)"].dropna()
    min_rl_text = f"{finite_rl.min():.1f} yr" if not finite_rl.empty else "N/A"
    avg_cr = float(df["Governing CR (mpy)"].mean())

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Filtered Assets", len(df))
    c2.metric("Critical / Below t_min", critical_count)
    c3.metric("Watch (2–5 yr)", watch_count)
    c4.metric("Min Remaining Life", min_rl_text)
    c5.metric("Avg Governing CR", f"{avg_cr:.2f} mpy", delta=f"{crit_warn_alerts} Crit/Warn alerts", delta_color="off")

    chart_left, chart_right = st.columns([1.35, 1])

    with chart_left:
        st.subheader("Remaining Life Screening (capped at 30 yr on chart)")
        rl_df = df.copy()
        rl_df["RL Display (yr)"] = rl_df["RL (yr)"].fillna(30.0).clip(upper=30.0)
        rl_df["RL Label"] = rl_df["RL (yr)"].apply(_format_rl)
        rl_df = rl_df.sort_values("RL Display (yr)", ascending=True)

        fig_rl = px.bar(
            rl_df,
            x="RL Display (yr)",
            y="Tag",
            color="Status",
            orientation="h",
            color_discrete_map=STATUS_COLORS,
            hover_data=["Name", "Type", "Material", "Governing CR (mpy)", "RL Label", "Top Alert"],
        )
        fig_rl.add_vline(x=2.0, line_dash="dash", line_color="#D64545", annotation_text="2 yr")
        fig_rl.add_vline(x=5.0, line_dash="dot", line_color="#E09F3E", annotation_text="5 yr")
        fig_rl.update_layout(height=420, margin=dict(l=10, r=10, t=20, b=10), yaxis_title="")
        st.plotly_chart(fig_rl, use_container_width=True)

    with chart_right:
        st.subheader("Modeled vs Measured Corrosion Rate")
        cr_df = df.sort_values("Governing CR (mpy)", ascending=False)
        fig_cr = go.Figure()
        fig_cr.add_trace(
            go.Bar(
                name="Modeled CR (mpy)",
                x=cr_df["Tag"],
                y=cr_df["Modeled CR (mpy)"],
                marker_color="#2B6CB0",
            )
        )
        fig_cr.add_trace(
            go.Bar(
                name="Measured CR (mpy)",
                x=cr_df["Tag"],
                y=cr_df["Measured CR (mpy)"].fillna(0.0),
                marker_color="#E07A5F",
            )
        )
        fig_cr.update_layout(
            barmode="group",
            height=420,
            margin=dict(l=10, r=10, t=20, b=10),
            yaxis_title="Corrosion Rate (mpy)",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        )
        st.plotly_chart(fig_cr, use_container_width=True)

    st.subheader("Equipment Summary Table")
    display_cols = [
        "Tag",
        "Site",
        "Type",
        "Material",
        "Status",
        "P (psig)",
        "T (°F)",
        "WC (%)",
        "P_CO2 (psia)",
        "P_H2S (psia)",
        "Cl- (ppm)",
        "Modeled CR (mpy)",
        "Measured CR (mpy)",
        "RL (yr)",
        "Next Insp (yr)",
        "Top Alert",
    ]
    st.dataframe(df[display_cols], use_container_width=True, hide_index=True)

    st.download_button(
        "Download Fleet Summary CSV",
        data=df[display_cols].to_csv(index=False).encode("utf-8"),
        file_name="oilfield_twin_fleet_summary.csv",
        mime="text/csv",
    )

    st.subheader("Active Material & Damage Alerts")
    actionable = [a for a in all_alerts if a["Severity"] in {"CRITICAL", "WARNING"}]
    if not actionable:
        st.success("No critical or warning alerts in the current filter.")
    else:
        alert_df = pd.DataFrame(actionable).sort_values(
            by="Severity", key=lambda s: s.map({"CRITICAL": 0, "WARNING": 1, "INFO": 2})
        )
        st.dataframe(alert_df, use_container_width=True, hide_index=True)


def _render_why_red_card(title: str, reasons: List[str], status: str) -> None:
    """Plain-English causal chain card explaining risk drivers."""
    with st.container(border=True):
        badge_map = {
            "Retire / Below t_min": ":material/dangerous: BELOW t_min",
            "Critical": ":material/error: CRITICAL",
            "Watch": ":material/warning: WATCH",
            "Healthy": ":material/check_circle: HEALTHY",
        }
        st.markdown(f"**{title}** — {badge_map.get(status, status)}")
        for r in reasons:
            st.markdown(f"- {r}")


def _render_docked_inspector(
    selected_entity: Optional[Dict[str, Any]],
    eff_assets: List[Dict[str, Any]],
    eff_conns: List[Dict[str, Any]],
    solution: network_solver.FacilitySolution,
    experience_mode: str,
) -> None:
    """Right-hand live Inspector drawer for whichever vessel or pipe is selected."""
    if not selected_entity:
        st.subheader("Inspector")
        st.info(
            "Click any **vessel** or **pipe** in the 3D scene (or 2D PFD) to inspect flow, pressure, stress, corrosion, and **Why Is It Red?**, or test What-If changes safely.",
            icon=":material/touch_app:",
        )
        s = solution.summary
        with st.container(border=True):
            st.caption("Live network mass balance")
            st.metric("Oil / Water / Gas In", f"{s.total_oil_produced_bpd:,.0f} / {s.total_water_produced_bpd:,.0f} bbl/d", delta=f"{s.total_gas_produced_mcfd:,.0f} Mcf/d gas", delta_color="off")
            st.metric("Worst Pipe / Vessel", f"{s.worst_pipe_tag or '—'} ({s.worst_pipe_cr_mpy:.1f} mpy)", delta=f"Vessel: {s.worst_vessel_tag or '—'} ({s.worst_vessel_cr_mpy:.1f} mpy)", delta_color="off")
            st.caption(f"Mass-balance error: **{s.mass_balance_error_pct:.3f}%** • Active warnings: **{s.warning_count}**")
        return

    kind = selected_entity.get("kind")
    eid = int(selected_entity["id"])
    a_ov: Dict[int, Dict[str, Any]] = st.session_state.setdefault("what_if_asset_overrides", {})
    p_ov: Dict[int, Dict[str, Any]] = st.session_state.setdefault("what_if_pipe_overrides", {})

    if kind == "pipe":
        conn = next((c for c in eff_conns if int(c["id"]) == eid), None)
        ps = solution.pipes.get(eid)
        if conn is None or ps is None:
            st.info("Selected pipe is not in the active filter.")
            return

        st.subheader(f":material/linear_scale: {ps.pipe_tag}")
        st.caption(f"{ps.from_tag} → {ps.to_tag} • {ps.design_phase}")

        v_open = st.toggle(
            "Valve Open (allow flow)",
            value=bool(ps.valve_open),
            key=f"insp_valve_{eid}",
        )
        nps_opts = db_config.PIPE_NPS_OPTIONS
        cur_nps = float(conn.get("nps_in", 4.0) or 4.0)
        nps_idx = min(range(len(nps_opts)), key=lambda i: abs(nps_opts[i] - cur_nps))
        sched_opts = db_config.PIPE_SCHEDULES
        cur_sched = str(conn.get("schedule", "SCH 40") or "SCH 40")
        sched_idx = sched_opts.index(cur_sched) if cur_sched in sched_opts else 1
        mat_opts = db_config.MATERIALS
        cur_mat = str(conn.get("material", "Carbon Steel") or "Carbon Steel")
        mat_idx = mat_opts.index(cur_mat) if cur_mat in mat_opts else 0

        pc1, pc2 = st.columns(2)
        new_nps = pc1.selectbox("Pipe NPS (in.)", nps_opts, index=nps_idx, key=f"insp_nps_{eid}")
        new_sched = pc2.selectbox("Schedule", sched_opts, index=sched_idx, key=f"insp_sch_{eid}")
        new_mat = st.selectbox("Pipe Material", mat_opts, index=mat_idx, key=f"insp_pmat_{eid}")
        new_inhib = st.slider("Line Inhibitor Eff (%)", 0.0, 95.0, float(conn.get("inhibitor_efficiency_pct", 0.0) or 0.0), 5.0, key=f"insp_pinh_{eid}")

        patch: Dict[str, Any] = {}
        if bool(v_open) != bool(int(conn.get("valve_open", 1) if conn.get("valve_open") is not None else 1)):
            patch["valve_open"] = 1 if v_open else 0
        if abs(float(new_nps) - cur_nps) > 0.01:
            patch["nps_in"] = float(new_nps)
        if new_sched != cur_sched:
            patch["schedule"] = new_sched
        if new_mat != cur_mat:
            patch["material"] = new_mat
        if abs(float(new_inhib) - float(conn.get("inhibitor_efficiency_pct", 0.0) or 0.0)) > 0.1:
            patch["inhibitor_efficiency_pct"] = float(new_inhib)
        if patch:
            existing = dict(p_ov.get(eid, {}))
            existing.update(patch)
            p_ov[eid] = existing
            st.rerun()

        h = ps.hydraulics
        m1, m2 = st.columns(2)
        m1.metric("Flow (O / W)", f"{ps.stream.oil_bpd:,.0f} / {ps.stream.water_bpd:,.0f} bbl/d", delta=f"{ps.stream.gas_mcfd:,.0f} Mcf/d gas", delta_color="off")
        m2.metric("Pressure", f"{h.p_in_psig:.1f} → {h.p_out_psig:.1f} psig", delta=f"ΔP {h.dp_total_psi:.2f} psi", delta_color="off")
        m3, m4 = st.columns(2)
        m3.metric("Velocity", f"{h.v_mix_fps:.1f} ft/s", delta=f"{h.erosion_ratio * 100:.0f}% API 14E", delta_color="inverse" if h.erosion_ratio >= 0.85 else "off")
        m4.metric("Straight / Elbow CR", f"{ps.corrosion.modeled_cr_mpy:.1f} / {ps.corrosion.elbow_cr_mpy:.1f} mpy", delta=ps.remaining_life.status, delta_color="off")

        _render_why_red_card("Why Is It Red?", ps.corrosion.why_red, ps.remaining_life.status)

        if experience_mode == "Engineer":
            with st.container(border=True):
                st.caption("Engineering hydraulic & stress breakdown")
                st.write(f"**Flow regime:** {h.flow_regime} | **Elbows detected:** {h.path.elbow_count} | **Length:** {h.path.length_ft:.1f} ft")
                st.write(f"**Re:** {h.reynolds_num:,.0f} | **f:** {h.friction_factor:.4f} | **Wall shear:** {h.wall_shear_pa:.2f} Pa")
                st.write(f"**Barlow VM stress:** {h.von_mises_stress_psi:,.0f} psi ({h.stress_utilization_pct:.1f}% allow) | **B31.3 t_min:** {h.geom.b313_min_thk_in:.3f} in.")
                if ps.corrosion.tol_cr_mpy > 0:
                    st.write(f"**TOL condensation:** {ps.corrosion.tol_cr_mpy:.1f} mpy")
                st.code(ps.corrosion.formula_text, language="text")
        if ps.network_warnings:
            for w in ps.network_warnings:
                st.warning(w)
        return

    # Asset / Vessel Inspector
    asset = next((a for a in eff_assets if int(a["id"]) == eid), None)
    ns = solution.nodes.get(eid)
    if asset is None or ns is None:
        st.info("Selected vessel is not in the active filter.")
        return

    st.subheader(f":material/precision_manufacturing: {asset['tag']}")
    st.caption(f"{asset['name']} • {asset['equipment_type']} ({asset['material']})")

    eq_type = str(asset["equipment_type"])
    k1, k2 = st.columns(2)
    k1.metric("Status / RL", ns.remaining_life.status, delta=_format_rl(ns.remaining_life.remaining_life_yr), delta_color="off")
    k2.metric("Modeled CR", f"{ns.corrosion.modeled_cr_mpy:.1f} mpy", delta=ns.corrosion.governing_mechanism, delta_color="off")

    st.button(
        "Open Deep 3D Cutaway & Full Simulator",
        icon=":material/open_in_new:",
        type="primary",
        width="stretch",
        key=f"jump_sim_{eid}",
        on_click=_jump_to_asset_simulator,
        args=(eid,),
    )

    patch_a: Dict[str, Any] = {}
    if eq_type == "Well":
        st.markdown("**Live What-If Well Production**")
        input_style = "Oil / Water / Gas"
        if experience_mode == "Engineer":
            input_style = st.segmented_control(
                "Input basis", ["Oil / Water / Gas", "Liquid + WC%"], default="Oil / Water / Gas", key=f"insp_basis_{eid}"
            ) or "Oil / Water / Gas"

        cur_oil = float(asset.get("oil_bpd", 0.0) or 0.0)
        cur_wat = float(asset.get("water_bpd", 0.0) or 0.0)
        cur_gas = float(asset.get("gas_mcfd", 0.0) or 0.0)
        cur_p = float(asset.get("pressure_psig", 200.0) or 200.0)
        cur_sand = float(asset.get("sand_lb_per_1000bbl", 0.0) or 0.0)
        cur_si = bool(int(asset.get("is_shut_in", 0) or 0))

        shut_in = st.toggle("Shut-in well", value=cur_si, key=f"insp_si_{eid}")
        if input_style == "Oil / Water / Gas":
            wc1, wc2 = st.columns(2)
            new_oil = wc1.number_input("Oil (bbl/d)", 0.0, 50000.0, cur_oil, 50.0, key=f"insp_oil_{eid}")
            new_wat = wc2.number_input("Water (bbl/d)", 0.0, 100000.0, cur_wat, 50.0, key=f"insp_wat_{eid}")
            wc3, wc4 = st.columns(2)
            new_gas = wc3.number_input("Gas (Mcf/d)", 0.0, 100000.0, cur_gas, 50.0, key=f"insp_gas_{eid}")
            new_p = wc4.number_input("Tubing P (psig)", 0.0, 3000.0, cur_p, 10.0, key=f"insp_tp_{eid}")
        else:
            cur_liq = cur_oil + cur_wat
            cur_wc = (cur_wat / cur_liq * 100.0) if cur_liq > 0 else 0.0
            wc1, wc2 = st.columns(2)
            liq_in = wc1.number_input("Total Liquid (bbl/d)", 0.0, 150000.0, cur_liq, 50.0, key=f"insp_liq_{eid}")
            wc_in = wc2.slider("Water Cut (%)", 0.0, 100.0, cur_wc, 1.0, key=f"insp_wcp_{eid}")
            new_oil = round(liq_in * (1.0 - wc_in / 100.0), 2)
            new_wat = round(liq_in * (wc_in / 100.0), 2)
            wc3, wc4 = st.columns(2)
            new_gas = wc3.number_input("Gas (Mcf/d)", 0.0, 100000.0, cur_gas, 50.0, key=f"insp_gas2_{eid}")
            new_p = wc4.number_input("Tubing P (psig)", 0.0, 3000.0, cur_p, 10.0, key=f"insp_tp2_{eid}")

        new_sand = st.slider("Sand (lb / 1,000 bbl)", 0.0, 80.0, cur_sand, 1.0, key=f"insp_sand_{eid}")
        tot_liq = new_oil + new_wat
        wc_disp = (new_wat / tot_liq * 100.0) if tot_liq > 0 else 0.0
        gor_disp = f"{new_gas * 1000.0 / new_oil:,.0f} scf/bbl" if new_oil > 0 else "—"
        st.caption(f"Total liquid: **{tot_liq:,.0f} bbl/d** • WC: **{wc_disp:.1f}%** • Gas: **{new_gas / 1000.0:.2f} MMscf/d** • GOR: **{gor_disp}**")

        if shut_in != cur_si:
            patch_a["is_shut_in"] = 1 if shut_in else 0
        if abs(new_oil - cur_oil) > 0.1:
            patch_a["oil_bpd"] = float(new_oil)
        if abs(new_wat - cur_wat) > 0.1:
            patch_a["water_bpd"] = float(new_wat)
        if abs(new_gas - cur_gas) > 0.1:
            patch_a["gas_mcfd"] = float(new_gas)
        if abs(new_oil - cur_oil) > 0.1 or abs(new_wat - cur_wat) > 0.1:
            patch_a["flow_bpd"] = float(tot_liq)
            patch_a["water_cut_pct"] = round(wc_disp, 2)
        if abs(new_gas - cur_gas) > 0.1:
            patch_a["gas_mmscfd"] = round(new_gas / 1000.0, 4)
        if abs(new_p - cur_p) > 0.1:
            patch_a["pressure_psig"] = float(new_p)
        if abs(new_sand - cur_sand) > 0.1:
            patch_a["sand_lb_per_1000bbl"] = float(new_sand)
    else:
        if eq_type in {"Storage Tank", "Gun Barrel", "Water Disposal (SWD)"}:
            cur_bl = bool(int(asset.get("gas_blanketed", 1) if asset.get("gas_blanketed") is not None else 1))
            new_bl = st.toggle("Gas Blanket Intact (blocks O₂)", value=cur_bl, key=f"insp_bl_{eid}")
            cur_o2 = float(asset.get("dissolved_o2_ppb", 0.0) or 0.0)
            new_o2 = st.slider("Dissolved O₂ (ppb)", 0.0, 1000.0, cur_o2, 25.0, key=f"insp_o2_{eid}")
            if new_bl != cur_bl:
                patch_a["gas_blanketed"] = 1 if new_bl else 0
            if abs(new_o2 - cur_o2) > 0.5:
                patch_a["dissolved_o2_ppb"] = float(new_o2)
        if eq_type in {"Chemical Injection Skid"} or experience_mode == "Engineer":
            cur_inh = float(asset.get("inhibitor_efficiency_pct", 0.0) or 0.0)
            new_inh = st.slider("Inhibitor Efficiency (%)", 0.0, 95.0, cur_inh, 5.0, key=f"insp_inh_{eid}")
            if abs(new_inh - cur_inh) > 0.1:
                patch_a["inhibitor_efficiency_pct"] = float(new_inh)
        if eq_type in {"Transfer Pump", "Choke / Heater"}:
            cur_dp = float(asset.get("delta_p_psig", 0.0) or 0.0)
            lbl = "Pump Boost +ΔP (psi)" if eq_type == "Transfer Pump" else "Choke Drop −ΔP (psi)"
            new_dp = st.number_input(lbl, 0.0, 1500.0, abs(cur_dp), 10.0, key=f"insp_dp_{eid}")
            if abs(new_dp - abs(cur_dp)) > 0.1:
                patch_a["delta_p_psig"] = float(new_dp)

    if patch_a:
        existing_a = dict(a_ov.get(eid, {}))
        existing_a.update(patch_a)
        a_ov[eid] = existing_a
        st.rerun()

    if ns.sizing is not None:
        sz = ns.sizing
        with st.container(border=True):
            res_txt = f"{sz.residence_time_min:.1f} min" if sz.residence_time_min is not None else "Idle"
            st.caption(f"Separator sizing check — **{sz.status}**")
            st.write(f"Residence time: **{res_txt}** (target {sz.target_min_res_min:.0f}–{sz.target_max_res_min:.0f} min) • Gas load: **{sz.gas_capacity_pct:.0f}%** • Sand: **{sz.sand_lb_day:.1f} lb/d**")
            for note in sz.notes:
                st.caption(note)

    _render_why_red_card("Why Is It Red?", ns.corrosion.why_red, ns.remaining_life.status)

    if experience_mode == "Engineer":
        with st.container(border=True):
            st.caption("Process & corrosion chemistry")
            st.write(f"**Inlet:** {ns.stream_in.oil_bpd:,.0f} oil / {ns.stream_in.water_bpd:,.0f} H₂O / {ns.stream_in.gas_mcfd:,.0f} Mcf @ {ns.stream_in.pressure_psig:.1f} psig")
            st.write(f"**P_CO₂:** {ns.corrosion.p_co2_psia:.2f} psia | **P_H₂S:** {ns.corrosion.p_h2s_psia:.4f} psia | **O₂:** {ns.corrosion.effective_o2_ppb:.0f} ppb | **Inhib:** {ns.stream_out.inhibitor_efficiency_pct:.0f}%")
            st.code(ns.corrosion.formula_text, language="text")


def _render_3d_facility_view(
    filtered_assets: List[Dict[str, Any]],
    all_assets: List[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    connections: List[Dict[str, Any]],
    selected_sites: List[str],
    solution: network_solver.FacilitySolution,
    eff_all_assets: List[Dict[str, Any]],
    eff_connections: List[Dict[str, Any]],
) -> None:
    exp_mode = str(st.session_state.get("experience_mode", "Operator"))
    st.header("3D Facility Fluid & Corrosion Twin")
    st.caption(
        "Live steady-state multiphase flow, per-vertex contour heatmaps across pipes & vessels, and synced 2D P&ID schematic."
    )

    _render_facility_quick_bar(all_assets, "view3d")

    # Active What-If override banner
    n_ov_a = len(st.session_state.get("what_if_asset_overrides", {}))
    n_ov_p = len(st.session_state.get("what_if_pipe_overrides", {}))
    if n_ov_a + n_ov_p > 0:
        wb1, wb2, wb3 = st.columns([2.6, 0.9, 1.1])
        wb1.warning(f"Active What-If preview ({n_ov_a} vessel(s), {n_ov_p} pipe(s) modified) — database untouched.")
        if wb2.button("Reset What-If", width="stretch", icon=":material/restart_alt:"):
            _clear_what_if()
            st.rerun()
        if wb3.button("Save What-If to DB", type="primary", width="stretch", icon=":material/save:"):
            saved = _save_what_if_to_db(all_assets)
            st.toast(f"Saved {saved['assets']} vessel(s) and {saved['pipes']} pipe(s) to database.")
            st.rerun()

    # Guided ESP Walkthrough (anchored on ESP Pad — Flow to Sales)
    if any(a["site"] == db_config.ESP_DEMO_SITE for a in all_assets):
        with st.expander("Guided ESP walkthrough (4 quick steps)", expanded=(exp_mode == "Operator" and db_config.ESP_DEMO_SITE in selected_sites)):
            wc = st.columns(4)
            wc[0].button("1. ESP-101 (400/1200/800)", width="stretch", on_click=_select_walkthrough_step, args=(all_assets, connections, "asset", "ESP-101", "Flow Path"))
            wc[1].button("2. FL-E101 Elbow Hotspots", width="stretch", on_click=_select_walkthrough_step, args=(all_assets, connections, "pipe", "FL-E101", "Risk Hotspots"))
            wc[2].button("3. MAN-E1 Valve Diverter", width="stretch", on_click=_select_walkthrough_step, args=(all_assets, connections, "pipe", "FL-E102", "Flow Path"))
            wc[3].button("4. TK-E1 O₂ Ingress", width="stretch", on_click=_select_walkthrough_step, args=(all_assets, connections, "asset", "TK-E1", "Risk Hotspots"))

    all_sites = sorted({a["site"] for a in all_assets})
    default_site = selected_sites[0] if len(selected_sites) == 1 else (
        selected_sites[0] if selected_sites else (all_sites[0] if all_sites else "Battery 1")
    )

    if not filtered_assets:
        st.info(
            "No vessels shown for the active facility filter — click a facility button above, or use **+ Add Vessel** inside the 3D toolbar."
        )

    # Role-gated compact overlay toolbar
    bar1, bar2, bar3, bar4 = st.columns([1.4, 1.5, 0.7, 0.75], vertical_alignment="bottom")
    layout_mode = bar1.segmented_control(
        "Workspace Layout",
        ["3D View", "Split 3D + 2D PFD", "2D PFD"],
        default="3D View",
        key="facility_layout_mode",
        width="stretch",
    ) or "3D View"

    custom_bounds: Optional[tuple[float, float]] = None
    if exp_mode == "Operator":
        preset = bar2.segmented_control(
            "Overlay Preset",
            list(threejs_viewer.OPERATOR_PRESET_MAP.keys()),
            default="Flow Path",
            key="op_contour_preset",
            width="stretch",
        ) or "Flow Path"
        contour_mode = threejs_viewer.OPERATOR_PRESET_MAP[preset]
        animate_flow = True
        show_hotspots = True
    else:
        contour_mode = bar2.selectbox(
            "Contour Field",
            threejs_viewer.CONTOUR_MODES,
            key="eng_contour_mode",
        )
        animate_flow = True
        show_hotspots = True

    show_piping = bar3.checkbox("Piping", value=True, key="chk_show_piping")
    show_labels = bar4.checkbox("Tags", value=True, key="chk_show_labels")

    if exp_mode == "Engineer":
        ec1, ec2, ec3, ec4 = st.columns([0.9, 0.9, 0.8, 0.8], vertical_alignment="bottom")
        animate_flow = ec1.checkbox("Animate flow particles", value=True, key="eng_anim_flow")
        show_hotspots = ec2.checkbox("Show elbow hotspots", value=True, key="eng_hotspots")
        use_custom = ec3.checkbox("Custom scale bounds", value=False, key="eng_use_bounds")
        if use_custom:
            b_lo = st.number_input("Scale Min", value=0.0, step=5.0, key="eng_scale_min")
            b_hi = st.number_input("Scale Max", value=100.0, step=10.0, key="eng_scale_max")
            if b_hi > b_lo:
                custom_bounds = (float(b_lo), float(b_hi))
        if ec4.button("Clear Selection", width="stretch"):
            st.session_state["selected_entity"] = None
            st.rerun()

    glb_cache: Dict[str, bytes] = st.session_state.setdefault("threejs_glb_cache", {})
    sel_entity = st.session_state.get("selected_entity")

    scene_col, info_col = st.columns([2.35, 1.05])
    with scene_col:
        if layout_mode in {"3D View", "Split 3D + 2D PFD"}:
            view_h = 460 if layout_mode == "Split 3D + 2D PFD" else 650
            comp_evt = threejs_viewer.render_facility_scene(
                assets=filtered_assets,
                evaluations=evaluations,
                glb_cache=glb_cache,
                connections=eff_connections,
                color_by=contour_mode,
                show_piping=show_piping,
                show_labels=show_labels,
                default_site=default_site,
                sites=all_sites,
                height=view_h,
                solution=solution,
                animate_flow=animate_flow,
                show_hotspots=show_hotspots,
                custom_bounds=custom_bounds,
                selected_entity=sel_entity,
                experience_mode=exp_mode,
            )
            if isinstance(comp_evt, dict):
                if comp_evt.get("action") == "select":
                    nonce = comp_evt.get("nonce")
                    if nonce and st.session_state.get("last_threejs_select_nonce") != nonce:
                        st.session_state["last_threejs_select_nonce"] = nonce
                        st.session_state["selected_entity"] = {"kind": comp_evt["kind"], "id": int(comp_evt["id"])}
                        st.rerun()
                elif comp_evt.get("save_nonce"):
                    nonce = comp_evt["save_nonce"]
                    if st.session_state.get("last_layout_save_nonce") != nonce:
                        summary = db_config.apply_layout_edits(
                            asset_transforms=comp_evt.get("asset_transforms", []),
                            new_connections=comp_evt.get("new_connections", []),
                            deleted_connection_ids=comp_evt.get("deleted_connection_ids", []),
                            new_assets=comp_evt.get("new_assets", []),
                            deleted_asset_ids=comp_evt.get("deleted_asset_ids", []),
                        )
                        st.session_state["last_layout_save_nonce"] = nonce
                        st.toast(
                            f"Saved to DB: +{summary['added_assets']} / -{summary['deleted_assets']} vessel(s), "
                            f"{summary['moved']} moved/rotated, +{summary['added']} / -{summary['deleted']} pipe(s)."
                        )
                        st.rerun()

        if layout_mode in {"Split 3D + 2D PFD", "2D PFD"}:
            pfd_h = 370 if layout_mode == "Split 3D + 2D PFD" else 560
            pfd_evt = pfd_viewer.render_pfd_schematic(
                assets=filtered_assets,
                connections=eff_connections,
                solution=solution,
                contour_mode=contour_mode,
                selected_entity=sel_entity,
                experience_mode=exp_mode,
                height=pfd_h,
            )
            if isinstance(pfd_evt, dict) and pfd_evt.get("nonce"):
                nonce = pfd_evt["nonce"]
                if st.session_state.get("last_pfd_nonce") != nonce:
                    st.session_state["last_pfd_nonce"] = nonce
                    if pfd_evt.get("action") == "select":
                        st.session_state["selected_entity"] = {"kind": pfd_evt["kind"], "id": int(pfd_evt["id"])}
                        st.rerun()
                    elif pfd_evt.get("action") == "toggle_valve":
                        cid = int(pfd_evt["connection_id"])
                        p_ov = st.session_state.setdefault("what_if_pipe_overrides", {})
                        existing = dict(p_ov.get(cid, {}))
                        existing["valve_open"] = 1 if pfd_evt["valve_open"] else 0
                        p_ov[cid] = existing
                        st.rerun()

        st.caption(
            "Phase beads: **Green** = Oil • **Blue** = Water • **Yellow** = Gas • **Red disc** = Closed valve • **Orange/Red sphere** = Elbow hotspot"
        )

    with info_col:
        _render_docked_inspector(
            selected_entity=sel_entity,
            eff_assets=eff_all_assets,
            eff_conns=eff_connections,
            solution=solution,
            experience_mode=exp_mode,
        )

    st.divider()
    kit_exp = st.expander("Parametric Vessel Kit Configurator & .glb Export", expanded=False)
    if kit_exp.open if hasattr(kit_exp, "open") else True:
        with kit_exp:
            import json

            k_left, k_right = st.columns([1.0, 2.0])
            with k_left:
                vessel = st.selectbox("Vessel Preset", threejs_viewer.KIT_VESSEL_TYPES, key="kit_vessel_type")
                params: Dict[str, Any] = {}
                if vessel == "water_oil_tanks":
                    preset_h = st.segmented_control("Tank Height Preset", ["16 ft", "20 ft", "25 ft"], default="16 ft", key="kit_tank_preset") or "16 ft"
                    default_h = {"16 ft": 16.0, "20 ft": 20.0, "25 ft": 25.0}.get(preset_h, 16.0)
                    params["oil_height_ft"] = st.slider("Oil Tank Height (ft)", 10.0, 32.0, default_h, 0.5, key="kit_oil_h")
                    params["water_height_ft"] = st.slider("Water Tank Height (ft)", 10.0, 32.0, default_h, 0.5, key="kit_wat_h")
                    params["tank_diameter_ft"] = st.slider("Tank Diameter (ft)", 8.0, 18.0, 12.0, 0.5, key="kit_tank_d")
                elif vessel == "gun_barrel":
                    params["tank_height_ft"] = st.slider("Shell Height (ft)", 10.0, 32.0, 16.0, 0.5, key="kit_gb_h")
                    params["tank_diameter_ft"] = st.slider("Diameter (ft)", 8.0, 18.0, 12.0, 0.5, key="kit_gb_d")
                elif vessel == "tester_vessel":
                    params["shell_length_ft"] = st.slider("Shell Length (ft)", 7.0, 20.0, 10.2, 0.5, key="kit_tv_l")
                    params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.5, 6.0, 3.8, 0.2, key="kit_tv_d")
                elif vessel == "two_phase_separator":
                    params["shell_height_ft"] = st.slider("Shell Height (ft)", 7.0, 22.0, 10.6, 0.5, key="kit_s2_h")
                    params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.8, 7.5, 4.5, 0.2, key="kit_s2_d")
                elif vessel == "three_phase_heater_treater":
                    params["shell_length_ft"] = st.slider("Shell Length (ft)", 12.0, 32.0, 16.6, 0.5, key="kit_ht_l")
                    params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 4.5, 10.0, 6.3, 0.2, key="kit_ht_d")

                kit_glb = _cached_model_glb(vessel, json.dumps(params, sort_keys=True))
                st.download_button(
                    label=f"Download {vessel}.glb ({len(kit_glb) / 1024:.0f} KB)",
                    data=kit_glb,
                    file_name=f"{vessel}.glb",
                    mime="model/gltf-binary",
                    width="stretch",
                )
            with k_right:
                threejs_viewer.render_single_glb_viewer(kit_glb, accent_color="#2B6CB0", height=440)

    with st.expander("Manage Piping Connections (3D Flowlines)", expanded=False):
        p_left, p_right = st.columns([1.4, 1])
        with p_left:
            if eff_connections:
                cdf = pd.DataFrame(eff_connections)
                show_cols = [c for c in ["id", "pipe_tag", "from_tag", "to_tag", "fluid_type", "nps_in", "schedule", "valve_open", "notes"] if c in cdf.columns]
                st.dataframe(cdf[show_cols], width="stretch", hide_index=True)
                del_opts = {f"#{c['id']}: {c.get('pipe_tag', '')} {c['from_tag']} → {c['to_tag']} ({c['fluid_type']})": int(c["id"]) for c in eff_connections}
                sel_del = st.selectbox("Select Connection to Delete", list(del_opts.keys()))
                if st.button("Delete Selected Connection"):
                    db_config.delete_connection(del_opts[sel_del])
                    st.warning("Connection deleted.")
                    st.rerun()
            else:
                st.info("No piping connections defined yet.")

        with p_right:
            with st.form("add_conn_form"):
                st.markdown("**Add Piping Connection**")
                tag_map = {f"{a['tag']} ({a['site']})": int(a["id"]) for a in all_assets}
                labels = list(tag_map.keys())
                src_lbl = st.selectbox("From Asset", labels, index=0)
                dst_lbl = st.selectbox("To Asset", labels, index=min(1, len(labels) - 1))
                fluid = st.selectbox("Fluid Stream", db_config.FLUID_STREAM_TYPES)
                nps_new = st.selectbox("Pipe NPS (in.)", db_config.PIPE_NPS_OPTIONS, index=db_config.PIPE_NPS_OPTIONS.index(3.0))
                notes = st.text_input("Notes", value="")
                if st.form_submit_button("Add Connection", type="primary", width="stretch"):
                    if tag_map[src_lbl] == tag_map[dst_lbl]:
                        st.error("Source and destination assets must be different.")
                    else:
                        db_config.create_connection(
                            tag_map[src_lbl],
                            tag_map[dst_lbl],
                            fluid,
                            notes.strip(),
                            pipe_props={"nps_in": float(nps_new), "design_phase": fluid},
                        )
                        st.success("Piping connection added.")
                        st.rerun()


def _render_asset_simulator(
    assets: List[Dict[str, Any]], inspections_by_asset: Dict[int, List[Dict[str, Any]]]
) -> None:
    st.header("Asset Digital Twin & What-If Simulator")
    if not assets:
        st.warning("No assets available with the current filters.")
        return

    labels = {f"{a['tag']} — {a['name']} ({a['equipment_type']})": a for a in assets}
    label_list = list(labels.keys())
    pre_idx = 0
    if "sim_asset_id" in st.session_state:
        target_id = int(st.session_state["sim_asset_id"])
        for i, lbl in enumerate(label_list):
            if int(labels[lbl]["id"]) == target_id:
                pre_idx = i
                break
    selected_label = st.selectbox("Select Facility Asset", label_list, index=pre_idx)
    asset = labels[selected_label]
    aid = int(asset["id"])
    insps = inspections_by_asset.get(aid, [])

    base_corr, base_rl, meas = physics.evaluate_asset(asset, insps)

    with st.expander("Asset Metadata & Field Notes", expanded=False):
        m1, m2, m3, m4 = st.columns(4)
        m1.write(f"**Site:** {asset['site']}")
        m2.write(f"**Equipment:** {asset['equipment_type']}")
        m3.write(f"**Service:** {asset['service']}")
        m4.write(f"**Flow:** {asset['flow_bpd']:,.0f} bbl/d | {asset['gas_mmscfd']:.2f} MMscf/d")
        m1.write(f"**Nominal t:** {asset['nominal_thk_in']:.3f} in.")
        m2.write(f"**Current t:** {asset['current_thk_in']:.3f} in.")
        m3.write(f"**Min t (t_min):** {asset['min_thk_in']:.3f} in.")
        m4.write(f"**Last Inspection:** {asset['last_inspection_date'] or 'N/A'}")
        if asset.get("notes"):
            st.caption(f"Notes: {asset['notes']}")

    ctrl_col, res_col = st.columns([1, 1.8])

    with ctrl_col:
        st.subheader("What-If Operating Inputs")
        st.caption("Adjust sliders to test upsets, chemical treatments, or alloy upgrades (does not overwrite DB).")
        wi_material = st.selectbox(
            "Material",
            db_config.MATERIALS,
            index=db_config.MATERIALS.index(asset["material"]) if asset["material"] in db_config.MATERIALS else 0,
            key=f"mat_{aid}",
        )
        wi_coating = st.selectbox(
            "Internal Coating",
            db_config.COATING_OPTIONS,
            index=db_config.COATING_OPTIONS.index(asset["coating_status"]) if asset["coating_status"] in db_config.COATING_OPTIONS else 0,
            key=f"coat_{aid}",
        )
        wi_pressure = st.slider("Pressure (psig)", 0.0, 1500.0, float(min(1500.0, asset["pressure_psig"])), 5.0, key=f"p_{aid}")
        wi_temp = st.slider("Temperature (°F)", 40.0, 260.0, float(min(260.0, max(40.0, asset["temp_f"]))), 1.0, key=f"t_{aid}")
        wi_wc = st.slider("Bulk Water Cut (%)", 0.0, 100.0, float(asset["water_cut_pct"]), 1.0, key=f"wc_{aid}")
        wi_co2 = st.slider("CO₂ (mol%)", 0.0, 15.0, float(min(15.0, asset["co2_mol_pct"])), 0.1, key=f"co2_{aid}")
        wi_h2s = st.slider("H₂S (ppm)", 0.0, 5000.0, float(min(5000.0, asset["h2s_ppm"])), 5.0, key=f"h2s_{aid}")
        wi_cl = st.slider("Chlorides Cl⁻ (ppm)", 0.0, 200000.0, float(min(200000.0, asset["chloride_ppm"])), 1000.0, key=f"cl_{aid}")
        wi_ph = st.slider("Produced Water pH", 3.0, 8.5, float(min(8.5, max(3.0, asset["ph"]))), 0.1, key=f"ph_{aid}")
        wi_inhib = st.slider("Inhibitor Efficiency (%)", 0.0, 95.0, float(min(95.0, asset["inhibitor_efficiency_pct"])), 5.0, key=f"inh_{aid}")

    wi_cond = physics.FluidConditions(
        equipment_type=asset["equipment_type"],
        material=wi_material,
        pressure_psig=wi_pressure,
        temp_f=wi_temp,
        water_cut_pct=wi_wc,
        co2_mol_pct=wi_co2,
        h2s_ppm=wi_h2s,
        chloride_ppm=wi_cl,
        ph=wi_ph,
        coating_status=wi_coating,
        inhibitor_efficiency_pct=wi_inhib,
    )
    wi_corr = physics.calculate_corrosion(wi_cond)
    wi_gov_cr = max(wi_corr.modeled_cr_mpy, meas[0]) if meas is not None else wi_corr.modeled_cr_mpy
    wi_rl = physics.calculate_remaining_life(
        current_thk_in=float(asset["current_thk_in"]),
        min_thk_in=float(asset["min_thk_in"]),
        governing_cr_mpy=wi_gov_cr,
        equipment_type=asset["equipment_type"],
    )

    with res_col:
        st.subheader(f"Results — {asset['tag']} ({wi_corr.regime})")
        k1, k2, k3, k4 = st.columns(4)
        k1.metric(
            "Modeled CR",
            f"{wi_corr.modeled_cr_mpy:.2f} mpy",
            delta=f"{wi_corr.modeled_cr_mpy - base_corr.modeled_cr_mpy:+.2f} vs DB",
            delta_color="inverse",
        )
        k2.metric(
            "Measured CR",
            f"{meas[0]:.2f} mpy" if meas is not None else "No history",
            delta=f"{meas[1]:.1f} yr span" if meas is not None else None,
            delta_color="off",
        )
        k3.metric(
            "Remaining Life",
            _format_rl(wi_rl.remaining_life_yr),
            delta=wi_rl.status,
            delta_color="off",
        )
        k4.metric(
            "Next Insp Cap",
            _format_rl(wi_rl.next_inspection_yr),
            delta=f"max {wi_rl.max_interval_cap_yr:.0f} yr",
            delta_color="off",
        )

        p1, p2, p3, p4 = st.columns(4)
        p1.metric("P_CO₂", f"{wi_corr.p_co2_psia:.2f} psia")
        p2.metric("P_H₂S", f"{wi_corr.p_h2s_psia:.4f} psia")
        ratio_txt = f"{wi_corr.co2_h2s_ratio:.0f}:1" if wi_corr.co2_h2s_ratio is not None else "∞ (sweet)"
        p3.metric("CO₂ / H₂S Ratio", ratio_txt)
        p4.metric("Rem. Allowance", f"{wi_rl.corrosion_allowance_in:.3f} in.")

        st.markdown("#### 3D Vessel View")
        view_mode = st.selectbox(
            "Select 3D View",
            [
                "Normal View",
                "Water & Oil Cut",
                "Analytical Multiphysics Contours",
            ],
            key=f"asset_3d_view_{aid}",
        )

        if view_mode == "Normal View":
            vessel_glb, vessel_model_key = _get_asset_glb(asset)
            threejs_viewer.render_single_glb_viewer(
                vessel_glb,
                accent_color=STATUS_COLORS.get(wi_rl.status, "#64748B"),
                height=420,
            )
            v_note_col, v_dl_col = st.columns([2.2, 1.0])
            v_note_col.caption(threejs_viewer.corrosion_zone_note(asset["equipment_type"]))
            v_dl_col.download_button(
                f"Download {asset['tag']}.glb ({len(vessel_glb) / 1024:.0f} KB)",
                data=vessel_glb,
                file_name=f"{asset['tag']}_{vessel_model_key}.glb",
                mime="model/gltf-binary",
                use_container_width=True,
            )
        elif view_mode == "Water & Oil Cut":
            cut_fig, cut_note = multiphysics_3d.build_water_oil_cut_figure(
                asset, wi_wc, wi_corr, wi_rl
            )
            st.plotly_chart(cut_fig, use_container_width=True)
            wc1, wc2, wc3 = st.columns(3)
            wc1.metric("Water Cut", f"{wi_wc:.0f}%")
            wc2.metric("Oil Cut", f"{100.0 - wi_wc:.0f}%")
            wc3.metric("Water-Wetting Factor", f"{wi_corr.f_wc:.2f}")
            st.caption(cut_note)
        else:
            mc1, mc2, mc3, mc4 = st.columns([1.8, 0.9, 1.0, 0.8])
            contour_field = mc1.selectbox(
                "Contour Field",
                multiphysics_3d.CONTOUR_FIELDS,
                key=f"mp_field_{aid}",
            )
            colorscale = mc2.selectbox(
                "Colorscale",
                multiphysics_3d.COLORSCALES,
                key=f"mp_cmap_{aid}",
            )
            is_stress = contour_field == multiphysics_3d.CONTOUR_FIELDS[0]
            stress_comp = mc3.selectbox(
                "Stress Component",
                multiphysics_3d.STRESS_COMPONENTS,
                disabled=not is_stress,
                key=f"mp_scomp_{aid}",
            )
            show_wire = mc4.checkbox("Wireframe", value=True, key=f"mp_wire_{aid}")

            mp_fig, mp_meta = multiphysics_3d.build_multiphysics_figure(
                asset=asset,
                cond=wi_cond,
                corr=wi_corr,
                rl=wi_rl,
                field_name=contour_field,
                colorscale=colorscale,
                show_wireframe=show_wire,
                stress_component=stress_comp,
            )
            st.plotly_chart(mp_fig, use_container_width=True)

            unit = mp_meta["unit"]
            fmt = ".3f" if unit == "in." else (".0f" if unit == "psi" else ".1f")
            mk1, mk2, mk3 = st.columns(3)
            mk1.metric("Min", f"{mp_meta['min']:{fmt}} {unit}")
            mk2.metric("Mean", f"{mp_meta['mean']:{fmt}} {unit}")
            mk3.metric(
                "Max",
                f"{mp_meta['max']:{fmt}} {unit}",
                delta="Screening Limit Exceeded" if mp_meta["exceed"] else "Within Screening Band",
                delta_color="inverse" if mp_meta["exceed"] else "normal",
            )
            if mp_meta["exceed"]:
                st.warning(f"Analytical screening alert: {mp_meta['note']}")
            else:
                st.caption(mp_meta["note"])
            with st.expander("Contour Field Equation (Screening Basis)", expanded=False):
                st.latex(mp_meta["formula"])
                st.caption("Analytical screening contours — not a substitute for formal FEA, ASME VIII Div 2, or API 579 FFS.")

        st.markdown("#### Material & Chemistry Screening Alerts")
        if not wi_corr.alerts:
            st.success("No material or damage screening alerts triggered for these conditions.")
        else:
            for alert in sorted(wi_corr.alerts, key=lambda a: ALERT_ORDER.get(a.severity, 9)):
                msg = f"**{alert.title}** (`{alert.code}`): {alert.detail}"
                if alert.severity == "critical":
                    st.error(msg)
                elif alert.severity == "warning":
                    st.warning(msg)
                else:
                    st.info(msg)

        st.markdown("#### Transparent Equation Breakdown (Audit View)")
        st.latex(
            r"\log_{10}(V_{\text{cor,base}}) = 5.8 - \frac{1710}{T_K} + 0.67\log_{10}(P_{\text{CO}_2,\text{bar}})"
        )
        st.code(wi_corr.formula_text, language="text")
        factors_df = pd.DataFrame(
            [
                {"Term": "Base CO₂ (de Waard-Milliams)", "Value": f"{wi_corr.base_mpy:.2f} mpy ({wi_corr.base_mm_yr:.3f} mm/yr)", "Note": f"T = {wi_corr.temp_k:.1f} K, P_CO2 = {wi_corr.p_co2_bar:.4f} bar"},
                {"Term": "f_pH", "Value": f"{wi_corr.f_ph:.3f}", "Note": f"pH = {wi_ph:.1f}"},
                {"Term": "f_scale (FeCO₃)", "Value": f"{wi_corr.f_scale:.3f}", "Note": "Taper above 150 °F when pH ≥ 5.2"},
                {"Term": "f_wc (Water-wetting)", "Value": f"{wi_corr.f_wc:.3f}", "Note": "Floor 0.85 applied (tank/separator bottom)" if wi_corr.effective_water_wet_override else f"Bulk WC = {wi_wc:.0f}%"},
                {"Term": "f_Cl (Brine conductivity)", "Value": f"{wi_corr.f_cl:.3f}", "Note": f"Cl⁻ = {wi_cl:,.0f} ppm (CS only)"},
                {"Term": "f_H2S (Film regime)", "Value": f"{wi_corr.f_h2s:.3f}", "Note": wi_corr.regime},
                {"Term": "f_mat (General alloy)", "Value": f"{wi_corr.f_mat:.3f}", "Note": f"{wi_material} (localized risks checked separately)"},
                {"Term": "f_coating × f_inhibitor", "Value": f"{wi_corr.f_mitigation:.4f}", "Note": f"{wi_coating} ({wi_corr.f_coating:.2f}) × {wi_inhib:.0f}% eff ({wi_corr.f_inhibitor:.2f})"},
            ]
        )
        st.dataframe(factors_df, use_container_width=True, hide_index=True)

    st.divider()
    sc1, sc2, sc3 = st.columns(3)

    with sc1:
        st.subheader("Sensitivity: CR vs Temperature")
        temps = list(range(60, 245, 5))
        t_rates = [
            physics.calculate_corrosion(
                physics.FluidConditions(
                    equipment_type=wi_cond.equipment_type,
                    material=wi_cond.material,
                    pressure_psig=wi_cond.pressure_psig,
                    temp_f=float(t),
                    water_cut_pct=wi_cond.water_cut_pct,
                    co2_mol_pct=wi_cond.co2_mol_pct,
                    h2s_ppm=wi_cond.h2s_ppm,
                    chloride_ppm=wi_cond.chloride_ppm,
                    ph=wi_cond.ph,
                    coating_status=wi_cond.coating_status,
                    inhibitor_efficiency_pct=wi_cond.inhibitor_efficiency_pct,
                )
            ).modeled_cr_mpy
            for t in temps
        ]
        fig_t = go.Figure()
        fig_t.add_trace(go.Scatter(x=temps, y=t_rates, mode="lines", name="Curve", line=dict(color="#2B6CB0", width=2.5)))
        fig_t.add_trace(go.Scatter(x=[wi_temp], y=[wi_corr.modeled_cr_mpy], mode="markers", name="What-If", marker=dict(size=11, color="#D64545")))
        fig_t.update_layout(height=300, xaxis_title="Temp (°F)", yaxis_title="CR (mpy)", margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig_t, use_container_width=True)

    with sc2:
        st.subheader("Sensitivity: CR vs Water Cut")
        wcs = list(range(0, 105, 5))
        wc_rates = [
            physics.calculate_corrosion(
                physics.FluidConditions(
                    equipment_type=wi_cond.equipment_type,
                    material=wi_cond.material,
                    pressure_psig=wi_cond.pressure_psig,
                    temp_f=wi_cond.temp_f,
                    water_cut_pct=float(w),
                    co2_mol_pct=wi_cond.co2_mol_pct,
                    h2s_ppm=wi_cond.h2s_ppm,
                    chloride_ppm=wi_cond.chloride_ppm,
                    ph=wi_cond.ph,
                    coating_status=wi_cond.coating_status,
                    inhibitor_efficiency_pct=wi_cond.inhibitor_efficiency_pct,
                )
            ).modeled_cr_mpy
            for w in wcs
        ]
        fig_w = go.Figure()
        fig_w.add_trace(go.Scatter(x=wcs, y=wc_rates, mode="lines", name="Curve", line=dict(color="#2A9D8F", width=2.5)))
        fig_w.add_trace(go.Scatter(x=[wi_wc], y=[wi_corr.modeled_cr_mpy], mode="markers", name="What-If", marker=dict(size=11, color="#D64545")))
        fig_w.update_layout(height=300, xaxis_title="Water Cut (%)", yaxis_title="CR (mpy)", margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig_w, use_container_width=True)

    with sc3:
        st.subheader("Thickness Projection to t_min")
        horizon = 20
        if wi_rl.remaining_life_yr is not None:
            horizon = int(min(30, max(6, wi_rl.remaining_life_yr + 2)))
        years = list(range(0, horizon + 1))
        proj_thk = [max(0.0, float(asset["current_thk_in"]) - (wi_gov_cr / 1000.0) * y) for y in years]
        fig_p = go.Figure()
        fig_p.add_trace(go.Scatter(x=years, y=proj_thk, mode="lines", name="Projected t (in.)", line=dict(color="#E07A5F", width=2.5)))
        fig_p.add_hline(y=float(asset["min_thk_in"]), line_dash="dash", line_color="#8B0000", annotation_text=f"t_min ({asset['min_thk_in']:.3f} in.)")
        fig_p.update_layout(height=300, xaxis_title="Years from Now", yaxis_title="Thickness (in.)", margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig_p, use_container_width=True)

    st.divider()
    st.subheader(f"Inspection History & Log — {asset['tag']}")
    hist_col, form_col = st.columns([1.4, 1])
    with hist_col:
        if insps:
            idf = pd.DataFrame(insps)[["inspection_date", "measured_thk_in", "method", "inspector", "notes"]]
            st.dataframe(idf, use_container_width=True, hide_index=True)
            if meas is not None:
                st.caption(
                    f"Long-term measured rate: **{meas[0]:.2f} mpy** across **{meas[1]:.2f} yr** "
                    f"({meas[2]} → {meas[3]})."
                )
        else:
            st.info("No thickness inspections logged yet. Add two readings to compute a measured corrosion rate.")

    with form_col:
        with st.form(f"add_insp_{aid}"):
            st.markdown("**Log New Thickness Reading**")
            in_date = st.date_input("Inspection Date", value=date.today())
            in_thk = st.number_input("Measured Thickness (in.)", min_value=0.01, max_value=5.0, value=float(asset["current_thk_in"]), step=0.005, format="%.3f")
            in_method = st.selectbox("Method", ["UT Grid", "UT Spot", "UT Shell", "API 510 Internal", "API 653 Internal", "Corrosion Coupon"])
            in_inspector = st.text_input("Inspector", value="")
            in_notes = st.text_input("Notes", value="")
            update_curr = st.checkbox("Update asset current thickness", value=True)
            if st.form_submit_button("Save Inspection", use_container_width=True):
                db_config.add_inspection(
                    asset_id=aid,
                    inspection_date=in_date.isoformat(),
                    measured_thk_in=float(in_thk),
                    method=in_method,
                    inspector=in_inspector.strip(),
                    notes=in_notes.strip(),
                    update_asset_thickness=update_curr,
                )
                st.success("Inspection saved.")
                st.rerun()


def _asset_form_fields(defaults: Dict[str, Any], key_prefix: str) -> Dict[str, Any]:
    c1, c2, c3 = st.columns(3)
    tag = c1.text_input("Tag *", value=str(defaults.get("tag", "")), key=f"{key_prefix}_tag").strip().upper()
    name = c2.text_input("Asset Name *", value=str(defaults.get("name", "")), key=f"{key_prefix}_name").strip()
    site = c3.text_input("Site / Battery *", value=str(defaults.get("site", "Battery 1")), key=f"{key_prefix}_site").strip()

    eq_types = db_config.EQUIPMENT_TYPES
    eq_idx = eq_types.index(defaults["equipment_type"]) if defaults.get("equipment_type") in eq_types else 0
    mats = db_config.MATERIALS
    mat_idx = mats.index(defaults["material"]) if defaults.get("material") in mats else 0
    coats = db_config.COATING_OPTIONS
    coat_idx = coats.index(defaults["coating_status"]) if defaults.get("coating_status") in coats else 0

    c4, c5, c6 = st.columns(3)
    equipment_type = c4.selectbox("Equipment Type", eq_types, index=eq_idx, key=f"{key_prefix}_type")
    material = c5.selectbox("Material", mats, index=mat_idx, key=f"{key_prefix}_mat")
    coating_status = c6.selectbox("Coating Status", coats, index=coat_idx, key=f"{key_prefix}_coat")

    c7, c8, c9 = st.columns(3)
    service = c7.text_input("Service Description", value=str(defaults.get("service", "")), key=f"{key_prefix}_service").strip()
    pressure_psig = c8.number_input("Pressure (psig)", min_value=0.0, max_value=10000.0, value=float(defaults.get("pressure_psig", 150.0)), step=5.0, key=f"{key_prefix}_p")
    temp_f = c9.number_input("Temperature (°F)", min_value=0.0, max_value=500.0, value=float(defaults.get("temp_f", 120.0)), step=1.0, key=f"{key_prefix}_t")

    c10, c11, c12 = st.columns(3)
    flow_bpd = c10.number_input("Liquid Flow (bbl/d)", min_value=0.0, max_value=200000.0, value=float(defaults.get("flow_bpd", 1000.0)), step=50.0, key=f"{key_prefix}_flow")
    gas_mmscfd = c11.number_input("Gas Flow (MMscf/d)", min_value=0.0, max_value=1000.0, value=float(defaults.get("gas_mmscfd", 1.0)), step=0.1, key=f"{key_prefix}_gas")
    water_cut_pct = c12.number_input("Water Cut (%)", min_value=0.0, max_value=100.0, value=float(defaults.get("water_cut_pct", 50.0)), step=1.0, key=f"{key_prefix}_wc")

    c13, c14, c15, c16 = st.columns(4)
    co2_mol_pct = c13.number_input("CO₂ (mol%)", min_value=0.0, max_value=100.0, value=float(defaults.get("co2_mol_pct", 2.0)), step=0.1, key=f"{key_prefix}_co2")
    h2s_ppm = c14.number_input("H₂S (ppm)", min_value=0.0, max_value=100000.0, value=float(defaults.get("h2s_ppm", 50.0)), step=10.0, key=f"{key_prefix}_h2s")
    chloride_ppm = c15.number_input("Chlorides (ppm)", min_value=0.0, max_value=300000.0, value=float(defaults.get("chloride_ppm", 60000.0)), step=1000.0, key=f"{key_prefix}_cl")
    ph = c16.number_input("pH", min_value=1.0, max_value=12.0, value=float(defaults.get("ph", 5.5)), step=0.1, key=f"{key_prefix}_ph")

    c17, c18, c19, c20 = st.columns(4)
    nominal_thk_in = c17.number_input("Nominal t (in.)", min_value=0.05, max_value=5.0, value=float(defaults.get("nominal_thk_in", 0.500)), step=0.005, format="%.3f", key=f"{key_prefix}_tnom")
    current_thk_in = c18.number_input("Current t (in.)", min_value=0.01, max_value=5.0, value=float(defaults.get("current_thk_in", 0.450)), step=0.005, format="%.3f", key=f"{key_prefix}_tcurr")
    min_thk_in = c19.number_input("Min t_min (in.)", min_value=0.01, max_value=5.0, value=float(defaults.get("min_thk_in", 0.250)), step=0.005, format="%.3f", key=f"{key_prefix}_tmin")
    inhibitor_efficiency_pct = c20.number_input("Inhibitor Eff (%)", min_value=0.0, max_value=95.0, value=float(defaults.get("inhibitor_efficiency_pct", 50.0)), step=5.0, key=f"{key_prefix}_inh")

    geom_default = db_config.DEFAULT_GEOMETRY_3D.get(equipment_type, {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"})
    orient_opts = db_config.ORIENTATION_OPTIONS
    def_orient = str(defaults.get("orientation", geom_default["orientation"])).lower()
    orient_idx = orient_opts.index(def_orient) if def_orient in orient_opts else 0

    st.markdown("**3D Layout & Geometry (Pad Placement)**")
    g1, g2, g3, g4 = st.columns(4)
    x_ft = g1.number_input("X East–West (ft)", min_value=-500.0, max_value=1000.0, value=float(defaults.get("x_ft", 40.0)), step=2.0, key=f"{key_prefix}_xft")
    y_ft = g2.number_input("Y North–South (ft)", min_value=-500.0, max_value=1000.0, value=float(defaults.get("y_ft", 50.0)), step=2.0, key=f"{key_prefix}_yft")
    z_ft = g3.number_input("Z Elevation (ft)", min_value=0.0, max_value=200.0, value=float(defaults.get("z_ft", 0.0)), step=1.0, key=f"{key_prefix}_zft")
    rotation_deg = g4.number_input("Rotation (deg)", min_value=0.0, max_value=360.0, value=float(defaults.get("rotation_deg", 0.0)), step=15.0, key=f"{key_prefix}_rot")

    g5, g6, g7 = st.columns(3)
    diameter_ft = g5.number_input("Diameter (ft)", min_value=1.0, max_value=80.0, value=float(defaults.get("diameter_ft", geom_default["diameter_ft"])), step=0.5, key=f"{key_prefix}_diam")
    length_ft = g6.number_input("Length / Height (ft)", min_value=2.0, max_value=100.0, value=float(defaults.get("length_ft", geom_default["length_ft"])), step=1.0, key=f"{key_prefix}_len")
    orientation = g7.selectbox("Orientation", orient_opts, index=orient_idx, key=f"{key_prefix}_orient")

    last_inspection_date = st.text_input("Last Inspection Date (YYYY-MM-DD)", value=str(defaults.get("last_inspection_date", date.today().isoformat())), key=f"{key_prefix}_lastdate").strip()
    notes = st.text_area("Engineering Notes", value=str(defaults.get("notes", "")), key=f"{key_prefix}_notes")

    tot_liq_val = float(flow_bpd)
    wc_val = float(water_cut_pct)
    gas_mm_val = float(gas_mmscfd)
    return {
        "tag": tag,
        "name": name,
        "site": site,
        "equipment_type": equipment_type,
        "service": service,
        "material": material,
        "pressure_psig": float(pressure_psig),
        "temp_f": float(temp_f),
        "flow_bpd": tot_liq_val,
        "gas_mmscfd": gas_mm_val,
        "water_cut_pct": wc_val,
        "oil_bpd": round(tot_liq_val * (1.0 - wc_val / 100.0), 2),
        "water_bpd": round(tot_liq_val * (wc_val / 100.0), 2),
        "gas_mcfd": round(gas_mm_val * 1000.0, 2),
        "co2_mol_pct": float(co2_mol_pct),
        "h2s_ppm": float(h2s_ppm),
        "chloride_ppm": float(chloride_ppm),
        "ph": float(ph),
        "nominal_thk_in": float(nominal_thk_in),
        "current_thk_in": float(current_thk_in),
        "min_thk_in": float(min_thk_in),
        "coating_status": coating_status,
        "inhibitor_efficiency_pct": float(inhibitor_efficiency_pct),
        "last_inspection_date": last_inspection_date,
        "notes": notes,
        "x_ft": float(x_ft),
        "y_ft": float(y_ft),
        "z_ft": float(z_ft),
        "rotation_deg": float(rotation_deg),
        "diameter_ft": float(diameter_ft),
        "length_ft": float(length_ft),
        "orientation": orientation,
        "lift_type": str(defaults.get("lift_type", "Flowing")),
        "api_gravity": float(defaults.get("api_gravity", 35.0)),
        "gas_sg": float(defaults.get("gas_sg", 0.70)),
        "water_sg": float(defaults.get("water_sg", 1.07)),
        "sand_lb_per_1000bbl": float(defaults.get("sand_lb_per_1000bbl", 0.0)),
        "dissolved_o2_ppb": float(defaults.get("dissolved_o2_ppb", 0.0)),
        "gas_blanketed": int(defaults.get("gas_blanketed", 1) if defaults.get("gas_blanketed") is not None else 1),
        "design_residence_min": float(defaults.get("design_residence_min", 0.0)),
        "delta_p_psig": float(defaults.get("delta_p_psig", 0.0)),
        "delta_t_f": float(defaults.get("delta_t_f", 0.0)),
        "is_source": int(defaults.get("is_source", 1 if equipment_type == "Well" else 0)),
        "is_shut_in": int(defaults.get("is_shut_in", 0)),
        "data_source": str(defaults.get("data_source", "manual")),
        "last_telemetry_at": str(defaults.get("last_telemetry_at", "")),
    }


def _render_manage_assets(all_assets: List[Dict[str, Any]]) -> None:
    st.header("Manage Facility Assets (CRUD)")
    tab_add, tab_edit = st.tabs(["Add New Asset", "Edit / Delete Asset"])

    with tab_add:
        with st.form("create_asset_form"):
            payload = _asset_form_fields({}, "new")
            if st.form_submit_button("Create Asset", type="primary"):
                if not payload["tag"] or not payload["name"] or not payload["site"]:
                    st.error("Tag, Asset Name, and Site are required.")
                else:
                    try:
                        db_config.create_asset(payload)
                        st.success(f"Created asset `{payload['tag']}` — now visible on the **3D Facility View**.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not create asset (duplicate tag?): {exc}")

    with tab_edit:
        if not all_assets:
            st.info("No assets in database yet.")
            return
        options = {f"{a['tag']} — {a['name']}": a for a in all_assets}
        chosen = st.selectbox("Select Asset to Edit", list(options.keys()))
        asset = options[chosen]
        aid = int(asset["id"])

        with st.form(f"edit_asset_form_{aid}"):
            updated = _asset_form_fields(asset, f"edit_{aid}")
            b1, _ = st.columns([1, 4])
            if b1.form_submit_button("Save Changes", type="primary"):
                if not updated["tag"] or not updated["name"] or not updated["site"]:
                    st.error("Tag, Asset Name, and Site are required.")
                else:
                    try:
                        db_config.update_asset(aid, updated)
                        st.success(f"Updated `{updated['tag']}`.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Update failed: {exc}")

        st.divider()
        confirm_del = st.checkbox(f"Confirm permanent deletion of `{asset['tag']}` and its inspections/piping")
        if st.button("Delete Asset", disabled=not confirm_del):
            db_config.delete_asset(aid)
            st.warning(f"Deleted `{asset['tag']}`.")
            st.rerun()


def _render_wiki() -> None:
    st.header("Knowledge Wiki (Plain Markdown Notes)")
    st.caption(
        "Karpathy-style flat Markdown notes stored directly in `wiki/`. "
        "Edit here or in your IDE — changes stay plain text in Git."
    )
    WIKI_DIR.mkdir(parents=True, exist_ok=True)
    md_files = sorted(WIKI_DIR.glob("*.md"))
    if not md_files:
        st.warning("No Markdown files found in `wiki/`.")
        return

    file_map = {p.name: p for p in md_files}
    chosen_name = st.selectbox("Select Wiki Note", list(file_map.keys()))
    target_path = file_map[chosen_name]
    content = target_path.read_text(encoding="utf-8")

    view_tab, edit_tab = st.tabs(["Read View", "Edit Markdown"])
    with view_tab:
        st.markdown(content)
    with edit_tab:
        edited = st.text_area(f"Editing `wiki/{chosen_name}`", value=content, height=520)
        if st.button("Save Markdown Note", type="primary"):
            target_path.write_text(edited, encoding="utf-8")
            st.success(f"Saved `wiki/{chosen_name}`.")
            st.rerun()


def _render_db_and_equations(all_assets: List[Dict[str, Any]], connections: List[Dict[str, Any]]) -> None:
    st.header("Database Configuration & Equations Reference")

    cfg = db_config.get_db_config_info()
    st.subheader("Active Database Backend")
    c1, c2, c3 = st.columns(3)
    c1.metric("Backend", cfg["label"])
    c2.metric("Target", str(cfg["target"]))
    token_state = "N/A (local)" if cfg["token_configured"] is None else ("Configured" if cfg["token_configured"] else "Missing")
    c3.metric("Auth Token", token_state)

    st.markdown("**Switch between Local SQLite and Cloud SQLite (LibSQL / Turso):**")
    st.code(
        "# .env\n"
        "DB_BACKEND=turso\n"
        "TURSO_DATABASE_URL=libsql://your-db-name-your-org.turso.io\n"
        "TURSO_AUTH_TOKEN=your-turso-auth-token\n\n"
        "# And install optional dependency:\n"
        "pip install libsql-experimental",
        language="bash",
    )

    st.subheader("Core Screening Equations (`physics.py`)")
    st.latex(r"P_{\text{CO}_2} = (P_{\text{psig}} + 14.696)\cdot \frac{\text{CO}_2\text{ mol\%}}{100}")
    st.latex(r"P_{\text{H}_2\text{S}} = (P_{\text{psig}} + 14.696)\cdot \frac{\text{H}_2\text{S}_{\text{ppm}}}{10^6}")
    st.latex(r"\log_{10}(V_{\text{cor,base}}) = 5.8 - \frac{1710}{T_K} + 0.67\log_{10}(P_{\text{CO}_2,\text{bar}})")
    st.latex(r"\text{CR}_{\text{model}} = \text{CR}_{\text{base,mpy}} \cdot f_{\text{pH}} \cdot f_{\text{scale}} \cdot f_{\text{wc}} \cdot f_{\text{Cl}} \cdot f_{\text{H}_2\text{S}} \cdot f_{\text{mat}} \cdot (f_{\text{coat}} \cdot f_{\text{inhib}})")
    st.latex(r"\text{RL} = \frac{\max(0,\ t_{\text{current}} - t_{\text{min}})}{\text{CR}_{\text{governing}} / 1000}")

    st.subheader("Raw Database Tables")
    t1, t2, t3 = st.tabs([f"assets ({len(all_assets)})", "inspections", f"connections ({len(connections)})"])
    with t1:
        st.dataframe(pd.DataFrame(all_assets), use_container_width=True, hide_index=True)
    with t2:
        insps = db_config.list_inspections()
        st.dataframe(pd.DataFrame(insps), use_container_width=True, hide_index=True)
    with t3:
        st.dataframe(pd.DataFrame(connections), use_container_width=True, hide_index=True)


def main() -> None:
    st.set_page_config(
        page_title="Oilfield Digital Twin — Fluid & Corrosion Simulator",
        page_icon=":material/oil_barrel:",
        layout="wide",
    )
    _ensure_ui_state()

    try:
        _bootstrap_db()
        all_assets = db_config.list_assets()
        all_insps = db_config.list_inspections()
        connections = db_config.list_connections()
    except Exception as exc:
        st.error(f"Database initialization error: {exc}")
        st.stop()

    inspections_by_asset: Dict[int, List[Dict[str, Any]]] = {}
    for row in all_insps:
        aid = int(row["asset_id"])
        inspections_by_asset.setdefault(aid, []).append(row)

    eff_all_assets, eff_connections = _apply_live_overrides(all_assets, connections)
    solution = network_solver.solve_facility_network(eff_all_assets, eff_connections, inspections_by_asset)
    evaluations = {
        aid: (ns.corrosion, ns.remaining_life, ns.measured_cr)
        for aid, ns in solution.nodes.items()
    }
    page, filtered_assets, selected_sites = _render_sidebar(eff_all_assets)

    if page == "3D Facility View":
        _render_3d_facility_view(
            filtered_assets,
            all_assets,
            evaluations,
            connections,
            selected_sites,
            solution,
            eff_all_assets,
            eff_connections,
        )
    elif page == "Fleet Overview":
        _render_fleet_overview(filtered_assets, eff_all_assets, evaluations)
    elif page == "Asset Twin & Simulator":
        _render_asset_simulator(filtered_assets, inspections_by_asset)
    elif page == "Manage Assets":
        _render_manage_assets(all_assets)
    elif page == "Knowledge Wiki":
        _render_wiki()
    else:
        _render_db_and_equations(all_assets, connections)


if __name__ == "__main__":
    main()
