"""Settings for running the booking desk."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import ip_address
from os.path import abspath
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_CONFIG_KEYS = {
    "_about", "business_name", "zone", "services_wording", "staff_names", "rules_text",
    "payment_text", "notice_minutes", "identity", "smtp", "approval_routes", "request_id_meta_key",
    "state_dir", "listen", "adapter", "extensions", "customers", "quote_expiry_minutes", "public_url",
    "allowed_origins",
}


# Exact lowercase origins: https for any host, http only for loopback, no userinfo, wildcard or default port.
_ORIGIN = re.compile(r"(https?)://([a-z0-9-]+(?:\.[a-z0-9-]+)*|\[::1\])(?::([1-9][0-9]{0,4}))?")


# A Poppy client_id (spec 4.1): such an origin, then a path, with no query, fragment or dot segment.
_CLIENT_ID = re.compile(r"([a-z]+://[^/?#]+)(/[^?#\s]+)")


class SettingsError(ValueError):
    pass


def _origin(value) -> bool:
    match = _ORIGIN.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return False
    scheme, host, port = match.groups()
    return ((scheme == "https" or host in ("localhost", "127.0.0.1", "[::1]"))
            and (port is None or int(port) <= 65535 and int(port) != {"https": 443, "http": 80}[scheme]))


def _client_id(value) -> bool:
    match = _CLIENT_ID.fullmatch(value) if isinstance(value, str) else None
    return bool(match) and _origin(match[1]) and not {".", ".."} & set(match[2].split("/"))


# Any setting can be resolved from the environment.
@dataclass(frozen=True, repr=False)
class Settings:
    business_name: str
    zone: str
    services_wording: dict[str, str]
    rules_text: str
    payment_text: str
    notice_minutes: int
    identity: dict[str, str]
    smtp: dict[str, str] | None
    approval_routes: list[str]
    request_id_meta_key: str | None
    state_dir: str
    listen: dict[str, str]
    adapter: dict
    extensions: str | None
    identity_path: str | None = field(default=None, repr=False)
    listen_port: int | None = field(default=None, repr=False)
    smtp_host: str | None = field(default=None, repr=False)
    smtp_port: int | None = field(default=None, repr=False)
    config_dir: str | None = field(default=None, repr=False)
    staff_names: dict[str, str] = field(default_factory=dict)
    customers: str = "existing_only"
    front_door_secret: str | None = field(default=None, repr=False)
    quote_expiry_minutes: int = 10
    public_url: str | None = None
    allowed_origins: tuple[str, ...] = ()


def _loopback(host) -> bool:
    try:
        return host == "localhost" or ip_address(host).is_loopback
    except ValueError:
        return False


def _env_value(env: Mapping[str, str], name: str, setting: str) -> str:
    if not isinstance(name, str) or not name or not env.get(name):
        raise SettingsError(f"{setting} requires a set environment variable")
    return env[name]


def _resolve(value, env):
    if isinstance(value, list):
        return [_resolve(item, env) for item in value]
    if not isinstance(value, dict):
        return value
    if "env" not in value or value.keys() - {"env", "default"}:
        return {key: _resolve(item, env) for key, item in value.items()}
    name, default = value["env"], value.get("default", "")
    if not isinstance(name, str) or not name or not isinstance(default, str):
        raise SettingsError("An environment reference requires an env name and an optional string default")
    if name in env or "default" in value:
        return env.get(name, default)
    raise SettingsError(f"{name} requires a set environment variable")


def _port(raw, setting: str, minimum: int) -> int:
    try:
        if type(raw) not in (int, str):
            raise ValueError
        value = int(raw)
    except ValueError:
        raise SettingsError(f"{setting} requires an integer port") from None
    if not minimum <= value <= 65535:
        raise SettingsError(f"{setting} is outside the port range")
    return value


def load_settings(path: str, env: Mapping[str, str]) -> Settings:
    """Load JSON and resolve the desk's environment references once."""
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SettingsError("Could not read settings JSON") from None
    if not isinstance(config, dict):
        raise SettingsError("Settings must be a JSON object")
    if unknown := config.keys() - _CONFIG_KEYS:
        raise SettingsError(f"Unknown desk setting: {', '.join(sorted(unknown))}")
    config = {"smtp": None, "request_id_meta_key": None, "extensions": None} | _resolve(config, env)
    config.pop("_about", None)
    if config.get("customers", "existing_only") not in ("existing_only", "create"):
        raise SettingsError("customers must be existing_only or create")
    origins = config.get("allowed_origins", [])
    if not isinstance(origins, list) or not all(_origin(origin) for origin in origins):
        raise SettingsError("allowed_origins must list origins such as https://shop.example")
    config["allowed_origins"] = tuple(origins)
    directory = Path(path).resolve().parent

    def local_path(value, setting):
        if not isinstance(value, str) or not value:
            raise SettingsError(f"{setting} requires a path")
        return abspath(directory / value)

    def argument(section, key):
        source = config[section]
        env_key = f"{key}_env"
        return source[key] if key in source else _env_value(env, source[env_key], f"{section}.{env_key}")

    routes = config.get("approval_routes")
    if not isinstance(routes, list) or not routes:
        raise SettingsError("Enable at least one approval route")
    if any(route != "relayed_yes" for route in routes):
        raise SettingsError("Approval route not available yet")

    try:
        notice = config["notice_minutes"]
        if type(notice) is not int or notice < 0:
            raise SettingsError("Notice minutes must be a non-negative integer")
        expiry = config.get("quote_expiry_minutes", 10)
        if type(expiry) is not int or expiry < 1:
            raise SettingsError("quote_expiry_minutes must be a positive integer")
        url = config.get("public_url")
        if url is not None and not (isinstance(url, str) and (
                url.startswith("https://") or url.startswith("http://") and _loopback(urlsplit(url).hostname))):
            raise SettingsError("public_url must be an https URL; http is allowed only on loopback")
        try:
            ZoneInfo(config["zone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise SettingsError("Unknown business time zone") from None
        identity = config["identity"]
        if identity["kind"] not in ("bearer_file", "guest"):
            raise SettingsError("Unknown identity kind")
        agents = identity.get("poppy_agents", [])
        if not isinstance(agents, list) or not all(map(_client_id, agents)):
            raise SettingsError("identity.poppy_agents must list client_id URLs such as https://agent.example/agent.json")
        if "front_door_secret" in identity:
            raise SettingsError("Name the front-door secret's variable in identity.front_door_secret_env")
        for limit in ("texts_per_hour", "new_customers_per_hour"):
            if limit in identity and (type(identity[limit]) is not int or identity[limit] < 1):
                raise SettingsError(f"identity.{limit} must be a positive integer")
        door = identity.get("front_door_secret_env")
        business = identity.get("front_door_business")
        if door and not (isinstance(business, str) and business and business == business.strip()):
            raise SettingsError("identity.front_door_business must name the business ID the front door signs for, "
                                "without surrounding spaces")
        bearer = identity["kind"] == "bearer_file" or identity.keys() & {"path", "path_env"}
        config["state_dir"] = local_path(config["state_dir"], "state_dir")
        options = config["adapter"].get("settings")
        rate = options.get("rate_limit") if isinstance(options, dict) else None
        if isinstance(rate, dict) and "shared_file" in rate:
            rate["shared_file"] = local_path(rate["shared_file"], "rate_limit.shared_file")
        smtp = config.get("smtp")
        if smtp is not None and (not isinstance(smtp, dict)
                                 or not isinstance(smtp.get("from"), str) or not smtp["from"].strip()):
            raise SettingsError("smtp.from requires a sender address")
        return Settings(
            **config,
            config_dir=str(directory),
            identity_path=local_path(argument("identity", "path"), "identity.path") if bearer else None,
            front_door_secret=_env_value(env, door, "identity.front_door_secret_env") if door else None,
            listen_port=_port(argument("listen", "port"), "listen.port", minimum=0),
            smtp_host=argument("smtp", "host") if smtp is not None else None,
            smtp_port=_port(argument("smtp", "port"), "smtp.port", minimum=1) if smtp is not None else None,
        )
    except (KeyError, TypeError):
        raise SettingsError("Missing or invalid desk setting") from None
