import json
import tempfile
import unittest
from pathlib import Path

from actdesk.settings import SettingsError, load_settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "desk.json"
        self.env = {
            "DESK_CUSTOMER_FILE": str(self.path.parent / "customer-map.json"),
            "DESK_MAIL_HOST": "mail.example.test",
            "DESK_MAIL_PORT": "1025",
            "DESK_LISTEN_PORT": "0",
        }
        self.config = {
            "business_name": "Test Studio",
            "zone": "Europe/Lisbon",
            "services_wording": {"S1": "First visit"},
            "rules_text": "Give us 24 hours' notice.",
            "payment_text": "Pay at the visit.",
            "notice_minutes": 1440,
            "identity": {"kind": "bearer_file", "path_env": "DESK_CUSTOMER_FILE"},
            "smtp": {"host_env": "DESK_MAIL_HOST", "port_env": "DESK_MAIL_PORT", "from": "desk@example.test"},
            "approval_routes": ["relayed_yes"],
            "request_id_meta_key": "example/request_id",
            "state_dir": str(Path(directory) / "state"),
            "listen": {"host": "127.0.0.1", "port_env": "DESK_LISTEN_PORT"},
            "adapter": {"module": "example:Adapter", "settings": {"url_env": "ADAPTER_URL"}},
            "extensions": None,
        }

    def load(self, env):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")
        return load_settings(str(self.path), env)

    def test_smtp_requires_a_sender(self):
        del self.config["smtp"]["from"]
        with self.assertRaisesRegex(SettingsError, "smtp.from"):
            self.load(self.env)

    def test_settings_omit_mode(self):
        self.assertNotIn("mode", vars(self.load(self.env)))

    def test_customer_policy_defaults_to_existing_and_validates_explicit_modes(self):
        self.assertEqual(getattr(self.load(self.env), "customers", None), "existing_only")
        for mode in ("existing_only", "create"):
            self.config["customers"] = mode
            self.assertEqual(self.load(self.env).customers, mode)
        self.config["customers"] = "unknown"
        with self.assertRaisesRegex(SettingsError, "customers"):
            self.load(self.env)

    def test_allowed_origins_default_to_same_origin_only_and_accept_exact_origins(self):
        self.assertEqual(self.load(self.env).allowed_origins, ())
        accepted = ["https://shop.example", "https://book.shop.example:8443", "https://xn--caf-dma.example",
                    "http://localhost", "http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"]
        self.config["allowed_origins"] = accepted
        self.assertEqual(self.load(self.env).allowed_origins, tuple(accepted))
        for value in (["*"], ["https://shop.example/"], ["shop.example"], ["https://shop.example/page"],
                      ["ftp://shop.example"], "https://shop.example", [1],
                      ["http://shop.example"], ["http://192.168.1.5:8080"], ["http://localhost.shop.example"],
                      ["https://*.shop.example"], ["https://*"], ["https://user" "@shop.example"],
                      ["https://user:secret" "@shop.example"], ["https://shop.example:443"], ["http://localhost:80"],
                      ["https://Shop.Example"], ["HTTPS://shop.example"], ["http://LOCALHOST:8080"],
                      ["https://shop.example:"], ["https://shop.example:0"], ["https://shop.example:65536"],
                      ["https://shop.example:08443"], ["https://shop.example."], ["https://shop..example"],
                      ["https://shop example"], ["https://shop.example\n"], ["https://shop.example?x=1"],
                      ["https://shop.example#top"], ["https://"], ["null"]):
            with self.subTest(value=value):
                self.config["allowed_origins"] = value
                with self.assertRaisesRegex(SettingsError, "allowed_origins"):
                    self.load(self.env)

    def test_unknown_top_level_keys_name_the_bad_setting(self):
        valid = self.config.copy()
        for key in ("mode", "notice_minuts", "listen_port"):
            with self.subTest(key=key):
                self.config = {**valid, key: "book"}
                with self.assertRaisesRegex(SettingsError, key):
                    self.load(self.env)

    def test_no_routes_refuses(self):
        self.config["approval_routes"] = []
        with self.assertRaises(SettingsError):
            self.load(self.env)

    def test_unknown_route_refuses(self):
        self.config["approval_routes"].append("unknown")
        with self.assertRaises(SettingsError):
            self.load(self.env)

    def test_env_names_not_values_in_settings(self):
        settings = self.load(self.env)
        self.env["DESK_LISTEN_PORT"] = "8888"

        self.assertEqual(settings.identity["path_env"], "DESK_CUSTOMER_FILE")
        self.assertEqual(settings.smtp["host_env"], "DESK_MAIL_HOST")
        self.assertEqual(settings.smtp["port_env"], "DESK_MAIL_PORT")
        self.assertEqual(settings.listen["port_env"], "DESK_LISTEN_PORT")
        self.assertEqual(settings.identity_path, str(self.path.parent / "customer-map.json"))
        self.assertEqual(settings.smtp_host, "mail.example.test")
        self.assertEqual(settings.smtp_port, 1025)
        self.assertEqual(settings.listen_port, 0)
        for value in (str(self.path.parent / "customer-map.json"), "mail.example.test", "1025"):
            self.assertNotIn(value, self.path.read_text(encoding="utf-8"))

    def test_settings_repr_omits_resolved_environment_values(self):
        self.config["adapter"]["settings"]["url"] = {"env": "ADAPTER_URL"}
        self.config["smtp"]["host"] = {"env": "DESK_MAIL_HOST"}
        self.config["business_name"] = {"env": "DESK_NAME"}
        values = {"ADAPTER_URL": "https://adapter.example.test", "DESK_MAIL_HOST": "mail.example.test",
                  "DESK_NAME": "Environment Studio"}
        description = repr(self.load({**self.env, **values}))

        for name, value in values.items():
            with self.subTest(name=name):
                self.assertFalse(value in description, "Resolved environment value appeared in repr(settings)")

    def test_relative_paths_use_settings_directory(self):
        self.config["state_dir"] = "relative/state"
        self.env["DESK_CUSTOMER_FILE"] = "relative/customers.json"
        self.config["adapter"]["settings"]["rate_limit"] = {"shared_file": "relative/window"}
        settings = self.load(self.env)
        self.assertEqual(Path(settings.state_dir), self.path.parent.resolve() / "relative/state")
        self.assertEqual(Path(settings.identity_path), self.path.parent.resolve() / "relative/customers.json")
        self.assertEqual(Path(settings.adapter["settings"]["rate_limit"]["shared_file"]),
                         self.path.parent.resolve() / "relative/window")

    def test_missing_generic_environment_variable_refuses(self):
        self.config["business_name"] = {"env": "DESK_NAME"}
        with self.assertRaisesRegex(SettingsError, "DESK_NAME"):
            self.load(self.env)

    def test_adapter_can_take_a_resolved_scalar_setting(self):
        self.config["adapter"]["settings"] = {"env": "ADAPTER_PROFILE", "default": "standard"}
        self.assertEqual(self.load(self.env).adapter["settings"], "standard")

    def test_unimplemented_approval_routes_refuse(self):
        for route in ("code", "card", "unknown"):
            with self.subTest(route=route):
                self.config["approval_routes"] = ["relayed_yes", route]
                with self.assertRaisesRegex(SettingsError, "not available yet"):
                    self.load(self.env)

    def test_unset_environment_variable_refuses(self):
        del self.env["DESK_CUSTOMER_FILE"]
        with self.assertRaisesRegex(SettingsError, "identity.path_env.*set environment variable"):
            self.load(self.env)
