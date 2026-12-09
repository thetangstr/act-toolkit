"""Customer-facing booking terms and their approval fingerprint."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from actdesk.adapter import Service, Slot
from actdesk.settings import Settings


APPROVAL_MINUTES = 10


def display_price(terms: dict) -> str:
    cents, currency = terms["total_cents"], terms["currency"]
    amount = f"{abs(cents) // 100}.{abs(cents) % 100:02d}"
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$"}.get(currency.upper())
    label = f"{symbol}{amount}" if symbol else f"{amount} {currency}".rstrip()
    return f"-{label}" if cents < 0 else label


def _local_label(instant: datetime, *, year: bool = False) -> str:
    hour = instant.hour % 12 or 12
    period = "AM" if instant.hour < 12 else "PM"
    year_label = f", {instant.year}" if year else ""
    label = f"{instant:%A, %B} {instant.day}{year_label}, {hour}:{instant.minute:02d} {period}"
    if instant.utcoffset() != instant.replace(fold=1 - instant.fold).utcoffset():
        label += f" (UTC{instant:%z})"
    return label


def build_terms(
    kind: Literal["book", "change", "cancel"], service: Service, slots: list[Slot],
    party: int, settings: Settings, extra: dict | None = None,
) -> dict:
    zone = ZoneInfo(settings.zone)
    start = datetime.fromisoformat(slots[0]["start"]).astimezone(UTC)
    minutes = service["minutes"]
    end = start + timedelta(minutes=minutes)
    start_local = start.astimezone(zone)
    names = {**service.get("staff_names", {}), **settings.staff_names}
    return {
        "kind": kind, "service_name": settings.services_wording.get(service["id"], service["name"]),
        "start_local": _local_label(start_local, year=True),
        "start": start_local.isoformat(), "currency": service["currency"],
        "end_local": _local_label(end.astimezone(zone)),
        "zone": settings.zone, "minutes": minutes, "party": party,
        "total_cents": service["price_cents"] * party, "due_now_cents": 0,
        "payment_text": settings.payment_text, "cancellation_rule": settings.rules_text,
        "staff": [slot["staff"] for slot in slots],
        "staff_names": [names.get(slot["staff"], "your provider") for slot in slots],
        "approval_minutes": settings.quote_expiry_minutes,
        "extra": {} if extra is None else extra,
    }


def fingerprint(terms: dict) -> str:
    canonical = json.dumps(terms, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
