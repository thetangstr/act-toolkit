# Customer and assistant guide: Ridge Cycles

- **Website:** https://ridge-cycles.example
- **Important notice:** This summary is a merchant declaration only. It does not prove that any assistant discovered it or completed a live transaction.
- **Discovery note:** Do not assume any assistant auto-discovers this file. Publish or link it in public help pages or developer docs as needed.

## Contact

- Phone: +1-555-0142 | Contact page: https://ridge-cycles.example/contact | Hours: Tue-Sat 09:00-18:00 local time

## Available actions

### Book a bicycle tune-up (book)

- **Availability:** Available (observed in merchant documentation or site)
- **How to complete:**
  - MCP server — https://ridge-cycles.example/mcp: Book or reschedule bicycle tune-ups with Ridge Cycles. (customer sign-in required)
  - Signed-in web page — https://ridge-cycles.example/service/book: Signed-in web service booking form. (customer sign-in required)
- **Information needed:** service_package, date, time, bike_type
- **Pricing and terms:** Price: $85.00 basic tune-up; $165.00 full overhaul; Tax and fees: Parts tax applied at shop pickup if extra parts are approved; Deposit: $0.00 due now; pay at shop pickup; Cancellation and changes: Free reschedule or cancel up to 12 hours before drop-off.; Waivers and eligibility: Standard repair estimate approval signed at drop-off for parts over $25.
- **Account / contact check:** Required — Customer signs in with their Ridge Cycles account via OAuth 2.0 or web session.
- **Before confirming:** Confirmation required — Show exact package price, drop-off time, and 12-hour policy and obtain customer confirmation before booking.
- **Need staff help:** phone (tel:+1-555-0142) — Call the service counter Tue-Sat 09:00-18:00 local time.

### Reschedule a bicycle tune-up (change)

- **Availability:** Available (observed in merchant documentation or site)
- **How to complete:**
  - MCP server — https://ridge-cycles.example/mcp: Book or reschedule bicycle tune-ups with Ridge Cycles. (customer sign-in required)
  - Signed-in web page — https://ridge-cycles.example/service/manage: Signed-in web appointment management page. (customer sign-in required)
- **Information needed:** booking_reference, new_date, new_time
- **Pricing and terms:** Price: $0.00 reschedule fee; Tax and fees: none; Deposit: $0.00 due now; Cancellation and changes: Free reschedule up to 12 hours before drop-off.; Waivers and eligibility: Applies only to unstarted service appointments.
- **Account / contact check:** Required — Signed-in account must own the appointment.
- **Before confirming:** Confirmation required — Confirm old and new drop-off times with the customer before committing the change.
- **Need staff help:** phone (tel:+1-555-0142) — Call the service counter for same-day changes.

### Cancel a bicycle tune-up (cancel)

- **Availability:** Available (observed in merchant documentation or site)
- **How to complete:**
  - REST API — https://api.ridge-cycles.example/v1/appointments/cancel: REST endpoint to cancel a signed-in customer's bicycle tune-up. (customer sign-in required)
- **Information needed:** booking_reference
- **Pricing and terms:** Price: $0.00 cancellation fee up to 12 hours before drop-off; Tax and fees: none; Deposit: No deposit was collected.; Cancellation and changes: Free cancellation up to 12 hours before drop-off; late cancellations require calling staff.; Waivers and eligibility: Irreversible once cancelled; customer must book a new slot.
- **Account / contact check:** Required — OAuth 2.0 customer token scoped to appointments:write.
- **Before confirming:** Confirmation required — Cancellation is irreversible; confirm reference and policy with customer first.
- **Need staff help:** phone (tel:+1-555-0142) — Call the service counter for cancellations inside 12 hours.
