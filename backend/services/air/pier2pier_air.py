import json
import os
from playwright.async_api import async_playwright
from services.utils import STEALTH_ARGS, create_stealth_context, kill_cookie_banners
from services.ai_service import extract_air_tracking_from_image

COOKIES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "pier2pier_cookies.json"
)

# MAWB 3-digit airline prefix → airline name (for logging only)
AIRLINE_NAMES = {
    "014": "Air India",
    "020": "Lufthansa",
    "057": "Emirates",
    "065": "Saudia",
    "083": "KLM",
    "098": "Air France",
    "108": "China Airlines",
    "116": "Singapore Airlines",
    "125": "British Airways",
    "132": "Japan Airlines",
    "157": "Qatar Airways",
    "176": "Cathay Pacific",
    "180": "China Eastern",
    "235": "FedEx",
    "299": "Turkish Cargo",
    "307": "Korean Air",
    "501": "Unknown Carrier",
    "555": "DHL",
    "607": "Etihad Airways",
    "618": "Ethiopian Airlines",
}


def normalize_mawb(mawb: str) -> str:
    """Normalize MAWB to XXX-XXXXXXXX format regardless of input format."""
    digits = mawb.replace("-", "").replace(" ", "")
    if len(digits) >= 3:
        return digits[:3] + "-" + digits[3:11]
    return digits


def get_airline_name(mawb: str) -> str:
    prefix = mawb.replace("-", "").replace(" ", "")[:3]
    return AIRLINE_NAMES.get(prefix, f"Airline prefix {prefix}")


async def drive_pier2pier_air(mawb_number: str):
    """
    Pier2Pier Air Tracking Driver — Form-based approach.
    Navigates to pier2pier.com, fills the 'Air / MAWB no.' field,
    clicks Track, and waits for the result page.
    """
    mawb_clean = normalize_mawb(mawb_number)
    airline = get_airline_name(mawb_clean)
    print(f"[Pier2Pier Air] mawb={mawb_clean!r} → airline={airline!r}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=STEALTH_ARGS)
        context = await create_stealth_context(browser)

        # Load saved session cookies
        if os.path.exists(COOKIES_FILE):
            with open(COOKIES_FILE) as f:
                cookies = json.load(f)
            await context.add_cookies(cookies)

        page = await context.new_page()

        try:
            # Step 1: Go to pier2pier home page
            await page.goto("https://www.pier2pier.com/", wait_until="networkidle", timeout=30000)
            await kill_cookie_banners(page)

            # Check for auth requirement
            body_text = await page.inner_text("body")
            if "activation link" in body_text.lower() or "fill the form below" in body_text.lower():
                print("[Pier2Pier Air] Session expired — run scripts/pier2pier_login.py")
                await browser.close()
                return {"status": "Auth Required", "source": "Pier2Pier", "mawb": mawb_clean, "raw_data": None}

            # Step 2: Find and fill the AWB input field
            # Must use type() not fill() — the field has onkeyup="AWB_Number_Full_Number()"
            # which formats the number as you type. fill() skips keyup events.
            awb_input = page.locator("#Tracking_AWB")
            await awb_input.wait_for(timeout=10000)
            await awb_input.click()
            await awb_input.press_sequentially(mawb_clean, delay=60)

            # Verify the formatted value in the field after typing
            filled_value = await awb_input.input_value()
            print(f"[Pier2Pier Air] AWB field value after typing: {filled_value!r}")

            # Step 3: Click Track — result opens in a NEW TAB on pier2pier
            # Use expect_page() to capture the new tab before clicking
            track_btn = page.locator("#Tracking_AWB_Search")

            print(f"[Pier2Pier Air] Clicking Track, waiting for new tab...")
            async with context.expect_page() as new_page_info:
                await track_btn.click()

            result_page = await new_page_info.value

            # Wait for the page to fully load — the image is generated server-side
            await result_page.wait_for_load_state("networkidle", timeout=60000)

            current_url = result_page.url
            print(f"[Pier2Pier Air] Result page URL: {current_url}")

            # Step 4: pier2pier renders AWB results as a base64 PNG image (no HTML text).
            # Extract the image and use GPT-4o vision to read the tracking data.
            print(f"[Pier2Pier Air] Extracting base64 image from result page...")

            base64_image = await result_page.evaluate("""
                () => {
                    const img = document.querySelector('img[src^="data:image"]');
                    if (!img) return null;
                    // Strip the data URI prefix: "data:image/png;base64,"
                    const src = img.getAttribute('src');
                    const commaIdx = src.indexOf(',');
                    return commaIdx >= 0 ? src.substring(commaIdx + 1) : null;
                }
            """)

            if not base64_image:
                print(f"[Pier2Pier Air] No base64 image found on result page.")
                await browser.close()
                return {"status": "Not Found", "source": "Pier2Pier", "mawb": mawb_clean, "raw_data": None}

            print(f"[Pier2Pier Air] Got base64 image ({len(base64_image)} chars) — sending to GPT-4o vision...")
            await browser.close()

            # Use vision AI to extract tracking data from the image
            vision_result = await extract_air_tracking_from_image(base64_image)

            return {
                "source": "Pier2Pier",
                "mawb": mawb_clean,
                "vision_result": vision_result
            }

        except Exception as e:
            print(f"[Pier2Pier Air] Error: {e}")
            try:
                await browser.close()
            except Exception:
                pass
            return None
