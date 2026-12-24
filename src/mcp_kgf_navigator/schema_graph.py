"""The schema of a KG as a graph, for the Schema Explorer: its classes and, per predicate, how many
triples join the entities of one class to those of another.

The KGF service has these counts (the schema's `class-relations`), so they are exact and quick to
read. Three things differ from the service's list:

- Statements (RDF reification, biolink associations) are relationships, not classes: their classes
  and links are left out, as in the rest of the explorer.
- Relationships that a KG states only by statements (all of oard-kg's, say) are not in the
  service's list: their class pairs come from a sample of their statements, scaled up to the number
  there are, and are marked as estimates.
- rdf:type is what makes the classes, not a link between them.

An entity with several classes counts under each of them.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

from mcp_kgf_navigator.explorer import Explorer, ExplorerError, KGInfo
from mcp_kgf_navigator.kgf import KGFError
from mcp_kgf_navigator.terms import RDF_TYPE, REIFICATION, bracket, is_node, is_statement_class, term_key

log = logging.getLogger("mcp_kgf_navigator.schema")

MAX_CONNECTIONS = 5000  # connections read of a KG, the largest first (sawgraph has over 20,000)
STATEMENT_SAMPLE = 1000  # statements sampled per relationship type stated only by them
STATEMENT_TYPES = 100  # relationship types looked at for that
NO_CLASS = "(no class)"  # entities without an rdf:type
TEXT_TOP = 12  # classes and connections named in the text for the model


def _term(t: Any) -> str | None:
    return t["value"] if t else None


async def _statement_connections(ex: Explorer, kg: str, info: KGInfo) -> Counter[tuple[str | None, str, str | None]]:
    """Estimated triples per (subject class, predicate, object class) of the relationship types
    that `kg` states only by statements; None for the class of an entity without one."""
    out: Counter[tuple[str | None, str, str | None]] = Counter()

    async def one(vocab: tuple[str, str, str], pred: str, total: int) -> None:
        subj_p, pred_p, obj_p = vocab
        page = await ex.kgf.fragment(kg, p=bracket(pred_p), o=bracket(pred), limit=STATEMENT_SAMPLE)
        sts = [term_key(r["s"]) for r in page.get("rows", []) if is_node(r.get("s"))]
        if not sts:
            return

        async def ends(pos: str) -> dict[int, str]:
            rows, _, _ = await ex.kgf.bind(kg, ["?st", bracket(pos), "?x"], "?st", [bracket(st) for st in sts])
            return {r["binding"]: term_key(r["o"]) for r in rows if is_node(r.get("o"))}

        subj, obj = await asyncio.gather(ends(subj_p), ends(obj_p))
        both = [i for i in range(len(sts)) if i in subj and i in obj]
        if not both:
            return
        types, _ = await ex.types_of(kg, list(dict.fromkeys([*subj.values(), *obj.values()])))
        seen = Counter((a, b) for i in both for a in types.get(subj[i]) or [None] for b in types.get(obj[i]) or [None])
        for (a, b), n in seen.items():
            out[(a, pred, b)] += max(1, round(n * total / len(both)))

    jobs = []
    for vocab in await ex.vocabs(kg):
        page = await ex.kgf.distinct(kg, "o", p=bracket(vocab[1]), limit=STATEMENT_TYPES)
        jobs += [one(vocab, r["o"]["value"], int(r.get("count") or 0)) for r in page.get("rows", [])
                 if is_node(r.get("o")) and not info.predicates.get(r["o"]["value"])]
    await asyncio.gather(*jobs)
    return out


async def schema_graph(ex: Explorer, kg: str) -> dict[str, Any]:
    """The schema graph of `kg`: {kg, title, description, website, triples, classes: [{label, iri, count}], types:
    [{type, iri, count}], edges: [[source, type, target, count, estimated (0 or 1)]]}, largest
    first. An edge's source and target are positions in `classes`, and its type one in `types`:
    a KG can have thousands. `truncated` when the KG has more connections than were read."""
    kg = await ex.check_kg(kg)
    info = await ex.info(kg)
    items = await ex.kgf.schema_all(kg, max_items=MAX_CONNECTIONS + 1, projection="class-relations")
    truncated = len(items) > MAX_CONNECTIONS
    counts: dict[tuple[str | None, str, str | None], int] = {}
    for r in items[:MAX_CONNECTIONS]:
        a, p, b = _term(r.get("subject_class")), _term(r.get("predicate")), _term(r.get("object_class"))
        if a and p and b and p != RDF_TYPE and p not in REIFICATION and not is_statement_class(a) and not is_statement_class(b):
            counts[(a, p, b)] = int(r.get("triples") or 0)
    unread = False
    try:
        website = await ex.kgf.homepage(kg)
    except KGFError as e:  # only describes the KG
        log.warning("Homepage of %s not read: %s", kg, e)
        website = ""
    try:
        estimates = await _statement_connections(ex, kg, info)
    except KGFError as e:  # the others are still of use
        log.warning("Relationships of %s stated only by statements not read: %s", kg, e)
        estimates, unread = Counter(), True
    for (a, p, b), n in estimates.items():
        if not (a and is_statement_class(a)) and not (b and is_statement_class(b)):
            counts[(a, p, b)] = n

    sizes: dict[str | None, int | None] = {c: n for c, n in info.classes.items() if not is_statement_class(c)}
    for a, _, b in counts:
        for c in (a, b):
            sizes.setdefault(c, None)  # entities without a class: how many is not known
    classes = sorted(({"label": ex.class_label(info, c) if c else NO_CLASS, "iri": c, "count": n} for c, n in sizes.items()),
                     key=lambda c: (-(c["count"] or 0), c["label"]))
    at = {c["iri"]: i for i, c in enumerate(classes)}
    totals: Counter[str] = Counter()
    for (_, p, _), n in counts.items():
        totals[p] += n
    types = [{"type": ex.type_name(info, p), "iri": p, "count": info.predicates.get(p) or n} for p, n in totals.most_common()]
    type_at = {t["iri"]: i for i, t in enumerate(types)}
    edges = sorted(([at[a], type_at[p], at[b], n, int((a, p, b) in estimates)] for (a, p, b), n in counts.items()),
                   key=lambda e: (-e[3], e[0], e[1], e[2]))
    return {
        "kg": kg, "title": info.title, **({"description": info.description} if info.description else {}),
        **({"website": website} if website else {}), "triples": info.triples, "classes": classes, "types": types, "edges": edges,
        "statements": any(is_statement_class(c) for c in info.classes),
        **({"truncated": True} if truncated else {}),
        **({"statements_unread": True} if unread else {}),
        # Without connections: what there is instead (babel's entities have no classes).
        **({} if edges else {"predicates": [{"type": ex.type_name(info, p), "count": n} for p, n in
                                            sorted(info.predicates.items(), key=lambda kv: -kv[1])[:TEXT_TOP]]}),
    }


async def class_schema(ex: Explorer, kg: str, label: str) -> dict[str, Any]:
    """The literal properties of a class's entities, the most used first: {name: {type, count}},
    with how many triples of it the entities have."""
    kg = await ex.check_kg(kg)
    info = await ex.info(kg)
    iri = info.class_iri.get(label)
    if not iri:
        raise ExplorerError(f"Unknown class {label!r} in KG {kg}")
    preds = sorted(((p, n) for p, n in (await ex.class_properties(kg, iri)).items() if p != RDF_TYPE), key=lambda kv: -kv[1])
    # Those that link the class to others are not literal; the rest are told apart by samples.
    links = {_term(r.get("predicate")) for r in await ex.kgf.schema_all(kg, max_items=MAX_CONNECTIONS + 1, projection="class-relations")
             if _term(r.get("subject_class")) == iri}
    preds = [(p, n) for p, n in preds if p not in links]
    kinds = await asyncio.gather(*(ex.pred_kind(kg, p) for p, _ in preds))
    return {ex.type_name(info, p): {"type": k, "count": n} for (p, n), k in zip(preds, kinds) if k != "iri"}


async def relationship_schema(ex: Explorer, kg: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Per relationship type that statements give properties: {type: {name: {type}}}."""
    kg = await ex.check_kg(kg)
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for r in await ex.relationship_schema(kg):
        out.setdefault(r["type"], {}).update({k: {"type": kind} for k, kind in r["properties"].items()})
    return out


def schema_text(schema: dict[str, Any]) -> str:
    """A short description of a schema graph for the model (the panel has all of it)."""
    classes, types, edges = schema["classes"], schema["types"], schema["edges"]

    def top(items: list[str], n: int) -> str:
        return "; ".join(items) + ("; …" if n > len(items) else "")

    lines = [f"The schema of KG {schema['kg']} ({schema['title']}): {schema['triples']:,} triples, {len(classes)} classes, "
             f"{len(types)} relationship types, {len(edges):,} connections between classes"
             f"{' (the largest; the KG has more)' if schema.get('truncated') else ''}."]
    if about := " ".join(filter(None, (schema.get("description"), schema.get("website") and f"Website: {schema['website']}."))):
        lines.append(about)
    if classes:
        lines.append("Largest classes (entities; one with several classes counts under each): " + top(
            [c["label"] + (f" {c['count']:,}" if c["count"] is not None else "") for c in classes[:TEXT_TOP]], len(classes)) + ".")
    else:
        lines.append("Its entities have no classes (rdf:type).")
    if edges:
        lines.append(f"Largest connections (triples{'; ≈ estimated from a sample' if any(e[4] for e in edges[:TEXT_TOP]) else ''}): " + top(
            [f"{classes[s]['label']} -{types[t]['type']}-> {classes[o]['label']} {'≈ ' if est else ''}{n:,}"
             for s, t, o, n, est in edges[:TEXT_TOP]], len(edges)) + ".")
    elif schema.get("predicates"):
        lines.append("No relationships between classes. Predicates: "
                     + "; ".join(f"{p['type']} {p['count']:,}" for p in schema["predicates"]) + ".")
    return " ".join(lines)
