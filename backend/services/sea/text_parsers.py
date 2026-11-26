"""Deterministic fallbacks that read the visible page text when vision extraction
is unavailable (e.g. OpenAI quota exhausted). Same output schema as the vision prompt."""
import re
from datetime import date
from typing import Optional


def _lines(text: str):
    return [l.strip() for l in text.splitlines() if l.strip()]


def _after(lines, label: str) -> Optional[str]:
    for i, l in enumerate(lines):
        if l.lower() == label.lower() and i + 1 < len(lines):
            return lines[i + 1]
    return None


def _dmy_to_iso(s: Optional[str]) -> Optional[str]:
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s or "")
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def _status(eta_iso: Optional[str], departed: bool) -> str:
    if eta_iso and eta_iso < date.today().isoformat():
        return "Arrived"
    return "In Transit" if departed else "At Origin"


def parse_msc(text: str, number: str) -> dict:
    L = _lines(text)
    if number not in text.upper() or "POD ETA" not in text.upper():
        return {"found": False}
    eta = _dmy_to_iso(_after(L, "POD ETA"))
    latest = _after(L, "Latest move")
    pol, pod = _after(L, "Port of Load"), _after(L, "Port of Discharge")
    departed = bool(latest and pol and latest.split(",")[0].upper() not in pol.upper())
    st = _status(eta, departed)
    return {
        "found": True, "status": st, "live_eta": eta, "eta_is_actual": False,
        "vessel": None, "voyage": None, "pol": pol, "pod": pod, "events": [], "co2": None,
        "summary": " ".join(filter(None, [f"Latest move {latest}." if latest else "", f"ETA {pod} {eta}." if eta else ""])),
    }


def parse_cosco(text: str, number: str) -> dict:
    L = _lines(text)
    if number not in text.upper():
        return {"found": False}
    eta = None
    for i, l in enumerate(L):
        if l.lower() == "last pod eta" and i > 0:
            m = re.search(r"(\d{4}-\d{2}-\d{2})", L[i - 1])
            eta = m[1] if m else None
    events = []
    raw = [l for l in text.splitlines() if l.strip()]
    start = next((i for i, l in enumerate(raw) if l.strip().startswith("Dynamic Node")), None)
    if start is not None:
        i = start + 1
        while i + 2 < len(raw) + 1 and i + 1 < len(raw):
            desc, when = raw[i].strip(), raw[i + 1].strip()
            m = re.match(r"(\d{4}-\d{2}-\d{2})", when)
            if not m:
                break
            loc = raw[i + 2].strip().split("	")[0].strip() if i + 2 < len(raw) and "	" in raw[i + 2] else ""
            events.append({"date": m[1], "location": loc, "description": desc})
            i += 3 if loc else 2
    departed = any("departure" in e["description"].lower() for e in events)
    last = events[-1] if events else None
    return {
        "found": True, "status": _status(eta, departed), "live_eta": eta, "eta_is_actual": False,
        "vessel": None, "voyage": None, "pol": None, "pod": None, "events": events, "co2": None,
        "summary": " ".join(filter(None, [
            f"{last['description']} at {last['location']} ({last['date']})." if last else "",
            f"Last POD ETA {eta}." if eta else "",
        ])),
    }


PARSERS = {"MSC": parse_msc, "COSCO": parse_cosco}
