"""Example Streamlit + Three.js viewer for live parametric oilfield vessels.

Because `build_vessels.py` only needs `numpy`, your Streamlit app can resize
tanks (e.g. 16 ft vs 20 ft vs 25 ft) on the fly and feed the freshly generated
`.glb` bytes straight into Three.js — no Blender needed on the server!

Run locally:
    pip install streamlit numpy
    streamlit run streamlit_threejs_example.py
"""

import base64
import streamlit as st
import streamlit.components.v1 as components

from build_vessels import generate_glb_bytes


@st.cache_data(show_spinner=False)
def cached_glb_bytes(vessel_type: str, **params) -> bytes:
    return generate_glb_bytes(vessel_type, **params)


def render_threejs_glb(glb_bytes: bytes, height: int = 560) -> None:
    b64 = base64.b64encode(glb_bytes).decode("ascii")
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <style>
        html, body, #c {{ margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: #eef2f6; }}
      </style>
      <script type="importmap">
        {{
          "imports": {{
            "three": "https://unpkg.com/three@0.170.0/build/three.module.js",
            "three/addons/": "https://unpkg.com/three@0.170.0/examples/jsm/"
          }}
        }}
      </script>
    </head>
    <body>
      <div id="c"></div>
      <script type="module">
        import * as THREE from 'three';
        import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
        import {{ GLTFLoader }} from 'three/addons/loaders/GLTFLoader.js';

        const container = document.getElementById('c');
        const scene = new THREE.Scene();
        scene.background = new THREE.Color(0xeef2f6);
        scene.add(new THREE.GridHelper(24, 24, 0x94a3b8, 0xcbd5e1));

        const camera = new THREE.PerspectiveCamera(38, container.clientWidth / container.clientHeight, 0.1, 200);
        const renderer = new THREE.WebGLRenderer({{ antialias: true }});
        renderer.setSize(container.clientWidth, container.clientHeight);
        renderer.setPixelRatio(window.devicePixelRatio);
        renderer.toneMapping = THREE.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.05;
        container.appendChild(renderer.domElement);

        scene.add(new THREE.HemisphereLight(0xffffff, 0x94a3b8, 1.1));
        const sun = new THREE.DirectionalLight(0xffffff, 1.6);
        sun.position.set(14, 22, 16);
        scene.add(sun);

        const controls = new OrbitControls(camera, renderer.domElement);
        controls.enableDamping = true;

        // Decode base64 GLB bytes directly in memory
        const bin = Uint8Array.from(atob("{b64}"), c => c.charCodeAt(0));
        const loader = new GLTFLoader();
        loader.parse(bin.buffer, '', (gltf) => {{
          const root = gltf.scene;
          scene.add(root);
          const box = new THREE.Box3().setFromObject(root);
          const center = box.getCenter(new THREE.Vector3());
          const size = box.getSize(new THREE.Vector3());
          const maxDim = Math.max(size.x, size.y, size.z);
          camera.position.set(center.x + maxDim * 1.15, center.y + maxDim * 0.65, center.z + maxDim * 1.25);
          controls.target.copy(center);
          controls.update();
        }});

        window.addEventListener('resize', () => {{
          camera.aspect = container.clientWidth / container.clientHeight;
          camera.updateProjectionMatrix();
          renderer.setSize(container.clientWidth, container.clientHeight);
        }});

        (function animate() {{
          requestAnimationFrame(animate);
          controls.update();
          renderer.render(scene, camera);
        }})();
      </script>
    </body>
    </html>
    """
    components.html(html, height=height)


st.set_page_config(page_title="Oilfield Vessels 3D Configurator", layout="wide")
st.title("Oilfield Facility Vessels — Live Parametric Three.js Viewer")

with st.sidebar:
    vessel = st.selectbox(
        "Vessel Type",
        [
            "water_oil_tanks",
            "gun_barrel",
            "tester_vessel",
            "two_phase_separator",
            "three_phase_heater_treater",
        ],
    )
    params = {}
    if vessel == "water_oil_tanks":
        preset = st.radio("Tank Height Preset", ["16 ft", "20 ft", "25 ft", "Custom"], horizontal=True)
        default_h = {"16 ft": 16.0, "20 ft": 20.0, "25 ft": 25.0}.get(preset, 16.0)
        params["oil_height_ft"] = st.slider("Oil Tank Height (ft)", 10.0, 32.0, default_h, 0.5)
        params["water_height_ft"] = st.slider("Water Tank Height (ft)", 10.0, 32.0, default_h, 0.5)
        params["tank_diameter_ft"] = st.slider("Tank Diameter (ft)", 8.0, 18.0, 12.0, 0.5)
        params["include_berm"] = st.checkbox("Containment Berm", True)
        params["include_catwalk"] = st.checkbox("Catwalk", True)
        params["include_stairway"] = st.checkbox("Stairway", True)
        params["include_equalizer"] = st.checkbox("Gas Equalizer", True)
    elif vessel == "gun_barrel":
        params["tank_height_ft"] = st.slider("Shell Height (ft)", 10.0, 32.0, 16.0, 0.5)
        params["tank_diameter_ft"] = st.slider("Diameter (ft)", 8.0, 18.0, 12.0, 0.5)
        params["water_leg_crest_pct"] = st.slider("U-Tube Crest (%)", 55.0, 92.0, 86.0, 1.0)
        params["num_pipelets"] = st.slider("Skim Oil Pipelets", 2, 12, 6, 1)
    elif vessel == "tester_vessel":
        params["shell_length_ft"] = st.slider("Shell Length (ft)", 7.0, 20.0, 10.2, 0.5)
        params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.5, 6.0, 3.8, 0.2)
    elif vessel == "two_phase_separator":
        params["shell_height_ft"] = st.slider("Shell Height (ft)", 7.0, 22.0, 10.6, 0.5)
        params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 2.8, 7.5, 4.5, 0.2)
    elif vessel == "three_phase_heater_treater":
        params["shell_length_ft"] = st.slider("Shell Length (ft)", 12.0, 32.0, 16.6, 0.5)
        params["vessel_diameter_ft"] = st.slider("Diameter (ft)", 4.5, 10.0, 6.3, 0.2)
        params["stack_height_ft"] = st.slider("Flue Stack Top (ft)", 12.0, 28.0, 17.5, 0.5)

glb = cached_glb_bytes(vessel, **params)
st.download_button(
    label=f"Download {vessel}.glb ({len(glb) / 1024:.0f} KB)",
    data=glb,
    file_name=f"{vessel}.glb",
    mime="model/gltf-binary",
)
render_threejs_glb(glb, height=600)
