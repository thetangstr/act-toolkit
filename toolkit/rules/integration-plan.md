# Integration plan template

Fill in every section. Keep the section names and order so plans can be
compared. Write it for the maintainer to review before anything is built.

Two disciplines apply throughout:

- **Cite.** Every statement about the existing application carries
  `path:line` or a document section. A statement you cannot cite is a guess;
  move it to Gaps or delete it. State at the top which commit or document
  version the citations refer to, because building will move the lines.
- **Decide what, leave how.** State the decision to
  be made and what any answer must satisfy. One thing every answer must
  satisfy: the assistants the maintainer named can connect to the result
  as it stands, without the customer writing or installing anything. If
  no host was named, record `hosts-undefined` and say which kinds of
  assistant could and could not connect to what you built.

---

## Workflow and promised outcome

One paragraph: the customer action, and exactly what the business promises
to return. State what is not promised.

## What exists today

A table of what the application already does for this workflow.

| Capability | Where (path:line or section) | Notes |
|---|---|---|
| Offers and prices | | |
| Final total with tax and fees | | |
| Customer sign-in | | |
| Starting a payment | | |
| Verifying a payment | | |
| Creating the outcome | | |
| Reading the outcome back | | |
| Refunds | | |

Add rows for anything else the workflow touches. For a workflow covered by
`lifecycle.md`, add: where the commitment is recorded, where future charges
are scheduled, and what actually grants the service.

## Rule by rule

For each of R1 to R9: how the application meets it today (cited), what is
missing, and what must become true. Write "met today" only with a citation
that shows it.

## Open choices

One entry per decision the maintainer or their agent must make.

- **Decision:** what has to be chosen.
- **Any answer must:** the conditions it has to satisfy, tied to rules.
- **Already in use:** what the application uses today that bears on it.

If a host requires something specific, cite
`host-notes.md` and say it is that host's requirement.

## Gaps

One entry per gap, using the names from `interview.md`. Mark an ambiguous
answer "ambiguous" and a name of your own "new".

- **Gap:** the name.
- **From:** the interview question.
- **Blocks:** what cannot be decided or built until it is answered.
- **Scenarios affected:** S IDs that cannot pass meanwhile.

## Scenarios that apply

List every scenario in `acceptance.md` and in `lifecycle.md`. For each: applies or not applicable, with a reason for every
"not applicable", and what will have to be made to fail deliberately in
order to test it.

## Evidence to keep

Where the evidence record will be written, what each scenario saves, and
how payment and each host will be labelled.
