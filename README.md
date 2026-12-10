# mcp-kgf-navigator

> **Work in progress:** this project is in early development. Tools, the explorer and these
> instructions may change without notice.

An [MCP](https://modelcontextprotocol.io) server and interactive graph explorer for the
**OKN Knowledge Graph Fragments (KGF)** service at <https://apps.okn.us/kgf>: more than 50 public RDF
knowledge graphs, in biomedicine, chemicals and toxicology, environment and geography, and social
science, served as triple-pattern fragments.

<img src="docs/images/kgf-navigator.png" alt="The KGF navigator in a Claude chat: the knowledge graph, node label and search menus, a filter on the relationships, and the neighborhood graph of the GeneLab study OSD-48 with the Ask Claude box below it" width="600">

*A study's neighborhood in SPOKE GeneLab, with one assay expanded to the genes it measured,
narrowed by a filter.*

▶ **Video:** [KGF navigator, basic navigation](docs/videos/kgf-navigator-basic-navigation.mp4)
(4 minutes, captioned)

## Install: Claude Desktop bundle

1. **Download** the [Claude Desktop bundle (.mcpb)](dist/mcp-kgf-navigator-0.2.2.mcpb) (about 0.4 MB).
2. **Install it:** double-click the file. Claude Desktop shows the KGF Knowledge Graph Navigator page with
   an **Uninstall** button (top right) and a **Configure** button (bottom right). If it asks for
   settings, leave them as they are: the navigator then uses every knowledge graph of the OKN service.
   Leave this page open.
3. **Wait about a minute** before going on: Claude Desktop installs the Python packages the server
   needs, and the server then starts. Until it has started, its tools show as unavailable and their
   permissions cannot be set.
4. **Allow the KGF Knowledge Graph Navigator tools:** click **Configure** (bottom right of its page).
   Under **Tool permissions**, select **Always allow** for every section, e.g. **Interactive tools**.
   There are several sections: scroll all the way down to the end of the page and set each one. All
   tools only read the public KGF service; none of them changes anything. If the page says
   "Unable to connect to extension server.", the server has not started yet: wait until the message
   disappears, then set the permissions. (If you closed the page: select **Plugins** in the left
   sidebar, click **KGF Knowledge Graph Navigator**, then **Settings**.)
5. **Restart Claude Desktop:** quit it completely (⌘Q on macOS; on Windows, quit it from the system
   tray) and open it again. Closing the window is not enough.
6. **Enable the navigator in a chat:** in a new chat, click the **+** button and enable
   **KGF Knowledge Graph Navigator**.
7. **Open the explorer** in that chat, in either of two ways:
   - **Start with the search box:** ask **"Open the KGF navigator"**. The explorer opens with a
     search box; type at least 3 characters and click a match to see its neighborhood.
   - **Start with a node:** ask for it by name, e.g. **"Show the neighborhood of cystic fibrosis in
     rdkg"**. The explorer opens with that node's neighborhood graph.

   If the explorer doesn't appear, click ↻ (**Retry**) below Claude's reply to load it again.

> **If Claude says your computer is asleep or offline:** this can happen even when your computer is
> awake, because the connection between Claude and the desktop app sometimes drops for a few
> seconds. Wait about 15 seconds and send your message again.

If some tools are missing in a chat, check that they are switched on: in Claude Desktop, under
**Plugins** in the left sidebar → **KGF Knowledge Graph Navigator**, or in the chat's tools menu.

Other ways to run it: Claude Code and a hosted server in the [technical details](docs/technical.md),
and the explorer in a web browser, without Claude, in
[In a browser, without Claude](#in-a-browser-without-claude).

## Updating

Download the newer bundle and double-click it: Claude Desktop replaces the installed version and keeps
your settings. Then quit and reopen Claude Desktop. If a new tool shows as unavailable or asks for
permission, set it to **Always allow** as in step 4. To remove the navigator, click **Uninstall** on
its page (**Plugins** in the left sidebar → **KGF Knowledge Graph Navigator**).

## How RDF maps onto the explorer

| Explorer | KGF / RDF |
|---|---|
| knowledge graph (KG) | a KGF dataset (`rdkg`, `spoke-okn`, `ubergraph`, …) |
| node | an IRI (or blank node) of a KG; id `kg\|iri`, e.g. `rdkg\|http://identifiers.org/ncbigene/1080` |
| node label | its most specific `rdf:type` in that KG (the class with the fewest entities), by local name: `Gene`. Untyped nodes are `Resource` |
| node name | its label from the service (rdfs:label, skos:prefLabel, …), else its CURIE |
| relationship | a triple whose object is an IRI; its type is the predicate as a CURIE (`biolink:has_phenotype`) or local name |
| node properties | triples with literal objects (`rdfs:label`, `biolink:id`, `value`, …) |
| merged node | the same identifier in several KGs, as one node (id `*\|iri`, with the `kgs` that have it): its neighbors are those of every KG that has it (*Merge: Same ID*), and the identifiers the KGs link to it by `skos:exactMatch` (unless babel says they differ). With *Equivalent IDs*, also the identifiers babel puts in one clique, and those in no clique that a KG links to one by `skos:exactMatch` |
| SAME_AS | the same IRI in two KGs, when they are not merged: the same thing, so the explorer links them |
| relationship properties | RDF reification: a statement node (`rdf:subject` / `rdf:predicate` / `rdf:object`) is not shown; its values become the properties of the relationship it states (p-values, sources, evidence, …; links to other nodes as their CURIE, e.g. ncipidkg's `inPathway`), and a triple stated only by a statement is a relationship too. Used by 11 KGF graphs (spoke-okn, spoke-genelab, prokn, digcfdekg, …). Biolink associations (`biolink:subject` / `biolink:predicate` / `biolink:object`) are read the same way: gene-expression-atlas-okn (an assay *affects_expression_of* a gene, with `log2fc`, `adj_p_value`, `direction`), oard-kg (phenotype correlations with their supporting study) and nestkg (which has both kinds). Their classes (rdf:Statement, biolink:…Association, biolink:GeneExpressionMixin) are not in the label menu or search results |

`rdf:type` triples become labels, not relationships. CURIEs are accepted anywhere an identifier
is: `MONDO:0009061`, `NCBIGene:1080`, `HP:0002099` are tried as OBO and identifiers.org IRIs and
the one the KG has is used.

## Tools

| Tool | Description |
|---|---|
| `list_kgs` | The KGs (KGF datasets) with title, description, triples and version. |
| `get_schema(kg, class_name?, limit?)` | A KG's classes (entities), predicates (triples) and frequent class–predicate–class links, plus the service's summary. With `class_name`, that class's predicates (with whether their objects are nodes or literals) and links. |
| `triple_pattern(kg, s?, p?, o?, limit?, cursor?)` | The KGF query primitive: triples matching one pattern (IRIs, CURIEs, `a`, `"literal"`), with labels, total cardinality and a cursor for the next page. KGF has no SPARQL. |
| `search_kgs(text, kgs?, limit?)` | Full-text search over labels in every KG at once, per KG, with node ids ready for the other tools. |
| `find_iri(identifier)` | Which KGs use an IRI (or each expansion of a CURIE), as subject or object. |
| `autocomplete(label, text, kg?, limit?, equivalents?, merge_kgs?)` | Nodes of one class (or `*`, any class) of one KG, of all of them (no `kg`, or `*`), or of a group (`*Biomedical`; with several KGs, each suggestion has the `kgs` it was found in), whose name matches: KGF's word search, plus prefix completion for a partly typed word (`CFT` → CFTR, `cystic fib` → cystic fibrosis), ranked exact → prefix → contains, each named by its `skos:prefLabel` where its KG has one (a match in another label says so; matches of one node in several KGs take a KG's `skos:prefLabel`, else a name that is not just the identifier, else the name most give); apostrophes are ignored (`Alzheimer's` also searches `Alzheimers`, which KGF reads as a form of `Alzheimer`, so both find *Alzheimer disease* as well as *Alzheimer's disease*). Nodes with exactly the same name (CFTR in 400 species) say which other KGs have them (`also_in`, shown as *Also in …*; the matches themselves are all from the KG searched) and the ones other KGs use come first, then by identifier with numbers compared as numbers (`NCBIGene:1080` first). Publications (`biolink:Publication` by type or `biolink:category`: babel's 39.7 million PubMed articles) are left out unless that is the class searched. Empty text lists a class of fewer than 100 nodes. Each suggestion has its `species` where it can be told: from an Ensembl id (`ENSBTAG…` → *Bos taurus*), a taxon property of the node (`biolink:in_taxon`, RO_0002162, `up:organism`, …; broad taxa such as *root* are left out), or an Ensembl id in its babel clique. In a search of several KGs, matches are grouped as the merge mode would show them: with `merge_kgs` (*Same ID*), matches that a KG links by `skos:exactMatch`, `owl:sameAs` or `owl:equivalentClass` (prokn's *Rhabdomyolysis_HP:0003201* = HP:0003201) are one suggestion with the others as `equivalents` and all their `kgs`; with `equivalents` (*Equivalent IDs*) so are those babel says are one identifier (NCBIGene:348 = ENSG00000130203). The others list each other as `same_as` (*Same as … (listed separately)*); with *Off*, both kinds do. |
| `node_neighborhood(kg+identifier \| node_id, limit_per_type?, filter?, merge_kgs?)` | A node and its first neighbors as a graph: per predicate and direction the true `total` and how many are `shown` (default 25, max 200), the center's literal properties, label colors and filterable properties, and the same identifier in the other KGs, in any of its IRI forms (SAME_AS; NCBIGene:348 from digcfdekg finds rdkg's `identifiers.org/ncbigene/348` too). With `merge_kgs` (or a merged id `*\|iri`): the node in every KG that has its identifier as one graph, nodes merged by identifier (any of its IRI forms, and those the KGs link by `skos:exactMatch` unless babel says they differ), relationships with the `kgs` that state them, no SAME_AS; `merge_equivalents` also merges babel's equivalent identifiers, and the identifiers babel does not know that a KG links to them by `skos:exactMatch`. |
| `node_properties(node_ids)` | Literal properties of up to 100 nodes, their classes, counts of their outgoing links per type, the node's definition and its main class's name and definition (the explorer's tooltips). |
| `class_names()` | Readable names of the classes that are named by an identifier (`EFO_0000651`: phenotype), from the label a KG that has the class gives it, else ubergraph's or another KG's; NAICS codes from fiokg, certification standards from a built-in list, other classes from the EBI Ontology Lookup Service. |
| `relationship_properties(node_ids?, labels?)` | The relationship types with properties of their own that up to 1000 nodes (`kg\|iri`) have, or nodes of up to 100 classes (`kg\|label`) can have, with these properties (from a sample of each KG's reification statements). |
| `definitions(iris, kg?)` | Names and definitions of up to 100 IRIs or CURIEs (nodes, classes, predicates: `RO:0002200`, `biolink:has_gene`): from `kg`, else from ubergraph (`KGF_DEFINITION_KGS`). |
| `node_list(nodes? , node_ids?, filter?, include_same_as?, merge_kgs?)` | Up to 1000 given nodes (ids, `{kg, identifier}` or `{kg, label, name}`) and every relationship among them, with SAME_AS links between the same IRI in different KGs (merged into one node with `merge_kgs` / `merge_equivalents`). |
| `steiner_tree(node_ids?, nodes?, max_hops?, filter?, max_nodes?, avoid_nodes?, avoid_types?, merge_kgs?, merge_equivalents?, all_pairs?)` | Connects 2–10 nodes by their shortest paths (up to `max_hops`, default 4, max 6), **also across KGs**, in one of two ways (the explorer's Connect menu): a **Steiner tree**, the fewest relationships that join all the nodes, or, with `all_pairs`, **all shortest paths** between every pair of nodes. Either way, each link shows all its shortest paths (counted in `paths`), drawn while the nodes in between stay within `max_nodes` (default 60); see [Connecting nodes](#connecting-nodes). |
| `node_search_force_ui(kg?, label?, text?, identifier?, filter?)` | **The explorer** (MCP Apps): pick a KG and class, type, click a match to see its neighborhood. |
| `node_list_ui(nodes?, node_ids?, filter?, title?)` | Shows a set of nodes in the explorer; the model gets a short summary only. |
| `explorer_view()` | What the explorer panel shows now, as text: the kind of graph, merge mode and filter, and each drawn node (name, class, KGs, node id) and relationship. The panel updates it whenever its graph changes, so the user can ask about the graph in the chat (see *Asking about the graph in the chat*). Local server only. |

## The explorer

The explorer draws a node's neighborhood in a force layout, with legend toggles, expand on click,
*+N more*, Back, a filter builder, a node's own filter, Trim branches, Redraw, full screen,
*+ Add node* and Connect. In more detail:

- **Two menus say what to search.** *Knowledge graph* is *All KGs* at first, or one KG, or all
  KGs of a group: a group of several KGs starts with such an entry (*All Biomedical KGs*). The
  menu shows each KG's name and id, sorted by name (or as in `KGF_DATASETS`), in groups:
  Biomedical, Chemicals and toxicology, Environment and geography, Social, and Other (also any KG
  not listed in `kg_groups.py`, such as a new one; with a single group there are no headings).
  *Node label* then lists only that KG's classes: *All nodes* (the whole KG) and its 40 largest
  classes (`KGF_MENU_CLASSES`); for all KGs or a group's, only *All nodes*. A group limits the
  search, not the graph: a node's neighbors can come from other KGs (see *Merge*).
  A search of all KGs takes about 2-4 seconds. It lists a node found in
  several KGs once, with its class and the KGs the search found it in (others may have it too).
  Exact names come first; among similar matches, nodes found in more KGs do, and then the KGs take
  turns, so that a large one (babel) does not fill the list. KGs that fail or take more than 10
  seconds are skipped, and the status line says how many (its tooltip says which).
- **Connect with nodes in several KGs** (picked in a search of all KGs, or merged): it tries up to
  6 of the KGs that at least two of the nodes are in, those with the most nodes first and babel
  last, and shows the result with the fewest separate groups, then the fewest relationships. A
  node picked in one KG stays in that KG.
- **Merge** (the menu after the filter's buttons) starts *Off*: one node per KG, joined by
  SAME_AS links. A mode you choose stays, also for new graphs (Back undoes choosing it).
  - *Same ID*: an identifier that several KGs have is one node, and its
    neighborhood is the union of its neighborhoods in all of them, e.g. asthma (MONDO:0004979)
    from babel, biomarkerkg, gene-expression-atlas-okn, nde, prokn, rdkg and ubergraph at once.
    An identifier's IRI forms count as one: KGs write NCBIGene:1080 as
    `http://identifiers.org/ncbigene/1080` (babel, rdkg, ubergraph),
    `https://www.ncbi.nlm.nih.gov/gene/1080` (prokn, gene-expression-atlas-okn),
    `http://www.ncbi.nlm.nih.gov/gene/1080` (spoke-okn, spoke-genelab, digcfdekg) or
    `https://identifiers.org/ncbigene/1080` (biobricks-aopwiki); Ensembl (`https://www.ensembl.org/id/…`
    in prokn), MeSH, UMLS, CHEBI, UniProt, MedGen, SNOMED and ICD-10 vary too (`IRI_FORMS` in `terms.py` rewrites them to babel's form).
    Identifiers that the KGs themselves say are the same (`skos:exactMatch`, `owl:sameAs`,
    `owl:equivalentClass`; up to three links, in any KG but babel) are one node too: prokn's
    *Rhabdomyolysis_HP:0003201* (an OMIM-style IRI) is HP:0003201, with its metabolites.
    babel vetoes: identifiers of two different babel cliques are never joined, directly
    (prokn links asthma to MeSH *Bronchial Spasm*) or through identifiers babel does not know
    (wikidata's asthma, to the HP phenotype *Asthma*). The node takes the identifier of its
    group that leads a babel clique, else one in a clique, else the first. babel's own links
    stay relationships here (that is *Equivalent IDs*).
  - *Equivalent IDs*: also the identifiers that babel (the clique data of the Translator node
    normalizer: each identifier `skos:exactMatch` its clique's preferred one) says name the same
    thing are one node, under the preferred identifier: asthma's MONDO, DOID, MeSH, NCIT, UMLS,
    SNOMED, ICD, KEGG and MedGen identifiers in 11 KGs. The tooltip lists them (*Same as
    MESH:D001249 · DOID:2841 · …*), and exactMatch links between them disappear. babel's
    cliques decide: it keeps the HP phenotype *Asthma* apart from the disease. The KGs' own
    links (up to two) only merge identifiers that are in no babel clique into the clique they
    lead to: prokn's *Rhabdomyolysis_HP:0003201* becomes HP:0003201, and wikidata's ids join
    theirs; an identifier babel knows stays in its own clique (prokn's looser link from asthma
    to MeSH *Bronchial Spasm* merges nothing).

  Both merge modes are slower than *Off*: one neighborhood per identifier and KG (at most 40,
  the KGs taking turns; identifier-mappings' identifiers, which have nothing but links, are
  not read), and the KGs' links are looked up (those of the KGs with few are read once, at
  the first merge). A first visit takes about 7–13 s by ID and 6–13 s with equivalents (2–7 s
  without the KGs' links).
  - *Off*: one node per KG (see below).

  Neighbors are merged the same way, so expanding one continues in every KG that has it.
  Tooltips say which KGs have a node (*In babel · prokn · …*) and which state a relationship.
  A merged relationship shows at most *limit per type* neighbors, taken from the KGs in turn;
  its total adds up the KGs. Blank nodes stay in their own KG. A merged neighborhood first asks
  every KG whether it has the identifier (two count requests per KG, cached), so it takes a few
  seconds.
- **Several KGs side by side** (*Merge: Off*): a neighborhood includes the center's IRI as it
  appears in other KGs, linked by SAME_AS (e.g. CFTR in rdkg → babel, identifier-mappings,
  ubergraph). Expanding those nodes continues in their KG. Colors show the class (Disease is the
  same color in every KG), fill patterns the KG (the KG you started in is solid).
- **Class names**: a class named by an identifier (`EFO_0000651`, `BAO_0003059`) is shown by
  its label (*phenotype*) in the menus, the legend and tooltips, which
  also give the identifier. The label is the one a KG that has the class gives it, else
  ubergraph's or another KG's (babel), in any of its IRI forms, also as a CURIE (nikg's
  `mesh_D005842` is biobricks-mesh's *Geographic Locations*) (`class_names`). NAICS classes
  (sudokn, securechainkg) are named after fiokg's NAICS codes, with the code (*NAICS 332710:
  Machine Shops*; a code merged in 2017 by the code it is in), certification standards
  (`ISO9001`, `AS9100`, `NIST800171`, …) by their subject, a class with one member by that
  member's name (kwg-hazards' `BI00869`: *Trypanosomiasis (Human)*), and classes that no KG
  labels by the EBI Ontology Lookup Service (`SIO_010043`: *protein*; `KGF_ONTOLOGY_LOOKUP`). Filters keep the
  identifier (`label = EFO_0000651`). Classes still without a name keep their identifier.
- **Relationship names**: a relationship type that is an identifier (`NCIT:C41184`, `SIO_010078`,
  MeSH `D022001`, Wikidata `P403`) is shown by its name (*Indication*, *encodes*, *Focal Adhesions*,
  *mouth of the watercourse*) in the edge labels: its label in its KG
  or in any KG (in any of its IRI forms), else from the EBI Ontology Lookup Service (its
  properties, then its terms), else Wikidata for Wikidata properties. The predicates of all KGs
  are named once per session, in the background. The name is used everywhere the type is shown
  (tooltips, the filter menus, Connect's avoided relationships); only the Advanced filter text
  and the copy button keep the identifier.
- **Legend**: one chip per class on screen, with its count; click one to hide or show its nodes
  (with several KGs, a KG's name does that for all its classes). It takes one line; *+N ▾* shows
  the rest. **Trim branches** is the ✂ toggle in the zoom bar, after *Redraw*.
- **Status line**: shown above a neighborhood graph only when there is something to say: how many
  relationships match a filter, neighbors hidden via the legend, trimmed branches, relationships a
  filter could not check, warnings, errors and what is loading. Otherwise it takes no room.
- **Full screen** is compact: the graph takes all the height below the status line, the filter
  and the legend. The search rows appear above them while nodes are picked to connect
  (Shift-click), with *+ Add node* and *Connect*. Claude's message box floats over the bottom of the graph (pan or zoom to see
  what is under it); tooltips stay above the graph's lower edge. The side that the host covers
  (`safeAreaInsets`, e.g. next to the conversation in Claude's side panel) is kept clear.
- **Filters** run on the server over the data read from KGF: `label = Disease`,
  `not type = biolink:subclass_of`, `name contains fibrosis`, `node.value > 40`,
  `year >= 2020 and source = PLACES`. Properties are a neighbor's literal values, named by the
  predicate's local name or CURIE; values that look like numbers compare as numbers. Conditions
  on a relationship's own properties (from reification statements) work too:
  `edge.log2fc > 1 and edge.adj_p_value < 0.05`. A filter is applied to all of a node's
  relationships, up to 50,000 (the smallest relationship types first, each at least its first
  1000): at a larger hub, the status line says how many it checked (*filter checked 50,000 of
  121,784 relationships*). Where the properties of a relationship cannot be read (both its
  nodes are hubs with too many statements), conditions on them are not checked: it is kept, and
  the status line tells how many were. The menu lists only the properties of the relationships
  and neighbors in the current graph (with those of expanded nodes).
  In the filter builder, each further condition is combined with
  **and** or **or**. An *or* condition is an alternative to the one above it (and is indented);
  alternatives are combined first: `label = Protein`, or `label = Drug`, and `name contains x`
  is `(label = Protein or label = Drug) and name contains x`. *Advanced…* shows the filter as
  text, which takes any other combination (Enter applies it); *Use menus* turns the text back
  into rows when the menus can show it (no `not`, no *and* inside an *or*, comparisons the menus
  offer), and otherwise says why, switching only on a second click. A node whose class lacks a property passes a comparison on it, also as one side
  of an *or*: `label = Drug or node.value > 40` keeps every node whose class has no `value`.
  **node label** lists the classes of the
  neighbors read (25 per relationship type, or all with a filter (up to 50,000), also those the
  filter leaves out); in a connecting graph, those on its paths; in a node list, those of its
  nodes. They are class names without a KG (`Gene`, not `rdkg|Gene`), which match in every KG.
  **Other…** takes any class.
- **Definitions** in the tooltips: a node's definition, its class's name and definition (an
  opaque class such as `NCIT_C61154` reads *Metabolite: Any substance involved in metabolism…*)
  and, on a relationship, its predicate's (`RO:0003308` → *correlated with condition: …*). They
  come from KGF's labels endpoint asked for definition predicates (`IAO:0000115`,
  `skos:definition`, `dcterms:description`, `schema:description`, `rdfs:comment`, …): from the
  node's own KG first, else from ubergraph, which defines the OBO ontologies (MONDO, HP, GO,
  CHEBI, NCIT, RO, …; not DOID or EFO). Hover a definition for all of it and where it is from.
- **Counts** in a relationship's tooltip: how many relationships of its type and direction its
  node shows, of how many (*Outgoing from OSD-48: 24 of 35 shown*; with a filter, of how many
  match it, then of all), for the center and for an expanded node it belongs to.
- **Back** (← in the graph's top-left corner) undoes one step at a time: expanding or collapsing a node, *+N more*, a filter, *Merge*,
  avoiding a node or relationship type, re-centering, picking nodes and Connect. The earlier graph
  is shown as it was, without loading it again; while something loads, Back cancels it. From the
  first graph, Back returns to the search results. Zooming, dragging, *Redraw*, spacing, *Trim
  branches* and the legend's toggles are not steps.
- **Forward** (→ next to Back, shown once Back was used) redoes what Back undid, step by step, as a browser's Forward does: the view Back
  left is shown again as it was (from the search results, *Forward to …* next to *+ Add node*). A
  new step after Back (expanding a node, a filter, …) ends what Forward can redo. **Alt+←** and
  **Alt+→** are Back and Forward (not while typing in a text field that has text).
- **Copy** an IRI with the button after it in a tooltip (a relationship's copies its predicate
  IRI), or with ⌘C / Ctrl+C while a node's tooltip shows.
- **Connect** links the picked nodes by their shortest paths: as a Steiner tree, or all shortest
  paths between every pair (see [Connecting nodes](#connecting-nodes)).

### Asking about the graph in the chat

The panel tells Claude what it shows, so a follow-up question such as *what do these metabolites
have in common?* or *why is CFTR linked to this drug?* is about the graph on screen. Whenever the
graph changes (about a second after the last change), the page describes the drawn graph as text:
the kind of view (a node's neighborhood, the graph connecting picked nodes, a node list), the merge
mode, filter, hidden classes and trimmed branches, then each drawn node (name, class, KGs, node id;
the center, picked and expanded ones marked) and each relationship (`n2 -biolink:related_to-> n1`;
`n1 = n3` for SAME_AS). At most 300 nodes and 600 relationships are listed. The description goes:

- to the host as model context (MCP Apps `ui/update-model-context`), if the host accepts it: the
  model then sees the current graph with the user's next message;
- to the server (`share_view`, a tool only the panel can call), where `explorer_view` gives it to
  the model. It is kept in a file (`~/Library/Caches/mcp-kgf-navigator/explorer-view.json` on
  macOS, else `~/.cache/mcp-kgf-navigator/`; `KGF_STATE_DIR` sets the folder), not in memory:
  Claude Desktop runs the extension in more than one process, and the panel's calls and the
  chat's can reach different ones. The last panel to change its graph wins. The server's instructions tell Claude to call it when the user asks about *this
  graph*. A hosted server (`--transport http`) has neither tool, since it cannot tell whose panel
  shared a view; there only the host's model context carries it;
- to the clipboard, with the copy button in the graph's toolbar: paste it into any chat (also in
  the browser version below).

**Ask Claude**, the box under the graph, sends a question about it to the chat as your message
(MCP Apps `ui/message`): the panel first passes the graph's latest description as above, then
posts the question with a note that it was asked in the panel about the graph it shows (and that
`explorer_view` has it). If neither the host takes model context nor the server has
`explorer_view`, the message carries the description itself. The box only shows where the host
accepts messages from the panel (not in the browser version).

### In a browser, without Claude

```bash
uv run mcp-kgf-navigator --transport web        # http://127.0.0.1:8765/
```

serves the same explorer page in a small host page that speaks the MCP Apps protocol and runs the
page's tool calls on this server in-process. URL parameters go to `node_search_force_ui`:
`/?kg=rdkg&label=Gene&text=CFTR`, or `/?kg=rdkg&identifier=MONDO:0009061` to open a neighborhood.
This is also how the explorer was tested, and a way to use it where an MCP client does not show
MCP Apps panels.

## Connecting nodes

`steiner_tree` runs a **bidirectional breadth-first search** over KGF: each level of each side is
one bind-join request per direction (KGF evaluates a triple pattern for up to 1000 bindings at
once), so a 4-hop search between two nodes takes a handful of requests. Within one KG the two
sides meet at any node; **across KGs** each side searches its own KG and they meet at an IRI both
have reached, which counts as one SAME_AS relationship (e.g. CFTR in rdkg → a disease → the HP
asthma phenotype, = HP asthma in ubergraph). With more than two nodes, a minimum spanning tree over
the pairwise shortest-path lengths picks the links (Kou–Markowsky–Berman): the most compact
subgraph, in which a pair joined through the other nodes is not drawn. With `all_pairs` (Connect's
*All shortest paths* option) every pair that has a path is drawn instead, to see how each pair is
related; it costs no extra search, since every pair is searched either way. All shortest paths of
a link are counted (`paths`) and drawn while the nodes in between stay within `max_nodes` (default
60), shared out over the links: each link's first path, then each one's second, and so on.

Limits: at most 2000 neighbors are read per node and 4000 nodes per search level, so paths
through hubs can be missed (`note` says so); `rdf:type` links are not followed; a reification
statement is one hop (its subject to its object), never a node on the path; conditions on
literal properties are not judged during the search (labels, names and predicates are).

## Setup, configuration and development

Other ways to run the server (Claude Code, a config file, a hosted server), the extension's
settings, configuration variables (`KGF_…`), tests and the code layout are in
[docs/technical.md](docs/technical.md).

## Citation

If you use this software, please cite it:

> Rose, P. W. (2026). *mcp-kgf-navigator: An MCP server and interactive graph explorer for the OKN
> Knowledge Graph Fragments service* (Version 0.2.2) [Computer software].
> <https://github.com/sbl-sdsc/mcp-kgf-navigator>

```bibtex
@software{rose2026mcpkgfnavigator,
  title   = {mcp-kgf-navigator: An MCP server and interactive graph explorer for the OKN Knowledge Graph Fragments service},
  author  = {Rose, Peter W.},
  year    = {2026},
  version = {0.2.2},
  url     = {https://github.com/sbl-sdsc/mcp-kgf-navigator}
}
```

## Funding

- **National Science Foundation** Award [#2333819](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2333819): "Proto-OKN Theme 1: Connecting Biomedical information on Earth and in Space via the SPOKE knowledge graph"
- **National Science Foundation** Award [#2535091](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2535091): "Proto-OKN Theme 2: OKN-Fabric"

## License

This project is licensed under the BSD 3-Clause License. See [LICENSE](LICENSE).
