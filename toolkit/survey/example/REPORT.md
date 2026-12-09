# Survey: Tidewater Kayak Hire

Depth: with the code
Runs on: its own code
Surveyed: 2026-12-01
Business: https://tidewater-kayak.example/

## 1. For the owner

Tidewater hires single and tandem kayaks by the hour. [F1, F2] The website asks for a launch time, and the hire desk reviews requests and checks the weather before confirming. [F7, F8, F11, F14] An assistant can answer price and hours questions once it has a read-only connection. Handling weather cancellations in chat needs your decision on whether to return the deposit. [F10]

## 2. What it offers

A single kayak costs $25 per hour. [F1] A tandem costs $40 per hour. [F2] The desk opens daily from 9 a.m. to 5 p.m. [F4]

## 3. What a customer does today

The customer picks a kayak and launch time. Staff review the request before confirming. [F7, F11, F14]

### Job: Hire a kayak

| Step | Today | Customer supplies | System | Rule | Person | Time | Findings |
|---|---|---|---|---|---|---|---|
| find | Read the hire options and opening hours on the home page. | None | Website | Daily opening hours | None | On viewing the page | F1, F2, F4 |
| choose | Choose a single or tandem kayak and pick a launch time. | Kayak type and launch time | Website widget | Hourly hire | None seen | At selection | F1, F2, F11 |
| availability | The widget asks for a launch time. The slot check was not seen. | Launch time | Website widget | Staff check weather before confirmation | Hire desk | Before confirmation | F8, F11 |
| price | Read the published hourly price for the chosen kayak. | Kayak type | Website | $25 single or $40 tandem per hour | None | On viewing the page | F1, F2 |
| hold | n/a: There is no hold step in the request flow shown. | — | — | — | — | — | F14 |
| commit | Submit a request. The local booking endpoint writes a requested row. | Launch time in the widget | Booking endpoint | New status is requested | Hire desk reviews | At submission | F5, F7, F9, F11, F14 |
| pay | The local server reads a test payment setting. The customer payment step was not checked. | Not checked | Local server | Test setting only | Not checked | Not checked | F12 |
| confirm | Staff review the request and check the weather before confirmation. | None shown | Booking record | Confirmed status means accepted | Hire desk | After review | F6, F7, F8 |
| change | The published policy describes contacting the desk to cancel. A separate change step was not checked. | Not checked | Not checked | Not checked | Hire desk for cancellations | Not checked | F3 |
| cancel | Contact the café and hire desk. | Booking to cancel | Hire desk | At least 24 hours ahead | Hire desk | Before the cutoff | F3 |
| after | n/a: This job ends at the booking decision or a cancellation. | — | — | — | — | — | |

## 4. The systems and the way in

The booking entry point is `POST /bookings` at `code/app.py:17`. [F5] A single hire appears to use this route. [F9]

## 5. Sign-up, sign-in and who the customer is

The launch-time prompt is visible on the website. [F11] Customer sign-up and sign-in were not checked.

## 6. The rules

Customers contact the café and hire desk to cancel at least 24 hours ahead. [F3] The desk checks weather before confirmation. [F8] The deposit rule for a weather cancellation was not found. [F10]

## 7. What an assistant can do here today

- Findable: seen working. The public page lists the desk and its hours. [F4]
- Answerable: seen working. Prices for both kayak types are published. [F1, F2]
- Requestable: seen working. The booking handler records a request. [F5, F14]
- Bookable: seen not working. The handler leaves requests for staff review. [F6, F7, F14]

## 8. The front desk for this business

The proposed desk lets a customer see what is offered, get a price, send a booking request, and check status. It refers change requests to staff and keeps the original booking until staff approve a replacement. It sends a request to cancel to the hire desk. [F1, F2, F3, F5, F6, F7, F14]

The approval and interaction steps below are documented in the [assistant app research dated 2026-12-01](../knowledge/apps.md).

- ChatGPT: Show kayaks, prices and hours in chat. Use the desk's approval card to submit the request or ask to cancel, then show status.
- Claude: Show kayaks, prices and hours in chat after the customer connects the desk. Use the desk's approval card for requests and cancellations, then show status.
- Gemini: Show kayaks, prices and hours in chat through the connected desk. Use the desk's approval card for requests and cancellations, then show status.
- Muse: Show kayaks, prices and hours in chat. Give the price and cancellation cutoff, use the app's prompt to approve requests and cancellations, then show status.

## 9. The work

### Task 1: Answer kayak hire questions in chat

- Heading: workflows
- Where: new
- Needs: nothing
- Check: For a single or tandem hire, the answer gives the published hourly price and says the desk is open daily from 9 a.m. to 5 p.m.
- Unlocks: answerable

Expose a read-only action that returns the two rates and daily hours from the public hire page. [F1, F2, F4]

### Task 2: Show the desk's decision and handle weather cancellations

- Heading: transact
- Where: code/app.py:17
- Needs: The owner's decision on returning the deposit after a weather cancellation.
- Check: Read the same booking ID before and after staff accept it. Its status changes from `requested` to `confirmed`. A weather cancellation follows the owner's deposit rule.
- Unlocks: bookable

Use the local booking route and follow the status check below for the returned ID. Send cancellations to the desk and apply the agreed deposit rule. [F3, F5, F6, F10, F13, F14]

## 10. How to check it

### Outcomes

| Job | Outcome | Expected | Requested looks like | Confirmed looks like | Findings |
|---|---|---|---|---|---|
| Hire a kayak | success | Desk accepts the hire after review. | The returned booking ID has status `requested`. [F14] | The same ID in the `bookings` table has status `confirmed`. [F6] | F6, F7, F8, F14 |
| Hire a kayak | not available | When staff cannot accept the hire, no confirmed row is created. | The submitted row still says `requested` until staff act. | There is no confirmed row for that request. | F6, F7, F8, F14 |
| Hire a kayak | change | For the proposed desk, refer a change to staff and keep the original booking until staff approve a replacement. | The change awaits staff review. | The replacement has a `confirmed` row and staff have resolved the original. | F6, F7 |
| Hire a kayak | cancel | For the proposed desk, send a timely cancellation to the hire desk and show its response. | Staff have received the cancellation request. | Staff say the hire was cancelled. | F3, F7 |
| Hire a kayak | repeated request | For the proposed desk, return the original booking reference and create no second booking for a retry. | The original row still says `requested`. | The original row says `confirmed` after staff accept it. | F6, F14 |
| Hire a kayak | payment | Use the local test payment setting. Check payment and refund after a test-only path is wired up and the owner decides the weather refund rule. | The test payment awaits a result. | The test processor records the payment and any expected refund, and the booking record shows staff acceptance separately. | F6, F10, F12 |

### Where the truth is kept

Submit `POST /bookings` and keep the returned ID. The judge opens `tidewater.sqlite3` in the local install and runs `SELECT id, status FROM bookings WHERE id = :id`, binding the returned ID to `:id`. Expect `requested` for that ID. Have the staff tester accept the booking in the local fixture with `UPDATE bookings SET status = 'confirmed' WHERE id = :id` and commit the change. The judge repeats the query and expects `confirmed` for the same ID. [F5, F6, F7, F14]

### Access a test needs

The person running the check sets up a local install with seed data and test payment settings. [F12, F13]

### Test payments

The local app reads `TIDEWATER_TEST_PAYMENT_KEY` as a test setting. [F12] Run payments and refunds against a test processor once the proposed path exists and the refund rule is known. [F10]

### Setup and fixtures

From the example directory, run `python3 code/app.py`. It starts the local server and seeds one confirmed booking and one requested booking. [F13]

## 11. Decisions for the owner

### Decision 1: Should a weather cancellation return the deposit?

- Found: The policy says how and when to cancel. It leaves weather refunds open. [F3, F10]
- Recommend: Return the full deposit when the desk cancels for weather.
- Otherwise: Specify what amount the desk should return.
- Resolves: F10
- Unblocks: task 2

## 12. Not found and not checked

- Whether a deposit is refunded on a weather cancellation. [F10]
- Not checked: Customer sign-in, live slot availability, and how customer payments and changes are handled.
