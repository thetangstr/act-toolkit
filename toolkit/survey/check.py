"""Read and check the evidence for a business survey."""

import argparse
from collections.abc import Callable
from collections import defaultdict, deque
from datetime import date
from email.message import Message
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
from queue import Empty, Queue
import re
import sys
from threading import Thread
from time import monotonic
from unicodedata import category, normalize as unicode_normalize
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


STEPS = ("find", "choose", "availability", "price", "hold", "commit", "pay", "confirm", "change", "cancel", "after")
SECTIONS = ("1. For the owner", "2. What it offers", "3. What a customer does today",
            "4. The systems and the way in", "5. Sign-up, sign-in and who the customer is", "6. The rules",
            "7. What an assistant can do here today", "8. The front desk for this business", "9. The work",
            "10. How to check it", "11. Decisions for the owner", "12. Not found and not checked")
CHECK_PARTS = ("Outcomes", "Where the truth is kept", "Access a test needs", "Test payments")
KNOWN = ("public page", "own account", "code", "owner", "inferred", "not found")
DEPTHS = ("outside", "with the owner", "with the code")
RUNS_ON = ("a vendor's system", "its own code", "no system", "cannot tell")
LEVELS = ("findable", "answerable", "requestable", "bookable")
STANDINGS = ("seen working", "seen not working", "cannot tell from outside")
HEADINGS = ("onboarded", "workflows", "transact")
OUTCOMES = ("success", "not available", "change", "cancel", "repeated request", "payment")
VENDOR_WORKFLOWS = ("read availability", "create", "change", "cancel", "payment", "refund")
SUPPORT = ("yes", "no", "not found", "vendor checkout only", "staff only")
APPS = ("ChatGPT", "Claude", "Gemini", "Muse")
FORBIDDEN_ASKS = ("password", "card number", "login details", "customer list", "customer records",
                  "api key", "secret key", "private key", "access token")
_FOUND_KINDS = ("public page", "own account", "code", "owner")
_CREDENTIAL_PARAMETERS = {"key", "api_key", "apikey", "token", "access_token", "secret",
                          "password", "sig", "signature", "x-amz-signature", "x-amz-credential",
                          "x-goog-signature", "x-goog-credential"}


def read_findings(path: Path) -> tuple[dict[str, dict], list[str]]:
    """Return the findings lookup and diagnostics from reading rows."""
    return _read_findings(path, check_fields=False)


def read_checked_findings(path: Path) -> tuple[dict[str, dict], list[str]]:
    """Return the findings lookup and all row diagnostics in file order."""
    return _read_findings(path, check_fields=True)


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"{token} is not a JSON constant")


def _read_findings(path: Path, *, check_fields: bool) -> tuple[dict[str, dict], list[str]]:
    findings = {}
    rows = []
    with path.open("rb") as source:
        for line_number, raw_line in enumerate(source, start=1):
            location = f"findings.jsonl:{line_number}"
            try:
                line = raw_line.decode("utf-8-sig" if line_number == 1 else "utf-8")
                if not line.strip():
                    continue
                finding = json.loads(line, parse_constant=_reject_json_constant)
            except ValueError:
                rows.append((location, None, "not JSON"))
                continue
            if not isinstance(finding, dict):
                rows.append((location, None, "not JSON"))
                continue

            finding_id = finding.get("id")
            problem = None
            if not isinstance(finding_id, str) or not re.fullmatch(r"F[0-9]+", finding_id):
                if isinstance(finding_id, str):
                    location = "".join(
                        char if char.isprintable() else repr(char)[1:-1]
                        for char in _redact_secrets(finding_id)
                    )
                elif "id" in finding:
                    location = _redact_secrets(json.dumps(finding_id))
                problem = "id must be F and a number"
            else:
                location = finding_id
                if finding_id in findings:
                    problem = "id used twice"
                else:
                    findings[finding_id] = finding
            if check_fields or problem:
                rows.append((location, finding, problem))

    problems = []
    grounded = _grounded_ids(findings)
    for location, finding, problem in rows:
        if problem:
            problems.append(f"{location}: {problem}")
        if finding is not None:
            problems.extend(_check_finding(location, finding, grounded))
    return findings, problems


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_page_address(value: object) -> bool:
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        return False
    try:
        address = urlsplit(value)
        host = address.hostname
        _ = address.port  # Accessing the port validates it.
    except ValueError:
        return False
    return bool(host) and not any(char.isspace() for char in host)


def _has_url_credentials(url: str) -> bool:
    address = urlsplit(url)
    return address.username is not None or any(
        name.casefold() in _CREDENTIAL_PARAMETERS
        for name, _ in parse_qsl(address.query, keep_blank_values=True)
    )


def _is_code_location(value: object) -> bool:
    if not isinstance(value, str):
        return False
    path, _, line = value.rpartition(":")
    return (
        _has_text(path)
        and not Path(path).is_absolute()
        and "\x00" not in path
        and re.fullmatch(r"0*[1-9][0-9]*", line) is not None
    )


def _source_ids(finding: dict) -> set[str]:
    sources = finding.get("from")
    if isinstance(sources, list) and all(isinstance(source, str) for source in sources):
        return set(sources)
    return set()


def _grounded_ids(findings: dict[str, dict], source_kinds: tuple[str, ...] = _FOUND_KINDS) -> set[str]:
    grounded = set()
    pending_sources = {}
    dependents = defaultdict(list)
    for finding_id, finding in findings.items():
        known = finding.get("known")
        if known in source_kinds:
            grounded.add(finding_id)
        elif known == "inferred":
            sources = _source_ids(finding)
            if sources:
                pending_sources[finding_id] = sources
                for source in sources:
                    dependents[source].append(finding_id)

    # Only inferences whose sources all resolve to found evidence join the queue.
    ready = deque(grounded)
    while ready:
        source = ready.popleft()
        for dependent in dependents.get(source, ()):
            pending_sources[dependent].remove(source)
            if not pending_sources[dependent]:
                grounded.add(dependent)
                ready.append(dependent)
    return grounded


def check_findings(findings: dict[str, dict]) -> list[str]:
    problems = []
    grounded = _grounded_ids(findings)
    for finding_id, finding in findings.items():
        problems.extend(_check_finding(finding_id, finding, grounded))
    return problems


def _check_finding(finding_id: str, finding: dict, grounded: set[str]) -> list[str]:
    problems = []
    if not _has_text(finding.get("claim")):
        problems.append(f"{finding_id}: claim is empty")
    known = finding.get("known")
    if known not in KNOWN:
        problems.append(f"{finding_id}: known must be one of: {', '.join(KNOWN)}")
    if not _is_date(finding.get("read")):
        problems.append(f"{finding_id}: read must be a date like 2026-12-01")
    where = finding.get("where")
    if known == "public page":
        for field in ("where", "href"):
            if field == "href" and field not in finding:
                continue
            address = finding.get(field)
            if not _is_page_address(address):
                problems.append(f"{finding_id}: public page needs {field}: an http or https address")
            elif _has_url_credentials(address):
                problems.append(f"{finding_id}: {field} looks like it holds a credential")
    if known == "code" and not _is_code_location(where):
        problems.append(f"{finding_id}: code needs where: path:line")
    if known in ("public page", "code"):
        quote = finding.get("quote")
        if not isinstance(quote, str) or len(quote) > 300 or not _normalize_text(quote):
            problems.append(f"{finding_id}: needs quote: the exact words, at most 300 characters")
    if known == "public page" and "rendered" in finding and finding["rendered"] is not True:
        problems.append(f"{finding_id}: rendered must be true when given")
    if known == "own account" and not _has_text(where):
        problems.append(f"{finding_id}: own account needs where: the screen and the setting")
    if known == "owner" and not _has_text(where):
        problems.append(f"{finding_id}: owner needs where: who said it")
    if known == "inferred":
        sources = _source_ids(finding)
        if not sources or not sources <= grounded:
            problems.append(f"{finding_id}: inferred needs from: findings that exist and were found")
    if known == "not found" and not _has_text(finding.get("looked")):
        problems.append(f"{finding_id}: not found needs looked: where you looked")
    if known in ("inferred", "not found") and ("where" in finding or "quote" in finding):
        problems.append(f"{finding_id}: where and quote are not allowed here")
    return problems


_FINDING_ID = re.compile(r"\bF[0-9]+\b")
_CITATION_LIST = r"F[0-9]+(?:(?:[ \t]*[,;][ \t]*|[ \t]+)F[0-9]+)*"
_CITATIONS = re.compile(rf"\[[ \t]*{_CITATION_LIST}[ \t]*\]")
_CITATIONS_WITH_BARE = re.compile(rf"\A[ \t]*{_CITATION_LIST}[ \t]*\Z|{_CITATIONS.pattern}")
_PIPE_BLOCK = re.compile(r"(?m)(?:^[ \t]*\|[^\n]*(?:\n|$))+")
_JOURNEY_COLUMNS = ("Step", "Today", "Customer supplies", "System", "Rule", "Person", "Time", "Findings")
_OUTCOME_COLUMNS = ("Job", "Outcome", "Expected", "Requested looks like", "Confirmed looks like", "Findings")
_VENDOR_COLUMNS = ("Workflow", "The vendor's system", "Findings")
_EMPTY_CELLS = ("", "-", "...", "tbd", "?")
_OWNER = re.compile(r"\bowner\b", re.I)
_OWNER_ACTION = re.compile(
    r"\b(?:grants|approves?|confirms?|provides|decides|answers|arranges|sets\s+up|signs?\s+off|"
    r"reviews?|agrees?|chooses?|will|must|needs\s+to)\b",
    re.I,
)
_DECISION_REFERENCE = re.compile(r"\bdecision\s+[0-9]+\b", re.I)
_GAP_WORDS = re.compile(
    r"\b(?:not\s+(?:found|documented|listed|available)|unknown|could\s+not|cannot|"
    r"no\s+(?:evidence|documented)|none\s+found)\b",
    re.I,
)
_NEGATION = re.compile(
    r"\b(?:not|no|never|cannot|can['’]t|isn['’]t|aren['’]t|won['’]t|doesn['’]t|without|outside|none)\b",
    re.I,
)
_IN_CHAT = re.compile(r"\bin(?:\s+|-)chat\b", re.I)
_PAYMENT_OR_REFUND = re.compile(r"\b(payment|refund)s?\b", re.I)
_CHECKOUT_OR_STAFF = re.compile(r"\b(?:checkout|staff)\b", re.I)
_UNBLOCKS_TASK = re.compile(r"task\s+[0-9]+", re.I)
_UNBLOCKS_TASKS = re.compile(r"tasks\s+[0-9]+(?:\s*,\s*[0-9]+)*(?:(?:\s*,\s*|\s+)and\s+[0-9]+)?", re.I)


def _split_headings(text: str, marker: str) -> tuple[str, list[tuple[str, str]]]:
    preamble, *parts = re.split(rf"(?m)^{marker} ([^\n]+)\n?", text)
    return preamble, [
        (heading.strip(), body.strip())
        for heading, body in zip(parts[::2], parts[1::2])
    ]


def _fields(text: str, prefix: str = "") -> dict[str, str]:
    return {
        match[1].strip().casefold(): match[2].strip()
        for match in re.finditer(rf"(?m)^{prefix}([^:\n]+):[ \t]*([^\n]*)$", text)
    }


def _tables(text: str):
    """Yield the header and rows of each pipe table in the report."""
    for block in _PIPE_BLOCK.findall(text):
        cells = []
        for line in block.splitlines():
            parts = re.split(r"(?<!\\)\|", line.strip())[1:]
            if parts[-1] == "":
                parts.pop()
            cells.append(tuple(part.strip() for part in parts))
        if len(cells) < 2:
            continue
        header, divider, *rows = cells
        if len(divider) == len(header) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in divider):
            yield tuple(cell.casefold() for cell in header), rows


def _rows(text: str, columns: tuple[str, ...]) -> list[tuple[str, ...]]:
    expected = tuple(column.casefold() for column in columns)
    return [
        row
        for header, rows in _tables(text)
        if header == expected
        for row in rows
    ]


def _cited_ids(text: str, *, allow_bare: bool = False) -> set[str]:
    """Read inline references and bare lists in Findings cells or a Resolves field."""
    pattern = _CITATIONS_WITH_BARE if allow_bare else _CITATIONS
    ids = {finding_id for citation in pattern.findall(text) for finding_id in _FINDING_ID.findall(citation)}
    for header, rows in _tables(text):
        if "findings" in header:
            index = header.index("findings")
            for row in rows:
                if index < len(row):
                    ids.update(_cited_ids(row[index], allow_bare=True))
    return ids


def _without_citations(text: str, *, allow_bare: bool = False) -> str:
    pattern = _CITATIONS_WITH_BARE if allow_bare else _CITATIONS
    return pattern.sub("", text)


def _sentences(text: str) -> list[str]:
    return re.split(r'''(?<=[.!?])["”’)]*\s+|\n[ \t]*\n''', _without_citations(text))


def _has_reason(value: str, label: str = "n/a") -> bool:
    prefix, _, reason = value.partition(":")
    return prefix.casefold() == label and bool(_without_citations(reason).strip())


def _evidence_in_row(value: str, ids: str, findings: dict[str, dict]) -> bool:
    if value.partition(":")[0].casefold() == "n/a":
        return _has_reason(value)
    return bool(_without_citations(value).strip() and findings.keys() & _cited_ids(ids, allow_bare=True))


def _check_journey(name: str, body: str, findings: dict[str, dict]) -> list[str]:
    problems = []
    name = _redact_secrets(name)
    rows = _rows(body, _JOURNEY_COLUMNS)
    steps = tuple(row[0] if row else "" for row in rows)
    if tuple(step.casefold() for step in steps) != STEPS:
        problems.append(f'job "{name}": steps must be, in order: {", ".join(STEPS)}')
    for step, row in zip(steps, rows):
        location = f'job "{name}", step {_redact_secrets(step).casefold()}'
        needs_evidence = f'{location}: needs what happens today and a finding, or "n/a: <reason>"'
        if len(row) != len(_JOURNEY_COLUMNS):
            problems.append(needs_evidence)
            continue
        today = row[1]
        if step.casefold() == "find" and today.partition(":")[0].casefold() == "n/a":
            problems.append(f"{location}: cannot be n/a")
        elif not _evidence_in_row(today, row[-1], findings):
            problems.append(needs_evidence)
    return problems


def _check_forbidden_asks(location: str, content: str) -> list[str]:
    problems = []
    for word in FORBIDDEN_ASKS:
        phrase = r"\s+".join(word.split())
        if re.search(rf"\b{phrase}\b", content, re.IGNORECASE):
            problems.append(f"{location} must not ask for {word}")
    return problems


def _check_tasks(tasks: list[tuple[str, str]]) -> tuple[dict[str, str], list[str]]:
    task_needs = {}
    problems = []
    for title, body in tasks:
        match = re.fullmatch(r"Task ([0-9]+):\s*(\S.*)", title, re.IGNORECASE)
        if not match:
            continue
        number = match[1]
        fields = _fields(body, "- ")
        task_needs[number] = _without_citations(fields.get("needs", "")).strip().casefold()
        for field in ("Where", "Needs", "Check"):
            if not fields.get(field.casefold()):
                problems.append(f'task {number}: needs "- {field}: ..."')
        for field, allowed in (("Heading", HEADINGS), ("Unlocks", LEVELS)):
            if fields.get(field.casefold(), "").casefold() not in allowed:
                problems.append(f'task {number}: needs "- {field}: {" | ".join(allowed)}"')
        description = re.split(r"(?im)^- (?:Heading|Where|Needs|Check|Unlocks):[^\n]*", body)[-1]
        if not re.search(r"\w", _without_citations(description)):
            problems.append(f"task {number}: needs what to change or build")
        if task_needs[number] == "nothing" and (
            _DECISION_REFERENCE.search(description)
            or any(_OWNER.search(sentence) and _OWNER_ACTION.search(sentence) for sentence in _sentences(description))
        ):
            problems.append(f"task {number}: says it needs nothing but its text waits on the owner")
        requests = re.findall(r"(?im)^- (?:Needs|Check):[^\n]*", body)
        problems.extend(_check_forbidden_asks(f"task {number}", "\n".join(requests)))
    if not task_needs:
        problems.append('section 9 needs at least one "### Task <n>: <title>"')
    return task_needs, problems


def _normalized_state(value: str) -> str:
    text = _without_citations(value).lower()
    without_punctuation = "".join(char for char in text if char != "`" and not category(char).startswith("P"))
    return " ".join(without_punctuation.split())


def _check_outcomes(body: str, jobs: list[str], findings: dict[str, dict]) -> list[str]:
    problems = []
    outcomes_by_job = {name: [] for name in jobs}
    for row in _rows(body, _OUTCOME_COLUMNS):
        name, raw_outcome = (row + ("", ""))[:2]
        outcome = raw_outcome.casefold()
        outcomes_by_job.setdefault(name, []).append(outcome)
        location = f'job "{_redact_secrets(name)}", outcome {_redact_secrets(raw_outcome).casefold()}'
        needs_evidence = f'{location}: needs Expected and a finding, or "n/a: <reason>"'
        if len(row) != len(_OUTCOME_COLUMNS):
            problems.append(needs_evidence)
            continue
        _, _, expected, requested, confirmed, ids = row
        if outcome == "success" and expected.partition(":")[0].casefold() == "n/a":
            problems.append(f"{location}: cannot be n/a")
            continue
        if _has_reason(expected):
            continue
        if not _evidence_in_row(expected, ids, findings) or any(
            _without_citations(cell).strip().casefold() in _EMPTY_CELLS
            for cell in (expected, requested, confirmed)
        ):
            problems.append(needs_evidence)
        elif outcome == "success" and _normalized_state(requested) == _normalized_state(confirmed):
            problems.append(f"{location}: requested and confirmed must not read the same")
    for name, outcomes in outcomes_by_job.items():
        if name not in jobs or tuple(outcomes) != OUTCOMES:
            problems.append(f'job "{_redact_secrets(name)}": outcomes must be, in order: {", ".join(OUTCOMES)}')
    return problems


def _has_kind(ids: set[str], findings: dict[str, dict], *kinds: str) -> bool:
    return any(findings.get(finding_id, {}).get("known") in kinds for finding_id in ids)


def _check_test_evidence(parts: dict[str, str], findings: dict[str, dict], *, vendor_with_owner: bool) -> list[str]:
    problems = []
    for part, plain_answer in (
        ("Where the truth is kept", "Cannot be seen from here."),
        ("Access a test needs", "None."),
        ("Test payments", "n/a: <reason>"),
    ):
        if part not in parts:
            continue
        body = parts[part]
        written = _without_citations(body).strip()
        cited = _cited_ids(body)
        if part == "Where the truth is kept" and vendor_with_owner:
            valid = bool(written and written != plain_answer and _has_kind(cited, findings, *_FOUND_KINDS, "inferred"))
        elif part == "Where the truth is kept" and written == plain_answer:
            valid = _has_kind(cited, findings, "not found")
        elif part == "Access a test needs" and written == plain_answer:
            valid = not vendor_with_owner
        elif part == "Test payments" and written.partition(":")[0].casefold() == "n/a":
            valid = _has_reason(written)
        else:
            valid = written == plain_answer or bool(written and cited & findings.keys())
        if not valid:
            problems.append(f'section 10, {part}: needs a finding, or "{plain_answer}"')
    return problems


def _check_decisions(
    body: str, task_needs: dict[str, str], findings: dict[str, dict],
) -> tuple[set[str], list[str]]:
    def missing_decisions(unblocked: set[str]) -> list[str]:
        return [
            f"task {number}: waits on the owner, so a decision in section 11 must unblock it"
            for number, needs in task_needs.items()
            if number not in unblocked and (re.search(r"\bowner\b", needs) or _DECISION_REFERENCE.search(needs))
        ]

    if body == "None.":
        return set(), missing_decisions(set())
    preamble, decisions = _split_headings(body, "###")
    problems = []
    resolved = set()
    unblocked = set()
    bad_shape = bool(preamble.strip()) or not decisions
    for heading, content in decisions:
        match = re.fullmatch(r"Decision ([0-9]+):\s*(\S.*)", heading, re.IGNORECASE)
        if not match:
            bad_shape = True
            continue
        number = match[1]
        fields = _fields(content, "- ")
        if any(not fields.get(field) for field in ("found", "recommend", "otherwise", "resolves", "unblocks")):
            bad_shape = True
        ids = _cited_ids(fields.get("resolves", ""), allow_bare=True)
        resolved.update(ids)
        gap = len(ids) == 1 and _has_kind(ids, findings, "not found", "inferred")
        # The checker can verify the cited pair. A reader decides whether it disagrees.
        conflict = len(ids) == 2 and ids <= _cited_ids(fields.get("found", "")) and all(
            findings.get(finding_id, {}).get("known") in _FOUND_KINDS for finding_id in ids
        )
        if not (gap or conflict):
            problems.append(f"decision {number}: Resolves must name a finding that was not found, was inferred, or two findings that disagree")
        target = fields.get("unblocks", "")
        tasks = re.findall(r"[0-9]+", target)
        valid_target = _UNBLOCKS_TASK.fullmatch(target) or (len(tasks) > 1 and _UNBLOCKS_TASKS.fullmatch(target))
        if not valid_target or any(task_needs.get(task, "") in ("", "nothing") for task in tasks):
            problems.append(f"decision {number}: Unblocks must name a task in section 9 that waits for something")
        else:
            unblocked.update(tasks)
    if bad_shape:
        problems.append('section 11 needs "None." or decisions with Found, Recommend, Otherwise, Resolves and Unblocks')
    return resolved, problems + missing_decisions(unblocked)


def _check_vendor(body: str, test_payments: str, findings: dict[str, dict]) -> list[str]:
    problems = []
    rows = _rows(body, _VENDOR_COLUMNS)
    workflows = tuple(row[0].casefold() if row else "" for row in rows)
    if workflows != VENDOR_WORKFLOWS:
        problems.append("section 4 needs the vendor table: one row each for " + ", ".join(VENDOR_WORKFLOWS))
    # An explicit restriction in the report contradicts outside-program support.
    restricted = {
        workflow.casefold()
        for sentence in _sentences(_PIPE_BLOCK.sub("\n", body))
        if _CHECKOUT_OR_STAFF.search(sentence)
        for workflow in _PAYMENT_OR_REFUND.findall(sentence)
    }
    for workflow, row in zip(workflows, rows):
        if len(row) == len(_VENDOR_COLUMNS):
            _, support, ids = row
            support = support.casefold()
            if workflow == "payment" and support == "vendor checkout only" and any(
                _IN_CHAT.search(sentence) and not _NEGATION.search(sentence) for sentence in _sentences(test_payments)
            ):
                problems.append("section 10, Test payments: payment is vendor checkout only, so it cannot be in the chat")
            if support == "yes" and workflow in restricted:
                problems.append(
                    f"section 4, {workflow}: the text says it goes through the vendor's checkout or staff, "
                    'so it is not "yes"'
                )
            kinds = ("not found",) if support == "not found" else (*_FOUND_KINDS, "inferred")
            if support in SUPPORT and _has_kind(_cited_ids(ids, allow_bare=True), findings, *kinds):
                continue
        problems.append(f"section 4, {workflow}: needs yes, no, not found, vendor checkout only or staff only, and a finding")
    return problems


def _check_table_claims(number: int, body: str, findings: dict[str, dict]) -> list[str]:
    problems = []
    for header, rows in _tables(body):
        for row in rows:
            if len(row) != len(header):
                continue  # The format checks handle malformed rows.
            for index, cell in enumerate(row):
                evidence_column = header[index] == "findings"
                ids = _cited_ids(cell, allow_bare=evidence_column)
                # A dedicated Findings cell supplies evidence for the whole row.
                claim = " ".join(row) if evidence_column else cell
                if ids and not _GAP_WORDS.search(claim) and all(
                    findings.get(finding_id, {}).get("known") == "not found" for finding_id in ids
                ):
                    problems.append(f"section {number}, {row[0]}: cites only not-found findings for a claim")
                    break
    return problems


def check_report(text: str, findings: dict[str, dict]) -> list[str]:
    """Check the report's outline and evidence against the supplied findings."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    preamble, sections = _split_headings(text, "##")
    headers = _fields(preamble)
    depth = headers.get("depth", "")
    runs_on = headers.get("runs on", "")
    problems = []
    if not re.match(r"^# Survey: [ \t]*\S", text):
        problems.append('first line must be "# Survey: <business name>"')
    if depth not in DEPTHS:
        problems.append(f'needs a line "Depth: {" | ".join(DEPTHS)}"')
    if runs_on not in RUNS_ON:
        problems.append(f'needs a line "Runs on: {" | ".join(RUNS_ON)}"')
    if not _is_date(headers.get("surveyed")):
        problems.append('needs a line "Surveyed: <date like 2026-12-01>"')
    if not headers.get("business"):
        problems.append('needs a line "Business: <address or repository>"')
    if tuple(heading for heading, _ in sections) != SECTIONS:
        problems.append("sections must be, in order: " + "; ".join(SECTIONS))

    bodies = dict(sections)
    if len(bodies.get(SECTIONS[0], "").split()) > 400:
        problems.append("section 1 is longer than 400 words")
    for number in (2, 4, 5, 6, 8):
        if bodies.get(SECTIONS[number - 1]) == "":
            problems.append(f"section {number} is empty")

    journey_intro, job_sections = _split_headings(bodies.get(SECTIONS[2], ""), "###")
    journey_columns = tuple(column.casefold() for column in _JOURNEY_COLUMNS)
    if SECTIONS[2] in bodies and not any(
        _PIPE_BLOCK.sub("", body).strip() or any(header != journey_columns for header, _ in _tables(body))
        for body in (journey_intro, *(body for _, body in job_sections))
    ):
        problems.append("section 3 is empty")
    jobs = []
    for heading, body in job_sections:
        match = re.fullmatch(r"Job:\s*(\S.*)", heading, re.IGNORECASE)
        if match:
            jobs.append(match[1])
            problems.extend(_check_journey(match[1], body, findings))
    if not jobs:
        problems.append('section 3 needs at least one "### Job: <name>"')

    levels = _fields(bodies.get(SECTIONS[6], ""), "- ")
    for level in LEVELS:
        line = levels.get(level, "")
        standing = re.match(rf"(?:{'|'.join(STANDINGS)})\b", line, re.IGNORECASE)
        if not standing:
            problems.append(
                f"section 7 needs a line for {level.title()} starting with: {' | '.join(STANDINGS)}"
            )
            continue
        reason = line[standing.end():]
        if not re.search(r"\w", _without_citations(reason)) or not (_cited_ids(reason) & findings.keys()):
            problems.append(f"section 7, {level.title()}: needs a reason and a finding")
    for app in APPS:
        if not re.search(rf"\b{app}\b", bodies.get(SECTIONS[7], "")):
            problems.append(f"section 8 does not mention {app}")
    task_needs, task_problems = _check_tasks(_split_headings(bodies.get(SECTIONS[8], ""), "###")[1])
    problems.extend(task_problems)

    check_parts = dict(_split_headings(bodies.get(SECTIONS[9], ""), "###")[1])
    for part in CHECK_PARTS:
        if part not in check_parts:
            problems.append(f'section 10 needs "### {part}"')
    if "Outcomes" in check_parts:
        problems.extend(_check_outcomes(check_parts["Outcomes"], jobs, findings))
    vendor_with_owner = runs_on == "a vendor's system" and depth == "with the owner"
    problems.extend(_check_test_evidence(check_parts, findings, vendor_with_owner=vendor_with_owner))

    for number in (1, 10, 11):
        problems.extend(_check_forbidden_asks(f"section {number}", bodies.get(SECTIONS[number - 1], "")))

    cited = _cited_ids(text)
    # Bare finding IDs in Resolves fields are part of the decision format.
    resolved, decision_problems = _check_decisions(bodies.get(SECTIONS[10], ""), task_needs, findings)
    problems.extend(decision_problems)
    cited.update(resolved)
    for finding_id in sorted(cited - findings.keys()):
        problems.append(f"unknown finding {finding_id}")

    unknowns = bodies.get(SECTIONS[11], "")
    if not unknowns:
        problems.append("section 12 is empty")
    for group in re.split(r"(?m)^[ \t]*- ", unknowns):
        item = group.strip()
        if item and not (_has_reason(item, "not checked") or _has_kind(_cited_ids(item), findings, "not found")):
            problems.append('section 12: each item needs a finding, or "Not checked: <reason>"')

    if depth == "outside":
        public_ids = _grounded_ids(findings, ("public page",))
        for kind in ("code", "own account", "owner", "inferred"):
            private_ids = sorted(
                finding_id for finding_id in cited - public_ids
                if findings.get(finding_id, {}).get("known") == kind
            )
            if private_ids:
                problems.append(f"depth outside cannot cite {kind} findings: {', '.join(private_ids)}")
    systems = bodies.get(SECTIONS[3], "")
    if runs_on == "a vendor's system":
        problems.extend(_check_vendor(systems, check_parts.get("Test payments", ""), findings))
    for number in (4, 8, 10):
        problems.extend(_check_table_claims(number, bodies.get(SECTIONS[number - 1], ""), findings))
    if runs_on == "its own code" and depth == "with the code":
        if not _has_kind(_cited_ids(systems), findings, "code"):
            problems.append("section 4 needs the entry points: findings read in the code")
        if not _has_kind(_cited_ids(check_parts.get("Where the truth is kept", "")), findings, "code"):
            problems.append("section 10, Where the truth is kept: needs a finding read in the code")
        setup = check_parts.get("Setup and fixtures", "")
        words = [word for word in _without_citations(setup).split() if re.search(r"\w", word)]
        if len(words) < 8 or not (_cited_ids(setup) & findings.keys()):
            problems.append('section 10 needs "### Setup and fixtures" with a finding')

    return [f"REPORT.md: {problem}" for problem in problems]


_PLAIN_PUNCTUATION = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
})
_BLOCK_TAGS = {
    "article", "aside", "blockquote", "br", "div", "footer", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "p", "pre", "section",
    "table", "td", "th", "tr",
}


class _PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.metadata: list[str] = []
        self.links: set[str] = set()
        self.base_href: str | None = None
        self.data_mode = "visible"

    def handle_data(self, data: str) -> None:
        if self.data_mode == "visible":
            self.parts.append(data)
        elif self.data_mode == "json-ld":
            self.metadata.append(data)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        href = attributes.get("href")
        if href is not None:
            if tag == "a":
                self.links.add(href)
            elif tag == "base" and self.base_href is None:
                self.base_href = href
        for name in ("alt", "title"):
            if value := attributes.get(name):
                self.metadata.append(value)
        if tag == "meta" and (attributes.get("name") or "").casefold() == "description":
            if value := attributes.get("content"):
                self.metadata.append(value)
        if tag in ("script", "style"):
            self.data_mode = "hidden"
            script_type = (attributes.get("type") or "").partition(";")[0].strip().casefold()
            if tag == "script" and script_type == "application/ld+json":
                self.data_mode = "json-ld"
        if tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.data_mode = "visible"
        if tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def normalized_text(self) -> str:
        # A quote may span inline tags, but cannot join separate metadata fields.
        return "\n".join(_normalize_text(part) for part in ["".join(self.parts), *self.metadata])


def _normalize_text(text: str) -> str:
    plain = unicode_normalize("NFKC", text).translate(_PLAIN_PUNCTUATION)
    return " ".join(plain.lower().split())


def _parse_html(text: str) -> _PageText:
    parser = _PageText()
    parser.feed(text)
    parser.close()
    return parser


def normalize(text: str) -> str:
    """Return comparable text from an HTML page."""
    return _parse_html(text).normalized_text()


def recheck_code(findings: dict[str, dict], business_root: Path) -> list[str]:
    problems = []
    root = business_root.resolve()
    for finding_id, finding in findings.items():
        where, quote = finding.get("where"), finding.get("quote")
        if finding.get("known") != "code" or not _is_code_location(where) or not isinstance(quote, str):
            continue
        quote = _normalize_text(quote)
        if not quote:
            continue
        path, _, line_text = where.rpartition(":")
        display_path = _redact_secrets(path)
        try:
            source = (root / path).resolve()
            if not source.is_relative_to(root):
                problems.append(f"{finding_id}: path leaves the business root")
                continue
            if not source.is_file():
                raise FileNotFoundError(path)
            lines = source.read_text(encoding="utf-8", errors="replace").split("\n")
        except (OSError, RuntimeError):
            problems.append(f"{finding_id}: file not found: {display_path}")
            continue
        if lines[-1] == "":
            lines.pop()

        number = line_text.lstrip("0")
        if len(number) > len(str(len(lines))) or int(number) > len(lines):
            problems.append(f"{finding_id}: line {number} is past the end of {display_path}")
            continue
        line = int(number)
        nearby = "\n".join(lines[max(0, line - 10):line + 9])
        if quote not in _normalize_text(nearby):
            problems.append(f"{finding_id}: quote not found within 10 lines of {display_path}:{number}")
    return problems


_PAGE_LIMIT = 10 * 1024 * 1024
_FETCH_TIMEOUT = 20


class _PageTooLarge(OSError):
    pass


class _OneGet(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_page(url: str, deadline: float) -> tuple[bytes, str]:
    try:
        request = Request(
            url, method="GET",
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:140.0) "
                              "Gecko/20100101 Firefox/140.0",
            },
        )
        timeout = deadline - monotonic()
        if timeout <= 0:
            raise TimeoutError("timed out")
        with build_opener(ProxyHandler({}), _OneGet()).open(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length", "").strip().lstrip("0")
            limit = str(_PAGE_LIMIT)
            if re.fullmatch(r"[0-9]+", length) and (len(length), length) > (len(limit), limit):
                raise _PageTooLarge
            # One extra byte distinguishes a page at the limit from a larger page.
            body = bytearray()
            while len(body) <= _PAGE_LIMIT:
                if monotonic() >= deadline:
                    raise TimeoutError("timed out")
                chunk = response.read1(min(65536, _PAGE_LIMIT + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            return bytes(body), response.headers.get("Content-Type", "")
    except HTTPError as error:
        error.close()
        raise OSError(f"HTTP {error.code} {error.reason}") from error
    except (HTTPException, ValueError) as error:
        raise OSError(str(error)) from error


def _fetch_page(url: str) -> tuple[bytes, str]:
    # The socket timeout bounds inactivity. The caller also needs an overall deadline.
    deadline = monotonic() + _FETCH_TIMEOUT
    results: Queue[tuple[bytes, str] | OSError] = Queue()

    def fetch():
        try:
            results.put(_get_page(url, deadline))
        except OSError as error:
            results.put(error)

    Thread(target=fetch, daemon=True).start()
    try:
        result = results.get(timeout=max(0, deadline - monotonic()))
    except Empty:
        raise TimeoutError("timed out") from None
    if isinstance(result, OSError):
        raise result
    return result


def _link_address(address: str, page_url: str = "") -> str:
    try:
        parts = urlsplit(urljoin(page_url, address.strip()))
    except ValueError:
        return ""
    userinfo, at, host_and_port = parts.netloc.rpartition("@")
    return parts._replace(netloc=userinfo + at + host_and_port.lower(), path=parts.path.rstrip("/"), fragment="").geturl()


def _read_page(url: str, fetch: Callable[[str], tuple[bytes, str]]) -> tuple[str, set[str], str]:
    try:
        body, content_type = fetch(url)
    except _PageTooLarge:
        return "", set(), "not rechecked: larger than 10 MB"
    except OSError as error:
        return "", set(), f"not rechecked: fetch failed ({_redact_secrets(str(error))})"
    if len(body) > _PAGE_LIMIT:
        return "", set(), "not rechecked: larger than 10 MB"

    media_type = content_type.partition(";")[0].strip().lower()
    if body.startswith(b"%PDF-") or not (media_type.startswith("text/") or media_type == "application/xhtml+xml"):
        return "", set(), "not rechecked: not a text page"
    message = Message()
    message["Content-Type"] = content_type
    charset = message.get_content_charset() or "utf-8"
    try:
        text = body.decode(charset, errors="replace")
    except (LookupError, ValueError):
        text = body.decode("utf-8", errors="replace")
    if media_type in ("text/html", "application/xhtml+xml"):
        parser = _parse_html(text)
        try:
            base_url = urljoin(url, (parser.base_href or "").strip())
        except ValueError:
            base_url = url
        return parser.normalized_text(), {_link_address(link, base_url) for link in parser.links}, ""
    return _normalize_text(text), set(), ""


def recheck_pages(
    findings: dict[str, dict], fetch: Callable[[str], tuple[bytes, str]],
) -> tuple[list[str], list[str]]:
    problems = []
    warnings = []
    pages = {}
    for finding_id, finding in findings.items():
        if finding.get("known") != "public page":
            continue
        url, quote, href = finding.get("where"), finding.get("quote"), finding.get("href")
        valid_url = _is_page_address(url)
        if valid_url and _has_url_credentials(url):
            problems.append(f"{finding_id}: where looks like it holds a credential")
            continue
        valid_href = _is_page_address(href)
        if valid_href and _has_url_credentials(href):
            problems.append(f"{finding_id}: href looks like it holds a credential")
            continue
        if finding.get("rendered") is True:
            warnings.append(f"{finding_id}: not rechecked: rendered page")
            continue
        quote = _normalize_text(quote) if isinstance(quote, str) else ""
        if not valid_url or not (quote or valid_href):
            continue
        if url not in pages:
            pages[url] = _read_page(url, fetch)
        page, links, warning = pages[url]
        if warning:
            warnings.append(f"{finding_id}: {warning}")
            continue
        if quote and quote not in page:
            problems.append(f"{finding_id}: quote not found on the page")
        if valid_href and _link_address(href) not in links:
            problems.append(f"{finding_id}: link to {_redact_secrets(href)} not found on the page")
    return problems, warnings


_CARD_DIGITS = re.compile(r"[0-9](?:[ -]?[0-9]){12,}")
_PRIVATE_KEY = re.compile(r"(?m)^-----BEGIN[^\r\n]*PRIVATE KEY")
_JSON_PRIVATE_KEY = re.compile(r'(?:"|\\n|\\r)-----BEGIN[^"\r\n]*PRIVATE KEY')
_PRIVATE_KEY_MATERIAL = re.compile(
    r"-----BEGIN[^\r\n]*?PRIVATE KEY(?:.*?-----END[^\r\n]*?PRIVATE KEY-----|.*)",
    re.IGNORECASE | re.DOTALL,
)
_ACCESS_KEY = re.compile(r"(?<!\w)(?:(?:sk_live_|sk_test_|ghp_|xoxb-)[A-Za-z0-9_-]+|AKIA[A-Z0-9]{16}(?!\w))")


def _is_card_number(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        digit = int(char)
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _contains_card_number(run: str) -> bool:
    digits = run.replace(" ", "").replace("-", "")
    return any(
        _is_card_number(digits[start:end])
        for start in range(len(digits) - 12)
        for end in range(start + 13, min(len(digits), start + 19) + 1)
    )


def find_secrets(name: str, text: str) -> list[str]:
    problems = []
    if any(_contains_card_number(match[0]) for match in _CARD_DIGITS.finditer(text)):
        problems.append(f"{name}: looks like a card number")
    if _PRIVATE_KEY.search(text) or (name == "findings.jsonl" and _JSON_PRIVATE_KEY.search(text)):
        problems.append(f"{name}: looks like a private key")
    if _ACCESS_KEY.search(text):
        problems.append(f"{name}: looks like an access key")
    return problems


def _redact_secrets(message: str) -> str:
    message = _PRIVATE_KEY_MATERIAL.sub("[redacted]", message)
    message = _ACCESS_KEY.sub("[redacted]", message)
    return _CARD_DIGITS.sub(lambda match: "[redacted]" if _contains_card_number(match[0]) else match[0], message)


def _print_diagnostic(label: str, message: str) -> None:
    line = "".join(char if char.isprintable() else repr(char)[1:-1] for char in _redact_secrets(message))
    print(f"{label} {line}")


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        super().error(_redact_secrets(message))


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(allow_abbrev=False)
    parser.add_argument("survey_dir", metavar="SURVEY_DIR", type=Path)
    parser.add_argument("--business-root", metavar="DIR", type=Path)
    parser.add_argument("--fetch", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return error.code

    report_path = args.survey_dir / "REPORT.md"
    findings_path = args.survey_dir / "findings.jsonl"
    for path in (report_path, findings_path):
        if not path.is_file():
            print(f"{parser.prog}: {path.name} is missing from SURVEY_DIR", file=sys.stderr)
            return 2
    try:
        findings, problems = read_checked_findings(findings_path)
        report = report_path.read_text(encoding="utf-8", errors="replace")
        findings_text = findings_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        print(f"{parser.prog}: could not read REPORT.md or findings.jsonl", file=sys.stderr)
        return 2

    problems.extend(check_report(report, findings))
    secret_problems = find_secrets("REPORT.md", report) + find_secrets("findings.jsonl", findings_text)
    problems.extend(secret_problems)
    if args.business_root is not None:
        problems.extend(recheck_code(findings, args.business_root))

    warnings = []
    if args.fetch and secret_problems:
        warnings.append("findings.jsonl: pages not fetched because a secret check failed")
    elif args.fetch:
        page_problems, warnings = recheck_pages(findings, _fetch_page)
        # Page rechecks also reject credential-bearing addresses when called on their own.
        already_reported = set(problems)
        problems.extend(problem for problem in page_problems if problem not in already_reported)
    else:
        public_pages = sum(finding.get("known") == "public page" for finding in findings.values())
        if public_pages:
            warnings.append(f"findings.jsonl: {public_pages} public page findings not rechecked: run with --fetch")
    if args.business_root is None:
        code_findings = sum(finding.get("known") == "code" for finding in findings.values())
        if code_findings:
            warnings.append(f"findings.jsonl: {code_findings} code findings not rechecked: run with --business-root")
    own_accounts = sum(finding.get("known") == "own account" for finding in findings.values())
    if own_accounts:
        warnings.append(f"findings.jsonl: {own_accounts} own account findings cannot be rechecked by script")

    for problem in problems:
        _print_diagnostic("PROBLEM", problem)
    for warning in warnings:
        _print_diagnostic("WARN", warning)
    print(f"survey check: {len(problems)} problems, {len(warnings)} warnings, {len(findings)} findings")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
