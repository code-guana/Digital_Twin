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
    """Keep selected_facilities valid and auto-include newly created facilities."""
    known = set(st.session_state.get("known_facilities", []))
    if "selected_facilities" not in st.session_state:
        st.session_state["selected_facilities"] = list(sites)
    else:
        current = [s for s in st.session_state["selected_facilities"] if s in sites]
        newly_added = [s for s in sites if s not in known]
        # Auto-include newly created facilities so users see them right away
        merged = current + [s for s in newly_added if s not in current]
        st.session_state["selected_facilities"] = merged
    st.session_state["known_facilities"] = list(sites)
    return list(st.session_state["selected_facilities"])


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

    btn_cols = st.columns([1.2] + [1.0] * len(sites))
    btn_cols[0].button(
        f"All ({len(all_assets)})",
        key=f"{key_prefix}_fac_all",
        type="primary" if is_all else "secondary",
        use_container_width=True,
        on_click=_set_facilities_cb,
        args=(list(sites),),
    )
    for idx, site in enumerate(sites, start=1):
        is_single = selected == [site]
        btn_cols[idx].button(
            f"{site} ({counts[site]})",
            key=f"{key_prefix}_fac_{idx}",
            type="primary" if is_single else "secondary",
            use_container_width=True,
            on_click=_set_facilities_cb,
            args=([site],),
        )


def _render_sidebar(assets: List[Dict[str, Any]]) -> tuple[str, List[Dict[str, Any]], List[str]]:
    st.sidebar.title("🛢️ Oilfield Digital Twin")
    st.sidebar.caption("Transparent screening model • US oilfield units")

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
    fb1.button("All", use_container_width=True, on_click=_set_facilities_cb, args=(list(sites),))
    fb2.button("Clear", use_container_width=True, on_click=_set_facilities_cb, args=([],))

    st.sidebar.divider()
    page = st.sidebar.radio(
        "Navigate",
        [
            "Fleet Overview",
            "3D Facility View",
            "Asset Twin & Simulator",
            "Manage Assets",
            "Knowledge Wiki",
            "Database & Equations",
        ],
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
        if st.button("Reset Demo Data", disabled=not confirm_reset, use_container_width=True):
            db_config.reset_demo_data()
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


def _render_3d_facility_view(
    filtered_assets: List[Dict[str, Any]],
    all_assets: List[Dict[str, Any]],
    evaluations: Dict[int, tuple[physics.CorrosionResult, physics.RemainingLifeResult, Optional[tuple[float, float, str, str]]]],
    connections: List[Dict[str, Any]],
    selected_sites: List[str],
) -> None:
    st.header("3D Facility Digital Twin View (Three.js + .glb)")
    st.caption(
        "Authentic parametric PBR oilfield models generated via `vessels/build_vessels.py` "
        "(zero Blender required on server) and rendered interactively in Three.js."
    )

    _render_facility_quick_bar(all_assets, "view3d")

    all_sites = sorted({a["site"] for a in all_assets})
    default_site = selected_sites[0] if len(selected_sites) == 1 else (
        selected_sites[0] if selected_sites else (all_sites[0] if all_sites else "Battery 1")
    )

    if not filtered_assets:
        st.info(
            "No vessels shown for the active facility filter — click a facility button above, "
            "or use **+ Add Vessel** inside the 3D toolbar to place equipment."
        )

    c1, c2, c3, c4 = st.columns([1.4, 1.3, 0.75, 0.75])
    color_by = c1.selectbox(
        "Color Mode",
        [
            "Realistic PBR + Status Rings",
            "Risk Status Tint",
            "Corrosion Rate Tint",
            "Material Alerts Tint",
        ],
    )
    focus_options: Dict[str, Optional[Dict[str, Any]]] = {"(Show All Equally)": None}
    for a in filtered_assets:
        focus_options[f"{a['tag']} — {a['name']}"] = a
    sel_focus_label = c2.selectbox("Highlight / Inspect Asset", list(focus_options.keys()))
    sel_asset = focus_options[sel_focus_label]
    show_piping = c3.checkbox("Show Piping", value=True)
    show_labels = c4.checkbox("Show Tag Labels", value=True)

    glb_cache: Dict[str, bytes] = st.session_state.setdefault("threejs_glb_cache", {})

    scene_col, info_col = st.columns([2.4, 1.0])

    with scene_col:
        edit_result = threejs_viewer.render_facility_scene(
            assets=filtered_assets,
            evaluations=evaluations,
            glb_cache=glb_cache,
            connections=connections,
            color_by=color_by,
            show_piping=show_piping,
            show_labels=show_labels,
            highlight_asset_id=int(sel_asset["id"]) if sel_asset is not None else None,
            default_site=default_site,
            sites=all_sites,
            height=660,
        )

        if isinstance(edit_result, dict) and edit_result.get("save_nonce"):
            nonce = edit_result["save_nonce"]
            if st.session_state.get("last_layout_save_nonce") != nonce:
                summary = db_config.apply_layout_edits(
                    asset_transforms=edit_result.get("asset_transforms", []),
                    new_connections=edit_result.get("new_connections", []),
                    deleted_connection_ids=edit_result.get("deleted_connection_ids", []),
                    new_assets=edit_result.get("new_assets", []),
                    deleted_asset_ids=edit_result.get("deleted_asset_ids", []),
                )
                st.session_state["last_layout_save_nonce"] = nonce
                st.toast(
                    f"Saved to DB: +{summary['added_assets']} / -{summary['deleted_assets']} vessel(s), "
                    f"{summary['moved']} moved/rotated, +{summary['added']} / -{summary['deleted']} pipe(s)."
                )
                st.rerun()

        st.caption(
            "**3D Toolbar:** `View` (orbit/hover) • `Move / Rotate` (X–Y plane drag, elevation locked, cyan ring rotate) • "
            "`Connect A → B` • `Draw Pipe` • `Delete Pipe` • `+ Add Vessel` (ghost placement on pad) • "
            "`Delete Vessel` • `Undo` • `Save to DB`"
        )

        if color_by in {"Realistic PBR + Status Rings", "Risk Status Tint"}:
            st.caption("Legend: Teal = Healthy (>5 yr) • Amber = Watch (2–5 yr) • Red = Critical (<2 yr) • Dark Red = Retire / Below t_min")
        elif color_by == "Material Alerts Tint":
            st.caption("Legend: Magenta = Critical Alert (e.g., Cl⁻-SCC / FRP temp / high CR) • Amber = Warning • Blue = No Crit/Warn Alert")
        else:
            st.caption("Legend: Teal = Low Governing CR • Amber = Moderate • Red = Highest CR in current filter")

    with info_col:
        if sel_asset is not None:
            aid = int(sel_asset["id"])
            corr, rl, meas = evaluations[aid]
            st.subheader(f"{sel_asset['tag']}")
            st.caption(f"{sel_asset['name']} • {sel_asset['equipment_type']}")
            st.metric("Status", rl.status)
            st.metric("Modeled CR", f"{corr.modeled_cr_mpy:.2f} mpy")
            if meas is not None:
                st.metric("Measured CR", f"{meas[0]:.2f} mpy")
            st.metric("Remaining Life", _format_rl(rl.remaining_life_yr))
            st.write(f"**Material:** {sel_asset['material']} ({sel_asset['coating_status']} coat)")
            st.write(
                f"**3D Layout:** `({sel_asset.get('x_ft', 0):.0f}, {sel_asset.get('y_ft', 0):.0f}, {sel_asset.get('z_ft', 0):.0f}) ft` "
                f"| Ø `{sel_asset.get('diameter_ft', 6):.1f}` × `{sel_asset.get('length_ft', 16):.1f}` ft "
                f"({sel_asset.get('orientation', 'horizontal')})"
            )
            sel_glb, sel_model_key = _get_asset_glb(sel_asset)
            st.download_button(
                f"Download {sel_asset['tag']}.glb ({len(sel_glb) / 1024:.0f} KB)",
                data=sel_glb,
                file_name=f"{sel_asset['tag']}_{sel_model_key}.glb",
                mime="model/gltf-binary",
                use_container_width=True,
            )
            if corr.alerts:
                st.markdown("**Alerts**")
                for a in sorted(corr.alerts, key=lambda x: ALERT_ORDER.get(x.severity, 9)):
                    if a.severity == "critical":
                        st.error(f"**{a.title}**: {a.detail}")
                    elif a.severity == "warning":
                        st.warning(f"**{a.title}**: {a.detail}")
                    else:
                        st.info(f"**{a.title}**: {a.detail}")
            else:
                st.success("No material/chemistry alerts.")
        else:
            st.subheader("Quick Pad Summary")
            st.write(f"**Assets visible:** {len(filtered_assets)}")
            st.write(f"**Piping links:** {len(connections)}")
            st.markdown(
                "- Pick any equipment in **Highlight / Inspect Asset** to spotlight it and download its `.glb`.\n"
                "- Add or reposition equipment in **Manage Assets → 3D Layout & Geometry**.\n"
                "- Open **Parametric Vessel Kit Configurator** below to preview/export **16 / 20 / 25 ft** tank presets."
            )

    st.divider()
    with st.expander("Parametric Vessel Kit Configurator & .glb Export (16 / 20 / 25 ft Presets)", expanded=False):
        import json

        k_left, k_right = st.columns([1.0, 2.0])
        with k_left:
            vessel = st.selectbox("Vessel Preset", threejs_viewer.KIT_VESSEL_TYPES, key="kit_vessel_type")
            params: Dict[str, Any] = {}
            if vessel == "water_oil_tanks":
                preset = st.radio("Tank Height Preset", ["16 ft", "20 ft", "25 ft", "Custom"], horizontal=True, key="kit_tank_preset")
                default_h = {"16 ft": 16.0, "20 ft": 20.0, "25 ft": 25.0}.get(preset, 16.0)
                params["oil_height_ft"] = st.slider("Oil Tank Height (ft)", 10.0, 32.0, default_h, 0.5, key="kit_oil_h")
                params["water_height_ft"] = st.slider("Water Tank Height (ft)", 10.0, 32.0, default_h, 0.5, key="kit_wat_h")
                params["tank_diameter_ft"] = st.slider("Tank Diameter (ft)", 8.0, 18.0, 12.0, 0.5, key="kit_tank_d")
                params["include_berm"] = st.checkbox("Containment Berm", True, key="kit_berm")
                params["include_catwalk"] = st.checkbox("Catwalk", True, key="kit_cw")
                params["include_stairway"] = st.checkbox("Stairway", True, key="kit_st")
                params["include_equalizer"] = st.checkbox("Gas Equalizer", True, key="kit_eq")
            elif vessel == "gun_barrel":
                params["tank_height_ft"] = st.slider("Shell Height (ft)", 10.0, 32.0, 16.0, 0.5, key="kit_gb_h")
                params["tank_diameter_ft"] = st.slider("Diameter (ft)", 8.0, 18.0, 12.0, 0.5, key="kit_gb_d")
                params["water_leg_crest_pct"] = st.slider("U-Tube Crest (%)", 55.0, 92.0, 86.0, 1.0, key="kit_gb_c")
                params["num_pipelets"] = st.slider("Skim Oil Pipelets", 2, 12, 6, 1, key="kit_gb_p")
            elif vessel == "tester_vessel":
                params["shell_length_ft"] = st.slider("Shell Length (ft)", 7.0, 20.0, 10.2, 0.5, key="kit_tv_l")
                params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.5, 6.0, 3.8, 0.2, key="kit_tv_d")
            elif vessel == "two_phase_separator":
                params["shell_height_ft"] = st.slider("Shell Height (ft)", 7.0, 22.0, 10.6, 0.5, key="kit_s2_h")
                params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.8, 7.5, 4.5, 0.2, key="kit_s2_d")
            elif vessel == "three_phase_heater_treater":
                params["shell_length_ft"] = st.slider("Shell Length (ft)", 12.0, 32.0, 16.6, 0.5, key="kit_ht_l")
                params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 4.5, 10.0, 6.3, 0.2, key="kit_ht_d")
                params["stack_height_ft"] = st.slider("Flue Stack Top (ft)", 12.0, 28.0, 17.5, 0.5, key="kit_ht_s")

            kit_glb = _cached_model_glb(vessel, json.dumps(params, sort_keys=True))
            st.download_button(
                label=f"Download {vessel}.glb ({len(kit_glb) / 1024:.0f} KB)",
                data=kit_glb,
                file_name=f"{vessel}.glb",
                mime="model/gltf-binary",
                use_container_width=True,
            )
        with k_right:
            threejs_viewer.render_single_glb_viewer(kit_glb, accent_color="#2B6CB0", height=480)

    with st.expander("Manage Piping Connections (3D Flowlines)", expanded=False):
        p_left, p_right = st.columns([1.4, 1])
        with p_left:
            if connections:
                cdf = pd.DataFrame(connections)[["id", "from_tag", "to_tag", "fluid_type", "waypoints_json", "notes"]]
                cdf["Routing"] = cdf["waypoints_json"].apply(lambda s: "Custom" if (s and s != "[]") else "Auto")
                st.dataframe(cdf[["id", "from_tag", "to_tag", "fluid_type", "Routing", "notes"]], use_container_width=True, hide_index=True)
                del_opts = {f"#{c['id']}: {c['from_tag']} → {c['to_tag']} ({c['fluid_type']})": int(c["id"]) for c in connections}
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
                notes = st.text_input("Notes", value="")
                if st.form_submit_button("Add Connection", type="primary", use_container_width=True):
                    if tag_map[src_lbl] == tag_map[dst_lbl]:
                        st.error("Source and destination assets must be different.")
                    else:
                        db_config.create_connection(tag_map[src_lbl], tag_map[dst_lbl], fluid, notes.strip())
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
    selected_label = st.selectbox("Select Facility Asset", list(labels.keys()))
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

    return {
        "tag": tag,
        "name": name,
        "site": site,
        "equipment_type": equipment_type,
        "service": service,
        "material": material,
        "pressure_psig": float(pressure_psig),
        "temp_f": float(temp_f),
        "flow_bpd": float(flow_bpd),
        "gas_mmscfd": float(gas_mmscfd),
        "water_cut_pct": float(water_cut_pct),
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
        page_title="Oilfield Digital Twin",
        page_icon="🛢️",
        layout="wide",
    )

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

    evaluations = _evaluate_all(all_assets, inspections_by_asset)
    page, filtered_assets, selected_sites = _render_sidebar(all_assets)

    if page == "Fleet Overview":
        _render_fleet_overview(filtered_assets, all_assets, evaluations)
    elif page == "3D Facility View":
        _render_3d_facility_view(filtered_assets, all_assets, evaluations, connections, selected_sites)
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
