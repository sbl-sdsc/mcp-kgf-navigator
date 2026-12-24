"""The Schema Explorer's data and tools, against the in-memory KGF."""

import pytest

from conftest import BL, EX
from mcp.server.mcpserver.exceptions import ToolError
from mcp_kgf_navigator import schema_graph as sg
from mcp_kgf_navigator.explorer import ExplorerError
from mcp_kgf_navigator.kgf import KGFError


def named(s):
    """The edges as {(source, type, target): (count, estimated)}."""
    return {(s["classes"][a]["label"], s["types"][t]["type"], s["classes"][b]["label"]): (n, bool(est))
            for a, t, b, n, est in s["edges"]}


async def test_classes_and_connections(ex):
    s = await sg.schema_graph(ex, "kg1")
    assert s["classes"][0] == {"label": "Disease", "iri": BL + "Disease", "count": 2}  # largest first
    assert {c["label"] for c in s["classes"]} == {"Disease", "Gene", "Drug"}
    assert named(s) == {("Gene", "biolink:related_to", "Disease"): (1, False),
                        ("Drug", "biolink:treats", "Disease"): (1, False),
                        ("Drug", "biolink:contraindicated_for", "Disease"): (1, False)}
    assert not s["statements"] and "truncated" not in s and "predicates" not in s
    assert (s["description"], s["website"]) == ("test kg1", "https://example.org/kg1")  # under the panel's header
    assert "test kg1 Website: https://example.org/kg1." in sg.schema_text(s)


async def test_a_homepage_that_cannot_be_read_leaves_the_rest(ex, monkeypatch):
    async def fails(ds):
        raise sg.KGFError("no manifest")
    monkeypatch.setattr(ex.kgf, "homepage", fails)
    s = await sg.schema_graph(ex, "kg1")
    assert "website" not in s and s["description"] == "test kg1" and s["classes"]


async def test_statements_are_relationships_not_classes(ex):
    """kg3 states A -measured-> B directly and by a statement (counted once, exactly), and
    A -affects-> C only by a statement (estimated)."""
    s = await sg.schema_graph(ex, "kg3")
    assert {c["label"] for c in s["classes"]} == {"Assay", "Gene"}
    assert named(s) == {("Assay", "measured", "Gene"): (1, False), ("Assay", "affects", "Gene"): (1, True)}
    assert s["statements"]
    assert "≈ 1" in sg.schema_text(s)


async def test_estimates_are_scaled_up_to_the_number_of_statements(ex, monkeypatch):
    rdf = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    data = ex.kgf.data = {**ex.kgf.data, "kg3": list(ex.kgf.data["kg3"])}
    for i in range(9):  # ten statements of "affects" in all
        st = f"{EX}more{i}"
        data["kg3"] += [(st, rdf + "type", {"type": "iri", "value": rdf + "Statement"}),
                        (st, rdf + "subject", {"type": "iri", "value": EX + "assayA"}),
                        (st, rdf + "predicate", {"type": "iri", "value": EX + "affects"}),
                        (st, rdf + "object", {"type": "iri", "value": EX + "geneC"})]
    monkeypatch.setattr(sg, "STATEMENT_SAMPLE", 2)
    assert named(await sg.schema_graph(ex, "kg3"))[("Assay", "affects", "Gene")] == (10, True)


async def test_entities_without_a_class(ex):
    """The object of kg3's estimated relationship has no class: it is shown as such."""
    ex.kgf.data = {**ex.kgf.data, "kg3": [t for t in ex.kgf.data["kg3"] if not (t[0] == EX + "geneC" and t[1].endswith("#type"))]}
    s = await sg.schema_graph(ex, "kg3")
    assert named(s)[("Assay", "affects", sg.NO_CLASS)] == (1, True)
    assert next(c for c in s["classes"] if c["label"] == sg.NO_CLASS) == {"label": sg.NO_CLASS, "iri": None, "count": None}
    sg.schema_text(s)


async def test_unreadable_statements_leave_the_rest(ex, monkeypatch):
    async def fails(*args, **kwargs):
        raise KGFError("down")
    monkeypatch.setattr(ex.kgf, "distinct", fails)
    s = await sg.schema_graph(ex, "kg3")
    assert s["statements_unread"] and named(s) == {("Assay", "measured", "Gene"): (1, False)}


async def test_the_largest_connections_of_a_large_schema(ex, monkeypatch):
    monkeypatch.setattr(sg, "MAX_CONNECTIONS", 2)
    s = await sg.schema_graph(ex, "kg1")
    assert s["truncated"] and len(s["edges"]) == 2 and len(s["classes"]) == 3


async def test_a_kg_without_classes_lists_its_predicates(ex):
    ex.kgf.data = {**ex.kgf.data, "bare": [(EX + "a", EX + "maps", {"type": "iri", "value": EX + "b"})]}
    s = await sg.schema_graph(ex, "bare")
    assert s["classes"] == s["edges"] == [] and s["predicates"] == [{"type": "maps", "count": 1}]
    assert "maps 1" in sg.schema_text(s)


async def test_properties(ex):
    props = await sg.class_schema(ex, "kg1", "Disease")
    assert props["biolink:prevalence"] == {"type": "number", "count": 2}
    assert "rdf:type" not in props
    assert "biolink:related_to" not in await sg.class_schema(ex, "kg1", "Gene")  # a link, not a property
    with pytest.raises(ExplorerError):
        await sg.class_schema(ex, "kg1", "Nonsense")
    assert await sg.relationship_schema(ex, "kg3") == {"measured": {"score": {"type": "number"}}, "affects": {"score": {"type": "number"}}}
    assert await sg.relationship_schema(ex, "kg1") == {}


async def test_tools(ex, monkeypatch):
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: ex)
    r = await server.schema_ui(None, kg="kg1")
    assert r.structured_content["schema"]["kg"] == "kg1" and r.structured_content["label"] == "kg1|*"
    assert "3 classes" in r.content[0].text
    r = await server.schema_ui(None)  # the user picks the KG
    assert r.structured_content["schema"] == {"kg": None} and r.structured_content["labels"]
    assert (await server.explorer_schema(None, kg="kg1"))["kg"] == "kg1"
    assert "score" in (await server.explorer_schema_properties(None, kg="kg3"))["types"]["measured"]
    assert "rdfs:label" in (await server.explorer_schema_properties(None, kg="kg1", label="Gene"))["properties"]
    with pytest.raises(ToolError):
        await server.schema_ui(None, kg="nope")
    tools = {t.name: t for t in await server.mcp.list_tools()}
    assert tools["schema_ui"].meta["ui"]["resourceUri"] == server.NODE_SEARCH_FORCE_UI
    for hidden in ("explorer_schema", "explorer_schema_properties", "explorer_node_properties", "explorer_example", "explorer_set_count", "explorer_neighbor_counts", "explorer_property_values"):  # for the panel, not the model
        assert tools[hidden].meta["ui"]["visibility"] == ["app"]
