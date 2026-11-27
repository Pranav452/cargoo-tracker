"""Live carrier tracking: plain Playwright -> page text parser (vision fallback) -> JSON.

Politeness / no-evasion rules:
  * one browser job at a time (global lock), never two concurrent hits on a site;
  * a minimum gap between hits on the same carrier site;
  * if a bot check / firewall / CAPTCHA is detected we stop and report BLOCKED
    (no retries, no workarounds).
"""
import asyncio
import base64
import json
import os
import re
import time
from datetime import date, datetime
from typing import Optional

from dotenv import load_dotenv
from openai import AsyncOpenAI
from playwright.async_api import async_playwright

from services.sea.carriers import CARRIERS, CarrierSpec, detect_block, resolve_carrier
from services.sea.text_parsers import PARSERS

load_dotenv()

SHOTS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "test_shots")
VISION_MODEL = os.getenv("TRACKER_VISION_MODEL", "gpt-4o")
SITE_GAP_SECONDS = float(os.getenv("TRACKER_SITE_GAP_SECONDS", "5"))
HEADLESS = os.getenv("TRACKER_HEADLESS", "0") == "1"

# Carriers whose public site refused plain automated access when tested
# (2026-11-26). They are not attempted; flip via TRACKER_ENABLE_<KEY>=1 to re-test.
KNOWN_BLOCKED = {
    "CMA": "CMA CGM site shows 'Access is temporarily restricted' bot wall",
    "HAPAG": "Hapag-Lloyd site shows a Cloudflare 'Verify you are human' challenge",
    "HMM": "HMM site shows 'Your access is blocked by our firewall'",
    "MAERSK": "Maersk tracking API answers 403 to automated browsers (page shows 'No results')",
    "EVERGREEN": "Evergreen ShipmentLink refuses connections from this network",
}

_lock = asyncio.Lock()
_last_hit: dict = {}
_client: Optional[AsyncOpenAI] = None


class BlockedError(Exception):
    pass


def _openai() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    return _client


def is_enabled(spec: CarrierSpec) -> bool:
    return spec.key not in KNOWN_BLOCKED or os.getenv(f"TRACKER_ENABLE_{spec.key}") == "1"


VISION_PROMPT = """You read a screenshot (plus the page's visible text) of a shipping line's public
container-tracking page and return ONLY JSON. Today is {today}. Container: {number}.

Schema:
{{
  "found": bool,                       // false if the page says no result / not found / invalid
  "status": "At Origin" | "In Transit" | "Arrived" | "Delivered" | "Empty Returned" | "Unknown",
  "live_eta": "YYYY-MM-DD" | null,     // estimated (or actual) arrival at the FINAL port of discharge
  "eta_is_actual": bool,               // true if live_eta is an actual (past, completed) arrival
  "vessel": string | null, "voyage": string | null,
  "pol": string | null, "pod": string | null,     // port names as shown
  "events": [{{"date": "YYYY-MM-DD", "location": string, "description": string}}],  // chronological, max 15
  "co2": string | null,                // only if the page shows an emissions figure
  "summary": string                    // <= 25 words, plain English, latest milestone + ETA
}}
Rules: never invent values - use null when not visible. Convert all dates to YYYY-MM-DD.
Status: Delivered/Empty Returned if the last event says so; Arrived if discharged/arrived at POD;
In Transit if loaded/departed from POL; else At Origin."""


async def _extract(png: bytes, page_text: str, number: str, carrier_label: str) -> dict:
    b64 = base64.b64encode(png).decode()
    resp = await _openai().chat.completions.create(
        model=VISION_MODEL,
        response_format={"type": "json_object"},
        temperature=0,
        messages=[
            {"role": "system", "content": VISION_PROMPT.format(today=date.today().isoformat(), number=number)},
            {"role": "user", "content": [
                {"type": "text", "text": f"Carrier: {carrier_label}\nVisible page text (may be truncated):\n{page_text[:6000]}"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}},
            ]},
        ],
    )
    return json.loads(resp.choices[0].message.content or "{}")


async def _polite_wait(key: str) -> None:
    gap = time.monotonic() - _last_hit.get(key, 0)
    if gap < SITE_GAP_SECONDS:
        await asyncio.sleep(SITE_GAP_SECONDS - gap)


async def scrape(spec: CarrierSpec, number: str) -> dict:
    """Open the carrier page, screenshot, extract. Raises BlockedError on a bot check."""
    async with _lock:
        await _polite_wait(spec.key)
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=HEADLESS)
                ctx = await browser.new_context(viewport={"width": 1366, "height": 1000}, locale="en-US")
                page = await ctx.new_page()
                forbidden = []
                page.on("response", lambda r: forbidden.append(r.url) if r.status == 403 and "track" in r.url.lower() else None)
                try:
                    await spec.open(page, number)
                    text = await page.inner_text("body")
                    blocked = detect_block(await page.title(), text)
                    os.makedirs(SHOTS_DIR, exist_ok=True)
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    png = await page.screenshot(full_page=True, path=os.path.join(SHOTS_DIR, f"{spec.key}_{number}_{stamp}.png"))
                    if blocked:
                        raise BlockedError(f"{spec.label} showed a bot check ('{blocked}')")
                    if forbidden:
                        raise BlockedError(f"{spec.label} tracking API refused the request (HTTP 403)")
                finally:
                    await browser.close()
        finally:
            _last_hit[spec.key] = time.monotonic()
    # Text first (free, fast, exact). Vision only when no parser exists or it found nothing.
    parser = PARSERS.get(spec.key)
    if parser:
        try:
            v = parser(text, number)
            if v.get("found") and (v.get("live_eta") or v.get("events")):
                v["_extractor"] = "text"
                return v
            print(f"[Live] {spec.key} text parser found nothing; falling back to vision")
        except Exception as e:
            print(f"[Live] {spec.key} text parser failed ({type(e).__name__}); falling back to vision")
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError(f"No text result for {spec.label} and vision disabled (no OPENAI_API_KEY)")
    v = await _extract(png, re.sub(r"\s+", " ", text), number, spec.label)
    v["_extractor"] = "vision"
    print(f"[Live] {spec.key} {number}: used vision fallback")
    return v


def _iso(v) -> Optional[str]:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v or ""))
    return f"{m[1]}-{m[2]}-{m[3]}" if m else None


def _ddmmyyyy(iso: Optional[str]) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[0:4]}" if iso else "N/A"


def _system_iso(system_eta: str) -> Optional[str]:
    s = (system_eta or "").strip()
    if _iso(s):
        return _iso(s)
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})", s)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def unavailable(number: str, carrier: str, reason: str, provider: Optional[str] = None) -> dict:
    return {
        "tracking_number": number, "carrier": carrier, "status": "Unavailable", "live_eta": "N/A",
        "live_eta_iso": None, "co2": "N/A", "eta_changed": False, "smart_summary": reason,
        "reason": reason, "provider": provider, "vessel": None, "voyage": None, "pol": None,
        "pod": None, "events": [], "source": provider or "none",
    }


async def track_live(number: str, carrier: str, system_eta: str) -> dict:
    number = re.sub(r"\s+", "", number or "").upper()
    spec = resolve_carrier(carrier, number)
    if not spec:
        return unavailable(number, carrier, f"No live tracker for carrier '{carrier}'")
    if not is_enabled(spec):
        return unavailable(number, carrier, f"Blocked: {KNOWN_BLOCKED[spec.key]}", spec.label)
    try:
        v = await scrape(spec, number)
    except BlockedError as e:
        print(f"[Live] BLOCKED {spec.key}: {e}")
        return unavailable(number, carrier, f"Blocked: {e}", spec.label)
    except Exception as e:  # timeouts, layout changes, network
        print(f"[Live] {spec.key} error: {e!r}")
        return unavailable(number, carrier, f"{spec.label} tracking page could not be read", spec.label)

    if not v.get("found", True):
        r = unavailable(number, carrier, f"Container not found on {spec.label} tracking", spec.label)
        r["status"] = "Not Found"
        return r

    live_iso = _iso(v.get("live_eta"))
    sys_iso = _system_iso(system_eta)
    events = [
        {"date": _iso(e.get("date")), "location": e.get("location"), "description": e.get("description")}
        for e in (v.get("events") or []) if isinstance(e, dict)
    ]
    return {
        "tracking_number": number,
        "carrier": carrier,
        "provider": spec.label,
        "source": f"{spec.label} public tracking ({v.get('_extractor', 'vision')})",
        "status": v.get("status") or "Unknown",
        "live_eta": _ddmmyyyy(live_iso),
        "live_eta_iso": live_iso,
        "eta_is_actual": bool(v.get("eta_is_actual")),
        "co2": v.get("co2") or "N/A",
        "eta_changed": bool(live_iso and sys_iso and live_iso != sys_iso),
        "smart_summary": v.get("summary") or "",
        "vessel": v.get("vessel"), "voyage": v.get("voyage"),
        "pol": v.get("pol"), "pod": v.get("pod"),
        "events": events,
    }
