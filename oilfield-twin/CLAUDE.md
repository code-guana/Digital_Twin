# CLAUDE.md — Oilfield Digital Twin

This repo is a lightweight, transparent oilfield facilities digital twin built with Python, Streamlit, SQLite/LibSQL (Turso), and plain Markdown engineering notes.

## Key Files
- `wiki/equipment_glossary.md` — Equipment roles, service envelopes, and dominant damage mechanisms.
- `wiki/corrosion_notes.md` — Oil/water emulsion, CO₂/H₂S, chloride, material rules, and remaining-life screening notes.
- `db_config.py` — Backend toggle (`DB_BACKEND=local` or `turso`), schema init + 3D migration, demo seeding, asset/inspection/connection CRUD helpers.
- `physics.py` — Pure, deterministic corrosion & remaining-life equations (no UI or DB imports).
- `vessels/` — Shared parametric glTF 2.0 vessel kit (`mesh_lib.py`, `build_vessels.py`, Blender N-panel add-on `oilfield_vessels_blender.py`, standalone Three.js example).
- `models/` — Pre-generated `.glb` facility models (`gun_barrel`, `water_oil_tanks`, `tester_vessel`, `two_phase_separator`, `three_phase_heater_treater`).
- `threejs_viewer.py` — Interactive Three.js `.glb` pad & single-vessel viewer (replaces Plotly 3D; driven by DB geometry & `physics.py` status).
- `app.py` — Streamlit GUI (Fleet Overview, 3D Facility View with Vessel Kit Configurator, Asset Twin & Simulator, Asset CRUD, Wiki Viewer/Editor, DB & Equations).
- `data/facilities.db` — Auto-created local SQLite database (gitignored).

## Conventions
- **Units**: US oilfield units in DB/UI (`°F`, `psig`, `psia`, `bbl/d`, `MMscf/d`, `in.`, `mpy`, `ppm`, `mol%`). Document SI conversions (`K`, `bar`, `mm/yr`) clearly in `physics.py`.
- **Keep physics pure & auditable**: All corrosion equations, modifying factors, and material screening rules live in `physics.py` and return factor breakdowns. Never embed formulas directly in `app.py`.
- **SQL portability**: Use standard SQLite/LibSQL syntax with `?` placeholders. Never hardcode credentials or tokens.
- **Safety/engineering honesty**: Clearly frame all models as engineering *screening* tools, not formal NACE MR0175 compliance or API 579 fitness-for-service assessments.
- **Plain Markdown wiki**: Keep `wiki/` notes concise, scannable, and cross-linked (Karpathy-style flat Markdown).

## Commands
```powershell
pip install -r requirements.txt
streamlit run app.py
```

Verify core modules without launching Streamlit:
```powershell
python -c "import db_config, physics; db_config.init_db(); print(len(db_config.list_assets()), 'assets ready')"
```
