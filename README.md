# mcp-kgf-navigator

An [MCP](https://modelcontextprotocol.io) server and interactive graph explorer for the
**OKN Knowledge Graph Fragments (KGF)** service at <https://apps.okn.us/kgf>: more than 50 public RDF
knowledge graphs, in biomedicine, chemicals and toxicology, environment and geography, and social
science, served as triple-pattern fragments.

The knowledge graphs come from the **Open Knowledge Network (OKN)**: a publicly accessible,
interconnected set of data repositories and knowledge graphs, meant as shared infrastructure for
data-driven and AI-based research. Its prototype, [Proto-OKN](https://www.proto-okn.net/), is a
National Science Foundation program supported by NASA, NIH, the National Institute of Justice, NOAA
and the U.S. Geological Survey. Its research teams build knowledge graphs in areas such as health,
space, the environment, criminal justice and supply chains, and the
[OKN registry](https://registry.okn.us/registry/) describes each graph. The KGF Navigator lets you
search these graphs, see how their contents are connected, and ask Claude about what you find,
without writing queries.

> **Work in progress:** this project is in early development. Tools, the KGF Navigator and these
> instructions may change without notice.

## Example: which genes change in space?

NASA's GeneLab study **OSD-48** compares mice flown on the SpaceX-4 mission with mice on the ground.
Here the navigator shows the study (yellow) with its mission (blue), its species (teal) and the four
gene expression assays that compare space flight with ground control (orange). One assay is expanded
to the mouse liver genes it measured (green). The filter keeps the 282 genes whose activity changed
strongly and reliably, and the graph shows the 10 with the lowest adjusted p-values.

<img src="docs/images/kgf-navigator-space-example.png" alt="The KGF Navigator in a Claude chat: the knowledge graph, node label and search menus, a filter on the relationships, and the neighborhood graph of the GeneLab study OSD-48 with the Ask Claude box below it" width="600">

*The navigator in a Claude chat: the search and filter at the top, the graph below them, and a box to
ask Claude about the graph.*

▶ **[Video transcript of this figure](https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=space)**

## Video tutorials

15 short videos, 1 to 2½ minutes each, teach the navigator step by step, including everything used in
the example above: searching, expanding, filtering and asking Claude. Click a title page to
open its video.

### Level 1: Basics

<p>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=01"><img src="docs/images/tutorial-titles/KGF-Navigator-01-Your-first-graph.png" alt="Play tutorial 1: Your first graph" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=02"><img src="docs/images/tutorial-titles/KGF-Navigator-02-Finding-the-right-node.png" alt="Play tutorial 2: Finding the right node" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=03"><img src="docs/images/tutorial-titles/KGF-Navigator-03-Growing-the-graph.png" alt="Play tutorial 3: Growing the graph" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=04"><img src="docs/images/tutorial-titles/KGF-Navigator-04-What-is-in-this-graph.png" alt="Play tutorial 4: What is in this graph?" width="265"></a>
</p>

### Level 2: Layout and view

<p>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=05"><img src="docs/images/tutorial-titles/KGF-Navigator-05-Tidying-the-layout.png" alt="Play tutorial 5: Tidying the layout" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=06"><img src="docs/images/tutorial-titles/KGF-Navigator-06-Full-screen.png" alt="Play tutorial 6: Full screen" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=07"><img src="docs/images/tutorial-titles/KGF-Navigator-07-The-layered-layout.png" alt="Play tutorial 7: The layered layout" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=08"><img src="docs/images/tutorial-titles/KGF-Navigator-08-Decluttering.png" alt="Play tutorial 8: Decluttering" width="265"></a>
</p>

### Level 3: Filter, merge, connect

<p>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=09"><img src="docs/images/tutorial-titles/KGF-Navigator-09-Filter-by-class-name-and-type.png" alt="Play tutorial 9: Filter by class, name and type" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=10"><img src="docs/images/tutorial-titles/KGF-Navigator-10-Filter-by-properties.png" alt="Play tutorial 10: Filter by properties" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=11"><img src="docs/images/tutorial-titles/KGF-Navigator-11-Filter-one-node-or-relationship-type.png" alt="Play tutorial 11: Filter one node or relationship type" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=12"><img src="docs/images/tutorial-titles/KGF-Navigator-12-Merge-across-knowledge-graphs.png" alt="Play tutorial 12: Merge across knowledge graphs" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=13"><img src="docs/images/tutorial-titles/KGF-Navigator-13-Connect-nodes.png" alt="Play tutorial 13: Connect nodes" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=14"><img src="docs/images/tutorial-titles/KGF-Navigator-14-Ranked-connections.png" alt="Play tutorial 14: Ranked connections" width="265"></a>
<a href="https://sbl-sdsc.github.io/mcp-kgf-navigator/watch.html?v=15"><img src="docs/images/tutorial-titles/KGF-Navigator-15-Ask-Claude-about-your-graph.png" alt="Play tutorial 15: Ask Claude about your graph" width="265"></a>
</p>

## Install: Claude Desktop bundle

1. **Download** the [Claude Desktop bundle (.mcpb)](dist/mcp-kgf-navigator-0.5.0.mcpb) (about 0.6 MB).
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
7. **Open the KGF Navigator** in that chat, in either of two ways:
   - **Start with the search box:** ask **"Open the KGF Navigator"**. It opens with a
     search box; type at least 3 characters and click a match to see its neighborhood.
   - **Start with a node:** ask for it by name, e.g. **"Show the neighborhood of cystic fibrosis in
     rdkg"**. The KGF Navigator then opens with that node's neighborhood graph.

   If the KGF Navigator doesn't appear, click ↻ (**Retry**) below Claude's reply to load it again.

> **If Claude says the navigator's tools "dropped out" of the chat, or that your computer is asleep
> or offline:** the chat lost its link to the tools on your computer; your computer, the navigator
> and the knowledge graphs are fine, and ↻ (**Retry**) below Claude's reply brings the tools back.
> The server asks Claude to retry once by itself, and otherwise to tell you this. Installing a new
> `.mcpb` makes Claude Desktop restart all local MCP servers, so wait about 15 seconds after an
> install before asking.

If some tools are missing in a chat, check that they are switched on: in Claude Desktop, under
**Plugins** in the left sidebar → **KGF Knowledge Graph Navigator**, or in the chat's tools menu.

Other ways to run it: Claude Code and a hosted server in the [technical details](docs/technical.md),
and the KGF Navigator in a web browser, without Claude, in
[In a browser, without Claude](#in-a-browser-without-claude).

## Updating

Download the newer bundle and double-click it: Claude Desktop replaces the installed version and keeps
your settings. Then quit and reopen Claude Desktop. If a new tool shows as unavailable or asks for
permission, set it to **Always allow** as in step 4. To remove the navigator, click **Uninstall** on
its page (**Plugins** in the left sidebar → **KGF Knowledge Graph Navigator**).

## How RDF maps onto the KGF Navigator

| KGF Navigator | KGF / RDF |
|---|---|
| knowledge graph (KG) | a KGF dataset (`rdkg`, `spoke-okn`, `ubergraph`, …) |
| node | an IRI (or blank node) of a KG; id `kg\|iri`, e.g. `rdkg\|http://identifiers.org/ncbigene/1080` |
| node label | its most specific `rdf:type` in that KG (the class with the fewest entities), by local name: `Gene`. Untyped nodes are `Resource` |
| node name | its label from the service (rdfs:label, skos:prefLabel, …), else its CURIE |
| relationship | a triple whose object is an IRI; its type is the predicate as a CURIE (`biolink:has_phenotype`) or local name |
| node properties | triples with literal objects (`rdfs:label`, `biolink:id`, `value`, …) |
| merged node | the same identifier in several KGs, as one node (id `*\|iri`, with the `kgs` that have it): its neighbors are those of every KG that has it (*Merge: Same ID*), and the identifiers the KGs link to it by `skos:exactMatch` (unless babel says they differ). With *Equivalent IDs*, also the identifiers babel puts in one clique, and those in no clique that a KG links to one by `skos:exactMatch` |
| SAME_AS | the same IRI in two KGs, when they are not merged: the same thing, so the KGF Navigator links them |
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
| `autocomplete(label, text, kg?, limit?, equivalents?, merge_kgs?)` | Nodes of one class (or `*`, any class) of one KG, of all of them (no `kg`, or `*`), or of a group (`*Biomedical`; with several KGs, each suggestion has the `kgs` it was found in), whose name matches: KGF's word search, plus prefix completion for a partly typed word (`CFT` → CFTR, `cystic fib` → cystic fibrosis), ranked exact → prefix → contains, each named by its `skos:prefLabel` where its KG has one (a match in another label says so; matches of one node in several KGs take a KG's `skos:prefLabel`, else a name that is not just the identifier, else the name most give); apostrophes are ignored (`Alzheimer's` also searches `Alzheimers`, which KGF reads as a form of `Alzheimer`, so both find *Alzheimer disease* as well as *Alzheimer's disease*). Nodes with exactly the same name (CFTR in 400 species) say which other KGs have them (`also_in`, shown as *Also in …*; the matches themselves are all from the KG searched) and the ones other KGs use come first, then by identifier with numbers compared as numbers (`NCBIGene:1080` first). Publications (`biolink:Publication` by type or `biolink:category`: babel's 39.7 million PubMed articles) are left out unless that is the class searched. Empty text lists a class of fewer than 100 nodes. Each suggestion has its `species` where it can be told: from an Ensembl id (`ENSBTAG…` → *Bos taurus*), a taxon property of the node (`biolink:in_taxon`, RO_0002162, `up:organism`, …; broad taxa such as *root* are left out), or an Ensembl id in its babel clique. In a search of several KGs, matches are grouped as the merge mode would show them: with `merge_kgs` (*Same ID*), matches that a KG links by `skos:exactMatch`, `owl:sameAs` or `owl:equivalentClass` (prokn's *Rhabdomyolysis_HP:0003201* = HP:0003201) are one suggestion with the others as `equivalents` and all their `kgs`; with `equivalents` (*Equivalent IDs*) so are those babel says are one identifier (NCBIGene:348 = ENSG00000130203), each suggestion lists the KG nodes it stands for as `members` (`kg`, `identifier`, `curie`, `label`), and what only babel has is left out unless nothing else matches as well. The others list each other as `same_as` (*Same as … (listed separately)*); with *Off*, both kinds do. |
| `node_neighborhood(kg+identifier \| node_id, limit_per_type?, filter?, merge_kgs?, rank_by?)` | A node and its first neighbors as a graph: per predicate and direction the true `total` and how many are `shown` (default 25, max 200), the center's literal properties, label colors and filterable properties, and the same identifier in the other KGs, in any of its IRI forms (SAME_AS; NCBIGene:348 from digcfdekg finds rdkg's `identifiers.org/ncbigene/348` too). With `merge_kgs` (or a merged id `*\|iri`): the node in every KG that has its identifier as one graph, nodes merged by identifier (any of its IRI forms, and those the KGs link by `skos:exactMatch` unless babel says they differ), relationships with the `kgs` that state them, no SAME_AS; `merge_equivalents` also merges babel's equivalent identifiers, and the identifiers babel does not know that a KG links to them by `skos:exactMatch`. |
| `node_properties(node_ids)` | Literal properties of up to 100 nodes, their classes, counts of their outgoing links per type, the node's definition and its main class's name and definition (the KGF Navigator's tooltips). |
| `class_names()` | Readable names of the classes that are named by an identifier (`EFO_0000651`: phenotype), from the label a KG that has the class gives it, else ubergraph's or another KG's; NAICS codes from fiokg, certification standards from a built-in list, other classes from the EBI Ontology Lookup Service. |
| `relationship_properties(node_ids?, labels?)` | The relationship types with properties of their own that up to 1000 nodes (`kg\|iri`) have, or nodes of up to 100 classes (`kg\|label`) can have, with these properties (from a sample of each KG's reification statements). |
| `definitions(iris, kg?)` | Names and definitions of up to 100 IRIs or CURIEs (nodes, classes, predicates: `RO:0002200`, `biolink:has_gene`): from `kg`, else from ubergraph (`KGF_DEFINITION_KGS`). |
| `node_list(nodes? , node_ids?, filter?, include_same_as?, merge_kgs?)` | Up to 1000 given nodes (ids, `{kg, identifier}` or `{kg, label, name}`) and every relationship among them, with SAME_AS links between the same IRI in different KGs (merged into one node with `merge_kgs` / `merge_equivalents`). |
| `steiner_tree(node_ids?, nodes?, max_hops?, filter?, max_nodes?, avoid_nodes?, avoid_types?, merge_kgs?, merge_equivalents?, all_pairs?)` | Connects 2–10 nodes by their shortest paths (up to `max_hops`, default 4, max 6), **also across KGs**, in one of two ways (the KGF Navigator's Connect menu): a **Steiner tree**, the fewest relationships that join all the nodes, or, with `all_pairs`, **all shortest paths** between every pair of nodes. Either way, each link shows all its shortest paths (counted in `paths`), drawn while the nodes in between stay within `max_nodes` (default 60); see [Connecting nodes](#connecting-nodes). |
| `ranked_paths(source, target, max_hops?, damping?, paths_shown?, avoid_nodes?, avoid_types?)` | Ranks how two nodes of one KG are connected by **degree-weighted path counts** (DWPC, as in Hetionet / Project Rephetio): every path of up to `max_hops` (default 3) relationships, grouped by metapath (the classes along it and its predicates and directions), each path scored by the degrees of its nodes so that paths through hubs count little. Returns the metapaths, best first, and the best paths as a graph; see [Ranked paths and propagation](#ranked-paths-and-propagation). |
| `nearest_members(source, members, max_hops?, limit?, avoid_nodes?, avoid_types?, follow_types?, prune_hub_types?)` | The nodes of a **set** nearest to one node of the same KG, with the shortest paths to them: *which drugs are closest to this gene*, rather than the path to one chosen drug. `members` is `{label, text?}`: the nodes of that class (`kg\|label` names its KG), with `text` only those whose name matches it. A breadth-first search in any direction stops at the first distance that reaches the set, so every member at that distance is found (`at_distance`) and the best `limit` (default 20) are drawn, ranked by **degree-weighted path count** (`score`), which tells the specific members from those hanging off a well connected node. `follow_types` searches **along a route** (those predicates only); without one, a predicate that makes up most of a level is not searched through and is reported in `types_skipped`. |
| `network_propagation(seeds, seeds_b?, restart?, epsilon?, limit?, avoid_nodes?, avoid_types?, degree_normalized?)` | **Random walk with restart** from seed nodes of one KG (and from `seeds_b`): the nodes most tied to both sides, each with its main channel back to a seed of each side. |
| `node_second_neighbors(center_id, neighbor_ids, limit_per_neighbor?, filter?, merge_kgs?, merge_equivalents?, merged_parts?)` | Up to 5 (1–20) neighbors of each of up to 500 first neighbors, to extend a neighborhood one hop further (the KGF Navigator's *Expand two levels*), with each relationship's `first_neighbor` and per first neighbor its `degree` and how many were `shown`. |
| `node_search_force_ui(kg?, label?, text?, identifier?, filter?)` | **The KGF Navigator** (MCP Apps): pick a KG and class, type, click a match to see its neighborhood. |
| `node_list_ui(nodes?, node_ids?, filter?, title?)` | Shows a set of nodes in the KGF Navigator; the model gets a short summary only. |
| `schema_ui(kg?)` | **The Schema Explorer**: shows a KG's classes and how they are connected, as a graph, a matrix and a table, and which of its classes are also in other KGs (see [The Schema Explorer](#the-schema-explorer)); the model gets a short summary. Without `kg`, the user picks one in the panel. |
| `explorer_view()` | What the KGF Navigator panel shows now, as text: the schema (in the Schema Explorer), or the kind of graph, merge mode and filter, and each drawn node (name, class, KGs, node id) and relationship. The panel updates it whenever its graph changes, so the user can ask about the graph in the chat (see *Asking about the graph in the chat*). Local server only. |

## The KGF Navigator

The KGF Navigator draws a node's neighborhood in a force layout, with legend toggles, expand on click,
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
  A search of all KGs takes about 2-4 seconds (longer just after the start).
- **One match per thing.** In a search of all KGs or a group's, a thing is listed once, whatever its
  identifiers: *Atorvastatin · Drug · in rdkg, prokn, ubergraph · 10 identifiers*, with the KGs the
  search found it in (others may have it too). It opens as one node with its neighbors from all KGs
  (*Merge: Equivalent IDs*), at first up to 5 per relationship type; *+N more* loads more. Click
  *10 identifiers* to see which KG has which, and a KG there to open only that node, for example
  if babel or a KG's link joined two different things. An identifier is shown next to the name only to tell apart matches of the same name.
  babel only helps to find things: its synonyms lead to the nodes of the other KGs, and what only
  babel has is listed when nothing else matches as well. Forms of a drug, such as its calcium salt,
  are things of their own.
- **Ontologies and mappings are hidden at first.** ubergraph, babel, identifier-mappings and wikidata
  (if the service has it) hold ontology terms or identifier mappings, not data (`REFERENCE_KGS` in
  `kg_groups.py`). Neighbors that only they have are not drawn; *Show 37 from ubergraph* above the
  graph shows them, and stays on for the next graphs. In a search of several KGs, matches that only they have are folded at the end
  of the list (*2 more only in ubergraph*). Nodes that another KG has too are always drawn, and so are
  nodes you open, pick or list, the paths Connect finds, and an ubergraph node's own neighbors in ubergraph.
- **Enter** opens the best match (marked ↵), also before the matches are shown.
- **An example**: while the search box is empty and one KG and class are chosen, the line below it
  offers a node to click (*Try an example: DNM1L*), for users who do not know what to search for;
  its graph opens as if it had been found. It comes from the KG (of a random sample of 300 members
  of the class, the one with the most triples, up to 1,000, that has a readable name).
- **Order of the matches**: exact names come first; among similar matches, nodes found in more KGs do, and then the KGs take
  turns, so that a large one (babel) does not fill the list. KGs that fail or take more than 10
  seconds are skipped, and the status line says how many (its tooltip says which).
- **Connect with nodes in several KGs** (picked in a search of all KGs, or merged): it tries up to
  6 of the KGs that at least two of the nodes are in, those with the most nodes first and babel
  last, and shows the result with the fewest separate groups, then the fewest relationships. A
  node picked in one KG stays in that KG.
- **Merge** (the menu after the filter's buttons) is *Equivalent IDs* for what you find in a search of
  several KGs, and *Off* (one node per KG, joined by SAME_AS links) for what you find in one KG. A
  mode you choose stays, also for new searches and graphs (Back undoes choosing it).
  - *Same ID*: an identifier that several KGs have is one node, and its
    neighborhood is the union of its neighborhoods in all of them, e.g. asthma (MONDO:0004979)
    from babel, biomarkerkg, gene-expression-atlas-okn, nde, prokn, rdkg and ubergraph at once.
    An identifier's IRI forms count as one: KGs write NCBIGene:1080 as
    `http://identifiers.org/ncbigene/1080` (babel, rdkg, ubergraph),
    `https://www.ncbi.nlm.nih.gov/gene/1080` (prokn, gene-expression-atlas-okn),
    `http://www.ncbi.nlm.nih.gov/gene/1080` (spoke-okn, spoke-genelab, digcfdekg) or
    `https://identifiers.org/ncbigene/1080` (biobricks-aopwiki); Ensembl (`https://www.ensembl.org/id/…`
    in prokn), MeSH, UMLS, CHEBI, UniProt, MedGen, SNOMED, ICD-10, ChEMBL, PubChem and DrugCentral vary too (`IRI_FORMS` in `terms.py` rewrites them to babel's form).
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
  Changing *Merge* keeps the nodes you expanded: they are expanded again, from the center outward.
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
- **One label per type at busy nodes**: zoomed in far enough for relationship names, a type that
  four or more lines of one node share is written once, on an arc just outside the node's circle
  over those lines, on a band in the color of the nodes they lead to; its lines then lose their own
  labels. Types with fewer lines keep their labels, and a type with no room on the arcs keeps them too.
- **Columns** (the icon with boxes branching to the right in the zoom bar, after *Redraw*) lays the
  graph out left to right in layers: a column for each step away from the node it starts at, with
  its classes named above it and the names beside the circles; the nodes of a column are ordered so
  that few lines cross. It needs levels: *Nearest members*, *Connect* between exactly two nodes, or
  a neighborhood in which something has been expanded (counted from the center); its tooltip says
  why while it is greyed out. The *Spacing* slider lays the columns out again; *Redraw* or the
  button again switches it off.
- **Legend**: one chip per class on screen, with its count; click one to hide or show its nodes
  (with several KGs, a KG's name does that for all its classes). It takes one line; *+N ▾* shows
  the rest. *Relationships ▾* at its right end lists the relationship types on screen, with their
  counts: uncheck a type to hide its relationships and the nodes only they link (in a connecting
  graph, the picked nodes stay), or click *only* next to one to keep just that type. The button
  says how many types are hidden; they stay hidden while you navigate. **Trim branches** is the ✂
  toggle in the zoom bar, after *Redraw*.
- **Symbols**: a node with a symbol in its KG (the genes of spoke-genelab, whose names there are
  descriptions) shows it in its circle; its tooltip has the name too.
- **Best neighbors first**: when a relationship type has more neighbors than are shown and its
  relationships have a number that says how good they are, the best are shown first, and the status
  line says so (*Top 25 of 18,565 MEASURED_DIFFERENTIAL_EXPRESSION_ASmMG by adj_p_value*). A score or confidence is
  preferred, then a p-value, an effect size, and a count of evidence (found by name, and on at
  least half of the node's relationships; equal values are ordered by the next kind). The property is a menu
  to rank by another number, for expanded nodes too. *Load more* keeps the ones shown and adds the
  next best. Otherwise the ones shown are an arbitrary pick (*not ranked*): in KGs without
  numbers on relationships, for a node in more than 20,000 statements, or when the service does not
  answer within 10 seconds. Ranking adds about a second to the first look at a node, about five for one
  with 18,000 relationships. *Expand two levels* does not rank the second level.
- **Neighbor totals**: while some of the center's neighbors are not drawn, the panel counts all
  of them by class in the background (those the filter keeps; an app-only
  `explorer_neighbor_counts` tool). A legend chip's tooltip then says how many of that class's
  neighbors are drawn (*25 of the 226 SequenceVariant neighbors of cystic fibrosis are drawn*), and
  the *+N more* chip's tooltip lists the neighbors not drawn by class, the most first. Not for a
  node with more than 20,000 relationships, nor with a filter on properties other than names and
  identifiers.
- **Tooltips** stay while the pointer moves into them: **show all** at the bottom expands one in
  place to every property with its full value, in a list that scrolls, and *Copy CSV* copies them
  as `property,value` rows (list items separated by `;`). P over a node opens its tooltip
  expanded; moving the pointer out of the tooltip or Esc closes it.
- **Load more**: when an expanded node's relationships were cut off, its tooltip says how many
  neighbors are not shown, with *Load more* (or press M over it), which doubles its limit per
  relationship type (10 → 20 → … → 200).
- **Expand two levels**: hovering a node shows **2** at the bottom of its rim; it, or the 2 key,
  expands the node two levels in one step: its neighbors, then up to 5 neighbors of each of those
  (on the center: of each drawn neighbor), which count as expanded (*Load more* in their tooltip,
  or M, loads all of them). It is one step for Back. A wide level is loaded in batches, and the
  graph fills in as each lands, with the status saying how many of the nodes have been expanded so
  far; if a batch fails, what came before it stays.
- **Picking a node twice**: picking a node that another row already holds makes that row glow, and
  the note says so.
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
  Picking a property shows what values it has (an app-only `explorer_property_values` tool):
  a property with up to 100 different short values gets a menu of them with = (*one of 4
  values…*; the tooltip has their counts), other text properties suggest their most common
  values as you type, and a number shows its range and median as the placeholder. The values are
  counted over the whole KG by KGF; a rare one that no node of the class has (a KG's description
  of its own property) is left out.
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
  paths between every pair (see [Connecting nodes](#connecting-nodes)); or ranks how they are
  connected: *Ranked paths (DWPC)* (two nodes) or *Propagation* (see [Ranked paths and
  propagation](#ranked-paths-and-propagation)); or, with *Nearest members*, links a node to a
  **set** instead of a second node.
- **Follow ▾** (next to the method, while a set is picked) turns the blind search into a
  **route**: tick the predicates to follow, read from the schema with their counts and grouped
  by KG, and only those are taken. That is how a node in a large neighborhood is reached at all.
  The picked ones show as *Following:* chips next to *Avoiding:*, and Back and Forward remember
  them.
- **A set instead of a node**: under the row being picked, *Or connect to a set:* offers *Any
  Drug*, and once text is typed also *Drug nodes matching “…”*. Clicking one puts a dashed set
  node in that row, with how many nodes it holds, and chooses *Nearest members*; Connect then
  draws the set's members nearest to the other node with the shortest paths to them, and the
  status line says how many of the set are that far (*5 of the 8,596 Disease nodes are 1
  relationship from CFTR, the nearest*); the tooltip lists them most specific first, with their
  paths and scores.

### The Schema Explorer

*Schema Explorer* (below the search box), or asking Claude to **"show the schema of rdkg"**, shows
what a knowledge graph contains: its classes and which are connected to which. Its menu switches to
another KG. Under the header are the KG's description (from the KGF catalog) and a **Website ↗**
link to the homepage its manifest names, when it has them.

- **Graph**: one circle per class, sized by its number of nodes, and one arrow per connected pair
  of classes, thicker for more relationships. An arrow is named by its relationship type, or by how
  many it has. Drag a class to move it, pinch or ⌘-scroll to zoom.
- **Matrix**: a heatmap of how many relationships go from the row's class to the column's; *Either
  direction* adds up both.
- **Table**: every connection with its count; *Copy CSV* also has the IRIs.
- **Crosswalks**: which classes are the same things as classes of other KGs (see
  [Crosswalks](#crosswalks)).
- **Hover** a class for its definition, its properties with their value types, and its connections;
  an arrow for its relationship types with their definitions and, where RDF statements give them,
  their properties. **Click** a class to search its nodes.
- **Find** narrows all three views to the classes and relationship types whose names contain the
  text, with the classes they are connected to.
- **Full screen**: the button at the top right of the graph, the matrix and the *All KGs* crosswalks.
  The heatmaps are then sized to fit the window, as far as their names stay readable.
- **Large schemas**: the graph and the matrix show the 40 largest classes, connected ones first (20
  when almost all are connected to each other); the menu next to *Find* changes that. At most the
  5,000 largest connections of a KG are read (only sawgraph has more).

Counts are the KGF service's and exact; a node with several classes counts under each of them. The
exception is marked ≈ and dashed: relationships that a KG states only by RDF statements (in oard-kg,
gene-expression-atlas-okn and nestkg) are estimated from a sample of up to 1,000 statements per
relationship type. Statement classes are not shown, as elsewhere in the KGF Navigator. babel and
identifier-mappings have no classes, so only their predicates are listed.

#### Crosswalks

The *Crosswalks* tab shows how the KGs connect: which classes of one have the same entities as which
classes of another, how many, and what says so. These are the ways in which the KGF Navigator joins nodes
of different KGs:

| Matched by | Meaning | In the graph |
|---|---|---|
| same identifier | both KGs use the same identifier, in any of its IRI forms | *Same-as* links; *Merge: Same ID* |
| links in … | a KG states that two identifiers are the same (`skos:exactMatch`, `owl:sameAs`, `owl:equivalentClass`), such as prokn, ubergraph or biobricks-aopwiki; *Wikidata (identifier-mappings)*: by way of a Wikidata item | *Merge: Same ID* |
| babel | babel lists both as identifiers of one thing | *Merge: Equivalent IDs* |

- **This KG** lists, for each other KG, the pairs of classes with the number of linked nodes and the
  share of each class's nodes that is; click a row for examples. *Find* narrows the list.
- **All KGs** is a heatmap of how many nodes each pair of KGs has in common; click a cell for the
  classes (listed beside it in a wide full screen), or a KG's name for all of its crosswalks.
  *Cluster view* puts similar KGs next to each other and outlines the groups they form: KGs are
  similar when they have nodes in common with the same KGs, each other included. A KG without an
  outline is in no group.

A node counts under its most specific class, and under the first way in the table that applies.
*(no class)* are nodes that a KG mentions without a class. The numbers were calculated beforehand and
come with the navigator. Most are estimates (≈), from up to 500 random nodes of each KG's 40 largest
classes, so rare matches and small classes of large schemas can be missing. The tab says when the
numbers are from, and which KGs have been updated since.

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

serves the same KGF Navigator page in a small host page that speaks the MCP Apps protocol and runs the
page's tool calls on this server in-process. URL parameters go to `node_search_force_ui`:
`/?kg=rdkg&label=Gene&text=CFTR`, or `/?kg=rdkg&identifier=MONDO:0009061` to open a neighborhood.
`/?schema=rdkg` opens the Schema Explorer on that KG.
This is also how the KGF Navigator was tested, and a way to use it where an MCP client does not show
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

## Ranked paths and propagation

Shortest paths are an Occam's-razor answer: they are drawn to hubs (a common phenotype, a broad
class) and tell one story. Connect's menu offers two rankings that are not, as in
mcp-neo4j-explorer. Both work within one KG: a merged node stands for its node in the first KG
that has all the picked nodes. Both use what Connect avoids (⊘), not the filter.

- **Ranked paths (DWPC)** (`ranked_paths`, two nodes): every path of up to 3 relationships
  between them is read (their neighbors, and their neighbors' neighbors on one side, by bind
  joins; up to 20,000 paths per length) and grouped by metapath: the classes of the nodes along it
  and its predicates and directions. A path's degree product multiplies, over its relationships,
  (degree of one end × degree of the other)^−0.4, where a degree counts the node's triples of that
  predicate and direction (the count endpoint, and at least the ones read, since a reified
  relationship is no direct triple); a metapath's DWPC is the sum over its paths. The 20 best
  paths are drawn, the best of each top kind among them; the status line names the best kind and
  its tooltip lists the best twelve. Unlike mcp-neo4j-explorer, it does not rank the target among all
  nodes the source reaches by a metapath (too many reads over KGF).
- **Propagation** (`network_propagation`): random walks with restart (personalized PageRank,
  restart 0.3) from the first picked nodes and from the last one, estimated by local pushes
  (Andersen–Chung–Lang) that read each node's neighbors when enough weight reaches it. A node's
  score is its visit probability by its degree, so hubs are not favored; each side's scores
  become percentiles, and nodes both sides reach are ranked by the lower one. The 25 best are
  drawn with both sides, linked to each through the walks' main channels (dashed nodes, not
  ranked themselves); the tooltip lists them with their percentile from each side. It stops after
  reading the neighbors of 20,000 nodes, 300,000 relationships or 60 seconds (a few seconds in a
  typical case).

- **Nearest members** (`nearest_members`): a breadth-first search in any direction from one node
  that stops at the first distance reaching the set (a class, optionally narrowed by name), so
  every member at that distance is found and none further away is. The members are ranked by
  **degree-weighted path count** (the weighting of DWPC, damping 0.4, the source's own degree
  left out): they routinely tie at the nearest distance with one shortest path each, so counting
  paths cannot order them, while the weighting puts a member on its own path above one hanging
  off a well connected node (for CFTR's nearest diseases it puts cystic fibrosis first). Where
  the members at that distance are few, their own neighbors are read so that their degrees count
  too. A predicate that holds most of a level is not searched through and is reported
  (`types_skipped`): one kind of link is often the whole neighborhood of a well studied node. A
  level that is merely large keeps all of its predicates and is cut by node instead. `Follow ▾`
  (`follow_types`) names the route instead, and then only those predicates are taken. It reads
  whole levels, so it stops after the neighbors of 20,000 nodes, 300,000 relationships or 60
  seconds; what it read is reported, and nodes it did not search through are counted. The node
  and the set must be in one KG.

The same limits as for Connect apply: at most 2000 neighbors are read per node, and `rdf:type`
links are not followed.

## Setup, configuration and development

Other ways to run the server (Claude Code, a config file, a hosted server), the extension's
settings, configuration variables (`KGF_…`), tests and the code layout are in
[docs/technical.md](docs/technical.md).

## Citation

If you use this software, please cite it:

> Rose, P. W. (2026). *mcp-kgf-navigator: An MCP server and interactive graph explorer for the OKN
> Knowledge Graph Fragments service* (Version 0.5.0) [Computer software].
> <https://github.com/sbl-sdsc/mcp-kgf-navigator>

```bibtex
@software{rose2026mcpkgfnavigator,
  title   = {mcp-kgf-navigator: An MCP server and interactive graph explorer for the OKN Knowledge Graph Fragments service},
  author  = {Rose, Peter W.},
  year    = {2026},
  version = {0.5.0},
  url     = {https://github.com/sbl-sdsc/mcp-kgf-navigator}
}
```

## Funding

- **National Science Foundation** Award [#2333819](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2333819): "Proto-OKN Theme 1: Connecting Biomedical information on Earth and in Space via the SPOKE knowledge graph"
- **National Science Foundation** Award [#2535091](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2535091): "Proto-OKN Theme 2: OKN-Fabric"

## License

This project is licensed under the BSD 3-Clause License. See [LICENSE](LICENSE).
