---
name: survey
description: Use when a business needs a survey of its customer journeys and a task-by-task plan for serving customers in their assistants.
---

# Survey a business

Start with the business name and the website, account access or code the person gives you. Survey one business and plan its front desk. Leave the build to the tasks in the report.

## Short form

Use this form for a booking desk. Read the business's requirements and
contract and write a short build plan at the business.

- Name the booking system, the services and customer journeys the desk must
  cover, and the business's test copy. Say which source supports each rule
  about services, prices, notice, changes, cancellation and payment.
- If the toolkit ships an adapter, you can skip surveying the system. In the
  plan, quote the adapter's known behaviours from its guide and list what
  you configured, including adapter settings, business wording and rules,
  identity mapping, mail, the approval route and the writable `state_dir`
  outside the toolkit. Say what you could not verify for this business.
  Record the names of environment variables only.
- Relayed yes: the assistant shows the customer the exact terms, then maps the
  customer's reply to exactly `yes` or `no`. The desk's `confirm` takes only
  that token (`enum ["yes","no"]`). If the reply is unclear, ask again
  instead of calling `confirm`. Never ask the assistant for the customer's
  words verbatim, and don't cap or parse them in the tool.
- Ask the owner about booking approval. **May a booking go through on an assistant's yes when no person may be present?**
  A scheduled Task may confirm with nobody present, and the relayed-yes route
  cannot tell who said yes. If the owner says no, record that relayed-yes alone
  is insufficient for this business. The code or card routes come later.
  Cite [Gemini Tasks — 2026-12-06](knowledge/apps.md#gemini-tasks--2026-12-06)
  for the scheduling evidence and its limits.
- If you need a new adapter, use the authorized source or API documentation
  to locate availability, customer lookup, booking, change and cancellation.
  Identify the native record that proves each write. List what the template
  methods need and what test access or data is missing. Run the adapter test
  on the disposable copy once you have enough access. Still run the shipped
  desk and write only the adapter module. The desk is the server. Don't
  write your own server or booking tools; add read-only tools only through
  step 4 of the start page.
- Use the [start page](../START.md) for the adapter test and running-desk
  check commands. Name what you'll verify and where someone can inspect the
  outcomes in the booking system. Record gaps and the owner decisions they
  need. For work beyond the desk, name the extension you can use or record
  the gap for handoff.

### Evaluate what to expose

Decide what the desk exposes before you plan any tool. Cite a finding or the
owner for each answer, and leave out what you cannot support.

- **Products or services.** List what a customer can choose in a chat.
  Leave out anything that needs staff judgement or an inspection first.
- **Lookups.** List the read-only questions a customer asks before
  choosing, such as which item fits their stated attributes, whether it is
  in stock and what it costs. Name the system that answers each one. Each
  lookup follows the [lookup contract](../START.md#4-add-read-only-tools-if-needed).
- **Workflows.** For each product or service, mark which of quote, book,
  change and cancel the desk performs. Every write goes through a quote and
  the customer's yes.
- **What stays with the platform.** Discovery and payment stay with the
  platform or the business's own checkout. The desk ends at the confirmed
  booking and states how payment is taken, in the business's own words.

Worked example: a business sells an item in several sizes and fits it by
appointment. Products: the fitting appointment for a chosen item. Lookups:
which items fit the customer's stated measurements, whether a size is in
stock, and its price from the price list, or `null` when the list has none.
Workflows: quote, book, change and cancel the fitting; orders without a
fitting stay with staff. Platform: the customer pays at the visit or through
the platform, and the desk takes no payment.

## Choose the report headers

Set `Depth` to match what you could inspect. Use only access the business has authorized.

| Depth | What you have |
| --- | --- |
| `outside` | Public pages and what any visitor can read, including the vendor's public developer pages. |
| `with the owner` | Public material plus the business's help, such as approved access to its settings or messages sent to customers, or answers from the owner. |
| `with the code` | The business's code, in addition to any public or authorized owner material you have. |

Set `Runs on` for the system behind the main customer workflow. Use `a vendor's system` when a vendor runs it, `its own code` when the business runs its own software for it, `no system` when people handle it without a dedicated system, or `cannot tell` when the evidence leaves it unclear. List any other systems in the report. Record the survey date and the business address or repository under `Surveyed` and `Business`.

From outside you only look: no accounts, no forms sent, no slots held.

## Write the findings

In `findings.jsonl`, write one UTF-8 JSON object per line. Give each object a unique ID in `id` (`F` followed by digits 0–9), a nonempty `claim`, one `known` value from the table, and `read` as a calendar date in `YYYY-MM-DD` format. `NaN`, `Infinity` and `-Infinity` make the line invalid JSON.

| `known` | What to record |
| --- | --- |
| `public page` | Use `where` for the full `http://` or `https://` address with a host with no whitespace and a numeric port in range if supplied. Use `quote` for exact words from the page or its structured data, up to 300 characters. Add `"rendered": true` if the page must render to show the quote or the cited link. Omit `rendered` otherwise. |
| `own account` | Use `where` for the screen and setting you were authorized to read. Record the safe value. |
| `code` | Use `where` as `path:line` relative to the business root, with a positive line number. Include a `quote` with the exact words, up to 300 characters. |
| `owner` | Use `where` to say who gave the answer. |
| `inferred` | Use `from` for a nonempty list of finding ID strings. Omit `where` and `quote`. |
| `not found` | Use `looked` for the nonempty description of where you looked. Omit `where` and `quote`. |

For `inferred`, follow the entire `from` chain. Every branch must end at existing found findings (`public page`, `own account`, `code` or `owner`). Missing IDs, `not found` sources and cycles fail. The rows can be in any order. At `Depth: outside`, cite public pages, inferences whose full chain ends only in public pages, and `not found` findings.

The checker keeps rows with invalid IDs and later rows with duplicate IDs out of the lookup used by `from`. It still reports their other field problems under the ID as written, with control characters escaped (for example, `\n`). Fix both the ID and field problems. See [the findings guide](findings.md) for examples.

The findings file never holds customer records, passwords, keys or card details.
Never put a credential in a cited address. Use addresses free of user info and credential query parameters such as `token`, `api_key` or `signature`.

Choose quotes that carry the facts you cite them for. For public pages, a finding about where a link goes must carry `href`, the full destination address. Keep the visible link words in `quote` and the page containing the link in `where`.

## Do the survey

1. **Walk the business as a customer.** Follow [the walk](walk.md) for each job. Record what the customer does, sees and supplies, the system and rule behind each step, who steps in, and the time it takes.
2. **Name the systems and their ways in.** Cover booking or orders, the till, stock, messages and payments. Say who runs each one and how the desk can reach it. Start with [the systems guide](knowledge/systems.md) and [the systems list](knowledge/systems.json). Fill the vendor workflow table from the vendor's public developer pages at outside depth. Use `yes` for actions an outside program can perform through the documented interface, `vendor checkout only` for the vendor's checkout page, and `staff only` for actions staff must perform. A system that a vendor runs is not a reason to stop.
3. **Read the code or the account you have.** Follow [the code guide](code.md) for entry points and the records they read or change. Trace sign-in, money and status changes. In an authorized account, read the settings and keep the setting name, its value and where to find it.
4. **Collect the rules.** Find prices, deposits, cancellation, eligibility, hours and service area. Cite each rule and show where sources disagree. What could not be found is listed, not guessed.
5. **Describe what an assistant can do today.** Give each level a standing, a reason and a finding. Only an agent ready check run against a desk awards a level.
6. **Design this business's front desk.** Start with [the evaluation](#evaluate-what-to-expose). Use [the draft standard](knowledge/standard.md) to choose its actions, the way in for each, and where the desk runs. Use [the dated app reference](knowledge/apps.md) to say what the customer sees and can do in each assistant. Cite the reference file and its date in words for claims it supports. The customer never opens a browser or a page.
7. **Write the work.** Group it by how agents get onboarded, use the workflows and transact. Give each task a place, what to change, a check and the level it unlocks. A task that waits on the owner or on access says exactly what it waits for. Put that dependency in `Needs` and reserve `Needs: nothing` for tasks that can start immediately. Every task that names the owner or a decision in `Needs` must be unblocked by a decision in section 11. List jobs the standard has yet to cover and what coverage would take.
8. **Write the independent checks.** For each job, give the expected success and each failure that applies. Show how to tell a request from a confirmed booking. Name the record an independent judge can read, how to read it, and what test setup, access and test payments are needed. Ask for access, never for passwords, keys, card numbers or customer records.
9. **Ask only for decisions that affect work.** Ask the owner once, at the end, and only what could not be seen. Give the evidence, your recommendation and what can go ahead otherwise. Every question for the owner closes a gap and unblocks a task. List each waiting task the answer unblocks in `Unblocks`.

For a booking desk, include this question among the owner's decisions. **May a booking go through on an assistant's yes when no person may be present?** A scheduled Task may confirm with nobody present, and the relayed-yes route cannot tell who said yes. If the owner says no, record that relayed-yes alone is insufficient for this business. The code or card routes come later. Cite [Gemini Tasks — 2026-12-06](knowledge/apps.md#gemini-tasks--2026-12-06) for the scheduling evidence and its limits.

## What the report records

Every report gives the current journeys, cited findings, work with checks, expected outcomes, the record an independent judge reads or where you looked for it, and the smallest set of owner decisions. Follow [the report outline](report.md).

| Report | What it can hand over |
| --- | --- |
| Public pages only | A cited account of what a visitor can see, where you looked for anything missing, and a plan that names the exact answer or access each waiting task needs. Tasks backed by enough evidence can start. A report from public pages alone never needs code or test access to pass. |
| Vendor system with owner access | A cited account of what the system supports for availability, creation, changes, cancellation, payment and refund, and what still needs a check. Name the vendor's own record, how a judge can read it, and the test-only charge and refund path. Where a check needs access, ask the owner to set up a sandbox or test account with the required permissions and say who can accept a test request. |
| Own system with its code | A plan backed by entry points and record locations by `path:line`. Give the local setup and test data, the table or staff screen that holds the outcome, and how a judge reads it. Identify any owner decisions, permissions or checks that remain. |

Apply the public-only row whenever the depth is `outside`. If the business runs on a vendor's system, also record all six workflows from its public developer pages. Describe the sandbox, roles and tests the build will need using the evidence you have. Where access or the path to a test is unknown, record where you looked and put the condition in the task. When the owner answers or grants access, revise the same report and findings. Replace gaps with evidence, update the depth if it changes, and clear conditions once satisfied.

## Hand over the report

Write `agent-survey/REPORT.md` and `agent-survey/findings.jsonl` at the business. The [own-code example](example/) and [outside vendor example](example-vendor/) show the format only.

Run the [checker](check.py) from the business root before handing over. At `Depth: outside`, run the checker with `--fetch` before handing over so it rechecks public page quotes. At `Depth: with the code`, also use `--business-root .` to recheck code findings against that root. At `Depth: with the owner`, use `--fetch` when fetching the cited public pages is allowed.

```sh
# Outside
python3 -B path/to/survey/check.py agent-survey --fetch

# With the code
python3 -B path/to/survey/check.py agent-survey --fetch --business-root .
```

A report with problems is not finished. Fix the problems and run the check again. Read warnings and say what was not rechecked.
