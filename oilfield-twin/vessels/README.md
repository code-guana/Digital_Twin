# Oilfield Facility Vessels — Parametric Kit

One shared parametric engine (`mesh_lib.py` + `build_vessels.py`, requiring only `numpy`) powers both **Blender** and **Streamlit + Three.js**:

## Files
- `mesh_lib.py` — Parametric geometry primitives, oilfield hardware (flanges, valves, gauges, sight glasses, ladders, stairways, saddles), and glTF 2.0 `.glb`/`.gltf` exporter.
- `build_vessels.py` — Parametric vessel builders in **feet** (`gun_barrel`, `water_oil_tanks`, `tester_vessel`, `two_phase_separator`, `three_phase_heater_treater`). Also exports `generate_glb_bytes(vessel_type, **params)`.
- `oilfield_vessels_blender.py` — Blender 3.6 / 4.x N-panel UI (`Oilfield` tab) with live sliders, **16 / 20 / 25 ft** tank presets, and one-click `.glb` export.
- `streamlit_threejs_example.py` — Ready-to-run Streamlit + Three.js configurator that generates `.glb` bytes in memory on slider changes (no Blender needed on the server).

## 1. Use in Blender (3.6 or 4.x)
1. Unzip this folder somewhere convenient.
2. Open Blender -> **Scripting** workspace -> Open `oilfield_vessels_blender.py` -> click **Run Script**.
   *(Or zip the folder and install via Edit -> Preferences -> Add-ons -> Install...)*
3. In the 3D Viewport, press **`N`** and open the **`Oilfield`** tab.
4. Pick a vessel, tweak sliders (or click **16 ft / 20 ft / 25 ft** presets), click **Generate / Update Vessel**, and click **Export Vessel to .glb** when ready.

## 2. Use in Streamlit + Three.js
```bash
pip install streamlit numpy
streamlit run streamlit_threejs_example.py
```
`generate_glb_bytes("water_oil_tanks", oil_height_ft=20, water_height_ft=20)` returns a fresh `.glb` directly in memory in under a second.
