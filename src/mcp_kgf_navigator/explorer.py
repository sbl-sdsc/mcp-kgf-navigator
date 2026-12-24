"""The graph view of KGF datasets that the tools and the explorer use.

Each KGF dataset is a knowledge graph (KG). A node is an IRI (or blank node) of a KG, with the id
`kg|iri`; its *label* is its most specific rdf:type there (the class with the fewest entities),
named by its local name (`Gene`); its *name* is its rdfs:label / skos:prefLabel (from the
service), else a compact form of the IRI. A relationship is a triple whose object is an IRI or
blank node, its *type* the predicate as a CURIE (`biolink:has_phenotype`) or local name. Triples
with literal objects are the node's properties. rdf:type triples are the labels, not
relationships. The same IRI in two KGs is the same thing: such nodes are joined by SAME_AS links.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import time
from collections import Counter
from itertools import zip_longest
from dataclasses import dataclass, field
from typing import Any

from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.filters import Filter, FilterError, Item
from mcp_kgf_navigator.kg_groups import KG_GROUPS, REFERENCE_KGS, by_group, group_named, group_of
from mcp_kgf_navigator.kgf import KGF, KGFError
from mcp_kgf_navigator.neighbor_ranking import Ranking, is_number, rank_choice, sort_key
from mcp_kgf_navigator.terms import (
    BIOLINK_CATEGORY, OBJECT_LINKS, RDF_TYPE, RDFS_LABEL, REIFICATION, STATEMENT_VOCABS, SUBJECT_LINKS, Vocab, bracket, is_statement_class, curie, expand, is_node, literal_kind, literal_term, literal_value, local_name, short, term_key,
    iri_variants, normalize_iri,
)

log = logging.getLogger("mcp_kgf_navigator")

SAME_AS = "SAME_AS"
# The "any class" entry of the label menu (`kg|*`); as the KG, all of them (`*|*`), or with a
# group's name (kg_groups.py), all of that group (`*Biomedical|*`).
ANY = "*"
ANY_LABEL = "(any class)"
# Predicates whose literal values name a node (for prefix completion).
NAME_PREDICATES = {"label", "preflabel", "altlabel", "name", "title", "symbol", "hasexactsynonym", "synonym",
                   "hasrelatedsynonym", "hasnarrowsynonym", "hasbroadsynonym", "alternativename", "alias"}
# A node the labels endpoint leaves unnamed may be named by one of its KG's own predicates whose
# local name ends in "name", "label" or "title" (refPname, displayName, stdName, ...): see
# name_predicates. Qualifiers first among them; words that say the value names something else
# (a node's country, sponsor or file) rule a predicate out.
NAME_SUFFIX = re.compile(r"(.*?)[_-]?(name|label|title)", re.I)
NAME_FIRST = {"", "pref", "preferred", "display", "std", "standard", "full", "official", "proper", "common",
              "recommended", "normalized", "scientific", "has"}
NAME_OF_OTHER = {"country", "state", "county", "city", "cbsa", "sponsor", "manufacturer", "labeler", "company",
                 "firm", "applicant", "registrant", "approver", "owner", "operator", "publisher", "host", "file",
                 "last", "given", "family", "first", "middle", "additional", "parameter", "dataset", "graph", "map",
                 "link", "metric", "location", "variable", "submitter", "developer", "industry", "agent", "office",
                 "author", "usage", "program", "version", "old", "original", "currency", "according", "dose"}
MAX_NAME_PREDICATES = 16  # the labels endpoint takes up to 16 predicates
UNTYPED = "Resource"
SKOLEM = ":kgf:bnode:"  # in the IRIs the KGF service gives blank nodes (urn:fdc:...:kgf:bnode:...)  # label of nodes without an rdf:type in their KG
MAX_PER_TYPE = 200
TEXT_LIMIT = 300
LIST_LIMIT = 20
PROP_VALUES = 25  # values read per property of a node (its tooltip)
PROP_VALUES_FULL = 1000  # with `full` (the tooltip's "show all"): values read per property
EXAMPLE_SAMPLE = 300  # members of a class looked at for an example (the explorer's "Try an example")
EXAMPLE_HUB = 1000  # an example has at most this many triples, when there is one
EXAMPLE_CANDIDATES = 40  # of those, the best connected: the first that reads well is taken
DEFINITION_CHARS = 1500  # a definition longer than this is shortened
# Predicates that hold a definition or description, the most specific first (the labels
# endpoint takes up to 16 and returns the value of the first one an IRI has).
DEFINITION_PREDICATES = [
    "http://purl.obolibrary.org/obo/IAO_0000115",          # OBO definition
    "http://www.w3.org/2004/02/skos/core#definition",
    "http://www.w3.org/ns/prov#definition",
    "http://www.w3.org/2000/01/rdf-schema#definition",
    "http://purl.org/dc/terms/description",
    "http://purl.org/dc/elements/1.1/description",
    "http://schema.org/description",
    "https://schema.org/description",
    "https://w3id.org/biolink/vocab/description",
    "http://qudt.org/schema/qudt/plainTextDescription",
    "http://www.w3.org/2004/02/skos/core#scopeNote",
    "http://www.w3.org/2000/01/rdf-schema#comment",
]
FILTER_FETCH = 1000  # relationships of one type read at least to apply a filter (before the limit)
# Relationships read in all to apply a filter to a node's neighbors: each type in full, the
# smallest first, until this many (about 1 s per 10,000; a hub can have millions).
FILTER_READ = 50_000
VALUE_CHOICES = 100     # a property with at most this many different values is an enumeration (a menu)
VALUE_MENU_CHARS = 100  # longer texts are not terms to pick from a menu
VALUE_SAMPLE = 1000     # values sampled from a property with more different ones, for the filter's hints
VALUE_RARE = 5          # an enumeration's values used at most this often are checked to be on the class's nodes
COUNT_READ = 20_000   # relationships of a node read to count its neighbors by label (neighbor_label_counts)
SKOS_EXACT_MATCH = "http://www.w3.org/2004/02/skos/core#exactMatch"
SKOS_PREF_LABEL = "http://www.w3.org/2004/02/skos/core#prefLabel"
# Predicates that say two identifiers name the same thing: within a merged node, not relationships.
EQUIVALENCE_PREDICATES = frozenset({SKOS_EXACT_MATCH, "http://www.w3.org/2002/07/owl#sameAs",
                                    "http://www.w3.org/2002/07/owl#equivalentClass"})
MAX_CLIQUE = 500  # identifiers read of one equivalence clique
LINK_HOPS = 2  # equivalence links of the KGs followed from an identifier in no clique (merge_keys)
SAME_ID_HOPS = 3  # and from any identifier, merging by ID only
MAPPING_SHARE = 0.9  # a KG with this share of EQUIVALENCE_PREDICATES triples only maps identifiers
LINK_PRELOAD = 20_000  # a KG's links by one predicate read at once (at most), not looked up
LINK_BUDGET = 15.0  # seconds to follow the KGs' equivalence links (else no identifier is joined by them)
MAX_LINKED = 200  # identifiers one identifier's equivalence links are followed to, merging by ID only
MAX_MERGED_PARTS = 40  # (KG, identifier) neighborhoods merged into one
ONTOLOGY_BUDGET = 10.0  # seconds to look up the names of classes no KG names (EBI OLS)
ONTOLOGY_CONCURRENCY = 8
WIKIDATA_PROPERTY = re.compile(r"wikidata\.org/(?:wiki/Property:|entity/|prop/direct/|prop/)(P\d+)$")
PREDICATE_BUDGET = 20.0  # seconds for the predicates' names (read in the background, see predicate_names)
# A predicate named by an ontology identifier: NCIT_C41184, SIO_010078, OBO:REL_0000004, data_1756,
# MeSH D022001, SNOMED 257544000 (not fda-animal-health-kg's cattle1379, a column of its own).
PRED_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]*?[_:][A-Za-z]?\d{3,}|[A-Z]?\d{4,}")
SAME_AS_BUDGET = 6.0  # seconds to look a node's IRI up in the other KGs
SAME_AS_TTL = 600.0
# Classes of publications, left out of search results unless one of them is the class searched:
# babel alone has 39.7 million PubMed articles, many titled with a disease or gene name.
PUBLICATION_CLASSES = frozenset({
    "https://w3id.org/biolink/vocab/Publication", "https://w3id.org/biolink/vocab/Article",
})
AMBIGUOUS_READ = 1000  # search results read when many nodes have exactly the name searched for
AMBIGUOUS_BUDGET = 5.0  # seconds to look nodes that share a name up in the other KGs
ALL_KGS_BUDGET = 10.0  # seconds a search of all KGs waits for them
MATCH_ORDER = {"exact": 0, "prefix": 1, "contains": 2, "fuzzy": 3}
SPECIES_BUDGET = 4.0  # seconds a search waits for the species of its matches
OBO = "http://purl.obolibrary.org/obo/"
# Names of common species by NCBI Taxonomy id (others are looked up in ubergraph).
TAXON_NAMES = {
    "9606": "Homo sapiens", "10090": "Mus musculus", "10116": "Rattus norvegicus", "9913": "Bos taurus",
    "9615": "Canis lupus familiaris", "7955": "Danio rerio", "9031": "Gallus gallus", "9823": "Sus scrofa",
    "9544": "Macaca mulatta", "9541": "Macaca fascicularis", "9598": "Pan troglodytes", "9595": "Gorilla gorilla",
    "9601": "Pongo abelii", "9555": "Papio anubis", "9483": "Callithrix jacchus", "60711": "Chlorocebus sabaeus",
    "9940": "Ovis aries", "9925": "Capra hircus", "9796": "Equus caballus", "9685": "Felis catus",
    "9986": "Oryctolagus cuniculus", "10141": "Cavia porcellus", "13616": "Monodelphis domestica",
    "9258": "Ornithorhynchus anatinus", "8364": "Xenopus tropicalis", "8355": "Xenopus laevis",
    "8090": "Oryzias latipes", "9103": "Meleagris gallopavo", "59729": "Taeniopygia guttata",
    "28377": "Anolis carolinensis", "7227": "Drosophila melanogaster", "6239": "Caenorhabditis elegans",
    "4932": "Saccharomyces cerevisiae", "559292": "Saccharomyces cerevisiae S288C", "4896": "Schizosaccharomyces pombe",
    "3702": "Arabidopsis thaliana", "562": "Escherichia coli", "83333": "Escherichia coli K-12",
}
# Ensembl stable ids name their species: ENSG (human), ENSMUSG (mouse), ...
ENSEMBL_TAXA = {
    "": "9606", "MUS": "10090", "RNO": "10116", "BTA": "9913", "CAF": "9615", "DAR": "7955", "GAL": "9031",
    "SSC": "9823", "MMU": "9544", "MFA": "9541", "PTR": "9598", "GGO": "9595", "PPY": "9601", "PAN": "9555",
    "CJA": "9483", "CSA": "60711", "OAR": "9940", "CHI": "9925", "ECA": "9796", "FCA": "9685", "OCU": "9986",
    "CPO": "10141", "MOD": "13616", "OAN": "9258", "XET": "8364", "ORL": "8090", "MGA": "9103", "TGU": "59729",
    "ACA": "28377",
}
ENSEMBL_ID = re.compile(r"(?:^|[/:=#])ENS([A-Z]{3})?[GTPE]\d{11}(?:\.\d+)?$")
# Local names of the predicates that give a node's species (biolink:in_taxon, RO_0002162 "in
# taxon", up:organism, ...).
TAXON_PREDICATES = frozenset({"in_taxon", "RO_0002162", "organism", "taxon", "taxonomy", "taxonID", "species"})
# A species name (Homo sapiens, Escherichia coli K-12), not a broader taxon that ontologies give
# for where a term applies (root, cellular organisms, Mammalia).
SPECIES_NAME = re.compile(r"^[A-Z][a-z]+ [a-z]")
TAXON_ID = re.compile(r"(?:NCBITaxon[_:]|taxonomy[/:]|taxon[/:]|^)(\d+)$", re.IGNORECASE)


def ensembl_taxon(iri: str) -> str | None:
    """The NCBI Taxonomy id of an Ensembl gene, transcript or protein id's species."""
    m = ENSEMBL_ID.search(iri)
    return ENSEMBL_TAXA.get(m.group(1) or "") if m else None


def taxon_of(value: str) -> str | None:
    """The NCBI Taxonomy id in a taxon IRI or value (NCBITaxon_9606, .../taxonomy/9606, "9606")."""
    m = TAXON_ID.search(value.strip())
    return m.group(1) if m else None


APOSTROPHE = re.compile(r"['\u2019\u02bc]")


def spellings(text: str) -> list[str]:
    """The text as typed and, when it has an apostrophe, without it ("Alzheimer's" ->
    "Alzheimers"): the KGF search takes "Alzheimer's" as one word, which does not find
    "Alzheimer disease", while it reads "Alzheimers" as a form of "Alzheimer"."""
    q = text.strip()
    bare = " ".join(APOSTROPHE.sub("", q).split())
    return [q, bare] if bare and bare != q else [q]


def match_kind(value: str, text: str) -> str:
    """How `value` matches the searched text, ignoring case and apostrophes (so that
    "Alzheimer's" and "Alzheimers" rank the same nodes the same way)."""
    vl, ql = (" ".join(APOSTROPHE.sub("", x.lower()).split()) for x in (value, text))
    return "exact" if vl == ql else "prefix" if vl.startswith(ql) else "contains" if ql in vl else "fuzzy"
CLASS_PROPS_MAX = 40  # literal properties per class offered in the filter menu
STATEMENT_READ = 5000  # a node's reification statements read to find relationships stored only as statements
RANK_READ = 20_000  # a node's statements read at most to rank its neighbors by a number on them
RANK_SAMPLE = 200  # of a type's statements, read to see which numbers they have
RANK_BUDGET = 10.0  # seconds to rank a node's neighbors (else they keep the service's order)
STATEMENT_ROWS = 50000  # statements looked up to find the properties of given relationships
STATEMENT_ASK = 10000  # up to this many statements of one end are asked for their other end
REL_TYPES_MAX = 100  # relationship types of a KG whose properties are looked up for the filter menu
REL_SAMPLE = 10  # statements read for that, of each type
NODE_LIST_MAX = 1000
NODE_LIST_MAX_EDGES = 5000

# Categorical palette (light, dark) in fixed slot order, as in mcp-neo4j-explorer.
CATEGORICAL = [
    ("#2a78d6", "#3987e5"), ("#eb6834", "#d95926"), ("#1baf7a", "#199e70"), ("#eda100", "#c98500"),
    ("#e87ba4", "#d55181"), ("#008300", "#008300"), ("#6250d6", "#9085e9"), ("#e34948", "#e66767"),
]
OTHER_COLOR = ("#8a8984", "#8f8e88")


class ExplorerError(Exception):
    """A request the tools should report to the caller (bad input, nothing found, ...)."""


Triple = tuple[str, str, str]  # (subject, predicate IRI, object), nodes by term_key
Statement = tuple[str, str, str, str]  # (statement, subject, predicate IRI, object)


@dataclass
class KGInfo:
    id: str
    title: str
    description: str
    triples: int
    classes: dict[str, int] = field(default_factory=dict)  # class IRI -> entities
    class_key: dict[str, str] = field(default_factory=dict)  # class IRI -> label
    class_iri: dict[str, str] = field(default_factory=dict)  # label -> class IRI
    predicates: dict[str, int] = field(default_factory=dict)  # predicate IRI -> triples
    pred_name: dict[str, str] = field(default_factory=dict)  # predicate IRI -> type / property name
    name_pred: dict[str, str] = field(default_factory=dict)  # lower-case name (also local, CURIE) -> IRI
    class_props: dict[str, dict[str, int]] = field(default_factory=dict)  # class IRI -> {predicate: triples}
    subjects: int = 0
    name_preds: list[str] | None = None  # see name_predicates


def name_from_copies(copies: list[dict[str, Any]]) -> None:
    """The same identifier in several KGs: a copy named only by its IRI (a KG that has the IRI but
    no name for it, as fda-compliance-kg's copy of a substance) takes the name of a copy that has
    one, and says where it is from."""
    named = next((n for n in copies if n.get("name") and n.get("name_source") != "IRI"), None)
    if named is None:
        return
    for n in copies:
        if n.get("name_source") == "IRI":
            n["name"] = named["name"]
            n["name_source"] = f"its copy in {named['kg']}"


def name_predicates(predicates: dict[str, int]) -> list[str]:
    """The predicates of a KG (IRI -> triples) that may hold a node's name, the likeliest first:
    plain or qualified names (name, displayName, stdName), then the others by use (refPname)."""
    first, rest = [], []
    for p, n in predicates.items():
        m = NAME_SUFFIX.fullmatch(local_name(p))
        if not m:
            continue
        qualifier = m.group(1)
        words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", qualifier)}
        if words & NAME_OF_OTHER:
            continue
        (first if qualifier.lower().strip("_-") in NAME_FIRST else rest).append((-n, p))
    return [p for _, p in sorted(first) + sorted(rest)][:MAX_NAME_PREDICATES]


def _truncate(value: Any) -> Any:
    if isinstance(value, str) and len(value) > TEXT_LIMIT:
        return value[:TEXT_LIMIT] + "…"
    return value


def _short_values(values: list[Any]) -> Any:
    values = [_truncate(v) for v in values]
    if len(values) == 1:
        return values[0]
    if len(values) > LIST_LIMIT:
        return values[:LIST_LIMIT] + [f"… {len(values) - LIST_LIMIT} more"]
    return values


def natural_key(text: str) -> tuple[Any, ...]:
    """Sort key comparing the digit runs of `text` as numbers: ncbigene/1080 < ncbigene/100009471."""
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text) if part)


def edge_id(kg: str, s: str, p: str, o: str) -> str:
    return f"{kg}|e{hashlib.sha1(f'{s} {p} {o}'.encode()).hexdigest()[:16]}"


MERGED = "*"  # the KG part of a merged node's id (`*|iri`): the IRI in every KG that has it
# Classes that say little about a node: a merged node takes another class one of its KGs gives it.
GENERIC_LABELS = frozenset({UNTYPED, "Class", "owl:Class", "NamedIndividual", "Thing", "Concept"})


def merged_id(iri: str) -> str:
    return f"{MERGED}|{iri}"


def names_its_id(name: str, iris: list[str]) -> bool:
    """Whether a name only says which identifier it is ("HP:0003201 CUI", prokn's label)."""
    ids = {x for i in iris for x in (curie(i), curie(normalize_iri(i)), local_name(i), i) if x and len(x) >= 4}
    return any(x in name for x in ids)


# A class named by an identifier (EFO_0000651, OBI_0000070, NCIT_C43366, data_1027): it needs a
# readable name.
ID_NAMED = re.compile(r"[A-Za-z][A-Za-z0-9]*?[_:]?[A-Za-z]?\d{4,}(?:\.0)?")  # NAICS332710.0 in securechainkg
# NAICS industry classes (sudokn, securechainkg): named after fiokg's NAICS codes, with the code.
NAICS_CLASS = re.compile(r"NAICS(\d{2,6})(?:\.0)?")
NAICS_IRI = "http://w3id.org/fio/v1/naics#NAICS-"
# Certification standards the manufacturing KGs (sudokn, securechainkg) have as classes, which no
# KG names: their code and subject.
STANDARD_NAMES = {
    "AS9000": "AS9000: aerospace basic quality system",
    "AS9003": "AS9003: aerospace inspection and test quality system",
    "AS9100": "AS9100: aerospace quality management systems",
    "AS9102": "AS9102: aerospace first article inspection",
    "AS9120": "AS9120: aerospace distributor quality management systems",
    "IATF16949": "IATF 16949: automotive quality management systems",
    "ISO9000": "ISO 9000: quality management",
    "ISO9001": "ISO 9001: quality management systems",
    "ISO13485": "ISO 13485: medical device quality management systems",
    "ISO14000": "ISO 14000: environmental management",
    "ISO14001": "ISO 14001: environmental management systems",
    "ISO16949": "ISO/TS 16949: automotive quality management systems",
    "ISO22000": "ISO 22000: food safety management systems",
    "ISO27001": "ISO/IEC 27001: information security management systems",
    "ISO45001": "ISO 45001: occupational health and safety management systems",
    "ISO50001": "ISO 50001: energy management systems",
    "NIST800171": "NIST SP 800-171: protecting controlled unclassified information",
    "OHSAS18001": "OHSAS 18001: occupational health and safety management systems",
    "QS9000": "QS-9000: automotive quality system requirements",
    "TL9000": "TL 9000: telecommunications quality management systems",
}


def _plain(s: str) -> str:
    return re.sub(r"[\W_]+", "", s).lower()


def obo_purl(iri: str) -> list[str]:
    """The OBO PURL of an IRI that ends in an OBO-style identifier (bao#BAO_0003059), if any."""
    m = re.search(r"([A-Za-z]+)[_:]([A-Za-z]?\d{4,})$", iri)
    return [f"http://purl.obolibrary.org/obo/{m.group(1)}_{m.group(2)}"] if m else []


def id_forms(iri: str) -> list[str]:
    """The IRI forms of the identifier an IRI ends in, as a CURIE (a KG's own copy of a MeSH
    class, metadata.phila.gov/mesh_D005842, is id.nlm.nih.gov/mesh/D005842 in biobricks-mesh)."""
    if m := NAICS_CLASS.fullmatch(local_name(iri)):  # the code, then the codes it is in
        return [NAICS_IRI + m.group(1)[:k] for k in range(len(m.group(1)), 1, -1)]
    m = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*)[_:]([A-Za-z]?\d+)", local_name(iri))
    if not m:
        return []
    return list(dict.fromkeys(v for x in expand(f"{m.group(1)}:{m.group(2)}") for v in [x, *iri_variants(x)]))


def example_text(node: dict[str, Any]) -> str | None:
    """What an example is called (its name), or None when it makes a poor one: too short to
    search for, too long to read, without letters, an address, or markup."""
    text = node.get("name")
    if not isinstance(text, str) or not 3 <= len(text.strip()) <= 60:
        return None
    poor = "://" in text or "\n" in text or re.search(r"</?[A-Za-z]+>", text)
    return text if any(c.isalpha() for c in text) and not poor else None


def mergeable(iri: str) -> bool:
    """Whether an IRI names the same thing in every KG (blank nodes are local to their KG)."""
    return bool(iri) and not iri.startswith("_:") and SKOLEM not in iri


def member(kg: str, iri: str, label: str | None = None) -> dict[str, Any]:
    """A KG node that a suggestion stands for."""
    return {"kg": kg, "identifier": iri, "curie": curie(normalize_iri(iri)) or curie(iri), **({"label": label} if label else {})}


def same_as_edge(a: str, b: str) -> dict[str, Any]:
    return {"id": f"{SAME_AS}|{a}|{b}", "type": SAME_AS, "source": a, "target": b, "properties": {}, "same_as": True}


class Explorer:
    def __init__(self, settings: Settings, kgf: KGF | None = None):
        self.settings = settings
        self.kgf = kgf or KGF(settings.url, settings.timeout, settings.concurrency)
        self._info: dict[str, KGInfo] = {}
        self._info_locks: dict[str, asyncio.Lock] = {}
        self._pred_kind: dict[tuple[str, str], str] = {}  # (kg, predicate) -> iri | number | string | boolean
        self._rel_schema: dict[str, list[dict[str, Any]]] = {}  # kg -> see relationship_schema
        self._class_names: dict[str, str] | None = None  # see class_names
        self._class_names_lock = asyncio.Lock()
        self._pred_names: dict[str, str] | None = None  # see predicate_names
        self._pred_names_lock = asyncio.Lock()
        self._pred_names_task: asyncio.Future | None = None
        self._leaders: dict[str, tuple[float, str | None]] = {}  # iri -> (when, its clique's preferred id)
        # (kg, iri) -> (when, the identifiers the KG says are the same: EQUIVALENCE_PREDICATES)
        self._links: dict[tuple[str, str], tuple[float, set[str]]] = {}
        self._link_preds: dict[str, list[str]] = {}  # kg -> the EQUIVALENCE_PREDICATES it has
        # kg -> those with too many links to read at once (looked up by bind join), and the
        # others' links, read once: IRI (as the KG writes it) -> the identifiers (canonical)
        self._link_big: dict[str, list[str]] = {}
        self._link_index: dict[str, dict[str, set[str]]] = {}
        self._mapping_kgs: set[str] = set()  # KGs of (almost) only such links (identifier-mappings)
        self._link_kgs: asyncio.Future | None = None  # see link_kgs
        self._pref_named: set[tuple[str, str]] = set()  # (kg, iri) named by its skos:prefLabel there
        self._same_as: dict[str, tuple[float, list[str], set[str]]] = {}  # iri -> (when, KGs that have it, KGs checked)
        self._taxon_names: dict[str, str | None] = dict(TAXON_NAMES)  # NCBI Taxonomy id -> species name
        self._examples: dict[tuple[str, str], dict[str, Any] | None] = {}  # (kg, label) -> see example

    async def close(self) -> None:
        await self.kgf.close()

    # ------------------------------------------------------------------ KGs

    async def kgs(self) -> list[str]:
        """The KGs to use: KGF_DATASETS (in that order), else all the service lists."""
        available = await self.kgf.datasets()
        if self.settings.datasets:
            unknown = [d for d in self.settings.datasets if d not in available]
            if unknown:
                log.warning("KGF_DATASETS names unknown datasets: %s", ", ".join(unknown))
            return [d for d in self.settings.datasets if d in available]
        return list(available)

    async def check_kg(self, kg: str | None) -> str:
        kgs = await self.kgs()
        if not kg:
            raise ExplorerError(f"Give kg, one of: {', '.join(kgs)}")
        if kg not in kgs:
            raise ExplorerError(f"Unknown kg {kg!r}. Knowledge graphs: {', '.join(kgs)}")
        return kg

    async def info(self, kg: str) -> KGInfo:
        """A KG's classes and predicates (read once per session)."""
        if kg in self._info:
            return self._info[kg]
        lock = self._info_locks.setdefault(kg, asyncio.Lock())
        async with lock:
            if kg in self._info:
                return self._info[kg]
            meta = (await self.kgf.datasets())[kg]
            info = KGInfo(kg, meta.get("title") or kg, meta.get("description") or "", int(meta.get("triples") or 0))
            classes, props, root = await asyncio.gather(
                self.kgf.schema_all(kg, children="classes"),
                self.kgf.schema_all(kg, children="properties"),
                self.kgf.schema(kg),
                return_exceptions=True,
            )
            if isinstance(classes, BaseException) or isinstance(props, BaseException):
                err = classes if isinstance(classes, BaseException) else props
                raise ExplorerError(f"Could not read the schema of KG {kg}: {err}")
            if isinstance(root, dict):
                info.subjects = int(((root.get("node") or {}).get("counts") or {}).get("distinct_subjects") or 0)
            for item in classes:
                iri = item["term"]["value"]
                info.classes[iri] = int((item.get("counts") or {}).get("entities") or 0)
            for item in props:
                info.predicates[item["term"]["value"]] = int((item.get("counts") or {}).get("triples") or 0)
            self._name_classes(info)
            self._name_predicates(info, list(info.predicates))
            self._info[kg] = info
            return info

    @staticmethod
    def _name_classes(info: KGInfo) -> None:
        by_local: dict[str, list[str]] = {}
        for iri in info.classes:
            by_local.setdefault(local_name(iri), []).append(iri)
        for loc, iris in by_local.items():
            for iri in iris:
                key = loc if len(iris) == 1 else short(iri)
                info.class_key[iri] = key
                info.class_iri[key] = iri

    @staticmethod
    def _name_predicates(info: KGInfo, iris: list[str]) -> None:
        for iri in iris:
            if iri in info.pred_name:
                continue
            name = curie(iri) or local_name(iri)
            info.pred_name[iri] = name
            for alias in (name, local_name(iri), iri):
                info.name_pred.setdefault(alias.lower(), iri)

    def type_name(self, info: KGInfo, pred: str) -> str:
        if pred not in info.pred_name:
            self._name_predicates(info, [pred])
        return info.pred_name[pred]

    def class_label(self, info: KGInfo, iri: str) -> str:
        if iri not in info.class_key:
            key = local_name(iri)
            if key in info.class_iri and info.class_iri[key] != iri:
                key = short(iri)
            info.class_key[iri] = key
            info.class_iri.setdefault(key, iri)
        return info.class_key[iri]

    def primary_label(self, info: KGInfo, types: list[str]) -> str:
        """A node's main label: its most specific class (fewest entities), ties by name."""
        if not types:
            return UNTYPED
        best = min(types, key=lambda t: (info.classes.get(t, 10**12), self.class_label(info, t)))
        return self.class_label(info, best)

    def predicate_iri(self, info: KGInfo, name: str) -> str | None:
        name = name.strip()
        if name.startswith("<") and name.endswith(">"):
            return name[1:-1]
        return info.name_pred.get(name.lower()) or next(iter(expand(name)), None)

    # ------------------------------------------------------------------ ids

    @staticmethod
    def node_id(kg: str, iri: str) -> str:
        return f"{kg}|{iri}"

    @staticmethod
    def locate(node_id: str) -> tuple[str, str]:
        kg, sep, iri = str(node_id).partition("|")
        if not sep or not iri:
            raise ExplorerError(f"Node id {node_id!r} does not look like 'kg|iri'")
        return kg, iri

    def split_label(self, kg: str | None, label: str | None) -> tuple[str | None, str | None]:
        """`label` may name its KG as `kg|label` (as the explorer's menu does)."""
        if label and "|" in label:
            prefix, _, rest = label.partition("|")
            if kg not in (None, "", prefix):
                raise ExplorerError(f"label {label!r} is in KG {prefix!r}, not {kg!r}")
            return prefix, rest
        return kg, label

    async def exists(self, kg: str, iri: str) -> bool:
        term = bracket(iri)
        if await self.kgf.count(kg, s=term) > 0:
            return True
        return await self.kgf.count(kg, o=term) > 0

    async def resolve(self, kg: str, identifier: str) -> str:
        """The IRI an identifier names in `kg`: an IRI, `<IRI>`, `_:bnode` or a CURIE (expanded
        with the known prefixes, OBO and identifiers.org patterns); the first that the KG has."""
        identifier = str(identifier).strip()
        if identifier.startswith("_:"):
            return identifier
        candidates = expand(identifier)
        if not candidates:
            raise ExplorerError(f"{identifier!r} is not an IRI or CURIE")
        if len(candidates) == 1:
            return candidates[0]
        found = await asyncio.gather(*(self.exists(kg, c) for c in candidates), return_exceptions=True)
        for c, ok in zip(candidates, found):
            if ok is True:
                return c
        raise ExplorerError(f"KG {kg} has no node {identifier!r} (tried {', '.join(candidates)})")

    # ------------------------------------------------------------------ nodes

    async def types_of(self, kg: str, iris: list[str]) -> tuple[dict[str, list[str]], dict[str, Any]]:
        """rdf:types of nodes (bind join) and the labels the service gave for them."""
        types: dict[str, list[str]] = {i: [] for i in iris}
        if not iris:
            return types, {}
        rows, names, _ = await self.kgf.bind(kg, ["?x", bracket(RDF_TYPE), "?c"], "?x", [bracket(i) for i in iris],
                                            labels=True, max_rows=max(5000, len(iris) * 8))
        for r in rows:
            s, o = term_key(r["s"]), r.get("o")
            if is_node(o) and s in types:
                types[s].append(term_key(o))
        return types, names

    async def own_names(self, kg: str, iris: list[str]) -> dict[str, tuple[str, str]]:
        """Names of nodes the service's labels left unnamed, from their KG's own name predicates
        (refPname, displayName, ...: see name_predicates): iri -> (name, the predicate's name).
        Nodes without one are left out."""
        iris = [i for i in dict.fromkeys(iris) if not i.startswith("_:")]
        if not iris:
            return {}
        info = await self.info(kg)
        if info.name_preds is None:
            info.name_preds = name_predicates(info.predicates)
        if not info.name_preds:
            return {}
        try:
            found = await self.kgf.label_values(kg, iris, info.name_preds)
        except KGFError as e:
            log.warning("Names of %d nodes in %s not read: %s", len(iris), kg, e)
            return {}
        return {i: (str(v).strip(), self.type_name(info, pred) if pred else "a name property")
                for i, (v, pred) in found.items() if str(v).strip()}

    async def symbols(self, kg: str, iris: list[str]) -> dict[str, str]:
        """The symbols of nodes (a gene's), where their KG has a predicate named `symbol`."""
        preds = [p for p in (await self.info(kg)).predicates if local_name(p).lower() == "symbol"]
        iris = [i for i in iris if not i.startswith("_:")]
        if not preds or not iris:
            return {}
        try:
            found = await self.kgf.label_values(kg, iris, preds)
        except KGFError as e:
            log.warning("Symbols of %d nodes in %s not read: %s", len(iris), kg, e)
            return {}
        return {i: s for i, (v, _) in found.items() if (s := html.unescape(str(v)).strip())}

    async def nodes(self, kg: str, iris: list[str], names: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        """Graph nodes for IRIs of `kg`: id, kg, label, labels, identifier, name, symbol (if any)."""
        info = await self.info(kg)
        iris = list(dict.fromkeys(iris))
        (types, more), symbols = await asyncio.gather(self.types_of(kg, iris), self.symbols(kg, iris))
        known = {**(names or {}), **{k: v for k, v in more.items() if v}}
        # A KG's skos:prefLabel is the name it prefers (over an rdfs:label, of which it may have
        # several: prokn's HP:0003201 is "HP:0003201 CUI").
        if SKOS_PREF_LABEL in info.predicates:
            try:
                pref = await self.kgf.label_values(kg, [i for i in iris if not i.startswith("_:")], [SKOS_PREF_LABEL])
            except KGFError as e:
                log.warning("Preferred labels of %d nodes in %s not read: %s", len(iris), kg, e)
                pref = {}
            for i, (v, _) in pref.items():
                if str(v).strip():
                    known[i] = str(v).strip()
                    self._pref_named.add((kg, i))
        missing = [i for i in iris if not known.get(i) and not i.startswith("_:")]
        if missing:
            try:
                known.update(await self.kgf.labels(kg, missing))
            except KGFError as e:
                log.warning("Labels of %d nodes in %s not read: %s", len(missing), kg, e)
        # Nodes still unnamed: their KG's own name predicates (refPname, displayName, ...).
        own = await self.own_names(kg, [i for i in iris if not known.get(i)])
        known.update({i: v for i, (v, _) in own.items()})
        sources = {i: src for i, (_, src) in own.items()}
        out = {}
        for iri in iris:
            ts = types.get(iri, [])
            labels = list(dict.fromkeys(self.class_label(info, t) for t in ts)) or [UNTYPED]
            node = {"id": self.node_id(kg, iri), "kg": kg, "label": self.primary_label(info, ts), "labels": labels,
                    "identifier": iri}
            name = known.get(iri)
            if name:
                node["name"] = str(name)
                if iri in sources:
                    node["name_source"] = sources[iri]
            else:
                node["name"] = curie(iri) or local_name(iri)
                node["name_source"] = "IRI"
            if iri in symbols:
                node["symbol"] = symbols[iri]
            out[iri] = node
        return out

    async def literal_props(self, kg: str, iris: list[str], names: list[str] | None = None
                            ) -> dict[str, dict[str, list[Any]] | None]:
        """Literal values of nodes, by lower-case property name (CURIE and local name); None for a
        node whose values could not all be read (a filter then does not judge it). With `names`
        (a filter's property names) only those properties are read, one request per predicate:
        reading everything about the nodes would be crowded out by nodes with many links."""
        info = await self.info(kg)
        out: dict[str, dict[str, list[Any]] | None] = {i: {} for i in iris}
        if not iris:
            return out
        if names is None:
            preds: list[str | None] = [None]
        else:
            wanted = {n.lower() for n in names} | {local_name(n).lower() for n in names}
            preds = [p for p in info.predicates if p not in REIFICATION and p != RDF_TYPE
                     and {self.type_name(info, p).lower(), local_name(p).lower()} & wanted]
            if not preds:
                return out
        values = [bracket(i) for i in iris]

        async def read(pred: str | None) -> tuple[str | None, list[dict[str, Any]], bool]:
            pattern = ["?x", "?p" if pred is None else bracket(pred), "?o"]
            limit = max(10000, len(iris) * 50) if pred is None else len(iris) * 20 + 1000
            rows, _, complete = await self.kgf.bind(kg, pattern, "?x", values, max_rows=limit)
            return pred, rows, complete

        unknown: set[str] = set()
        for pred, rows, complete in await asyncio.gather(*(read(p) for p in preds)):
            last = -1
            for r in rows:
                b, o = r.get("binding"), r.get("o")
                if b is None or b >= len(iris):
                    continue
                last = max(last, b)
                if not o or is_node(o):
                    continue
                p = pred or r["p"]["value"]
                name = self.type_name(info, p)
                for alias in {name.lower(), local_name(p).lower()}:
                    out[iris[b]].setdefault(alias, []).append(literal_value(o))  # type: ignore[union-attr]
            if not complete:  # rows come in node order: the nodes from the last one read on are cut
                unknown |= set(iris[max(last, 0):])
        for i in unknown:
            out[i] = None
        return out

    async def class_properties(self, kg: str, class_iri: str) -> dict[str, int]:
        """Predicates used by members of a class ({predicate IRI: triples})."""
        info = await self.info(kg)
        if class_iri not in info.class_props:
            try:
                items = await self.kgf.schema_all(kg, max_items=1000, projection="class-properties",
                                                  **{"class": bracket(class_iri)})
            except KGFError as e:
                log.warning("Properties of %s in %s not read: %s", class_iri, kg, e)
                items = []
            info.class_props[class_iri] = {i["predicate"]["value"]: int(i.get("triples") or 0) for i in items
                                           if i.get("predicate")}
        return info.class_props[class_iri]

    async def pred_kind(self, kg: str, pred: str) -> str:
        """Whether a predicate's objects are nodes (iri) or literals (number, string, boolean),
        from a few sample triples."""
        key = (kg, pred)
        if key not in self._pred_kind:
            try:
                page = await self.kgf.fragment(kg, p=bracket(pred), limit=5)
                objs = [r["o"] for r in page.get("rows", []) if r.get("o")]
            except KGFError:
                objs = []
            if not objs or any(is_node(o) for o in objs):
                kind = "iri" if objs else "string"
            else:
                kinds = {literal_kind(o) for o in objs}
                kind = kinds.pop() if len(kinds) == 1 else "string"
            self._pred_kind[key] = kind
        return self._pred_kind[key]

    async def label_properties(self, kg: str, labels: list[str]) -> dict[str, dict[str, str]]:
        """Filterable (literal) properties per label of `kg`: {`kg|label`: {name: kind}}."""
        info = await self.info(kg)
        out: dict[str, dict[str, str]] = {}

        async def one(label: str) -> None:
            iri = info.class_iri.get(label)
            if not iri:
                out[f"{kg}|{label}"] = {}
                return
            preds = sorted((await self.class_properties(kg, iri)).items(), key=lambda kv: -kv[1])
            preds = [p for p, _ in preds if p != RDF_TYPE][:CLASS_PROPS_MAX * 2]
            kinds = await asyncio.gather(*(self.pred_kind(kg, p) for p in preds))
            props = {self.type_name(info, p): k for p, k in zip(preds, kinds) if k != "iri"}
            out[f"{kg}|{label}"] = dict(list(sorted(props.items()))[:CLASS_PROPS_MAX])

        await asyncio.gather(*(one(lbl) for lbl in dict.fromkeys(labels)))
        return out

    async def owners(self, kg: str, labels: list[str]) -> dict[str, set[str]]:
        """Lower-case property names (CURIE and local) per label, for strict filter comparisons."""
        info = await self.info(kg)
        out: dict[str, set[str]] = {}
        for label in dict.fromkeys(labels):
            iri = info.class_iri.get(label)
            names: set[str] = set()
            if iri:
                for p in await self.class_properties(kg, iri):
                    names |= {self.type_name(info, p).lower(), local_name(p).lower()}
            out[label] = names
        return out

    async def filter_keys(self, kgs: list[str]) -> set[str]:
        """The property names a filter may use in `kgs` (KGs whose schema cannot be read are skipped)."""
        keys: set[str] = set()
        for info in await asyncio.gather(*(self.info(kg) for kg in kgs), return_exceptions=True):
            if isinstance(info, BaseException):
                continue
            for p in info.predicates:
                keys |= {self.type_name(info, p), local_name(p)}
        return keys

    async def compile_filter(self, text: str | None, kgs: list[str]) -> Filter | None:
        """A filter for the KGs `kgs`. A property name of another KG is no typo: a graph can show
        several KGs and its filter applies to all of them (also when a node of a KG without
        that property is expanded), so there it applies to nothing, as a property of another
        class. Only a name no KG has is refused."""
        if text is None or not text.strip():
            return None
        try:
            return Filter(text, await self.filter_keys(kgs))
        except FilterError as e:
            if not str(e).startswith("No property named"):
                raise ExplorerError(f"Filter: {e}") from e
            first = e
        others = [k for k in await self.kgs() if k not in kgs]
        try:
            return Filter(text, await self.filter_keys(kgs) | await self.filter_keys(others))
        except FilterError:
            raise ExplorerError(f"Filter: {first}") from first

    def colors(self, labels: dict[str, int]) -> dict[str, dict[str, Any]]:
        """Stable colors for labels ({label: entities}): the 8 largest get palette slots 1-8."""
        ranked = sorted(labels.items(), key=lambda kv: (kv[0] in (UNTYPED,), -kv[1], kv[0]))
        out = {}
        for i, (label, count) in enumerate(ranked):
            slot = i + 1 if i < len(CATEGORICAL) and label != UNTYPED else 0
            light, dark = CATEGORICAL[i] if slot else OTHER_COLOR
            out[label] = {"slot": slot, "light": light, "dark": dark, "count": count}
        return out

    async def colors_for(self, nodes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        counts: dict[str, int] = {}
        for n in nodes:
            if n.get("group"):
                continue
            # A merged node's class is from one of its KGs: the first one with that class name.
            info = None
            for k in [n["kg"]] if n.get("kg") else n.get("kgs", []):
                info = await self.info(k)
                if n["label"] in info.class_iri:
                    break
            if info is None:
                continue
            iri = info.class_iri.get(n["label"])
            counts[n["label"]] = max(counts.get(n["label"], 0), info.classes.get(iri, 0) if iri else 0)
        return self.colors(counts)

    # ------------------------------------------------------------------ menu

    async def class_names(self) -> dict[str, str]:
        """Readable names of the classes that are named by an identifier (`EFO_0000651` ->
        "phenotype"), keyed by the class's label (as nodes and the menus have it). A class's name is
        its label in a KG that has the class, else in ubergraph, else in any KG (e.g. babel), in any
        of the class IRI's forms (also its OBO PURL). Classes no KG labels are left out. Read once
        per session, from all the service's datasets."""
        self.warm_predicate_names()  # the page asks for class names first: the predicates' next
        async with self._class_names_lock:
            if self._class_names is None:
                self._class_names = await self._read_class_names()
            return self._class_names

    async def _read_class_names(self) -> dict[str, str]:
        kgs = await self.kgs()
        infos = await asyncio.gather(*(self.info(kg) for kg in kgs), return_exceptions=True)
        homes: dict[str, list[str]] = {}  # class IRI -> KGs that have it
        members: dict[str, int] = {}  # class IRI -> its entities, in all of them
        keys: dict[str, set[str]] = {}  # class IRI -> its labels there
        for kg, info in zip(kgs, infos):
            if isinstance(info, BaseException):
                continue
            for c in info.classes:
                if ID_NAMED.fullmatch(local_name(c)) or NAICS_CLASS.fullmatch(local_name(c)):
                    homes.setdefault(c, []).append(kg)
                    members[c] = members.get(c, 0) + info.classes[c]
                    keys.setdefault(c, set()).add(info.class_key.get(c) or self.class_label(info, c))
        if not homes:
            return {}
        forms = {c: list(dict.fromkeys([*iri_variants(c), *obo_purl(c), *id_forms(c)])) for c in homes}
        found = await self._labels_everywhere(forms)
        sources = list(found)
        named: dict[str, str] = {}  # class IRI -> name
        for c, fs in forms.items():
            if m := NAICS_CLASS.fullmatch(local_name(c)):
                if name := self._naics_name(m.group(1), found):
                    named[c] = name
                continue
            name = self._first_name(c, fs, [*homes[c], "ubergraph", *sources], found)
            if name := name or STANDARD_NAMES.get(local_name(c)):
                named[c] = name
        # A class of one member that names it (kwg-hazards' BI00869, whose one member is BI0086
        # "Trypanosomiasis (Human)", where its other hazard classes are their member): its name.
        single = [c for c in forms if c not in named and members.get(c) == 1]
        for c, name in zip(single, await asyncio.gather(*(self._only_member_name(homes[c][0], c) for c in single))):
            if name and _plain(name) != _plain(local_name(c)):
                named[c] = name
        # Classes no KG names (SIO_010043 in nestkg): the ontology lookup service, if set.
        # Asked by the class's own IRI forms only (and its bare id): not every CURIE form, which
        # would cost OLS ten requests for each NAICS or ISO code.
        unnamed = {c: list(dict.fromkeys([*iri_variants(c), *obo_purl(c)])) for c in forms if c not in named}
        if unnamed and self.settings.ontology_lookup:
            for c, name in (await self.ontology_names(unnamed)).items():
                if _plain(name) != _plain(local_name(c)):
                    named[c] = name
        out: dict[str, str] = {}
        for c, name in named.items():
            for key in keys[c]:
                out.setdefault(key, name)
        return out

    async def _labels_everywhere(self, forms: dict[str, list[str]]) -> dict[str, dict[str, str]]:
        """The labels every dataset of the service gives the IRI forms in `forms`: dataset -> {form:
        label} (one request per dataset)."""
        every = list(dict.fromkeys(f for fs in forms.values() for f in fs))
        sources = list(await self.kgf.datasets())

        async def read(ds: str) -> dict[str, str]:
            try:
                return await self.kgf.labels(ds, every)
            except (KGFError, ValueError) as e:  # one KG less to name them from
                log.info("Names: no labels from %s: %s", ds, e)
                return {}

        return dict(zip(sources, await asyncio.gather(*(read(ds) for ds in sources))))

    @staticmethod
    def _first_name(term: str, forms: list[str], order: list[str], found: dict[str, dict[str, str]]) -> str | None:
        """The first label of any of a term's IRI forms, in the datasets in `order`, that says more
        than its identifier."""
        return next((v for ds in dict.fromkeys(order) if ds in found for f in forms
                     if (v := str(found[ds].get(f) or "").strip()) and _plain(v) != _plain(local_name(term))), None)

    async def predicate_names(self) -> dict[str, str]:
        """Names of the predicates (of all KGs) named by an ontology identifier (SIO_010078 ->
        "encodes", D022001 -> MeSH's name), as {predicate IRI: name}: the label a KG gives any of
        its IRI forms (its own KG, ubergraph, then any: MeSH in biobricks-mesh), else the ontology
        lookup service's (OLS: its properties, then its terms). Read once per session."""
        async with self._pred_names_lock:
            if self._pred_names is None:
                self._pred_names = await self._read_predicate_names()
            return self._pred_names

    def warm_predicate_names(self) -> None:
        """Start reading predicate_names in the background (the first relationship labels then
        need not wait for it)."""
        if self._pred_names is None and self._pred_names_task is None:
            self._pred_names_task = asyncio.ensure_future(self.predicate_names())

    async def _read_predicate_names(self) -> dict[str, str]:
        kgs = await self.kgs()
        infos = await asyncio.gather(*(self.info(kg) for kg in kgs), return_exceptions=True)
        homes: dict[str, list[str]] = {}
        for kg, info in zip(kgs, infos):
            if isinstance(info, BaseException):
                continue
            for p in info.predicates:
                if PRED_ID.fullmatch(local_name(p)):
                    homes.setdefault(p, []).append(kg)
        if not homes:
            return {}
        forms = {p: list(dict.fromkeys([*iri_variants(p), *obo_purl(p), *id_forms(p)])) for p in homes}
        found = await self._labels_everywhere(forms)
        named: dict[str, str] = {}
        for p, fs in forms.items():
            if name := self._first_name(p, fs, [*homes[p], "ubergraph", *found], found):
                named[p] = name
        unnamed = {p: list(dict.fromkeys([*iri_variants(p), *obo_purl(p)])) for p in forms if p not in named}
        wd = {p: m.group(1) for p in unnamed if (m := WIKIDATA_PROPERTY.search(p))}
        if self.settings.wikidata_lookup and wd:  # geoconnex: P403 -> "mouth of the watercourse"
            got = await self.wikidata_labels(sorted(set(wd.values())))
            named.update({p: got[pid] for p, pid in wd.items() if got.get(pid)})
        unnamed = {p: fs for p, fs in unnamed.items() if p not in named and p not in wd}
        if unnamed and self.settings.ontology_lookup:
            named.update(await self.ontology_names(unnamed, ("properties", "terms"), PREDICATE_BUDGET))
        return named

    async def wikidata_labels(self, ids: list[str]) -> dict[str, str]:
        """English labels of Wikidata entities (P403 -> "mouth of the watercourse") from its API
        (`settings.wikidata_lookup`), 50 a request; those it does not answer for are left out."""
        import httpx2 as httpx
        out: dict[str, str] = {}
        async with httpx.AsyncClient(timeout=ONTOLOGY_BUDGET, headers={"Accept": "application/json",
                                                                        "User-Agent": "mcp-kgf-navigator"}) as client:
            for start in range(0, len(ids), 50):
                params = {"action": "wbgetentities", "ids": "|".join(ids[start:start + 50]), "props": "labels",
                          "languages": "en", "format": "json"}
                try:
                    resp = await client.get(self.settings.wikidata_lookup, params=params)
                    entities = (resp.json() if resp.status_code == 200 else {}).get("entities") or {}
                except (httpx.HTTPError, ValueError) as e:
                    log.info("Wikidata names not read: %s", e)
                    continue
                for pid, ent in entities.items():
                    if label := str(((ent.get("labels") or {}).get("en") or {}).get("value") or "").strip():
                        out[pid] = label
        return out

    async def _only_member_name(self, kg: str, cls: str) -> str | None:
        """The name of the one member of class `cls` in `kg` (as nodes names it, not by its IRI);
        None if the class has more than one member, or its member no name."""
        try:
            rows, names, _ = await self.kgf.fragment_all(kg, p=bracket(RDF_TYPE), o=bracket(cls), max_rows=2, labels=True)
            iris = list(dict.fromkeys(term_key(r["s"]) for r in rows if is_node(r.get("s"))))
            if len(iris) != 1:
                return None
            node = (await self.nodes(kg, iris, names))[iris[0]]
        except (KGFError, ExplorerError) as e:
            log.info("Class names: the member of %s not read: %s", cls, e)
            return None
        return None if node.get("name_source") == "IRI" else node["name"]

    @staticmethod
    def _naics_name(code: str, found: dict[str, dict[str, Any]]) -> str | None:
        """A NAICS code's title (from fiokg's NAICS codes, whichever KG has them), with the code; a
        code the current NAICS no longer has (332115, merged in 2017) by the code it is in."""
        for k in range(len(code), 1, -1):
            title = next((t for labels in found.values() if (t := str(labels.get(NAICS_IRI + code[:k]) or "").strip())), None)
            if title:
                return f"NAICS {code}: {title}" if k == len(code) else f"NAICS {code} (in {code[:k]}: {title})"
        return None

    async def ontology_names(self, forms: dict[str, list[str]], kinds: tuple[str, ...] = ("terms",),
                             budget: float = ONTOLOGY_BUDGET) -> dict[str, str]:
        """Names of ontology terms (IRI -> its IRI forms, tried in turn) from the ontology lookup
        service (EBI OLS: `settings.ontology_lookup`, its terms endpoint; `kinds` also its
        "properties", for predicates), within `budget` seconds; those it does not know, or does
        not answer for in time, are left out."""
        import httpx2 as httpx
        sem = asyncio.Semaphore(ONTOLOGY_CONCURRENCY)
        out: dict[str, str] = {}
        base = self.settings.ontology_lookup.rstrip("/")
        urls = {k: base.rsplit("/", 1)[0] + "/" + k if base.endswith("/terms") else base for k in kinds}

        async def name_of(client: Any, c: str, fs: list[str]) -> None:
            short = local_name(c)
            prefix = re.split(r"[_:]", short)[0].lower()  # SIO_010043 -> sio
            # Each IRI form, then the bare id (OLS knows CHEMINF_000568 only by its semanticscience IRI).
            queries = [{"iri": f} for f in fs] + ([{"short_form": short}] if re.fullmatch(r"[A-Za-z]+_\d+", short) else [])
            for kind, q in [(k, q) for k in kinds for q in queries]:
                async with sem:
                    try:
                        resp = await client.get(urls[kind], params=q)
                        body = resp.json() if resp.status_code == 200 else {}
                        terms = (body.get("_embedded") or {}).get(kind) or []
                    except (httpx.HTTPError, ValueError) as e:
                        log.info("Ontology names: %s not looked up: %s", c, e)
                        return
                # The defining ontology's label (sio for SIO_...), else the one most ontologies give;
                # not a "label" that is the id itself (BFO_0000087 in some ontologies).
                labels = [(t.get("ontology_name") == prefix, str(t.get("label") or "").strip()) for t in terms]
                labels = [x for x in labels if x[1] and _plain(x[1]) != _plain(short)]
                if labels:
                    own = [lbl for mine, lbl in labels if mine]
                    out[c] = own[0] if own else max({lbl for _, lbl in labels}, key=[lbl for _, lbl in labels].count)
                    return

        async with httpx.AsyncClient(timeout=budget, headers={"Accept": "application/json",
                                                               "User-Agent": "mcp-kgf-navigator"}) as client:
            tasks = [asyncio.ensure_future(name_of(client, c, fs)) for c, fs in forms.items()]
            done, pending = await asyncio.wait(tasks, timeout=budget)
            for t in pending:
                t.cancel()
            if pending:
                log.info("Ontology names: %d terms not looked up within %ss", len(pending), budget)
        return out

    async def menu_labels(self) -> list[dict[str, Any]]:
        """The explorer's menus: an entry for all KGs (`*|*`, with several KGs), which comes first
        and so is the default; then per KG an "any class" entry (which has the KG's `title`
        and `group`, and `reference` for one of ontology terms or mappings only) and its largest classes. The KGs of a group are together, in the order of the
        menu: by title, or as in KGF_DATASETS. With several groups, one of several KGs starts
        with an entry for all of them (`*Biomedical|*`)."""
        datasets, kgs = await self.kgf.datasets(), await self.kgs()
        titles = {kg: str(datasets[kg].get("title") or kg) for kg in kgs}
        if not self.settings.datasets:
            kgs.sort(key=lambda kg: titles[kg].lower())
        kgs = by_group(kgs)
        infos = await asyncio.gather(*(self.info(kg) for kg in kgs), return_exceptions=True)
        self.warm_links()  # the page opens with this: the KGs' links, by its first search or merge
        out: list[dict[str, Any]] = []
        for kg, info in zip(kgs, infos):
            if isinstance(info, BaseException):
                log.warning("KG %s left out of the label menu: %s", kg, info)
                continue
            out.append({"label": ANY_LABEL, "key": f"{kg}|{ANY}", "kg": kg, "count": info.subjects or None,
                        "title": titles[kg], "group": group_of(kg),
                        **({"reference": True} if kg in REFERENCE_KGS else {})})
            # Statements are relationships, not a class of nodes to look up.
            classes = sorted(((c, n) for c, n in info.classes.items() if not is_statement_class(c)),
                             key=lambda kv: -kv[1])[: self.settings.menu_classes]
            for iri, count in sorted(classes, key=lambda kv: info.class_key[kv[0]].lower()):
                label = info.class_key[iri]
                out.append({"label": label, "key": f"{kg}|{label}", "kg": kg, "count": count})
        if not out:
            raise ExplorerError("No knowledge graph of the KGF service could be read")
        groups: dict[str, list[int]] = {}  # group -> where its KGs start in `out`
        for i, e in enumerate(out):
            if "group" in e:
                groups.setdefault(e["group"], []).append(i)
        if len(groups) > 1:
            for group, at in reversed(groups.items()):  # from the end: the other positions stay
                if len(at) > 1:
                    out.insert(at[0], {"label": ANY_LABEL, "key": f"{ANY}{group}|{ANY}", "kg": f"{ANY}{group}",
                                       "count": None, "group": group})
        if len({e["kg"] for e in out}) > 1:
            out.insert(0, {"label": ANY_LABEL, "key": f"{ANY}|{ANY}", "kg": ANY, "count": None})
        return out

    async def scope_kgs(self, scope: str) -> list[str]:
        """The KGs of a scope: all (`*`), or a group's (`*Biomedical`)."""
        kgs = await self.kgs()
        if scope == ANY:
            return kgs
        group = group_named(scope.removeprefix(ANY))
        if group is None:
            raise ExplorerError(f"Unknown group {scope!r}. Groups: {', '.join(ANY + g for g in KG_GROUPS)}")
        kgs = [kg for kg in kgs if group_of(kg) == group]
        if not kgs:
            raise ExplorerError(f"No knowledge graph in use is in the group {group!r}")
        return kgs

    async def kgs_with_class(self, label: str, scope: str = ANY) -> list[str]:
        """The KGs of `scope` (see scope_kgs) that have a class labeled `label`."""
        kgs = await self.scope_kgs(scope)
        infos = await asyncio.gather(*(self.info(kg) for kg in kgs), return_exceptions=True)
        having = [kg for kg, info in zip(kgs, infos) if not isinstance(info, BaseException) and label in info.class_iri]
        if not having:
            where = "" if scope == ANY else f" of the group {scope.removeprefix(ANY)!r}"
            raise ExplorerError(f"No knowledge graph{where} has class {label!r}")
        return having

    # ------------------------------------------------------------------ search

    async def autocomplete_all(self, label: str | None, text: str, limit: int, scope: str = ANY,
                               equivalents: bool = False, merge_kgs: bool = False) -> dict[str, Any]:
        """`autocomplete` in all KGs of `scope` (see scope_kgs; with a class: those that have it). A node found in several
        KGs (the same identifier, in any of its IRI forms) is one suggestion, with the `kgs` it
        was found in and its merged `id` (`*|iri`); its `kg`, `identifier` and `label` are those of
        one of them, if possible one with the (not generic) class most of them give it. KGs that fail
        or do not answer within ALL_KGS_BUDGET seconds are `skipped`.

        Matches that are one node when merging (merge_keys) are one suggestion that lists the
        others as its `equivalents` (`id`, `identifier`, `curie`, `kgs`) and has all their `kgs`:
        with `equivalents`, those the equivalence KG says are one (NCBIGene:348 =
        ENSG00000130203) and those the KGs link to them; with `merge_kgs` (by ID), those the KGs
        link (prokn's Rhabdomyolysis_HP:0003201 = HP:0003201). The equivalence KG's others are
        then listed as `same_as`; without either, both kinds are. With `equivalents` each
        suggestion lists the KG nodes it stands for as its `members`, and the equivalence KG only
        helps to find nodes: see _without_lookups. Each suggestion has its
        `species`, where it can be told (see add_species)."""
        if not text.strip():
            raise ExplorerError("text must contain at least 3 characters to search several knowledge graphs")
        any_class = label in (None, "", ANY, ANY_LABEL)
        kgs = await self.scope_kgs(scope) if any_class else await self.kgs_with_class(label, scope)
        if not kgs:
            raise ExplorerError("No knowledge graph of the KGF service could be read")
        self.warm_links()  # meanwhile: the KGs' links, for grouping
        tasks = {kg: asyncio.create_task(self.autocomplete(kg, label, text, limit, look_up_shared=False)) for kg in kgs}
        try:
            await asyncio.wait(tasks.values(), timeout=ALL_KGS_BUDGET)
        finally:
            answered = {kg for kg, t in tasks.items() if t.done() and not t.cancelled()}
            for t in tasks.values():
                t.cancel()
        groups: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}  # node id (merged, if it can be) -> matches
        skipped = []
        for kg, t in tasks.items():
            if kg not in answered or t.exception() is not None:
                log.warning("KG %s skipped in a search of several KGs: %s", kg, t.exception() if kg in answered else "too slow")
                skipped.append(kg)
                continue
            for rank, s in enumerate(t.result()["suggestions"]):
                iri = s["identifier"]
                nid = merged_id(normalize_iri(iri)) if mergeable(iri) else self.node_id(kg, iri)
                groups.setdefault(nid, []).append((rank, kg, s, nid))
        if len(skipped) == len(tasks):
            raise ExplorerError("No knowledge graph answered the search")

        def match(s: dict[str, Any]) -> tuple[Any, ...]:
            return SKOLEM in s["identifier"], MATCH_ORDER.get(s.get("match"), 4), s.get("matched_property") != "name"

        def suggestion(found: list[tuple[int, str, dict[str, Any], str]]) -> tuple[tuple[Any, ...], dict[str, Any]]:
            # The KG with the best match, and of those one that says what kind of node it is.
            labels = [f[2]["label"] for f in found]
            _, kg, s, nid = min(found, key=lambda f: (match(f[2]), f[2]["label"] in GENERIC_LABELS,
                                                      -labels.count(f[2]["label"]), f[0]))
            in_kgs = list(dict.fromkeys(f[1] for f in found))
            # As in one KG; among equals the nodes in more KGs come first, then each KG's best,
            # each KG's second best, ..., so that no KG fills the list.
            key = (match(s), -len(in_kgs), min(f[0] for f in found), s["label"] in GENERIC_LABELS,
                   len(str(s.get("matched_value") or "")), natural_key(s["identifier"]))
            out = {**s, "id": nid, "kg": kg, "kgs": in_kgs}
            if equivalents:
                out["members"] = [member(k, i, m["label"]) for (k, i), m in {(f[1], f[2]["identifier"]): f[2] for f in found}.items()]
            named = self.best_named([(kg, s)] + [(f[1], f[2]) for f in found if f[2] is not s], normalize_iri(s["identifier"]))
            if named is not None and named["name"] != s["name"]:
                out["name"] = named["name"]
                out.pop("name_source", None)
                if out.get("matched_property") == "name" and out.get("matched_value") != out["name"]:
                    out["matched_property"] = "rdfs:label"  # the match is another name of it
            return key, out

        ranked = sorted((suggestion(found) for found in groups.values()), key=lambda r: r[0])[:limit * 3]
        ranked = await self._group_equivalents(ranked, groups, suggestion, equivalents, merge_kgs)
        if equivalents:
            ranked = await self._without_lookups(ranked, kgs)
        suggestions = [s for _, s in ranked[:limit]]
        await self.add_species(suggestions)
        out = {"label": label or ANY, "kg": scope, "text": text, "method": "KGF search", "suggestions": suggestions}
        if equivalents and self.settings.equivalence_kg:
            out["equivalence_kg"] = self.settings.equivalence_kg
        if skipped:
            out["skipped"] = skipped
        return out

    async def _group_equivalents(self, ranked: list[tuple[Any, dict[str, Any]]], groups: dict[str, list[Any]],
                                 suggestion: Any, merge: bool, by_id: bool = False) -> list[tuple[Any, dict[str, Any]]]:
        """Of the ranked suggestions of autocomplete_all, those that are one node when merging
        (merge_keys; with `merge` equivalents, else by ID: the KGs' links): with `merge` or
        `by_id` one suggestion (from all their matches) with the others as `equivalents`. The
        others of one clique of the equivalence KG are listed as `same_as` (not with `merge`, as
        they are one suggestion then); without `merge` or `by_id` so are those the KGs link."""
        order = [s["id"] for _, s in ranked]
        iri_of = {s["id"]: s["identifier"] for _, s in ranked if mergeable(s["identifier"])}
        canon = {n: normalize_iri(i) for n, i in iri_of.items()}
        try:
            found = await asyncio.wait_for(self.equivalence_leaders(list(canon.values())), SAME_AS_BUDGET)
        except asyncio.TimeoutError:
            log.warning("Equivalence lookup of the search results took too long")
            found = {}
        leader = {n: found[c] for n, c in canon.items() if c in found}
        try:
            keys = await asyncio.wait_for(self.merge_keys(list(iri_of.values()), merge), SAME_AS_BUDGET)
        except asyncio.TimeoutError:
            log.warning("Equivalence links of the search results took too long")
            keys = {i: found.get(c, c) if merge else c for i, c in ((i, normalize_iri(i)) for i in iri_of.values())}
        key = {n: keys.get(i, canon[n]) for n, i in iri_of.items()}

        def together(of: dict[str, str], ids: list[str]) -> dict[str, list[str]]:
            out: dict[str, list[str]] = {}  # group -> its suggestions' ids, best first
            for n in ids:
                if n in of:
                    out.setdefault(of[n], []).append(n)
            return {k: v for k, v in out.items() if len(v) > 1}

        def brief(s: dict[str, Any]) -> dict[str, Any]:
            return {"id": s["id"], "identifier": s["identifier"],
                    "curie": curie(s["identifier"]) or curie(normalize_iri(s["identifier"])), "kgs": s["kgs"]}

        joined, cliques = together(key, order), together(leader, order)
        by_nid = {s["id"]: s for _, s in ranked}
        if not merge and not by_id:
            for _, s in ranked:
                n = s["id"]
                peers = [m for m in joined.get(key.get(n), []) + cliques.get(leader.get(n), []) if m != n]
                if peers:
                    s["same_as"] = [brief(by_nid[m]) for m in dict.fromkeys(peers)]
            return ranked
        out, done = [], set()
        for k, s in ranked:
            g = key.get(s["id"])
            if g in joined:
                if g in done:
                    continue
                done.add(g)
                members = joined[g]
                k, s = suggestion([f for n in members for f in groups[n]])
                s["equivalents"] = [brief(by_nid[n]) for n in members if n != s["id"]]
            out.append((k, s))
        out.sort(key=lambda r: r[0])
        if not merge:  # by ID: the equivalence KG's cliques among the suggestions, listed separately
            clique_of = {}
            for _, s in out:
                ids = [s["id"]] + [e["id"] for e in s.get("equivalents", ())]
                lead = next((leader[m] for m in ids if m in leader), None)
                if lead:
                    clique_of[s["id"]] = lead
            listed = together(clique_of, [s["id"] for _, s in out])
            shown = {s["id"]: s for _, s in out}
            for _, s in out:
                peers = [m for m in listed.get(clique_of.get(s["id"]), []) if m != s["id"]]
                if peers:
                    s["same_as"] = [brief(shown[m]) for m in peers]
        return out

    async def _without_lookups(self, ranked: list[tuple[Any, dict[str, Any]]], kgs: list[str]) -> list[tuple[Any, dict[str, Any]]]:
        """The ranked suggestions of autocomplete_all without those only the equivalence KG has:
        it says which identifiers are one, and little else. One whose other identifiers are in
        other KGs of `kgs` (found by a synonym that only the equivalence KG has) gets these as
        `members` and `kgs`. The others are left out, unless nothing else matches as well."""
        ekg, others = self.settings.equivalence_kg, [k for k in kgs if k != self.settings.equivalence_kg]
        only = [s for _, s in ranked if s["kgs"] == [ekg]]
        if not only or not others:
            return ranked
        try:
            leaders = await asyncio.wait_for(self.equivalence_leaders([normalize_iri(s["identifier"]) for s in only]), SAME_AS_BUDGET)
            cliques = dict(zip(leaders.values(), await asyncio.wait_for(
                asyncio.gather(*(self.equivalence_members(c) for c in leaders.values())), SAME_AS_BUDGET)))
        except asyncio.TimeoutError:
            log.warning("Equivalence lookup of the search results took too long")
            leaders, cliques = {}, {}
        forms = {c: list(dict.fromkeys(v for m in members for v in iri_variants(m))) for c, members in cliques.items()}
        have = await self.kgs_having([i for f in forms.values() for i in f], others) if forms else {}
        out = []
        for key, s in ranked:
            if s["kgs"] == [ekg]:
                more = [(k, i) for i in forms.get(leaders.get(normalize_iri(s["identifier"]), ""), []) for k in have.get(i, [])]
                if more:
                    s["kgs"] = [k for k in others if any(k == m[0] for m in more)] + [ekg]
                    s["members"] += [member(k, i) for k, i in more]
                    key = (key[0], -len(s["kgs"]), *key[2:])
            out.append((key, s))
        out.sort(key=lambda r: r[0])
        # key[0][:2]: how it matches (exact, ...), whether by its name or a synonym.
        best = min((key[0][:2] for key, s in out if s["kgs"] != [ekg]), default=None)
        return [(key, s) for key, s in out if s["kgs"] != [ekg] or best is None or key[0][:2] < best]

    async def add_species(self, suggestions: list[dict[str, Any]], kg: str | None = None) -> None:
        """Set each suggestion's `species` (its name) where it can be told: from an Ensembl id
        among its identifiers (ENSBTAG...: Bos taurus), from a taxon predicate (TAXON_PREDICATES)
        of the node in its KGs (`kgs`, else `kg`), or from an Ensembl id in its clique of the
        equivalence KG. Gives up after SPECIES_BUDGET seconds."""
        try:
            await asyncio.wait_for(self._add_species(suggestions, kg), SPECIES_BUDGET)
        except asyncio.TimeoutError:
            log.warning("Species lookup of the search results took too long")
        except KGFError as e:
            log.warning("Species lookup of the search results failed: %s", e)

    async def _add_species(self, suggestions: list[dict[str, Any]], kg: str | None) -> None:
        def ids(s: dict[str, Any]) -> list[tuple[str, list[str]]]:  # (identifier, its KGs), with the equivalents'
            return [(s["identifier"], s.get("kgs") or [s.get("kg") or kg])] + \
                   [(e["identifier"], e.get("kgs") or []) for e in s.get("equivalents", ())]

        found: dict[int, tuple[str, str]] = {}  # suggestion -> ("id", NCBI Taxonomy id) or ("name", a name)
        for i, s in enumerate(suggestions):
            t = next((t for iri, _ in ids(s) if (t := ensembl_taxon(iri))), None)
            if t:
                found[i] = ("id", t)

        # A taxon predicate of the node, in each KG that has one.
        asked: dict[str, dict[str, set[int]]] = {}  # kg -> IRI form -> suggestions
        for i, s in enumerate(suggestions):
            if i not in found:
                for iri, kgs in ids(s):
                    for k in kgs:
                        if k:
                            for v in iri_variants(iri):
                                asked.setdefault(k, {}).setdefault(v, set()).add(i)

        async def in_kg(k: str) -> list[tuple[set[int], dict[str, Any]]]:
            info = await self.info(k)
            preds = [p for p in info.predicates if local_name(p) in TAXON_PREDICATES]
            if not preds:
                return []
            forms = list(asked[k])
            rows = await asyncio.gather(*(self.kgf.bind(k, ["?x", bracket(p), "?o"], "?x", [bracket(f) for f in forms],
                                                        max_rows=len(forms) * 4 + 100) for p in preds))
            return [(asked[k][forms[r["binding"]]], r.get("o") or {}) for rs, _, _ in rows for r in rs]

        for res in await asyncio.gather(*(in_kg(k) for k in asked), return_exceptions=True):
            if isinstance(res, BaseException):
                log.warning("Species lookup in a KG failed: %s", res)
                continue
            for which, o in res:
                value = str(o.get("value") or "").strip()
                t = taxon_of(value)
                got = ("id", t) if t else ("name", value) if o.get("type") == "literal" and value else None
                for i in which:
                    if got and i not in found:
                        found[i] = got

        # An Ensembl id in the node's clique of the equivalence KG.
        rest = {i: normalize_iri(s["identifier"]) for i, s in enumerate(suggestions)
                if i not in found and mergeable(s["identifier"])}
        if rest:
            leaders = await self.equivalence_leaders(list(rest.values()))
            todo = {leaders[c] for c in rest.values() if c in leaders}
            members = dict(zip(todo, await asyncio.gather(*(self.equivalence_members(l) for l in todo))))
            for i, c in rest.items():
                t = next((t for m in members.get(leaders.get(c), ()) if (t := ensembl_taxon(m))), None)
                if t:
                    found[i] = ("id", t)

        # Names of the taxa.
        unnamed = list({v for kind, v in found.values() if kind == "id" and v not in self._taxon_names})
        if unnamed and "ubergraph" in await self.kgs():
            try:
                names = await self.kgf.labels("ubergraph", [OBO + "NCBITaxon_" + t for t in unnamed])
            except KGFError as e:
                log.warning("Taxon names could not be read: %s", e)
                names = {}
            for t in unnamed:
                name = names.get(OBO + "NCBITaxon_" + t)
                self._taxon_names[t] = name if name and SPECIES_NAME.match(name) else None
        for i, (kind, v) in found.items():
            name = v if kind == "name" else self._taxon_names.get(v)
            if name:
                suggestions[i]["species"] = name

    async def example(self, kg: str, label: str) -> dict[str, Any] | None:
        """A node of class `label` for someone who does not know what to search for (the
        explorer's "Try an example"): of a sample of its members, the one with the most triples
        (but no hub) that has a readable name, else a readable CURIE; None when there is none.
        Kept for the session."""
        if (kg, label) in self._examples:
            return self._examples[(kg, label)]
        info = await self.info(kg)
        class_iri = info.class_iri.get(label)
        if class_iri is None:
            raise ExplorerError(f"Unknown label {label!r} in KG {kg}")
        rows = await self.kgf.sample(kg, EXAMPLE_SAMPLE, p=bracket(RDF_TYPE), o=bracket(class_iri))
        iris = list(dict.fromkeys(term_key(r["s"]) for r in rows if is_node(r.get("s")) and not term_key(r["s"]).startswith("_:")))
        best = None
        if iris:
            outs, ins = await asyncio.gather(self.kgf.count_each(kg, "s", iris), self.kgf.count_each(kg, "o", iris))
            degree = {i: o + n for i, o, n in zip(iris, outs, ins)}
            # Linked beyond its own type and literals, and no hub; the best connected first.
            ranked = sorted((i for i in iris if degree[i] > 1),
                            key=lambda i: (degree[i] > EXAMPLE_HUB, degree[i] if degree[i] > EXAMPLE_HUB else -degree[i], i))
            nodes = await self.nodes(kg, ranked[:EXAMPLE_CANDIDATES])
            readable = [n for i in ranked[:EXAMPLE_CANDIDATES] if (n := nodes.get(i)) and example_text(n)]
            best = next((n for n in readable if n.get("name_source") != "IRI"), readable[0] if readable else None)
        if best:
            best = {"identifier": best["identifier"], "name": best["name"], "label": label, "kg": kg}
        self._examples[(kg, label)] = best
        return best

    async def autocomplete(self, kg: str, label: str | None, text: str, limit: int,
                           look_up_shared: bool = True) -> dict[str, Any]:
        """Nodes of one KG that match `text`. `look_up_shared`: for nodes with the same name, read
        more of them and look up which other KGs have each."""
        info = await self.info(kg)
        any_class = label in (None, "", ANY, ANY_LABEL)
        class_iri = None if any_class else info.class_iri.get(label)
        if not any_class and class_iri is None:
            raise ExplorerError(f"Unknown label {label!r} in KG {kg}")
        q = text.strip()
        if not q:
            if any_class or info.classes.get(class_iri, 0) >= 100:
                raise ExplorerError("text must contain at least 3 characters (empty text lists classes with fewer than 100 nodes)")
            rows, names, _ = await self.kgf.fragment_all(kg, p=bracket(RDF_TYPE), o=bracket(class_iri), max_rows=100, labels=True)
            iris = [term_key(r["s"]) for r in rows if is_node(r.get("s"))]
            nodes = await self.nodes(kg, iris, names)
            sugg = [{"identifier": n["identifier"], "name": n["name"], "label": n["label"]} for n in nodes.values()]
            sugg.sort(key=lambda s: str(s["name"]).lower())
            return {"label": label, "kg": kg, "text": text, "method": "list", "suggestions": sugg}

        suggestions: list[dict[str, Any]] = []
        seen: set[str] = set()
        # An IRI or CURIE: that node, when the KG has it.
        if expand(q) and (":" in q):
            try:
                iri = await self.resolve(kg, q)
                if await self.exists(kg, iri):
                    node = (await self.nodes(kg, [iri]))[iri]
                    if any_class or class_iri in (await self.types_of(kg, [iri]))[0][iri]:
                        suggestions.append({"identifier": iri, "name": node["name"], "label": node["label"],
                                            "match": "exact", "matched_property": "identifier", "matched_value": iri})
                        seen.add(iri)
            except (ExplorerError, KGFError):
                pass
        want = min(1000, max(60, limit * 3)) if any_class else min(1000, max(100, limit * 20))
        data = await self.search(kg, q, want)
        # Many nodes with exactly this name (CFTR in 400 species): read them all, to rank them.
        results = data.get("results", [])
        if look_up_shared and len(results) >= want and want < AMBIGUOUS_READ and \
                sum(match_kind(str((r.get("match") or {}).get("literal") or r.get("label") or ""), q) == "exact"
                    for r in results) >= limit:
            data = await self.search(kg, q, AMBIGUOUS_READ)
        hits = [r for r in data.get("results", []) if is_node(r.get("subject"))]
        iris = [term_key(r["subject"]) for r in hits]
        types, _ = await self.types_of(kg, iris)
        skip_pubs = class_iri not in PUBLICATION_CLASSES
        pubs = await self.publications(kg, iris, types) if skip_pubs else set()
        # Hits the search gave no label (the name is in a predicate of the KG's own, as
        # fda-substance-kg's ns:name): named from those predicates, not by their IRI.
        own = await self.own_names(kg, [i for r, i in zip(hits, iris) if not r.get("label")])
        for r, iri in zip(hits, iris):
            if iri in seen or iri in pubs or (class_iri and class_iri not in types.get(iri, [])) \
                    or any(map(is_statement_class, types.get(iri, []))):
                continue
            seen.add(iri)
            match = r.get("match") or {}
            value = str(match.get("literal") or r.get("label") or "")
            kind = match_kind(value, q)
            pred = match.get("predicate")
            name, source = (r["label"], None) if r.get("label") else own.get(iri) or (curie(iri) or local_name(iri), "IRI")
            # "name" only when the matched text is the node's name; else the predicate it was found
            # in (a synonym, another label property, ...).
            if value == name or not pred:
                prop = "name"
            else:
                prop = self.type_name(info, pred)
            sugg = {"identifier": iri, "name": name,
                    "label": self.primary_label(info, types.get(iri, [])), "match": kind,
                    "matched_property": prop, "matched_value": value}
            if source:
                sugg["name_source"] = source
            suggestions.append(sugg)
        if len(suggestions) < limit:
            more = [x for x in await self._prefix_matches(kg, info, q, class_iri, limit * 3) if x["identifier"] not in seen]
            pubs = await self.publications(kg, [x["identifier"] for x in more]) if skip_pubs and more else set()
            for sugg in more:
                if sugg["identifier"] not in seen and sugg["identifier"] not in pubs:
                    seen.add(sugg["identifier"])
                    suggestions.append(sugg)
        # Nodes that share their name with others (orthologs, homonyms): which other KGs have
        # each. A node the other KGs use too comes first, and the list says where.
        # Only exact matches: a partly typed word (prefix matches) costs no lookup.
        by_name: dict[str, list[dict[str, Any]]] = {}
        for s in suggestions:
            if s.get("match") == "exact":
                by_name.setdefault(str(s["name"]).lower(), []).append(s)
        shared = [s for group in by_name.values() if len(group) > 1 for s in group if SKOLEM not in s["identifier"]]
        if shared and look_up_shared:
            others = [k for k in await self.kgs() if k != kg]
            where = await self.kgs_having([s["identifier"] for s in shared], others, budget=AMBIGUOUS_BUDGET)
            for s in shared:
                s["also_in"] = where.get(s["identifier"], [])
        # Exact names first; nodes the service made from blank nodes (axioms, ...) last; among
        # equals, the ones in more KGs, then by identifier with its numbers compared as numbers
        # (NCBIGene:1080 before NCBIGene:100009471).
        suggestions.sort(key=lambda s: (SKOLEM in s["identifier"], MATCH_ORDER.get(s.get("match"), 4),
                                        s.get("matched_property") != "name", len(str(s.get("matched_value") or "")),
                                        -len(s.get("also_in", ())), natural_key(s["identifier"])))
        suggestions = suggestions[:limit]
        await self.prefer_pref_labels(kg, suggestions)
        if look_up_shared:  # asked for itself, not as part of a search of several KGs
            await self.add_species(suggestions, kg)
        return {"label": label or ANY, "kg": kg, "text": text, "method": "KGF search", "suggestions": suggestions}

    async def publications(self, kg: str, iris: list[str], types: dict[str, list[str]] | None = None) -> set[str]:
        """The IRIs that are publications: an rdf:type or biolink:category in PUBLICATION_CLASSES."""
        if not iris:
            return set()
        if types is None:
            types, _ = await self.types_of(kg, iris)
        out = {i for i in iris if PUBLICATION_CLASSES & set(types.get(i, []))}
        if BIOLINK_CATEGORY in (await self.info(kg)).predicates:
            rows, _, _ = await self.kgf.bind(kg, ["?x", bracket(BIOLINK_CATEGORY), "?c"], "?x",
                                             [bracket(i) for i in iris], max_rows=max(1000, len(iris) * 4))
            out |= {iris[r["binding"]] for r in rows if (r.get("o") or {}).get("value") in PUBLICATION_CLASSES}
        return out

    async def _prefix_matches(self, kg: str, info: KGInfo, q: str, class_iri: str | None, limit: int) -> list[dict[str, Any]]:
        """Nodes whose name starts with `q` or one of its spellings (each as typed, lower case,
        capitalized, upper case): the KGF search matches whole words only, so a partly typed word
        needs this."""
        variants = list(dict.fromkeys(v for w in spellings(q) for v in (w, w.lower(), w[:1].upper() + w[1:], w.upper())))
        found = await asyncio.gather(*(self.kgf.terms(kg, '"' + json.dumps(v, ensure_ascii=False)[1:-1], limit=limit)
                                       for v in variants), return_exceptions=True)
        lits = [t for ts in found if not isinstance(ts, BaseException) for t in ts if t.get("type") == "literal"]
        if not lits:
            return []
        lits = list({literal_term(t): t for t in lits}.values())[:200]
        rows, names, _ = await self.kgf.bind(kg, ["?s", "?p", "?o"], "?o", [literal_term(t) for t in lits],
                                            labels=True, max_rows=2000)
        hits: dict[str, tuple[str, str]] = {}
        for r in rows:
            if not is_node(r.get("s")) or local_name(r["p"]["value"]).lower() not in NAME_PREDICATES:
                continue
            iri = term_key(r["s"])
            value = str(lits[r["binding"]].get("value", ""))
            if iri not in hits or len(value) < len(hits[iri][0]):
                hits[iri] = (value, self.type_name(info, r["p"]["value"]))
        if not hits:
            return []
        types, more = await self.types_of(kg, list(hits))
        out = []
        for iri, (value, pred) in hits.items():
            if (class_iri and class_iri not in types.get(iri, [])) or any(map(is_statement_class, types.get(iri, []))):
                continue
            name = names.get(iri) or more.get(iri) or value
            out.append({"identifier": iri, "name": name, "label": self.primary_label(info, types.get(iri, [])),
                        "match": "exact" if match_kind(value, q) == "exact" else "prefix",
                        "matched_property": "name" if value == name else pred, "matched_value": value})
        return out

    async def search(self, kg: str, text: str, limit: int) -> dict[str, Any]:
        """The KGF label search for `text` in its spellings (see spellings): the results for the
        text as typed first, then the others not yet found, each subject once."""
        qs = spellings(text)
        if len(qs) == 1:
            return await self.kgf.search(kg, qs[0], limit=limit)
        found = await asyncio.gather(*(self.kgf.search(kg, q, limit=limit) for q in qs), return_exceptions=True)
        if all(isinstance(f, BaseException) for f in found):
            raise found[0]
        results, seen = [], set()
        for f in found:
            for r in [] if isinstance(f, BaseException) else f.get("results", []):
                key = json.dumps(r.get("subject"), sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    results.append(r)
        return {"results": results}

    async def search_all(self, text: str, kgs: list[str] | None, limit: int) -> list[dict[str, Any]]:
        kgs = kgs or await self.kgs()

        async def one(kg: str) -> dict[str, Any]:
            try:
                data = await self.search(kg, text, limit)
            except KGFError as e:
                return {"kg": kg, "error": str(e)}
            hits = [r for r in data.get("results", []) if is_node(r.get("subject"))]
            if not hits:
                return {"kg": kg, "hits": []}
            info = await self.info(kg)
            iris = [term_key(r["subject"]) for r in hits]
            types, _ = await self.types_of(kg, iris)
            return {"kg": kg, "hits": [
                {"id": self.node_id(kg, iri), "identifier": iri, "curie": curie(iri), "name": r.get("label"),
                 "label": self.primary_label(info, types.get(iri, [])), "match_kind": r.get("match_kind"),
                 "score": r.get("score")}
                for r, iri in zip(hits, iris)]}

        return list(await asyncio.gather(*(one(kg) for kg in kgs)))

    # ------------------------------------------------------------------ same-as

    async def kgs_with(self, iri: str, among: list[str] | None = None, budget: float = SAME_AS_BUDGET) -> list[str]:
        """The KGs (of `among`, default all) that have `iri` as a subject or object. KGs that do
        not answer within `budget` seconds are left out (and looked up again next time)."""
        among = among or await self.kgs()
        hit = self._same_as.get(iri)
        if hit and time.monotonic() - hit[0] < SAME_AS_TTL and set(among) <= hit[2]:
            return [k for k in hit[1] if k in among]
        if iri.startswith("_:"):
            return []

        async def check(kg: str) -> tuple[str, bool]:
            return kg, await self.exists(kg, iri)

        tasks = [asyncio.create_task(check(kg)) for kg in among]
        done, pending = await asyncio.wait(tasks, timeout=budget)
        for t in pending:
            t.cancel()
        found, checked = [], []
        for t in done:
            if t.exception() is None:
                kg, ok = t.result()
                checked.append(kg)
                if ok:
                    found.append(kg)
        order = {k: i for i, k in enumerate(among)}
        found.sort(key=order.get)
        if not pending:
            self._same_as[iri] = (time.monotonic(), found, set(checked))
        return found

    async def kgs_having(self, iris: list[str], among: list[str] | None = None,
                         budget: float = SAME_AS_BUDGET) -> dict[str, list[str]]:
        """For many IRIs at once, the KGs (of `among`, default all) that have each as a subject or
        object: two count requests per KG for all of them. KGs that do not answer within
        `budget` seconds are left out. Fills the cache kgs_with reads."""
        among = among or await self.kgs()
        iris = [i for i in dict.fromkeys(iris) if not i.startswith("_:")]
        now = time.monotonic()
        out: dict[str, list[str]] = {}
        todo = []
        for i in iris:
            hit = self._same_as.get(i)
            if hit and now - hit[0] < SAME_AS_TTL and set(among) <= hit[2]:
                out[i] = [k for k in hit[1] if k in among]
            else:
                todo.append(i)
        if not todo:
            return out

        async def check(kg: str) -> tuple[str, set[str]]:
            subj, obj = await asyncio.gather(self.kgf.count_each(kg, "s", todo), self.kgf.count_each(kg, "o", todo))
            return kg, {i for i, a, b in zip(todo, subj, obj) if a or b}

        tasks = [asyncio.create_task(check(kg)) for kg in among]
        done, pending = await asyncio.wait(tasks, timeout=budget)
        for t in pending:
            t.cancel()
        has: dict[str, set[str]] = {}
        for t in done:
            if t.exception() is None:
                kg, found = t.result()
                has[kg] = found
            else:
                log.warning("KG lookup of %d IRIs failed: %s", len(todo), t.exception())
        for i in todo:
            out[i] = [k for k in among if i in has.get(k, ())]
            if not pending:
                self._same_as[i] = (now, out[i], set(has))
        return out

    # ------------------------------------------------------------------ neighborhood

    # ----- RDF reification -------------------------------------------------------------------
    # A KG may describe a triple (s, p, o) by a statement node st with st rdf:subject s,
    # st rdf:predicate p, st rdf:object o, plus properties of the triple itself (scores,
    # evidence, sources). Biolink associations do the same with biolink:subject, biolink:predicate
    # and biolink:object (STATEMENT_VOCABS; a KG can use both). The explorer never shows statement
    # nodes: a statement is the relationship s -p-> o, and its other values are that
    # relationship's properties. Statements whose triple is also stated directly add their
    # properties to it; the others become relationships.

    async def vocabs(self, kg: str) -> list[Vocab]:
        """The statement vocabularies the KG uses (all three of their predicates occur in it)."""
        preds = set((await self.info(kg)).predicates)
        return [v for v in STATEMENT_VOCABS if set(v) <= preds]

    async def reifies(self, kg: str) -> bool:
        """Whether the KG has statements (see vocabs)."""
        return bool(await self.vocabs(kg))

    async def statements(self, kg: str, nodes: list[str], role: str,
                         max_rows: int = STATEMENT_READ) -> tuple[list[Statement], bool]:
        """The statements whose subject (role "subject") or object (role "object") is one of
        `nodes`, with their triple, and whether all of them were read."""
        if not nodes:
            return [], True
        found: list[Statement] = []
        complete = True
        for vocab in await self.vocabs(kg):
            pos = vocab[0] if role == "subject" else vocab[2]
            rows, _, all_rows = await self.kgf.bind(kg, ["?st", bracket(pos), "?x"], "?x",
                                                    [bracket(n) for n in nodes], max_rows=max_rows)
            anchors: dict[str, tuple[str, str]] = {}
            for r in rows:
                b, st = r.get("binding"), r.get("s")
                if b is not None and b < len(nodes) and is_node(st):
                    anchors.setdefault(term_key(st), (nodes[b], role))
            stmts, done = await self.resolve_statements(kg, anchors, vocab)
            found += stmts
            complete = complete and all_rows and done
        return found, complete

    async def resolve_statements(self, kg: str, anchors: dict[str, tuple[str, str]],
                                 vocab: Vocab | None = None) -> tuple[list[Statement], bool]:
        """The triples of statements known by one end: {statement: (node, "subject" | "object")},
        in `vocab` (default: each of the KG's vocabularies)."""
        if not anchors:
            return [], True
        if vocab is None:
            found: list[Statement] = []
            complete = True
            for v in await self.vocabs(kg):
                stmts, done = await self.resolve_statements(kg, anchors, v)
                found += stmts
                complete = complete and done
            return found, complete
        subj_p, pred_p, obj_p = vocab
        sts = list(anchors)
        values = [bracket(st) for st in sts]
        need_obj = [i for i, st in enumerate(sts) if anchors[st][1] == "subject"]
        need_subj = [i for i, st in enumerate(sts) if anchors[st][1] == "object"]

        async def ends(pred: str, idx: list[int]) -> tuple[dict[str, str], bool]:
            if not idx:
                return {}, True
            rows, _, complete = await self.kgf.bind(kg, ["?st", bracket(pred), "?y"], "?st",
                                                    [values[i] for i in idx], max_rows=len(idx) * 2 + 100)
            out: dict[str, str] = {}
            for r in rows:
                b, o = r.get("binding"), r.get("o")
                if b is not None and b < len(idx) and is_node(o):
                    out.setdefault(sts[idx[b]], o["value"] if pred == pred_p else term_key(o))
            return out, complete

        (preds, c1), (objs, c2), (subjs, c3) = await asyncio.gather(
            ends(pred_p, list(range(len(sts)))), ends(obj_p, need_obj), ends(subj_p, need_subj))
        out: list[Statement] = []
        for st in sts:
            node, role = anchors[st]
            p = preds.get(st)
            far = objs.get(st) if role == "subject" else subjs.get(st)
            if p is None or far is None:
                continue
            out.append((st, node, p, far) if role == "subject" else (st, far, p, node))
        return out, c1 and c2 and c3

    async def statement_values(self, kg: str, sts: list[str]) -> dict[str, dict[str, list[Any]]]:
        """The values of statements, by property name (the predicate's CURIE): literals, and
        links to other nodes (a biolink association's supporting study or evidence code) as the
        node's CURIE. Not the statement's own links (its triple), classes or biolink:category."""
        if not sts:
            return {}
        info = await self.info(kg)
        rows, _, _ = await self.kgf.bind(kg, ["?st", "?p", "?o"], "?st", [bracket(st) for st in sts],
                                         max_rows=max(10000, len(sts) * 40))
        out: dict[str, dict[str, list[Any]]] = {}
        for r in rows:
            b, o, p = r.get("binding"), r.get("o"), (r.get("p") or {}).get("value")
            if b is None or b >= len(sts) or not o or not p:
                continue
            if is_node(o):
                if p in REIFICATION or p == RDF_TYPE or p == BIOLINK_CATEGORY or o.get("type") == "bnode":
                    continue
                value: Any = curie(o["value"]) or o["value"]
            else:
                value = literal_value(o)
            out.setdefault(sts[b], {}).setdefault(self.type_name(info, p), []).append(value)
        return out

    async def triple_values(self, kg: str, index: dict[Triple, list[str]]) -> dict[Triple, dict[str, Any]]:
        """{triple: its statements} → {triple: the statements' properties}."""
        vals = await self.statement_values(kg, list(dict.fromkeys(st for sts in index.values() for st in sts)))
        out: dict[Triple, dict[str, Any]] = {}
        for t, sts in index.items():
            merged: dict[str, list[Any]] = {}
            for st in sts:
                for k, v in vals.get(st, {}).items():
                    merged.setdefault(k, []).extend(v)
            out[t] = {k: _short_values(v) for k, v in sorted(merged.items())}
        return out

    async def statements_among(self, kg: str, subjects: list[str],
                               objects: list[str]) -> tuple[dict[Triple, list[str]], bool]:
        """The statements whose subject is one of `subjects` and object one of `objects`, by triple,
        and whether all of them were found. They are those of one end (the one with fewer nodes)
        that the other end has too. A hub can have too many to read (a gene measured in every
        assay), which says nothing about those of the other end: these are then asked for their
        other end themselves. In each of the KG's statement vocabularies."""
        if not subjects or not objects:
            return {}, True
        index: dict[Triple, list[str]] = {}
        complete = True
        for vocab in await self.vocabs(kg):
            idx, done = await self._statements_among(kg, subjects, objects, vocab)
            for t, sts in idx.items():
                index.setdefault(t, []).extend(sts)
            complete = complete and done
        return index, complete

    async def _statements_among(self, kg: str, subjects: list[str], objects: list[str],
                                vocab: Vocab) -> tuple[dict[Triple, list[str]], bool]:
        """statements_among in one vocabulary."""
        subj_p, pred_p, obj_p = vocab
        nodes = {subj_p: subjects, obj_p: objects}

        async def of_end(pos: str) -> tuple[dict[str, str], bool]:
            keys = nodes[pos]
            rows, _, complete = await self.kgf.bind(kg, ["?st", bracket(pos), "?x"], "?x",
                                                    [bracket(k) for k in keys], max_rows=STATEMENT_ROWS)
            return {term_key(r["s"]): keys[r["binding"]] for r in rows
                    if r.get("binding") is not None and r["binding"] < len(keys) and is_node(r.get("s"))}, complete

        async def ask(pos: str, sts: list[str]) -> tuple[dict[str, str], bool]:
            if not sts:
                return {}, True
            wanted = set(nodes[pos])
            rows, _, complete = await self.kgf.bind(kg, ["?st", bracket(pos), "?x"], "?st",
                                                    [bracket(st) for st in sts], max_rows=len(sts) * 2 + 100)
            return {sts[r["binding"]]: term_key(r["o"]) for r in rows
                    if r.get("binding") is not None and r["binding"] < len(sts) and is_node(r.get("o"))
                    and term_key(r["o"]) in wanted}, complete

        near, far = sorted(nodes, key=lambda pos: len(nodes[pos]))
        found = {near: await of_end(near)}
        if found[near][1] and len(found[near][0]) <= STATEMENT_ASK:
            found[far] = await ask(far, list(found[near][0]))
        else:
            found[far] = await of_end(far)
            if found[near][1] and not found[far][1]:
                found[far] = await ask(far, list(found[near][0]))
            elif found[far][1] and not found[near][1]:
                found[near] = await ask(near, list(found[far][0]))
        (by_s, all_s), (by_o, all_o) = found[subj_p], found[obj_p]
        complete = all_s and all_o
        both = [st for st in by_s if st in by_o]
        if not both:
            return {}, complete
        rows, _, all_p = await self.kgf.bind(kg, ["?st", bracket(pred_p), "?p"], "?st",
                                             [bracket(st) for st in both], max_rows=len(both) * 2 + 100)
        index: dict[Triple, list[str]] = {}
        for r in rows:
            b, p = r.get("binding"), r.get("o")
            if b is not None and b < len(both) and is_node(p):
                st = both[b]
                index.setdefault((by_s[st], p["value"], by_o[st]), []).append(st)
        return index, complete and all_p

    async def read_edge_properties(self, kg: str, triples: list[Triple]) -> tuple[dict[Triple, dict[str, Any]], set[Triple]]:
        """The properties of relationships from the statements about them (triples without a
        statement are left out), and the triples for which it is not known whether they have
        any: there were too many statements to read."""
        if not triples:
            return {}, set()
        want = set(triples)
        index, complete = await self.statements_among(kg, list(dict.fromkeys(t[0] for t in want)),
                                                      list(dict.fromkeys(t[2] for t in want)))
        return (await self.triple_values(kg, {t: sts for t, sts in index.items() if t in want}),
                set() if complete else want - index.keys())

    async def edge_properties(self, kg: str, triples: list[Triple]) -> dict[Triple, dict[str, Any]]:
        """read_edge_properties, only the properties."""
        return (await self.read_edge_properties(kg, triples))[0]

    async def relationship_schema(self, kg: str) -> list[dict[str, Any]]:
        """The relationship types of `kg` that statements give properties, from a few statements
        of each: {type, predicate, properties: {name: kind}, subjects and objects (the classes of
        the nodes at each end), classes (at either end)}."""
        if kg not in self._rel_schema:
            found: list[dict[str, Any]] = []
            info = await self.info(kg)
            for subj_p, pred_p, obj_p in await self.vocabs(kg):
                page = await self.kgf.distinct(kg, "o", p=bracket(pred_p), limit=REL_TYPES_MAX)
                preds = [r["o"]["value"] for r in page.get("rows", []) if is_node(r.get("o"))]
                pages = await asyncio.gather(*(
                    self.kgf.fragment(kg, p=bracket(pred_p), o=bracket(p), limit=REL_SAMPLE) for p in preds))
                sample = {p: [term_key(r["s"]) for r in pg.get("rows", []) if is_node(r.get("s"))]
                          for p, pg in zip(preds, pages)}
                sts = list(dict.fromkeys(st for some in sample.values() for st in some))

                async def ends(pos: str, sts: list[str] = sts) -> dict[str, str]:
                    rows, _, _ = await self.kgf.bind(kg, ["?st", bracket(pos), "?x"], "?st",
                                                     [bracket(st) for st in sts], max_rows=len(sts) * 2 + 100)
                    return {sts[r["binding"]]: term_key(r["o"]) for r in rows
                            if r.get("binding") is not None and r["binding"] < len(sts) and is_node(r.get("o"))}

                if sts:
                    values, subj, obj = await asyncio.gather(
                        self.statement_values(kg, sts), ends(subj_p), ends(obj_p))
                    nodes = await self.nodes(kg, list(dict.fromkeys([*subj.values(), *obj.values()])))
                    for p, some in sample.items():
                        t = self.type_name(info, p)
                        props = self.type_properties([{"type": t, "properties": values.get(st)} for st in some]).get(t)
                        if props:
                            labels = [sorted({nodes[e[st]]["label"] for st in some if st in e}) for e in (subj, obj)]
                            found.append({"type": t, "predicate": p, "properties": dict(sorted(props.items())),
                                          "subjects": labels[0], "objects": labels[1],
                                          "classes": sorted({*labels[0], *labels[1]})})
            self._rel_schema[kg] = found
        return self._rel_schema[kg]

    async def _schema(self, kg: str) -> list[dict[str, Any]]:
        """relationship_schema, or none when it cannot be read (the other KGs' are still of use)."""
        try:
            return await self.relationship_schema(kg)
        except KGFError as e:
            log.warning("Relationship properties of %s not read: %s", kg, e)
            return []

    async def relationship_properties(self, node_ids: list[str] | None = None,
                                      labels: list[str] | None = None) -> dict[str, Any]:
        """The relationship types with properties of their own (see relationship_schema) that nodes
        (`kg|iri`) have and that nodes of classes (`kg|label`) can have: {nodes: {id: [type]},
        labels: {key: [type]}, types: {type: {property: kind}}}. A node is checked for each type
        its class can have, by counting its triples of that type; a type stated only by
        statements has none to count, and is then taken from the class. A node is looked up in
        each of the IRI forms of its identifier that its KG has (for a merged node, give
        `kg|iri` for each of its KGs)."""
        nodes, classes = await asyncio.gather(self._node_relationship_types(node_ids or []),
                                              self._class_relationship_types(labels or []))
        types: dict[str, dict[str, str]] = {}
        for r in [*nodes[1], *classes[1]]:
            known = types.setdefault(r["type"], {})
            for k, kind in r["properties"].items():
                known[k] = kind if known.get(k, kind) == kind else "string"
        return {"nodes": nodes[0], "labels": classes[0], "types": types}

    async def _node_relationship_types(self, node_ids: list[str]) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
        by_kg: dict[str, dict[str, str]] = {}  # kg -> {iri: the id as given}
        for nid in dict.fromkeys(node_ids):
            kg, iri = self.locate(nid)
            if kg == MERGED:
                raise ExplorerError(f"{nid} is a merged node: give it as `kg|iri` for each of its KGs")
            by_kg.setdefault(await self.check_kg(kg), {})[iri] = nid
        out: dict[str, list[str]] = {}
        used: list[dict[str, Any]] = []

        async def one(kg: str, ids: dict[str, str]) -> None:
            schema, info = await asyncio.gather(self._schema(kg), self.info(kg))
            if not schema:
                out.update({nid: [] for nid in ids.values()})
                return
            # Each IRI form of the identifiers that the KG has (a merged node's IRI is one form).
            forms = {i: iri_variants(i) if mergeable(i) else [i] for i in ids}
            candidates = list(dict.fromkeys(f for fs in forms.values() for f in fs))
            if len(candidates) > len(ids):
                subj, obj = await asyncio.gather(self.kgf.count_each(kg, "s", candidates),
                                                 self.kgf.count_each(kg, "o", candidates))
                present = {f for f, a, b in zip(candidates, subj, obj) if a or b}
                forms = {i: [f for f in fs if f in present] for i, fs in forms.items()}
            iris = list(dict.fromkeys(f for fs in forms.values() for f in fs))
            nodes = await self.nodes(kg, iris) if iris else {}
            has: dict[str, list[str]] = {i: [] for i in iris}

            async def check(r: dict[str, Any], role: str, classes: list[str]) -> None:
                these = [i for i in iris if i in nodes and nodes[i]["label"] in classes]
                if not these:
                    return
                if info.predicates.get(r["predicate"]):
                    counts = await self.kgf.count_each(kg, role, these, predicate=r["predicate"])
                    these = [i for i, c in zip(these, counts) if c]
                for i in these:
                    if r["type"] not in has[i]:
                        has[i].append(r["type"])

            await asyncio.gather(*(check(r, role, r[end]) for r in schema
                                   for role, end in (("s", "subjects"), ("o", "objects"))))
            for i, nid in ids.items():
                out[nid] = sorted({t for f in forms[i] for t in has[f]})
            used.extend(r for r in schema if any(r["type"] in t for t in has.values()))

        await asyncio.gather(*(one(kg, ids) for kg, ids in by_kg.items()))
        return out, used

    async def _class_relationship_types(self, labels: list[str]) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
        pairs: dict[str, tuple[str, str]] = {}
        for key in labels:
            kg, label = self.split_label(None, key)
            if not kg or not label:
                raise ExplorerError(f"Give the class with its KG, as `kg|label` (not {key!r})")
            pairs[key] = (await self.check_kg(kg), label)
        kgs = list(dict.fromkeys(kg for kg, _ in pairs.values()))
        schemas = dict(zip(kgs, await asyncio.gather(*(self._schema(kg) for kg in kgs))))
        found = {key: [r for r in schemas[kg] if label in r["classes"]] for key, (kg, label) in pairs.items()}
        return ({key: [r["type"] for r in rs] for key, rs in found.items()},
                [r for rs in found.values() for r in rs])

    @staticmethod
    def type_properties(edges: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
        """{relationship type: {property: kind}} for the filter menu."""
        out: dict[str, dict[str, str]] = {}
        for e in edges:
            known = out.setdefault(e["type"], {})
            for k, v in (e.get("properties") or {}).items():
                v0 = v[0] if isinstance(v, list) and v else v
                kind = "boolean" if isinstance(v0, bool) else "number" if isinstance(v0, (int, float)) else "string"
                known[k] = kind if known.get(k, kind) == kind else "string"
        return out

    async def property_values(self, kg: str, scope: str, owner: str, name: str) -> dict[str, Any]:
        """What values property `name` of KG `kg` has, for the explorer's filter: on nodes of class
        `owner` (`scope` "node") or on relationships of type `owner` ("edge"; their statements).
        Returns `sampled` (values read) and `complete` (all of them), and for numbers `number` (min,
        max, median, p05, p95, integer), for text `values` ([value, count], most common first, at
        most VALUE_CHOICES) and `distinct`. A property with at most VALUE_CHOICES different short
        values is an enumeration: `few` and `every`, with all of them and their counts. Its values
        are those of the predicate in the whole KG (KGF counts them at once), except that a rare one
        (VALUE_RARE uses or fewer) is left out when no node of class `owner` has it: a KG may
        describe its own properties in the data (a schema node with the property's description)."""
        if scope not in ("node", "edge"):
            raise ExplorerError('scope must be "node" or "edge"')
        info = await self.info(kg)
        pred = self.predicate_iri(info, name)
        if not pred or pred not in info.predicates:
            raise ExplorerError(f"KG {kg} has no property {name!r}")
        d = await self.kgf.distinct(kg, "o", p=bracket(pred), limit=VALUE_CHOICES + 1)
        rows = [(r["o"], int(r.get("count") or 0)) for r in d.get("rows", []) if r.get("o") and not is_node(r["o"])]
        distinct = int((d.get("distinct") or {}).get("value", len(rows)))
        listed = distinct <= VALUE_CHOICES and len(rows) == distinct
        if listed and scope == "node":
            rows = await self._on_class(kg, info, pred, owner, rows)
        if listed:
            values = [(literal_value(o), c) for o, c in rows]
            sample = [v for v, c in values for _ in range(min(c, VALUE_SAMPLE))]
        else:
            got = await self.kgf.sample(kg, VALUE_SAMPLE, p=bracket(pred))
            sample = [literal_value(r["o"]) for r in got if r.get("o") and not is_node(r["o"])]
            values = list(Counter(map(str, sample)).most_common(VALUE_CHOICES))
        out: dict[str, Any] = {"sampled": sum(c for _, c in values) if listed else len(sample), "complete": listed}
        numbers = sorted(float(v) for v in sample if isinstance(v, (int, float)) and not isinstance(v, bool))
        if numbers and len(numbers) >= 0.9 * len(sample):
            def at(q: float) -> float:
                return numbers[min(len(numbers) - 1, int(q * len(numbers)))]

            integer = all(isinstance(v, int) for v in sample if isinstance(v, (int, float)))
            out["number"] = {k: (int(x) if integer else x) for k, x in
                             {"min": numbers[0], "max": numbers[-1], "median": at(0.5), "p05": at(0.05), "p95": at(0.95)}.items()}
            out["number"]["integer"] = integer
        texts = sorted(([str(v), c] for v, c in values), key=lambda x: (-x[1], x[0]))
        if listed and texts and max(len(v) for v, _ in texts) <= VALUE_MENU_CHARS:
            out.update(few=True, every=True, values=texts, distinct=len(texts))
        elif texts and "number" not in out:
            out.update(values=texts, distinct=distinct)
        return out

    async def _on_class(self, kg: str, info: KGInfo, pred: str, owner: str,
                        rows: list[tuple[dict[str, Any], int]]) -> list[tuple[dict[str, Any], int]]:
        """Of an enumeration's values (`rows`: term, count), those used more than VALUE_RARE times,
        and the rarer ones that some node of class `owner` has."""
        rare = [o for o, c in rows if c <= VALUE_RARE]
        if not rare or len(rare) > 20:
            return rows

        async def holders(o: dict[str, Any]) -> list[str]:
            got, _, _ = await self.kgf.fragment_all(kg, p=bracket(pred), o=literal_term(o), max_rows=VALUE_RARE)
            return [term_key(r["s"]) for r in got if is_node(r.get("s"))]

        subjects = await asyncio.gather(*(holders(o) for o in rare))
        types, _ = await self.types_of(kg, list({s for ss in subjects for s in ss}))
        off = {id(o) for o, ss in zip(rare, subjects)
               if ss and not any(self.class_label(info, t) == owner for s in ss for t in types.get(s, []))}
        return [(o, c) for o, c in rows if id(o) not in off]

    async def neighbor_label_counts(self, kg: str, iri: str, filter_text: str | None) -> dict[str, Any]:
        """How many distinct neighbors node `iri` of `kg` has of each main label (as the
        neighborhood labels them), those `filter_text` keeps, for the explorer's legend and "+N
        more" chip: {labels: {label: count}}. Read in full, so not for a node with more than
        COUNT_READ relationships ({too_many: true}), nor with a filter on properties other than
        names and identifiers ({filter_on_properties: true}); relationships stated only by
        statements are left out."""
        flt = await self.compile_filter(filter_text, [kg])
        if flt and flt.needs_props:
            return {"filter_on_properties": True}
        info = await self.info(kg)
        term = bracket(iri)
        out_d, in_d = await asyncio.gather(
            self.kgf.distinct(kg, "p", s=term, limit=1000), self.kgf.distinct(kg, "p", o=term, limit=1000))
        degrees = [(r["p"]["value"], "out", int(r.get("count") or 0)) for r in out_d.get("rows", [])]
        degrees += [(r["p"]["value"], "in", int(r.get("count") or 0)) for r in in_d.get("rows", [])]
        vocab_preds = {p for v in await self.vocabs(kg) for p in v}
        degrees = [x for x in degrees if not (x[0] == RDF_TYPE and x[1] == "out")
                   and not (x[1] == "in" and x[0] in vocab_preds)]
        if sum(c for _, _, c in degrees) > COUNT_READ:
            return {"too_many": True}

        async def read(pred: str, direction: str, count: int) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
            if direction == "out":
                return await self.kgf.fragment_all(kg, s=term, p=bracket(pred), max_rows=count + 1, labels=True)
            return await self.kgf.fragment_all(kg, p=bracket(pred), o=term, max_rows=count + 1, labels=True)

        pages = await asyncio.gather(*(read(p, d, c) for p, d, c in degrees))
        names: dict[str, Any] = {}
        links: dict[str, list[str]] = {}  # neighbor -> the predicates linking it
        for (pred, direction, _), (rows, labs, _) in zip(degrees, pages):
            names.update({k: v for k, v in labs.items() if v})
            for r in rows:
                other = r.get("o") if direction == "out" else r.get("s")
                if is_node(other) and term_key(other) != iri:
                    links.setdefault(term_key(other), []).append(pred)
        types, _ = await self.types_of(kg, list(links))
        counts: dict[str, int] = {}
        for n, preds in links.items():
            ts = types.get(n, [])
            node = {"identifier": n, "label": self.primary_label(info, ts),
                    "labels": list(dict.fromkeys(self.class_label(info, t) for t in ts)) or [UNTYPED],
                    "name": str(names.get(n) or curie(n) or local_name(n))}
            if flt and not any(flt(self.item(self.type_name(info, p), p, node, None, {})) for p in dict.fromkeys(preds)):
                continue
            counts[node["label"]] = counts.get(node["label"], 0) + 1
        return {"labels": counts}

    async def _numbers(self, kg: str, sts: list[str], pred: str | None = None) -> dict[str, dict[str, list[float]]]:
        """The numbers on statements, {predicate: {statement: values}}: of one predicate, or all."""
        rows, _, _ = await self.kgf.bind(kg, ["?st", bracket(pred) if pred else "?p", "?o"], "?st", [bracket(st) for st in sts],
                                         max_rows=max(10_000, len(sts) * (2 if pred else 40)))
        out: dict[str, dict[str, list[float]]] = {}
        for r in rows:
            b, o, p = r.get("binding"), r.get("o"), pred or (r.get("p") or {}).get("value")
            if b is None or b >= len(sts) or not o or not p or is_node(o):
                continue
            v = literal_value(o)
            if is_number(v):
                out.setdefault(p, {}).setdefault(sts[b], []).append(v)
        return out

    async def _ranked(self, kg: str, stated: dict[str, list[str]], top: int | None,
                      wanted: str | None) -> tuple[Ranking, list[str]]:
        """How to rank a node's neighbors of one relationship type, given as {neighbor: the
        statements of its relationship}, and the neighbors, the best first. `top`: how many of
        them matter (None: all); equal values after these are left in the order given."""
        info = await self.info(kg)
        sts = [st for some in stated.values() for st in some]
        sample = sts[::max(1, len(sts) // RANK_SAMPLE)][:RANK_SAMPLE]
        numbers = await self._numbers(kg, sample)
        preds = {self.type_name(info, p): p for p in numbers}
        ranking = rank_choice([(name, len(numbers[p]), len({v for vs in numbers[p].values() for v in vs}))
                               for name, p in preds.items()], len(sample), wanted)
        order = list(stated)
        if not ranking.by:
            return ranking, order

        async def keys(prop: str, nbrs: list[str]) -> dict[str, float]:
            of = [st for n in nbrs for st in stated[n]]
            values = (await self._numbers(kg, of, preds[prop])).get(preds[prop], {})
            return {n: sort_key(prop, [v for st in stated[n] for v in values.get(st, ())]) for n in nbrs}

        first = await keys(ranking.by, order)
        order.sort(key=first.__getitem__)
        if ranking.ties:
            same = Counter(first.values())
            seen = {first[n] for n in order[:top]}
            tied = [n for n in order if same[first[n]] > 1 and first[n] in seen]
            if tied:
                second = await keys(ranking.ties, tied)
                order.sort(key=lambda n: (first[n], second.get(n, 0.0)))
        return ranking, order

    async def neighborhood(self, kg: str, iri: str, limit: int, filter_text: str | None,
                           label: str | None = None, same_as: bool | None = None,
                           rank_by: dict[str, str] | None = None) -> dict[str, Any]:
        if not 1 <= limit <= MAX_PER_TYPE:
            raise ExplorerError(f"limit_per_type must be between 1 and {MAX_PER_TYPE}")
        info = await self.info(kg)
        flt = await self.compile_filter(filter_text, [kg])
        term = bracket(iri)
        out_d, in_d = await asyncio.gather(
            self.kgf.distinct(kg, "p", s=term, limit=1000), self.kgf.distinct(kg, "p", o=term, limit=1000))
        degrees = [(r["p"]["value"], "out", int(r.get("count") or 0)) for r in out_d.get("rows", [])]
        degrees += [(r["p"]["value"], "in", int(r.get("count") or 0)) for r in in_d.get("rows", [])]
        # Statements about the center's triples are not neighbors: they are its relationships.
        reif = await self.reifies(kg)
        st_counts: dict[str, int] = {}
        if reif:
            vocab_preds = {p for v in await self.vocabs(kg) for p in v}
            for p, d, c in degrees:
                if d == "in" and p in vocab_preds and (p in SUBJECT_LINKS or p in OBJECT_LINKS):
                    role = "subject" if p in SUBJECT_LINKS else "object"
                    st_counts[role] = st_counts.get(role, 0) + c
            degrees = [x for x in degrees if not (x[1] == "in" and x[0] in vocab_preds)]
        if not degrees and not st_counts:
            raise ExplorerError(f"KG {kg} has no node {iri!r}")
        # With a filter, every relationship is read, up to FILTER_READ in all: the types with the
        # fewest first, each at least FILTER_FETCH.
        fetches: dict[tuple[str, str], int] = {}
        if flt:
            budget = FILTER_READ
            for p, d, c in sorted(degrees, key=lambda x: x[2]):
                if p == RDF_TYPE and d == "out":  # the node's own classes, not neighbors
                    continue
                fetches[(p, d)] = max(FILTER_FETCH, min(c, budget))
                budget = max(0, budget - min(c, fetches[(p, d)]))

        async def read(pred: str, direction: str, count: int) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
            fetch = fetches.get((pred, direction), limit)
            if pred == RDF_TYPE and direction == "out":
                return (await self.kgf.fragment_all(kg, s=term, p=bracket(pred), max_rows=200, labels=True))
            if direction == "out":
                return await self.kgf.fragment_all(kg, s=term, p=bracket(pred), max_rows=max(fetch, LIST_LIMIT + 1), labels=True)
            return await self.kgf.fragment_all(kg, p=bracket(pred), o=term, max_rows=fetch, labels=True)

        # The center's statements, when not too many: relationships stored only as statements, and
        # the properties of the others without a further search.
        # Up to RANK_READ of them when a type with more neighbors than are shown has numbers to rank
        # them by; when that fails, it is as if there were too many.
        numeric: set[str] = set()  # predicates whose statements have numbers
        if st_counts and any(c > limit for c in st_counts.values()):
            numeric = {r["predicate"] for r in await self._schema(kg) if "number" in r["properties"].values()}
        roles = [r for r, c in st_counts.items() if c <= STATEMENT_READ]
        for role, count in st_counts.items():
            d = "out" if role == "subject" else "in"
            if STATEMENT_READ < count <= RANK_READ and any(
                    p in numeric and way == d and c > limit for p, way, c in degrees):
                roles.append(role)

        async def own_statements(role: str) -> tuple[list[Statement], bool]:
            if st_counts[role] <= STATEMENT_READ:
                return await self.statements(kg, [iri], role)
            try:
                return await asyncio.wait_for(self.statements(kg, [iri], role, max_rows=RANK_READ + 1), RANK_BUDGET)
            except (KGFError, TimeoutError) as e:
                log.warning("%s: the statements of %s not read to rank its neighbors: %s", kg, iri, e or "too slow")
                return [], False

        pages, *own = await asyncio.gather(asyncio.gather(*(read(p, d, c) for p, d, c in degrees)),
                                           *(own_statements(r) for r in roles))
        stmt_index: dict[Triple, list[str]] = {}
        roles_read = set()
        for role, (stmts, complete) in zip(roles, own):
            if complete:
                roles_read.add(role)
            for st, s_, p_, o_ in stmts:
                stmt_index.setdefault((s_, p_, o_), []).append(st)
        names: dict[str, Any] = {}
        center_types: list[str] = []
        center_props: dict[str, list[Any]] = {}
        groups: list[dict[str, Any]] = []  # per (predicate, direction): its neighbors
        for (pred, direction, count), (rows, labs, card) in zip(degrees, pages):
            names.update({k: v for k, v in labs.items() if v})
            if direction == "out":
                objs = [r["o"] for r in rows if r.get("o")]
                if pred == RDF_TYPE:
                    center_types += [term_key(o) for o in objs if is_node(o)]
                    continue
                lits = [literal_value(o) for o in objs if not is_node(o)]
                if lits:
                    center_props.setdefault(self.type_name(info, pred), []).extend(lits)
                nbrs = [term_key(o) for o in objs if is_node(o)]
                node_total = count - len(lits) if len(rows) >= card else count
            else:
                nbrs = [term_key(r["s"]) for r in rows if is_node(r.get("s"))]
                node_total = count
            if nbrs:
                groups.append({"pred": pred, "direction": direction, "neighbors": nbrs, "total": node_total,
                               "read_all": len(rows) >= card})
        # Relationships stated only by a statement.
        by_key = {(g["pred"], g["direction"]): g for g in groups}
        only_statements = 0
        for s_, p_, o_ in stmt_index:
            direction, other = ("out", o_) if s_ == iri else ("in", s_)
            if other == iri:
                continue
            g = by_key.get((p_, direction))
            if g is None:
                g = by_key[(p_, direction)] = {"pred": p_, "direction": direction, "neighbors": [], "total": 0,
                                               "read_all": True, "seen": set()}
                groups.append(g)
            if not g["read_all"]:
                continue  # the direct triples were not all read: this one may be among the others
            seen = g.setdefault("seen", set(g["neighbors"]))
            if other not in seen:
                seen.add(other)
                g["neighbors"].append(other)
                g["total"] += 1
                only_statements += 1

        # The best neighbors first, where there are more than are shown.
        async def rank(g: dict[str, Any]) -> None:
            out = g["direction"] == "out"
            if g["total"] <= limit or g["pred"] not in numeric or ("subject" if out else "object") not in roles_read:
                return
            stated: dict[str, list[str]] = {}
            for (s_, p_, o_), sts in stmt_index.items():
                if p_ == g["pred"] and (s_ if out else o_) == iri and (n := o_ if out else s_) != iri:
                    stated[n] = sts
            if flt:  # of the neighbors read, which the filter is applied to
                stated = {n: stated[n] for n in g["neighbors"] if n in stated}
            if not stated:
                return
            try:
                g["ranking"], order = await asyncio.wait_for(
                    self._ranked(kg, stated, None if flt else limit, (rank_by or {}).get(self.type_name(info, g["pred"]))), RANK_BUDGET)
            except (KGFError, TimeoutError) as e:
                log.warning("%s: %s neighbors of %s not ranked: %s", kg, g["pred"], iri, e or "too slow")
                return
            if g["ranking"].by:
                g["neighbors"] = list(dict.fromkeys([*order, *g["neighbors"]]))[:None if flt else limit]

        await asyncio.gather(*(rank(g) for g in groups))

        all_nbrs = list(dict.fromkeys(n for g in groups for n in g["neighbors"]))
        nodes = await self.nodes(kg, [iri, *all_nbrs], names)
        center = nodes[iri]
        center["center"] = True
        if center_types:
            center["labels"] = list(dict.fromkeys(self.class_label(info, t) for t in center_types))
            center["label"] = self.primary_label(info, center_types)
        props = None
        owners: dict[str, set[str]] = {}
        eprops: dict[Triple, dict[str, Any]] = {}
        loaded: set[Triple] = set()
        unread: set[Triple] = set()  # their properties are not known (see read_edge_properties)

        def triple(g: dict[str, Any], n: str) -> Triple:
            return (iri, g["pred"], n) if g["direction"] == "out" else (n, g["pred"], iri)

        async def load_edge_props(triples: list[Triple]) -> None:
            todo = [t for t in dict.fromkeys(triples) if t not in loaded]
            if not reif or not todo:
                return
            loaded.update(todo)
            known = {t: stmt_index[t] for t in todo if t in stmt_index}
            # Where the center's statements were all read, a triple not among them has none.
            rest = [t for t in todo if t not in stmt_index
                    and ("subject" if t[0] == iri else "object") not in roles_read]
            # Each direction by itself: one end is then the center alone, whatever its neighbors are.
            a, *found = await asyncio.gather(
                self.triple_values(kg, known),
                self.read_edge_properties(kg, [t for t in rest if t[0] == iri]),
                self.read_edge_properties(kg, [t for t in rest if t[0] != iri]))
            eprops.update(a)
            for values, missed in found:
                eprops.update(values)
                unread.update(missed)

        edge_keys: dict[str, set[str]] = {}  # predicate -> its relationships' property names (lower case)
        if flt and flt.needs_props:
            props, owners, _ = await asyncio.gather(
                self.literal_props(kg, all_nbrs, flt.prop_names),
                self.owners(kg, sorted({nodes[n]["label"] for n in all_nbrs})),
                load_edge_props([triple(g, n) for g in groups for n in g["neighbors"]]))
            for (_, p_, _), v in eprops.items():
                keys = edge_keys.setdefault(p_, set())
                for k in v:
                    keys |= {k.lower(), local_name(k).lower(), k.split(":")[-1].lower()}

        edges: list[dict[str, Any]] = []
        relationships: list[dict[str, Any]] = []
        shown_nodes = {iri}
        for g in groups:
            tname = self.type_name(info, g["pred"])
            kept = g["neighbors"]
            if flt:
                kept = [n for n in kept if flt(self.item(
                    tname, g["pred"], nodes[n], props, owners,
                    edge_props=eprops.get(triple(g, n), {}) if reif and props is not None
                    and triple(g, n) not in unread else None,
                    edge_keys=edge_keys.get(g["pred"], set()) if reif and props is not None else None))]
            g["shown"] = kept[:limit]
            g["kept"] = kept
        await load_edge_props([triple(g, n) for g in groups for n in g["shown"]])
        for g in groups:
            tname = self.type_name(info, g["pred"])
            kept, shown = g["kept"], g["shown"]
            nl: set[str] = set()
            for n in shown:
                shown_nodes.add(n)
                nl.add(nodes[n]["label"])
                s, o = (iri, n) if g["direction"] == "out" else (n, iri)
                edges.append({"id": edge_id(kg, s, g["pred"], o), "type": tname, "source": self.node_id(kg, s),
                              "target": self.node_id(kg, o), "properties": eprops.get((s, g["pred"], o), {}),
                              "predicate": g["pred"]})
            rel = {"type": tname, "direction": g["direction"], "neighbor_labels": sorted(nl), "shown": len(shown),
                   "total": g["total"], "predicate": g["pred"]}
            if "ranking" in g:
                rel |= g["ranking"].fields()
            if flt:
                rel["unfiltered_total"] = g["total"]
                rel["total"] = len(kept) if g["read_all"] else max(len(kept), len(shown))
                if not g["read_all"]:
                    rel["approximate"] = True
                if not kept:
                    continue
            relationships.append(rel)

        out_nodes = [center] + [nodes[n] for n in all_nbrs if n in shown_nodes and n != iri]
        colors = await self.colors_for(out_nodes)
        relationships.sort(key=lambda g: (min((colors.get(lbl, {}).get("slot") or 99) for lbl in g["neighbor_labels"])
                                          if g["neighbor_labels"] else 99, g["type"], g["direction"]))
        neighbor_labels = sorted({n["label"] for n in out_nodes[1:]})
        result: dict[str, Any] = {
            "kg": kg,
            "center": {**{k: center[k] for k in ("id", "kg", "label", "labels", "identifier", "name") if k in center},
                       "curie": curie(iri),
                       "properties": {k: _short_values(v) for k, v in sorted(center_props.items())}},
            "nodes": out_nodes,
            "edges": edges,
            "relationships": relationships,
            "label_colors": colors,
            "label_properties": await self.label_properties(kg, neighbor_labels),
            # The classes a `label` filter can match: of all neighbors read, also those that the
            # filter or limit_per_type leaves out (not SAME_AS nodes, which are never filtered).
            "filter_labels": sorted({nodes[n]["label"] for n in all_nbrs if n != iri}),
            "type_properties": self.type_properties(edges),
            "limit_per_type": limit,
            "truncated": any(g["shown"] < g["total"] for g in relationships),
        }
        notes = []
        if flt:
            result["filter"] = flt.text
            result["unfiltered_total"] = sum(c for p, d, c in degrees if p != RDF_TYPE) + only_statements
            result["unfiltered_types"] = sorted({self.type_name(info, g["pred"]) for g in groups})
            # How many relationships the filter was applied to, of all (FILTER_READ).
            result["filter_checked"] = sum(len(g["neighbors"]) if not g["read_all"] else g["total"] for g in groups)
            result["filter_of"] = sum(g["total"] for g in groups)
            if result["filter_checked"] < result["filter_of"]:
                notes.append(f"The filter was applied to {result['filter_checked']:,} of this node's "
                             f"{result['filter_of']:,} relationships (too many to read all): the "
                             "matching counts of its largest relationship types are at least those given.")
        if len(roles) < len(st_counts):
            notes.append(f"This node is in {sum(st_counts.values()):,} reification statements, too many to read "
                         "all: relationships stated only by a statement may be missing.")
        unchecked = sum(triple(g, n) in unread for g in groups for n in g["kept"]) if flt and flt.needs_props else 0
        if unchecked:
            result["unchecked"] = unchecked
            notes.append(f"The properties of {unchecked:,} relationships could not be read (too many statements): "
                         "conditions on them were not checked, and these relationships were kept.")
        if notes:
            result["note"] = " ".join(notes)
        if same_as if same_as is not None else self.settings.same_as:
            await self.add_same_as(kg, iri, result)
        return result

    # ------------------------------------------------------------------ merged view
    # The same identifier in several KGs is one node (`*|iri`): its neighborhood is the union of
    # its neighborhoods in those KGs, whose neighbors are merged the same way. No SAME_AS links.
    # An identifier's IRI forms (normalize_iri) are one identifier; with `equivalents`, so are
    # the identifiers of one clique of the equivalence KG (babel: skos:exactMatch from each
    # member to the clique's preferred identifier).

    async def equivalence_leaders(self, iris: list[str]) -> dict[str, str]:
        """The preferred identifier of each (canonical) IRI's clique in the equivalence KG; IRIs
        in no clique are left out."""
        ekg = self.settings.equivalence_kg
        iris = [i for i in dict.fromkeys(iris) if mergeable(i)]
        out: dict[str, str] = {}
        todo = []
        for i in iris:
            hit = self._leaders.get(i)
            if hit and time.monotonic() - hit[0] < SAME_AS_TTL:
                if hit[1]:
                    out[i] = hit[1]
            else:
                todo.append(i)
        if not ekg or not todo or ekg not in await self.kgs():
            return out
        try:
            rows, _, _ = await self.kgf.bind(ekg, ["?x", bracket(SKOS_EXACT_MATCH), "?l"], "?x",
                                             [bracket(i) for i in todo], max_rows=len(todo) * 2 + 100)
        except KGFError as e:
            log.warning("Equivalence lookup failed: %s", e)
            return out
        found: dict[str, str] = {}
        for r in rows:
            o = r.get("o") or {}
            if o.get("type") == "iri" and "value" in o:
                found.setdefault(todo[r["binding"]], o["value"])
        now = time.monotonic()
        for i in todo:
            self._leaders[i] = (now, found.get(i))
        return out | found

    async def equivalence_members(self, leader: str) -> list[str]:
        """The identifiers of a preferred identifier's clique (the leader first)."""
        ekg = self.settings.equivalence_kg
        if not ekg or ekg not in await self.kgs():
            return [leader]
        try:
            data = await self.kgf.fragment(ekg, p=bracket(SKOS_EXACT_MATCH), o=bracket(leader), limit=MAX_CLIQUE)
        except KGFError as e:
            log.warning("Equivalence lookup of %s failed: %s", leader, e)
            return [leader]
        rows = data.get("rows") or data.get("triples") or []
        return list(dict.fromkeys([leader] + [t["s"]["value"] for t in rows if (t.get("s") or {}).get("type") == "iri"]))

    async def equivalence_links(self, kg: str, iris: list[str]) -> dict[str, set[str]]:
        """The identifiers (canonical) that `kg` itself says name the same thing as each of
        `iris` (as the KG writes them): EQUIVALENCE_PREDICATES in either direction (prokn's
        Rhabdomyolysis_HP:0003201 skos:exactMatch HP:0003201). IRIs it links to nothing are left
        out. A failed lookup counts as no links (and is tried again next time)."""
        iris = [i for i in dict.fromkeys(iris) if mergeable(i)]
        now = time.monotonic()
        out: dict[str, set[str]] = {}
        todo = []
        for i in iris:
            hit = self._links.get((kg, i))
            if hit and now - hit[0] < SAME_AS_TTL:
                if hit[1]:
                    out[i] = hit[1]
            else:
                todo.append(i)
        if not todo or not await self.link_predicates(kg):
            for i in todo:
                self._links[(kg, i)] = (now, set())
            return out
        index = self._link_index.get(kg, {})
        found: dict[str, set[str]] = {}
        for i in todo:
            others = index.get(i, set()) - {normalize_iri(i)}
            if others:
                found[i] = set(others)
        preds = self._link_big.get(kg, [])
        if not preds:
            for i in todo:
                self._links[(kg, i)] = (now, found.get(i, set()))
            return out | found
        values = [bracket(i) for i in todo]
        lookups = [(pattern, end) for p in preds
                   for pattern, end in ((["?x", bracket(p), "?o"], "o"), (["?s", bracket(p), "?x"], "s"))]
        try:
            results = await asyncio.gather(*(self.kgf.bind(kg, pattern, "?x", values, max_rows=len(todo) * 20 + 100)
                                              for pattern, _ in lookups))
        except KGFError as e:
            log.warning("Equivalence links in %s failed: %s", kg, e)
            return out
        for (_, end), (rows, _, _) in zip(lookups, results):
            for r in rows:
                t = r.get(end) or {}
                if t.get("type") == "iri" and mergeable(t.get("value", "")):
                    i = todo[r["binding"]]
                    other = normalize_iri(t["value"])
                    if other != normalize_iri(i):
                        found.setdefault(i, set()).add(other)
        for i in todo:
            self._links[(kg, i)] = (now, found.get(i, set()))
        return out | found

    async def link_predicates(self, kg: str) -> list[str]:
        """The EQUIVALENCE_PREDICATES that `kg` has (none in most KGs); [] if it cannot be told.
        The links of a predicate with at most LINK_PRELOAD of them are read now, once."""
        if kg not in self._link_preds:
            preds = sorted(EQUIVALENCE_PREDICATES)
            try:
                total, *counts = await asyncio.gather(self.kgf.count(kg), *(self.kgf.count(kg, p=bracket(p)) for p in preds))
            except KGFError as e:
                log.warning("Equivalence predicates of %s failed: %s", kg, e)
                return []
            have = [(p, c) for p, c in zip(preds, counts) if c]
            small = [p for p, c in have if c <= LINK_PRELOAD]
            read = await asyncio.gather(*(self.kgf.fragment_all(kg, p=bracket(p), max_rows=LINK_PRELOAD) for p in small),
                                        return_exceptions=True)
            index: dict[str, set[str]] = {}
            big = [p for p, c in have if c > LINK_PRELOAD]
            for p, got in zip(small, read):
                if isinstance(got, BaseException):
                    log.warning("Equivalence links of %s in %s failed: %s", p, kg, got)
                    big.append(p)
                    continue
                for t in got[0]:
                    a, b = t.get("s") or {}, t.get("o") or {}
                    if a.get("type") == "iri" and b.get("type") == "iri" and mergeable(a["value"]) and mergeable(b["value"]):
                        index.setdefault(a["value"], set()).add(normalize_iri(b["value"]))
                        index.setdefault(b["value"], set()).add(normalize_iri(a["value"]))
            self._link_big[kg], self._link_index[kg] = big, index
            if total and sum(counts) >= MAPPING_SHARE * total:
                self._mapping_kgs.add(kg)
            self._link_preds[kg] = [p for p, _ in have]
        return self._link_preds[kg]

    async def link_kgs(self) -> list[str]:
        """The KGs (but the equivalence KG) with EQUIVALENCE_PREDICATES links: found (and their
        small link sets read) once, by the first caller, whom the others wait for."""
        if self._link_kgs is None or (self._link_kgs.done() and self._link_kgs.exception() is not None):
            self._link_kgs = asyncio.ensure_future(self._find_link_kgs())
        return list(await asyncio.shield(self._link_kgs))

    def warm_links(self) -> None:
        """Start link_kgs in the background (if it has not run), to have it at hand later."""
        if self._link_kgs is None:
            warm = asyncio.ensure_future(self.link_kgs())
            warm.add_done_callback(lambda f: f.cancelled() or f.exception())

    async def _find_link_kgs(self) -> list[str]:
        ekg = self.settings.equivalence_kg
        kgs = [k for k in await self.kgs() if k != ekg]
        found = [k for k, preds in zip(kgs, await asyncio.gather(*(self.link_predicates(k) for k in kgs))) if preds]
        if any(k not in self._link_preds for k in kgs):  # some could not be read: again next time
            self._link_kgs = None
        return found

    async def equivalence_reach(self, starts: dict[str, list[str]],
                                equivalents: bool = True) -> dict[str, list[set[str]]]:
        """For each IRI and its forms to look up (as KGs write it): the identifiers (canonical)
        the KGs (link_kgs) link it to by EQUIVALENCE_PREDICATES, hop by hop (identifier-mappings
        links UMLS's C0035410 to wikidata's Q917069, which it links to HP:0003201). IRIs linked
        to nothing are left out. With `equivalents`, up to LINK_HOPS, stopping at a hop that
        reaches a clique of the equivalence KG; else up to SAME_ID_HOPS (and MAX_LINKED
        identifiers), and the identifiers reached are of one clique at most: the IRI's own, or
        the first (sorted) one reached at the fewest hops. An identifier of another clique is
        not taken nor followed, directly (prokn's asthma skos:exactMatch MeSH Bronchial Spasm)
        or through identifiers in no clique (wikidata's asthma, to HP's Asthma phenotype)."""
        kgs = await self.link_kgs()
        seen = {i: {normalize_iri(i)} for i in starts}
        frontier = {i: {(k, x) for k in kgs for x in forms} for i, forms in starts.items() if mergeable(i)}
        out: dict[str, list[set[str]]] = {}
        clique: dict[str, str] = {}  # IRI -> the clique its identifiers are of (by ID)
        if not equivalents:
            own = await self.equivalence_leaders(sorted({normalize_iri(i) for i in frontier}))
            clique = {i: own[normalize_iri(i)] for i in frontier if normalize_iri(i) in own}
        for _ in range(LINK_HOPS if equivalents else SAME_ID_HOPS):
            frontier = {i: f for i, f in frontier.items() if f and len(seen[i]) < MAX_LINKED}
            if not frontier:
                break
            by_kg: dict[str, set[str]] = {}
            for f in frontier.values():
                for k, x in f:
                    by_kg.setdefault(k, set()).add(x)
            got = dict(zip(by_kg, await asyncio.gather(*(self.equivalence_links(k, sorted(v)) for k, v in by_kg.items()))))
            lead: dict[str, str] = {}
            if not equivalents:  # the veto
                lead = await self.equivalence_leaders(sorted({o for links in got.values() for v in links.values() for o in v}))
            hop: dict[str, set[str]] = {}
            for i, f in frontier.items():
                new = {o for k, x in f for o in got[k].get(x, ())} - seen[i]
                if not equivalents:
                    if i not in clique and any(o in lead for o in new):
                        clique[i] = min(lead[o] for o in new if o in lead)
                    seen[i] |= {o for o in new if o in lead and lead[o] != clique.get(i)}  # not again
                    new = {o for o in new if o not in lead or lead[o] == clique.get(i)}
                if new:
                    hop[i] = new
                    seen[i] |= new
                    out.setdefault(i, []).append(new)
            if equivalents:
                lead = await self.equivalence_leaders(sorted({o for v in hop.values() for o in v}))
            frontier = {i: {(k, v) for o in new for v in iri_variants(o) for k in kgs}
                        for i, new in hop.items() if not (equivalents and any(o in lead for o in new))}
        return out

    async def merge_keys(self, iris: list[str], equivalents: bool) -> dict[str, str]:
        """Each IRI's merge key: its canonical form, or with `equivalents` its clique's leader;
        the KGs' own EQUIVALENCE_PREDICATES links (equivalence_reach, in any of its IRI forms)
        join others to it, so that it has the same key whichever graph
        it is found in. With `equivalents` only an IRI in no clique is joined:
        it takes the first (sorted) leader of the identifiers it reaches at the fewest hops,
        else the first of their and its canonical forms. Else every IRI is joined to those it
        reaches (of one clique at most), under the first of them that leads a clique, else the
        first in a clique, else the first of them."""
        canon = {i: normalize_iri(i) for i in iris if mergeable(i)}
        leaders = await self.equivalence_leaders(list(canon.values())) if equivalents else {}
        keys = {i: leaders.get(c, c) for i, c in canon.items()}
        loose = [i for i, c in canon.items() if c not in leaders]
        if not loose:
            return keys
        try:
            reach = await asyncio.wait_for(
                self.equivalence_reach({i: iri_variants(canon[i]) for i in loose}, equivalents), LINK_BUDGET)
        except asyncio.TimeoutError:
            log.warning("Equivalence links of %d identifiers took too long", len(loose))
            return keys
        if not reach:
            return keys
        theirs = await self.equivalence_leaders(sorted({o for hops in reach.values() for h in hops for o in h}
                                                       | {canon[i] for i in reach}))
        for i, hops in reach.items():
            if equivalents:
                led = next((sorted({theirs[o] for o in h if o in theirs}) for h in hops if any(o in theirs for o in h)), [])
                keys[i] = led[0] if led else min(set().union(*hops) | {canon[i]})
            else:
                group = set().union(*hops) | {canon[i]}
                keys[i] = min({m for m in group if theirs.get(m) == m} or {m for m in group if m in theirs} or group)
        return keys

    async def copies_of(self, key: str, equivalents: bool = False) -> list[tuple[str, str]]:
        """(kg, iri) of every KG node a merge key stands for: its IRI forms (and, with
        `equivalents`, its clique's identifiers) in the KGs that have them. With `equivalents`
        any identifier of the clique will do (a node picked while merging by ID only, such as
        ivacaftor's MeSH id, whose clique babel leads with its ChEBI id). Also the identifiers
        the KGs link to these by EQUIVALENCE_PREDICATES whose merge key is the same (prokn's
        Rhabdomyolysis_HP:0003201, for HP:0003201)."""
        if equivalents:
            key = (await self.merge_keys([key], True)).get(key, key)
        members = await self.equivalence_members(key) if equivalents else [key]
        iris = list(dict.fromkeys(v for m in members for v in iri_variants(m)))
        kgs = await self.kgs()
        have = await self.kgs_having(iris, kgs)
        copies = [(k, i) for i in iris for k in kgs if k in have.get(i, [])]
        try:
            reach = await asyncio.wait_for(self.equivalence_reach({key: iris}, equivalents), LINK_BUDGET)
        except asyncio.TimeoutError:
            log.warning("Equivalence links of %s took too long", key)
            return copies
        known = {normalize_iri(i) for i in iris}
        linked = sorted({o for hops in reach.values() for h in hops for o in h} - known)
        if not linked:
            return copies
        more = list(dict.fromkeys(v for o in linked for v in iri_variants(o)))
        have = await self.kgs_having(more, kgs)
        keys = await self.merge_keys(more, equivalents)
        return copies + [(k, i) for i in more if keys.get(i) == key for k in kgs if k in have.get(i, [])]

    async def merged_neighborhood(self, iri: str, limit: int, filter_text: str | None,
                                  first: str | None = None, equivalents: bool = False,
                                  rank_by: dict[str, str] | None = None) -> dict[str, Any]:
        """The neighborhood of `iri` in every KG that has it, as one graph (`first`, the KG it
        was found in, leads: its class and name win ties). A blank node is only in `first`."""
        if not mergeable(iri):
            if not first:
                raise ExplorerError(f"{iri} is a blank node: give its KG")
            part = await self.neighborhood(first, iri, limit, filter_text, same_as=False, rank_by=rank_by)
            return await self.merge_graphs([(first, part)], equivalents=equivalents)
        key = (await self.merge_keys([iri], equivalents))[iri]
        copies = await self.copies_of(key, equivalents)
        if first and (first, iri) not in copies and await self.exists(first, iri):
            copies.append((first, iri))
        if not copies:
            raise ExplorerError(f"No knowledge graph has {iri}")
        # Another identifier in a KG that only maps identifiers has no neighbors but its links
        # (identifier-mappings' wikidata, OpenAlex, ... ids), which merge into this node anyway.
        await self.link_kgs()
        copies = [c for c in copies if c[0] not in self._mapping_kgs or c == (first, iri) or normalize_iri(c[1]) == key]
        kgs = await self.kgs()
        # The node as found first, then the key's own copies, then the others, the KGs taking
        # turns (so that the many identifiers identifier-mappings links leave room for prokn's).
        copies.sort(key=lambda c: ((c[0], c[1]) != (first, iri), normalize_iri(c[1]) != key))
        turn: dict[str, int] = {}
        ranked = [(turn.setdefault(k, 0), turn.__setitem__(k, turn[k] + 1))[0] for k, _ in copies]
        order = sorted(range(len(copies)), key=lambda n: ((copies[n][0], copies[n][1]) != (first, iri),
                                                          normalize_iri(copies[n][1]) != key, ranked[n],
                                                          kgs.index(copies[n][0])))
        copies = [copies[n] for n in order]
        note = ""
        if len(copies) > MAX_MERGED_PARTS:
            note = (f"{key} is in {len(copies)} places (identifiers and KGs); the neighbors of the first "
                    f"{MAX_MERGED_PARTS} are shown.")
            copies = copies[:MAX_MERGED_PARTS]
        parts = await asyncio.gather(*(self.neighborhood(k, i, limit, filter_text, same_as=False, rank_by=rank_by) for k, i in copies),
                                     return_exceptions=True)
        ok = [(k, p) for (k, _), p in zip(copies, parts) if not isinstance(p, BaseException)]
        failed = [(k, i, p) for (k, i), p in zip(copies, parts) if isinstance(p, BaseException)]
        if not ok:
            raise failed[0][2]
        result = await self.merge_graphs(ok, equivalents=equivalents, center_key=key)
        notes = [n for n in (result.get("note"), note) if n]
        if failed:
            notes.append("Not read (an error): " + ", ".join(f"{curie(i) or i} in {k} ({e})" for k, i, e in failed))
        if notes:
            result["note"] = " ".join(notes)
        return result

    @staticmethod
    def _merge_props(into: dict[str, Any], more: dict[str, Any]) -> None:
        for k, v in more.items():
            if k not in into:
                into[k] = v
                continue
            old = into[k] if isinstance(into[k], list) else [into[k]]
            new = [x for x in (v if isinstance(v, list) else [v]) if x not in old]
            if new:
                into[k] = old + new

    def _merge_nodes(self, key: str, copies: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
        """One node (merge key `key`) from its copies in several KGs ((kg, node), the leading one first)."""
        own = [c for c in copies if normalize_iri(c[1]["identifier"]) == key]
        kg0, n0 = (own or copies)[0]
        node = {k: v for k, v in n0.items() if k not in ("kg", "id")}
        node["id"] = merged_id(key)
        node["identifier"] = key
        node["home"] = [copies[0][0], copies[0][1]["identifier"]]  # a KG node it stands for
        node["kgs"] = list(dict.fromkeys(k for k, _ in copies))
        others = list(dict.fromkeys(n["identifier"] for _, n in copies if normalize_iri(n["identifier"]) != key))
        if others:
            node["equivalents"] = others
            # The others by identifier (one per IRI form), as CURIEs where there is a prefix.
            node["equivalent_curies"] = [curie(x) or x for x in dict.fromkeys(normalize_iri(o) for o in others) if x != key]
        labels = [n["label"] for _, n in own + copies]
        node["label"] = next((lbl for lbl in labels if lbl not in GENERIC_LABELS), labels[0])
        node["labels"] = list(dict.fromkeys(lbl for _, n in copies for lbl in (n.get("labels") or [n["label"]])))
        named = self.best_named(own + copies, key) or n0
        node["name"] = named.get("name")
        node.pop("name_source", None)
        if named.get("name_source"):
            node["name_source"] = named["name_source"]
        if symbol := next((n["symbol"] for _, n in own + copies if n.get("symbol")), None):
            node["symbol"] = symbol
        if any(n.get("terminal") for _, n in copies):
            node["terminal"] = True
        return node

    def best_named(self, copies: list[tuple[str, dict[str, Any]]], key: str) -> dict[str, Any] | None:
        """Of copies of one node ((kg, node or suggestion), best first) the one whose name to
        show: one a KG prefers (skos:prefLabel), else one that is not just its identifier
        ("HP:0003201 CUI", prokn's), else the one most of them give, else the first. None if
        none is named but by its identifier."""
        fallback = {curie(n["identifier"]) for _, n in copies} | {local_name(n["identifier"]) for _, n in copies} \
            | {n["identifier"] for _, n in copies}
        named = [(k, n) for k, n in copies if n.get("name") and n["name"] not in fallback and n.get("name_source") != "IRI"]
        votes: dict[str, int] = {}
        for _, n in named:
            votes[n["name"].casefold()] = votes.get(n["name"].casefold(), 0) + 1
        best = min(range(len(named)), default=None, key=lambda j: (
            (named[j][0], named[j][1]["identifier"]) not in self._pref_named,
            names_its_id(named[j][1]["name"], [key, named[j][1]["identifier"]]), -votes[named[j][1]["name"].casefold()], j))
        return named[best][1] if best is not None else None

    async def prefer_pref_labels(self, kg: str, suggestions: list[dict[str, Any]]) -> None:
        """Name suggestions of `kg` by their skos:prefLabel there, where they have one."""
        info = await self.info(kg)
        iris = [s["identifier"] for s in suggestions if not s["identifier"].startswith("_:")]
        if SKOS_PREF_LABEL not in info.predicates or not iris:
            return
        try:
            pref = await self.kgf.label_values(kg, iris, [SKOS_PREF_LABEL])
        except KGFError as e:
            log.warning("Preferred labels of %d suggestions in %s not read: %s", len(iris), kg, e)
            return
        for s in suggestions:
            name = str((pref.get(s["identifier"]) or ("", ""))[0]).strip()
            if not name:
                continue
            self._pref_named.add((kg, s["identifier"]))
            if name != s["name"]:
                if s.get("matched_property") == "name" and s.get("matched_value") != name:
                    s["matched_property"] = self.type_name(info, RDFS_LABEL)  # matched in another label
                s["name"] = name
                s.pop("name_source", None)

    async def _name_by_equivalence_kg(self, nodes: list[dict[str, Any]]) -> None:
        """Merged nodes named by their identifier only (none of the copies read has a name, or
        only one like prokn's "HP:0003201 CUI"): the equivalence KG's name, if it has one."""
        ekg = self.settings.equivalence_kg
        weak = [n for n in nodes if n.get("name_source") == "IRI"
                or names_its_id(str(n.get("name") or ""), [n["identifier"]] + list(n.get("equivalents") or []))]
        if not weak or not ekg or ekg not in await self.kgs():
            return
        try:
            names = await asyncio.wait_for(self.kgf.labels(ekg, [n["identifier"] for n in weak]), SAME_AS_BUDGET)
        except (KGFError, asyncio.TimeoutError) as e:
            log.warning("Names of %d merged nodes in %s not read: %s", len(weak), ekg, e or "too slow")
            return
        for n in weak:
            name = str(names.get(n["identifier"]) or "").strip()
            if name and not names_its_id(name, [n["identifier"]]):
                n["name"], n["name_source"] = name, ekg

    async def merge_graphs(self, parts: list[tuple[str, dict[str, Any]]], equivalents: bool = False,
                           center_key: str | None = None) -> dict[str, Any]:
        """Merge graphs (neighborhoods, node lists, paths: (kg, result)) by merge key
        (merge_keys): a node in several KGs, or under several identifiers, becomes one
        (`*|key`, with `kgs` and its other identifiers as `equivalents`), relationships are
        kept once (with the KGs that state them), and SAME_AS links and links between
        identifiers of one node (skos:exactMatch) are dropped. With a neighborhood's parts,
        `center_key` is the center's key (else the first part's center)."""
        iris = [str(n["identifier"]) for _, res in parts for n in res.get("nodes", []) if n.get("identifier") is not None]
        keys = await self.merge_keys(iris, equivalents)
        copies: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        key_of: dict[str, str] = {}
        id_map: dict[str, str] = {}
        for kg, res in parts:
            for n in res.get("nodes", []):
                iri = n.get("identifier")
                nkg = n.get("kg") or kg
                key = keys.get(str(iri)) if iri is not None else None
                mid = merged_id(key) if key else n["id"]
                id_map[n["id"]] = mid
                if key:
                    key_of[mid] = key
                copies.setdefault(mid, []).append((nkg, n))
        # A blank node stays its KG's (its id says which), but like the others names its KG in `kgs`.
        nodes = {mid: self._merge_nodes(key_of[mid], c) if mid in key_of
                 else {**{k: v for k, v in c[0][1].items() if k != "kg"}, "kgs": [c[0][0]]} for mid, c in copies.items()}
        await self._name_by_equivalence_kg([n for mid, n in nodes.items() if mid in key_of])

        cid = None
        if parts[0][1].get("center"):
            cid = merged_id(center_key) if center_key else id_map[parts[0][1]["center"]["id"]]
            if cid not in nodes:
                cid = id_map[parts[0][1]["center"]["id"]]
        edges: dict[tuple[str, str, str], dict[str, Any]] = {}
        folded: dict[tuple[str, str], int] = {}  # center relationships within the center (pred, direction)
        # The center's neighbors per (pred, direction) and part, in order: each KG gets its turn
        # when the merged relationship is cut to the limit.
        order: dict[tuple[str, str], list[list[str]]] = {}
        for pi, (kg, res) in enumerate(parts):
            pc = (res.get("center") or {}).get("id")
            for e in res.get("edges", []):
                if e.get("same_as"):
                    continue
                src, tgt = id_map.get(e["source"], e["source"]), id_map.get(e["target"], e["target"])
                pred = e.get("predicate") or e["type"]
                if src == tgt and (e["source"] != e["target"] or pred in EQUIVALENCE_PREDICATES):  # one node's identifiers
                    # A link of the part's center to itself counts as out and as in.
                    for d, end in (("out", e["source"]), ("in", e["target"])):
                        if pc is not None and end == pc:
                            folded[(pred, d)] = folded.get((pred, d), 0) + 1
                    continue
                if cid is not None and cid in (src, tgt) and src != tgt:
                    lists = order.setdefault((pred, "out" if src == cid else "in"), [[] for _ in parts])
                    lists[pi].append(tgt if src == cid else src)
                key = (src, pred, tgt)
                ekg = self.locate(e["source"])[0] if "|" in e["source"] else kg
                if key in edges:
                    m = edges[key]
                    if ekg not in m["kgs"]:
                        m["kgs"].append(ekg)
                    self._merge_props(m["properties"], e.get("properties") or {})
                    continue
                m = {**e, "source": src, "target": tgt, "kgs": [ekg], "properties": dict(e.get("properties") or {})}
                m["id"] = f"{MERGED}|e{hashlib.sha1(' '.join(key).encode()).hexdigest()[:16]}"
                edges[key] = m
        limit = parts[0][1].get("limit_per_type")
        if cid is not None and limit:
            # At most `limit` neighbors per relationship, as in one KG: taken from the KGs in turn.
            drop: set[tuple[str, str, str]] = set()
            for (pred, d), lists in order.items():
                keep: list[str] = []
                for row in zip_longest(*lists):
                    for n in row:
                        if n is not None and n not in keep:
                            keep.append(n)
                for n in keep[limit:]:
                    drop.add((cid, pred, n) if d == "out" else (n, pred, cid))
            for k in drop:
                edges.pop(k, None)
            linked = {cid} | {e["source"] for e in edges.values()} | {e["target"] for e in edges.values()}
            nodes = {mid: n for mid, n in nodes.items() if mid in linked}
        out_edges = list(edges.values())

        result: dict[str, Any] = {"kg": MERGED, "kgs": list(dict.fromkeys(k for k, _ in parts)), "merged": True}
        if equivalents:
            result["equivalents"] = True
        first = parts[0][1]
        if cid is not None:
            center = dict(nodes[cid])
            props: dict[str, Any] = {}
            for _, res in parts:
                self._merge_props(props, (res.get("center") or {}).get("properties") or {})
            center["curie"] = curie(center["identifier"])
            center["properties"] = dict(sorted(props.items()))
            result["center"] = center
            out_nodes = [nodes[cid]] + [n for mid, n in nodes.items() if mid != cid]
            # Per predicate and direction: the neighbors shown (merged) and the totals of all KGs.
            groups: dict[tuple[str, str], dict[str, Any]] = {}
            for kg, res in parts:
                for g in res.get("relationships", []):
                    if g.get("same_as"):
                        continue
                    key = (g.get("predicate") or g["type"], g["direction"])
                    if key not in groups:
                        groups[key] = {k: v for k, v in g.items() if k not in ("neighbor_labels", "shown")}
                        groups[key]["kgs"] = [kg]
                        continue
                    m = groups[key]
                    if kg not in m["kgs"]:
                        m["kgs"].append(kg)
                    m["approximate"] = True  # a triple in two KGs counts twice
                    for k in ("total", "unfiltered_total"):
                        if k in g:
                            m[k] = m.get(k, 0) + g[k]
                    if g.get("rank_options"):
                        m["rank_options"] = list(dict.fromkeys([*m.get("rank_options", []), *g["rank_options"]]))
                    by = g.get("ranked_by")
                    if by and not m.get("ranked_by"):
                        m |= {"ranked_by": by, "rank_order": g["rank_order"]}
                    elif by and by not in m["ranked_by"].split(" / "):  # each KG by a number of its own
                        m["ranked_by"] += f" / {by}"
                        m.pop("rank_order", None)
            shown: dict[tuple[str, str], set[str]] = {}
            for e in out_edges:
                pred = e.get("predicate") or e["type"]
                if e["source"] == cid:
                    shown.setdefault((pred, "out"), set()).add(e["target"])
                if e["target"] == cid:
                    shown.setdefault((pred, "in"), set()).add(e["source"])
            rels = []
            for key, g in groups.items():
                nbrs = shown.get(key, set())
                g["shown"] = len(nbrs)
                g["total"] = max(g.get("total", 0) - folded.get(key, 0), len(nbrs))
                if not g["total"]:
                    continue  # only links between the center's own identifiers
                g["neighbor_labels"] = sorted({nodes[n]["label"] for n in nbrs if n in nodes})
                rels.append(g)
            colors = await self.colors_for(out_nodes)
            rels.sort(key=lambda g: (min((colors.get(lbl, {}).get("slot") or 99) for lbl in g["neighbor_labels"])
                                     if g["neighbor_labels"] else 99, g["type"], g["direction"]))
            result["relationships"] = rels
            result["limit_per_type"] = first.get("limit_per_type")
            result["truncated"] = any(g["shown"] < g["total"] for g in rels)
        else:
            out_nodes = list(nodes.values())
            colors = await self.colors_for(out_nodes)
        result["nodes"] = out_nodes
        result["edges"] = out_edges
        result["label_colors"] = colors
        label_props: dict[str, dict[str, str]] = {}
        for _, res in parts:
            for lbl, props in (res.get("label_properties") or {}).items():
                label_props.setdefault(lbl, {}).update(props)
        result["label_properties"] = label_props
        if "filter_labels" in first:  # a filter is applied in each KG, to the node's class there
            result["filter_labels"] = sorted({lbl for _, res in parts for lbl in res.get("filter_labels", [])})
        result["type_properties"] = self.type_properties(out_edges)
        if "filter" in first:
            result["filter"] = first["filter"]
            result["unfiltered_total"] = sum(res.get("unfiltered_total", 0) for _, res in parts)
            result["unfiltered_types"] = sorted({t for _, res in parts for t in res.get("unfiltered_types", [])})
            if any(res.get("unchecked") for _, res in parts):
                result["unchecked"] = sum(res.get("unchecked", 0) for _, res in parts)
            result["filter_checked"] = sum(res.get("filter_checked", 0) for _, res in parts)
            result["filter_of"] = sum(res.get("filter_of", 0) for _, res in parts)
        notes = list(dict.fromkeys(f"{kg}: {res['note']}" for kg, res in parts if res.get("note")))
        if notes:
            result["note"] = " ".join(notes)
        result["id_map"] = {old: new for old, new in id_map.items() if old != new}
        return result

    async def concrete(self, node_id: str, equivalents: bool = False) -> tuple[str, str]:
        """(kg, iri) for a node id; a merged one (`*|key`) is taken in the first KG that has it."""
        kg, iri = self.locate(node_id)
        if kg != MERGED:
            return kg, iri
        copies = await self.copies_of(iri, equivalents)
        if not copies:
            raise ExplorerError(f"No knowledge graph has {iri}")
        return copies[0]

    def item(self, tname: str, pred: str, node: dict[str, Any], props: dict[str, dict[str, list[Any]]] | None,
             owners: dict[str, set[str]], edge_props: dict[str, Any] | None = None,
             edge_keys: set[str] | None = None) -> Item:
        iri = node["identifier"]
        own = owners.get(node["label"])
        eprops = None
        if edge_props is not None:
            eprops = {}
            for k, v in edge_props.items():
                for alias in {k.lower(), local_name(k).lower(), k.split(":")[-1].lower()}:
                    eprops.setdefault(alias, []).extend(v if isinstance(v, list) else [v])
        return Item(
            edge_props=eprops,
            edge_owns=(lambda name: None) if edge_keys is None else (lambda name: name in edge_keys),
            type_names=(tname, local_name(pred), pred) if pred else (tname,),
            labels=tuple(node.get("labels") or [node["label"]]),
            name=node.get("name"),
            identifiers=tuple(x for x in (iri, curie(iri)) if x),
            props=None if props is None else props.get(iri, {}),  # None: not read
            owns=(lambda name: None) if own is None else (lambda name: name in own),
        )

    async def same_as_forms(self, iri: str, among: list[str]) -> dict[str, str]:
        """The KGs (of `among`) that have the identifier `iri`, in any of its IRI forms (NCBIGene:348
        is www.ncbi.nlm.nih.gov/gene/348 in digcfdekg, identifiers.org/ncbigene/348 in rdkg), each
        with the form it uses (`iri` itself where it has that)."""
        forms = list(dict.fromkeys([iri] + (iri_variants(iri) if mergeable(iri) else [])))
        found = await self.kgs_having(forms, among)
        per_kg: dict[str, str] = {}
        for f in forms:
            for k in found.get(f, []):
                per_kg.setdefault(k, f)
        return {k: per_kg[k] for k in among if k in per_kg}

    async def add_same_as(self, kg: str, iri: str, result: dict[str, Any]) -> None:
        """Add the center's same-as nodes (the same identifier, in any of its IRI forms, in other
        KGs) to a neighborhood."""
        others = [k for k in await self.kgs() if k != kg]
        try:
            found = await self.same_as_forms(iri, others)
        except (KGFError, ExplorerError) as e:
            log.warning("Same-as lookup of %s failed: %s", iri, e)
            return
        if not found:
            return
        parts = await asyncio.gather(*(self.nodes(k, [f]) for k, f in found.items()), return_exceptions=True)
        center_id = result["center"]["id"]
        same = [p[f] for p, f in zip(parts, found.values()) if not isinstance(p, BaseException)]
        center = next((n for n in result["nodes"] if n["id"] == center_id), None)
        name_from_copies([c for c in (center, *same) if c is not None])
        if center is not None:
            result["center"]["name"] = center["name"]
        for n in same:
            result["nodes"].append(n)
            result["edges"].append(same_as_edge(center_id, n["id"]))
        labels = sorted({n["label"] for n in same})
        group = {"type": SAME_AS, "direction": "out", "neighbor_labels": labels, "total": len(same), "shown": len(same),
                 "same_as": True, "neighbor_kgs": sorted({(n["kg"], n["label"]) for n in same})}
        if "filter" in result:
            group["unfiltered_total"] = len(same)
        result["relationships"].insert(0, group)
        colors = await self.colors_for(result["nodes"])
        for lbl in labels:
            result["label_colors"].setdefault(lbl, colors.get(lbl, self.colors({lbl: 0})[lbl]))
        for k in {n["kg"] for n in same}:
            try:
                result["label_properties"].update(await self.label_properties(k, sorted({n["label"] for n in same if n["kg"] == k})))
            except (KGFError, ExplorerError):
                pass

    # ------------------------------------------------------------------ properties

    async def node_properties(self, node_ids: list[str], full: bool = False) -> list[dict[str, Any]]:
        """`full`: values whole, up to PROP_VALUES_FULL per property, and no definitions (the
        tooltip's "show all"); else shortened, PROP_VALUES per property."""
        merged = [i for i in dict.fromkeys(node_ids) if self.locate(i)[0] == MERGED]
        if merged:
            return await self._merged_properties(node_ids, merged, full)
        by_kg: dict[str, list[str]] = {}
        for nid in dict.fromkeys(node_ids):
            kg, iri = self.locate(nid)
            by_kg.setdefault(kg, []).append(iri)
        found: dict[str, dict[str, Any]] = {}

        async def one(kg: str, iri: str) -> None:
            # Per predicate: its count, then a few values. Reading the node's triples in one go
            # would let thousands of links crowd out its literal properties.
            info = await self.info(kg)
            d = await self.kgf.distinct(kg, "p", s=bracket(iri), limit=1000)
            counts = {r["p"]["value"]: int(r.get("count") or 0) for r in d.get("rows", []) if is_node(r.get("p"))}
            if not counts and not await self.exists(kg, iri):
                return
            pages = await asyncio.gather(*(self.kgf.fragment(kg, s=bracket(iri), p=bracket(p), limit=PROP_VALUES_FULL if full else PROP_VALUES)
                                           for p in counts))
            props: dict[str, list[Any]] = {}
            types: list[str] = []
            links: dict[str, int] = {}
            truncated = False
            for (p, count), page in zip(counts.items(), pages):
                objs = [r["o"] for r in page.get("rows", []) if r.get("o")]
                if p == RDF_TYPE:
                    types += [term_key(o) for o in objs if is_node(o)]
                    continue
                lits = [literal_value(o) for o in objs if not is_node(o)]
                name = self.type_name(info, p)
                if lits:
                    props[name] = lits
                    truncated = truncated or count > len(objs)
                n_links = (count - len(lits)) if count <= len(objs) else (count if not lits else len(objs) - len(lits))
                if n_links > 0 and p not in REIFICATION:
                    links[name] = n_links
            out_props = {k: (v[0] if len(v) == 1 else v) if full else _short_values(v) for k, v in sorted(props.items())}
            cls = min(types, key=lambda t: (info.classes.get(t, 10**12), self.class_label(info, t))) if types else None
            found[self.node_id(kg, iri)] = {
                "id": self.node_id(kg, iri), "kg": kg, "identifier": iri, "curie": curie(iri),
                "labels": [self.class_label(info, t) for t in types] or [UNTYPED],
                "properties": out_props,
                "outgoing": links, **({"truncated": True} if truncated else {}),
                **({"class": {"iri": cls, "label": self.class_label(info, cls)}} if cls else {}),
            }

        await asyncio.gather(*(one(kg, i) for kg, iris in by_kg.items() for i in iris))
        if full:
            return [found[i] for i in dict.fromkeys(node_ids) if i in found]

        # Definitions of the nodes and of their classes: one lookup per KG.
        async def define(kg: str) -> None:
            nodes = [n for n in found.values() if n["kg"] == kg]
            iris = [n["identifier"] for n in nodes] + [n["class"]["iri"] for n in nodes if n.get("class")]
            try:
                defs = await self.definitions(kg, iris)
            except (KGFError, ExplorerError) as e:
                log.warning("Definitions in %s not read: %s", kg, e)
                return
            for n in nodes:
                d = defs.get(n["identifier"], {})
                if d.get("definition"):
                    n["definition"] = {"text": d["definition"], **d["source"]}
                if n.get("class"):
                    n["class"].update(defs.get(n["class"]["iri"], {}))

        await asyncio.gather(*(define(kg) for kg in by_kg))
        return [found[i] for i in dict.fromkeys(node_ids) if i in found]

    # ------------------------------------------------------------------ definitions

    async def _first_found(self, kg: str, iris: list[str], read) -> dict[str, tuple[str, Any]]:
        """iri -> (KG, value) from `read(kg, iris)`: the IRIs' own KG first, then the definition
        KGs (KGF_DEFINITION_KGS) for the IRIs still without one."""
        datasets = await self.kgf.datasets()
        order = [kg] + [k for k in self.settings.definition_kgs if k != kg and k in datasets]
        todo = [i for i in dict.fromkeys(iris) if i and not i.startswith("_:")]
        out: dict[str, tuple[str, Any]] = {}
        for k in order:
            if not todo:
                break
            try:
                got = await read(k, todo)
            except (KGFError, ExplorerError) as e:
                log.warning("Definitions in %s not read: %s", k, e)
                continue
            out.update({i: (k, v) for i, v in got.items() if v})
            todo = [i for i in todo if i not in out]
        return out

    async def definitions(self, kg: str, iris: list[str]) -> dict[str, dict[str, Any]]:
        """Definitions (IAO_0000115, skos:definition, descriptions, rdfs:comment) and names of IRIs
        (nodes, classes, predicates): from `kg`, else from the definition KGs. iri -> {name?,
        definition?, source?: {kg, predicate}}; IRIs with neither are left out."""

        async def defs(k: str, todo: list[str]) -> dict[str, tuple[str, str]]:
            info = await self.info(k)
            preds = [p for p in DEFINITION_PREDICATES if p in info.predicates]
            return await self.kgf.label_values(k, todo, preds) if preds else {}

        async def names(k: str, todo: list[str]) -> dict[str, str]:
            return await self.kgf.labels(k, todo)

        found, named = await asyncio.gather(self._first_found(kg, iris, defs), self._first_found(kg, iris, names))
        # Predicates named by an ontology identifier that these KGs do not name (SIO_010078 in prokn).
        # Only predicates (of a KG read already), so that a node's tooltip does not wait for them.
        is_pred = lambda i: PRED_ID.fullmatch(local_name(i)) and any(i in info.predicates for info in self._info.values())
        if any(i not in named and is_pred(i) for i in iris):
            preds = await self.predicate_names()
            named.update({i: ("", preds[i]) for i in iris if i not in named and i in preds})
        out: dict[str, dict[str, Any]] = {}
        for iri in dict.fromkeys(iris):
            entry: dict[str, Any] = {}
            if iri in named:
                entry["name"] = str(named[iri][1])
            if iri in found:
                k, (text, pred) = found[iri]
                text = str(text)
                entry["definition"] = text if len(text) <= DEFINITION_CHARS else text[:DEFINITION_CHARS - 1] + "…"
                entry["source"] = {"kg": k, "predicate": self.type_name(await self.info(k), pred) if pred else None}
            if entry:
                out[iri] = entry
        return out

    async def _merged_properties(self, node_ids: list[str], merged: list[str], full: bool = False) -> list[dict[str, Any]]:
        """node_properties for ids among which some are merged (`*|key`): a merged node's
        properties, links and classes from every KG node it stands for (its IRI forms; with
        equivalents, the identifiers the graph merged into it are given as `kg|iri` ids too
        by the explorer); its definition and class from the first that has them."""
        keys = [self.locate(i)[1] for i in merged]
        where = dict(zip(keys, await asyncio.gather(*(self.copies_of(k) for k in keys))))
        expanded = [self.node_id(k, i) for key in keys for k, i in where[key]]
        plain = [i for i in node_ids if self.locate(i)[0] != MERGED]
        found = {n["id"]: n for n in await self.node_properties(plain + expanded, full)} if plain or expanded else {}
        out = []
        for nid in dict.fromkeys(node_ids):
            kg, key = self.locate(nid)
            if kg != MERGED:
                if nid in found:
                    out.append(found[nid])
                continue
            parts = [found[self.node_id(k, i)] for k, i in where[key] if self.node_id(k, i) in found]
            if not parts:
                continue
            node = {"id": nid, "kgs": list(dict.fromkeys(p["kg"] for p in parts)), "identifier": key, "curie": curie(key),
                    "labels": list(dict.fromkeys(lbl for p in parts for lbl in p["labels"])),
                    "properties": {}, "outgoing": {}}
            for p in parts:
                self._merge_props(node["properties"], p["properties"])
                for t, c in p["outgoing"].items():
                    node["outgoing"][t] = node["outgoing"].get(t, 0) + c
                if p.get("truncated"):
                    node["truncated"] = True
                if p.get("definition") and "definition" not in node:
                    node["definition"] = p["definition"]
            classes = [p["class"] for p in parts if p.get("class")]
            cls = next((c for c in classes if c["label"] not in GENERIC_LABELS), classes[0] if classes else None)
            if cls:
                node["class"] = cls
            node["properties"] = dict(sorted(node["properties"].items()))
            out.append(node)
        return out

    # ------------------------------------------------------------------ node lists

    async def resolve_refs(self, node_ids: list[str] | None, refs: list[dict[str, Any]] | None,
                           kg: str | None) -> tuple[list[tuple[str, str]], list[Any], list[Any]]:
        """(kg, iri) for node ids and {kg?, label?, identifier | iri | name} entries; also the
        entries that matched nothing and those that matched several nodes (by name)."""
        out: list[tuple[str, str]] = []
        missing: list[Any] = []
        ambiguous: list[Any] = []
        for nid in node_ids or []:
            out.append(await self.concrete(nid))

        async def one(ref: dict[str, Any]) -> list[tuple[str, str]] | None:
            rkg, label = self.split_label(ref.get("kg") or kg, ref.get("label"))
            if not rkg:
                raise ExplorerError(f"Entry {ref} needs a kg (or a label written kg|label)")
            await self.check_kg(rkg)
            ident = ref.get("identifier") or ref.get("iri") or ref.get("id") or ref.get("curie")
            if ident:
                try:
                    return [(rkg, await self.resolve(rkg, str(ident)))]
                except ExplorerError:
                    return None
            name = ref.get("name") or ref.get("symbol")
            if not name:
                raise ExplorerError(f"Entry {ref} needs an identifier or a name")
            res = await self.autocomplete(rkg, label, str(name), 10)
            exact = [s for s in res["suggestions"] if s.get("match") == "exact"]
            if not exact:
                return None
            if len(exact) > 1:
                ambiguous.append(ref)
            return [(rkg, s["identifier"]) for s in exact]

        parts = await asyncio.gather(*(one(r) for r in refs or []))
        for ref, part in zip(refs or [], parts):
            if part is None:
                missing.append(ref)
            else:
                out += part
        return list(dict.fromkeys(out)), missing, ambiguous

    async def node_list(self, node_ids: list[str] | None, refs: list[dict[str, Any]] | None, kg: str | None,
                        filter_text: str | None, include_same_as: bool = False) -> dict[str, Any]:
        pairs, missing, ambiguous = await self.resolve_refs(node_ids, refs, kg)
        if not pairs:
            raise ExplorerError("No listed node was found" + (f" (unmatched: {missing[:5]})" if missing else ""))
        if len(pairs) > NODE_LIST_MAX:
            raise ExplorerError(f"At most {NODE_LIST_MAX} nodes")
        by_kg: dict[str, list[str]] = {}
        for k, i in pairs:
            by_kg.setdefault(k, []).append(i)
        if include_same_as:
            extra: dict[str, list[str]] = {}
            all_kgs = await self.kgs()
            iris = list(dict.fromkeys(i for _, i in pairs))[:50]
            for found in await asyncio.gather(*(self.same_as_forms(i, all_kgs) for i in iris)):
                for k, form in found.items():
                    if form not in by_kg.get(k, []) and form not in extra.get(k, []):
                        extra.setdefault(k, []).append(form)
            for k, iris2 in extra.items():
                by_kg.setdefault(k, []).extend(iris2)
        flt = await self.compile_filter(filter_text, list(by_kg))

        all_nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        truncated = False
        props_by: dict[str, dict[str, list[Any]]] = {}
        for k, iris in by_kg.items():
            info = await self.info(k)
            wanted = set(iris)
            rows, names, complete = await self.kgf.bind(k, ["?x", "?p", "?o"], "?x", [bracket(i) for i in iris],
                                                       labels=True, max_rows=100000)
            truncated = truncated or not complete
            nodes = await self.nodes(k, iris, {kk: v for kk, v in names.items() if v})
            for i, n in nodes.items():
                all_nodes[n["id"]] = n
            for r in rows:
                s, p, o = term_key(r["s"]), r["p"]["value"], r.get("o")
                if not is_node(o):
                    if o is not None:
                        name = self.type_name(info, p)
                        d = props_by.setdefault(self.node_id(k, s), {})
                        for alias in {name.lower(), local_name(p).lower()}:
                            d.setdefault(alias, []).append(literal_value(o))
                    continue
                ok = term_key(o)
                if p == RDF_TYPE or p in REIFICATION or ok not in wanted or ok == s:
                    continue
                edges.append({"id": edge_id(k, s, p, ok), "type": self.type_name(info, p), "source": self.node_id(k, s),
                              "target": self.node_id(k, ok), "properties": {}, "predicate": p})
            # Statements about relationships among the listed nodes: their properties, and the
            # relationships stated only by a statement.
            index, _ = await self.statements_among(k, iris, iris)
            if index:
                values = await self.triple_values(k, index)
                have = {(self.locate(e["source"])[1], e["predicate"], self.locate(e["target"])[1]): e
                        for e in edges if e.get("predicate") and self.locate(e["source"])[0] == k}
                for (s, p, o), v in values.items():
                    if s == o:
                        continue
                    e = have.get((s, p, o))
                    if e is None:
                        e = {"id": edge_id(k, s, p, o), "type": self.type_name(info, p), "source": self.node_id(k, s),
                             "target": self.node_id(k, o), "properties": {}, "predicate": p}
                        edges.append(e)
                    e["properties"] = v
        # The same IRI listed in several KGs: SAME_AS.
        by_iri: dict[str, list[str]] = {}
        for nid, n in all_nodes.items():
            by_iri.setdefault(n["identifier"], []).append(nid)
        same = 0
        for ids in by_iri.values():
            name_from_copies([all_nodes[i] for i in ids])
            for a, b in zip(ids, ids[1:]):
                edges.append(same_as_edge(a, b))
                same += 1
        listed_edges = len(edges)
        if len(edges) > NODE_LIST_MAX_EDGES:
            edges, truncated = edges[:NODE_LIST_MAX_EDGES], True

        shown_nodes = list(all_nodes.values())
        if flt and flt.needs_props:
            # The bind above may stop before every node's literals (nodes with many links): read
            # the filter's properties on their own.
            for k, iris in by_kg.items():
                for i, v in (await self.literal_props(k, iris, flt.prop_names)).items():
                    props_by[self.node_id(k, i)] = v  # type: ignore[assignment]
        if flt:
            owners: dict[str, dict[str, set[str]]] = {}
            for k in by_kg:
                owners[k] = await self.owners(k, sorted({n["label"] for n in shown_nodes if n["kg"] == k}))
            keep = set()
            for n in shown_nodes:
                item = self.item("", "", n, {n["identifier"]: props_by.get(n["id"], {})}, owners.get(n["kg"], {}))
                item.type_names = ()
                if flt(item):
                    keep.add(n["id"])
            if flt.tests_types:
                typed = [e for e in edges if e["source"] in keep and e["target"] in keep and (
                    e.get("same_as") or flt(Item(type_names=(e["type"], local_name(e.get("predicate") or e["type"])))))]
                touched = {x for e in typed for x in (e["source"], e["target"])}
                keep &= touched
                edges = typed
            shown_nodes = [n for n in shown_nodes if n["id"] in keep]
            edges = [e for e in edges if e["source"] in keep and e["target"] in keep]

        label_props: dict[str, dict[str, str]] = {}
        for k in by_kg:
            label_props.update(await self.label_properties(k, sorted({n["label"] for n in all_nodes.values() if n["kg"] == k})))
        listed_by_label: dict[str, int] = {}
        for n in all_nodes.values():
            listed_by_label[n["label"]] = listed_by_label.get(n["label"], 0) + 1
        result: dict[str, Any] = {
            "nodes": shown_nodes,
            "edges": edges,
            "node_ids": list(all_nodes),
            "listed": len(all_nodes),
            "listed_edges": listed_edges,
            "listed_by_label": dict(sorted(listed_by_label.items(), key=lambda kv: -kv[1])),
            "missing": missing,
            "ambiguous": ambiguous,
            "truncated": truncated,
            "same_as_edges": same,
            "kgs": list(by_kg),
            "label_colors": await self.colors_for(list(all_nodes.values())),
            "label_properties": label_props,
            "type_properties": self.type_properties(edges),
        }
        if flt:
            result["filter"] = flt.text
        return result
