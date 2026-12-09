"""The booking desk owns approval, write sequencing, and reconciliation."""

import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from threading import Lock
from time import time
from zoneinfo import ZoneInfo

from actdesk import approvals
from actdesk.adapter import Adapter, AdapterError, Customer
from actdesk.journal import Journal
from actdesk.settings import Settings
from actdesk.terms import build_terms, display_price, fingerprint


_WRITE_LOCK = Lock()
_PENDING = {"status": "pending", "message": "The booking system has not confirmed the result yet. Please check again."}


class _QuoteRefused(Exception):
    pass


def _instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("An exact start time with a UTC offset is required")
    return parsed.astimezone(UTC)


def _refused(reason, message=None):
    if reason == "customer_not_found":
        message = "We couldn't match you to an existing customer. Please contact the business."
    return {"status": "refused", "reason": "not_yours" if reason == "not_found" else reason,
            **({"message": message} if message else {})}


def adapter_refusal(error, *, default_retry_after=1):
    result = _refused("customer_not_found" if error.code == "ambiguous_customer" else error.code)
    delay = error.retry_after
    if delay is None and error.code == "busy":
        delay = default_retry_after
    if delay is not None:
        result["retry_after"] = delay
    return result


def with_reference(result):
    reference, pending = result.get("reference"), result.get("status") == "pending"
    message = result.get("message") or result.get("summary") or ""
    if reference is not None:
        message = (f"Staff should check whether booking ID {reference} matches." if pending
                   else f"{message} Your booking ID {reference}.".lstrip())
    return {**result, "reference": reference, "booking_id": None if pending else reference,
            "message": message or "No booking reference is available."}


def _choose(field, value, choices):
    if value in choices:
        return value
    wanted = (value or "").casefold()
    matches = [key for key, names in choices.items() if any(name and name.casefold() == wanted for name in names)]
    if len(matches) == 1:
        return matches[0]
    options = ", ".join(f"{key} ({' / '.join(dict.fromkeys(filter(None, names)))})" if any(names) else key
                        for key, names in choices.items())
    problem = "Ambiguous" if matches else "Unknown"
    guidance = f"Valid choices are {options}." if options else "No choices are available."
    raise _QuoteRefused(f"invalid_{field}", f"{problem} {field}. {guidance}")


def _priced_receipt(result, terms):
    return {**result, "message": f'{result["summary"]} The total is {display_price(terms)}.'}


class Desk:
    def __init__(self, adapter: Adapter, settings: Settings, journal: Journal, clock=time, terms_hook=None, *,
                 on_write=None, confirm_customer=None, confirm_link=None, caller="token"):
        self.adapter = adapter
        self.settings = settings
        self.journal = journal
        self.clock = clock
        self.terms_hook = terms_hook
        self.on_write = on_write
        self.confirm_customer, self.confirm_link = confirm_customer, confirm_link
        self.caller = caller
        self.zone = ZoneInfo(settings.zone)

    def _journal(self, customer_id, kind, reference, detail, db=None):
        self.journal.append_event(customer_id, kind, reference, {**detail, "caller": self.caller}, db=db)

    def offerings(self, customer: Customer):
        services = [{**service, "name": self.settings.services_wording.get(service["id"], service["name"])}
                    for service in self.adapter.services()]
        return {"business_name": self.settings.business_name, "rules_text": self.settings.rules_text,
                "payment_text": self.settings.payment_text, "services": services}

    def availability(self, customer: Customer, service, day_from, day_to, staff=None):
        try:
            info, staff = self._selection(service, staff)
        except _QuoteRefused as error:
            return _refused(*error.args)
        start, end = date.fromisoformat(day_from), date.fromisoformat(day_to)
        days = [(start + timedelta(days=offset)).isoformat() for offset in range(min(7, (end - start).days + 1))]
        names = {**info.get("staff_names", {}), **self.settings.staff_names}
        return {"slots": [{**slot, "staff_name": names.get(slot["staff"], "your provider")}
                          for slot in self.adapter.open_times(info["id"], staff, days)]}

    def my_bookings(self, customer: Customer | None):
        if customer is None:
            return {"bookings": []}
        return {"bookings": [{**booking, "booking_id": booking["reference"]}
                             for booking in self.adapter.customer_bookings(customer["id"])
                             if booking["live"] and booking["customer"] == customer["id"]]}

    def status(self, customer: Customer | None, reference):
        if customer is not None:
            if booking := self._owned_booking(customer["id"], reference):
                return with_reference({"status": "booked", "reference": booking["reference"], "booking": booking})
            if (at := self.journal.cancelled_at(customer["id"], reference)) is not None:
                return with_reference({"status": "cancelled", "reference": reference, "cancelled_at": at})
        return with_reference(_refused("not_yours"))

    def _selection(self, service, staff):
        catalog = {entry["id"]: entry for entry in self.adapter.services()}
        service_id = _choose("service", service, {
            key: (entry["name"], self.settings.services_wording.get(key)) for key, entry in catalog.items()
        })
        info = catalog[service_id]
        if staff is not None:
            names = info.get("staff_names", {})
            staff = _choose("staff", staff, {key: (names.get(key), self.settings.staff_names.get(key))
                                             for key in info["staff"]})
        return info, staff

    def _times(self, service, staff, start, ignoring=None):
        day = _instant(start).astimezone(self.zone).date().isoformat()
        return self.adapter.open_times(service, staff, [day], ignoring=ignoring)

    def _get_source(self, reference):
        try:
            return self.adapter.get(reference)
        except AdapterError as error:
            if error.code != "not_found":
                raise
            return None

    def _owned_booking(self, customer_id, reference):
        booking = self._get_source(reference)
        return booking if booking and booking["live"] and booking["customer"] == customer_id else None

    def _source(self, customer_id, reference):
        if not (booking := self._owned_booking(customer_id, reference)):
            raise _QuoteRefused("not_yours")
        if _instant(booking["start"]).timestamp() - self.clock() < self.settings.notice_minutes * 60:
            raise _QuoteRefused("notice")
        return {key: booking[key] for key in ("reference", "service", "staff", "start", "end")}

    @staticmethod
    def _source_slot(source):
        return {key: source[key] for key in ("service", "staff", "start")}

    def _select(self, service, start, staff, party, ignoring=None):
        selected = {}
        for slot in self._times(service, staff if party == 1 else None, start, ignoring):
            if _instant(slot["start"]) == _instant(start):
                selected.setdefault(slot["staff"], slot)
        if staff is not None and staff not in selected:
            return []
        providers = sorted(selected, key=lambda provider: (provider != staff, provider))
        return [selected[provider] for provider in providers[:party]]

    def _terms(self, kind, service, args):
        terms = build_terms(kind, service, args["slots"], args["party"], self.settings)
        terms["notice_minutes"] = self.settings.notice_minutes
        if kind != "book":
            terms["previous"] = args["source"]
        if kind == "cancel":
            terms["total_cents"] = 0
        if self.terms_hook is not None:
            terms["extra"] = self.terms_hook(deepcopy(terms))
        return terms

    @staticmethod
    def _ask(kind, terms):
        action = {
            "book": f'Book {terms["service_name"]} for {terms["party"]} on {terms["start_local"]}',
            "change": f'Move {terms["service_name"]} to {terms["start_local"]}',
            "cancel": f'Cancel {terms["service_name"]} on {terms["start_local"]}?',
        }[kind]
        if kind != "cancel":
            action += (f' for {terms["minutes"]} minutes with {", ".join(terms["staff_names"])}? '
                       f'{display_price(terms)}. {terms["payment_text"]}')
        minutes = terms["notice_minutes"]
        notice = f"{minutes} minutes" if minutes % 60 else f"{minutes // 60} hours"
        return (f'{action} Nothing is due now. {terms["cancellation_rule"]} '
                f'The notice period is {notice}. This quote expires after {terms["approval_minutes"]} minutes. '
                'Please say yes to confirm.')

    def _operation(self, approval_id, kind, terms, created_at):
        """Fields shaped like the Poppy 1.0 operations extension (v3); the desk performs each operation at most once."""
        expires = datetime.fromtimestamp(created_at + terms["approval_minutes"] * 60, self.zone).isoformat()
        return {"operation": {"operation_id": approval_id, "revision": fingerprint(terms),
                              "summary": self._ask(kind, terms), "terms": terms, "expires_at": expires},
                "at_most_once": True}

    def _offer(self, customer_id, kind, terms, args):
        now = self.clock()
        approval_id = approvals.issue(self.journal, customer_id, kind, terms, args, now=now)
        self._journal(customer_id, "quoted", None, {"approval_id": approval_id, "kind": kind})
        return {"terms": terms, "fingerprint": fingerprint(terms), "approval_id": approval_id,
                "ask": self._ask(kind, terms), **self._operation(approval_id, kind, terms, now)}

    def quote(self, customer: Customer | None, kind="book", service=None, start=None, staff=None, party=1, reference=None):
        if customer is None:
            return _refused("customer_not_found")
        if (kind not in ("book", "change", "cancel") or type(party) is not int
                or party < 1 or (kind != "book" and party != 1)):
            return _refused("unsupported")
        try:
            source = self._source(customer["id"], reference) if kind != "book" else None
            info, staff = self._selection(source["service"] if source else service, None if kind == "cancel" else staff)
        except _QuoteRefused as error:
            return _refused(*error.args)
        if start is None and kind != "cancel":
            return _refused("slot_taken")
        slots = ([self._source_slot(source)] if kind == "cancel"
                 else self._select(info["id"], start, staff, party, reference if source else None))
        if len(slots) != party:
            return {"status": "party_unavailable"} if party > 1 else _refused("slot_taken")
        args = {"slots": slots, "staff": staff, "party": party,
                **({"source": source} if source is not None else {})}
        return self._offer(customer["id"], kind, self._terms(kind, info, args), args)

    def _recheck(self, slot, ignoring=None):
        times = self._times(slot["service"], slot["staff"], slot["start"], ignoring)
        return any(_instant(entry["start"]) == _instant(slot["start"]) for entry in times)

    def _fresh_quote(self, customer, kind, args, *, try_original):
        slot = args["slots"][0]
        reference = args.get("source", {}).get("reference")

        def quote_at(start):
            return self.quote(customer, kind, service=slot["service"], start=start, staff=args["staff"],
                              party=args["party"], reference=reference)

        quote = quote_at(slot["start"]) if try_original else _refused("slot_taken")
        if quote.get("reason") != "slot_taken" or args["party"] > 1 or kind == "cancel":
            return quote
        original = _instant(slot["start"])
        times = self._times(slot["service"], args["staff"], slot["start"], reference)
        for candidate in sorted(times, key=lambda entry: _instant(entry["start"])):
            if _instant(candidate["start"]) != original:
                alternative = quote_at(candidate["start"])
                if "approval_id" in alternative:
                    return alternative
        return quote

    def _slot_taken(self, customer, kind, args):
        result = _refused("slot_taken", "That time was just taken.")
        return self._requote(result, customer, kind, args, try_original=False)

    def _retry_row(self, customer_id, approval_id, request_key):
        with self.journal.transaction() as db:
            return db.execute("""SELECT * FROM writes JOIN approvals ON approvals.id = writes.approval_id
                                 WHERE writes.customer = ? AND (request_key = ? OR approval_id = ?)
                                 ORDER BY request_key = ? DESC LIMIT 1""",
                              (customer_id, request_key, approval_id, request_key)).fetchone()

    def _requote(self, result, customer, kind, args, *, try_original=True):
        result.pop("quote", None)
        try:
            quote = self._fresh_quote(customer, kind, args, try_original=try_original)
            if "approval_id" in quote or (try_original and result["status"] != "not_booked"):
                result["quote"] = quote
        except AdapterError:
            result.setdefault("message", "The booking system could not offer a new quote. Please try again.")
        return result

    def confirm(self, customer: Customer, approval_id, answer, request_key=None, approved_by=None):
        if answer not in ("yes", "no"):
            return with_reference(_refused("invalid_answer"))
        # The journal keeps a hash of the client's key: replay needs only equality.
        request_key = request_key and sha256(request_key.encode()).hexdigest()
        identity, customer_id = customer, customer["id"]
        try:
            with getattr(self.adapter, "confirm_scope", lambda: _WRITE_LOCK)():
                if self.confirm_customer is not None and (customer := self.confirm_customer(customer)) is None:
                    if self.caller == "cookie":
                        self._orphaned(approval_id)
                    return with_reference(_refused("customer_not_found" if answer == "no" else "not_yours"))
                customer_id = customer["id"]
                # Poppy's approver value "user" means the person.
                approved_by = {"user": "person", None: "unknown"}.get(approved_by, approved_by)
                return self._confirm(customer, approval_id, answer, request_key, approved_by, identity)
        except approvals.ApprovalRefused as error:
            self._journal(customer_id, "approval_refused", None, {"reason": error.reason})
            reason = "unknown" if error.reason == "other_customer" else error.reason
            return with_reference(_refused(f"approval_{reason}"))
        except _QuoteRefused as error:
            self._journal(customer_id, "refused", None, {"reason": str(error)})
            return with_reference(_refused(str(error)))
        except AdapterError as error:
            return with_reference(adapter_refusal(error))

    def _orphaned(self, approval_id):
        """A browser that dropped its cookie can't confirm its own open booking quote: count its customer once.

        Only a quote a cookie made for the customer it created, still bound unverified to a cookie."""
        with self.journal.transaction() as db:
            row = db.execute("""SELECT customer FROM approvals WHERE id = ? AND kind = 'book' AND state = 'open'
                                AND EXISTS (SELECT 1 FROM events WHERE kind = 'quoted'
                                    AND json_extract(detail_json, '$.approval_id') = approvals.id
                                    AND json_extract(detail_json, '$.caller') = 'cookie')
                                AND EXISTS (SELECT 1 FROM guests WHERE ref LIKE 'cookie:%' AND NOT verified
                                    AND CAST(json_extract(customer_json, '$.id') AS TEXT) = approvals.customer)
                                AND NOT EXISTS (SELECT 1 FROM events WHERE kind = 'orphaned'
                                AND customer = approvals.customer)""", (approval_id,)).fetchone()
            if row:
                self._journal(row["customer"], "orphaned", None, {}, db=db)

    def _with_operation(self, result, approval_id, row=None):
        if row is None:
            with self.journal.transaction() as db:
                row = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        terms = json.loads(row["terms_json"])
        return {**result, **self._operation(approval_id, row["kind"], terms, row["created_at"])}

    def _confirm(self, customer, approval_id, answer, request_key, approved_by, identity=None):
        if answer == "no":
            with self.journal.transaction() as db:
                approvals.peek(self.journal, approval_id, customer["id"], db=db)
                db.execute("UPDATE approvals SET state = 'used' WHERE id = ?", (approval_id,))
                self._journal(customer["id"], "declined", None,
                              {"approval_id": approval_id, "approved_by": approved_by}, db=db)
            return self._with_operation(with_reference({"status": "declined"}), approval_id)
        row = self._retry_row(customer["id"], approval_id, request_key)
        if row is None:
            result = with_reference(self._confirm_new(customer, approval_id, request_key, approved_by, identity))
            return self._with_operation(result, approval_id)
        if row["state"] == "pending":
            result = self._reconcile(customer, row)
        else:
            result = json.loads(row["result_json"])
            if result["status"] != "booked":
                result.pop("references", None)
            if (result["status"] in ("terms_changed", "approval_expired", "not_booked")
                    or result.get("reason") == "quote_expired"):
                result = self._requote(result, customer, row["kind"], json.loads(row["args_json"]))
            elif result["status"] in ("booked", "changed"):
                result = _priced_receipt(result, json.loads(row["terms_json"]))
        result = with_reference(result)
        if row["approval_id"] != approval_id:
            earlier = ("your earlier booking" if result["status"] in ("booked", "changed", "cancelled")
                       else "an earlier request")
            result["message"] += f" This request was already used for {earlier}. The new quote was not booked."
        return self._with_operation(result, row["approval_id"], row)

    def _confirm_new(self, customer, approval_id, request_key, approved_by, identity=None):
        customer_id = customer["id"]
        kind, args = approvals.peek(self.journal, approval_id, customer_id)
        if kind != "book":
            source = self._source(customer_id, args["source"]["reference"])
            args["source"] = source
            args["slots"] = ([self._source_slot(source)] if kind == "cancel"
                             else [{**slot, "service": source["service"]} for slot in args["slots"]])
        service = next((entry for entry in self.adapter.services() if entry["id"] == args["slots"][0]["service"]), None)
        if service is None:
            return {"status": "party_unavailable"} if args["party"] > 1 else _refused("slot_taken")
        terms = self._terms(kind, service, args)
        marker = f"act:{approval_id}"
        refusal = None
        with self.journal.transaction() as db:
            # Still linked, read where the approval is taken, so a revoke that lands mid-confirm stops the write.
            if self.confirm_link is not None and (refused := self.confirm_link(identity, customer_id, kind, db)):
                return refused
            try:
                approvals.take(self.journal, approval_id, customer_id, fingerprint(terms), db=db, now=self.clock())
                self._journal(customer_id, "approved", None, {"approval_id": approval_id, "approved_by": approved_by},
                              db=db)
            except approvals.ApprovalRefused as error:
                if error.reason not in ("stale", "expired"):
                    raise
                refusal = {"status": "terms_changed"} if error.reason == "stale" else _refused("quote_expired")
            progress = refusal or {"started_at": self.clock(), "approved_by": approved_by}
            db.execute(
                """INSERT INTO writes (customer, request_key, approval_id, marker, result_json, state)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (customer_id, request_key, approval_id, None if refusal else marker,
                 json.dumps(progress), "failed" if refusal else "pending"),
            )
            if refusal:
                self._journal(customer_id, refusal.get("reason", refusal["status"]), None, {}, db=db)
        if refusal is not None:
            return self._requote(dict(refusal), customer, kind, args)
        scope = getattr(self.adapter, "write_scope", nullcontext)
        with scope(lambda: self._checkpoint(approval_id, started_at=self.clock(), sent=True)):
            if kind == "book":
                return self._book(customer, approval_id, marker, terms, args)
            return self._change_or_cancel(customer, approval_id, kind, terms, args)

    def _record_write(self, customer_id, approval_id, result, references=()):
        reference = references[0] if references else None
        status = result["status"]
        state = "done" if status in ("booked", "changed", "cancelled") else "failed"
        recorded = {**result, "references": list(references)} if references else result
        with self.journal.transaction() as db:
            # The kept booking events say who approved them; the approved event goes after 90 days.
            approved_by, = db.execute("""SELECT json_extract(result_json, '$.approved_by') FROM writes
                                         WHERE approval_id = ?""", (approval_id,)).fetchone()
            db.execute("UPDATE writes SET reference = ?, result_json = ?, state = ? WHERE approval_id = ?",
                       (reference, json.dumps(recorded), state, approval_id))
            self._journal(customer_id, status, reference,
                          {**recorded, "approved_by": approved_by} if state == "done" else recorded, db=db)
        if state == "done" and self.on_write is not None:
            self.on_write(result)
        return recorded if status == "booked" else result

    def _checkpoint(self, approval_id, **progress):
        with self.journal.transaction() as db:
            db.execute("UPDATE writes SET result_json = json_patch(result_json, ?) WHERE approval_id = ?",
                       (json.dumps(progress), approval_id))

    def _pending_after_write(self, approval_id):
        if not hasattr(self.adapter, "write_scope"):
            self._checkpoint(approval_id, started_at=self.clock())
        return _PENDING

    def _book(self, customer, approval_id, marker, terms, args):
        customer_id = customer["id"]
        references = []
        for index, slot in enumerate(args["slots"], 1):
            try:
                if not self._recheck(slot):
                    raise AdapterError("conflict")
            except AdapterError as error:
                return self._book_failed(customer, approval_id, args, references, error)
            if index > 1:
                self._checkpoint(approval_id, attempted=index, references=references)
            try:
                booking = self.adapter.book(slot, customer_id, f"{marker}:{index}")
            except AdapterError as error:
                if error.code == "unavailable":
                    return self._pending_after_write(approval_id)
                return self._book_failed(customer, approval_id, args, references, error)
            references.append(booking["reference"])
        self._checkpoint(approval_id, attempted=len(references), references=references)
        return self._readback(customer_id, approval_id, "book", terms, args["slots"], references)

    def _book_failed(self, customer, approval_id, args, references, error):
        if args["party"] > 1 and (references or error.code != "busy"):
            return self._rollback_party(customer["id"], approval_id, references)
        return self._write_refusal(customer, approval_id, "book", args, error)

    def _write_refusal(self, customer, approval_id, kind, args, error):
        if error.code == "busy":
            with self.journal.transaction() as db:
                deleted = db.execute(
                    """DELETE FROM writes WHERE approval_id = ? AND state = 'pending'
                       AND NOT COALESCE(json_extract(result_json, '$.sent'), 0)""", (approval_id,)
                ).rowcount
                if deleted:
                    db.execute("UPDATE approvals SET state = 'open' WHERE id = ?", (approval_id,))
                    return adapter_refusal(error)
        result = (self._slot_taken(customer, kind, args) if error.code == "conflict" and kind != "cancel"
                  else adapter_refusal(error))
        return self._record_write(customer["id"], approval_id, result)

    def _rollback_party(self, customer_id, approval_id, references, unresolved=()):
        self._checkpoint(approval_id, rollback=True, references=references, unresolved=list(unresolved))
        try:
            for reference in references:
                current = self.adapter.get(reference)
                if current and current["live"]:
                    if current["customer"] != customer_id:
                        return self._record_write(customer_id, approval_id, {"status": "clash"}, references)
                    self.adapter.cancel(reference)
                    current = self.adapter.get(reference)
                    if current and current["live"]:
                        return _PENDING
        except AdapterError:
            return _PENDING
        if unresolved:
            return None  # The missing members were absent and all known cancellations are verified.
        return self._record_write(customer_id, approval_id, {"status": "party_unavailable"}, references)

    def _change_or_cancel(self, customer, approval_id, kind, terms, args):
        customer_id = customer["id"]
        source = args["source"]
        reference = source["reference"]
        slot, = args["slots"]
        try:
            if kind == "change" and not self._recheck(slot, ignoring=reference):
                return self._record_write(customer_id, approval_id, self._slot_taken(customer, kind, args))
        except AdapterError as error:
            if error.code == "busy":
                return self._write_refusal(customer, approval_id, kind, args, error)
            return self._record_write(customer_id, approval_id, adapter_refusal(error))
        try:
            if kind == "cancel":
                self.adapter.cancel(reference)
            else:
                self.adapter.move(reference, slot)
        except AdapterError as error:
            if error.code == "unavailable":
                return self._pending_after_write(approval_id)
            return self._write_refusal(customer, approval_id, kind, args, error)
        if kind == "cancel":
            return self._cancel_readback(customer_id, approval_id, terms, source)
        return self._readback(customer_id, approval_id, kind, terms, [slot], [reference])

    def _reconcile(self, customer, row):
        customer_id, approval_id = customer["id"], row["approval_id"]
        args, terms = json.loads(row["args_json"]), json.loads(row["terms_json"])
        progress = json.loads(row["result_json"] or "{}")
        started = progress.get("started_at", row["created_at"])
        kind = row["kind"]
        references = progress.get("references", [])
        result = None
        try:
            if kind == "book":
                if progress.get("rollback") and not progress.get("unresolved"):
                    result = self._rollback_party(customer_id, approval_id, references)
                else:
                    result, references = self._reconcile_book(customer_id, row, args, terms, progress)
            else:
                reference = args["source"]["reference"]
                references = [reference]
                current = self._get_source(reference)
                if kind == "cancel" and (not current or not current["live"]):
                    result = self._cancel_readback(customer_id, approval_id, terms, args["source"])
                elif kind == "change" and self._matches(current, reference, customer_id, args["slots"][0], terms):
                    result = self._readback(customer_id, approval_id, kind, terms, args["slots"], references)
                elif current and current["customer"] != customer_id:
                    result = self._record_write(customer_id, approval_id, {"status": "clash"}, references)
        except AdapterError:
            result = _PENDING
        elapsed = self.clock() - started
        if result is not None:
            if result is _PENDING and elapsed >= 600:
                return {**_PENDING, "message": "Staff should check the booking system before you try again."}
            return result
        # This waiting period does not bound when the native system can commit.
        if elapsed < max(2 * getattr(self.adapter, "timeout_seconds", 15), 120):
            return _PENDING
        result = {"status": "not_booked",
                  "message": "The booking system could not confirm this request. Check your bookings before trying again."}
        self._record_write(customer_id, approval_id, result, references)
        return self._requote(result, customer, kind, args)

    def _reconcile_book(self, customer_id, row, args, terms, progress):
        approval_id = row["approval_id"]
        bookings = [
            self.adapter.find_by_marker(f'{row["marker"]}:{index}')
            for index in range(1, len(args["slots"]) + 1)
        ]
        references = [booking["reference"] for booking in bookings if booking is not None]
        if not progress.get("rollback") and len(references) == len(bookings):
            return self._readback(customer_id, approval_id, "book", terms, args["slots"], references), references
        known = list(dict.fromkeys([*progress.get("references", ()), *references]))
        attempted = progress.get("unresolved", range(1, progress.get("attempted", 1) + 1))
        unresolved = [index for index in attempted if bookings[index - 1] is None]
        if unresolved:
            slots = [args["slots"][index - 1] for index in unresolved]
            for saved in self.adapter.customer_bookings(customer_id):
                # A marker already identified these references as other party members.
                if (saved["live"] and saved["customer"] == customer_id and saved["reference"] not in references
                        and any(saved["service"] == slot["service"] and _instant(saved["start"]) == _instant(slot["start"])
                                for slot in slots)):
                    return {"status": "pending", "reference": saved["reference"]}, known
        if args["party"] > 1 and (known or unresolved):
            return self._rollback_party(customer_id, approval_id, known, unresolved), known
        return None, known

    @staticmethod
    def _matches(saved, reference, customer_id, slot, terms):
        start = _instant(slot["start"])
        return (saved and saved["live"] and saved["customer"] == customer_id
                and saved["reference"] == reference and saved["service"] == slot["service"]
                and saved["staff"] == slot["staff"] and _instant(saved["start"]) == start
                and _instant(saved["end"]) == start + timedelta(minutes=terms["minutes"]))

    def _readback(self, customer_id, approval_id, kind, terms, slots, references):
        try:
            matches = all(self._matches(self.adapter.get(reference), reference, customer_id, slot, terms)
                          for slot, reference in zip(slots, references, strict=True))
        except AdapterError:
            return _PENDING
        if matches:
            return self._completed(customer_id, approval_id, "booked" if kind == "book" else "changed", terms, references)
        if len(slots) > 1:
            return self._rollback_party(customer_id, approval_id, references)
        return self._record_write(customer_id, approval_id, {"status": "clash"}, references)

    def _cancel_readback(self, customer_id, approval_id, terms, source):
        reference = source["reference"]
        try:
            saved = self.adapter.get(reference)
            freed = not (saved and saved["live"]) and self._recheck(self._source_slot(source))
        except AdapterError:
            return _PENDING
        if freed:
            return self._completed(customer_id, approval_id, "cancelled", terms, (reference,))
        return self._record_write(customer_id, approval_id,
                                  {"status": "cancel_unverified", "reference": reference}, (reference,))

    def _completed(self, customer_id, approval_id, status, terms, references):
        summary = f'{status.capitalize()} {terms["service_name"]} on {terms["start_local"]}.'
        receipt = {"status": status, "reference": references[0], "summary": summary}
        result = self._record_write(customer_id, approval_id, receipt, references)
        return result if status == "cancelled" else _priced_receipt(result, terms)
