"""Shared fixture operations for the two booking checks."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from actdesk.server import load_module


def load_adapter(spec, path, *, settings=None):
    path = Path(path)
    if settings is None:
        settings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError("Adapter settings must be an object")
    module, name = spec.split(":")
    return getattr(load_module(module, str(path.resolve().parent)), name)(settings), settings


def instant(slot):
    start = datetime.fromisoformat(slot["start"])
    if start.utcoffset() is None:
        raise ValueError("The start needs a UTC offset")
    return start.astimezone(UTC)


def slot_sets(adapter, services, day_groups):
    for service in services:
        duration = timedelta(minutes=service["minutes"])
        for staff in service["staff"]:
            for days in day_groups:
                slots = sorted(adapter.open_times(service["id"], staff, days), key=instant)
                if slots and instant(slots[-1]) - instant(slots[0]) >= duration:
                    yield slots, duration


def matches_booking(row, slot, customer, duration=None):
    if not (row and row["customer"] == customer and row["service"] == slot["service"]
            and row["staff"] == slot["staff"] and instant(row) == instant(slot)):
        return False
    if duration is None:
        return True
    end = datetime.fromisoformat(row["end"])
    return end.utcoffset() is not None and end.astimezone(UTC) - instant(row) == duration


def live_booking(adapter, reference):
    row = adapter.get(reference)
    return row if row and row["live"] else None


def cleanup(adapter, references, markers, *, customers=None, verify=False):
    ok = True
    for marker in markers:
        try:
            if row := adapter.find_by_marker(marker):
                references.add(row["reference"])
        except Exception:
            if not verify:
                raise
            ok = False
    for reference in references:
        try:
            row = live_booking(adapter, reference)
            if row and (customers is None or row["customer"] in customers):
                adapter.cancel(reference)
                if verify and live_booking(adapter, reference):
                    ok = False
        except Exception:
            if not verify:
                raise
            ok = False
    return ok
