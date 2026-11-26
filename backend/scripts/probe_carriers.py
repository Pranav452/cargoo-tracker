"""Plain-Playwright reachability probe for carrier public tracking pages.
No stealth, no CAPTCHA solving. Usage: python scripts/probe_carriers.py [carrier ...]"""
import asyncio, sys, os, re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from playwright.async_api import async_playwright
from services.sea.carriers import CARRIERS, detect_block

TESTS = {
    "CMA": "BSIU9875438", "MSC": "CLHU9035843", "EVERGREEN": "EMCU8863448",
    "HAPAG": "FANU3764740", "MAERSK": "MRSU0047679", "HMM": "CAIU9962711", "COSCO": "CSNU8502999",
}
OUT = os.path.join(os.path.dirname(__file__), "..", "test_shots")

async def main(names):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        for name in names:
            spec = CARRIERS[name]
            ctx = await browser.new_context(viewport={"width": 1366, "height": 900}, locale="en-US")
            page = await ctx.new_page()
            try:
                await spec.open(page, TESTS[name])
                text = (await page.inner_text("body"))[:20000]
                blocked = detect_block(await page.title(), text)
                await page.screenshot(path=os.path.join(OUT, f"probe_{name}.png"), full_page=True)
                has_num = TESTS[name] in text.upper()
                print(f"{name}: url={page.url[:90]} blocked={blocked} number_on_page={has_num} len={len(text)}")
                print("   ", re.sub(r"\s+", " ", text)[:400])
            except Exception as e:
                print(f"{name}: ERROR {e}")
                try: await page.screenshot(path=os.path.join(OUT, f"probe_{name}_err.png"))
                except Exception: pass
            await ctx.close()
            await asyncio.sleep(3)
        await browser.close()

asyncio.run(main(sys.argv[1:] or list(TESTS)))
