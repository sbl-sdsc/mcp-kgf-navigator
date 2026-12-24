"""Connecting nodes: all shortest paths between selected nodes, found by bidirectional
breadth-first search over KGF triple patterns (bind joins: one request per search level and
direction, for up to 1000 nodes at a time).

Nodes may be in different KGs: a search from each side runs in that side's KG, and the two meet
at an IRI both have reached (the same IRI in two KGs is one thing; the meeting counts as one
SAME_AS relationship). More than two nodes are joined by an approximate Steiner tree (Kou,
Markowsky & Berman): a minimum spanning tree over the pairwise shortest-path lengths, each of
its links drawn with its shortest paths. With `all_pairs`, every pair that has a path is drawn
with its shortest paths instead (the union of all pairwise shortest paths).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from mcp_kgf_navigator.explorer import (
    MERGED,
    RDF_TYPE,
    Explorer,
    ExplorerError,
    edge_id,
    name_from_copies,
    same_as_edge,
)
from mcp_kgf_navigator.filters import Filter, Item
from mcp_kgf_navigator.kgf import KGFError
from mcp_kgf_navigator.terms import (
    REIFICATION,
    SUBJECT_LINKS,
    Vocab,
    bracket,
    iri_variants,
    is_node,
    local_name,
    term_key,
)

log = logging.getLogger("mcp_kgf_navigator.paths")

MAX_TERMINALS = 10
MAX_HOPS = 6
DEFAULT_HOPS = 4
FRONTIER_MAX = 4000  # nodes expanded per search level (more: the level is cut, `complete` false)
NODE_DEGREE_MAX = 2000  # neighbors read per node (hubs are cut off there)
LEVEL_ROWS = 60000  # triples read per search level and direction
PATHS_MAX = 2000  # paths enumerated per pair
STATEMENTS_PER_LEVEL = 5000  # reification statements resolved per search level
SEARCH_BUDGET = 40.0  # seconds for all searches of one call
CONNECT_KGS = 6  # KGs tried (at the same time) to connect nodes that are in several
SECOND_MAX_NEIGHBORS = 500  # first neighbors per second_neighbors call
SECOND_MAX_PER_NEIGHBOR = 20  # second neighbors per first neighbor
SECOND_COPIES = 6  # KG nodes read for one merged first neighbor

Key = tuple[str, str]  # (kg, iri)
Step = tuple[str, str, str, str]  # (kg, s, p, o) of a triple


@dataclass
class Side:
    kg: str
    root: str
    dist: dict[str, int] = field(default_factory=dict)
    parents: dict[str, list[tuple[str, Step]]] = field(default_factory=dict)
    frontier: list[str] = field(default_factory=list)
    depth: int = 0
    done: bool = False  # no more nodes to reach
    complete: bool = True  # no level was cut

    def __post_init__(self) -> None:
        self.dist = {self.root: 0}
        self.parents = {self.root: []}
        self.frontier = [self.root]


class Searcher:
    """Breadth-first expansion with a shared cache of each node's neighbors."""

    def __init__(self, ex: Explorer, avoid_nodes: set[Key], avoid_preds: dict[str, set[str]],
                 flt: Filter | None, terminals: set[Key]):
        self.ex = ex
        self.avoid_nodes = avoid_nodes
        self.avoid_preds = avoid_preds
        self.flt = flt
        self.terminals = terminals
        self.adj: dict[Key, list[tuple[str, Step]]] = {}
        self.nodes: dict[Key, dict[str, Any]] = {}  # graph nodes looked up for the filter
        self.cut: set[Key] = set()  # hubs whose neighbors were cut off

    async def neighbors(self, kg: str, iris: list[str]) -> None:
        """Fill the cache with the neighbors of `iris` in `kg` (both directions)."""
        todo = [i for i in iris if (kg, i) not in self.adj]
        if not todo:
            return
        values = [bracket(i) for i in todo]
        (out_rows, _, _), (in_rows, _, _) = await asyncio.gather(
            self.ex.kgf.bind(kg, ["?x", "?p", "?o"], "?x", values, max_rows=LEVEL_ROWS),
            self.ex.kgf.bind(kg, ["?s", "?p", "?x"], "?x", values, max_rows=LEVEL_ROWS),
        )
        avoid = self.avoid_preds.get(kg, set())
        found: dict[str, list[tuple[str, Step]]] = {i: [] for i in todo}
        seen: set[tuple[str, Step]] = set()
        anchors: dict[str, tuple[str, str]] = {}  # statements about a node's triples: {statement: (node, role)}
        # The vocabulary of each of the KG's statement links to a statement's subject or object.
        vocab_of = {end: v for v in await self.ex.vocabs(kg) for end in (v[0], v[2])}
        vocab_at: dict[str, Vocab] = {}  # statement -> its vocabulary

        def add(me: str, o: str, step: Step) -> None:
            if o == me or (kg, o) in self.avoid_nodes or (me, step) in seen:
                return
            lst = found[me]
            if len(lst) >= NODE_DEGREE_MAX:
                self.cut.add((kg, me))
                return
            seen.add((me, step))
            lst.append((o, step))

        for rows, out in ((out_rows, True), (in_rows, False)):
            for r in rows:
                b = r.get("binding")
                if b is None or b >= len(todo):
                    continue
                me = todo[b]
                other = r.get("o") if out else r.get("s")
                p = r["p"]["value"]
                if not is_node(other):
                    continue
                if p in REIFICATION:
                    # A statement node is not a hop: its triple is the relationship.
                    if not out and p in vocab_of:
                        st = term_key(other)
                        anchors.setdefault(st, (me, "subject" if p in SUBJECT_LINKS else "object"))
                        vocab_at.setdefault(st, vocab_of[p])
                    continue
                if p == RDF_TYPE or p in avoid:
                    continue
                o = term_key(other)
                add(me, o, (kg, me, p, o) if out else (kg, o, p, me))
        if anchors:
            if len(anchors) > STATEMENTS_PER_LEVEL:
                for me, _ in list(anchors.values())[STATEMENTS_PER_LEVEL:]:
                    self.cut.add((kg, me))
                anchors = dict(list(anchors.items())[:STATEMENTS_PER_LEVEL])
            by_vocab: dict[Vocab, dict[str, tuple[str, str]]] = {}
            for st, a in anchors.items():
                by_vocab.setdefault(vocab_at[st], {})[st] = a
            stmts = [x for v, some in by_vocab.items() for x in (await self.ex.resolve_statements(kg, some, v))[0]]
            for st, s_, p_, o_ in stmts:
                if p_ == RDF_TYPE or p_ in avoid:
                    continue
                me, role = anchors[st]
                add(me, o_ if role == "subject" else s_, (kg, s_, p_, o_))
        for i, lst in found.items():
            self.adj[(kg, i)] = lst

    async def passes(self, kg: str, steps: list[tuple[str, Step]]) -> list[bool]:
        """Whether each step (neighbor, triple) passes the filter: the relationship type and,
        for nodes that are not selected, the node's label and name (literal properties are not
        read during a search, so conditions on them are not judged)."""
        if not self.flt:
            return [True] * len(steps)
        info = await self.ex.info(kg)
        if self.flt.tests_nodes:
            need = list(dict.fromkeys(n for n, _ in steps if (kg, n) not in self.nodes))
            if need:
                got = await self.ex.nodes(kg, need)
                for n, node in got.items():
                    self.nodes[(kg, n)] = node
        out = []
        for n, step in steps:
            pred = step[2]
            node = self.nodes.get((kg, n))
            if (kg, n) in self.terminals or node is None:
                item = Item(type_names=(self.ex.type_name(info, pred), local_name(pred), pred))
            else:
                item = self.ex.item(self.ex.type_name(info, pred), pred, node, None, {})
            out.append(self.flt(item))
        return out

    async def advance(self, side: Side) -> list[str]:
        """Expand one level of `side`; returns the newly reached nodes."""
        frontier = side.frontier
        if len(frontier) > FRONTIER_MAX:
            frontier, side.complete = frontier[:FRONTIER_MAX], False
        await self.neighbors(side.kg, frontier)
        candidates: list[tuple[str, str, Step]] = []
        for u in frontier:
            for v, step in self.adj.get((side.kg, u), []):
                candidates.append((u, v, step))
        ok = await self.passes(side.kg, [(v, step) for _, v, step in candidates])
        nxt: dict[str, None] = {}
        d = side.depth + 1
        for (u, v, step), good in zip(candidates, ok):
            if not good:
                continue
            if v not in side.dist:
                side.dist[v] = d
                side.parents[v] = [(u, step)]
                nxt[v] = None
            elif side.dist[v] == d:
                side.parents[v].append((u, step))
        side.frontier = list(nxt)
        side.depth = d
        if not side.frontier:
            side.done = True
        if (side.kg, side.root) in self.cut:
            side.complete = False
        return side.frontier


def _count_paths(side: Side, targets: list[str]) -> dict[str, int]:
    """Number of shortest paths from the root to each node (dynamic programming over parents)."""
    memo: dict[str, int] = {side.root: 1}

    def count(v: str) -> int:
        if v in memo:
            return memo[v]
        memo[v] = 0  # guards against cycles (cannot happen in BFS parents, but be safe)
        memo[v] = sum(count(u) for u, _ in side.parents.get(v, []))
        return memo[v]

    for t in sorted(targets, key=lambda x: side.dist.get(x, 0)):
        count(t)
    return memo


def _paths_to(side: Side, v: str, cap: int) -> list[list[Step]]:
    """Shortest paths from the root to v, as lists of triples (root first), at most `cap`."""
    if v == side.root:
        return [[]]
    out: list[list[Step]] = []
    for u, step in side.parents.get(v, []):
        for p in _paths_to(side, u, cap - len(out)):
            out.append(p + [step])
            if len(out) >= cap:
                return out
    return out


@dataclass
class PairResult:
    a: Key
    b: Key
    length: int | None
    paths: list[list[Any]]  # each: list of steps; a step is a triple or ("same_as", iri, kg_a, kg_b)
    total: int = 0
    complete: bool = True
    timed_out: bool = False


async def search_pair(s: Searcher, a: Key, b: Key, max_hops: int, deadline: float) -> PairResult:
    sa, sb = Side(*a), Side(*b)
    cross = 0 if a[0] == b[0] else 1  # meeting in different KGs: one SAME_AS link
    if a == b:
        return PairResult(a, b, 0, [[]], 1)
    best: int | None = None
    meets: list[str] = []

    def check(new: list[str], this: Side, other: Side) -> None:
        nonlocal best, meets
        for v in new:
            if v in other.dist:
                L = this.dist[v] + other.dist[v] + cross
                if L > max_hops:
                    continue
                if best is None or L < best:
                    best, meets = L, [v]
                elif L == best:
                    meets.append(v)

    if cross and a[1] == b[1]:
        best, meets = 1, [a[1]]
    else:
        check([sa.root], sa, sb)
    inf = float("inf")
    while True:
        if sa.done and sb.done:
            break
        if cross:
            # In different KGs the two sides must meet at the IRI where the path changes KG, so
            # each side has to reach its own part of the path: a meeting not found yet is at least
            # one level beyond a side that is still searching.
            bound = min(inf if sa.done else sa.depth, inf if sb.done else sb.depth) + 1 + cross
            if (best is not None and best <= bound) or bound > max_hops:
                break
            pick_a = not sa.done and (sb.done or (sa.depth, len(sa.frontier)) <= (sb.depth, len(sb.frontier)))
        else:
            # In one KG any node of a shortest path can be the meeting point: the first level
            # where the two searches meet gives the shortest length (and all its paths).
            if best is not None or sa.depth + sb.depth >= max_hops:
                break
            pick_a = not sa.done and (sb.done or len(sa.frontier) <= len(sb.frontier))
        if time.monotonic() > deadline:
            return PairResult(a, b, None, [], 0, sa.complete and sb.complete, timed_out=True)
        side, other = (sa, sb) if pick_a else (sb, sa)
        new = await s.advance(side)
        check(new, side, other)
    if best is None:
        return PairResult(a, b, None, [], 0, sa.complete and sb.complete)
    counts_a = _count_paths(sa, meets)
    counts_b = _count_paths(sb, meets)
    total = sum(counts_a.get(m, 0) * counts_b.get(m, 0) for m in meets)
    paths: list[list[Any]] = []
    for m in meets:
        left = _paths_to(sa, m, PATHS_MAX)
        right = _paths_to(sb, m, PATHS_MAX)
        for lp in left:
            for rp in right:
                steps: list[Any] = list(lp)
                if cross:
                    steps.append(("same_as", m, a[0], b[0]))
                steps += list(reversed(rp))
                paths.append(steps)
                if len(paths) >= PATHS_MAX:
                    break
            if len(paths) >= PATHS_MAX:
                break
        if len(paths) >= PATHS_MAX:
            break
    return PairResult(a, b, best, paths, total, sa.complete and sb.complete)


def _mst(n: int, lengths: dict[tuple[int, int], int]) -> tuple[list[tuple[int, int]], list[list[int]]]:
    """Kruskal over the found pair lengths: the tree's links and the connected groups."""
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    links = []
    for (i, j), L in sorted(lengths.items(), key=lambda kv: (kv[1], kv[0])):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj
            links.append((i, j))
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return links, list(groups.values())


def choose_kgs(options: list[list[Key]], kg_order: list[str], last: str = "") -> list[list[Key]]:
    """Ways to take each node in one KG: `options` has the (kg, iri) it can be (one, for a node of a
    given KG). One way per KG that at least two of the nodes can be in, the KGs with the most
    nodes first and `last` at the end: those nodes are taken there, the others in the first KG
    that has them (but `last`). Without such a KG, all are taken so."""
    own = [next((c for c in opts if c[0] != last), opts[0]) for opts in options]
    ways = []
    for kg in kg_order:
        there = [next((c for c in opts if c[0] == kg), None) for opts in options]
        n = sum(c is not None for c in there)
        if n > 1:
            ways.append((kg == last, -n, [c or o for c, o in zip(there, own)]))
    ways.sort(key=lambda w: w[:2])  # stable: then in KG order
    return [way for _, _, way in ways[:CONNECT_KGS]] or [own]


async def connect_options(ex: Explorer, options: list[list[Key]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """`connect` nodes that may each be in several KGs (see choose_kgs): the result with the
    fewest separate groups, then the fewest relationships."""
    options = [opts for i, opts in enumerate(options) if opts not in options[:i]]
    if all(len(opts) == 1 for opts in options):
        return await connect(ex, [opts[0] for opts in options], *args, **kwargs)
    ways = choose_kgs(options, await ex.kgs(), ex.settings.equivalence_kg)
    results = await asyncio.gather(*(connect(ex, way, *args, **kwargs) for way in ways), return_exceptions=True)
    good = [r for r in results if not isinstance(r, BaseException)]
    if not good:
        raise results[0]
    for way, r in zip(ways, results):
        if isinstance(r, BaseException):
            log.warning("Connecting %s failed: %s", way, r)
    return min(good, key=lambda r: (len(r["groups"]), sum(p["length"] for p in r["pairs"])))


async def connect(ex: Explorer, terminals: list[Key], max_hops: int = DEFAULT_HOPS, filter_text: str | None = None,
                  max_nodes: int = 60, avoid_nodes: list[str] | None = None,
                  avoid_types: list[str] | None = None, all_pairs: bool = False) -> dict[str, Any]:
    """Join `terminals` by shortest paths: the links of an approximate Steiner tree or, with
    `all_pairs`, every pair of them that has a path (shortest first)."""
    if not 1 <= max_hops <= MAX_HOPS:
        raise ExplorerError(f"max_hops must be between 1 and {MAX_HOPS}")
    terminals = list(dict.fromkeys(terminals))
    if not 2 <= len(terminals) <= MAX_TERMINALS:
        raise ExplorerError(f"Select between 2 and {MAX_TERMINALS} different nodes (got {len(terminals)})")
    kgs = list(dict.fromkeys(k for k, _ in terminals))
    flt = await ex.compile_filter(filter_text, kgs)
    avoid_keys = {ex.locate(i) for i in avoid_nodes or []}
    avoid_preds: dict[str, set[str]] = {}
    for kg in kgs:
        info = await ex.info(kg)
        avoid_preds[kg] = {p for t in avoid_types or [] if (p := ex.predicate_iri(info, t))}
    s = Searcher(ex, avoid_keys - set(terminals), avoid_preds, flt, set(terminals))
    deadline = time.monotonic() + SEARCH_BUDGET
    pairs = [(i, j) for i in range(len(terminals)) for j in range(i + 1, len(terminals))]
    results: dict[tuple[int, int], PairResult] = {}
    for i, j in pairs:  # one at a time: later pairs reuse the neighbors read for earlier ones
        try:
            results[(i, j)] = await search_pair(s, terminals[i], terminals[j], max_hops, deadline)
        except KGFError as e:
            log.warning("Path search %s - %s failed: %s", terminals[i], terminals[j], e)
            results[(i, j)] = PairResult(terminals[i], terminals[j], None, [], 0, False, timed_out=True)
    lengths = {k: r.length for k, r in results.items() if r.length is not None}
    links, groups = _mst(len(terminals), lengths)
    if all_pairs:
        links = sorted(lengths, key=lambda k: (lengths[k], k))

    # Nodes and edges of the links: whole paths, while the nodes in between stay within max_nodes.
    # Each link shows its first path, then each its second, and so on, so that no link (with many
    # paths) takes the whole budget; a path whose nodes are all shown already is always added.
    node_keys: dict[Key, None] = {t: None for t in terminals}
    edges: dict[str, dict[str, Any]] = {}
    inner_budget = max_nodes
    shown = [0] * len(links)
    patterns: list[list[tuple]] = [[] for _ in links]
    for k in range(max((len(results[ln].paths) for ln in links), default=0)):
        for n, ln in enumerate(links):
            r = results[ln]
            if k >= len(r.paths):
                continue
            steps = r.paths[k]
            new_keys: list[Key] = []
            for st in steps:
                for key in _step_keys(st):
                    if key not in node_keys and key not in new_keys:
                        new_keys.append(key)
            if shown[n] and len(new_keys) > inner_budget:
                continue
            inner_budget -= len(new_keys)
            for key in new_keys:
                node_keys[key] = None
            for st in steps:
                e = _step_edge(ex, st)
                edges[e["id"]] = e
            shown[n] += 1
            patterns[n].append(_pattern_key(steps, r.a))
    pair_out = []
    for n, ln in enumerate(links):
        r = results[ln]
        pair_out.append({"a": ex.node_id(*r.a), "b": ex.node_id(*r.b), "kg": r.a[0], "length": r.length,
                         "paths": r.total, "shown_paths": shown[n], "capped": not r.complete,
                         "complete": r.complete, "patterns": patterns[n]})

    by_kg: dict[str, list[str]] = {}
    for kg, iri in node_keys:
        by_kg.setdefault(kg, []).append(iri)
    parts = await asyncio.gather(*(ex.nodes(kg, iris) for kg, iris in by_kg.items()))
    nodes: dict[str, dict[str, Any]] = {}
    for part in parts:
        for n in part.values():
            nodes[n["id"]] = n
    term_ids = [ex.node_id(*t) for t in terminals]
    for tid in term_ids:
        if tid in nodes:
            nodes[tid]["terminal"] = True
    out_edges = []
    by_kg_triples: dict[str, list[tuple[str, str, str]]] = {}
    for e in edges.values():
        if e["type"] != "SAME_AS":
            kg, s_ = ex.locate(e["source"])
            info = await ex.info(kg)
            e["type"] = ex.type_name(info, e["predicate"])
            by_kg_triples.setdefault(kg, []).append((s_, e["predicate"], ex.locate(e["target"])[1]))
        elif e["source"] in nodes and e["target"] in nodes:  # a copy without a name: its other copy's
            name_from_copies([nodes[e["source"]], nodes[e["target"]]])
        out_edges.append(e)
    # The relationships' own properties, from the statements about them.
    kg_list = list(by_kg_triples)
    for kg, props in zip(kg_list, await asyncio.gather(*(ex.edge_properties(k, by_kg_triples[k]) for k in kg_list))):
        for e in out_edges:
            if props and e["type"] != "SAME_AS" and e["source"].startswith(kg + "|"):
                v = props.get((ex.locate(e["source"])[1], e["predicate"], ex.locate(e["target"])[1]))
                if v:
                    e["properties"] = v
    # Patterns as label/type sequences, now that labels are known.
    for p in pair_out:
        counts: dict[tuple[tuple[str, ...], tuple[str, ...]], int] = {}
        for seq, preds in p["patterns"]:
            names = []
            for i, t in enumerate(preds):
                names.append(t if t == "SAME_AS" else ex.type_name(await ex.info(_kg_of(seq, i)), t))
            types = tuple(names)
            labels = tuple(nodes[ex.node_id(*k)]["label"] if ex.node_id(*k) in nodes else "?" for k in seq)
            counts[(labels, types)] = counts.get((labels, types), 0) + 1
        p["patterns"] = [{"labels": list(lbls), "types": list(types), "paths": c, "summarized": False}
                         for (lbls, types), c in sorted(counts.items(), key=lambda kv: -kv[1])]

    out_nodes = list(nodes.values())
    timed_out = [[ex.node_id(*r.a), ex.node_id(*r.b)] for r in results.values() if r.timed_out]
    inner_labels: dict[str, list[str]] = {}
    for n in out_nodes:
        if not n.get("terminal"):
            inner_labels.setdefault(n["kg"], []).append(n["label"])
    label_props: dict[str, dict[str, str]] = {}
    for kg, labels in inner_labels.items():
        label_props.update(await ex.label_properties(kg, sorted(set(labels))))
    result: dict[str, Any] = {
        "terminals": term_ids,
        "nodes": out_nodes,
        "edges": out_edges,
        "groups": [[term_ids[i] for i in g] for g in groups],
        "timed_out": timed_out,
        "max_hops": max_hops,
        "hierarchy_types": [],
        "class_shortcuts": True,
        "skipped_classes": [],
        "skipped_count": 0,
        "shortcut_only": [],
        "pairs": pair_out,
        "all_pairs": all_pairs,
        "label_colors": await ex.colors_for(out_nodes),
        "label_properties": label_props,
        "type_properties": ex.type_properties(out_edges),
    }
    if len(kgs) > 1:
        result["kgs"] = kgs
    if not all(r.complete for r in results.values()):
        result["note"] = ("Some searches stopped at very well connected nodes (hubs), so shorter paths through "
                          "their other neighbors may be missing.")
    if flt:
        result["filter"] = flt.text
    if avoid_nodes or avoid_types:
        result["avoided"] = {"nodes": list(avoid_nodes or []), "types": list(avoid_types or [])}
    return result


def _kg_of(seq: tuple[Key, ...], i: int) -> str:
    """The KG of step i of a path (its end node's KG; a triple's ends share one)."""
    return seq[i + 1][0]


def _step_keys(step: Any) -> list[Key]:
    if step[0] == "same_as":
        _, iri, ka, kb = step
        return [(ka, iri), (kb, iri)]
    kg, s, _, o = step
    return [(kg, s), (kg, o)]


def _step_edge(ex: Explorer, step: Any) -> dict[str, Any]:
    if step[0] == "same_as":
        _, iri, ka, kb = step
        return same_as_edge(ex.node_id(ka, iri), ex.node_id(kb, iri))
    kg, s, p, o = step
    return {"id": edge_id(kg, s, p, o), "type": p, "source": ex.node_id(kg, s), "target": ex.node_id(kg, o),
            "properties": {}, "predicate": p}


def _pattern_key(steps: list[Any], root: Key) -> tuple[tuple[Key, ...], tuple[str, ...]]:
    """A path's node sequence from `root` (for its labels later) and its predicates (SAME_AS for
    a same-as link); paths of one pattern share labels and types."""
    seq: list[Key] = [root]
    types: list[str] = []
    for st in steps:
        if st[0] == "same_as":
            _, iri, _ka, kb = st
            types.append("SAME_AS")
            seq.append((kb, iri))
        else:
            kg, s, p, o = st
            types.append(p)
            seq.append((kg, o) if seq[-1] == (kg, s) else (kg, s))
    return tuple(seq), tuple(types)


# ---------------------------------------------------------------- second neighbors

async def second_neighbors(ex: Explorer, center_id: str, neighbor_ids: list[str], limit: int = 5,
                           filter_text: str | None = None, merge_kgs: bool = False,
                           equivalents: bool = False,
                           merged_parts: dict[str, dict[str, list[str]]] | None = None) -> dict[str, Any]:
    """A few neighbors of each first neighbor of a graph (`neighbor_ids`, of the node
    `center_id`): one search level from all of them at once (bind joins, as Connect reads its
    levels), up to `limit` per first neighbor, leaving out the center and the first neighbors
    themselves. A merged first neighbor (`*|key`) is read in the KGs that have it: those
    `merged_parts` gives for it ({"kgs", "identifiers"}: what the graph says it merged, each
    identifier in any of its IRI forms), else those its copies are found in (up to
    SECOND_COPIES, slower), and with merging (or merged ids) the result is merged as a
    merged neighborhood is. `filter_text` is judged as during a path search (relationship types,
    classes and names; not literal properties). Returns `nodes` (the second neighbors), `edges`
    (each with its `first_neighbor`), `first_neighbors` (per id: `degree`, the neighbors read,
    and how many were `shown`) and `label_colors`."""
    if not 1 <= limit <= SECOND_MAX_PER_NEIGHBOR:
        raise ExplorerError(f"limit_per_neighbor must be between 1 and {SECOND_MAX_PER_NEIGHBOR}")
    firsts = list(dict.fromkeys(neighbor_ids))
    if len(firsts) > SECOND_MAX_NEIGHBORS:
        raise ExplorerError(f"At most {SECOND_MAX_NEIGHBORS} neighbor_ids per call")
    merge = merge_kgs or equivalents or any(ex.locate(i)[0] == MERGED for i in [center_id, *firsts])

    async def where(nid: str) -> list[Key]:
        kg, iri = ex.locate(nid)
        if kg != MERGED:
            return [(kg, iri)]
        hint = (merged_parts or {}).get(nid)
        if hint and hint.get("kgs"):
            iris = list(dict.fromkeys(v for i in [iri, *hint.get("identifiers", [])] for v in iri_variants(i)))
            return [(k, i) for k in hint["kgs"] for i in iris]
        return (await ex.copies_of(iri, equivalents))[:SECOND_COPIES]

    copies = dict(zip(firsts, await asyncio.gather(*(where(i) for i in firsts))))
    own: dict[Key, str] = {k: nid for nid, cs in copies.items() for k in cs}  # a KG node -> its first neighbor
    center = ex.locate(center_id)
    by_kg: dict[str, list[str]] = {}
    for kg, iri in own:
        by_kg.setdefault(kg, []).append(iri)
    if not by_kg:
        return {"center_id": center_id, "nodes": [], "edges": [], "first_neighbors": {}, "label_colors": {},
                "limit_per_neighbor": limit}
    flt = await ex.compile_filter(filter_text, list(by_kg))
    s = Searcher(ex, set(), {}, flt, set())
    await asyncio.gather(*(s.neighbors(kg, iris) for kg, iris in by_kg.items()))

    degree: dict[str, int] = {nid: 0 for nid in firsts}
    chosen: dict[str, list[tuple[str, Step]]] = {nid: [] for nid in firsts}
    for kg, iris in by_kg.items():
        steps = [(iri, v, step) for iri in iris for v, step in s.adj.get((kg, iri), [])
                 if (kg, v) not in own and (kg, v) != center]
        for iri in iris:
            degree[own[(kg, iri)]] += len(s.adj.get((kg, iri), []))
        ok = await s.passes(kg, [(v, step) for _, v, step in steps])
        for (iri, v, step), good in zip(steps, ok):
            got = chosen[own[(kg, iri)]]
            # Unsorted on purpose, as in a path search: the first ones read.
            if good and len(got) < limit and all(v != w for w, _ in got):
                got.append((v, step))

    parts: list[tuple[str, dict[str, Any]]] = []
    first_of: dict[str, str] = {}  # edge id -> first neighbor
    for kg, iris in by_kg.items():
        mine = [(own[(kg, iri)], v, step) for iri in iris for v, step in chosen[own[(kg, iri)]] if step[0] == kg]
        if not mine:
            continue
        info = await ex.info(kg)
        edges = []
        for nid, _, step in mine:
            e = _step_edge(ex, step)
            e["type"] = ex.type_name(info, e["predicate"])
            first_of[e["id"]] = nid
            edges.append(e)
        need = list(dict.fromkeys([iri for iri in iris] + [v for _, v, _ in mine]))
        parts.append((kg, {"nodes": list((await ex.nodes(kg, need)).values()), "edges": edges}))

    if merge and parts:
        merged = await ex.merge_graphs(parts, equivalents=equivalents)
        nodes, edges = merged["nodes"], merged["edges"]
    else:
        nodes = [n for _, part in parts for n in part["nodes"]]
        edges = [e for _, part in parts for e in part["edges"]]
    # Each edge with its first neighbor (merged: the end that is one); none (it merged into the
    # center or another first neighbor): left out.
    first_set = set(firsts)
    out_edges = []
    for e in edges:
        ends = [x for x in (e["source"], e["target"]) if x in first_set]
        other = e["target"] if e["source"] in ends else e["source"]
        if len(ends) != 1 or other == center_id or other in first_set:
            continue
        e["first_neighbor"] = first_of.get(e["id"], ends[0])
        if e["first_neighbor"] not in first_set:
            e["first_neighbor"] = ends[0]
        out_edges.append(e)
    linked = {e["source"] for e in out_edges} | {e["target"] for e in out_edges}
    out_nodes = [n for n in nodes if n["id"] in linked and n["id"] not in first_set and n["id"] != center_id]
    shown: dict[str, set[str]] = {}
    for e in out_edges:
        f = e["first_neighbor"]
        shown.setdefault(f, set()).add(e["target"] if e["source"] == f else e["source"])
    return {
        "center_id": center_id,
        "nodes": out_nodes,
        "edges": out_edges,
        "first_neighbors": {nid: {"degree": degree[nid], "shown": len(shown.get(nid, ()))} for nid in firsts if copies[nid]},
        "label_colors": await ex.colors_for(out_nodes),
        "limit_per_neighbor": limit,
    }

