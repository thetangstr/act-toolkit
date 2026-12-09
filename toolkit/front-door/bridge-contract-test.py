#!/usr/bin/env python3
"""Check a loopback business bridge using two synthetic customers."""

import argparse
import http.client
import json
import os
from pathlib import Path
import re
import secrets
from urllib.parse import quote, urlsplit


PREFIX = "/agent-bridge"
FIXED_POSTS = {
    "verify_password": "verify-password",
    "deliver_code": "deliver-code",
    "resolve_customer": "resolve-customer",
}
READ_PATH = re.compile(r"/agent-bridge/customers/\{customer_id\}/([a-zA-Z0-9_-]+)")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def contains(content, expected):
    if isinstance(content, dict):
        return any(contains(key, expected) or contains(value, expected)
                   for key, value in content.items())
    if isinstance(content, list):
        return any(contains(value, expected) for value in content)
    if isinstance(content, str) and isinstance(expected, str):
        return expected in content
    return type(content) is type(expected) and content == expected


class Check:
    def __init__(self, url, secret):
        self.url = url
        self.secret = secret
        self.faults = 0

    def fault(self, message):
        self.faults += 1
        print(message)

    def request(self, label, method, path, expected, payload=None, *, authorized=True, want_json=False):
        headers = {"Accept": "application/json"}
        if authorized:
            headers["Authorization"] = "Bearer " + self.secret
        if payload is not None:
            headers["Content-Type"] = "application/json"
        transport = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        connection = transport("127.0.0.1", self.url.port, timeout=5)
        try:
            body = json.dumps(payload) if payload is not None else None
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            if response.status != expected:
                self.fault(f"{label}: expected HTTP {expected}, received {response.status}")
                return None
            if want_json:
                result = json.loads(response.read())
                if not isinstance(result, dict):
                    self.fault(f"{label}: expected a JSON object")
                    return None
                return result
        except (OSError, http.client.HTTPException, UnicodeError, ValueError):
            self.fault(f"{label}: request failed or returned invalid JSON")
        finally:
            connection.close()
        return None

    def run(self, posts, reads, customers):
        first = customers[0]
        probes = {
            "verify-password": {"identifier": first["username"], "password": first["password"]},
            "deliver-code": {"email": first["expected"]["email"], "code": "000000", "expires_in_minutes": 5},
            "resolve-customer": {"email": first["expected"]["email"]},
        }
        self.request("version without secret", "GET", PREFIX + "/version", 401, authorized=False)
        for name in posts:
            self.request(f"{name} without secret", "POST", f"{PREFIX}/{name}", 401,
                         probes[name], authorized=False)

        version = self.request("version", "GET", PREFIX + "/version", 200, want_json=True)
        if version is not None:
            if type(version.get("bridge_version")) is not int or version["bridge_version"] != 1:
                self.fault("version: expected bridge_version 1")
            calls = version.get("calls")
            if not isinstance(calls, list) or not all(isinstance(call, str) for call in calls):
                self.fault("version: calls must be a list of strings")
            else:
                for name in sorted(set(posts) | set(reads)):
                    if name not in calls:
                        self.fault(f"version: missing required call {name}")

        for index, customer in enumerate(customers):
            label = f"customer {index + 1}"
            other = customers[1 - index]
            if "verify-password" in posts:
                self.verify_password(label, customer)
            encoded_id = quote(customer["id"], safe="")
            for name, template in reads.items():
                path = template.replace("{customer_id}", encoded_id)
                read_label = f"{label} read {name}"
                self.request(f"{read_label} without secret", "GET", path, 401, authorized=False)
                result = self.request(read_label, "GET", path, 200, want_json=True)
                if result is not None:
                    self.check_read(read_label, name, result, customer, other, 2 - index)

    def verify_password(self, label, customer):
        path = PREFIX + "/verify-password"
        payload = {"identifier": customer["username"], "password": customer["password"]}
        customer_label = f"{label} verify-password"
        result = self.request(customer_label, "POST", path, 200, payload, want_json=True)
        if result is not None:
            for field in ("customer_id", "display_name", "email"):
                if not nonempty(result.get(field)):
                    self.fault(f"{customer_label}: {field} must be a non-empty string")
            if nonempty(result.get("customer_id")) and result["customer_id"] != customer["id"]:
                self.fault(f"{customer_label}: customer_id does not match")
            if nonempty(result.get("email")) and result["email"] != customer["expected"]["email"]:
                self.fault(f"{customer_label}: email does not match")
        payload["password"] = secrets.token_hex(24)
        self.request(f"{customer_label} with wrong password", "POST", path, 401, payload)

    def check_read(self, label, name, result, customer, other, other_number):
        if not nonempty(result.get("text")):
            self.fault(f"{label}: text must be a non-empty string")
        data = result.get("data")
        if not isinstance(data, dict):
            self.fault(f"{label}: data must be an object")
        elif name == "account":
            if data.get("customer_id") != customer["id"]:
                self.fault(f"{label}: data.customer_id does not match")
            if data.get("email") != customer["expected"]["email"]:
                self.fault(f"{label}: data.email does not match")
        if any(contains(result, value) for value in other["expected"].values()):
            self.fault(f"{label}: contains expected data for customer {other_number}")


class ContractArguments(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, f"{message}\n")


def main():
    parser = ContractArguments(description=__doc__)
    parser.add_argument("bridge_url", metavar="BRIDGE_URL")
    parser.add_argument("--secret-env", required=True, metavar="NAME")
    parser.add_argument("--customers-file", required=True, metavar="PATH")
    parser.add_argument("--spec", required=True, metavar="PATH")
    args = parser.parse_args()

    secret = os.environ.get(args.secret_env)
    if not secret or "\r" in secret or "\n" in secret:
        print("--secret-env must name an environment variable containing the bridge secret")
        return 1
    try:
        url = urlsplit(args.bridge_url)
        if not re.fullmatch(r"https?://127\.0\.0\.1(?::[0-9]+)?/?", args.bridge_url) or url.port == 0:
            raise ValueError
    except ValueError:
        print("BRIDGE_URL must be an HTTP or HTTPS origin on 127.0.0.1")
        return 1

    try:
        customers = read_json(args.customers_file)
        if not isinstance(customers, list) or len(customers) != 2:
            raise ValueError
        for customer in customers:
            if not all(nonempty(customer[key]) for key in ("username", "password", "id")):
                raise ValueError
            if customer["id"] in (".", "..") or not nonempty(customer["expected"]["email"]):
                raise ValueError
            if any(not isinstance(value, (str, int, float, bool)) or value == ""
                   for value in customer["expected"].values()):
                raise ValueError
        if (customers[0]["id"] == customers[1]["id"]
                or customers[0]["expected"]["email"] == customers[1]["expected"]["email"]):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        print("--customers-file must supply two distinct synthetic customer records")
        return 1

    try:
        spec = read_json(args.spec)
        calls = spec["calls"]
        if not isinstance(calls, dict) or "account" not in calls or spec["bridge_version"] != 1:
            raise ValueError
        posts = [route for key, route in FIXED_POSTS.items() if key in calls]
        reads = {"account": PREFIX + "/customers/{customer_id}/account"}
        for operation in spec["operations"]:
            path = operation["path"]
            match = READ_PATH.fullmatch(path)
            if not match:
                raise ValueError
            reads[match[1]] = path
    except (OSError, KeyError, TypeError, ValueError):
        print("--spec must supply a version 1 bridge spec with account and valid operation paths")
        return 1

    check = Check(url, secret)
    check.run(posts, reads, customers)
    return int(check.faults != 0)


if __name__ == "__main__":
    raise SystemExit(main())
