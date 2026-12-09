"""Synthesize each VO line with Kokoro (local ONNX) -> vo/<key>.wav, print durations."""
import json, sys, soundfile as sf
from pathlib import Path
from kokoro_onnx import Kokoro
M = Path(r"D:\Drive E\Ishan\Plaksha\Term 2\AIP 2\tts\kokoro")
HERE = Path(__file__).parent
k = Kokoro(str(M / "kokoro-v1.0.onnx"), str(M / "voices-v1.0.bin"))
voice = sys.argv[1] if len(sys.argv) > 1 else "af_heart"; speed = float(sys.argv[2]) if len(sys.argv) > 2 else 1.05
only = sys.argv[3:]
lines = json.load(open(HERE / "vo_lines.json"))
durs = json.load(open(HERE / "vo_durs.json")) if (HERE / "vo_durs.json").exists() and only else {}
for key, text in lines.items():
    if only and key not in only: continue
    a, sr = k.create(text, voice=voice, speed=speed, lang="en-us")
    sf.write(HERE / "vo" / f"{key}.wav", a, sr); durs[key] = round(len(a) / sr, 2)
    print(f"{key:9s} {durs[key]:5.2f}s")
json.dump(durs, open(HERE / "vo_durs.json", "w"), indent=1)
print("total", round(sum(durs.values()), 1))
