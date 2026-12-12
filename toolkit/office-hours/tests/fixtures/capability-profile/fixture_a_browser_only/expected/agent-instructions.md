# Agent instructions: Harbor Kayak

- **Serving origin:** `https://harbor-kayak.example`
- **Artifact guarantee:** Spec-valid merchant capability declaration only; not proof that any assistant discovered it or completed a live transaction.
- **Discovery note:** Do not assume any assistant auto-discovers this file. Merchants may link or paste it in public help pages or developer docs without installing a booking desk or supporting a discovery protocol.

## Merchant contact

- Phone: +1-555-0101 | Contact page: https://harbor-kayak.example/contact | Hours: Daily 08:00-18:00 local time

## Journeys

### book: Book a guided kayak tour

- **Status:** `supported` (verification level: `observed`)
- **Interfaces:**
  - `signed_out_web` — https://harbor-kayak.example/book: Public online booking form for guided kayak tours. (no active OAuth/API auth claimed)
- **Required inputs:** `tour_name`, `date`, `time`, `party_size`, `customer_name`, `email_or_phone`
- **Material terms:** Price: $75.00 per paddler; Tax & fees: 8.5% local tax calculated at checkout; Deposit: Full payment due at online checkout; Cancellation/change: Free reschedule or cancellation up to 24 hours before launch by calling staff.; Waivers/eligibility: Standard paddling waiver signed before launch; minimum age 8.
- **Identity:** `guest_contact` (required=false) — No account required; guests enter name and email or phone at checkout.
- **Write/consent approval:** `web_checkout_confirmation` (required=true) — Customer reviews full total and policy on the website checkout page before paying.
- **Staff fallback:** `phone` (tel:+1-555-0101) — Call the harbor desk during daily hours 08:00-18:00 local time.

### change: Reschedule a guided kayak tour

- **Status:** `intentional_human_handoff` (verification level: `observed`)
- **Human handoff:** Intentionally handled by staff via `phone` (tel:+1-555-0101). Call +1-555-0101 daily 08:00-18:00 local time.
- **Required inputs:** `reservation_code`, `requested_new_date`
- **Material terms:** Price: $0.00 reschedule fee more than 24 hours before launch; Tax & fees: none; Deposit: Existing booking payment transfers to the new departure.; Cancellation/change: One free reschedule up to 24 hours before launch; inside 24 hours subject to staff approval.; Waivers/eligibility: Original waiver remains valid for the rescheduled date.
- **Identity:** `staff_verified` (required=true) — Staff confirms reservation code and booking name by phone.
- **Write/consent approval:** `staff_confirmation` (required=true) — Staff confirms the new departure time directly with the customer.

### cancel: Cancel a guided kayak tour

- **Status:** `intentional_human_handoff` (verification level: `observed`)
- **Human handoff:** Intentionally handled by staff via `phone` (tel:+1-555-0101). Call +1-555-0101 daily 08:00-18:00 local time.
- **Required inputs:** `reservation_code`
- **Material terms:** Price: Full refund up to 24 hours before launch; non-refundable inside 24 hours; Tax & fees: Original local tax refunded in full when eligible; Deposit: Refunded to original payment method within 5 business days; Cancellation/change: Cancel by phone at least 24 hours before launch for a full refund.; Waivers/eligibility: Weather cancellations initiated by Harbor Kayak receive a full refund.
- **Identity:** `staff_verified` (required=true) — Staff confirms reservation code and booking name by phone.
- **Write/consent approval:** `staff_confirmation` (required=true) — Staff verifies refund eligibility and confirms cancellation on the call.
