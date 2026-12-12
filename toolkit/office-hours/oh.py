#!/usr/bin/env python3
"""Record and validate the office-hours files with the Python standard library."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from itertools import islice
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
STAGES = ("inventory", "decisions", "map", "bridge")
STATUSES = ("pending", "decided", "open", "not_applicable")
MARKS = ("open_read", "needs_approval", "hand_off", "not_offered")
CALLS = ("verify_password", "deliver_code", "resolve_customer", "account")
MODES = ("code", "docs")
SCAN_ID = re.compile(r"SQ-[1-9][0-9]*")
CODE_CITATION = re.compile(r"[^:\r\n]+:[1-9][0-9]*")
READ_PATH = re.compile(r"/agent-bridge/customers/\{customer_id\}/[a-zA-Z0-9_-]+")
# Keep bridge prose and non-empty strings compatible with the front door's
# JavaScript regexes and String.trim(), including its Unicode whitespace set.
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
EMAIL = re.compile(r'[^' + JS_SPACE + r'<>()\[\],;:@"]+@([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+)')
STREET = re.compile(
    r"(?<!(?-i:[a-zA-Z0-9_ſK]))[0-9]+[a-z]?[ -]+(?:(?:[^\W_]|[.'’-])+[ \t]+){1,5}"
    r"(?:street|st|road|rd|avenue|ave|boulevard|blvd|lane|ln|drive|dr|court|ct|way|place|pl|"
    r"terrace|ter|circle|cir|parkway|pkwy|highway|hwy|square|sq|trail|trl)(?!(?-i:[a-zA-Z0-9_ſK]))",
    re.IGNORECASE,
)
STOPPERS = {
    "OH-01": ("platform-owned", "Deciding who can build the connection"),
    "OH-03": ("nowhere-to-serve", "Choosing an address and name for the connection"),
    "OH-04": ("no-delegated-sign-in", "Choosing how customers grant access"),
    "OH-05": ("no-delegated-sign-in", "Verifying customer identity"),
}
STOP_CHOICES = {
    ("OH-01", "b"): "The platform provides no usable interface.",
    ("OH-04", "b"): "This version has no worked example for existing hosted sign-in.",
    ("OH-04", "c"): "The business chose public information only.",
    ("OH-31", "b"): "Add the missing customer actions and confirm completeness again.",
}
BRANCH_QUESTIONS = {id_ for id_, _ in STOP_CHOICES} | {"OH-27"}
DOCS_BANNER = "Written from documentation only. Nothing here was checked against running code."
UNKNOWN = "don't know yet"
NO_FINDING = re.compile(r"nothing found, looked in:\s*\S", re.IGNORECASE)
ACTION_QUESTIONS = ("OH-08", "OH-09", "OH-10")
ANSWER_FIELDS = ("status", "answer", "answered_by", "at", "note", "action_decisions")
BANK_FIELDS = ("family", "why", "blocking", "always_confirm", "sources", "scan_may_answer", "complete_answer")


def pointer(base, key):
    safe = str(key).replace("~", "~0").replace("/", "~1")
    return f"{base}/{safe}"


def nonempty(value):
    return isinstance(value, str) and bool(value.strip(JS_SPACE))


def read_json(path):
    def invalid_constant(value):
        raise ValueError(f"invalid JSON constant {value}")

    return json.loads(path.read_text(encoding="utf-8"), parse_constant=invalid_constant)


def atomic_write(path, content):
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=True) + "\n")


class Checks:
    def __init__(self):
        self.errors = []

    def fault(self, name, at, reason):
        # Escape newlines in unknown keys or identifiers so each fault is one line.
        message = f"{name}: {at or '/'}: {reason}"
        self.errors.append(message.replace("\r", r"\r").replace("\n", r"\n"))

    def read(self, directory, name):
        try:
            data = read_json(directory / name)
        except (OSError, ValueError) as error:
            self.fault(name, "", f"could not read a JSON document ({error})")
            return None
        if not isinstance(data, dict):
            self.fault(name, "", "expected an object")
            return None
        return data


class Shape:
    """Shared primitives for the four handwritten schema checks."""

    def __init__(self, checks, name, root=None):
        self.name = name
        self.checks = checks
        self.root = root

    def fault(self, at, reason):
        self.checks.fault(self.name, at, reason)

    def object(self, value, at, required, optional=()):
        if not isinstance(value, dict):
            self.fault(at, "expected an object")
            return False
        for key in value:
            if key not in required and key not in optional:
                self.fault(pointer(at, key), "unexpected field")
        for key in required:
            if key not in value:
                self.fault(pointer(at, key), "required")
        return True

    def array(self, value, at):
        if not isinstance(value, list):
            self.fault(at, "expected an array")
            return []
        return value

    def strings(self, value, at):
        rows = self.array(value, at)
        for index, row in enumerate(rows):
            self.string(row, pointer(at, index))
        return rows

    def string(self, value, at):
        if not nonempty(value):
            self.fault(at, "expected a non-empty string")
            return False
        return True

    def boolean(self, value, at):
        if type(value) is not bool:
            self.fault(at, "expected a boolean")

    def choice(self, value, at, choices):
        if value not in choices:
            self.fault(at, "expected " + " or ".join(choices))

    def version(self, value, at):
        if type(value) not in (int, float) or value != 1:
            self.fault(at, "expected 1")

    def citations(self, value, at, mode, required=False):
        rows = self.strings(value, at)
        if required and isinstance(value, list) and not rows:
            self.fault(at, "at least one citation")
        for index, row in enumerate(rows):
            if not nonempty(row):
                continue
            row_at = pointer(at, index)
            if mode == "code":
                self.code_citation(row, row_at)
            elif mode == "docs" and not docs_citation(row):
                self.fault(row_at, "expected URL#section")

    def code_citation(self, value, at):
        if not CODE_CITATION.fullmatch(value) or value.startswith(("/", "~")) or not value.rsplit(":", 1)[0].strip():
            self.fault(at, "expected path:line")
            return
        filename, line = value.rsplit(":", 1)
        if ".." in Path(filename).parts:
            self.fault(at, "must stay inside the business root")
            return
        try:
            source = (self.root / filename).resolve()
            if not source.is_relative_to(self.root):
                self.fault(at, "must stay inside the business root")
                return
            if not source.is_file():
                raise OSError
            with source.open("rb") as handle:
                number = int(line)
                if next(islice(handle, number - 1, number), None) is None:
                    raise OSError
        except (OSError, RuntimeError, ValueError, OverflowError):
            self.fault(at, "file and line must exist under the business root")

    def prose(self, value, at):
        if not self.string(value, at):
            return
        for match in EMAIL.finditer(value):
            domain = match[1].lower()
            if not domain.endswith(".test") and domain != "example.com":
                self.fault(at, "email addresses must use .test or example.com")
                break
        if STREET.search(value):
            self.fault(at, "street addresses are forbidden")


def docs_citation(value):
    if re.search(r"\s", value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme in ("http", "https") and bool(url.hostname and url.fragment)
    except ValueError:
        return False


def validate_inventory(checks, data, root):
    s = Shape(checks, "inventory.json", root)
    if not s.object(data, "", ("inventory_version", "mode", "read_at", "signin", "actions")):
        return
    s.version(data.get("inventory_version"), "/inventory_version")
    mode = data.get("mode")
    s.choice(mode, "/mode", MODES)
    s.string(data.get("read_at"), "/read_at")
    signin = data.get("signin")
    if s.object(signin, "/signin", ("identifier", "method", "where", "can_grant_limited_access", "customer_id_field")):
        for key in ("identifier", "method", "customer_id_field"):
            s.string(signin.get(key), f"/signin/{key}")
        s.boolean(signin.get("can_grant_limited_access"), "/signin/can_grant_limited_access")
        s.citations(signin.get("where"), "/signin/where", mode, required=True)

    seen = set()
    for index, row in enumerate(s.array(data.get("actions"), "/actions")):
        at = f"/actions/{index}"
        if not s.object(row, at, ("id", "action", "who", "where", "reads", "changes", "money",
                                  "undoable", "policies", "reached_today", "confidence"), ("read_side_effects",)):
            continue
        if s.string(row.get("id"), f"{at}/id"):
            if row["id"] in seen:
                s.fault(f"{at}/id", f"duplicate action id {row['id']}")
            seen.add(row["id"])
        s.string(row.get("action"), f"{at}/action")
        s.citations(row.get("where"), f"{at}/where", mode, required=True)
        for key in ("reads", "changes"):
            s.strings(row.get(key), f"{at}/{key}")
        s.citations(row.get("policies"), f"{at}/policies", mode)
        for effect_index, effect in enumerate(s.array(row.get("read_side_effects", []), f"{at}/read_side_effects")):
            effect_at = f"{at}/read_side_effects/{effect_index}"
            if s.object(effect, effect_at, ("change", "where")):
                s.string(effect.get("change"), f"{effect_at}/change")
                s.citations(effect.get("where"), f"{effect_at}/where", mode, required=True)
        choices = {
            "who": ("anyone", "signed-in customer", "staff", "system"),
            "money": ("none", "takes", "returns", "both"),
            "undoable": ("yes", "no", "within a limit", "not applicable"),
            "reached_today": ("page", "api", "staff only", "provider integration", "hosted link"),
            "confidence": ("documented", "unknown") if mode == "docs" else ("read", "documented", "unknown"),
        }
        for key, values in choices.items():
            s.choice(row.get(key), f"{at}/{key}", values)
        if row.get("money") != "none" and row.get("changes") == []:
            s.fault(f"{at}/changes", "an action that moves money must list a change")


def validate_answer(s, entry, at):
    for key in ("answer", "answered_by", "at"):
        s.string(entry.get(key), f"{at}/{key}")
    if "note" in entry:
        s.string(entry["note"], f"{at}/note")
    if "action_decisions" in entry:
        assignments = entry["action_decisions"]
        if isinstance(assignments, dict):
            for id_, mark in assignments.items():
                s.choice(mark, pointer(f"{at}/action_decisions", id_), MARKS)
        else:
            s.fault(f"{at}/action_decisions", "expected an object mapping action IDs to marks")
    timestamp = entry.get("at")
    if not nonempty(timestamp):
        return
    try:
        if datetime.fromisoformat(timestamp).utcoffset() is None:
            raise ValueError
    except ValueError:
        s.fault(f"{at}/at", "expected an ISO 8601 timestamp with a timezone")


def action_candidates(id_, actions):
    if id_ == "OH-10":
        return actions
    if id_ not in ACTION_QUESTIONS:
        return []
    return [row for row in actions if row["who"] == "signed-in customer"
            and bool(row["changes"] or row["money"] != "none") == (id_ == "OH-09")]


def validate_finding(s, row, at):
    found = row.get("found")
    if nonempty(found) and (row.get("citations") or NO_FINDING.match(found.lstrip())):
        return
    s.fault(f"{at}/found", 'record a finding with citations or "Nothing found, looked in: …"')


def validate_scan_answer(s, row, base, at, mode):
    if (base.get("always_confirm") or base.get("blocking") or row.get("stale_state_for")
            or base.get("scan_may_answer") is not True):
        s.fault(f"{at}/answered_by", "must be confirmed by the stakeholder")
    if row["status"] != "decided":
        s.fault(f"{at}/answer", "open answers cannot come from a scan")
    if mode == "docs" or row.get("action_decisions"):
        s.fault(f"{at}/answered_by", "a scan cannot confirm documented behavior or make an action decision")


def validate_action_answer(s, row, at, inventory):
    assignments = row.get("action_decisions", {})
    if not isinstance(assignments, dict) or inventory is None:
        return
    field = f"{at}/action_decisions"
    actions = {action["id"]: action for action in inventory["actions"]}
    candidate_ids = [action["id"] for action in action_candidates(row["id"], inventory["actions"])]
    eligible = candidate_ids if row["id"] in ACTION_QUESTIONS else actions
    for id_ in assignments:
        if id_ not in eligible:
            reason = "not a candidate for this question"
            action = actions.get(id_)
            if row["id"] == "OH-08" and action and action["who"] == "signed-in customer" and action["changes"]:
                reason += ". If this is a read whose handler writes incidentally, record that under read_side_effects."
            s.fault(pointer(field, id_), reason)
    for id_ in candidate_ids:
        if id_ not in assignments:
            s.fault(field, f"missing action {id_}")
    if inventory["mode"] == "docs" and not nonempty(row.get("note")):
        must_describe = any(
            id_ in actions and (
                row["id"] == "OH-09" or
                mark in ("open_read", "needs_approval") and (
                    actions[id_]["confidence"] == "unknown" or bool(actions[id_]["changes"])
                )
            )
            for id_, mark in assignments.items()
        )
        if must_describe:
            s.fault(f"{at}/note", "record what each named call changes, or confirm it leaves records unchanged")


def validate_decisions(checks, data, inventory, bank, root, *, stage=None, answer_id=None):
    mode = inventory["mode"] if inventory else None
    s = Shape(checks, "decisions.json", root)
    if not s.object(data, "", ("decisions",)):
        return
    seen = set()
    for index, row in enumerate(s.array(data.get("decisions"), "/decisions")):
        at = f"/decisions/{index}"
        if not s.object(row, at, ("id", "status", "found", "citations", "asked", "options", "recommended", "changes"),
                        (*ANSWER_FIELDS[1:], "reason", "history", "stale_state_for", *BANK_FIELDS)):
            continue
        if s.string(row.get("id"), f"{at}/id"):
            id_ = row["id"]
            if not (id_ in bank or SCAN_ID.fullmatch(id_)):
                s.fault(f"{at}/id", "expected a bank question ID or a scan question SQ-n")
            if id_ in seen:
                s.fault(f"{at}/id", f"duplicate decision id {id_}")
            seen.add(id_)
        status = row.get("status")
        s.choice(status, f"{at}/status", STATUSES)
        if not isinstance(row.get("found"), str):
            s.fault(f"{at}/found", "expected a string")
        base = bank.get(row.get("id"), row) if nonempty(row.get("id")) else row
        if stage == "decisions" or status in ("decided", "open", "not_applicable"):
            validate_finding(s, row, at)
        s.citations(row.get("citations"), f"{at}/citations", mode, required=(
            row.get("answered_by") == "scan" or (status == "not_applicable" and base.get("always_confirm"))
        ))
        s.string(row.get("asked"), f"{at}/asked")
        s.strings(row.get("changes"), f"{at}/changes")
        options = s.array(row.get("options"), f"{at}/options")
        keys = set()
        for option_index, option in enumerate(options):
            option_at = f"{at}/options/{option_index}"
            if s.object(option, option_at, ("key", "label", "cost"), ("requires_note",)):
                for key in ("key", "label", "cost"):
                    s.string(option.get(key), f"{option_at}/{key}")
                if "requires_note" in option:
                    s.boolean(option["requires_note"], f"{option_at}/requires_note")
                if nonempty(option.get("key")):
                    if option["key"] in keys:
                        s.fault(f"{option_at}/key", "duplicate option key")
                    keys.add(option["key"])
        if len(keys) < 2:
            s.fault(f"{at}/options", "at least two options")
        if not nonempty(row.get("recommended")) or row["recommended"] not in keys:
            s.fault(f"{at}/recommended", "recommendation must name an option")

        for key in ("family", "why", "reason", "complete_answer"):
            if key in row or (nonempty(row.get("id")) and SCAN_ID.fullmatch(row["id"]) and key in ("family", "why")):
                s.string(row.get(key), f"{at}/{key}")
        for key in ("blocking", "always_confirm", "scan_may_answer"):
            if key in row:
                s.boolean(row[key], f"{at}/{key}")
                if base is not row and row[key] is not base.get(key, False):
                    s.fault(f"{at}/{key}", "must match the question bank")
        if "sources" in row:
            s.strings(row["sources"], f"{at}/sources")
        if "stale_state_for" in row:
            field = f"{at}/stale_state_for"
            if not nonempty(row.get("id")) or not SCAN_ID.fullmatch(row["id"]):
                s.fault(field, "only scan questions can name reads here")
            action_ids = {action["id"] for action in inventory["actions"]} if inventory else None
            scope = s.strings(row["stale_state_for"], field)
            if not scope and isinstance(row["stale_state_for"], list):
                s.fault(field, "at least one inventory action")
            for position, id_ in enumerate(scope):
                if nonempty(id_) and action_ids is not None and id_ not in action_ids:
                    s.fault(pointer(field, position), "unknown inventory action")
        if status in ("decided", "open"):
            validate_answer(s, row, at)
            if status == "open" and row.get("answer") != UNKNOWN:
                s.fault(f"{at}/answer", f'expected "{UNKNOWN}" for an open decision')
            if status == "open" and "action_decisions" in row:
                s.fault(f"{at}/action_decisions", "an open answer cannot decide an action")
            if row.get("answered_by") == "scan":
                validate_scan_answer(s, row, base, at, mode)
            if status == "decided":
                policy_options = options if base is row else base["options"]
                option = next((item for item in policy_options if isinstance(item, dict)
                               and item.get("key") == row.get("answer")), None)
                if nonempty(row.get("id")) and row["id"] in BRANCH_QUESTIONS and option is None:
                    s.fault(f"{at}/answer", "choose a listed option for this bridge decision and put details in a note")
                if option and option.get("requires_note") and not nonempty(row.get("note")):
                    s.fault(f"{at}/note", "this option requires a note with the stakeholder's specifics")
                if row.get("answered_by") == "unavailable":
                    s.fault(f"{at}/answered_by", "an unavailable stakeholder can only leave a question open")
                if nonempty(row.get("id")) and (stage is not None or row["id"] == answer_id):
                    validate_action_answer(s, row, at, inventory)
        elif any(key in row for key in ANSWER_FIELDS[1:]):
            s.fault(at, "pending and not_applicable decisions cannot have a current answer")
        if status == "not_applicable":
            if "reason" not in row:
                s.fault(f"{at}/reason", "required")
            if base.get("blocking"):
                s.fault(f"{at}/status", "blocking questions cannot be not_applicable")

        for history_index, prior in enumerate(s.array(row.get("history", []), f"{at}/history")):
            history_at = f"{at}/history/{history_index}"
            if s.object(prior, history_at, ANSWER_FIELDS[:4], ANSWER_FIELDS[4:]):
                s.choice(prior.get("status"), f"{history_at}/status", ("decided", "open"))
                validate_answer(s, prior, history_at)


def blocking_ids(rows, bank):
    return [
        row["id"] for row in rows if row["status"] in ("pending", "open")
        and bank.get(row["id"], row).get("blocking", False)
    ]


def effectful_read_ids(inventory, enablement):
    if inventory is None or enablement is None or not isinstance(enablement.get("actions"), list):
        return set()
    open_reads = {
        row["id"] for row in enablement["actions"]
        if isinstance(row, dict) and row.get("mark") == "open_read" and nonempty(row.get("id"))
    }
    return {row["id"] for row in inventory["actions"] if row.get("read_side_effects") and row["id"] in open_reads}


def bridge_blocking_ids(rows, bank, effectful_reads):
    blocked = blocking_ids(rows, bank)
    if not effectful_reads or any(row["id"] == "OH-28" and row["status"] == "decided" for row in rows):
        return blocked

    stale_blockers = set()
    for action in effectful_reads:
        questions = [row for row in rows if action in row.get("stale_state_for", [])
                     and row["status"] != "not_applicable"]
        if not any(row["status"] == "decided" for row in questions):
            stale_blockers.update(row["id"] for row in questions)
            if not questions:
                stale_blockers.add("OH-28")
    return list(dict.fromkeys([*blocked, *sorted(stale_blockers)]))


def check_bank_coverage(checks, rows, bank, *, pending_allowed=False):
    recorded = {row["id"]: (index, row) for index, row in enumerate(rows)}
    for id_ in bank:
        if id_ not in recorded:
            checks.fault("decisions.json", "/decisions", f"missing required question {id_}")
        elif not pending_allowed and recorded[id_][1]["status"] == "pending":
            checks.fault("decisions.json", f"/decisions/{recorded[id_][0]}/status", f"pending question {id_}")


def validate_map(checks, data, inventory, rows, bank):
    s = Shape(checks, "map.json")
    if not s.object(data, "", ("map_version", "mode", "intent", "actions", "first_workflow", "blockers", "open_decisions")):
        return
    s.version(data.get("map_version"), "/map_version")
    if data.get("mode") != inventory["mode"]:
        s.fault("/mode", "must match inventory mode")
    intent = data.get("intent")
    if s.object(intent, "/intent", ("statement", "assistants", "confirmed_by")):
        s.string(intent.get("statement"), "/intent/statement")
        s.strings(intent.get("assistants"), "/intent/assistants")
        s.string(intent.get("confirmed_by"), "/intent/confirmed_by")

    actions = {row["id"]: row for row in inventory["actions"]}
    decisions = {row["id"]: row for row in rows}
    marks = Counter()
    for index, row in enumerate(s.array(data.get("actions"), "/actions")):
        at = f"/actions/{index}"
        if not s.object(row, at, ("id", "mark", "reason", "decisions"), ("who", "notes")):
            continue
        action = None
        if s.string(row.get("id"), f"{at}/id"):
            marks[row["id"]] += 1
            action = actions.get(row["id"])
            if action is None:
                s.fault(f"{at}/id", "unknown inventory action")
        mark = row.get("mark")
        s.choice(mark, f"{at}/mark", MARKS)
        s.string(row.get("reason"), f"{at}/reason")
        for key in ("who", "notes"):
            if key in row:
                s.string(row[key], f"{at}/{key}")
        refs = s.strings(row.get("decisions"), f"{at}/decisions")
        if not refs:
            s.fault(f"{at}/decisions", "at least one decision or scan citation")
        stakeholder = False
        named = False
        for ref_index, ref in enumerate(refs):
            if not nonempty(ref) or ref == "scan":
                continue
            field = f"{at}/decisions/{ref_index}"
            decision = decisions.get(ref)
            if decision is None:
                s.fault(field, f"unknown decision {ref}")
                continue
            if decision["status"] != "decided":
                s.fault(field, f"{ref} must be decided")
                continue
            if decision["answered_by"] == "scan":
                continue
            stakeholder = True
            if action:
                assigned = decision.get("action_decisions", {}).get(action["id"])
                if assigned is not None and assigned != mark:
                    s.fault(field, f"{ref} records {assigned} for {action['id']}")
                elif ref in ACTION_QUESTIONS and assigned is None:
                    s.fault(field, f"{ref} does not name {action['id']}")
                named |= assigned == mark
        if action:
            writes = bool(action["changes"] or action["money"] != "none")
            if mark in ("open_read", "needs_approval"):
                for id_ in ACTION_QUESTIONS:
                    decision = decisions.get(id_, {})
                    assigned = decision.get("action_decisions", {}).get(action["id"])
                    if id_ not in refs and assigned is not None and assigned != mark:
                        s.fault(f"{at}/mark", f"{id_} records {assigned} for {action['id']}")
                if not named:
                    s.fault(f"{at}/mark", f"{mark} requires a stakeholder decision naming {action['id']}")
            if mark == "open_read":
                if writes:
                    s.fault(f"{at}/mark", "open_read cannot change records or move money")
                if action["who"] != "signed-in customer":
                    s.fault(f"{at}/mark", "open_read is for a signed-in customer's own records")
                if not stakeholder:
                    s.fault(f"{at}/mark", "open_read requires a stakeholder decision")
            if inventory["mode"] == "docs" and writes and mark != "hand_off" and not named:
                s.fault(f"{at}/mark", "documentation-only writes default to hand_off")
    for id_ in actions:
        if marks[id_] != 1:
            s.fault("/actions", f"expected exactly one mark for {id_}")

    flow = data.get("first_workflow")
    if flow is not None or (actions and not data.get("blockers")):
        if s.object(flow, "/first_workflow", ("action", "why")):
            if s.string(flow.get("action"), "/first_workflow/action") and flow["action"] not in actions:
                s.fault("/first_workflow/action", "unknown inventory action")
            s.string(flow.get("why"), "/first_workflow/why")

    blocker_sources = set()
    for index, row in enumerate(s.array(data.get("blockers"), "/blockers")):
        at = f"/blockers/{index}"
        if s.object(row, at, ("gap", "from", "stops")):
            for key in ("gap", "from", "stops"):
                s.string(row.get(key), f"{at}/{key}")
            if nonempty(row.get("from")):
                if row["from"] not in decisions and row["from"] != "scan":
                    s.fault(f"{at}/from", "unknown decision")
                blocker_sources.add(row["from"])
    open_rows = [row for row in rows if row["status"] == "open"]
    for id_ in blocking_ids(open_rows, bank):
        if id_ not in blocker_sources:
            s.fault("/blockers", f"missing open blocking decision {id_}")

    opened = s.strings(data.get("open_decisions"), "/open_decisions")
    expected = {row["id"] for row in rows if row["status"] == "open"}
    if len(opened) != len(expected) or {item for item in opened if nonempty(item)} != expected:
        s.fault("/open_decisions", "must list each open decision exactly once")


def validate_bridge(checks, data, enablement, rows, bank, effectful_reads):
    s = Shape(checks, "bridge.json")
    if not s.object(data, "", ("bridge_version", "business", "implementation", "signin", "calls", "operations",
                                "open_operation", "limits", "withdrawal", "not_built", "open_blocking")):
        return
    s.version(data.get("bridge_version"), "/bridge_version")
    business = data.get("business")
    if s.object(business, "/business", ("name", "test_business")):
        s.string(business.get("name"), "/business/name")
        s.boolean(business.get("test_business"), "/business/test_business")
    s.choice(data.get("implementation"), "/implementation", ("in_app", "adapter"))
    if enablement and enablement["mode"] == "docs" and data.get("implementation") != "adapter":
        s.fault("/implementation", "documentation-only mode requires adapter")

    methods = []
    signin = data.get("signin")
    if s.object(signin, "/signin", ("methods", "identifier", "new_accounts")):
        methods = s.strings(signin.get("methods"), "/signin/methods")
        if not methods or len({item for item in methods if nonempty(item)}) != len(methods):
            s.fault("/signin/methods", "expected one or both sign-in methods without duplicates")
        for index, method in enumerate(methods):
            s.choice(method, f"/signin/methods/{index}", ("password", "email_code"))
        identifier = signin.get("identifier")
        if s.object(identifier, "/signin/identifier", ("kind", "label")):
            s.choice(identifier.get("kind"), "/signin/identifier/kind", ("email", "username"))
            s.string(identifier.get("label"), "/signin/identifier/label")
        s.boolean(signin.get("new_accounts"), "/signin/new_accounts")

    required_calls = ["account"]
    if "password" in methods:
        required_calls.append("verify_password")
    if "email_code" in methods:
        required_calls.extend(("deliver_code", "resolve_customer"))
    calls = data.get("calls")
    if s.object(calls, "/calls", required_calls, CALLS):
        for key in CALLS:
            if key not in calls:
                continue
            call = calls[key]
            at = f"/calls/{key}"
            if s.object(call, at, ("status", "existing_code", "note")):
                s.choice(call.get("status"), f"{at}/status", ("exists", "to_add"))
                s.strings(call.get("existing_code"), f"{at}/existing_code")
                s.prose(call.get("note"), f"{at}/note")

    marks = {row["id"]: row["mark"] for row in enablement["actions"]} if enablement else None
    covered_reads = set()
    names = {"get_capabilities", "get_my_account"}
    operations = s.array(data.get("operations"), "/operations")
    if len(operations) > 6:
        s.fault("/operations", "expected at most six operations")
    for index, row in enumerate(operations):
        at = f"/operations/{index}"
        if not s.object(row, at, ("name", "path", "title", "description", "from_actions", "existing_code", "status"),
                        ("requirements",)):
            continue
        name = row.get("name")
        if s.string(name, f"{at}/name"):
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
                s.fault(f"{at}/name", "expected a unique lowercase operation name")
            names.add(name)
        path = row.get("path")
        if s.string(path, f"{at}/path") and not READ_PATH.fullmatch(path):
            s.fault(f"{at}/path", "expected /agent-bridge/customers/{customer_id}/<read>")
        for key in ("title", "description"):
            s.prose(row.get(key), f"{at}/{key}")
        s.strings(row.get("existing_code"), f"{at}/existing_code")
        requirements = s.array(row.get("requirements", []), f"{at}/requirements")
        for requirement_index, requirement in enumerate(requirements):
            s.prose(requirement, f"{at}/requirements/{requirement_index}")
        s.choice(row.get("status"), f"{at}/status", ("exists", "to_add"))
        refs = s.strings(row.get("from_actions"), f"{at}/from_actions")
        if not refs:
            s.fault(f"{at}/from_actions", "at least one inventory action")
        for ref_index, ref in enumerate(refs):
            if marks is not None and nonempty(ref) and marks.get(ref) != "open_read":
                s.fault(f"{at}/from_actions/{ref_index}", f"{ref} must be marked open_read")
            if nonempty(ref) and ref in effectful_reads:
                covered_reads.add(ref)
                if len(requirements) < 2:
                    s.fault(f"{at}/requirements",
                            f"describe the read-only replacement for {ref} and its stale state in at least two entries")
    for id_ in sorted(effectful_reads - covered_reads):
        s.fault("/operations", f"{id_} needs a read-only operation with requirements for its side effects")

    s.boolean(data.get("open_operation"), "/open_operation")
    limits = data.get("limits")
    if s.object(limits, "/limits", ("signed", "unsigned")):
        for key in ("signed", "unsigned"):
            limit = limits.get(key)
            if type(limit) not in (int, float) or not 30 <= limit <= 120 or limit % 1:
                s.fault(f"/limits/{key}", "expected an integer from 30 to 120")
    withdrawal = data.get("withdrawal")
    if s.object(withdrawal, "/withdrawal", ("revoke_on",)):
        s.strings(withdrawal.get("revoke_on"), "/withdrawal/revoke_on")
    not_built = Counter()
    for index, row in enumerate(s.array(data.get("not_built"), "/not_built")):
        at = f"/not_built/{index}"
        if s.object(row, at, ("action", "mark", "why")):
            if s.string(row.get("action"), f"{at}/action"):
                not_built[row["action"]] += 1
            s.choice(row.get("mark"), f"{at}/mark", ("needs_approval",))
            s.prose(row.get("why"), f"{at}/why")
    if marks is not None and not_built != Counter(action for action, mark in marks.items() if mark == "needs_approval"):
        s.fault("/not_built", "must list each action marked needs_approval exactly once")
    blockers = s.strings(data.get("open_blocking"), "/open_blocking")
    expected = bridge_blocking_ids(rows, bank, effectful_reads) if rows is not None else None
    if expected is not None and blockers != expected:
        s.fault("/open_blocking", "must equal open blocking decisions and pending blocking decisions")
    statuses = {row["id"]: row["status"] for row in rows or []}
    for id_ in dict.fromkeys(item for item in [*(expected or []), *blockers] if nonempty(item)):
        status = statuses.get(id_, "open")
        if status == "decided":
            status = "open"
        s.fault("/open_blocking", f"blocked by {status} decision {id_}")
    for row in rows or []:
        if row["status"] == "decided":
            stop = STOP_CHOICES.get((row["id"], row["answer"]))
            if stop:
                s.fault("/signin/methods", f"signed-in bridge stopped by {row['id']}. {stop}")
    if "password" in methods and any(row["id"] == "OH-27" and row["status"] == "decided"
                                     and row["answer"] == "c" for row in rows or []):
        s.fault("/signin/methods", "case-sensitive identifiers cannot use password sign-in")


def load_inventory(directory, checks, root):
    name = "inventory.json"
    start = len(checks.errors)
    data = checks.read(directory, name)
    if data is not None:
        validate_inventory(checks, data, root)
    return data if len(checks.errors) == start else None


def load_decisions(directory, checks, inventory, bank, root, stage=None):
    name = "decisions.json"
    start = len(checks.errors)
    data = checks.read(directory, name)
    if data is not None:
        validate_decisions(checks, data, inventory, bank, root, stage=stage)
    return data if len(checks.errors) == start else None


def applicable_bank(bank, mode):
    return {id_: row for id_, row in bank.items() if not row.get("docs_only") or mode == "docs"}


def validate(directory, stage, bank, root, checks):
    inventory = load_inventory(directory, checks, root)
    if stage == "inventory":
        return
    if inventory is not None:
        bank = applicable_bank(bank, inventory["mode"])
    decisions = load_decisions(directory, checks, inventory, bank, root, stage)
    rows = decisions["decisions"] if decisions else None
    if stage == "decisions":
        if rows is not None:
            check_bank_coverage(checks, rows, bank, pending_allowed=True)
        return
    enablement = checks.read(directory, "map.json")
    start = len(checks.errors)
    if enablement is not None and inventory is not None and rows is not None:
        validate_map(checks, enablement, inventory, rows, bank)
    if stage == "map":
        return
    valid_map = enablement if inventory is not None and rows is not None and len(checks.errors) == start else None
    if rows is not None:
        check_bank_coverage(checks, rows, bank)
    bridge = checks.read(directory, "bridge.json")
    if bridge is not None:
        validate_bridge(checks, bridge, valid_map, rows, bank, effectful_read_ids(inventory, enablement))


def init(directory, mode, checks):
    files = {
        "inventory.json": {
            "inventory_version": 1, "mode": mode, "read_at": "",
            "signin": {
                "identifier": "", "method": "", "where": [],
                "can_grant_limited_access": False, "customer_id_field": "",
            },
            "actions": [],
        },
        "decisions.json": {"decisions": []},
        "map.json": {
            "map_version": 1, "mode": mode,
            "intent": {"statement": "", "assistants": [], "confirmed_by": ""},
            "actions": [], "first_workflow": None, "blockers": [], "open_decisions": [],
        },
        "bridge.json": {
            "bridge_version": 1, "business": {"name": "", "test_business": False},
            "implementation": "adapter" if mode == "docs" else "in_app",
            "signin": {"methods": [], "identifier": {"kind": "", "label": ""}, "new_accounts": False},
            "calls": {}, "operations": [], "open_operation": False,
            "limits": {"signed": 60, "unsigned": 120}, "withdrawal": {"revoke_on": []},
            "not_built": [], "open_blocking": [],
        },
    }
    for name in [*files, "intent.md"]:
        path = directory / name
        if path.exists() or path.is_symlink():
            checks.fault(name, "", "already exists")
    if checks.errors:
        return
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        write_json(directory / name, data)
    atomic_write(directory / "intent.md", (
        "# Intent\n\n## What should a customer's assistant be able to do?\n\n"
        "## Which assistants do your customers use?\n\n## What must never happen?\n"
    ))


def queue(directory, decisions, inventory, bank, checks):
    rows = decisions["decisions"]
    existing = {row["id"] for row in rows}
    for id_, question in bank.items():
        if id_ in existing:
            continue
        row = {
            "id": id_, "status": "pending", "found": "", "citations": [],
            "asked": question["question"],
        }
        for key in ("options", "recommended", "changes", *BANK_FIELDS):
            if key in question:
                row[key] = question[key]
        if inventory["mode"] == "docs" and id_ == "OH-05":
            row["recommended"] = "b"
            row["why"] = (
                "Use a typed email code if the documented interface can look up a customer by email. "
                "Confirm how the address is stored and matched."
            )
        rows.append(row)
    sync_open_decisions(directory, rows, bank, inventory, checks)
    if not checks.errors and len(rows) != len(existing):
        write_json(directory / "decisions.json", decisions)


def next_pending(rows, bank):
    def priority(row):
        return {"OH-01": 0, "OH-03": 1, "OH-04": 2}.get(
            row["id"], 3 if bank.get(row["id"], row).get("blocking") else 4
        )

    return min((row for row in rows if row["status"] == "pending"), key=priority, default=None)


def print_next(rows, bank, inventory, checks):
    row = next_pending(rows, bank)
    if row is None:
        check_bank_coverage(checks, rows, bank)
        if not checks.errors:
            print("none pending")
        return
    base = bank.get(row["id"], row)
    validate_finding(Shape(checks, "decisions.json"), row, f"/decisions/{rows.index(row)}")
    if checks.errors:
        return

    def single_line(value):
        return " ".join(value.splitlines())

    print(f"{row['id']}  {single_line(row.get('family', base['family']))}")
    print(f"Found:     {single_line(row['found'])}")
    if row["citations"]:
        print("Sources:   " + ", ".join(row["citations"]))
    print(f"Question:  {single_line(row['asked'])}")
    for option in row["options"]:
        note = "   Details required." if option.get("requires_note") else ""
        print(f"  {single_line(option['key'])}) {single_line(option['label'])}   Cost: {single_line(option['cost'])}{note}")
    print(f"Recommend: {single_line(row['recommended'])}, {single_line(row.get('why', base['why']))}")
    complete_answer = row.get("complete_answer", base.get("complete_answer"))
    if complete_answer:
        print(f"A complete answer: {single_line(complete_answer)}")
    if row["id"] in ACTION_QUESTIONS:
        candidates = action_candidates(row["id"], inventory["actions"])
        if candidates:
            print("Record one --action ID=MARK for each candidate (" + ", ".join(MARKS) + "):")
            for action in candidates:
                print(f"  {action['id']}  {single_line(action['action'])}")
        else:
            print("No candidate actions in the inventory.")
        if inventory["mode"] == "docs":
            print("Ask what each call changes. Use --note to record its confirmed effects or that it is read-only.")
    print('Or answer: "don\'t know yet" (recorded as open; nothing is assumed).')


def sync_open_decisions(directory, rows, bank, inventory, checks):
    opened = [row["id"] for row in rows if row["status"] == "open"]
    blocked = blocking_ids(rows, bank)
    map_path = directory / "map.json"
    bridge_path = directory / "bridge.json"
    enablement = checks.read(directory, map_path.name)
    bridge = checks.read(directory, bridge_path.name)
    if enablement is not None and not isinstance(enablement.get("blockers"), list):
        checks.fault(map_path.name, "/blockers", "expected an array of blockers")
    if checks.errors:
        return

    # Remove only the standard entries the tool adds when a decision is opened.
    # A hand-authored blocker may still describe a gap after the question is answered.
    blocking_rows = [row for row in rows if row["id"] in blocked or row["id"] in STOPPERS
                     or bank.get(row["id"], row).get("blocking")]
    generated = []
    for row in blocking_rows:
        id_ = row["id"]
        gap, stops = STOPPERS.get(id_, (row["asked"], "Completing the bridge spec"))
        generated.append({"gap": gap, "from": id_, "stops": stops})
    blockers = [
        blocker for blocker in enablement["blockers"]
        if blocker not in generated or blocker["from"] in opened
    ]
    for blocker in generated:
        if blocker["from"] in opened and not any(
            isinstance(existing, dict) and existing.get("from") == blocker["from"] for existing in blockers
        ):
            blockers.append(blocker)
    if enablement.get("open_decisions") != opened or enablement["blockers"] != blockers:
        enablement["open_decisions"] = opened
        enablement["blockers"] = blockers
        write_json(map_path, enablement)
    bridge_blocked = bridge_blocking_ids(rows, bank, effectful_read_ids(inventory, enablement))
    if bridge.get("open_blocking") != bridge_blocked:
        bridge["open_blocking"] = bridge_blocked
        write_json(bridge_path, bridge)


def answer(directory, decisions, args, bank, inventory, root, checks):
    rows = decisions["decisions"]
    row = next((row for row in rows if row["id"] == args.id), None)
    shape = Shape(checks, "decisions.json")
    if row is None:
        shape.fault("/decisions", f"unknown decision {args.id}")
        return
    at = f"/decisions/{rows.index(row)}"
    validate_finding(shape, row, at)
    if args.by != "scan" and row["status"] == "pending":
        pending = next_pending(rows, bank)
        if row != pending:
            shape.fault(f"{at}/id", f"record the answer to {pending['id']} first")
    if args.choice is not None and args.choice not in {option["key"] for option in row["options"]}:
        shape.fault(f"{at}/answer", f"unknown option {args.choice}")
    if args.text is not None:
        shape.string(args.text, f"{at}/answer")
    shape.string(args.by, f"{at}/answered_by")
    assignments = {}
    for item in args.action:
        id_, sep, mark = item.partition("=")
        field = f"{at}/action_decisions"
        if not sep or not id_ or mark not in MARKS:
            shape.fault(field, "expected --action ID=MARK with a valid mark")
        elif id_ in assignments:
            shape.fault(pointer(field, id_), "action was assigned more than once")
        else:
            assignments[id_] = mark
    if checks.errors:
        return

    if row["status"] in ("decided", "open"):
        row.setdefault("history", []).append({
            key: row[key] for key in ANSWER_FIELDS if key in row
        })
    for key in ("reason", "note", "action_decisions"):
        row.pop(key, None)
    row.update(
        status="open" if args.open else "decided",
        answer=UNKNOWN if args.open else args.choice if args.choice is not None else args.text,
        answered_by=args.by,
        at=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )
    if args.note is not None:
        row["note"] = args.note
    if assignments:
        row["action_decisions"] = assignments
    validate_decisions(checks, decisions, inventory, bank, root, answer_id=args.id)
    if checks.errors:
        return
    sync_open_decisions(directory, rows, bank, inventory, checks)
    if not checks.errors:
        write_json(directory / "decisions.json", decisions)


def markdown(value):
    text = str(value).replace("\\", "\\\\").replace("\r", "").replace("\n", " ")
    return re.sub(r"([<>&`*\[\]])", r"\\\1", text)


def report_rows(checks, files, name, key):
    rows = files[name].get(key, [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        checks.fault(f"{name}.json", f"/{key}", "expected an array of objects")
        return []
    return rows


def report_section(lines, heading, entries, empty):
    lines.extend((f"## {heading}", ""))
    lines.extend(entries or [empty])
    lines.append("")


def decision_summary(row):
    question = f"**{markdown(row.get('id', ''))}** {markdown(row.get('asked', ''))}"
    status = row.get("status")
    if status == "pending":
        answer = "Awaiting interview."
    elif status == "not_applicable":
        answer = "Not applicable. " + markdown(row.get("reason", ""))
    else:
        answer = row.get("answer", "")
        options = row.get("options")
        for option in options if isinstance(options, list) else []:
            if isinstance(option, dict) and option.get("key") == answer:
                answer = option.get("label", answer)
                break
        answer = markdown(answer)
    source = markdown(row.get("answered_by", "")) if status == "decided" else "open"
    label = f"Answer ({source})" if source and status != "not_applicable" else "Outcome"
    note = f" — {markdown(row['note'])}" if row.get("note") else ""
    finding = " ".join(str(row.get("found", "")).split())
    finding_line = f"\n  - Scan finding — {markdown(finding)}" if finding else ""
    return f"- {question}\n  - {label} — {answer}{note}{finding_line}"


def render(directory, checks):
    files = {}
    for name in STAGES:
        filename = f"{name}.json"
        data = checks.read(directory, filename)
        if data is not None:
            files[name] = data
    if checks.errors:
        return

    owners = report_rows(checks, files, "decisions", "decisions")
    actions = {row["id"]: row for row in report_rows(checks, files, "inventory", "actions") if nonempty(row.get("id"))}
    marks = report_rows(checks, files, "map", "actions")
    blockers = report_rows(checks, files, "map", "blockers")
    operations = report_rows(checks, files, "bridge", "operations")
    if checks.errors:
        return

    lines = ["# Office hours", ""]
    if files["inventory"].get("mode") == "docs":
        lines[:0] = [DOCS_BANNER, ""]
    report_section(lines, "Blockers", [
        f"- **{markdown(row.get('from', ''))}** {markdown(row.get('gap', ''))}. Stops {markdown(row.get('stops', ''))}."
        for row in blockers
    ], "None recorded.")
    report_section(lines, "Open decisions", [
        decision_summary(row) for row in owners if row.get("status") in ("pending", "open")
    ], "None recorded.")
    enablement = files["map"]
    intent = enablement.get("intent") or {}
    flow = enablement.get("first_workflow") or {}
    if intent.get("statement"):
        lines.extend(("## Intent", "", markdown(intent["statement"]), ""))
    if flow:
        id_ = flow.get("action")
        action = actions.get(id_, {}).get("action", id_)
        lines.extend(("## First workflow", "", f"**{markdown(action)}**. {markdown(flow.get('why', ''))}", ""))
    labels = ("Open for reading", "Needs approval", "Hand off", "Not offered")
    lines.extend(("## Enablement map", ""))
    for mark, label in zip(MARKS, labels):
        rows = [row for row in marks if row.get("mark") == mark]
        if rows:
            lines.extend((f"### {label}", ""))
            for row in rows:
                id_ = row.get("id", "")
                action = actions.get(id_, {}).get("action", "Unnamed action")
                reason = markdown(row.get("reason", ""))
                note = f" {markdown(row['notes'])}" if row.get("notes") else ""
                lines.append(f"- **{markdown(id_)} — {markdown(action)}**. {reason}{note}")
            lines.append("")
    report_section(lines, "Answers", [
        decision_summary(row) for row in owners if row.get("status") in ("decided", "not_applicable")
    ], "None recorded.")
    bridge_entries = []
    for row in operations:
        bridge_entries.append(
            f"- **{markdown(row.get('title', 'Read'))}** (`{markdown(row.get('name', ''))}`). "
            f"{markdown(row.get('description', ''))}"
        )
        bridge_entries.extend(f"  - {markdown(item)}" for item in row.get("requirements", []))
    report_section(lines, "Bridge reads", bridge_entries, "No additional reads proposed.")
    atomic_write(directory / "OFFICE-HOURS.md", "\n".join(lines))


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "validate", "queue", "next", "answer", "render"):
        command = commands.add_parser(name)
        command.add_argument("directory", type=Path, metavar="DIR")
        if name in ("validate", "queue", "next", "answer"):
            command.add_argument("--business-root", type=Path, metavar="PATH",
                                 help="code citation root (default: the parent directory of DIR)")
        if name == "init":
            command.add_argument("--mode", choices=MODES, required=True)
        elif name == "validate":
            command.add_argument("--stage", choices=STAGES, default="bridge")
        elif name == "answer":
            command.add_argument("id", metavar="ID")
            choice = command.add_mutually_exclusive_group(required=True)
            choice.add_argument("--choice")
            choice.add_argument("--text")
            choice.add_argument("--open", action="store_true")
            command.add_argument("--by", required=True)
            command.add_argument("--note")
            command.add_argument("--action", action="append", default=[], metavar="ID=MARK")
    build_cmd = commands.add_parser("build-profile")
    build_cmd.add_argument("directory", type=Path, metavar="DIR")
    build_cmd.add_argument("--approvals", type=Path, metavar="PATH",
                           help="explicit merchant disclosure-approvals.json (default: DIR/disclosure-approvals.json)")
    build_cmd.add_argument("--out", type=Path, metavar="PATH",
                           help="output capability-profile.json path (default: DIR/capability-profile.json)")
    build_cmd.add_argument("--business-root", type=Path, metavar="PATH",
                           help="code citation root (default: the parent directory of DIR)")

    val_profile_cmd = commands.add_parser("validate-profile")
    val_profile_cmd.add_argument("path", type=Path, metavar="PATH")
    val_profile_cmd.add_argument("--public", action="store_true",
                                 help="enforce strict fail-closed public capability profile rules")
    val_profile_cmd.add_argument("--verification-result", type=Path, metavar="PATH",
                                 help="optional external verification-result.json bound to this profile")

    export_cmd = commands.add_parser("export-profile")
    export_cmd.add_argument("directory", type=Path, metavar="DIR")
    export_cmd.add_argument("--profile", type=Path, metavar="PATH",
                            help="optional cached capability-profile.json (verified for exact agreement with rebuilt profile)")
    export_cmd.add_argument("--approvals", type=Path, metavar="PATH",
                            help="explicit merchant disclosure-approvals.json (default: DIR/disclosure-approvals.json)")
    export_cmd.add_argument("--desk-poppy", type=Path, metavar="PATH",
                            help="optional ACT desk /.well-known/poppy.json snapshot for reconciliation")
    export_cmd.add_argument("--verification-result", type=Path, metavar="PATH",
                            help="optional external verification-result.json bound to this profile")
    export_cmd.add_argument("--out-dir", type=Path, metavar="DIR",
                            help="directory for exported files (default: DIR/exports)")
    export_cmd.add_argument("--business-root", type=Path, metavar="PATH",
                            help="code citation root (default: the parent directory of DIR)")

    val_ver_cmd = commands.add_parser("validate-verification")
    val_ver_cmd.add_argument("path", type=Path, metavar="PATH")
    return parser.parse_args()


def _load_profile_module():
    import importlib.util
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    cached = sys.modules.get("act_capability_profile")
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location("act_capability_profile", HERE / "profile.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load capability profile module from {HERE / 'profile.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["act_capability_profile"] = module
    spec.loader.exec_module(module)
    return module


def main():
    args = parse_args()
    checks = Checks()
    try:
        if args.command == "build-profile":
            cp = _load_profile_module()
            directory = args.directory
            bank = {row["id"]: row for row in read_json(HERE / "questions.json")}
            root = (args.business_root or directory.absolute().parent).resolve()
            validate(directory, "map", bank, root, checks)
            if not checks.errors:
                profile_doc, _notes = cp.build_capability_profile(directory, approvals_path=args.approvals)
                for err in cp.validate_capability_profile(profile_doc, public=False):
                    checks.fault("capability-profile.json", "", err)
                if not checks.errors:
                    out_path = args.out or (directory / "capability-profile.json")
                    cp.atomic_write_text(out_path, cp.canonical_json(profile_doc))
        elif args.command == "validate-profile":
            cp = _load_profile_module()
            data = cp.read_json_strict(args.path)
            verification_result = (
                cp.read_json_strict(args.verification_result)
                if args.verification_result is not None
                else None
            )
            for err in cp.validate_capability_profile(
                data, public=args.public, verification_result=verification_result
            ):
                checks.fault(args.path.name, "", err)
        elif args.command == "export-profile":
            cp = _load_profile_module()
            directory = args.directory
            bank = {row["id"]: row for row in read_json(HERE / "questions.json")}
            root = (args.business_root or directory.absolute().parent).resolve()
            validate(directory, "map", bank, root, checks)
            verification_result = (
                cp.read_json_strict(args.verification_result)
                if args.verification_result is not None
                else None
            )
            fresh_profile = None
            build_audit = None
            if not checks.errors:
                fresh_profile, _notes, build_audit = cp.build_capability_profile_with_audit(
                    directory, approvals_path=args.approvals
                )
                for err in cp.validate_capability_profile(
                    fresh_profile, public=False, verification_result=verification_result
                ):
                    checks.fault("capability-profile.json", "", err)
            if not checks.errors and args.profile is not None:
                cached_profile = cp.read_json_strict(args.profile)
                for err in cp.validate_capability_profile(
                    cached_profile, public=False, verification_result=verification_result
                ):
                    checks.fault(args.profile.name, "", err)
                if not checks.errors and cp.canonical_json(cached_profile) != cp.canonical_json(fresh_profile):
                    checks.fault(
                        args.profile.name,
                        "",
                        "cached profile does not match current validated inputs and disclosure approvals; "
                        "rebuild the profile before exporting",
                    )
            if not checks.errors and fresh_profile is not None:
                desk_poppy = None
                desk_poppy_sha256 = None
                if args.desk_poppy is not None:
                    desk_poppy_sha256 = cp.sha256_bytes(args.desk_poppy.read_bytes())
                    desk_poppy = cp.read_json_strict(args.desk_poppy)
                bundle = cp.export_capability_profile(
                    fresh_profile,
                    desk_poppy=desk_poppy,
                    desk_poppy_sha256=desk_poppy_sha256,
                    build_audit=build_audit,
                    verification_result=verification_result,
                )
                out_dir = args.out_dir or (directory / "exports")
                cp.write_export_bundle(out_dir, bundle)
        elif args.command == "validate-verification":
            cp = _load_profile_module()
            data = cp.read_json_strict(args.path)
            for err in cp.validate_verification_result(data):
                checks.fault(args.path.name, "", err)
        elif args.command == "init":
            init(args.directory, args.mode, checks)
        elif args.command == "render":
            render(args.directory, checks)
        else:
            directory = args.directory
            bank = {row["id"]: row for row in read_json(HERE / "questions.json")}
            root = (args.business_root or directory.absolute().parent).resolve()
            if args.command == "validate":
                validate(directory, args.stage, bank, root, checks)
            else:
                inventory = load_inventory(directory, checks, root)
                if inventory is not None:
                    mode = inventory["mode"]
                    bank = applicable_bank(bank, mode)
                    decisions = load_decisions(directory, checks, inventory, bank, root)
                    if decisions is not None:
                        if args.command == "queue":
                            queue(directory, decisions, inventory, bank, checks)
                        elif args.command == "next":
                            print_next(decisions["decisions"], bank, inventory, checks)
                        else:
                            answer(directory, decisions, args, bank, inventory, root, checks)
    except (OSError, ValueError) as error:
        path = getattr(error, "filename", None)
        checks.fault(Path(path).name if path else "oh.py", "", str(error))
    for fault in checks.errors:
        print(fault, file=sys.stderr)
    return 1 if checks.errors else 0


if __name__ == "__main__":
    sys.exit(main())
