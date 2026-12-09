# The universal front desk

Draft of 2026-12-01. Nothing here was tested in an app.

The desk begins with a survey of the business. The survey maps today's customer journeys and the systems and rules behind them. It gives the engineering work, a check for each task and the decisions the owner needs to make. The draft calls for customers to find the business, approve its terms and complete their part of a booking inside their assistant. The customer never opens a browser or a page. (Source: the draft standard.)

## Seven actions

1. See what is offered.
2. Check availability or stock.
3. Get a price.
4. Hold.
5. Send a booking, an order or a request.
6. Check status.
7. Change or cancel.

The desk carries these actions over MCP, the connection assistant apps already use. Asking the business a question is an eighth action the draft identifies as needed and still to be built.

## Six rules

1. Answers come finished, with local times, total prices, what they include and the rules that apply.
2. Nothing is committed without the customer's yes, given inside their assistant for those exact terms. Before approval the customer sees what, when and how many, the total price, what is paid now or held, the cancellation rule and whether it is a booking or a request.
3. A request is called a request until the business accepts it.
4. The desk tells the customer the outcome itself, even if the assistant is gone.
5. The desk says no clearly and gives the reason when the business's rules exclude something.
6. The assistant carries nothing between calls except a booking reference.

## How a booking or order goes

- **Instant order.** Offered → held or quoted → approved by the customer → accepted by the business where it accepts by hand → confirmed. Afterwards it may be changed, cancelled or lapse.
- **Custom work.** The customer asks, the business returns a time and estimate, the customer approves, and the booking is confirmed.

Three checks can attach to any step:

- **Fit.** Check eligibility, such as a driver's license, a vehicle's tire size or a dog's vaccine record.
- **Money.** A deposit, a card on file or a damage hold kept apart from the price.
- **Stock held by someone else.** The booking stays pending until the supplier confirms.

The draft was compared with the ten kinds on paper. It fits one-off bookings and the custom work sequence. Some jobs need a first visit to decide the real job, and only that visit can be booked ahead. Eight gaps remain in the model:

- Repeating bookings such as weekly lessons, enrollment, memberships, waitlists and make-up credits.
- Changes the business starts after confirming, such as extra auto work, weather cancellations or substitutions.
- Goods such as food orders with items and options, or tires that must reach the shop before fitting.
- Service at a customer's address, including service area, travel or delivery fees and arrival windows.
- Several people or units in one booking, each with their own check or waiver.
- Agreements, contracts or records to sign or show beyond a waiver.
- An estimate that stays provisional until the business sees the job.
- What follows confirmation, such as the final bill, pick-up and return, delivery or tickets.

## Four ways in

1. **The business's own account.** Use the system's API or the vendor's own connection for assistants. The draft expects instant confirmation here. The research counted 90 of 231 entries with an API a business could connect itself.
2. **The business's booking page.** After customer approval, the desk works the page as a visitor would, outside the customer's view. 212 of 231 entries have a customer web flow. This use of the page was untested. If payment is due through the page, the proposal has the customer's assistant pay with its wallet.
3. **A request to a person.** Send the request to the owner's inbox or phone. The owner's yes confirms it. This route covers businesses using desktop programs, text screens or no system.
4. **A vendor partnership.** A later route for the 48 partner-only APIs.

The assistant sees the same actions and rules for each route. Whether confirmation is immediate can differ.

## Four levels of agent readiness

1. **Findable.** The customer's assistant finds the business and reaches its desk without the customer setting it up for that business.
2. **Answerable.** The offerings, prices and availability come back right.
3. **Requestable.** The request reaches the owner, the owner's yes confirms it and the customer is told.
4. **Bookable.** The booking is confirmed at once, with payment inside the assistant where the business takes payment.

## Sign-in and payment proposal

The customer is a guest with no sign-in. The assistant gives the desk a name and phone number. When the business needs proof of identity for a deposit, cancellation or returning customer's record, the desk texts a code that the customer reads to their assistant. With the gate, phone proof would carry across businesses and the gate would keep the proven phone number. The business can look up returning customers by phone or email.

The customer gives their yes for the exact terms inside their assistant. The proposal uses the desk's own approval card in ChatGPT, Claude and Gemini. In Muse, it uses the app's prompt. In ChatGPT, Claude and Gemini, customers can set the app's own approval prompt to Always Allow, so that prompt alone cannot establish the customer's yes. How the desk tells the customer's own yes from an assistant's guess is still open. The texted code backs up approval for money in every app. The draft calls for handling the waiver inside the assistant. Research documented terms acceptance in chat and found no signed waiver completed without a page.

The desk would leave cards and money with the business or the customer's wallet. The proposal gives this order:

1. The business is paid the way it is already paid, at the counter or with the card it already keeps for that customer.
2. With the customer's approval, their assistant pays with its wallet on the business's existing online checkout. The draft cites US availability in ChatGPT Pro inside dots, Gemini and Muse, and a Claude pilot with approval outside the chat. Paying a deposit this way was untested.
3. If neither works, the proposed fallback is to send a request and let the business collect the deposit its usual way, which may involve a payment link. The other option is to refuse and explain why. This is open for the project to decide.

Source: the draft standard, part 8.
