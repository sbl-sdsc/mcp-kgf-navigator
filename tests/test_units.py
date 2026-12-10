from mcp_kgf_navigator.filters import Filter, FilterError, Item
from mcp_kgf_navigator.paths import Side, _count_paths, _mst, _paths_to
from mcp_kgf_navigator.terms import curie, expand, literal_kind, literal_term, literal_value, local_name

import pytest


def test_curie_and_local_name():
    assert curie("http://purl.obolibrary.org/obo/MONDO_0009061") == "MONDO:0009061"
    assert curie("http://identifiers.org/ncbigene/1080") == "ncbigene:1080"
    assert curie("https://w3id.org/biolink/vocab/has_phenotype") == "biolink:has_phenotype"
    assert curie("https://purl.org/okn/frink/kg/spoke-okn/schema/Gene") == "spoke-okn:Gene"
    assert curie("http://example.org/a/b") is None
    assert local_name("http://www.w3.org/2000/01/rdf-schema#label") == "label"
    assert local_name("http://example.org/a/b/") == "b"


def test_expand():
    assert expand("<http://x.org/a>") == ["http://x.org/a"]
    assert expand("http://x.org/a") == ["http://x.org/a"]
    assert expand("rdfs:label") == ["http://www.w3.org/2000/01/rdf-schema#label"]
    mondo = expand("MONDO:0009061")
    assert mondo[0] == "http://purl.obolibrary.org/obo/MONDO_0009061"
    assert "http://identifiers.org/mondo/0009061" in mondo
    assert "http://identifiers.org/ncbigene/1080" in expand("NCBIGene:1080")
    assert expand("not a curie") == []


def test_literals():
    dbl = {"type": "literal", "value": "0.5", "datatype": "http://www.w3.org/2001/XMLSchema#double"}
    assert literal_value(dbl) == 0.5
    assert literal_value({"type": "literal", "value": "3", "datatype": "http://www.w3.org/2001/XMLSchema#integer"}) == 3
    assert literal_value({"type": "literal", "value": "true", "datatype": "http://www.w3.org/2001/XMLSchema#boolean"}) is True
    assert literal_kind({"type": "literal", "value": "41.19"}) == "number"
    assert literal_kind({"type": "literal", "value": "France"}) == "string"
    assert literal_term({"type": "literal", "value": "a\"b", "language": "en"}) == '"a\\"b"@en'
    assert literal_term(dbl) == '"0.5"^^<http://www.w3.org/2001/XMLSchema#double>'
    assert literal_term({"type": "literal", "value": "x"}) == '"x"'


def test_filter_labels_types_names():
    f = Filter("label = Disease and not name contains fibrosis")
    assert f(Item(labels=("Disease",), name="asthma"))
    assert not f(Item(labels=("Disease",), name="cystic fibrosis"))
    assert not f(Item(labels=("Gene",), name="CFTR"))
    t = Filter("type = has_phenotype")
    assert t(Item(type_names=("biolink:has_phenotype",)))
    assert not t(Item(type_names=("biolink:related_to",)))
    assert t(Item())  # no type known: not judged


def test_filter_alternatives():
    """The texts the filter builder makes from "or" conditions."""
    f = Filter('label = "Protein" or label = "Drug"')
    assert f(Item(labels=("Protein",))) and f(Item(labels=("Drug",))) and not f(Item(labels=("Gene",)))
    f = Filter('(label = "Protein" or label = "Drug") and node.name contains "x"')
    assert f(Item(labels=("Protein",), name="x")) and f(Item(labels=("Drug",), name="x"))
    assert not f(Item(labels=("Protein",), name="y")) and not f(Item(labels=("Gene",), name="x"))


def test_filter_alternatives_of_relationship_types():
    """In a node's own filter, alternatives on two types' properties apply to their own type."""
    f = Filter('not (type = "T" or type = "U") or (type = "T" and edge.x > 1) or (type = "U" and edge.y > 2)')

    def edge(type_name, **props):
        owned = {"T": "x", "U": "y"}.get(type_name)
        return Item(type_names=(type_name,), props={}, edge_props=props, edge_owns=lambda n: n == owned)

    assert f(edge("T", x=[5])) and not f(edge("T", x=[0]))
    assert f(edge("U", y=[5])) and not f(edge("U", y=[0]))
    assert f(edge("W"))  # a type without a condition passes


def test_filter_without_a_node():
    """Only the relationship is judged: label, name and identifier conditions pass."""
    edge = Item(type_names=("biolink:treats",))
    for text in ("label = Gene", "label != Gene", "not label = Gene", "name contains x", "identifier = y",
                 "label = Gene and type = biolink:treats"):
        assert Filter(text)(edge), text
    assert not Filter("label = Gene and type = biolink:related_to")(edge)
    assert not Filter("name contains x")(Item(labels=("Gene",), identifiers=("y",)))  # a node without a name


def test_filter_properties():
    f = Filter("value > 40")
    assert f(Item(props={"value": ["41.19"]}))
    assert not f(Item(props={"value": ["3"]}))
    assert f(Item(props={}))  # class without the property: passes
    assert not f(Item(props={}, owns=lambda n: True))  # class has it, node lacks it: fails
    assert f(Item())  # properties not loaded: not judged
    assert not Filter("not value > 40")(Item(props={"value": [50]}))
    assert Filter("not value > 40")(Item(props={}))  # not judged stays passing under not
    assert not Filter("description")(Item(props={}))
    assert Filter("|logfc| > 1")(Item(props={"logfc": [-2]}))
    assert Filter("source = places")(Item(props={"source": ["PLACES"]}))


def test_filter_relationship_properties():
    f = Filter("edge.score > 0.5")
    assert f(Item())  # no statements in the KG: not judged
    assert f(Item(edge_props={"score": [0.9]}))
    assert not f(Item(edge_props={"score": [0.1]}))
    assert f(Item(edge_props={}))  # the type has no score: passes
    assert not f(Item(edge_props={}, edge_owns=lambda n: True))  # the type has it, this one lacks it
    assert Filter("score > 0.5")(Item(props={}, edge_props={"score": [0.9]}))  # unscoped: the edge's
    assert not Filter("score > 0.5")(Item(props={}, edge_props={"score": [0.1]}))
    assert Filter("edge.score")(Item(edge_props={"score": [1]}))
    assert not Filter("edge.score")(Item(edge_props={}))


def test_filter_unknown_property_hint():
    with pytest.raises(FilterError, match="Did you mean prevalence"):
        Filter("prevalance > 1", keys={"prevalence", "label"})


def test_mst_and_groups():
    links, groups = _mst(4, {(0, 1): 2, (1, 2): 1, (0, 2): 5})
    assert sorted(links) == [(0, 1), (1, 2)]
    assert sorted(map(sorted, groups)) == [[0, 1, 2], [3]]


def test_path_enumeration():
    side = Side("kg", "a")
    side.dist.update({"b": 1, "c": 1, "d": 2})
    side.parents.update({"b": [("a", ("kg", "a", "p", "b"))], "c": [("a", ("kg", "c", "q", "a"))],
                         "d": [("b", ("kg", "b", "p", "d")), ("c", ("kg", "c", "p", "d"))]})
    assert _count_paths(side, ["d"])["d"] == 2
    paths = _paths_to(side, "d", 10)
    assert len(paths) == 2 and all(len(p) == 2 for p in paths)
    assert _paths_to(side, "d", 1) == paths[:1]


def test_name_predicates():
    """A KG's own name predicates: plain and qualified names first, then the rest by use; those
    naming something else (a country, a sponsor, a file) are left out."""
    from mcp_kgf_navigator.explorer import name_predicates
    ns = "https://example.org/ns/"
    preds = {ns + p: n for p, n in [("refPname", 50), ("name", 10), ("countryName", 99), ("displayName", 20),
                                    ("unii", 99), ("substanceName", 70), ("sponsorName", 5), ("fileName", 5),
                                    ("doseFormName", 5), ("hasLabel", 1)]}
    assert [local_name(p) for p in name_predicates(preds)] == \
        ["displayName", "name", "hasLabel", "substanceName", "refPname"]
