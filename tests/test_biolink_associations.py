"""Biolink associations (biolink:subject / predicate / object), as gene-expression-atlas-okn,
oard-kg and nestkg store relationships: shown as the relationship they state, like RDF statements."""

from conftest import BL, EX, RDF, FakeKGF, iri, lit

from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer
from mcp_kgf_navigator.paths import connect
from mcp_kgf_navigator.terms import RDF_TYPE, RDFS_LABEL, is_statement_class

DOUBLE = "http://www.w3.org/2001/XMLSchema#double"
ASSAY, GENE, GENE2, STUDY = EX + "assay1", EX + "exosc6", EX + "gene2", EX + "study1"
ECO = "http://purl.obolibrary.org/obo/ECO_0007672"
AS1, AS2, AS3, ST = EX + "assoc1", EX + "assoc2", EX + "assoc3", EX + "st1"


def _graph() -> Explorer:
    """Assay 1 affects the expression of EXOSC6 (log2fc 2.2, with a supporting study and an
    evidence code) and gene 2 (log2fc -1.1), only by associations; gene 2 is also in an RDF
    statement (a KG can use both, as nestkg)."""
    data = [
        (ASSAY, RDF_TYPE, iri(BL + "Assay")), (ASSAY, RDFS_LABEL, lit("'non-small cell lung cancer' vs 'normal'")),
        (GENE, RDF_TYPE, iri(BL + "Gene")), (GENE, RDFS_LABEL, lit("EXOSC6")),
        (GENE2, RDF_TYPE, iri(BL + "Gene")), (GENE2, RDFS_LABEL, lit("GENE2")),
        (STUDY, RDF_TYPE, iri(BL + "Study")), (STUDY, RDFS_LABEL, lit("study 1")),
        (AS1, RDF_TYPE, iri(BL + "GeneExpressionMixin")), (AS1, BL + "category", iri(BL + "Association")),
        (AS1, BL + "subject", iri(ASSAY)), (AS1, BL + "predicate", iri(BL + "affects_expression_of")),
        (AS1, BL + "object", iri(GENE)), (AS1, EX + "log2fc", lit("2.2", DOUBLE)),
        (AS1, BL + "has_supporting_studies", iri(STUDY)), (AS1, BL + "has_evidence", iri(ECO)),
        (AS2, RDF_TYPE, iri(BL + "GeneExpressionMixin")),
        (AS2, BL + "subject", iri(ASSAY)), (AS2, BL + "predicate", iri(BL + "affects_expression_of")),
        (AS2, BL + "object", iri(GENE2)), (AS2, EX + "log2fc", lit("-1.1", DOUBLE)),
        (ST, RDF_TYPE, iri(RDF + "Statement")), (ST, RDF + "subject", iri(GENE2)),
        (ST, RDF + "predicate", iri(EX + "interacts_with")), (ST, RDF + "object", iri(GENE)),
        (ST, EX + "score", lit("0.5", DOUBLE)),
    ]
    return Explorer(Settings(), kgf=FakeKGF({"gx": data}))  # type: ignore[arg-type]


def _ids(nodes):
    return {n["identifier"] for n in nodes}


async def test_association_is_the_relationship():
    nb = await _graph().neighborhood("gx", GENE, 25, None, same_as=False)
    assert _ids(nb["nodes"]) == {GENE, ASSAY, GENE2}  # no association, study or predicate nodes
    edges = {e["type"]: e for e in nb["edges"]}
    assert set(edges) == {"biolink:affects_expression_of", "interacts_with"}
    e = edges["biolink:affects_expression_of"]
    assert (e["source"], e["target"]) == (f"gx|{ASSAY}", f"gx|{GENE}")
    # Its values, links as CURIEs; not its class, category or own links.
    assert e["properties"] == {"log2fc": 2.2, "biolink:has_supporting_studies": "http://example.org/study1",
                               "biolink:has_evidence": "ECO:0007672"}
    assert edges["interacts_with"]["properties"] == {"score": 0.5}  # the RDF statement, in the same KG


async def test_filter_on_association_properties():
    ex = _graph()
    nb = await ex.neighborhood("gx", ASSAY, 25, "edge.log2fc > 1", same_as=False)
    assert _ids(nb["nodes"]) == {ASSAY, GENE}
    nb = await ex.neighborhood("gx", ASSAY, 25, "edge.log2fc < 0", same_as=False)
    assert _ids(nb["nodes"]) == {ASSAY, GENE2}


async def test_association_is_one_hop():
    r = await connect(_graph(), [("gx", GENE), ("gx", GENE2)], max_hops=3)
    assert r["pairs"][0]["length"] == 1  # GENE2 -interacts_with-> EXOSC6 (an RDF statement)
    r = await connect(_graph(), [("gx", ASSAY), ("gx", GENE)], max_hops=3)
    assert r["pairs"][0]["length"] == 1  # through the association, not its node
    assert _ids(r["nodes"]) == {ASSAY, GENE}


async def test_relationship_schema_of_associations():
    schema = {r["type"]: r for r in await _graph().relationship_schema("gx")}
    assert schema["biolink:affects_expression_of"]["properties"]["log2fc"] == "number"
    assert schema["biolink:affects_expression_of"]["subjects"] == ["Assay"]
    assert schema["interacts_with"]["properties"] == {"score": "number"}


async def test_association_classes_are_not_looked_up():
    ex = _graph()
    keys = {e["key"] for e in await ex.menu_labels()}
    assert not {"gx|GeneExpressionMixin", "gx|Statement"} & keys and "gx|Gene" in keys
    assert all(is_statement_class(BL + c) for c in ("Association", "GeneExpressionMixin",
                                                    "PhenotypicFeatureToPhenotypicFeatureAssociation"))
    assert not is_statement_class(BL + "Gene")
