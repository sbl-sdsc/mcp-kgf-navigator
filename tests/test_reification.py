"""RDF reification: statement nodes are shown as the relationship they state, with its properties."""

import pytest
from conftest import A, B, C, EX, GENE, GENE_NCBI, RDF, ST1, ST2, FakeKGF, iri, lit
from mcp_kgf_navigator import explorer
from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer, ExplorerError
from mcp_kgf_navigator.paths import connect
from mcp_kgf_navigator.terms import RDF_TYPE, RDFS_LABEL

REAL_ONTOLOGY_NAMES = Explorer.ontology_names  # before conftest's autouse fixture stubs it


def ids(nodes):
    return {n["identifier"] for n in nodes}


async def test_menu_has_no_statement_class(ex):
    assert "kg3|Statement" not in {e["key"] for e in await ex.menu_labels()}


async def test_neighborhood_hides_statements(ex):
    nb = await ex.neighborhood("kg3", A, 25, None, same_as=False)
    assert ids(nb["nodes"]) == {A, B, C}
    assert {(r["type"], r["direction"], r["total"]) for r in nb["relationships"]} == {
        ("measured", "out", 1), ("affects", "out", 1)}
    edges = {e["type"]: e for e in nb["edges"]}
    assert set(edges) == {"measured", "affects"}  # no rdf:subject / rdf:object / rdf:predicate
    assert edges["measured"]["properties"] == {"score": 0.9}  # from ST1, on the direct triple
    assert edges["affects"]["properties"] == {"score": 0.1}  # stated only by ST2
    assert edges["affects"]["source"] == f"kg3|{A}" and edges["affects"]["target"] == f"kg3|{C}"
    assert nb["type_properties"]["measured"] == {"score": "number"}


async def test_neighborhood_incoming(ex):
    nb = await ex.neighborhood("kg3", C, 25, None, same_as=False)
    assert ids(nb["nodes"]) == {C, A}
    [e] = nb["edges"]
    assert (e["type"], e["source"], e["properties"]) == ("affects", f"kg3|{A}", {"score": 0.1})


async def test_filter_on_relationship_properties(ex):
    nb = await ex.neighborhood("kg3", A, 25, "edge.score > 0.5", same_as=False)
    assert ids(nb["nodes"]) == {A, B}
    nb = await ex.neighborhood("kg3", A, 25, "score < 0.5", same_as=False)  # unscoped: the relationship's
    assert ids(nb["nodes"]) == {A, C}
    # A relationship type without the property is not judged (as a node class without it).
    nb = await ex.neighborhood("kg3", A, 25, "edge.weight > 1 and edge.score > 0.5", same_as=False)
    assert ids(nb["nodes"]) == {A, B}


async def test_node_list(ex):
    data = await ex.node_list([f"kg3|{A}", f"kg3|{B}", f"kg3|{C}"], None, None, None)
    edges = {e["type"]: e["properties"] for e in data["edges"]}
    assert edges == {"measured": {"score": 0.9}, "affects": {"score": 0.1}}


async def test_statement_is_one_hop(ex):
    r = await connect(ex, [("kg3", B), ("kg3", C)], max_hops=3)
    pair = r["pairs"][0]
    assert pair["length"] == 2  # B <-measured- A -affects-> C, not through the statement nodes
    assert ids(r["nodes"]) == {A, B, C}
    assert {e["type"]: e["properties"] for e in r["edges"]} == {"measured": {"score": 0.9}, "affects": {"score": 0.1}}


async def test_search_skips_statements(ex):
    r = await ex.autocomplete("kg3", "*", "gene", 10)
    assert ST1 not in ids(r["suggestions"]) and ST2 not in ids(r["suggestions"])


def _hub_graph() -> Explorer:
    """Assay 0 measured 6 genes, with a log2fc each (gene 5: none); 9 other assays measured them too,
    so that the genes have many more statements than the assay."""
    data = []
    for g in range(6):
        data += [(f"{EX}g{g}", RDF_TYPE, iri(EX + "Gene")), (f"{EX}g{g}", RDFS_LABEL, lit(f"gene {g}"))]
    for a in range(10):
        data += [(f"{EX}a{a}", RDF_TYPE, iri(EX + "Assay")), (f"{EX}a{a}", RDFS_LABEL, lit(f"assay {a}"))]
    for a in [*range(1, 10), 0]:  # assay 0 last: its statements are the last ones read for a gene
        for g in range(6):
            st = f"{EX}st{a}_{g}"
            data += [(f"{EX}a{a}", EX + "measured", iri(f"{EX}g{g}")),
                     (st, RDF_TYPE, iri(RDF + "Statement")), (st, RDF + "subject", iri(f"{EX}a{a}")),
                     (st, RDF + "predicate", iri(EX + "measured")), (st, RDF + "object", iri(f"{EX}g{g}"))]
            if g < 5:
                data.append((st, EX + "log2fc", lit(str(g - 2.0), "http://www.w3.org/2001/XMLSchema#double")))
    # Assay 10 measured nothing (as an assay of another kind).
    data += [(EX + "study", RDF_TYPE, iri(EX + "Study")), (EX + "study", EX + "performed", iri(EX + "a0")),
             (EX + "study", EX + "performed", iri(EX + "a10")),
             (EX + "a10", RDF_TYPE, iri(EX + "Assay")), (EX + "a10", RDFS_LABEL, lit("assay 10"))]
    return Explorer(Settings(), kgf=FakeKGF({"hub": data}))


def _found(nb):
    return {e["target"].rsplit("/", 1)[-1] for e in nb["edges"] if e["type"].endswith("measured")}


async def test_hub_neighbors_do_not_hide_relationship_properties(monkeypatch):
    ex = _hub_graph()
    monkeypatch.setattr(explorer, "STATEMENT_READ", 1)  # the assay's statements are not read up front
    monkeypatch.setattr(explorer, "STATEMENT_ROWS", 20)  # fewer than the genes' 60 statements
    for ask in (explorer.STATEMENT_ASK, 0):  # asking the assay's statements at once, or after the genes'
        monkeypatch.setattr(explorer, "STATEMENT_ASK", ask)
        nb = await ex.neighborhood("hub", EX + "a0", 25, None, same_as=False)
        values = {e["target"].rsplit("/", 1)[-1]: e["properties"].get("log2fc") for e in nb["edges"] if e["type"].endswith("measured")}
        assert values == {"g0": -2.0, "g1": -1.0, "g2": 0.0, "g3": 1.0, "g4": 2.0, "g5": None}
        # With and without `edge.`: the same, without g5, which has no value where its type has one.
        for text in ("|edge.log2fc| > 0.5", "|log2fc| > 0.5", "|`log2fc`| > 0.5"):
            nb = await ex.neighborhood("hub", EX + "a0", 25, text, same_as=False)
            assert _found(nb) == {"g0", "g1", "g3", "g4"} and "unchecked" not in nb


async def test_unread_relationship_properties_are_unknown(monkeypatch):
    ex = _hub_graph()
    monkeypatch.setattr(explorer, "STATEMENT_READ", 1)
    monkeypatch.setattr(explorer, "STATEMENT_ROWS", 3)  # neither end can be read in full
    for text in ("|edge.log2fc| > 100", "|log2fc| > 100"):
        nb = await ex.neighborhood("hub", EX + "a0", 25, text, same_as=False)
        assert nb["unchecked"] == len(_found(nb)) > 0 and "not checked" in nb["note"]


async def test_relationship_properties_one_step_further():
    ex = _hub_graph()
    ids = [f"hub|{EX}{x}" for x in ("a0", "a10", "g1", "study")]
    r = await ex.relationship_properties(ids, ["hub|Assay", "hub|Study"])
    assert r["types"] == {"measured": {"log2fc": "number"}}
    # By node: what each has (not assay 10, of the same class); by class: what its nodes can have.
    assert [r["nodes"][i] for i in ids] == [["measured"], [], ["measured"], []]
    assert r["labels"] == {"hub|Assay": ["measured"], "hub|Study": []}
    with pytest.raises(ExplorerError):
        await ex.relationship_properties(labels=["Assay"])
    with pytest.raises(ExplorerError):
        await ex.relationship_properties([f"*|{EX}a0"])
    # Set before expanding: the study's relationships lack it, and pass.
    nb = await ex.neighborhood("hub", EX + "study", 25, "|log2fc| > 1.5", same_as=False)
    assert len(nb["edges"]) == 2


async def test_relationship_properties_of_a_merged_node():
    """A merged node's IRI is the canonical form; its KG can have another (NCBI's for a gene)."""
    st = EX + "st"
    data = [(GENE_NCBI, RDF_TYPE, iri(EX + "Gene")), (A, RDF_TYPE, iri(EX + "Assay")), (A, EX + "measured", iri(GENE_NCBI)),
            (st, RDF + "subject", iri(A)), (st, RDF + "predicate", iri(EX + "measured")), (st, RDF + "object", iri(GENE_NCBI)),
            (st, EX + "log2fc", lit("2.5", "http://www.w3.org/2001/XMLSchema#double"))]
    ex = Explorer(Settings(), kgf=FakeKGF({"kg9": data}))
    r = await ex.relationship_properties([f"kg9|{GENE}", f"kg9|{EX}nothing"])
    assert r["nodes"] == {f"kg9|{GENE}": ["measured"], f"kg9|{EX}nothing": []}
    assert r["types"] == {"measured": {"log2fc": "number"}}


async def test_relationship_properties_stated_only_by_statements():
    """A type with no direct triples to count is taken from the node's class: gene B is not in an
    `affects` relationship, but gene C, of its class, is."""
    ex = Explorer(Settings(), kgf=FakeKGF({"kg3": __import__("conftest").DATA["kg3"]}))
    r = await ex.relationship_properties([f"kg3|{A}", f"kg3|{B}"])
    assert r["nodes"] == {f"kg3|{A}": ["affects", "measured"], f"kg3|{B}": ["affects", "measured"]}
    assert r["types"] == {"affects": {"score": "number"}, "measured": {"score": "number"}}


async def test_class_names_from_other_kgs():
    """A class named by an identifier gets the label a KG gives it: its own KG first, then
    ubergraph, then any other; also under its OBO PURL. Readable classes and unlabelled ones are
    left out, and so is a label that only repeats the identifier."""
    efo, bao, naics = "http://www.ebi.ac.uk/efo/EFO_0000651", "http://www.bioassayontology.org/bao#BAO_0003059", EX + "NAICS332812"
    obi = "http://purl.obolibrary.org/obo/OBI_0000070"
    ncit = "http://purl.obolibrary.org/obo/NCIT_C43366"
    data = {
        "kgA": [(A, RDF_TYPE, iri(efo)), (B, RDF_TYPE, iri(bao)), (C, RDF_TYPE, iri(EX + "Gene")),
                (EX + "d", RDF_TYPE, iri(naics)), (naics, RDFS_LABEL, lit("NAICS 332812")), (EX + "e", RDF_TYPE, iri(obi)),
                (EX + "i", RDF_TYPE, iri(ncit))],
        "kgB": [(EX + "f", RDF_TYPE, iri(obi)), (obi, RDFS_LABEL, lit("assay (kgB)"))],
        "ubergraph": [(obi, RDFS_LABEL, lit("assay")), (ncit, RDFS_LABEL, lit("Neoplasm")), (EX + "g", RDF_TYPE, iri(EX + "Thing"))],
        "babel": [("http://purl.obolibrary.org/obo/EFO_0000651", RDFS_LABEL, lit("phenotype")), (EX + "h", RDF_TYPE, iri(EX + "Thing"))],
    }
    ex = Explorer(Settings(), kgf=FakeKGF(data))
    names = await ex.class_names()
    # kgA has OBI_0000070 without a label: kgB, which has it too, names it before ubergraph.
    assert names == {"EFO_0000651": "phenotype", "OBI_0000070": "assay (kgB)", "NCIT_C43366": "Neoplasm"}
    assert await ex.class_names() is names  # read once


async def test_filter_reads_all_relationships_up_to_its_limit(monkeypatch):
    """A filter is applied to every relationship (not only each type's first FILTER_FETCH), up to
    FILTER_READ in all, the smallest types first; past that, it says how many it checked."""
    data = [(EX + "hub", RDF_TYPE, iri(EX + "Hub"))]
    for i in range(30):
        data += [(EX + "hub", EX + "many", iri(f"{EX}m{i}")), (f"{EX}m{i}", RDFS_LABEL, lit(f"m {'yes' if i >= 25 else 'no'}"))]
    for i in range(5):
        data += [(f"{EX}f{i}", EX + "few", iri(EX + "hub")), (f"{EX}f{i}", RDFS_LABEL, lit(f"f {'yes' if i == 4 else 'no'}"))]
    ex = Explorer(Settings(), kgf=FakeKGF({"hub": data}))
    monkeypatch.setattr(explorer, "FILTER_FETCH", 3)
    monkeypatch.setattr(explorer, "FILTER_READ", 100)
    nb = await ex.neighborhood("hub", EX + "hub", 50, "name contains yes", same_as=False)
    totals = {g["type"]: (g["total"], g.get("approximate", False)) for g in nb["relationships"]}
    assert totals == {"many": (5, False), "few": (1, False)}  # m25-m29: past the first 3
    assert (nb["filter_checked"], nb["filter_of"]) == (35, 35) and "note" not in nb
    # Too many to read all: "few" (smaller) in full, "many" up to what is left.
    monkeypatch.setattr(explorer, "FILTER_READ", 20)
    nb = await ex.neighborhood("hub", EX + "hub", 50, "name contains yes", same_as=False)
    totals = {g["type"]: g["total"] for g in nb["relationships"]}
    assert totals == {"few": 1}  # m25-m29 are among the 15 of "many" not read
    assert 20 <= nb["filter_checked"] < nb["filter_of"] == 35  # outgoing ones are read LIST_LIMIT + 1 at least
    assert f"applied to {nb['filter_checked']} of this node's 35 relationships" in nb["note"]


async def test_class_names_from_the_ontology_lookup(monkeypatch):
    """A class no KG names (SIO_010043 in nestkg) is named by the ontology lookup service, which
    is asked only for those; with no service set, it is not asked."""
    sio, bao = "http://semanticscience.org/resource/SIO_010043", "http://www.bioassayontology.org/bao#BAO_0003059"
    data = {"kgA": [(A, RDF_TYPE, iri(sio)), (B, RDF_TYPE, iri(bao)), (bao, RDFS_LABEL, lit("perturbagen"))]}
    asked = []

    async def lookup(self, forms, *args):
        asked.append(set(forms))
        return {sio: "protein"}

    monkeypatch.setattr(Explorer, "ontology_names", lookup)
    names = await Explorer(Settings(), kgf=FakeKGF(data)).class_names()
    assert names == {"SIO_010043": "protein", "BAO_0003059": "perturbagen"} and asked == [{sio}]
    names = await Explorer(Settings(ontology_lookup=""), kgf=FakeKGF(data)).class_names()
    assert names == {"BAO_0003059": "perturbagen"} and len(asked) == 1


async def test_ontology_names_from_ols(monkeypatch):
    """OLS answers: the defining ontology's label first (sio for SIO_...), else the commonest; an
    IRI form it does not know is followed by the next form, then by the bare id."""
    import httpx2 as httpx
    sio, chem = "http://semanticscience.org/resource/SIO_010043", "http://purl.obolibrary.org/obo/CHEMINF_000568"
    answers = {("iri", sio): [("cco", "protein entity"), ("sio", "protein"), ("gexo", "protein entity")],
               ("short_form", "CHEMINF_000568"): [("cheminf", "DSSTOX substance identifier")]}
    seen = []

    def handler(request):
        (key, value), = request.url.params.items()
        seen.append((key, value))
        terms = [{"ontology_name": o, "label": lbl} for o, lbl in answers.get((key, value), [])]
        return httpx.Response(200, json={"_embedded": {"terms": terms}} if terms else {})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(Explorer, "ontology_names", REAL_ONTOLOGY_NAMES)  # not conftest's stub
    ex = Explorer(Settings(), kgf=FakeKGF({}))
    names = await ex.ontology_names({sio: [sio], chem: [chem]})
    assert names == {sio: "protein", chem: "DSSTOX substance identifier"}
    assert ("iri", chem) in seen and ("short_form", "CHEMINF_000568") in seen


async def test_class_names_of_a_kgs_own_copy_of_an_ontology_id():
    """A KG's own IRI for an ontology class (nikg's metadata.phila.gov/mesh_D005842) is named by
    the KG that has the class under its usual IRI (biobricks-mesh: id.nlm.nih.gov/mesh/D005842)."""
    own = "https://metadata.phila.gov/mesh_D005842"
    data = {"nikg": [(A, RDF_TYPE, iri(own))],
            "biobricks-mesh": [("http://id.nlm.nih.gov/mesh/D005842", RDFS_LABEL, lit("Geographic Locations"))]}
    assert await Explorer(Settings(), kgf=FakeKGF(data)).class_names() == {"mesh_D005842": "Geographic Locations"}


async def test_class_names_of_naics_and_standards():
    """NAICS classes (also securechainkg's NAICS332710.0, and 3-digit ones) are named after fiokg's
    NAICS codes, skipping a label that repeats the code; a code the current NAICS lacks by the code
    it is in. Certification standards no KG names get their subject from the built-in table."""
    su = "http://asu.edu/semantics/SUDOKN/"
    naics = "http://w3id.org/fio/v1/naics#NAICS-"
    data = {
        "sudokn": [(EX + "a", RDF_TYPE, iri(su + "NAICS332812")), (su + "NAICS332812", RDFS_LABEL, lit("NAICS 332812")),
                   (EX + "b", RDF_TYPE, iri(su + "NAICS339")), (EX + "c", RDF_TYPE, iri(su + "ISO9001")),
                   (EX + "d", RDF_TYPE, iri(su + "NAICS332115.0"))],
        "fiokg": [(naics + "332812", RDFS_LABEL, lit("Metal Coating ")), (naics + "339", RDFS_LABEL, lit("Miscellaneous Manufacturing")),
                  (naics + "33211", RDFS_LABEL, lit("Forging and Stamping"))],
    }
    assert await Explorer(Settings(), kgf=FakeKGF(data)).class_names() == {
        "NAICS332812": "NAICS 332812: Metal Coating", "NAICS339": "NAICS 339: Miscellaneous Manufacturing",
        "ISO9001": "ISO 9001: quality management systems",
        "NAICS332115.0": "NAICS 332115 (in 33211: Forging and Stamping)"}


async def test_class_named_by_its_only_member():
    """A class no KG names, with one member that has a name (kwg-hazards' BI00869, whose member
    is BI0086 "Trypanosomiasis (Human)"), is named after it; not one of several members."""
    hip = "https://undrr-hip.org/"
    data = {"kwg-hazards": [
        (hip + "BI0086", RDF_TYPE, iri(hip + "BI00869")), (hip + "BI0086", RDFS_LABEL, lit("Trypanosomiasis (Human)")),
        (hip + "BI0001", RDF_TYPE, iri(hip + "BI00019")), (hip + "BI0001", RDFS_LABEL, lit("one")),
        (hip + "BI0002", RDF_TYPE, iri(hip + "BI00019")), (hip + "BI0002", RDFS_LABEL, lit("two")),
        (hip + "BI0003", RDF_TYPE, iri(hip + "BI00039"))]}  # one member, without a name
    assert await Explorer(Settings(), kgf=FakeKGF(data)).class_names() == {"BI00869": "Trypanosomiasis (Human)"}


async def test_predicate_names(monkeypatch):
    """Predicates named by an ontology identifier get a name: a KG's label for any of its IRI forms
    (a MeSH predicate as https, labelled in a MeSH KG as http), else OLS (asked for its properties
    first), else Wikidata for a Wikidata property; a KG's own column (cattle1379) is not asked
    about. definitions() names a predicate from them when its KGs do not."""
    sio, mesh = "http://semanticscience.org/resource/SIO_010078", "https://id.nlm.nih.gov/mesh/D022001"
    wd, column = "https://www.wikidata.org/wiki/Property:P403", "https://example.org/ns/cattle1379"
    data = {"kgA": [(A, sio, iri(B)), (A, mesh, iri(C)), (A, wd, iri(B)), (A, column, lit("Beef"))],
            "mesh": [("http://id.nlm.nih.gov/mesh/D022001", RDFS_LABEL, lit("Focal Adhesions"))]}
    asked = {}

    async def ols(self, forms, kinds=("terms",), budget=0):
        asked["ols"] = (set(forms), kinds)
        return {sio: "encodes"} if sio in forms else {}

    async def wikidata(self, ids):
        asked["wikidata"] = ids
        return {"P403": "mouth of the watercourse"}

    monkeypatch.setattr(Explorer, "ontology_names", ols)
    monkeypatch.setattr(Explorer, "wikidata_labels", wikidata)
    ex = Explorer(Settings(), kgf=FakeKGF(data))
    assert await ex.predicate_names() == {sio: "encodes", mesh: "Focal Adhesions", wd: "mouth of the watercourse"}
    assert asked == {"wikidata": ["P403"], "ols": ({sio}, ("properties", "terms"))}
    assert (await ex.definitions("kgA", [sio]))[sio]["name"] == "encodes"
