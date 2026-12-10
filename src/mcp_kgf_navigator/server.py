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

from mcp_kgf_navigator import paths
from mcp_kgf_navigator.config import Settings, load_env_file
from mcp_kgf_navigator.explorer import (
    ANY, ANY_LABEL, MAX_PER_TYPE, MERGED, NODE_LIST_MAX, NODE_LIST_MAX_EDGES, Explorer, ExplorerError,
)
from mcp_kgf_navigator.kgf import KGFError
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
    "relationships among them, use node_list_ui. When the user asks about what the explorer shows (\"this graph\", "
    "\"these nodes\", \"the network\"), call explorer_view to read it; do not say that you cannot see the explorer."
)


# Only for stdio. Online chats reach a local server over Claude Desktop's link to the cloud, which
# the cloud side sometimes closes ("CCR ended it" in Desktop's main.log); Desktop reopens it within
# about 10 seconds. Meanwhile the tools are missing, and Claude tends to tell the user that their
# computer is asleep. The server cannot keep the link open; a hosted server (http) does not use it.
LOCAL_LINK_NOTE = (
    "If this server's tools are missing, or a call to one fails because of the connection: some chats reach this "
    "server over the Claude desktop app's link, which can close and reopen within about 10 seconds while the computer "
    "is awake and online. Missing tools therefore do not show that the computer is asleep or offline, or that the app "
    "is closed. Before you reply, look for the tool again (with tool search, if you have it) and call it. If it is "
    "still missing, wait about 15 seconds if you can, and try again, up to 3 times; all tools are read-only, so "
    "retrying is safe. If it still fails, say only that the connection to the explorer was interrupted and ask the "
    "user to send the message again in a few seconds. Do not suggest that the computer is asleep or offline unless "
    "something reported that. Only if it keeps failing after that, suggest checking that the Claude desktop app is open."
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
    applies the graph's filter. If this tool is missing or a call fails because of the connection,
    look for it again and retry before telling the user that the explorer is unavailable."""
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
    they appear in the other KGs (for up to 50 nodes), joined by SAME_AS links."""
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
    """What the interactive explorer panel (node_search_force_ui, node_list_ui) shows the user right
    now: the kind of graph (a node's neighborhood, the graph connecting the nodes the user picked,
    or a node list), its merge mode and filter, and every drawn node (name, class, knowledge
    graphs and node id) and relationship. The panel updates it whenever its graph changes. Call it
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
    with merge_equivalents)."""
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
                return await ex.merged_neighborhood(iri, limit_per_type, filter, equivalents=merge_equivalents)
            await ex.check_kg(kg)
        else:
            kg, label = ex.split_label(kg, label)
            if identifier is None:
                raise ExplorerError("Give kg and identifier, or node_id")
            kg = await ex.check_kg(kg)
            iri = await ex.resolve(kg, identifier)
        if merge_kgs or merge_equivalents:
            return await ex.merged_neighborhood(iri, limit_per_type, filter, first=kg, equivalents=merge_equivalents)
        return await ex.neighborhood(kg, iri, limit_per_type, filter)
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
