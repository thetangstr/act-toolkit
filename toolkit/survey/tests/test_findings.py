import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from toolkit.survey import check


EXAMPLE_TEXT = (
    Path(__file__).resolve().parents[1] / "example" / "findings.jsonl"
).read_text(encoding="utf-8")


class FindingsTests(unittest.TestCase):
    def problems(self, *, set=None, drop=(), strip=None, raw=None, ordered=False):
        if raw is None:
            rows = []
            for line in EXAMPLE_TEXT.splitlines():
                row = json.loads(line)
                finding_id = row["id"]
                if finding_id in drop:
                    continue
                row.update((set or {}).get(finding_id, {}))
                for field in (strip or {}).get(finding_id, ()):
                    row.pop(field, None)
                rows.append(json.dumps(row, ensure_ascii=False))
            raw = "\n".join(rows) + "\n"

        with TemporaryDirectory() as directory:
            path = Path(directory) / "findings.jsonl"
            path.write_bytes(raw.encode("utf-8"))
            if ordered:
                return check.read_checked_findings(path)[1]
            findings, reading_problems = check.read_findings(path)
            return reading_problems + check.check_findings(findings)

    def test_example_passes(self):
        self.assertEqual(self.problems(), [])

    def test_line_that_is_not_json(self):
        self.assertEqual(
            self.problems(raw='{"id": "F1"\n'),
            ["findings.jsonl:1: not JSON"],
        )

    def test_non_json_constants_reject_the_entire_line(self):
        for token in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(token=token):
                self.assertEqual(
                    self.problems(set={"F2": {"extra": [float(token)]}}),
                    ["findings.jsonl:2: not JSON"],
                )

    def test_bom_crlf_and_blank_lines(self):
        text = "\ufeff" + EXAMPLE_TEXT.replace("\n", "\r\n\r\n")
        self.assertEqual(self.problems(raw=text), [])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "findings.jsonl"
            path.write_bytes(text.encode("utf-8"))
            findings, _ = check.read_findings(path)
        self.assertEqual(list(findings), [f"F{number}" for number in range(1, 15)])

    def test_id_shape(self):
        self.assertIn(
            "X1: id must be F and a number",
            self.problems(set={"F3": {"id": "X1"}}),
        )

    def test_bad_id_escapes_control_characters_in_every_diagnostic(self):
        self.assertEqual(
            self.problems(set={"F3": {"id": "X\n\r\t\x1b3", "claim": ""}}),
            [
                r"X\n\r\t\x1b3: id must be F and a number",
                r"X\n\r\t\x1b3: claim is empty",
            ],
        )

    def test_id_used_twice(self):
        self.assertIn(
            "F2: id used twice",
            self.problems(set={"F3": {"id": "F2"}}),
        )

    def test_rejected_ids_still_get_field_diagnostics(self):
        self.assertEqual(
            self.problems(set={
                "F2": {"id": "X2", "claim": ""},
                "F3": {"id": "F1", "claim": ""},
                "F9": {"from": ["X2"]},
            }),
            [
                "X2: id must be F and a number",
                "X2: claim is empty",
                "F1: id used twice",
                "F1: claim is empty",
                "F9: inferred needs from: findings that exist and were found",
            ],
        )
        self.assertEqual(
            self.problems(
                set={"F3": {"id": "F1", "known": "not found", "looked": "Policies"}},
                strip={"F3": ["where", "quote"]},
            ),
            ["F1: id used twice"],
        )

    def test_read_and_field_diagnostics_follow_file_order(self):
        raw = "\n".join((
            '{"id":"F7","claim":"","known":"owner","where":"Pat","read":"2026-12-01"}',
            '{"id":',
            '{"id":"F1","claim":"Fact","known":"owner","read":"2026-12-01"}',
            '{"id":"F7","claim":"Fact","known":"owner","where":"Pat","read":"soon"}',
        ))
        self.assertEqual(
            self.problems(raw=raw, ordered=True),
            [
                "F7: claim is empty",
                "findings.jsonl:2: not JSON",
                "F1: owner needs where: who said it",
                "F7: id used twice",
                "F7: read must be a date like 2026-12-01",
            ],
        )

    def test_empty_claim(self):
        self.assertIn("F1: claim is empty", self.problems(set={"F1": {"claim": " "}}))

    def test_unknown_kind(self):
        self.assertIn(
            "F1: known must be one of: public page, own account, code, owner, inferred, not found",
            self.problems(set={"F1": {"known": "guess"}}),
        )

    def test_read_date(self):
        self.assertIn(
            "F1: read must be a date like 2026-12-01",
            self.problems(set={"F1": {"read": "12/01/2026"}}),
        )

    def test_page_needs_address(self):
        self.assertIn(
            "F1: public page needs where: an http or https address",
            self.problems(set={"F1": {"where": "tidewater-kayak.example"}}),
        )

    def test_page_address_rejects_spaces_in_host_and_nonnumeric_ports(self):
        for address in ("https://tidewater kayak.example/", "https://tidewater-kayak.example:abc/"):
            with self.subTest(address=address):
                self.assertEqual(
                    self.problems(set={"F1": {"where": address}}),
                    ["F1: public page needs where: an http or https address"],
                )

    def test_page_rendered_must_be_json_true(self):
        for rendered in (False, "false", "true", 1, None):
            with self.subTest(rendered=rendered):
                self.assertEqual(
                    self.problems(set={"F1": {"rendered": rendered}}),
                    ["F1: rendered must be true when given"],
                )

    def test_page_href_requires_a_credential_free_full_address(self):
        for value in (None, "/book", "https://example.test:book/"):
            with self.subTest(href=value):
                self.assertIn("F1: public page needs href: an http or https address",
                              self.problems(set={"F1": {"href": value}}))
        for value in ("https://user@example.test/", "https://example.test/?X-Amz-Signature=value"):
            with self.subTest(href=value):
                self.assertIn("F1: href looks like it holds a credential",
                              self.problems(set={"F1": {"href": value}}))

    def test_quote_missing_or_too_long(self):
        for quote in (None, "", "x" * 301):
            self.assertIn(
                "F1: needs quote: the exact words, at most 300 characters",
                self.problems(set={"F1": {"quote": quote}}),
            )

    def test_code_needs_path_and_line(self):
        for where in ("code/app.py", "code/app.py:0", "code/app.py:x"):
            self.assertIn(
                "F5: code needs where: path:line",
                self.problems(set={"F5": {"where": where}}),
            )

    def test_account_and_owner_need_where(self):
        self.assertIn(
            "F7: own account needs where: the screen and the setting",
            self.problems(strip={"F7": ["where"]}),
        )
        self.assertIn(
            "F8: owner needs where: who said it",
            self.problems(strip={"F8": ["where"]}),
        )

    def test_inferred_needs_found_sources(self):
        for source in ([], ["F99"], ["F10"]):
            self.assertIn(
                "F9: inferred needs from: findings that exist and were found",
                self.problems(set={"F9": {"from": source}}),
            )

    def test_inferred_rejects_cycles(self):
        message = "inferred needs from: findings that exist and were found"
        for links in (
            {"F8": ["F8", "F1"]},
            {"F8": ["F9", "F1"], "F9": ["F8"]},
        ):
            with self.subTest(links=links):
                self.assertEqual(
                    self.problems(
                        set={finding_id: {"known": "inferred", "from": sources}
                             for finding_id, sources in links.items()},
                        strip={"F8": ["where"]},
                    ),
                    [f"{finding_id}: {message}" for finding_id in links],
                )

    def test_inferred_accepts_acyclic_forward_references(self):
        self.assertEqual(
            self.problems(
                set={"F8": {"known": "inferred", "from": ["F9", "F14"]}},
                strip={"F8": ["where"]},
            ),
            [],
        )

    def test_not_found_needs_looked(self):
        self.assertIn(
            "F10: not found needs looked: where you looked",
            self.problems(strip={"F10": ["looked"]}),
        )

    def test_no_source_on_inferred_or_not_found(self):
        for finding_id in ("F9", "F10"):
            for field, value in (
                ("where", "https://tidewater-kayak.example/"),
                ("quote", "Free kayaks"),
            ):
                with self.subTest(finding_id=finding_id, field=field):
                    self.assertEqual(
                        self.problems(set={finding_id: {field: value}}),
                        [f"{finding_id}: where and quote are not allowed here"],
                    )
