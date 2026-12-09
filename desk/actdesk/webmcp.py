"""The page script that registers the desk's tools through WebMCP (W3C community group draft, 2026-12-04)."""

import json


# Tools whose yes makes a real-world change: a booking write, or linking an assistant to a customer.
CONSEQUENTIAL = ("confirm", "claim_finish")

_SCRIPT = """\
// Registers this desk's tools with the page's WebMCP model context. Each call goes to the desk's /mcp.
(() => {
  const context = document.modelContext || navigator.modelContext;
  if (!context) return;
  const endpoint = new URL("/mcp", document.currentScript.src).href;
  let sequence = 0;
  const call = async (name, input, signal) => {
    const response = await fetch(endpoint, {
      method: "POST", signal, credentials: "include",
      headers: {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
      body: JSON.stringify({jsonrpc: "2.0", id: ++sequence, method: "tools/call",
                            params: {name, arguments: input || {}}}),
    });
    const reply = await response.json().catch(() => null);
    if (!reply?.result) throw new Error(reply?.error?.message || `The desk answered ${response.status}.`);
    return reply.result.structuredContent;
  };
  const tools = %s;
  context.waitForToolsUntil?.(Promise.allSettled(tools.map((tool) => context.registerTool({
    ...tool, execute: (input, options) => call(tool.name, input, options?.signal),
  }))));
})();
"""


def page_script(specs):
    """Build /webmcp.js from the desk's MCP tool list."""
    tools = [{
        "name": spec["name"], "description": spec.get("description") or spec["name"],
        "inputSchema": spec.get("inputSchema", {"type": "object"}),
        "annotations": {"readOnlyHint": bool(spec.get("annotations", {}).get("readOnlyHint")),
                        "untrustedContentHint": bool(spec.get("annotations", {}).get("untrustedContentHint")),
                        "consequentialHint": spec["name"] in CONSEQUENTIAL},
    } for spec in specs]
    return _SCRIPT % json.dumps(tools)
