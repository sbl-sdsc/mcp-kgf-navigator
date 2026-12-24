"""The server's instructions and its HTTP app (as hosted behind a proxy), without the KGF service."""

import httpx2

from mcp_kgf_navigator.server import (
    DEFAULT_INSTRUCTIONS, LOCAL_LINK_NOTE, NODE_SEARCH_FORCE_UI, build_instructions, mcp,
)

HEADERS = {"Accept": "application/json, text/event-stream", "Host": "apps.example.org"}


def test_link_note_is_only_for_local_servers(monkeypatch):
    monkeypatch.setenv("INSTRUCTIONS", "Extra guidance.")
    local, hosted = build_instructions(), build_instructions(local=False)
    assert local.startswith("Extra guidance.") and hosted.startswith("Extra guidance.")
    assert DEFAULT_INSTRUCTIONS in local and DEFAULT_INSTRUCTIONS in hosted
    assert LOCAL_LINK_NOTE in local and LOCAL_LINK_NOTE not in hosted


async def test_link_note_points_to_retry_and_does_not_blame_the_computer():
    assert "↻ (Retry)" in LOCAL_LINK_NOTE and "retry the call once" in LOCAL_LINK_NOTE
    assert "asleep or offline: don't tell them" in LOCAL_LINK_NOTE
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("node_search_force_ui", "node_list_ui", "schema_ui"):
        assert "↻ (Retry)" in tools[name].description, name


async def test_hosted_server_needs_no_session():
    """Behind a public host name, each request works by itself (no initialize, no session id),
    and the explorer's tool and page are served."""
    app = mcp.streamable_http_app(host="0.0.0.0", stateless_http=True, json_response=True)

    async def rpc(client, method, params=None):
        r = await client.post("/mcp", headers=HEADERS,
                              json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        assert r.status_code == 200, r.text
        assert "mcp-session-id" not in r.headers
        return r.json()["result"]

    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health", headers=HEADERS)).json() == {"status": "ok"}
            tools = {t["name"]: t for t in (await rpc(client, "tools/list"))["tools"]}
            assert tools["node_search_force_ui"]["_meta"]["ui"]["resourceUri"] == NODE_SEARCH_FORCE_UI
            page = (await rpc(client, "resources/read", {"uri": NODE_SEARCH_FORCE_UI}))["contents"][0]
            assert page["mimeType"].startswith("text/html") and "<html" in page["text"]


async def test_explorer_searches_all_kgs_unless_told_otherwise(ex, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)

    class Ctx:
        client_capabilities = None

    monkeypatch.setattr(server, "client_supports_apps", lambda ctx: True)

    async def opened(**args):
        return await server.node_search_force_ui(Ctx(), **args)

    assert (await opened())["label"] == "*|*"
    assert (await opened(label="*"))["label"] == "*|*"
    assert (await opened(kg="kg2"))["label"] == "kg2|*"
    assert (await opened(kg="kg1", label="Gene"))["label"] == "kg1|Gene"
    r = await opened(label="Disease")  # a class of several KGs: all of them, not the first one
    assert r["label"] == "*|Disease" and "*|Disease" in [e["key"] for e in r["labels"]]
    for bad in ({"label": "Nonsense"}, {"identifier": "MONDO:0004979"}, {"kg": "nope"}):
        try:
            await opened(**bad)
        except ToolError:
            continue
        raise AssertionError(bad)
    for args in ({"label": "*"}, {"label": "*|*"}, {"label": "*", "kg": "*"}):
        r = await server.autocomplete(Ctx(), text="asthma", **args)
        assert r["kg"] == "*" and r["suggestions"][0]["kgs"] == ["kg1", "kg2"]


async def test_the_explorer_shares_its_view(tmp_path, monkeypatch):
    """The panel stores what it shows (share_view, for the panel only); explorer_view gives it to the
    model, also in another server process (Claude Desktop runs several): through a file."""
    from mcp_kgf_navigator import server
    monkeypatch.setenv("KGF_STATE_DIR", str(tmp_path))
    tools = {t.name: t for t in await mcp.list_tools()}
    assert tools["share_view"].meta["ui"]["visibility"] == ["app"]
    assert "explorer_view" in tools and "explorer_view" in DEFAULT_INSTRUCTIONS
    assert (await server.explorer_view(None))["view"] is None
    text = "The KGF navigator shows the neighborhood of asthma.\nn1: asthma [Disease] {kg1} kg1|MONDO:0004979"
    assert (await server.share_view(None, text=text)) == {"stored": True}
    r = await server.explorer_view(None)
    assert r["view"] == text and r["seconds_ago"] == 0
    assert [p.name for p in tmp_path.iterdir()] == ["explorer-view.json"]  # no temporary file left
    import subprocess
    import sys
    other = subprocess.run([sys.executable, "-c", "from mcp_kgf_navigator.server import read_shared_view; "
                            "print(read_shared_view()[1])"], capture_output=True, text=True, check=True)
    assert other.stdout.strip() == text
