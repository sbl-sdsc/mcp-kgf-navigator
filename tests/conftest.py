"""An in-memory stand-in for the KGF service, with the same methods as kgf.KGF."""

from __future__ import annotations

import re
from typing import Any

import pytest

from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.explorer import Explorer
from mcp_kgf_navigator.terms import RDF_TYPE, RDFS_LABEL

BL = "https://w3id.org/biolink/vocab/"
GENE = "http://identifiers.org/ncbigene/1080"
CF = "http://purl.obolibrary.org/obo/MONDO_0009061"
ASTHMA = "http://purl.obolibrary.org/obo/MONDO_0004979"
DRUG = "http://identifiers.org/drugbank/DB01"
HP = "http://purl.obolibrary.org/obo/HP_0002099"
EX = "http://example.org/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
A, B, C = EX + "assayA", EX + "geneB", EX + "geneC"
ST1, ST2 = EX + "statement1", EX + "statement2"
STUDY = EX + "study"
MEASUREMENTS = ["DNA methylation profiling", "transcription profiling", "DNA methylation profiling"]
IAO_DEF = "http://purl.obolibrary.org/obo/IAO_0000115"
RDFS_COMMENT = "http://www.w3.org/2000/01/rdf-schema#comment"
RO_PHENOTYPE = "http://purl.obolibrary.org/obo/RO_0002200"
ASTHMA_TWIN = "http://aaa.example/asthma"
PUB = "http://www.ncbi.nlm.nih.gov/pubmed/102395"
EXACT = "http://www.w3.org/2004/02/skos/core#exactMatch"
DOID_CF = "http://purl.obolibrary.org/obo/DOID_1485"
GENE_NCBI = "https://www.ncbi.nlm.nih.gov/gene/1080"  # GENE in another IRI form
DRUG2 = EX + "lumacaftor"


def lit(v: Any, dt: str | None = None) -> dict[str, Any]:
    t = {"type": "literal", "value": str(v)}
    if dt:
        t["datatype"] = dt
    return t


def iri(v: str) -> dict[str, Any]:
    return {"type": "iri", "value": v}


# kg -> list of (s, p, o-term)
DATA: dict[str, list[tuple[str, str, dict[str, Any]]]] = {
    "kg1": [
        (GENE, RDF_TYPE, iri(BL + "Gene")),
        (GENE, RDFS_LABEL, lit("CFTR")),
        (CF, RDF_TYPE, iri(BL + "Disease")),
        (CF, RDFS_LABEL, lit("cystic fibrosis")),
        (CF, BL + "prevalence", lit("0.0004", "http://www.w3.org/2001/XMLSchema#double")),
        (ASTHMA, RDF_TYPE, iri(BL + "Disease")),
        (ASTHMA, RDFS_LABEL, lit("asthma")),
        (ASTHMA, BL + "prevalence", lit("0.08", "http://www.w3.org/2001/XMLSchema#double")),
        (DRUG, RDF_TYPE, iri(BL + "Drug")),
        (DRUG, RDFS_LABEL, lit("ivacaftor")),
        (GENE, BL + "related_to", iri(CF)),
        (DRUG, BL + "treats", iri(CF)),
        (DRUG, BL + "contraindicated_for", iri(ASTHMA)),
        # A class defined in the KG itself (as rdkg defines biolink's classes).
        (BL + "Disease", RDFS_COMMENT, lit("A disorder of structure or function")),
        # A second node named "asthma" (a homonym), only in kg1.
        (ASTHMA_TWIN, RDFS_LABEL, lit("asthma")),
        # A publication titled like the disease (babel has 39.7 million of them).
        (PUB, RDFS_LABEL, lit("asthma")),
        (PUB, BL + "category", iri(BL + "Publication")),
    ],
    # An equivalence KG, as babel: each identifier -> exactMatch -> its clique's preferred one.
    "kg5": [
        (CF, EXACT, iri(CF)),
        (DOID_CF, EXACT, iri(CF)),
        (DOID_CF, RDFS_LABEL, lit("cystic fibrosis")),
        (DOID_CF, RDF_TYPE, iri(BL + "Disease")),
        (DRUG2, RDFS_LABEL, lit("lumacaftor")),
        (DRUG2, BL + "treats", iri(DOID_CF)),
        (GENE_NCBI, RDFS_LABEL, lit("CFTR")),
        (GENE_NCBI, BL + "gene_associated_with_condition", iri(DOID_CF)),
    ],
    "kg2": [
        (CF, RDF_TYPE, iri("http://www.w3.org/2002/07/owl#Class")),
        (CF, RDFS_LABEL, lit("cystic fibrosis")),
        (HP, RDF_TYPE, iri("http://www.w3.org/2002/07/owl#Class")),
        (HP, RDFS_LABEL, lit("Asthma")),
        (CF, RO_PHENOTYPE, iri(HP)),
        (ASTHMA, RDFS_LABEL, lit("asthma")),
        # Definitions, as ubergraph has them.
        (CF, IAO_DEF, lit("A genetic disorder of the exocrine glands")),
        (RO_PHENOTYPE, RDFS_LABEL, lit("has phenotype")),
        (RO_PHENOTYPE, IAO_DEF, lit("Relates an entity to a phenotype")),
    ],
    # RDF reification: A -measured-> B stated directly and by statement ST1 (with a score);
    # A -affects-> C only by statement ST2.
    "kg3": [
        (A, RDF_TYPE, iri(EX + "Assay")), (A, RDFS_LABEL, lit("assay A")),
        (B, RDF_TYPE, iri(EX + "Gene")), (B, RDFS_LABEL, lit("gene B")), (B, EX + "weight", lit("3")),
        (C, RDF_TYPE, iri(EX + "Gene")), (C, RDFS_LABEL, lit("gene C")),
        (A, EX + "measured", iri(B)),
        (ST1, RDF_TYPE, iri(RDF + "Statement")), (ST1, RDF + "subject", iri(A)),
        (ST1, RDF + "predicate", iri(EX + "measured")), (ST1, RDF + "object", iri(B)),
        (ST1, EX + "score", lit("0.9", "http://www.w3.org/2001/XMLSchema#double")),
        (ST2, RDF_TYPE, iri(RDF + "Statement")), (ST2, RDF + "subject", iri(A)),
        (ST2, RDF + "predicate", iri(EX + "affects")), (ST2, RDF + "object", iri(C)),
        (ST2, EX + "score", lit("0.1", "http://www.w3.org/2001/XMLSchema#double")),
    ],
    # A study whose assays each have many links (a hub-like neighborhood) and a text property.
    "kg4": [
        (STUDY, RDF_TYPE, iri(EX + "Study")), (STUDY, RDFS_LABEL, lit("study S")),
        *[t for i, m in enumerate(MEASUREMENTS) for t in (
            (f"{EX}assay{i}", RDF_TYPE, iri(EX + "Assay")),
            (f"{EX}assay{i}", RDFS_LABEL, lit(f"assay {i}")),
            (f"{EX}assay{i}", EX + "measurement", lit(m)),
            (STUDY, EX + "performed", iri(f"{EX}assay{i}")),
            *[(f"{EX}assay{i}", EX + "measured", iri(f"{EX}gene{g}")) for g in range(20)],
        )],
    ],
}


def _key(t: dict[str, Any]) -> str:
    return t["value"]


def _match(term: str | None, value: dict[str, Any] | str) -> bool:
    if term is None or term.startswith("?"):
        return True
    v = value if isinstance(value, str) else value
    if term.startswith("<"):
        target = term[1:-1]
        return (v if isinstance(v, str) else v.get("value")) == target and (isinstance(v, str) or v["type"] == "iri")
    m = re.match(r'^"(.*)"', term)
    if m:
        return not isinstance(v, str) and v["type"] == "literal" and v["value"] == m.group(1)
    return False


class FakeKGF:
    def __init__(self, data: dict[str, list] = DATA):
        self.data = data
        self.calls: list[tuple[str, Any]] = []

    async def close(self) -> None:
        pass

    async def datasets(self) -> dict[str, dict[str, Any]]:
        return {k: {"id": k, "title": k.upper(), "description": f"test {k}", "triples": len(v), "current": "v1"}
                for k, v in self.data.items()}

    def _triples(self, ds: str, s: str | None, p: str | None, o: str | None):
        for ts, tp, to in self.data[ds]:
            if _match(s, ts) and _match(p, tp) and _match(o, to):
                yield ts, tp, to

    def _labels(self, ds: str, keys: set[str]) -> dict[str, Any]:
        out = {k: None for k in keys}
        for s, p, o in self.data[ds]:
            if p == RDFS_LABEL and s in keys:
                out[s] = o["value"]
        return out

    async def fragment(self, ds, s=None, p=None, o=None, limit=100, cursor=None, labels=False, o_text=None):
        self.calls.append(("fragment", (ds, s, p, o)))
        rows = []
        for ts, tp, to in self._triples(ds, s, p, o):
            row = {}
            if s is None:
                row["s"] = iri(ts)
            if p is None:
                row["p"] = iri(tp)
            if o is None:
                row["o"] = to
            rows.append(row)
        page = rows[:limit]
        out: dict[str, Any] = {"rows": page, "cardinality": {"value": len(rows)}, "next": None}
        if labels:
            keys = {v["value"] for r in page for v in r.values() if v["type"] == "iri"}
            out["labels"] = self._labels(ds, keys)
        return out

    async def fragment_all(self, ds, s=None, p=None, o=None, max_rows=1000, labels=False):
        page = await self.fragment(ds, s, p, o, limit=max_rows, labels=labels)
        return page["rows"], page.get("labels") or {}, page["cardinality"]["value"]

    async def bind(self, ds, pattern, var, values, labels=False, max_rows=20000, page=10000, cache=True):
        self.calls.append(("bind", (ds, tuple(pattern), len(values))))
        rows = []
        pos = pattern.index(var)
        names = ("s", "p", "o")
        for i, v in enumerate(values):
            pat = [v if j == pos else t for j, t in enumerate(pattern)]
            for ts, tp, to in self._triples(ds, *pat):
                row: dict[str, Any] = {"binding": i}
                for j, (name, val) in enumerate(zip(names, (iri(ts), iri(tp), to))):
                    if pattern[j].startswith("?"):
                        row[name] = val
                rows.append(row)
        out_labels = {}
        if labels:
            keys = {v["value"] for r in rows for k, v in r.items() if k != "binding" and v["type"] == "iri"}
            out_labels = self._labels(ds, keys)
        return rows[:max_rows], out_labels, len(rows) <= max_rows

    async def count(self, ds, s=None, p=None, o=None) -> int:
        return sum(1 for _ in self._triples(ds, s, p, o))

    async def count_each(self, ds, role, iris, predicate=None, cache=True):
        pos = 0 if role == "s" else 2
        return [sum(1 for t in self.data[ds] if (t[pos] if pos == 0 else t[2].get("value")) == i
                    and predicate in (None, t[1])) for i in iris]

    async def sample(self, ds, n, s=None, p=None, o=None):
        return (await self.fragment(ds, s, p, o, limit=n))["rows"]

    PREFIXES = {"obo": "http://purl.obolibrary.org/obo/", "mesh": "http://id.nlm.nih.gov/mesh/"}

    async def namespaces(self, ds):
        iris = {v for s, _, o in self.data[ds] for v in (s, o["value"] if o["type"] == "iri" else s)}
        return [n for n in self.PREFIXES.values() if any(i.startswith(n) for i in iris)], True

    async def prefixes(self, ds):
        return self.PREFIXES

    HOMEPAGES = {"kg1": "https://example.org/kg1"}

    async def homepage(self, ds):
        return self.HOMEPAGES.get(ds, "")

    async def distinct(self, ds, group_by, s=None, p=None, o=None, limit=1000, labels=False):
        counts: dict[str, int] = {}
        terms: dict[str, dict] = {}  # grouped by o: the terms themselves (literals stay literals)
        for ts, tp, to in self._triples(ds, s, p, o):
            k = {"s": ts, "p": tp, "o": to["value"]}[group_by]
            counts[k] = counts.get(k, 0) + 1
            if group_by == "o":
                terms[k] = to
        return {"rows": [{group_by: terms.get(k) or iri(k), "count": c} for k, c in counts.items()][:limit],
                "distinct": {"value": len(counts)}}

    async def search(self, ds, q, limit=20, predicate=None):
        words = q.lower().split()
        out = []
        for s, p, o in self.data[ds]:
            if p == RDFS_LABEL and all(w in re.split(r"\W+", o["value"].lower()) for w in words):
                out.append({"subject": iri(s), "label": o["value"],
                            "match": {"predicate": p, "roles": ["label"], "literal": o["value"]},
                            "match_kind": "exact", "score": 1.0})
        return {"results": out[:limit]}

    async def terms(self, ds, prefix, role="object", limit=50):
        text = prefix.lstrip('"')
        return [o for _, _, o in self.data[ds] if o["type"] == "literal" and o["value"].startswith(text)][:limit]

    async def labels(self, ds, iris):
        return {k: v for k, v in self._labels(ds, set(iris)).items() if v}

    async def label_values(self, ds, iris, predicates):
        out = {}
        for i in iris:
            for p in predicates:
                v = next((o["value"] for s, tp, o in self.data[ds] if s == i and tp == p and o["type"] == "literal"), None)
                if v is not None:
                    out[i] = (v, p)
                    break
        return out

    async def schema(self, ds, **params):
        if params.get("projection") == "class-relations":
            return {"items": []}
        return {"node": {"counts": {"distinct_subjects": len({s for s, _, _ in self.data[ds]})}}}

    async def schema_all(self, ds, max_items=5000, **params):
        if params.get("children") == "classes":
            counts: dict[str, int] = {}
            for _, p, o in self.data[ds]:
                if p == RDF_TYPE:
                    counts[o["value"]] = counts.get(o["value"], 0) + 1
            return [{"term": iri(c), "counts": {"entities": n}} for c, n in counts.items()]
        if params.get("children") == "properties":
            counts = {}
            for _, p, _ in self.data[ds]:
                counts[p] = counts.get(p, 0) + 1
            return [{"term": iri(p), "counts": {"triples": n}} for p, n in counts.items()]
        if params.get("projection") == "class-relations":
            types: dict[str, list[str]] = {}
            for s, p, o in self.data[ds]:
                if p == RDF_TYPE:
                    types.setdefault(s, []).append(o["value"])
            counts = {}
            for s, p, o in self.data[ds]:
                if o["type"] == "iri":
                    for k in [(a, p, b) for a in types.get(s, []) for b in types.get(o["value"], [])]:
                        counts[k] = counts.get(k, 0) + 1
            rows = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:max_items]
            return [{"subject_class": iri(a), "predicate": iri(p), "object_class": iri(b), "triples": n}
                    for (a, p, b), n in rows]
        if params.get("projection") == "class-properties":
            cls = params["class"][1:-1]
            members = {s for s, p, o in self.data[ds] if p == RDF_TYPE and o["value"] == cls}
            counts = {}
            for s, p, _ in self.data[ds]:
                if s in members:
                    counts[p] = counts.get(p, 0) + 1
            return [{"class": iri(cls), "predicate": iri(p), "triples": n} for p, n in counts.items()]
        return []


@pytest.fixture(autouse=True)
def no_ontology_lookup(monkeypatch):
    """No test asks the real ontology lookup service (EBI OLS) or Wikidata; a test that needs
    them fakes them."""
    async def none(self, forms, *args):
        return {}
    monkeypatch.setattr(Explorer, "ontology_names", none)
    monkeypatch.setattr(Explorer, "wikidata_labels", none)


@pytest.fixture
def ex() -> Explorer:
    return Explorer(Settings(), kgf=FakeKGF())  # type: ignore[arg-type]
