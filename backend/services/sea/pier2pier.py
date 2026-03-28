import asyncio
import json
import os
from playwright.async_api import async_playwright
from services.utils import STEALTH_ARGS, create_stealth_context, human_delay, kill_cookie_banners

COOKIES_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "pier2pier_cookies.json")

# Carrier name keywords → pier2pier CarrierCode (SCAC)
CARRIER_CODES = {
    "cma":       "CMDU",
    "hapag":     "HLCU",
    "msc":       "MSCU",
    "evergreen": "EGLV",
    "ecu":       "ECUL",
    "hmm":       "HDMU",
    "hyundai":   "HDMU",
}


def get_carrier_code(carrier: str) -> str | None:
    carrier_lower = carrier.lower()
    for key, code in CARRIER_CODES.items():
        if key in carrier_lower:
            return code
    return None


async def drive_pier2pier(container_number: str, carrier: str = ""):
    """
    Pier2Pier Tracking Driver — Direct URL Edition
    ------------------------------------------------
    Navigates directly to pier2pier's tracking page for the container.
    Avoids the search/new-tab flow which was unreliable.

    URL format: /links/tracking2.php?CarrierCode=CMDU&Type=CONT&ID=XXXX&Company=P2P
    Note: pier2pier embeds the carrier tracking widget in an iframe — must scan page.frames.
    """
    carrier_code = get_carrier_code(carrier)
    print(f"[Pier2Pier] carrier={carrier!r} → code={carrier_code!r}")
    if not carrier_code:
        return None

    url = (
        f"https://www.pier2pier.com/links/tracking2.php"
        f"?CarrierCode={carrier_code}&Type=CONT&ID={container_number}&Company=P2P"
    )

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=STEALTH_ARGS)
        context = await create_stealth_context(browser)

        # Load saved session cookies so pier2pier doesn't demand re-authentication
        if os.path.exists(COOKIES_FILE):
            with open(COOKIES_FILE) as f:
                cookies = json.load(f)
            await context.add_cookies(cookies)

        page = await context.new_page()

        try:
            # networkidle waits for all AJAX/XHR calls to finish — pier2pier loads tracking data async
            await page.goto(url, wait_until="networkidle", timeout=60000)
            await kill_cookie_banners(page)

            # Detect if pier2pier is demanding re-authentication
            body_text = await page.inner_text("body")
            if "activation link" in body_text.lower() or "fill the form below" in body_text.lower():
                print(f"[Pier2Pier] Session expired — run scripts/pier2pier_login.py")
                await browser.close()
                return {"status": "Auth Required", "source": "Pier2Pier", "container": container_number, "raw_data": None}

            iframe_src = None
            try:
                # pier2pier can take 60-90s to generate the temp tracking file
                await page.wait_for_selector("iframe[src*='Temp_Files']", timeout=90000)
                iframe_src = await page.locator("iframe[src*='Temp_Files']").first.get_attribute("src")
                if iframe_src and not iframe_src.startswith("http"):
                    iframe_src = "https://www.pier2pier.com" + iframe_src
            except Exception:
                pass

            if iframe_src:
                await page.goto(iframe_src, wait_until="load", timeout=60000)
                content = (await page.inner_text("body")).strip()
            else:
                content = (await page.inner_text("body")).strip()

            print(f"[Pier2Pier] {container_number} | iframe={'found' if iframe_src else 'NOT FOUND'} | chars={len(content)}")

            if len(content) < 300:
                await browser.close()
                return {"status": "Not Found", "source": "Pier2Pier", "container": container_number, "raw_data": None}

            content_lower = content.lower()
            if any(p in content_lower for p in ["not found", "no result", "invalid container", "unable to track"]):
                await browser.close()
                return {"status": "Not Found", "source": "Pier2Pier", "container": container_number, "raw_data": None}

            await browser.close()
            return {
                "source": "Pier2Pier",
                "container": container_number,
                "raw_data": content
            }

        except Exception as e:
            print(f"[Pier2Pier] Error: {e}")
            await browser.close()
            return None
