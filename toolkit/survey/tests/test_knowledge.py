from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[3]
KNOWLEDGE = ROOT / "toolkit" / "survey" / "knowledge"
BUILDER = Path("scripts/build-survey-systems.py")
RESEARCH = Path("docs/research/eval-design/ten-types/systems-2026-12-01")
OUTPUT = KNOWLEDGE.relative_to(ROOT) / "systems.json"
KEYS = {
    "name", "kind", "covers", "api_access", "api_can", "api_docs_url",
    "customer_flow", "customer_flow_requires", "staff_ui", "ai_today", "read",
}

# The builder and its dated research inputs stay in the working repository; a public copy has only the output.
needs_builder = unittest.skipUnless((ROOT / BUILDER).is_file() and (ROOT / RESEARCH).is_dir(),
                                    "the systems builder and its research files are not in this copy")


class KnowledgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.systems = json.loads((KNOWLEDGE / "systems.json").read_text(encoding="utf-8"))

    def test_systems_shape(self):
        self.assertEqual(len(self.systems), 231)
        for system in self.systems:
            with self.subTest(name=system["name"], kind=system["kind"]):
                self.assertEqual(set(system), KEYS)
                self.assertEqual(system["read"], "2026-12-01")
        self.assertEqual(
            self.systems,
            sorted(self.systems, key=lambda system: (system["name"].lower(), system["kind"])),
        )

    def test_systems_counts_match_the_research(self):
        self.assertEqual(
            Counter(system["api_access"] for system in self.systems),
            {"customer": 83, "none": 78, "partner": 48, "unknown": 15, "open": 7},
        )
        self.assertEqual(
            Counter(system["staff_ui"] for system in self.systems),
            {"mixed": 136, "web": 68, "desktop": 18, "mobile": 4, "unknown": 4, "terminal": 1},
        )
        self.assertEqual(
            Counter(system["customer_flow"] for system in self.systems),
            {"web": 212, "none": 13, "unknown": 6},
        )
        self.assertEqual(Counter(system["kind"] for system in self.systems)["auto-services"], 33)

    @needs_builder
    def test_builder_reproduces_the_file(self):
        result = self.run_builder(ROOT, "--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def copy_builder_inputs(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for path in (BUILDER, OUTPUT):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, root / path)
        shutil.copytree(ROOT / RESEARCH, root / RESEARCH)
        return root

    def run_builder(self, root, *args):
        return subprocess.run(
            [sys.executable, "-B", str(root / BUILDER), *args],
            cwd=root,
            capture_output=True,
            text=True,
        )

    @needs_builder
    def test_builder_rejects_missing_kind(self):
        root = self.copy_builder_inputs()
        (root / RESEARCH / "07-auto-services.systems.json").unlink()
        output = root / OUTPUT
        complete = output.read_bytes()
        partial_systems = [system for system in self.systems if system["kind"] != "auto-services"]
        partial = (json.dumps(partial_systems, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

        for args, saved in (((), complete), (("--check",), partial)):
            with self.subTest(args=args):
                output.write_bytes(saved)
                result = self.run_builder(root, *args)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("auto-services", result.stderr)
                self.assertEqual(output.read_bytes(), saved)

    @needs_builder
    def test_builder_rejects_wrong_row_count(self):
        root = self.copy_builder_inputs()
        source = root / RESEARCH / "07-auto-services.systems.json"
        rows = json.loads(source.read_text(encoding="utf-8"))
        source.write_text(json.dumps(rows[:-1]), encoding="utf-8")
        output = root / OUTPUT
        before = output.read_bytes()

        result = self.run_builder(root)

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("231", result.stderr)
        self.assertIn("230", result.stderr)
        self.assertEqual(output.read_bytes(), before)

    @needs_builder
    def test_builder_check_rejects_stale_output_without_writing(self):
        root = self.copy_builder_inputs()
        output = root / OUTPUT
        stale = b"[]\n"
        output.write_bytes(stale)

        result = self.run_builder(root, "--check")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(output.read_bytes(), stale)

    def test_reference_pages_are_dated(self):
        for name in ("systems.md", "apps.md", "standard.md"):
            with self.subTest(page=name):
                text = (KNOWLEDGE / name).read_text(encoding="utf-8")
                self.assertIn("2026-12-01", text)
                self.assertIn("Nothing here was tested in an app.", text)

    def test_apps_page_covers_the_four_apps(self):
        from toolkit.survey import check

        apps_text = (KNOWLEDGE / "apps.md").read_text(encoding="utf-8")
        for word in check.APPS + ("Poppy", "wallet", "no sign-in"):
            self.assertIn(word, apps_text)

    def test_standard_page_matches_the_checker(self):
        from toolkit.survey import check

        standard_text = (KNOWLEDGE / "standard.md").read_text(encoding="utf-8")
        for word in check.LEVELS + (
            "See what is offered", "Change or cancel", "A request is called a request", "draft",
        ):
            self.assertIn(word.lower(), standard_text.lower())
