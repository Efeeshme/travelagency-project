# flights/services.py
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from django.conf import settings


def iso8601_duration_to_hm(d: str) -> str:
    """PT2H35M -> '2h 35m'. Duffel də Amadeus kimi ISO 8601 duration göndərir."""
    if not d:
        return ""
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", d)
    if not m:
        return d
    days = int(m.group(1) or 0)
    h = int(m.group(2) or 0) + days * 24
    mins = int(m.group(3) or 0)
    if not h and not mins:
        return d
    return f"{h}h {mins:02d}m"


def hhmm_from_iso(dt: str) -> str:
    if not dt:
        return ""
    return dt[11:16] if len(dt) >= 16 else dt


def day_offset(dep_iso: str, arr_iso: str) -> int:
    if not dep_iso or not arr_iso or len(dep_iso) < 10 or len(arr_iso) < 10:
        return 0
    try:
        dep_d = date.fromisoformat(dep_iso[:10])
        arr_d = date.fromisoformat(arr_iso[:10])
    except ValueError:
        return 0
    return (arr_d - dep_d).days


class DuffelService:
    """
    Duffel Flights API — yalnız axtarış (offer_requests → offers).
    Sifariş/bilet yaratma (orders) istifadə olunmur: qiymət WhatsApp üzərindən verilir.

    Auth: statik Bearer token (duffel_test_... / duffel_live_...).
    Test və production eyni base URL-ə gedir — fərq yalnız token prefiksindədir.
    """

    BASE_URL = "https://api.duffel.com"
    OFFER_REQUESTS_URL = f"{BASE_URL}/air/offer_requests"
    API_VERSION = "v2"

    def __init__(self) -> None:
        self.api_key = (getattr(settings, "DUFFEL_API_KEY", "") or "").strip()

    def credentials_present(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Duffel-Version": self.API_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def search_offers(
        self,
        origin: str,
        destination: str,
        departure_date: str,
        return_date: Optional[str],
        adults: int,
        max_results: int = 10,
        cabin_class: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.credentials_present():
            raise ValueError("DUFFEL_API_KEY missing")

        slices: List[Dict[str, str]] = [
            {
                "origin": origin,
                "destination": destination,
                "departure_date": departure_date,
            }
        ]
        if return_date:
            slices.append(
                {
                    "origin": destination,
                    "destination": origin,
                    "departure_date": return_date,
                }
            )

        body: Dict[str, Any] = {
            "data": {
                "slices": slices,
                "passengers": [{"type": "adult"} for _ in range(max(1, adults))],
            }
        }
        if cabin_class:
            body["data"]["cabin_class"] = cabin_class

        r = requests.post(
            self.OFFER_REQUESTS_URL,
            headers=self._headers(),
            json=body,
            params={"return_offers": "true", "supplier_timeout": 20000},
            timeout=30,
        )
        r.raise_for_status()
        payload = r.json()
        payload["_max_results"] = max_results
        return payload

    def normalize_offers(self, duffel_payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        data = duffel_payload.get("data") or {}
        raw_offers = data.get("offers") or []
        max_results = int(duffel_payload.get("_max_results") or 10)

        offers_out: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple] = set()

        for offer in raw_offers:
            slices = offer.get("slices") or []
            if not slices:
                continue

            out_itin = self._normalize_slice(slices[0])
            in_itin = self._normalize_slice(slices[1]) if len(slices) > 1 else None

            # Codeshare dedupe: operating carrier + dep_at + origin + destination
            first_seg = out_itin["segments"][0] if out_itin["segments"] else {}
            op_key = (
                first_seg.get("operating_carrier", ""),
                first_seg.get("flight_number", ""),
                out_itin["dep_at"],
                out_itin["origin"],
                out_itin["destination"],
            )
            if op_key in seen_keys:
                continue
            seen_keys.add(op_key)

            offers_out.append(
                {
                    "id": offer.get("id", ""),
                    "outbound": out_itin,
                    "inbound": in_itin,
                }
            )
            if len(offers_out) >= max_results:
                break

        return offers_out

    def _normalize_slice(self, sl: Dict[str, Any]) -> Dict[str, Any]:
        segs = sl.get("segments") or []
        if not segs:
            return {
                "origin": "",
                "destination": "",
                "dep": "",
                "arr": "",
                "dep_at": "",
                "arr_at": "",
                "arr_day_offset": 0,
                "duration": iso8601_duration_to_hm(sl.get("duration", "")),
                "stops": 0,
                "segments": [],
            }

        first, last = segs[0], segs[-1]
        origin = (first.get("origin") or {}).get("iata_code", "")
        destination = (last.get("destination") or {}).get("iata_code", "")
        dep_iso = first.get("departing_at", "") or ""
        arr_iso = last.get("arriving_at", "") or ""

        segments_out: List[Dict[str, Any]] = []
        for s in segs:
            mk = s.get("marketing_carrier") or {}
            op = s.get("operating_carrier") or mk

            mk_code = mk.get("iata_code", "") or ""
            op_code = op.get("iata_code", "") or mk_code
            op_name = op.get("name", "") or mk.get("name", "") or op_code

            fnum = (
                s.get("operating_carrier_flight_number")
                or s.get("marketing_carrier_flight_number")
                or ""
            )
            flight_number = f"{op_code}{fnum}" if op_code and fnum else (fnum or "")

            aircraft = (s.get("aircraft") or {}).get("name", "") or ""

            dep_s_iso = s.get("departing_at", "") or ""
            arr_s_iso = s.get("arriving_at", "") or ""

            segments_out.append(
                {
                    "carrier_code": mk_code,
                    "carrier_name": mk.get("name", "") or mk_code,
                    "operating_carrier": op_code,
                    "operating_carrier_name": op_name,
                    "flight_number": flight_number,
                    "aircraft_code": aircraft,
                    "departure_airport": (s.get("origin") or {}).get("iata_code", ""),
                    "arrival_airport": (s.get("destination") or {}).get(
                        "iata_code", ""
                    ),
                    "departure_time": hhmm_from_iso(dep_s_iso),
                    "arrival_time": hhmm_from_iso(arr_s_iso),
                    "departure_at": dep_s_iso,
                    "arrival_at": arr_s_iso,
                    "arr_day_offset": day_offset(dep_s_iso, arr_s_iso),
                    "duration": iso8601_duration_to_hm(s.get("duration", "") or ""),
                }
            )

        return {
            "origin": origin,
            "destination": destination,
            "dep": hhmm_from_iso(dep_iso),
            "arr": hhmm_from_iso(arr_iso),
            "dep_at": dep_iso,
            "arr_at": arr_iso,
            "arr_day_offset": day_offset(dep_iso, arr_iso),
            "duration": iso8601_duration_to_hm(sl.get("duration", "") or ""),
            "stops": max(0, len(segs) - 1),
            "segments": segments_out,
        }
