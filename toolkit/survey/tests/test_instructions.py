from pathlib import Path
import re
import unittest

from toolkit.survey import check


SURVEY_DIR = Path(__file__).resolve().parents[1]
INSTRUCTIONS = {
    name: (SURVEY_DIR / name).read_text(encoding="utf-8")
    for name in ("SKILL.md", "walk.md", "code.md", "report.md", "findings.md")
}
SKILL = INSTRUCTIONS["SKILL.md"]
WALK = INSTRUCTIONS["walk.md"]
CODE_PAGE = INSTRUCTIONS["code.md"]
REPORT_PAGE = INSTRUCTIONS["report.md"]
FINDINGS_PAGE = INSTRUCTIONS["findings.md"]
CHECK_KIT = (SURVEY_DIR.parents[1] / "scripts" / "check-kit.mjs").read_text(encoding="utf-8")
FIXED = (
    "From outside you only look: no accounts, no forms sent, no slots held.",
    "The customer never opens a browser or a page.",
    "What could not be found is listed, not guessed.",
    "A task that waits on the owner or on access says exactly what it waits for.",
    "Ask the owner once, at the end, and only what could not be seen.",
    "A system that a vendor runs is not a reason to stop.",
    "The findings file never holds customer records, passwords, keys or card details.",
    "A report from public pages alone never needs code or test access to pass.",
    "Ask for access, never for passwords, keys, card numbers or customer records.",
    "Every question for the owner closes a gap and unblocks a task.",
)


class InstructionTests(unittest.TestCase):
    def test_skill_front_matter(self):
        self.assertRegex(SKILL, r"\A---\nname: survey\ndescription: Use when [^\n]+\n---\n")

    def test_skill_carries_the_fixed_sentences(self):
        for sentence in FIXED:
            self.assertIn(sentence, SKILL)

    def test_short_form_evaluates_what_the_business_exposes(self):
        short_form = SKILL.split("## Short form\n", 1)[1].split("\n## ", 1)[0]
        evaluation = short_form.split("### Evaluate what to expose\n", 1)[1]
        parts = ("**Products or services.**", "**Lookups.**", "**Workflows.**",
                 "**What stays with the platform.**")
        self.assertEqual([part for part in parts if part in evaluation], list(parts))
        self.assertEqual(sorted(parts, key=evaluation.index), list(parts))
        self.assertEqual(evaluation.count("Worked example"), 1)
        self.assertIn("Start with [the evaluation](#evaluate-what-to-expose)", SKILL)

    def test_skill_numbers_the_nine_things(self):
        self.assertEqual(re.findall(r"^(\d)\. \*\*", SKILL, re.M), list("123456789"))

    def test_skill_names_both_header_lines(self):
        for label in ("Depth", "Runs on", "Surveyed", "Business"):
            self.assertIn(f"`{label}`", SKILL)
        for value in check.DEPTHS + check.RUNS_ON:
            self.assertIn(value, SKILL)

    def test_skill_teaches_findings_without_the_reference(self):
        for rule in (
            "one UTF-8 JSON object per line", "unique ID", "`NaN`, `Infinity` and `-Infinity`",
            "with control characters escaped", "out of the lookup used by `from`",
            "a host with no whitespace", "a numeric port", '"rendered": true',
            "Omit `rendered` otherwise", "Every branch must end at existing found findings",
            "cycles fail", "rows can be in any order",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, SKILL)
        for kind in check.KNOWN:
            self.assertRegex(SKILL, rf"(?m)^\| `{kind}` \|")

    def test_cited_addresses_exclude_credentials(self):
        for page in (SKILL, FINDINGS_PAGE):
            self.assertIn("Never put a credential in a cited address", page)
            self.assertIn("user info", page)
            self.assertIn("query parameter", page)

    def test_handover_requires_fetch_outside_and_business_root_with_code(self):
        handover = SKILL.split("## Hand over the report", 1)[1]
        self.assertIn("At `Depth: outside`, run the checker with `--fetch` before handing over", handover)
        self.assertIn("At `Depth: with the code`, also use `--business-root .`", handover)

    def test_findings_teach_quoting_visible_words_or_structured_data(self):
        self.assertIn("Quote words a visitor can see, or the page's structured data.", FINDINGS_PAGE)

    def test_instructions_cover_the_smoke_test_findings(self):
        for page, rule in (
            (SKILL, "Every task that names the owner or a decision in `Needs` must be unblocked"),
            (REPORT_PAGE, "a field recording money collected elsewhere"),
            (REPORT_PAGE, "`vendor checkout only`"),
            (REPORT_PAGE, "`staff only`"),
            (FINDINGS_PAGE, "A finding's quote must carry the fact it is cited for"),
            (REPORT_PAGE, "cite the reference file and its date in words"),
            (SKILL, "a finding about where a link goes must carry `href`"),
            (FINDINGS_PAGE, "A finding about where a link goes must carry `href`"),
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, page)

    def test_skill_links_everything(self):
        for target in (
            "walk.md", "code.md", "report.md", "findings.md", "knowledge/systems.json",
            "knowledge/systems.md", "knowledge/apps.md", "knowledge/standard.md", "check.py",
            "example/", "example-vendor/",
        ):
            self.assertIn(f"]({target})", SKILL)

    def test_walk_lists_the_steps_in_order(self):
        self.assertEqual(re.findall(r"^- `([a-z]+)`", WALK, re.M), list(check.STEPS))

    def test_report_page_has_the_outline(self):
        blocks = re.findall(r"(?ms)^```markdown\n(# Survey: [^\n]+\n.*?)^```$", REPORT_PAGE)
        self.assertEqual(len(blocks), 1)
        outline = blocks[0]
        self.assertIn("## Messages from the checker", REPORT_PAGE.split(outline, 1)[0])
        self.assertTrue(REPORT_PAGE.rstrip().endswith(outline + "```"))
        self.assertEqual(re.findall(r"^## (.+)$", outline, re.M), list(check.SECTIONS))
        self.assertNotRegex(outline.split(f"## {check.SECTIONS[-1]}\n", 1)[1], r"(?m)^#+ ")
        preamble, checks = outline.split("## 10. How to check it\n", 1)
        self.assertEqual(preamble.split("\n\n", 2)[1].splitlines(), [
            f"Depth: {' | '.join(check.DEPTHS)}",
            f"Runs on: {' | '.join(check.RUNS_ON)}",
            "Surveyed: <date like 2026-12-01>",
            "Business: <address or repository>",
        ])
        checks = checks.split("\n## ", 1)[0]
        self.assertEqual(
            re.findall(r"^### (.+)$", checks, re.M),
            [*check.CHECK_PARTS, "Setup and fixtures"],
        )
        outcomes = checks.split("\n### ", 2)[1]
        self.assertEqual(re.findall(r"^\| <name> \| ([^|]+) \|", outcomes, re.M), list(check.OUTCOMES))

    def test_report_requires_a_job_and_task_and_matching_job_names(self):
        self.assertIn("Include at least one job.", REPORT_PAGE)
        self.assertIn("Include at least one task.", REPORT_PAGE)
        self.assertIn("without a pipe", REPORT_PAGE)
        self.assertIn("Use the exact job names from section 3.", REPORT_PAGE)

    def test_report_teaches_outcome_evidence_and_success_states(self):
        self.assertIn("cite findings in the Findings cell", REPORT_PAGE)
        self.assertIn("Every success row needs concrete, nonempty, distinct Requested and Confirmed descriptions", REPORT_PAGE)
        self.assertIn("phone-only jobs", REPORT_PAGE)

    def test_report_scopes_truth_fallback_and_test_access(self):
        self.assertIn("For a vendor system at `Depth: with the owner`, cite a finding other than `not found`", REPORT_PAGE)
        self.assertIn("`Cannot be seen from here.` with a `not found` finding", REPORT_PAGE)
        self.assertIn("Cite a finding for every substantive access description, regardless of system.", REPORT_PAGE)
        self.assertIn("For a vendor system at `Depth: with the owner`, this part must give test access needs and cite a finding.", REPORT_PAGE)

    def test_report_names_valid_conflict_evidence(self):
        kinds = ", ".join(f"`{kind}`" for kind in check.KNOWN[:3]) + " or `owner`"
        self.assertIn(f"two distinct, disagreeing findings of kind {kinds}", REPORT_PAGE)
        self.assertIn("cite both in `Found` too", REPORT_PAGE)

    def test_findings_page_names_every_kind(self):
        for kind in check.KNOWN:
            self.assertIn(f"`{kind}`", FINDINGS_PAGE)

    def test_no_file_names_a_required_tool(self):
        banned_list = re.search(r"const banned = \[(.*?)\];", CHECK_KIT, re.S).group(1)
        for name, content in INSTRUCTIONS.items():
            for word in re.findall(r"'([^']+)'", banned_list):
                self.assertNotRegex(content, rf"(?i)\b{re.escape(word)}\b", f"{name} names {word}")

    def test_code_page_does_not_lean_on_the_old_step(self):
        for word in ("oh.py", "inventory.json", "decisions.json"):
            self.assertNotIn(word, CODE_PAGE)
