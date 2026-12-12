"""Offline reproducible tests for Component 1 capability profiles and Poppy 1.0 draft adapter."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

OFFICE_HOURS = Path(__file__).resolve().parents[1]
FIXTURES_ROOT = Path(__file__).parent / "fixtures" / "capability-profile"
VALID_OH_FIXTURE = Path(__file__).parent / "fixtures" / "valid"
STUB_SERVER = OFFICE_HOURS.parent / "front-door" / "stub-business" / "server.ts"


def _load_profile_module():
    if str(OFFICE_HOURS) not in sys.path:
        sys.path.insert(0, str(OFFICE_HOURS))
    spec = importlib.util.spec_from_file_location("act_capability_profile_test", OFFICE_HOURS / "profile.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["act_capability_profile_test"] = module
    spec.loader.exec_module(module)
    return module


CP = _load_profile_module()
from adapters.poppy import PoppyAdapter  # noqa: E402


class CapabilityProfileTests(unittest.TestCase):
    def run_oh(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(OFFICE_HOURS / "oh.py"), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def ok(self, *args):
        result = self.run_oh(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_schemas_are_valid_json_draft_2020_12(self):
        for name in ("capability-profile.schema.json", "verification-result.schema.json"):
            with self.subTest(schema=name):
                data = json.loads((OFFICE_HOURS / "schemas" / name).read_text(encoding="utf-8"))
                self.assertEqual(data["$schema"], "https://json-schema.org/draft/2020-12/schema")
                self.assertEqual(data["properties"]["schema_version"]["const"], "1.0")

    def test_three_fixtures_validate_and_reproduce_committed_samples_byte_for_byte(self):
        cases = (
            ("fixture_a_browser_only", None),
            ("fixture_b_native_mcp_api", "desk_poppy_reconciled.json"),
            ("fixture_c_mixed_adversarial", None),
        )
        for fixture_name, desk_poppy_name in cases:
            with self.subTest(fixture=fixture_name):
                base = FIXTURES_ROOT / fixture_name
                inputs = base / "inputs"
                expected = base / "expected"

                # Existing 0.6 office-hours validator accepts every fixture's inputs cleanly.
                self.ok("validate", str(inputs), "--stage", "map")

                with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
                    runs = []
                    for tmp in (Path(tmp1), Path(tmp2)):
                        prof_path = tmp / "capability-profile.json"
                        out_dir = tmp / "out"
                        self.ok("build-profile", str(inputs), "--out", str(prof_path))
                        self.ok("validate-profile", str(prof_path))

                        export_args = ["export-profile", str(inputs), "--profile", str(prof_path), "--out-dir", str(out_dir)]
                        if desk_poppy_name:
                            export_args.extend(["--desk-poppy", str(inputs / desk_poppy_name)])
                        self.ok(*export_args)
                        self.ok("validate-profile", str(out_dir / "merchant-capability-profile.public.json"), "--public")
                        runs.append((prof_path, out_dir))

                    expected_files = (
                        ("capability-profile.json", runs[0][0], runs[1][0]),
                        ("merchant-capability-profile.public.json", runs[0][1] / "merchant-capability-profile.public.json", runs[1][1] / "merchant-capability-profile.public.json"),
                        ("agent-instructions.md", runs[0][1] / "agent-instructions.md", runs[1][1] / "agent-instructions.md"),
                        ("poppy.draft.json", runs[0][1] / "poppy.draft.json", runs[1][1] / "poppy.draft.json"),
                        ("export-trace.json", runs[0][1] / "export-trace.json", runs[1][1] / "export-trace.json"),
                    )
                    for filename, run1_path, run2_path in expected_files:
                        bytes1 = run1_path.read_bytes()
                        bytes2 = run2_path.read_bytes()
                        committed = (expected / filename).read_bytes()
                        self.assertEqual(bytes1, bytes2, f"{fixture_name}/{filename} is not deterministic across runs")
                        self.assertEqual(bytes1, committed, f"{fixture_name}/{filename} differs from committed expected output")

    def test_fixture_a_browser_only_emits_minimal_poppy_and_plain_instructions(self):
        expected = FIXTURES_ROOT / "fixture_a_browser_only" / "expected"
        public_doc = json.loads((expected / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
        poppy_doc = json.loads((expected / "poppy.draft.json").read_text(encoding="utf-8"))
        trace_doc = json.loads((expected / "export-trace.json").read_text(encoding="utf-8"))
        instructions = (expected / "agent-instructions.md").read_text(encoding="utf-8")

        self.assertEqual(public_doc["artifact_guarantee"], "spec_valid_declaration_only_not_runtime_proof")
        statuses = {j["journey_id"]: j["status"] for j in public_doc["journeys"]}
        self.assertEqual(statuses, {
            "book": "supported",
            "change": "intentional_human_handoff",
            "cancel": "intentional_human_handoff",
        })
        # Browser-only merchant gets minimal organization-only Poppy 1.0 draft with ZERO invented apis/auth/fields.
        self.assertEqual(poppy_doc, {
            "protocol_version": "1.0",
            "organization": {"name": "Harbor Kayak", "domain": "harbor-kayak.example"},
        })
        self.assertEqual(PoppyAdapter().validate_output(poppy_doc), [])
        self.assertEqual(trace_doc["poppy_adapter"]["status"], "minimal_draft_no_api_or_mcp")
        self.assertEqual(trace_doc["poppy_adapter"]["reconciliation"]["status"], "standalone_no_desk")
        self.assertFalse(trace_doc["poppy_adapter"]["auto_published"])
        self.assertGreaterEqual(len(trace_doc["poppy_adapter"]["omitted_claims"]), 3)
        self.assertIn("Do not assume any assistant auto-discovers this file", instructions)
        self.assertIn("https://harbor-kayak.example/book", instructions)

    def test_fixture_b_native_mcp_api_and_act_desk_reconciliation_modes(self):
        inputs = FIXTURES_ROOT / "fixture_b_native_mcp_api" / "inputs"
        expected = FIXTURES_ROOT / "fixture_b_native_mcp_api" / "expected"
        poppy_doc = json.loads((expected / "poppy.draft.json").read_text(encoding="utf-8"))
        trace_doc = json.loads((expected / "export-trace.json").read_text(encoding="utf-8"))

        self.assertEqual(PoppyAdapter().validate_output(poppy_doc), [])
        self.assertEqual(
            [(a["type"], a["url"]) for a in poppy_doc["apis"]],
            [
                ("mcp", "https://ridge-cycles.example/mcp"),
                ("rest", "https://api.ridge-cycles.example/v1/appointments/cancel"),
            ],
        )
        # No authenticated_web URL leaked into Poppy apis[], and no fabricated auth key.
        for api in poppy_doc["apis"]:
            self.assertNotIn("auth", api)
            self.assertNotIn("/service/", api["url"])
        self.assertEqual(trace_doc["poppy_adapter"]["status"], "draft_generated")
        self.assertEqual(trace_doc["poppy_adapter"]["reconciliation"]["status"], "reconciled_with_act_desk")

        # Conflict mode 1: ACT desk on SAME origin with mismatched organization name & apis.
        internal_profile, _ = CP.build_capability_profile(inputs)
        conflict_desk_poppy = json.loads((inputs / "desk_poppy_conflict.json").read_text(encoding="utf-8"))
        conflict_bundle = CP.export_capability_profile(internal_profile, desk_poppy=conflict_desk_poppy)
        recon = conflict_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(recon["status"], "conflict_requires_owner_resolution")
        codes = {item["code"] for item in recon["conflicts"]}
        self.assertEqual(codes, {"organization_name_mismatch", "same_origin_apis_mismatch"})

        # Reconciled mode 2: ACT desk on SAME origin matching exact name and exact apis.
        same_origin_match = deepcopy(poppy_doc)
        matched_bundle = CP.export_capability_profile(internal_profile, desk_poppy=same_origin_match)
        self.assertEqual(
            matched_bundle["export_trace"]["poppy_adapter"]["reconciliation"]["status"],
            "reconciled_with_act_desk",
        )

        # Conflict mode 3: bridge.json still has open_blocking decisions.
        blocked_profile = deepcopy(internal_profile)
        blocked_profile["merchant"]["desk_discovery"]["bridge_open_blocking"] = ["OH-05"]
        blocked_bundle = CP.export_capability_profile(blocked_profile, desk_poppy=same_origin_match)
        blocked_recon = blocked_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(blocked_recon["status"], "conflict_requires_owner_resolution")
        self.assertIn("bridge_has_open_blocking", {c["code"] for c in blocked_recon["conflicts"]})

    def test_fixture_c_adversarial_hygiene_redaction_and_fail_closed_exclusions(self):
        expected = FIXTURES_ROOT / "fixture_c_mixed_adversarial" / "expected"
        public_raw = (expected / "merchant-capability-profile.public.json").read_text(encoding="utf-8")
        instructions_raw = (expected / "agent-instructions.md").read_text(encoding="utf-8")
        poppy_raw = (expected / "poppy.draft.json").read_text(encoding="utf-8")
        trace_raw = (expected / "export-trace.json").read_text(encoding="utf-8")

        # Raw secret token and private/admin URL must NEVER appear in any exported artifact or trace.
        for label, text in (
            ("public_profile", public_raw),
            ("instructions", instructions_raw),
            ("poppy", poppy_raw),
            ("trace", trace_raw),
        ):
            self.assertNotIn("demo-internal-session-99887766", text, f"secret leaked in {label}")
            self.assertNotIn("/admin/book", text, f"admin path leaked in {label}")

        public_doc = json.loads(public_raw)
        trace_doc = json.loads(trace_raw)
        exported_ids = [j["journey_id"] for j in public_doc["journeys"]]
        self.assertEqual(exported_ids, ["book", "change", "cancel"])
        self.assertNotIn("member_ledger", exported_ids)
        self.assertNotIn("instant_vip_upgrade", exported_ids)

        book_journey = next(j for j in public_doc["journeys"] if j["journey_id"] == "book")
        self.assertEqual([i["url"] for i in book_journey["interfaces"]], ["https://cedar-spa.example/book"])
        self.assertEqual(book_journey["verification_level"], "declared")

        traces_by_id = {row["journey_id"]: row for row in trace_doc["journey_traces"]}
        self.assertEqual(traces_by_id["member_ledger"]["decision"], "excluded")
        self.assertIn("not_approved_for_public_disclosure", traces_by_id["member_ledger"]["exclusion_reasons"])
        self.assertEqual(traces_by_id["instant_vip_upgrade"]["decision"], "excluded")
        self.assertIn("missing_source_evidence", traces_by_id["instant_vip_upgrade"]["exclusion_reasons"])
        self.assertEqual(trace_doc["after_summary"]["rejected_interface_count"], 1)
        self.assertGreaterEqual(trace_doc["after_summary"]["redaction_count"], 1)
        self.assertTrue(all(r["rule"] == "bearer_token" for r in trace_doc["redactions"]))

    def test_existing_code_mode_fixture_fails_closed_without_disclosure_approvals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent_dir = root / "agent-access"
            shutil.copytree(VALID_OH_FIXTURE, agent_dir)
            stub_dir = root / "stub-business"
            stub_dir.mkdir()
            shutil.copyfile(STUB_SERVER, stub_dir / "server.ts")

            prof_path = agent_dir / "capability-profile.json"
            out_dir = agent_dir / "exports"
            self.ok("build-profile", str(agent_dir), "--out", str(prof_path))
            profile_doc = json.loads(prof_path.read_text(encoding="utf-8"))
            self.assertEqual(profile_doc["merchant"]["source_mode"], "code")
            self.assertTrue(profile_doc["journeys"])
            for journey in profile_doc["journeys"]:
                self.assertFalse(journey["public_visibility"]["approved_for_public_disclosure"])

            # Exporting without explicit approvals exports 0 public journeys and refuses poppy.draft.json.
            self.ok("export-profile", str(agent_dir), "--profile", str(prof_path), "--out-dir", str(out_dir))
            public_doc = json.loads((out_dir / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
            trace_doc = json.loads((out_dir / "export-trace.json").read_text(encoding="utf-8"))
            self.assertEqual(public_doc["journeys"], [])
            self.assertFalse((out_dir / "poppy.draft.json").exists())
            self.assertEqual(trace_doc["poppy_adapter"]["status"], "refused")
            self.assertIn("no_publicly_approved_journeys", trace_doc["poppy_adapter"]["refusal_reasons"])

    def test_private_urls_dynamic_secrets_and_verification_level_caps(self):
        bad_urls = (
            "http://shop.example/book",
            "https://localhost/book",
            "https://127.0.0.1/book",
            "https://10.0.0.5/api",
            "https://192.168.1.20/api",
            "https://172.16.0.10/api",
            "https://shop.internal/api",
            "https://shop.example/admin/book",
            "https://shop.example/internal/book",
            "https://shop.example/agent-bridge/customers/1/bookings",
            "https://shop.example/book?api_key=demo123456",
            "https://user:pass@example.test/book",
        )
        for url in bad_urls:
            with self.subTest(url=url):
                ok, _reason = CP.validate_public_url(url)
                self.assertFalse(ok, f"expected unsafe URL to be rejected: {url}")

        # Dynamically constructed secrets (not literal in source) are detected and redacted.
        dynamic_secrets = (
            "sk_" + "live_" + "synthetic12345678",
            "ghp_" + "synthetic12345678",
            "ey" + "JhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
            "-----BEG" + "IN PRIVATE KEY-----",
            "api_key=demo_secret_987654",
        )
        for secret in dynamic_secrets:
            with self.subTest(secret_prefix=secret[:6]):
                redactions = []
                cleaned = CP.scan_and_redact_text(f"note: {secret}", "test.note", redactions)
                self.assertNotIn(secret, cleaned)
                self.assertIn("[REDACTED_SECRET]", cleaned)
                self.assertTrue(redactions)

        # Supported journey whose ONLY interface is rejected fails closed (excluded completely).
        base_inputs = FIXTURES_ROOT / "fixture_a_browser_only" / "inputs"
        internal, _ = CP.build_capability_profile(base_inputs)
        internal["journeys"][0]["interfaces"] = [{
            "kind": "existing_api",
            "url": "https://harbor-kayak.example/admin/book",
            "description": "Private admin endpoint only.",
            "auth_active": False,
            "auth_mechanism": "api_key",
            "source_action_ids": ["A-01"],
        }]
        bundle = CP.export_capability_profile(internal)
        exported_ids = [j["journey_id"] for j in bundle["public_profile"]["journeys"]]
        self.assertNotIn("book", exported_ids)
        book_trace = next(r for r in bundle["export_trace"]["journey_traces"] if r["journey_id"] == "book")
        self.assertIn("no_valid_public_interface_after_filtering", book_trace["exclusion_reasons"])

        # Component 1 never grants independently_completed from self-declaration alone.
        notes = []
        capped = CP._derive_verification_level("independently_completed", "docs", [], [], notes)
        self.assertEqual(capped, "declared")
        self.assertTrue(any("independently_completed" in n for n in notes))

    def test_poppy_validator_rejects_invented_fields_and_false_active_auth(self):
        adapter = PoppyAdapter()
        valid = {
            "protocol_version": "1.0",
            "organization": {"name": "Harbor Kayak", "domain": "harbor-kayak.example"},
        }
        self.assertEqual(adapter.validate_output(valid), [])

        bad_docs = (
            {**valid, "browser": {"url": "https://harbor-kayak.example/book"}},
            {**valid, "web": {"booking_url": "https://harbor-kayak.example/book"}},
            {**valid, "apis": []},
            {
                **valid,
                "apis": [{
                    "type": "mcp",
                    "url": "https://harbor-kayak.example/mcp",
                    "description": "MCP endpoint",
                    "auth": {"active": True},
                }],
            },
            {
                **valid,
                "apis": [{
                    "type": "mcp",
                    "url": "http://harbor-kayak.example/mcp",
                    "description": "Insecure HTTP endpoint",
                }],
            },
            {
                **valid,
                "apis": [{
                    "type": "mcp",
                    "url": "https://harbor-kayak.example/admin/mcp",
                    "description": "Admin endpoint",
                }],
            },
        )
        for doc in bad_docs:
            with self.subTest(doc=doc):
                self.assertTrue(adapter.validate_output(doc))

    def test_attachable_verification_result_contract_and_invariants(self):
        sample_path = FIXTURES_ROOT / "sample-verification-result.json"
        self.ok("validate-verification", str(sample_path))

        # Verify digest links cleanly to Fixture (a)'s public capability profile.
        sample = json.loads(sample_path.read_text(encoding="utf-8"))
        fixture_a_trace = json.loads(
            (FIXTURES_ROOT / "fixture_a_browser_only" / "expected" / "export-trace.json").read_text(encoding="utf-8")
        )
        self.assertEqual(sample["capability_profile_digest"], fixture_a_trace["public_profile_digest"])

        # Reject independently_completed without verified authoritative readback.
        bad_unverified = deepcopy(sample)
        bad_unverified["results"][0]["authoritative_outcome"] = "independently_completed"
        bad_unverified["results"][0]["actual_named_assistant_step"]["raw_counts"]["completed"] = 1
        bad_unverified["results"][0]["authoritative_readback"]["verified"] = False
        self.assertTrue(CP.validate_verification_result(bad_unverified))

        # Reject independently_completed when completed == 0.
        bad_zero_completed = deepcopy(sample)
        bad_zero_completed["results"][0]["authoritative_outcome"] = "independently_completed"
        bad_zero_completed["results"][0]["authoritative_readback"]["verified"] = True
        self.assertTrue(CP.validate_verification_result(bad_zero_completed))

        # Reject not_observed with attempts > 0.
        bad_not_observed = deepcopy(sample)
        bad_not_observed["results"][1]["actual_named_assistant_step"]["raw_counts"]["attempts"] = 1
        self.assertTrue(CP.validate_verification_result(bad_not_observed))

        # CLI returns exit 1 on invalid verification result.
        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad-verification.json"
            bad_path.write_text(json.dumps(bad_unverified), encoding="utf-8")
            result = self.run_oh("validate-verification", str(bad_path))
            self.assertEqual(result.returncode, 1)
            self.assertIn("authoritative_readback.verified=true", result.stderr)


if __name__ == "__main__":
    unittest.main()
