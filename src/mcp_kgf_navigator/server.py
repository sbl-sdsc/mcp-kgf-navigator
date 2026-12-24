"""MCP server for the OKN Knowledge Graph Fragments (KGF) service: read-only access to its
knowledge graphs (triple patterns, search, schema) and an interactive graph explorer (MCP Apps)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp.server.apps import EXTENSION_ID as APPS_EXTENSION_ID
from mcp.server.apps import Apps, client_supports_apps
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mcp_kgf_navigator import paths, ranking
from mcp_kgf_navigator.config import Settings, load_env_file
from mcp_kgf_navigator.crosswalks import crosswalks, crosswalks_text
from mcp_kgf_navigator.explorer import (
    ANY, ANY_LABEL, MAX_PER_TYPE, MERGED, NODE_LIST_MAX, NODE_LIST_MAX_EDGES, Explorer, ExplorerError,
)
from mcp_kgf_navigator.kgf import KGFError
from mcp_kgf_navigator.schema_graph import class_schema, relationship_schema, schema_graph, schema_text
from mcp_kgf_navigator.terms import RDF_TYPE, bracket, curie, expand, is_node, literal, literal_value, term_key
from mcp_kgf_navigator.ui import node_search_html

log = logging.getLogger("mcp_kgf_navigator")

AUTOCOMPLETE_MIN_CHARS = 3
AUTOCOMPLETE_MAX_LIMIT = 100
NODE_PROPERTIES_MAX = 100
TRIPLES_MAX_LIMIT = 1000


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[Explorer]:
    ex = Explorer(Settings.from_env())
    try:
        yield ex
    finally:
        await ex.close()


DEFAULT_INSTRUCTIONS = (
    "Read-only access to the knowledge graphs (KGs) of the OKN Knowledge Graph Fragments (KGF) service "
    "(https://apps.okn.us/kgf): each KGF dataset is one RDF knowledge graph. Call list_kgs to see them, get_schema "
    "for a KG's classes, predicates and which classes they link, and triple_pattern to read triples (the KGF "
    "service answers single triple patterns, not SPARQL). Use search_kgs to find entities by name across KGs, "
    "find_iri to see which KGs have an IRI, autocomplete to find nodes of one class, node_neighborhood for a node "
    "and its first neighbors as a graph, and steiner_tree to connect 2-10 nodes by their shortest paths. "
    "In results a node's id is `kg|iri`; pass ids back as they are. A node's label is its rdf:type (class) in its KG; "
    "literal values are its properties. The same IRI in several KGs is the same thing: such nodes are joined by "
    "SAME_AS links (node_neighborhood shows them, steiner_tree crosses them). "
    "To show the interactive explorer, use node_search_force_ui; to explore a given set of nodes with the "
    "relationships among them, use node_list_ui; to show a KG's schema (its classes and how they are connected), use "
    "schema_ui. When the user asks about what the explorer shows (\"this graph\", "
    "\"these nodes\", \"the network\"), call explorer_view to read it; do not say that you cannot see the explorer."
)


# Only for stdio. Online chats reach a local server over Claude Desktop's link to the cloud, which
# sometimes loses a chat's tools right after they load, often in the first chat after Desktop starts
# or while an extension is installed (that restarts every local server). Claude then tends to blame
# the computer or the server. A retry in the same reply rarely helps; ↻ (Retry) does. The server
# cannot keep the link open; a hosted server (http) does not use it.
LOCAL_LINK_NOTE = (
    "If this server's tools disappear from the chat right after they load, or calling one fails because the tool is "
    "unknown or unavailable (rather than the tool returning an error), load the tools again (with tool search, if you "
    "have it) and retry the call once; all tools are read-only, so retrying is safe. If it fails again, tell the user "
    "in one sentence that the chat lost its link to the tools on their computer and that clicking ↻ (Retry) on your "
    "reply brings them back. That is not a problem with the knowledge graphs or the server, and the computer is not "
    "asleep or offline: don't tell them to check those or to restart the app. An error returned by a tool is "
    "different: report it."
)


def build_instructions(local: bool = True) -> str:
    """The server instructions; `local` (stdio) adds what to do when Claude Desktop's link drops."""
    parts = [Settings.from_env().instructions, DEFAULT_INSTRUCTIONS, LOCAL_LINK_NOTE if local else None]
    return "\n\n".join(p for p in parts if p)


READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)

# --------------------------------------------------------------------------- MCP Apps UI
# The page's address carries a hash of its contents, so hosts that keep pages fetch a new one.
NODE_SEARCH_HTML = node_search_html()
NODE_SEARCH_FORCE_UI = (f"ui://kgf-navigator/node-search-force-"
                        f"{hashlib.sha256(NODE_SEARCH_HTML.encode()).hexdigest()[:12]}.html")
apps = Apps()
apps.add_html_resource(
    NODE_SEARCH_FORCE_UI,
    NODE_SEARCH_HTML,
    name="node-search-force",
    title="KGF navigator (force layout)",
    description="Interactive search over the KGF knowledge graphs, with a force-directed neighborhood graph",
    prefers_border=True,
)

# Claude Desktop often does not show the panel the first time; retrying the prompt shows it.
REFRESH_NOTE = (
    "Start your reply with this line for the user: \"If the explorer doesn't appear, "
    "click ↻ (Retry) below this message to reload it.\""
)
DISPLAY_NOTE = (
    "Some clients run this tool without displaying the panel. If the user still does not see it "
    "after retrying, offer node_neighborhood or autocomplete results instead."
)
SCHEMA_DISPLAY_NOTE = (
    "Some clients run this tool without displaying the panel. If the user still does not see it "
    "after retrying, offer get_schema results instead."
)


def _ex(ctx: Context) -> Explorer:
    return ctx.request_context.lifespan_context


def _err(e: Exception) -> ToolError:
    return ToolError(str(e))


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    meta={"ui/resourceUri": NODE_SEARCH_FORCE_UI},
    name="node_search_force_ui",
    title="KGF navigator (force layout)",
    annotations=READ_ONLY,
)
async def node_search_force_ui(
    ctx: Context,
    kg: str | None = None,
    label: str | None = None,
    text: str | None = None,
    identifier: str | None = None,
    filter: str | None = None,
) -> dict[str, Any]:
    """The interactive explorer: show a search box in the chat (it searches all knowledge graphs,
    unless the user picks one, and then one of its classes, from the menus; type at least 3
    characters, and matching nodes appear as you type; uses `autocomplete`), then a clicked node's neighborhood graph (uses
    `node_neighborhood`) in a force-directed layout: linked nodes pull together and all nodes push
    apart, so clusters stand out; nodes can be dragged, clicking a node expands it, and several
    picked nodes can be connected by their shortest paths. Use this whenever the user wants to
    browse, look up or explore nodes interactively. `kg` and `label` (a class, e.g. `Gene`)
    preselect the menus: leave `kg` out to search all knowledge graphs (with `label`: those that
    have the class), and give it only when the user asks for a specific one; `text` prefills the search box; `kg` plus `identifier` (an IRI or CURIE)
    opens that node's neighborhood directly; `filter` (see `node_neighborhood`) prefills and
    applies the graph's filter. If this tool disappears from the chat right after loading, or a call
    to it fails as unknown or unavailable, load it again and retry once. If that fails too, tell the
    user the chat lost its link to the tools on their computer and to click ↻ (Retry) on your reply."""
    caps = ctx.client_capabilities
    log.info("node_search_force_ui: client supports MCP Apps=%s, ui extension=%s", client_supports_apps(ctx),
             (caps.extensions or {}).get(APPS_EXTENSION_ID) if caps else None)
    ex = _ex(ctx)
    try:
        labels = await ex.menu_labels()
        kg, label = ex.split_label(kg, label)
        if label in (None, "", ANY, ANY_LABEL):  # "any class": the menu's entry kg|*
            label = ANY
        if kg in (None, "", ANY):  # all KGs: the menu's entry *|*
            kg = None
            if identifier is not None:
                raise ExplorerError("identifier requires kg")
            if labels[0]["kg"] != ANY:  # there is only one
                kg = labels[0]["kg"]
        if kg:
            await ex.check_kg(kg)
        elif label != ANY:
            await ex.kgs_with_class(label)
            labels.insert(1, {"label": label, "key": f"{ANY}|{label}", "kg": ANY, "count": None})
        if kg and label != ANY and not any(e["kg"] == kg and e["label"] == label for e in labels):
            info = await ex.info(kg)
            if label not in info.class_iri:
                raise ExplorerError(f"Unknown class {label!r} in KG {kg}")
            labels.append({"label": label, "key": f"{kg}|{label}", "kg": kg,
                           "count": info.classes.get(info.class_iri[label])})
        result: dict[str, Any] = {
            "message": "Interactive node search is displayed to the user.",
            "labels": labels,
            "label": f"{kg or ANY}|{label}",
            "text": text or "",
        }
        if kg:
            result["kg"] = kg
        if filter is not None and filter.strip():
            await ex.compile_filter(filter, [kg] if kg else [])
            result["filter"] = filter.strip()
        if identifier is not None:
            iri = await ex.resolve(kg, identifier)
            node = (await ex.nodes(kg, [iri]))[iri]
            result["identifier"] = iri
            result["label"] = f"{kg}|{node['label']}"
            result["message"] = f"Interactive neighborhood graph of {node['name']} ({iri}) in KG {kg} is displayed to the user."
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    result["message"] = f"{REFRESH_NOTE}\n{result['message']} {DISPLAY_NOTE}"
    return result


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    meta={"ui/resourceUri": NODE_SEARCH_FORCE_UI},
    name="node_list_ui",
    title="KGF node list explorer",
    annotations=READ_ONLY,
)
async def node_list_ui(
    ctx: Context,
    nodes: list[dict[str, Any]] | None = None,
    node_ids: list[str] | None = None,
    filter: str | None = None,
    title: str | None = None,
    kg: str | None = None,
    include_same_as: bool = False,
) -> CallToolResult:
    """Show a given set of nodes in the interactive explorer (force layout), with all
    relationships among them: e.g. the genes and diseases of an earlier answer or a table. The
    user can filter it, hide classes via the legend, hover nodes and relationships, and click a
    node to open its neighborhood (Back returns to the list).

    Give the nodes as `nodes` ([{kg, identifier}] with an IRI or CURIE, or {kg, label, name} to
    find one by its exact name, e.g. {"kg": "rdkg", "label": "Gene", "name": "CFTR"}) and/or as
    `node_ids` (`kg|iri` ids from earlier results); `kg` is the default for entries without one.
    Include the connecting nodes the user cares about, since only relationships among the listed
    nodes are shown. At most 1000 nodes. `filter` prefills and applies the filter (see
    `node_list`); `title` names the list in the panel; `include_same_as` adds the listed IRIs as
    they appear in the other KGs (for up to 50 nodes), joined by SAME_AS links.
    If this tool disappears from the chat right after loading, or a call to it fails as unknown
    or unavailable, load it again and retry once. If that fails too, tell the user the chat lost
    its link to the tools on their computer and to click ↻ (Retry) on your reply."""
    ex = _ex(ctx)
    try:
        data = await ex.node_list(node_ids, nodes, kg, filter, include_same_as)
        labels = await ex.menu_labels()
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    by_label = ", ".join(f"{n} {lbl}" for lbl, n in data["listed_by_label"].items())
    lines = [f"Interactive graph of {data['listed']} listed nodes ({by_label}) and the {data['listed_edges']} "
             "relationships among them is displayed to the user."]
    if data.get("filter"):
        lines.append(f"With the filter, {len(data['nodes'])} nodes and {len(data['edges'])} relationships are shown.")
    if data["truncated"]:
        lines.append(f"Not all relationships were read (at most {NODE_LIST_MAX_EDGES} are shown).")
    if data.get("same_as_edges"):
        lines.append(f"{data['same_as_edges']} SAME_AS links join the same IRI in different KGs.")
    if data["missing"]:
        shown = "; ".join(str(m) for m in data["missing"][:10])
        lines.append(f"{len(data['missing'])} entries matched no node: {shown}{' …' if len(data['missing']) > 10 else ''}.")
    if data.get("ambiguous"):
        lines.append(f"{len(data['ambiguous'])} entries matched several nodes (all are shown), e.g. {data['ambiguous'][0]}.")
    message = f"{REFRESH_NOTE}\n{' '.join(lines)} {DISPLAY_NOTE}"
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        structured_content={"message": message, "labels": labels, "list": True, "title": title or "", **data},
    )


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    meta={"ui/resourceUri": NODE_SEARCH_FORCE_UI},
    name="schema_ui",
    title="KGF Schema Explorer",
    annotations=READ_ONLY,
)
async def schema_ui(ctx: Context, kg: str | None = None) -> CallToolResult:
    """The Schema Explorer: show the schema of one knowledge graph: its classes (sized by their
    number of entities) and the relationship types between them (with how many triples join each
    pair of classes), as a graph, as a matrix (heatmap) and as a table; hovering a class or an
    arrow shows its properties with their types, and clicking a class searches its nodes. Its
    Crosswalks tab shows which classes are the same things as classes of other KGs (by shared
    identifiers, the KGs' exactMatch/sameAs links, Wikidata, or babel). Use this
    when the user wants to see, visualize or get an overview of a KG's structure or schema, which
    classes connect to which, or how many connections there are between them; to only read the
    schema yourself, use get_schema. `kg` is the KG's id (see list_kgs); without it, the user
    picks one in the panel. Counts are exact, except those marked ≈ (relationships that the KG
    states only by RDF statements, estimated from a sample).
    If this tool disappears from the chat right after loading, or a call to it fails as unknown
    or unavailable, load it again and retry once. If that fails too, tell the user the chat lost
    its link to the tools on their computer and to click ↻ (Retry) on your reply."""
    ex = _ex(ctx)
    try:
        if not kg and len(kgs := await ex.kgs()) == 1:
            kg = kgs[0]
        schema = await schema_graph(ex, kg) if kg else None
        labels = await ex.menu_labels()
        joined = crosswalks_text(await crosswalks(ex, kg)) if kg else ""
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    shown = (f"The Schema Explorer is displayed to the user. {schema_text(schema)}{joined}" if schema else
             "The Schema Explorer is displayed to the user, who can pick a knowledge graph in it to see its schema.")
    message = f"{REFRESH_NOTE}\n{shown} {SCHEMA_DISPLAY_NOTE}"
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        structured_content={"message": message, "labels": labels, "schema": schema or {"kg": None},
                            **({"label": f"{kg}|{ANY}"} if kg else {})},
    )


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_node_properties",
    title="All properties of a node, for the explorer's tooltip",
    annotations=READ_ONLY,
)
async def explorer_node_properties(ctx: Context, node_id: str) -> dict[str, Any]:
    """Only the explorer calls this (it is hidden from the model): every literal property of one
    node (`kg|iri`, or a merged `*|key`), with values whole. In the chat, use node_properties."""
    try:
        nodes = await _ex(ctx).node_properties([node_id], full=True)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    if not nodes:
        raise ToolError(f"No such node: {node_id}")
    return {"id": node_id, "properties": nodes[0]["properties"]}


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_example",
    title="An example to search for, for the explorer",
    annotations=READ_ONLY,
)
async def explorer_example(ctx: Context, label: str, kg: str | None = None) -> dict[str, Any]:
    """Only the explorer calls this (it is hidden from the model): one node of class `label`
    (`kg|label`, or with `kg`) that it offers under the search box as an example (`example`:
    like a suggestion of autocomplete; null when no node makes a good one)."""
    ex = _ex(ctx)
    try:
        kg, label = ex.split_label(kg, label)
        if not kg or kg.startswith(ANY) or label in (None, "", ANY):
            raise ToolError("Give one KG and one class")
        return {"example": await ex.example(await ex.check_kg(kg), label)}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_set_count",
    title="How many nodes a set has, for the explorer",
    annotations=READ_ONLY,
)
async def explorer_set_count(ctx: Context, label: str, text: str | None = None, kg: str | None = None) -> dict[str, Any]:
    """Only the explorer calls this (it is hidden from the model): how many nodes of class
    `label` (`kg|label`, or with `kg`) have a name containing `text` (all of them without), for
    a set picked to connect to (nearest_members)."""
    ex = _ex(ctx)
    try:
        kg, label = ex.split_label(kg, label)
        if not kg or kg.startswith(ANY) or label in (None, "", ANY):
            raise ToolError("Give one KG and one class")
        count, _ = await ranking.members_of(ex, await ex.check_kg(kg), label, (text or "").strip())
        return {"count": count, "kg": kg}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_property_values",
    title="Values of a property, for the explorer's filter",
    annotations=READ_ONLY,
)
async def explorer_property_values(ctx: Context, scope: str, owner: str, name: str, kg: str) -> dict[str, Any]:
    """Only the explorer calls this (it is hidden from the model): what values property `name` of
    KG `kg` has on nodes of class `owner` (`scope` "node") or on relationships of type `owner`
    ("edge"), to help write a filter condition: a menu of an enumeration's values (`few`), a
    number's range (`number`), or text values to suggest (`values`). See Explorer.property_values."""
    ex = _ex(ctx)
    try:
        return await ex.property_values(await ex.check_kg(kg), scope, owner, name)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_neighbor_counts",
    title="How many neighbors of each class a node has, for the explorer",
    annotations=READ_ONLY,
)
async def explorer_neighbor_counts(ctx: Context, node_id: str, filter: str | None = None) -> dict[str, Any]:
    """Only the explorer calls this (it is hidden from the model): how many distinct neighbors of
    the node `node_id` (`kg|iri`) there are of each class (`labels`), those `filter` keeps, for the
    legend and the "+N more" chip when not all are drawn. No `labels` when the node has too many
    relationships to read (`too_many`) or the filter tests other properties than names and
    identifiers (`filter_on_properties`). Not for merged nodes."""
    ex = _ex(ctx)
    try:
        if str(node_id).startswith("*|"):
            raise ToolError("Merged nodes are not counted")
        kg, iri = ex.locate(node_id)
        return {"node_id": node_id, **await ex.neighbor_label_counts(await ex.check_kg(kg), iri, filter)}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_schema",
    title="A KG's schema, for the Schema Explorer",
    annotations=READ_ONLY,
)
async def explorer_schema(ctx: Context, kg: str) -> dict[str, Any]:
    """Only for the explorer panel: the schema graph of a KG. In the chat, use schema_ui."""
    try:
        return await schema_graph(_ex(ctx), kg)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_schema_properties",
    title="The schema's properties, for the Schema Explorer",
    annotations=READ_ONLY,
)
async def explorer_schema_properties(ctx: Context, kg: str, label: str | None = None) -> dict[str, Any]:
    """Only for the explorer panel: the literal properties of a class of a KG with their value
    types (`properties`), or without `label` those of its relationship types (`types`). In the
    chat, use get_schema."""
    ex = _ex(ctx)
    try:
        if label is None:
            return {"kg": kg, "types": await relationship_schema(ex, kg)}
        return {"kg": kg, "label": label, "properties": await class_schema(ex, kg, label)}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="explorer_crosswalks",
    title="The crosswalks between the KGs, for the Schema Explorer",
    annotations=READ_ONLY,
)
async def explorer_crosswalks(ctx: Context, kg: str | None = None) -> dict[str, Any]:
    """Only for the explorer panel: which classes of `kg` are the same things as which classes of
    the other KGs, by what, and about how many nodes that links; without `kg`, how many for each
    pair of KGs. In the chat, the user can open it with schema_ui."""
    try:
        return await crosswalks(_ex(ctx), kg)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


SHARED_VIEW_MAX_CHARS = 200_000


def shared_view_path() -> Path:
    """Where share_view keeps the panel's view: a file, not memory, since Claude Desktop runs a local
    server more than once (the panel's tool calls and the chat's can reach different processes).
    `KGF_STATE_DIR` overrides the folder (default: the user's cache folder)."""
    if d := os.environ.get("KGF_STATE_DIR"):
        base = Path(d).expanduser()
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches" / "mcp-kgf-navigator"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mcp-kgf-navigator"
    return base / "explorer-view.json"


def write_shared_view(text: str) -> None:
    path = shared_view_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".view-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"time": time.time(), "text": text[:SHARED_VIEW_MAX_CHARS]}, f)
        os.replace(tmp, path)  # whole, for a reader in another process
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_shared_view() -> tuple[float, str] | None:
    try:
        data = json.loads(shared_view_path().read_text(encoding="utf-8"))
        return float(data["time"]), str(data["text"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


@apps.tool(
    resource_uri=NODE_SEARCH_FORCE_UI,
    visibility=["app"],
    name="share_view",
    title="Share the explorer's view",
    annotations=READ_ONLY,
)
async def share_view(ctx: Context, text: str) -> dict[str, Any]:
    """Only for the explorer panel, which calls it whenever its graph changes: stores a description
    of what it shows, for explorer_view. Do not call it yourself."""
    try:
        write_shared_view(text)
    except OSError as e:
        raise ToolError(f"Could not store the view: {e}") from e
    return {"stored": True}


async def log_requests(ctx: Any, call_next: Any) -> Any:
    """Log every inbound MCP message (method, plus tool name / resource URI) to stderr."""
    params = ctx.params if isinstance(ctx.params, dict) else {}
    detail = params.get("name") or params.get("uri") or ""
    try:
        result = await call_next(ctx)
    except Exception as e:
        log.warning("<- %s %s failed: %s", ctx.method, detail, e)
        raise
    log.info("<- %s %s", ctx.method, detail)
    return result


mcp = MCPServer(
    "kgf-navigator",
    instructions=build_instructions(),
    lifespan=lifespan,
    extensions=[apps],
    middleware=[log_requests],
)


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> Response:
    """For the health checks of a hosted server (`--transport http`); does not call KGF."""
    return JSONResponse({"status": "ok"})


@mcp.tool(annotations=READ_ONLY)
async def explorer_view(ctx: Context) -> dict[str, Any]:
    """What the interactive explorer panel (node_search_force_ui, node_list_ui, schema_ui) shows
    the user right now: the kind of graph (a node's neighborhood, the graph connecting the nodes
    the user picked, or a node list), its merge mode and filter, and every drawn node (name, class,
    knowledge graphs and node id) and relationship; or, in the Schema Explorer, the knowledge
    graph's classes and connections. The panel updates it whenever its graph changes. Call it
    when the user asks about the graph or network they see ("these genes", "this graph", "why are
    these connected"); pass its node ids to node_properties or node_neighborhood for more."""
    shared = read_shared_view()
    if shared is None:
        return {"view": None, "message": "The explorer has not shared a graph: it is not open, or no graph has been "
                "shown yet. Ask the user to open a node's graph in the explorer, or show it with node_search_force_ui."}
    at, text = shared
    return {"view": text, "updated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)),
            "seconds_ago": round(time.time() - at)}


# --------------------------------------------------------------------------- KGs and schema


@mcp.tool(annotations=READ_ONLY)
async def list_kgs(ctx: Context) -> dict[str, Any]:
    """The knowledge graphs (KGF datasets) this server uses: id, title, description, number of
    triples and current version. Pass a KG's `id` as `kg` to the other tools."""
    ex = _ex(ctx)
    try:
        datasets = await ex.kgf.datasets()
        kgs = await ex.kgs()
    except KGFError as e:
        raise _err(e) from e
    return {"service": ex.settings.url, "kgs": [
        {"id": k, "title": datasets[k].get("title"), "description": datasets[k].get("description"),
         "triples": datasets[k].get("triples"), "version": datasets[k].get("current")} for k in kgs]}


@mcp.tool(annotations=READ_ONLY)
async def get_schema(ctx: Context, kg: str, class_name: str | None = None, limit: int = 60) -> dict[str, Any]:
    """The schema of one knowledge graph: its classes (with entity counts), predicates (with
    triple counts, as `type` names used in graph results) and the most frequent class-predicate-
    class links (`relations`), plus the service's summary text. With `class_name` (a class label
    such as `Gene`, a CURIE or an IRI), that class's predicates and links only. `limit` caps each
    list (default 60, largest first)."""
    ex = _ex(ctx)
    try:
        kg = await ex.check_kg(kg)
        info = await ex.info(kg)
        if class_name:
            iri = info.class_iri.get(class_name) or next(iter(expand(class_name)), None)
            if not iri:
                raise ExplorerError(f"Unknown class {class_name!r} in KG {kg}")
            props = await ex.class_properties(kg, iri)
            rels = await ex.kgf.schema(kg, projection="class-relations", limit=min(limit, 1000),
                                       **{"class": bracket(iri)})
            preds = sorted(props.items(), key=lambda kv: -kv[1])[:limit]
            kinds = await asyncio.gather(*(ex.pred_kind(kg, p) for p, _ in preds))
            return {"kg": kg, "class": ex.class_label(info, iri), "iri": iri,
                    "entities": info.classes.get(iri), "predicates": [
                        {"type": ex.type_name(info, p), "iri": p, "triples": n, "object": k}
                        for (p, n), k in zip(preds, kinds)],
                    "relations": _relations(ex, info, rels)}
        relations = await ex.kgf.schema(kg, projection="class-relations", limit=min(limit, 1000))
        summary = await ex.kgf.summary(kg)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    classes = sorted(info.classes.items(), key=lambda kv: -kv[1])[:limit]
    preds = sorted(info.predicates.items(), key=lambda kv: -kv[1])[:limit]
    return {
        "kg": kg, "title": info.title, "triples": info.triples,
        "classes": [{"label": info.class_key[c], "iri": c, "entities": n} for c, n in classes],
        "class_count": len(info.classes),
        "predicates": [{"type": ex.type_name(info, p), "iri": p, "triples": n} for p, n in preds],
        "predicate_count": len(info.predicates),
        "relations": _relations(ex, info, relations),
        "summary": summary,
    }


def _relations(ex: Explorer, info: Any, data: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"subject": ex.class_label(info, r["subject_class"]["value"]),
             "type": ex.type_name(info, r["predicate"]["value"]),
             "object": ex.class_label(info, r["object_class"]["value"]), "triples": r.get("triples")}
            for r in data.get("items", []) if r.get("subject_class") and r.get("object_class")]


async def _term(ex: Explorer, kg: str, info: Any, text: str | None, kind: str) -> str | None:
    """A tool's s/p/o argument in KGF syntax: IRIs and CURIEs bracketed (a CURIE as the KG uses
    it), `"text"` as a literal."""
    if text is None or not str(text).strip():
        return None
    t = str(text).strip()
    if t.startswith('"') or t.startswith("_:"):
        return t
    if t.startswith("<") and t.endswith(">"):
        return t
    if t == "a" and kind == "p":
        return bracket(RDF_TYPE)
    if kind == "p":
        if iri := ex.predicate_iri(info, t):
            return bracket(iri)
    candidates = expand(t)
    if len(candidates) > 1:
        try:
            return bracket(await ex.resolve(kg, t))
        except ExplorerError:
            return bracket(candidates[0])
    if candidates:
        return bracket(candidates[0])
    if kind == "o":
        return literal(t)
    raise ExplorerError(f"{text!r} is not an IRI or CURIE")


def _show(t: dict[str, Any] | None, names: dict[str, Any]) -> Any:
    if t is None:
        return None
    if is_node(t):
        key = term_key(t)
        out: dict[str, Any] = {"iri": key}
        if c := curie(key):
            out["curie"] = c
        if names.get(key):
            out["label"] = names[key]
        return out
    return literal_value(t)


@mcp.tool(annotations=READ_ONLY)
async def triple_pattern(ctx: Context, kg: str, s: str | None = None, p: str | None = None, o: str | None = None,
                         limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
    """Read the triples of one knowledge graph that match a triple pattern (the KGF service's
    query primitive; there is no SPARQL). Give any of `s`, `p`, `o` as an IRI (bare or in <>),
    a CURIE (`MONDO:0009061`, `biolink:has_phenotype`, `rdf:type` or `a`), a blank node `_:id`,
    or for `o` a literal in double quotes (`"CFTR"`); leave a position out to match anything.
    Returns the matching triples (only the unbound positions; IRIs with their CURIE and label),
    the total `cardinality`, and `next` (pass it back as `cursor` for the next page). `limit` is
    1-1000. For a node's whole description use node_properties or node_neighborhood."""
    if not 1 <= limit <= TRIPLES_MAX_LIMIT:
        raise ToolError(f"limit must be between 1 and {TRIPLES_MAX_LIMIT}")
    ex = _ex(ctx)
    try:
        kg = await ex.check_kg(kg)
        info = await ex.info(kg)
        st, pt, ot = (await _term(ex, kg, info, s, "s"), await _term(ex, kg, info, p, "p"),
                      await _term(ex, kg, info, o, "o"))
        page = await ex.kgf.fragment(kg, st, pt, ot, limit=limit, cursor=cursor, labels=True)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    names = page.get("labels") or {}
    return {
        "kg": kg, "pattern": page.get("pattern"),
        "cardinality": (page.get("cardinality") or {}).get("value"),
        "rows": [{k: _show(v, names) for k, v in r.items()} for r in page.get("rows", [])],
        "next": page.get("next"),
    }


@mcp.tool(annotations=READ_ONLY)
async def search_kgs(ctx: Context, text: str, kgs: list[str] | None = None, limit: int = 5) -> dict[str, Any]:
    """Find entities by name in all knowledge graphs at once (or in `kgs`): the KGF full-text
    search over labels, per KG, best first. Each hit has its node `id` (for node_neighborhood,
    node_list_ui, steiner_tree), IRI, CURIE, name and class. `limit` (1-50) is per KG."""
    if not 1 <= limit <= 50:
        raise ToolError("limit must be between 1 and 50")
    ex = _ex(ctx)
    try:
        for k in kgs or []:
            await ex.check_kg(k)
        results = await ex.search_all(text, kgs, limit)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    return {"text": text, "kgs": [r for r in results if r.get("hits") or r.get("error")]}


@mcp.tool(annotations=READ_ONLY)
async def find_iri(ctx: Context, identifier: str) -> dict[str, Any]:
    """Which knowledge graphs have an entity: `identifier` is an IRI or a CURIE (each expansion of
    a CURIE is tried). Returns, per IRI found, the KGs that use it (as subject or object) with its
    node id there. The same IRI in several KGs is joined by SAME_AS links in the explorer."""
    ex = _ex(ctx)
    candidates = expand(identifier)
    if not candidates:
        raise ToolError(f"{identifier!r} is not an IRI or CURIE")
    try:
        kgs = await ex.kgs()
        found = {iri: await ex.kgs_with(iri, kgs, budget=20.0) for iri in candidates}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e
    return {"identifier": identifier, "found": [
        {"iri": iri, "kgs": [{"kg": k, "id": ex.node_id(k, iri)} for k in ks]} for iri, ks in found.items() if ks]}


# --------------------------------------------------------------------------- nodes


@mcp.tool(annotations=READ_ONLY)
async def autocomplete(ctx: Context, label: str, text: str, kg: str | None = None, limit: int = 10,
                       equivalents: bool = False, merge_kgs: bool = False) -> dict[str, Any]:
    """Suggest nodes of one class of one knowledge graph, or of all of them, whose name matches
    the typed text (the KGF label search, ranked exact, prefix, contains). `label` is a class
    label (`Gene`), written `kg|label` or with `kg`; `*` (or `kg|*`) searches every class.
    Without `kg` (or with `*`, as in `*|*`), all knowledge graphs are searched; with `*` and a
    group's name (`*Biomedical`, `*Chemicals and toxicology`, `*Environment and geography`,
    `*Social` or `*Other`), that group's. In both, a node found in
    several is one suggestion, with its merged `id` (`*|iri`), its `kg` (one of them) and all the
    `kgs` it was found in; `skipped` names the ones that did not answer in time. An IRI or CURIE as `text`
    finds that node. With empty `text`, a class with fewer than 100 nodes is listed in full.
    `text` needs at least 3 characters; `limit` is 1-100. Each suggestion has `identifier` (the
    IRI), `name`, `label` (its class) and the match. When several nodes have exactly the same
    name (a gene symbol in many species), each says which other KGs have it (`also_in`); those
    used by other KGs come first. Each suggestion has its `species` where it can be told (from an
    Ensembl id, a taxon property such as biolink:in_taxon, or the equivalence KG). In a search of
    several KGs, matches that the equivalence KG (babel) says are one (NCBIGene:348 =
    ENSG00000130203), or that the KGs link by skos:exactMatch, owl:sameAs or owl:equivalentClass
    (prokn's Rhabdomyolysis_HP:0003201 = HP:0003201), list each other as `same_as`. With
    `merge_kgs` the linked ones are one suggestion with the others as its `equivalents` (open
    it with merge_kgs: they are one node then); with `equivalents` babel's are too (open it
    with merge_equivalents), each suggestion lists the KG nodes it stands for as its `members`, and
    matches that only babel has are left out unless nothing else matches as well: the clearest
    list in a search of several KGs."""
    q = text.strip()
    if q and len(q) < AUTOCOMPLETE_MIN_CHARS:
        raise ToolError(f"text must contain at least {AUTOCOMPLETE_MIN_CHARS} characters")
    if not 1 <= limit <= AUTOCOMPLETE_MAX_LIMIT:
        raise ToolError(f"limit must be between 1 and {AUTOCOMPLETE_MAX_LIMIT}")
    ex = _ex(ctx)
    try:
        kg, label = ex.split_label(kg, label)
        if not kg or kg.startswith(ANY):
            return await ex.autocomplete_all(label, text, limit, kg or ANY, equivalents=equivalents, merge_kgs=merge_kgs)
        kg = await ex.check_kg(kg)
        return await ex.autocomplete(kg, label, text, limit)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def node_neighborhood(
    ctx: Context,
    kg: str | None = None,
    identifier: str | None = None,
    label: str | None = None,
    node_id: str | None = None,
    limit_per_type: int = 25,
    filter: str | None = None,
    merge_kgs: bool = False,
    merge_equivalents: bool = False,
    rank_by: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One node and its first neighbors as a graph. Give the node as `kg` + `identifier` (an IRI
    or CURIE; `label`, a class, may name the KG as `kg|label`) or as `node_id` (`kg|iri`, the `id`
    of a node in an earlier result). Returns `center` (with its literal `properties`), `nodes`
    (center first), `edges` (one per triple; in KGs that use RDF reification, a statement about
    a triple is not a node: its literals are that edge's `properties`, e.g. p-values or sources,
    and a triple stated only that way is an edge too), and per predicate and direction the true `total`
    and how many are `shown` (at most `limit_per_type`, 1-200), `label_colors` and
    `label_properties` (filterable properties of the neighbors' classes), and `filter_labels`
    (the classes of the neighbors read, before any filter). The same identifier in the
    other KGs, in any of its IRI forms, is added with SAME_AS links (`same_as: true`).

    `filter` keeps only relationships (and their neighbors) matching an expression such as
    `label = Disease`, `not type = biolink:subclass_of`, `name contains kinase`,
    `node.value > 40` or `year >= 2020 and source = PLACES` (properties are the neighbor's
    literal values, named by predicate local name or CURIE; text comparisons ignore case), or on
    the relationship's own properties: `edge.log2fc > 1 and edge.adj_p_value < 0.05` (a name
    without `edge.`/`node.` is the neighbor's, else the relationship's). It is applied to all of
    the node's relationships, up to 50,000 (the smallest types first, each at least its first
    1000), before `limit_per_type`; `filter_checked` of `filter_of` says how many it was applied to.

    When a relationship type has more neighbors than are shown and its relationships have a score,
    p-value, effect size or evidence count, the best come first; its entry in `relationships` then
    has `ranked_by` (the property), `rank_order` (`highest`, `lowest`, or `largest`: in absolute
    value, first) and `rank_options` (the properties that `rank_by`, {relationship type: property},
    can choose instead). Without `ranked_by`, the ones shown are an arbitrary pick.

    `merge_kgs` (or a merged `node_id`, `*|iri`): the node in every KG that has its identifier,
    as one graph. Nodes are merged by identifier (id `*|iri`, with the `kgs` that have them; the
    IRI forms of one identifier, e.g. identifiers.org/ncbigene/1080 and ncbi.nlm.nih.gov/gene/1080,
    count as one; so do identifiers the KGs link by skos:exactMatch, owl:sameAs or
    owl:equivalentClass, up to three links, unless babel puts them in different cliques),
    relationships say which `kgs` state them, and there are no SAME_AS links.
    `merge_equivalents` (implies merge_kgs) also merges the identifiers that the equivalence KG
    (babel) puts in one clique, under its preferred identifier (MONDO:0004979 for asthma's DOID,
    MeSH, NCIT, UMLS, ... identifiers), listing the others as the node's `equivalents`; of
    the KGs' links, only those of identifiers in no clique count (up to two), joining them to
    the clique they reach (prokn's Rhabdomyolysis_HP:0003201 to HP:0003201)."""
    if not 1 <= limit_per_type <= MAX_PER_TYPE:
        raise ToolError(f"limit_per_type must be between 1 and {MAX_PER_TYPE}")
    ex = _ex(ctx)
    try:
        if node_id:
            kg, iri = ex.locate(node_id)
            if kg == MERGED:
                return await ex.merged_neighborhood(iri, limit_per_type, filter, equivalents=merge_equivalents, rank_by=rank_by)
            await ex.check_kg(kg)
        else:
            kg, label = ex.split_label(kg, label)
            if identifier is None:
                raise ExplorerError("Give kg and identifier, or node_id")
            kg = await ex.check_kg(kg)
            iri = await ex.resolve(kg, identifier)
        if merge_kgs or merge_equivalents:
            return await ex.merged_neighborhood(iri, limit_per_type, filter, first=kg, equivalents=merge_equivalents,
                                                rank_by=rank_by)
        return await ex.neighborhood(kg, iri, limit_per_type, filter, rank_by=rank_by)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def node_second_neighbors(ctx: Context, center_id: str, neighbor_ids: list[str], limit_per_neighbor: int = 5,
                                filter: str | None = None, merge_kgs: bool = False,
                                merge_equivalents: bool = False,
                                merged_parts: dict[str, dict[str, list[str]]] | None = None) -> dict[str, Any]:
    """Second neighbors of a node, to extend a `node_neighborhood` graph one hop further.
    `center_id` is its `center.id` and `neighbor_ids` the `id`s of the first neighbors to expand
    (at most 500). For each of them, up to `limit_per_neighbor` (1-20) of its own neighbors are
    returned (the first ones read, not ranked), leaving out the center and the given first
    neighbors. `filter` is judged on these relationships and second neighbors as during a path
    search: relationship types, classes and names, not literal properties.

    Returns `nodes` (each second neighbor once), `edges` (with `first_neighbor`: the id it was
    reached from), `first_neighbors` (per id: its `degree`, the neighbors read, and how many were
    `shown`) and `label_colors`. A merged first neighbor (`*|iri`) is read in the KGs that have
    it (faster with `merged_parts`: per merged id, the `kgs` and other `identifiers` its graph
    node lists); `merge_kgs` / `merge_equivalents` (as in node_neighborhood; implied by merged
    ids) merge the second neighbors too."""
    try:
        return await paths.second_neighbors(_ex(ctx), center_id, neighbor_ids, limit_per_neighbor, filter,
                                            merge_kgs or merge_equivalents, merge_equivalents, merged_parts)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def node_properties(ctx: Context, node_ids: list[str]) -> dict[str, Any]:
    """All literal properties of up to 100 nodes, by node id (`kg|iri`), with their classes and
    how many outgoing links of each type they have, the node's definition and its main class's
    name and definition (from its KG, else ubergraph; see `definitions`). Long text and lists
    are shortened."""
    if len(node_ids) > NODE_PROPERTIES_MAX:
        raise ToolError(f"At most {NODE_PROPERTIES_MAX} node_ids per call")
    ex = _ex(ctx)
    try:
        return {"nodes": await ex.node_properties(node_ids)}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def relationship_properties(ctx: Context, node_ids: list[str] | None = None,
                                  labels: list[str] | None = None) -> dict[str, Any]:
    """The relationship types with properties of their own (`log2fc`, `score`) that up to 1000
    nodes (`kg|iri`, not merged ones) have, or that nodes of up to 100 classes (`kg|label`) can
    have: `nodes` {id: [type]}, `labels` {class: [type]}, and `types` {type: {property: kind}}.
    What `edge.` conditions in a filter can use once these nodes are expanded. The types and
    their properties come from a sample of each KG's reification statements."""
    if len(node_ids or []) > NODE_LIST_MAX or len(labels or []) > NODE_PROPERTIES_MAX:
        raise ToolError(f"At most {NODE_LIST_MAX} node_ids and {NODE_PROPERTIES_MAX} labels per call")
    try:
        return await _ex(ctx).relationship_properties(node_ids, labels)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def class_names(ctx: Context) -> dict[str, str]:
    """Readable names of the classes that are named by an identifier, as {class: name}
    (`EFO_0000651`: "phenotype", `OBI_0000070`: "assay"), for showing classes to the user. A
    class's name is its label in a KG that has it, else in ubergraph or another KG (babel); NAICS
    classes are named after fiokg's NAICS codes ("NAICS 332710: Machine Shops"), certification
    standards by their subject ("ISO 9001: quality management systems"), and other classes no KG
    labels by the EBI Ontology Lookup Service. Classes still without a name are left out. Filters and other tools still take the class itself."""
    try:
        return await _ex(ctx).class_names()
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def definitions(ctx: Context, iris: list[str], kg: str | None = None) -> dict[str, Any]:
    """Names and definitions of up to 100 IRIs or CURIEs: nodes, classes or predicates
    (`MONDO:0009061`, `RO:0002200`, `biolink:has_gene`). Read from `kg` (the KG they were seen
    in) and, for those it does not define, from the definition KGs (KGF_DEFINITION_KGS, default
    ubergraph). Definitions are the first of IAO_0000115, skos:definition, descriptions and
    rdfs:comment an IRI has; `source` tells which KG and predicate."""
    if len(iris) > NODE_PROPERTIES_MAX:
        raise ToolError(f"At most {NODE_PROPERTIES_MAX} iris per call")
    ex = _ex(ctx)
    try:
        kg = await ex.check_kg(kg) if kg else (ex.settings.definition_kgs or await ex.kgs())[0]
        full = {}
        for x in iris:
            x = x.strip().removeprefix("<").removesuffix(">")
            full[x] = x if "://" in x or x.startswith("urn:") else next(iter(expand(x)), x)
        defs = await ex.definitions(kg, list(full.values()))
        return {"definitions": [{"iri": iri, "curie": curie(iri), **defs.get(iri, {})} for iri in full.values()]}
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def node_list(
    ctx: Context,
    nodes: list[dict[str, Any]] | None = None,
    node_ids: list[str] | None = None,
    filter: str | None = None,
    kg: str | None = None,
    include_same_as: bool = False,
    merge_kgs: bool = False,
    merge_equivalents: bool = False,
) -> dict[str, Any]:
    """A given set of nodes (at most 1000) and all relationships among them, as a graph. Nodes
    as in node_list_ui. `filter` (see node_neighborhood) keeps the nodes that pass it (and, with
    a `type` condition, the relationships that do). Returns `nodes`, `edges`, `node_ids`, counts,
    `missing` and `ambiguous` entries, `label_colors` and the filterable `label_properties`.
    `merge_kgs`, `merge_equivalents`: nodes are merged by identifier (see node_neighborhood)."""
    ex = _ex(ctx)
    merge = merge_kgs or merge_equivalents
    try:
        if merge:
            node_ids = [f"{k}|{i}" for nid in node_ids or [] for k, i in await _copies(ex, nid, merge_equivalents)]
        result = await ex.node_list(node_ids, nodes, kg, filter, include_same_as or merge)
        return await _merged(ex, result, merge_equivalents) if merge else result
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def steiner_tree(
    ctx: Context,
    node_ids: list[str] | None = None,
    nodes: list[dict[str, Any]] | None = None,
    max_hops: int = paths.DEFAULT_HOPS,
    all_paths: bool = True,
    filter: str | None = None,
    max_nodes: int = 60,
    kg: str | None = None,
    avoid_nodes: list[str] | None = None,
    avoid_types: list[str] | None = None,
    class_shortcuts: bool = True,
    merge_kgs: bool = False,
    merge_equivalents: bool = False,
    all_pairs: bool = False,
) -> dict[str, Any]:
    """Connect 2-10 nodes with a small subgraph: the shortest paths (up to `max_hops`, 1-6,
    relationships in any direction) between them, found by bidirectional breadth-first search
    over the KGF service; with more than two nodes, an approximate Steiner tree (a minimum
    spanning tree over the pairwise shortest-path lengths: the fewest relationships that join
    them all, so a pair joined through the others is not drawn). `all_pairs` draws the shortest
    paths of EVERY pair instead (k nodes: up to k(k-1)/2 links), to see how each pair is related
    rather than the most compact module. Give the nodes as `node_ids` (`kg|iri`)
    and/or `nodes` ([{kg, identifier}] or {kg, label, name}). Nodes may be in different KGs: the
    two sides then meet at an IRI both KGs have (one SAME_AS link).

    Each link shows its shortest paths while the nodes in between add up to at most
    `max_nodes` (default 60), shared out over the links; `pairs` gives per link its `length`, how many shortest paths there
    are (`paths`) and how many are drawn (`shown_paths`), and the patterns (classes and predicates)
    of those drawn. `filter` (the
    node_neighborhood syntax) keeps only paths whose relationships and nodes in between pass it;
    conditions on literal properties are not judged during the search. `avoid_nodes` (ids) and
    `avoid_types` (predicates) are never passed through. Searches stop at very well connected
    nodes (2000 neighbors read per node), so paths through hubs may be missing (`note`).
    `all_paths` and `class_shortcuts` are accepted for compatibility (always on). `merge_kgs`,
    `merge_equivalents`: nodes are merged by identifier (see node_neighborhood). Merged ids
    (`*|iri`) are accepted as node_ids: the KGs that have the nodes are tried, and the best
    connected result with the fewest relationships is returned."""
    ex = _ex(ctx)
    try:
        terms = []  # for each node, the (kg, iri) it can be: a merged one, in every KG that has it
        for nid in node_ids or []:
            terms.append(await _copies(ex, nid, merge_equivalents))
            if not terms[-1]:
                raise ExplorerError(f"No knowledge graph has {ex.locate(nid)[1]}")
        avoid_nodes = [f"{k}|{i}" for nid in avoid_nodes or [] for k, i in await _copies(ex, nid, merge_equivalents)] or avoid_nodes
        if nodes:
            pairs, missing, _ = await ex.resolve_refs(None, nodes, kg)
            if missing:
                raise ExplorerError(f"No node found for {missing}")
            terms += [[p] for p in pairs]
        for k in {k for copies in terms for k, _ in copies}:
            await ex.check_kg(k)
        result = await paths.connect_options(ex, terms, max_hops, filter, max_nodes, avoid_nodes, avoid_types,
                                             all_pairs=all_pairs)
        return await _merged(ex, result, merge_equivalents) if merge_kgs or merge_equivalents else result
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def ranked_paths(
    ctx: Context,
    source: str | dict[str, Any],
    target: str | dict[str, Any],
    max_hops: int = 3,
    damping: float = 0.4,
    paths_shown: int = 20,
    avoid_nodes: list[str] | None = None,
    avoid_types: list[str] | None = None,
) -> dict[str, Any]:
    """Rank the ways two nodes are connected by degree-weighted path counts (DWPC, as in
    Hetionet / Project Rephetio): for hypothesis generation. Unlike steiner_tree (shortest
    paths), paths through hubs count for little, and every kind of connection is scored, so
    several mechanisms show side by side.

    `source` and `target`: node ids from earlier results (`kg|iri`, or merged `*|iri`) or
    {kg?, label?, identifier}, in one KG (a merged node stands for its node in the first KG that
    has both). All paths of up to `max_hops` (1-3, default 3) relationships between them are read
    (up to 20,000 per length; nodes with more than 2,000 neighbors are cut off there) and
    grouped by metapath: the classes of the nodes along a path and its predicates and
    directions. A path's degree product (PDP) multiplies, over its relationships, (degree of one
    end x degree of the other) ^ -`damping` (0-1, default 0.4), where a degree counts the node's
    triples of that step's predicate and direction; a metapath's DWPC is the sum of its paths'
    PDPs. DWPCs of different lengths are not directly comparable.

    Returns `metapaths` (best DWPC first: `metapath`, `paths`, `dwpc`, `capped` when paths were
    cut off so the DWPC is a lower bound), `paths` (the `paths_shown` best by PDP, 1-100, each
    with its `metapath` index, `pdp`, `nodes` and `edges`; the best path of each top metapath is
    included) and the graph of those paths (`nodes`, `edges`, `terminals`, `label_colors`).
    `avoid_nodes` (ids) are left out of paths, and `avoid_types` (relationship types) too."""
    if not 1 <= paths_shown <= 100:
        raise ToolError("paths_shown must be between 1 and 100")
    ex = _ex(ctx)
    try:
        kg, (s, t) = await ranking.one_kg(ex, [source, target])
        return await ranking.ranked_paths(ex, kg, s, t, max_hops, damping, paths_shown, avoid_nodes, avoid_types)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def nearest_members(
    ctx: Context,
    source: str | dict[str, Any],
    members: dict[str, Any],
    max_hops: int = 4,
    limit: int = 20,
    avoid_nodes: list[str] | None = None,
    avoid_types: list[str] | None = None,
    follow_types: list[str] | None = None,
    prune_hub_types: bool = True,
) -> dict[str, Any]:
    """The nodes of a set nearest to one node, with the shortest paths to them: e.g. the kinases
    closest to a disease, rather than the path to one chosen kinase. `source`: a node id from an
    earlier result (`kg|iri`, or merged `*|iri`) or {kg?, label?, identifier}. `members`: the
    set, as {label, text?}: the nodes of that class (`kg|label` names its KG), with `text` only
    those whose name matches it, e.g. {"label": "Protein", "text": "kinase"}. The node and the
    set must be in one KG.

    A breadth-first search in any direction, up to `max_hops` relationships (1-6), stops at the
    first distance where it reaches members: all members at that distance are found
    (`at_distance`), and the `limit` (1-100) with the most shortest paths are returned with
    their paths (at least one each; more while the nodes in between stay few). Nodes with more
    than 2,000 neighbors are cut off, and the search stops after reading the neighbors of 20,000
    nodes or 60 seconds (`stopped`). `avoid_nodes` (ids) and `avoid_types` leave nodes and
    relationship types out of the paths.

    `follow_types` searches through those predicates ONLY: the route rather than a blind search
    (`Gene -associated_with- phenotype -exactMatch- Disease`: give the predicates, in any order).
    Use it when the node sits in a large neighborhood, which a blind search cannot get past.
    Where no route is given, a predicate that makes up most of a level (over 60 % of it, from
    5,000 relationships on) is not searched through and is reported in `types_skipped`: one kind
    of link can otherwise be the whole neighborhood. `prune_hub_types` false keeps every one.

    The members are ranked by degree-weighted path count (`score`, as in ranked_paths), which
    tells the specific ones from those hanging off a well connected node: many members usually
    tie at the nearest distance.

    Returns `distance` (null: no member within `max_hops`), `members` (the set: label, text, kg,
    `count` of all its nodes, `at_distance`, `shown`, `ranked_by`), `terminals` (the node, then
    the members shown), `nodes` (the node and members with `terminal`; members with `member`,
    `paths` and `score`), `edges`, `searched`, `types_skipped` and `followed` when types were
    left out or named, `stopped` when a limit cut the search short, and `label_colors`."""
    if not 1 <= max_hops <= ranking.NEAREST_MAX_HOPS:
        raise ToolError(f"max_hops must be between 1 and {ranking.NEAREST_MAX_HOPS}")
    if not 1 <= limit <= ranking.NEAREST_LIMIT_MAX:
        raise ToolError(f"limit must be between 1 and {ranking.NEAREST_LIMIT_MAX}")
    if not isinstance(members, dict) or not members.get("label"):
        raise ToolError("Give the set as {label, text?}: a class, and optionally text its members' names match")
    if follow_types and avoid_types and (both := sorted(set(follow_types) & set(avoid_types))):
        raise ToolError(f"{', '.join(both)} is both followed and avoided: give it in one of them")
    ex = _ex(ctx)
    try:
        set_kg, label = ex.split_label(members.get("kg"), str(members["label"]))
        if label in (None, "", ANY):
            raise ToolError("Give the set a class, not all node types")
        kg, (s,) = await ranking.one_kg(ex, [source])
        if set_kg and not set_kg.startswith(ANY) and set_kg != kg:
            raise ToolError(f"The node is in {kg} and the set in {set_kg}: nearest members are searched within one KG")
        return await ranking.nearest_members(ex, kg, s, label, str(members.get("text") or "").strip(),
                                             max_hops, limit, avoid_nodes, avoid_types, follow_types, prune_hub_types)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


@mcp.tool(annotations=READ_ONLY)
async def network_propagation(
    ctx: Context,
    seeds: list[str | dict[str, Any]],
    seeds_b: list[str | dict[str, Any]] | None = None,
    restart: float = 0.3,
    epsilon: float = 1e-4,
    limit: int = 25,
    avoid_nodes: list[str] | None = None,
    avoid_types: list[str] | None = None,
    degree_normalized: bool = True,
) -> dict[str, Any]:
    """Network propagation (random walk with restart / personalized PageRank) from seed nodes:
    a safety net for connections that no single path shows. Instead of one strong path, the
    accumulated weight of many weak parallel ones counts, as for a drug effect with several
    mechanisms (see Cowen et al., Nat Rev Genet 2017).

    `seeds` (and optionally `seeds_b`): node ids from earlier results or {kg?, label?,
    identifier}, in one KG. A walker starts at a seed, follows a random relationship (either
    direction) at each step, and goes back to a seed with probability `restart` (0.05-0.95,
    default 0.3; higher stays closer). A node's score from one side is its visit probability
    divided by its degree, so hubs are not favored (with `degree_normalized` false: the visit
    probability itself). Each side's scores become percentiles among the nodes it reaches (1 =
    its best); with `seeds_b`, nodes both sides reach are ranked by the lower of their two
    percentiles, i.e. what lies between the two sets (e.g. some drugs and a disease). The
    estimate is computed locally (Andersen-Chung-Lang pushes, error below `epsilon` x degree per
    node, 1e-6 to 1e-2, default 1e-4), reading neighbors through KGF: nodes with more than 2,000
    neighbors are cut off there, and it stops after reading the neighbors of 20,000 nodes,
    300,000 relationships or 60 seconds (`stopped`). A smaller epsilon reaches further but reads
    more. `avoid_types` are never followed and `avoid_nodes` never passed through.

    Returns `ranked` (ids of the `limit` best, 1-200), `nodes` (the seeds, with `terminal` and
    `side` "a"/"b", the ranked nodes with `rank`, `score` (the percentile ranked by), `a`, `b`,
    `a_percentile`, `b_percentile` and `degree`, and the `via` nodes of the channels),
    `channels` (per ranked node, its main channel back to a seed of each side: ids from the node
    to the seed, each step being the node that passed it the most weight), `edges` (those of the
    channels and among the nodes), `reached` (nodes scored per side and by both) and
    `propagation` (per side: rounds, pushes, relationships read, and `stopped`)."""
    ex = _ex(ctx)
    try:
        if not seeds:
            raise ExplorerError("Give at least one seed")
        kg, iris = await ranking.one_kg(ex, [*seeds, *(seeds_b or [])])
        a, b = iris[:len(seeds)], iris[len(seeds):]
        return await ranking.network_propagation(ex, kg, a, b, restart, epsilon, limit, avoid_nodes, avoid_types,
                                                 degree_normalized)
    except (ExplorerError, KGFError) as e:
        raise _err(e) from e


async def _copies(ex: Explorer, node_id: str, equivalents: bool) -> list[tuple[str, str]]:
    """A node id's (kg, iri), or for a merged one (`*|key`) every KG node it stands for."""
    kg, iri = ex.locate(node_id)
    return await ex.copies_of(iri, equivalents) if kg == MERGED else [(kg, iri)]


async def _merged(ex: Explorer, result: dict[str, Any], equivalents: bool = False) -> dict[str, Any]:
    """A node list or connecting graph with its nodes merged by IRI (the ids in `terminals`,
    `groups`, `pairs` and `node_ids` too)."""
    merged = await ex.merge_graphs([(MERGED, result)], equivalents=equivalents)
    m = merged.pop("id_map")
    out = {**result, **{k: merged[k] for k in ("nodes", "edges", "label_colors", "label_properties", "type_properties")}}
    out["kgs"] = sorted({k for n in merged["nodes"] for k in n.get("kgs", [n.get("kg")]) if k})
    remap = lambda i: m.get(i, i)  # noqa: E731
    if "terminals" in out:
        out["terminals"] = list(dict.fromkeys(remap(i) for i in out["terminals"]))
    if "groups" in out:
        out["groups"] = [list(dict.fromkeys(remap(i) for i in g)) for g in out["groups"]]
    if "timed_out" in out:
        out["timed_out"] = [[remap(a), remap(b)] for a, b in out["timed_out"]]
    if "pairs" in out:
        out["pairs"] = [{**p, "a": remap(p["a"]), "b": remap(p["b"])} for p in out["pairs"]]
    if "node_ids" in out:
        out["node_ids"] = list(dict.fromkeys(remap(i) for i in out["node_ids"]))
    out["merged"] = True
    return out


# --------------------------------------------------------------------------- entry point


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="KGF navigator MCP server")
    parser.add_argument("--transport", choices=["stdio", "http", "web"], default="stdio",
                        help="stdio or http: an MCP server; web: the explorer in a browser (no MCP client needed)")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default 127.0.0.1, which only accepts requests for localhost; "
                             "0.0.0.0 to host it behind a proxy)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 8000; 8765 for web)")
    parser.add_argument("--env-file", help="read settings from this file (default: $ENV_FILE, else .env in the working directory)")
    args = parser.parse_args()
    if env_file := load_env_file(args.env_file):
        log.info("Read settings from %s", env_file)
    mcp._lowlevel_server.instructions = build_instructions(local=args.transport == "stdio")  # now that .env is read
    if args.transport == "web":
        from mcp_kgf_navigator import web

        web.run(mcp, NODE_SEARCH_HTML, host=args.host, port=args.port or 8765)
    elif args.transport == "http":
        # One store for all users: a hosted server cannot tell whose panel shared a view, so the
        # panel shares it only through the host (ui/update-model-context).
        mcp.remove_tool("share_view")
        mcp.remove_tool("explorer_view")
        # Stateless: no tool needs a session, so chats keep working when a hosted server restarts.
        # The caches are still shared, since the lifespan is entered once per process.
        mcp.run("streamable-http", host=args.host, port=args.port or 8000, stateless_http=True)
    else:
        mcp.run("stdio")


if __name__ == "__main__":
    main()
