"""The explorer in a plain browser, without an MCP client: a small web server whose page hosts the
explorer (the same MCP Apps page Claude shows) and answers its MCP Apps messages, passing its tool
calls to this MCP server in-process.

    mcp-kgf-navigator --transport web --port 8765   ->  http://127.0.0.1:8765/

URL parameters are passed to node_search_force_ui: `?kg=rdkg&label=Gene&text=CFTR`, or
`?kg=rdkg&identifier=MONDO:0009061` to open a neighborhood. `?schema=rdkg` opens the Schema Explorer
(schema_ui) on that knowledge graph.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

log = logging.getLogger("mcp_kgf_navigator.web")

HOST_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KGF navigator</title>
<style>
  :root { color-scheme: light dark; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
  body { margin: 0; background: Canvas; color: CanvasText; }
  header { display: flex; align-items: baseline; gap: 12px; max-width: 1100px; margin: 0 auto; padding: 14px 16px 6px; }
  header h1 { font-size: 16px; font-weight: 600; margin: 0; }
  header span { font-size: 13px; opacity: .7; }
  main { max-width: 1100px; margin: 0 auto; padding: 0 16px 24px; }
  iframe { width: 100%; height: 640px; border: 1px solid color-mix(in srgb, CanvasText 15%, transparent); border-radius: 8px; display: block; }
  iframe.fullscreen { position: fixed; inset: 0; width: 100vw; height: 100vh !important; border: 0; border-radius: 0; z-index: 10; background: Canvas; }
</style>
</head>
<body>
<header><h1>KGF navigator</h1><span>Knowledge graphs of the OKN Knowledge Graph Fragments service</span></header>
<main><iframe id="app" src="app" title="KGF navigator"></iframe></main>
<script>
const iframe = document.getElementById("app");
const args = Object.fromEntries(new URLSearchParams(location.search));
const call = (name, a) => fetch("call", { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name, arguments: a }) }).then((r) => r.json());
const first = "schema" in args ? call("schema_ui", args.schema ? { kg: args.schema } : {}) : call("node_search_force_ui", args);
const dark = () => matchMedia("(prefers-color-scheme: dark)").matches;
let mode = "inline";
const context = () => ({ theme: dark() ? "dark" : "light", displayMode: mode,
  availableDisplayModes: ["inline", "fullscreen"], platform: "web" });
const post = (msg) => iframe.contentWindow.postMessage({ jsonrpc: "2.0", ...msg }, "*");
const notify = (method, params) => post({ method, params });
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",
  () => notify("ui/notifications/host-context-changed", context()));
addEventListener("message", async (ev) => {
  if (ev.source !== iframe.contentWindow) return;
  const msg = ev.data;
  if (!msg || msg.jsonrpc !== "2.0" || !msg.method) return;
  const reply = (result) => post({ id: msg.id, result });
  const fail = (message) => post({ id: msg.id, error: { code: -32603, message } });
  try {
    switch (msg.method) {
      case "ui/initialize":
        reply({ protocolVersion: msg.params?.protocolVersion, hostInfo: { name: "kgf-navigator-web", version: "0.1.0" },
                hostCapabilities: { serverTools: {}, openLinks: {}, logging: {} }, hostContext: context() });
        break;
      case "ui/notifications/initialized": {
        notify("ui/notifications/tool-input", { arguments: args });
        notify("ui/notifications/tool-result", await first);
        break;
      }
      case "tools/call":
        reply(await call(msg.params.name, msg.params.arguments || {}));
        break;
      case "ui/request-display-mode":
        mode = msg.params?.mode === "fullscreen" ? "fullscreen" : "inline";
        iframe.classList.toggle("fullscreen", mode === "fullscreen");
        reply({ mode });
        notify("ui/notifications/host-context-changed", context());
        break;
      case "ui/notifications/size-changed":
        if (mode === "inline" && msg.params?.height) iframe.style.height = Math.max(420, Math.ceil(msg.params.height)) + "px";
        break;
      case "ui/open-link":
        window.open(msg.params?.url, "_blank", "noopener");
        reply({});
        break;
      default:
        if (msg.id !== undefined) reply({});
    }
  } catch (err) {
    if (msg.id !== undefined) fail(String(err?.message || err));
  }
});
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && mode === "fullscreen") {
    mode = "inline"; iframe.classList.remove("fullscreen");
    notify("ui/notifications/host-context-changed", context());
  }
});
</script>
</body>
</html>
"""


def create_app(server: Any, page: str) -> Starlette:
    """A Starlette app hosting `page` (the explorer) and running its tool calls on MCP `server`."""
    from mcp.client import Client

    state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with Client(server) as client:
            state["client"] = client
            yield

    async def host(_request: Request) -> Response:
        return HTMLResponse(HOST_PAGE)

    async def app_page(_request: Request) -> Response:
        return HTMLResponse(page)

    async def call(request: Request) -> Response:
        body = await request.json()
        name, arguments = body.get("name"), body.get("arguments") or {}
        if not isinstance(name, str):
            return JSONResponse({"isError": True, "content": [{"type": "text", "text": "name is required"}]})
        result = await state["client"].call_tool(name, arguments)
        data = result.model_dump(by_alias=True, exclude_none=True, mode="json")
        return Response(json.dumps(data), media_type="application/json")

    return Starlette(routes=[Route("/", host), Route("/app", app_page), Route("/call", call, methods=["POST"])],
                     lifespan=lifespan)


def run(server: Any, page: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    import uvicorn

    log.info("KGF navigator at http://%s:%d/", host, port)
    uvicorn.run(create_app(server, page), host=host, port=port, log_level="warning")
