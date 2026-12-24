"""RDF terms: compact names (CURIEs) for IRIs, and the reverse, for display and input.

The KGF service names terms as `<http://...>` (IRIs), `"text"` (literals) or `_:b1` (blank
nodes). Tools show IRIs as CURIEs where a well-known prefix fits (`MONDO:0009061`,
`biolink:has_phenotype`) and accept IRIs, `<IRIs>` and those CURIEs back.
"""

from __future__ import annotations

import json
import re
from typing import Any

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
RDFS_SUBCLASS = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
# RDF reification: a statement node stands for the triple (subject, predicate, object) and carries
# that triple's own properties (evidence, scores, sources, ...).
RDF_SUBJECT = "http://www.w3.org/1999/02/22-rdf-syntax-ns#subject"
RDF_PREDICATE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#predicate"
RDF_OBJECT = "http://www.w3.org/1999/02/22-rdf-syntax-ns#object"
RDF_STATEMENT = "http://www.w3.org/1999/02/22-rdf-syntax-ns#Statement"
# Biolink associations do the same with biolink:subject, biolink:predicate and biolink:object
# (gene-expression-atlas-okn, oard-kg, nestkg).
BIOLINK = "https://w3id.org/biolink/vocab/"
BIOLINK_CATEGORY = BIOLINK + "category"
# A statement vocabulary: its (subject, predicate, object) predicates. A KG can use several.
Vocab = tuple[str, str, str]
RDF_VOCAB: Vocab = (RDF_SUBJECT, RDF_PREDICATE, RDF_OBJECT)
BIOLINK_VOCAB: Vocab = (BIOLINK + "subject", BIOLINK + "predicate", BIOLINK + "object")
STATEMENT_VOCABS: tuple[Vocab, ...] = (RDF_VOCAB, BIOLINK_VOCAB)
REIFICATION = frozenset(p for v in STATEMENT_VOCABS for p in v)  # every statement link
SUBJECT_LINKS = frozenset(v[0] for v in STATEMENT_VOCABS)
OBJECT_LINKS = frozenset(v[2] for v in STATEMENT_VOCABS)


def is_statement_class(c: str) -> bool:
    """Whether `c` is a class of statement nodes (rdf:Statement, a biolink association class, or
    biolink:GeneExpressionMixin, which gene-expression-atlas-okn types its associations with):
    relationships, not a class of nodes to look up."""
    return c == RDF_STATEMENT or (c.startswith(BIOLINK) and (c.endswith("Association") or c == BIOLINK + "GeneExpressionMixin"))

# Namespace prefixes, longest namespaces first when compacting (see _BY_LENGTH).
PREFIXES: dict[str, str] = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "dcterms": "http://purl.org/dc/terms/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "prov": "http://www.w3.org/ns/prov#",
    "sosa": "http://www.w3.org/ns/sosa/",
    "ssn": "http://www.w3.org/ns/ssn/",
    "geo": "http://www.opengis.net/ont/geosparql#",
    "void": "http://rdfs.org/ns/void#",
    "schema": "http://schema.org/",
    "biolink": "https://w3id.org/biolink/vocab/",
    "oboInOwl": "http://www.geneontology.org/formats/oboInOwl#",
    "wd": "http://www.wikidata.org/entity/",
    "wdt": "http://www.wikidata.org/prop/direct/",
    "kwg-ont": "http://stko-kwg.geog.ucsb.edu/lod/ontology/",
    "kwgr": "http://stko-kwg.geog.ucsb.edu/lod/resource/",
    # Identifier forms babel uses (see IRI_FORMS).
    "MESH": "http://id.nlm.nih.gov/mesh/",
    "SNOMEDCT": "http://snomed.info/id/",
    "MEDGEN": "https://www.ncbi.nlm.nih.gov/medgen/",
    "ICD10": "https://icd.who.int/browse10/2016/en#/",
    "UniProtKB": "http://purl.uniprot.org/uniprot/",
    "DrugCentral": "http://drugcentral.org/drugcard/",
    "GTOPDB": "https://www.guidetopharmacology.org/GRAC/LigandDisplayForward?ligandId=",
}
_BY_LENGTH = sorted(PREFIXES.items(), key=lambda kv: -len(kv[1]))
# Namespaces whose compact form is taken from the IRI itself.
_OBO = re.compile(r"^http://purl\.obolibrary\.org/obo/([A-Za-z][A-Za-z0-9]*)_([^/#]+)$")
_IDORG = re.compile(r"^https?://identifiers\.org/([A-Za-z][\w.]*)[/:](.+)$")
_FRINK = re.compile(r"^https?://purl\.org/okn/frink/kg/([\w-]+)/schema/([^/#]+)$")
_CURIE = re.compile(r"^([A-Za-z][\w.-]*):([^\s/][^\s]*)$")


def curie(iri: str) -> str | None:
    """A compact name for `iri`, or None when no known prefix fits."""
    if m := _OBO.match(iri):
        return f"{m.group(1)}:{m.group(2)}"
    if m := _IDORG.match(iri):
        ns, local = m.group(1), m.group(2)
        return f"{ns}:{local}" if ":" not in local else local
    for prefix, ns in _BY_LENGTH:
        if iri.startswith(ns) and len(iri) > len(ns):
            local = iri[len(ns):]
            if "/" not in local and "#" not in local:
                return f"{prefix}:{local}"
    if m := _FRINK.match(iri):
        return f"{m.group(1)}:{m.group(2)}"
    return None


def local_name(iri: str) -> str:
    """The part of an IRI after its last '#' or '/' (or ':' for URNs)."""
    stripped = iri.rstrip("/#")
    for sep in ("#", "/"):
        if sep in stripped:
            tail = stripped.rsplit(sep, 1)[1]
            if tail:
                return tail
    return stripped.rsplit(":", 1)[-1] or iri


def short(iri: str) -> str:
    """The CURIE when one fits, else the full IRI."""
    return curie(iri) or iri


def expand(text: str) -> list[str]:
    """Candidate IRIs for `text`: an IRI (bare or in <>) as it is; a CURIE expanded with the known
    prefixes, as an OBO term and as an identifiers.org IRI (in both spellings), most likely first."""
    text = text.strip()
    if text.startswith("<") and text.endswith(">"):
        return [text[1:-1]]
    if re.match(r"^[a-z][a-z0-9+.-]*://", text, re.I) or text.startswith("urn:"):
        return [text]
    m = _CURIE.match(text)
    if not m:
        return []
    prefix, local = m.group(1), m.group(2)
    out = []
    if prefix in PREFIXES:
        out.append(PREFIXES[prefix] + local)
    if prefix not in PREFIXES or prefix.isupper():
        out.append(f"http://purl.obolibrary.org/obo/{prefix}_{local}")
        out.append(f"http://identifiers.org/{prefix.lower()}/{local}")
        out.append(f"https://identifiers.org/{prefix.lower()}:{local}")
        out.append(f"https://identifiers.org/{prefix}:{local}")
    return list(dict.fromkeys(out))


def bracket(iri: str) -> str:
    """An IRI (or blank node) as the KGF service takes it in s/p/o."""
    return iri if iri.startswith("_:") else f"<{iri}>"


def literal(value: str) -> str:
    """A plain literal as the KGF service takes it in `o`."""
    return json.dumps(value, ensure_ascii=False)


def literal_term(t: dict[str, Any]) -> str:
    """A JSON literal term in KGF syntax, with its language tag or datatype."""
    text = json.dumps(t.get("value", ""), ensure_ascii=False)
    lang = t.get("language") or t.get("lang") or t.get("xml:lang")
    if lang:
        return f"{text}@{lang}"
    dt = t.get("datatype")
    if dt and dt != "http://www.w3.org/2001/XMLSchema#string":
        return f"{text}^^<{dt}>"
    return text


def term_key(t: dict[str, Any]) -> str:
    """A KGF JSON term ({type, value, ...}) as the string that names it: the IRI for an IRI,
    `_:id` for a blank node (literals are not nodes)."""
    if t.get("type") == "bnode":
        v = t["value"]
        return v if v.startswith("_:") else f"_:{v}"
    return t["value"]


def is_node(t: dict[str, Any] | None) -> bool:
    return bool(t) and t.get("type") in ("iri", "bnode")


NUMERIC_TYPES = {
    "integer", "int", "long", "short", "byte", "decimal", "double", "float", "nonNegativeInteger",
    "positiveInteger", "negativeInteger", "nonPositiveInteger", "unsignedInt", "unsignedLong",
    "unsignedShort", "unsignedByte", "gYear",
}


def literal_value(t: dict[str, Any]) -> Any:
    """A literal term's value as JSON: a number for numeric datatypes, a bool for booleans, else
    the text (with its language tag dropped)."""
    v = t.get("value")
    dt = local_name(t.get("datatype") or "")
    if dt in NUMERIC_TYPES:
        try:
            f = float(v)
            return int(f) if f.is_integer() and dt not in ("decimal", "double", "float") else f
        except (TypeError, ValueError):
            return v
    if dt == "boolean":
        return str(v).lower() in ("true", "1")
    return v


def literal_kind(t: dict[str, Any]) -> str:
    """number, boolean or string, for the filter menu."""
    v = literal_value(t)
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    try:
        float(str(v))
        return "number"
    except ValueError:
        return "string"


# ---------------------------------------------------------------------------- IRI forms
# KGs write some identifiers in different IRI forms (NCBIGene:1080 is identifiers.org/ncbigene/1080
# in babel and rdkg, www.ncbi.nlm.nih.gov/gene/1080 in prokn and spoke-okn). Merging nodes rewrites
# them to one form, babel's (that of the Translator node normalizer): variant prefix -> canonical.
IRI_FORMS: dict[str, str] = {
    "https://id.nlm.nih.gov/mesh/": "http://id.nlm.nih.gov/mesh/",
    "https://www.ncbi.nlm.nih.gov/mesh/?term=": "http://id.nlm.nih.gov/mesh/",
    "http://identifiers.org/mesh/": "http://id.nlm.nih.gov/mesh/",
    "https://identifiers.org/mesh/": "http://id.nlm.nih.gov/mesh/",
    "http://linkedlifedata.com/resource/umls/id/": "http://identifiers.org/umls/",
    "https://www.ncbi.nlm.nih.gov/gene/": "http://identifiers.org/ncbigene/",
    "http://www.ncbi.nlm.nih.gov/gene/": "http://identifiers.org/ncbigene/",
    "http://purl.uniprot.org/geneid/": "http://identifiers.org/ncbigene/",
    "https://www.ensembl.org/id/": "http://identifiers.org/ensembl/",
    "http://www.ensembl.org/id/": "http://identifiers.org/ensembl/",
    "http://rdf.ebi.ac.uk/resource/ensembl/": "http://identifiers.org/ensembl/",
    "http://identifiers.org/uniprot/": "http://purl.uniprot.org/uniprot/",
    "https://identifiers.org/uniprot/": "http://purl.uniprot.org/uniprot/",
    "https://www.uniprot.org/uniprot/": "http://purl.uniprot.org/uniprot/",
    "https://identifiers.org/chebi/CHEBI:": "http://purl.obolibrary.org/obo/CHEBI_",
    "http://identifiers.org/chebi/CHEBI:": "http://purl.obolibrary.org/obo/CHEBI_",
    "http://identifiers.org/medgen/": "https://www.ncbi.nlm.nih.gov/medgen/",
    "http://www.ncbi.nlm.nih.gov/medgen/": "https://www.ncbi.nlm.nih.gov/medgen/",
    "http://identifiers.org/snomedct/": "http://snomed.info/id/",
    "http://purl.bioontology.org/ontology/SNOMEDCT/": "http://snomed.info/id/",
    # Web pages of drugs and compounds (prokn), and PubChem's RDF (biobricks-pubchem-annotations).
    "https://www.ebi.ac.uk/chembl/explore/compound/": "http://identifiers.org/chembl.compound/",
    "https://pubchem.ncbi.nlm.nih.gov/compound/": "http://identifiers.org/pubchem.compound/",
    "http://rdf.ncbi.nlm.nih.gov/pubchem/compound/CID": "http://identifiers.org/pubchem.compound/",
    "https://drugcentral.org/drugcard/": "http://drugcentral.org/drugcard/",
    "https://icd.who.int/browse10/2019/en#/": "https://icd.who.int/browse10/2016/en#/",
    "https://purl.obolibrary.org/obo/": "http://purl.obolibrary.org/obo/",
    "https://identifiers.org/": "http://identifiers.org/",
}
_FORMS_BY_LENGTH = sorted(IRI_FORMS, key=len, reverse=True)


def normalize_iri(iri: str) -> str:
    """An IRI in its canonical form (IRI_FORMS, applied until none applies); others unchanged."""
    for _ in range(4):
        prefix = next((p for p in _FORMS_BY_LENGTH if iri.startswith(p)), None)
        if prefix is None:
            break
        iri = IRI_FORMS[prefix] + iri[len(prefix):]
    return iri


def iri_variants(iri: str) -> list[str]:
    """An IRI's canonical form and its other known forms (the canonical one first)."""
    canon = normalize_iri(iri)
    out = [canon, iri]
    for x in out:  # grows: forms of forms (https://identifiers.org/medgen/ -> identifiers.org/medgen/)
        for variant, target in IRI_FORMS.items():
            if x.startswith(target) and len(out) < 20:
                v = variant + x[len(target):]
                if v not in out and normalize_iri(v) == canon:
                    out.append(v)
    return list(dict.fromkeys(out))
