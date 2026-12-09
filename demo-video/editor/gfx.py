"""Render the v2 overlay graphics as tight transparent PNGs (Playwright + Chrome)."""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
OUT = Path(__file__).parent / "g"; OUT.mkdir(exist_ok=True)
FONTS = "@import url('https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,100..900&family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600;700&display=swap');"
C = {"amber": "#f2a93b", "red": "#ff5a4a", "green": "#4cc38a", "cyan": "#2bb8ff", "white": "#e9eef2"}
CSS = FONTS + """
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:transparent;font-family:Inter,'Segoe UI',sans-serif;color:#e9eef2}
body{padding:0;display:inline-block}
.mono{font-family:'JetBrains Mono',Consolas,monospace}
.disp{font-family:Archivo,'Arial Black',sans-serif;font-stretch:112%}
#c{display:inline-block;padding:40px}
.cap{background:rgba(7,9,12,.9);border:1px solid rgba(255,255,255,.14);border-left:8px solid var(--c);border-radius:14px;padding:22px 34px 26px 28px;box-shadow:0 24px 60px rgba(0,0,0,.6);max-width:1240px}
.cap .k{font:700 19px 'JetBrains Mono',monospace;letter-spacing:.16em;color:var(--c);text-transform:uppercase}
.cap h1{font:800 56px/1.06 Archivo,sans-serif;font-stretch:110%;letter-spacing:-.015em;margin-top:8px}
.cap p{font:500 28px/1.3 Inter,sans-serif;color:#b9c4cc;margin-top:10px}
.cap b{color:var(--c);font-weight:700}
.tag{background:var(--c);color:#07090c;font:800 24px 'JetBrains Mono',monospace;letter-spacing:.06em;padding:9px 16px;border-radius:9px;box-shadow:0 10px 30px rgba(0,0,0,.55);white-space:nowrap;text-transform:uppercase}
.stamp{background:rgba(7,9,12,.93);border:4px solid var(--c);border-radius:22px;padding:22px 44px 26px;text-align:center;box-shadow:0 0 0 8px rgba(0,0,0,.35),0 0 60px color-mix(in srgb,var(--c) 45%,transparent)}
.stamp .n{font:900 150px/.95 Archivo,sans-serif;font-stretch:115%;letter-spacing:-.03em;color:var(--c)}
.stamp .l{font:800 30px 'JetBrains Mono',monospace;letter-spacing:.14em;color:#e9eef2;margin-top:6px}
.stamp .s{font:500 26px Inter,sans-serif;color:#b9c4cc;margin-top:8px}
.speed{background:rgba(7,9,12,.88);border:1px solid rgba(255,255,255,.22);border-radius:10px;padding:8px 14px;font:700 22px 'JetBrains Mono',monospace;letter-spacing:.06em;color:#e9eef2}
.speed i{font-style:normal;color:#f2a93b}
.pane{text-align:left}
.pane .k{font:700 20px 'JetBrains Mono',monospace;letter-spacing:.2em;color:var(--c)}
.pane h1{font:900 92px/1 Archivo,sans-serif;font-stretch:115%;letter-spacing:-.02em;text-shadow:0 6px 30px rgba(0,0,0,.9)}
.pane p{font:600 28px Inter,sans-serif;color:#d5dde3;margin-top:8px;text-shadow:0 4px 18px rgba(0,0,0,.9)}
.pill{background:rgba(7,9,12,.85);border:1px solid rgba(242,169,59,.6);border-radius:999px;padding:8px 18px;font:600 16px 'JetBrains Mono',monospace;letter-spacing:.06em;color:#d9e1e7;white-space:nowrap}
.pill b{color:#f2a93b}
"""
def page(body, w=1920, h=1080, full=False):
    size = f"html,body{{width:{w}px;height:{h}px;overflow:hidden;padding:0}}" if full else ""
    return f"<html><head><style>{CSS}{size}</style></head><body><div id='c'>{body}</div></body></html>"

STEPS = ["The problem", "The ask", "Read docs", "Design", "Write code", "Test", "Fix", "Run live", "Verified"]
def rail(active):
    items = []
    for i, s in enumerate(STEPS):
        if i < active: st = "color:#e9eef2;border-color:rgba(255,255,255,.35)"; dot = "<span style='color:#4cc38a'>✓</span>"
        elif i == active: st = "color:#07090c;background:#f2a93b;border-color:#f2a93b"; dot = f"{i+1}"
        else: st = "color:#6d7a85;border-color:rgba(255,255,255,.12)"; dot = f"{i+1}"
        items.append(f"<div style='display:flex;align-items:center;gap:9px;padding:8px 15px;border:1.5px solid;border-radius:999px;font:700 19px Inter,sans-serif;{st}'><span class='mono' style='font-size:16px;opacity:.9'>{dot}</span>{s}</div>")
        if i < len(STEPS) - 1: items.append("<div style='flex:1;height:2px;min-width:14px;background:rgba(255,255,255,.16)'></div>")
    return page("<div style='position:absolute;left:0;top:0;width:1920px;height:120px;background:linear-gradient(180deg,rgba(5,7,10,.96) 0%,rgba(5,7,10,.88) 55%,rgba(5,7,10,0) 100%)'></div>"
                f"<div style='position:absolute;left:36px;right:36px;top:16px;display:flex;align-items:center'>{''.join(items)}</div>", full=True)
def cap(kicker, head, sub="", tone="amber"):
    s = f"<p>{sub}</p>" if sub else ""
    return page(f"<div class='cap' style='--c:{C[tone]}'><div class='k'>{kicker}</div><h1>{head}</h1>{s}</div>")
def tag(t, tone="amber"): return page(f"<div class='tag' style='--c:{C[tone]}'>{t}</div>")
def stamp(n, l, s, tone): return page(f"<div class='stamp' style='--c:{C[tone]}'><div class='n'>{n}</div><div class='l'>{l}</div><div class='s'>{s}</div></div>")
def speed(x): return page(f"<div class='speed'>{'<i>▶▶</i> ' + format(x, 'g') + '× SPEED' if x > 1.05 else '<i>▶</i> REAL TIME'}</div>")
def pane(k, h, p, tone): return page(f"<div class='pane' style='--c:{C[tone]}'><div class='k'>{k}</div><h1>{h}</h1><p>{p}</p></div>")

GRID = "<div style='position:absolute;inset:0;background:radial-gradient(ellipse at 50% 42%,#111821 0%,#07090c 72%)'></div><div style='position:absolute;inset:0;background-image:linear-gradient(rgba(255,255,255,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.035) 1px,transparent 1px);background-size:120px 120px'></div>"
OUTRO = page(GRID + """
<div style="position:absolute;left:0;right:0;top:250px;text-align:center">
  <div class="mono" style="color:#4cc38a;letter-spacing:.3em;font-size:20px;font-weight:700">HIDDEN VERIFIER · 7 OF 7 CHECKS</div>
  <div class="disp" style="font-size:210px;line-height:.92;font-weight:900;font-stretch:118%;letter-spacing:-.04em;color:#4cc38a;margin-top:14px">PASS 1.00</div>
  <div style="display:flex;justify-content:center;gap:96px;margin-top:56px">
   <div><div class="disp" style="font-size:80px;font-weight:800">1</div><div class="mono" style="color:#8a98a3;letter-spacing:.14em;font-size:16px">NEW TOOL BUILT</div></div>
   <div><div class="disp" style="font-size:80px;font-weight:800">2</div><div class="mono" style="color:#8a98a3;letter-spacing:.14em;font-size:16px">BUGS FIXED</div></div>
   <div><div class="disp" style="font-size:80px;font-weight:800">3:52</div><div class="mono" style="color:#8a98a3;letter-spacing:.14em;font-size:16px">MINUTES, REAL TIME</div></div>
   <div><div class="disp" style="font-size:80px;font-weight:800">4B</div><div class="mono" style="color:#8a98a3;letter-spacing:.14em;font-size:16px">MODEL, ON A LAPTOP</div></div>
   <div><div class="disp" style="font-size:80px;font-weight:800;color:#f2a93b">$0</div><div class="mono" style="color:#8a98a3;letter-spacing:.14em;font-size:16px">API SPEND</div></div>
  </div>
  <div class="disp" style="font-size:44px;font-weight:800;margin-top:70px;letter-spacing:-.01em">FORGE <span style="color:#f2a93b">·</span> small models that build their own tools</div>
  <div class="mono" style="color:#7b8994;margin-top:26px;font-size:15px;letter-spacing:.1em;line-height:1.7">DIRECTED DEMO RUN: THE HARNESS GIVES DIRECTIONS (DEMO PLAYBOOK), THE MODEL WRITES THE TOOL CODE.<br>UNSCRIPTED RUNS OF THE SAME OBJECTIVE ARE REPORTED SEPARATELY. AIP-2 · PLAKSHA UNIVERSITY</div>
</div>""", full=True)

ITEMS = {
  "hook1": page("<div class='disp' style='font-size:118px;font-weight:900;letter-spacing:-.02em;text-shadow:0 8px 40px rgba(0,0,0,.9)'>A machine just <span style=\"color:#ff5a4a\">broke.</span></div>"),
  "hook2": page("<div style='font:700 56px/1.2 Inter,sans-serif;text-align:center;text-shadow:0 6px 30px rgba(0,0,0,.95)'>Can a <span style='color:#f2a93b'>small AI on a laptop</span> get production moving again<br>by <span style='color:#f2a93b'>building its own tool?</span></div>"),
  "title": page("<div style='text-align:center'><div class='mono' style='color:#f2a93b;letter-spacing:.3em;font-size:22px;font-weight:700'>AIP-2 · PLAKSHA UNIVERSITY</div><div class='disp' style='font-size:280px;line-height:.9;font-weight:900;font-stretch:125%;letter-spacing:-.045em;color:transparent;-webkit-text-stroke:4px #e9eef2;margin-top:16px'>FORGE</div><div class='mono' style='color:#b4c0c9;margin-top:22px;font-size:22px;letter-spacing:.16em'>QWEN3.5 4B · ONE LAPTOP GPU · ZERO API SPEND</div></div>"),
  "pane_agent": pane("LEFT", "THE AI AGENT", "Mission Control: every decision it makes", "amber"),
  "pane_plant": pane("RIGHT", "THE FACTORY", "A live digital twin of an electronics plant", "cyan"),
  "pill": page("<div class='pill'>DIRECTED DEMO RUN · <b>harness gives directions, the 4B model writes the code</b></div>"),
  "outro": OUTRO,
  # stamps
  "st_8": stamp("8 / 10", "TESTS PASSED", "Not good enough. Back to fixing.", "red"),
  "st_4": stamp("4 / 10", "TESTS PASSED", "A different bug this time.", "red"),
  "st_10": stamp("10 / 10", "TESTS PASSED", "Tests were locked, so this pass is real.", "green"),
  "st_pass": stamp("PASS", "SCORE 1.00", "7 of 7 hidden checks", "green"),
  # tags
  "t_m2": tag("M2 overheated · offline", "red"),
  "t_out": tag("Output cut in half", "red"),
  "t_ask": tag("Our request", "amber"),
  "t_docs": tag("4 helper agents read the docs", "cyan"),
  "t_spec": tag("A brand-new tool", "amber"),
  "t_build": tag("Each piece checked", "green"),
  "t_fail": tag("Failed test", "red"),
  "t_live": tag("One call on the real plant", "green"),
  "t_route": tag("Rerouted via crossovers", "cyan"),
  "t_rec": tag("Recovered", "green"),
  "t_m2off": tag("M2 still off", "red"),
}
CAPS = json.load(open(Path(__file__).parent / "caps.json", encoding="utf-8"))
for k, v in CAPS.items(): ITEMS[k] = cap(*v)
for i in range(len(STEPS)): ITEMS[f"rail_{i}"] = rail(i)
for s in json.load(open(Path(__file__).parent / "speeds.json")): ITEMS[f"sp_{s:g}"] = speed(s)

async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(channel="chrome", headless=True)
        pg = await b.new_page(viewport={"width": 1920, "height": 1080})
        for name, html in ITEMS.items():
            await pg.set_content(html, wait_until="networkidle")
            await pg.evaluate("document.fonts.ready.then(()=>1)"); await pg.wait_for_timeout(120)
            full = "width:1920px;height:1080px" in html
            if full: await pg.screenshot(path=str(OUT / f"{name}.png"), omit_background=name != "outro")
            else: await pg.locator("#c").screenshot(path=str(OUT / f"{name}.png"), omit_background=True)
        await b.close()
    print("rendered", len(ITEMS))
if __name__ == "__main__":
    asyncio.run(main())
