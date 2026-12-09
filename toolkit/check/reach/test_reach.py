"""Wire-level regression tests using the independent loopback fixture."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import shlex
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

if __package__:
    from . import fake_server, reach
else:
    import fake_server
    import reach


BENCH_ENV = "REACH_TEST_BENCH"
COOKIE_ENV = "REACH_TEST_SITE_COOKIE"
CHECK_IDS = {
    "D1-1 a", "D1-1 b", "D1-1 c",
    "D1-2 a", "D1-2 b", "D1-2 c", "D1-2 d", "D1-2 e",
    "D1-3 a", "D1-3 b", "D1-3 c", "D1-3 d", "D1-3 e", "D1-3 f",
    "D1-3 g", "D1-3 h", "D1-3 i",
    "D1-4 a", "D1-4 b", "D1-4 c",
    "D1-5 a", "D1-5 b", "D1-5 c", "D1-5 d",
    "X-meta", "X-refresh", "X-revoke", "X-iss", "X-chatgpt", "X-hints",
    "X-browser", "X-conc", "X-cross", "X-neg", "X-switch", "X-secrets",
}
STARTER_OPTIONAL = {"D1-2 d", "X-refresh", "X-revoke", "X-iss", "X-chatgpt"}
FAULTS = {
    "sleeps": "D1-1 b",
    "resource-trailing-slash": "D1-1 c",
    "redirects-to-other-host": "D1-1 a",
    "no-legacy-2025-06-18": "D1-2 a",
    "tool-without-marking": "D1-2 a",
    "unknown-method-breaks-next": "D1-2 b",
    "bad-json-500": "D1-2 c",
    "old-transport-only": "D1-2 e",
    "refusal-as-200": "D1-3 a",
    "no-resource-metadata-pointer": "D1-3 a",
    "second-server-is-the-right-one": "D1-3 b",
    "issuer-mismatch": "D1-3 c",
    "no-s256": "D1-3 c",
    "no-registration-no-cimd": "D1-3 d",
    "slow-token-endpoint": "D1-3 e",
    "ignores-pkce": "X-neg",
    "refresh-returns-invalid-request": "D1-3 g",
    "accepts-any-token": "D1-3 h",
    "revocation-waits-for-expiry": "D1-3 i",
    "capabilities-missing-a-name": "D1-4 a",
    "different-list-when-signed-in": "D1-4 b",
    "account-by-argument": "D1-4 c",
    "write-open-without-sign-in": "D1-5 a",
    "cookie-accepted": "D1-5 b",
    "no-origin-check": "D1-5 c",
    "limit-per-address": "D1-5 d",
    "no-retry-after": "D1-5 d",
    "leaks-token-in-error": "X-secrets",
    "pkce-refusal-redirects-elsewhere": "X-neg",
    "pkce-refusal-carries-code": "X-neg",
    "pkce-refusal-backslash-host": "X-neg",
    "pkce-refusal-userinfo": "X-neg",
    "pkce-refusal-other-port": "X-neg",
    "pkce-refusal-fragment-code": "X-neg",
}


class FixtureClock:
    def __init__(self):
        self.seconds = 0
        self.lock = threading.Lock()

    def now(self):
        with self.lock:
            return self.seconds

    def advance(self, seconds):
        with self.lock:
            self.seconds += seconds


class ReachabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix=".reach-suite-")
        cls.addClassCleanup(temporary.cleanup)
        cls.directory = Path(temporary.name).resolve()
        if any((parent / ".git").exists() for parent in (cls.directory, *cls.directory.parents)):
            raise AssertionError("The test fixture directory must be outside any Git repository")
        cls.cert, cls.key = fake_server.make_certificate(cls.directory)

    @contextmanager
    def server(self, fault=None, *, marker=True, matching=True, real_time=False, pkce_redirect=False,
               browser_case=None):
        bench_token = secrets.token_urlsafe(24)
        clock = FixtureClock()
        with fake_server.FakeServer(
            fault=fault,
            bench_token=bench_token if marker else None,
            tls_cert=self.cert,
            tls_key=self.key,
            sleep=time.sleep if real_time else clock.advance,
            clock=time.monotonic if real_time else clock.now,
            pkce_redirect=pkce_redirect,
            browser_case=browser_case,
        ) as server:
            worker = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
            )
            worker.start()
            environment = {
                BENCH_ENV: bench_token if matching else secrets.token_urlsafe(24),
                COOKIE_ENV: server.site_cookie,
            }
            try:
                with patch.dict(os.environ, environment):
                    yield server
            finally:
                server.shutdown()
                worker.join()

    def test_other_host_needs_both_keys(self):
        address = "https://fixture.test/mcp"
        with patch.dict(os.environ, {"REACH_ALLOWED_HOSTS": ""}):
            self.assertEqual(reach.main([address, "--allow-host", "fixture.test"]), 2)
        with patch.dict(os.environ, {"REACH_ALLOWED_HOSTS": "fixture.test"}):
            self.assertEqual(reach.main([address]), 2)
            self.assertEqual(reach.arguments([address, "--allow-host", "fixture.test"]).address, address)

    def test_bench_mode_refused_for_non_loopback_host(self):
        with self.server() as server, patch.dict(os.environ, {"REACH_ALLOWED_HOSTS": "fixture.test"}):
            address = server.address.replace("127.0.0.1", "fixture.test")
            status = reach.main([
                address, "--mode", "bench", "--allow-host", "fixture.test",
                "--resolve", "fixture.test:127.0.0.1", "--bench-token-env", BENCH_ENV,
                "--out", str(self.directory / "non-loopback"), "--ca-file", str(self.cert),
            ])
            self.assertEqual(status, 4)
            self.assertEqual(server.counters["requests"], 0)

    def test_documents_fetched_only_from_allowed_hosts(self):
        with self.server() as server:
            args = reach.arguments([server.address, "--ca-file", str(self.cert)])
            runner = reach.Runner(args, False)
            # Prevent a request outside the fixture even if the authorization gate regresses.
            with patch.object(http.client.HTTPSConnection, "connect",
                              side_effect=AssertionError("an unapproved document was dialled")):
                result = runner.request("GET", "https://fixture.test/.well-known/openid-configuration",
                                        label="issuer metadata")
            self.assertEqual(result.status, 0)
            self.assertEqual(server.counters["requests"], 0)

    def test_prefixed_address_reads_the_prefixed_marker(self):
        seen = []
        key = secrets.token_urlsafe(32)
        with self.server() as server, patch.dict(os.environ, {BENCH_ENV: key}):
            address = server.issuer + "/one/mcp"
            original = fake_server.Handler.do_GET

            def marker(handler):
                seen.append(handler.path)
                if handler.path == "/.well-known/agents-welcomed-bench/one":
                    handler.reply(200, {"proof": reach.proof(key, address)})
                else:
                    original(handler)

            args = reach.arguments([address, "--mode", "bench", "--bench-token-env", BENCH_ENV,
                                    "--ca-file", str(self.cert)])
            with patch.object(fake_server.Handler, "do_GET", marker):
                self.assertTrue(reach.Runner(args, False).marker())
            self.assertEqual(seen, ["/.well-known/agents-welcomed-bench/one"])

    def test_resolve_needs_allow_host_and_connects_to_the_ip(self):
        import subprocess
        with tempfile.TemporaryDirectory(dir=self.directory) as name:
            directory = Path(name)
            cert, key = directory / "cert.pem", directory / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=fixture.test", "-addext", "subjectAltName=DNS:fixture.test",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            with fake_server.FakeServer(tls_cert=cert, tls_key=key) as server:
                seen = []
                original = fake_server.Handler.do_GET

                def record(handler):
                    seen.append(handler.headers["Host"])
                    original(handler)

                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    host = f"fixture.test:{server.server_port}"
                    address = f"https://{host}/mcp"
                    common = [address, "--resolve", "fixture.test:127.0.0.1", "--ca-file", str(cert)]
                    with patch.dict(os.environ, {"REACH_ALLOWED_HOSTS": "fixture.test,wrong.test"}):
                        self.assertEqual(reach.main(common), 2)
                        args = reach.arguments([*common, "--allow-host", "fixture.test"])
                        with patch.object(fake_server.Handler, "do_GET", record):
                            reply = reach.Runner(args, False).request("GET", f"https://{host}/mcp",
                                                                    label="resolved resource")
                        self.assertGreater(reply.status, 0)
                        self.assertEqual(seen, [host])
                        wrong = host.replace("fixture.test", "wrong.test")
                        args = reach.arguments([f"https://{wrong}/mcp", "--ca-file", str(cert),
                                                "--allow-host", "wrong.test", "--resolve", "wrong.test:127.0.0.1"])
                        reply = reach.Runner(args, False).request("GET", f"https://{wrong}/mcp",
                                                                label="name mismatch")
                        self.assertEqual(reply.status, 0)
                finally:
                    server.shutdown()
                    worker.join()

    def digest_cmd(self, server):
        # Reads the fake's digest the way an operator's script would: over TLS, with the
        # proof computed from the bench token in the environment, never from the argv.
        program = "\n".join((
            "import hashlib, hmac, http.client, json, os, ssl, sys",
            "address, port, ca, name = sys.argv[1:]",
            "proof = hmac.new(os.environ[name].encode(), address.encode(), hashlib.sha256).hexdigest()",
            "context = ssl.create_default_context(cafile=ca)",
            "connection = http.client.HTTPSConnection('127.0.0.1', int(port), context=context, timeout=10)",
            "connection.request('GET', '/bench/digest', headers={'X-Bench-Proof': proof})",
            "reply = connection.getresponse()",
            "if reply.status != 200:",
            "    sys.exit(1)",
            "print(json.loads(reply.read())['digest'])",
        ))
        return shlex.join([sys.executable, "-c", program, server.address, str(server.server_port),
                           str(self.cert), BENCH_ENV])

    def run_check(self, server, *options, bench=False, profile="starter", fixture=True, keep_evidence=False):
        with tempfile.TemporaryDirectory(dir=self.directory) as run_directory:
            run_directory = Path(run_directory)
            out = run_directory / "output"
            argv = [server.address, "--ca-file", str(self.cert), "--out", str(out)]
            if bench:
                customers = run_directory / "customers.json"
                with open(customers, "x", encoding="utf-8", opener=private_file) as stream:
                    json.dump(server.customers, stream)
                argv.extend([
                    "--mode", "bench", "--bench-token-env", BENCH_ENV,
                    "--allow-register", "--customers-file", str(customers),
                    "--site-cookie-env", COOKIE_ENV, "--withdraw", "connections",
                    "--profile", profile,
                ])
            argv.extend(options)
            screen = io.StringIO()
            with redirect_stdout(screen), redirect_stderr(screen):
                timing = {"clock": server.clock, "sleep": server.sleep} if fixture else {}
                status = reach.main(argv, fixture=fixture, **timing)
            report_path = out / "report.json"
            texts = [screen.getvalue()]
            texts.extend(
                path.read_text(encoding="utf-8") for path in out.rglob("*") if path.is_file()
            )
            secrets_from_run = {
                os.environ[BENCH_ENV], os.environ[COOKIE_ENV], *server.issued_secrets,
                *server.echoed_secrets,
            }
            for secret in secrets_from_run:
                self.assertTrue(
                    all(secret not in artifact for artifact in texts),
                    "Retained output contains a secret",
                )
            for customer in server.customers["customers"]:
                password = customer.get("password")
                if password:
                    self.assertTrue(
                        all(password not in artifact for artifact in texts),
                        "Retained output contains a customer password",
                    )
            if keep_evidence:
                self.evidence_texts = {path.name: path.read_text(encoding="utf-8")
                                       for path in (out / "evidence").glob("*.json")}
            report = {}
            if report_path.exists():
                report = json.loads(report_path.read_text(encoding="utf-8"))
            rows = report.get("checks", [])
            self.assertEqual(len(rows), len({row["id"] for row in rows}), "duplicate report row")
            self.assertTrue(all(row.get("level") == "script" for row in rows))
            checks = {row["id"]: row for row in rows}
            return status, checks, report

    def test_no_fault(self):
        with self.server() as server:
            status, checks, report = self.run_check(server, bench=True)
            self.assertEqual(set(checks), CHECK_IDS)
            self.assertEqual(status, 0, check_statuses(checks))
            self.assertTrue(
                all(row["status"] in {"pass", "record"} for row in checks.values()),
                check_statuses(checks),
            )
            self.assertEqual({name: row["gap"] for name, row in checks.items() if row["gap"]}, {})
            self.assertEqual(
                {check_id for check_id, row in checks.items() if row["status"] != "pass"}
                - STARTER_OPTIONAL,
                set(),
                check_statuses(checks),
            )
            self.assertGreater(server.counters["registrations"], 0)
            self.assertGreater(server.counters["write_calls"], 0)
            self.assertGreater(server.counters["rate_calls"], 30)
            self.assertEqual(
                report["registration_methods_tried"], {"cimd": "flow-passed", "dcr": "flow-passed"}
            )

    def test_prd_client_by_hand_gap(self):
        with self.server("no-registration-no-cimd") as server:
            status, checks, _ = self.run_check(
                server, "--client-id", server.static_client_id, bench=True, profile="prd"
            )
            self.assertEqual(status, 0, check_statuses(checks))
            self.assertEqual(checks["D1-3 d"]["status"], "pass")
            self.assertEqual(checks["D1-3 d"]["gap"], "client-by-hand")
            self.assertEqual(server.counters["registrations"], 0)

    def test_live_default_sends_no_writes_registrations_or_flood(self):
        with self.server(marker=False) as server:
            status, checks, _ = self.run_check(server)
            self.assertEqual(status, 5, check_statuses(checks))
            self.assertEqual(checks["D1-4 a"]["status"], "pass")
            self.assertGreater(server.counters["requests"], 0)
            self.assertLessEqual(server.counters["requests"], 60)
            self.assert_no_mutating_or_rate_requests(server)

    def test_marker_alone_does_not_enable_bench_checks(self):
        with self.server() as server:
            status, _, _ = self.run_check(
                server, "--bench-token-env", BENCH_ENV, "--only", "D1-5 a,D1-5 d"
            )
            self.assertEqual(status, 4)
            self.assertEqual(server.counters["requests"], 0)
            self.assert_no_mutating_or_rate_requests(server)

    def test_bench_flag_without_marker_sends_only_marker_read(self):
        with self.server(marker=False) as server:
            self.assert_refused_after_marker(server)

    def test_incorrect_bench_token_sends_only_marker_read(self):
        with self.server(matching=False) as server:
            self.assert_refused_after_marker(server)

    def test_allow_register_without_bench_keys_does_not_register(self):
        with self.server(marker=False) as server:
            status, _, _ = self.run_check(server, "--allow-register", "--only", "D1-3 d")
            self.assertEqual(status, 4)
            self.assert_no_mutating_or_rate_requests(server)

    def test_cli_policy_rejects_nonstandard_tls_port(self):
        with self.server(marker=False) as server:
            self.assertNotEqual(server.server_port, 443)
            status, checks, _ = self.run_check(server, "--only", "D1-1 a", fixture=False)
            self.assertEqual(status, 1, check_statuses(checks))
            self.assertEqual(checks["D1-1 a"]["status"], "fail")

    def test_checker_does_not_connect_to_redirect_host(self):
        with self.server("redirects-to-other-host", marker=False) as server:
            hosts = set()
            original = http.client.HTTPConnection.connect

            def connect(connection):
                hosts.add(connection.host)
                self.assertEqual(connection.host, "127.0.0.1")
                return original(connection)

            with patch.object(http.client.HTTPConnection, "connect", connect):
                status, checks, _ = self.run_check(server, "--only", "D1-1 a")
            self.assertEqual(status, 1, check_statuses(checks))
            self.assertEqual(hosts, {"127.0.0.1"})

    def test_live_stops_after_first_429(self):
        class LimitedHandler(fake_server.Handler):
            def do_POST(self):
                self.receipt()
                self.reply(429, headers=(("Retry-After", "1"),))

        with self.server(marker=False) as server:
            server.RequestHandlerClass = LimitedHandler
            status, checks, _ = self.run_check(server, fixture=False)
            self.assertEqual(status, 1, check_statuses(checks))
            self.assertEqual(server.counters["requests"], 1)
            self.assertEqual(server.counters["POST /mcp"], 1)
            self.assert_no_mutating_or_rate_requests(server)

    def test_only_browser_sends_one_get(self):
        with self.server(marker=False) as server:
            status, checks, _ = self.run_check(server, "--only", "X-browser")
            self.assertEqual(status, 0, check_statuses(checks))
            self.assertEqual(check_statuses(checks), {"X-browser": "record"})
            self.assertEqual(server.counters["requests"], 1)
            self.assertEqual(server.counters["GET /mcp"], 1)

    def test_fixture_scheduling_delays_preserve_verdict(self):
        class DelayedHandler(fake_server.Handler):
            def issuer_doc(self):
                time.sleep(0.24)
                return super().issuer_doc()

            def rate_limited(self, customer):
                if (self.headers.get("X-Reach-Fixture-Rate") == "1"
                        and self.server.counters["rate_calls"] == 60):
                    time.sleep(1.25)
                return super().rate_limited(customer)

        with self.server("bad-json-500") as server:
            server.RequestHandlerClass = DelayedHandler
            status, checks, _ = self.run_check(server, bench=True)
            statuses = check_statuses(checks)
            self.assertEqual(status, 1, statuses)
            self.assertEqual({check for check, result in statuses.items() if result == "fail"},
                             {"D1-2 c"}, statuses)
            for check in ("D1-3 e", "D1-5 d"):
                self.assertEqual(checks[check]["status"], "pass", statuses)

    def test_refresh_has_its_own_thirty_second_budget(self):
        with self.server() as server:
            original = fake_server.Handler.token
            real_request = reach.Runner.request
            refresh_timeouts = []

            def token(handler, form):
                if form.get("grant_type") == "refresh_token":
                    handler.server.sleep(20)
                return original(handler, form)

            def request(runner, method, url, **options):
                if options.get("label") == "token refresh":
                    refresh_timeouts.append(options["timeout"])
                return real_request(runner, method, url, **options)

            with (patch.object(fake_server.Handler, "token", token),
                  patch.object(reach.Runner, "request", request)):
                status, checks, report = self.run_check(
                    server, "--only", "D1-3 e,D1-3 g", bench=True,
                )
            self.assertEqual(status, 0, check_statuses(checks))
            self.assertEqual(check_statuses(checks), {"D1-3 e": "pass", "D1-3 g": "pass"})
            self.assertEqual(refresh_timeouts, [30, 30])
            self.assertTrue(all(sample["seconds"] < 10 for sample in checks["D1-3 e"]["samples"]))
            self.assertEqual(report["exit_code"], 0)

    def test_request_deadline_covers_dripping_response_and_is_inconclusive(self):
        class DrippingHandler(fake_server.Handler):
            def do_GET(self):
                self.receipt()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", "100")
                self.end_headers()
                for _ in range(100):
                    time.sleep(0.02)
                    try:
                        self.wfile.write(b"x")
                    except OSError:
                        break

        with self.server(marker=False) as server:
            server.RequestHandlerClass = DrippingHandler
            with patch.object(reach, "MCP_TIMEOUT", 0.2):
                status, checks, _ = self.run_check(
                    server, "--only", "X-browser", "--profile", "starter", fixture=False,
                )
            self.assertEqual(status, 5, check_statuses(checks))
            self.assertEqual(checks["X-browser"]["status"], "skip")
            self.assertEqual(checks["X-browser"]["gap"], "request-timeout")
            self.assertIn("could not decide", checks["X-browser"]["message"].lower())
            self.assertEqual(server.counters["GET /mcp"], 1)

    def test_local_timeout_leaves_unrun_checks_inconclusive(self):
        with self.server(marker=False) as server:
            with patch.object(http.client.HTTPSConnection, "connect", side_effect=TimeoutError) as connect:
                status, checks, _ = self.run_check(server, "--only", "D1-1 a,X-secrets")
            self.assertEqual(status, 3, check_statuses(checks))
            self.assertEqual(check_statuses(checks), {"D1-1 a": "skip", "X-secrets": "skip"})
            self.assertEqual({row["gap"] for row in checks.values()}, {"request-timeout"})
            self.assertEqual(server.counters["requests"], 0)
            connect.assert_called_once()

    def test_external_bench_passes_starter(self):
        # same FakeServer on the real clock; checker called as the command line would call it
        with self.server(real_time=True) as server:
            status, checks, report = self.run_check(server, "--records-digest-cmd", self.digest_cmd(server),
                                                    bench=True, profile="starter", fixture=False)
        self.assertEqual(status, 0, check_statuses(checks))
        self.assertEqual([c for c, r in checks.items() if r["status"] == "skip"], [])
        self.assertTrue(checks["D1-1 a"]["bench_port"])
        self.assertIn("Bench port; the port-443 requirement was not tested.", checks["D1-1 a"]["message"])
        self.assertEqual((checks["D1-1 a"]["status"], checks["D1-1 a"]["gap"]), ("record", "bench-port"))

    def test_pkce_refusal_by_error_redirect_passes_x_neg(self):
        # The pinned authorization library refuses a missing or plain proof key this way.
        with self.server(pkce_redirect=True) as server:
            status, checks, _ = self.run_check(server, bench=True)
        self.assertEqual(status, 0, check_statuses(checks))
        self.assertEqual(checks["X-neg"]["status"], "pass", check_statuses(checks))

    def test_signin_takes_the_browser_route(self):
        # R29: follow the authorization redirect to the page a browser lands on, and post each
        # form with the Origin a browser sends (null under Referrer-Policy: no-referrer).
        with self.server() as server:
            status, checks, _ = self.run_check(server, "--only", "D1-3 f,D1-3 i,X-switch", bench=True,
                                               keep_evidence=True)
        evidence = self.evidence_texts["D1-3-f.json"]
        self.assertEqual(status, 0, check_statuses(checks))
        self.assertGreater(server.counters["GET /interaction"], 0)
        self.assertGreater(server.counters["origin /signin null"], 0)
        self.assertGreater(server.counters["origin /approve null"], 0)
        self.assertGreater(server.counters["origin /connections null"], 0)   # meta referrer policy
        self.assertEqual({key for key in server.counters if key.startswith("origin ")
                          and not key.endswith(" null")}, set())
        self.assertIn('"origin": "null"', evidence)
        # The landing page needs the cookie set at the authorization request (R30 item 4).
        self.assertGreater(server.counters["interaction cookie ok"], 0)
        self.assertEqual(server.counters["interaction cookie missing"], 0)

    def test_browser_origin_follows_the_referrer_policy(self):
        # R30 item 1: the last recognised token over every header line; a valid meta wins; legacy
        # meta spellings; "null" for no-referrer, same-origin across origins, and downgrades.
        page_origin, other = "https://127.0.0.1:4000", "https://127.0.0.1:4001"
        cases = [
            ([], None, page_origin, page_origin),
            (["no-referrer"], None, page_origin, "null"),
            (["no-referrer, made-up"], None, page_origin, "null"),
            (["no-referrer", "made-up"], None, page_origin, "null"),
            (["unsafe-url", "No-Referrer"], None, page_origin, "null"),
            (["no-referrer", "unsafe-url"], None, page_origin, page_origin),
            (["no-referrer"], "bogus", page_origin, "null"),
            (["no-referrer"], "", page_origin, "null"),
            (["unsafe-url"], "no-referrer", page_origin, "null"),
            ([], "never", page_origin, "null"),
            (["no-referrer"], "always", page_origin, page_origin),
            (["no-referrer"], "default", page_origin, page_origin),
            (["no-referrer"], "origin-when-crossorigin", page_origin, page_origin),
            (["same-origin"], None, page_origin, page_origin),
            (["same-origin"], None, other, "null"),
            (["strict-origin"], None, "http://127.0.0.1:4000", "null"),
        ]
        for lines, meta, target, expected in cases:
            with self.subTest(lines=lines, meta=meta, target=target):
                body = b"<form method=post action=/signin></form>"
                if meta is not None:
                    body = f'<meta name="referrer" content="{meta}">'.encode() + body
                headers = {"referrer-policy-all": lines}
                if lines:
                    headers["referrer-policy"] = lines[-1]
                page = reach.Reply(200, headers, body, url=page_origin + "/interaction")
                self.assertEqual(reach.Runner.browser_origin(page, target + "/signin"), expected)

    def test_redirect_target_is_where_a_browser_goes(self):
        # R30 item 2: only 301, 302, 303, 307 and 308, to the same origin; a backslash before the
        # query reads as "/"; the fragment is not sent.
        base = "https://127.0.0.1:4000/authorize?x=1"
        cases = [
            (303, "/interaction?uid=a", "https://127.0.0.1:4000/interaction?uid=a"),
            (301, "/a", "https://127.0.0.1:4000/a"), (302, "/a", "https://127.0.0.1:4000/a"),
            (307, "/a", "https://127.0.0.1:4000/a"), (308, "/a", "https://127.0.0.1:4000/a"),
            (300, "/a", None), (304, "/a", None), (305, "/a", None), (306, "/a", None),
            (303, "", None),
            (303, "\\interaction?uid=a\\b", "https://127.0.0.1:4000/interaction?uid=a\\b"),
            (303, "https://127.0.0.1:4001/a", None),
            (302, "http://elsewhere.test\\@127.0.0.1:4000/a", None),
            (303, "//elsewhere.test/a", None),
            (303, "/a#frag", "https://127.0.0.1:4000/a"),
        ]
        for status, location, expected in cases:
            with self.subTest(status=status, location=location):
                reply = reach.Reply(status, {"location": location} if location else {}, b"", url=base)
                self.assertEqual(reach.Runner.redirect_target(reply), expected)

    def test_live_mode_still_requires_443_and_skips_the_seven(self):
        with self.server(marker=False) as server:
            status, checks, _ = self.run_check(server, fixture=False)   # no bench keys
        self.assertEqual(status, 1, check_statuses(checks))             # the ephemeral port fails D1-1 a
        self.assertEqual(checks["D1-5 a"]["status"], "skip"); self.assertNotIn("bench_port", checks["D1-1 a"])

    def test_host_lock_unchanged(self):
        self.assertEqual(reach.main(["https://localhost/mcp"]), 2)
        self.assertEqual(reach.main(["https://example.test/mcp"]), 2)

    def test_fixture_mailbox_code_signin(self):
        with self.server() as server:
            def newest_code(command, username_line):
                self.assertEqual(command, "fixture-mailbox")
                return server.latest_code(username_line.strip())

            with patch.object(reach, "stdout_command", newest_code):
                status, checks, _ = self.run_check(
                    server, "--signin", "code", "--code-cmd", "fixture-mailbox",
                    "--only", "D1-3 f", bench=True,
                )
            self.assertEqual(status, 0, check_statuses(checks))
            self.assertEqual(check_statuses(checks), {"D1-3 f": "pass"})
            self.assertGreaterEqual(server.counters["POST /signin"], 2)

    def assert_refused_after_marker(self, server):
        status, _, _ = self.run_check(
            server, "--mode", "bench", "--bench-token-env", BENCH_ENV,
            "--allow-register", "--only", "D1-3 d,D1-5 a,D1-5 d",
        )
        self.assertEqual(status, 4)
        self.assertEqual(server.counters["GET /.well-known/agents-welcomed-bench"], 1)
        self.assertEqual(server.counters["requests"], 1)
        self.assert_no_mutating_or_rate_requests(server)

    def assert_no_mutating_or_rate_requests(self, server):
        for counter in (
            "write_calls", "registrations", "rate_calls", "POST /register", "POST /token",
            "POST /signin", "POST /approve", "POST /revoke", "POST /connections",
        ):
            with self.subTest(counter=counter):
                self.assertEqual(server.counters[counter], 0)


def private_file(path, flags):
    return os.open(path, flags, 0o600)


def check_statuses(checks):
    return {check_id: row["status"] for check_id, row in checks.items()}


def fault_test(fault, expected, *, fixture=True, real_time=False):
    def test(self):
        with self.server(fault, real_time=real_time) as server:
            fallback = ()
            if fault == "no-registration-no-cimd":
                fallback = ("--client-id", server.static_client_id)
            if not fixture:
                fallback += ("--records-digest-cmd", self.digest_cmd(server))
            status, checks, _ = self.run_check(server, *fallback, bench=True, fixture=fixture)
            statuses = check_statuses(checks)
            self.assertEqual(set(checks), CHECK_IDS)
            self.assertEqual(status, 1, statuses)
            self.assertEqual(
                {check for check, result in statuses.items() if result == "fail"},
                {expected},
                statuses,
            )
            self.assertNotIn("error", statuses.values(), statuses)
            if fault == "no-legacy-2025-06-18":
                self.assertEqual(
                    {
                        dialect for dialect, row in checks[expected]["dialects"].items()
                        if row["status"] == "fail"
                    },
                    {"legacy-2025-06-18"},
                )

    test.__name__ = ("test_fault_" if fixture else "test_external_fault_") + fault.replace("-", "_")
    return test


for fault_name, expected_check in FAULTS.items():
    case = fault_test(fault_name, expected_check)
    setattr(ReachabilityTests, case.__name__, case)


def signin_fault_test(fault, gap):
    # A server no browser can sign in to must fail the sign-in row, whatever the check could do.
    def test(self):
        with self.server(fault) as server:
            status, checks, _ = self.run_check(server, bench=True)
        statuses = check_statuses(checks)
        self.assertEqual(status, 1, statuses)
        self.assertEqual({check for check, result in statuses.items() if result == "fail"},
                         {"D1-3 d", "D1-3 f"}, statuses)
        self.assertEqual(checks["D1-3 f"]["gap"], gap)

    test.__name__ = "test_signin_fault_" + fault.replace("-", "_")
    return test


for fault_name, gap_name in {"form-only-in-redirect-body": "no-form-on-page",
                             "refuses-null-origin": "form-refused",
                             "refuses-own-origin": "form-refused",
                             "form-in-unfollowed-redirect-body": "no-form-on-page",
                             "too-many-redirects-with-form": "no-form-on-page",
                             "redirect-300-with-form": "no-form-on-page",
                             "refuses-null-under-unknown-token": "form-refused"}.items():
    case = signin_fault_test(fault_name, gap_name)
    setattr(ReachabilityTests, case.__name__, case)


def browser_case_test(browser_case, route_counter):
    # A server a browser can sign in to must pass, and the counter shows the browser's route.
    def test(self):
        with self.server(browser_case=browser_case) as server:
            status, checks, _ = self.run_check(server, "--only", "D1-3 f,D1-3 i,X-switch", bench=True)
        self.assertEqual(status, 0, check_statuses(checks))
        self.assertGreater(server.counters[route_counter], 0)
        self.assertEqual(server.counters["interaction cookie missing"], 0)

    test.__name__ = "test_browser_case_" + browser_case.replace("-", "_")
    return test


for case_name, counter_name in {"invalid-meta": "origin /signin null",
                                "legacy-never-meta": "origin /signin null",
                                "split-header": "origin /signin null",
                                "post-307": "signin resent",
                                "backslash-location": "GET /interaction"}.items():
    case = browser_case_test(case_name, counter_name)
    setattr(ReachabilityTests, case.__name__, case)

# external fault runs come from the existing factory: test_external_fault_<name>
for fault_name, expected_check in {"account-by-argument": "D1-4 c", "write-open-without-sign-in": "D1-5 a",
                                   "limit-per-address": "D1-5 d", "ignores-pkce": "X-neg"}.items():
    case = fault_test(fault_name, expected_check, fixture=False, real_time=True)
    setattr(ReachabilityTests, case.__name__, case)


if __name__ == "__main__":
    unittest.main()
