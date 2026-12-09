"""Web render settings, run in background Blender:

  blender -b factorysim_line.blend --python fs_web_render.py -- [--still FRAME] [--start N --end N]

Video: 1280x720 H.264 MP4 at 24 fps (plays in every browser), timeline markers switch the cameras.
--still writes one PNG (timing test / poster frame). Nothing is saved back into the .blend.
"""
import sys
from pathlib import Path

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


sc = bpy.context.scene
r = sc.render
r.resolution_x, r.resolution_y, r.resolution_percentage = 1280, 720, 100
sc.eevee.taa_render_samples = int(arg("--samples", 32))
for attr, val in (("shadow_pool_size", "1024"), ("shadow_resolution_scale", 0.75)):
    try:
        setattr(sc.eevee, attr, val)
    except Exception:  # noqa: BLE001
        pass
out_dir = Path(bpy.path.abspath("//render"))
out_dir.mkdir(exist_ok=True)

still = arg("--still")
if "--encode" in argv:
    # stitch frames/####.png into an H.264 MP4 with the sequencer (no external ffmpeg needed)
    frames = sorted((out_dir / "frames").glob("*.png"))
    enc = bpy.data.scenes.new("Encode")
    enc.render.resolution_x, enc.render.resolution_y, enc.render.resolution_percentage = 1280, 720, 100
    enc.render.fps = sc.render.fps
    ed = enc.sequence_editor_create()
    strips = ed.strips if hasattr(ed, "strips") else ed.sequences
    strip = strips.new_image("frames", str(frames[0]), channel=1, frame_start=1)
    for f in frames[1:]:
        strip.elements.append(f.name)
    enc.frame_start, enc.frame_end = 1, len(frames)
    enc.render.use_sequencer = True
    r = enc.render
    r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    ff = r.ffmpeg
    ff.format, ff.codec, ff.constant_rate_factor, ff.ffmpeg_preset, ff.gopsize, ff.audio_codec = "MPEG4", "H264", "HIGH", "GOOD", 24, "NONE"
    r.use_file_extension = False
    r.filepath = str(out_dir / arg("--name", "factorysim_line_web.mp4"))
    bpy.ops.render.render(animation=True, scene=enc.name)
    print("ENCODED", len(frames), "frames")
elif "--frames" in argv:
    # PNG frames, resumable: frames already on disk are skipped, so a killed run loses nothing
    sc.frame_start = int(arg("--start", sc.frame_start))
    sc.frame_end = int(arg("--end", sc.frame_end))
    r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.compression = 30
    r.use_overwrite = False
    r.use_placeholder = False
    (out_dir / "frames").mkdir(exist_ok=True)
    r.filepath = str(out_dir / "frames" / "f_####")
    bpy.ops.render.render(animation=True)
elif still is not None:
    sc.frame_set(int(still))
    r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.filepath = str(out_dir / f"factorysim_frame_{int(still):04d}.png")
    bpy.ops.render.render(write_still=True)
else:
    sc.frame_start = int(arg("--start", sc.frame_start))
    sc.frame_end = int(arg("--end", sc.frame_end))
    r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    ff = r.ffmpeg
    ff.format = "MPEG4"
    ff.codec = "H264"
    ff.constant_rate_factor = "HIGH"
    ff.ffmpeg_preset = "GOOD"
    ff.gopsize = 24
    ff.audio_codec = "NONE"
    r.use_file_extension = False
    r.filepath = str(out_dir / arg("--name", "factorysim_line_web.mp4"))
    bpy.ops.render.render(animation=True)
print("WEB_RENDER_DONE", r.filepath)
