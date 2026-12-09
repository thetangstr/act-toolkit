"""Copy next to desk.json and set extensions to "extensions" to enable.

The desk view is a convention. This extension runs unsandboxed as the operator's
own code and must not write. The view provides offerings, availability,
my_bookings, status, and quote. Customers approve booking actions through the
built-in confirm tool.

A registration entry can include an MCP annotations object for tools/list.
Omit the field to publish the tool without annotations.
"""


def register(desk):
    def visit_policy(customer):
        offerings = desk.offerings(customer)
        return {key: offerings[key] for key in ("rules_text", "payment_text")}

    return [{
        "name": "visit_policy",
        "description": "Show the studio's visit and payment rules.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "handler": visit_policy,
    }]


def terms_hook(terms):
    """Return optional extra fields shown to the customer and bound to the approval.

    The desk reruns this hook at confirmation. Return the same fields for the
    same terms so that the approval remains valid.
    """
    return {"arrival": "Please arrive five minutes before your visit."} if terms["kind"] != "cancel" else {}
