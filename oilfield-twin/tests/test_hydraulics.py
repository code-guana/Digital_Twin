"""Hand-calculation and sanity tests for hydraulics.py."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import hydraulics


def test_oil_sg_from_api_matches_formula():
    # 35 °API => 141.5 / 166.5 = 0.84985
    assert hydraulics.oil_sg_from_api(35.0) == pytest.approx(141.5 / 166.5, rel=1e-4)
    # 10 °API => water SG = 1.0
    assert hydraulics.oil_sg_from_api(10.0) == pytest.approx(1.0, rel=1e-4)


def test_pipe_schedule_lookup_standard_sizes():
    od, wall = hydraulics.lookup_pipe_dims(4.0, "SCH 40")
    assert od == pytest.approx(4.500)
    assert wall == pytest.approx(0.237)

    od3, wall3 = hydraulics.lookup_pipe_dims(3.0, "SCH 80")
    assert od3 == pytest.approx(3.500)
    assert wall3 == pytest.approx(0.300)

    geom = hydraulics.resolve_pipe_geometry(nps_in=3.0, schedule="SCH 40", design_pressure_psig=200.0)
    assert geom.id_in == pytest.approx(3.500 - 2 * 0.216, abs=0.002)
    assert geom.area_ft2 == pytest.approx(math.pi * (geom.id_in / 12.0) ** 2 / 4.0, rel=1e-4)


def test_pipe_path_length_and_elbow_detection():
    # Rectangular U-loop with two 90° turns
    pts = [[0, 0, 0], [10, 0, 0], [10, 6, 0], [20, 6, 0]]
    m = hydraulics.compute_pipe_path_metrics(pts)
    assert m.length_ft == pytest.approx(26.0, abs=0.01)
    assert m.elbow_count == 2
    assert all(pytest.approx(90.0, abs=0.5) == a for a in m.bend_angles_deg)
    assert m.elbow_k_total == pytest.approx(1.8, abs=0.05)


def test_swamee_jain_laminar_and_turbulent():
    assert hydraulics.swamee_jain_friction_factor(1000.0, 0.0018, 4.0) == pytest.approx(0.064, rel=1e-3)
    f_turb = hydraulics.swamee_jain_friction_factor(100_000.0, 0.0018, 4.0)
    assert 0.018 < f_turb < 0.025


def test_esp_flowline_hydraulics_hand_checks():
    pts = [[0, 14, 0], [12, 14, 0], [12, 20, 0], [20, 20, 0], [20, 14, 0], [26, 14, 0]]
    res = hydraulics.evaluate_pipe_hydraulics(
        oil_bpd=400.0,
        water_bpd=1200.0,
        gas_mcfd=800.0,
        p_in_psig=200.0,
        temp_f=144.0,
        points_ft=pts,
        nps_in=3.0,
        schedule="SCH 40",
        material="Carbon Steel",
        sand_lb_per_1000bbl=12.0,
        valve_open=True,
    )
    # Mass/volume basics
    assert res.mix.liquid_bpd == pytest.approx(1600.0)
    assert res.mix.water_cut_pct == pytest.approx(75.0)
    assert res.mix.gor_scf_bbl == pytest.approx(2000.0)
    assert res.path.elbow_count == 4
    assert res.path.length_ft == pytest.approx(38.0, abs=0.01)
    assert res.v_mix_fps > res.v_sl_fps > 0.0
    assert res.dp_total_psi > 0.0
    assert res.p_out_psig == pytest.approx(200.0 - res.dp_total_psi, abs=0.05)

    # Barlow hoop stress hand check: P*OD/(2*t)
    expected_hoop = (200.0 * 3.500) / (2.0 * 0.216)
    assert res.hoop_stress_psi == pytest.approx(expected_hoop, rel=1e-2)
    assert res.axial_stress_psi == pytest.approx(expected_hoop / 2.0, rel=1e-2)
    # Erosional velocity API RP 14E: C=85 because sand >= 10 lb/1000bbl
    assert res.erosional_c_factor == 85.0
    assert res.v_erosional_fps == pytest.approx(85.0 / math.sqrt(res.mix.rho_mix_lbft3), rel=1e-2)
    assert res.elbow_shear_mult > 1.0


def test_shut_in_pipe_zero_velocity_and_dp():
    res = hydraulics.evaluate_pipe_hydraulics(
        oil_bpd=400.0,
        water_bpd=1200.0,
        gas_mcfd=800.0,
        p_in_psig=200.0,
        temp_f=140.0,
        points_ft=[[0, 0, 0], [30, 0, 0]],
        valve_open=False,
    )
    assert res.is_shut_in is True
    assert res.v_mix_fps == 0.0
    assert res.dp_total_psi == 0.0
    assert res.flow_regime == "Stagnant / Shut-In"


def test_separator_sizing_flags_overload():
    ok_res = hydraulics.evaluate_separator_sizing(
        equipment_type="Test Separator",
        diameter_ft=5.0,
        length_ft=14.0,
        orientation="horizontal",
        oil_bpd=400.0,
        water_bpd=1200.0,
        gas_mcfd=800.0,
        pressure_psig=165.0,
        temp_f=140.0,
    )
    assert ok_res is not None
    assert ok_res.residence_time_min is not None and ok_res.residence_time_min > 5.0
    assert ok_res.status == "OK"

    overloaded = hydraulics.evaluate_separator_sizing(
        equipment_type="Test Separator",
        diameter_ft=3.0,
        length_ft=8.0,
        orientation="horizontal",
        oil_bpd=4000.0,
        water_bpd=12000.0,
        gas_mcfd=15000.0,
        pressure_psig=120.0,
        temp_f=140.0,
    )
    assert overloaded is not None
    assert overloaded.status == "Overloaded"
