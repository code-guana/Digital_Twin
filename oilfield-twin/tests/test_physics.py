"""Unit tests for enhanced physics.py corrosion mechanisms and backward compatibility."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import physics


def test_de_waard_milliams_hand_calculation():
    # T = 140 °F = 333.15 K, P_CO2 = 0.5 bar
    t_k = physics.f_to_kelvin(140.0)
    assert t_k == pytest.approx(333.15, abs=0.05)
    expected_mmyr = 10.0 ** (5.8 - 1710.0 / t_k + 0.67 * (-0.30103))
    assert physics.de_waard_milliams_base_mmyr(t_k, 0.5) == pytest.approx(expected_mmyr, rel=1e-3)


def test_backward_compatible_fluid_conditions():
    # Original positional/keyword signature without M1 fields must work cleanly
    cond = physics.FluidConditions(
        equipment_type="Bulk Separator",
        material="Carbon Steel",
        pressure_psig=150.0,
        temp_f=130.0,
        water_cut_pct=60.0,
        co2_mol_pct=2.5,
        h2s_ppm=0.0,
        chloride_ppm=40000.0,
        ph=5.5,
    )
    res = physics.calculate_corrosion(cond)
    assert res.modeled_cr_mpy > 0.0
    assert res.f_flow == 1.0
    assert res.f_elbow == 1.0
    assert res.o2_add_mpy == 0.0
    assert res.erosion_add_mpy == 0.0
    assert len(res.why_red) >= 1


def test_shear_strips_scale_and_raises_fac():
    f_scale_calm, f_flow_calm = physics.calc_flow_and_scale_factors(210.0, 6.5, wall_shear_pa=2.0)
    f_scale_high, f_flow_high = physics.calc_flow_and_scale_factors(210.0, 6.5, wall_shear_pa=35.0)
    # At 210 °F, pH 6.5: 1 - 0.70 * (60/80) * (1.3/1.8) = 0.621
    assert f_scale_calm == pytest.approx(0.621, abs=0.005)
    assert f_scale_high == pytest.approx(1.0)
    assert f_flow_calm == 1.0
    assert f_flow_high > 1.3


def test_api_14e_erosion_and_sand_trigger_alerts():
    corr, rl = physics.calculate_pipe_corrosion(
        material="Carbon Steel",
        pressure_psig=200.0,
        temp_f=140.0,
        water_cut_pct=75.0,
        co2_mol_pct=2.6,
        h2s_ppm=40.0,
        chloride_ppm=70000.0,
        ph=5.3,
        velocity_fps=18.0,
        wall_shear_pa=28.0,
        erosion_ratio=1.22,
        current_thk_in=0.216,
        min_thk_in=0.100,
        sand_lb_per_1000bbl=15.0,
        elbow_count=3,
    )
    codes = {a.code for a in corr.alerts}
    assert "API_14E_EROSION" in codes
    assert "SAND_EROSION" in codes
    assert corr.erosion_add_mpy > 5.0
    assert corr.elbow_cr_mpy > corr.modeled_cr_mpy
    assert rl.status in {"Critical", "Watch"}
    assert any("API RP 14E" in s for s in corr.why_red)


def test_unblanketed_tank_oxygen_ingress():
    cond = physics.FluidConditions(
        equipment_type="Storage Tank",
        material="Carbon Steel",
        pressure_psig=0.3,
        temp_f=105.0,
        water_cut_pct=100.0,
        co2_mol_pct=1.0,
        h2s_ppm=20.0,
        chloride_ppm=72000.0,
        ph=5.8,
        gas_blanketed=False,
        dissolved_o2_ppb=450.0,
    )
    res = physics.calculate_corrosion(cond)
    codes = {a.code for a in res.alerts}
    assert "NO_GAS_BLANKET" in codes
    assert "O2_INGRESS" in codes
    assert res.effective_o2_ppb >= 450.0
    assert res.o2_add_mpy > 4.0


def test_stagnant_mic_and_tol_condensation():
    mic_corr, _ = physics.calculate_pipe_corrosion(
        material="Carbon Steel",
        pressure_psig=150.0,
        temp_f=105.0,
        water_cut_pct=80.0,
        co2_mol_pct=1.5,
        h2s_ppm=0.0,
        chloride_ppm=50000.0,
        ph=6.5,
        velocity_fps=0.0,
        wall_shear_pa=0.0,
        erosion_ratio=0.0,
        current_thk_in=0.237,
        min_thk_in=0.100,
        is_shut_in=True,
    )
    assert mic_corr.mic_risk_level == "High"
    assert any(a.code == "MIC_UNDER_DEPOSIT" for a in mic_corr.alerts)

    tol_corr, _ = physics.calculate_pipe_corrosion(
        material="Carbon Steel",
        pressure_psig=350.0,
        temp_f=150.0,
        water_cut_pct=0.0,
        co2_mol_pct=5.0,
        h2s_ppm=0.0,
        chloride_ppm=0.0,
        ph=5.0,
        velocity_fps=14.0,
        wall_shear_pa=8.0,
        erosion_ratio=0.5,
        current_thk_in=0.216,
        min_thk_in=0.100,
        is_wet_gas_line=True,
        gas_mcfd=4000.0,
        ambient_temp_f=70.0,
    )
    assert tol_corr.tol_cr_mpy > 3.0
    assert any(a.code == "TOL_CONDENSATION" for a in tol_corr.alerts)


def test_existing_316l_cl_scc_alert_preserved():
    cond = physics.FluidConditions(
        equipment_type="3-Phase Separator",
        material="316L SS",
        pressure_psig=260.0,
        temp_f=156.0,
        water_cut_pct=45.0,
        co2_mol_pct=2.9,
        h2s_ppm=60.0,
        chloride_ppm=85000.0,
        ph=5.3,
    )
    res = physics.calculate_corrosion(cond)
    assert any(a.code == "CL_SCC_HIGH" for a in res.alerts)
