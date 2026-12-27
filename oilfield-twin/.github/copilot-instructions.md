# Oilfield Digital Twin — Copilot Instructions

## Project Purpose
Lightweight, transparent digital twin for upstream oilfield surface facilities (wells, atmospheric tanks, gun barrels, test separators, bulk separators, 2-phase and 3-phase separators). Combines:
- Plain Markdown engineering notes (`wiki/`)
- Pure, deterministic corrosion & remaining-life equations (`physics.py`)
- Swappable SQLite / LibSQL (Turso) persistence (`db_config.py`)
- Interactive Streamlit GUI (`app.py`)

## Architecture & Directory Map
- `wiki/equipment_glossary.md` — Karpathy-style plain Markdown reference for oilfield surface equipment.
- `wiki/corrosion_notes.md` — Oil, produced water, CO₂/H₂S, chloride, and material screening rules.
- `db_config.py` — Database backend toggle (`local` SQLite vs `turso` LibSQL), schema auto-creation + safe 3D column migrations, demo seeding, asset/inspection/connection CRUD helpers.
- `physics.py` — Pure Python engineering equations (no Streamlit or DB imports).
- `scene_3d.py` — Pure Python + Plotly parametric 3D facility pad builder (`build_facility_scene`) and single-vessel cutaway builder (`build_vessel_cutaway`).
- `app.py` — Streamlit GUI consuming `db_config.py`, `physics.py`, and `scene_3d.py`, and rendering `wiki/*.md`.
- `data/facilities.db` — Auto-created local SQLite database (gitignored).
- `requirements.txt` — Python dependencies.

## Engineering Rules & Guardrails
1. **Explicit Units Always**: Use standard US oilfield units in UI/DB (`°F`, `psig`/`psia`, `bbl/d`, `MMscf/d`, `in.`, `mpy`, `ppm`, `mol%`). Label any SI conversions (`K`, `bar`, `mm/yr`) explicitly inside `physics.py`.
2. **Transparent Physics**: Never hide empirical corrosion formulas inside `app.py` or SQL queries. Keep all equations in `physics.py` with docstrings, source references, and factor breakdowns so users can audit every number.
3. **Screening Disclaimer**: Equations represent conservative/educational screening models (e.g., modified de Waard–Milliams CO₂ baseline, NACE/ISO 15156 sour screening triggers, API 510/653 remaining-life formula). Do not represent outputs as formal FFS (API 579) or compliance certifications.
4. **Database Portability**: Write SQL compatible with both SQLite and LibSQL (use `?` positional placeholders, avoid vendor-specific extensions). Never hardcode `TURSO_DATABASE_URL` or `TURSO_AUTH_TOKEN` — read them from environment variables / `.env`.
5. **Wiki as Source of Truth**: Keep `wiki/` files plain, flat, scannable Markdown. When adding a new equipment type or corrosion rule, update the relevant `wiki/` file alongside `physics.py`.
6. **Streamlit Discipline**: Keep UI state minimal, avoid duplicating physics logic in callbacks, and guard against division-by-zero or missing inspection dates.

## Common Workflows
- **Add a new equipment type**: Update `EQUIPMENT_TYPES` in `db_config.py`, document it in `wiki/equipment_glossary.md`, add any bottom-water/service assumptions in `physics.py`, and verify it renders in `app.py`.
- **Add a corrosion mechanism or material rule**: Document assumptions/thresholds in `wiki/corrosion_notes.md`, implement in `physics.py` returning structured alert/factor fields, then surface in `app.py`.
- **Run locally**:
  ```powershell
  pip install -r requirements.txt
  streamlit run app.py
  ```
- **Switch to Turso / LibSQL**: Set `DB_BACKEND=turso`, `TURSO_DATABASE_URL`, and `TURSO_AUTH_TOKEN` in `.env`, and install `libsql-experimental`.
