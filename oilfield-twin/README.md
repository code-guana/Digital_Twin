# Oilfield Digital Twin (`oilfield-twin`)

Lightweight, transparent digital twin for upstream oilfield surface facilities: wells, atmospheric storage tanks, gun barrels (wash tanks), test separators (testers), bulk separators, and 2-/3-phase separators.

## Structure
```text
oilfield-twin/
├── .github/
│   └── copilot-instructions.md   # Copilot instructions
├── CLAUDE.md                     # Claude instructions
├── .clinerules                   # Cline instructions
├── wiki/                         # Karpathy-style plain Markdown notes
│   ├── equipment_glossary.md     # Equipment roles, envelopes & damage modes
│   └── corrosion_notes.md        # Oil, water, CO2/H2S, chloride & material rules
├── data/
│   └── facilities.db             # Local SQLite database (auto-created on first run)
├── db_config.py                  # Toggle local SQLite vs cloud LibSQL/Turso + 3D layout & piping
├── physics.py                    # Transparent corrosion & remaining-life equations
├── vessels/                      # Shared parametric glTF 2.0 kit (Blender + Streamlit + Three.js)
│   ├── mesh_lib.py               # Geometry primitives, PBR materials & .glb/.gltf exporter
│   ├── build_vessels.py          # Gun barrel, water/oil tanks, tester, 2-phase, 3-phase heater treater
│   ├── oilfield_vessels_blender.py
│   ├── streamlit_threejs_example.py
│   └── README.md
├── models/                       # Pre-exported .glb vessel models & manifest.json
├── threejs_viewer.py             # Three.js .glb facility pad & single-vessel viewer
├── threejs_editor_component/
│   └── index.html                # Bidirectional edit mode (add/delete vessels, X-Y move/rotate, A→B & draw pipes)
├── multiphysics_3d.py            # Plotly Mesh3d multiphysics contours & translucent Water/Oil Cut view
├── app.py                        # Streamlit GUI
├── requirements.txt
└── .env.example
```

## Quick Start (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

## Switch to Cloud SQLite (LibSQL / Turso)
1. Copy `.env.example` to `.env`.
2. Set:
   ```ini
   DB_BACKEND=turso
   TURSO_DATABASE_URL=libsql://your-db-name-your-org.turso.io
   TURSO_AUTH_TOKEN=your-turso-auth-token
   ```
3. Uncomment and install `libsql-experimental` in `requirements.txt`.

## Disclaimer
All equations in `physics.py` are **transparent engineering screening heuristics** (modified de Waard–Milliams CO₂ baseline, NACE MR0175/ISO 15156 sour screening triggers, chloride/alloy rules, and API 510/653/570 remaining-life formulas). They are not a substitute for formal FFS (API 579), material qualification, or certified API inspector judgment.
