# Systems small businesses use

Read from public documentation on 2026-12-01. The researchers called no APIs and signed into no accounts. Nothing here was tested in an app.

## How to use this list

1. Find the system's name on the business's pages. Check the booking or ordering page as well as any pages that name the tools the business uses.
2. Look up the name in `systems.json`. Use the entry for the right kind of business if the name appears more than once. Research any system missing from the list.
3. Follow `api_docs_url` or look for the vendor's own developer pages. Use those pages as your sources for the section 4 vendor table. Check each workflow separately: read availability, create, change, cancel, payment and refund.
4. For section 10, look for the vendor record an independent judge can read, which test account or sandbox and permissions would be needed, and how test payments and refunds work. Record gaps where the pages leave these unclear. Ask for authorized test access if the work needs it.

## What the fields mean

| Field | Meaning |
|---|---|
| `name` | The name used in the research. |
| `kind` | The kind of business covered by the entry's research file. |
| `covers` | What the system is used for: `booking` includes appointments and orders, `operations` includes day-to-day work such as the till and stock, and `supplier` covers lookups with suppliers or distributors. |
| `api_access` | `open`: anyone who signs up can get access. `customer`: a business using the system can connect its own account. `partner`: approved partners only. `none`: no API was found. `unknown`: access could not be established. |
| `api_can` | What the API was found to support: `read_availability` covers time or stock, `create_booking_or_order` covers placing a booking or order, `change_or_cancel` covers changes and cancellations, and `payment` covers payments or deposits. Values are `true`, `false` or `"unknown"`. Check separate operations such as change, cancellation and refund in the vendor's pages. |
| `api_docs_url` | The developer documentation or access page found in the research. A `null` means no URL was recorded. |
| `customer_flow` | How customers can book or order: `web`, `app-only`, `none` or `unknown`. |
| `customer_flow_requires` | What the customer-facing flow was seen to ask for, such as an account, card, deposit or bot check, and what could not be found. |
| `staff_ui` | The kind of screen staff use: `web`, `mobile`, `desktop`, `terminal`, `mixed` for more than one kind, or `unknown`. |
| `ai_today` | The vendor's described AI features or connections for assistants, or what the research could not find. |
| `read` | The date the sources were read, `2026-12-01`. |

## Totals from the research

The ten reports cover 231 entries for 217 distinct systems. Their scope was US independents with one to five locations. Shares in the research come from named samples and vendor counts. Website scans see only shops with a detectable tool. National shares for this group were unavailable. (Source: the systems research summary.)

- 212 entries had a web booking or ordering flow, 13 had none, and 6 were unknown. Automated use of those pages was untested.
- 90 entries had an API the shop could connect itself, 83 `customer` and 7 `open`. Of those 90, 71 could create a booking or order. The rest of the 231 split into 48 `partner`, 78 `none` and 15 `unknown`.
- 19 entries had a desktop or terminal staff screen, including 8 in auto services and 4 in restaurant tills. The full staff screen counts were 136 mixed, 68 web, 18 desktop, 4 mobile, 4 unknown and 1 terminal. The research found no count of locations still using terminals.
- 154 entries described a vendor AI feature. The researchers counted 26 vendors with a published MCP server that reads or acts on bookings, listings or business data, and 8 more with one for help pages or through a third party.
- Where a figure for shops with no dedicated system exists, it ranges from 3% for auto repair to about half for caterers and independent music teachers. For most kinds no figure was found.

The reports recorded 3,068 sourced claims. The quote check found 2,848 of the 2,976 quotes whose source pages it could fetch. A manual PDF check also verified nine headline figures. The API access classes and whether each quote supports its claim were outside those checks. (Source: the systems research summary.)
