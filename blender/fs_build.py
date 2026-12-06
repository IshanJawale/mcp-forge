"""Rebuild the whole FactorySim 3D line from scratch inside Blender: exec this module's run_all()."""
import importlib
import sys
from pathlib import Path

HERE = str(Path(__file__).parent)
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def run_all(save_to=None):
    import bpy
    import fs_layout, fs_common, fs_part1
    for m in (fs_layout, fs_common, fs_part1):
        importlib.reload(m)
    fs_part1.run()
    import fs_part2, fs_part3, fs_part4
    for m in (fs_part2, fs_part3):
        importlib.reload(m)
    fs_part2.run()
    out = {"part3": fs_part3.run()}
    importlib.reload(fs_part4)
    out["part4"] = fs_part4.run()
    import fs_look
    importlib.reload(fs_look)
    out["look"] = fs_look.run()
    bpy.context.scene.frame_set(1)
    if save_to:
        bpy.ops.wm.save_as_mainfile(filepath=save_to)
    return out
