"""Nearest members of a node set: from one node, the closest nodes of a set (a label, maybe
narrowed by name), with the shortest paths to them.

A breadth-first search, level by level, in any direction. When the set is small enough its
members are searched from as well (bidirectional: the smaller frontier is expanded), else the
database is asked, before each level is read in full, for just the members next to the frontier
(only matches come back, which is much less to read). The search stops at the first
level that reaches the set, so every member at that distance is found, and the shortest paths
form a DAG. The database is read through two callbacks, so this module knows no database.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field

# node -> [(neighbor, relationship id)], one entry per relationship
Adjacency = dict[str, list[tuple[str, str]]]
# Reads the neighbors of nodes; returns them and the nodes it did not expand (hubs).
Neighbors = Callable[[list[str]], Awaitable[tuple[Adjacency, set[str]]]]
# The members next to these nodes (and the relationships to them); hubs are left out.
MemberNeighbors = Callable[[list[str]], Awaitable[Adjacency]]


class Stop(Exception):
    """Raised by a callback to end the search early (a limit was reached); what was found stays."""


@dataclass
class Search:
    source: str
    distance: int | None = None  # to the nearest members; None: none within reach
    members: list[str] = field(default_factory=list)  # every member at that distance
    fwd: dict[str, int] = field(default_factory=dict)  # distance from the source
    bwd: dict[str, int] = field(default_factory=dict)  # distance to the nearest member
    fpar: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # v -> [(u, rel)]: fwd[u] + 1 == fwd[v]
    bpar: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # v -> [(w, rel)]: bwd[w] + 1 == bwd[v]
    meet: list[str] = field(default_factory=list)  # where the two searches met (on every shortest path)
    hubs: set[str] = field(default_factory=set)  # reached but not expanded
    rows: int = 0  # relationships read
    levels: int = 0
    bidirectional: bool = False
    stopped: str | None = None  # a limit cut the search short


async def search(
    source: str,
    seeds: list[str] | None,
    neighbors: Neighbors,
    member_neighbors: MemberNeighbors,
    max_hops: int,
    max_rows: int,
) -> Search:
    """Search from `source` for the nearest members. `seeds`: all members, to search from them as
    well (None: too many, so each frontier is first asked for its member neighbors). Stops at the
    first level that reaches a member, after `max_hops` levels in all, or after reading `max_rows`."""
    out = Search(source=source, fwd={source: 0})
    ff: list[str] = [source]
    bf: list[str] | None = None
    if seeds is not None:
        out.bidirectional = True
        out.bwd = {m: 0 for m in seeds if m != source}
        bf = list(out.bwd)
        if not bf:
            return out
    for _ in range(max_hops):
        back = bf is not None and len(bf) < len(ff)
        frontier = bf if back else ff
        if not frontier:
            break
        dist, par, other = (out.bwd, out.bpar, out.fwd) if back else (out.fwd, out.fpar, out.bwd)
        try:
            if bf is None:  # one-sided: members next to the frontier end the search
                hits = await member_neighbors(frontier)
                for u in frontier:
                    for v, rel in hits.get(u, ()):
                        if v == source or out.fwd.get(v, out.fwd[u] + 1) != out.fwd[u] + 1:
                            continue
                        out.fwd[v] = out.fwd[u] + 1
                        out.fpar.setdefault(v, []).append((u, rel))
                if found := [v for v in dict.fromkeys(v for vs in hits.values() for v, _ in vs) if v in out.fpar]:
                    out.levels += 1
                    out.meet = found
                    out.bwd = {v: 0 for v in found}
                    out.members = list(found)
                    out.distance = out.fwd[found[0]]
                    return out
            adj, skipped = await neighbors(frontier)
        except Stop as e:
            out.stopped = str(e)
            return out
        out.hubs |= skipped
        out.levels += 1
        nxt: list[str] = []
        for u in frontier:
            for v, rel in adj.get(u, ()):
                out.rows += 1
                if v == u:
                    continue
                if v not in dist:
                    dist[v] = dist[u] + 1
                    nxt.append(v)
                if dist[v] == dist[u] + 1:
                    par.setdefault(v, []).append((u, rel))
        if back:
            bf = nxt
        else:
            ff = nxt
        if bf is not None:
            touch = [v for v in nxt if v in other]
            if touch:
                d = min(out.fwd[v] + out.bwd[v] for v in touch)
                out.meet = [v for v in touch if out.fwd[v] + out.bwd[v] == d]
                out.distance = d
                out.members = _members_below(out)
                return out
        if out.rows >= max_rows:
            out.stopped = f"read {out.rows:,} relationships"
            return out
    return out


def _members_below(s: Search) -> list[str]:
    """The members the meeting nodes lead to (down the search from the members)."""
    seen, stack, members = set(s.meet), list(s.meet), []
    while stack:
        v = stack.pop()
        if s.bwd.get(v) == 0:
            members.append(v)
            continue
        for w, _ in s.bpar.get(v, ()):
            if w not in seen:
                seen.add(w)
                stack.append(w)
    return list(dict.fromkeys(members))


@dataclass
class Dag:
    """The shortest paths from the source to the members, as steps toward the members."""
    parents: dict[str, list[tuple[str, str]]]  # x -> [(y, rel)]: y is one step closer to the source
    count: dict[str, int]  # shortest paths from the source to each node
    order: list[str] = field(default_factory=list)  # nodes, the source's end first


def dag(s: Search) -> Dag:
    """The DAG of all shortest paths from the source to the members at the nearest distance."""
    d = s.distance or 0
    # Position along the paths: from the source in its part, from the end in the members' part.
    pos: dict[str, int] = {}
    parents: dict[str, list[tuple[str, str]]] = {}
    # The source's part: the meeting nodes and what leads to them from the source.
    stack = list(s.meet)
    for v in stack:
        pos[v] = s.fwd[v]
    while stack:
        v = stack.pop()
        for u, rel in s.fpar.get(v, ()):
            parents.setdefault(v, []).append((u, rel))
            if u not in pos:
                pos[u] = s.fwd[u]
                stack.append(u)
    # The members' part: from the meeting nodes down to the members.
    stack = list(s.meet)
    while stack:
        v = stack.pop()
        for w, rel in s.bpar.get(v, ()):
            parents.setdefault(w, []).append((v, rel))
            if w not in pos:
                pos[w] = d - s.bwd[w]
                stack.append(w)
    for x, ps in parents.items():  # one entry per pair of nodes (their relationships are kept apart)
        parents[x] = list(dict.fromkeys(ps))
    order = sorted(pos, key=pos.get)
    count = {s.source: 1}
    for x in order:
        if x != s.source:
            count[x] = sum(count.get(y, 0) for y in dict.fromkeys(y for y, _ in parents.get(x, ())))
    return Dag(parents=parents, count=count, order=order)


def scores(g: Dag, source: str, degrees: dict[str, int], damping: float = 0.4) -> dict[str, float]:
    """Degree-weighted path counts (DWPC, as in Hetionet / Project Rephetio) over the shortest
    paths: each path counts as the product of its nodes' degrees raised to `-damping`, so a member
    reached through well connected nodes (a common phenotype, a publication everything cites)
    counts for little and a member on its own path counts for much. The source's own degree is
    left out: it is the same for every member and would only scale them all.

    Computed over the DAG rather than path by path (the paths can be very many): the weight of a
    node is its degree's penalty times the weights of the nodes one step closer to the source."""
    out = {source: 1.0}
    for x in g.order:
        if x == source:
            continue
        w = sum(out.get(y, 0.0) for y in dict.fromkeys(y for y, _ in g.parents.get(x, ())))
        out[x] = w * (max(degrees.get(x, 1), 1) ** -damping)
    return out


def paths_to(g: Dag, member: str, source: str) -> Iterator[list[str]]:
    """Shortest paths from `source` to `member` (node lists), those through better connected
    nodes (more paths) first."""
    def back(x: str) -> Iterator[list[str]]:
        if x == source:
            yield [x]
            return
        ys = sorted(dict.fromkeys(y for y, _ in g.parents.get(x, ())), key=lambda y: -g.count.get(y, 0))
        for y in ys:
            for p in back(y):
                yield [*p, x]

    yield from back(member)


def pick(s: Search, limit: int, max_nodes: int, per_member: int = 3,
         degrees: dict[str, int] | None = None, damping: float = 0.4) -> dict:
    """The members to show (the best `limit`) and the paths to draw: at least one per member, more
    (up to `per_member`) while the nodes in between stay within `max_nodes`. The members are
    ranked by degree-weighted path count when `degrees` is given (`scores`), else by their number
    of shortest paths; many members usually tie at the nearest distance, and the weighting is what
    tells the specific ones from those hanging off a hub. Returns {members, counts, scores, nodes
    (in between), steps: [(y, x)]}."""
    g = dag(s)
    score = scores(g, s.source, degrees, damping) if degrees else {}
    rank = (lambda m: (-score.get(m, 0.0), -g.count.get(m, 0))) if score else (lambda m: -g.count.get(m, 0))
    order = sorted(s.members, key=rank)
    chosen = order[:limit]
    inner: dict[str, None] = {}
    steps: dict[tuple[str, str], None] = {}
    ends = {s.source, *chosen}
    for round_ in range(per_member):
        for m in chosen:
            paths = paths_to(g, m, s.source)
            p = next((p for k, p in enumerate(paths) if k == round_), None)
            if p is None:
                continue
            new = [x for x in p if x not in ends and x not in inner]
            if round_ and len(inner) + len(new) > max_nodes:
                continue
            for x in new:
                inner[x] = None
            for y, x in zip(p, p[1:]):
                steps[(y, x)] = None
    return {"members": chosen, "counts": {m: g.count.get(m, 0) for m in s.members},
            "scores": {m: score[m] for m in s.members if m in score}, "dag": g, "nodes": list(inner),
            "steps": list(steps), "rels": {(y, x): [r for yy, r in g.parents.get(x, ()) if yy == y] for y, x in steps}}
