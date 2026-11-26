from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from typing import List
from pydantic import BaseModel

from services.sea.live import track_live
from services.sea.carriers import CARRIERS
# pier2pier (sea + air) scrapers are disabled: they relied on playwright-stealth to get past
# Cloudflare Turnstile, which this tracker no longer does. Plain Playwright only.

app = FastAPI(title="MP Cargo V2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TrackRequest(BaseModel):
    number: str
    carrier: str = "Unknown"
    system_eta: str = "N/A"


class AirTrackRequest(BaseModel):
    mawb: str
    system_eta: str = "N/A"


@app.get("/health")
async def health_check():
    from services.sea.live import KNOWN_BLOCKED, is_enabled
    return {
        "status": "ok", "version": "v2.1-live",
        "carriers": {k: ("enabled" if is_enabled(c) else "blocked") for k, c in CARRIERS.items()},
        "blocked_reasons": KNOWN_BLOCKED,
    }


@app.post("/api/track/sea")
async def track_sea(request: TrackRequest):
    return await _track(request)


@app.post("/api/track/pier2pier")
async def track_pier2pier(request: TrackRequest):
    return await _track(request)


@app.post("/api/track/pier2pier/batch")
async def track_pier2pier_batch(requests: List[TrackRequest]):
    results = []
    for req in requests:
        print(f"Tracking: {req.number} ({req.carrier})")
        result = await _track(req)
        result["tracking_number"] = req.number
        result["carrier"] = req.carrier
        results.append(result)
    return results


@app.post("/api/track/air")
async def track_air(request: AirTrackRequest):
    return {
        "mawb": request.mawb, "status": "Unavailable", "live_eta": "N/A", "co2": "N/A",
        "eta_changed": False,
        "smart_summary": "Air live tracking is disabled (pier2pier is behind Cloudflare Turnstile).",
    }


async def _track(request: TrackRequest):
    print(f"[Track] number={request.number!r} carrier={request.carrier!r} system_eta={request.system_eta!r}")
    return await track_live(request.number, request.carrier, request.system_eta)
