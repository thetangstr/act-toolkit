from pathlib import Path
import re
import unittest

from toolkit.survey import check


SURVEY_DIR = Path(__file__).resolve().parents[1]
EXAMPLE = (SURVEY_DIR / "example" / "REPORT.md").read_text(encoding="utf-8")
VENDOR = (SURVEY_DIR / "example-vendor" / "REPORT.md").read_text(encoding="utf-8")
FINDINGS, FINDING_READ_PROBLEMS = check.read_findings(SURVEY_DIR / "example" / "findings.jsonl")
VENDOR_FINDINGS, VENDOR_READ_PROBLEMS = check.read_findings(SURVEY_DIR / "example-vendor" / "findings.jsonl")


def replace_body(report, heading, body):
    start = report.index(heading + "\n") + len(heading) + 1
    next_heading = re.search(r"(?m)^#{2," + str(len(heading.split()[0])) + r"} ", report[start:])
    end = start + next_heading.start() if next_heading else len(report)
    return report[:start] + "\n" + body.strip() + "\n\n" + report[end:]


def table_row(report, prefix):
    return next(line for line in report.splitlines() if line.startswith(prefix))


def replace_cell(row, index, value):
    cells = row.split("|")
    cells[index + 1] = f" {value} "
    return "|".join(cells)


def section(report, number):
    return re.search(rf"(?ms)^## {number}\. .*?\n(.*?)(?=^## |\Z)", report)[1]


class ReportTests(unittest.TestCase):
    def problems(self, old, new, example=EXAMPLE):
        self.assertIn(old, example)
        findings = VENDOR_FINDINGS if example is VENDOR else FINDINGS
        return check.check_report(example.replace(old, new, 1), findings)

    def part_problems(self, part, body, example=EXAMPLE):
        findings = VENDOR_FINDINGS if example is VENDOR else FINDINGS
        return check.check_report(replace_body(example, f"### {part}", body), findings)

    def test_example_passes(self):
        self.assertEqual(FINDING_READ_PROBLEMS + check.check_findings(FINDINGS), [])
        self.assertEqual(check.check_report(EXAMPLE, FINDINGS), [])

    def test_vendor_example_passes(self):
        self.assertEqual(VENDOR_READ_PROBLEMS + check.check_findings(VENDOR_FINDINGS), [])
        self.assertEqual(check.check_report(VENDOR, VENDOR_FINDINGS), [])

    def test_vendor_example_names_the_sandbox_acceptor(self):
        _, decisions = check._split_headings(section(VENDOR, 11), "###")
        recommendation = check._fields(decisions[0][1], "- ")["recommend"]
        self.assertIn(
            "The owner uses staff permission to accept the test booking in Sandbox Bookings.",
            recommendation,
        )

    def test_vendor_example_only_refund_waits_for_decision_two(self):
        _, tasks = check._split_headings(section(VENDOR, 9), "###")
        task_bodies = dict(tasks)
        charge_and_cancel = task_bodies.get("Task 3: Check test charges and cancellations", "")
        self.assertIn("the vendor's checkout in test mode", charge_and_cancel)
        self.assertIn("/cancel", charge_and_cancel)
        self.assertNotIn("refund", charge_and_cancel.casefold())
        waiting = [
            title for title, body in tasks
            if re.search(r"\bdecision\s+2\b", f"{title}\n{body}", re.IGNORECASE)
        ]
        self.assertEqual(waiting, ["Task 4: Check test refunds"])
        self.assertIn("Decision 2", check._fields(task_bodies[waiting[0]], "- ")["needs"])
        _, decisions = check._split_headings(section(VENDOR, 11), "###")
        self.assertEqual(check._fields(decisions[1][1], "- ")["unblocks"], "task 4")

    def test_vendor_example_shows_hosted_checkout_and_evidences_a_link(self):
        self.assertIn("| payment | vendor checkout only | F8 |", section(VENDOR, 4))
        self.assertIn("Payment is not available in chat.", section(VENDOR, 10))
        self.assertEqual(VENDOR_FINDINGS["F4"]["href"], "https://bookvendor.example/ridgeline/reservations")

    def test_own_code_example_checks_the_same_booking_id_through_acceptance(self):
        checks = section(EXAMPLE, 10)
        before = checks.find("`requested` for that ID")
        accept = checks.find("UPDATE bookings SET status = 'confirmed' WHERE id = :id")
        after = checks.find("`confirmed` for the same ID")
        self.assertIn("SELECT id, status FROM bookings WHERE id = :id", checks)
        self.assertTrue(0 <= before < accept < after)
        self.assertNotIn("seeded confirmed booking", section(EXAMPLE, 9))

    def test_examples_name_standard_actions_and_cite_dated_app_steps(self):
        common = ("see what is offered", "get a price", "send a booking request", "check status", "cancel")
        for report, actions in ((EXAMPLE, (*common, "refers change requests to staff")),
                                (VENDOR, (*common, "check availability"))):
            front_desk = section(report, 8)
            with self.subTest(example=report.splitlines()[0]):
                self.assertRegex(front_desk, r"\[[^\]]*2026-12-01[^\]]*\]\(\.\./knowledge/apps\.md\)")
                for action in actions:
                    self.assertIn(action, front_desk.casefold())
                for app in ("ChatGPT", "Claude", "Gemini", "Muse"):
                    line = next(line for line in front_desk.splitlines() if line.startswith(f"- {app}:"))
                    self.assertIn("in chat", line)
                    self.assertIn("status", line)
                    self.assertIn("prompt" if app == "Muse" else "card", line)

    def test_first_line(self):
        self.assertIn(
            'REPORT.md: first line must be "# Survey: <business name>"',
            self.problems("# Survey: Tidewater Kayak Hire", "# Tidewater"),
        )

    def test_depth_must_be_known(self):
        self.assertIn(
            'REPORT.md: needs a line "Depth: outside | with the owner | with the code"',
            self.problems("Depth: with the code", "Depth: deep"),
        )

    def test_runs_on_must_be_known(self):
        self.assertIn(
            "REPORT.md: needs a line \"Runs on: a vendor's system | its own code | no system | cannot tell\"",
            self.problems("Runs on: its own code", "Runs on: a server"),
        )

    def test_surveyed_and_business_lines(self):
        self.assertIn(
            'REPORT.md: needs a line "Surveyed: <date like 2026-12-01>"',
            self.problems("Surveyed: 2026-12-01", "Surveyed: yesterday"),
        )
        self.assertIn(
            'REPORT.md: needs a line "Business: <address or repository>"',
            self.problems("Business: ", "Shop: "),
        )

    def test_section_missing_or_moved(self):
        for old, new in (("## 6. The rules", "## 6. Rules"), ("## 10. How to check it", "## 10. Checks")):
            with self.subTest(heading=old):
                self.assertIn(
                    "REPORT.md: sections must be, in order: " + "; ".join(check.SECTIONS),
                    self.problems(old, new),
                )

    def test_owner_page_is_one_page(self):
        self.assertIn(
            "REPORT.md: section 1 is longer than 400 words",
            self.problems("## 2. What it offers", "word " * 401 + "\n\n## 2. What it offers"),
        )

    def test_no_job(self):
        self.assertIn(
            'REPORT.md: section 3 needs at least one "### Job: <name>"',
            self.problems("### Job: Hire a kayak", "### Hire a kayak"),
        )

    def test_required_sections_need_content(self):
        for number in (2, 4, 5, 6, 8):
            with self.subTest(section=number):
                report = replace_body(EXAMPLE, f"## {check.SECTIONS[number - 1]}", "")
                self.assertIn(f"REPORT.md: section {number} is empty", check.check_report(report, FINDINGS))
        table_only = re.sub(r"(?ms)(^## 3\. [^\n]+\n).*?(?=^### Job:)", r"\1\n", EXAMPLE)
        for report in (replace_body(EXAMPLE, f"## {check.SECTIONS[2]}", ""), table_only):
            with self.subTest(journey=section(report, 3)[:40].strip() or "empty"):
                self.assertIn("REPORT.md: section 3 is empty", check.check_report(report, FINDINGS))

    def test_non_job_table_counts_as_journey_content(self):
        intro = "The customer picks a kayak and launch time. Staff review the request before confirming. [F7, F11, F14]"
        summary = "| Stage | What happens |\n|---|---|\n| Request | Staff review it. [F7] |"
        with self.subTest(location="before the job"):
            self.assertEqual(self.problems(intro, summary), [])
        with self.subTest(location="after the job table"):
            report = EXAMPLE.replace(intro, "", 1).replace("## 4. ", f"{summary}\n\n## 4. ", 1)
            self.assertEqual(check.check_report(report, FINDINGS), [])

    def test_job_missing_a_step(self):
        row = table_row(EXAMPLE, "| price |")
        self.assertIn(
            'REPORT.md: job "Hire a kayak": steps must be, in order: find, choose, availability, price, hold, commit, pay, confirm, change, cancel, after',
            self.problems(row + "\n", ""),
        )

    def test_step_needs_finding_or_reason(self):
        row = table_row(EXAMPLE, "| choose |")
        self.assertIn(
            'REPORT.md: job "Hire a kayak", step choose: needs what happens today and a finding, or "n/a: <reason>"',
            self.problems(row, replace_cell(row, 7, "")),
        )

    def test_find_step_cannot_be_not_applicable(self):
        row = table_row(EXAMPLE, "| find |")
        for today in ("N/A: already knows the shop", "n/a"):
            with self.subTest(today=today):
                self.assertEqual(
                    self.problems(row, replace_cell(row, 1, today)),
                    ['REPORT.md: job "Hire a kayak", step find: cannot be n/a'],
                )

    def test_phone_only_business_passes(self):
        report = VENDOR.replace("Runs on: a vendor's system", "Runs on: no system")
        report = replace_body(report, "## 4. The systems and the way in", "Customers call to book. [F1]")
        report = replace_body(report, "### Where the truth is kept", "Cannot be seen from here. [F21]")
        report = replace_body(report, "### Access a test needs", "None.")
        report = replace_body(report, "### Test payments", "n/a: booked by phone only")
        report = replace_body(report, "## 11. Decisions for the owner", "None.")
        report = replace_body(report, "## 9. The work", section(VENDOR, 9).split("### Task 2:")[0])
        for step in check.STEPS[1:]:
            row = table_row(report, f"| {step} |")
            report = report.replace(row, f"| {step} | n/a: booked by phone only | — | — | — | — | — | |", 1)
        success = table_row(report, "| Hire a city bike | success |")
        report = report.replace(
            success,
            "| Hire a city bike | success | Staff take a booking by phone. | "
            "The caller asks for a time. | Staff confirm the time by phone. | F1 |",
            1,
        )
        for outcome in check.OUTCOMES[1:]:
            row = table_row(report, f"| Hire a city bike | {outcome} |")
            report = report.replace(row, f"| Hire a city bike | {outcome} | n/a: booked by phone only | — | — | |", 1)
        findings = {
            **VENDOR_FINDINGS,
            "F1": {**VENDOR_FINDINGS["F1"], "claim": "Phone to hire a city bike.", "quote": "Phone to hire a city bike."},
        }
        self.assertEqual(check.check_report(report, findings), [])

    def test_unknown_finding(self):
        self.assertIn("REPORT.md: unknown finding F404", self.problems("[F3]", "[F404]"))
        row = table_row(EXAMPLE, "| choose |")
        self.assertIn("REPORT.md: unknown finding F404", self.problems(row, replace_cell(row, 7, "F404")))

    def test_reference_only_in_brackets(self):
        self.assertEqual(
            self.problems("## 6. The rules\n", "## 6. The rules\n\nThe van is an F150.\n"),
            [],
        )
        self.assertEqual(self.problems("[F3]", "[See F404 for more] [F3]"), [])

    def test_citation_lists_in_prose_and_findings_cells_use_the_same_separators(self):
        choose = table_row(EXAMPLE, "| choose |")
        create = table_row(VENDOR, "| create |")
        outcome = table_row(EXAMPLE, "| Hire a kayak | success |")
        for separator in (", ", "; ", " "):
            with self.subTest(separator=separator):
                self.assertIn("REPORT.md: unknown finding F404", self.problems("[F3]", f"[F3{separator}F404]"))
                self.assertEqual(self.problems(choose, replace_cell(choose, 7, f"F1{separator}F2")), [])
                self.assertEqual(self.problems(outcome, replace_cell(outcome, 5, f"[F6{separator}F7]")), [])
                self.assertEqual(self.problems(create, replace_cell(create, 2, f"F6{separator}F11"), VENDOR), [])
        for row, column, example, message in (
            (choose, 7, EXAMPLE, 'job "Hire a kayak", step choose: needs what happens today and a finding, or "n/a: <reason>"'),
            (outcome, 5, EXAMPLE, 'job "Hire a kayak", outcome success: needs Expected and a finding, or "n/a: <reason>"'),
            (create, 2, VENDOR, "section 4, create: needs yes, no, not found, vendor checkout only or staff only, and a finding"),
        ):
            with self.subTest(row=row):
                self.assertIn(f"REPORT.md: {message}", self.problems(row, replace_cell(row, column, "See F6"), example))

    def test_step_needs_text_besides_citations(self):
        row = table_row(EXAMPLE, "| choose |")
        for today in ("[F1; F2]", "n/a: [F1; F2]"):
            with self.subTest(today=today):
                self.assertIn(
                    'REPORT.md: job "Hire a kayak", step choose: needs what happens today and a finding, or "n/a: <reason>"',
                    self.problems(row, replace_cell(row, 1, today)),
                )

    def test_level_line(self):
        self.assertIn(
            "REPORT.md: section 7 needs a line for Bookable starting with: seen working | seen not working | cannot tell from outside",
            self.problems("- Bookable: seen not working", "- Bookable: probably"),
        )

    def test_level_needs_reason_and_finding_after_standing(self):
        original = next(line for line in EXAMPLE.splitlines() if line.startswith("- Bookable:"))
        for replacement in ("seen not working", "seen not working. [F6]", "seen not working. [F6; F7]",
                            "seen not working. [F6 F7]", "seen not working. Staff review it."):
            with self.subTest(replacement=replacement):
                self.assertIn(
                    "REPORT.md: section 7, Bookable: needs a reason and a finding",
                    self.problems(original, f"- Bookable: {replacement}"),
                )

    def test_apps_named(self):
        self.assertIn("REPORT.md: section 8 does not mention Muse", self.problems("Muse", "another app"))

    def test_no_task(self):
        report = EXAMPLE.replace("### Task ", "### Work ")
        self.assertIn(
            'REPORT.md: section 9 needs at least one "### Task <n>: <title>"',
            check.check_report(report, FINDINGS),
        )

    def test_task_fields(self):
        for field in ("Where", "Needs", "Check"):
            with self.subTest(field=field):
                self.assertIn(
                    f'REPORT.md: task 1: needs "- {field}: ..."',
                    self.problems(f"- {field}:", "- Verify:"),
                )
        self.assertIn(
            'REPORT.md: task 1: needs "- Heading: onboarded | workflows | transact"',
            self.problems("- Heading: workflows", "- Heading: payments"),
        )
        self.assertIn(
            'REPORT.md: task 1: needs "- Unlocks: findable | answerable | requestable | bookable"',
            self.problems("- Unlocks: answerable", "- Unlocks: premium"),
        )

    def test_task_needs_text_after_fields(self):
        title = "### Task 1: Answer kayak hire questions in chat"
        body = section(EXAMPLE, 9).split(title + "\n", 1)[1].split("### Task 2:", 1)[0]
        fields = "\n".join(line for line in body.splitlines() if line.startswith("- "))
        for replacement in (fields, f"Describe the work here.\n\n{fields}", f"{fields}\n\n[F1]",
                            f"{fields}\n\n[F1; F2]", f"{fields}\n\n[F1 F2]"):
            with self.subTest(body=replacement):
                report = replace_body(EXAMPLE, title, replacement)
                self.assertIn("REPORT.md: task 1: needs what to change or build", check.check_report(report, FINDINGS))

    def test_task_waiting_on_owner_cannot_need_nothing(self):
        for dependency in ("Publish after Decision 3.", "Publish after the owner grants domain access."):
            with self.subTest(dependency=dependency):
                self.assertIn(
                    "REPORT.md: task 1: says it needs nothing but its text waits on the owner",
                    self.problems("- Unlocks: answerable", f"- Unlocks: answerable\n\n{dependency}"),
                )

    def test_task_owner_dependency_is_judged_per_sentence(self):
        original = "Add a read-only action for the price and noon cancellation cutoff. [F1, F3]"
        message = "REPORT.md: task 1: says it needs nothing but its text waits on the owner"
        for dependency in (
            "See Decision 2 for refunds.",
            "The owner will approve the wording first.",
            "Ridgeline's owner must sign off on the wording before launch.",
            "Show the deposit the owner provides on the hire page and the cutoff the owner confirms in the FAQ.",
            *(f"The owner {action} the wording." for action in (
                "approve", "approves", "confirm", "confirms", "sign off", "signs off", "review",
                "reviews", "agree", "agrees", "choose", "chooses", "will", "must", "needs to",
            )),
        ):
            with self.subTest(dependency=dependency):
                self.assertEqual(self.problems(original, original + " " + dependency, VENDOR), [message])
        for context in (
            "Add a read-only action for the price the owner publishes on the hire page. [F1, F3]",
            "Show the cutoff the owner publishes. The desk confirms the booking. [F1, F3]",
        ):
            with self.subTest(context=context):
                self.assertEqual(self.problems(original, context, VENDOR), [])

    def test_owner_dependency_requires_a_decision_unblocking_that_task(self):
        for needs in ("The owner’s approval", "Owner-created test access", "Decision 2"):
            with self.subTest(needs=needs):
                report = EXAMPLE.replace("- Needs: nothing", f"- Needs: {needs}", 1)
                self.assertEqual(check.check_report(report, FINDINGS), [
                    "REPORT.md: task 1: waits on the owner, so a decision in section 11 must unblock it",
                ])
                report = report.replace("- Unblocks: task 2", "- Unblocks: task 1")
                self.assertEqual(check.check_report(report, FINDINGS), [
                    "REPORT.md: task 2: waits on the owner, so a decision in section 11 must unblock it",
                ])

    def test_last_section(self):
        report = replace_body(EXAMPLE, "## 12. Not found and not checked", "")
        self.assertIn("REPORT.md: section 12 is empty", check.check_report(report, FINDINGS))

    def test_check_parts(self):
        for part in check.CHECK_PARTS:
            with self.subTest(part=part):
                self.assertIn(
                    f'REPORT.md: section 10 needs "### {part}"',
                    self.problems(f"### {part}", f"### Notes on {part}"),
                )

    def test_outcomes_in_order(self):
        row = table_row(EXAMPLE, "| Hire a kayak | repeated request |")
        self.assertIn(
            'REPORT.md: job "Hire a kayak": outcomes must be, in order: success, not available, change, cancel, repeated request, payment',
            self.problems(row + "\n", ""),
        )

    def test_outcome_needs_finding_or_reason(self):
        row = table_row(EXAMPLE, "| Hire a kayak | cancel |")
        self.assertIn(
            'REPORT.md: job "Hire a kayak", outcome cancel: needs Expected and a finding, or "n/a: <reason>"',
            self.problems(row, replace_cell(row, 5, "")),
        )

    def test_requested_differs_from_confirmed(self):
        row = table_row(EXAMPLE, "| Hire a kayak | success |")
        confirmed = row.split("|")[5].strip()
        self.assertIn(
            'REPORT.md: job "Hire a kayak", outcome success: requested and confirmed must not read the same',
            self.problems(row, replace_cell(row, 3, confirmed)),
        )

    def test_success_cannot_be_not_applicable(self):
        row = table_row(EXAMPLE, "| Hire a kayak | success |")
        self.assertEqual(
            self.problems(row, "| Hire a kayak | success | n/a: booked by phone | - | - | |"),
            ['REPORT.md: job "Hire a kayak", outcome success: cannot be n/a'],
        )

    def test_outcome_placeholders_count_as_empty(self):
        row = table_row(EXAMPLE, "| Hire a kayak | cancel |")
        for cell in (2, 3, 4):
            for placeholder in ("", "-", "...", "TBD", "?", "[F3; F7]", "TBD [F3; F7]", "? [F3 F7]"):
                with self.subTest(cell=cell, placeholder=placeholder):
                    self.assertIn(
                        'REPORT.md: job "Hire a kayak", outcome cancel: needs Expected and a finding, or "n/a: <reason>"',
                        self.problems(row, replace_cell(row, cell, placeholder)),
                    )

    def test_success_states_ignore_presentation_differences(self):
        row = table_row(EXAMPLE, "| Hire a kayak | success |")
        for reference in ("[F14]", "[F7, F14]", "[F7; F14]", "[F7 F14]"):
            with self.subTest(reference=reference):
                replacement = replace_cell(row, 3, f"**BOOKING   RECEIVED!** {reference}")
                replacement = replace_cell(replacement, 4, "Booking received. [F6]")
                self.assertIn(
                    'REPORT.md: job "Hire a kayak", outcome success: requested and confirmed must not read the same',
                    self.problems(row, replacement),
                )

    def test_truth_kept_needs_finding_or_plain_answer(self):
        self.assertIn(
            'REPORT.md: section 10, Where the truth is kept: needs a finding, or "Cannot be seen from here."',
            self.part_problems("Where the truth is kept", "The office keeps it."),
        )
        self.assertEqual(
            self.part_problems("Where the truth is kept", "Cannot be seen from here. [F21]", VENDOR),
            [],
        )

    def test_vendor_with_owner_needs_found_truth_evidence(self):
        report = VENDOR.replace("Depth: outside", "Depth: with the owner", 1)
        for body in (
            "Cannot be seen from here.",
            "Cannot be seen from here. [F21]",
            "Cannot be seen from here. [F10; F21]",
            "The authoritative record is undocumented. [F21]",
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    check.check_report(replace_body(report, "### Where the truth is kept", body), VENDOR_FINDINGS),
                    ['REPORT.md: section 10, Where the truth is kept: needs a finding, or "Cannot be seen from here."'],
                )
        self.assertEqual(
            check.check_report(replace_body(report, "### Where the truth is kept",
                                            "Read the booking status in Sandbox Bookings. [F10; F21]"), VENDOR_FINDINGS),
            [],
        )

    def test_access_may_be_none(self):
        self.assertEqual(self.part_problems("Access a test needs", "None.", VENDOR), [])

    def test_vendor_with_owner_needs_cited_test_access(self):
        report = VENDOR.replace("Depth: outside", "Depth: with the owner", 1)
        self.assertEqual(check.check_report(report, VENDOR_FINDINGS), [])
        for body in ("None.", "None. [F10]", "None. [F10; F11]", "None. [F10 F11]", "Use a sandbox."):
            with self.subTest(body=body):
                self.assertIn(
                    'REPORT.md: section 10, Access a test needs: needs a finding, or "None."',
                    check.check_report(replace_body(report, "### Access a test needs", body), VENDOR_FINDINGS),
                )

    def test_no_asking_for_secrets(self):
        for word in (
            "password", "card number", "login details", "customer list", "customer records",
            "api key", "secret key", "private key", "access token",
        ):
            with self.subTest(word=word):
                self.assertIn(
                    f"REPORT.md: section 10 must not ask for {word}",
                    self.problems("### Access a test needs\n", f"### Access a test needs\n\nSend us your {word.title()}.\n"),
                )
        self.assertIn(
            "REPORT.md: section 11 must not ask for password",
            self.problems(
                "### Decision 1: Should a weather cancellation return the deposit?",
                "### Decision 1: What is your admin password?",
            ),
        )

    def test_forbidden_requests_match_whole_phrases(self):
        self.assertEqual(self.part_problems("Access a test needs", "Record the discard number. [F13]"), [])

    def test_no_asking_for_secrets_in_owner_summary_or_task_fields(self):
        summary = "## 1. For the owner\n"
        needs = "- Needs: nothing"
        task_check = next(line for line in section(EXAMPLE, 9).splitlines() if line.startswith("- Check:"))
        for old, new, expected in (
            (summary, summary + "\nSend your password and API key.\n",
             ["section 1 must not ask for password", "section 1 must not ask for api key"]),
            (needs, "- Needs: The owner's login details and password",
             ["task 1 must not ask for password", "task 1 must not ask for login details",
              "task 1: waits on the owner, so a decision in section 11 must unblock it"]),
            (task_check, "- Check: Paste the access token", ["task 1 must not ask for access token"]),
        ):
            with self.subTest(old=old):
                self.assertEqual(self.problems(old, new), [f"REPORT.md: {message}" for message in expected])

    def test_decision_resolves_a_gap(self):
        self.assertIn(
            "REPORT.md: decision 1: Resolves must name a finding that was not found, was inferred, or two findings that disagree",
            self.problems("- Resolves: F10", "- Resolves: F1"),
        )

    def test_decision_conflict_must_be_cited_in_its_found_line(self):
        first = {"id": "F15", "claim": "The deposit is returned in full when the desk cancels for weather.",
                 "known": "owner", "read": "2026-12-01", "where": "Tidewater Kayak Hire owner"}
        second = {"id": "F16", "claim": "No deposit is returned when the desk cancels for weather.",
                  "known": "own account", "read": "2026-12-01", "where": "Admin → Weather cancellation → Keep deposit"}
        findings = {**FINDINGS, "F15": first, "F16": second}
        report = EXAMPLE.replace("- Resolves: F10", "- Resolves: F15, F16", 1)
        report = report.replace("- Otherwise: Specify what amount the desk should return.",
                                "- Otherwise: Check which policy to apply. [F16]", 1)
        found = next(line for line in section(report, 11).splitlines() if line.startswith("- Found:"))
        report = report.replace(found, "- Found: The owner says to refund the deposit. [F15]", 1)
        self.assertIn(
            "REPORT.md: decision 1: Resolves must name a finding that was not found, was inferred, or two findings that disagree",
            check.check_report(report, findings),
        )
        report = report.replace("- Found: The owner says to refund the deposit. [F15]",
                                "- Found: The owner says to refund the deposit. The setting says to keep it. [F15, F16]", 1)
        self.assertEqual(check.check_report(report, findings), [])

    def test_decision_unblocks_a_task(self):
        self.assertIn(
            "REPORT.md: decision 1: Unblocks must name a task in section 9 that waits for something",
            self.problems("- Unblocks: task 2", "- Unblocks: task 9"),
        )

    def test_decision_cannot_unblock_a_task_that_needs_nothing(self):
        self.assertEqual(
            self.problems("- Unblocks: task 2", "- Unblocks: task 1"),
            ["REPORT.md: decision 1: Unblocks must name a task in section 9 that waits for something",
             "REPORT.md: task 2: waits on the owner, so a decision in section 11 must unblock it"],
        )

    def test_decision_can_unblock_several_waiting_tasks(self):
        report = VENDOR.replace("The sandbox from task 2 with", "The owner's sandbox from task 2 with", 1)
        for tasks in ("tasks 2 and 3", "tasks 2, 3"):
            with self.subTest(tasks=tasks):
                self.assertEqual(check.check_report(report.replace("Unblocks: task 2", f"Unblocks: {tasks}"),
                                                    VENDOR_FINDINGS), [])
        message = "REPORT.md: decision 1: Unblocks must name a task in section 9 that waits for something"
        for tasks in ("tasks 2 and 1", "tasks 2, 9", "tasks 2, 3 or 4"):
            with self.subTest(tasks=tasks):
                self.assertIn(message, check.check_report(report.replace("Unblocks: task 2", f"Unblocks: {tasks}"),
                                                          VENDOR_FINDINGS))

    def test_decisions_may_be_none(self):
        report = replace_body(EXAMPLE, "## 11. Decisions for the owner", "None.")
        self.assertEqual(check.check_report(report, FINDINGS), [
            "REPORT.md: task 2: waits on the owner, so a decision in section 11 must unblock it",
        ])
        report = report.replace("The owner's decision on returning the deposit after a weather cancellation.",
                                "A weather cancellation fixture.")
        self.assertEqual(check.check_report(report, FINDINGS), [])

    def test_unknowns_trace_to_findings(self):
        self.assertIn(
            'REPORT.md: section 12: each item needs a finding, or "Not checked: <reason>"',
            self.problems(
                "## 12. Not found and not checked\n",
                "## 12. Not found and not checked\n\n- Opening hours in winter.\n",
            ),
        )

    def test_wrapped_unknowns_are_checked_as_one_item(self):
        heading = "## 12. Not found and not checked"
        body = ("- The weather refund policy remains unclear.\n"
                "  We checked the public rules. [F10]\n"
                "- Not checked:\n"
                "  Phone support was closed.\n")
        report = replace_body(EXAMPLE, heading, body)
        self.assertEqual(check.check_report(report, FINDINGS), [])
        self.assertEqual(
            check.check_report(replace_body(EXAMPLE, heading, body + "- No evidence for this separate gap."), FINDINGS),
            ['REPORT.md: section 12: each item needs a finding, or "Not checked: <reason>"'],
        )

    def test_outside_report_cites_no_code_or_account(self):
        for finding_id, kind, new_id in (("F5", "code", "F30"), ("F7", "own account", "F31")):
            with self.subTest(kind=kind):
                report = VENDOR.replace("## 6. The rules\n", f"## 6. The rules\n\n[{new_id}]\n", 1)
                findings = {**VENDOR_FINDINGS, new_id: {**FINDINGS[finding_id], "id": new_id}}
                self.assertIn(
                    f"REPORT.md: depth outside cannot cite {kind} findings: {new_id}",
                    check.check_report(report, findings),
                )

    def test_outside_report_cannot_cite_owner_evidence(self):
        report = VENDOR.replace("## 6. The rules\n", "## 6. The rules\n\n[F30]\n", 1)
        findings = {**VENDOR_FINDINGS, "F30": {**FINDINGS["F8"], "id": "F30"}}
        self.assertIn("REPORT.md: depth outside cannot cite owner findings: F30", check.check_report(report, findings))

    def test_outside_inferences_must_trace_only_to_public_pages(self):
        report = VENDOR.replace("## 6. The rules\n", "## 6. The rules\n\n[F30]\n", 1)
        findings = {
            **VENDOR_FINDINGS,
            "F30": {"known": "inferred", "from": ["F1", "F31"]},
            "F31": {"known": "inferred", "from": ["F11", "F32"]},
        }
        self.assertEqual(check.check_report(report, {**findings, "F32": VENDOR_FINDINGS["F2"]}), [])
        for kind in ("code", "owner", "own account"):
            with self.subTest(kind=kind):
                self.assertIn(
                    "REPORT.md: depth outside cannot cite inferred findings: F30",
                    check.check_report(report, {**findings, "F32": {"known": kind}}),
                )

    def test_outside_report_needs_no_code_or_access(self):
        report = VENDOR[:VENDOR.index("### Task 2:")] + VENDOR[VENDOR.index("## 10. How to check it"):]
        report = replace_body(report, "### Access a test needs", "None.")
        report = replace_body(report, "## 11. Decisions for the owner", "None.")
        self.assertEqual(check.check_report(report, VENDOR_FINDINGS), [])

    def test_vendor_table(self):
        self.assertIn(
            "REPORT.md: section 4 needs the vendor table: one row each for read availability, create, change, cancel, payment, refund",
            self.problems("| refund | not found | F20 |\n", "", VENDOR),
        )
        self.assertIn(
            "REPORT.md: section 4, create: needs yes, no, not found, vendor checkout only or staff only, and a finding",
            self.problems("| create | yes |", "| create | probably |", VENDOR),
        )

    def test_vendor_support_requires_matching_evidence(self):
        for workflow, status, old, new in (
            ("create", "yes", "F6", "F20"),
            ("change", "no", "F7", "F21"),
            ("refund", "not found", "F20", "F8"),
            ("create", "yes", "F6", ""),
            ("change", "no", "F7", ""),
        ):
            with self.subTest(workflow=workflow, evidence=new):
                self.assertIn(
                    f"REPORT.md: section 4, {workflow}: needs yes, no, not found, vendor checkout only or staff only, and a finding",
                    self.problems(f"| {workflow} | {status} | {old} |", f"| {workflow} | {status} | {new} |", VENDOR),
                )

    def test_vendor_restricted_workflows_need_found_evidence(self):
        payment = table_row(VENDOR, "| payment |")
        for status in ("vendor checkout only", "staff only"):
            with self.subTest(status=status):
                row = f"| payment | {status} | F8 |"
                self.assertEqual(self.problems(payment, row, VENDOR), [])
                self.assertIn(
                    "REPORT.md: section 4, payment: needs yes, no, not found, vendor checkout only or staff only, and a finding",
                    self.problems(payment, row.replace("F8", "F20"), VENDOR),
                )

    def test_vendor_checkout_cannot_be_in_chat(self):
        payment = table_row(VENDOR, "| payment |")
        report = VENDOR.replace(payment, "| payment | vendor checkout only | F8 |", 1)
        message = "REPORT.md: section 10, Test payments: payment is vendor checkout only, so it cannot be in the chat"
        for wording in ("in chat", "in-chat"):
            with self.subTest(wording=wording):
                claimed = replace_body(report, "### Test payments", f"Take the payment {wording}. [F8]")
                caveat = replace_body(report, "### Test payments", f"Payment is not available {wording}. [F8]")
                self.assertIn(message, check.check_report(claimed, VENDOR_FINDINGS))
                self.assertEqual(check.check_report(caveat, VENDOR_FINDINGS), [])

    def test_vendor_checkout_negation_is_judged_per_sentence(self):
        message = "REPORT.md: section 10, Test payments: payment is vendor checkout only, so it cannot be in the chat"
        for wording in (
            "Payment cannot be taken in chat.",
            "The desk can't take payment in chat",
            "The desk can't take payment in chat; use the vendor's hosted checkout in test mode.",
            "Payment isn't possible in-chat",
            "Payment isn't possible in-chat; use hosted checkout.",
            "Customers pay in the vendor's hosted checkout, never in chat.",
            "There is NO test payment in chat.",
            "Test payments aren't processed in chat.",
            "The desk won’t take payment in chat.",
            "The vendor doesn't take payment in-chat.",
            "Test the vendor's checkout without payment in chat.",
            "Test payment outside checkout is unavailable in chat.",
            "The number of available test payments in chat is none.",
        ):
            with self.subTest(wording=wording):
                self.assertEqual(self.part_problems("Test payments", f"{wording} [F8]", VENDOR), [])
        for wording in (
            "Payment is taken in-chat. We do not store card numbers.",
            "We do not collect payment details. Payment is taken in-chat.",
            "Payment happens in chat through the vendor checkout.",
            "The nonprofit takes payment in chat.",
        ):
            with self.subTest(wording=wording):
                self.assertEqual(self.part_problems("Test payments", f"{wording} [F8]", VENDOR), [message])

    def test_vendor_yes_conflicts_with_checkout_or_staff_in_the_same_sentence(self):
        report = VENDOR.replace(table_row(VENDOR, "| payment |"), "| payment | yes | F8 |", 1)
        report = report.replace("| refund | not found | F20 |", "| refund | yes | F8 |", 1)
        for sentence, workflows in (
            ("Payment and refund rows refer to hosted checkout or staff controls.", ("payment", "refund")),
            ("Payments go only through hosted checkout.", ("payment",)),
            ("Payment is limited to hosted checkout.", ("payment",)),
            ("We could not confirm whether payment is limited to hosted checkout.", ("payment",)),
            ("In the vendor dashboard, STAFF issue refunds.", ("refund",)),
            ("The checkout is documented. Payment and refunds are available through the API.", ()),
        ):
            with self.subTest(sentence=sentence):
                restricted = report.replace("| Workflow |", f"{sentence}\n\n| Workflow |", 1)
                self.assertEqual(check.check_report(restricted, VENDOR_FINDINGS), [
                    f"REPORT.md: section 4, {workflow}: the text says it goes through the vendor's checkout or staff, so it is not \"yes\""
                    for workflow in workflows
                ])
        table = "\n\n| System | Details |\n|---|---|\n| Vendor | Payment uses checkout. Staff issue refunds. |"
        self.assertEqual(check.check_report(report.replace("| Workflow |", f"{table}\n\n| Workflow |", 1),
                                            VENDOR_FINDINGS), [])

    def test_table_claims_cannot_cite_only_not_found_findings(self):
        for number, heading in ((4, "The systems and the way in"),
                                (8, "The front desk for this business"), (10, "How to check it")):
            end = section(VENDOR, number).rstrip()
            lead = f"## {number}. {heading}\n{end}"
            for header, cell in (("Details", "Refunds are automatic. [F20, F21]"),
                                 ("Findings", "F20; F21")):
                with self.subTest(section=number, column=header):
                    table = f"\n\n| Workflow | Claim | {header} |\n|---|---|---|\n| Refund | Refunds are automatic. | {cell} |"
                    self.assertIn(
                        f"REPORT.md: section {number}, Refund: cites only not-found findings for a claim",
                        self.problems(lead, lead + table, VENDOR),
                    )

    def test_table_citations_allow_an_explicit_gap_or_found_evidence(self):
        row = "| refund | not found | F20 |"
        for wording in ("not found", "unknown", "could not verify", "cannot verify", "no evidence",
                        "not documented", "Not listed in the directory", "no documented process",
                        "none found", "not available"):
            with self.subTest(wording=wording):
                table = f"\n\n| Feature | Details |\n|---|---|\n| Refund | {wording}: refunds [F20]. |"
                self.assertEqual(self.problems(row, row + table, VENDOR), [])
        table = "\n\n| Feature | Details |\n|---|---|\n| Refund | A test charge exists. [F8, F20] |"
        self.assertEqual(self.problems(row, row + table, VENDOR), [])

    def test_malformed_rows_get_row_diagnostics(self):
        for example, prefix, cut, message in (
            (EXAMPLE, "| choose |", "| choose |",
             'job "Hire a kayak", step choose: needs what happens today and a finding, or "n/a: <reason>"'),
            (EXAMPLE, "| Hire a kayak | cancel |", "| Hire a kayak | cancel |",
             'job "Hire a kayak", outcome cancel: needs Expected and a finding, or "n/a: <reason>"'),
            (VENDOR, "| create |", "| create |",
             "section 4, create: needs yes, no, not found, vendor checkout only or staff only, and a finding"),
        ):
            row = table_row(example, prefix)
            for malformed in (cut, row + " extra |"):
                with self.subTest(row=malformed):
                    self.assertIn(f"REPORT.md: {message}", self.problems(row, f"{row}\n{malformed}", example))

    def test_vendor_table_only_for_vendor_systems(self):
        self.assertNotIn("vendor table", " ".join(check.check_report(EXAMPLE, FINDINGS)))

    def test_own_code_entry_points(self):
        report = replace_body(EXAMPLE, "## 4. The systems and the way in", "The hire page lists the price. [F1]")
        self.assertIn(
            "REPORT.md: section 4 needs the entry points: findings read in the code",
            check.check_report(report, FINDINGS),
        )

    def test_own_code_record_is_in_the_code(self):
        self.assertIn(
            "REPORT.md: section 10, Where the truth is kept: needs a finding read in the code",
            self.part_problems("Where the truth is kept", "The public hire page. [F1]"),
        )

    def test_own_code_needs_setup(self):
        self.assertIn(
            'REPORT.md: section 10 needs "### Setup and fixtures" with a finding',
            self.problems("### Setup and fixtures", "### Notes"),
        )

    def test_fixture_setup_needs_eight_words_besides_citations(self):
        for body in ("[F13]", *(f"Start the app with its seeded bookings. {citation}"
                                for citation in ("[F13]", "[F13; F14]", "[F13 F14]"))):
            with self.subTest(body=body):
                self.assertIn(
                    'REPORT.md: section 10 needs "### Setup and fixtures" with a finding',
                    self.part_problems("Setup and fixtures", body),
                )
        self.assertEqual(self.part_problems("Setup and fixtures", "Start the local app with its seeded bookings. [F13]"), [])

    def test_own_code_from_outside_needs_no_setup(self):
        report = EXAMPLE.replace("Depth: with the code", "Depth: outside", 1)
        report = report[:report.index("### Setup and fixtures")] + report[report.index("## 11. Decisions"): ]
        report = replace_body(report, "### Where the truth is kept", "Cannot be seen from here. [F10]")
        report = replace_body(report, "### Access a test needs", "None.")
        report = replace_body(report, "### Test payments", "n/a: payment setup was not seen")
        kinds = {"public page", "not found"}
        findings = {finding_id: row for finding_id, row in FINDINGS.items() if row["known"] in kinds}
        outcomes = section(report, 10).split("### Where the truth is kept")[0]
        public_outcomes = re.sub(r" \[F(?:6|14)\]", "", outcomes)
        public_outcomes = re.sub(r"(?m)^(\| Hire a kayak \| [^|]+ \| )", r"\1Actual result unknown outside. Test for this result. ",
                                 public_outcomes)
        report = report.replace(outcomes, public_outcomes, 1)
        report = re.sub(r"\bF[0-9]+\b", lambda match: match[0] if match[0] in findings else "F10", report)
        self.assertEqual(check.check_report(report, findings), [])
