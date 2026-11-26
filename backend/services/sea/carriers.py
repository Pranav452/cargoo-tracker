"""Per-carrier public tracking page drivers (plain Playwright, no evasion).

Each carrier spec knows how to open its public tracking page for a container
number and wait for the result to render. Nothing here hides automation,
solves CAPTCHAs or spoofs fingerprints: if a site shows a bot check, the
caller records the carrier as BLOCKED and stops.
"""
import asyncio
import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable, List, Optional

from playwright.async_api import Page

BLOCK_PATTERNS = re.compile(
    r"verify you are human|are you a robot|i'?m not a robot|captcha|access denied|"
    r"access blocked|request blocked|unusual traffic|checking your browser|"
    r"just a moment\.\.\.|attention required|pardon our interruption|bot detection|"
    r"you have been blocked|access is blocked|blocked by our firewall|temporarily restricted|"
    r"please enable js and disable any ad blocker|security check|incapsula incident|press (and|&) hold",
    re.I,
)


def detect_block(title: str, text: str) -> Optional[str]:
    """Return the matched bot-check phrase, or None."""
    m = BLOCK_PATTERNS.search(f"{title}\n{text[:5000]}")
    return m.group(0) if m else None


# Prefer the most privacy-preserving choice on consent banners.
REJECT_SELECTORS = [
    "#onetrust-reject-all-handler",
    "button:has-text('Reject all')",
    "button:has-text('Reject All')",
    "button:has-text('Decline')",
    "button:has-text('Only necessary')",
    "button:has-text('Use necessary cookies only')",
    "button:has-text('Allow necessary')",
    "button:has-text('Necessary only')",
    "button:has-text('Refuse')",
    "button:has-text('Essential only')",
    "button:has-text('Confirm My Choices')",
    "button:has-text('Reject')",
    "button:has-text('Continue without accepting')",
]


async def dismiss_consent(page: Page) -> None:
    # OneTrust & co. often inject late; give it a moment to appear.
    try:
        await page.locator("#onetrust-consent-sdk, #usercentrics-root, #CybotCookiebotDialog").first.wait_for(state="attached", timeout=4000)
        await asyncio.sleep(1)
    except Exception:
        pass
    for sel in REJECT_SELECTORS:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=800):
                await loc.click(timeout=3000)
                await asyncio.sleep(1)
                return
        except Exception:
            continue
    # No reject option: hide common banner overlays so the screenshot is readable
    # (nothing is accepted).
    try:
        await page.evaluate(
            """() => { for (const s of ['#onetrust-consent-sdk','#usercentrics-root','#CybotCookiebotDialog','.cookie-banner','#cookie-banner'])
                 document.querySelectorAll(s).forEach(e => e.remove()) }"""
        )
    except Exception:
        pass


async def _settle(page: Page, ms: int = 8000) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass


async def _fill_and_submit(page: Page, input_sel: str, number: str, submit_sel: Optional[str] = None) -> None:
    inp = page.locator(input_sel).first
    await inp.wait_for(state="visible", timeout=20000)
    await inp.fill(number)
    await asyncio.sleep(0.5)
    if submit_sel:
        await page.locator(submit_sel).first.click(timeout=10000)
    else:
        await inp.press("Enter")


async def _search(page: Page, number: str, input_css: str, button_text_re: str = r"^\s*(Search|Track|Retrieve|Submit|Go)\s*$") -> None:
    """Fill the page's visible tracking input and submit it (button if present, else Enter)."""
    await dismiss_consent(page)
    inp = page.locator(input_css).locator("visible=true").first
    await inp.wait_for(state="visible", timeout=25000)
    await inp.click()
    await inp.fill(number)
    await asyncio.sleep(0.8)
    btn = page.get_by_role("button", name=re.compile(button_text_re, re.I)).locator("visible=true")
    try:
        if await btn.count():
            await btn.first.click(timeout=5000)
        else:
            await inp.press("Enter")
    except Exception:
        await inp.press("Enter")


# ---------------------------------------------------------------- drivers ---
async def open_cma(page: Page, number: str) -> None:
    await page.goto(
        f"https://www.cma-cgm.com/ebusiness/tracking/search?SearchBy=Container&Reference={number}",
        wait_until="domcontentloaded", timeout=60000,
    )
    await asyncio.sleep(3)
    await dismiss_consent(page)
    await _settle(page, 15000)
    await asyncio.sleep(3)


async def open_msc(page: Page, number: str) -> None:
    await page.goto("https://www.msc.com/en/track-a-shipment", wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(3)
    await dismiss_consent(page)
    await _search(page, number, "input[placeholder*='Container' i], #trackingNumber")
    await _settle(page, 20000)
    await asyncio.sleep(5)
    # Expand the first result so route/ETA details are visible.
    for sel in [".msc-flow-tracking__more-info", "button:has-text('More info')", ".msc-flow-tracking__bar"]:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=1500):
                await loc.click(timeout=3000)
                await asyncio.sleep(2)
                break
        except Exception:
            continue


async def open_hapag(page: Page, number: str) -> None:
    await page.goto("https://www.hapag-lloyd.com/solutions/tracking/#/", wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(4)
    await dismiss_consent(page)
    await _search(page, number, "input[placeholder*='Container' i], input[type='text']")
    await _settle(page, 20000)
    await asyncio.sleep(6)


async def open_maersk(page: Page, number: str) -> None:
    await page.goto(f"https://www.maersk.com/tracking/{number}", wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(3)
    await dismiss_consent(page)
    await _settle(page, 20000)
    await asyncio.sleep(4)


async def open_evergreen(page: Page, number: str) -> None:
    await page.goto("https://www.shipmentlink.com/servlet/TDB1_CargoTracking.do", wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(2)
    await dismiss_consent(page)
    try:
        await page.locator("#s_cntr, input[type=radio][value='CNTR']").first.check(timeout=3000)
    except Exception:
        pass
    await _search(page, number, "#NO, input[name='NO']", r"^\s*Submit\s*$")
    await _settle(page, 20000)
    await asyncio.sleep(3)


async def open_hmm(page: Page, number: str) -> None:
    await page.goto("https://www.hmm21.com/e-service/general/trackNTrace/TrackNTrace.do", wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(3)
    await dismiss_consent(page)
    await _search(page, number, "xpath=//*[normalize-space(text())='Container No.']/following::input[@type='text' or not(@type)][1]", r"^\s*Retrieve\s*$")
    await _settle(page, 20000)
    await asyncio.sleep(5)


async def open_cosco(page: Page, number: str) -> None:
    # The eLines tracking UI is this public page (normally embedded as an iframe).
    await page.goto(
        f"https://elines.coscoshipping.com/scct/public/ct/base?lang=en&trackingType=CONTAINER&number={number}",
        wait_until="domcontentloaded", timeout=60000,
    )
    await asyncio.sleep(4)
    await dismiss_consent(page)
    await _settle(page, 20000)
    await asyncio.sleep(4)
    if number not in (await page.inner_text("body")).upper():
        try:
            await page.locator(".ant-select-selector").first.click(timeout=4000)
            await page.get_by_text(re.compile(r"^\s*Container", re.I)).locator("visible=true").first.click(timeout=4000)
        except Exception:
            pass
        await _search(page, number, "input.ant-input", r"^\s*Search\s*$")
        await _settle(page, 20000)
        await asyncio.sleep(4)


@dataclass
class CarrierSpec:
    key: str
    label: str
    open: Callable[[Page, str], Awaitable[None]]
    name_re: re.Pattern
    prefixes: List[str] = field(default_factory=list)


CARRIERS = {
    "CMA": CarrierSpec("CMA", "CMA CGM", open_cma, re.compile(r"^CMA|CMA CGM|\bANL\b|APL"), ["CMAU", "CGMU", "APZU", "APHU", "ECMU", "TCNU"]),
    "MSC": CarrierSpec("MSC", "MSC", open_msc, re.compile(r"\bMSC\b|MEDITERRANEAN"), ["MSCU", "MEDU", "MSDU", "MSMU"]),
    "HAPAG": CarrierSpec("HAPAG", "Hapag-Lloyd", open_hapag, re.compile(r"HAPAG"), ["HLXU", "HLCU", "HLBU", "HAMU", "UACU"]),
    "MAERSK": CarrierSpec("MAERSK", "Maersk", open_maersk, re.compile(r"MAERSK|SEALAND"), ["MAEU", "MSKU", "MRKU", "MRSU", "MSWU"]),
    "EVERGREEN": CarrierSpec("EVERGREEN", "Evergreen", open_evergreen, re.compile(r"EVERGREEN|\bEMC\b"), ["EGHU", "EMCU", "EGSU", "EISU"]),
    "HMM": CarrierSpec("HMM", "HMM", open_hmm, re.compile(r"\bHMM\b|HYUNDAI"), ["HDMU", "HMMU"]),
    "COSCO": CarrierSpec("COSCO", "COSCO", open_cosco, re.compile(r"COSCO|\bOOCL\b"), ["CSNU", "CBHU", "CCLU", "COSU"]),
}


def resolve_carrier(carrier: Optional[str], number: str) -> Optional[CarrierSpec]:
    """Carrier name wins (leased boxes like BSIU/CLHU carry no carrier prefix); then container prefix."""
    name = (carrier or "").upper().strip()
    if name and name not in ("UNKNOWN", "N/A"):
        for spec in CARRIERS.values():
            if spec.name_re.search(name):
                return spec
    pre = (number or "").upper().strip()[:4]
    for spec in CARRIERS.values():
        if pre in spec.prefixes:
            return spec
    return None
