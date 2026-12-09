# Write the findings

Put one JSON object per line in `findings.jsonl`. Use UTF-8. A leading byte order mark, blank lines and carriage returns in line endings are accepted. Give each row one claim and enough detail for someone with the same access to find it again.

| Field | What it holds |
|---|---|
| `id` | `F` followed by digits, unique in this file. |
| `claim` | A nonempty statement of what you know, infer or could not find. |
| `known` | One of the six kinds below. |
| `read` | The date you read the source or looked for it, like `2026-12-01`. |

| `known` | Also required | Leave out |
|---|---|---|
| `public page` | `where` with the full `http://` or `https://` address and `quote` with the exact words, at most 300 characters. Add `"rendered": true` when the quote or cited link only appears after the page renders. | |
| `code` | `where` as `path:line` relative to the business root, with a line number of 1 or more, and `quote` with the exact words, at most 300 characters. | |
| `own account` | `where` with the screen and setting. Keep the setting's value when it is safe to record. | |
| `owner` | `where` with who said it, such as the owner or the staff role that gave the answer. | |
| `inferred` | `from` with a list of one or more IDs. Follow every branch of the chain to existing found findings. The order of rows can vary. | `where`, `quote` |
| `not found` | `looked` with the pages, screens or files where you looked. | `where`, `quote` |

Treat a vendor's public developer pages as `public page` findings. At outside depth, a report can cite those pages, other public pages, inferences based only on public pages, and gaps recorded as `not found`. Check every source in an inference chain at that depth.

Quote words a visitor can see, or the page's structured data. The checker also reads JSON-LD, the page's meta description, and `alt` and `title` attributes.

A finding's quote must carry the fact it is cited for. A finding about where a link goes must carry `href`, the full destination address. The visible link words go in `quote` and the page containing the link goes in `where`. The visible words alone do not show the destination.

From private sources keep only what is needed to trace the claim. From an account, keep the name of the setting, the safe value and where to find it. Keep customer records, passwords, keys and card details out of the file. Never put a credential in a cited address. Use addresses free of user info and credential query parameters such as `token`, `api_key`, `signature`, `X-Amz-Signature` or `X-Goog-Credential`.

The checker rechecks code quotes with `--business-root` and public page quotes and link destinations with `--fetch`. It trims the anchor's `href` and resolves relative links against `<base href>` when present, or `where` otherwise. It compares hosts without regard to case and ignores trailing slashes and fragments. A finding marked `"rendered": true` gets a warning and needs a manual check of its quote and any link destination. A person with authorized access can recheck account findings.

## Example lines

```jsonl
{"id":"F1","claim":"Customers choose a pickup time.","known":"public page","read":"2026-12-01","where":"https://hire.example/book","quote":"Choose a pickup time.","rendered":true}
{"id":"F2","claim":"New bookings start as requested.","known":"code","read":"2026-12-01","where":"booking/requests.txt:12","quote":"status = requested"}
{"id":"F3","claim":"Staff approval is required.","known":"own account","read":"2026-12-01","where":"Staff screen > Booking settings > Approval: manual"}
{"id":"F4","claim":"The owner checks stock before accepting.","known":"owner","read":"2026-12-01","where":"Owner of the hire shop"}
{"id":"F5","claim":"It appears that choosing a time leads to a request for staff to review.","known":"inferred","read":"2026-12-01","from":["F1","F2","F3"]}
{"id":"F6","claim":"The refund cutoff could not be found.","known":"not found","read":"2026-12-01","looked":"Public booking help and cancellation policy"}
```

## Messages from the checker

- `not JSON` — Use one object on the line. `NaN`, `Infinity` and `-Infinity` are invalid.
- `id must be F and a number` or `id used twice` — Fix the ID and check the other field messages for the row. The checker reports those problems under the ID as written, with control characters escaped, for example `\n`. The invalid or repeated row stays out of the lookup used by `from`.
- `inferred needs from: findings that exist and were found` — Trace all source IDs to found findings. A missing ID, a `not found` source, or a chain that leads back to itself directly or through other inferences fails.
- `rendered must be true when given` — Use JSON `true` when the quote or link needs the page to render. Leave the field out otherwise. With `--fetch`, the checker reports `not rechecked: rendered page` for such a finding.
- `public page needs where: an http or https address` — Give the full public address. The host must have no spaces and any port must be a valid number.
- `where looks like it holds a credential` — Cite a public address without user info or credential parameters. This field is checked on every run.
- `public page needs href: an http or https address` — Give the full destination address when supplying `href`.
- `href looks like it holds a credential` — Give a destination free of user info and credential parameters.
- `link to <href> not found on the page` — Check the destination of an anchor on the page at `where`.
