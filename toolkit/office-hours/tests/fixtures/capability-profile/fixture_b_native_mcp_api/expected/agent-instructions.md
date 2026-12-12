# Agent instructions: Ridge Cycles

- **Serving origin:** `https://ridge-cycles.example`
- **Artifact guarantee:** Spec-valid merchant capability declaration only; not proof that any assistant discovered it or completed a live transaction.
- **Discovery note:** Do not assume any assistant auto-discovers this file. Merchants may link or paste it in public help pages or developer docs without installing a booking desk or supporting a discovery protocol.

## Merchant contact

- Phone: +1-555-0142 | Contact page: https://ridge-cycles.example/contact | Hours: Tue-Sat 09:00-18:00 local time

## Journeys

### book: Book a bicycle tune-up

- **Status:** `supported` (verification level: `observed`)
- **Interfaces:**
  - `existing_mcp` — https://ridge-cycles.example/mcp: Book or reschedule bicycle tune-ups with Ridge Cycles. (auth active (oauth2))
  - `authenticated_web` — https://ridge-cycles.example/service/book: Signed-in web service booking form. (auth active (session_cookie))
- **Required inputs:** `service_package`, `date`, `time`, `bike_type`
- **Material terms:** Price: $85.00 basic tune-up; $165.00 full overhaul; Tax & fees: Parts tax applied at shop pickup if extra parts are approved; Deposit: $0.00 due now; pay at shop pickup; Cancellation/change: Free reschedule or cancel up to 12 hours before drop-off.; Waivers/eligibility: Standard repair estimate approval signed at drop-off for parts over $25.
- **Identity:** `customer_account` (required=true) — Customer signs in with their Ridge Cycles account via OAuth 2.0 or web session.
- **Write/consent approval:** `explicit_human_approval` (required=true) — Show exact package price, drop-off time, and 12-hour policy and obtain customer confirmation before booking.
- **Staff fallback:** `phone` (tel:+1-555-0142) — Call the service counter Tue-Sat 09:00-18:00 local time.

### change: Reschedule a bicycle tune-up

- **Status:** `supported` (verification level: `observed`)
- **Interfaces:**
  - `existing_mcp` — https://ridge-cycles.example/mcp: Book or reschedule bicycle tune-ups with Ridge Cycles. (auth active (oauth2))
  - `authenticated_web` — https://ridge-cycles.example/service/manage: Signed-in web appointment management page. (auth active (session_cookie))
- **Required inputs:** `booking_reference`, `new_date`, `new_time`
- **Material terms:** Price: $0.00 reschedule fee; Tax & fees: none; Deposit: $0.00 due now; Cancellation/change: Free reschedule up to 12 hours before drop-off.; Waivers/eligibility: Applies only to unstarted service appointments.
- **Identity:** `customer_account` (required=true) — Signed-in account must own the appointment.
- **Write/consent approval:** `explicit_human_approval` (required=true) — Confirm old and new drop-off times with the customer before committing the change.
- **Staff fallback:** `phone` (tel:+1-555-0142) — Call the service counter for same-day changes.

### cancel: Cancel a bicycle tune-up

- **Status:** `supported` (verification level: `observed`)
- **Interfaces:**
  - `existing_api` — https://api.ridge-cycles.example/v1/appointments/cancel: REST endpoint to cancel a signed-in customer's bicycle tune-up. (auth active (oauth2))
- **Required inputs:** `booking_reference`
- **Material terms:** Price: $0.00 cancellation fee up to 12 hours before drop-off; Tax & fees: none; Deposit: No deposit was collected.; Cancellation/change: Free cancellation up to 12 hours before drop-off; late cancellations require calling staff.; Waivers/eligibility: Irreversible once cancelled; customer must book a new slot.
- **Identity:** `customer_account` (required=true) — OAuth 2.0 customer token scoped to appointments:write.
- **Write/consent approval:** `explicit_human_approval` (required=true) — Cancellation is irreversible; confirm reference and policy with customer first.
- **Staff fallback:** `phone` (tel:+1-555-0142) — Call the service counter for cancellations inside 12 hours.
