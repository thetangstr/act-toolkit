# Read the business's code

Work from the supplied copy. Note the revision you read. Log each fact as a `code` finding with a `where` like `path:line`, relative to the business root, and the exact words at that line. Cite the lines that establish what is read or changed, who has authority to act, and what can be undone. Record missing evidence with where you looked and leave questions that need the owner for the report.

1. List the routes, form handlers, software interfaces, scheduled jobs and staff screens before tracing them. Include callbacks from other systems and hosted links. Name where each job enters the code.
2. Follow each entry point to the records it reads or changes and to any call that takes or returns money. Name the records and what the change is for. Record writes that happen during a read, such as expiring a hold and releasing its stock when someone opens the booking list. Find the table or staff screen that holds each booking's or order's status and the code that writes each state, including request and confirmation. If the result of a lapsed hold is unclear, record the gap.
3. Trace how sign-in verifies the customer, where sessions live, what a session can reach and which stable ID identifies the customer. Follow how the identifier is prepared at sign-up, stored and looked up at sign-in, including case, spaces and how the store compares text. Cite how proof of identity is checked. Keep secret values and private records out of your findings.
4. Read the business rules in policies and help. Cite where each rule is stated and where the code enforces it. Record gaps or conflicts, including unclear prices, eligibility, timing and cancellation rules.
5. Write one action in the business's words for each thing a person can do. Combine the form, submit and result routes for the same action and cite each route. Identify staff authority and system effects separately when a route can do different things for different people.

Find how to install and start the application locally, load seed or sample data, and set test payments and refunds up. Cite the setup instructions or the code that provides them. Give the judge a way to read the business's own record using the same booking or order reference before and after acceptance.

## Existing ways in

Say whether each action is reached on a page, through a software interface, from a staff screen, through a provider connection or on a hosted link. Look for a way that carries the customer's authority and returns the business's own result.

- **Provider connection.** Check which reads and writes it covers on the business's plan and in its region, how it carries the customer's authority, and whether it gives a test mode and a record of confirmation.
- **Documented software interface.** Look for sign-in with limited permissions, a stable way to look up results, safe retries and a test mode. Record any extra fees or behavior that differs from the customer page.
- **The business's own service.** Find pricing, payment, confirmation and result lookup functions. Plan to reuse existing permission and policy checks where the business can add its own routes.
- **Hosted link.** Record what the customer can finish there today. Look for an authorized result lookup. If all you can see is the handoff, record the handoff and where you looked for the result.

If the business cannot change a vendor's routes, record whether the way in is closed to its account or region, available only on a staff screen, or barred by the vendor's rules. Carry that limit into the tasks and check other ways in from the draft standard.
