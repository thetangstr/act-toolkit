"""The booking system interface used by the desk."""

from typing import Literal, NotRequired, Protocol, TypedDict


class Service(TypedDict):
    id: str
    name: str
    minutes: int
    price_cents: int
    currency: str
    staff: list[str]
    staff_names: NotRequired[dict[str, str]]


class Slot(TypedDict):
    service: str
    staff: str
    start: str  # ISO 8601 with an offset


class Customer(TypedDict):
    id: str
    name: str
    email: str
    phone: str


class Booking(Slot):
    reference: str
    end: str
    customer: str
    live: bool


AdapterErrorCode = Literal[
    "unavailable", "conflict", "not_found", "rejected", "busy", "email_required", "ambiguous_customer"
]


class AdapterError(Exception):
    """For `unavailable`, the outcome is unknown or the system is busy; nothing may be assumed written.

    The desk reconciles by marker and re-quotes. A `busy` error means the
    current request was held before dispatch and can carry a retry delay.
    `ambiguous_customer` means more than one customer has the contact, so
    `find_customer` binds none of them; the desk refuses with `customer_not_found`.
    """

    def __init__(self, code: AdapterErrorCode, *, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class Adapter(Protocol):
    """Optionally also `find_customer_by_phone(phone, ignoring=())`: the one customer with that number, leaving out
    the native IDs in `ignoring` (customers a guest desk made at quote), else None; `ambiguous_customer` if several.
    A guest desk with `customers: "create"` requires it."""

    def services(self) -> list[Service]: ...

    def open_times(
        self, service: str, staff: str | None, days: list[str], ignoring: str | None = None
    ) -> list[Slot]: ...

    def find_customer(self, contact: dict) -> Customer | None: ...

    def create_customer(self, details: dict) -> Customer: ...

    def customer_bookings(self, customer_id: str) -> list[Booking]: ...

    def book(self, slot: Slot, customer_id: str, marker: str) -> Booking: ...

    def find_by_marker(self, marker: str) -> Booking | None: ...

    def move(self, reference: str, slot: Slot) -> Booking: ...

    def cancel(self, reference: str) -> None: ...

    def get(self, reference: str) -> Booking | None: ...
