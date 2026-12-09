"""Check the booking adapter contract on a disposable copy of a booking system."""

import argparse
import sys
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from actdesk.adapter import Adapter, AdapterError, Booking, Slot
from actdesk.testing.native import cleanup, instant, live_booking, load_adapter, matches_booking, slot_sets


def _targets(adapter: Adapter, zone: ZoneInfo) -> tuple[Slot, Slot | None, Slot, timedelta]:
    tomorrow = datetime.now(zone).date() + timedelta(days=1)
    services = adapter.services()
    for offset in range(0, 90, 7):
        days = [(tomorrow + timedelta(days=offset + n)).isoformat() for n in range(7)]
        for options, duration in slot_sets(adapter, services, [days]):
            first, target = options[0], options[-1]
            # Prefer a start with available time on both sides of the overlap.
            pairs = list(zip(options, options[1:]))
            for before, after in pairs[1:] + pairs[:1]:
                if (timedelta(0) < instant(after) - instant(before) < duration
                        and instant(target) - instant(after) >= duration):
                    return before, after, target, duration
            return first, None, target, duration
    raise ValueError("No two non-overlapping slots for a single provider and service")


def _setup_failure(error: Exception) -> str:
    return (f"{type(error).__name__} ({error.code})"
            if isinstance(error, AdapterError) and error.code in ("unavailable", "conflict", "not_found", "rejected")
            else type(error).__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", required=True, metavar="MODULE:CLASS")
    parser.add_argument("--settings", required=True, metavar="FILE")
    parser.add_argument("--customer-email", required=True, metavar="EMAIL")
    parser.add_argument("--zone", help="Business IANA time zone, overriding the zone in settings for the checks")
    args = parser.parse_args(argv)
    references = set()
    unresolved = set()
    marker = f"act:adaptertest:{uuid4().hex}"
    adapter = None

    def attempt_book(slot: Slot, note: str) -> Booking:
        unresolved.add(note)
        try:
            row = adapter.book(slot, customer_id, note)
        except AdapterError as error:
            if error.code != "unavailable":
                unresolved.remove(note)
            raise
        references.add(row["reference"])
        unresolved.remove(note)
        return row

    def available(slot: Slot, ignoring: str | None = None) -> bool:
        day = instant(slot).astimezone(zone).date().isoformat()
        return slot in adapter.open_times(slot["service"], slot["staff"], [day], ignoring=ignoring)

    def customer_bookings() -> bool:
        rows = adapter.customer_bookings(customer_id)
        return (all(row["customer"] == customer_id for row in rows)
                and any(row["reference"] == reference and row["live"] for row in rows))

    def found() -> bool:
        row = adapter.find_by_marker(marker)
        return row is not None and row["reference"] == reference and row["live"]

    def conflict() -> bool:
        try:
            attempt_book(first, f"act:adaptertest:{uuid4().hex}")
        except AdapterError as error:
            return error.code == "conflict"
        return False

    def move(slot: Slot) -> bool:
        row = adapter.move(reference, slot)
        references.add(row["reference"])
        return row["reference"] == reference and row["live"] and matches_booking(row, slot, customer_id, duration)

    def move_overlap() -> bool | None:
        nonlocal old_slot
        if overlap is None:
            return None
        if available(overlap) or not available(overlap, ignoring=reference):
            return False
        if not move(overlap):
            return False
        old_slot = overlap
        return True

    def move_conflict() -> bool:
        blocker = attempt_book(target, f"act:adaptertest:{uuid4().hex}")
        try:
            target_is_busy = not available(target, ignoring=reference)
            try:
                move(target)
            except AdapterError as error:
                return error.code == "conflict" and target_is_busy
            return False
        finally:
            adapter.cancel(blocker["reference"])

    def cancel() -> bool:
        current = live_booking(adapter, reference)
        if current is None:
            return False
        adapter.cancel(reference)
        return live_booking(adapter, reference) is None and available({
            "service": current["service"], "staff": current["staff"], "start": current["start"],
        })

    rules = [
        ("book appears in customer_bookings", customer_bookings),
        ("booking matches the customer, start and service duration",
         lambda: matches_booking(booking, first, customer_id, duration)),
        ("booking removes the slot from open_times", lambda: not available(first)),
        ("ignoring returns the booked slot", lambda: available(first, ignoring=reference)),
        ("find_by_marker finds the booking", found),
        ("find_by_marker rejects a near-miss marker", lambda: adapter.find_by_marker(marker[:-1]) is None),
        ("a conflicting book raises conflict", conflict),
        ("move can overlap its own old time", move_overlap),
        ("a conflicting move raises conflict and its target stays unavailable", move_conflict),
        ("move frees the old slot", lambda: move(target) and available(old_slot)),
        ("cancel frees the slot and makes the booking non-live", cancel),
    ]
    passed_all = True
    try:
        adapter, settings = load_adapter(args.adapter, args.settings)
        zone = ZoneInfo(args.zone or settings.get("zone", "UTC"))
        customer = adapter.find_customer({"email": args.customer_email})
        if customer is None:
            raise ValueError("The test customer could not be found")
        customer_id = customer["id"]
        first, overlap, target, duration = _targets(adapter, zone)
        old_slot = first
        booking = attempt_book(first, marker)
        reference = booking["reference"]
    except Exception as error:
        print(f"Could not set up the adapter test ({_setup_failure(error)})", file=sys.stderr)
        reason = " (not implemented)" if isinstance(error, NotImplementedError) else ""
        for name, _ in rules:
            print(f"FAIL {name}{reason}")
        passed_all = False
    else:
        for name, check in rules:
            reason = ""
            try:
                passed = check()
            except NotImplementedError:
                passed, reason = False, " (not implemented)"
            except Exception:
                # An adapter may include private upstream details in its exception.
                passed = False
            if passed is None:
                print(f"SKIP {name} (not applicable)")
                continue
            print(f"{'PASS' if passed else 'FAIL'} {name}{reason}")
            passed_all = passed_all and passed
    finally:
        cleanup_ok = adapter is None or cleanup(adapter, references, unresolved, verify=True)

    if not cleanup_ok:
        print("Could not verify cleanup of test bookings", file=sys.stderr)
    return 0 if passed_all and cleanup_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
