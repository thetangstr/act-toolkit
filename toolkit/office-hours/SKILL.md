---
name: office-hours
description: Read a business's code or API documentation, ask the stakeholder one question at a time, and write an inventory, enablement map and front-door bridge spec.
---

# Office hours

Work from the business root. Put the outputs in `agent-access/`. In the
commands below `agents-welcomed/` is the exported toolkit. Set `MODE` to
`code` or `docs` according to what you can inspect. Read
[docs-only.md](docs-only.md) before starting with documentation alone.

## 1. Intent

In one short exchange, ask what a customer's assistant should be able to
do, which assistants the customers use, and what must never happen.
Read the answers back for a yes. Initialize the workspace and record the
confirmed answers in the generated `agent-access/intent.md`. If the
stakeholder is unavailable, note that the intent is unconfirmed.

```sh
python3 agents-welcomed/office-hours/oh.py init agent-access --mode "$MODE"
```

## 2. Scan

Follow [scan.md](scan.md) and fill in `inventory.json`. Cite each finding
and turn unsupported assumptions into questions. Documentation mode also
queues OH-31 to check the inventory with the stakeholder.

In code mode, pass `--business-root PATH` to validate, queue, next and answer when the business source root differs from the output directory's parent.

```sh
python3 agents-welcomed/office-hours/oh.py validate agent-access --stage inventory
```

## 3. Queue

Queue the bank before filling in the findings.

```sh
python3 agents-welcomed/office-hours/oh.py queue agent-access
```

Fill in each decision's `found` with the finding and `citations` with
its evidence. If the search turned up
nothing, write `Nothing found, looked in: …` in `found` and name the
files, handlers or documentation sections searched. Record a reason
for a genuinely inapplicable, nonblocking question as `not_applicable`.
An `always_confirm` question also needs a citation showing why it does
not apply. Blocking questions require answers or remain open.

Add each scan question to `decisions.json` using the
[decisions schema](schemas/decisions.schema.json). Give it a unique
`id` such as `SQ-1`, `status: pending`, `family`, `found`,
`citations`, `asked`, `options` with a `key`, `label` and `cost`
for each, a `recommended` option key, `why`, `sources` and `changes`.
Set `blocking` if the answer can stop the bridge and name the gap
when mapping it. Set `always_confirm` for money, irreversible actions
or authority to act for someone else. Enable `scan_may_answer` only
for a nonblocking, factual question that the source can answer in
full. Use `requires_note` on an option that asks for a name, list or
value.
For a stakeholder decision about stale state specific to one or more
reads, list their inventory IDs under `stale_state_for`.

```sh
python3 agents-welcomed/office-hours/oh.py validate agent-access --stage decisions
```

## 4. Ask

Run `python3 agents-welcomed/office-hours/oh.py next agent-access`.
Present one question, the finding, the options and costs, and the
recommendation in the stakeholder's words. Use any complete-answer
criteria the tool shows. Record each answer before calling `next`
again. Follow OH-01, OH-03 and OH-04 first and use the stop paths below.
Repeat until `next` prints `none pending` or you reach a stopper.

- Use `--by "$WHO"` with the stakeholder's name or role for a live
  answer. Use `--by reference` only in a reference run with a frozen
  stakeholder answer that supports the decision. Cite that answer or
  identify its location in the note when it is outside the business.
- Use `--by scan` only for a scan-enabled factual question with
  supporting citations. Code citations must point to an existing line
  in a file inside the business root.
- Use `--choice "$KEY"` for an option and `--note "$DETAILS"` for
  specifics. Include the name, list or value when the option requests
  one. Use `--text "$ANSWER"` for a different answer and read it back.
  OH-01, OH-04, OH-27 and OH-31 require a listed choice so the tool can
  validate the resulting bridge. Put the details in the note.
  Use `--open` for “don't know yet” and use the note to explain what is
  unresolved.
- For OH-08, OH-09 and OH-10, walk the candidate list printed by
  `next`. Put what the stakeholder chose for each action in a repeated
  `--action ID=MARK`. A decided answer must cover every candidate.
  Ask OH-24 for money actions assigned `needs_approval`. Otherwise
  cite why that condition does not apply and mark OH-24 inapplicable.

If the stakeholder is unavailable, use the scan only where permitted and
record the remaining questions as open with `--by unavailable`.
Name who must answer each gap and state in the handoff that the answers
could not be confirmed. When a stakeholder is available, summarise
the recorded answers and open items to them. Ask what is wrong or
missing and record their corrections before writing the map.

```sh
python3 agents-welcomed/office-hours/oh.py answer agent-access "$ID" --choice "$KEY" --note "$DETAILS" --by "$WHO"
```

## 5. Map and bridge spec

Use [map.md](map.md) for public, customer, staff and system actions.
If signed-in access can proceed, use [bridge.md](bridge.md) to write
the bridge spec. Keep the tool-derived `open_blocking` array.

| Stop path | What to map and hand over |
| --- | --- |
| OH-01 platform-owned | Record what the platform maker would have to supply. Mark available public information, site or staff hand-offs, and unsupported actions. |
| OH-03 nowhere to serve | Record the missing address, name or owner. Document the proposed workflow and what must be decided before the spec can ship. |
| OH-04 existing hosted sign-in | Record the service and what it must prove. Tell the stakeholder “this version has no worked example for that route.” |
| OH-04 public information only | Record the actual public information and where customers already find it. Hand private reads and writes back to the site or staff where supported. |
| OH-05, OH-27, OH-31, a blocking scan question or any other unresolved blocker | Record what must be answered or fixed, who owns it, and the work it stops. Use conservative marks while waiting. |

On a stop path, finish the inventory and conservative map, keep
unasked decisions pending and explain them in the handoff. Keep
`bridge.json` as a draft and run validation through the map stage.

```sh
python3 agents-welcomed/office-hours/oh.py validate agent-access --stage map
```

For a signed-in spec that will be handed to a builder, refresh the
bridge blockers from the finished map and run the full check.

```sh
python3 agents-welcomed/office-hours/oh.py queue agent-access
python3 agents-welcomed/office-hours/oh.py validate agent-access
```

## 6. Render and hand over

Render and show the stakeholder `agent-access/OFFICE-HOURS.md`.
When stopped, hand over the map and the open gaps, including what is
available today and who can unblock the next step. Return to
[START.md](../START.md) for the front door after the full check passes.
Keep the JSON files as the decision record.

```sh
python3 agents-welcomed/office-hours/oh.py render agent-access
```

To export a verified, protocol-neutral merchant capability profile,
plain-language instructions, and an optional validated Poppy 1.0 draft from
these same files (with or without an ACT desk), follow
[capability-profile.md](capability-profile.md).
