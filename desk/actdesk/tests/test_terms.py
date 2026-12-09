import hashlib
import unittest
from dataclasses import replace

from actdesk.settings import Settings
from actdesk.terms import build_terms, fingerprint


class TermsTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            business_name="Test Studio",
            zone="Europe/Lisbon",
            services_wording={"S1": "First visit"},
            rules_text="Give us 24 hours' notice.",
            payment_text="Pay at the visit.",
            notice_minutes=1440,
            identity={"kind": "bearer_file", "path_env": "DESK_CUSTOMER_FILE"},
            smtp=None,
            approval_routes=["relayed_yes"],
            request_id_meta_key=None,
            state_dir="state",
            listen={"host": "127.0.0.1", "port_env": "DESK_LISTEN_PORT"},
            adapter={"module": "example:Adapter", "settings": {}},
            extensions=None,
        )
        self.service = {
            "id": "S1", "name": "Consultation", "minutes": 50,
            "price_cents": 8000, "currency": "USD", "staff": ["P1", "P2"],
        }
        self.slots = [{"service": "S1", "staff": "P1", "start": "2030-03-12T10:15:00+00:00"}]

    def test_fingerprint_changes_with_price(self):
        before = build_terms("book", self.service, self.slots, 1, self.settings)
        self.service["price_cents"] = 9000
        after = build_terms("book", self.service, self.slots, 1, self.settings)

        self.assertEqual((before["total_cents"], after["total_cents"]), (8000, 9000))
        self.assertNotEqual(fingerprint(before), fingerprint(after))

    def test_fingerprint_changes_with_extra(self):
        before = build_terms("book", self.service, self.slots, 1, self.settings, {"room": "A"})
        after = build_terms("book", self.service, self.slots, 1, self.settings, {"room": "B"})

        self.assertEqual(before["extra"], {"room": "A"})
        self.assertNotEqual(fingerprint(before), fingerprint(after))

    def test_fingerprint_stable_key_order(self):
        first = {"z": 1, "extra": {"a": "café", "b": 2}}
        second = {"extra": {"b": 2, "a": "café"}, "z": 1}
        expected = hashlib.sha256('{"extra":{"a":"café","b":2},"z":1}'.encode("utf-8")).hexdigest()

        self.assertEqual(fingerprint(first), expected)
        self.assertEqual(fingerprint(second), expected)

    def test_terms_due_now_zero_and_payment_text(self):
        slots = self.slots + [{**self.slots[0], "staff": "P2"}]
        terms = build_terms("book", self.service, slots, 2, self.settings)

        self.assertEqual(terms, {
            "kind": "book",
            "service_name": "First visit",
            "start_local": "Tuesday, March 12, 2030, 10:15 AM",
            "end_local": "Tuesday, March 12, 11:05 AM",
            "start": "2030-03-12T10:15:00+00:00",
            "zone": "Europe/Lisbon",
            "currency": "USD",
            "minutes": 50,
            "party": 2,
            "total_cents": 16000,
            "due_now_cents": 0,
            "payment_text": "Pay at the visit.",
            "cancellation_rule": "Give us 24 hours' notice.",
            "staff": ["P1", "P2"],
            "staff_names": ["your provider", "your provider"],
            "approval_minutes": 10,
            "extra": {},
        })

    def test_start_local_has_weekday(self):
        terms = build_terms("book", self.service, self.slots, 1, self.settings)
        self.assertEqual(terms["start_local"], "Tuesday, March 12, 2030, 10:15 AM")

        self.slots[0]["start"] = "2030-03-13T01:00:00+05:30"
        terms = build_terms("book", self.service, self.slots, 1, self.settings)
        self.assertEqual(terms["start_local"], "Tuesday, March 12, 2030, 7:30 PM")

    def test_display_uses_the_configured_non_utc_zone(self):
        settings = replace(self.settings, zone="Asia/Kolkata")
        terms = build_terms("book", self.service, self.slots, 1, settings)

        self.assertEqual((terms["start_local"], terms["end_local"]),
                         ("Tuesday, March 12, 2030, 3:45 PM", "Tuesday, March 12, 4:35 PM"))

    def test_fingerprint_covers_currency_and_exact_start(self):
        before = build_terms("book", self.service, self.slots, 1, self.settings)
        service = {**self.service, "currency": "CAD"}
        changed_currency = build_terms("book", service, self.slots, 1, self.settings)
        slots = [{**self.slots[0], "start": "2030-03-12T10:15:01+00:00"}]
        changed_start = build_terms("book", self.service, slots, 1, self.settings)

        self.assertEqual(changed_currency["currency"], "CAD")
        self.assertEqual(changed_start["start"], "2030-03-12T10:15:01+00:00")
        self.assertNotEqual(fingerprint(before), fingerprint(changed_currency))
        self.assertNotEqual(fingerprint(before), fingerprint(changed_start))
