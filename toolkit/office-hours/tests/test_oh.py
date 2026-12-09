import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

OFFICE_HOURS = Path(__file__).resolve().parents[1]
REPOSITORY = OFFICE_HOURS.parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
STUB = OFFICE_HOURS.parent / "front-door" / "stub-business" / "bridge.json"


class OfficeHoursTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "agent-access"
        shutil.copytree(FIXTURES / "valid", self.directory)
        source = self.directory.parent / "stub-business"
        source.mkdir()
        shutil.copyfile(STUB.parent / "server.ts", source / "server.ts")

    def read(self, name):
        return json.loads((self.directory / f"{name}.json").read_text())

    def write(self, name, value):
        path = self.directory / f"{name}.json"
        if path.is_symlink():
            path.unlink()
        path.write_text(json.dumps(value), encoding="utf-8")

    def run_oh(self, command, *args, directory=None):
        return subprocess.run(
            [sys.executable, "-B", str(OFFICE_HOURS / "oh.py"), command,
             str(directory or self.directory), *args],
            capture_output=True, text=True, check=False,
        )

    def ok(self, command, *args, **kwargs):
        result = self.run_oh(command, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def fault(self, expected, *args):
        result = self.run_oh("validate", *args)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(expected, result.stderr)

    def queue_clean(self):
        self.write("decisions", {"decisions": []})
        self.ok("queue")
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            row["found"] = "Nothing found, looked in: customer and staff handlers"
        self.write("decisions", decisions)

    def docs_mode(self):
        inventory = self.read("inventory")
        inventory["mode"] = "docs"
        inventory["read_at"] = "API guide, 2026-11-23"
        inventory["signin"]["where"] = ["https://shop.test/api#signin"]
        for action in inventory["actions"]:
            action.update(where=["https://shop.test/api#bookings"], confidence="documented")
        self.write("inventory", inventory)
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            row["citations"] = ["https://shop.test/api#bookings"]
        self.write("decisions", decisions)
        enablement = self.read("map")
        enablement["mode"] = "docs"
        self.write("map", enablement)
        bridge = self.read("bridge")
        bridge["implementation"] = "adapter"
        self.write("bridge", bridge)
        return inventory, enablement


    def finding(self, id_):
        decisions = self.read("decisions")
        row = next(row for row in decisions["decisions"] if row["id"] == id_)
        row["found"] = "Nothing found, looked in: customer and staff handlers"
        self.write("decisions", decisions)

    def rejected(self, expected, command, *args):
        result = self.run_oh(command, *args)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(expected, result.stderr)

    def test_fix_bridge_requires_bank_to_be_queued(self):
        self.write("decisions", {"decisions": []})
        self.fault("missing required question OH-01")
        self.rejected("missing required question OH-01", "next")

    def test_fix_bridge_rejects_pending_bank_question(self):
        self.write("bridge", self.read("bridge"))
        self.queue_clean()
        self.assertIn("OH-01", self.read("bridge")["open_blocking"])
        self.fault("pending question OH-01")
        self.fault("bridge.json: /open_blocking: blocked by pending decision OH-01")

    def test_fix_map_rejects_open_decision_citation(self):
        self.ok("answer", "OH-08", "--open", "--by", "owner")
        self.fault("/actions/0/decisions/0: OH-08 must be decided", "--stage", "map")

    def test_fix_scan_alone_cannot_authorize_open_read(self):
        enablement = self.read("map")
        enablement["actions"][0]["decisions"] = ["scan"]
        self.write("map", enablement)
        self.fault("/actions/0/mark: open_read requires a stakeholder decision", "--stage", "map")

    def test_fix_blocking_question_cannot_be_not_applicable(self):
        self.queue_clean()
        decisions = self.read("decisions")
        decisions["decisions"][0].update(status="not_applicable", reason="The agent says so.")
        self.write("decisions", decisions)
        self.fault("blocking questions cannot be not_applicable", "--stage", "decisions")

    def test_fix_always_confirm_skip_requires_evidence(self):
        self.queue_clean()
        decisions = self.read("decisions")
        row = next(row for row in decisions["decisions"] if row["id"] == "OH-08")
        row.update(status="not_applicable", reason="No signed-in reads.")
        row["citations"] = []
        self.write("decisions", decisions)
        self.fault("/citations: at least one citation", "--stage", "decisions")
        row.update(found="No signed-in reads.", citations=["stub-business/server.ts:127"])
        self.write("decisions", decisions)
        self.ok("queue")

    def test_fix_scan_cannot_decide_intent_or_operations(self):
        self.queue_clean()
        for id_ in ("OH-01", "OH-03", "OH-04", "OH-18"):
            with self.subTest(id=id_):
                self.finding(id_)
                self.rejected("must be confirmed by the stakeholder",
                              "answer", id_, "--choice", "a", "--by", "scan")

    def test_fix_scan_requires_real_contained_source_lines(self):
        self.queue_clean()
        root = self.directory.parent / "business"
        root.mkdir()
        shutil.copytree(self.directory.parent / "stub-business", root / "stub-business")
        outside = root.parent / "outside.go"
        outside.write_text("outside\n")
        (root / "web.go").write_text("current code\n")
        (root / "escape.go").symlink_to(outside)
        for citation, expected in (
            ("no.go:1", "file and line must exist"),
            ("web.go:2", "file and line must exist"),
            ("../outside.go:1", "must stay inside the business root"),
            ("escape.go:1", "must stay inside the business root"),
        ):
            with self.subTest(citation=citation):
                decisions = self.read("decisions")
                row = next(row for row in decisions["decisions"] if row["id"] == "OH-12")
                row.update(found="The account handler lists its public fields.", citations=[citation])
                self.write("decisions", decisions)
                self.rejected(expected, "answer", "OH-12", "--text", "Name and email",
                              "--by", "scan", "--business-root", str(root))
        row["citations"] = ["web.go:1"]
        self.write("decisions", decisions)
        self.ok("answer", "OH-12", "--text", "Name and email", "--by", "scan",
                "--business-root", str(root))
        self.assertEqual(self.read("decisions")["decisions"][11]["answered_by"], "scan")

    def test_code_inventory_citations_must_resolve_inside_business_root(self):
        for location, citation, expected in (
            ("/signin/where", "missing.go:1", "file and line must exist"),
            ("/signin/where", "../outside.go:1", "must stay inside the business root"),
            ("/actions/0/where", "stub-business/server.ts:99999", "file and line must exist"),
            ("/actions/0/policies", "missing.go:1", "file and line must exist"),
            ("/actions/0/read_side_effects/0/where", "../outside.go:1", "must stay inside the business root"),
        ):
            with self.subTest(location=location, citation=citation):
                inventory = json.loads((FIXTURES / "valid/inventory.json").read_text())
                inventory["actions"][0]["read_side_effects"] = [
                    {"change": "Ends expired holds", "where": ["stub-business/server.ts:127"]},
                ]
                row = inventory
                *parents, key = location.strip("/").split("/")
                for part in parents:
                    row = row[int(part)] if isinstance(row, list) else row[part]
                row[key] = [citation]
                self.write("inventory", inventory)
                self.fault(f"inventory.json: {location}/0: {expected}", "--stage", "inventory")

    def test_code_decision_findings_and_skip_evidence_must_resolve(self):
        decisions = self.read("decisions")
        rows = decisions["decisions"]
        row = rows[1]
        row["citations"] = ["missing.go:99999"]
        self.write("decisions", decisions)
        fault = "decisions.json: /decisions/1/citations/0: file and line must exist"
        with self.subTest(entry="finding", command="validate"):
            self.fault(fault, "--stage", "decisions")
        with self.subTest(entry="finding", command="next"):
            self.rejected(fault, "next")
        row["citations"] = ["stub-business/server.ts:127"]
        row = rows[0]
        for key in ("answer", "answered_by", "at", "note", "action_decisions"):
            row.pop(key, None)
        row.update(status="not_applicable", reason="No signed-in reads.", citations=["missing.go:5"])
        self.write("decisions", decisions)
        with self.subTest(entry="always-confirm skip"):
            self.fault("decisions.json: /decisions/0/citations/0: file and line must exist", "--stage", "decisions")

    def test_docs_citations_check_form_without_checking_files(self):
        inventory, _ = self.docs_mode()
        action = inventory["actions"][0]
        evidence = ["https://unreachable.invalid/guide#policy"]
        action["policies"] = evidence
        action["read_side_effects"] = [{"change": "Ends expired holds", "where": evidence}]
        self.write("inventory", inventory)
        self.ok("queue")
        action["policies"] = ["https://unreachable.invalid/guide"]
        self.write("inventory", inventory)
        self.fault("/actions/0/policies/0: expected URL#section", "--stage", "inventory")

    def test_fix_invalid_scan_answer_cannot_be_hand_written(self):
        decisions = self.read("decisions")
        row = next(row for row in decisions["decisions"] if row["id"] == "OH-08")
        row["answered_by"] = "scan"
        self.write("decisions", decisions)
        self.fault("/answered_by: must be confirmed by the stakeholder", "--stage", "decisions")

    def test_fix_finding_required_at_decisions_gate_next_and_answer(self):
        self.write("decisions", {"decisions": []})
        self.ok("queue")
        self.fault("/found: record a finding", "--stage", "decisions")
        self.rejected("/found: record a finding", "next")
        self.rejected("/found: record a finding", "answer", "OH-01", "--choice", "a", "--by", "owner")
        self.finding("OH-01")
        self.assertIn("Nothing found, looked in: customer and staff handlers", self.ok("next"))

    def test_fix_choice_retains_required_note_and_history(self):
        self.queue_clean()
        self.finding("OH-18")
        decisions = self.read("decisions")
        row = next(row for row in decisions["decisions"] if row["id"] == "OH-18")
        row.update(status="open", answer="don't know yet", answered_by="owner", at="2026-11-23T00:00:00Z")
        self.write("decisions", decisions)
        self.rejected("/note: this option requires a note", "answer", "OH-18", "--choice", "a", "--by", "owner")
        self.ok("answer", "OH-18", "--choice", "a", "--note", "Sam, support lead", "--by", "owner")
        self.ok("answer", "OH-18", "--text", "New owner", "--note", "Lou", "--by", "owner")
        row = self.read("decisions")["decisions"][17]
        self.assertEqual((row["answer"], row["note"], row["history"][-1]["note"]),
                         ("New owner", "Lou", "Sam, support lead"))

    def test_fix_each_action_must_be_listed_and_agree_with_the_mark(self):
        next_question = self.read("decisions")
        row = next(row for row in next_question["decisions"] if row["id"] == "OH-08")
        row["status"] = "pending"
        for key in ("answer", "answered_by", "at", "action_decisions"):
            row.pop(key, None)
        self.write("decisions", {"decisions": [row]})
        self.assertIn("A-02  See my account summary", self.ok("next"))
        self.rejected("missing action A-02", "answer", "OH-08", "--choice", "a", "--action",
                      "A-01=open_read", "--by", "owner")
        self.ok("answer", "OH-08", "--choice", "a", "--action", "A-01=hand_off", "--action",
                "A-02=open_read", "--by", "owner")
        self.fault("OH-08 records hand_off for A-01", "--stage", "map")

    def test_fix_conflicting_per_action_answers_cannot_authorize_a_read(self):
        decisions = self.read("decisions")
        row = next(row for row in decisions["decisions"] if row["id"] == "OH-10")
        row["action_decisions"]["A-01"] = "hand_off"
        self.write("decisions", decisions)
        self.fault("OH-10 records hand_off for A-01", "--stage", "map")

    def test_fix_docs_queue_switches_signin_and_adds_blocking_completeness(self):
        self.docs_mode()
        self.write("bridge", self.read("bridge"))
        self.queue_clean()
        rows = {row["id"]: row for row in self.read("decisions")["decisions"]}
        self.assertEqual(rows["OH-05"]["recommended"], "b")
        self.assertIn("typed email code", rows["OH-05"]["why"])
        self.assertIn("OH-31", rows)
        self.assertTrue(rows["OH-31"]["blocking"])
        self.assertIn("OH-31", self.read("bridge")["open_blocking"])

    def test_fix_docs_unknown_read_and_write_require_named_stakeholder_decisions(self):
        inventory, enablement = self.docs_mode()
        inventory["actions"][0]["confidence"] = "unknown"
        enablement["actions"][0]["decisions"] = ["OH-19"]
        self.write("inventory", inventory)
        self.write("map", enablement)
        self.fault("/note: record what each", "--stage", "map")
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            if row["id"] in ("OH-08", "OH-10"):
                row["note"] = "A-01 is a read with no writes."
        self.write("decisions", decisions)
        self.fault("requires a stakeholder decision naming A-01", "--stage", "map")
        enablement["actions"][0]["decisions"] = ["OH-08"]
        self.write("map", enablement)
        self.ok("validate", "--stage", "map")

        inventory["actions"][0].update(confidence="documented", changes=["booking"])
        self.write("inventory", inventory)
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            if row["id"] in ("OH-08", "OH-09"):
                for key in ("answer", "answered_by", "at", "note", "action_decisions"):
                    row.pop(key, None)
                row["status"] = "pending"
        self.write("decisions", decisions)
        enablement["actions"][0]["mark"] = "needs_approval"
        enablement["actions"][0]["decisions"] = ["OH-19"]
        enablement["actions"][1]["decisions"] = ["OH-10"]
        self.write("map", enablement)
        self.fault("documentation-only writes default to hand_off", "--stage", "map")

    def test_fix_named_docs_confirmation_states_the_call_effects(self):
        inventory, _ = self.docs_mode()
        inventory["actions"][0]["confidence"] = "unknown"
        self.write("inventory", inventory)
        decisions = self.read("decisions")
        next(row for row in decisions["decisions"] if row["id"] == "OH-10")["note"] = "A-01 only reads."
        self.write("decisions", decisions)
        args = ("OH-08", "--choice", "a", "--by", "owner",
                "--action", "A-01=open_read", "--action", "A-02=open_read")
        self.rejected("/note: record what each", "answer", *args)
        self.ok("answer", *args, "--note", "A-01 returns fittings without changing records.")
        self.ok("validate", "--stage", "map")

    def test_fix_public_only_or_platform_owned_cannot_ship_a_signed_in_bridge(self):
        for id_, key in (("OH-04", "c"), ("OH-01", "b")):
            with self.subTest(id=id_):
                decisions = self.read("decisions")
                self.ok("answer", id_, "--choice", key, "--by", "owner")
                self.fault(f"signed-in bridge stopped by {id_}")
                self.write("decisions", decisions)

    def test_fix_case_sensitive_identifiers_cannot_use_password(self):
        self.ok("answer", "OH-27", "--choice", "c", "--by", "owner", "--note",
                "Exact case-sensitive comparison with accent sensitivity.")
        self.fault("/signin/methods: case-sensitive identifiers cannot use password sign-in")

    def test_fix_free_text_cannot_bypass_identifier_signin_branch(self):
        self.rejected("/answer: choose a listed option", "answer", "OH-27", "--text",
                      "The business keeps exact case-sensitive matching.", "--by", "owner")

    def test_fix_existing_read_mutation_requires_bridge_requirement(self):
        self.add_effectful_read()
        bridge = self.read("bridge")
        for requirements in (None, ["Do not expire holds."]):
            with self.subTest(requirements=requirements):
                if requirements is None:
                    bridge["operations"][0].pop("requirements", None)
                else:
                    bridge["operations"][0]["requirements"] = requirements
                self.write("bridge", bridge)
                self.fault("/operations/0/requirements: describe the read-only replacement")
        bridge["operations"][0]["requirements"] = ["Do not expire holds.", "Report lapsed holds as ended."]
        self.write("bridge", bridge)
        self.ok("validate")

    def add_effectful_read(self):
        inventory = self.read("inventory")
        inventory["actions"][0]["read_side_effects"] = [
            {"change": "Ends expired holds", "where": ["stub-business/server.ts:127"]},
        ]
        self.write("inventory", inventory)
        bridge = self.read("bridge")
        bridge["operations"][0]["requirements"] = ["Do not expire holds.", "Report lapsed holds as ended."]
        self.write("bridge", bridge)

    def test_effectful_open_read_requires_stale_state_decision(self):
        self.add_effectful_read()
        self.ok("answer", "OH-28", "--open", "--by", "owner")
        with self.subTest(check="sync"):
            self.assertIn("OH-28", self.read("bridge")["open_blocking"])
        with self.subTest(check="validate"):
            self.fault("/open_blocking: blocked by open decision OH-28")
        bridge = self.read("bridge")
        bridge["open_blocking"] = []
        self.write("bridge", bridge)
        with self.subTest(check="validate even with hand-edited blockers"):
            self.fault("/open_blocking: blocked by open decision OH-28")
        self.ok("queue")
        with self.subTest(check="queue refresh"):
            self.assertEqual(self.read("bridge")["open_blocking"], ["OH-28"])
        self.ok("answer", "OH-28", "--choice", "a", "--note", "Show it as ended.", "--by", "owner")
        self.assertEqual(self.read("bridge")["open_blocking"], [])
        self.ok("validate")

    def test_effectful_open_read_can_use_an_action_specific_stale_state_question(self):
        self.add_effectful_read()
        self.ok("answer", "OH-28", "--open", "--by", "owner")
        decisions = self.read("decisions")
        decisions["decisions"].append({
            "id": "SQ-1", "status": "pending", "family": "Stale holds",
            "asked": "What should expired fitting holds show?",
            "found": "The fittings page ends expired holds.", "citations": ["stub-business/server.ts:127"],
            "options": [{"key": "a", "label": "Ended", "cost": "Compute effective state"},
                        {"key": "b", "label": "Check the site", "cost": "Extra step"}],
            "recommended": "a", "why": "Explain the outcome.", "changes": ["bridge.operations[].requirements"],
            "stale_state_for": ["A-01"], "scan_may_answer": True,
        })
        self.write("decisions", decisions)
        self.rejected("must be confirmed by the stakeholder", "answer", "SQ-1", "--choice", "a", "--by", "scan")
        self.ok("answer", "SQ-1", "--open", "--by", "owner")
        self.assertEqual(self.read("bridge")["open_blocking"], ["SQ-1"])
        self.fault("/open_blocking: blocked by open decision SQ-1")
        self.ok("answer", "SQ-1", "--choice", "a", "--by", "owner")
        self.assertEqual(self.read("bridge")["open_blocking"], [])
        self.ok("validate")
        decisions = self.read("decisions")
        decisions["decisions"][-1]["stale_state_for"] = ["A-02"]
        self.write("decisions", decisions)
        self.fault("/open_blocking: blocked by open decision OH-28")

    def test_effectful_handoff_does_not_require_stale_state_decision(self):
        self.add_effectful_read()
        for id_ in ("OH-08", "OH-10"):
            self.ok("answer", id_, "--choice", "a", "--by", "owner",
                    "--action", "A-01=hand_off", "--action", "A-02=open_read")
        enablement = self.read("map")
        enablement["actions"][0]["mark"] = "hand_off"
        self.write("map", enablement)
        bridge = self.read("bridge")
        bridge["operations"] = []
        self.write("bridge", bridge)
        self.ok("answer", "OH-28", "--open", "--by", "owner")
        self.assertEqual(self.read("bridge")["open_blocking"], [])
        self.ok("validate")

    def test_read_mark_error_explains_where_to_record_incidental_writes(self):
        inventory = self.read("inventory")
        inventory["actions"][0]["changes"] = ["Ends expired holds"]
        self.write("inventory", inventory)
        self.rejected("record that under read_side_effects", "answer", "OH-08", "--choice", "a",
                      "--by", "owner", "--action", "A-01=open_read", "--action", "A-02=open_read")

    def test_fix_scan_question_and_stopper_lifecycle(self):
        self.write("bridge", self.read("bridge"))
        self.queue_clean()
        self.finding("OH-01")
        self.ok("answer", "OH-01", "--open", "--by", "owner")
        self.assertIn("platform-owned", [item["gap"] for item in self.read("map")["blockers"]])
        self.ok("answer", "OH-01", "--choice", "a", "--by", "owner")
        self.assertNotIn("OH-01", self.read("bridge")["open_blocking"])
        self.assertNotIn("platform-owned", [item["gap"] for item in self.read("map")["blockers"]])

        decisions = self.read("decisions")
        row = dict(decisions["decisions"][0], id="SQ-1", blocking=True, always_confirm=True,
                   family="Read behavior", asked="How should a stale record read?")
        row.pop("answer")
        row.pop("answered_by")
        row.pop("at")
        row.pop("history")
        row["status"] = "pending"
        self.write("decisions", {"decisions": [row]})
        self.assertIn("SQ-1", self.ok("next"))
        self.ok("answer", "SQ-1", "--open", "--note", "Needs the support owner", "--by", "unavailable")
        self.assertIn("SQ-1", self.read("bridge")["open_blocking"])
        self.assertIn("SQ-1", [item["from"] for item in self.read("map")["blockers"]])
        self.ok("answer", "SQ-1", "--text", "Show the latest confirmed state", "--by", "owner")
        self.assertNotIn("SQ-1", [item["from"] for item in self.read("map")["blockers"]])

    def test_fix_renderer_shows_open_items_and_owner_answers_compactly(self):
        self.ok("answer", "OH-08", "--open", "--note", "Waiting for access owner", "--by", "owner")
        self.ok("render")
        rendered = (self.directory / "OFFICE-HOURS.md").read_text()
        self.assertLess(rendered.index("Open decisions"), rendered.index("Enablement map"))
        self.assertIn("Waiting for access owner", rendered)
        self.assertIn("A-01 — See my fitting", rendered)
        self.assertNotIn("**Options**", rendered)
        self.assertNotIn("False", rendered)

    def test_report_separates_question_answer_note_and_scan_finding(self):
        decisions = self.read("decisions")
        rows = decisions["decisions"]
        next(row for row in rows if row["id"] == "OH-01").update(
            asked="Who can build this?", answer="a", answered_by="owner",
            note="Use the front door.", found="The shop owns\nits handlers.")
        next(row for row in rows if row["id"] == "OH-12").update(answered_by="scan")
        self.write("decisions", decisions)
        self.ok("answer", "OH-28", "--open", "--by", "unavailable")
        self.ok("render")
        rendered = (self.directory / "OFFICE-HOURS.md").read_text()
        self.assertIn("Who can build this?\n  - Answer (owner) —", rendered)
        self.assertIn(" — Use the front door.", rendered)
        self.assertIn("Scan finding — The shop owns its handlers.", rendered)
        for source in ("scan", "reference", "open"):
            self.assertIn(f"Answer ({source}) —", rendered)

    def test_init_creates_the_files(self):
        fresh = self.directory / "new"
        self.ok("init", "--mode", "docs", directory=fresh)
        self.assertEqual({item.name for item in fresh.iterdir()},
                         {"intent.md", "inventory.json", "decisions.json", "map.json", "bridge.json"})
        self.assertEqual(json.loads((fresh / "inventory.json").read_text())["mode"], "docs")

    def test_inventory_row_without_citation_fails(self):
        inventory = self.read("inventory")
        inventory["actions"][0]["where"] = []
        self.write("inventory", inventory)
        self.fault("inventory.json: /actions/0/where: at least one citation", "--stage", "inventory")

    def test_code_mode_citation_must_be_path_line(self):
        inventory = self.read("inventory")
        inventory["actions"][0]["where"] = ["web.go"]
        self.write("inventory", inventory)
        self.fault("inventory.json: /actions/0/where/0: expected path:line", "--stage", "inventory")
        inventory["actions"][0]["where"] = ["stub-business/server.ts:127"]
        self.write("inventory", inventory)
        self.ok("validate", "--stage", "inventory")

    def test_docs_mode_citation_must_be_url_with_section(self):
        inventory, _ = self.docs_mode()
        inventory["actions"][0]["where"] = ["https://shop.test/api"]
        self.write("inventory", inventory)
        self.fault("inventory.json: /actions/0/where/0: expected URL#section", "--stage", "inventory")
        inventory["actions"][0]["where"] = ["https://shop.test/api#bookings"]
        self.write("inventory", inventory)
        self.ok("validate", "--stage", "inventory")

    def test_queue_adds_all_applicable_bank_questions(self):
        self.queue_clean()
        rows = self.read("decisions")["decisions"]
        bank = json.loads((OFFICE_HOURS / "questions.json").read_text())
        self.assertEqual({row["id"] for row in rows}, {row["id"] for row in bank if not row.get("docs_only")})
        self.assertTrue(all(row["status"] == "pending" for row in rows))
        self.assertIn("OH-30", {row["id"] for row in rows})
        self.assertNotIn("OH-31", {row["id"] for row in rows})
        self.ok("queue")
        self.assertEqual(self.read("decisions")["decisions"], rows)

    def test_next_prints_exactly_one_question_in_the_layout(self):
        self.queue_clean()
        out = self.ok("next")
        self.assertRegex(out, r"^OH-01  .*\nFound: .*\nQuestion: ")
        self.assertEqual(out.count("\nQuestion:"), 1)
        self.assertIn("\nRecommend: a,", out)
        self.assertIn('\nOr answer: "don\'t know yet"', out)

    def test_next_asks_blocking_questions_first(self):
        self.queue_clean()
        for question in ("OH-01", "OH-03", "OH-04"):
            self.assertEqual(self.ok("next").split()[0], question)
            details = ("--note", "Bench Fittings at the local host") if question == "OH-03" else ()
            self.ok("answer", question, "--choice", "a", "--by", "owner", *details)

    def test_answer_before_next_is_enforced(self):
        self.queue_clean()
        self.assertEqual(self.ok("next"), self.ok("next"))
        result = self.run_oh("answer", "OH-03", "--choice", "a", "--by", "owner")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("OH-01", result.stderr)
        self.assertEqual(self.ok("next").split()[0], "OH-01")

    def test_open_answer_is_recorded_open_and_listed(self):
        self.ok("answer", "OH-08", "--open", "--by", "owner")
        row = self.read("decisions")["decisions"][0]
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["answer"], "don't know yet")
        self.assertIn("OH-08", self.read("map")["open_decisions"])
        self.fault("OH-08 must be decided", "--stage", "map")

    def test_free_text_answer_is_recorded_verbatim(self):
        self.ok("answer", "OH-08", "--text", "only on weekdays", "--by", "owner",
                "--action", "A-01=open_read", "--action", "A-02=open_read")
        self.assertEqual(self.read("decisions")["decisions"][0]["answer"], "only on weekdays")

    def test_changed_answer_keeps_history(self):
        self.ok("answer", "OH-08", "--text", "first", "--by", "owner",
                "--action", "A-01=open_read", "--action", "A-02=open_read")
        self.ok("answer", "OH-08", "--choice", "b", "--by", "owner",
                "--action", "A-01=hand_off", "--action", "A-02=hand_off")
        decision = self.read("decisions")["decisions"][0]
        self.assertEqual(decision["answer"], "b")
        self.assertEqual([entry["answer"] for entry in decision["history"]], ["a", "first"])

    def test_action_that_moves_money_cannot_be_open_read(self):
        inventory = self.read("inventory")
        inventory["actions"][0].update(money="takes", changes=["deposit"])
        self.write("inventory", inventory)
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            if row["id"] == "OH-08":
                del row["action_decisions"]["A-01"]
            if row["id"] == "OH-09":
                row["action_decisions"] = {"A-01": "needs_approval"}
        self.write("decisions", decisions)
        enablement = self.read("map")
        enablement["actions"][0]["decisions"] = ["OH-10"]
        self.write("map", enablement)
        self.fault("map.json: /actions/0/mark: open_read cannot change records or move money", "--stage", "map")

    def test_every_action_needs_exactly_one_mark(self):
        for extra in (False, True):
            with self.subTest(duplicate=extra):
                enablement = self.read("map")
                original = list(enablement["actions"])
                enablement["actions"] = original + original[:1] if extra else original[1:]
                self.write("map", enablement)
                self.fault("exactly one mark for A-01", "--stage", "map")
                enablement["actions"] = original
                self.write("map", enablement)

    def test_operation_must_come_from_open_read_actions(self):
        enablement = self.read("map")
        enablement["actions"][0]["mark"] = "hand_off"
        self.write("map", enablement)
        enablement["actions"][0]["decisions"] = ["scan"]
        self.write("map", enablement)
        self.fault("bridge.json: /operations/0/from_actions/0: A-01 must be marked open_read")

    def test_open_blocking_decision_fails_bridge_validation(self):
        self.write("bridge", self.read("bridge"))
        self.queue_clean()
        for question in ("OH-01", "OH-03"):
            details = ("--note", "Bench Fittings at the local host") if question == "OH-03" else ()
            self.ok("answer", question, "--choice", "a", "--by", "owner", *details)
        self.ok("answer", "OH-04", "--open", "--by", "owner")
        self.fault("bridge.json: /open_blocking: blocked by open decision OH-04")

    def test_open_blocking_field_must_equal_open_blocking_decisions(self):
        bridge = self.read("bridge")
        self.write("bridge", bridge)
        self.queue_clean()
        for question in ("OH-01", "OH-03"):
            details = ("--note", "Bench Fittings at the local host") if question == "OH-03" else ()
            self.ok("answer", question, "--choice", "a", "--by", "owner", *details)
        self.ok("answer", "OH-04", "--open", "--by", "owner")
        self.assertEqual(self.read("bridge")["open_blocking"], ["OH-04", "OH-05", "OH-27"])
        self.write("bridge", bridge)
        self.fault("bridge.json: /open_blocking: must equal open blocking decisions", "--stage", "bridge")

    def test_password_method_requires_verify_password(self):
        bridge = self.read("bridge")
        del bridge["calls"]["verify_password"]
        self.write("bridge", bridge)
        self.fault("bridge.json: /calls/verify_password: required", "--stage", "bridge")

    def test_real_looking_email_in_description_fails(self):
        bridge = self.read("bridge")
        bridge["operations"][0]["description"] = "Contact jo@" + "private" + ".example"
        self.write("bridge", bridge)
        self.fault("bridge.json: /operations/0/description: email addresses", "--stage", "bridge")
        bridge["operations"][0]["description"] = "Contact jo@example.test"
        self.write("bridge", bridge)
        self.ok("validate", "--stage", "bridge")

    def test_docs_mode_write_actions_default_to_hand_off(self):
        inventory, enablement = self.docs_mode()
        inventory["actions"].append({
            "id": "A-03", "action": "Request a replacement fitting", "who": "signed-in customer",
            "where": ["https://shop.test/api#replacement"], "reads": [], "changes": ["booking"],
            "money": "none", "undoable": "within a limit", "policies": [],
            "reached_today": "api", "confidence": "unknown",
        })
        self.write("inventory", inventory)
        enablement["actions"].append({
            "id": "A-03", "mark": "not_offered", "reason": "The API describes a write.",
            "decisions": ["scan"],
        })
        self.write("map", enablement)
        decisions = self.read("decisions")
        for row in decisions["decisions"]:
            if row["id"] in ("OH-09", "OH-10"):
                for key in ("answer", "answered_by", "at", "note", "action_decisions"):
                    row.pop(key, None)
                row["status"] = "pending"
        self.write("decisions", decisions)
        self.fault("map.json: /actions/2/mark: documentation-only writes default to hand_off", "--stage", "map")
        enablement["actions"][2]["mark"] = "hand_off"
        self.write("map", enablement)
        self.ok("validate", "--stage", "map")

    def test_render_is_deterministic_and_opens_with_the_docs_only_banner(self):
        self.docs_mode()
        self.ok("render")
        rendered = self.directory / "OFFICE-HOURS.md"
        first = rendered.read_bytes()
        self.assertTrue(first.startswith(
            b"Written from documentation only. Nothing here was checked against running code.\n"
        ))
        for phrase in (b"See my fitting", b"OH-08", b"Open for reading", b"list_my_bookings"):
            self.assertIn(phrase, first)
        self.ok("render")
        self.assertEqual(rendered.read_bytes(), first)

    def test_shared_invalid_bridge_fixtures(self):
        fixtures = sorted((FIXTURES / "bridge-invalid").glob("*.json"))
        fields = json.loads((FIXTURES / "bridge-invalid-fields.json").read_text())
        self.assertEqual(set(fields), {fixture.name for fixture in fixtures})
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                self.write("bridge", json.loads(fixture.read_text()))
                self.fault(f"bridge.json: {fields[fixture.name]}:", "--stage", "bridge")

    def test_stub_outputs_validate(self):
        self.write("bridge", json.loads(STUB.read_text()))
        self.ok("validate")

    def test_shared_valid_bridge_fixture(self):
        self.ok("validate")


if __name__ == "__main__":
    unittest.main()
