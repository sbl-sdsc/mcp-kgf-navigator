"""Against the live KGF service (apps.okn.us): `uv run pytest -m integration`."""

import pytest

from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer
from mcp_kgf_navigator.paths import connect
from mcp_kgf_navigator.schema_graph import schema_graph

pytestmark = pytest.mark.integration

CFTR = "http://identifiers.org/ncbigene/1080"
CF = "http://purl.obolibrary.org/obo/MONDO_0009061"
IVACAFTOR = "http://identifiers.org/drugbank/DB08820"
IVACAFTOR_MESH = "http://id.nlm.nih.gov/mesh/C545203"  # babel leads its clique with another id


@pytest.fixture
async def live():
    ex = Explorer(Settings())
    yield ex
    await ex.close()


async def test_live_autocomplete(live):
    r = await live.autocomplete("rdkg", "Gene", "CFT", 5)
    assert r["suggestions"][0]["identifier"] == CFTR


async def test_live_neighborhood_same_as(live):
    nb = await live.neighborhood("rdkg", CF, 5, None)
    assert nb["center"]["name"] == "cystic fibrosis"
    same = [r for r in nb["relationships"] if r.get("same_as")]
    assert same and any(kg == "ubergraph" for kg, _ in same[0]["neighbor_kgs"])


async def test_live_connect_across_kgs(live):
    r = await connect(live, [("rdkg", CFTR), ("ubergraph", CF)], max_hops=3)
    assert r["pairs"] and r["pairs"][0]["length"] == 2


async def test_live_connect_tree_or_all_pairs(live):
    # CFTR - cystic fibrosis - ivacaftor: the tree joins each to the disease; all_pairs also draws
    # CFTR - ivacaftor, which the tree leaves to go through the disease.
    nodes = [("rdkg", CFTR), ("rdkg", CF), ("rdkg", IVACAFTOR)]
    tree = await connect(live, nodes, max_hops=3)
    every = await connect(live, nodes, max_hops=3, all_pairs=True)
    for r in (tree, every):
        assert len(r["groups"]) == 1 and not r["timed_out"]
    links = {(p["a"], p["b"]): p["length"] for p in tree["pairs"]}
    pairs = {(p["a"], p["b"]): p["length"] for p in every["pairs"]}
    gene_drug = (f"rdkg|{CFTR}", f"rdkg|{IVACAFTOR}")
    assert len(links) == 2 and gene_drug not in links
    assert len(pairs) == 3 and pairs[gene_drug] == 2
    assert links.items() <= pairs.items()  # the tree's links, drawn the same


async def test_live_connect_equivalents_from_any_identifier(live):
    """The explorer's case: ivacaftor picked by its MeSH id (search's first hit), then Merge set
    to Equivalent IDs. Its clique reaches DrugBank's ivacaftor in rdkg, where all three connect."""
    from mcp_kgf_navigator import paths
    copies = [await live.copies_of(i, True) for i in (CFTR, IVACAFTOR_MESH, CF)]
    assert ("rdkg", IVACAFTOR) in copies[1]
    r = await paths.connect_options(live, copies, 4, all_pairs=True)
    assert len(r["groups"]) == 1 and len(r["pairs"]) == 3
    assert f"rdkg|{IVACAFTOR}" in r["terminals"]


async def test_live_schema_graph(live):
    s = await schema_graph(live, "oard-kg")  # its disease and phenotype links are stated only by statements
    edges = {(s["classes"][a]["label"], s["types"][t]["type"], s["classes"][b]["label"]): est for a, t, b, _, est in s["edges"]}
    assert edges[("Disease", "biolink:positively_correlated_with", "PhenotypicFeature")]
    assert not edges[("Study", "biolink:has_study_results", "LogOddsAnalysisResult")]
