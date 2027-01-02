"""Integration tests for steady-state flow propagation in network_solver.py."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_config
import network_solver


def _load_esp_subset(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "test_twin.db"))
    db_config.init_db(seed_if_empty=True)
    all_assets = db_config.list_assets()
    all_conns = db_config.list_connections()
    all_insps = db_config.list_inspections()
    insp_by_asset = {}
    for row in all_insps:
        insp_by_asset.setdefault(int(row["asset_id"]), []).append(row)

    esp_assets = [a for a in all_assets if a["site"] == db_config.ESP_DEMO_SITE]
    esp_ids = {int(a["id"]) for a in esp_assets}
    esp_conns = [c for c in all_conns if c.get("from_asset_id") in esp_ids or c.get("to_asset_id") in esp_ids]
    return esp_assets, esp_conns, insp_by_asset, all_assets, all_conns


def test_esp_pad_mass_balance_exact(tmp_path: Path, monkeypatch):
    esp_assets, esp_conns, insp_map, _, _ = _load_esp_subset(tmp_path, monkeypatch)
    sol = network_solver.solve_facility_network(esp_assets, esp_conns, insp_map)
    by_tag = {n.tag: n for n in sol.nodes.values()}
    pipe_by_tag = {p.pipe_tag: p for p in sol.pipes.values()}

    # Produced vs Delivered exact match: 400 oil, 1200 water, 800 gas
    assert sol.summary.total_oil_produced_bpd == pytest.approx(400.0)
    assert sol.summary.total_water_produced_bpd == pytest.approx(1200.0)
    assert sol.summary.total_gas_produced_mcfd == pytest.approx(800.0)
    assert sol.summary.total_oil_delivered_bpd == pytest.approx(400.0)
    assert sol.summary.total_water_delivered_bpd == pytest.approx(1200.0)
    assert sol.summary.total_gas_delivered_mcfd == pytest.approx(800.0)
    assert sol.summary.mass_balance_error_pct == pytest.approx(0.0, abs=1e-3)

    # Check phase routing at Tester -> Sinks
    assert by_tag["TS-E1"].stream_in.oil_bpd == pytest.approx(400.0)
    assert by_tag["TS-E1"].stream_in.water_bpd == pytest.approx(1200.0)
    assert by_tag["TS-E1"].stream_in.gas_mcfd == pytest.approx(800.0)
    assert by_tag["BK-E1"].stream_in.liquid_bpd == pytest.approx(0.0)
    assert by_tag["LACT-E1"].stream_in.oil_bpd == pytest.approx(400.0)
    assert by_tag["GAS-E1"].stream_in.gas_mcfd == pytest.approx(800.0)
    assert by_tag["SWD-E1"].stream_in.water_bpd == pytest.approx(1200.0)

    # Chemical skid propagates 65% inhibitor downstream to MAN-E1 and TS-E1
    assert by_tag["MAN-E1"].stream_out.inhibitor_efficiency_pct == pytest.approx(65.0)
    assert by_tag["TS-E1"].stream_out.inhibitor_efficiency_pct == pytest.approx(65.0)

    # Unblanketed buffer tank passes O2 ingress downstream to pump & SWD line
    assert by_tag["TK-E1"].stream_out.dissolved_o2_ppb >= 450.0
    assert pipe_by_tag["WD-E101"].stream.dissolved_o2_ppb >= 450.0
    assert pipe_by_tag["WD-E101"].corrosion.o2_add_mpy > 2.0

    # Transfer pump boosts pressure downstream
    assert by_tag["PMP-E1"].stream_out.pressure_psig > 150.0
    assert pipe_by_tag["FL-E101"].hydraulics.dp_total_psi > 0.0
    assert pipe_by_tag["FL-E101"].hydraulics.path.elbow_count == 4


def test_valve_diversion_from_tester_to_bulk(tmp_path: Path, monkeypatch):
    esp_assets, esp_conns, insp_map, _, _ = _load_esp_subset(tmp_path, monkeypatch)
    pipe_id_by_tag = {c["pipe_tag"]: int(c["id"]) for c in esp_conns}

    # Flip MAN-E1 -> TS-E1 CLOSED and MAN-E1 -> BK-E1 OPEN via override
    overrides = {
        pipe_id_by_tag["FL-E102"]: {"valve_open": 0},
        pipe_id_by_tag["FL-E103"]: {"valve_open": 1},
    }
    sol = network_solver.solve_facility_network(esp_assets, esp_conns, insp_map, pipe_overrides=overrides)
    by_tag = {n.tag: n for n in sol.nodes.values()}

    assert by_tag["TS-E1"].stream_in.liquid_bpd == pytest.approx(0.0)
    assert by_tag["BK-E1"].stream_in.oil_bpd == pytest.approx(400.0)
    assert by_tag["BK-E1"].stream_in.water_bpd == pytest.approx(1200.0)
    assert by_tag["BK-E1"].stream_in.gas_mcfd == pytest.approx(800.0)
    assert sol.summary.mass_balance_error_pct == pytest.approx(0.0, abs=1e-3)


def test_full_multi_facility_solve_zero_mass_loss(tmp_path: Path, monkeypatch):
    _, _, insp_map, all_assets, all_conns = _load_esp_subset(tmp_path, monkeypatch)
    sol = network_solver.solve_facility_network(all_assets, all_conns, insp_map)
    assert len(sol.nodes) == len(all_assets)
    assert len(sol.pipes) == len(all_conns)
    assert sol.summary.mass_balance_error_pct < 0.05


def test_cycle_guard_prevents_infinite_loop():
    assets = [
        {"id": 1, "tag": "A", "site": "S", "equipment_type": "Manifold", "material": "Carbon Steel",
         "pressure_psig": 100.0, "temp_f": 100.0, "water_cut_pct": 50.0, "co2_mol_pct": 1.0,
         "h2s_ppm": 0.0, "chloride_ppm": 10000.0, "ph": 6.0, "current_thk_in": 0.3, "min_thk_in": 0.15},
        {"id": 2, "tag": "B", "site": "S", "equipment_type": "Manifold", "material": "Carbon Steel",
         "pressure_psig": 100.0, "temp_f": 100.0, "water_cut_pct": 50.0, "co2_mol_pct": 1.0,
         "h2s_ppm": 0.0, "chloride_ppm": 10000.0, "ph": 6.0, "current_thk_in": 0.3, "min_thk_in": 0.15},
    ]
    conns = [
        {"id": 10, "from_asset_id": 1, "to_asset_id": 2, "fluid_type": "Multiphase", "valve_open": 1},
        {"id": 11, "from_asset_id": 2, "to_asset_id": 1, "fluid_type": "Multiphase", "valve_open": 1},
    ]
    sol = network_solver.solve_facility_network(assets, conns)
    assert set(sol.nodes.keys()) == {1, 2}
    assert set(sol.pipes.keys()) == {10, 11}
