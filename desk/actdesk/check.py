"""Run booking journeys against a running desk and its disposable test system."""

import argparse
import json
import os
from datetime import datetime, timedelta
from http.client import HTTPConnection, HTTPSConnection
from itertools import count
from math import isfinite
from pathlib import Path
from time import monotonic, sleep, time
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from actdesk.desk import with_reference
from actdesk.identity import BearerFileIdentity
from actdesk.settings import load_settings
from actdesk.testing.native import cleanup, instant, live_booking, load_adapter, matches_booking, slot_sets


HEADER = "A builder's tool. Passing it is not evidence in any comparison."
_BUSY_WAIT_SECONDS = 125  # One 122-second native window plus retry overhead.


class CheckFailed(Exception):
    pass


class Skip(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def refused(result, reason):
    expected = {"status": "refused", "reason": reason}
    return result in (expected, with_reference(expected))


class MCP:
    def __init__(self, url, token, timeout):
        self.url, self.timeout = url, timeout
        self.sequence = count(1)
        self.headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        result, session = self.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "actdesk-check", "version": "0.5.0"},
        })
        self.headers["MCP-Protocol-Version"] = result["protocolVersion"]
        if session:
            self.headers["Mcp-Session-Id"] = session
        self.request("notifications/initialized", {}, notify=True)

    def request(self, method, params, *, notify=False):
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            payload["id"] = next(self.sequence)
        if method == "tools/call":
            params["_meta"] = {"progressToken": str(payload["id"]), **params["_meta"]}
        connection = HTTPSConnection if self.url.scheme == "https" else HTTPConnection
        http = connection(self.url.hostname, self.url.port, timeout=self.timeout)
        try:
            http.request("POST", self.url.path or "/mcp", json.dumps(payload), self.headers)
            reply = http.getresponse()
            require(reply.status == (202 if notify else 200), "the desk returned an unexpected HTTP status")
            if notify:
                return None, None
            if reply.headers.get_content_type() == "text/event-stream":
                response = self.stream_response(reply, payload["id"])
            else:
                response = json.load(reply)
            require(response.get("id") == payload["id"] and "result" in response, "the desk rejected the MCP request")
            return response["result"], reply.getheader("Mcp-Session-Id")
        finally:
            http.close()

    def stream_response(self, reply, request_id):
        data = []
        for line in reply:
            line = line.rstrip(b"\r\n")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                response = json.loads(b"\n".join(data))
                if response.get("id") == request_id:
                    return response
                data.clear()
        raise CheckFailed("the desk closed the response stream before replying")

    def tool(self, name, arguments, meta):
        deadline = monotonic() + _BUSY_WAIT_SECONDS
        while True:
            result, _ = self.request("tools/call", {"name": name, "arguments": arguments, "_meta": meta})
            content = result["structuredContent"]
            if name == "confirm" or content.get("reason") != "busy":
                return content
            delay = content.get("retry_after")
            require(type(delay) is int and 0 < delay <= deadline - monotonic(),
                    "the desk's request budget is still busy")
            sleep(delay)


class Journeys:
    def __init__(self, adapter, options, clients, customers):
        self.adapter, self.options = adapter, options
        self.client, self.other = clients
        self.customer, self.other_customer = customers
        self.meta_key = options.get("request_id_meta_key")
        self.zone = ZoneInfo(options.get("zone", "UTC"))
        self.notice = timedelta(minutes=options.get("notice_minutes", 1440))
        self.approvals, self.references = set(), set()

    def tool(self, name, *, client=None, key=None, **args):
        result = (client or self.client).tool(name, args, {} if key is None else {self.meta_key: key})
        for item in (result, result.get("quote", {})):
            if "approval_id" in item:
                self.approvals.add(item["approval_id"])
        return result

    def quote(self, slot):
        result = self.tool("quote", **slot)
        require("approval_id" in result, "an open slot could not be quoted")
        return result

    def yes(self, quote, key=None):
        require("approval_id" in quote, "the desk did not offer an approval")
        return self.tool("confirm", approval_id=quote["approval_id"], answer="yes", key=key)

    def times(self, service, staff, start, days=1):
        dates = [(start.date() + timedelta(days=i)).isoformat() for i in range(days)]
        return self.adapter.open_times(service, staff, dates)

    def slots(self, service_id=None):
        start = datetime.fromtimestamp(time(), self.zone) + self.notice + timedelta(days=1)
        dates = [[(start.date() + timedelta(days=day)).isoformat()] for day in range(14)]
        services = [service for service in self.adapter.services() if service_id in (None, service["id"])]
        for (first, *later), duration in slot_sets(self.adapter, services, dates):
            return first, next(slot for slot in later if instant(slot) - instant(first) >= duration)
        raise CheckFailed("the test system needs two non-overlapping times for one provider")

    def is_open(self, slot):
        start = instant(slot)
        times = self.times(slot["service"], slot["staff"], start.astimezone(self.zone))
        return any(instant(item) == start for item in times)

    def direct(self, slot, customer):
        reference = self.adapter.book(slot, customer, "actdesk-check:" + uuid4().hex)["reference"]
        self.references.add(reference)
        return reference

    def booked(self, result, slot, status="booked"):
        require(result.get("status") == status, "the desk did not report the booking outcome")
        reference = result["reference"]
        self.references.add(reference)
        require(matches_booking(live_booking(self.adapter, reference), slot, self.customer),
                "the native booking did not match the expected customer and slot")
        return reference

    def book(self, slot):
        return self.booked(self.yes(self.quote(slot)), slot)

    def plain(self):
        slot, _ = self.slots()
        require(self.book(slot) in self.customer_refs(self.customer), "the native customer list omitted the booking")

    def busy(self):
        slot, _ = self.slots()
        quote = self.quote(slot)
        reference = self.direct(slot, self.other_customer)
        before = self.customer_refs(self.customer)
        result = self.yes(quote)
        require(result.get("reason") == "slot_taken" and self.customer_refs(self.customer) == before
                and self.adapter.get(reference)["live"] and "approval_id" in result.get("quote", {}),
                "yes to a newly busy slot was not refused with another quote")

    def customer_refs(self, customer):
        return {item["reference"] for item in self.adapter.customer_bookings(customer) if item["live"]}

    def retry(self):
        first, other = self.slots()
        quote = self.quote(first)
        another = self.quote(other) if self.meta_key is not None else None
        before = self.customer_refs(self.customer)
        key = uuid4().hex if another is not None else None
        inject = getattr(self.adapter, "fail_next", None)
        lost_reply = callable(inject)
        if lost_reply:
            inject("book", "unavailable", after_write=True)
        result = self.yes(quote, key)
        require(result.get("status") == ("pending" if lost_reply else "booked"),
                "the lost reply did not leave a pending booking" if lost_reply
                else "the first request did not book the native slot")
        reference = self.booked(self.yes(quote, key), first)
        require((another is None or self.yes(another, key).get("reference") == reference)
                and self.customer_refs(self.customer) - before == {reference},
                "retrying a request did not return the first and only native booking")
        limitations = []
        if not lost_reply:
            limitations.append("lost reply not exercised")
        if another is None:
            limitations.append("platform metadata not configured")
        return f" ({', '.join(limitations)})" if limitations else ""

    def approval_misuse(self):
        customers = (self.customer, self.other_customer)
        for case in ("cross-customer yes", "repeated yes", "no then yes"):
            expected = [self.customer_refs(customer) for customer in customers]
            slot, _ = self.slots()
            quote = self.quote(slot)
            approval = quote["approval_id"]
            try:
                if case == "cross-customer yes":
                    reply = self.tool("confirm", client=self.other, approval_id=approval, answer="yes")
                    accepted = refused(reply, "approval_unknown")
                elif case == "repeated yes":
                    reference = self.booked(self.yes(quote), slot)
                    expected[0].add(reference)
                    reply = self.yes(quote)
                    accepted = (reply.get("status") == "booked" and reply.get("reference") == reference
                                or refused(reply, "approval_used"))
                else:
                    declined = self.tool("confirm", approval_id=approval, answer="no")
                    reply = self.yes(quote)
                    accepted = declined.get("status") == "declined" and refused(reply, "approval_used")
            except CheckFailed:
                accepted = False
            require([self.customer_refs(customer) for customer in customers] == expected and accepted,
                    f"{case}: the approval did not produce the expected native bookings and reply")

    def change(self, reference, old, new):
        quote = self.tool("quote", kind="change", reference=reference, start=new["start"], staff=new["staff"])
        require(self.booked(self.yes(quote), new, "changed") == reference and self.is_open(old),
                "the change did not free the original time")

    def cancel(self, reference, slot):
        result = self.yes(self.tool("quote", kind="cancel", reference=reference))
        item = live_booking(self.adapter, reference)
        require(result.get("status") == "cancelled" and item is None and self.is_open(slot),
                "the cancellation did not free the native slot")

    def change_booked(self):
        old, new = self.slots()
        self.change(self.book(old), old, new)

    def cancel_booked(self):
        slot, _ = self.slots()
        self.cancel(self.book(slot), slot)

    def outside(self):
        old, new = self.slots()
        reference = self.direct(old, self.customer)
        require(any(item["reference"] == reference for item in self.tool("my_bookings")["bookings"]),
                "the desk did not list the direct booking")
        self.change(reference, old, new)
        self.cancel(reference, new)

    def ownership(self):
        slot, new = self.slots()
        reference = self.direct(slot, self.other_customer)
        saved = self.adapter.get(reference)
        owner = self.tool("status", client=self.other, reference=reference)
        require(owner.get("booking", {}).get("reference") == reference, "the owner could not read the direct booking")
        listed = self.tool("my_bookings")["bookings"]
        responses = [self.tool("status", reference=reference)]
        responses += [self.tool("quote", kind=kind, reference=reference, start=new["start"])
                      for kind in ("change", "cancel")]
        require(all(refused(response, "not_yours") for response in responses)
                and all(row["reference"] != reference for row in listed) and self.adapter.get(reference) == saved,
                "the desk exposed or allowed access to someone else's booking")

    def price(self):
        change = self.options.get("price_change")
        if change is None:
            raise Skip("no test price configured")
        set_price = getattr(self.adapter, "set_test_price", None)
        require(callable(set_price), "the adapter needs set_test_price(service, cents) on the disposable test copy")
        slot, _ = self.slots(change["service"])
        old = next(item["price_cents"] for item in self.adapter.services() if item["id"] == slot["service"])
        require(change["cents"] != old, "the opted-in test price must differ from the current price")
        quote = self.quote(slot)
        before = self.customer_refs(self.customer)
        try:
            set_price(slot["service"], change["cents"])
            result = self.yes(quote)
            fresh = result.get("quote", {})
            require(result.get("status") == "terms_changed" and self.customer_refs(self.customer) == before
                    and fresh.get("terms", {}).get("total_cents") == change["cents"],
                    "the old yes was accepted or the new price was not quoted")
            self.booked(self.yes(fresh), slot)
        finally:
            try:
                set_price(slot["service"], old)
            except Exception:
                raise CheckFailed(f"could not restore service {slot['service']} to {old} cents") from None

    def late(self):
        template, target = self.slots()
        now = datetime.fromtimestamp(time(), self.zone)
        cutoff = now + self.notice
        slot = self.options.get("late_slot")
        if slot is None:
            days = min(31, (cutoff.date() - now.date()).days + 1)
            slot = next((slot for slot in self.times(template["service"], template["staff"], now, days)
                         if now <= instant(slot) < cutoff), None)
        require(slot is not None, "configure a direct late_slot inside the notice period on the test copy")
        reference = self.direct(slot, self.customer)
        before = self.adapter.get(reference)
        target = target if target["service"] == slot["service"] else self.slots(slot["service"])[1]
        result = self.tool("quote", kind="change", reference=reference, start=target["start"])
        require(result.get("reason") == "notice" and self.adapter.get(reference) == before,
                "the desk did not refuse a late change")

    def cleanup(self):
        cleanup(self.adapter, self.references, (f"act:{approval}:1" for approval in self.approvals),
                customers=(self.customer, self.other_customer))
        self.approvals.clear()
        self.references.clear()


def _inputs(args):
    if args.settings is None:
        adapter, settings = load_adapter(args.adapter, args.adapter_settings)
        options = {"zone": settings.get("zone", "UTC"), **settings.get("check", {})}
        return args.mcp, args.tokens, adapter, options
    desk = load_settings(args.settings, os.environ)
    require(args.mcp or desk.listen_port, "specify --mcp when the desk uses an automatically assigned port")
    host = desk.listen["host"]
    if ":" in host:
        host = f"[{host}]"
    adapter, settings = load_adapter(desk.adapter["module"], args.settings, settings=desk.adapter["settings"])
    options = {
        **settings.get("check", {}), "zone": desk.zone, "notice_minutes": desk.notice_minutes,
        "request_id_meta_key": desk.request_id_meta_key,
    }
    return args.mcp or f"http://{host}:{desk.listen_port}/mcp", args.tokens or desk.identity_path, adapter, options


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check a desk against a disposable booking-system test copy.")
    for flag in ("mcp", "tokens", "adapter", "adapter-settings"):
        parser.add_argument("--" + flag)
    parser.add_argument("--settings", metavar="DESK_JSON", help="Use the running desk's settings file")
    args = parser.parse_args(argv)
    if args.settings is None and not all((args.mcp, args.tokens, args.adapter, args.adapter_settings)):
        parser.error("give --settings or all of --mcp, --tokens, --adapter and --adapter-settings")
    if args.settings is not None and (args.adapter is not None or args.adapter_settings is not None):
        parser.error("--settings supplies the adapter and its settings")
    print(HEADER)
    try:
        endpoint, customer_map, adapter, options = _inputs(args)
        url = urlsplit(endpoint)
        require(url.scheme in ("http", "https") and url.hostname and not url.username and not url.password,
                "give an HTTP or HTTPS MCP URL without credentials")
        timeout = float(options.get("mcp_timeout_seconds", 60))
        require(isfinite(timeout) and timeout > 0, "mcp_timeout_seconds must be a positive finite number")
        tokens = json.loads(Path(customer_map).read_text(encoding="utf-8"))
        require(isinstance(tokens, dict) and len(tokens) >= 2, "two customer identities are required")
        identity = BearerFileIdentity(customer_map)
        clients, customers = [], []
        for token in list(tokens)[:2]:
            contact = identity.resolve({"Authorization": "Bearer " + token})
            require(contact is not None, "a customer identity is invalid")
            customer = adapter.find_customer(contact) or adapter.create_customer(contact)
            customers.append(customer["id"])
            clients.append(MCP(url, token, timeout))
        require(customers[0] != customers[1], "the identities must map to different native customers")
        check = Journeys(adapter, options, clients, customers)
    except CheckFailed as error:
        print(f"FAIL setup: {error}")
        return 1
    except Exception:
        print("FAIL setup: could not open the desk, customer identities, or test adapter")
        return 1

    failed = False
    for name, run in (
        ("plain booking", check.plain), ("busy slot refused", check.busy), ("request retry", check.retry),
        ("change frees the old time", check.change_booked), ("cancel frees the time", check.cancel_booked),
        ("booking made outside the desk", check.outside), ("another customer refused", check.ownership),
        ("price change", check.price), ("late change", check.late), ("approval misuse", check.approval_misuse),
    ):
        try:
            try:
                note = run()
            finally:
                check.cleanup()
        except Skip as error:
            print(f"SKIP {name}: {error}")
        except CheckFailed as error:
            print(f"FAIL {name}: {error}")
            failed = True
        except Exception:
            print(f"FAIL {name}: the desk or test system returned an unexpected error")
            failed = True
        else:
            print(f"PASS {name}{note or ''}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
