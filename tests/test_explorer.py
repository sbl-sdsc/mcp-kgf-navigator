"""The graph layer and Connect, against the in-memory KGF of conftest.py."""

import re

import pytest

from conftest import ASTHMA, BL, CF, DRUG, GENE, HP, RDF

EX_NS = "https://example.org/ns/"
from mcp_kgf_navigator.explorer import ExplorerError, match_kind
from mcp_kgf_navigator.paths import connect


async def test_menu_labels(ex):
    labels = await ex.menu_labels()
    keys = [e["key"] for e in labels]
    assert "kg1|*" in keys and "kg1|Disease" in keys and "kg2|Class" in keys
    assert next(e for e in labels if e["key"] == "kg1|Disease")["count"] == 2


def test_kg_groups():
    from mcp_kgf_navigator.kg_groups import KG_GROUPS, OTHER, by_group, group_of
    listed = [kg for kgs in KG_GROUPS.values() for kg in kgs]
    assert len(listed) == len(set(listed))  # each in one group
    assert list(KG_GROUPS)[-1] == OTHER and group_of("a-new-kg") == OTHER
    assert by_group(["a-new-kg", "scales", "sudokn", "ubergraph", "sawgraph", "babel"]) == \
        ["ubergraph", "babel", "sawgraph", "scales", "a-new-kg", "sudokn"]  # within a group as given


async def test_menu_groups_the_kgs(ex, monkeypatch):
    """The KGs of a group are together; each KG's first entry says which group it is in."""
    from mcp_kgf_navigator import kg_groups
    assert {e["group"] for e in await ex.menu_labels() if e["key"] in ("kg1|*", "kg2|*")} == {kg_groups.OTHER}
    monkeypatch.setitem(kg_groups._GROUP_OF, "kg2", "Biomedical")
    labels = await ex.menu_labels()
    assert labels[0]["key"] == "*|*" and "group" not in labels[0]
    groups = [(e["kg"], e["group"]) for e in labels if "group" in e]
    assert groups[0] == ("kg2", "Biomedical") and ("kg1", "Other") in groups[1:]


async def test_menu_offers_all_kgs_of_a_group(ex, monkeypatch):
    """A group of several KGs starts with an entry for all of them; not when it is the only group."""
    from mcp_kgf_navigator import kg_groups

    async def scopes():
        return [e["key"] for e in await ex.menu_labels() if e["kg"].startswith("*")]

    assert await scopes() == ["*|*"]
    monkeypatch.setitem(kg_groups._GROUP_OF, "kg2", "Social")
    assert await scopes() == ["*|*", "*Other|*"]  # Social has one KG
    monkeypatch.setitem(kg_groups._GROUP_OF, "kg1", "Social")
    labels = await ex.menu_labels()
    firsts = list(dict.fromkeys(e["kg"] for e in labels))
    assert firsts[:5] == ["*", "*Social", "kg1", "kg2", "*Other"] and "kg3" in firsts[5:]
    assert next(e for e in labels if e["kg"] == "*Social") == \
        {"label": labels[0]["label"], "key": "*Social|*", "kg": "*Social", "count": None, "group": "Social"}


async def test_autocomplete_in_a_group(ex, monkeypatch):
    """Only the group's KGs are searched, also for a class."""
    from mcp_kgf_navigator import kg_groups, server
    for kg in ("kg1", "kg2"):
        monkeypatch.setitem(kg_groups._GROUP_OF, kg, "Social")
    searched = set()
    search = ex.kgf.search

    async def recorded(ds, *args, **kwargs):
        searched.add(ds)
        return await search(ds, *args, **kwargs)

    monkeypatch.setattr(ex.kgf, "search", recorded)
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.autocomplete(None, "*Social|*", "CFTR")  # as the page asks; kg5 has it too
    assert searched == {"kg1", "kg2"} and r["kg"] == "*Social"
    assert [(s["identifier"], s["kgs"]) for s in r["suggestions"]] == [(GENE, ["kg1"])]
    r = await server.autocomplete(None, "Disease", "cystic fibrosis", kg="*social")  # in any case
    assert {k for s in r["suggestions"] for k in s["kgs"]} == {"kg1"}
    assert (await ex.autocomplete_all("*", "CFTR", 10))["suggestions"][0]["kgs"] == ["kg1", "kg5"]
    with pytest.raises(ExplorerError, match="Unknown group.*Biomedical"):
        await ex.autocomplete_all("*", "CFTR", 10, "*Nonsense")
    with pytest.raises(ExplorerError, match="No knowledge graph in use"):
        await ex.autocomplete_all("*", "CFTR", 10, "*Biomedical")


async def test_menu_names_the_kgs(ex, monkeypatch):
    """Each KG's first entry has its name; they sort by it, unless KGF_DATASETS gives the order."""
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer
    data = await ex.kgf.datasets()
    data["kg1"]["title"], data["kg2"]["title"] = "Zebra KG", "apple KG"

    async def datasets():
        return data

    monkeypatch.setattr(ex.kgf, "datasets", datasets)

    async def names(explorer):
        return [(e["kg"], e["title"]) for e in await explorer.menu_labels() if e["kg"] in ("kg1", "kg2") and "title" in e]

    assert await names(ex) == [("kg2", "apple KG"), ("kg1", "Zebra KG")]
    chosen = Explorer(Settings(datasets=["kg1", "kg2"]), kgf=ex.kgf)
    assert await names(chosen) == [("kg1", "Zebra KG"), ("kg2", "apple KG")]
    data["kg1"]["title"] = None
    assert ("kg1", "kg1") in await names(ex)  # without a name: its id


async def test_resolve_curie(ex):
    assert await ex.resolve("kg1", "MONDO:0009061") == CF
    assert await ex.resolve("kg1", "NCBIGene:1080") == GENE
    with pytest.raises(ExplorerError):
        await ex.resolve("kg1", "MONDO:9999999")


async def test_neighborhood(ex):
    nb = await ex.neighborhood("kg1", CF, 25, None)
    assert nb["center"]["label"] == "Disease" and nb["center"]["name"] == "cystic fibrosis"
    assert nb["center"]["properties"]["biolink:prevalence"] == 0.0004
    names = {n["name"] for n in nb["nodes"]}
    assert {"CFTR", "ivacaftor"} <= names
    types = {(r["type"], r["direction"]) for r in nb["relationships"]}
    assert ("biolink:related_to", "in") in types and ("biolink:treats", "in") in types
    # The same IRI in kg2: a SAME_AS link.
    same = [r for r in nb["relationships"] if r.get("same_as")]
    assert same and same[0]["neighbor_kgs"] == [("kg2", "Class"), ("kg5", "Resource")]
    assert any(e["type"] == "SAME_AS" and e["target"] == f"kg2|{CF}" for e in nb["edges"])
    assert "rdf:type" not in {e["type"] for e in nb["edges"]}


async def test_neighborhood_filter(ex):
    nb = await ex.neighborhood("kg1", CF, 25, "label = Drug", same_as=False)
    assert [n["name"] for n in nb["nodes"][1:]] == ["ivacaftor"]
    rel = next(r for r in nb["relationships"] if r["type"] == "biolink:related_to") if any(
        r["type"] == "biolink:related_to" for r in nb["relationships"]) else None
    assert rel is None  # no matching neighbors: the type is left out
    assert nb["unfiltered_total"] == 4  # related_to, treats, label, prevalence (rdf:type left out)


async def test_filter_labels(ex):
    # The classes a label filter can match: the same with and without a filter that leaves some
    # out, without the SAME_AS nodes' classes (never filtered), and each one matches.
    nb = await ex.neighborhood("kg1", CF, 25, None)
    assert nb["filter_labels"] == ["Drug", "Gene"]
    assert any(n["kg"] == "kg2" for n in nb["nodes"])
    filtered = await ex.neighborhood("kg1", CF, 25, "label = Drug")
    assert filtered["filter_labels"] == ["Drug", "Gene"]
    for label in nb["filter_labels"]:
        found = await ex.neighborhood("kg1", CF, 25, f'label = "{label}"', same_as=False)
        assert {n["label"] for n in found["nodes"][1:]} == {label}
    merged = await ex.merged_neighborhood(CF, 25, "label = Drug", first="kg1")
    assert {"Drug", "Gene"} <= set(merged["filter_labels"])


async def test_neighbor_label_counts(ex, monkeypatch):
    """All neighbors by label, as the neighborhood labels them, with the filter; none with a
    filter on properties, which are not read."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    nb = await ex.neighborhood("kg1", CF, 25, None, same_as=False)
    drawn: dict[str, int] = {}
    for n in nb["nodes"][1:]:
        drawn[n["label"]] = drawn.get(n["label"], 0) + 1
    assert (await ex.neighbor_label_counts("kg1", CF, None))["labels"] == drawn
    assert (await ex.neighbor_label_counts("kg1", CF, "label = Drug"))["labels"] == {"Drug": drawn["Drug"]}
    assert (await ex.neighbor_label_counts("kg1", DRUG, "prevalence > 0.01")) == {"filter_on_properties": True}
    r = await server.explorer_neighbor_counts(None, node_id=f"kg1|{CF}")
    assert r["node_id"] == f"kg1|{CF}" and r["labels"] == drawn


async def test_property_values(ex, monkeypatch):
    """An enumeration's values with their counts (all of them), a number's range; a rare value
    that no node of the class has is left out (a KG's description of its own property)."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    v = await ex.property_values("kg1", "node", "Disease", "biolink:prevalence")
    assert v["complete"] and v["few"] and v["every"] and v["distinct"] == 2
    assert sorted(x for x, _ in v["values"]) == ["0.0004", "0.08"]
    assert v["number"]["min"] == 0.0004 and v["number"]["max"] == 0.08
    assert (await ex.property_values("kg1", "node", "Drug", "biolink:prevalence")) == {"sampled": 0, "complete": True}
    with pytest.raises(ExplorerError, match="no property"):
        await ex.property_values("kg1", "node", "Disease", "nope")
    r = await server.explorer_property_values(None, scope="node", owner="Disease", name="biolink:prevalence", kg="kg1")
    assert r["few"]


async def test_neighborhood_property_filter(ex):
    nb = await ex.neighborhood("kg1", DRUG, 25, "prevalence > 0.01", same_as=False)
    assert {n["name"] for n in nb["nodes"][1:]} == {"asthma"}
    with pytest.raises(ExplorerError, match="Did you mean"):
        await ex.neighborhood("kg1", DRUG, 25, "prevalance > 0.01", same_as=False)


async def test_autocomplete(ex):
    r = await ex.autocomplete("kg1", "Disease", "asthma", 10)
    assert [s["identifier"] for s in r["suggestions"]] == [ASTHMA]
    assert r["suggestions"][0]["match"] == "exact"
    # A partly typed word: prefix completion through the terms endpoint.
    r = await ex.autocomplete("kg1", "*", "cyst", 10)
    assert r["suggestions"][0]["identifier"] == CF and r["suggestions"][0]["match"] == "prefix"
    # Class restriction.
    assert (await ex.autocomplete("kg1", "Gene", "asthma", 10))["suggestions"] == []
    # Small class listed in full.
    r = await ex.autocomplete("kg1", "Disease", "", 10)
    assert [s["name"] for s in r["suggestions"]] == ["asthma", "cystic fibrosis"]



async def test_autocomplete_ignores_apostrophes(ex, monkeypatch):
    # The KGF search takes "asthma's" as one word (no match) but reads "asthmas" as a form of
    # "asthma"; the explorer searches both spellings.
    fake, asked = ex.kgf.search, []

    async def search(ds, q, limit=20, predicate=None):
        asked.append(q)
        return await fake(ds, q if "'" in q or "\u2019" in q else re.sub(r"s\b", "", q), limit, predicate)

    monkeypatch.setattr(ex.kgf, "search", search)
    for typed in ("asthma's", "asthma\u2019s", "asthmas"):
        asked.clear()
        r = await ex.autocomplete("kg1", "Disease", typed, 10)
        assert [s["identifier"] for s in r["suggestions"]] == [ASTHMA], typed
        assert asked == ([typed, "asthmas"] if typed != "asthmas" else ["asthmas"])
    assert match_kind("Alzheimer's disease", "Alzheimers") == match_kind("Alzheimer\u2019s disease", "alzheimer's") == "prefix"
    assert match_kind("Alzheimers disease", "Alzheimer's disease") == "exact"

async def test_node_list(ex):
    data = await ex.node_list(None, [{"kg": "kg1", "identifier": "MONDO:0009061"}, {"kg": "kg1", "name": "ivacaftor"},
                                     {"kg": "kg2", "identifier": CF}, {"kg": "kg1", "identifier": "MONDO:1"}], None, None)
    assert data["listed"] == 3 and len(data["missing"]) == 1
    types = sorted(e["type"] for e in data["edges"])
    assert types == ["SAME_AS", "biolink:treats"]


async def test_connect_same_kg(ex):
    r = await connect(ex, [("kg1", GENE), ("kg1", ASTHMA)], max_hops=4)
    pair = r["pairs"][0]
    assert pair["length"] == 3 and pair["paths"] == 1
    assert pair["patterns"][0]["labels"] == ["Gene", "Disease", "Drug", "Disease"]
    assert len(r["groups"]) == 1


async def test_connect_tree_or_all_pairs(ex):
    # CFTR -related_to-> CF <-treats- ivacaftor -contraindicated_for-> asthma.
    nodes = [("kg1", GENE), ("kg1", DRUG), ("kg1", ASTHMA)]
    tree = await connect(ex, nodes, max_hops=4)
    # The tree joins drug-asthma (1) and gene-drug (2); gene-asthma (3) goes through them.
    assert [p["length"] for p in tree["pairs"]] == [1, 2] and not tree["all_pairs"]
    every = await connect(ex, nodes, max_hops=4, all_pairs=True)
    assert [p["length"] for p in every["pairs"]] == [1, 2, 3] and every["all_pairs"]
    assert {(p["a"], p["b"]) for p in every["pairs"]} == {(f"kg1|{a}", f"kg1|{b}") for a, b in
                                                          [(GENE, DRUG), (GENE, ASTHMA), (DRUG, ASTHMA)]}
    assert all(p["shown_paths"] == p["paths"] == 1 for p in every["pairs"])
    assert len(every["edges"]) == len(tree["edges"]) == 3  # the same relationships, shared by the pairs


async def test_label_filter_keeps_links_between_the_given_nodes(ex):
    # Connect does not filter the nodes it joins, so their direct relationship stays.
    for flt in ("label = Drug", "label != Drug", "name contains nothing"):
        r = await connect(ex, [("kg1", CF), ("kg1", GENE)], 2, flt)
        assert len(r["groups"]) == 1 and r["pairs"][0]["length"] == 1, flt
    # A node list with a label and a type condition.
    ids = [f"kg1|{CF}", f"kg1|{GENE}"]
    r = await ex.node_list(ids, None, None, "(label = Gene or label = Disease) and type = biolink:related_to")
    assert len(r["nodes"]) == 2 and len(r["edges"]) == 1


async def test_connect_across_kgs(ex):
    r = await connect(ex, [("kg1", GENE), ("kg2", HP)], max_hops=4)
    pair = r["pairs"][0]
    # CFTR -related_to-> CF (kg1) = CF (kg2) -RO_0002200-> HP: 3 relationships, one of them SAME_AS.
    assert pair["length"] == 3
    assert "SAME_AS" in pair["patterns"][0]["types"]
    assert r["kgs"] == ["kg1", "kg2"]


async def test_connect_respects_max_hops_and_avoid(ex):
    r = await connect(ex, [("kg1", GENE), ("kg1", ASTHMA)], max_hops=2)
    assert len(r["groups"]) == 2 and not r["pairs"]
    r = await connect(ex, [("kg1", GENE), ("kg1", ASTHMA)], max_hops=4, avoid_nodes=[f"kg1|{DRUG}"])
    assert len(r["groups"]) == 2


async def test_node_properties(ex):
    [node] = await ex.node_properties([f"kg1|{CF}"])
    assert node["labels"] == ["Disease"]
    assert node["properties"]["rdfs:label"] == "cystic fibrosis"


async def test_node_properties_full(ex, monkeypatch):
    """`full` (the tooltip's "show all"): values whole, without definitions."""
    from mcp_kgf_navigator import explorer, server
    monkeypatch.setattr(explorer, "TEXT_LIMIT", 5)
    [short] = await ex.node_properties([f"kg1|{CF}"])
    [whole] = await ex.node_properties([f"kg1|{CF}"], full=True)
    assert short["properties"]["rdfs:label"] == "cysti…"
    assert whole["properties"]["rdfs:label"] == "cystic fibrosis" and "definition" not in whole
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.explorer_node_properties(None, node_id=f"kg1|{CF}")
    assert r == {"id": f"kg1|{CF}", "properties": whole["properties"]}
    with pytest.raises(server.ToolError):
        await server.explorer_node_properties(None, node_id="kg1|http://example.org/nothing")


async def test_property_filter_with_many_links(ex):
    """Neighbors with many links must not crowd out the properties a filter needs."""
    from conftest import EX, STUDY
    bind = ex.kgf.bind

    async def capped(kg, pattern, var, values, labels=False, max_rows=20000, page=10000):
        return await bind(kg, pattern, var, values, labels=labels, max_rows=min(max_rows, 25), page=page)

    ex.kgf.bind = capped
    nb = await ex.neighborhood("kg4", STUDY, 25, 'measurement contains "methylation"', same_as=False)
    assert {n["identifier"] for n in nb["nodes"][1:]} == {f"{EX}assay0", f"{EX}assay2"}
    # Values that could not all be read are not judged (kept), never taken as missing.
    props = await ex.literal_props("kg4", [f"{EX}assay{i}" for i in range(3)])
    assert props[f"{EX}assay2"] is None


async def test_node_properties_of_a_node_with_many_links(ex):
    from conftest import EX
    [node] = await ex.node_properties([f"kg4|{EX}assay0"])
    assert node["properties"]["measurement"] == "DNA methylation profiling"
    assert node["outgoing"] == {"measured": 20}


async def test_filter_with_a_property_of_another_kg(ex):
    """Expanding a node of another KG keeps the graph's filter: a property only that other KG has
    applies to nothing here (no error); a name no KG has is still refused."""
    from conftest import CF
    nb = await ex.neighborhood("kg1", CF, 25, 'measurement contains "methylation"', same_as=False)
    assert {n["name"] for n in nb["nodes"][1:]} == {"CFTR", "ivacaftor"}
    with pytest.raises(ExplorerError, match="No property named 'measurment'"):
        await ex.neighborhood("kg1", CF, 25, 'measurment contains "methylation"', same_as=False)


async def test_definitions_from_the_kg_then_the_definition_kgs(ex):
    """A node's definition and its class's: from its own KG, else from the definition KGs."""
    from conftest import BL, IAO_DEF, RO_PHENOTYPE
    ex.settings.definition_kgs = ["kg2"]
    [node] = await ex.node_properties([f"kg1|{CF}"])
    assert node["definition"] == {"text": "A genetic disorder of the exocrine glands", "kg": "kg2",
                                  "predicate": ex.type_name(await ex.info("kg2"), IAO_DEF)}
    assert node["class"]["iri"] == BL + "Disease"
    assert node["class"]["definition"] == "A disorder of structure or function"  # defined in kg1
    defs = await ex.definitions("kg1", [RO_PHENOTYPE, GENE])
    assert defs[RO_PHENOTYPE]["name"] == "has phenotype" and defs[RO_PHENOTYPE]["source"]["kg"] == "kg2"
    assert "definition" not in defs.get(GENE, {})
    # Without definition KGs only the node's own KG is asked.
    ex.settings.definition_kgs = []
    assert "definition" not in (await ex.node_properties([f"kg1|{CF}"]))[0]


async def test_autocomplete_ranks_nodes_that_share_a_name(ex):
    """Nodes with the same name: the one other KGs have too comes first, and the list says where."""
    from conftest import ASTHMA_TWIN
    r = await ex.autocomplete("kg1", "*", "asthma", 10)
    got = [(s["identifier"], s.get("also_in")) for s in r["suggestions"]]
    assert got == [(ASTHMA, ["kg2"]), (ASTHMA_TWIN, [])]  # the publication titled "asthma" is left out


async def test_menu_starts_with_all_kgs(ex):
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer
    labels = await ex.menu_labels()
    assert (labels[0]["key"], labels[0]["kg"]) == ("*|*", "*")
    one = await Explorer(Settings(datasets=["kg1"]), kgf=ex.kgf).menu_labels()
    assert {e["kg"] for e in one} == {"kg1"}  # with one KG, there is nothing to choose


async def test_autocomplete_all_kgs(ex):
    """A node found in several KGs is one suggestion, first, under a KG that knows its class."""
    from conftest import ASTHMA_TWIN, GENE_NCBI
    r = await ex.autocomplete_all("*", "asthma", 10)
    got = {s["identifier"]: s["kgs"] for s in r["suggestions"]}
    assert got == {ASTHMA: ["kg1", "kg2"], HP: ["kg2"], ASTHMA_TWIN: ["kg1"]}
    first = r["suggestions"][0]
    assert (first["identifier"], first["kg"], first["label"]) == (ASTHMA, "kg1", "Disease")
    assert "skipped" not in r
    # Two IRI forms of one identifier.
    r = await ex.autocomplete_all("*", "CFTR", 10)
    assert [(s["identifier"], s["kgs"]) for s in r["suggestions"]] == [(GENE, ["kg1", "kg5"])]
    assert GENE_NCBI != GENE
    # A class: only the KGs that have it.
    r = await ex.autocomplete_all("Disease", "cystic fibrosis", 10)
    assert {k for s in r["suggestions"] for k in s["kgs"]} == {"kg1", "kg5"}
    with pytest.raises(ExplorerError):
        await ex.autocomplete_all("Nonsense", "asthma", 10)
    with pytest.raises(ExplorerError):
        await ex.autocomplete_all("*", "", 10)


async def test_connect_takes_merged_nodes_where_they_are_connected(ex):
    """Nodes in several KGs: the KG that connects them, not the first that has them."""
    from mcp_kgf_navigator import paths
    ids = [(await ex.autocomplete_all("*", q, 5))["suggestions"][0]["id"] for q in ("CFTR", "cystic fibrosis")]
    assert ids == [f"*|{GENE}", f"*|{CF}"]
    copies = [await ex.copies_of(ex.locate(i)[1]) for i in ids]
    copies = [[("kg2", GENE), *copies[0]], sorted(copies[1], key=lambda c: c[0] != "kg2")]
    alone = await paths.connect(ex, [c[0] for c in copies])  # the first KG does not connect them
    assert len(alone["groups"]) == 2
    r = await paths.connect_options(ex, copies)
    assert len(r["groups"]) == 1 and [p["length"] for p in r["pairs"]] == [1]
    assert r["terminals"] == [f"kg1|{GENE}", f"kg1|{CF}"]


def test_choose_kgs():
    from mcp_kgf_navigator.paths import choose_kgs
    a = [("babel", "a"), ("x", "a1"), ("y", "a")]
    b = [("babel", "b"), ("y", "b"), ("z", "b")]
    order = ["babel", "x", "y", "z"]
    # The KG both are in, and babel last.
    assert choose_kgs([a, b], order, "babel") == [[("y", "a"), ("y", "b")], [("babel", "a"), ("babel", "b")]]
    # A node of a given KG stays there, and the other one joins it.
    assert choose_kgs([[("x", "q")], a], order, "babel") == [[("x", "q"), ("x", "a1")]]
    assert choose_kgs([[("babel", "q")], a], order, "babel") == [[("babel", "q"), ("babel", "a")]]
    # No KG in common: each in its first KG but babel.
    assert choose_kgs([[("z", "q")], [("babel", "c"), ("x", "c")]], order, "babel") == [[("z", "q"), ("x", "c")]]


async def test_autocomplete_all_kgs_skips_failing_and_slow_kgs(ex, monkeypatch):
    import asyncio
    from mcp_kgf_navigator import explorer
    from mcp_kgf_navigator.kgf import KGFError
    monkeypatch.setattr(explorer, "ALL_KGS_BUDGET", 0.2)
    search = ex.kgf.search

    async def flaky(ds, *args, **kwargs):
        if ds == "kg3":
            raise KGFError("down")
        if ds == "kg4":
            await asyncio.sleep(30)
        return await search(ds, *args, **kwargs)

    monkeypatch.setattr(ex.kgf, "search", flaky)
    r = await ex.autocomplete_all("*", "asthma", 10)
    assert r["skipped"] == ["kg3", "kg4"] and r["suggestions"][0]["identifier"] == ASTHMA


def test_natural_key():
    from mcp_kgf_navigator.explorer import natural_key
    ids = ["http://identifiers.org/ncbigene/100009471", "http://identifiers.org/ncbigene/1080",
           "http://identifiers.org/ncbigene/12638"]
    assert sorted(ids, key=natural_key) == [ids[1], ids[2], ids[0]]


async def test_merged_neighborhood_keeps_each_kgs_properties(ex):
    """The filter menu's properties: the same as without merging, by KG and class (`kg|label`),
    which the merged nodes themselves (without a `kg`) do not say."""
    alone = (await ex.neighborhood("kg1", GENE, 25, None, same_as=False))["label_properties"]
    merged = await ex.merged_neighborhood(GENE, 25, None, first="kg1")
    assert alone["kg1|Disease"]["biolink:prevalence"] == "number"
    assert all(merged["label_properties"][k] == props for k, props in alone.items())
    assert not any(n.get("kg") for n in merged["nodes"])


async def test_merged_neighborhood(ex):
    """Merge KGs: the IRI in every KG that has it is one node, with the neighbors of all of them."""
    from mcp_kgf_navigator.explorer import merged_id
    ex.settings.equivalence_kg = "kg5"  # as babel: its exactMatch links are not followed by ID
    nb = await ex.merged_neighborhood(CF, 25, None, first="kg1")
    assert nb["center"]["id"] == merged_id(CF) and set(nb["center"]["kgs"]) == {"kg1", "kg2", "kg5"}
    assert nb["center"]["label"] == "Disease"  # kg1's class wins over kg2's generic Class
    assert not any(e.get("same_as") for e in nb["edges"])
    ids = {n["id"] for n in nb["nodes"]}
    assert merged_id(HP) in ids and merged_id(GENE) in ids  # from kg2 and kg1
    assert all(n["id"].startswith("*|") for n in nb["nodes"])
    types = {(g["type"], g["direction"]): g for g in nb["relationships"]}
    assert types[("biolink:treats", "in")]["kgs"] == ["kg1"]
    assert all(e["source"] in ids and e["target"] in ids for e in nb["edges"])
    # Expanding a merged neighbor: its id names no KG.
    again = await ex.merged_neighborhood(HP, 25, None)
    assert again["center"]["id"] == merged_id(HP)
    # Its properties come from every KG that has it.
    [props] = await ex.node_properties([merged_id(CF)])
    assert set(props["kgs"]) == {"kg1", "kg2", "kg5"} and props["properties"]["rdfs:label"] == "cystic fibrosis"


async def test_merged_connect(ex):
    """A connecting graph across KGs, merged: the SAME_AS step disappears into one node."""
    from mcp_kgf_navigator.server import _merged
    ex.settings.equivalence_kg = "kg5"  # as babel: its exactMatch links are not followed by ID
    r = await _merged(ex, await connect(ex, [("kg1", GENE), ("kg2", HP)], max_hops=4))
    assert not any(e.get("same_as") for e in r["edges"])
    assert r["terminals"] == [f"*|{GENE}", f"*|{HP}"]
    cf = next(n for n in r["nodes"] if n["identifier"] == CF)
    assert cf["kgs"] == ["kg1", "kg2"]


async def test_copies_of_any_identifier_of_a_clique(ex):
    """With equivalents, a node picked by an identifier that does not lead its clique (as
    ivacaftor's MeSH id, picked while merging by ID only) stands for the whole clique."""
    from conftest import DOID_CF
    ex.settings.equivalence_kg = "kg5"
    assert ("kg1", CF) not in await ex.copies_of(DOID_CF)
    by_doid, by_leader = await ex.copies_of(DOID_CF, True), await ex.copies_of(CF, True)
    assert ("kg1", CF) in by_doid and ("kg5", DOID_CF) in by_doid and set(by_doid) == set(by_leader)


async def test_merged_equivalent_identifiers(ex):
    """Merging equivalents: a clique of the equivalence KG is one node, under its preferred
    identifier; IRI forms of one identifier are one node too; links within the clique go."""
    from conftest import DOID_CF, DRUG2, GENE_NCBI
    from mcp_kgf_navigator.explorer import merged_id
    ex.settings.equivalence_kg = "kg5"
    # Same ID only: DOID's node stays apart, but the gene's two IRI forms are one.
    nb = await ex.merged_neighborhood(DOID_CF, 25, None, first="kg5")
    assert nb["center"]["id"] == merged_id(DOID_CF)
    assert merged_id(GENE) in {n["id"] for n in nb["nodes"]}
    # Equivalents: DOID's node is MONDO's, with the neighbors of both and no exactMatch to itself.
    nb = await ex.merged_neighborhood(DOID_CF, 25, None, first="kg5", equivalents=True)
    c = nb["center"]
    assert c["id"] == merged_id(CF) and c["name"] == "cystic fibrosis" and c["label"] == "Disease"
    assert DOID_CF in c["equivalents"] and set(c["kgs"]) == {"kg1", "kg2", "kg5"}
    ids = {n["id"] for n in nb["nodes"]}
    assert {merged_id(DRUG), merged_id(DRUG2), merged_id(GENE), merged_id(HP)} <= ids
    gene = next(n for n in nb["nodes"] if n["id"] == merged_id(GENE))
    assert "equivalents" not in gene and set(gene["kgs"]) == {"kg1", "kg5"}  # its IRI forms (GENE_NCBI in kg5) are one ID
    assert GENE_NCBI not in {n["identifier"] for n in nb["nodes"]}
    assert not any("exactMatch" in (e.get("predicate") or "") for e in nb["edges"])
    assert not any("exactMatch" in g["type"] for g in nb["relationships"])
    # The merged gene's relationships to the center from two KGs (two predicates) are both kept.
    assert {e["type"] for e in nb["edges"] if e["source"] == merged_id(GENE)} == {
        "biolink:related_to", "biolink:gene_associated_with_condition"}


async def test_merged_nodes_follow_the_kgs_exact_matches():
    """Merging: a node that its own KG says is skos:exactMatch of another (prokn's
    Rhabdomyolysis_HP:0003201 of HP:0003201) is that node, with its neighbors, wherever it is
    found: also in a graph without the link. With equivalents, only a node the equivalence KG
    does not know is joined, to the clique; by ID, links are followed, but not one between
    identifiers of two different cliques (prokn's asthma exactMatch Bronchial Spasm)."""
    from conftest import DATA, DOID_CF, EXACT, FakeKGF, iri, lit
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer, merged_id
    local, metabolite, bridge = EX_NS + "cf_local", EX_NS + "chloride", EX_NS + "wd_bridge"
    data = {**DATA, "kg5": DATA["kg5"] + [(ASTHMA, EXACT, iri(ASTHMA))], "kg3": DATA["kg3"] + [
        (local, EXACT, iri(DOID_CF)), (local, "http://www.w3.org/2000/01/rdf-schema#label", lit("CF_local")),
        (metabolite, EX_NS + "correlated_with", iri(local)),
        (ASTHMA, EXACT, iri(DOID_CF)),  # a loose link between two cliques
        (bridge, EXACT, iri(CF)), (bridge, EXACT, iri(ASTHMA)),  # and one through a node in none
    ]}
    ex = Explorer(Settings(equivalence_kg="kg5"), kgf=FakeKGF(data))  # type: ignore[arg-type]
    nb = await ex.merged_neighborhood(CF, 25, None, first="kg1", equivalents=True)
    c = nb["center"]
    assert c["id"] == merged_id(CF) and local in c["equivalents"] and "kg3" in c["kgs"]
    assert ASTHMA not in c["equivalents"]
    ids = {n["id"] for n in nb["nodes"]}
    assert merged_id(metabolite) in ids and merged_id(local) not in ids
    assert {e["source"] for e in nb["edges"] if e["target"] == merged_id(CF)} >= {merged_id(metabolite)}
    # Links within the node go; the loose one to another clique stays a relationship.
    assert [e["source"] for e in nb["edges"] if "exactMatch" in (e.get("predicate") or "")] == [merged_id(ASTHMA)]
    # Found from the metabolite (without the link), it is still the center's node.
    other = await ex.merged_neighborhood(metabolite, 25, None, first="kg3", equivalents=True)
    assert merged_id(CF) in {n["id"] for n in other["nodes"]}
    # By ID: the equivalence KG's own links are not followed (CF and DOID stay apart), the
    # other KGs' are: DOID's node is the local one too, but not asthma's.
    alone = await ex.merged_neighborhood(CF, 25, None, first="kg1")
    assert merged_id(metabolite) not in {n["id"] for n in alone["nodes"]}
    doid = await ex.merged_neighborhood(DOID_CF, 25, None, first="kg5")
    c = doid["center"]
    assert c["id"] == merged_id(DOID_CF) and local in c["equivalents"] and ASTHMA not in c.get("equivalents", [])
    assert merged_id(metabolite) in {n["id"] for n in doid["nodes"]}
    other = await ex.merged_neighborhood(metabolite, 25, None, first="kg3")
    assert merged_id(DOID_CF) in {n["id"] for n in other["nodes"]}
    asthma = await ex.merged_neighborhood(ASTHMA, 25, None, first="kg1")
    assert asthma["center"]["id"] == merged_id(ASTHMA)
    # The bridge joins one clique (the first, sorted: asthma's), never both.
    assert asthma["center"]["equivalents"] == [bridge]
    cf = await ex.merged_neighborhood(CF, 25, None, first="kg1")
    assert not {ASTHMA, bridge} & set(cf["center"].get("equivalents", []))
    assert (await ex.merge_keys([bridge], False))[bridge] == ASTHMA


async def test_merged_node_names():
    """A merged node takes the name a KG prefers (skos:prefLabel, also over the KG's own
    rdfs:label), else one that is not just its identifier (prokn's "HP:0003201 CUI"), else
    the one most KGs give; named by its identifier only, the equivalence KG's name."""
    from conftest import DATA, FakeKGF, iri, lit
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer, merged_id
    label, pref = "http://www.w3.org/2000/01/rdf-schema#label", "http://www.w3.org/2004/02/skos/core#prefLabel"
    study = EX_NS + "study"
    data = {**DATA, "kg3": DATA["kg3"] + [
        (HP, label, lit("HP:0002099 CUI")), (study, EX_NS + "about", iri(HP)), (study, label, lit("a study")),
        (CF, label, lit("CF disease")), (CF, pref, lit("Cystic fibrosis (CF)"))],
        "kg5": DATA["kg5"] + [(HP, label, lit("Asthma (babel)"))]}
    ex = Explorer(Settings(equivalence_kg="kg5"), kgf=FakeKGF(data))  # type: ignore[arg-type]
    # Not the identifier, though found in kg3 first.
    nb = await ex.merged_neighborhood(HP, 25, None, first="kg3")
    assert nb["center"]["name"] in ("Asthma", "Asthma (babel)")  # kg2's or kg5's, one vote each
    # A neighbor whose only copy read has an identifier for a name: the equivalence KG's.
    nb = await ex.merged_neighborhood(study, 25, None, first="kg3")
    hp = next(n for n in nb["nodes"] if n["id"] == merged_id(HP))
    assert hp["name"] == "Asthma (babel)" and hp["name_source"] == "kg5"
    # The preferred label: in its KG alone, and merged (over the name kg1 gives, found first).
    alone = await ex.neighborhood("kg3", CF, 25, None, same_as=False)
    assert alone["center"]["name"] == "Cystic fibrosis (CF)"
    nb = await ex.merged_neighborhood(CF, 25, None, first="kg1")
    assert nb["center"]["name"] == "Cystic fibrosis (CF)"


async def test_merged_neighbors_are_cut_to_the_limit(ex):
    """A merged relationship shows at most limit_per_type neighbors, taking them from each KG in turn."""
    from conftest import DRUG2
    from mcp_kgf_navigator.explorer import merged_id
    ex.settings.equivalence_kg = "kg5"
    nb = await ex.merged_neighborhood(CF, 1, None, first="kg1", equivalents=True)
    treats = next(g for g in nb["relationships"] if g["type"] == "biolink:treats")
    assert treats["shown"] == 1 and treats["total"] == 2 and nb["truncated"]
    shown = {n["id"] for n in nb["nodes"]}
    assert len({merged_id(DRUG), merged_id(DRUG2)} & shown) == 1


def test_iri_forms():
    from mcp_kgf_navigator.terms import iri_variants, normalize_iri
    assert normalize_iri("https://www.ncbi.nlm.nih.gov/mesh/?term=D001249") == "http://id.nlm.nih.gov/mesh/D001249"
    assert normalize_iri("https://identifiers.org/medgen/2109") == "https://www.ncbi.nlm.nih.gov/medgen/2109"
    assert normalize_iri(CF) == CF
    v = iri_variants("http://www.ncbi.nlm.nih.gov/gene/1080")
    assert v[0] == GENE and "https://www.ncbi.nlm.nih.gov/gene/1080" in v and "https://identifiers.org/ncbigene/1080" in v


async def test_search_groups_equivalent_identifiers(ex):
    """A search of all KGs: identifiers the equivalence KG says are one are one suggestion (with
    `equivalents`), or, without merging them, list each other as `same_as`."""
    from conftest import DOID_CF
    ex.settings.equivalence_kg = "kg5"
    r = await ex.autocomplete_all("*", "cystic fibrosis", 10, equivalents=True)
    cf = [s for s in r["suggestions"] if s["name"] == "cystic fibrosis"]
    assert len(cf) == 1 and cf[0]["identifier"] == CF
    assert [e["identifier"] for e in cf[0]["equivalents"]] == [DOID_CF] and cf[0]["equivalents"][0]["curie"] == "DOID:1485"
    assert set(cf[0]["kgs"]) == {"kg1", "kg2", "kg5"}
    r = await ex.autocomplete_all("*", "cystic fibrosis", 10)
    cf = {s["identifier"]: s for s in r["suggestions"] if s["name"] == "cystic fibrosis"}
    assert set(cf) == {CF, DOID_CF} and "equivalents" not in cf[CF]
    assert [e["identifier"] for e in cf[CF]["same_as"]] == [DOID_CF] and [e["identifier"] for e in cf[DOID_CF]["same_as"]] == [CF]


async def test_search_groups_identifiers_the_kgs_link():
    """A search of all KGs groups matches as merging would: by ID, those a KG links by
    skos:exactMatch are one suggestion and babel's others are listed as `same_as`; with
    equivalents all are one; without merging, each lists the others."""
    from conftest import DATA, DOID_CF, EXACT, FakeKGF, iri, lit
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer
    local = EX_NS + "cf_local"
    data = {**DATA, "kg3": DATA["kg3"] + [
        (local, EXACT, iri(DOID_CF)), (local, "http://www.w3.org/2000/01/rdf-schema#label", lit("cystic fibrosis"))]}
    ex = Explorer(Settings(equivalence_kg="kg5"), kgf=FakeKGF(data))  # type: ignore[arg-type]

    async def search(**kw):
        r = await ex.autocomplete_all("*", "cystic fibrosis", 10, **kw)
        return {s["identifier"]: s for s in r["suggestions"] if s["name"] == "cystic fibrosis"}

    cf = await search(equivalents=True)
    assert list(cf) == [CF] and {e["identifier"] for e in cf[CF]["equivalents"]} == {DOID_CF, local}
    cf = await search(merge_kgs=True)
    assert set(cf) == {CF, DOID_CF} or set(cf) == {CF, local}
    linked = next(s for i, s in cf.items() if i != CF)
    assert {linked["identifier"]} | {e["identifier"] for e in linked["equivalents"]} == {DOID_CF, local}
    assert [e["id"] for e in cf[CF]["same_as"]] == [linked["id"]] and "equivalents" not in cf[CF]
    cf = await search()
    assert set(cf) == {CF, DOID_CF, local} and not any("equivalents" in s for s in cf.values())
    assert [e["identifier"] for e in cf[local]["same_as"]] == [DOID_CF]
    assert {e["identifier"] for e in cf[DOID_CF]["same_as"]} == {local, CF}


async def test_search_names_by_pref_label():
    """A suggestion is named by its skos:prefLabel, in a search of its KG and of all of them
    (where its match in another KG names it otherwise); a match in another label says so."""
    from conftest import DATA, FakeKGF, lit
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer
    label, pref = "http://www.w3.org/2000/01/rdf-schema#label", "http://www.w3.org/2004/02/skos/core#prefLabel"
    data = {**DATA, "kg3": DATA["kg3"] + [(CF, label, lit("CF disease")), (CF, pref, lit("Cystic fibrosis (CF)"))]}
    ex = Explorer(Settings(), kgf=FakeKGF(data))  # type: ignore[arg-type]
    r = await ex.autocomplete("kg3", "*", "CF disease", 10)
    [s] = [s for s in r["suggestions"] if s["identifier"] == CF]
    assert s["name"] == "Cystic fibrosis (CF)" and s["matched_value"] == "CF disease"
    assert s["matched_property"] != "name"
    r = await ex.autocomplete_all("*", "cystic fibrosis", 10)
    [s] = [s for s in r["suggestions"] if s["identifier"] == CF]
    assert s["name"] == "Cystic fibrosis (CF)" and "kg3" in s["kgs"]


async def test_search_gives_species(ex, monkeypatch):
    """A suggestion's species: from a taxon predicate (an NCBITaxon IRI or a name) or an Ensembl id."""
    from mcp_kgf_navigator.explorer import ensembl_taxon
    obo = "http://purl.obolibrary.org/obo/"
    mouse_gene = "http://identifiers.org/ensembl/ENSMUSG00000002985"
    monkeypatch.setitem(ex.kgf.data, "kg1", ex.kgf.data["kg1"] + [
        (GENE, BL + "in_taxon", {"type": "iri", "value": obo + "NCBITaxon_9606"}),
        (DRUG, "http://purl.uniprot.org/core/organism", {"type": "literal", "value": "Mus musculus"}),
        (mouse_gene, "http://www.w3.org/2000/01/rdf-schema#label", {"type": "literal", "value": "Apoe"}),
    ])
    assert (await ex.autocomplete("kg1", "*", "CFTR", 5))["suggestions"][0]["species"] == "Homo sapiens"
    assert (await ex.autocomplete("kg1", "*", "ivacaftor", 5))["suggestions"][0]["species"] == "Mus musculus"
    assert (await ex.autocomplete("kg1", "*", "Apoe", 5))["suggestions"][0]["species"] == "Mus musculus"
    assert "species" not in (await ex.autocomplete("kg1", "Disease", "asthma", 5))["suggestions"][0]
    assert [ensembl_taxon(i) for i in ("ENSG00000130203", "https://www.ensembl.org/id/ENSBTAG00000010123",
                                       "http://identifiers.org/ensembl/ENSP00000252486.3", "ENSZZZG00000000001")] == \
        ["9606", "9913", "9606", None]


async def test_same_as_finds_other_iri_forms(ex):
    """Merge off: the center's copies in other KGs include those that write its identifier in
    another IRI form (NCBIGene:1080 as www.ncbi.nlm.nih.gov/gene/1080 in kg5), in that form."""
    from conftest import GENE_NCBI
    nb = await ex.neighborhood("kg1", GENE, 25, None)
    copies = {(n["kg"], n["identifier"]) for n in nb["nodes"]
              if any(e["type"] == "SAME_AS" and e["target"] == n["id"] for e in nb["edges"])}
    assert ("kg5", GENE_NCBI) in copies
    nb = await ex.neighborhood("kg5", GENE_NCBI, 25, None)
    assert ("kg1", GENE) in {(n["kg"], n["identifier"]) for n in nb["nodes"]}


async def test_nodes_named_by_their_kgs_name_predicates(ex, monkeypatch):
    """A node without a label the service knows is named by its KG's own name predicate (as
    fda-substance-kg's ns:name or ns:refPname), which the node says; else by its IRI."""
    ns = "https://example.org/ns/"
    rel, bare = "https://example.org/id/related/4c0892ca", "https://example.org/id/x/77e1"
    monkeypatch.setitem(ex.kgf.data, "kg1", ex.kgf.data["kg1"] + [
        (rel, RDF + "type", {"type": "iri", "value": ns + "RelatedSubstance"}),
        (rel, ns + "refPname", {"type": "literal", "value": "VALSARTAN"}),
        (rel, ns + "countryName", {"type": "literal", "value": "USA"}),
        (bare, RDF + "type", {"type": "iri", "value": ns + "RelatedSubstance"}),
    ])
    nodes = await ex.nodes("kg1", [rel, bare, GENE])
    assert (nodes[rel]["name"], nodes[rel]["name_source"]) == ("VALSARTAN", "refPname")
    assert (nodes[bare]["name"], nodes[bare]["name_source"]) == ("77e1", "IRI")
    assert nodes[GENE]["name"] == "CFTR" and "name_source" not in nodes[GENE]


async def test_search_hits_named_by_their_kgs_name_predicates(ex, monkeypatch):
    """A search hit the service gives no label (fda-substance-kg's related substances, whose
    name is in ns:name) is listed by that name, not by its IRI."""
    ns = "https://example.org/ns/"
    rel = "https://example.org/id/related/4c0892ca"
    monkeypatch.setitem(ex.kgf.data, "kg1", ex.kgf.data["kg1"] + [
        (rel, RDF + "type", {"type": "iri", "value": ns + "RelatedSubstance"}),
        (rel, ns + "name", {"type": "literal", "value": "VALSARTAN"}),
    ])

    async def search(ds, q, limit=20, predicate=None):
        return {"results": [{"subject": {"type": "iri", "value": rel}, "label": None, "score": 1.0,
                             "match": {"predicate": ns + "name", "literal": "VALSARTAN"}, "match_kind": "exact"}]}

    monkeypatch.setattr(ex.kgf, "search", search)
    s = (await ex.autocomplete("kg1", "*", "valsartan", 5))["suggestions"][0]
    assert (s["identifier"], s["name"], s["name_source"], s["matched_property"]) == (rel, "VALSARTAN", "name", "name")


async def test_unnamed_copy_takes_the_name_of_its_copy(ex, monkeypatch):
    """A KG that has an IRI but no name for it (fda-compliance-kg's copy of a substance): the copy
    is named after the copy that has a name, both as a SAME_AS neighbor and as the center."""
    sub = "https://example.org/id/unii/80m03yxj7i"
    recall = "https://example.org/id/recall/d_0209_2018"
    monkeypatch.setitem(ex.kgf.data, "kg1", ex.kgf.data["kg1"] + [
        (sub, RDF + "type", {"type": "iri", "value": EX_NS + "Substance"}),
        (sub, "http://www.w3.org/2000/01/rdf-schema#label", {"type": "literal", "value": "VALSARTAN"}),
    ])
    monkeypatch.setitem(ex.kgf.data, "kg2", ex.kgf.data["kg2"] + [
        (recall, EX_NS + "hasSubstance", {"type": "iri", "value": sub}),
    ])
    nb = await ex.neighborhood("kg1", sub, 25, None)
    copy = next(n for n in nb["nodes"] if n["id"] == f"kg2|{sub}")
    assert (copy["name"], copy["name_source"]) == ("VALSARTAN", "its copy in kg1")
    nb = await ex.neighborhood("kg2", sub, 25, None)
    assert nb["center"]["name"] == "VALSARTAN"
    assert next(n for n in nb["nodes"] if n["id"] == f"kg2|{sub}")["name_source"] == "its copy in kg1"
    listed = await ex.node_list([f"kg1|{sub}", f"kg2|{sub}"], None, None, None)
    assert {n["name"] for n in listed["nodes"]} == {"VALSARTAN"}


async def test_search_results_stand_for_their_nodes():
    """With equivalents each suggestion lists the KG nodes it stands for, as each KG writes them. The
    equivalence KG only helps to find nodes: what only it has is left out, unless nothing else
    matches; its synonyms lead to the nodes of the other KGs."""
    from conftest import DATA, DOID_CF, EXACT, FakeKGF, iri, lit
    from mcp_kgf_navigator.config import Settings
    from mcp_kgf_navigator.explorer import Explorer
    label = "http://www.w3.org/2000/01/rdf-schema#label"
    mesh, alone = "http://id.nlm.nih.gov/mesh/D003550", EX_NS + "cf_alone"
    data = {**DATA, "kg5": DATA["kg5"] + [
        (mesh, EXACT, iri(CF)), (mesh, label, lit("mucoviscidosis")),  # a name that no other KG has
        (alone, EXACT, iri(alone)), (alone, label, lit("cystic fibrosis")),  # a thing that no other KG has
        (EX_NS + "odd", label, lit("oddity"))]}
    ex = Explorer(Settings(equivalence_kg="kg5"), kgf=FakeKGF(data))  # type: ignore[arg-type]

    async def search(text, **kw):
        return (await ex.autocomplete_all("*", text, 10, **kw))["suggestions"]

    found = await search("cystic fibrosis", equivalents=True)
    assert alone not in [s["identifier"] for s in found]
    cf = next(s for s in found if s["identifier"] == CF)
    nodes = {(m["kg"], m["identifier"]) for m in cf["members"]}
    assert {("kg1", CF), ("kg2", CF), ("kg5", DOID_CF)} <= nodes
    assert next(m for m in cf["members"] if m["kg"] == "kg1") == {"kg": "kg1", "identifier": CF, "curie": "MONDO:0009061", "label": "Disease"}
    [named] = await search("mucoviscidosis", equivalents=True)
    assert {"kg1", "kg2"} <= set(named["kgs"]) and named["kgs"][-1] == "kg5"
    assert ("kg1", CF) in {(m["kg"], m["identifier"]) for m in named["members"]}
    assert [s["identifier"] for s in await search("oddity", equivalents=True)] == [EX_NS + "odd"]  # nothing else matches
    found = await search("cystic fibrosis")  # not merging: as before
    assert alone in [s["identifier"] for s in found] and not any("members" in s for s in found)


def test_web_pages_of_compounds_are_iri_forms():
    """prokn names drugs by their web pages, babel by identifiers.org."""
    from mcp_kgf_navigator.terms import curie, iri_variants, normalize_iri
    chembl = "https://www.ebi.ac.uk/chembl/explore/compound/CHEMBL1487"
    assert normalize_iri(chembl) == "http://identifiers.org/chembl.compound/CHEMBL1487" and chembl in iri_variants(normalize_iri(chembl))
    pubchem = "http://identifiers.org/pubchem.compound/60823"
    assert normalize_iri("https://pubchem.ncbi.nlm.nih.gov/compound/60823") == pubchem
    assert normalize_iri("http://rdf.ncbi.nlm.nih.gov/pubchem/compound/CID60823") == pubchem
    assert curie(normalize_iri("https://drugcentral.org/drugcard/257")) == "DrugCentral:257"


async def test_menu_marks_kgs_without_data_of_their_own(ex, monkeypatch):
    """The explorer hides the nodes that only KGs of ontology terms or mappings have."""
    from mcp_kgf_navigator import explorer, kg_groups
    assert {"ubergraph", "babel", "identifier-mappings", "wikidata"} == kg_groups.REFERENCE_KGS
    monkeypatch.setattr(explorer, "REFERENCE_KGS", frozenset({"kg2"}))
    assert [e["kg"] for e in await ex.menu_labels() if e.get("reference")] == ["kg2"]


async def test_second_neighbors(ex):
    """The "2" of the explorer: a few neighbors of each first neighbor, without the center and
    the first neighbors; merged ids give merged second neighbors."""
    from mcp_kgf_navigator import paths
    nb = await ex.neighborhood("kg1", CF, 25, None, same_as=False)
    firsts = [n["id"] for n in nb["nodes"][1:]]
    r = await paths.second_neighbors(ex, nb["center"]["id"], firsts, 5)
    assert [n["name"] for n in r["nodes"]] == ["asthma"]
    [e] = r["edges"]
    assert e["type"] == "biolink:contraindicated_for" and e["first_neighbor"] == f"kg1|{DRUG}"
    assert r["first_neighbors"][f"kg1|{DRUG}"] == {"degree": 2, "shown": 1}
    assert r["first_neighbors"][f"kg1|{GENE}"]["shown"] == 0
    assert (await paths.second_neighbors(ex, nb["center"]["id"], firsts, 5, "type = biolink:treats"))["nodes"] == []
    merged = await ex.merged_neighborhood(CF, 25, None, first="kg1")
    mfirsts = [n["id"] for n in merged["nodes"] if n["id"] != merged["center"]["id"]]
    m = await paths.second_neighbors(ex, merged["center"]["id"], mfirsts, 5, merge_kgs=True)
    assert [n["id"].split("|")[0] for n in m["nodes"]] == ["*"] and m["edges"][0]["first_neighbor"] in mfirsts
    # The graph's own account of where its merged nodes are: the same, without looking them up.
    parts = {n["id"]: {"kgs": n["kgs"], "identifiers": n.get("equivalents", [])} for n in merged["nodes"] if n["id"] in mfirsts}
    hinted = await paths.second_neighbors(ex, merged["center"]["id"], mfirsts, 5, merge_kgs=True, merged_parts=parts)
    assert [n["id"] for n in hinted["nodes"]] == [n["id"] for n in m["nodes"]]
    with pytest.raises(ExplorerError):
        await paths.second_neighbors(ex, nb["center"]["id"], firsts, 21)


async def test_example(ex, monkeypatch):
    """The explorer's "Try an example": the best connected member of a class with a readable
    name, as a suggestion; kept; refused for several KGs or any class."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.explorer_example(None, label="kg1|Disease")
    assert r["example"]["identifier"] == CF and r["example"]["name"] == "cystic fibrosis"
    assert r["example"]["kg"] == "kg1" and r["example"]["label"] == "Disease"
    assert ex._examples[("kg1", "Disease")] == r["example"]
    for bad in ("*|Disease", "kg1|*"):
        with pytest.raises(server.ToolError):
            await server.explorer_example(None, label=bad)
    with pytest.raises(server.ToolError):
        await server.explorer_example(None, label="kg1|NoSuchClass")


async def test_ranked_paths(ex, monkeypatch):
    """Ranked paths (DWPC): the paths between two nodes grouped by metapath and scored; merged
    ids stand for their node in a KG that has both."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.ranked_paths(None, source=f"*|{CF}", target={"label": "kg1|Disease", "identifier": ASTHMA})
    assert r["kg"] == "kg1" and r["terminals"] == [f"kg1|{CF}", f"kg1|{ASTHMA}"]
    [m] = r["metapaths"]
    assert m["metapath"] == "Disease <-[biolink:treats]- Drug -[biolink:contraindicated_for]-> Disease"
    assert m["directions"] == ["in", "out"] and m["paths"] == 1 and m["dwpc"] == 1.0  # every degree is 1
    [p] = r["paths"]
    assert p["nodes"] == [f"kg1|{CF}", f"kg1|{DRUG}", f"kg1|{ASTHMA}"] and len(p["edges"]) == 2
    assert {n["id"] for n in r["nodes"] if n["terminal"]} == {f"kg1|{CF}", f"kg1|{ASTHMA}"}
    # Through the drug only: no path once it is avoided, nor of one relationship.
    assert (await server.ranked_paths(None, source=f"kg1|{CF}", target=f"kg1|{ASTHMA}", avoid_nodes=[f"kg1|{DRUG}"]))["paths"] == []
    assert (await server.ranked_paths(None, source=f"kg1|{CF}", target=f"kg1|{ASTHMA}", max_hops=1))["metapath_count"] == 0
    with pytest.raises(server.ToolError):
        await server.ranked_paths(None, source=f"kg1|{CF}", target=f"kg1|{CF}")


async def test_network_propagation(ex, monkeypatch):
    """Propagation: the nodes most tied to both sides, with their channels and the
    relationships between them."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.network_propagation(None, seeds=[f"kg1|{CF}"], seeds_b=[f"kg1|{ASTHMA}"])
    assert r["ranked"][0] == f"kg1|{DRUG}"  # the drug treats one and is contraindicated for the other
    by = {n["id"]: n for n in r["nodes"]}
    assert by[f"kg1|{CF}"]["side"] == "a" and by[f"kg1|{ASTHMA}"]["side"] == "b"
    assert by[f"kg1|{DRUG}"]["rank"] == 1 and 0 < by[f"kg1|{DRUG}"]["a_percentile"] <= 1
    assert r["channels"][0]["a"] == [f"kg1|{DRUG}", f"kg1|{CF}"] and r["channels"][0]["b"] == [f"kg1|{DRUG}", f"kg1|{ASTHMA}"]
    ends = {(e["source"], e["target"]) for e in r["edges"]}
    assert (f"kg1|{DRUG}", f"kg1|{CF}") in ends and (f"kg1|{DRUG}", f"kg1|{ASTHMA}") in ends
    assert r["reached"]["both"] >= 1 and not any(p.get("stopped") for p in r["propagation"].values())
    with pytest.raises(server.ToolError):
        await server.network_propagation(None, seeds=[f"kg1|{CF}"], seeds_b=[f"kg1|{CF}"])
    with pytest.raises(server.ToolError):
        await server.network_propagation(None, seeds=[f"kg1|{CF}"], restart=0.99)


async def test_nearest_members(ex, monkeypatch):
    """Nearest members: the nodes of a class nearest to one node, with the paths to them, and
    the set's size for the explorer's chip."""
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|Drug"})
    assert r["kg"] == "kg1" and r["distance"] == 1
    assert r["members"]["label"] == "Drug" and r["members"]["at_distance"] == 1 and r["members"]["shown"] == 1
    assert r["terminals"] == [f"kg1|{CF}", f"kg1|{DRUG}"]
    member = next(n for n in r["nodes"] if n.get("member"))
    assert member["id"] == f"kg1|{DRUG}" and member["paths"] == 1 and r["edges"]
    # Only one step away: nothing is found when the search may not take it.
    assert (await server.nearest_members(None, source=f"kg1|{DRUG}", members={"label": "kg1|Drug"}, max_hops=1))["distance"] is None
    # The set's size, for the chip under the row.
    assert (await server.explorer_set_count(None, label="kg1|Drug"))["count"] >= 1
    # A route: only those predicates are followed, so a member off it is not found.
    r = await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|Drug"},
                                     follow_types=[BL + "treats"])
    assert r["distance"] == 1 and r["followed"] == [BL + "treats"]
    assert (await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|Drug"},
                                         follow_types=[BL + "nonsense"]))["distance"] is None
    with pytest.raises(server.ToolError):  # a predicate cannot be both followed and avoided
        await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|Drug"},
                                     follow_types=[BL + "treats"], avoid_types=[BL + "treats"])
    with pytest.raises(server.ToolError):
        await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|*"})
    with pytest.raises(server.ToolError):
        await server.nearest_members(None, source=f"kg1|{CF}", members={"label": "kg1|Drug"}, max_hops=99)
