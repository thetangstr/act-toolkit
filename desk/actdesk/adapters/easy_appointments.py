"""Adapter for the Easy!Appointments 1.6.1 REST API."""

import fcntl
import json
import os
import time as clock
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from http.client import HTTPException
from math import ceil, isfinite
from pathlib import Path
from stat import S_ISREG
from tempfile import gettempdir
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from actdesk.adapter import AdapterError, Booking, Customer, Service, Slot


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _customer_number(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise AdapterError("rejected") from None


def _interval(row: dict) -> tuple[datetime, datetime]:
    return datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"])


def _overlaps(start: datetime, end: datetime, busy: list[tuple[datetime, datetime]]) -> bool:
    return any(start < stop and begin < end for begin, stop in busy)


def _joined_span(starts: set[datetime], duration: timedelta, own: tuple[datetime, datetime]) -> tuple[datetime, datetime]:
    """Find the contiguous interval containing the ignored appointment."""
    begin, end = own
    for start in sorted((start for start in starts if start < begin), reverse=True):
        if start + duration < begin:
            break
        begin = start
    for start in sorted(start for start in starts if start >= begin):
        if start > end:
            break
        end = max(end, start + duration)
    return begin, end


DEFAULT_RATE = {"requests": 90, "seconds": 122}
WAIT_SECONDS = 10


@contextmanager
def _locked_file(path, deadline=None):
    with ExitStack() as stack:
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            file = stack.enter_context(os.fdopen(fd, "r+"))
            if not S_ISREG(os.fstat(fd).st_mode):
                raise OSError("Lock path must be a regular file")
            mode = fcntl.LOCK_EX if deadline is None else fcntl.LOCK_EX | fcntl.LOCK_NB
            while True:
                try:
                    fcntl.flock(fd, mode)
                    break
                except BlockingIOError:
                    if deadline is None:
                        raise
                    remaining = deadline - clock.monotonic()
                    if remaining <= 0:
                        raise AdapterError("busy", retry_after=1) from None
                    clock.sleep(min(0.05, remaining))
        except OSError:
            raise AdapterError("unavailable") from None
        yield file


class RequestBudget:
    def __init__(self, url, rate):
        required = {"requests", "seconds"}
        if not isinstance(rate, dict) or not required <= rate.keys() <= required | {"shared_file"}:
            raise ValueError("rate_limit requires requests and seconds and accepts shared_file")
        limit, window = rate["requests"], rate["seconds"]
        if (type(limit) is not int or limit < 1
                or type(window) not in {int, float} or not 0 < window < float("inf")):
            raise ValueError("rate_limit requires a positive integer requests and positive finite seconds")
        self._limit, self._window = limit, window
        key = sha256(url.rstrip("/").encode()).hexdigest()
        path = rate.get("shared_file", f"{gettempdir()}/actdesk-ea-{key}.window")
        if not isinstance(path, str) or not path:
            raise ValueError("rate_limit shared_file must be a file path")
        self._rate_file = Path(path).absolute()

    def wait(self, *, reading=False, deadline=None) -> None:
        limit = self._limit - max(1, self._limit * 2 // 9) if reading else self._limit
        if not limit:
            raise AdapterError("busy", retry_after=ceil(self._window))
        while True:
            try:
                with _locked_file(self._rate_file, deadline) as window:
                    now = clock.monotonic()
                    sent = [stamp for stamp in map(float, window)
                            if stamp <= now < stamp + self._window]
                    if len(sent) < limit:
                        window.seek(0)
                        window.writelines(f"{stamp}\n" for stamp in (*sent, now))
                        window.truncate()
                        return
                    delay = sent[-limit] + self._window - now
            except (OSError, ValueError):
                raise AdapterError("unavailable") from None
            if deadline is not None and now + delay > deadline:
                raise AdapterError("busy", retry_after=ceil(delay))
            clock.sleep(delay)


class EasyAppointments:
    def __init__(self, settings: dict):
        url = os.environ.get(settings["url_env"], "").rstrip("/")
        token = os.environ.get(settings["token_env"], "")
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.query or parsed.fragment or not token
        ):
            raise ValueError("Set the Easy!Appointments URL and token environment variables")
        loopback = parsed.hostname in {"127.0.0.1", "::1"}
        if settings.get("loopback_only", False) and not loopback:
            raise ValueError("Easy!Appointments URL must be loopback")
        if parsed.scheme != "https" and not loopback:
            raise ValueError("Easy!Appointments requires HTTPS outside loopback")
        self._url = f"{url}/index.php/api/v1"
        self._token = token
        self._zone = ZoneInfo(settings["zone"])
        self.timeout_seconds = float(settings.get("timeout_seconds", 15))
        if not isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a positive finite number")
        self._budget = RequestBudget(url, settings.get("rate_limit", DEFAULT_RATE))
        self.customer_scope = sha256(url.encode()).hexdigest()
        self._write_file = self._budget._rate_file.with_name(f"actdesk-ea-{self.customer_scope}.write")
        self._call = ContextVar("ea_tool_call", default=None)
        self._on_send = ContextVar("ea_on_send", default=None)
        self._opener = build_opener(ProxyHandler({}), _NoRedirects())
        self._cache = {}
        self._availability = {}

    @contextmanager
    def _scope(self, kind):
        deadline = clock.monotonic() + WAIT_SECONDS
        lock = _locked_file(self._write_file, deadline) if kind == "confirm" else nullcontext()
        budget_deadline = deadline + self._budget._window if kind == "confirm" else deadline
        token = self._call.set((kind, {}, budget_deadline))
        try:
            with lock:
                yield
        finally:
            self._call.reset(token)

    def read_scope(self):
        return self._scope("read")

    def confirm_scope(self):
        return self._scope("confirm")

    @contextmanager
    def write_scope(self, on_send):
        token = self._on_send.set(on_send)
        try:
            yield
        finally:
            self._on_send.reset(token)

    def _memo(self, key, load):
        call = self._call.get()
        if call is None:
            return load()
        memo = call[1].setdefault(key[0], {})
        if key not in memo:
            memo[key] = load()
        return memo[key]

    def _write(self, method, path, body=None):
        try:
            return self._request(method, path, body)
        finally:
            self._availability = {}
            if call := self._call.get():
                call[1].pop("slots", None)
                call[1].pop("appointment", None)

    def _request(self, method: str, path: str, body: dict | None = None, **query):
        suffix = f"?{urlencode(query)}" if query else ""
        request = Request(
            f"{self._url}/{path}{suffix}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        for attempt in range(2):
            call = self._call.get()
            deadline = call[2] if call else None
            self._budget.wait(reading=bool(call and call[0] == "read"), deadline=deadline)
            if method != "GET" and (on_send := self._on_send.get()):
                on_send()
            try:
                with self._opener.open(request, timeout=self.timeout_seconds) as response:
                    return None if response.status == 204 else json.load(response)
            except HTTPError as error:
                status = error.code
                retry_after = error.headers.get("Retry-After", "")
                error.close()
                if status == 429 and attempt == 0:
                    try:
                        delay = int(retry_after)
                    except ValueError:
                        delay = 11
                    if 0 <= delay <= 10 and (deadline is None or clock.monotonic() + delay <= deadline):
                        clock.sleep(delay)
                        continue
                code = {404: "not_found", 409: "conflict"}.get(status, "rejected")
                raise AdapterError("unavailable" if status >= 500 or status in {408, 429} else code) from None
            except (OSError, HTTPException, ValueError):
                raise AdapterError("unavailable") from None

    def _list(self, resource: str, *, sort: str = "+id", **query):
        length = 100
        page = 1
        while True:
            rows = self._request("GET", resource, page=page, length=length, sort=sort, **query)
            if not isinstance(rows, list):
                raise AdapterError("unavailable")
            yield from rows
            if len(rows) < length:
                return
            page += 1

    def _day_rows(self, resource, day, *, bounded=True, **query):
        begin = datetime.combine(day, time.min)
        stop = begin + timedelta(days=1)
        if bounded and resource != "unavailabilities":
            query["till"] = stop.date()
        for row in self._list(resource, sort="-end,-id", **query):
            start, end = _interval(row)
            if end <= begin:
                break
            if start < stop:
                yield row, (start, end)

    def _cached(self, resource, load, *, refresh=False):
        if (call := self._call.get()) and call[0] == "confirm":
            return self._memo((resource,), load)
        expires, result = self._cache.get(resource, (0, None))
        if refresh or result is None or clock.monotonic() >= expires:
            result = load()
            self._cache[resource] = (clock.monotonic() + 60, result)
        return result

    def _current_catalog(self, *, fresh=False, refresh=False):
        fields = "id,name,duration,price,currency,isPrivate,attendantsNumber,slotInterval"

        def load():
            return {str(row["id"]): row for row in self._list("services", fields=fields) if not row.get("isPrivate")}

        return load() if fresh and self._call.get() is None else self._cached("services", load, refresh=refresh)

    def _providers(self):
        return self._cached("providers", lambda: {
            str(row["id"]): {**row, "zone": ZoneInfo(row["timezone"]) if row.get("timezone") else self._zone}
            for row in self._list("providers", fields="id,firstName,lastName,services,timezone,settings")
        })

    def _setting(self, name: str, default: int) -> int:
        def load():
            value = self._request("GET", f"settings/{name}")["value"]
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return default
        return self._cached(name, load)

    def _service(self, row) -> Service:
        providers = self._providers()
        names = {staff: " ".join(filter(None, (provider.get("firstName"), provider.get("lastName"))))
                 for staff, provider in providers.items() if row["id"] in provider["services"]}
        return {
            "id": str(row["id"]), "name": row["name"], "minutes": int(row["duration"]),
            "price_cents": int((Decimal(str(row["price"] or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "currency": row["currency"] or "", "staff": list(names),
            "staff_names": {staff: name for staff, name in names.items() if name},
        }

    def services(self) -> list[Service]:
        return [self._service(row) for row in self._current_catalog(refresh=self._call.get() is None).values()]

    def _restore_starts(self, day, starts, service, provider, own, reservations):
        # The API has no exclusion parameter. Only restore what the ignored row took.
        own_start, own_end = _interval(own)
        if day != own_start.date():
            return set()
        settings = provider.get("settings") or {}
        weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        work = (settings.get("workingPlan") or {}).get(weekdays[day.weekday()])
        for exception in self._list("working_plan_exceptions", providerId=provider["id"], date=day,
                                    sort="+startDate,+id", fields="startTime,endTime,breaks"):
            work = {"start": exception["startTime"], "end": exception["endTime"], "breaks": exception["breaks"]}
        if not work or not work.get("start") or not work.get("end"):
            return set()

        def at(hour):
            return datetime.combine(day, time.fromisoformat(hour))

        if not at(work["start"]) <= own_start < own_end <= at(work["end"]):
            return set()
        zone = provider["zone"]
        now = datetime.now(zone)
        if day > now.date() + timedelta(days=self._setting("future_booking_limit", 90)):
            return set()
        threshold = (now + timedelta(minutes=self._setting("book_advance_timeout", 0))).astimezone(UTC)
        duration = timedelta(minutes=service["duration"])
        step = timedelta(minutes=service.get("slotInterval") or 15)
        first, end = _joined_span(starts, duration, (own_start, own_end))
        earliest = max(first, own_start - duration + timedelta.resolution)
        start = own_start - ((own_start - earliest) // step) * step
        candidates = set()
        while start < own_end and start + duration <= end:
            if start.replace(tzinfo=zone).astimezone(UTC) > threshold:
                candidates.add(start)
            start += step
        if not candidates:
            return set()
        # A row ending beyond tomorrow cannot intersect a candidate if native
        # availability proves there is a free interval at least that far into today.
        bounded = bool(starts and max(candidates) <= max(starts))
        if reservations is None:
            reservations = self._reservations(day, provider, own, bounded=bounded)
        busy = reservations + [(at(item["start"]), at(item["end"])) for item in work.get("breaks") or []]
        busy.extend(interval for row, interval in self._day_rows("unavailabilities", day, fields="providerId,start,end")
                    if row["providerId"] == provider["id"])
        busy.extend(interval for _, interval in self._day_rows(
            "blocked_periods", day, bounded=bounded, fields="start,end",
        ))
        return {start for start in candidates if not _overlaps(start, start + duration, busy)}

    def open_times(
        self, service: str, staff: str | None, days: list[str], ignoring: str | None = None
    ) -> list[Slot]:
        if not days:
            return []
        service_row = self._current_catalog().get(service)
        if service_row is None:
            return []
        own = self._appointment(ignoring) if ignoring is not None else None
        return self._availability_for(service_row, staff, days, own)

    def _availability_for(self, service_row, staff, days, own):
        requested = frozenset(date.fromisoformat(day) for day in days)
        source = (own["id"], own["status"], own["providerId"], own["start"], own["end"]) if own else None
        service = service_row["id"]
        load = lambda: self._open_times(service_row, staff, requested, own)
        key = ("slots", service, source, staff, requested)
        if not (call := self._call.get()) or call[0] != "read":
            return self._memo(key, load)
        now = clock.monotonic()
        cache = self._availability
        for (_, cached_service, cached_source, cached_staff, cached_days), (expires, slots) in reversed(cache.copy().items()):
            if (expires > now and cached_service == service and cached_source == source
                    and (cached_staff is None or cached_staff == staff) and requested <= cached_days):
                return [slot for slot in slots if (staff is None or staff == slot["staff"])
                        and date.fromisoformat(slot["start"][:10]) in requested]
        slots = load()
        if len(cache) >= 1024:
            cache.clear()
        cache[key] = (clock.monotonic() + 60, slots)
        return slots

    def _reservations(self, day, provider, ignored, *, bounded):
        return [
            interval for row, interval in self._day_rows(
                "appointments", day, bounded=bounded, providerId=provider["id"], fields="id,providerId,start,end",
            )
            if row["providerId"] == provider["id"] and not (ignored and row["id"] == ignored["id"])
        ]

    def _provider_starts(self, day, service_row, provider, ignored):
        service = str(service_row["id"])
        hours = self._request("GET", "availabilities", providerId=provider["id"], serviceId=service, date=day)
        starts = {datetime.combine(day, time.fromisoformat(hour)) for hour in hours}
        reservations = None
        if service_row["attendantsNumber"] > 1:
            reservations = self._reservations(day, provider, ignored, bounded=False)
            duration = timedelta(minutes=service_row["duration"])
            starts = {start for start in starts if not _overlaps(start, start + duration, reservations)}
        if ignored and day == _interval(ignored)[0].date():
            starts.update(self._restore_starts(day, starts, service_row, provider, ignored, reservations))
        return starts

    def _open_times(self, service_row, staff, requested, own):
        service = str(service_row["id"])
        slots = set()
        for provider_id, provider in self._providers().items():
            if service_row["id"] not in provider["services"] or (staff is not None and staff != provider_id):
                continue
            zone = provider["zone"]
            provider_days = set()
            for day in requested:
                first = datetime.combine(day, time.min, self._zone).astimezone(zone).date()
                last = datetime.combine(day, time.max, self._zone).astimezone(zone).date()
                provider_days.update(first + timedelta(days=n) for n in range((last - first).days + 1))
            ignored = own if own and own["status"] == "Booked" and own["providerId"] == provider["id"] else None
            for day in sorted(provider_days):
                for start in self._provider_starts(day, service_row, provider, ignored):
                    instant = start.replace(tzinfo=zone).astimezone(UTC)
                    local = instant.astimezone(self._zone)
                    if local.date() in requested and instant.astimezone(zone).replace(tzinfo=None) == start:
                        slots.add((provider_id, local.isoformat()))
        return [{"service": service, "staff": provider, "start": start} for provider, start in sorted(slots)]

    @staticmethod
    def _customer(row: dict) -> Customer:
        return {
            "id": str(row["id"]), "name": " ".join(filter(None, (row["firstName"], row["lastName"]))),
            "email": row["email"] or "", "phone": row["phone"] or "",
        }

    def find_customer(self, contact: dict, ignoring=()) -> Customer | None:
        email = self._email(contact)
        for row in self._list("customers", q=email):
            if (row["email"] or "").strip().casefold() == email and str(row["id"]) not in ignoring:
                return self._customer(row)
        return None

    def find_customer_by_phone(self, phone: str, ignoring=()) -> Customer | None:
        digits = "".join(filter(str.isdigit, phone))
        rows = [row for row in (self._list("customers", q=phone.strip()) if digits else ())
                if "".join(filter(str.isdigit, row["phone"] or "")) == digits and str(row["id"]) not in ignoring]
        if len(rows) > 1:  # a shared household phone binds none of them
            raise AdapterError("ambiguous_customer")
        return self._customer(rows[0]) if rows else None

    @staticmethod
    def _email(contact):
        email = (contact.get("email") or "").strip().casefold()
        if not email:
            raise AdapterError("email_required")
        return email

    def customer_matches(self, native_id, contact):
        email = self._email(contact)
        row = self._lookup(f"customers/{_customer_number(native_id)}")
        return row is not None and (row["email"] or "").strip().casefold() == email

    def create_customer(self, details: dict) -> Customer:
        self._email(details)
        names = details.get("name", "").strip().split(maxsplit=1)
        first, last = (names + ["", ""])[:2]
        return self._customer(self._request("POST", "customers", {
            "firstName": first, "lastName": last, "email": details.get("email", ""),
            "phone": details.get("phone", ""), "timezone": self._zone.key,
        }))

    def _booking(self, row: dict) -> Booking:
        provider = self._providers().get(str(row["providerId"]))
        zone = provider["zone"] if provider else self._zone

        def local(value: str) -> str:
            return (datetime.fromisoformat(value).replace(tzinfo=zone)
                    .astimezone(UTC).astimezone(self._zone).isoformat())

        return {
            "reference": str(row["id"]), "service": str(row["serviceId"]), "staff": str(row["providerId"]) if provider else "",
            "start": local(row["start"]), "end": local(row["end"]), "customer": str(row["customerId"]),
            "live": row["status"] == "Booked",
        }

    def customer_bookings(self, customer_id: str) -> list[Booking]:
        _customer_number(customer_id)
        return [
            self._booking(row)
            for row in self._list("appointments", customerId=customer_id)
            if row["status"] == "Booked" and str(row["customerId"]) == customer_id
        ]

    def _require_open(self, slot: Slot, service: dict | None, own: dict | None = None) -> datetime:
        try:
            start = datetime.fromisoformat(slot["start"])
            if start.utcoffset() is None:
                raise ValueError
        except ValueError:
            raise AdapterError("rejected") from None
        local = start.astimezone(UTC).astimezone(self._zone)
        if not service or {**slot, "start": local.isoformat()} not in self._availability_for(
            service, slot["staff"], [local.date().isoformat()], own,
        ):
            raise AdapterError("conflict")
        return local

    def book(self, slot: Slot, customer_id: str, marker: str) -> Booking:
        customer = _customer_number(customer_id)
        local = self._require_open(slot, self._current_catalog(fresh=True).get(slot["service"]))
        zone = self._providers()[slot["staff"]]["zone"]
        row = self._write("POST", "appointments", {
            "serviceId": int(slot["service"]), "providerId": int(slot["staff"]), "customerId": customer,
            "start": local.astimezone(zone).strftime("%Y-%m-%d %H:%M:%S"),
            "status": "Booked", "notes": marker,
        })
        return self._booking(row)

    def find_by_marker(self, marker: str) -> Booking | None:
        # EA 1.6.1's q matches notes as a substring, so still require equality.
        for row in self._list("appointments", q=marker, sort="-id",
                              fields="id,serviceId,providerId,customerId,start,end,status,notes"):
            if row["notes"] == marker:
                return self._booking(row)
        return None

    def move(self, reference: str, slot: Slot) -> Booking:
        current = self._appointment(reference)
        if current is None or current["status"] != "Booked":
            raise AdapterError("not_found")
        service = self._current_catalog(fresh=True).get(slot["service"])
        local = self._require_open(slot, service, own=current)
        zone = self._providers()[slot["staff"]]["zone"]
        start = local.astimezone(zone)
        end = start + timedelta(minutes=service["duration"])
        row = self._write("PUT", f"appointments/{quote(reference, safe='')}", {
            "serviceId": int(slot["service"]), "providerId": int(slot["staff"]), "status": "Booked",
            "start": start.strftime("%Y-%m-%d %H:%M:%S"), "end": end.strftime("%Y-%m-%d %H:%M:%S"),
        })
        return self._booking(row)

    def cancel(self, reference: str) -> None:
        self._write("DELETE", f"appointments/{quote(reference, safe='')}")

    def _appointment(self, reference: str) -> dict | None:
        return self._memo(("appointment", reference),
                          lambda: self._lookup(f"appointments/{quote(reference, safe='')}"))

    def _lookup(self, path):
        try:
            return self._request("GET", path)
        except AdapterError as error:
            if error.code == "not_found":
                return None
            raise

    def get(self, reference: str) -> Booking | None:
        return self._booking(row) if (row := self._appointment(reference)) is not None else None
