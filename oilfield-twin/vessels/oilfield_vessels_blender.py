"""Parametric Oilfield Vessels — Blender 3.6 / 4.x Add-on & Scripting Panel.

How to use (two options):
  Option A (Install as Add-on):
    Keep this file next to `build_vessels.py` and `mesh_lib.py` in a folder,
    zip the folder, then in Blender: Edit -> Preferences -> Add-ons -> Install...
    and enable "Oilfield Facility Vessels (Parametric)".

  Option B (Run directly in Scripting tab):
    Open this file in Blender's Scripting workspace and click Run Script.
    (Keep `build_vessels.py` and `mesh_lib.py` in the same folder.)

Open the 3D Viewport sidebar with the `N` key -> click the `Oilfield` tab.
Uses Blender's built-in `numpy` and official glTF 2.0 importer/exporter —
no external pip packages required.
"""

bl_info = {
    "name": "Oilfield Facility Vessels (Parametric)",
    "author": "Oilfield Vessels Kit",
    "version": (1, 0, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar (N) > Oilfield",
    "description": "Generate parametric gun barrels, water/oil tanks (16/20/25 ft), tester vessels, 2-phase separators, and 3-phase heater treaters, and export to .glb.",
    "category": "Add Mesh",
}

import sys
import tempfile
from pathlib import Path

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)

# Ensure sibling modules (`build_vessels.py`, `mesh_lib.py`) are importable
_SCRIPT_DIR = str(Path(__file__).resolve().parent) if "__file__" in globals() else ""
if _SCRIPT_DIR and _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)


COLLECTION_NAME = "Oilfield_Vessel_Generated"


def _load_builder_module():
    """Import build_vessels dynamically with reload so edits reflect live."""
    import importlib
    if _SCRIPT_DIR and _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import build_vessels  # type: ignore
    return importlib.reload(build_vessels)


def _get_params_from_props(props) -> tuple[str, dict]:
    vt = props.vessel_type
    if vt == "gun_barrel":
        return vt, {
            "tank_height_ft": props.gb_height_ft,
            "tank_diameter_ft": props.gb_diameter_ft,
            "water_leg_crest_pct": props.gb_crest_pct,
            "num_pipelets": props.gb_pipelets,
            "include_ladder": props.include_ladder,
            "include_pad": props.include_pad,
        }
    if vt == "water_oil_tanks":
        return vt, {
            "oil_height_ft": props.tank_oil_height_ft,
            "water_height_ft": props.tank_water_height_ft,
            "tank_diameter_ft": props.tank_diameter_ft,
            "include_berm": props.include_berm,
            "include_catwalk": props.include_catwalk,
            "include_stairway": props.include_stairway,
            "include_equalizer": props.include_equalizer,
        }
    if vt == "tester_vessel":
        return vt, {
            "shell_length_ft": props.tester_length_ft,
            "vessel_diameter_ft": props.tester_diameter_ft,
            "include_orifice_run": props.include_orifice_run,
            "include_rtu": props.include_rtu,
        }
    if vt == "two_phase_separator":
        return vt, {
            "shell_height_ft": props.sep2_height_ft,
            "vessel_diameter_ft": props.sep2_diameter_ft,
            "include_ladder": props.include_ladder,
        }
    if vt == "three_phase_heater_treater":
        return vt, {
            "shell_length_ft": props.ht_length_ft,
            "vessel_diameter_ft": props.ht_diameter_ft,
            "stack_height_ft": props.ht_stack_height_ft,
            "include_platform": props.include_platform,
        }
    return vt, {}


def _clear_collection(name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name)
    if col is not None:
        for obj in list(col.objects):
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data and data.users == 0 and hasattr(data, "name"):
                if isinstance(data, bpy.types.Mesh):
                    bpy.data.meshes.remove(data)
    else:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


class OilfieldVesselProps(bpy.types.PropertyGroup):
    vessel_type: EnumProperty(
        name="Vessel Type",
        items=[
            ("water_oil_tanks", "Water / Oil Tanks", "Paired API oil stock & produced water tank battery"),
            ("gun_barrel", "Gun Barrel (Wash Tank)", "Wash tank with U-tube water leg & upper skim-oil pipelets"),
            ("tester_vessel", "Tester Vessel", "Skid-mounted 3-phase well test separator with metering"),
            ("two_phase_separator", "2-Phase Separator", "Vertical gas/liquid separator on skirt & skid"),
            ("three_phase_heater_treater", "3-Phase Heater Treater", "Horizontal insulated heater treater with burner & stack"),
        ],
        default="water_oil_tanks",
    )

    replace_existing: BoolProperty(
        name="Replace Previous Vessel",
        description="Remove the previously generated vessel collection before building",
        default=True,
    )

    # Water / Oil Tanks
    tank_oil_height_ft: FloatProperty(name="Oil Tank Height (ft)", default=16.0, min=10.0, max=32.0, step=10)
    tank_water_height_ft: FloatProperty(name="Water Tank Height (ft)", default=16.0, min=10.0, max=32.0, step=10)
    tank_diameter_ft: FloatProperty(name="Tank Diameter (ft)", default=12.0, min=8.0, max=18.0, step=10)
    include_berm: BoolProperty(name="Containment Berm", default=True)
    include_catwalk: BoolProperty(name="Roof Catwalk", default=True)
    include_stairway: BoolProperty(name="Access Stairway", default=True)
    include_equalizer: BoolProperty(name="Gas Equalizer", default=True)

    # Gun Barrel
    gb_height_ft: FloatProperty(name="Shell Height (ft)", default=16.0, min=10.0, max=32.0, step=10)
    gb_diameter_ft: FloatProperty(name="Diameter (ft)", default=12.0, min=8.0, max=18.0, step=10)
    gb_crest_pct: FloatProperty(name="U-Tube Crest (%)", default=86.0, min=55.0, max=92.0, step=50)
    gb_pipelets: IntProperty(name="Skim Pipelets", default=6, min=2, max=12)
    include_pad: BoolProperty(name="Concrete Pad", default=True)

    # Tester Vessel
    tester_length_ft: FloatProperty(name="Shell Length (ft)", default=10.2, min=7.0, max=20.0, step=10)
    tester_diameter_ft: FloatProperty(name="Diameter (ft)", default=3.8, min=2.5, max=6.0, step=10)
    include_orifice_run: BoolProperty(name="Gas Orifice Run", default=True)
    include_rtu: BoolProperty(name="RTU Flow Computer", default=True)

    # 2-Phase Separator
    sep2_height_ft: FloatProperty(name="Shell Height (ft)", default=10.6, min=7.0, max=22.0, step=10)
    sep2_diameter_ft: FloatProperty(name="Diameter (ft)", default=4.5, min=2.8, max=7.5, step=10)

    # 3-Phase Heater Treater
    ht_length_ft: FloatProperty(name="Shell Length (ft)", default=16.6, min=12.0, max=32.0, step=10)
    ht_diameter_ft: FloatProperty(name="Diameter (ft)", default=6.3, min=4.5, max=10.0, step=10)
    ht_stack_height_ft: FloatProperty(name="Flue Stack Top (ft)", default=17.5, min=12.0, max=28.0, step=10)
    include_platform: BoolProperty(name="Rear Platform & Ladder", default=True)

    # Shared
    include_ladder: BoolProperty(name="Safety Ladder", default=True)
    export_path: StringProperty(
        name="Export .glb",
        description="Output path for exporting the generated vessel to .glb",
        subtype="FILE_PATH",
        default="//custom_oilfield_vessel.glb",
    )


class OILFIELD_OT_set_tank_preset(bpy.types.Operator):
    bl_idname = "oilfield.set_tank_preset"
    bl_label = "Set Tank Height Preset"
    height_ft: FloatProperty()

    def execute(self, context):
        p = context.scene.oilfield_vessel_props
        if p.vessel_type == "water_oil_tanks":
            p.tank_oil_height_ft = self.height_ft
            p.tank_water_height_ft = self.height_ft
        elif p.vessel_type == "gun_barrel":
            p.gb_height_ft = self.height_ft
        return {"FINISHED"}


class OILFIELD_OT_generate_vessel(bpy.types.Operator):
    bl_idname = "oilfield.generate_vessel"
    bl_label = "Generate / Update Vessel"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.oilfield_vessel_props
        try:
            bv = _load_builder_module()
        except Exception as exc:
            self.report({"ERROR"}, f"Could not load build_vessels.py / mesh_lib.py: {exc}")
            return {"CANCELLED"}

        vt, params = _get_params_from_props(props)
        sb = bv.build_vessel(vt, **params)

        with tempfile.NamedTemporaryFile(suffix=".glb", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            sb.export_glb(tmp_path)
            if props.replace_existing:
                target_col = _clear_collection(COLLECTION_NAME)
            else:
                target_col = bpy.data.collections.get(f"{COLLECTION_NAME}_{vt}")
                if target_col is None:
                    target_col = bpy.data.collections.new(f"{COLLECTION_NAME}_{vt}")
                    context.scene.collection.children.link(target_col)

            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(tmp_path))
            imported = [o for o in bpy.data.objects if o not in before]
            for obj in imported:
                for col in list(obj.users_collection):
                    col.objects.unlink(obj)
                target_col.objects.link(obj)
        finally:
            tmp_path.unlink(missing_ok=True)

        st = sb.stats()
        self.report({"INFO"}, f"Built {vt} ({st['triangles']:,} tris, {st['nodes']} nodes)")
        return {"FINISHED"}


class OILFIELD_OT_export_glb(bpy.types.Operator):
    bl_idname = "oilfield.export_glb"
    bl_label = "Export Vessel to .glb"

    def execute(self, context):
        props = context.scene.oilfield_vessel_props
        try:
            bv = _load_builder_module()
        except Exception as exc:
            self.report({"ERROR"}, f"Could not load build_vessels.py / mesh_lib.py: {exc}")
            return {"CANCELLED"}

        vt, params = _get_params_from_props(props)
        out_path = Path(bpy.path.abspath(props.export_path))
        if out_path.suffix.lower() != ".glb":
            out_path = out_path.with_suffix(".glb")
        sb = bv.build_vessel(vt, **params)
        sb.export_glb(out_path)
        self.report({"INFO"}, f"Exported {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
        return {"FINISHED"}


class OILFIELD_PT_panel(bpy.types.Panel):
    bl_label = "Oilfield Vessels"
    bl_idname = "OILFIELD_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Oilfield"

    def draw(self, context):
        layout = self.layout
        p = context.scene.oilfield_vessel_props

        layout.prop(p, "vessel_type", text="")
        layout.separator()

        if p.vessel_type in ("water_oil_tanks", "gun_barrel"):
            row = layout.row(align=True)
            row.label(text="Presets:")
            for ft_val in (16.0, 20.0, 25.0):
                op = row.operator("oilfield.set_tank_preset", text=f"{int(ft_val)} ft")
                op.height_ft = ft_val

        box = layout.box()
        if p.vessel_type == "water_oil_tanks":
            box.prop(p, "tank_oil_height_ft")
            box.prop(p, "tank_water_height_ft")
            box.prop(p, "tank_diameter_ft")
            box.prop(p, "include_berm")
            box.prop(p, "include_catwalk")
            box.prop(p, "include_stairway")
            box.prop(p, "include_equalizer")
        elif p.vessel_type == "gun_barrel":
            box.prop(p, "gb_height_ft")
            box.prop(p, "gb_diameter_ft")
            box.prop(p, "gb_crest_pct")
            box.prop(p, "gb_pipelets")
            box.prop(p, "include_ladder")
            box.prop(p, "include_pad")
        elif p.vessel_type == "tester_vessel":
            box.prop(p, "tester_length_ft")
            box.prop(p, "tester_diameter_ft")
            box.prop(p, "include_orifice_run")
            box.prop(p, "include_rtu")
        elif p.vessel_type == "two_phase_separator":
            box.prop(p, "sep2_height_ft")
            box.prop(p, "sep2_diameter_ft")
            box.prop(p, "include_ladder")
        elif p.vessel_type == "three_phase_heater_treater":
            box.prop(p, "ht_length_ft")
            box.prop(p, "ht_diameter_ft")
            box.prop(p, "ht_stack_height_ft")
            box.prop(p, "include_platform")

        layout.prop(p, "replace_existing")
        row = layout.row()
        row.scale_y = 1.4
        row.operator("oilfield.generate_vessel", icon="MESH_CYLINDER")

        layout.separator()
        layout.prop(p, "export_path")
        layout.operator("oilfield.export_glb", icon="EXPORT")


_CLASSES = (
    OilfieldVesselProps,
    OILFIELD_OT_set_tank_preset,
    OILFIELD_OT_generate_vessel,
    OILFIELD_OT_export_glb,
    OILFIELD_PT_panel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.oilfield_vessel_props = bpy.props.PointerProperty(type=OilfieldVesselProps)


def unregister():
    if hasattr(bpy.types.Scene, "oilfield_vessel_props"):
        del bpy.types.Scene.oilfield_vessel_props
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
