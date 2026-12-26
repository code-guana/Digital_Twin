# Digital_Twin
Multi-facility, physics-based digital twin for oilfield surface facilities. Built with Python, Streamlit, and SQLModel to track equipment inventories (wells, tanks, gun barrels, testers, bulks, 2-/3-phase separators) and predict corrosion and remaining asset life under varying crude oil, produced water, chemistry, and pressure regimes.

# Oilfield Facility Digital Twin

A physics-based, multi-facility digital twin for modeling surface production equipment and predicting corrosion-driven degradation over time.

Built with **Python**, **Streamlit**, and **SQLModel (SQLite)**, this app lets operators and engineers save multiple facilities, configure well streams and equipment inventories, and run deterministic remaining-life forecasts using crude oil, produced water, pressure, and metallurgy parameters.

## Core Features

- **Multi-Facility Management:** Save, load, clone, and delete distinct oilfield facilities in a local or cloud SQLite database.
- **Equipment Inventory Configuration:** Track counts and nominal material specs for:
  - Wells
  - Water Tanks & Oil Tanks
  - Gun Barrels
  - Testers & Bulks
  - 2-Phase & 3-Phase Separators
- **Deterministic Corrosion & Degradation Engine:** Modular Python calculations (no LLMs in the numeric loop) modeling how crude oil, produced water cut, CO₂/H₂S partial pressures, chlorides, temperature, and flow/pressure proxies affect different materials and wall thicknesses over time.
- **Interactive Streamlit GUI:** Sidebar facility switcher, well-stream parameter controls, and Plotly remaining-life / wall-loss visualizations.

## Project Structure

```text
oilfield-twin/
├── .cursor/rules/            # Cursor & pstack project rules
├── wiki/                     # Persistent domain knowledge base (equipment & corrosion notes)
├── docs/spec.md              # Architecture & physics invariants
├── src/
│   ├── db.py                 # SQLModel schema & SQLite multi-facility storage
│   ├── corrosion_engine.py   # Deterministic wall-loss & rate calculators
│   └── allocation.py         # Well-to-equipment flow/pressure routing
├── tests/
│   └── test_corrosion.py     # Mass-balance & monotonic wall-loss checks
├── app.py                    # Streamlit GUI entry point
└── requirements.txt
