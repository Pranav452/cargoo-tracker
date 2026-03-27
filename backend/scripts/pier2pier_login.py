"""
Pier2Pier One-Time Login Helper
================================
Run this ONCE to authenticate with pier2pier.com and save session cookies.
After running, the tracking driver will reuse the saved cookies automatically.

Re-run this script whenever pier2pier asks you to log in again.

Run from backend/ folder:
    cd backend
    venv\\Scripts\\activate
    python scripts/pier2pier_login.py
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.async_api import async_playwright
from services.utils import STEALTH_ARGS, create_stealth_context

COOKIES_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pier2pier_cookies.json")
SURVEILLANCE_EMAIL = "pranav.it@manilal.com"


async def run():
    print("=== Pier2Pier Login Helper ===")
    print(f"Cookies will be saved to: {COOKIES_FILE}\n")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=STEALTH_ARGS)
        context = await create_stealth_context(browser)
        page = await context.new_page()

        print("Opening pier2pier.com...")
        await page.goto("https://www.pier2pier.com/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)

        # Detect if we hit the registration/activation page
        content = await page.inner_text("body")
        needs_auth = "activation link" in content.lower() or "fill the form below" in content.lower()

        if needs_auth:
            print("📋 Registration page detected — filling in details...")

            email_input = page.locator("input[name='Email'], input[type='email']").first
            if await email_input.count() > 0:
                await email_input.fill(SURVEILLANCE_EMAIL)

            try:
                country_select = page.locator("select").first
                await country_select.select_option(label="India")
            except Exception:
                print("   ⚠️ Could not set country — set it manually in the browser")

            try:
                submit_btn = page.locator("input[value='Submit'], button[type='submit'], input[type='submit']").first
                await submit_btn.click()
                await asyncio.sleep(2)
            except Exception:
                print("   ⚠️ Could not click Submit — click it manually in the browser")

            print("\n" + "="*50)
            print("ACTION REQUIRED:")
            print(f"  1. Check your email: {SURVEILLANCE_EMAIL}")
            print("  2. Click the activation link in the pier2pier email")
            print("  3. Come back here and press ENTER")
            print("="*50)
            input("\nPress ENTER after clicking the activation link: ")
        else:
            print("✅ Already logged in — saving cookies...")

        # Save all cookies from the context
        cookies = await context.cookies()
        with open(COOKIES_FILE, "w") as f:
            json.dump(cookies, f, indent=2)

        print(f"\n✅ Saved {len(cookies)} cookies to {COOKIES_FILE}")
        print("The tracking driver will now use these cookies automatically.")
        print("Re-run this script if pier2pier asks you to log in again.\n")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
