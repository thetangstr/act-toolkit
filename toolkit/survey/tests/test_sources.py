from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from unittest.mock import Mock, patch
import unittest

from toolkit.survey import check


SURVEY = Path(__file__).resolve().parents[1]
EXAMPLE = SURVEY / "example"
FINDINGS, _ = check.read_findings(EXAMPLE / "findings.jsonl")
SITE = "https://tidewater-kayak.example"
RSA_PEM_HEADER = "-----BEGIN RSA " + "PRIVATE KEY-----"
TEST_CARD = "4242" * 4
TEST_KEY = "sk_test_" + "placeholder"
GITHUB_KEY = "ghp_" + "placeholder"


class QuietSiteHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def local(self, url):
        self.calls.append(url)
        files = {SITE + "/": "index.html", SITE + "/policies.html": "policies.html"}
        return (EXAMPLE / "site" / files[url]).read_bytes(), "text/html; charset=utf-8"

    def example_copy(self):
        root = Path(self.enterContext(TemporaryDirectory())) / "example"
        shutil.copytree(EXAMPLE, root)
        return root

    def code_at(self, where, quote=None):
        finding = {**FINDINGS["F5"], "where": where}
        if quote is not None:
            finding["quote"] = quote
        return check.recheck_code({"F5": finding}, EXAMPLE)

    def command(self, *args):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()):
            code = check.main([str(arg) for arg in args])
        return code, output.getvalue().splitlines()

    def test_code_quotes_found(self):
        self.assertEqual(check.recheck_code(FINDINGS, EXAMPLE), [])

    def test_code_quote_within_ten_lines(self):
        # Use the table definition at line 11 to check the boundary at line 1.
        quote = FINDINGS["F6"]["quote"]
        self.assertEqual(self.code_at("code/app.py:2", quote), [])
        self.assertIn(
            "F5: quote not found within 10 lines of code/app.py:1",
            self.code_at("code/app.py:1", quote),
        )

    def test_code_path_problems(self):
        for where, message in (
            ("../outside.py:1", "path leaves the business root"),
            ("code/missing.py:1", "file not found: code/missing.py"),
            ("code/app.py:9999", "line 9999 is past the end of code/app.py"),
        ):
            with self.subTest(where=where):
                self.assertIn(f"F5: {message}", self.code_at(where))

        root = self.example_copy()
        outside = root.parent / "outside.py"
        outside.write_text(FINDINGS["F5"]["quote"], encoding="utf-8")
        (root / "code" / "link.py").symlink_to(outside)
        finding = {**FINDINGS["F5"], "where": "code/link.py:1"}
        self.assertEqual(
            check.recheck_code({"F5": finding}, root),
            ["F5: path leaves the business root"],
        )

    def test_code_file_that_is_not_utf8(self):
        root = self.example_copy()
        with (root / "code" / "app.py").open("ab") as source:
            source.write(b"\xff")
        self.assertEqual(check.recheck_code(FINDINGS, root), [])

    def test_normalize(self):
        self.assertEqual(
            check.normalize("<p>Don’t  be&nbsp;late &amp; bring <b>ID</b></p>"),
            check.normalize("don't be late & bring id"),
        )
        self.assertEqual(check.normalize("営業時間は９時から"), check.normalize("営業時間は9時から"))
        self.assertEqual(check.normalize("“Cafe\u0301”—open"), '"café"-open')

    def test_page_quotes_found_once_per_page(self):
        problems, warnings = check.recheck_pages(FINDINGS, self.local)
        self.assertEqual((problems, warnings), ([], ["F11: not rechecked: rendered page"]))
        self.assertEqual(sorted(self.calls), [SITE + "/", SITE + "/policies.html"])

    def test_link_destination_must_match_an_anchor_and_is_never_fetched(self):
        def fetch(url):
            self.calls.append(url)
            return (b'<a href="../book/?days=2&amp;bikes=1#calendar">Book</a>'
                    b'<link href="/other"><p>https://example.test/other</p>'), "text/html"

        base = {**FINDINGS["F1"], "where": "https://example.test/city/hire", "quote": "Book"}
        findings = {
            "F1": {**base, "href": "https://example.test/book?days=2&bikes=1#top"},
            "F2": {**base, "href": "https://example.test/other"},
        }
        self.assertEqual(check.recheck_pages(findings, fetch), (
            ["F2: link to https://example.test/other not found on the page"], [],
        ))
        self.assertEqual(self.calls, [base["where"]])

    def test_link_destination_uses_trimmed_attributes_case_insensitive_hosts_and_base(self):
        page = {**FINDINGS["F1"], "where": "https://ridgeline-bikes.example/hire", "quote": "Online reservations"}
        for html, href in (
            ('<a href="https://BookVendor.example/r">Online reservations</a>', "https://bookvendor.example/r"),
            ('<a href=" https://bookvendor.example/r ">Online reservations</a>', "https://bookvendor.example/r"),
            ('<base href="https://cdn.example/"><a href="r">Online reservations</a>', "https://cdn.example/r"),
            ('<a href="r">Online reservations</a><base href=" /book/ ">', "https://ridgeline-bikes.example/book/r"),
        ):
            with self.subTest(html=html):
                fetch = Mock(return_value=(html.encode(), "text/html"))
                self.assertEqual(check.recheck_pages({"F1": {**page, "href": href}}, fetch), ([], []))
                fetch.assert_called_once_with(page["where"])

    def test_link_destination_still_matches_the_path_case_and_query(self):
        page = {**FINDINGS["F1"], "where": "https://ridgeline-bikes.example/hire", "quote": "Online reservations"}
        html = b'<a href="https://bookvendor.example/r">Online reservations</a>'
        for suffix in ("R", "r?x=1"):
            with self.subTest(suffix=suffix):
                href = f"https://bookvendor.example/{suffix}"
                self.assertEqual(check.recheck_pages({"F1": {**page, "href": href}}, lambda _: (html, "text/html")), (
                    [f"F1: link to {href} not found on the page"], [],
                ))

    def test_rendered_finding_skips_quote_and_link_without_fetching(self):
        finding = {**FINDINGS["F1"], "rendered": True, "href": "https://example.test/missing"}
        self.assertEqual(check.recheck_pages({"F1": finding}, self.local), (
            [], ["F1: not rechecked: rendered page"],
        ))
        self.assertEqual(self.calls, [])

    def test_quotes_include_page_metadata_and_json_ld(self):
        html = b"""
        <meta name="Description" content="Book &amp; ride by the coast">
        <script type="application/ld+json">{"name": "City Bike Hire"}</script>
        <script type="text/javascript">const name = "Ordinary script";</script>
        <style>/* Ordinary style */</style>
        <p>Hire <img alt="Bike with basket" title="Includes a lock">today.</p>
        """
        quotes = (
            "Book & ride by the coast", '"name": "City Bike Hire"', "Bike with basket",
            "Includes a lock", "Hire today.", "Ordinary script", "Ordinary style",
            "Bike with basket Includes a lock",
        )
        findings = {
            f"F{number}": {**FINDINGS["F1"], "quote": quote}
            for number, quote in enumerate(quotes, 1)
        }
        fetch = Mock(return_value=(html, "text/html; charset=utf-8"))
        self.assertEqual(check.recheck_pages(findings, fetch), (
            [f"F{number}: quote not found on the page" for number in (6, 7, 8)], [],
        ))
        fetch.assert_called_once_with(FINDINGS["F1"]["where"])

    def test_quote_across_tags_entities_and_accents(self):
        self.assertEqual(check.recheck_pages({"F3": FINDINGS["F3"]}, self.local), ([], []))
        self.assertEqual(self.calls, [FINDINGS["F3"]["where"]])

    def test_literal_angle_brackets_in_copied_quotes(self):
        for body, content_type in (
            (b"<p>Press &lt;submit&gt; &amp; wait.</p>", "text/html"),
            (b"Press <submit> & wait.", "text/plain"),
        ):
            with self.subTest(content_type=content_type):
                finding = {**FINDINGS["F1"], "quote": "Press <submit> & wait."}
                fetch = Mock(return_value=(body, content_type))
                self.assertEqual(check.recheck_pages({"F1": finding}, fetch), ([], []))
                fetch.assert_called_once_with(finding["where"])

    def test_plain_text_angle_brackets_are_not_removed(self):
        finding = {**FINDINGS["F1"], "quote": "Press & wait."}
        fetch = Mock(return_value=(b"Press <submit>& wait.", "text/plain"))
        self.assertEqual(check.recheck_pages({"F1": finding}, fetch), (
            ["F1: quote not found on the page"], [],
        ))
        fetch.assert_called_once_with(finding["where"])

    def test_quote_must_supply_evidence(self):
        blank = {**FINDINGS["F1"], "quote": " \u00a0\t"}
        self.assertEqual(check.check_findings({"F1": blank}), [
            "F1: needs quote: the exact words, at most 300 characters",
        ])
        markup = {**FINDINGS["F1"], "quote": "<br>"}
        self.assertEqual(check.recheck_pages({"F1": markup}, self.local), (
            ["F1: quote not found on the page"], [],
        ))
        self.assertEqual(self.calls, [markup["where"]])

    def test_failing_or_unknown_charset_falls_back_to_utf8(self):
        finding = {**FINDINGS["F1"], "quote": "Café"}
        for charset in ("idna", "no-such-charset", '"utf\x008"'):
            with self.subTest(charset=charset):
                fetch = Mock(return_value=(b"Caf\xc3\xa9\xff", f"text/plain; charset={charset}"))
                self.assertEqual(check.recheck_pages({"F1": finding}, fetch), ([], []))
                fetch.assert_called_once_with(finding["where"])

    def test_page_quote_missing(self):
        finding = {**FINDINGS["F1"], "quote": "Free kayaks on Tuesdays"}
        problems, _ = check.recheck_pages({"F1": finding}, self.local)
        self.assertIn("F1: quote not found on the page", problems)

    def test_rendered_page_is_a_warning(self):
        problems, warnings = check.recheck_pages({"F11": FINDINGS["F11"]}, self.local)
        self.assertIn("F11: not rechecked: rendered page", warnings)
        self.assertEqual(problems, [])
        self.assertEqual(self.calls, [])

    def test_fetch_failure_is_a_warning(self):
        def timed_out(url):
            self.calls.append(url)
            raise OSError("timed out")

        problems, warnings = check.recheck_pages({key: FINDINGS[key] for key in ("F1", "F2")}, timed_out)
        self.assertEqual(problems, [])
        self.assertIn("F1: not rechecked: fetch failed (timed out)", warnings)
        self.assertIn("F2: not rechecked: fetch failed (timed out)", warnings)
        self.assertEqual(self.calls, [SITE + "/"])

    def test_pdf_and_large_page_are_warnings(self):
        for body, content_type, message in (
            (b"%PDF-1.7", "application/pdf", "not a text page"),
            (b"x" * (10 * 1024 * 1024 + 1), "text/html", "larger than 10 MB"),
        ):
            with self.subTest(message=message):
                problems, warnings = check.recheck_pages(
                    {"F1": FINDINGS["F1"]}, lambda url: (body, content_type),
                )
                self.assertEqual(problems, [])
                self.assertIn(f"F1: not rechecked: {message}", warnings)

    def test_oversize_content_length_skips_body_read(self):
        response = Mock(headers={"Content-Length": str(10 * 1024 * 1024 + 1)})
        response.read1.return_value = b""
        with patch.object(check, "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            result = check.recheck_pages({"F1": FINDINGS["F1"]}, check._fetch_page)
        self.assertEqual(result, ([], ["F1: not rechecked: larger than 10 MB"]))
        response.read1.assert_not_called()

    def test_unknown_length_read_stops_at_one_byte_over_limit(self):
        response = Mock(headers={"Content-Type": "text/plain"})
        response.read1.side_effect = lambda size: b"x" * size
        with patch.object(check, "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            result = check.recheck_pages({"F1": FINDINGS["F1"]}, check._fetch_page)
        self.assertEqual(result, ([], ["F1: not rechecked: larger than 10 MB"]))
        self.assertEqual(sum(call.args[0] for call in response.read1.call_args_list), 10 * 1024 * 1024 + 1)

    def test_secrets(self):
        spaced_card = " ".join(["4242"] * 4)
        self.assertEqual(
            check.find_secrets("findings.jsonl", f"card {spaced_card}"),
            ["findings.jsonl: looks like a card number"],
        )
        self.assertEqual(check.find_secrets("REPORT.md", "order " + "1" * 16), [])
        self.assertEqual(
            check.find_secrets("REPORT.md", RSA_PEM_HEADER),
            ["REPORT.md: looks like a private key"],
        )
        self.assertEqual(
            check.find_secrets("findings.jsonl", json.dumps({"claim": RSA_PEM_HEADER + "\nexample"})),
            ["findings.jsonl: looks like a private key"],
        )
        keys = [prefix + "abc123" for prefix in ("sk_live_", "sk_test_", "ghp_", "xoxb-")]
        for key in (*keys, "AKIA" + "1" * 16):
            with self.subTest(key=key):
                self.assertEqual(
                    check.find_secrets("REPORT.md", f"key {key}"),
                    ["REPORT.md: looks like an access key"],
                )

    def test_command_passes_on_the_example(self):
        code, lines = self.command(EXAMPLE, "--business-root", EXAMPLE)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "WARN findings.jsonl: 5 public page findings not rechecked: run with --fetch",
            "WARN findings.jsonl: 1 own account findings cannot be rechecked by script",
            "survey check: 0 problems, 2 warnings, 14 findings",
        ])

    def test_command_warns_once_when_code_quotes_are_not_rechecked(self):
        code, lines = self.command(EXAMPLE)
        self.assertEqual(code, 0)
        self.assertEqual(lines.count("WARN findings.jsonl: 5 code findings not rechecked: run with --business-root"), 1)
        self.assertEqual(lines[-1], "survey check: 0 problems, 3 warnings, 14 findings")

    def test_command_passes_on_the_vendor_example(self):
        code, lines = self.command(SURVEY / "example-vendor")
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "WARN findings.jsonl: 10 public page findings not rechecked: run with --fetch",
            "survey check: 0 problems, 1 warnings, 14 findings",
        ])

    def test_command_fails_on_a_problem(self):
        root = self.example_copy()
        report = root / "REPORT.md"
        text = report.read_text(encoding="utf-8")
        section = "## 12. Not found and not checked"
        report.write_text(text.split(section)[0] + section + "\n", encoding="utf-8")
        code, lines = self.command(root)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM REPORT.md: section 12 is empty", lines)

        report.write_text(text + f"\n- Not checked: {TEST_KEY}\n", encoding="utf-8")
        with (root / "findings.jsonl").open("a", encoding="utf-8") as source:
            source.write(json.dumps({"id": GITHUB_KEY}) + "\n")
        code, lines = self.command(root)
        self.assertEqual(code, 1)
        for name in ("REPORT.md", "findings.jsonl"):
            self.assertIn(f"PROBLEM {name}: looks like an access key", lines)
        self.assertNotIn(TEST_KEY, "\n".join(lines))
        self.assertNotIn(GITHUB_KEY, "\n".join(lines))

    def test_any_secret_stops_all_fetches(self):
        for name, addition in (
            ("REPORT.md", f"\n- Not checked: {TEST_KEY}\n"),
            ("findings.jsonl", json.dumps({"id": GITHUB_KEY}) + "\n"),
        ):
            with self.subTest(name=name):
                root = self.example_copy()
                with (root / name).open("a", encoding="utf-8") as source:
                    source.write(addition)
                with patch.object(check, "_fetch_page", side_effect=OSError("stub")) as fetch:
                    code, lines = self.command(root, "--fetch")
                fetch.assert_not_called()
                self.assertEqual(code, 1)
                self.assertIn(f"PROBLEM {name}: looks like an access key", lines)
                self.assertEqual(lines.count("WARN findings.jsonl: pages not fetched because a secret check failed"), 1)

    def test_credential_addresses_are_rejected_before_fetch(self):
        query_names = ("Key", "API_KEY", "apiKey", "tok%65n", "Access_Token", "SECRET",
                       "Password", "SIG", "Signature")
        urls = ["https://example.test/?search=key&monkey=fruit", "https://user:pass@example.test/",
                "https://user@example.test/"]
        urls.extend(f"https://example.test/?{name}=placeholder" for name in query_names)
        urls.append("https://example.test/?token=")
        findings = {
            f"F{number}": {**FINDINGS["F1"], "where": url}
            for number, url in enumerate(urls, 1)
        }
        fetch = Mock(return_value=(FINDINGS["F1"]["quote"].encode(), "text/plain"))
        self.assertEqual(check.recheck_pages(findings, fetch), (
            [f"F{number}: where looks like it holds a credential" for number in range(2, len(urls) + 1)], [],
        ))
        fetch.assert_called_once_with(urls[0])

    def test_credential_addresses_are_field_problems_with_or_without_fetch(self):
        root = self.example_copy()
        urls = ("https://user:pass@example.test/", "https://example.test/?token=example")
        with (root / "findings.jsonl").open("a", encoding="utf-8") as source:
            for number, url in enumerate(urls, 98):
                source.write(json.dumps({**FINDINGS["F1"], "id": f"F{number}", "where": url}) + "\n")
        for flags in ((), ("--fetch",)):
            with self.subTest(flags=flags), patch.object(check, "_fetch_page", side_effect=OSError("stub")) as fetch:
                code, lines = self.command(root, *flags)
                self.assertEqual(code, 1)
                self.assertEqual(lines.count("PROBLEM F98: where looks like it holds a credential"), 1)
                self.assertEqual(lines.count("PROBLEM F99: where looks like it holds a credential"), 1)
                self.assertTrue(set(urls).isdisjoint(call.args[0] for call in fetch.call_args_list))

    def test_signed_cloud_addresses_are_rejected(self):
        names = ("X-Amz-Signature", "x-amz-credential", "x-goog-signature", "X-Goog-Credential")
        for name in names:
            with self.subTest(name=name):
                finding = {**FINDINGS["F1"], "where": f"https://example.test/?{name}=placeholder"}
                expected = ["F1: where looks like it holds a credential"]
                self.assertEqual(check.check_findings({"F1": finding}), expected)
                fetch = Mock()
                self.assertEqual(check.recheck_pages({"F1": finding}, fetch), (expected, []))
                fetch.assert_not_called()

    def test_cards_inside_longer_digit_runs_are_detected_and_redacted(self):
        spaced_card = "-".join(["4242 4242"] * 2)
        for candidate in (f"123456{TEST_CARD}789012", f"123456-{spaced_card}-789012"):
            with self.subTest(candidate=candidate):
                message = f"order {candidate}"
                self.assertEqual(check.find_secrets("REPORT.md", message), ["REPORT.md: looks like a card number"])
                self.assertEqual(check._redact_secrets(message), "order [redacted]")
        self.assertEqual(check.find_secrets("REPORT.md", f"order {'1' * 25}"), [])

    def test_diagnostics_redact_keys_and_cards_in_ids_and_paths(self):
        root = self.example_copy()
        header = "-----BEGIN TEST " + "PRIVATE KEY-----"
        footer = "-----END TEST " + "PRIVATE KEY-----"
        material = "test-key-payload-only"
        key = f"{header}\n{material}\n{footer}"
        card, access_key = TEST_CARD, GITHUB_KEY
        with (root / "findings.jsonl").open("a", encoding="utf-8") as source:
            for finding_id in (key, f"{header}\n{material}", card, access_key):
                source.write(json.dumps({"id": finding_id}) + "\n")
            source.write(json.dumps({**FINDINGS["F5"], "id": "F99", "where": f"code/{key}:1"}) + "\n")
        code, lines = self.command(root, "--business-root", root)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM [redacted]: id must be F and a number", lines)
        self.assertIn("PROBLEM F99: file not found: code/[redacted]", lines)
        self.assertIn("PROBLEM findings.jsonl: looks like a private key", lines)
        for secret in (header, footer, material, card, access_key):
            self.assertNotIn(secret, "\n".join(lines))

    def test_usage_diagnostic_redacts_input(self):
        stderr = StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(check.main([str(EXAMPLE), f"--{GITHUB_KEY}"]), 2)
        self.assertIn("unrecognized arguments", stderr.getvalue())
        self.assertNotIn(GITHUB_KEY, stderr.getvalue())

    def test_command_usage(self):
        directory = self.enterContext(TemporaryDirectory())
        self.assertEqual(self.command()[0], 2)
        self.assertEqual(self.command(directory)[0], 2)

    def test_fetch_over_loopback(self):
        root = self.example_copy()
        release = Event()
        requests = []
        chunks_sent = []

        class SiteHandler(QuietSiteHandler):
            def parse_request(self):
                if not super().parse_request():
                    return False
                requests.append((self.command, self.path, self.headers.get("Content-Length"),
                                 self.headers.get("Transfer-Encoding")))
                return True

            def do_GET(self):
                if self.path == "/slow":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    try:
                        for _ in range(30):
                            self.wfile.write(b"data\n")
                            self.wfile.flush()
                            chunks_sent.append(1)
                            if release.wait(0.04):
                                break
                    except OSError:
                        pass
                elif self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/destination")
                    self.end_headers()
                else:
                    super().do_GET()

        handler = partial(SiteHandler, directory=str(root / "site"))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                findings = root / "findings.jsonl"
                text = findings.read_text(encoding="utf-8")
                address = f"http://127.0.0.1:{server.server_port}"
                findings.write_text(
                    text.replace(SITE, address),
                    encoding="utf-8",
                )
                # If inherited, the proxy receives an absolute request target.
                with patch.dict(os.environ, {"http_proxy": address, "no_proxy": ""}, clear=True):
                    code, lines = self.command(root, "--fetch", "--business-root", root)
                    redirect = {**FINDINGS["F1"], "where": address + "/redirect"}
                    redirect_result = check.recheck_pages({"F1": redirect}, check._fetch_page)
                self.assertEqual(check._FETCH_TIMEOUT, 20)
                with patch.object(check, "_FETCH_TIMEOUT", 0.4):
                    slow = {**FINDINGS["F1"], "where": address + "/slow"}
                    started = monotonic()
                    slow_result = check.recheck_pages({"F1": slow}, check._fetch_page)
                    elapsed = monotonic() - started
            finally:
                release.set()
                server.shutdown()
                thread.join()
        self.assertEqual(sorted(requests), sorted([
            ("GET", path, None, None) for path in ("/", "/policies.html", "/redirect", "/slow")
        ]))
        self.assertEqual(redirect_result, ([], ["F1: not rechecked: fetch failed (HTTP 302 Found)"]))
        self.assertGreater(len(chunks_sent), 1)
        self.assertLess(elapsed, 0.8)
        self.assertEqual(slow_result, ([], ["F1: not rechecked: fetch failed (timed out)"]))
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "WARN F11: not rechecked: rendered page",
            "WARN findings.jsonl: 1 own account findings cannot be rechecked by script",
            "survey check: 0 problems, 2 warnings, 14 findings",
        ])
