"""Part 3: batches (travelling totes), belt animation, machine animation, stack lights, J1/J4 pushers.
All timing comes from sim.json (fs_sim.py), so the pile-up is the real queue behaviour."""
import json
import math
from pathlib import Path

import bmesh
import bpy

import fs_common as C
from fs_layout import *  # noqa: F401,F403
from fs_part1 import PALETTE as P, multi_box

SIM = json.loads((Path(__file__).parent / "sim.json").read_text(encoding="utf-8"))
SKU_COLOR = {"PCB-CTRL": (0.05, 0.75, 0.35), "SENSOR-MOD": (0.95, 0.45, 0.05), "PWR-BOARD": (0.1, 0.35, 0.95)}


def clear_animation():
    for o in bpy.data.objects:
        o.animation_data_clear()
    for m in bpy.data.materials:
        if m.node_tree:
            m.node_tree.animation_data_clear()


# ------------------------------------------------------------------ batches
def sku_meshes():
    tote = C.mat("MAT_Tote", (0.32, 0.36, 0.42), rough=0.55)
    lid = C.mat("MAT_ToteLid", (0.78, 0.8, 0.83), rough=0.45)
    out = {}
    for sku, color in SKU_COLOR.items():
        band = C.mat(f"MAT_Batch_{sku}", color, rough=0.4, emit=color, emit_strength=0.35)
        pcb = C.mat(f"MAT_Pcb_{sku}", (0.02, 0.22, 0.1), rough=0.35, metal=0.2)
        bm = bmesh.new()
        spec = [((0, 0, -0.04), (0.9, 0.9, 0.43), 0),     # tote body
                ((0, 0, 0.22), (0.94, 0.94, 0.1), 1),     # lid
                ((0, 0, -0.04), (0.935, 0.935, 0.1), 2),  # SKU band
                ((0.0, 0.0, 0.285), (0.56, 0.38, 0.03), 3)]  # circuit board on the lid
        for (cx, cy, cz), (dx, dy, dz), idx in spec:
            r = bmesh.ops.create_cube(bm, size=1.0)
            for v in r["verts"]:
                v.co.x = v.co.x * dx + cx
                v.co.y = v.co.y * dy + cy
                v.co.z = v.co.z * dz + cz
            for f in {f for v in r["verts"] for f in v.link_faces}:
                f.material_index = idx
        me = bpy.data.meshes.new(f"ME_Batch_{sku}")
        bm.to_mesh(me)
        bm.free()
        for m in (tote, lid, band, pcb):
            me.materials.append(m)
        out[sku] = me
    return out


def build_batches(first=0, last=None):
    C.use_linear()
    meshes = {sku: bpy.data.meshes.get(f"ME_Batch_{sku}") for sku in SKU_COLOR}
    if not all(meshes.values()):
        meshes = sku_meshes()
    scorch = bpy.data.materials.get("MAT_Tote_Scorched") or C.mat("MAT_Tote_Scorched", (0.32, 0.36, 0.42), rough=0.7)
    boxes = SIM["boxes"][first:last]
    nkeys = 0
    for b in boxes:
        name = f"SM_Batch_{b['id']:03d}"
        old = bpy.data.objects.get(name)
        if old:
            bpy.data.objects.remove(old, do_unlink=True)
        obj = bpy.data.objects.new(name, meshes[b["sku"]])
        obj["sku"], obj["line"] = b["sku"], b["line"]
        C.link(obj, "COL_Batches")
        keys = b["keys"]
        f0, x0, y0, _ = keys[0]
        if f0 > 1:
            obj.location = (x0, y0, -10.0)
            obj.keyframe_insert("location", frame=max(1, f0 - 1))
        for f, x, y, z in keys:
            obj.location = (x, y, z)
            obj.keyframe_insert("location", frame=f)
            nkeys += 1
        if b["scorched"]:
            slot = obj.material_slots[0]
            slot.link = "OBJECT"
            slot.material = scorch
            sbsdf = C.bsdf_of(scorch)
            f_hot = SIM["F_HOT"]
            for fr, col in ((1, (0.32, 0.36, 0.42, 1)), (SIM["F_FAIL"] - 20, (0.32, 0.36, 0.42, 1)), (SIM["F_FAIL"] + 40, (0.015, 0.012, 0.01, 1))):
                C.key_socket(sbsdf.inputs["Base Color"], fr, col)
            # glow while it cooks inside the oven
            for fr, st in ((1, 0.0), (SIM["F_FAIL"] - 10, 0.0), (SIM["F_FAIL"] + 20, 2.5), (SIM["F_END"], 0.6)):
                C.key_socket(sbsdf.inputs["Emission Strength"], fr, st)
            sbsdf.inputs["Emission Color"].default_value = (1.0, 0.25, 0.04, 1)
    return nkeys


# ------------------------------------------------------------------ belts
def animate_belts():
    C.use_linear()
    n = 0
    for obj in [o for o in bpy.data.objects if o.name.startswith("SM_Belt_") and o.name.endswith("_Top")]:
        name, axis, d = obj["belt"], obj["axis"], obj["dir"]
        m = obj.data.materials[0]
        mp = m.node_tree.nodes["BeltMapping"]
        sock = mp.inputs["Location"]
        idx = 0 if axis == "x" else 1
        loc = [0.0, 0.0, 0.0]
        total, prev_f, prev_state = 0.0, F_START, None
        for f, state in SIM["belts"][name]:
            if prev_state is not None and prev_state:
                total += V * (f - prev_f)
            loc[idx] = -d * total
            C.key_socket(sock, f, tuple(loc), index=idx)
            prev_f, prev_state = f, state
            n += 1
        if prev_state:
            total += V * (F_END - prev_f)
        loc[idx] = -d * total
        C.key_socket(sock, F_END, tuple(loc), index=idx)
    return n


# ------------------------------------------------------------------ machines
def obj(name):
    return bpy.data.objects[name]


def wave(ob, path, index, base, amp, intervals, period, phase=0.0):
    """Triangular oscillation of ob.<path>[index] around `base` while the machine is busy."""
    half = max(2, period // 2)
    for a, b in intervals:
        def setv(f, v):
            vec = list(getattr(ob, path))
            vec[index] = v
            setattr(ob, path, vec)
            ob.keyframe_insert(path, index=index, frame=max(1, min(F_END, f)))
        setv(a - 1, base)
        t, sign = a, 1
        while t < b:
            setv(t, base + sign * amp * (1 if phase == 0 else 1))
            sign = -sign
            t += half
        setv(b, base)
        setv(b + 1, base)


def lamp_states(mid, occ):
    """(frame, state) with state in running | idle | warn | fault, sampled every 4 frames."""
    out = []
    for f in range(F_START, F_END + 1, 4):
        if mid == "M2" and f >= SIM["F_FAIL"]:
            st = "fault"
        elif mid == "M2" and f >= SIM["F_HOT"]:
            st = "warn"
        elif any(a - 4 <= f <= b + 40 for a, b in occ):
            st = "running"
        else:
            st = "idle"
        if not out or out[-1][1] != st:
            out.append((f, st))
    return out


def animate_machines():
    C.use_linear()
    occ = SIM["occ"]
    for mid in ("M1", "M4"):
        iv = occ[mid]
        wave(obj(f"SM_{mid}_Gantry"), "location", 0, MACHINES[mid][1], 0.9, iv, 10)
        wave(obj(f"SM_{mid}_Carriage"), "location", 1, MACHINES[mid][0], 0.7, iv, 14)
        wave(obj(f"SM_{mid}_Nozzle"), "location", 2, 2.15, 0.28, iv, 6)
    for mid in ("M5",):
        wave(obj(f"SM_{mid}_Piston"), "location", 2, 3.75, -0.32, occ[mid], 10)
    wave(obj("SM_M6_Probe"), "location", 2, 3.6, -0.38, occ["M6"], 12)
    wave(obj("SM_M3_Scanner"), "location", 1, MACHINES["M3"][0], 0.55, occ["M3"], 12)
    ring = bpy.data.materials["MAT_M3_Ring"]
    rb = C.bsdf_of(ring)
    for a, b in occ["M3"]:
        C.hold_step(lambda f, v: C.key_socket(rb.inputs["Emission Strength"], f, v), [(a - 1, 0.0), (a, 6.0), (b, 0.0)])
    qc = bpy.data.materials["MAT_QC1_Curtain"]
    qb = C.bsdf_of(qc)
    for a, b in occ["QC"]:
        C.hold_step(lambda f, v: C.key_socket(qb.inputs["Emission Strength"], f, v), [(a - 1, 0.0), (a, 3.0), (b + 2, 0.0)])
    # M2 reflow oven: fans spin until the trip, then spool down; heat zones glow, gauge climbs
    f_hot, f_fail = SIM["F_HOT"], SIM["F_FAIL"]
    for i in range(3):
        fan = obj(f"SM_M2_Fan{i}")
        fan.rotation_euler = (0, 0, 0)
        fan.keyframe_insert("rotation_euler", index=2, frame=1)
        fan.rotation_euler = (0, 0, math.radians(26) * f_fail)
        fan.keyframe_insert("rotation_euler", index=2, frame=f_fail)
        fan.rotation_euler = (0, 0, math.radians(26) * f_fail + math.radians(240))
        fan.keyframe_insert("rotation_euler", index=2, frame=f_fail + 45)
        fan.keyframe_insert("rotation_euler", index=2, frame=F_END)
    heat = bpy.data.materials["MAT_M2_Heat"]
    hb = C.bsdf_of(heat)
    for fr, col, st in ((1, (1.0, 0.35, 0.05, 1), 0.7), (f_hot, (1.0, 0.3, 0.04, 1), 1.2), (f_fail - 30, (1.0, 0.12, 0.02, 1), 5.0),
                        (f_fail + 30, (1.0, 0.04, 0.01, 1), 9.0), (f_fail + 260, (1.0, 0.04, 0.01, 1), 6.0), (F_END, (0.8, 0.03, 0.01, 1), 3.0)):
        C.key_socket(hb.inputs["Emission Color"], fr, col)
        C.key_socket(hb.inputs["Emission Strength"], fr, st)
        C.key_socket(hb.inputs["Base Color"], fr, col)
    gm = bpy.data.materials["MAT_M2_GaugeBar"]
    gb = C.bsdf_of(gm)
    g = obj("SM_M2_GaugeBar")
    cx = MACHINES["M2"][1]
    left = cx + 1.2 - 0.38
    for fr, frac, col in ((1, 0.3, (0.1, 0.9, 0.2, 1)), (f_hot - 20, 0.45, (0.1, 0.9, 0.2, 1)), (f_hot, 0.55, (1.0, 0.6, 0.05, 1)),
                          (f_fail, 1.0, (1.0, 0.05, 0.03, 1)), (F_END, 1.0, (1.0, 0.05, 0.03, 1))):
        g.scale.x = frac
        g.location.x = left + 0.38 * frac
        g.keyframe_insert("scale", index=0, frame=fr)
        g.keyframe_insert("location", index=0, frame=fr)
        C.key_socket(gb.inputs["Emission Color"], fr, col)
        C.key_socket(gb.inputs["Base Color"], fr, col)
    # stack lights
    for mid in MACHINES:
        mats = {t: C.bsdf_of(bpy.data.materials[f"MAT_{mid}_Lamp{t}"]) for t in "GAR"}
        states = lamp_states(mid, occ[mid])
        level = {"running": (4.0, 0, 0), "idle": (0, 3.0, 0), "warn": (0, 4.0, 0), "fault": (0, 0, 7.0)}
        prev = None
        for f, st in states:
            vals = level[st]
            for tag, v in zip("GAR", vals):
                sock = mats[tag].inputs["Emission Strength"]
                if prev is not None:
                    C.key_socket(sock, max(1, f - 1), level[prev]["GAR".index(tag)])
                C.key_socket(sock, f, v)
            prev = st
        for tag, v in zip("GAR", level[prev]):
            C.key_socket(mats[tag].inputs["Emission Strength"], F_END, v)
    # QC lamp: green when the gate is clear
    qlamp = C.bsdf_of(bpy.data.materials["MAT_QC1_LampG"])
    C.key_socket(qlamp.inputs["Emission Strength"], 1, 4.0)
    # M2 beacon-style blink on its red lamp after the trip
    rlamp = C.bsdf_of(bpy.data.materials["MAT_M2_LampR"]).inputs["Emission Strength"]
    f = f_fail + 4
    on = True
    while f < F_END:
        C.key_socket(rlamp, f, 9.0 if on else 1.0)
        C.key_socket(rlamp, f + 8, 9.0 if on else 1.0)
        on = not on
        f += 9


def build_pushers():
    """J1 / J4 diverter pushers: they extend when a batch is pushed across a crossover."""
    C.use_linear()
    out = {}
    for name, x, y_belt, side in (("J1", XC1, YA, +1), ("J4", XC2, YB, -1)):
        y_rest = y_belt + side * 1.15
        y_out = y_belt + side * 0.42
        arm = C.box(f"SM_{name}_Pusher", (x, y_rest, 1.15), (0.14, 0.14, 0.14), P["steel"], "COL_Conveyors")
        plate = C.box(f"SM_{name}_PusherPlate", (x, y_rest, 1.15), (0.8, 0.12, 0.5), P["accent_orange"], "COL_Conveyors")
        C.adopt(plate, arm)
        rod = C.box(f"SM_{name}_PusherBody", (x, y_belt + side * 1.55, 1.15), (0.3, 0.7, 0.3), P["housing_dark"], "COL_Conveyors")
        # events: frames when a batch leaves the main line sideways at this junction
        events = []
        for b in SIM["boxes"]:
            ks = b["keys"]
            for k0, k1 in zip(ks, ks[1:]):
                if abs(k0[1] - x) < 0.05 and abs(k1[1] - x) < 0.05 and abs(k0[2] - y_belt) < 0.12 and (k1[2] - y_belt) * -side > 0.05:
                    events.append(k0[0])
        events = sorted(set(events))
        events = [e for i, e in enumerate(events) if i == 0 or e - events[i - 1] > 24]
        arm.location = (x, y_rest, 1.15)
        arm.keyframe_insert("location", index=1, frame=1)
        for f in events:
            for fr, y in ((f - 6, y_rest), (f - 1, y_out), (f + 6, y_out), (f + 14, y_rest)):
                arm.location.y = y
                arm.keyframe_insert("location", index=1, frame=max(1, fr))
        out[name] = len(events)
    return out


def run(first=0, last=None, belts=True, machines=True):
    C.use_linear()
    res = {}
    if first == 0:
        clear_animation()
    res["keys"] = build_batches(first, last)
    if first == 0 and belts:
        res["belt_keys"] = animate_belts()
        build_pushers_safe = build_pushers()
        res["pushers"] = build_pushers_safe
    if first == 0 and machines:
        animate_machines()
    return res
