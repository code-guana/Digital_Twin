"""Migration safety tests for legacy pre-3D DBs and idempotent ESP demo seeding."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_config


def test_legacy_pre_3d_db_migrates_without_data_loss(tmp_path: Path, monkeypatch):
    src_db = ROOT / "data" / "facilities.db"
    if not src_db.exists():
        # Synthesize minimal legacy schema if live DB is absent
        db_copy = tmp_path / "legacy.db"
        c = sqlite3.connect(db_copy)
        c.execute(
            """
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tag TEXT UNIQUE, name TEXT, site TEXT, equipment_type TEXT, service TEXT,
                material TEXT, pressure_psig REAL, temp_f REAL, flow_bpd REAL, gas_mmscfd REAL,
                water_cut_pct REAL, co2_mol_pct REAL, h2s_ppm REAL, chloride_ppm REAL, ph REAL,
                nominal_thk_in REAL, current_thk_in REAL, min_thk_in REAL, coating_status TEXT,
                inhibitor_efficiency_pct REAL, last_inspection_date TEXT, notes TEXT,
                created_at TEXT, updated_at TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE inspections (
                id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER, inspection_date TEXT,
                measured_thk_in REAL, method TEXT, inspector TEXT, notes TEXT, created_at TEXT
            )
            """
        )
        c.execute(
            """
            INSERT INTO assets (tag, name, site, equipment_type, service, material, pressure_psig,
                temp_f, flow_bpd, gas_mmscfd, water_cut_pct, co2_mol_pct, h2s_ppm, chloride_ppm, ph,
                nominal_thk_in, current_thk_in, min_thk_in, coating_status, inhibitor_efficiency_pct,
                last_inspection_date, notes, created_at, updated_at)
            VALUES ('WL-101','Well 1','Permian Pad A','Well','Multiphase','Carbon Steel',320,135,
                650,1.2,62,2.4,25,65000,5.4,0.365,0.312,0.215,'None',75,'2026-08-15','',
                '2026-01-01','2026-01-01')
            """
        )
        c.commit()
        c.close()
        orig_count = 1
        orig_insps = 0
    else:
        db_copy = tmp_path / "facilities_copy.db"
        shutil.copy2(src_db, db_copy)
        c = sqlite3.connect(db_copy)
        orig_count = c.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        orig_insps = c.execute("SELECT COUNT(*) FROM inspections").fetchone()[0]
        c.close()

    monkeypatch.setenv("DB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_DB_PATH", str(db_copy))

    db_config.init_db(seed_if_empty=True)
    assets = db_config.list_assets()
    insps = db_config.list_inspections()
    conns = db_config.list_connections()

    # Original assets & inspections strictly preserved
    assert len(assets) >= orig_count + len(db_config.ESP_DEMO_ASSETS)
    assert len(insps) >= orig_insps
    assert len(conns) >= len(db_config.ESP_DEMO_CONNECTIONS)

    wl101 = next(a for a in assets if a["tag"] == "WL-101")
    # Backfilled oil/water/gas accurately from 650 bbl/d, 62% WC, 1.2 MMscf/d
    assert abs(wl101["oil_bpd"] - 247.0) < 0.5
    assert abs(wl101["water_bpd"] - 403.0) < 0.5
    assert abs(wl101["gas_mcfd"] - 1200.0) < 0.5

    # Re-running init_db is strictly idempotent
    n_assets_1 = len(assets)
    n_conns_1 = len(conns)
    db_config.init_db(seed_if_empty=True)
    assert len(db_config.list_assets()) == n_assets_1
    assert len(db_config.list_connections()) == n_conns_1

    # Deleting ESP-101 does NOT resurrect it on next init_db (app_meta guard!)
    esp101 = next(a for a in db_config.list_assets() if a["tag"] == "ESP-101")
    db_config.delete_asset(int(esp101["id"]))
    db_config.init_db(seed_if_empty=True)
    assert not any(a["tag"] == "ESP-101" for a in db_config.list_assets())
