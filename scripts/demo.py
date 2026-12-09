"""Play one short assistant conversation against the ACT desk and a fake tire shop, on 127.0.0.1 only.

scripts/demo.sh prepares the desk and runs this. The fake shop and the test assistant come from the
desk's own test helpers (actdesk.testing); the desk runs as a builder would start it, with START.sh.
"""

import argparse
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

# Every request goes to 127.0.0.1, so ignore inherited proxy settings, as the desk's adapters do.
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))

TRY = Path(__file__).resolve().parent.parent / "toolkit" / "TRY.md"


def say(line=""):
    print(line, flush=True)


def money(cents):
    return f"${cents / 100:,.2f}"


def desk_settings():
    """The desk settings toolkit/TRY.md gives, so the demo checks that page too."""
    block = re.search(r"^```json\n(.*?)^```$", TRY.read_text(encoding="utf-8"), re.M | re.S)
    return json.loads(block.group(1))


class Assistant:
    """A minimal MCP client over HTTP. Each request carries a fresh Poppy Session JWT."""

    def __init__(self, url, agent, origin, user):
        self.url, self.agent, self.origin, self.user = url, agent, origin, user
        self.session_id, self.next_id = None, 0

    def rpc(self, method, params=None, notify=False):
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        if not notify:
            self.next_id += 1
            body["id"] = self.next_id
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
            "Poppy-Version": "1.0",
            "Poppy-Session": self.agent.session(self.origin, self.user, htu=self.url),
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(self.url, json.dumps(body).encode(), headers, method="POST")
        with LOCAL.open(request, timeout=30) as response:
            self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
            raw = response.read().decode()
            kind = response.headers.get("Content-Type", "")
        if notify or not raw.strip():
            return None
        if "event-stream" in kind:
            messages = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:") and line[5:].strip()]
            return [m for m in messages if m.get("id") == body["id"]][-1]
        return json.loads(raw)

    def start(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "act-demo-assistant", "version": "1"}})
        self.rpc("notifications/initialized", notify=True)

    def call(self, name, arguments):
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            raise RuntimeError(f"{name}: {reply['error']}")
        result = reply["result"]
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for_desk(desk, origin, log):
    for _ in range(100):
        if desk.poll() is not None:
            break
        try:
            with LOCAL.open(origin + "/.well-known/poppy.json", timeout=2):
                return
        except OSError:
            time.sleep(0.1)
    raise SystemExit("The desk did not start. Its log:\n" + log.read_text(errors="replace")[-3000:])


def converse(assistant, fake):
    """The conversation. Returns the booking ID the desk gave."""
    say('Customer: "What can I book?"')
    offerings = assistant.call("offerings", {})
    services = offerings["services"]
    listed = ", ".join(f"{s['name']} ({money(s['price_cents'])}, {s['minutes']} min)" for s in services)
    say(f"Desk: {offerings['business_name']} offers {listed}.")
    service = services[0]

    first = date.today() + timedelta(days=2)
    say(f'Customer: "When can I get a {service["name"].lower()}?"')
    openings = assistant.call("availability", {"service": service["id"], "day_from": first.isoformat(),
                                               "day_to": (first + timedelta(days=6)).isoformat()})
    slots = openings.get("slots") or []
    if not slots:
        raise SystemExit(f"The desk found no openings: {json.dumps(openings)}")
    slot = slots[0]
    when = datetime.fromisoformat(slot["start"]).strftime("%A, %B %-d, %-I:%M %p")
    say(f"Desk: {len(slots)} openings in the next week. The first is {when} with {slot['staff_name']}.")

    say('Customer: "The first one, please. I\'m Alex Rivera, alex.rivera@example.test."')
    quote = assistant.call("quote", {"service": slot["service"], "start": slot["start"], "staff": slot["staff"],
                                     "name": "Alex Rivera", "email": "alex.rivera@example.test"})
    if "approval_id" not in quote:
        raise SystemExit(f"The desk refused the quote: {json.dumps(quote)}")
    terms = quote["terms"]
    say("Desk: Here are the exact terms. The assistant shows them to the customer word for word:")
    say(f'  "{quote["ask"]}"')
    say(f"  (total {money(terms['total_cents'])}, due now {money(terms['due_now_cents'])}, "
        f"quote expires in {terms['approval_minutes']} minutes)")

    say('Customer: "Yes, book it."')
    say("Assistant passes on: yes")
    booked = assistant.call("confirm", {"approval_id": quote["approval_id"], "answer": "yes", "approved_by": "person"})
    if booked.get("status") != "booked":
        raise SystemExit(f"The desk did not book: {json.dumps(booked)}")
    say(f"Desk: {booked['message']}")
    reference = booked["booking_id"]

    say("Assistant sends the same yes again, as a retry after a dropped reply would.")
    again = assistant.call("confirm", {"approval_id": quote["approval_id"], "answer": "yes", "approved_by": "person"})
    say(f"Desk: {again['status']}, booking ID {again['booking_id']}. "
        f"The shop now holds {len(fake.appointments)} appointment in total, so nothing was booked twice.")

    say('Customer: "Is it still on?"')
    status = assistant.call("status", {"reference": reference})
    say(f"Desk: {status['status']}. {status['message']}")
    return reference


def show_record(shop_url, token, reference):
    request = urllib.request.Request(f"{shop_url}/v3/appointment/{reference}",
                                     headers={"Authorization": f"Bearer {token}"})
    with LOCAL.open(request, timeout=10) as response:
        row = json.load(response)["data"]
    say()
    say(f"The fake shop's own record of the booking (GET /v3/appointment/{reference}):")
    say(f"  id: {row['id']}")
    say(f"  service: {row['name']}")
    say(f"  start: {row['startDate']}  end: {row['endDate']}")
    say(f"  customer: {row['customerId']}")
    say(f"  cancelled: {'yes' if row.get('cancellationNote') else 'no'}")
    say(f"  note: {row['note'].splitlines()[0]} (the desk's mark, so a retry finds this booking)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolkit", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.toolkit / "desk"))
    from actdesk.testing.poppy_agent import PoppyAgent
    from actdesk.testing.shopmonkey_fake import seeded

    started = time.monotonic()
    workspace = args.workspace
    state = workspace / "state"
    state.mkdir(parents=True)
    (workspace / "desk.json").write_text(json.dumps(desk_settings(), indent=2) + "\n")
    shutil.copy(args.toolkit / "desk" / "actdesk" / "templates" / "START.sh", workspace / "START.sh")

    say("ACT demo: a test assistant books a tire rotation at a made-up tire shop.")
    say("Everything runs on this computer (127.0.0.1). No keys, no accounts, no model.")
    say()
    token = secrets.token_urlsafe(24)
    fake = seeded(token)
    agent = PoppyAgent()
    desk = None
    try:
        with fake.serve() as shop_url:
            say(f"1. Started a fake booking system for the shop at {shop_url} (a Shopmonkey-style API).")
            port = free_port()
            origin = f"http://127.0.0.1:{port}"
            log = workspace / "desk.log"
            env = dict(os.environ, TOOLKIT=str(args.toolkit), DESK_PORT=str(port), DESK_PUBLIC_URL=origin,
                       POPPY_AGENT_ID=agent.client_id, SM_TOKEN=token, SM_URL=shop_url,
                       SM_LOCK_FILE=str(state / "shopmonkey-write.lock"))
            with log.open("w") as out:
                desk = subprocess.Popen(["sh", str(workspace / "START.sh")], env=env, stdout=out,
                                        stderr=subprocess.STDOUT, start_new_session=True)
            wait_for_desk(desk, origin, log)
            say(f"2. Started the ACT desk with START.sh at {origin}/mcp.")
            say("3. Started a test assistant. It signs every request, so the desk knows which assistant is asking.")
            say()
            assistant = Assistant(origin + "/mcp", agent, origin, "demo-customer")
            assistant.start()
            reference = converse(assistant, fake)
            show_record(shop_url, token, reference)
    except urllib.error.HTTPError as error:
        raise SystemExit(f"HTTP {error.code} from {error.url}: {error.read().decode(errors='replace')[:500]}")
    finally:
        if desk is not None and desk.poll() is None:
            desk.terminate()
            try:
                desk.wait(5)
            except subprocess.TimeoutExpired:
                desk.kill()
        agent.close()
    say()
    say(f"Stopped the desk, the test assistant and the fake shop. Took {time.monotonic() - started:.1f} s.")


if __name__ == "__main__":
    main()
