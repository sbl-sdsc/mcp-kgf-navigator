"""Crosswalks between KGs: the survey that makes the data file, against an in-memory KGF, and what
is read from it."""

import json

import pytest

from conftest import ASTHMA, CF, DOID_CF, EX, EXACT, FakeKGF, iri, lit
from mcp.server.mcpserver.exceptions import ToolError
from mcp_kgf_navigator import crosswalk_survey as survey
from mcp_kgf_navigator import crosswalks as cw
from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer
from mcp_kgf_navigator.terms import RDF_TYPE, RDFS_LABEL

WD = "http://www.wikidata.org/entity/Q"
PUBCHEM = "http://rdf.ncbi.nlm.nih.gov/pubchem/compound/CID"
MESH, MESH2 = "http://id.nlm.nih.gov/mesh/C", "https://id.nlm.nih.gov/mesh/C"  # two IRI forms
OWL_CLASS = "http://www.w3.org/2002/07/owl#Class"
DATA = {
    "chem": [t for i in range(4) for t in ((f"{PUBCHEM}{i}", RDF_TYPE, iri(EX + "Compound")), (f"{PUBCHEM}{i}", RDFS_LABEL, lit(f"compound {i}")))]
    + [("http://www.w3.org/2002/07/owl#Thing", RDF_TYPE, iri(OWL_CLASS))],
    "mesh": [(f"{MESH}{i}", RDF_TYPE, iri(EX + "Topic")) for i in range(8)] + [(DOID_CF, RDF_TYPE, iri(EX + "Illness"))]
    + [("http://www.w3.org/2002/07/owl#Thing", RDF_TYPE, iri(OWL_CLASS))],
    "drugs": [(f"{MESH2}{i}", RDF_TYPE, iri(EX + c)) for i in range(3) for c in ("Drug", "Any")]  # Drug is the more specific
    + [(f"{EX}other{i}", RDF_TYPE, iri(EX + "Any")) for i in range(5)] + [(CF, RDF_TYPE, iri(EX + "Disease"))],
    "notes": [(EX + "note", EX + "about", iri(ASTHMA)), (EX + "note", RDF_TYPE, iri(EX + "Note"))],
    "clinic": [(ASTHMA, RDF_TYPE, iri(EX + "Disease"))],
    "mappings": [t for i in range(3) for t in ((f"{WD}{i}", EXACT, iri(f"{PUBCHEM}{i}")), (f"{WD}{i}", EXACT, iri(f"{MESH}{i}")))],
    "cliques": [(CF, EXACT, iri(CF)), (DOID_CF, EXACT, iri(CF))],
}


async def run(data=DATA):
    ex = Explorer(Settings(equivalence_kg="cliques"), kgf=FakeKGF(data))  # type: ignore[arg-type]
    result = await survey.Survey(ex).run()
    assert not result["failed"]
    return ex, result


def by_ends(result):
    """{frozenset of "kg:class": crosswalk}."""
    return {frozenset(f"{x['kg']}:{x['label']}" for x in (c["a"], c["b"])): c for c in result["crosswalks"]}


@pytest.mark.parametrize("preload", [20_000, 0])  # a KG's links read at once, and looked up
async def test_survey(monkeypatch, preload):
    from mcp_kgf_navigator import explorer
    monkeypatch.setattr(explorer, "LINK_PRELOAD", preload)
    _, result = await run()
    found = by_ends(result)
    assert result["kgs"] == ["chem", "mesh", "drugs", "notes", "clinic"]  # those with classes

    same = found[frozenset({"mesh:Topic", "drugs:Drug"})]  # in another IRI form; Drug, not Any
    assert same["method"] == "identifier" and same["links"] == 3 and not same["estimated"]
    sides = {x["kg"]: x for x in (same["a"], same["b"])}
    assert sides["mesh"] == {"kg": "mesh", "label": "Topic", "nodes": 8, "linked": 3} and sides["drugs"]["nodes"] == 3

    linked = found[frozenset({"chem:Compound", "mesh:Topic"})]  # by Wikidata items that neither has
    assert linked["method"] == "link" and linked["via"] == ["Wikidata (mappings)"] and linked["links"] == 3
    assert found[frozenset({"chem:Compound", "drugs:Drug"})]["method"] == "link"

    clique = found[frozenset({"mesh:Illness", "drugs:Disease"})]
    assert clique["method"] == "babel" and clique["examples"] in ([[DOID_CF, CF]], [[CF, DOID_CF]])

    mention = found[frozenset({"notes:(no class)", "clinic:Disease"})]
    assert mention["links"] == 1 and "nodes" not in next(x for x in (mention["a"], mention["b"]) if x["kg"] == "notes")
    assert len(found) == 5 == len(result["crosswalks"])  # and not owl:Thing, which is not data


async def test_links_into_another_clique_are_not_followed():
    """As in the explorer: the KG "wrong" says CF is asthma, which the cliques keep apart."""
    data = {"a": [(CF, RDF_TYPE, iri(EX + "Disease"))], "b": [(ASTHMA, RDF_TYPE, iri(EX + "Disease"))], "wrong": [(CF, EXACT, iri(ASTHMA))],
            "cliques": [(CF, EXACT, iri(CF)), (ASTHMA, EXACT, iri(ASTHMA))]}
    assert (await run(data))[1]["crosswalks"] == []
    assert len((await run({**data, "cliques": []}))[1]["crosswalks"]) == 1


async def test_numbers_are_scaled_from_the_sample(monkeypatch):
    monkeypatch.setattr(survey, "SAMPLE", 4)
    data = {"big": [(f"{EX}n{i}", RDF_TYPE, iri(EX + "Big")) for i in range(40)], "also": [(f"{EX}n{i}", RDF_TYPE, iri(EX + "Also")) for i in range(40)],
            "cliques": []}
    [c] = (await run(data))[1]["crosswalks"]
    assert c["links"] == 40 and c["estimated"] and c["a"]["linked"] == c["b"]["linked"] == 40
    monkeypatch.setattr(survey, "LEAST", 5)  # too few hits to tell
    assert (await run(data))[1]["crosswalks"] == []


async def test_failed_requests_are_reported(monkeypatch):
    from mcp_kgf_navigator.kgf import KGFError
    ex = Explorer(Settings(equivalence_kg="cliques"), kgf=FakeKGF(DATA))  # type: ignore[arg-type]
    sample = ex.kgf.sample

    async def fails(ds, *args, **kwargs):
        if ds == "mesh":
            raise KGFError("down")
        return await sample(ds, *args, **kwargs)
    monkeypatch.setattr(ex.kgf, "sample", fails)
    assert (await survey.Survey(ex).run())["failed"] == ["mesh"]


@pytest.fixture
async def saved(tmp_path, monkeypatch):
    """An Explorer whose crosswalks are those of DATA, in a file."""
    ex, result = await run()
    await survey.name_examples(ex, result["crosswalks"])
    path = tmp_path / "crosswalks.json"
    path.write_text(json.dumps({"made": "2026-12-12", "sample": 500, "classes": 40, "kgs": {k: "v1" for k in result["kgs"] if k != "notes"} | {"drugs": "v0"},
                                "crosswalks": result["crosswalks"]}))
    monkeypatch.setattr(cw, "DATA", path)
    cw.load.cache_clear()
    yield ex
    cw.load.cache_clear()


async def test_reading(saved):
    out = await cw.crosswalks(saved, "chem")
    assert {x["kg"] for c in out["crosswalks"] for x in (c["a"], c["b"])} == {"chem", "mesh", "drugs"}
    assert out["changed"] == ["drugs"] and set(out["missing"]) == {"notes", "mappings", "cliques"}
    assert any("compound 0" in e for c in out["crosswalks"] for e in c["examples"])
    assert "2 other KGs" in cw.crosswalks_text(out)
    everything = await cw.crosswalks(saved)
    pairs = {frozenset((p["a"], p["b"])): p for p in everything["pairs"]}
    assert pairs[frozenset(("mesh", "drugs"))] | {"a": 0, "b": 0} == {"a": 0, "b": 0, "count": 2, "links": 4, "estimated": False, "method": "identifier"}
    assert "crosswalks" not in everything


async def test_only_kgs_in_use(saved):
    saved.kgf.data = {k: v for k, v in saved.kgf.data.items() if k != "mesh"}
    out = await cw.crosswalks(saved)
    assert not any("mesh" in (p["a"], p["b"]) for p in out["pairs"])


async def test_tool(saved, monkeypatch):
    from mcp_kgf_navigator import server
    monkeypatch.setattr(server, "_ex", lambda ctx: saved)
    assert (await server.explorer_crosswalks(None, kg="chem"))["kg"] == "chem"
    assert (await server.explorer_crosswalks(None))["pairs"]
    with pytest.raises(ToolError):
        await server.explorer_crosswalks(None, kg="nope")
    tool = next(t for t in await server.mcp.list_tools() if t.name == "explorer_crosswalks")
    assert tool.meta["ui"]["visibility"] == ["app"]


def test_the_data_file():
    """The file in the package: complete, and small enough to send for one KG at a time."""
    cw.load.cache_clear()
    data = cw.load()
    assert len(data["kgs"]) > 40 and len(data["crosswalks"]) > 300
    per_kg = {k: [c for c in data["crosswalks"] if k in (c["a"]["kg"], c["b"]["kg"])] for k in data["kgs"]}
    assert max(len(json.dumps(v)) for v in per_kg.values()) < 400_000
    for c in data["crosswalks"]:
        assert all(x.get("linked") != 0 for x in (c["a"], c["b"]))
        assert c["method"] in cw.METHODS and c["links"] > 0 and c["examples"] and bool(c["via"]) == (c["method"] == "link")
        assert {c["a"]["kg"], c["b"]["kg"]} <= set(data["kgs"])
