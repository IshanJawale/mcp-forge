"""Export the FactorySim line for the website (three.js), run in background Blender:

  blender -b factorysim_line.blend --python fs_export_web.py -- OUT_DIR

Writes OUT_DIR/factorysim-line.glb (meshes, PBR materials, object animation as one clip) and
OUT_DIR/factorysim-fx.json: what glTF cannot carry and the viewer replays itself (material emission/colour/alpha
keys, belt texture scroll, fault-light energy, procedural floor and belt looks, camera shots).
The .blend itself is not saved.
"""
import json
import sys
from pathlib import Path

import bpy

out = Path(sys.argv[sys.argv.index("--") + 1])
out.mkdir(parents=True, exist_ok=True)
sc = bpy.context.scene


def fcurves(action):
    """F-curves of an action, for both the layered (Blender 4.4+) and the legacy API."""
    if hasattr(action, "layers") and action.layers:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves
    elif hasattr(action, "fcurves"):
        yield from action.fcurves


def keys(fc):
    pts = [(round(k.co[0], 2), round(k.co[1], 4)) for k in fc.keyframe_points]
    out_pts = []
    for p in pts:  # drop runs of identical values in the middle of a hold
        if len(out_pts) >= 2 and out_pts[-1][1] == p[1] and out_pts[-2][1] == p[1]:
            out_pts[-1] = p
        else:
            out_pts.append(p)
    return out_pts


SOCKET = {"Emission Strength": "emissiveIntensity", "Emission Color": "emissive", "Base Color": "color", "Alpha": "opacity"}

# ------------------------------------------------------------ material timelines
materials = {}
belts = {}
for m in bpy.data.materials:
    nt = m.node_tree
    ad = nt.animation_data if nt else None
    if not (ad and ad.action):
        continue
    for fc in fcurves(ad.action):
        path = fc.data_path  # nodes["Principled BSDF"].inputs[27].default_value
        try:
            sock = nt.path_resolve(path.rsplit(".", 1)[0])
        except ValueError:
            continue
        node = sock.node
        if node.type == "MAPPING":
            belts.setdefault(m.name, {})[str(fc.array_index)] = keys(fc)
            continue
        prop = SOCKET.get(sock.name)
        if not prop:
            continue
        entry = materials.setdefault(m.name, {})
        if "static" not in entry:  # values the glTF may have zeroed (e.g. emission at strength 0)
            b = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if b:
                entry["static"] = {"emissive": list(b.inputs["Emission Color"].default_value)[:3],
                                   "color": list(b.inputs["Base Color"].default_value)[:3]}
        if prop in ("emissive", "color"):
            if fc.array_index > 2:
                continue
            entry.setdefault(prop, [None, None, None])[fc.array_index] = keys(fc)
        else:
            entry[prop] = keys(fc)

# ------------------------------------------------------------ fault lights (glTF cannot carry area lights or animated energy)
lights = []
for o in bpy.data.objects:
    if o.type != "LIGHT" or not (o.data.animation_data and o.data.animation_data.action):
        continue
    energy = next((keys(fc) for fc in fcurves(o.data.animation_data.action) if fc.data_path == "energy"), [])
    d = o.matrix_world.to_quaternion() @ __import__("mathutils").Vector((0, 0, -1))
    lights.append({"name": o.name, "type": o.data.type, "color": list(o.data.color), "position": list(o.matrix_world.translation),
                   "direction": list(d), "energy": energy,
                   "angle": getattr(o.data, "spot_size", None)})

# ------------------------------------------------------------ camera shots (timeline markers)
shots = []
for mk in sorted(sc.timeline_markers, key=lambda m: m.frame):
    cam = mk.camera
    if not cam:
        continue
    sc.frame_set(mk.frame)
    tgt = next((c.target for c in cam.constraints if c.type == "TRACK_TO"), None)
    shots.append({"name": mk.name, "frame": mk.frame, "position": list(cam.matrix_world.translation),
                  "target": list(tgt.matrix_world.translation) if tgt else None, "lens": cam.data.lens})
sc.frame_set(1)

# belt axes/directions so the viewer can lay a scrolling stripe texture on each belt top
belt_meta = {}
for o in bpy.data.objects:
    if o.name.startswith("SM_Belt_") and o.name.endswith("_Top"):
        belt_meta[o.name] = {"material": o.data.materials[0].name, "axis": o["axis"]}

# ------------------------------------------------------------ text to mesh (glTF has no text), in place so animation stays
fonts = [o for o in bpy.data.objects if o.type in ("FONT", "CURVE")]
if fonts:
    with bpy.context.temp_override(selected_objects=fonts, selected_editable_objects=fonts, active_object=fonts[0], object=fonts[0]):
        bpy.ops.object.convert(target="MESH")

# cameras, lights and empties stay out of the file: the viewer has its own
for o in list(bpy.data.objects):
    if o.type in ("CAMERA", "LIGHT"):
        bpy.data.objects.remove(o, do_unlink=True)

glb = out / "factorysim-line.glb"
kw = dict(filepath=str(glb), export_format="GLB", export_apply=True, export_yup=True, export_animations=True,
          export_cameras=False, export_lights=False, export_extras=True)
for k, v in (("export_animation_mode", "SCENE"), ("export_force_sampling", False), ("export_optimize_animation_size", True),
             ("export_frame_range", True), ("export_image_format", "AUTO")):
    kw[k] = v
try:
    bpy.ops.export_scene.gltf(**kw)
except TypeError as e:
    print("retrying without optional args:", e)
    for k in ("export_animation_mode", "export_force_sampling", "export_optimize_animation_size", "export_frame_range", "export_image_format"):
        kw.pop(k, None)
    bpy.ops.export_scene.gltf(**kw)

sys.path.insert(0, str(Path(__file__).parent))
import fs_layout as L  # noqa: E402

scenario = {"hot": L.F_HOT, "fail": L.F_FAIL, "divert": L.F_DIV}
fx = {"fps": sc.render.fps, "scenario": scenario, "frame_start": sc.frame_start, "frame_end": sc.frame_end,
      "materials": materials, "belts": belts, "belt_objects": belt_meta, "lights": lights, "shots": shots}
(out / "factorysim-fx.json").write_text(json.dumps(fx, separators=(",", ":")), encoding="utf-8")
print("EXPORTED", glb, glb.stat().st_size, "materials", len(materials), "belts", len(belts), "lights", len(lights), "shots", len(shots))
