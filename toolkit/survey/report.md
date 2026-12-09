# Write the survey report

Use the [copyable outline](#copyable-outline) below to start `REPORT.md`. Copy only the Markdown inside that block. Replace every placeholder with your findings or the answers allowed below. Choose one value each for `Depth` and `Runs on`.

A finding's quote must carry the fact it is cited for. In tables in sections 4, 8 and 10, use `not found` findings to support explicit gaps. Use wording such as `not found`, `unknown`, `could not`, `cannot`, `no evidence`, `not documented`, `not listed`, `no documented`, `none found` or `not available`. For a fact taken from the toolkit's references, cite the reference file and its date in words. A reviewer should sample claims and check each against its cited quote or reference.

Use `Depth` for what you could see and `Runs on` for the system that handles the work. Cite each fact with an ID from `findings.jsonl`. In prose use `[F10]`, `[F10, F11]`, `[F10; F11]` or `[F10 F11]`. A Findings cell can also hold those IDs without brackets. `Resolves` also accepts bare IDs. At outside depth, use `public page`, `not found`, and `inferred` findings whose full chain ends only in public pages. A report made from public pages alone can pass without code or test access. Put future access in the work that needs it.

## Fill the outline

### 1. For the owner

In at most 400 words, tell the owner what the business sells, how customers get it today, what an assistant can do, and what the proposed desk would add. Give the work in one list and name the decisions and access you need from the owner.

### 2. What it offers

List the services or goods, prices, durations and capacity. Cite what is known and mark gaps. Give enough detail to tell the offers apart.

### 3. What a customer does today

Include at least one job. Summarize the current journeys outside the job tables, in prose or a separate table. Give each job its own `### Job: <name>`. Choose a distinct job name without a pipe character and use it unchanged in the Outcomes table. Use the exact columns and step order in the outline. Record what the customer sees and supplies, which system and rule apply, who acts, and when. A step that applies needs what happens today and a finding in the Findings cell. Every job must describe and cite its `find` step. Write `n/a: <reason>` in Today for any other step that does not apply. See [the walk](walk.md) for step-by-step prompts.

### 4. The systems and the way in

Name each system, who runs it, what it handles and how the desk can reach it. With `Runs on: its own code` and `Depth: with the code`, cite entry points using `code` findings with `path:line`. Include the six-row vendor table only for `Runs on: a vendor's system`, at any depth. Use the [systems list guide](knowledge/systems.md) to locate the vendor's public developer pages and cite them as `public page` findings. Check the workflows separately, including change and cancel, and payment and refund.

Use `yes` when an outside program can perform the action through the vendor's documented interface. Use `vendor checkout only` when the customer has to use the vendor's checkout page and `staff only` when a person at the business has to perform the action. Use `no` when evidence shows the vendor does not support it. In payment rows, a field recording money collected elsewhere does not show that the system can take a payment. Cite a supporting finding other than `not found` for each of these values. When the evidence leaves support unknown, use `not found` with a `not found` finding that records where you looked.

Make the payment and refund rows agree with the prose in this section. If a row says `yes`, describe the documented interface in the prose and describe any checkout or staff workflow in a separate sentence. The checker flags a `yes` row when a sentence in the prose names that workflow together with `checkout` or `staff`.

### 5. Sign-up, sign-in and who the customer is

Say whether guests can proceed, when sign-up or sign-in is required, and how the business recognizes a returning customer or checks identity. Describe only the steps and fields the business asks for. Omit actual customer records and secret values.

### 6. The rules

Give the prices, deposits, cancellation cutoffs, hours, service area and rules about who or what qualifies. Cite where each rule is stated and enforced. Show disagreements with both findings and record gaps with where you looked.

### 7. What an assistant can do here today

Describe what the survey observed. Only the agent ready check, run against a desk, awards a level. For each line choose `seen working`, `seen not working` or `cannot tell from outside`, then give a reason and a finding.

### 8. The front desk for this business

Name the [standard's actions](knowledge/standard.md) this desk would offer, how each reaches the business, where the desk runs, and what the customer sees. Cover discovery, identity, approval for the exact terms, payment and confirmation where they apply. Include one row for each app named in [the app reference dated 2026-12-01](knowledge/apps.md) and cite that reference by date in words. Put the app's name as shown in the reference in its row. Say what steps the reference describes inside the chat, what depends on access or availability, and what it leaves open. Mark a step that would send the customer to a page as a gap in the design.

### 9. The work

Include at least one task. Group tasks in order by agents getting onboarded, using workflows and transacting. Give each task a numbered title, one of the three `Heading` values, the place to make the change, what must happen first, a check with an observable result, and one level it unlocks. Use `Needs: nothing` only for work with no prerequisites in its description. Put every prerequisite in `Needs`. When `Needs` names the owner or a decision, include a question in section 11 and name the task in `Unblocks`. After the fields, write at least one line saying what to change or build, with the findings a builder needs. Make the work specific enough to start from the report. When a job needs an action the standard has yet to cover, list the missing coverage and what it would take in section 12. Leave that action out of the work list.

For `Needs: nothing`, keep decision references and owner actions that must happen first out of the description. You can mention the owner as context. The checker looks for a numbered decision anywhere in the description, or an owner mention and an action such as `approve`, `sign off`, `review`, `choose`, `will` or `must` in the same sentence.

### 10. How to check it

Write this for an independent judge. Say what to do, what the business's own records should show, and how to see that result. Use the following parts. Ask the owner to grant only the test access needed. The checker matches whole words or phrases in sections 1, 10 and 11 and in every task's `Needs` and `Check` lines, regardless of case. Keep `password`, `card number`, `login details`, `customer list`, `customer records`, `api key`, `secret key`, `private key` and `access token` out of those places. Describe the test environment and the roles and permissions to grant.

#### Outcomes

Use the exact job names from section 3. Give each job all six outcome rows in the order shown in the outline. For each applicable outcome, fill Expected, Requested looks like and Confirmed looks like with concrete results, and cite findings in the Findings cell. Empty cells and placeholders such as `-`, `...`, `TBD` and `?` do not count. Use `n/a: <reason>` in Expected only for inapplicable outcomes other than `success`.

Every success row needs concrete, nonempty, distinct Requested and Confirmed descriptions, including for phone-only jobs. For a booking, show the initial request and the accepted state for the same reference. For a phone quote, for example, the customer asks for a total before staff provide one, and the successful result is that staff read back the quoted total. The checker compares the two descriptions after lowercasing, removing citations and punctuation, and joining whitespace.

In the `payment` row cover a test charge and a test refund where they apply. For a retry, say whether the same reference returns and how the judge checks for a second record.

#### Where the truth is kept

Name the business's or vendor's own table, result lookup or staff screen that stores the outcome and cite it. Say what reference and fields the judge reads, and which results to expect before and after acceptance. With `Runs on: its own code` and `Depth: with the code`, identify the authoritative record and cite a `code` finding. For a vendor system at `Depth: with the owner`, cite a finding other than `not found` for the authoritative record or lookup. For other combinations of depth and system, use `Cannot be seen from here.` with a `not found` finding if you cannot see the record. If you found a documented vendor lookup but could not see the business's own record, cite both facts and say how the judge would check using the lookup.

#### Access a test needs

Cite a finding for every substantive access description, regardless of system. For a vendor system, describe the sandbox or test account the owner sets up, which permissions each check needs, and who can accept a test booking with what role. If details are missing, cite a `not found` finding that says where you looked and record the missing access as a condition on the work. At outside depth this is a description of future access. For a vendor system at `Depth: with the owner`, this part must give test access needs and cite a finding. For other depth and system combinations, write `None.` if no access is needed. The checker reads `None. [F10; F11]` as `None.`.

#### Test payments

Give the test-only payment and refund path, what results the judge reads, and the findings that support it. If payment is `vendor checkout only`, describe the vendor checkout test. In each sentence that mentions `in chat` or `in-chat`, include a negating word, as in `Payment cannot be taken in chat.` or `Customers pay in the vendor's hosted checkout, never in chat.` The checker recognizes `not`, `no`, `never`, `cannot`, `can't`, `isn't`, `aren't`, `won't`, `doesn't`, `without`, `outside` and `none`. Say what remains unknown, with findings showing where you looked. Where a refund answer is missing, say which checks can proceed and make the refund check wait for that answer. If payment does not apply, write `n/a: <reason>`.

#### Setup and fixtures

Include this part when `Runs on: its own code` and `Depth: with the code`. At other depths or for other systems, keep it only if you have setup or fixture instructions to give. State how to install and start it locally, load sample data, prepare any test payment settings and get to the records the judge will read. Give at least eight words besides finding references and cite the setup evidence.

### 11. Decisions for the owner

Collect only questions whose answers change a task and ask them together at the end. Give what you found with citations, what you recommend, and what can go ahead otherwise. In `Resolves`, name one `not found` or `inferred` finding, or two distinct, disagreeing findings of kind `public page`, `own account`, `code` or `owner`. When using a conflict pair, cite both in `Found` too, using square brackets. In `Unblocks`, name every task the answer unblocks, using `task 2`, `tasks 2 and 3` or `tasks 2, 3`. Each task must appear in section 9 and name a dependency in `Needs`. Replace the decision block with `None.` if there are no questions.

### 12. Not found and not checked

List each gap with a `not found` finding that says where you looked, or write `Not checked: <reason>` when a check did not run. Start each item with `- `. Wrapped lines continue the preceding item. For any job or step not covered by the standard yet, say what is missing and what coverage would take. For example, use `Not checked: Recurring enrollment is not covered by the standard yet. It would need rules for starting, changing and ending a series.`

## Messages from the checker

The checker reports a row with the wrong number of cells using the same message as a row with missing evidence. Count cells as well as checking their contents. Fix the first missing field or citation named by each message.

```text
depth outside cannot cite <kind> findings: <ids>
section 4, <workflow>: needs yes, no, not found, vendor checkout only or staff only, and a finding
section 4, <workflow>: the text says it goes through the vendor's checkout or staff, so it is not "yes"
section 10, Test payments: payment is vendor checkout only, so it cannot be in the chat
section <n>, <first cell of the row>: cites only not-found findings for a claim
section 10, Where the truth is kept: needs a finding, or "Cannot be seen from here."
section 10, Access a test needs: needs a finding, or "None."
job "<name>", step <step>: needs what happens today and a finding, or "n/a: <reason>"
job "<name>", step find: cannot be n/a
job "<name>", outcome <outcome>: needs Expected and a finding, or "n/a: <reason>"
job "<name>", outcome success: cannot be n/a
job "<name>", outcome success: requested and confirmed must not read the same
section 10 needs "### Setup and fixtures" with a finding
section 7, <Level>: needs a reason and a finding
task <n>: needs what to change or build
task <n>: says it needs nothing but its text waits on the owner
task <n>: waits on the owner, so a decision in section 11 must unblock it
section <n> is empty
<section 1, section 10, section 11 or task n> must not ask for <word>
decision <n>: Resolves must name a finding that was not found, was inferred, or two findings that disagree
decision <n>: Unblocks must name a task in section 9 that waits for something
```

For the outside-depth message, `<kind>` is `code`, `own account`, `owner` or `inferred`. For the empty-section message, the checker requires content in sections 2, 3, 4, 5, 6 and 8, with content outside the job tables in section 3. Section 12 also needs an entry. For the access message, `None.` is only allowed where the access rules above allow it.

## Copyable outline

```markdown
# Survey: <business name>

Depth: outside | with the owner | with the code
Runs on: a vendor's system | its own code | no system | cannot tell
Surveyed: <date like 2026-12-01>
Business: <address or repository>

## 1. For the owner

<Owner summary.>

## 2. What it offers

<Offers, prices, durations and capacity.>

## 3. What a customer does today

<Summary of the current journeys outside the job tables.>

### Job: <name>

| Step | Today | Customer supplies | System | Rule | Person | Time | Findings |
|---|---|---|---|---|---|---|---|
| find | <what happens> | <input> | <system> | <rule> | <person> | <time> | F1 |
| choose | ... | ... | ... | ... | ... | ... | ... |
| availability | ... | ... | ... | ... | ... | ... | ... |
| price | ... | ... | ... | ... | ... | ... | ... |
| hold | ... | ... | ... | ... | ... | ... | ... |
| commit | ... | ... | ... | ... | ... | ... | ... |
| pay | ... | ... | ... | ... | ... | ... | ... |
| confirm | ... | ... | ... | ... | ... | ... | ... |
| change | ... | ... | ... | ... | ... | ... | ... |
| cancel | ... | ... | ... | ... | ... | ... | ... |
| after | ... | ... | ... | ... | ... | ... | ... |

## 4. The systems and the way in

<Systems and ways in.>

| Workflow | The vendor's system | Findings |
|---|---|---|
| read availability | <yes, no, not found, vendor checkout only or staff only> | <finding> |
| create | <yes, no, not found, vendor checkout only or staff only> | <finding> |
| change | <yes, no, not found, vendor checkout only or staff only> | <finding> |
| cancel | <yes, no, not found, vendor checkout only or staff only> | <finding> |
| payment | <yes, no, not found, vendor checkout only or staff only> | <finding> |
| refund | <yes, no, not found, vendor checkout only or staff only> | <finding> |

## 5. Sign-up, sign-in and who the customer is

<Sign-up, sign-in and identity.>

## 6. The rules

<Rules, conflicts and gaps.>

## 7. What an assistant can do here today

- Findable: <standing>. <reason> [F1]
- Answerable: <standing>. <reason> [F2]
- Requestable: <standing>. <reason> [F3]
- Bookable: <standing>. <reason> [F4]

## 8. The front desk for this business

<Proposed desk actions, ways in and customer experience.>

| Assistant app | Steps the customer can do in chat | Limits or open steps |
|---|---|---|
| <one row per app from the reference> | <steps> | <limits> |

## 9. The work

### Task 1: <title>

- Heading: onboarded | workflows | transact
- Where: <path:line, system setting or new>
- Needs: <nothing or the exact dependency>
- Check: <what someone does and what passes>
- Unlocks: findable | answerable | requestable | bookable

<What to change or build.>

## 10. How to check it

### Outcomes

| Job | Outcome | Expected | Requested looks like | Confirmed looks like | Findings |
|---|---|---|---|---|---|
| <name> | success | <result> | <initial state> | <accepted state> | F1 |
| <name> | not available | ... | ... | ... | ... |
| <name> | change | ... | ... | ... | ... |
| <name> | cancel | ... | ... | ... | ... |
| <name> | repeated request | ... | ... | ... | ... |
| <name> | payment | ... | ... | ... | ... |

### Where the truth is kept

<Authoritative record and how to read it.>

### Access a test needs

<Cited test access, or None. where allowed.>

### Test payments

<Cited test payment and refund path, or n/a: reason.>

### Setup and fixtures

<Cited local setup and fixture instructions where required.>

## 11. Decisions for the owner

### Decision 1: <question>

- Found: <what you found> [F10]
- Recommend: <your recommendation>
- Otherwise: <what can proceed>
- Resolves: F10
- Unblocks: task 2

## 12. Not found and not checked

- <Gap with a not-found citation, or Not checked: reason.>
```
