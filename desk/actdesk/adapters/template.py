"""Copy this adapter, fill in the ten methods, then run actdesk.adaptertest.

AdapterError("unavailable") means the outcome is unknown or the system is busy.
In either case, nothing may be assumed written.

For a disposable test system, optionally implement `set_test_price(service, cents)`.
Set the service's native price to the requested integer cents and raise if the
update fails. actdesk.check calls the hook again to restore the original price.

For guest phone claims, implement `find_customer_by_phone(phone, ignoring=())`; a guest
desk with customers "create" refuses to start without it. Return the one customer with
that number, leaving out the native IDs in ignoring, or None; raise
AdapterError("ambiguous_customer") if several remain.
"""

from actdesk.adapter import Booking, Customer, Service, Slot


class TemplateAdapter:
    def __init__(self, settings: dict):
        self.settings = settings

    def services(self) -> list[Service]:
        """Return list[Service] with a stable string `id`, display `name`, duration in
        `minutes`, integer `price_cents`, `currency`, and `staff` as a list of
        provider IDs. An optional `staff_names` maps those IDs to display names.
        """
        raise NotImplementedError("not implemented")

    def open_times(
        self, service: str, staff: str | None, days: list[str], ignoring: str | None = None,
    ) -> list[Slot]:
        """Return list[Slot] with `service` and `staff` IDs and ISO 8601 `start` with an offset.

        Input days are local dates in the business zone. None for staff searches
        every eligible provider. Treat the booking named by ignoring as absent.
        """
        raise NotImplementedError("not implemented")

    def find_customer(self, contact: dict) -> Customer | None:
        """Match a desk contact by native contact details. Return Customer | None.

        The contact has `alias`, `name`, `email`, `phone` and `id` equal to `alias`.
        Return a Customer as described in create_customer.
        """
        raise NotImplementedError("not implemented")

    def create_customer(self, details: dict) -> Customer:
        """Create from the same input fields as find_customer. Return a Customer
        with its stable native string `id`, `name`, `email`, and `phone`.
        """
        raise NotImplementedError("not implemented")

    def customer_bookings(self, customer_id: str) -> list[Booking]:
        """Return list[Booking] of this customer's live bookings, including external ones.

        Every Booking has a stable string `reference`, `service` and `staff` IDs,
        ISO 8601 `start` and `end` with offsets, the native `customer` ID and
        boolean `live`. Use these same fields for book, move, get and find_by_marker.
        """
        raise NotImplementedError("not implemented")

    def book(self, slot: Slot, customer_id: str, marker: str) -> Booking:
        """Return the live Booking with the marker saved on the native record.

        Raise AdapterError("conflict") for a taken slot or "unavailable" if the
        write may have landed.
        """
        raise NotImplementedError("not implemented")

    def find_by_marker(self, marker: str) -> Booking | None:
        """Return Booking | None by exact marker, even after a lost write reply."""
        raise NotImplementedError("not implemented")

    def move(self, reference: str, slot: Slot) -> Booking:
        """Return the moved Booking and release its old time.

        On AdapterError("conflict"), keep the original booking and reference.
        Raise "unavailable" if the write may have landed.
        """
        raise NotImplementedError("not implemented")

    def cancel(self, reference: str) -> None:
        """Return None after making the booking non-live and releasing its time."""
        raise NotImplementedError("not implemented")

    def get(self, reference: str) -> Booking | None:
        """Return Booking | None by reference. After cancel return None or live=False."""
        raise NotImplementedError("not implemented")
