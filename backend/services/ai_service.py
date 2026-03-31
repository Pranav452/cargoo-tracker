import os
import json
from datetime import datetime
from openai import AsyncOpenAI
from dotenv import load_dotenv

load_dotenv()

client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

SYSTEM_PROMPT = """
You are a Logistics Data Auditor.
Your job is to extract the **ESTIMATED ARRIVAL DATE** at the **FINAL DESTINATION**.

CURRENT DATE: {{CURRENT_DATE}}

RULES:
1. **Find the Date:** Look for "ETA", "Arrival", "Discharge" at the final destination (e.g., Antwerp, Le Havre).
2. **Format:** DD-MMM-YYYY (e.g., 15-Jan-2026).
3. **Status Logic (Strict):**
   - If the Date is in the FUTURE -> "In Transit"
   - If the Date is in the PAST -> "Arrived"
   - If you see "Delivered" -> "Delivered"
4. **Summary:**
   - Keep it under 10 words.
   - Example: "Arrived at Antwerp on 12-Dec-2025."
   - Example: "In Transit. ETA Antwerp: 15-Jan-2026."

JSON OUTPUT:
{
  "latest_date": "string",
  "status": "string",
  "summary": "string"
}
"""

AIR_SYSTEM_PROMPT = """
You are an Air Cargo Tracking Auditor.
Your job is to extract the SCHEDULED or ACTUAL ARRIVAL DATE at the FINAL DESTINATION from air waybill (AWB) tracking data.

CURRENT DATE: {{CURRENT_DATE}}

The data comes from pier2pier's AWB_Crawler page and contains:
- A status line (e.g. "Your shipment is in transit", "ready for pickup", "arrived")
- A flight plan showing origin → destination, departure date → arrival date/time
- A tracking history with events like "Shipment arrived", "Shipment departed", "Shipment received from flight"

RULES:
1. **Find the Final Arrival Date:**
   - From the flight plan, use the arrival date at the FINAL destination (rightmost airport).
   - From tracking history, look for the most recent "Shipment arrived" at the final destination.
   - Format: DD-MMM-YYYY (e.g., 31-Mar-2026).

2. **Status Logic (Strict):**
   - "Your shipment is in transit" or "We will notify you" → "In Transit"
   - "ready for pickup" or "Shipment arrived" at final destination in the PAST → "Arrived"
   - "Delivered" → "Delivered"
   - If arrival date is in the FUTURE → "In Transit"
   - If arrival date is in the PAST → "Arrived"

3. **Summary** (under 12 words):
   - Include origin → destination airport codes and date.
   - Example: "In Transit. MAA → LIL via AUH. ETA 31-Mar-2026."
   - Example: "Arrived at LIL on 31-Mar-2026."

JSON OUTPUT:
{
  "latest_date": "string",
  "status": "string",
  "summary": "string"
}
"""

async def parse_tracking_data(raw_text: str, carrier: str, system_eta: str = "N/A", live_eta: str = "N/A", holidays_info: str = "No holidays between dates", mode: str = "sea"):
    """
    Parse tracking data with AI and generate client-ready summaries.

    Args:
        raw_text: Raw tracking data from website/API
        carrier: Carrier name (use "AIR" for air shipments)
        mode: "sea" or "air" — selects the appropriate AI prompt
        system_eta, live_eta, holidays_info: kept for backward compatibility

    Returns:
        Dict with latest_date, status, co2, and summary
    """
    try:
        # Basic check to avoid wasting tokens on empty data
        if not raw_text or len(raw_text) < 50:
             return {"latest_date": "N/A", "status": "Error", "summary": "No data extracted.", "co2": "N/A"}

        today = datetime.now().strftime("%d-%b-%Y")
        base_prompt = AIR_SYSTEM_PROMPT if mode == "air" else SYSTEM_PROMPT
        final_prompt = base_prompt.replace("{{CURRENT_DATE}}", today)

        response = await client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": final_prompt},
                {"role": "user", "content": f"Carrier: {carrier}\n\nRaw Data:\n{raw_text[:8000] if mode == 'air' else raw_text[:4000]}"}
            ],
            response_format={"type": "json_object"},
            temperature=0
        )
        result = json.loads(response.choices[0].message.content)
        
        # Ensure co2 field exists for backward compatibility
        if "co2" not in result:
            result["co2"] = "N/A"
        
        return result
    except Exception as e:
        print(f"   ⚠️ AI Error: {e}")
        return {
            "latest_date": "Error", 
            "status": "AI Failed", 
            "co2": "N/A",
            "summary": "Error."
        }

async def extract_air_tracking_from_image(base64_image: str) -> dict:
    """
    Use GPT-4o vision to read air tracking data from pier2pier's AWB result image.
    The page renders tracking info as a PNG screenshot — no HTML text is available.
    """
    today = datetime.now().strftime("%d-%b-%Y")
    print("   🤖 Reading air tracking image with GPT-4o vision...")
    try:
        response = await client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"""You are an Air Cargo Tracking Auditor. Today is {today}.
Read this pier2pier AWB tracking screenshot and extract:
1. Status (e.g. "In Transit", "Arrived", "Delivered", "Ready for Pickup")
2. Origin airport code and city (e.g. MAA / Chennai)
3. Destination airport code and city (e.g. LIL / Lille)
4. Via/stop airports if any (e.g. AUH)
5. Scheduled arrival date at final destination (format DD-MMM-YYYY)
6. Any key info from the tracking history (last event and date)

Rules:
- If arrival date is in the FUTURE → status = "In Transit"
- If arrival date is in the PAST → status = "Arrived"
- If page says "ready for pickup" → status = "Ready for Pickup"

Return ONLY valid JSON:
{{
  "latest_date": "DD-MMM-YYYY or N/A",
  "status": "In Transit / Arrived / Ready for Pickup / Not Found",
  "summary": "short summary under 15 words, e.g. In Transit. MAA→LIL via AUH. ETA 31-Mar-2026.",
  "origin": "MAA",
  "destination": "LIL",
  "via": "AUH or N/A"
}}"""
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{base64_image}",
                                "detail": "high"
                            }
                        }
                    ]
                }
            ],
            response_format={"type": "json_object"},
            max_tokens=400
        )
        result = json.loads(response.choices[0].message.content)
        print(f"   ✅ Vision result: {result}")
        return result
    except Exception as e:
        print(f"   ❌ Vision Error: {e}")
        return {"latest_date": "N/A", "status": "Error", "summary": "Vision extraction failed.", "origin": "N/A", "destination": "N/A", "via": "N/A"}


async def solve_captcha_image(base64_image: str):
    print("   🤖 Asking GPT-4o to solve CAPTCHA...")
    try:
        response = await client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is the text in this captcha? Return ONLY the text."},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{base64_image}"
                            }
                        }
                    ]
                }
            ],
            max_tokens=10
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        print(f"   ❌ Vision Error: {e}")
        return None
