"""A loopback fake of the Shopmonkey v3 REST API, for adapter tests only.

Every route mirrors the request and response shapes in Shopmonkey's public
reference (read 2026-12-07; pages generated 2026-11-20). Responses use the
documented envelope `{"success": true, "data": ...}`, and list and search
routes add `meta.hasMore` and `meta.total`. Errors use `{"success": false, "code",
"message", "documentation_url"}`. Only fields the adapter reads or writes are
modelled. Like the real API as documented, the fake runs no conflict check:
overlapping appointments are accepted.

Assumptions the docs leave open: dates are stored and returned as UTC
`YYYY-MM-DDTHH:MM:SS.000Z`; `where.startDate`/`where.endDate` bounds are
inclusive; an omitted `limit` returns at most 100 rows. Appointment search
leaves out appointments with no `technicianIds` unless
`where.includeUnassigned` is true (the docs list the filter without
describing it, so the fake takes the stricter reading), and keeps rows whose
`endDate` is missing when filtering on `endDate`.

Run `python3 -m actdesk.testing.shopmonkey_fake --token-env NAME` to serve a
seeded fake for actdesk.adaptertest and actdesk.check.
"""

import argparse
import json
import os
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from threading import Event, RLock, Thread

PAGE = 100


def _stamp(value: str) -> str:
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError("date needs an offset")
    return instant.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class FakeShopmonkey:
    def __init__(self, token: str, *, location_id: str = "loc_1"):
        self.token = token
        self.location_id = location_id
        self.customers, self.vehicles, self.appointments, self.canned = {}, {}, {}, {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self._faults: list[tuple[str, str, int | None]] = []
        self._ids = count(1)
        self._lock = RLock()

    # Seeding helpers (not part of the API).
    def add_canned_service(self, name, total_cents, *, bookable=True, deleted=False, hours=1.0):
        row = {"id": f"cs_{next(self._ids)}", "name": name, "bookable": bookable, "deleted": deleted,
               "totalCents": total_cents, "locationId": self.location_id, "labors": [{"hours": hours}]}
        self.canned[row["id"]] = row
        return row

    def add_vehicle(self, customer_id, **fields):
        row = {"id": f"veh_{next(self._ids)}", "deleted": False, "customerId": customer_id, **fields}
        self.vehicles[row["id"]] = row
        return row

    def add_appointment(self, **fields):
        return self._create_appointment({"color": "red", "name": "Walk-in", **fields})

    def fail_next(self, method: str, path: str, status: int | None = None) -> None:
        """Fail the next matching request with `status`, or apply it and drop the reply when status is None."""
        self._faults.append((method, path, status))

    # Request dispatch.
    def handle(self, method, path, body):
        with self._lock:
            self.requests.append((method, path, deepcopy(body)))
            fault = next(((m, p, s) for m, p, s in self._faults if m == method and re.fullmatch(p, path)), None)
            if fault:
                self._faults.remove(fault)
                if fault[2] is not None:
                    raise ApiError(fault[2], "injected failure")
            for verb, pattern, route in self._routes():
                if verb == method and (match := re.fullmatch(pattern, path)):
                    result = route(body or {}, *match.groups())
                    if fault:
                        raise ConnectionAbortedError
                    return result
            raise ApiError(404, "Not Found")

    def _routes(self):
        return (
            # https://shopmonkey.dev/resources/canned_service#list-canned-services
            ("GET", r"/v3/canned_service", lambda body: self._page(list(self.canned.values()), body, meta=True)),
            # https://shopmonkey.dev/resources/customer#search-customer-by-email
            ("POST", r"/v3/customer/email/search", self._search_email),
            # https://shopmonkey.dev/resources/customer#search-customer-by-phone-number
            ("POST", r"/v3/customer/phone_number/search", self._search_phone),
            # https://shopmonkey.dev/resources/customer#create-customer
            ("POST", r"/v3/customer", self._create_customer),
            # https://shopmonkey.dev/resources/customer#find-customer-vehicles and https://shopmonkey.dev/resources/vehicle#find-customer-vehicles
            ("GET", r"/v3/customer/([^/]+)/vehicle", self._customer_vehicles),
            # https://shopmonkey.dev/resources/customer#find-customer
            ("GET", r"/v3/customer/([^/]+)", lambda body, id: {"success": True, "data": self._get(self.customers, id)}),
            # https://shopmonkey.dev/resources/appointment#search-appointments
            ("POST", r"/v3/appointment/search", self._search_appointments),
            # https://shopmonkey.dev/resources/appointment#create
            ("POST", r"/v3/appointment", lambda body: {"success": True, "data": self._create_appointment(body)}),
            # https://shopmonkey.dev/resources/appointment#find-appointment
            ("GET", r"/v3/appointment/([^/]+)", lambda body, id: {"success": True, "data": self._get(self.appointments, id)}),
            # https://shopmonkey.dev/resources/appointment#update-appointment
            ("PUT", r"/v3/appointment/([^/]+)", self._update_appointment),
            # https://shopmonkey.dev/resources/appointment#delete-appointment
            ("DELETE", r"/v3/appointment/([^/]+)", self._delete_appointment),
        )

    @staticmethod
    def _get(table, id):
        if id not in table:
            raise ApiError(404, "Not Found")
        return deepcopy(table[id])

    @staticmethod
    def _page(rows, query, *, meta=False):
        skip, limit = int(query.get("skip", 0)), min(int(query.get("limit", PAGE)), PAGE)
        page = deepcopy(rows[skip:skip + limit])
        result = {"success": True, "data": page}
        if meta:
            result["meta"] = {"hasMore": skip + len(page) < len(rows), "total": len(rows)}
        return result

    def _search_email(self, body):
        if not isinstance(body.get("emails"), list):
            raise ApiError(400, "emails is required")
        wanted = {email.casefold() for email in body["emails"]}
        rows = [row for row in self.customers.values()
                if any(item["email"].casefold() in wanted for item in row["emails"])]
        return {"success": True, "data": deepcopy(rows),
                "meta": {"customerIds": [row["id"] for row in rows], "hasMore": False, "total": len(rows)}}

    def _search_phone(self, body):
        if not isinstance(body.get("phoneNumbers"), list):
            raise ApiError(400, "phoneNumbers is required")
        rows = [row for row in self.customers.values()
                if any(item["number"] in body["phoneNumbers"] for item in row["phoneNumbers"])]
        return {"success": True, "data": deepcopy(rows)}

    def _create_customer(self, body):
        if body.get("customerType") not in ("Customer", "Fleet"):
            raise ApiError(400, "customerType is required")
        id = f"cus_{next(self._ids)}"
        row = {
            "id": id, "customerType": body["customerType"], "firstName": body.get("firstName"),
            "lastName": body.get("lastName"), "deleted": False, "deletedDate": None,
            "locationIds": [body.get("locationId") or self.location_id],
            "emails": [{"id": f"em_{next(self._ids)}", "customerId": id, "email": item["email"],
                        "primary": bool(item.get("primary"))} for item in body.get("emails", [])],
            "phoneNumbers": [{"id": f"ph_{next(self._ids)}", "customerId": id, "number": item["number"],
                              "primary": bool(item.get("primary"))} for item in body.get("phoneNumbers", [])],
        }
        self.customers[id] = row
        return {"success": True, "data": deepcopy(row)}

    def _customer_vehicles(self, body, id):
        self._get(self.customers, id)
        return self._page([row for row in self.vehicles.values() if row["customerId"] == id], body, meta=True)

    def _create_appointment(self, body):
        missing = [field for field in ("color", "name", "startDate", "endDate") if not body.get(field)]
        if missing:
            raise ApiError(400, f"{', '.join(missing)} required")
        id = f"apt_{next(self._ids)}"
        row = {
            "id": id, "companyId": "co_1", "locationId": body.get("locationId", self.location_id),
            "allDay": False, "cancellationNote": None, "confirmationStatus": "NoResponse",
            "customerId": None, "vehicleId": None, "note": "", "orderId": None, "technicianIds": [],
            "recurring": False, "createdDate": _stamp(datetime.now(UTC).isoformat()), "updatedDate": None,
        }
        row.update({key: value for key, value in body.items() if key != "locationId"})
        self._dates(row)
        self.appointments[id] = row
        return deepcopy(row)

    @staticmethod
    def _dates(row):
        try:
            row["startDate"], row["endDate"] = _stamp(row["startDate"]), _stamp(row["endDate"])
        except (TypeError, ValueError):
            raise ApiError(400, "invalid date") from None
        start, end = (datetime.fromisoformat(row[key]) for key in ("startDate", "endDate"))
        row["duration"] = int((end - start).total_seconds() // 60)

    def _update_appointment(self, body, id):
        row = self.appointments.get(id)
        if row is None:
            raise ApiError(404, "Not Found")
        updated = {**row, **body, "updatedDate": _stamp(datetime.now(UTC).isoformat())}
        self._dates(updated)
        self.appointments[id] = updated
        return {"success": True, "data": deepcopy(updated)}

    def _delete_appointment(self, body, id):
        if self.appointments.pop(id, None) is None:
            raise ApiError(404, "Not Found")
        return {"success": True}

    def _search_appointments(self, body):
        where = body.get("where") or {}

        def keep(row):
            if "customerId" in where and row["customerId"] != where["customerId"]:
                return False
            if not row.get("technicianIds") and where.get("includeUnassigned") is not True:
                return False
            for field in ("startDate", "endDate"):
                try:
                    value = datetime.fromisoformat(row[field])
                except (TypeError, ValueError):
                    value = None
                if value is None or value.utcoffset() is None:  # Missing or malformed stored dates pass unfiltered.
                    continue
                bounds = where.get(field) or {}
                if "gte" in bounds and value < datetime.fromisoformat(bounds["gte"]):
                    return False
                if "lte" in bounds and value > datetime.fromisoformat(bounds["lte"]):
                    return False
            return True

        rows = sorted((row for row in self.appointments.values() if keep(row)),
                      key=lambda row: (row["startDate"], row["id"]),
                      reverse=(body.get("orderBy") or {}).get("startDate") == "desc")
        result = self._page(rows, body, meta=True)
        for row in result["data"]:  # Search results embed the customer, as documented.
            row["customer"] = deepcopy(self.customers.get(row["customerId"]))
        return result

    @contextmanager
    def serve(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def respond(self):
                path, _, query = self.path.partition("?")
                body = None
                try:
                    if self.headers.get("Authorization") != f"Bearer {fake.token}":
                        raise ApiError(401, "Unauthorized")
                    length = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(length)) if length else None
                    if query:
                        body = {**(body or {}), **dict(part.split("=", 1) for part in query.split("&"))}
                    status, payload = 200, fake.handle(self.command, path, body)
                except ApiError as error:
                    status, payload = error.status, {
                        "success": False, "code": f"API-{error.status}", "message": str(error),
                        "documentation_url": "https://shopmonkey.dev/overview#errors",
                    }
                except ConnectionAbortedError:
                    self.close_connection = True
                    return
                data = json.dumps(payload).encode()
                self.send_response(status)
                if status == 429:
                    self.send_header("Retry-After", "7")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = respond

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


def seeded(token: str) -> FakeShopmonkey:
    """A small shop: two bookable canned services and two test customers."""
    fake = FakeShopmonkey(token)
    fake.add_canned_service("Tire rotation", 4999)
    fake.add_canned_service("Mount and balance", 12000)
    fake.add_canned_service("Internal shop task", 0, bookable=False)
    for number, email in ((1, "jordan.customer@example.test"), (2, "riley.customer@example.test")):
        customer = fake._create_customer({
            "customerType": "Customer", "firstName": "Test", "lastName": f"Customer {number}",
            "emails": [{"email": email, "primary": True}],
            "phoneNumbers": [{"number": f"+1555010000{number}", "primary": True}],
        })["data"]
        fake.add_vehicle(customer["id"], year=2020, make="Toyota", model="Corolla")
    return fake


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve a seeded fake Shopmonkey API on loopback")
    parser.add_argument("--token-env", required=True, help="Environment variable holding the fake's bearer token")
    args = parser.parse_args(argv)
    fake = seeded(os.environ[args.token_env])
    with fake.serve() as url:
        print(f"Fake Shopmonkey listening on {url}", flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
