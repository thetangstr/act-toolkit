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
        same_origin_internal = deepcopy(internal_profile)
        same_origin_internal["merchant"]["desk_discovery"]["desk_origin"] = "https://ridge-cycles.example"
        same_origin_internal["merchant"]["desk_discovery"]["desk_mcp_url"] = "https://ridge-cycles.example/mcp"
        conflict_desk_poppy = json.loads((inputs / "desk_poppy_conflict.json").read_text(encoding="utf-8"))
        conflict_bundle = CP.export_capability_profile(same_origin_internal, desk_poppy=conflict_desk_poppy)
        recon = conflict_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(recon["status"], "conflict_requires_owner_resolution")
        codes = {item["code"] for item in recon["conflicts"]}
        self.assertEqual(codes, {"organization_name_mismatch", "same_origin_apis_mismatch"})

        # Reconciled mode 2: ACT desk on SAME origin matching exact name and exact apis.
        same_origin_match = deepcopy(poppy_doc)
        matched_bundle = CP.export_capability_profile(same_origin_internal, desk_poppy=same_origin_match)
        self.assertEqual(
            matched_bundle["export_trace"]["poppy_adapter"]["reconciliation"]["status"],
            "reconciled_with_act_desk",
        )

        # Conflict mode 3: bridge.json still has open_blocking decisions.
        blocked_profile = deepcopy(same_origin_internal)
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
        # Both book's /admin/book and instant_vip_upgrade's ungrounded /vip are rejected fail-closed.
        self.assertEqual(trace_doc["after_summary"]["rejected_interface_count"], 2)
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

        # Tampered internal profile carrying an /admin URL is rejected fail-closed at export entry.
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
        with self.assertRaises(ValueError):
            CP.export_capability_profile(internal)

        # Supported journey with zero surviving valid interfaces fails closed (excluded completely).
        empty_iface_internal, _ = CP.build_capability_profile(base_inputs)
        empty_iface_internal["journeys"][0]["interfaces"] = []
        bundle = CP.export_capability_profile(empty_iface_internal)
        exported_ids = [j["journey_id"] for j in bundle["public_profile"]["journeys"]]
        self.assertNotIn("book", exported_ids)
        book_trace = next(r for r in bundle["export_trace"]["journey_traces"] if r["journey_id"] == "book")
        self.assertIn("no_valid_public_interface_after_filtering", book_trace["exclusion_reasons"])

        # Component 1 rejects self-asserted independently_completed without bound external proof.
        notes = []
        with self.assertRaises(ValueError):
            CP._derive_verification_level("independently_completed", "docs", [], [], notes, jid="book")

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

        # Reject completed > 0 or verified == true when system_of_record or evidence_ref is null/blank.
        bad_unattributed_completed = deepcopy(sample)
        bad_unattributed_completed["results"][0]["actual_named_assistant_step"]["raw_counts"]["completed"] = 1
        bad_unattributed_completed["results"][0]["authoritative_readback"]["verified"] = True
        bad_unattributed_completed["results"][0]["authoritative_readback"]["system_of_record"] = None
        bad_unattributed_completed["results"][0]["authoritative_readback"]["evidence_ref"] = None
        self.assertTrue(CP.validate_verification_result(bad_unattributed_completed))

        bad_unattributed_verified = deepcopy(sample)
        bad_unattributed_verified["results"][0]["authoritative_readback"]["verified"] = True
        bad_unattributed_verified["results"][0]["authoritative_readback"]["system_of_record"] = None
        bad_unattributed_verified["results"][0]["authoritative_readback"]["evidence_ref"] = None
        self.assertTrue(CP.validate_verification_result(bad_unattributed_verified))

    def test_blocker1_cached_profile_revocation_nested_schema_and_runtime_proof(self):
        base_inputs = FIXTURES_ROOT / "fixture_a_browser_only" / "inputs"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = root / "inputs"
            shutil.copytree(base_inputs, inputs)

            saved_profile = root / "saved-profile.json"
            self.ok("build-profile", str(inputs), "--out", str(saved_profile))

            # Probe 1A: Revoking book in new --approvals must NOT be bypassed by cached --profile.
            revoked_approvals = json.loads((inputs / "disclosure-approvals.json").read_text(encoding="utf-8"))
            revoked_approvals["journeys"]["book"]["public_visibility"] = {
                "approved_for_public_disclosure": False,
                "approved_by": None,
                "approved_at": None,
                "reason": "Revoked by owner.",
            }
            revoked_path = root / "revoked-approvals.json"
            revoked_path.write_text(json.dumps(revoked_approvals), encoding="utf-8")

            stale_out = root / "stale-out"
            stale_res = self.run_oh(
                "export-profile", str(inputs),
                "--profile", str(saved_profile),
                "--approvals", str(revoked_path),
                "--out-dir", str(stale_out),
            )
            self.assertNotEqual(stale_res.returncode, 0, "stale cached profile bypassed revoked approvals")
            self.assertFalse((stale_out / "merchant-capability-profile.public.json").exists())

            # Fresh export with revoked approvals excludes book.
            fresh_out = root / "fresh-out"
            self.ok("export-profile", str(inputs), "--approvals", str(revoked_path), "--out-dir", str(fresh_out))
            fresh_public = json.loads((fresh_out / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
            self.assertNotIn("book", [j["journey_id"] for j in fresh_public["journeys"]])

            # Probe 1B: Tampered cached profile with independently_completed and nested private_note must be rejected.
            tampered = json.loads(saved_profile.read_text(encoding="utf-8"))
            tampered["journeys"][0]["verification_level"] = "independently_completed"
            tampered["journeys"][0]["interfaces"][0]["private_note"] = "https://localhost/admin"
            tampered_path = root / "tampered-profile.json"
            tampered_path.write_text(json.dumps(tampered), encoding="utf-8")

            val_res = self.run_oh("validate-profile", str(tampered_path))
            self.assertEqual(val_res.returncode, 1)
            self.assertIn("private_note", val_res.stderr)
            self.assertIn("independently_completed", val_res.stderr)

            exp_tampered = self.run_oh(
                "export-profile", str(inputs), "--profile", str(tampered_path), "--out-dir", str(root / "tampered-out")
            )
            self.assertEqual(exp_tampered.returncode, 1)

            # Probe 1C: build-profile rejects self-asserted independently_completed.
            self_asserted = json.loads((inputs / "disclosure-approvals.json").read_text(encoding="utf-8"))
            self_asserted["journeys"]["book"]["verification_level"] = "independently_completed"
            self_asserted_path = root / "self-asserted-approvals.json"
            self_asserted_path.write_text(json.dumps(self_asserted), encoding="utf-8")
            build_res = self.run_oh(
                "build-profile", str(inputs), "--approvals", str(self_asserted_path), "--out", str(root / "out.json")
            )
            self.assertEqual(build_res.returncode, 1)
            self.assertIn("independently_completed", build_res.stderr)

            # Probe 1D: Bound external verification_result with attributable readback IS accepted.
            bound_profile = json.loads(saved_profile.read_text(encoding="utf-8"))
            bound_profile["journeys"][0]["verification_level"] = "independently_completed"
            bound_vr = {
                "schema_version": "1.0",
                "contract_note": "Independent runtime verification result bound to profile.",
                "merchant_origin": "https://harbor-kayak.example",
                "capability_profile_digest": CP.sha256_json(bound_profile),
                "recorded_at": "2026-12-10T18:30:00Z",
                "evaluator": {
                    "tool": "external-runtime-evaluator",
                    "mode": "independent_runtime_eval",
                    "notes": "Verified against disposable staging copy.",
                },
                "results": [{
                    "journey_id": "book",
                    "declared": {
                        "status": "supported",
                        "verification_level": "observed",
                        "interface_kinds": ["signed_out_web"],
                        "publicly_approved": True,
                    },
                    "actual_named_assistant_step": {
                        "assistant_name": "StagingEvalAgent",
                        "observation_date": "2026-12-10",
                        "observation_status": "observed",
                        "step_reached": "booking_confirmed",
                        "stopped_reason": None,
                        "raw_counts": {
                            "attempts": 1,
                            "completed": 1,
                            "reached_final_confirmation": 1,
                            "blocked": 0,
                            "wrong_terms": 0,
                            "permission_prompts": 1,
                        },
                    },
                    "authoritative_outcome": "independently_completed",
                    "authoritative_readback": {
                        "verified": True,
                        "system_of_record": "Harbor Kayak staging ledger",
                        "evidence_ref": "staging-reservation-0001",
                    },
                }],
            }
            self.assertEqual(CP.validate_capability_profile(bound_profile, public=False, verification_result=bound_vr), [])
            # Without verification_result, the exact same profile is rejected.
            self.assertTrue(CP.validate_capability_profile(bound_profile, public=False))

    def test_blocker2_interface_grounding_auth_grounding_strict_booleans_and_map_restrictions(self):
        # Probe 2A: Unrelated decision ID OH-09 must NOT authorize exporting /vip as REST.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs_c = root / "inputs_c"
            shutil.copytree(FIXTURES_ROOT / "fixture_c_mixed_adversarial" / "inputs", inputs_c)
            approvals_c = json.loads((inputs_c / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_c["journeys"]["instant_vip_upgrade"]["decision_ids"] = ["OH-09"]
            approvals_c["journeys"]["instant_vip_upgrade"]["interfaces"][0]["kind"] = "existing_api"
            (inputs_c / "disclosure-approvals.json").write_text(json.dumps(approvals_c), encoding="utf-8")

            out_c = root / "out_c"
            self.ok("export-profile", str(inputs_c), "--out-dir", str(out_c))
            pub_c = json.loads((out_c / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
            poppy_c = json.loads((out_c / "poppy.draft.json").read_text(encoding="utf-8"))
            self.assertNotIn("instant_vip_upgrade", [j["journey_id"] for j in pub_c["journeys"]])
            self.assertNotIn("apis", poppy_c)

            # Probe 2B: Fixture A with string "false" for auth_active must be rejected (strict boolean).
            inputs_a = root / "inputs_a"
            shutil.copytree(FIXTURES_ROOT / "fixture_a_browser_only" / "inputs", inputs_a)
            approvals_a = json.loads((inputs_a / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_a["journeys"]["book"]["interfaces"] = [{
                "kind": "existing_mcp",
                "url": "https://harbor-kayak.example/mcp",
                "description": "Unlisted MCP endpoint.",
                "auth_active": "false",
                "auth_mechanism": "oauth2",
            }]
            (inputs_a / "disclosure-approvals.json").write_text(json.dumps(approvals_a), encoding="utf-8")
            bad_bool_res = self.run_oh("build-profile", str(inputs_a), "--out", str(root / "a-bad-bool.json"))
            self.assertEqual(bad_bool_res.returncode, 1)

            # Even with valid bool auth_active=True, unlisted MCP URL must be rejected, book downgraded to unknown,
            # and Poppy draft must NOT list MCP or active auth.
            approvals_a["journeys"]["book"]["interfaces"][0]["auth_active"] = True
            (inputs_a / "disclosure-approvals.json").write_text(json.dumps(approvals_a), encoding="utf-8")
            out_a = root / "out_a"
            self.ok("export-profile", str(inputs_a), "--out-dir", str(out_a))
            pub_a = json.loads((out_a / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
            poppy_a = json.loads((out_a / "poppy.draft.json").read_text(encoding="utf-8"))
            book_a = next(j for j in pub_a["journeys"] if j["journey_id"] == "book")
            self.assertEqual(book_a["status"], "unknown")
            self.assertEqual(book_a["interfaces"], [])
            self.assertNotIn("apis", poppy_a)

            # Grounded web URL on A with ungrounded auth_active=True + oauth2 downgrades auth_active to False.
            approvals_a2 = json.loads((FIXTURES_ROOT / "fixture_a_browser_only" / "inputs" / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_a2["journeys"]["book"]["interfaces"][0]["auth_active"] = True
            approvals_a2["journeys"]["book"]["interfaces"][0]["auth_mechanism"] = "oauth2"
            (inputs_a / "disclosure-approvals.json").write_text(json.dumps(approvals_a2), encoding="utf-8")
            prof_a2, notes_a2 = CP.build_capability_profile(inputs_a)
            book_a2 = next(j for j in prof_a2["journeys"] if j["journey_id"] == "book")
            self.assertFalse(book_a2["interfaces"][0]["auth_active"])
            self.assertTrue(any("auth_active_downgraded" in n for n in notes_a2))

            # Probe 2C: map.json mark=not_offered must NOT be upgraded to supported via approvals.
            approvals_c2 = json.loads((FIXTURES_ROOT / "fixture_c_mixed_adversarial" / "inputs" / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_c2["journeys"]["member_ledger"]["status"] = "supported"
            approvals_c2["journeys"]["member_ledger"]["public_visibility"] = {
                "approved_for_public_disclosure": True,
                "approved_by": "manager@example.test",
                "approved_at": "2026-12-09T16:30:00Z",
                "reason": "Attempted override of not_offered mark.",
            }
            (inputs_c / "disclosure-approvals.json").write_text(json.dumps(approvals_c2), encoding="utf-8")
            prof_c2, _ = CP.build_capability_profile(inputs_c)
            ledger = next(j for j in prof_c2["journeys"] if j["journey_id"] == "member_ledger")
            self.assertEqual(ledger["status"], "unsupported")

    def test_blocker3_private_details_never_cross_public_boundary_and_internal_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs_a = root / "inputs_a"
            shutil.copytree(FIXTURES_ROOT / "fixture_a_browser_only" / "inputs", inputs_a)
            approvals_a = json.loads((inputs_a / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_a["journeys"]["book"]["interfaces"][0]["description"] = "Check https://127.0.0.1/admin first"
            approvals_a["journeys"]["book"]["inspected_urls"].append("https://127.0.0.1/admin/internal")
            # Remove explicit staff_fallback on book so internal decision note could be tested for leakage.
            approvals_a["journeys"]["book"].pop("staff_fallback", None)
            (inputs_a / "disclosure-approvals.json").write_text(json.dumps(approvals_a), encoding="utf-8")

            # Inject a private note in decisions.json to ensure internal decision notes never become public staff instructions.
            decisions_a = json.loads((inputs_a / "decisions.json").read_text(encoding="utf-8"))
            decisions_a["decisions"][0]["note"] = "INTERNAL_ONLY_ESCALATION_NOTE do not share publicly"
            (inputs_a / "decisions.json").write_text(json.dumps(decisions_a), encoding="utf-8")

            prof_path = root / "capability-profile.json"
            out_a = root / "out_a"
            self.ok("build-profile", str(inputs_a), "--out", str(prof_path))
            self.ok("export-profile", str(inputs_a), "--out-dir", str(out_a))

            internal_raw = prof_path.read_text(encoding="utf-8")
            public_raw = (out_a / "merchant-capability-profile.public.json").read_text(encoding="utf-8")
            instr_raw = (out_a / "agent-instructions.md").read_text(encoding="utf-8")
            poppy_raw = (out_a / "poppy.draft.json").read_text(encoding="utf-8")
            trace_raw = (out_a / "export-trace.json").read_text(encoding="utf-8")

            for label, content in (
                ("internal", internal_raw),
                ("public", public_raw),
                ("instructions", instr_raw),
                ("poppy", poppy_raw),
                ("trace", trace_raw),
            ):
                self.assertNotIn("127.0.0.1", content, f"loopback URL leaked into {label}")
                self.assertNotIn("/admin", content, f"admin path leaked into {label}")

            for label, content in (("public", public_raw), ("instructions", instr_raw), ("poppy", poppy_raw)):
                self.assertNotIn("INTERNAL_ONLY_ESCALATION_NOTE", content, f"internal decision note leaked into {label}")

            internal_doc = json.loads(internal_raw)
            public_doc = json.loads(public_raw)
            self.assertEqual(internal_doc.get("artifact_sensitivity"), "internal_restricted_do_not_publish")
            self.assertEqual(public_doc.get("artifact_sensitivity"), "public_approved_projection")
            self.assertNotIn("desk_discovery", public_doc["merchant"])

        # Fixture C internal profile must also redact bearer token and exclude /admin/book.
        c_internal_raw = (FIXTURES_ROOT / "fixture_c_mixed_adversarial" / "expected" / "capability-profile.json").read_text(encoding="utf-8")
        self.assertNotIn("demo-internal-session-99887766", c_internal_raw)
        self.assertNotIn("/admin/book", c_internal_raw)

    def test_blocker4_trace_hygiene_excluded_routes_and_conflict_snapshots(self):
        # Probe 4A: Excluded /vip and withheld journey URLs must NEVER appear in export-trace.json.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs_c = root / "inputs_c"
            shutil.copytree(FIXTURES_ROOT / "fixture_c_mixed_adversarial" / "inputs", inputs_c)
            approvals_c = json.loads((inputs_c / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_c["journeys"]["member_ledger"]["interfaces"] = [{
                "kind": "authenticated_web",
                "url": "https://cedar-spa.example/secret-ledger-route",
                "description": "Withheld ledger page.",
                "auth_active": False,
                "auth_mechanism": "session_cookie",
            }]
            (inputs_c / "disclosure-approvals.json").write_text(json.dumps(approvals_c), encoding="utf-8")
            out_c = root / "out_c"
            self.ok("export-profile", str(inputs_c), "--out-dir", str(out_c))
            trace_c_raw = (out_c / "export-trace.json").read_text(encoding="utf-8")
            self.assertNotIn("/vip", trace_c_raw)
            self.assertNotIn("/secret-ledger-route", trace_c_raw)
            self.assertNotIn("/admin/book", trace_c_raw)

            # Probe 4B: Conflict snapshot with /admin?token=... must NOT echo raw URL or token in export-trace.json.
            inputs_b = FIXTURES_ROOT / "fixture_b_native_mcp_api" / "inputs"
            bad_snapshot = {
                "protocol_version": "1.0",
                "organization": {
                    "name": "Ridge Cycles Desk",
                    "domain": "ridge-cycles.example",
                },
                "apis": [{
                    "type": "mcp",
                    "url": "https://ridge-cycles.example/admin?token=synthetic-leak-token-999",
                    "description": "Leaked admin endpoint.",
                }],
            }
            snap_path = root / "bad-snapshot.json"
            snap_bytes = json.dumps(bad_snapshot).encode("utf-8")
            snap_path.write_bytes(snap_bytes)
            out_b = root / "out_b"
            self.ok("export-profile", str(inputs_b), "--desk-poppy", str(snap_path), "--out-dir", str(out_b))
            trace_b_raw = (out_b / "export-trace.json").read_text(encoding="utf-8")
            trace_b = json.loads(trace_b_raw)
            self.assertEqual(trace_b["poppy_adapter"]["reconciliation"]["status"], "conflict_requires_owner_resolution")
            self.assertNotIn("/admin", trace_b_raw)
            self.assertNotIn("synthetic-leak-token-999", trace_b_raw)
            self.assertNotIn("token=", trace_b_raw)
            self.assertEqual(trace_b["poppy_adapter"]["desk_poppy_sha256"], CP.sha256_bytes(snap_bytes))

    def test_blocker5_missing_or_invalid_serving_origin_and_canonical_url_validation(self):
        # Probe 5A: Removing A's origin must NOT emit unconfigured.invalid and must refuse Poppy draft.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs_a = root / "inputs_a"
            shutil.copytree(FIXTURES_ROOT / "fixture_a_browser_only" / "inputs", inputs_a)
            approvals_a = json.loads((inputs_a / "disclosure-approvals.json").read_text(encoding="utf-8"))
            approvals_a["merchant"].pop("origin", None)
            (inputs_a / "disclosure-approvals.json").write_text(json.dumps(approvals_a), encoding="utf-8")

            prof_path = root / "profile.json"
            out_a = root / "out_a"
            self.ok("build-profile", str(inputs_a), "--out", str(prof_path))
            self.ok("export-profile", str(inputs_a), "--out-dir", str(out_a))

            self.assertNotIn("unconfigured.invalid", prof_path.read_text(encoding="utf-8"))
            self.assertNotIn("unconfigured.invalid", (out_a / "export-trace.json").read_text(encoding="utf-8"))
            self.assertFalse((out_a / "poppy.draft.json").exists())
            trace_a = json.loads((out_a / "export-trace.json").read_text(encoding="utf-8"))
            self.assertEqual(trace_a["poppy_adapter"]["status"], "refused")
            self.assertFalse(trace_a["poppy_adapter"]["draft_generated"])
            self.assertTrue(trace_a["poppy_adapter"]["refusal_reasons"])

        # Probe 5B: Canonical URL & host validator rejects shorthand IPs, bad labels, CGNAT, IPv6 private, admin paths.
        bad_origins = (
            "https://127.1",
            "https://10.1",
            "https://0177.0.0.1",
            "https://0x7f000001",
            "https://2130706433",
            "https://bad..host",
            "https://-bad.example",
            "https://bad-.example",
            "https://intranet",
            "https://100.64.0.1",
            "https://0.0.0.1",
            "https://[::1]",
            "https://[fc00::1]",
            "https://[fe80::1]",
            "https://[::ffff:127.0.0.1]",
            "https://unconfigured.invalid",
            "http://harbor-kayak.example",
            "https://user:pass@example.com",
        )
        for origin in bad_origins:
            with self.subTest(origin=origin):
                norm, domain, err = CP.normalize_public_origin(origin)
                self.assertIsNone(norm, f"expected invalid origin rejected: {origin}")
                self.assertIsNone(domain)
                self.assertTrue(err)
                ok, _ = CP.validate_public_url(origin + "/book")
                self.assertFalse(ok, f"expected unsafe URL rejected: {origin}/book")

        for bad_path_url in (
            "https://harbor-kayak.example/wp-admin",
            "https://harbor-kayak.example/%61dmin/book",
            "https://harbor-kayak.example/internal/status",
        ):
            with self.subTest(url=bad_path_url):
                ok, _ = CP.validate_public_url(bad_path_url)
                self.assertFalse(ok)

        # Ordinary HTTPS case folding and :443 stripping still work.
        norm, domain, err = CP.normalize_public_origin("HTTPS://Harbor-Kayak.Example:443")
        self.assertEqual((norm, domain, err), ("https://harbor-kayak.example", "harbor-kayak.example", None))

    def test_blocker6_desk_reconciliation_false_matches_auth_conflicts_and_bridge_validity(self):
        inputs_b = FIXTURES_ROOT / "fixture_b_native_mcp_api" / "inputs"

        # Probe 6D: Fixture B passes existing 0.6 oh.py validate --stage bridge cleanly.
        self.ok("validate", str(inputs_b), "--stage", "bridge")

        internal_b, _ = CP.build_capability_profile(inputs_b)

        # Probe 6A: Snapshot with wrong.example and /different must return conflict, NOT reconciled.
        wrong_snap = {
            "protocol_version": "1.0",
            "organization": {"name": "Ridge Cycles", "domain": "wrong.example"},
            "apis": [{"type": "mcp", "url": "https://wrong.example/different", "description": "Wrong desk."}],
        }
        wrong_bundle = CP.export_capability_profile(internal_b, desk_poppy=wrong_snap)
        wrong_recon = wrong_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(wrong_recon["status"], "conflict_requires_owner_resolution")
        wrong_codes = {c["code"] for c in wrong_recon["conflicts"]}
        self.assertIn("desk_origin_mismatch", wrong_codes)
        self.assertIn("desk_endpoint_mismatch", wrong_codes)

        # Probe 6B: Matching endpoint declaring extra auth/scopes must return conflict.
        extra_auth_snap = {
            "protocol_version": "1.0",
            "organization": {"name": "Ridge Cycles", "domain": "desk.ridge-cycles.example"},
            "apis": [{
                "type": "mcp",
                "url": "https://desk.ridge-cycles.example/mcp",
                "description": "Book, change, or cancel appointments with Ridge Cycles.",
                "auth": {"type": "oauth2", "scopes": ["admin:all"]},
            }],
        }
        auth_bundle = CP.export_capability_profile(internal_b, desk_poppy=extra_auth_snap)
        auth_recon = auth_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(auth_recon["status"], "conflict_requires_owner_resolution")
        self.assertIn("desk_auth_scope_conflict", {c["code"] for c in auth_recon["conflicts"]})

        # Probe 6C: No-desk profile with bridge_open_blocking must report conflict BEFORE standalone_no_desk.
        no_desk_blocked = deepcopy(internal_b)
        no_desk_blocked["merchant"]["desk_discovery"]["has_act_desk"] = False
        no_desk_blocked["merchant"]["desk_discovery"]["desk_origin"] = None
        no_desk_blocked["merchant"]["desk_discovery"]["desk_mcp_url"] = None
        no_desk_blocked["merchant"]["desk_discovery"]["bridge_open_blocking"] = ["OH-05"]
        blocked_bundle = CP.export_capability_profile(no_desk_blocked, desk_poppy=None)
        blocked_recon = blocked_bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(blocked_recon["status"], "conflict_requires_owner_resolution")
        self.assertIn("bridge_has_open_blocking", {c["code"] for c in blocked_recon["conflicts"]})


def _mutated_fixture(tmp: Path, fixture: str, mutate) -> Path:
    """Copy a fixture's inputs into tmp and apply mutate(docs) to its parsed JSON files."""
    inputs = tmp / fixture
    shutil.copytree(FIXTURES_ROOT / fixture / "inputs", inputs)
    docs = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in inputs.glob("*.json")
    }
    mutate(docs)
    for name, data in docs.items():
        (inputs / name).write_text(json.dumps(data), encoding="utf-8")
    return inputs


def _export(inputs: Path, desk_poppy=None):
    profile, _notes, audit = CP.build_capability_profile_with_audit(inputs)
    bundle = CP.export_capability_profile(profile, desk_poppy=desk_poppy, build_audit=audit)
    public_text = json.dumps(bundle["public_profile"])
    trace_text = json.dumps(bundle["export_trace"])
    poppy_doc = bundle["poppy_result"].document
    return bundle, public_text, bundle["agent_instructions_md"], trace_text, poppy_doc


class ReauditOneTests(unittest.TestCase):
    """Regression tests for the findings of independent re-audit #1 (each failed on 74c2281)."""

    def test_reaudit_b2_web_form_url_cannot_be_advertised_as_mcp_with_active_auth(self):
        def mutate(docs):
            iface = docs["disclosure-approvals.json"]["journeys"]["book"]["interfaces"][0]
            iface["url"] = "https://ridge-cycles.example/service/book"
            iface["auth_mechanism"] = "poppy_session"
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_b_native_mcp_api", mutate)
            bundle, public_text, _md, _trace, poppy_doc = _export(inputs)
            book = next(j for j in bundle["public_profile"]["journeys"] if j["journey_id"] == "book")
            for iface in book["interfaces"]:
                if iface["kind"] in ("existing_mcp", "existing_api"):
                    self.assertNotIn("/service/book", iface["url"])
            self.assertNotIn(
                "https://ridge-cycles.example/service/book",
                [api["url"] for api in (poppy_doc or {}).get("apis", [])],
            )

    def test_reaudit_b3_decision_findings_and_nested_private_urls_stay_out_of_public_outputs(self):
        def mutate(docs):
            for dec in docs["decisions.json"]["decisions"]:
                if dec["id"] == "OH-04":
                    dec["found"] = "Private staff line +1-555-0177"
            docs["disclosure-approvals.json"]["journeys"]["book"]["interfaces"][0]["description"] = (
                "Start at https://harbor-kayak.example/go?next=https://127.0.0.1/admin today."
            )
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_a_browser_only", mutate)
            _bundle, public_text, md, _trace, poppy_doc = _export(inputs)
            for label, text in (("public", public_text), ("instructions", md), ("poppy", json.dumps(poppy_doc))):
                with self.subTest(output=label):
                    self.assertNotIn("555-0177", text)
                    self.assertNotIn("127.0.0.1", text)
        for url in (
            "https://harbor-kayak.example/go?next=https://127.0.0.1/admin",
            "https://harbor-kayak.example/go?next=https%3A%2F%2F127.0.0.1%2Fadmin",
            "https://harbor-kayak.example/go?next=//127.0.0.1/admin",
        ):
            with self.subTest(url=url):
                self.assertFalse(CP.validate_public_url(url)[0])

    def test_reaudit_b4_trace_never_echoes_invalid_kinds_or_bridge_blocker_text(self):
        def mutate_c(docs):
            docs["disclosure-approvals.json"]["journeys"]["instant_vip_upgrade"]["interfaces"][0]["kind"] = (
                "https://cedar-spa.example/vip"
            )
        def mutate_b(docs):
            docs["bridge.json"]["open_blocking"] = ["Internal billing PIN is 7714"]
        with tempfile.TemporaryDirectory() as tmp:
            inputs_c = _mutated_fixture(Path(tmp), "fixture_c_mixed_adversarial", mutate_c)
            _b, _p, _md, trace_c, _d = _export(inputs_c)
            self.assertNotIn("cedar-spa.example/vip", trace_c)
            inputs_b = _mutated_fixture(Path(tmp), "fixture_b_native_mcp_api", mutate_b)
            desk = json.loads((inputs_b / "desk_poppy_reconciled.json").read_text(encoding="utf-8"))
            bundle_b, public_b, md_b, trace_b, poppy_b = _export(inputs_b, desk_poppy=desk)
            for text in (trace_b, public_b, md_b, json.dumps(poppy_b)):
                self.assertNotIn("7714", text)
            recon = bundle_b["export_trace"]["poppy_adapter"]["reconciliation"]
            self.assertEqual(recon["status"], "conflict_requires_owner_resolution")

    def test_reaudit_b5_invalid_punycode_and_non_ascii_ports_are_rejected(self):
        for origin in (
            "https://xn--a.example",
            "https://harbor-kayak.example:４４３",
            "https://harbor-kayak.ｅxample",
        ):
            with self.subTest(origin=origin):
                self.assertIsNone(CP.normalize_public_origin(origin)[0])
                self.assertFalse(CP.validate_public_url(origin + "/book")[0])
        self.assertEqual(
            CP.normalize_public_origin("https://xn--bcher-kva.example")[0], "https://xn--bcher-kva.example"
        )

        def mutate(docs):
            docs["disclosure-approvals.json"]["merchant"]["origin"] = "https://xn--a.example"
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_a_browser_only", mutate)
            bundle, _p, _md, _t, poppy_doc = _export(inputs)
            self.assertIsNone(poppy_doc)
            self.assertIsNone(bundle["public_profile"]["merchant"]["origin"])

    def test_reaudit_b6_desk_without_snapshot_or_with_bad_snapshot_shape_never_reconciles(self):
        def mutate(docs):
            docs["disclosure-approvals.json"]["merchant"]["desk_discovery"] = {"has_act_desk": True}
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_b_native_mcp_api", mutate)
            bundle, *_ = _export(inputs)
            recon = bundle["export_trace"]["poppy_adapter"]["reconciliation"]
            self.assertEqual(recon["status"], "conflict_requires_owner_resolution")

        inputs_b = FIXTURES_ROOT / "fixture_b_native_mcp_api" / "inputs"
        desk = json.loads((inputs_b / "desk_poppy_reconciled.json").read_text(encoding="utf-8"))
        desk["apis"][0]["description"] = False
        bundle, *_ = _export(inputs_b, desk_poppy=desk)
        recon = bundle["export_trace"]["poppy_adapter"]["reconciliation"]
        self.assertEqual(recon["status"], "conflict_requires_owner_resolution")

    def test_reaudit_new1_write_confirmation_cannot_be_disabled_for_needs_approval_actions(self):
        def mutate(docs):
            docs["disclosure-approvals.json"]["journeys"]["book"]["consent_write_approval"] = {
                "required": False, "mechanism": "none_read_only", "notes": "No confirmation.",
            }
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_b_native_mcp_api", mutate)
            bundle, _p, md, _t, _d = _export(inputs)
            book = next(j for j in bundle["public_profile"]["journeys"] if j["journey_id"] == "book")
            self.assertTrue(book["requirements"]["consent_write_approval"]["required"])
            self.assertNotIn("No confirmation required", md)

    def test_reaudit_new2_rejected_staff_contacts_do_not_return_through_fallback(self):
        def mutate(docs):
            change = docs["disclosure-approvals.json"]["journeys"]["change"]
            change["interfaces"][0]["url"] = "tel:+1-555-0142"
            change["staff_fallback"]["target"] = "tel:+1-555-0142"
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_a_browser_only", mutate)
            _b, public_text, md, _t, _d = _export(inputs)
            self.assertNotIn("555-0142", public_text)
            self.assertNotIn("555-0142", md)

    def test_reaudit_new3_not_offered_action_cannot_ground_a_supported_journey(self):
        def mutate(docs):
            book = docs["disclosure-approvals.json"]["journeys"]["book"]
            book["action_ids"] = ["A-01", "A-04"]
            book.pop("status", None)
            book["interfaces"][0]["url"] = "https://cedar-spa.example/help"
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_c_mixed_adversarial", mutate)
            bundle, public_text, md, _t, _d = _export(inputs)
            statuses = {j["journey_id"]: j["status"] for j in bundle["public_profile"]["journeys"]}
            self.assertNotEqual(statuses.get("book"), "supported")
            self.assertNotIn("cedar-spa.example/help", public_text)

    def test_reaudit_new4_standalone_validators_enforce_the_json_schemas(self):
        expected = FIXTURES_ROOT / "fixture_a_browser_only" / "expected"
        public = json.loads((expected / "merchant-capability-profile.public.json").read_text(encoding="utf-8"))
        no_target = deepcopy(public)
        del no_target["journeys"][0]["requirements"]["staff_fallback"]["target"]
        self.assertTrue(CP.validate_capability_profile(no_target, public=True))
        self.assertTrue(CP.validate_capability_profile(no_target, public=False))
        unapproved = deepcopy(public)
        unapproved["journeys"][0]["public_visibility"]["approved_for_public_disclosure"] = False
        self.assertTrue(CP.validate_capability_profile(unapproved, public=False))
        sample = json.loads((FIXTURES_ROOT / "sample-verification-result.json").read_text(encoding="utf-8"))
        self.assertEqual(CP.validate_verification_result(sample), [])
        bad_notes = deepcopy(sample)
        bad_notes["results"][0]["notes"] = 42
        self.assertTrue(CP.validate_verification_result(bad_notes))

    def test_reaudit_new5_basic_auth_and_refresh_tokens_are_redacted(self):
        def mutate(docs):
            docs["disclosure-approvals.json"]["journeys"]["book"]["interfaces"][0]["description"] = (
                "Use Authorization: Basic dGVzdDp0ZXN0 or "
                "https://harbor-kayak.example/book?refresh_token=synthetic123 to book."
            )
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_a_browser_only", mutate)
            _b, public_text, md, _t, _d = _export(inputs)
            for text in (public_text, md):
                self.assertNotIn("dGVzdDp0ZXN0", text)
                self.assertNotIn("synthetic123", text)

    def test_reaudit_new6_public_ipv6_origin_exports(self):
        def mutate(docs):
            docs["disclosure-approvals.json"]["merchant"]["origin"] = "https://[2606:4700:4700::1111]"
        with tempfile.TemporaryDirectory() as tmp:
            inputs = _mutated_fixture(Path(tmp), "fixture_a_browser_only", mutate)
            bundle, *_ = _export(inputs)
            self.assertEqual(bundle["public_profile"]["merchant"]["origin"], "https://[2606:4700:4700::1111]")


class SchemaCheckAgreementTests(unittest.TestCase):
    """The stdlib schema checker must agree with jsonschema where jsonschema is installed."""

    def test_stdlib_schema_checker_agrees_with_jsonschema_on_mutations(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        import random
        from schema_check import load_schema, schema_errors

        rng = random.Random(7)
        cases = [
            (path, "capability-profile.schema.json")
            for path in sorted(FIXTURES_ROOT.glob("fixture_*/expected/*capability-profile*.json"))
        ]
        cases.append((FIXTURES_ROOT / "sample-verification-result.json", "verification-result.schema.json"))
        values = [None, True, False, 0, -1, 42, 1.5, "", "x", [], {}, "unknown", "supported"]

        def paths(obj, prefix=()):
            yield prefix
            if isinstance(obj, dict):
                for key, val in obj.items():
                    yield from paths(val, prefix + (key,))
            elif isinstance(obj, list):
                for idx, val in enumerate(obj):
                    yield from paths(val, prefix + (idx,))

        for path, schema_name in cases:
            doc = json.loads(path.read_text(encoding="utf-8"))
            schema = load_schema(schema_name)
            reference = jsonschema.Draft202012Validator(schema)
            self.assertEqual(schema_errors(doc, schema), [], path.name)
            candidates = list(paths(doc))[1:]
            for _ in range(300):
                mutated = deepcopy(doc)
                target = rng.choice(candidates)
                parent = mutated
                for key in target[:-1]:
                    parent = parent[key]
                if isinstance(parent, dict) and rng.random() < 0.3:
                    del parent[target[-1]]
                else:
                    parent[target[-1]] = rng.choice(values)
                self.assertEqual(
                    bool(schema_errors(mutated, schema)),
                    not reference.is_valid(mutated),
                    f"{path.name} mutation at {target}",
                )


if __name__ == "__main__":
    unittest.main()
