import json
import os
import secrets
import selectors
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from actdesk.adapter import Adapter
from actdesk.settings import load_settings


PACKAGE = Path(__file__).resolve().parents[1]
TEMPLATES = PACKAGE / "templates"


class TemplateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        self.handoff = root / "handoff with spaces"
        self.handoff.mkdir()
        self.settings = self.handoff / "desk.json"
        self.user_file = root / "customers.json"
        self.customer_id = secrets.token_urlsafe(24)
        self.user_file.write_text(json.dumps({
            self.customer_id: {"alias": "test-visitor", "name": "Visitor", "email": "test@example.test", "phone": ""},
        }), encoding="utf-8")
        self.env = {
            "ACTDESK_CUSTOMERS": str(self.user_file), "ACTDESK_PORT": "0",
            "ACTDESK_SMTP_HOST": "127.0.0.1", "ACTDESK_SMTP_PORT": "1025",
        }

    def test_template_settings_load(self):
        raw = json.loads((TEMPLATES / "desk.json").read_text(encoding="utf-8"))
        self.assertEqual(set(raw["_about"]), raw.keys() - {"_about"})
        self.assertTrue(all(isinstance(line, str) and len(line.splitlines()) == 1 for line in raw["_about"].values()))
        self.assertIsNone(raw["smtp"])
        self.assertIsNone(raw["request_id_meta_key"])
        self.assertEqual(raw["_about"]["request_id_meta_key"],
                         "Set to the request-metadata key your assistant platform sends for retries, if any.")
        self.assertEqual(raw["state_dir"], "")
        self.assertEqual(raw["allowed_origins"], [])
        with self.assertRaisesRegex(ValueError, "state_dir requires a path"):
            load_settings(str(TEMPLATES / "desk.json"), self.env)
        raw["state_dir"] = str(self.handoff / "state")
        self.settings.write_text(json.dumps(raw), encoding="utf-8")
        settings = load_settings(str(self.settings), self.env)
        self.assertEqual(settings.approval_routes, ["relayed_yes"])
        self.assertEqual(settings.adapter["module"], "actdesk.adapters.easy_appointments:EasyAppointments")

    def test_start_sh_starts_desk_with_fake(self):
        toolkit = self.root / "export with spaces"
        shutil.copytree(PACKAGE, toolkit / "desk" / "actdesk", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        launcher = self.handoff / "START.sh"
        shutil.copy2(TEMPLATES / "START.sh", launcher)
        settings = json.loads((TEMPLATES / "desk.json").read_text(encoding="utf-8"))
        settings.update(state_dir=str(self.root / "state"), smtp=None,
                        adapter={"module": "example_adapter:ExampleAdapter", "settings": {}})
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        (self.handoff / "example_adapter.py").write_text(
            'import os\nfrom time import time\nfrom actdesk.testing.fake import FakeSystem\n'
            'assert os.path.isabs(os.environ["PYTHONPATH"])\n'
            'class ExampleAdapter(FakeSystem):\n'
            '    def __init__(self, settings):\n'
            '        super().__init__([], {}, "UTC", time)\n',
            encoding="utf-8",
        )
        self.assert_launch(
            [str(launcher)], cwd=self.root, env={**os.environ, **self.env, "TOOLKIT": toolkit.name},
        )

    def test_module_starts_with_environment_and_relative_paths(self):
        settings = json.loads((TEMPLATES / "desk.json").read_text(encoding="utf-8"))
        settings.update(
            business_name={"env": "DESK_NAME", "default": "Fallback Studio"},
            identity={"kind": "bearer_file", "path": {"env": "DESK_MAP", "default": "../customers.json"}},
            state_dir={"env": "DESK_STATE", "default": "state"},
            listen={"host": "127.0.0.1", "port": {"env": "DESK_PORT", "default": "0"}},
            approval_routes=[{"env": "DESK_ROUTE", "default": "relayed_yes"}],
            adapter={"module": {"env": "DESK_ADAPTER", "default": "env_adapter:ExampleAdapter"},
                     "settings": {"zone": {"env": "DESK_ZONE", "default": "UTC"}}},
        )
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        (self.handoff / "env_adapter.py").write_text(
            'from time import time\nfrom actdesk.testing.fake import FakeSystem\n'
            'class ExampleAdapter(FakeSystem):\n'
            '    def __init__(self, settings):\n'
            '        super().__init__([], {}, settings["zone"], time)\n',
            encoding="utf-8",
        )
        env = {**os.environ, "PYTHONPATH": str(PACKAGE.parent), "DESK_NAME": "Environment Studio",
               "DESK_MAP": "../customers.json", "DESK_PORT": "0"}
        self.assert_launch([sys.executable, "-B", "-m", "actdesk", "--settings", str(self.settings)],
                           cwd=self.root, env=env, business_name="Environment Studio")
        self.assertTrue((self.handoff / "state" / "desk.sqlite3").is_file())

    def assert_launch(self, command, *, cwd, env, business_name=None):
        child = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def stop():
            if child.poll() is None:
                child.terminate()
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate(timeout=3)

        self.addCleanup(stop)
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            self.assertTrue(selector.select(timeout=9))
        line = child.stdout.readline().decode().strip()
        if not line and child.poll() is not None:
            self.fail(child.stderr.read().decode().strip())
        self.assertTrue(line.startswith("Desk listening on "), line)
        req = Request(
            line.removeprefix("Desk listening on "),
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.customer_id},
        )
        with urlopen(req, timeout=5) as response:
            names = {tool["name"] for tool in json.load(response)["result"]["tools"]}
        self.assertEqual(names, {"offerings", "availability", "my_bookings", "status", "quote", "confirm"})
        if business_name is not None:
            req.data = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                   "params": {"name": "offerings"}}).encode()
            with urlopen(req, timeout=5) as response:
                result = json.load(response)["result"]["structuredContent"]
            self.assertEqual(result["business_name"], business_name)

    def test_each_adapter_method_explains_its_rule_and_is_a_stub(self):
        import inspect

        from actdesk.adapters.template import TemplateAdapter

        adapter = TemplateAdapter({})
        methods = {name for name, fn in vars(Adapter).items() if not name.startswith("_") and callable(fn)}
        self.assertEqual(len(methods), 10)
        for name in methods:
            with self.subTest(method=name):
                method = getattr(adapter, name)
                self.assertIn(inspect.formatannotation(inspect.signature(method).return_annotation)
                              .replace("actdesk.adapter.", ""), method.__doc__)
                args = [None] * len(inspect.signature(method).parameters)
                with self.assertRaisesRegex(NotImplementedError, "not implemented"):
                    method(*args)

        for name in ("book", "move"):
            self.assertIn("unavailable", getattr(adapter, name).__doc__)
        self.assertIn("conflict", adapter.move.__doc__)
        self.assertIn("reference", adapter.move.__doc__)
        self.assertIn("live=False", adapter.get.__doc__)
        self.assertIn("offset", adapter.open_times.__doc__)
        self.assertIn("business zone", adapter.open_times.__doc__)

    def test_template_adapter_fails_adaptertest_cleanly(self):
        self.settings.write_text("{}", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "actdesk.adaptertest",
             "--adapter", "actdesk.adapters.template:TemplateAdapter", "--settings", str(self.settings),
             "--customer-email", "test@example.test"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 1)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 11, result.stdout)
        self.assertTrue(all(line.startswith("FAIL ") and "not implemented" in line for line in lines), result.stdout)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
