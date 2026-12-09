"""An in-memory booking system with controllable failures."""

from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from itertools import count
from threading import RLock
from typing import Callable
from zoneinfo import ZoneInfo

from actdesk.adapter import AdapterError, AdapterErrorCode, Booking, Customer, Service, Slot


class FakeSystem:
    """Staff hours map each staff ID to a daily (opening, closing) HH:MM pair.

    Staff without hours are closed. The clock returns Unix seconds.
    """

    def __init__(
        self, services: list[Service], staff_hours: dict[str, tuple[str, str]],
        zone: str, clock: Callable[[], float],
    ):
        self._services = {service["id"]: service for service in services}
        self._hours = staff_hours
        self._zone = ZoneInfo(zone)
        self._clock = clock
        self._bookings: dict[str, Booking] = {}
        self._customers: dict[str, Customer] = {}
        self._markers: dict[str, str] = {}
        self._failures: dict[tuple[str, bool], tuple[AdapterErrorCode, int]] = {}
        self._booking_ids = count(1)
        self._customer_ids = count(1)
        self._lock = RLock()
        self.faults: set[str] = set()

    def fail_next(
        self, method: str, code: AdapterErrorCode, after_write: bool = False, *, skip: int = 0,
    ) -> None:
        if after_write and method not in {"create_customer", "book", "move", "cancel"}:
            raise ValueError("after_write requires a write method")
        if skip < 0:
            raise ValueError("skip must be non-negative")
        with self._lock:
            self._failures[method, after_write] = code, skip

    def _fail(self, method: str, after_write: bool = False) -> None:
        with self._lock:
            key = method, after_write
            failure = self._failures.get(key)
            if failure is None:
                return
            code, skip = failure
            if skip:
                self._failures[key] = code, skip - 1
                return
            del self._failures[key]
            raise AdapterError(code)

    def services(self) -> list[Service]:
        self._fail("services")
        return deepcopy(list(self._services.values()))

    def open_times(
        self, service: str, staff: str | None, days: list[str], ignoring: str | None = None
    ) -> list[Slot]:
        self._fail("open_times")
        with self._lock:
            return self._open_times(service, staff, days, ignoring)

    def _open_times(self, service: str, staff: str | None, days: list[str], ignoring: str | None) -> list[Slot]:
        info = self._services[service]
        duration = timedelta(minutes=info["minutes"])
        now = datetime.fromtimestamp(self._clock(), UTC)
        step = timedelta(minutes=15)
        slots: list[Slot] = []
        for provider in info["staff"]:
            if provider not in self._hours or (staff is not None and provider != staff):
                continue
            opening, closing = map(time.fromisoformat, self._hours[provider])
            busy = [
                (datetime.fromisoformat(booking["start"]), datetime.fromisoformat(booking["end"]))
                for reference, booking in self._bookings.items()
                if reference != ignoring and booking["staff"] == provider
            ]
            for day in map(date.fromisoformat, days):
                opens_at = datetime.combine(day, opening, self._zone)
                closes_at = datetime.combine(day, closing, self._zone).astimezone(UTC)
                first = opens_at.replace(second=0, microsecond=0)
                first += timedelta(minutes=-first.minute % 15)
                if first < opens_at:
                    first += step
                start = first.astimezone(UTC)
                while start + duration <= closes_at:
                    end = start + duration
                    if start >= now and not any(start < stop and begin < end for begin, stop in busy):
                        slots.append({"service": service, "staff": provider, "start": start.astimezone(self._zone).isoformat()})
                    start += step
        return slots

    def find_customer(self, contact: dict) -> Customer | None:
        self._fail("find_customer")
        field = "email" if contact.get("email") else "phone"
        value = contact.get(field, "").casefold()
        with self._lock:
            for customer in self._customers.values():
                if value and customer[field].casefold() == value:
                    return customer.copy()
        return None

    def find_customer_by_phone(self, phone: str, ignoring=()) -> Customer | None:
        self._fail("find_customer")
        with self._lock:
            return next((customer.copy() for customer in self._customers.values()
                         if phone and customer["phone"] == phone and customer["id"] not in ignoring), None)

    def create_customer(self, details: dict) -> Customer:
        with self._lock:
            self._fail("create_customer")
            customer: Customer = {
                "id": f"C{next(self._customer_ids)}", "name": details.get("name", ""),
                "email": details.get("email", ""), "phone": details.get("phone", ""),
            }
            self._customers[customer["id"]] = customer
            self._fail("create_customer", after_write=True)
            return customer.copy()

    def customer_bookings(self, customer_id: str) -> list[Booking]:
        self._fail("customer_bookings")
        with self._lock:
            return [
                booking.copy() for booking in self._bookings.values()
                if booking["customer"] == customer_id and booking["live"]
            ]

    def _booking(self, slot: Slot, customer_id: str, reference: str) -> Booking:
        start = datetime.fromisoformat(slot["start"]).astimezone(UTC)
        end = start + timedelta(minutes=self._services[slot["service"]]["minutes"])
        return {
            **slot, "reference": reference, "customer": customer_id,
            "end": end.astimezone(self._zone).isoformat(), "live": True,
        }

    def add_booking(self, slot: Slot, customer_id: str, marker: str | None = None) -> Booking:
        with self._lock:
            reference = f"B{next(self._booking_ids)}"
            booking = self._booking(slot, customer_id, reference)
            self._bookings[reference] = booking
            if marker is not None:
                self._markers[reference] = marker
            return booking.copy()

    def _require_open(self, slot: Slot, ignoring: str | None = None) -> None:
        start = datetime.fromisoformat(slot["start"]).astimezone(self._zone)
        open_slots = self._open_times(slot["service"], slot["staff"], [start.date().isoformat()], ignoring)
        if {**slot, "start": start.isoformat()} not in open_slots:
            raise AdapterError("conflict")

    def book(self, slot: Slot, customer_id: str, marker: str) -> Booking:
        with self._lock:
            self._fail("book")
            if "no_conflict_guard" not in self.faults:
                self._require_open(slot)
            booking = self.add_booking(slot, customer_id, marker)
            self._fail("book", after_write=True)
            return booking

    def find_by_marker(self, marker: str) -> Booking | None:
        self._fail("find_by_marker")
        with self._lock:
            for reference, saved_marker in self._markers.items():
                if saved_marker == marker:
                    return self._bookings[reference].copy()
        return None

    def move(self, reference: str, slot: Slot) -> Booking:
        with self._lock:
            self._fail("move")
            booking = self._bookings.get(reference)
            if booking is None or not booking["live"]:
                raise AdapterError("not_found")
            self._require_open(slot, ignoring=reference)
            moved = self._booking(slot, booking["customer"], reference)
            self._bookings[reference] = moved
            self._fail("move", after_write=True)
            return moved.copy()

    def cancel(self, reference: str) -> None:
        with self._lock:
            self._fail("cancel")
            if reference not in self._bookings:
                raise AdapterError("not_found")
            if "cancel_by_status" in self.faults:
                self._bookings[reference]["live"] = False
            else:
                del self._bookings[reference]
                self._markers.pop(reference, None)
            self._fail("cancel", after_write=True)

    def get(self, reference: str) -> Booking | None:
        self._fail("get")
        with self._lock:
            booking = self._bookings.get(reference)
            return booking.copy() if booking is not None else None
