"""Adapter for the Shopmonkey v3 REST API, built from its public docs (read 2026-12-07).

Shopmonkey documents no availability or bay endpoint and runs no conflict
check, so open times are derived here from configured shop hours, a bay count
and the appointments Shopmonkey returns. See shopmonkey.md.
"""

import json
import os
import time as clock
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from http.client import HTTPException
from math import isfinite
from pathlib import Path
from tempfile import gettempdir
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from actdesk.adapter import AdapterError, Booking, Customer, Service, Slot
from actdesk.adapters.easy_appointments import _locked_file, _NoRedirects

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PAGE = 100


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _digits(value) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


def _positive(value, name):
    value = float(value)
    if not isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return value


class Shopmonkey:
    def __init__(self, settings: dict):
        token_env = settings["token_env"]
        token = os.environ.get(token_env, "")
        if not token:
            raise ValueError(f"Set the Shopmonkey API key in the {token_env} environment variable")
        url = settings.get("base_url", "https://api.shopmonkey.cloud").rstrip("/")
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment
                or (parsed.scheme != "https" and parsed.hostname not in ("127.0.0.1", "::1"))):
            raise ValueError("Shopmonkey base_url must use HTTPS outside loopback")
        self._url = f"{url}/v3"
        self._headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self._zone = ZoneInfo(settings["zone"])
        self._location = settings.get("location_id")
        bays = settings.get("bays", 1)
        if type(bays) is not int or bays < 1:
            raise ValueError("bays must be a positive integer")
        self._bays = {f"bay-{n}": f"Bay {n}" for n in range(1, bays + 1)}
        self._hours = {WEEKDAYS.index(day): tuple(map(time.fromisoformat, span))
                       for day, span in settings["hours"].items()}
        self._step = timedelta(minutes=_positive(settings.get("slot_minutes", 30), "slot_minutes"))
        self._minutes = {str(key): int(value) for key, value in settings["service_minutes"].items()}
        self._currency = settings.get("currency", "USD")
        self._color = settings.get("color", "blue")
        self._cancel_note = settings.get("cancellation_note", "Cancelled by the customer through the booking desk.")
        self.timeout_seconds = _positive(settings.get("timeout_seconds", 15), "timeout_seconds")
        self._lock_wait = _positive(settings.get("lock_wait_seconds", 10), "lock_wait_seconds")
        self._marker_pages = settings.get("marker_search_pages", 10)
        if type(self._marker_pages) is not int or self._marker_pages < 1:
            raise ValueError("marker_search_pages must be a positive integer")
        self.customer_scope = sha256(f"{url}|{self._location or ''}".encode()).hexdigest()
        self._lock_file = Path(settings.get("lock_file")
                               or f"{gettempdir()}/actdesk-shopmonkey-{self.customer_scope}.lock").absolute()
        self._opener = build_opener(ProxyHandler({}), _NoRedirects())
        self._cache = (0.0, None)

    @contextmanager
    def confirm_scope(self):
        """Serialise the desk's check-then-write across processes on this host."""
        with _locked_file(self._lock_file, clock.monotonic() + self._lock_wait):
            yield

    def _request(self, method: str, path: str, body: dict | None = None, **query) -> dict:
        suffix = f"?{urlencode(query)}" if query else ""
        request = Request(f"{self._url}/{path}{suffix}", method=method, headers=self._headers,
                          data=json.dumps(body).encode() if body is not None else None)
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                payload = json.load(response)
        except HTTPError as error:
            status, retry = error.code, error.headers.get("Retry-After", "")
            error.close()
            if status == 429:
                raise AdapterError("busy", retry_after=max(1, int(retry)) if retry.isdigit() else 60) from None
            code = "unavailable" if status >= 500 or status == 408 else {404: "not_found"}.get(status, "rejected")
            raise AdapterError(code) from None
        except (OSError, HTTPException, ValueError):
            raise AdapterError("unavailable") from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise AdapterError("unavailable")
        return payload

    def _rows(self, method, path, body=None, pages=None, spent="unavailable"):
        skip = 0
        while True:
            if pages is not None:
                if pages == 0:  # Out of budget before the end: the answer is unknown.
                    raise AdapterError(spent)
                pages -= 1
            if method == "GET":
                payload = self._request("GET", path, limit=PAGE, skip=skip)
            else:
                payload = self._request("POST", path, {**body, "limit": PAGE, "skip": skip})
            rows = payload.get("data")
            if not isinstance(rows, list):
                raise AdapterError("unavailable")
            yield from rows
            skip += len(rows)
            if not rows or not (payload.get("meta") or {}).get("hasMore", len(rows) == PAGE):
                return

    def _appointments(self, where: dict, pages=None):
        # Desk bookings have no technician; the docs don't say whether search returns unassigned rows by default.
        return self._rows("POST", "appointment/search", {"where": {**where, "includeUnassigned": True},
                                                          "orderBy": {"startDate": "asc"}}, pages)

    def _lookup(self, path):
        try:
            return self._request("GET", path)["data"]
        except AdapterError as error:
            if error.code == "not_found":
                return None
            raise

    def _catalog(self, *, fresh=False) -> dict[str, Service]:
        expires, catalog = self._cache
        if fresh or catalog is None or clock.monotonic() >= expires:
            catalog = {}
            for row in self._rows("GET", "canned_service"):
                key = str(row.get("id"))
                if (key in self._minutes and row.get("bookable") and not row.get("deleted")
                        and type(row.get("totalCents")) is int
                        and self._location in (None, row.get("locationId"))):
                    catalog[key] = {
                        "id": key, "name": row.get("name") or "", "minutes": self._minutes[key],
                        "price_cents": row["totalCents"], "currency": self._currency,
                        "staff": list(self._bays), "staff_names": dict(self._bays),
                    }
            self._cache = (clock.monotonic() + 60, catalog)
        return catalog

    def services(self) -> list[Service]:
        return deepcopy(list(self._catalog(fresh=True).values()))

    def _mine(self, row) -> bool:
        return self._location in (None, row.get("locationId"))

    def _live(self, row) -> bool:
        return self._mine(row) and not (row.get("cancellationNote") or "").strip()

    @staticmethod
    def _tag(row, name) -> str:
        prefix = f"act-{name}: "
        return next((line[len(prefix):] for line in (row.get("note") or "").splitlines()
                     if line.startswith(prefix)), "")

    @staticmethod
    def _note(note, bay, service) -> str:
        kept = [line for line in (note or "").splitlines() if not line.startswith(("act-bay: ", "act-service: "))]
        return "\n".join([*kept, f"act-bay: {bay}", f"act-service: {service}"])

    @staticmethod
    def _instant(value) -> datetime:
        try:
            moment = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            raise AdapterError("unavailable") from None
        if moment.utcoffset() is None:
            raise AdapterError("unavailable")
        return moment

    def _span(self, row) -> tuple[datetime, datetime]:
        # A row without endDate (all-day rows may have none) blocks one slot length from its start.
        start = self._instant(row.get("startDate"))
        return start, self._instant(row["endDate"]) if row.get("endDate") else start + self._step

    def open_times(
        self, service: str, staff: str | None, days: list[str], ignoring: str | None = None
    ) -> list[Slot]:
        info = self._catalog().get(service)
        if info is None or not days:
            return []
        dates = sorted({date.fromisoformat(day) for day in days})
        begin = datetime.combine(dates[0], time.min, self._zone)
        end = datetime.combine(dates[-1] + timedelta(days=1), time.min, self._zone)
        busy = [
            (*self._span(row), self._tag(row, "bay"))
            for row in self._appointments({"startDate": {"lte": _utc(end)}, "endDate": {"gte": _utc(begin)}})
            if self._live(row) and str(row["id"]) != ignoring
        ]
        duration, now, slots = timedelta(minutes=info["minutes"]), datetime.now(UTC), []
        for day in dates:
            if day.weekday() not in self._hours:
                continue
            opens, closes = self._hours[day.weekday()]
            start, close = (datetime.combine(day, moment, self._zone) for moment in (opens, closes))
            while start + duration <= close:
                stop = start + duration
                overlapping = [row for row in busy if row[0] < stop and start < row[1]]
                # Every appointment takes a bay; one without a known bay tag takes an unnamed one.
                points = [start, *(row[0] for row in overlapping if row[0] > start)]
                peak = max((sum(1 for row in overlapping if row[0] <= point < row[1]) for point in points), default=0)
                if start >= now and peak < len(self._bays):
                    taken = {row[2] for row in overlapping}
                    slots.extend({"service": service, "staff": bay, "start": start.isoformat()}
                                 for bay in self._bays if staff in (None, bay) and bay not in taken)
                start += self._step
        return slots

    @staticmethod
    def _customer(row) -> Customer:
        def primary(items, field):
            items = sorted(items or [], key=lambda item: not item.get("primary"))
            return items[0].get(field) or "" if items else ""

        name = " ".join(filter(None, (row.get("firstName"), row.get("lastName")))) or row.get("companyName") or ""
        return {"id": str(row["id"]), "name": name, "email": primary(row.get("emails"), "email"),
                "phone": primary(row.get("phoneNumbers"), "number")}

    @staticmethod
    def _contact(contact) -> tuple[str, str]:
        email, phone = (contact.get("email") or "").strip(), (contact.get("phone") or "").strip()
        if not email and not _digits(phone):
            raise AdapterError("email_required")
        return email, phone

    @staticmethod
    def _matches(row, email, phone) -> bool:
        if not row or row.get("deleted"):
            return False
        if email:
            return any((item.get("email") or "").casefold() == email.casefold() for item in row.get("emails") or [])
        return any(_digits(item.get("number")) == _digits(phone) for item in row.get("phoneNumbers") or [])

    def find_customer(self, contact: dict, ignoring=()) -> Customer | None:
        email, phone = self._contact(contact)
        # Anyone can add a customer with a number at quote, so read every page; too many pages match none.
        rows = (self._request("POST", "customer/email/search", {"emails": [email]})["data"] if email
                else self._rows("POST", "customer/phone_number/search", {"phoneNumbers": [phone]},
                                self._marker_pages, "ambiguous_customer"))
        matches = {str(row["id"]): row for row in rows or []
                   if self._matches(row, email, phone) and str(row["id"]) not in ignoring}
        if len(matches) > 1:  # Shopmonkey allows shared emails and phones; binding one could expose another's bookings.
            raise AdapterError("ambiguous_customer")
        return self._customer(next(iter(matches.values()))) if matches else None

    def find_customer_by_phone(self, phone: str, ignoring=()) -> Customer | None:
        return self.find_customer({"phone": phone}, ignoring)

    def customer_matches(self, native_id, contact) -> bool:
        email, phone = self._contact(contact)
        return self._matches(self._lookup(f"customer/{quote(str(native_id), safe='')}"), email, phone)

    def create_customer(self, details: dict) -> Customer:
        email, phone = self._contact(details)
        first, last = ((details.get("name") or "").strip().split(maxsplit=1) + ["", ""])[:2]
        body = {"customerType": "Customer", "firstName": first, "lastName": last,
                "emails": [{"email": email, "primary": True}] if email else [],
                "phoneNumbers": [{"number": phone, "primary": True}] if phone else []}
        if self._location:
            body["locationId"] = self._location
        return self._customer(self._request("POST", "customer", body)["data"])

    def _booking(self, row) -> Booking:
        bay = self._tag(row, "bay")
        service = self._tag(row, "service") or next(
            (key for key, info in self._catalog().items() if info["name"].casefold() == (row.get("name") or "").casefold()), "")
        start, end = self._span(row)
        return {
            "reference": str(row["id"]), "service": service, "staff": bay if bay in self._bays else "",
            "start": start.astimezone(self._zone).isoformat(), "end": end.astimezone(self._zone).isoformat(),
            "customer": str(row.get("customerId") or ""), "live": self._live(row),
        }

    def customer_bookings(self, customer_id: str) -> list[Booking]:
        return [self._booking(row) for row in self._appointments({"customerId": customer_id})
                if self._live(row) and str(row.get("customerId")) == customer_id]

    def _require_open(self, slot: Slot, ignoring: str | None = None):
        try:
            start = datetime.fromisoformat(slot["start"])
            if start.utcoffset() is None:
                raise ValueError
            start = start.astimezone(self._zone)
        except (TypeError, ValueError):
            raise AdapterError("rejected") from None
        info = self._catalog(fresh=True).get(slot["service"])
        if info is None or {**slot, "start": start.isoformat()} not in self.open_times(
                slot["service"], slot["staff"], [start.date().isoformat()], ignoring):
            raise AdapterError("conflict")
        return info, start, start + timedelta(minutes=info["minutes"])

    def _vehicle(self, customer_id):
        try:
            rows = [row for row in self._rows("GET", f"customer/{quote(customer_id, safe='')}/vehicle")
                    if not row.get("deleted")]
        except AdapterError:
            return None
        return rows[0]["id"] if len(rows) == 1 else None

    def book(self, slot: Slot, customer_id: str, marker: str) -> Booking:
        vehicle = self._vehicle(customer_id)  # Before the recheck, so the search is the last read before the write.
        info, start, end = self._require_open(slot)
        body = {"name": info["name"], "color": self._color, "customerId": customer_id,
                "startDate": _utc(start), "endDate": _utc(end), "note": self._note(marker, slot["staff"], info["id"])}
        if vehicle:
            body["vehicleId"] = vehicle
        return self._booking(self._request("POST", "appointment", body)["data"])

    def find_by_marker(self, marker: str) -> Booking | None:
        # Search filters only by customer, order, technician and dates, so scan from yesterday on,
        # at most marker_search_pages pages; running out first raises unavailable, never "not found".
        since = _utc(datetime.now(UTC) - timedelta(days=1))
        rows = self._appointments({"startDate": {"gte": since}}, self._marker_pages)
        return next((self._booking(row) for row in rows
                     if self._mine(row) and (row.get("note") or "").splitlines()[:1] == [marker]), None)

    def _appointment(self, reference: str):
        row = self._lookup(f"appointment/{quote(reference, safe='')}")
        return row if row is not None and self._mine(row) else None

    def move(self, reference: str, slot: Slot) -> Booking:
        current = self._appointment(reference)
        if current is None or not self._live(current):
            raise AdapterError("not_found")
        info, start, end = self._require_open(slot, ignoring=reference)
        return self._booking(self._request("PUT", f"appointment/{quote(reference, safe='')}", {
            "name": info["name"], "startDate": _utc(start), "endDate": _utc(end),
            "note": self._note(current.get("note"), slot["staff"], info["id"]),
        })["data"])

    def cancel(self, reference: str) -> None:
        # DELETE documents no retained record; cancellationNote is the documented "was canceled" field.
        current = self._appointment(reference)
        if current is None:
            raise AdapterError("not_found")
        if self._live(current):
            self._request("PUT", f"appointment/{quote(reference, safe='')}", {"cancellationNote": self._cancel_note})

    def get(self, reference: str) -> Booking | None:
        return self._booking(row) if (row := self._appointment(reference)) is not None else None
