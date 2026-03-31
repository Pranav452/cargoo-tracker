from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from typing import List
from pydantic import BaseModel

from services.ai_service import parse_tracking_data
from services.date_utils import standardize_date, dates_are_equal, get_date_range
from services.holiday_utils import get_holidays_between_dates, format_holidays_for_summary
from services.sea.pier2pier import drive_pier2pier
from services.air.pier2pier_air import drive_pier2pier_air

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
    return {"status": "ok", "version": "v2.0"}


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
    print(f"[Air Track] mawb={request.mawb!r}")
    scrape_data = await drive_pier2pier_air(request.mawb)

    if not scrape_data:
        return {
            "mawb": request.mawb,
            "status": "Not Found",
            "live_eta": "N/A",
            "co2": "N/A",
            "eta_changed": False,
            "smart_summary": "No tracking data available on pier2pier.",
        }

    # Vision result comes back directly from GPT-4o image reading
    vision = scrape_data.get("vision_result", {})
    if not vision or vision.get("status") in ("Error", "Not Found", None):
        return {
            "mawb": request.mawb,
            "status": scrape_data.get("status", "Not Found"),
            "live_eta": "N/A",
            "co2": "N/A",
            "eta_changed": False,
            "smart_summary": "No tracking data available on pier2pier.",
        }

    live_eta = standardize_date(vision.get("latest_date", "N/A"))
    eta_changed = not dates_are_equal(request.system_eta, live_eta)

    return {
        "mawb": request.mawb,
        "status": vision.get("status", "Unknown"),
        "live_eta": live_eta,
        "co2": "N/A",
        "eta_changed": eta_changed,
        "smart_summary": vision.get("summary", "No summary available."),
        "origin": vision.get("origin", "N/A"),
        "destination": vision.get("destination", "N/A"),
        "via": vision.get("via", "N/A"),
    }


async def _track(request: TrackRequest):
    print(f"[Track] number={request.number!r} carrier={request.carrier!r}")
    scrape_data = await drive_pier2pier(request.number, request.carrier)

    if not scrape_data or not scrape_data.get("raw_data"):
        return {
            "tracking_number": request.number,
            "carrier": request.carrier,
            "status": scrape_data.get("status", "Not Found") if scrape_data else "Not Found",
            "live_eta": "N/A",
            "co2": "N/A",
            "eta_changed": False,
            "smart_summary": "No tracking data available on pier2pier.",
            "raw_data_snippet": "Source: Pier2Pier"
        }

    system_eta_standardized = standardize_date(request.system_eta)

    # First pass: extract live ETA
    ai_result = await parse_tracking_data(
        scrape_data["raw_data"], request.carrier,
        system_eta=system_eta_standardized,
        live_eta="Extracting...", holidays_info="Calculating..."
    )
    live_eta = standardize_date(ai_result.get("latest_date", "N/A"))
    co2 = ai_result.get("co2", "N/A")
    eta_changed = not dates_are_equal(request.system_eta, live_eta)

    # If ETA changed: enrich with holiday context and re-run AI
    holidays_info = "No holidays between dates"
    if eta_changed:
        start_date, end_date = get_date_range(request.system_eta, live_eta)
        if start_date and end_date:
            holidays = get_holidays_between_dates(start_date, end_date)
            holidays_info = format_holidays_for_summary(holidays)
            ai_result = await parse_tracking_data(
                scrape_data["raw_data"], request.carrier,
                system_eta=system_eta_standardized,
                live_eta=live_eta, holidays_info=holidays_info
            )

    return {
        "tracking_number": request.number,
        "carrier": request.carrier,
        "status": ai_result.get("status"),
        "live_eta": live_eta,
        "co2": co2,
        "eta_changed": eta_changed,
        "smart_summary": ai_result.get("summary"),
        "raw_data_snippet": "Source: Pier2Pier"
    }
