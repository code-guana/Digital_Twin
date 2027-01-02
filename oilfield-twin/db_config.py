"""Database configuration & portable CRUD layer (Local SQLite / Cloud LibSQL Turso).

Toggle backend via environment variable (or .env file):
    DB_BACKEND=local   -> stdlib sqlite3 at data/facilities.db (default)
    DB_BACKEND=turso   -> cloud LibSQL/Turso via `libsql_experimental`

Required env vars for `turso`:
    TURSO_DATABASE_URL=libsql://...
    TURSO_AUTH_TOKEN=...
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_LOCAL_DB = PROJECT_ROOT / "data" / "facilities.db"

EQUIPMENT_TYPES: List[str] = [
    "Well",
    "Storage Tank",
    "Gun Barrel",
    "Test Separator",
    "Bulk Separator",
    "2-Phase Separator",
    "3-Phase Separator",
    "Manifold",
    "Transfer Pump",
    "Choke / Heater",
    "Chemical Injection Skid",
    "Sales Oil (LACT)",
    "Gas Sales",
    "Flare",
    "Water Disposal (SWD)",
]

WELL_LIFT_TYPES: List[str] = ["ESP", "Flowing", "Gas Lift", "Rod Pump"]
SEPARATOR_TYPES = {
    "Test Separator",
    "Bulk Separator",
    "2-Phase Separator",
    "3-Phase Separator",
    "Gun Barrel",
}
SINK_TYPES = {
    "Sales Oil (LACT)",
    "Gas Sales",
    "Flare",
    "Water Disposal (SWD)",
}
PIPE_NPS_OPTIONS: List[float] = [1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 12.0, 16.0, 20.0, 24.0]
PIPE_SCHEDULES: List[str] = ["STD", "SCH 40", "XS", "SCH 80", "SCH 160", "XXS", "Custom"]

DEFAULT_PIPE_SPECS: Dict[str, Dict[str, Any]] = {
    "Multiphase": {"nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel"},
    "Crude Oil": {"nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel"},
    "Produced Water": {"nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel"},
    "Wet Gas": {"nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel"},
}

MATERIALS: List[str] = [
    "Carbon Steel",
    "316L SS",
    "Duplex 2205",
    "Super Duplex 2507",
    "Inconel 625",
    "FRP",
]

COATING_OPTIONS: List[str] = ["None", "Good", "Fair", "Degraded"]
ORIENTATION_OPTIONS: List[str] = ["vertical", "horizontal"]
FLUID_STREAM_TYPES: List[str] = ["Multiphase", "Crude Oil", "Produced Water", "Wet Gas"]

# Default 3D dimensions (ft) & orientation per equipment type
DEFAULT_GEOMETRY_3D: Dict[str, Dict[str, Any]] = {
    "Well": {"diameter_ft": 2.0, "length_ft": 10.0, "orientation": "vertical"},
    "Storage Tank": {"diameter_ft": 14.0, "length_ft": 18.0, "orientation": "vertical"},
    "Gun Barrel": {"diameter_ft": 12.0, "length_ft": 22.0, "orientation": "vertical"},
    "Test Separator": {"diameter_ft": 5.0, "length_ft": 14.0, "orientation": "horizontal"},
    "Bulk Separator": {"diameter_ft": 7.0, "length_ft": 20.0, "orientation": "horizontal"},
    "2-Phase Separator": {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"},
    "3-Phase Separator": {"diameter_ft": 7.5, "length_ft": 22.0, "orientation": "horizontal"},
    "Manifold": {"diameter_ft": 4.0, "length_ft": 12.0, "orientation": "horizontal"},
    "Transfer Pump": {"diameter_ft": 3.5, "length_ft": 7.0, "orientation": "horizontal"},
    "Choke / Heater": {"diameter_ft": 3.5, "length_ft": 8.0, "orientation": "horizontal"},
    "Chemical Injection Skid": {"diameter_ft": 3.5, "length_ft": 6.0, "orientation": "vertical"},
    "Sales Oil (LACT)": {"diameter_ft": 4.5, "length_ft": 9.0, "orientation": "horizontal"},
    "Gas Sales": {"diameter_ft": 3.5, "length_ft": 8.0, "orientation": "horizontal"},
    "Flare": {"diameter_ft": 2.0, "length_ft": 28.0, "orientation": "vertical"},
    "Water Disposal (SWD)": {"diameter_ft": 2.5, "length_ft": 10.0, "orientation": "vertical"},
}

ASSET_COLUMNS: List[str] = [
    "tag",
    "name",
    "site",
    "equipment_type",
    "service",
    "material",
    "pressure_psig",
    "temp_f",
    "flow_bpd",
    "gas_mmscfd",
    "water_cut_pct",
    "co2_mol_pct",
    "h2s_ppm",
    "chloride_ppm",
    "ph",
    "nominal_thk_in",
    "current_thk_in",
    "min_thk_in",
    "coating_status",
    "inhibitor_efficiency_pct",
    "last_inspection_date",
    "notes",
    # 3D digital twin layout & parametric vessel geometry
    "x_ft",
    "y_ft",
    "z_ft",
    "rotation_deg",
    "diameter_ft",
    "length_ft",
    "orientation",
    # M1 fluid simulation, lift subtypes & telemetry readiness
    "lift_type",
    "oil_bpd",
    "water_bpd",
    "gas_mcfd",
    "api_gravity",
    "gas_sg",
    "water_sg",
    "sand_lb_per_1000bbl",
    "dissolved_o2_ppb",
    "gas_blanketed",
    "design_residence_min",
    "delta_p_psig",
    "delta_t_f",
    "is_source",
    "is_shut_in",
    "data_source",
    "last_telemetry_at",
]

# Columns added after initial scaffold (used for safe SQLite/LibSQL migration)
MIGRATION_COLUMNS: List[tuple[str, str]] = [
    ("x_ft", "REAL NOT NULL DEFAULT 0.0"),
    ("y_ft", "REAL NOT NULL DEFAULT 0.0"),
    ("z_ft", "REAL NOT NULL DEFAULT 0.0"),
    ("rotation_deg", "REAL NOT NULL DEFAULT 0.0"),
    ("diameter_ft", "REAL NOT NULL DEFAULT 6.0"),
    ("length_ft", "REAL NOT NULL DEFAULT 16.0"),
    ("orientation", "TEXT NOT NULL DEFAULT 'horizontal'"),
    ("lift_type", "TEXT NOT NULL DEFAULT 'Flowing'"),
    ("oil_bpd", "REAL NOT NULL DEFAULT 0.0"),
    ("water_bpd", "REAL NOT NULL DEFAULT 0.0"),
    ("gas_mcfd", "REAL NOT NULL DEFAULT 0.0"),
    ("api_gravity", "REAL NOT NULL DEFAULT 35.0"),
    ("gas_sg", "REAL NOT NULL DEFAULT 0.70"),
    ("water_sg", "REAL NOT NULL DEFAULT 1.07"),
    ("sand_lb_per_1000bbl", "REAL NOT NULL DEFAULT 0.0"),
    ("dissolved_o2_ppb", "REAL NOT NULL DEFAULT 0.0"),
    ("gas_blanketed", "INTEGER NOT NULL DEFAULT 1"),
    ("design_residence_min", "REAL NOT NULL DEFAULT 0.0"),
    ("delta_p_psig", "REAL NOT NULL DEFAULT 0.0"),
    ("delta_t_f", "REAL NOT NULL DEFAULT 0.0"),
    ("is_source", "INTEGER NOT NULL DEFAULT 0"),
    ("is_shut_in", "INTEGER NOT NULL DEFAULT 0"),
    ("data_source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("last_telemetry_at", "TEXT NOT NULL DEFAULT ''"),
]

CONNECTION_COLUMNS: List[str] = [
    "pipe_tag",
    "nps_in",
    "schedule",
    "id_in",
    "nominal_thk_in",
    "current_thk_in",
    "min_thk_in",
    "material",
    "coating_status",
    "inhibitor_efficiency_pct",
    "roughness_in",
    "length_override_ft",
    "elbow_count_override",
    "valve_open",
    "split_pct",
    "design_phase",
]

CONNECTION_MIGRATION_COLUMNS: List[tuple[str, str]] = [
    ("pipe_tag", "TEXT NOT NULL DEFAULT ''"),
    ("nps_in", "REAL NOT NULL DEFAULT 4.0"),
    ("schedule", "TEXT NOT NULL DEFAULT 'SCH 40'"),
    ("id_in", "REAL NOT NULL DEFAULT 0.0"),
    ("nominal_thk_in", "REAL NOT NULL DEFAULT 0.0"),
    ("current_thk_in", "REAL NOT NULL DEFAULT 0.0"),
    ("min_thk_in", "REAL NOT NULL DEFAULT 0.0"),
    ("material", "TEXT NOT NULL DEFAULT 'Carbon Steel'"),
    ("coating_status", "TEXT NOT NULL DEFAULT 'None'"),
    ("inhibitor_efficiency_pct", "REAL NOT NULL DEFAULT 0.0"),
    ("roughness_in", "REAL NOT NULL DEFAULT 0.0018"),
    ("length_override_ft", "REAL NOT NULL DEFAULT 0.0"),
    ("elbow_count_override", "INTEGER NOT NULL DEFAULT -1"),
    ("valve_open", "INTEGER NOT NULL DEFAULT 1"),
    ("split_pct", "REAL NOT NULL DEFAULT 0.0"),
    ("design_phase", "TEXT NOT NULL DEFAULT 'Auto'"),
]

DEMO_ASSETS: List[Dict[str, Any]] = [
    {
        "tag": "WL-101",
        "name": "Pad A Producing Well 1",
        "site": "Permian Pad A",
        "equipment_type": "Well",
        "service": "Multiphase Wellstream",
        "material": "Carbon Steel",
        "pressure_psig": 320.0,
        "temp_f": 135.0,
        "flow_bpd": 650.0,
        "gas_mmscfd": 1.2,
        "water_cut_pct": 62.0,
        "co2_mol_pct": 2.4,
        "h2s_ppm": 25.0,
        "chloride_ppm": 65000.0,
        "ph": 5.4,
        "nominal_thk_in": 0.365,
        "current_thk_in": 0.312,
        "min_thk_in": 0.215,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 75.0,
        "last_inspection_date": "2026-08-15",
        "notes": "Continuous batch-inhibited flowline downstream of choke; UT checked at first elbow.",
        "x_ft": 0.0,
        "y_ft": 10.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 2.0,
        "length_ft": 10.0,
        "orientation": "vertical",
    },
    {
        "tag": "WL-102",
        "name": "Pad A Producing Well 2 (Sour)",
        "site": "Permian Pad A",
        "equipment_type": "Well",
        "service": "Sour Multiphase Wellstream",
        "material": "Carbon Steel",
        "pressure_psig": 480.0,
        "temp_f": 148.0,
        "flow_bpd": 410.0,
        "gas_mmscfd": 0.9,
        "water_cut_pct": 74.0,
        "co2_mol_pct": 3.1,
        "h2s_ppm": 450.0,
        "chloride_ppm": 92000.0,
        "ph": 4.9,
        "nominal_thk_in": 0.432,
        "current_thk_in": 0.335,
        "min_thk_in": 0.280,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 55.0,
        "last_inspection_date": "2026-09-02",
        "notes": "Sour service monitoring priority; schedule NACE MR0175 hardness verification.",
        "x_ft": 0.0,
        "y_ft": 32.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 2.0,
        "length_ft": 10.0,
        "orientation": "vertical",
    },
    {
        "tag": "TS-401",
        "name": "Pad A Test Separator (Tester)",
        "site": "Battery 1",
        "equipment_type": "Test Separator",
        "service": "Intermittent Single-Well Test",
        "material": "Carbon Steel",
        "pressure_psig": 180.0,
        "temp_f": 128.0,
        "flow_bpd": 750.0,
        "gas_mmscfd": 1.6,
        "water_cut_pct": 55.0,
        "co2_mol_pct": 2.8,
        "h2s_ppm": 180.0,
        "chloride_ppm": 72000.0,
        "ph": 5.2,
        "nominal_thk_in": 0.500,
        "current_thk_in": 0.412,
        "min_thk_in": 0.355,
        "coating_status": "Degraded",
        "inhibitor_efficiency_pct": 40.0,
        "last_inspection_date": "2026-07-11",
        "notes": "Sees sweet and sour wells alternately; internal coating showed blistering on last entry.",
        "x_ft": 26.0,
        "y_ft": 10.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 5.0,
        "length_ft": 14.0,
        "orientation": "horizontal",
    },
    {
        "tag": "BK-501",
        "name": "Battery 1 Bulk Separator",
        "site": "Battery 1",
        "equipment_type": "Bulk Separator",
        "service": "Commingled Production",
        "material": "Carbon Steel",
        "pressure_psig": 145.0,
        "temp_f": 126.0,
        "flow_bpd": 4800.0,
        "gas_mmscfd": 6.5,
        "water_cut_pct": 60.0,
        "co2_mol_pct": 2.2,
        "h2s_ppm": 95.0,
        "chloride_ppm": 74000.0,
        "ph": 5.5,
        "nominal_thk_in": 0.625,
        "current_thk_in": 0.562,
        "min_thk_in": 0.430,
        "coating_status": "Fair",
        "inhibitor_efficiency_pct": 65.0,
        "last_inspection_date": "2026-06-05",
        "notes": "High-rate manifold vessel; sand jetting system active monthly.",
        "x_ft": 26.0,
        "y_ft": 32.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 7.0,
        "length_ft": 20.0,
        "orientation": "horizontal",
    },
    {
        "tag": "GB-301",
        "name": "Central Gun Barrel / Wash Tank",
        "site": "Battery 1",
        "equipment_type": "Gun Barrel",
        "service": "3-Phase Gravity Wash",
        "material": "Carbon Steel",
        "pressure_psig": 0.4,
        "temp_f": 122.0,
        "flow_bpd": 3200.0,
        "gas_mmscfd": 0.15,
        "water_cut_pct": 58.0,
        "co2_mol_pct": 2.0,
        "h2s_ppm": 120.0,
        "chloride_ppm": 78000.0,
        "ph": 5.6,
        "nominal_thk_in": 0.312,
        "current_thk_in": 0.242,
        "min_thk_in": 0.160,
        "coating_status": "Fair",
        "inhibitor_efficiency_pct": 20.0,
        "last_inspection_date": "2026-03-14",
        "notes": "Internal water leg and emulsion interface band inspected every turnaround.",
        "x_ft": 58.0,
        "y_ft": 21.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 12.0,
        "length_ft": 22.0,
        "orientation": "vertical",
    },
    {
        "tag": "TK-201",
        "name": "Sales Oil Stock Tank 1",
        "site": "Battery 1",
        "equipment_type": "Storage Tank",
        "service": "Stabilized Crude Oil",
        "material": "Carbon Steel",
        "pressure_psig": 0.2,
        "temp_f": 88.0,
        "flow_bpd": 1800.0,
        "gas_mmscfd": 0.05,
        "water_cut_pct": 1.5,
        "co2_mol_pct": 1.2,
        "h2s_ppm": 40.0,
        "chloride_ppm": 55000.0,
        "ph": 6.2,
        "nominal_thk_in": 0.250,
        "current_thk_in": 0.228,
        "min_thk_in": 0.125,
        "coating_status": "Good",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2025-11-10",
        "notes": "Epoxy bottom liner; watch for free-water accumulation & vapor-space H2S.",
        "x_ft": 84.0,
        "y_ft": 10.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 14.0,
        "length_ft": 18.0,
        "orientation": "vertical",
    },
    {
        "tag": "TK-202",
        "name": "Produced Water Tank 1",
        "site": "Battery 1",
        "equipment_type": "Storage Tank",
        "service": "Produced Water (Brine)",
        "material": "FRP",
        "pressure_psig": 0.1,
        "temp_f": 95.0,
        "flow_bpd": 2400.0,
        "gas_mmscfd": 0.01,
        "water_cut_pct": 99.5,
        "co2_mol_pct": 0.8,
        "h2s_ppm": 30.0,
        "chloride_ppm": 105000.0,
        "ph": 6.4,
        "nominal_thk_in": 0.375,
        "current_thk_in": 0.370,
        "min_thk_in": 0.250,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-04-20",
        "notes": "Fiberglass brine tank; verify gas blanket to prevent O2 ingress downstream.",
        "x_ft": 84.0,
        "y_ft": 34.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 14.0,
        "length_ft": 18.0,
        "orientation": "vertical",
    },
    {
        "tag": "SP-2P-601",
        "name": "Battery 2 Gas/Liquid Separator",
        "site": "Battery 2",
        "equipment_type": "2-Phase Separator",
        "service": "Wet Gas + Total Liquid",
        "material": "Carbon Steel",
        "pressure_psig": 420.0,
        "temp_f": 118.0,
        "flow_bpd": 1900.0,
        "gas_mmscfd": 12.0,
        "water_cut_pct": 38.0,
        "co2_mol_pct": 3.5,
        "h2s_ppm": 15.0,
        "chloride_ppm": 48000.0,
        "ph": 5.1,
        "nominal_thk_in": 0.750,
        "current_thk_in": 0.668,
        "min_thk_in": 0.510,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 70.0,
        "last_inspection_date": "2026-05-19",
        "notes": "Monitor 12 o'clock top-of-vessel condensation and 6 o'clock liquid sump.",
        "x_ft": 122.0,
        "y_ft": 22.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 6.0,
        "length_ft": 16.0,
        "orientation": "horizontal",
    },
    {
        "tag": "SP-3P-602",
        "name": "Battery 2 3-Phase Separator A",
        "site": "Battery 2",
        "equipment_type": "3-Phase Separator",
        "service": "Gas / Oil / High-Cl Brine",
        "material": "316L SS",
        "pressure_psig": 260.0,
        "temp_f": 156.0,
        "flow_bpd": 3600.0,
        "gas_mmscfd": 5.4,
        "water_cut_pct": 45.0,
        "co2_mol_pct": 2.9,
        "h2s_ppm": 60.0,
        "chloride_ppm": 85000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.500,
        "current_thk_in": 0.486,
        "min_thk_in": 0.340,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-10-01",
        "notes": "Legacy 316L vessel — flagged for Cl-SCC screening due to >140 °F and high chloride brine.",
        "x_ft": 154.0,
        "y_ft": 10.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 7.5,
        "length_ft": 22.0,
        "orientation": "horizontal",
    },
    {
        "tag": "SP-3P-603",
        "name": "Battery 2 3-Phase Separator B",
        "site": "Battery 2",
        "equipment_type": "3-Phase Separator",
        "service": "Gas / Oil / High-Cl Brine",
        "material": "Duplex 2205",
        "pressure_psig": 260.0,
        "temp_f": 156.0,
        "flow_bpd": 3600.0,
        "gas_mmscfd": 5.4,
        "water_cut_pct": 45.0,
        "co2_mol_pct": 2.9,
        "h2s_ppm": 60.0,
        "chloride_ppm": 85000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.450,
        "current_thk_in": 0.445,
        "min_thk_in": 0.300,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-10-01",
        "notes": "Upgraded Duplex 2205 twin vessel installed alongside SP-3P-602 for chloride resistance.",
        "x_ft": 154.0,
        "y_ft": 34.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 7.5,
        "length_ft": 22.0,
        "orientation": "horizontal",
    },
]

DEMO_CONNECTIONS: List[tuple[str, str, str, str]] = [
    ("WL-101", "TS-401", "Multiphase", "Test header routing"),
    ("WL-102", "BK-501", "Multiphase", "Bulk gathering header"),
    ("TS-401", "BK-501", "Multiphase", "Test discharge to bulk"),
    ("BK-501", "GB-301", "Multiphase", "Liquid feed to gun barrel"),
    ("GB-301", "TK-201", "Crude Oil", "Clean oil overflow"),
    ("GB-301", "TK-202", "Produced Water", "Water leg drain"),
    ("SP-2P-601", "SP-3P-602", "Multiphase", "Liquid feed Train A"),
    ("SP-2P-601", "SP-3P-603", "Multiphase", "Liquid feed Train B"),
]

DEMO_INSPECTIONS: Dict[str, List[Dict[str, Any]]] = {
    "WL-101": [
        {"inspection_date": "2022-08-15", "measured_thk_in": 0.362, "method": "UT Grid", "inspector": "J. Morales", "notes": "Baseline post-startup"},
        {"inspection_date": "2024-08-18", "measured_thk_in": 0.338, "method": "UT Grid", "inspector": "J. Morales", "notes": "First elbow 6 o'clock"},
        {"inspection_date": "2026-08-15", "measured_thk_in": 0.312, "method": "UT Grid", "inspector": "A. Patel", "notes": "Steady loss; verify inhibitor pump"},
    ],
    "WL-102": [
        {"inspection_date": "2023-09-01", "measured_thk_in": 0.420, "method": "UT Spot", "inspector": "A. Patel", "notes": "Sour flowline survey"},
        {"inspection_date": "2025-03-04", "measured_thk_in": 0.376, "method": "UT Grid", "inspector": "A. Patel", "notes": "Accelerated loss observed"},
        {"inspection_date": "2026-09-02", "measured_thk_in": 0.335, "method": "UT Grid", "inspector": "M. Chen", "notes": "Flagged for chemical audit"},
    ],
    "GB-301": [
        {"inspection_date": "2020-03-10", "measured_thk_in": 0.310, "method": "API 653 Internal", "inspector": "R. Brooks", "notes": "Lower course near interface"},
        {"inspection_date": "2023-03-12", "measured_thk_in": 0.278, "method": "UT Shell", "inspector": "R. Brooks", "notes": "Moderate interface pitting"},
        {"inspection_date": "2026-03-14", "measured_thk_in": 0.242, "method": "UT Shell", "inspector": "J. Morales", "notes": "Track water leg drain"},
    ],
    "TS-401": [
        {"inspection_date": "2021-07-10", "measured_thk_in": 0.496, "method": "API 510 Internal", "inspector": "M. Chen", "notes": "Baseline entry"},
        {"inspection_date": "2024-07-12", "measured_thk_in": 0.451, "method": "UT Grid", "inspector": "M. Chen", "notes": "Coating blisters noted"},
        {"inspection_date": "2026-07-11", "measured_thk_in": 0.412, "method": "UT Grid", "inspector": "A. Patel", "notes": "Degraded coating near inlet"},
    ],
    "BK-501": [
        {"inspection_date": "2022-06-01", "measured_thk_in": 0.618, "method": "API 510 Internal", "inspector": "R. Brooks", "notes": "Good general condition"},
        {"inspection_date": "2024-06-03", "measured_thk_in": 0.590, "method": "UT Grid", "inspector": "J. Morales", "notes": "Bottom sand edge wear"},
        {"inspection_date": "2026-06-05", "measured_thk_in": 0.562, "method": "UT Grid", "inspector": "J. Morales", "notes": "Sand jetting effective"},
    ],
}

# Flagship Flow-to-Sales Demo Facility ("ESP Pad — Flow to Sales")
ESP_DEMO_SITE = "ESP Pad — Flow to Sales"

ESP_DEMO_ASSETS: List[Dict[str, Any]] = [
    {
        "tag": "ESP-101",
        "name": "ESP Producing Well 101",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Well",
        "lift_type": "ESP",
        "service": "ESP Multiphase Wellstream",
        "material": "Carbon Steel",
        "pressure_psig": 200.0,
        "temp_f": 138.0,
        "oil_bpd": 400.0,
        "water_bpd": 1200.0,
        "gas_mcfd": 800.0,
        "flow_bpd": 1600.0,
        "gas_mmscfd": 0.80,
        "water_cut_pct": 75.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 12.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 6.0,
        "is_source": 1,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 72000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.365,
        "current_thk_in": 0.320,
        "min_thk_in": 0.215,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-09-18",
        "notes": "400 bbl/d oil, 1,200 bbl/d water, 800 Mcf/d gas at 200 psig tubing pressure (+6 °F ESP motor heat rise).",
        "x_ft": 0.0,
        "y_ft": 14.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 2.0,
        "length_ft": 10.0,
        "orientation": "vertical",
    },
    {
        "tag": "CHEM-E1",
        "name": "Corrosion Inhibitor Injection Skid",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Chemical Injection Skid",
        "lift_type": "Flowing",
        "service": "Filming Amine Inhibitor",
        "material": "316L SS",
        "pressure_psig": 210.0,
        "temp_f": 85.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.00,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 0.0,
        "h2s_ppm": 0.0,
        "chloride_ppm": 0.0,
        "ph": 7.0,
        "nominal_thk_in": 0.250,
        "current_thk_in": 0.250,
        "min_thk_in": 0.125,
        "coating_status": "Good",
        "inhibitor_efficiency_pct": 65.0,
        "last_inspection_date": "2026-08-01",
        "notes": "Continuous filming-amine dosage protecting manifold header & downstream separators (65% uptime-adjusted efficiency).",
        "x_ft": 20.0,
        "y_ft": 0.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 3.5,
        "length_ft": 6.0,
        "orientation": "vertical",
    },
    {
        "tag": "MAN-E1",
        "name": "ESP Pad Test / Bulk Manifold",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Manifold",
        "lift_type": "Flowing",
        "service": "Header / Valve Diverter",
        "material": "Carbon Steel",
        "pressure_psig": 195.0,
        "temp_f": 144.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 72000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.337,
        "current_thk_in": 0.305,
        "min_thk_in": 0.195,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-09-12",
        "notes": "Toggle MAN-E1 → TS-E1 (Test) vs MAN-E1 → BK-E1 (Bulk) valves to divert ESP-101.",
        "x_ft": 26.0,
        "y_ft": 14.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 4.0,
        "length_ft": 12.0,
        "orientation": "horizontal",
    },
    {
        "tag": "TS-E1",
        "name": "3-Phase Test Separator (Tester)",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Test Separator",
        "lift_type": "Flowing",
        "service": "Well Test 3-Phase Separation",
        "material": "Carbon Steel",
        "pressure_psig": 165.0,
        "temp_f": 140.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 5.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 72000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.500,
        "current_thk_in": 0.440,
        "min_thk_in": 0.310,
        "coating_status": "Fair",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-08-22",
        "notes": "Separates ESP-101 into Gas Sales, Sales Oil (LACT), and Water Buffer Tank (flare relief standby).",
        "x_ft": 54.0,
        "y_ft": 14.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 5.0,
        "length_ft": 14.0,
        "orientation": "horizontal",
    },
    {
        "tag": "BK-E1",
        "name": "Standby Bulk Separator",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Bulk Separator",
        "lift_type": "Flowing",
        "service": "Bulk 3-Phase Separation (Standby)",
        "material": "Carbon Steel",
        "pressure_psig": 150.0,
        "temp_f": 135.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 5.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 72000.0,
        "ph": 5.3,
        "nominal_thk_in": 0.625,
        "current_thk_in": 0.590,
        "min_thk_in": 0.410,
        "coating_status": "Good",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-07-05",
        "notes": "On standby while ESP-101 routes to Tester; flip manifold valves to divert flow here.",
        "x_ft": 54.0,
        "y_ft": 36.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 7.0,
        "length_ft": 20.0,
        "orientation": "horizontal",
    },
    {
        "tag": "GAS-E1",
        "name": "Gas Sales Pipeline Tie-In",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Gas Sales",
        "lift_type": "Flowing",
        "service": "Metered Sales Gas Export",
        "material": "Carbon Steel",
        "pressure_psig": 155.0,
        "temp_f": 125.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 0.0,
        "ph": 5.5,
        "nominal_thk_in": 0.300,
        "current_thk_in": 0.285,
        "min_thk_in": 0.160,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-06-15",
        "notes": "Receives separated gas from Tester/Bulk Separator.",
        "x_ft": 88.0,
        "y_ft": 0.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 3.5,
        "length_ft": 8.0,
        "orientation": "horizontal",
    },
    {
        "tag": "FLR-E1",
        "name": "Emergency / Maintenance Flare",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Flare",
        "lift_type": "Flowing",
        "service": "Gas Relief / Flare Stack",
        "material": "Carbon Steel",
        "pressure_psig": 5.0,
        "temp_f": 115.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 2.6,
        "h2s_ppm": 45.0,
        "chloride_ppm": 0.0,
        "ph": 5.5,
        "nominal_thk_in": 0.250,
        "current_thk_in": 0.242,
        "min_thk_in": 0.125,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-05-01",
        "notes": "Standby relief valve closed during normal ops.",
        "x_ft": 88.0,
        "y_ft": -14.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 2.0,
        "length_ft": 28.0,
        "orientation": "vertical",
    },
    {
        "tag": "LACT-E1",
        "name": "Sales Oil LACT Unit",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Sales Oil (LACT)",
        "lift_type": "Flowing",
        "service": "Stabilized Crude Export",
        "material": "Carbon Steel",
        "pressure_psig": 45.0,
        "temp_f": 115.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 0.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 1.2,
        "h2s_ppm": 25.0,
        "chloride_ppm": 20000.0,
        "ph": 6.2,
        "nominal_thk_in": 0.300,
        "current_thk_in": 0.292,
        "min_thk_in": 0.160,
        "coating_status": "Good",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-06-20",
        "notes": "Receives separated crude oil stream from Tester/Bulk Separator.",
        "x_ft": 88.0,
        "y_ft": 14.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 4.5,
        "length_ft": 9.0,
        "orientation": "horizontal",
    },
    {
        "tag": "TK-E1",
        "name": "Produced Water Buffer Tank",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Storage Tank",
        "lift_type": "Flowing",
        "service": "Produced Water (Unblanketed)",
        "material": "Carbon Steel",
        "pressure_psig": 0.3,
        "temp_f": 108.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 100.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 450.0,
        "gas_blanketed": 0,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 1.0,
        "h2s_ppm": 20.0,
        "chloride_ppm": 72000.0,
        "ph": 5.8,
        "nominal_thk_in": 0.312,
        "current_thk_in": 0.258,
        "min_thk_in": 0.165,
        "coating_status": "Fair",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-04-12",
        "notes": "Open vent tank without gas blanket — demonstrates dissolved O₂ ingress corrosion downstream into pump/SWD.",
        "x_ft": 84.0,
        "y_ft": 32.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 14.0,
        "length_ft": 18.0,
        "orientation": "vertical",
    },
    {
        "tag": "PMP-E1",
        "name": "SWD Booster Transfer Pump",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Transfer Pump",
        "lift_type": "Flowing",
        "service": "Produced Water Injection Boost",
        "material": "Duplex 2205",
        "pressure_psig": 0.3,
        "temp_f": 108.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 100.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 180.0,
        "delta_t_f": 3.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 1.0,
        "h2s_ppm": 20.0,
        "chloride_ppm": 72000.0,
        "ph": 5.8,
        "nominal_thk_in": 0.450,
        "current_thk_in": 0.445,
        "min_thk_in": 0.280,
        "coating_status": "None",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-07-20",
        "notes": "Boosts brine discharge +180 psig to SWD wellhead.",
        "x_ft": 106.0,
        "y_ft": 32.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 3.5,
        "length_ft": 7.0,
        "orientation": "horizontal",
    },
    {
        "tag": "SWD-E1",
        "name": "Saltwater Disposal Well SWD-1",
        "site": ESP_DEMO_SITE,
        "equipment_type": "Water Disposal (SWD)",
        "lift_type": "Flowing",
        "service": "Produced Water Disposal",
        "material": "Carbon Steel",
        "pressure_psig": 140.0,
        "temp_f": 105.0,
        "oil_bpd": 0.0,
        "water_bpd": 0.0,
        "gas_mcfd": 0.0,
        "flow_bpd": 0.0,
        "gas_mmscfd": 0.0,
        "water_cut_pct": 100.0,
        "api_gravity": 35.0,
        "gas_sg": 0.70,
        "water_sg": 1.07,
        "sand_lb_per_1000bbl": 0.0,
        "dissolved_o2_ppb": 0.0,
        "gas_blanketed": 1,
        "design_residence_min": 0.0,
        "delta_p_psig": 0.0,
        "delta_t_f": 0.0,
        "is_source": 0,
        "is_shut_in": 0,
        "co2_mol_pct": 1.0,
        "h2s_ppm": 20.0,
        "chloride_ppm": 72000.0,
        "ph": 5.8,
        "nominal_thk_in": 0.365,
        "current_thk_in": 0.340,
        "min_thk_in": 0.210,
        "coating_status": "Fair",
        "inhibitor_efficiency_pct": 0.0,
        "last_inspection_date": "2026-08-05",
        "notes": "Disposal sink receiving 1,200 bbl/d produced water from ESP-101.",
        "x_ft": 126.0,
        "y_ft": 32.0,
        "z_ft": 0.0,
        "rotation_deg": 0.0,
        "diameter_ft": 2.5,
        "length_ft": 10.0,
        "orientation": "vertical",
    },
]

ESP_DEMO_CONNECTIONS: List[Dict[str, Any]] = [
    {
        "from_tag": "ESP-101", "to_tag": "MAN-E1", "fluid_type": "Multiphase",
        "pipe_tag": "FL-E101", "nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Multiphase",
        "waypoints": [[0, 14, 0], [12, 14, 0], [12, 20, 0], [20, 20, 0], [20, 14, 0], [26, 14, 0]],
        "notes": "ESP flowline to manifold (includes 90° expansion loop elbows)",
    },
    {
        "from_tag": "CHEM-E1", "to_tag": "MAN-E1", "fluid_type": "Produced Water",
        "pipe_tag": "CH-E101", "nps_in": 1.0, "schedule": "SCH 80", "material": "316L SS",
        "valve_open": 1, "design_phase": "Auto", "waypoints": [],
        "notes": "Inhibitor injection quill into manifold header",
    },
    {
        "from_tag": "MAN-E1", "to_tag": "TS-E1", "fluid_type": "Multiphase",
        "pipe_tag": "FL-E102", "nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "split_pct": 100.0, "design_phase": "Multiphase",
        "waypoints": [[26, 14, 0], [40, 14, 0], [40, 18, 0], [54, 18, 0], [54, 14, 0]],
        "notes": "Test header valve OPEN — routes ESP-101 to 3-Phase Tester",
    },
    {
        "from_tag": "MAN-E1", "to_tag": "BK-E1", "fluid_type": "Multiphase",
        "pipe_tag": "FL-E103", "nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 0, "split_pct": 0.0, "design_phase": "Multiphase",
        "waypoints": [[26, 14, 0], [34, 14, 0], [34, 36, 0], [54, 36, 0]],
        "notes": "Bulk header valve CLOSED (standby diverter)",
    },
    {
        "from_tag": "TS-E1", "to_tag": "GAS-E1", "fluid_type": "Wet Gas",
        "pipe_tag": "GL-E101", "nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Wet Gas",
        "waypoints": [[54, 14, 0], [68, 14, 0], [68, 0, 0], [88, 0, 0]],
        "notes": "Separated wet gas to sales tie-in",
    },
    {
        "from_tag": "TS-E1", "to_tag": "FLR-E1", "fluid_type": "Wet Gas",
        "pipe_tag": "GL-E102", "nps_in": 2.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 0, "design_phase": "Wet Gas",
        "waypoints": [[54, 14, 0], [62, 14, 0], [62, -14, 0], [88, -14, 0]],
        "notes": "Emergency flare relief (closed)",
    },
    {
        "from_tag": "TS-E1", "to_tag": "LACT-E1", "fluid_type": "Crude Oil",
        "pipe_tag": "OL-E101", "nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Crude Oil", "waypoints": [],
        "notes": "Separated crude oil to LACT sales",
    },
    {
        "from_tag": "TS-E1", "to_tag": "TK-E1", "fluid_type": "Produced Water",
        "pipe_tag": "WL-E101", "nps_in": 3.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Produced Water",
        "waypoints": [[54, 14, 0], [68, 14, 0], [68, 32, 0], [84, 32, 0]],
        "notes": "Separated produced water to unblanketed buffer tank",
    },
    {
        "from_tag": "BK-E1", "to_tag": "GAS-E1", "fluid_type": "Wet Gas",
        "pipe_tag": "GL-E201", "nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Wet Gas", "waypoints": [],
        "notes": "Bulk separator gas outlet",
    },
    {
        "from_tag": "BK-E1", "to_tag": "LACT-E1", "fluid_type": "Crude Oil",
        "pipe_tag": "OL-E201", "nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Crude Oil", "waypoints": [],
        "notes": "Bulk separator oil outlet",
    },
    {
        "from_tag": "BK-E1", "to_tag": "TK-E1", "fluid_type": "Produced Water",
        "pipe_tag": "WL-E201", "nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Produced Water", "waypoints": [],
        "notes": "Bulk separator water outlet",
    },
    {
        "from_tag": "TK-E1", "to_tag": "PMP-E1", "fluid_type": "Produced Water",
        "pipe_tag": "WL-E102", "nps_in": 4.0, "schedule": "SCH 40", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Produced Water", "waypoints": [],
        "notes": "Suction line from water tank to booster pump",
    },
    {
        "from_tag": "PMP-E1", "to_tag": "SWD-E1", "fluid_type": "Produced Water",
        "pipe_tag": "WD-E101", "nps_in": 3.0, "schedule": "SCH 80", "material": "Carbon Steel",
        "valve_open": 1, "design_phase": "Produced Water",
        "waypoints": [[106, 32, 0], [116, 32, 0], [116, 35, 0], [126, 35, 0], [126, 32, 0]],
        "notes": "High-pressure disposal discharge (watch O₂ ingress!)",
    },
]

ESP_DEMO_INSPECTIONS: Dict[str, List[Dict[str, Any]]] = {
    "ESP-101": [
        {"inspection_date": "2024-09-18", "measured_thk_in": 0.355, "method": "UT Grid", "inspector": "J. Morales", "notes": "Post-ESP workover baseline"},
        {"inspection_date": "2026-09-18", "measured_thk_in": 0.320, "method": "UT Grid", "inspector": "A. Patel", "notes": "Choke downstream 6 o'clock elbow"},
    ],
    "TS-E1": [
        {"inspection_date": "2024-08-20", "measured_thk_in": 0.478, "method": "API 510 Internal", "inspector": "M. Chen", "notes": "Weir and bottom shell checked"},
        {"inspection_date": "2026-08-22", "measured_thk_in": 0.440, "method": "UT Grid", "inspector": "M. Chen", "notes": "Sand scour near inlet diverter"},
    ],
    "TK-E1": [
        {"inspection_date": "2024-04-10", "measured_thk_in": 0.292, "method": "API 653 Internal", "inspector": "R. Brooks", "notes": "Floor & lower chime"},
        {"inspection_date": "2026-04-12", "measured_thk_in": 0.258, "method": "UT Shell", "inspector": "R. Brooks", "notes": "Accelerated pitting suspected (unblanketed O₂)"},
    ],
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_backend() -> str:
    """Return active backend name: 'local' or 'turso'."""
    raw = os.getenv("DB_BACKEND", "local").strip().lower()
    if raw in {"turso", "libsql", "cloud"}:
        return "turso"
    return "local"


def get_local_db_path() -> Path:
    """Resolve the local SQLite database path (default: data/facilities.db)."""
    env_path = os.getenv("LOCAL_DB_PATH", "").strip()
    if env_path:
        p = Path(env_path)
        return p if p.is_absolute() else PROJECT_ROOT / p
    return DEFAULT_LOCAL_DB


def get_db_config_info() -> Dict[str, Any]:
    """Safe summary of DB configuration without exposing secrets."""
    backend = get_backend()
    if backend == "turso":
        url = os.getenv("TURSO_DATABASE_URL", "").strip()
        host = urlparse(url).netloc if url else "(not set)"
        return {
            "backend": "turso",
            "label": "Cloud SQLite (LibSQL / Turso)",
            "target": host,
            "token_configured": bool(os.getenv("TURSO_AUTH_TOKEN", "").strip()),
        }
    return {
        "backend": "local",
        "label": "Local SQLite",
        "target": str(get_local_db_path()),
        "token_configured": None,
    }


def _open_connection():
    """Create a raw sqlite3 or libsql_experimental connection."""
    backend = get_backend()
    if backend == "turso":
        url = os.getenv("TURSO_DATABASE_URL", "").strip()
        token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        if not url or not token:
            raise RuntimeError(
                "DB_BACKEND=turso requires TURSO_DATABASE_URL and TURSO_AUTH_TOKEN "
                "environment variables (see .env.example)."
            )
        try:
            import libsql_experimental as libsql  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "libsql-experimental is not installed. Uncomment it in "
                "requirements.txt and run `pip install libsql-experimental`."
            ) from exc
        return libsql.connect(database=url, auth_token=token)

    db_path = get_local_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _rows_to_dicts(cursor: Any) -> List[Dict[str, Any]]:
    cols = [desc[0] for desc in (cursor.description or [])]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _ensure_connections_schema(conn: Any) -> None:
    """Ensure connections table allows freeform pipelines (nullable FKs) and waypoints_json."""
    cur = conn.execute("PRAGMA table_info(connections)")
    cols = cur.fetchall()
    if not cols:
        return
    col_names = {row[1] for row in cols}
    from_notnull = any(row[1] == "from_asset_id" and int(row[3]) == 1 for row in cols)

    if "waypoints_json" in col_names and not from_notnull:
        return

    # Rebuild table cleanly to support nullable asset FKs + waypoints_json
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS connections_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_asset_id INTEGER NULL,
                to_asset_id INTEGER NULL,
                fluid_type TEXT NOT NULL DEFAULT 'Multiphase',
                notes TEXT NOT NULL DEFAULT '',
                waypoints_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (from_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                FOREIGN KEY (to_asset_id) REFERENCES assets(id) ON DELETE CASCADE
            )
            """
        )
        wp_expr = "waypoints_json" if "waypoints_json" in col_names else "'[]'"
        conn.execute(
            f"""
            INSERT INTO connections_new (id, from_asset_id, to_asset_id, fluid_type, notes, waypoints_json, created_at)
            SELECT id, from_asset_id, to_asset_id, fluid_type, notes, {wp_expr}, created_at
            FROM connections
            """
        )
        conn.execute("DROP TABLE connections")
        conn.execute("ALTER TABLE connections_new RENAME TO connections")
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")


def _ensure_connection_pipe_columns(conn: Any) -> None:
    """Safely add first-class piping columns to connections and backfill smart defaults."""
    cur = conn.execute("PRAGMA table_info(connections)")
    existing = {row[1] for row in cur.fetchall()}
    if not existing:
        return
    added_any = False
    for col_name, col_def in CONNECTION_MIGRATION_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE connections ADD COLUMN {col_name} {col_def}")
            added_any = True

    if added_any:
        rows = conn.execute("SELECT id, fluid_type, pipe_tag FROM connections").fetchall()
        for cid, fluid_type, pipe_tag in rows:
            spec = DEFAULT_PIPE_SPECS.get(str(fluid_type), DEFAULT_PIPE_SPECS["Multiphase"])
            tag = pipe_tag or f"P-{int(cid):03d}"
            conn.execute(
                """
                UPDATE connections
                SET pipe_tag = ?, nps_in = ?, schedule = ?, material = ?, design_phase = ?
                WHERE id = ?
                """,
                (tag, spec["nps_in"], spec["schedule"], spec["material"], str(fluid_type or "Auto"), int(cid)),
            )
        conn.commit()


def _ensure_3d_columns(conn: Any) -> None:
    """Safely migrate pre-3D and pre-M1 databases by adding missing geometry/flow columns."""
    cur = conn.execute("PRAGMA table_info(assets)")
    existing = {row[1] for row in cur.fetchall()}
    added_3d = False
    added_flow = False
    flow_col_names = {
        "lift_type", "oil_bpd", "water_bpd", "gas_mcfd", "api_gravity", "gas_sg",
        "water_sg", "sand_lb_per_1000bbl", "dissolved_o2_ppb", "gas_blanketed",
        "design_residence_min", "delta_p_psig", "delta_t_f", "is_source", "is_shut_in",
        "data_source", "last_telemetry_at",
    }
    for col_name, col_def in MIGRATION_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE assets ADD COLUMN {col_name} {col_def}")
            if col_name in flow_col_names:
                added_flow = True
            else:
                added_3d = True

    if added_3d:
        # Backfill default layout coordinates for known demo tags if present
        demo_by_tag = {d["tag"]: d for d in DEMO_ASSETS}
        cur = conn.execute("SELECT id, tag, equipment_type FROM assets")
        for asset_id, tag, eq_type in cur.fetchall():
            if tag in demo_by_tag:
                d = demo_by_tag[tag]
                conn.execute(
                    """
                    UPDATE assets
                    SET x_ft=?, y_ft=?, z_ft=?, rotation_deg=?, diameter_ft=?, length_ft=?, orientation=?
                    WHERE id=?
                    """,
                    (
                        d["x_ft"],
                        d["y_ft"],
                        d["z_ft"],
                        d["rotation_deg"],
                        d["diameter_ft"],
                        d["length_ft"],
                        d["orientation"],
                        asset_id,
                    ),
                )
            else:
                g = DEFAULT_GEOMETRY_3D.get(eq_type, {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"})
                conn.execute(
                    """
                    UPDATE assets
                    SET diameter_ft=?, length_ft=?, orientation=?
                    WHERE id=?
                    """,
                    (g["diameter_ft"], g["length_ft"], g["orientation"], asset_id),
                )
        conn.commit()

    if added_flow:
        # Backfill oil_bpd, water_bpd, gas_mcfd, and is_source from existing flow_bpd/WC%/gas_mmscfd
        cur = conn.execute(
            "SELECT id, equipment_type, flow_bpd, water_cut_pct, gas_mmscfd FROM assets"
        )
        for asset_id, eq_type, flow_bpd, wc_pct, gas_mmscfd in cur.fetchall():
            liq = max(0.0, float(flow_bpd or 0.0))
            wc = min(100.0, max(0.0, float(wc_pct or 0.0)))
            oil = round(liq * (1.0 - wc / 100.0), 2)
            wat = round(liq * (wc / 100.0), 2)
            gas_mcfd = round(max(0.0, float(gas_mmscfd or 0.0)) * 1000.0, 2)
            is_src = 1 if str(eq_type) == "Well" else 0
            conn.execute(
                """
                UPDATE assets
                SET oil_bpd=?, water_bpd=?, gas_mcfd=?, is_source=?
                WHERE id=?
                """,
                (oil, wat, gas_mcfd, is_src, int(asset_id)),
            )
        conn.commit()


def init_db(seed_if_empty: bool = True) -> None:
    """Create schema tables if missing, migrate 3D columns, and optionally seed demo data."""
    conn = _open_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tag TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                site TEXT NOT NULL,
                equipment_type TEXT NOT NULL,
                service TEXT NOT NULL DEFAULT '',
                material TEXT NOT NULL,
                pressure_psig REAL NOT NULL DEFAULT 0.0,
                temp_f REAL NOT NULL DEFAULT 100.0,
                flow_bpd REAL NOT NULL DEFAULT 0.0,
                gas_mmscfd REAL NOT NULL DEFAULT 0.0,
                water_cut_pct REAL NOT NULL DEFAULT 50.0,
                co2_mol_pct REAL NOT NULL DEFAULT 1.0,
                h2s_ppm REAL NOT NULL DEFAULT 0.0,
                chloride_ppm REAL NOT NULL DEFAULT 25000.0,
                ph REAL NOT NULL DEFAULT 6.0,
                nominal_thk_in REAL NOT NULL DEFAULT 0.500,
                current_thk_in REAL NOT NULL DEFAULT 0.450,
                min_thk_in REAL NOT NULL DEFAULT 0.250,
                coating_status TEXT NOT NULL DEFAULT 'None',
                inhibitor_efficiency_pct REAL NOT NULL DEFAULT 0.0,
                last_inspection_date TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                x_ft REAL NOT NULL DEFAULT 0.0,
                y_ft REAL NOT NULL DEFAULT 0.0,
                z_ft REAL NOT NULL DEFAULT 0.0,
                rotation_deg REAL NOT NULL DEFAULT 0.0,
                diameter_ft REAL NOT NULL DEFAULT 6.0,
                length_ft REAL NOT NULL DEFAULT 16.0,
                orientation TEXT NOT NULL DEFAULT 'horizontal',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS inspections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                asset_id INTEGER NOT NULL,
                inspection_date TEXT NOT NULL,
                measured_thk_in REAL NOT NULL,
                method TEXT NOT NULL DEFAULT 'UT Grid',
                inspector TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS connections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_asset_id INTEGER NULL,
                to_asset_id INTEGER NULL,
                fluid_type TEXT NOT NULL DEFAULT 'Multiphase',
                notes TEXT NOT NULL DEFAULT '',
                waypoints_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (from_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                FOREIGN KEY (to_asset_id) REFERENCES assets(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.commit()

        _ensure_3d_columns(conn)
        _ensure_connections_schema(conn)
        _ensure_connection_pipe_columns(conn)

        if seed_if_empty:
            cur = conn.execute("SELECT COUNT(*) FROM assets")
            count = cur.fetchone()[0]
            if count == 0:
                _seed_demo_data(conn)
            else:
                cur_c = conn.execute("SELECT COUNT(*) FROM connections")
                if cur_c.fetchone()[0] == 0:
                    _seed_demo_connections(conn)
                _ensure_esp_demo_facility(conn)
    finally:
        conn.close()


def _seed_esp_demo_facility(conn: Any, force: bool = False) -> bool:
    """Insert the flagship 'ESP Pad — Flow to Sales' demo facility once."""
    if not force:
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'esp_demo_seeded'").fetchone()
        if row is not None:
            return False
        existing_esp = conn.execute("SELECT 1 FROM assets WHERE tag = 'ESP-101'").fetchone()
        if existing_esp is not None:
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('esp_demo_seeded', '1')"
            )
            conn.commit()
            return False

    now = _now_iso()
    cols = ASSET_COLUMNS + ["created_at", "updated_at"]
    placeholders = ", ".join(["?"] * len(cols))
    col_sql = ", ".join(cols)
    tag_to_id: Dict[str, int] = {}

    for raw in ESP_DEMO_ASSETS:
        asset = _fill_asset_defaults(raw)
        if conn.execute("SELECT 1 FROM assets WHERE tag = ?", (asset["tag"],)).fetchone():
            cid = conn.execute("SELECT id FROM assets WHERE tag = ?", (asset["tag"],)).fetchone()[0]
            tag_to_id[asset["tag"]] = int(cid)
            continue
        values = [asset[c] for c in ASSET_COLUMNS] + [now, now]
        conn.execute(f"INSERT INTO assets ({col_sql}) VALUES ({placeholders})", values)
        cur = conn.execute("SELECT id FROM assets WHERE tag = ?", (asset["tag"],))
        tag_to_id[asset["tag"]] = int(cur.fetchone()[0])

    for tag, records in ESP_DEMO_INSPECTIONS.items():
        asset_id = tag_to_id.get(tag)
        if asset_id is None:
            continue
        for rec in records:
            conn.execute(
                """
                INSERT INTO inspections
                    (asset_id, inspection_date, measured_thk_in, method, inspector, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    rec["inspection_date"],
                    rec["measured_thk_in"],
                    rec["method"],
                    rec["inspector"],
                    rec["notes"],
                    now,
                ),
            )

    for nc in ESP_DEMO_CONNECTIONS:
        src_id = tag_to_id.get(nc["from_tag"])
        dst_id = tag_to_id.get(nc["to_tag"])
        if src_id is None or dst_id is None:
            continue
        spec = DEFAULT_PIPE_SPECS.get(nc["fluid_type"], DEFAULT_PIPE_SPECS["Multiphase"])
        wp_json = json.dumps(nc.get("waypoints", []))
        conn.execute(
            """
            INSERT INTO connections (
                from_asset_id, to_asset_id, fluid_type, notes, waypoints_json,
                pipe_tag, nps_in, schedule, material, valve_open, split_pct, design_phase, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                src_id,
                dst_id,
                nc["fluid_type"],
                nc.get("notes", ""),
                wp_json,
                nc.get("pipe_tag", ""),
                float(nc.get("nps_in", spec["nps_in"])),
                str(nc.get("schedule", spec["schedule"])),
                str(nc.get("material", spec["material"])),
                int(nc.get("valve_open", 1)),
                float(nc.get("split_pct", 0.0)),
                str(nc.get("design_phase", nc["fluid_type"])),
                now,
            ),
        )

    conn.execute(
        "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('esp_demo_seeded', '1')"
    )
    conn.commit()
    return True


def _ensure_esp_demo_facility(conn: Any) -> bool:
    return _seed_esp_demo_facility(conn, force=False)


def _seed_demo_connections(conn: Any) -> None:
    now = _now_iso()
    cur = conn.execute("SELECT id, tag FROM assets")
    tag_to_id = {tag: int(aid) for aid, tag in cur.fetchall()}
    for src_tag, dst_tag, fluid_type, notes in DEMO_CONNECTIONS:
        src_id = tag_to_id.get(src_tag)
        dst_id = tag_to_id.get(dst_tag)
        if src_id is None or dst_id is None:
            continue
        conn.execute(
            """
            INSERT INTO connections (from_asset_id, to_asset_id, fluid_type, notes, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (src_id, dst_id, fluid_type, notes, now),
        )
    conn.commit()


def _seed_demo_data(conn: Any) -> None:
    now = _now_iso()
    cols = ASSET_COLUMNS + ["created_at", "updated_at"]
    placeholders = ", ".join(["?"] * len(cols))
    col_sql = ", ".join(cols)

    tag_to_id: Dict[str, int] = {}
    for raw in DEMO_ASSETS:
        asset = _fill_asset_defaults(raw)
        values = [asset[c] for c in ASSET_COLUMNS] + [now, now]
        conn.execute(
            f"INSERT INTO assets ({col_sql}) VALUES ({placeholders})",
            values,
        )
        cur = conn.execute("SELECT id FROM assets WHERE tag = ?", (asset["tag"],))
        tag_to_id[asset["tag"]] = int(cur.fetchone()[0])

    for tag, records in DEMO_INSPECTIONS.items():
        asset_id = tag_to_id.get(tag)
        if asset_id is None:
            continue
        for rec in records:
            conn.execute(
                """
                INSERT INTO inspections
                    (asset_id, inspection_date, measured_thk_in, method, inspector, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    rec["inspection_date"],
                    rec["measured_thk_in"],
                    rec["method"],
                    rec["inspector"],
                    rec["notes"],
                    now,
                ),
            )
    conn.commit()
    _seed_demo_connections(conn)
    _seed_esp_demo_facility(conn, force=True)


def reset_demo_data() -> None:
    """Clear all assets/inspections/connections and re-seed demo records."""
    conn = _open_connection()
    try:
        conn.execute("DELETE FROM connections")
        conn.execute("DELETE FROM inspections")
        conn.execute("DELETE FROM assets")
        conn.execute("DELETE FROM app_meta WHERE key = 'esp_demo_seeded'")
        _seed_demo_data(conn)
    finally:
        conn.close()


def _fill_asset_defaults(data: Dict[str, Any]) -> Dict[str, Any]:
    eq_type = str(data.get("equipment_type", "Bulk Separator"))
    geom = DEFAULT_GEOMETRY_3D.get(eq_type, {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"})
    merged = dict(data)
    merged.setdefault("x_ft", 0.0)
    merged.setdefault("y_ft", 0.0)
    merged.setdefault("z_ft", 0.0)
    merged.setdefault("rotation_deg", 0.0)
    merged.setdefault("diameter_ft", geom["diameter_ft"])
    merged.setdefault("length_ft", geom["length_ft"])
    merged.setdefault("orientation", geom["orientation"])

    # Synchronize oil_bpd / water_bpd / gas_mcfd <-> flow_bpd / water_cut_pct / gas_mmscfd
    has_ogw = any(k in merged for k in ("oil_bpd", "water_bpd", "gas_mcfd"))
    if has_ogw and (
        float(merged.get("oil_bpd", 0.0) or 0.0) > 0.0
        or float(merged.get("water_bpd", 0.0) or 0.0) > 0.0
        or float(merged.get("gas_mcfd", 0.0) or 0.0) > 0.0
    ):
        oil = max(0.0, float(merged.get("oil_bpd", 0.0) or 0.0))
        wat = max(0.0, float(merged.get("water_bpd", 0.0) or 0.0))
        gas_m = max(0.0, float(merged.get("gas_mcfd", 0.0) or 0.0))
        tot_liq = oil + wat
        merged["oil_bpd"] = round(oil, 2)
        merged["water_bpd"] = round(wat, 2)
        merged["gas_mcfd"] = round(gas_m, 2)
        merged["flow_bpd"] = round(tot_liq, 2)
        merged["gas_mmscfd"] = round(gas_m / 1000.0, 4)
        if tot_liq > 0.0:
            merged["water_cut_pct"] = round(wat / tot_liq * 100.0, 2)
    else:
        tot_liq = max(0.0, float(merged.get("flow_bpd", 0.0) or 0.0))
        wc = min(100.0, max(0.0, float(merged.get("water_cut_pct", 0.0) or 0.0)))
        gas_mm = max(0.0, float(merged.get("gas_mmscfd", 0.0) or 0.0))
        merged.setdefault("oil_bpd", round(tot_liq * (1.0 - wc / 100.0), 2))
        merged.setdefault("water_bpd", round(tot_liq * (wc / 100.0), 2))
        merged.setdefault("gas_mcfd", round(gas_mm * 1000.0, 2))
        merged.setdefault("flow_bpd", round(tot_liq, 2))
        merged.setdefault("gas_mmscfd", round(gas_mm, 4))
        merged.setdefault("water_cut_pct", round(wc, 2))

    merged.setdefault("lift_type", "Flowing")
    merged.setdefault("api_gravity", 35.0)
    merged.setdefault("gas_sg", 0.70)
    merged.setdefault("water_sg", 1.07)
    merged.setdefault("sand_lb_per_1000bbl", 0.0)
    merged.setdefault("dissolved_o2_ppb", 0.0)
    merged.setdefault("gas_blanketed", 1)
    merged.setdefault("design_residence_min", 0.0)
    merged.setdefault("delta_p_psig", 0.0)
    merged.setdefault("delta_t_f", 0.0)
    merged.setdefault("is_source", 1 if eq_type == "Well" else 0)
    merged.setdefault("is_shut_in", 0)
    merged.setdefault("data_source", "manual")
    merged.setdefault("last_telemetry_at", "")
    return merged


def list_assets() -> List[Dict[str, Any]]:
    """Return all assets ordered by site and tag."""
    conn = _open_connection()
    try:
        cur = conn.execute("SELECT * FROM assets ORDER BY site, tag")
        return _rows_to_dicts(cur)
    finally:
        conn.close()


def get_asset(asset_id: int) -> Optional[Dict[str, Any]]:
    """Return one asset dict by primary key id."""
    conn = _open_connection()
    try:
        cur = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,))
        rows = _rows_to_dicts(cur)
        return rows[0] if rows else None
    finally:
        conn.close()


def create_asset(data: Dict[str, Any]) -> int:
    """Insert a new asset record and return its id."""
    payload = _fill_asset_defaults(data)
    now = _now_iso()
    cols = ASSET_COLUMNS + ["created_at", "updated_at"]
    placeholders = ", ".join(["?"] * len(cols))
    values = [payload[c] for c in ASSET_COLUMNS] + [now, now]
    conn = _open_connection()
    try:
        conn.execute(
            f"INSERT INTO assets ({', '.join(cols)}) VALUES ({placeholders})",
            values,
        )
        conn.commit()
        cur = conn.execute("SELECT id FROM assets WHERE tag = ?", (payload["tag"],))
        return int(cur.fetchone()[0])
    finally:
        conn.close()


def update_asset(asset_id: int, data: Dict[str, Any]) -> None:
    """Update an existing asset record."""
    payload = _fill_asset_defaults(data)
    now = _now_iso()
    assignments = ", ".join([f"{c} = ?" for c in ASSET_COLUMNS] + ["updated_at = ?"])
    values = [payload[c] for c in ASSET_COLUMNS] + [now, asset_id]
    conn = _open_connection()
    try:
        conn.execute(f"UPDATE assets SET {assignments} WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()


def delete_asset(asset_id: int) -> None:
    """Delete an asset and its cascaded inspections & piping connections."""
    conn = _open_connection()
    try:
        conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        conn.commit()
    finally:
        conn.close()


def list_inspections(asset_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Return inspection rows (filtered by asset_id if provided)."""
    conn = _open_connection()
    try:
        if asset_id is None:
            cur = conn.execute(
                """
                SELECT i.*, a.tag AS asset_tag
                FROM inspections i
                JOIN assets a ON a.id = i.asset_id
                ORDER BY i.inspection_date ASC, i.id ASC
                """
            )
        else:
            cur = conn.execute(
                """
                SELECT * FROM inspections
                WHERE asset_id = ?
                ORDER BY inspection_date ASC, id ASC
                """,
                (asset_id,),
            )
        return _rows_to_dicts(cur)
    finally:
        conn.close()


def add_inspection(
    asset_id: int,
    inspection_date: str,
    measured_thk_in: float,
    method: str = "UT Grid",
    inspector: str = "",
    notes: str = "",
    update_asset_thickness: bool = True,
) -> None:
    """Log an inspection record and optionally update the asset's current thickness."""
    now = _now_iso()
    conn = _open_connection()
    try:
        conn.execute(
            """
            INSERT INTO inspections
                (asset_id, inspection_date, measured_thk_in, method, inspector, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (asset_id, inspection_date, measured_thk_in, method, inspector, notes, now),
        )
        if update_asset_thickness:
            conn.execute(
                """
                UPDATE assets
                SET current_thk_in = ?, last_inspection_date = ?, updated_at = ?
                WHERE id = ?
                """,
                (measured_thk_in, inspection_date, now, asset_id),
            )
        conn.commit()
    finally:
        conn.close()


def list_connections() -> List[Dict[str, Any]]:
    """Return all piping connections joined with source/destination tags (LEFT JOIN for freeform lines)."""
    conn = _open_connection()
    try:
        cur = conn.execute(
            """
            SELECT c.*,
                   COALESCE(a1.tag, 'Freeform') AS from_tag,
                   COALESCE(a2.tag, 'Freeform') AS to_tag
            FROM connections c
            LEFT JOIN assets a1 ON a1.id = c.from_asset_id
            LEFT JOIN assets a2 ON a2.id = c.to_asset_id
            ORDER BY c.id ASC
            """
        )
        return _rows_to_dicts(cur)
    finally:
        conn.close()


def create_connection(
    from_asset_id: Optional[int],
    to_asset_id: Optional[int],
    fluid_type: str = "Multiphase",
    notes: str = "",
    waypoints: Optional[List[List[float]]] = None,
    pipe_props: Optional[Dict[str, Any]] = None,
) -> int:
    """Add a piping connection (asset-to-asset or freeform polyline) and return its id."""
    now = _now_iso()
    wp_json = json.dumps(waypoints or [])
    spec = DEFAULT_PIPE_SPECS.get(fluid_type, DEFAULT_PIPE_SPECS["Multiphase"])
    p = pipe_props or {}
    conn = _open_connection()
    try:
        cur = conn.execute(
            """
            INSERT INTO connections (
                from_asset_id, to_asset_id, fluid_type, notes, waypoints_json,
                pipe_tag, nps_in, schedule, id_in, nominal_thk_in, current_thk_in, min_thk_in,
                material, coating_status, inhibitor_efficiency_pct, roughness_in,
                length_override_ft, elbow_count_override, valve_open, split_pct, design_phase,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                from_asset_id,
                to_asset_id,
                fluid_type,
                notes,
                wp_json,
                str(p.get("pipe_tag", "")),
                float(p.get("nps_in", spec["nps_in"])),
                str(p.get("schedule", spec["schedule"])),
                float(p.get("id_in", 0.0)),
                float(p.get("nominal_thk_in", 0.0)),
                float(p.get("current_thk_in", 0.0)),
                float(p.get("min_thk_in", 0.0)),
                str(p.get("material", spec["material"])),
                str(p.get("coating_status", "None")),
                float(p.get("inhibitor_efficiency_pct", 0.0)),
                float(p.get("roughness_in", 0.0018)),
                float(p.get("length_override_ft", 0.0)),
                int(p.get("elbow_count_override", -1)),
                int(p.get("valve_open", 1)),
                float(p.get("split_pct", 0.0)),
                str(p.get("design_phase", fluid_type)),
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid) if cur.lastrowid is not None else 0
    finally:
        conn.close()


def update_connection(connection_id: int, updates: Dict[str, Any]) -> None:
    """Update pipe metadata, valve state, or split ratio on an existing connection."""
    allowed = set(CONNECTION_COLUMNS) | {"fluid_type", "notes", "waypoints_json"}
    filtered = {k: v for k, v in updates.items() if k in allowed}
    if not filtered:
        return
    assignments = ", ".join(f"{k} = ?" for k in filtered.keys())
    values = list(filtered.values()) + [int(connection_id)]
    conn = _open_connection()
    try:
        conn.execute(f"UPDATE connections SET {assignments} WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()


def set_connection_valve(connection_id: int, valve_open: bool) -> None:
    """Quick helper to open or close a pipe's isolation/diverter valve."""
    update_connection(connection_id, {"valve_open": 1 if valve_open else 0})


def apply_layout_edits(
    asset_transforms: List[Dict[str, Any]],
    new_connections: List[Dict[str, Any]],
    deleted_connection_ids: List[int],
    new_assets: Optional[List[Dict[str, Any]]] = None,
    deleted_asset_ids: Optional[List[int]] = None,
) -> Dict[str, int]:
    """Persist 3D X-Y moves, rotations, added/deleted vessels, and drawn/deleted pipes atomically."""
    now = _now_iso()
    new_assets = new_assets or []
    deleted_asset_ids = deleted_asset_ids or []
    del_set = {int(aid) for aid in deleted_asset_ids}

    added_assets = 0
    deleted_assets = 0
    moved = 0
    added = 0
    deleted = 0
    temp_id_map: Dict[str, int] = {}

    conn = _open_connection()
    try:
        # 1. Delete removed vessels (and explicitly clean up linked pipes for LibSQL portability)
        for aid in del_set:
            conn.execute(
                "DELETE FROM connections WHERE from_asset_id = ? OR to_asset_id = ?",
                (aid, aid),
            )
            conn.execute("DELETE FROM assets WHERE id = ?", (aid,))
            deleted_assets += 1

        # 2. Insert newly added vessels placed from the 3D editor
        cols = ASSET_COLUMNS + ["created_at", "updated_at"]
        placeholders = ", ".join(["?"] * len(cols))
        col_sql = ", ".join(cols)
        for na in new_assets:
            eq_type = str(na.get("equipment_type", "Bulk Separator"))
            geom = DEFAULT_GEOMETRY_3D.get(eq_type, {"diameter_ft": 6.0, "length_ft": 16.0, "orientation": "horizontal"})
            defaults: Dict[str, Any] = {
                "tag": str(na.get("tag", "")).strip().upper(),
                "name": str(na.get("name", "")).strip() or f"{eq_type}",
                "site": str(na.get("site", "Battery 1")).strip() or "Battery 1",
                "equipment_type": eq_type,
                "service": str(na.get("service", "")).strip() or eq_type,
                "material": str(na.get("material", "Carbon Steel")),
                "pressure_psig": float(na.get("pressure_psig", 0.2 if eq_type in {"Storage Tank", "Gun Barrel"} else 180.0)),
                "temp_f": float(na.get("temp_f", 120.0)),
                "flow_bpd": float(na.get("flow_bpd", 1000.0)),
                "gas_mmscfd": float(na.get("gas_mmscfd", 1.0)),
                "water_cut_pct": float(na.get("water_cut_pct", 50.0)),
                "co2_mol_pct": float(na.get("co2_mol_pct", 2.0)),
                "h2s_ppm": float(na.get("h2s_ppm", 50.0)),
                "chloride_ppm": float(na.get("chloride_ppm", 60000.0)),
                "ph": float(na.get("ph", 5.5)),
                "nominal_thk_in": float(na.get("nominal_thk_in", 0.500)),
                "current_thk_in": float(na.get("current_thk_in", 0.480)),
                "min_thk_in": float(na.get("min_thk_in", 0.250)),
                "coating_status": str(na.get("coating_status", "None")),
                "inhibitor_efficiency_pct": float(na.get("inhibitor_efficiency_pct", 50.0)),
                "last_inspection_date": str(na.get("last_inspection_date", "")),
                "notes": str(na.get("notes", "Added from 3D Facility Editor")),
                "x_ft": round(float(na.get("x_ft", 0.0)), 2),
                "y_ft": round(float(na.get("y_ft", 0.0)), 2),
                "z_ft": round(float(na.get("z_ft", 0.0)), 2),
                "rotation_deg": round(float(na.get("rotation_deg", 0.0)) % 360.0, 1),
                "diameter_ft": round(float(na.get("diameter_ft", geom["diameter_ft"])), 2),
                "length_ft": round(float(na.get("length_ft", geom["length_ft"])), 2),
                "orientation": str(na.get("orientation", geom["orientation"])).lower(),
            }
            defaults = _fill_asset_defaults(defaults)
            if not defaults["tag"]:
                defaults["tag"] = f"NEW-{added_assets + 1}"
            # Ensure tag uniqueness on rapid consecutive adds
            base_tag = defaults["tag"]
            suffix = 1
            while conn.execute("SELECT 1 FROM assets WHERE tag = ?", (defaults["tag"],)).fetchone():
                suffix += 1
                defaults["tag"] = f"{base_tag}-{suffix}"

            values = [defaults[c] for c in ASSET_COLUMNS] + [now, now]
            conn.execute(f"INSERT INTO assets ({col_sql}) VALUES ({placeholders})", values)
            real_id = int(conn.execute("SELECT id FROM assets WHERE tag = ?", (defaults["tag"],)).fetchone()[0])
            temp_id = na.get("temp_id")
            if temp_id is not None:
                temp_id_map[str(temp_id)] = real_id
            added_assets += 1

        # 3. Apply X-Y moves & rotations (skipping deleted assets)
        for item in asset_transforms:
            aid = int(item["id"])
            if aid in del_set:
                continue
            x_ft = float(item["x_ft"])
            y_ft = float(item["y_ft"])
            rot_deg = float(item["rotation_deg"]) % 360.0
            conn.execute(
                """
                UPDATE assets
                SET x_ft = ?, y_ft = ?, rotation_deg = ?, updated_at = ?
                WHERE id = ?
                """,
                (round(x_ft, 2), round(y_ft, 2), round(rot_deg, 1), now, aid),
            )
            moved += 1

        # 4. Delete removed pipes
        for cid in deleted_connection_ids:
            conn.execute("DELETE FROM connections WHERE id = ?", (int(cid),))
            deleted += 1

        # 5. Insert drawn / connected pipes (resolving any temp asset IDs)
        def _resolve_id(raw_id: Any) -> Optional[int]:
            if raw_id is None:
                return None
            if isinstance(raw_id, str) and raw_id in temp_id_map:
                return temp_id_map[raw_id]
            try:
                rid = int(raw_id)
                return None if rid in del_set else rid
            except (TypeError, ValueError):
                return temp_id_map.get(str(raw_id))

        for nc in new_connections:
            src_id = _resolve_id(nc.get("from_asset_id"))
            dst_id = _resolve_id(nc.get("to_asset_id"))
            fluid = str(nc.get("fluid_type", "Multiphase"))
            notes = str(nc.get("notes", ""))
            wps = nc.get("waypoints") or []
            wp_json = json.dumps([[round(float(v), 2) for v in p[:3]] for p in wps])
            spec = DEFAULT_PIPE_SPECS.get(fluid, DEFAULT_PIPE_SPECS["Multiphase"])
            conn.execute(
                """
                INSERT INTO connections (
                    from_asset_id, to_asset_id, fluid_type, notes, waypoints_json,
                    pipe_tag, nps_in, schedule, material, design_phase, valve_open, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    src_id,
                    dst_id,
                    fluid,
                    notes,
                    wp_json,
                    str(nc.get("pipe_tag", "")),
                    float(nc.get("nps_in", spec["nps_in"])),
                    str(nc.get("schedule", spec["schedule"])),
                    str(nc.get("material", spec["material"])),
                    str(nc.get("design_phase", fluid)),
                    int(nc.get("valve_open", 1)),
                    now,
                ),
            )
            added += 1

        conn.commit()
    finally:
        conn.close()
    return {
        "added_assets": added_assets,
        "deleted_assets": deleted_assets,
        "moved": moved,
        "added": added,
        "deleted": deleted,
    }


def delete_connection(connection_id: int) -> None:
    """Delete one piping connection by id."""
    conn = _open_connection()
    try:
        conn.execute("DELETE FROM connections WHERE id = ?", (connection_id,))
        conn.commit()
    finally:
        conn.close()
