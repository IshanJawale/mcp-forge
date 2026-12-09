"""Recording helpers: a 1920x1080 Chrome page (Mission Control left, Plant Operations right) captured by CDP screencast into an H.264 MP4."""
import asyncio, base64, subprocess, time
from pathlib import Path
import imageio_ffmpeg
from playwright.async_api import async_playwright

W, H, FPS = 1920, 1080, 30
FF = imageio_ffmpeg.get_ffmpeg_exe()
WRAPPER = Path(__file__).with_name("wrapper.html").resolve().as_uri()
ARGS = ["--enable-gpu-rasterization", "--ignore-gpu-blocklist", "--use-angle=d3d11", "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--hide-scrollbars"]


class Rec:
    def __init__(self, page, out: str):
        self.page, self.out, self.latest, self.frames = page, out, None, 0

    async def start(self):
        self.cdp = await self.page.context.new_cdp_session(self.page)
        self.proc = subprocess.Popen(
            [FF, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-", "-an",
             "-vf", f"scale={W}:{H}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", self.out], stdin=subprocess.PIPE)

        def on_frame(ev):
            self.latest = base64.b64decode(ev["data"])
            asyncio.ensure_future(self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]}))

        self.cdp.on("Page.screencastFrame", on_frame)
        await self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "maxWidth": W, "maxHeight": H, "everyNthFrame": 1})
        self._run = True
        self._task = asyncio.ensure_future(self._pump())

    async def _pump(self):
        t0, n = time.perf_counter(), 0
        while self._run:
            if self.latest is not None:
                try:
                    self.proc.stdin.write(self.latest); n += 1
                except (BrokenPipeError, OSError):
                    break
            self.frames = n
            nxt = t0 + (n + 1) / FPS if self.latest is not None else time.perf_counter() + 0.05
            await asyncio.sleep(max(0.0, nxt - time.perf_counter()))

    async def stop(self):
        self._run = False
        await self._task
        try:
            await self.cdp.send("Page.stopScreencast")
        except Exception:
            pass
        self.proc.stdin.close()
        self.proc.wait(timeout=120)


async def open_page(pw, headless=True):
    browser = await pw.chromium.launch(channel="chrome", headless=headless, args=ARGS)
    ctx = await browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=1, color_scheme="dark")
    page = await ctx.new_page()
    await page.goto(WRAPPER)
    return browser, page


class Hand:
    """A visible cursor and real mouse input that is routed into the iframes."""
    def __init__(self, page):
        self.page, self.x, self.y = page, 960.0, 540.0

    async def _dot(self, x, y):
        await self.page.evaluate("([x,y])=>{const c=document.getElementById('cur');c.style.left=x+'px';c.style.top=y+'px'}", [x, y])

    async def move(self, x, y, steps=24, dur=0.5):
        for i in range(1, steps + 1):
            k = i / steps; k = k * k * (3 - 2 * k)
            nx, ny = self.x + (x - self.x) * k, self.y + (y - self.y) * k
            await self.page.mouse.move(nx, ny); await self._dot(nx, ny)
            await asyncio.sleep(dur / steps)
        self.x, self.y = x, y

    async def click(self, x, y):
        await self.move(x, y)
        await self.page.evaluate("document.getElementById('cur').classList.add('down')")
        await self.page.mouse.down(); await asyncio.sleep(0.09); await self.page.mouse.up()
        await self.page.evaluate("document.getElementById('cur').classList.remove('down')")

    async def click_loc(self, loc):
        b = await loc.bounding_box()
        await self.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)

    async def drag(self, x0, y0, x1, y1, steps=40, dur=1.4):
        await self.move(x0, y0)
        await self.page.mouse.down()
        for i in range(1, steps + 1):
            k = i / steps; k = k * k * (3 - 2 * k)
            nx, ny = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
            await self.page.mouse.move(nx, ny); await self._dot(nx, ny)
            await asyncio.sleep(dur / steps)
        await self.page.mouse.up(); self.x, self.y = x1, y1

    async def wheel(self, x, y, total, ticks=10, dur=1.2):
        await self.move(x, y)
        for _ in range(ticks):
            await self.page.mouse.wheel(0, total / ticks)
            await asyncio.sleep(dur / ticks)


HIDE_DEV = "nextjs-portal, [data-nextjs-toast], [data-next-badge-root] { display: none !important; }"

async def hide_dev_overlays(page):
    for f in page.frames:
        if f != page.main_frame:
            try:
                await f.add_style_tag(content=HIDE_DEV)
            except Exception:
                pass

def api(method, path, body=None):
    import json, urllib.request
    req = urllib.request.Request("http://localhost:8765" + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        t = r.read().decode()
        return json.loads(t) if t else None
