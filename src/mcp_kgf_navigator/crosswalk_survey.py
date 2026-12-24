"""Makes data/crosswalks.json: which classes of one KG are the same things as which classes of
another, and by what (read by crosswalks.py, shown in the Schema Explorer).

The KGF service has no list of these, so they are estimated. Up to SAMPLE entities of each KG's
largest classes, picked at random, are looked for in every other KG, by the three ways in which the
explorer joins nodes of different KGs (an entity counts under the first that applies):

- "identifier": the other KG has the same identifier, in any of its IRI forms (the SAME_AS links);
- "link": a KG says that two identifiers are the same (EQUIVALENCE_PREDICATES: ruralkg's substances
  skos:exactMatch Wikidata items), in up to LINK_HOPS steps (by identifier-mappings from a PubChem
  compound to its Wikidata item, and from that to MeSH). As in the explorer, such a link is not
  followed to an identifier that babel puts in another clique;
- "babel": both identifiers are in one clique of the equivalence KG (Merge: Equivalent IDs).

Both KGs of a pair are sampled, and the number of links is scaled up from the side that says more.
A node counts under its most specific class, as in the explorer.

This takes some ten minutes, so it is run by hand, when KGs have new versions:

    uv run python -m mcp_kgf_navigator.crosswalk_survey
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, TypeVar

from mcp_kgf_navigator.config import Settings
from mcp_kgf_navigator.crosswalks import DATA, METHODS
from mcp_kgf_navigator.explorer import SKOS_EXACT_MATCH, Explorer, mergeable
from mcp_kgf_navigator.kgf import MAX_BINDINGS, KGFError
from mcp_kgf_navigator.schema_graph import NO_CLASS
from mcp_kgf_navigator.terms import RDF_TYPE, bracket, curie, is_node, is_statement_class, iri_variants, local_name, normalize_iri

log = logging.getLogger("mcp_kgf_navigator.crosswalks")
T = TypeVar("T")

SAMPLE = 500  # entities looked up per class
CLASSES = 40  # classes sampled per KG, the largest
LINK_HOPS = 2  # equivalence links followed from an identifier
MAX_REACHED = 50  # identifiers one entity's links, or its clique, are followed to
BIND_ROWS = 200_000  # rows read of one lookup
CONCURRENCY = 8  # requests at a time
TRIES = 3  # per request
EXAMPLES = 4  # kept per crosswalk
NAME_MAX = 80  # characters of their names
LEAST = 3  # sampled entities that must be linked, unless all of the class were looked up
# The vocabulary of RDF itself: not things that two KGs have in common.
SCHEMA_TERMS = ("http://www.w3.org/2002/07/owl#", "http://www.w3.org/2000/01/rdf-schema#",
                "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "http://www.w3.org/2001/XMLSchema#")
WIKIDATA = "http://www.wikidata.org/entity/"
PLACE = re.compile(r"^([a-z]+://[^/]+(?:/[^/#?]+(?=[/#?]))?)", re.IGNORECASE)


def _host(iri: str) -> str:
    return "/".join(iri.split("/", 3)[:3])


def _place(iri: str) -> str:
    """Roughly where an IRI of no known namespace is from: its host and first folder."""
    m = PLACE.match(iri)
    return m.group(1) if m else iri.split(":", 1)[0]


class Survey:
    """One run of the survey of all KGs. `progress` is called with the share done (0 to 1)."""

    def __init__(self, ex: Explorer, progress: Callable[[float], None] = lambda share: None):
        self.ex, self.kgf, self.progress = ex, ex.kgf, progress
        self.sem = asyncio.Semaphore(CONCURRENCY)
        self.failed: set[str] = set()  # KGs that a request failed for
        self.labels: dict[tuple[str, str], str] = {}  # (kg, class IRI) -> its label
        self.namespaces: dict[str, tuple[frozenset[str], bool]] = {}
        self.known: dict[str, list[str]] = defaultdict(list)  # the service's namespaces by host, longest first
        self.places: dict[str, set[str]] = defaultdict(set)  # kg -> _place of its sampled entities

    async def ask(self, kg: str, call: Callable[[], Awaitable[T]], default: T) -> T:
        """A request to `kg`, tried TRIES times; `default` (and `kg` noted) if it fails."""
        for attempt in range(TRIES):
            try:
                async with self.sem:
                    return await call()
            except KGFError as e:
                log.info("Crosswalks: %s: %s", kg, e)
        self.failed.add(kg)
        return default

    async def stage(self, jobs: list[Awaitable[T]], start: float, end: float) -> list[T]:
        """The results of `jobs`, which take the survey's progress from `start` to `end`."""
        done = 0

        async def one(job: Awaitable[T]) -> T:
            nonlocal done
            got = await job
            done += 1
            self.progress(start + (end - start) * done / len(jobs))
            return got

        return list(await asyncio.gather(*(one(j) for j in jobs)))

    # ---- what a KG can have

    def namespace(self, iri: str) -> str | None:
        """The known namespace an IRI is in."""
        return next((n for n in self.known.get(_host(iri), ()) if iri.startswith(n)), None)

    def may_have(self, kg: str, iri: str) -> bool:
        """Whether `kg` can have `iri`, judging by its namespace, or if that is not a known one, by
        where the entities sampled of `kg` are from (a KG without classes has no samples)."""
        have, others = self.namespaces.get(kg, (frozenset(), True))
        ns = self.namespace(iri)
        return ns in have if ns else others and (kg not in self.places or _place(iri) in self.places[kg])

    # ---- lookups

    async def bind(self, kg: str, pattern: list[str], iris: Iterable[str], at: str = "o") -> list[tuple[str, str]]:
        """(IRI, the IRI at position `at`) of each triple matching `pattern` with ?x one of `iris`."""
        todo = sorted(set(iris))

        async def one(chunk: list[str]) -> list[tuple[str, str]]:
            rows, _, _ = await self.ask(kg, lambda: self.kgf.bind(kg, pattern, "?x", [bracket(i) for i in chunk],
                                                                  max_rows=BIND_ROWS, cache=False), ([], {}, True))
            return [(chunk[r["binding"]], r[at]["value"]) for r in rows if (r.get(at) or {}).get("type") == "iri"]

        parts = await asyncio.gather(*(one(todo[i:i + MAX_BINDINGS]) for i in range(0, len(todo), MAX_BINDINGS)))
        return [row for part in parts for row in part]

    async def primary(self, kg: str, iris: Iterable[str]) -> dict[str, str]:
        """The most specific class of each entity that has one."""
        types: dict[str, list[str]] = defaultdict(list)
        for i, c in await self.bind(kg, ["?x", bracket(RDF_TYPE), "?c"], iris):
            types[i].append(c)
        info = await self.ex.info(kg)
        out = {}
        for i, cs in types.items():
            best = min(cs, key=lambda c: (info.classes.get(c, 0) or float("inf"), c))
            self.labels[(kg, best)] = self.ex.class_label(info, best)
            out[i] = best
        return out

    async def find(self, kg: str, ids: Iterable[str]) -> dict[str, tuple[str, str | None]]:
        """Those of the (canonical) identifiers that `kg` has: {identifier: (the IRI it uses, its
        most specific class)}."""
        form = {v: i for i in ids for v in iri_variants(i) if self.may_have(kg, v)}
        typed = await self.primary(kg, form)
        rest = sorted(v for v in form if v not in typed)

        async def untyped(chunk: list[str]) -> list[str]:
            async def count(role: str) -> list[int]:
                return await self.ask(kg, lambda: self.kgf.count_each(kg, role, chunk, cache=False), [0] * len(chunk))
            return [v for v, s, o in zip(chunk, await count("s"), await count("o")) if s or o]

        parts = await asyncio.gather(*(untyped(rest[i:i + MAX_BINDINGS]) for i in range(0, len(rest), MAX_BINDINGS)))
        out: dict[str, tuple[str, str | None]] = {form[v]: (v, None) for part in parts for v in part}
        return out | {form[v]: (v, c) for v, c in typed.items() if not is_statement_class(c)}

    # ---- the stages

    async def sample(self, kg: str, cls: str, size: int) -> dict[str, Any] | None:
        """Entities of a class, at random: those for which it is the most specific class."""
        rows = await self.ask(kg, lambda: self.kgf.sample(kg, SAMPLE, p=bracket(RDF_TYPE), o=bracket(cls)), [])
        iris = [r["s"]["value"] for r in rows if is_node(r.get("s")) and mergeable(r["s"]["value"])
                and not r["s"]["value"].startswith(SCHEMA_TERMS)]
        if not iris:
            return None
        best = await self.primary(kg, iris)
        own = {normalize_iri(i): i for i in iris if best.get(i) == cls}
        if not own:
            return None
        self.places[kg] |= {_place(i) for i in own.values()}
        census = len(rows) >= size
        return {"kg": kg, "cls": cls, "ids": own, "census": census, "nodes": len(own) if census else round(size * len(own) / len(rows))}

    async def links(self, ids: set[str], leaders: dict[str, str], start: float, end: float) -> dict[str, dict[str, tuple[str, ...]]]:
        """What the KGs say is the same as each identifier: {identifier: {other: the KGs whose
        links lead there ("Wikidata (kg)" by a Wikidata item)}}, not into another clique than its own (else than the first reached)."""
        ex = self.ex
        kgs = await ex.link_kgs()
        out: dict[str, dict[str, tuple[str, ...]]] = defaultdict(dict)
        clique = dict(leaders)
        frontier: dict[str, set[str]] = {i: {i} for i in ids}  # identifier -> whose it is
        for hop in range(LINK_HOPS):
            found: list[tuple[str, str, str]] = []

            async def of(kg: str) -> None:
                form = {v: i for i in frontier for v in iri_variants(i) if self.may_have(kg, v)}
                index = ex._link_index.get(kg, {})
                found.extend((kg, i, other) for v, i in form.items() for other in index.get(v, ()))
                jobs = [(self.bind(kg, ["?x", bracket(p), "?o"], form, "o"), self.bind(kg, ["?s", bracket(p), "?x"], form, "s"))
                        for p in ex._link_big.get(kg, [])]
                for rows in await asyncio.gather(*(j for pair in jobs for j in pair)):
                    found.extend((kg, form[v], normalize_iri(o)) for v, o in rows if mergeable(o))

            await self.stage([of(kg) for kg in kgs], start + (end - start) * hop / LINK_HOPS, start + (end - start) * (hop + 1) / LINK_HOPS)
            lead = await self.leaders({o for _, _, o in found})
            following: dict[str, set[str]] = defaultdict(set)
            for kg, via, other in sorted(found):
                if other == via:
                    continue
                for i in frontier[via]:
                    if other == i or other in out[i] or len(out[i]) >= MAX_REACHED:
                        continue
                    if other in lead and clique.setdefault(i, lead[other]) != lead[other]:
                        continue
                    by = f"Wikidata ({kg})" if WIKIDATA in (via[:len(WIKIDATA)], other[:len(WIKIDATA)]) else kg
                    out[i][other] = tuple(dict.fromkeys((*out[i].get(via, ()), by)))
                    following[other].add(i)
            frontier = following
        return out

    async def leaders(self, ids: Iterable[str]) -> dict[str, str]:
        """The preferred identifier of each identifier's clique in the equivalence KG."""
        ekg = self.ex.settings.equivalence_kg
        if not ekg or ekg not in self.namespaces:
            return {}
        return dict(await self.bind(ekg, ["?x", bracket(SKOS_EXACT_MATCH), "?l"], [i for i in ids if self.may_have(ekg, i)]))

    async def members(self, leaders: set[str], kgs: list[str]) -> dict[str, list[str]]:
        """The identifiers of each clique that some KG can have."""
        out: dict[str, list[str]] = defaultdict(list)
        if leaders:
            for lead, m in await self.bind(self.ex.settings.equivalence_kg, ["?s", bracket(SKOS_EXACT_MATCH), "?x"], leaders, "s"):
                m = normalize_iri(m)
                if len(out[lead]) < MAX_REACHED and any(self.may_have(k, v) for v in iri_variants(m) for k in kgs):
                    out[lead].append(m)
        return out

    async def run(self) -> dict[str, Any]:
        ex, kgf = self.ex, self.kgf
        every = list(await ex.kgs())
        infos = dict(zip(every, await asyncio.gather(*(ex.info(k) for k in every))))
        for kg, got in zip(every, await asyncio.gather(*(self.ask(k, lambda k=k: kgf.namespaces(k), None) for k in every))):
            self.namespaces[kg] = (frozenset(got[0]), got[1]) if got else (frozenset(), True)
        for ns in sorted((await self.ask(every[0], lambda: kgf.prefixes(every[0]), {})).values(), key=len, reverse=True):
            self.known[_host(ns)].append(ns)
        kgs = [k for k in every if any(not is_statement_class(c) for c in infos[k].classes)]  # not babel: no classes
        todo = [(k, c, n) for k in kgs for c, n in
                sorted(((c, n) for c, n in infos[k].classes.items() if not is_statement_class(c)), key=lambda x: (-x[1], x[0]))[:CLASSES]]
        samples = [s for s in await self.stage([self.sample(*t) for t in todo], 0, 0.4) if s]
        ids = {i for s in samples for i in s["ids"]}

        leaders = await self.leaders(ids)
        linked = await self.links(ids, leaders, 0.4, 0.7)
        members = await self.members(set(leaders.values()), kgs)
        self.progress(0.75)

        # Where each identifier may be found, but for the KG it was sampled from.
        wanted: dict[str, set[str]] = defaultdict(set)
        for s in samples:
            for i in s["ids"]:
                near = {i, *linked.get(i, ()), *members.get(leaders.get(i, ""), ())}
                for k in kgs:
                    if k != s["kg"]:
                        wanted[k] |= near
        found = dict(zip(kgs, await self.stage([self.find(k, wanted[k]) for k in kgs], 0.75, 1)))
        return self.result(kgs, samples, linked, leaders, members, found)

    def result(self, kgs: list[str], samples: list[dict[str, Any]], linked: dict[str, dict[str, tuple[str, ...]]],
               leaders: dict[str, str], members: dict[str, list[str]],
               found: dict[str, dict[str, tuple[str, str | None]]]) -> dict[str, Any]:
        order = {k: i for i, k in enumerate(kgs)}
        size = {(s["kg"], s["cls"]): s for s in samples}
        # (kg a, class, kg b, class, method) -> per sampled side, how many of its entities are linked
        seen: dict[tuple[Any, ...], dict[str, int]] = defaultdict(Counter)
        by: dict[tuple[Any, ...], Counter[str]] = defaultdict(Counter)  # and by whose links
        examples: dict[tuple[Any, ...], list[list[str]]] = defaultdict(list)
        for s in samples:
            a, cls = s["kg"], s["cls"]
            for i, iri in s["ids"].items():
                for b in kgs:
                    if b == a:
                        continue
                    have = found[b]
                    if i in have:
                        hits: list[tuple[str, tuple[str, ...], str]] = [("identifier", (), i)]
                    elif near := [("link", via, o) for o, via in linked.get(i, {}).items() if o in have]:
                        hits = near
                    else:
                        hits = [("babel", (), o) for o in members.get(leaders.get(i, ""), ()) if o in have]
                    once = set()
                    for method, via, other in hits:
                        their_iri, their_cls = have[other]
                        if cls.startswith(SCHEMA_TERMS) and (their_cls is None or their_cls.startswith(SCHEMA_TERMS)):
                            continue  # the same ontology term in two KGs
                        ours = order[a] < order[b]
                        key = (a, cls, b, their_cls, method) if ours else (b, their_cls, a, cls, method)
                        if key in once:
                            continue
                        once.add(key)
                        seen[key]["a" if ours else "b"] += 1
                        by[key].update(via)
                        example = [iri, their_iri] if ours else [their_iri, iri]
                        if len(examples[key]) < EXAMPLES and example not in examples[key]:
                            examples[key].append(example)
        out = []
        for key, n in seen.items():
            a, ca, b, cb, method = key
            ends = {"a": (a, ca, size.get((a, ca))), "b": (b, cb, size.get((b, cb)))}
            ranks = sorted(((bool(s["census"]), n[x], x) for x, (_, _, s) in ends.items() if s and n[x]), reverse=True)
            if not ranks or not (ranks[0][0] or ranks[0][1] >= LEAST):
                continue
            exact, _, best = ranks[0]

            def scaled(x: str) -> int:
                s = ends[x][2]
                return n[x] if s["census"] else round(s["nodes"] * n[x] / len(s["ids"]))

            links = scaled(best)
            sides = []
            for x, (kg, cls, s) in ends.items():
                side: dict[str, Any] = {"kg": kg, "label": self.labels.get((kg, cls), NO_CLASS) if cls else NO_CLASS}
                if s:
                    side["nodes"] = s["nodes"]
                    # Too few hits to scale up: as many as the other side has. None though all were
                    # looked up: they are linked in another way as well, under which they count.
                    if n[x] or not s["census"]:
                        side["linked"] = scaled(x) if s["census"] or n[x] >= LEAST else min(links, s["nodes"])
                sides.append(side)
            out.append({"method": method, "via": [k for k, _ in by[key].most_common()], "a": sides[0], "b": sides[1],
                        "links": links, "estimated": not exact, "examples": examples[key]})
        out.sort(key=lambda c: (-c["links"], c["a"]["kg"], c["b"]["kg"], c["a"]["label"], c["b"]["label"], METHODS.index(c["method"])))
        return {"kgs": kgs, "crosswalks": out, "failed": sorted(self.failed)}


async def name_examples(ex: Explorer, crosswalks: list[dict[str, Any]]) -> None:
    """Give the examples names: [IRI, IRI] becomes [CURIE, name, CURIE, name]."""
    def short(iri: str) -> str:
        return curie(normalize_iri(iri)) or local_name(iri)

    def brief(name: str) -> str:  # prokn's evidence is named by its whole text
        return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1].rstrip() + "…"

    per_kg: dict[str, set[str]] = defaultdict(set)
    for c in crosswalks:
        for x, y in c["examples"]:
            per_kg[c["a"]["kg"]].add(x)
            per_kg[c["b"]["kg"]].add(y)

    async def names(kg: str) -> dict[str, str]:
        try:
            return await ex.kgf.labels(kg, sorted(per_kg[kg]))
        except KGFError as e:
            log.info("Crosswalks: names of %s: %s", kg, e)
            return {}

    of = dict(zip(per_kg, await asyncio.gather(*(names(k) for k in per_kg))))
    for c in crosswalks:
        a, b = of[c["a"]["kg"]], of[c["b"]["kg"]]
        c["examples"] = [[short(x), brief(a.get(x, "")), short(y), brief(b.get(y, ""))] for x, y in c["examples"]]


async def main() -> None:
    ex = Explorer(Settings.from_env())
    start, last = time.monotonic(), -1

    def progress(share: float) -> None:
        nonlocal last
        if int(share * 20) > last:
            last = int(share * 20)
            print(f"{share:4.0%}  {time.monotonic() - start:.0f} s", file=sys.stderr, flush=True)

    versions = {k: d.get("current") for k, d in (await ex.kgf.datasets()).items()}
    result = await Survey(ex, progress).run()
    if result["failed"]:
        sys.exit(f"Not saved: requests to {', '.join(result['failed'])} failed. Try again later.")
    await name_examples(ex, result["crosswalks"])
    await ex.kgf.close()
    DATA.parent.mkdir(exist_ok=True)
    rows = ",\n".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in result["crosswalks"])
    head = {"made": time.strftime("%Y-%m-%d"), "sample": SAMPLE, "classes": CLASSES, "kgs": {k: versions[k] for k in result["kgs"]}}
    DATA.write_text(json.dumps(head)[:-1] + f', "crosswalks": [\n{rows}\n]}}\n', encoding="utf-8")
    print(f"{DATA}: {len(result['crosswalks'])} crosswalks, {DATA.stat().st_size / 1e3:.0f} kB", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
