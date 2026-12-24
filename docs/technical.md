# mcp-kgf-navigator: technical details

Setup without the Claude Desktop bundle, the extension's settings and build, hosting the server,
configuration, tests and the code layout. To install and use the navigator, see the
[README](../README.md).

## Requirements and setup

- Python 3.12+, [uv](https://docs.astral.sh/uv/)
- Network access to the KGF service

```bash
uv sync
uv run mcp-kgf-navigator                        # stdio MCP server
uv run mcp-kgf-navigator --transport http       # streamable HTTP on :8000 (stateless)
uv run mcp-kgf-navigator --transport web        # the explorer in a browser on :8765
```

### Claude Code

```bash
claude mcp add kgf-navigator -- uv --directory /path/to/mcp-kgf-navigator run mcp-kgf-navigator
```

### Claude Desktop (`claude_desktop_config.json`)

Instead of the extension, for a source checkout:

```json
{
  "mcpServers": {
    "kgf-navigator": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/kgf-navigator", "mcp-kgf-navigator"],
      "env": { "KGF_DATASETS": "rdkg,spoke-okn,ubergraph" }
    }
  }
}
```

### Claude Desktop extension

The server also comes as a Claude Desktop extension (`.mcpb`, see [Install](../README.md#install-claude-desktop-bundle)). Install
it by double-clicking it, or under **Settings → Extensions** in Claude Desktop. On install, Claude
Desktop shows three settings, all optional:

- **KGF service**: the address of the KGF dataset list (`KGF_URL`); leave it as is for the OKN
  service.
- **Knowledge graphs**: comma-separated dataset ids to use (`KGF_DATASETS`, e.g.
  `rdkg,spoke-okn,ubergraph`); empty for all of them.
- **Find the same IRI in the other graphs** (on by default; `KGF_SAME_AS`): neighborhoods show
  where else a node's IRI occurs, at about one request per graph per node.

Claude Desktop installs Python and the dependencies itself (`uv` server type, from `uv.lock`); the
first start takes a little longer. There is no login and
no password: the server only reads the public KGF service. It keeps the saved settings on an
update, but does not fill in fields that an update adds. To update, double-click the newer
`.mcpb`; to remove it, use **Settings → Extensions**.

Build it with Node.js installed (for the MCPB command-line tool):

```bash
uv run python packaging/build_mcpb.py   # -> dist/mcp-kgf-navigator-<version>.mcpb
```

The build copies only the files the server needs (`src/`, `pyproject.toml`, `uv.lock`,
`.python-version`, the README and the LICENSE) and takes its version from `pyproject.toml`. Each build needs a
new version: first raise it there and run `uv lock` (an existing bundle is not overwritten).
`packaging/manifest.json` holds the settings form and how they become environment variables.

### Hosted, as a connector (avoids "your computer may be asleep")

Online Claude chats reach a *local* server (the extension or the config above) over a link between
Claude Desktop and the cloud. The cloud side sometimes closes this link, and Desktop reopens it
within about 10 seconds (`the device's stream is not open (CCR ended it)` in
`~/Library/Logs/Claude/main.log`). A message sent in between can get the reply that the computer is
asleep or offline, although it is not. The tools can also disappear right after they load, often in
the first chat after Desktop starts, and installing any `.mcpb` restarts every local MCP server. The
server cannot prevent this. Its instructions (stdio only) tell Claude to load the tools again and
retry once, and otherwise to ask the user to click ↻ (Retry) without blaming the computer, the
server or the KGs; a retry within the same reply rarely helps. ↻ (Retry) brings the tools back.

A hosted server does not use that link, and users need neither Claude Desktop nor an installation:

```bash
docker build -t mcp-kgf-navigator .
docker run -p 8000:8000 mcp-kgf-navigator       # MCP at /mcp, health check at /health
```

Put it behind HTTPS at a public address and add `https://<host>/<path>/mcp` as a custom connector
in Claude. Then remove or turn off the extension, so that Claude does not use the local tools. The
server is stateless, so it can restart without breaking open chats. It has no login (it only reads
the public KGF service), so limit the request rate at the proxy. Without Docker:
`mcp-kgf-navigator --transport http --host 0.0.0.0`; the default `127.0.0.1` rejects requests for
other host names (status 421).

## Configuration

Settings come from the environment or a `.env` file (see `.env.example`; `--env-file` or
`ENV_FILE` to use another).

| Variable | Default |
|---|---|
| `KGF_URL` | `https://apps.okn.us/kgf` (the dataset list) |
| `KGF_DATASETS` | *(all)* comma-separated dataset ids to use, in menu order (within each group) |
| `KGF_TIMEOUT` | `30` seconds per request |
| `KGF_CONCURRENCY` | `16` requests at a time |
| `KGF_MENU_CLASSES` | `40` classes per KG in the explorer's menu |
| `KGF_DEFINITION_KGS` | `ubergraph`: KGs to read definitions and names from when a node's own KG has none, in order (empty: only the node's own KG) |
| `KGF_EQUIVALENCE_KG` | `babel`: the KG whose `skos:exactMatch` cliques say which identifiers are equivalent (*Merge: Equivalent IDs*; empty to turn it off) |
| `KGF_ONTOLOGY_LOOKUP` | `https://www.ebi.ac.uk/ols4/api/terms`: names classes and relationship types that no KG names (`SIO_010043` → *protein*, `SIO_010078` → *encodes*) from the EBI Ontology Lookup Service, once per session, within 10 seconds (20 for relationship types); only their IRIs are sent (empty to turn it off) |
| `KGF_WIKIDATA_LOOKUP` | `https://www.wikidata.org/w/api.php`: names relationship types that are Wikidata properties (`P403` → *mouth of the watercourse*) no KG names, once per session; only the property ids are sent (empty to turn it off) |
| `KGF_SAME_AS` | `on`: look a node's IRI up in the other KGs (two cheap count requests per KG, cached for 10 minutes; `off` to skip) |
| `KGF_STATE_DIR` | the user's cache folder (`~/Library/Caches/mcp-kgf-navigator` on macOS, else `~/.cache/mcp-kgf-navigator`): where the explorer panel's view is kept for `explorer_view` |
| `INSTRUCTIONS` | *(optional)* guidance prepended to the server instructions |

Each KG's classes and predicates are read once per session (one schema request each), responses
are cached for 10 minutes.

## Crosswalk data

The numbers of the *Crosswalks* tab are in `src/mcp_kgf_navigator/data/crosswalks.json`, part of the
package, as they take several minutes and some thousand requests to calculate. When KGs have new
versions (the tab then says which have changed), make it again, and then build a new bundle:

```bash
uv run python -m mcp_kgf_navigator.crosswalk_survey
```

It samples entities of each KG's largest classes and looks their identifiers up in the other KGs:
the identifiers themselves, those the KGs' own links lead to, and those of their babel cliques. If
requests to a KG keep failing, the old file is left as it is.

## Tests

```bash
uv run pytest                    # unit tests and an in-memory fake of the KGF API
uv run pytest -m integration     # against the live service
```

## Layout

| File | Contents |
|---|---|
| `config.py` | the settings (`KGF_…` environment variables, `.env` file) |
| `kgf.py` | async client for the KGF HTTP API (fragments, bind joins, counts, distinct, search, terms, labels, schema), with caching |
| `terms.py` | IRIs ↔ CURIEs, literals |
| `explorer.py` | the graph view: KG metadata, node labels and names, neighborhoods, same-as lookups, search, node lists |
| `neighbor_ranking.py` | which neighbors are shown first: the number on the relationships to rank by, found from its name and the data |
| `schema_graph.py` | the Schema Explorer's data: classes and the connections between them, with estimates for relationships stated only by statements |
| `crosswalks.py` | the Schema Explorer's crosswalks between KGs, read from `data/crosswalks.json` |
| `crosswalk_survey.py` | makes that file (see [Crosswalk data](#crosswalk-data)) |
| `kg_groups.py` | the groups of the *Knowledge graph* menu (the service has no categories) |
| `paths.py` | shortest paths and Steiner trees by bidirectional search |
| `filters.py` | the filter language (parser from mcp-neo4j-explorer) evaluated over RDF |
| `server.py` | the MCP tools and the MCP Apps resource |
| `ui.py` | builds the explorer page, with the vendored script inlined |
| `web.py` | the browser host for `--transport web` |
| `ui/node-search.html` | the explorer page (from mcp-neo4j-explorer, adapted), with the vendored `@modelcontextprotocol/ext-apps` bundle |
