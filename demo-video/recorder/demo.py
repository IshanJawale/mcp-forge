"""Full live demo take: Mission Control (left) + Plant Operations (right), recorded to MP4. Needs the playbook Control API on :8765."""
import asyncio, re, sys, time
from playwright.async_api import async_playwright
from demo_lib import *

SP = str(Path(__file__).parent)
OUT = sys.argv[1]
PROMPT = "Machine M2-REFLOW-A has overheated and Line A has stopped. Recover production without repairing the machine."
T0 = time.time()
def log(m): print(f"[{time.time()-T0:6.1f}s] {m}", flush=True)

async def main():
    for e in api("GET", "/environments"):
        if e["state"] not in ("TORN_DOWN",):
            api("DELETE", f"/environments/{e['env_id']}"); log(f"removed old env {e['env_id']}")
    async with async_playwright() as pw:
        b, page = await open_page(pw)
        h = Hand(page)
        agent, plant = page.frame_locator("#agent"), page.frame_locator("#plant")
        await asyncio.sleep(5)
        await hide_dev_overlays(page)
        rec = Rec(page, OUT); await rec.start(); log("PHASE recording started")
        async def snap(tag):
            await page.screenshot(path=f"{SP}/snap.jpg", type="jpeg", quality=55); log(f"snap {tag}")

        await asyncio.sleep(4)                                    # idle: clean agent console + empty plant
        await h.click_loc(agent.get_by_text(re.compile("Recover production after the M2 reflow")).first); await asyncio.sleep(1.2)
        await h.click_loc(agent.get_by_role("button", name=re.compile("start the plant", re.I))); log("PHASE launching plant and agent")
        await plant.locator("canvas").first.wait_for(state="visible", timeout=300000)
        box = agent.get_by_role("textbox").first
        await box.wait_for(state="visible", timeout=300000); await hide_dev_overlays(page); log("PHASE plant + agent ready")
        await asyncio.sleep(3); await snap("ready")

        # the plant starts with M2 overheated: run the sim so the pile-up is visible
        await h.click_loc(plant.get_by_role("button", name=re.compile(r"start sim", re.I)))
        try: await plant.locator("select").first.select_option(label="2x")
        except Exception as e: log(f"speed select skipped: {e}")
        await asyncio.sleep(16); await snap("pileup")

        await h.click_loc(box); await asyncio.sleep(0.6)
        await page.keyboard.type(PROMPT, delay=32); await asyncio.sleep(1.0)
        await page.keyboard.press("Enter"); log("PHASE prompt sent")

        # wait for THIS environment's session to finish (the session list is not in time order)
        env_id = [e for e in api("GET", "/environments") if e["state"] != "TORN_DOWN"][-1]["env_id"]
        end, last, status = time.time() + 900, 0, "none"
        while time.time() < end:
            await asyncio.sleep(3)
            try:
                mine = [x for x in api("GET", "/sessions") if x["env_id"] == env_id]; status = mine[-1]["status"] if mine else "none"
            except Exception as e: status = f"err {e}"
            if time.time() - last > 20: last = time.time(); log(f"session status {status}"); await snap("run")
            if status not in ("RUNNING", "none") and not status.startswith("err"): break
        log(f"PHASE session finished: {status}")
        await asyncio.sleep(5); await snap("verdict")

        # the plant after recovery: let it run, then close up on the rerouted totes
        try: await h.click_loc(plant.get_by_role("button", name=re.compile(r"start sim", re.I)))
        except Exception as e: log(f"start sim not needed: {e}")
        await asyncio.sleep(8)
        cb = await plant.locator("canvas").first.bounding_box(); cx, cy = cb["x"] + cb["width"] / 2, cb["y"] + cb["height"] / 2
        await page.mouse.dblclick(cx, cy); await asyncio.sleep(1.5); await snap("plant_after")
        await h.wheel(cx, cy, -700, ticks=12, dur=1.8); await asyncio.sleep(2.5)
        await h.drag(cx, cy, cx, cy + 60, dur=1.6); await asyncio.sleep(6); await snap("closeup1")
        await h.drag(cx, cy, cx - 110, cy, dur=1.8); await asyncio.sleep(6)
        await h.wheel(cx, cy, -350, ticks=8, dur=1.2); await asyncio.sleep(7); await snap("closeup2")
        await h.drag(cx, cy, cx + 200, cy, dur=2.4); await asyncio.sleep(6); await snap("closeup3")
        await page.mouse.dblclick(cx, cy); await asyncio.sleep(6)
        log("PHASE wrapping up"); await rec.stop(); log(f"saved {OUT} frames={rec.frames}")
        await b.close()

asyncio.run(main())
