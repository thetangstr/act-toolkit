# Survey: Ridgeline Bike Rentals

Depth: outside
Runs on: a vendor's system
Surveyed: 2026-12-01
Business: https://ridgeline-bikes.example/

## 1. For the owner

Ridgeline hires city bikes by the half day and accepts reservations through BookVendor. [F1, F2, F4] An assistant can answer questions about the price and cancellation cutoff from the public pages. [F1, F3] To check an assistant booking, please set up a vendor sandbox and tell us how test refunds should be handled. [F10, F20]

## 2. What it offers

City bikes cost $18 per half day. [F1] Customers select a date and pickup time. [F2]

## 3. What a customer does today

The customer picks a pickup time, requests a bike and receives an email after acceptance. [F2, F6]

### Job: Hire a city bike

| Step | Today | Customer supplies | System | Rule | Person | Time | Findings |
|---|---|---|---|---|---|---|---|
| find | Read the rate on the public page. | None | Website | Half-day hire | None | On viewing the page | F1 |
| choose | Pick a date and pickup time. | Date and pickup time | BookVendor | Half-day hire | None seen | At selection | F1, F2, F4 |
| availability | The public form asks for a date and time. The vendor documents an open slots list. | Date | BookVendor | A slot has to be open | None seen | Before submission | F2, F5, F11 |
| price | See the half-day rate. | None | Website | $18 per half day | None | Before submission | F1 |
| hold | n/a: The hire page describes going from selection to a request. | — | — | — | — | — | F2, F6 |
| commit | Request the hire. The vendor documents a request reference. | Date and pickup time | BookVendor | Acceptance comes later | None seen | At submission | F2, F6, F11 |
| pay | The vendor documents a hosted checkout. Ridgeline's payment screen was not checked. | Not checked | BookVendor | Not checked | Not checked | Not checked | F8 |
| confirm | Look for the acceptance email. | Not checked | Email and BookVendor | Email follows acceptance | Not checked | After acceptance | F2, F9, F12 |
| change | n/a: The vendor exposes no booking edit operation. | — | — | — | — | — | F7 |
| cancel | Cancel before the cutoff. The vendor documents a cancellation operation. | Booking reference | BookVendor | By noon the day before pickup | None seen | Before the cutoff | F3, F7 |
| after | n/a: This job ends when the hire is accepted or cancelled. | — | — | — | — | — | |

## 4. The systems and the way in

Ridgeline's public hire page links to BookVendor's reservations page. [F4]

| Workflow | The vendor's system | Findings |
|---|---|---|
| read availability | yes | F5 |
| create | yes | F6 |
| change | no | F7 |
| cancel | yes | F7 |
| payment | vendor checkout only | F8 |
| refund | not found | F20 |

## 5. Sign-up, sign-in and who the customer is

The hire page says customers receive an email after acceptance. [F2] Sign-up and sign-in were not checked.

## 6. The rules

A half-day hire costs $18. [F1] Cancel by noon the day before pickup. [F3] The vendor's refund process was not found. [F20]

## 7. What an assistant can do here today

- Findable: seen working. The public page lists city bike hire. [F1]
- Answerable: seen working. The rate and cancellation cutoff are published. [F1, F3]
- Requestable: cannot tell from outside. The vendor documents a create operation. [F6, F11]
- Bookable: cannot tell from outside. The vendor documents separate requested and confirmed states. [F9, F12]

## 8. The front desk for this business

The proposed desk lets a customer see what is offered and get a price. After sandbox checks, it can check availability, send a booking request, check status and cancel an eligible hire. [F1, F3, F5, F6, F7, F9, F10]

The vendor's hosted checkout leaves a gap for taking payment in the desk. [F8]

The approval and interaction steps below are documented in the [assistant app research dated 2026-12-01](../knowledge/apps.md).

- ChatGPT: Show the rate, cancellation cutoff and pickup slots in chat. Use the desk's approval card for requests and cancellations, then show status.
- Claude: After the customer connects the desk, show the rate, cutoff and pickup slots in chat. Use the desk's approval card for requests and cancellations, then show status.
- Gemini: Show the rate, cutoff and pickup slots in chat through the connected desk. Use the desk's approval card for requests and cancellations, then show status.
- Muse: Show the rate, pickup slots and cancellation cutoff in chat. Use the app's prompt to approve requests and cancellations, then show status.

## 9. The work

### Task 1: Answer hire questions in chat

- Heading: workflows
- Where: new
- Needs: nothing
- Check: An answer to a city bike hire question gives $18 per half day and the cancellation cutoff.
- Unlocks: answerable

Add a read-only action for the price and noon cancellation cutoff. [F1, F3]

### Task 2: Request a hire and show its status

- Heading: transact
- Where: BookVendor sandbox
- Needs: An owner-created sandbox account with booking read and create permissions and staff permission for the owner to accept a test booking.
- Check: A test request returns a reference, which the judge can find as requested in the booking list. The owner accepts it in Sandbox Bookings. The judge then sees the same reference as confirmed.
- Unlocks: bookable

Read open slots with `GET /availability` and submit the chosen slot with `POST /bookings`. Read `GET /bookings` by reference to show the current status in chat. Reuse the original reference on retry. [F5, F6, F9, F10]

### Task 3: Check test charges and cancellations

- Heading: transact
- Where: BookVendor sandbox
- Needs: The sandbox from task 2 with test payment and cancellation permissions.
- Check: The vendor reports a successful simulated charge. A cancellation before the cutoff shows `cancelled` for the same booking reference in the booking list.
- Unlocks: bookable

Charge a test booking in the vendor's checkout in test mode and read the simulated result. Before the cutoff, cancel the test booking with `POST /bookings/{id}/cancel` and read its status in `GET /bookings`. [F3, F7, F8, F9]

### Task 4: Check test refunds

- Heading: transact
- Where: BookVendor sandbox
- Needs: A simulated charge from task 3 and the test refund path from Decision 2.
- Check: The judge can read the test refund result for the original simulated charge.
- Unlocks: bookable

Apply the owner's agreed sandbox refund procedure to the simulated charge and show the refund result. [F8, F20]

## 10. How to check it

### Outcomes

| Job | Outcome | Expected | Requested looks like | Confirmed looks like | Findings |
|---|---|---|---|---|---|
| Hire a city bike | success | The owner accepts the test hire in Sandbox Bookings and the customer sees confirmation. | The booking reference appears with status `requested`. | The same reference appears with status `confirmed` and the customer receives the acceptance email. | F2, F6, F9, F10 |
| Hire a city bike | not available | Show no slot at the chosen time and offer another open slot. | There is no request reference for the unavailable slot. | There is no confirmed hire at that time for the customer. | F5, F9 |
| Hire a city bike | change | n/a: The vendor exposes no edit operation. | — | — | F7 |
| Hire a city bike | cancel | Cancel an eligible hire and show the vendor's resulting status. | The customer asks to cancel and the vendor response is pending. | The vendor's list shows `cancelled` for that reference. | F3, F7, F9 |
| Hire a city bike | repeated request | The proposed desk returns the same reference on retry, with one vendor booking record. | The original reference still shows `requested` before acceptance. | The original reference shows `confirmed` after acceptance. | F6, F9 |
| Hire a city bike | payment | In test mode, check the simulated charge result. The refund check waits for the owner to identify the test path. | The proposed desk shows payment pending. | The vendor shows a successful simulated charge. Booking acceptance appears separately in the booking list. | F8, F9, F20 |

### Where the truth is kept

The vendor documents `GET /bookings`. The judge reads the booking list in the sandbox, locates the returned reference and checks the stored status. [F9, F10] Ridgeline's own booking record could not be seen from public pages. [F21]

### Access a test needs

An owner-created BookVendor sandbox account with permission to read and create bookings is needed. The owner needs staff permission to accept the test booking. [F10] For the cancellation and payment checks, also allow cancellation and payment in that sandbox. [F7, F8]

### Test payments

Payment is not available in chat. Use the vendor's hosted checkout in test mode and read the simulated result there. [F8] The public documentation leaves the refund path open. [F20]

## 11. Decisions for the owner

### Decision 1: Can you set up the BookVendor sandbox and grant the test permissions?

- Found: The vendor documents sandbox access but the survey could only see public pages. [F10, F21]
- Recommend: The owner sets up the sandbox and enables booking reads and creation for task 2. The owner uses staff permission to accept the test booking in Sandbox Bookings. Enable test cancellation and payment for task 3.
- Otherwise: Start with the chat answers in task 1.
- Resolves: F21
- Unblocks: task 2

### Decision 2: How should we check refunds in the sandbox?

- Found: Test checkout is documented and the test refund path is missing from the public pages. [F8, F20]
- Recommend: Identify the supported sandbox refund action and the record a judge can read.
- Otherwise: Leave refunds pending and check the test charge and cancellation separately.
- Resolves: F20
- Unblocks: task 4

## 12. Not found and not checked

- The vendor refund operation and test refund path. [F20]
- The booking record used by Ridgeline. [F21]
- Not checked: Customer sign-in and the payment screen.
