"""M2 automated tests: parametric .glb builders, Three.js/PFD payloads, and AppTest."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_config
import network_solver
import pfd_viewer
import threejs_viewer


def _load_temp_db(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "m2_test.db"
    monkeypatch.setenv("DB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_DB_PATH", str(db_file))
    db_config.init_db(seed_if_empty=True)
    assets = db_config.list_assets()
    conns = db_config.list_connections()
    insps = {}
    for row in db_config.list_inspections():
        insps.setdefault(int(row["asset_id"]), []).append(row)
    return db_file, assets, conns, insps


def test_all_15_equipment_types_and_esp_export_valid_glb():
    for eq_type in db_config.EQUIPMENT_TYPES:
        geom = db_config.DEFAULT_GEOMETRY_3D[eq_type]
        dummy = {
            "equipment_type": eq_type,
            "lift_type": "ESP" if eq_type == "Well" else "Flowing",
            "diameter_ft": geom["diameter_ft"],
            "length_ft": geom["length_ft"],
            "orientation": geom["orientation"],
            "service": "Oil" if eq_type == "Storage Tank" else eq_type,
            "water_cut_pct": 10.0,
        }
        glb, key = threejs_viewer.generate_asset_glb_bytes(dummy)
        assert len(glb) > 2000, f"{eq_type} ({key}) glb suspiciously small"
        assert glb[:4] == b"glTF", f"{eq_type} ({key}) missing glTF binary magic"
        if eq_type == "Well":
            assert key == "esp_wellhead"

    # Also verify non-ESP standard wellhead stays distinct
    std_well = {
        "equipment_type": "Well",
        "lift_type": "Flowing",
        "diameter_ft": 2.0,
        "length_ft": 10.0,
        "orientation": "vertical",
    }
    glb_std, key_std = threejs_viewer.generate_asset_glb_bytes(std_well)
    assert key_std == "wellhead"
    assert glb_std[:4] == b"glTF"


def test_threejs_payload_all_modes_and_stable_layout_hash(tmp_path: Path, monkeypatch):
    _, all_assets, all_conns, insps = _load_temp_db(tmp_path, monkeypatch)
    esp_assets = [a for a in all_assets if a["site"] == db_config.ESP_DEMO_SITE]
    esp_ids = {int(a["id"]) for a in esp_assets}
    esp_conns = [c for c in all_conns if c.get("from_asset_id") in esp_ids and c.get("to_asset_id") in esp_ids]
    sol = network_solver.solve_facility_network(esp_assets, esp_conns, insps)
    evals = {aid: (ns.corrosion, ns.remaining_life, ns.measured_cr) for aid, ns in sol.nodes.items()}
    glb_cache = {}

    layout_hashes = set()
    visual_hashes = set()
    for mode in threejs_viewer.CONTOUR_MODES:
        payload = threejs_viewer.build_facility_payload(
            assets=esp_assets,
            evaluations=evals,
            glb_cache=glb_cache,
            connections=esp_conns,
            color_by=mode,
            default_site=db_config.ESP_DEMO_SITE,
            solution=sol,
        )
        layout_hashes.add(payload["layoutHash"])
        visual_hashes.add(payload["visualHash"])
        assert payload["contourMeta"]["max"] >= payload["contourMeta"]["min"]
        assert len(payload["assets"]) == len(esp_assets)
        assert len(payload["pipes"]) == len(esp_conns)

    # Switching contour modes must NOT change layoutHash (zero flicker / no camera reset!)
    assert len(layout_hashes) == 1
    assert len(visual_hashes) == len(threejs_viewer.CONTOUR_MODES)

    # Changing ESP rate via What-If override keeps layoutHash identical while visualHash updates
    esp101 = next(a for a in esp_assets if a["tag"] == "ESP-101")
    sol_hi = network_solver.solve_facility_network(
        esp_assets, esp_conns, insps, asset_overrides={int(esp101["id"]): {"oil_bpd": 900.0, "flow_bpd": 2100.0}}
    )
    evals_hi = {aid: (ns.corrosion, ns.remaining_life, ns.measured_cr) for aid, ns in sol_hi.nodes.items()}
    p_hi = threejs_viewer.build_facility_payload(
        assets=esp_assets,
        evaluations=evals_hi,
        glb_cache=glb_cache,
        connections=esp_conns,
        color_by="Corrosion Rate (mpy)",
        default_site=db_config.ESP_DEMO_SITE,
        solution=sol_hi,
        custom_bounds=(0.0, 250.0),
    )
    assert p_hi["layoutHash"] in layout_hashes
    assert p_hi["contourMeta"]["min"] == 0.0
    assert p_hi["contourMeta"]["max"] == 250.0


def test_pfd_payload_all_facilities(tmp_path: Path, monkeypatch):
    _, all_assets, all_conns, insps = _load_temp_db(tmp_path, monkeypatch)
    sol = network_solver.solve_facility_network(all_assets, all_conns, insps)

    for site in sorted({a["site"] for a in all_assets}):
        s_assets = [a for a in all_assets if a["site"] == site]
        p = pfd_viewer.build_pfd_payload(s_assets, all_conns, sol, contour_mode="Corrosion Rate (mpy)")
        assert len(p["nodes"]) == len(s_assets)
        assert p["width"] >= 760 and p["height"] >= 340
        for n in p["nodes"]:
            assert n["x"] > 0 and n["y"] > 0


def test_streamlit_apptest_operator_and_engineer_modes(tmp_path: Path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "apptest.db"
    monkeypatch.setenv("DB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_DB_PATH", str(db_file))

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=25)
    at.run()
    assert len(at.exception) == 0, f"AppTest exceptions on initial Operator load: {at.exception}"

    # Switch to Engineer mode and rerun
    at.session_state["experience_mode"] = "Engineer"
    at.run()
    assert len(at.exception) == 0, f"AppTest exceptions in Engineer mode: {at.exception}"

    # Switch layout to Split 3D + 2D PFD
    at.session_state["facility_layout_mode"] = "Split 3D + 2D PFD"
    at.run()
    assert len(at.exception) == 0, f"AppTest exceptions in Split 3D+2D mode: {at.exception}"

    # Navigate to Fleet Overview & Asset Twin
    at.session_state["nav_page"] = "Fleet Overview"
    at.run()
    assert len(at.exception) == 0, f"AppTest exceptions on Fleet Overview: {at.exception}"

    at.session_state["nav_page"] = "Asset Twin & Simulator"
    at.run()
    assert len(at.exception) == 0, f"AppTest exceptions on Asset Twin: {at.exception}"
