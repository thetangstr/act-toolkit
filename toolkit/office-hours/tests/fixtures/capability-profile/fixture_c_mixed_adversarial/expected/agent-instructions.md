# Agent instructions: Cedar Spa

- **Serving origin:** `https://cedar-spa.example`
- **Artifact guarantee:** Spec-valid merchant capability declaration only; not proof that any assistant discovered it or completed a live transaction.
- **Discovery note:** Do not assume any assistant auto-discovers this file. Merchants may link or paste it in public help pages or developer docs without installing a booking desk or supporting a discovery protocol.

## Merchant contact

- Phone: +1-555-0199 | Contact page: https://cedar-spa.example/contact | Hours: Mon-Sun 09:00-20:00 local time

## Journeys

### book: Book a massage session

- **Status:** `supported` (verification level: `declared`)
- **Interfaces:**
  - `authenticated_web` — https://cedar-spa.example/book: Signed-in web booking portal for massage appointments. (no active OAuth/API auth claimed)
- **Required inputs:** `treatment_type`, `date`, `time`
- **Material terms:** Price: $120.00 for 60-minute massage; Tax & fees: unknown; Deposit: Card on file required; charged at appointment; Cancellation/change: 24-hour cancellation notice required by phone; 50% fee for late cancellation.; Waivers/eligibility: Health intake form completed before first visit.
- **Identity:** `customer_account` (required=true) — Customer must sign into their Cedar Spa web account.
- **Write/consent approval:** `web_checkout_confirmation` (required=true) — Customer confirms card-on-file policy in the web portal.
- **Staff fallback:** `phone` (tel:+1-555-0199) — Call the front desk during spa hours.

### change: Reschedule a massage session

- **Status:** `unknown` (verification level: `declared`)
- **Availability:** Unknown. Do not guess, fabricate routes, or assume support.
- **Material terms:** Price: unknown; Tax & fees: unknown; Deposit: unknown; Cancellation/change: unknown; Waivers/eligibility: unknown
- **Identity:** `customer_account` (required=true) — Self-serve reschedule support has not been confirmed.
- **Write/consent approval:** `unknown` (required=true) — Do not assume online rescheduling is supported; contact staff to confirm.
- **Staff fallback:** `phone` (tel:+1-555-0199) — Call front desk for reschedule assistance.

### cancel: Cancel a massage session

- **Status:** `intentional_human_handoff` (verification level: `declared`)
- **Human handoff:** Intentionally handled by staff via `phone` (tel:+1-555-0199). Call front desk; internal escalation uses [REDACTED_SECRET] and must be stripped.
- **Required inputs:** `customer_name`, `appointment_date`
- **Material terms:** Price: $0.00 fee with 24+ hours notice; 50% fee inside 24 hours; Tax & fees: unknown; Deposit: Late cancellation fee charged to card on file; Cancellation/change: Must call front desk at least 24 hours ahead to avoid a 50% fee.; Waivers/eligibility: Medical exceptions reviewed by spa manager.
- **Identity:** `staff_verified` (required=true) — Front desk verifies name and appointment date by phone.
- **Write/consent approval:** `staff_confirmation` (required=true) — Staff confirms cancellation and any late fee on the phone.
