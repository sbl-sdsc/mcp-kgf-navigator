"""Which neighbors are shown when there are more than fit: the best first (neighbor_ranking)."""

import pytest
from conftest import EX, RDF, FakeKGF, iri, lit
from mcp_kgf_navigator import explorer
from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer
from mcp_kgf_navigator.kgf import KGFError
from mcp_kgf_navigator.neighbor_ranking import Ranking, rank_choice, rank_kind, sort_key
from mcp_kgf_navigator.terms import RDF_TYPE, RDFS_LABEL

DOUBLE = "http://www.w3.org/2001/XMLSchema#double"
P = {0: 0.5, 1: 0.0, 2: 0.0, 3: 0.01, 4: 0.9}  # gene 5 has none
FC = {0: 9.0, 1: 1.0, 2: -3.0, 3: 0.1, 4: 0.2, 5: 5.0}


@pytest.mark.parametrize(("prop", "kind"), [
    ("score", (0, "highest")), ("digcfdekg:weight", (0, "highest")), ("x:adj_p_value", (1, "lowest")),
    ("nominal_p", (1, "lowest")), ("P_value", (1, "lowest")), ("q_value", (1, "lowest")), ("neg_log10_p_value", (1, "highest")),
    ("log2fc", (2, "largest")), ("lnfc", (2, "largest")), ("Log2FoldChange", (2, "largest")), ("deltaLog2Ratio", (2, "largest")),
    ("SE_of_Log2FoldChange", (None, "lowest")), ("evidenceCount", (3, "highest")), ("year", (None, "highest")),
])
def test_what_a_property_name_says(prop, kind):
    assert rank_kind(prop) == kind


def test_choice():
    r = rank_choice([("log2fc", 50, 50), ("adj_p_value", 50, 9), ("Entrez_ID_A", 50, 50), ("year", 50, 3), ("score", 50, 1)], 50)
    assert r == Ranking("adj_p_value", "log2fc", ("adj_p_value", "log2fc", "year"))  # no ids, nothing constant
    assert rank_choice([("score", 9, 9), ("year", 50, 3)], 50) == Ranking(None, None, ("score", "year"))  # on too few
    assert rank_choice([("score", 9, 9), ("year", 50, 3)], 50, "year").by == "year"
    assert sort_key("log2fc", [1.0, -4.0]) < sort_key("log2fc", [3.0]) < sort_key("log2fc", [])


def _assay(numbers=True) -> Explorer:
    data = [(EX + "a", RDF_TYPE, iri(EX + "Assay")), (EX + "a", RDFS_LABEL, lit("assay"))]
    for g in range(6):
        st = f"{EX}st{g}"
        data += [(f"{EX}g{g}", RDF_TYPE, iri(EX + "Gene")), (f"{EX}g{g}", RDFS_LABEL, lit(f"gene {g}")),
                 (EX + "a", EX + "measured", iri(f"{EX}g{g}")), (st, RDF_TYPE, iri(RDF + "Statement")),
                 (st, RDF + "subject", iri(EX + "a")), (st, RDF + "predicate", iri(EX + "measured")), (st, RDF + "object", iri(f"{EX}g{g}"))]
        if numbers:
            data += [(st, EX + "log2fc", lit(str(FC[g]), DOUBLE))]
            data += [(st, EX + "adj_p_value", lit(str(P[g]), DOUBLE))] if g in P else []
    return Explorer(Settings(), kgf=FakeKGF({"kg": data}))


async def _shown(ex, limit, flt=None, **kw):
    nb = await ex.neighborhood("kg", EX + "a", limit, flt, same_as=False, **kw)
    [rel] = [r for r in nb["relationships"] if r["type"].endswith("measured")]
    return [e["target"].rsplit("/", 1)[-1] for e in nb["edges"] if e["type"].endswith("measured")], rel, nb


@pytest.mark.parametrize("read", [5000, 1])  # the assay's statements are few, or read only to rank
async def test_best_neighbors_first(monkeypatch, read):
    monkeypatch.setattr(explorer, "STATEMENT_READ", read)
    ex = _assay()
    got, rel, nb = await _shown(ex, 3)
    assert got == ["g2", "g1", "g3"]  # both p-values 0: the larger change first
    assert (rel["ranked_by"].split(":")[-1], rel["rank_order"], rel["shown"], rel["total"]) == ("adj_p_value", "lowest", 3, 6)
    assert len(rel["rank_options"]) == 2 and nb["edges"][0]["properties"]
    assert (await _shown(ex, 5))[0] == ["g2", "g1", "g3", "g0", "g4"]  # more keeps those shown
    fc = next(o for o in rel["rank_options"] if o.endswith("log2fc"))
    assert (await _shown(ex, 3, rank_by={rel["type"]: fc}))[0] == ["g0", "g5", "g2"]
    got, rel, _ = await _shown(ex, 2, "edge.adj_p_value > 0.001")
    assert got == ["g3", "g0"] and rel["total"] == 3
    assert "ranked_by" not in (await _shown(ex, 25))[1]  # all are shown


async def test_merged_neighborhood_is_ranked():
    nb = await _assay().merged_neighborhood(EX + "a", 2, None, first="kg")
    [rel] = [r for r in nb["relationships"] if r["type"].endswith("measured")]
    assert rel["ranked_by"].endswith("adj_p_value") and rel["shown"] == 2
    assert {e["target"].rsplit("/", 1)[-1] for e in nb["edges"]} == {"g1", "g2"}


async def test_unranked_when_there_is_nothing_to_rank_by_or_it_fails(monkeypatch):
    got, rel, _ = await _shown(_assay(numbers=False), 3)
    assert len(got) == 3 and "ranked_by" not in rel
    ex = _assay()

    async def busy(*_a, **_k):
        raise KGFError("KGF 429: busy", 429)
    monkeypatch.setattr(ex, "_numbers", busy)
    got, rel, _ = await _shown(ex, 3)
    assert len(got) == 3 and rel["total"] == 6 and "ranked_by" not in rel


async def test_nodes_have_their_symbol():
    """A gene's symbol, when its KG has them, also when merged (HTML entities as characters)."""
    data = [(EX + "g", RDF_TYPE, iri(EX + "Gene")), (EX + "g", RDFS_LABEL, lit("Encodes a protein")), (EX + "g", EX + "symbol", lit("&#946;1-COP")),
            (EX + "h", RDF_TYPE, iri(EX + "Gene")), (EX + "g", EX + "near", iri(EX + "h"))]
    ex = Explorer(Settings(), kgf=FakeKGF({"kg": data}))
    nodes = await ex.nodes("kg", [EX + "g", EX + "h"])
    assert (nodes[EX + "g"]["symbol"], nodes[EX + "g"]["name"]) == ("\u03b21-COP", "Encodes a protein")
    assert "symbol" not in nodes[EX + "h"]
    assert (await ex.merged_neighborhood(EX + "g", 5, None, first="kg"))["center"]["symbol"] == "\u03b21-COP"
