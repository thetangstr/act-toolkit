"""Quote never looks up a guest's contact, so it can't tell anyone who is a customer."""

import json
import os
import re
import secrets
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from actdesk import server
from actdesk.adapter import AdapterError
from actdesk.adapters.shopmonkey import Shopmonkey
from actdesk.identity import Guests
from actdesk.journal import Journal
from actdesk.settings import SettingsError
from actdesk.testing.shopmonkey_fake import seeded
from actdesk.tests.test_easy_appointments import response, stub
from actdesk.tests.test_guest import PHONE, GuestFixture, session


def normalised(raw):
    """The raw tool answer with its IDs and fingerprints blanked, so two answers compare byte for byte."""
    raw = re.sub(r'^\{"jsonrpc": "2.0", "id": \d+,', '{"jsonrpc": "2.0", "id": 0,', raw)
    return re.sub(r'\\?"(approval_id|operation_id|fingerprint|revision)\\?": \\?"[^"\\]*\\?"', r'"\1": "-"', raw)


class QuoteContactTests(GuestFixture):
    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, customers="create")
        self.phoebe_booking = self.system.add_booking(
            {**self.slot, "start": f"{self.day}T12:00:00+00:00"}, self.phoebe["id"])["reference"]

    def quote_as(self, label, contact):
        self.as_poppy(session(label))
        result = self.tool("quote", {"service": "S1", "start": self.start, "name": "Phoebe", **contact})
        return result, normalised(self.raw[-1])

    def strict_phone_lookup(self):
        """Phone lookup as Easy!Appointments and Shopmonkey do it: a number on several customers matches none."""
        def find(phone, ignoring=()):
            rows = [dict(c) for c in self.system._customers.values() if c["phone"] == phone and c["id"] not in ignoring]
            if len(rows) > 1:
                raise AdapterError("ambiguous_customer")
            return rows[0] if rows else None
        self.system.find_customer_by_phone = find

    def test_a_known_contact_gets_the_same_answer_as_an_unknown_one(self):
        self.start_http()
        for case, (known, unknown) in enumerate((({"email": "p@example.test"}, {"email": "nobody@example.test"}),
                               ({"phone": PHONE}, {"phone": "+15550999"}),
                               ({"email": "p@example.test", "phone": PHONE},
                                {"email": "nobody2@example.test", "phone": "+15550998"}))):
            with self.subTest(contact=known):
                (mine, raw_mine), (theirs, raw_theirs) = (self.quote_as(f"known-{case}", known),
                                                          self.quote_as(f"unknown-{case}", unknown))
                self.assertIn("approval_id", mine, mine)
                self.assertEqual(raw_mine, raw_theirs)
                self.assertNotIn(self.phoebe_booking, json.dumps(self.tool("my_bookings")))

    def test_an_unbound_quote_looks_nothing_up(self):
        calls = []
        record = lambda name: lambda *args, **kwargs: calls.append(name)
        self.system.find_customer = record("find_customer")
        self.system.find_customer_by_phone = record("find_customer_by_phone")
        self.start_http()
        with patch.object(Guests, "find_by_phone", record("find_by_phone")):
            result, _ = self.quote_as("no-lookups", {"email": "p@example.test", "phone": PHONE})
        self.assertIn("approval_id", result, result)
        self.assertEqual(calls, [])

    def test_the_new_record_holds_only_the_typed_details_and_the_journal_none(self):
        created = []
        create = self.system.create_customer
        self.system.create_customer = lambda details: created.append(dict(details)) or create(details)
        self.start_http()
        result, _ = self.quote_as("record", {"email": "p@example.test", "phone": PHONE})
        booked = self.tool("confirm", {"approval_id": result["approval_id"], "answer": "yes"})
        self.assertEqual(created, [{"name": "Phoebe", "email": "p@example.test", "phone": PHONE}])
        self.assertNotEqual(self.system.get(booked["reference"])["customer"], self.phoebe["id"])
        with Journal(self.state_dir).transaction() as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            dump = json.dumps({table: [list(row) for row in db.execute(f"SELECT * FROM {table}")] for table in tables})
        for private in ("p@example.test", PHONE, "5550100", "Phoebe"):
            self.assertNotIn(private, dump)

    def test_a_refused_duplicate_email_gets_a_quote_with_a_placeholder_email(self):
        """Easy!Appointments refuses a second customer with an email already in use (HTTP 400, `rejected`), so the
        desk retries once with an address it owns; malformed details still refuse alike."""
        create, created = self.system.create_customer, []

        def unique_emails(details):
            taken = {c["email"] for c in self.system._customers.values()}
            if details.get("email") in taken or "@" not in details.get("email", "@") or "!" in details["phone"]:
                raise AdapterError("rejected")
            created.append(details)
            return create(details)

        self.system.create_customer = unique_emails
        self.start_http()
        (known, raw_known), (_, raw_unknown) = (self.quote_as("duplicate", {"email": "p@example.test", "phone": PHONE}),
                                                self.quote_as("fresh", {"email": "new@example.test", "phone": PHONE}))
        self.assertIn("approval_id", known, known)
        self.assertEqual(raw_known, raw_unknown)
        self.assertRegex(created[0]["email"], r"^guest-[0-9a-f]{16}@guest\.invalid$")
        self.assertEqual((created[0]["name"], created[0]["phone"]), ("Phoebe", PHONE))
        before = dict(self.system._customers)
        refused = [self.quote_as(f"malformed-{case}", contact)[0] for case, contact in enumerate(
            ({"email": "not-an-address"}, {"email": "p@example", "phone": PHONE}, {"phone": "+1555!"},
             {"email": "nobody@example.test", "phone": "+1555!"}))]
        self.assertEqual({(r["status"], r["reason"], r["message"]) for r in refused},
                         {("refused", "contact_required", refused[0]["message"])})
        self.assertEqual(self.system._customers, before)

    def test_a_quote_in_flight_never_replaces_a_claim_the_reference_finishes(self):
        """An unverified bind never replaces a verified binding."""
        create, done = self.system.create_customer, []

        def slow_create(details):  # the same reference finishes a claim while quote is creating its customer
            done.append(self.claim())
            return create(details)

        self.system.create_customer = slow_create
        self.start_http()
        self.as_poppy(session("racer"))
        self.tool("quote", {"service": "S1", "start": self.start, "name": "Phoebe", "email": "other@example.test"})
        self.assertEqual(done[0]["status"], "claimed")
        self.assertIn(self.phoebe_booking, json.dumps(self.tool("my_bookings")))

    def test_a_token_caller_sets_aside_customers_quote_made_with_its_email(self):
        """A guest's duplicate of a token customer's email doesn't hide the token customer."""
        def find(contact, ignoring=()):
            rows = [dict(c) for c in self.system._customers.values()
                    if c["email"] == contact["email"] and c["id"] not in ignoring]
            if len(rows) > 1:
                raise AdapterError("ambiguous_customer")
            return rows[0] if rows else None
        self.system.find_customer = find
        self.start_http()
        self.assertIn("approval_id", self.quote_as("copycat", {"email": self.c1["email"]})[0])
        self.as_token()
        self.assertIn("bookings", self.tool("my_bookings"))

    def test_a_claim_moves_a_duplicates_binding_and_leaves_its_bookings(self):
        self.strict_phone_lookup()
        self.start_http()
        offer, _ = self.quote_as("returning", {"email": "p@example.test", "phone": PHONE})
        early = self.tool("confirm", {"approval_id": offer["approval_id"], "answer": "yes"})["reference"]
        duplicate = self.system.get(early)["customer"]
        self.assertNotEqual(duplicate, self.phoebe["id"])
        self.assertEqual(self.claim()["status"], "claimed")
        self.assertEqual([row["phone"] for row in self.outbox()], [PHONE])
        self.assertEqual([b["reference"] for b in self.tool("my_bookings")["bookings"]], [self.phoebe_booking])
        self.assertEqual(self.tool("status", {"reference": early})["reason"], "not_yours")
        self.assertEqual((self.system.get(early)["customer"], self.system.get(early)["live"]), (duplicate, True))

    def test_two_customers_on_a_number_still_match_none(self):
        """Only customers the desk made at quote are set aside; a shared household number stays unclaimable."""
        self.strict_phone_lookup()
        self.system.create_customer({"name": "Phoebe's son", "email": "son@example.test", "phone": PHONE})
        self.start_http()
        self.as_poppy(session("household"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        self.assertEqual(self.outbox(), [])


    def test_a_desk_made_customer_claims_after_staff_change_or_add_their_phone(self):
        """The only customer with the number gets the code, whoever made it."""
        self.strict_phone_lookup()
        self.start_http()
        for case, contact in enumerate(({"phone": "+15550161"}, {"email": "pat@example.test"})):
            with self.subTest(contact=contact):
                self.quote_as(f"pat-{case}", contact)
                pat = self.system._customers[max(self.system._customers, key=lambda id: int(id[1:]))]
                pat["phone"] = corrected = f"+1555016{2 + case}"  # staff fix the record in the booking system
                self.as_poppy(session(f"pat-{case}-second"))
                self.assertEqual(self.claim(corrected)["status"], "claimed")
                self.assertEqual([row["phone"] for row in self.outbox()], ["+15550162", "+15550163"][:case + 1])

    def test_a_wrapped_lookup_keeps_ignoring_so_a_quote_cannot_block_a_claim(self):
        """A decorator without functools.wraps still gets `ignoring`."""
        self.strict_phone_lookup()
        inner = self.system.find_customer_by_phone
        self.system.find_customer_by_phone = lambda *args, **kwargs: inner(*args, **kwargs)
        self.start_http()
        self.quote_as("attacker", {"phone": PHONE})
        self.as_poppy(session("phoebe-new-assistant"))
        self.assertEqual(self.claim()["status"], "claimed")
        self.assertEqual([row["phone"] for row in self.outbox()], [PHONE])

    def test_a_wrapper_that_hides_a_one_argument_lookup_answers_unavailable(self):
        """The startup check passes a (*args, **kwargs) wrapper, so a lookup without
        `ignoring` shows only at call time. The claim tools refuse, log the method once per call, and never look
        the number up without `ignoring`."""
        calls = []

        def one_argument(phone):
            calls.append(phone)
            return None

        self.system.find_customer_by_phone = lambda *args, **kwargs: one_argument(*args, **kwargs)
        self.start_http()
        self.quote_as("maker", {"phone": "+15550930"})
        self.as_poppy(session("claimer"))
        for name, arguments in (("claim_start", {"phone": PHONE}), ("claim_finish", {"phone": PHONE, "code": "123456"})):
            with self.subTest(name=name), self.assertLogs("actdesk.identity", "ERROR") as logs:
                self.assertEqual(self.tool(name, arguments), {"status": "refused", "reason": "unavailable"})
            self.assertEqual(len(logs.output), 1)
            self.assertIn("find_customer_by_phone", logs.output[0])
        self.assertEqual((calls, self.outbox()), ([], []))

    def test_a_guest_desk_that_creates_customers_needs_a_phone_lookup_with_ignoring(self):
        """Without `ignoring`, one quote with a customer's number blocks their claims."""
        def one_argument(phone):
            return None

        for lookup in (one_argument, None):
            with self.subTest(lookup=lookup):
                self.system.find_customer_by_phone = lookup
                with self.assertRaisesRegex(SettingsError, "find_customer_by_phone"):
                    server._DeskHTTP(self.settings, self.system, self.clock, None).server_close()
                existing_only = replace(self.settings, customers="existing_only")
                server._DeskHTTP(existing_only, self.system, self.clock, None).server_close()

    def test_a_none_phone_from_the_booking_system_still_quotes(self):
        """A customer the booking system returns with no phone still gets a quote."""
        create = self.system.create_customer
        self.system.create_customer = lambda details: {**create(details), "phone": None}
        self.start_http()
        self.assertIn("approval_id", self.quote_as("no-phone", {"email": "np@example.test"})[0])


class ShopmonkeyPagedPhoneSearch(unittest.TestCase):
    """The phone search follows meta.hasMore, up to marker_search_pages pages."""

    def setUp(self):
        token = secrets.token_urlsafe(16)
        self.fake = seeded(token)
        url = self.enterContext(self.fake.serve())
        self.enterContext(patch.dict(os.environ, {"ACTDESK_TEST_SHOPMONKEY_TOKEN": token}))
        self.adapter = Shopmonkey({
            "token_env": "ACTDESK_TEST_SHOPMONKEY_TOKEN", "base_url": url, "zone": "UTC", "bays": 1,
            "hours": {"mon": ["08:00", "17:00"]}, "service_minutes": {}, "marker_search_pages": 3,
            "lock_file": str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "write.lock")})
        self.jordan = next(row for row in self.fake.customers.values()
                           if row["emails"] and row["emails"][0]["email"] == "jordan.customer@example.test")
        self.phone = self.jordan["phoneNumbers"][0]["number"]

    def page(self, endless=False):
        """Newest first, two to a page, honouring skip; or a search whose every page says there is more."""
        search = self.fake._search_phone

        def paged(body):
            rows, skip = list(reversed(search(body)["data"])), int(body.get("skip", 0))
            return {"success": True, "data": rows[:2] if endless else rows[skip:skip + 2],
                    "meta": {"hasMore": endless or skip + 2 < len(rows)}}

        self.fake._search_phone = paged

    def duplicates(self, count):
        return {self.adapter.create_customer({"name": "X", "phone": self.phone})["id"] for _ in range(count)}

    def test_the_real_customer_on_a_later_page_is_found(self):
        made = self.duplicates(2)
        self.page()
        self.assertEqual(self.adapter.find_customer_by_phone(self.phone, ignoring=made)["id"], self.jordan["id"])

    def test_running_out_of_pages_matches_none(self):
        made = self.duplicates(1)
        self.page(endless=True)
        with self.assertRaises(AdapterError) as raised:
            self.adapter.find_customer_by_phone(self.phone, ignoring=made)
        self.assertEqual(raised.exception.code, "ambiguous_customer")


class EasyAppointmentsDuplicatePhone(unittest.TestCase):
    def test_phone_lookup_can_set_aside_customers_the_desk_made(self):
        rows = [{"id": 7, "firstName": "Parent", "lastName": "", "email": "p@example.test", "phone": "555-0100"},
                {"id": 8, "firstName": "Guest", "lastName": "", "email": "g@example.test", "phone": "555 0100"}]
        with stub(lambda *_: response(rows)) as (adapter, _):
            with self.assertRaises(AdapterError):
                adapter.find_customer_by_phone("555 0100")
            self.assertEqual(adapter.find_customer_by_phone("555 0100", ignoring={"8"})["id"], "7")

    def test_email_lookup_can_set_aside_customers_the_desk_made(self):
        """A token caller never binds to a customer a guest made with its email."""
        rows = [{"id": 8, "firstName": "Guest", "lastName": "", "email": "p@example.test", "phone": ""}]
        with stub(lambda *_: response(rows)) as (adapter, _):
            self.assertEqual(adapter.find_customer({"email": "p@example.test"})["id"], "8")
            self.assertIsNone(adapter.find_customer({"email": "p@example.test"}, ignoring={"8"}))
