"""Film the FactorySim 3D view full-window at high resolution (no cursor), for the demo edit.
usage: film.py recovered|problem OUT.mp4
"""
import asyncio, base64, subprocess, sys, time
import imageio_ffmpeg
from playwright.async_api import async_playwright

FF = imageio_ffmpeg.get_ffmpeg_exe(); W, H, FPS = 1920, 1080, 30
ARGS = ["--enable-gpu-rasterization", "--ignore-gpu-blocklist", "--use-angle=d3d11", "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--hide-scrollbars"]
CSS = """.line-model-stage{position:fixed!important;left:0!important;top:0!important;width:100vw!important;height:100vh!important;
 z-index:99999!important;border-radius:0!important;margin:0!important;max-width:none!important}
 .line-model-hint{display:none!important} nextjs-portal{display:none!important} html,body{overflow:hidden!important}"""

class Rec:
    def __init__(self, page, out): self.page, self.out, self.latest = page, out, None
    async def start(self):
        self.cdp = await self.page.context.new_cdp_session(self.page)
        self.proc = subprocess.Popen([FF, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                                      "-vf", f"scale={W}:{H}:flags=lanczos", "-c:v", "libx264", "-preset", "medium", "-crf", "13",
                                      "-pix_fmt", "yuv420p", "-threads", "6", self.out], stdin=subprocess.PIPE)
        def on_frame(ev):
            self.latest = base64.b64decode(ev["data"])
            asyncio.ensure_future(self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]}))
        self.cdp.on("Page.screencastFrame", on_frame)
        await self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 96, "maxWidth": W, "maxHeight": H, "everyNthFrame": 1})
        self.run = True; self.task = asyncio.ensure_future(self.pump())
    async def pump(self):
        t0, n = time.perf_counter(), 0
        while self.run:
            if self.latest is not None:
                self.proc.stdin.write(self.latest); n += 1
            nxt = t0 + (n + 1) / FPS if self.latest is not None else time.perf_counter() + 0.05
            await asyncio.sleep(max(0.0, nxt - time.perf_counter()))
        self.n = n
    async def stop(self):
        self.run = False; await self.task
        try: await self.cdp.send("Page.stopScreencast")
        except Exception: pass
        self.proc.stdin.close(); self.proc.wait(timeout=180)

async def drag(pg, x0, y0, dx, dy, dur, button="left"):
    """slow, eased drag on the canvas (orbit with left, pan with right)"""
    await pg.mouse.move(x0, y0); await pg.mouse.down(button=button)
    steps = int(dur * 30)
    for i in range(1, steps + 1):
        k = i / steps; k = k * k * (3 - 2 * k)
        await pg.mouse.move(x0 + dx * k, y0 + dy * k); await asyncio.sleep(dur / steps)
    await pg.mouse.up(button=button)

async def wheel(pg, x, y, total, dur):
    await pg.mouse.move(x, y); steps = int(dur * 20)
    for _ in range(steps):
        await pg.mouse.wheel(0, total / steps); await asyncio.sleep(dur / steps)

async def click_text(pg, text):
    await pg.evaluate("t=>{const b=[...document.querySelectorAll('button')].find(b=>b.innerText.replace(/[^\\x20-\\x7e]/g,'').trim().endsWith(t));if(b)b.click();return !!b}", text)

async def main(mode, out):
    async with async_playwright() as pw:
        b = await pw.chromium.launch(channel="chrome", headless=True, args=ARGS)
        ctx = await b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1.5, color_scheme="dark")
        pg = await ctx.new_page(); await pg.goto("http://localhost:3200/plant"); await pg.wait_for_selector("canvas", timeout=60000)
        await pg.wait_for_timeout(4000)
        if mode == "problem":
            await click_text(pg, "Reset"); await pg.wait_for_timeout(2500)
            await pg.select_option("select >> nth=1", "M2-REFLOW-A"); await pg.select_option("select >> nth=2", "overheat")
            await click_text(pg, "Create issue"); await pg.wait_for_timeout(1500)
        running = await pg.evaluate("()=>[...document.querySelectorAll('button')].some(b=>b.innerText.includes('Pause sim'))")
        if not running: await click_text(pg, "Start sim")
        await pg.select_option("select >> nth=0", "2")
        await pg.add_style_tag(content=CSS); await pg.wait_for_timeout(3500)
        await pg.mouse.dblclick(960, 540); await pg.wait_for_timeout(1500)
        rec = Rec(pg, out); await rec.start(); await pg.wait_for_timeout(500)
        if mode == "recovered":
            await pg.wait_for_timeout(4000)                       # overview
            await wheel(pg, 960, 540, -900, 5.0)                  # slow push in
            await pg.wait_for_timeout(2500)
            await drag(pg, 1200, 600, -260, 0, 7.0)               # slow orbit
            await pg.wait_for_timeout(1500)
            await drag(pg, 960, 500, 0, 170, 5.0)                 # tilt toward top-down
            await pg.wait_for_timeout(1500)
            await wheel(pg, 960, 540, -350, 3.0)
            await pg.wait_for_timeout(3000)
            await drag(pg, 800, 600, 220, 0, 7.0)                 # orbit back
            await pg.wait_for_timeout(5000)
        else:
            await pg.wait_for_timeout(5000)                       # overview: M2 red, line A stalls
            await wheel(pg, 960, 540, -800, 6.0)                  # push in
            await pg.wait_for_timeout(3000)
            await drag(pg, 1100, 600, -150, 40, 6.0)              # slow orbit
            await pg.wait_for_timeout(12000)                      # pile-up grows
        await rec.stop(); print("frames", rec.n)
        await pg.screenshot(path=out.replace(".mp4", "_end.png"))
        await b.close()

asyncio.run(main(sys.argv[1], sys.argv[2]))
